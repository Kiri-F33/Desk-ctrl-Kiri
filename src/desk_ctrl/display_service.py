"""Monitores com as opções do Twinkle Tray: nomes, limites, ordem, recursos DDC/CI e HDR.

Tudo aqui roda na thread de E/S do `DeskCtrlService`, nunca na interface.
"""

from __future__ import annotations

import ctypes as ct
import re
import time
from collections.abc import Callable
from contextlib import suppress
from ctypes import wintypes as w
from dataclasses import dataclass, replace

from desk_ctrl.app import BRIGHTNESS_WRITE_ACTIONS, DeskCtrlService
from desk_ctrl.display_settings import (
    FEATURE_LABELS,
    SDR_LEVEL,
    VCP_POWER,
    DisplaySettings,
    MonitorPrefs,
)
from desk_ctrl.hdr import AdvancedColorInfo, AdvancedColorInfo2, WindowsHdr
from desk_ctrl.monitors_ddcci import (
    DISPLAYCONFIG_DEVICE_INFO_HEADER,
    DISPLAYCONFIG_MODE_INFO,
    DISPLAYCONFIG_PATH_INFO,
    DISPLAYCONFIG_SOURCE_DEVICE_NAME,
    QDC_ONLY_ACTIVE_PATHS,
    U32,
    MonitorInfo,
    MonitorManager,
    P,
    Win32DdcCiBackend,
    clamp_brightness,
    is_virtual_monitor,
)
from desk_ctrl.studio_display import StudioDisplays, is_apple
from desk_ctrl.win32_common import bind, format_win32_error
from desk_ctrl.wmi_brightness import InternalPanels, instance_key

# (passo em %, espera em s entre passos) de cada velocidade de transição
TRANSITIONS = {
    "instant": (100, 0.0),
    "very_fast": (20, 0.02),
    "fast": (10, 0.03),
    "normal": (5, 0.05),
    "slow": (2, 0.1),
    "very_slow": (1, 0.25),
}
CLOSE_ENOUGH = 2  # %: há monitor que arredonda o brilho que recebe
SDR_MIN_NITS, SDR_MAX_NITS = 80, 480  # a mesma faixa do controle do Windows
HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER = 0xFFFF, 0x0112, 0xF170
HDR_CHECKS, HDR_CHECK_S = 30, 0.1  # o Windows leva um instante para confirmar o HDR: até 3 s


@dataclass(frozen=True)
class FeatureReading:
    device_name: str
    code: int
    value: int
    maximum: int


class _SdrWhiteLevel(ct.Structure):
    _fields_ = [("header", DISPLAYCONFIG_DEVICE_INFO_HEADER), ("level", U32)]


class _SetSdrWhiteLevel(ct.Structure):
    _fields_ = [("header", DISPLAYCONFIG_DEVICE_INFO_HEADER), ("level", U32), ("final", ct.c_byte)]


class FullBackend(Win32DdcCiBackend):
    """O backend do desk-ctrl com VCP genérico, lista de recursos, brilho SDR e telas sem DDC/CI."""

    def __init__(self):
        super().__init__()
        dx = ct.WinDLL("dxva2", use_last_error=True, winmode=0x800)
        user = ct.WinDLL("user32", use_last_error=True, winmode=0x800)
        self.caps_len = bind(dx.GetCapabilitiesStringLength, w.BOOL, w.HANDLE, P(U32))
        self.caps = bind(
            dx.CapabilitiesRequestAndCapabilitiesReply, w.BOOL, w.HANDLE, ct.c_char_p, U32
        )
        self.set_device = bind(
            user.DisplayConfigSetDeviceInfo, w.LONG, P(DISPLAYCONFIG_DEVICE_INFO_HEADER)
        )
        self.post = bind(user.PostMessageW, w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        self.panels = InternalPanels()
        self.studio = StudioDisplays()
        self._studio_paths: dict[str, str] = {}  # caminho da tela -> caminho USB

    def special_levels(self, paths: list[str]) -> dict[str, tuple[str, int]]:
        """Telas que não usam DDC/CI: caminho -> (tipo, brilho em %)."""
        internal = self.panels.levels()
        found = {p: ("wmi", internal[k]) for p in paths if (k := instance_key(p)) in internal}
        if apple := sorted(p for p in paths if is_apple(p) and p not in found):
            self._studio_paths = dict(zip(apple, self.studio.paths(), strict=False))
            for path, usb in self._studio_paths.items():
                with suppress(OSError):  # outro monitor da Apple, ou sem o cabo USB
                    found[path] = "studio", self.studio.read(usb)
        return found

    def write_special(self, kind: str, path: str, percent: int) -> None:
        if kind == "studio":
            self.studio.write(self._studio_paths[path], percent)
        else:
            self.panels.write(path, percent)

    def read_vcp(self, handle, code: int) -> tuple[int, int]:
        value, high = U32(), U32()
        if not self.get_vcp(handle, code, None, value, high):
            raise format_win32_error("GetVCPFeatureAndVCPFeatureReply")
        return value.value, high.value

    def write_vcp(self, handle, code: int, value: int) -> None:
        if not self.set_vcp(handle, code, value):
            raise format_win32_error("SetVCPFeature")

    def capabilities(self, handle) -> str:
        size = U32()
        if not self.caps_len(handle, size) or not size.value:
            raise format_win32_error("GetCapabilitiesStringLength")
        buffer = ct.create_string_buffer(size.value)
        if not self.caps(handle, buffer, size):
            raise format_win32_error("CapabilitiesRequestAndCapabilitiesReply")
        return buffer.value.decode("ascii", "replace")

    def _targets(self, device: str) -> list:
        """Os monitores que mostram esta tela do Windows: mais de um quando está duplicada."""
        n, m = U32(), U32()
        if self.sizes(QDC_ONLY_ACTIVE_PATHS, n, m):
            return []
        paths, modes = (DISPLAYCONFIG_PATH_INFO * n.value)(), (DISPLAYCONFIG_MODE_INFO * m.value)()
        if self.query(QDC_ONLY_ACTIVE_PATHS, n, paths, m, modes, None):
            return []
        targets = []
        for path in paths[: n.value]:
            source = DISPLAYCONFIG_SOURCE_DEVICE_NAME()
            info = path.sourceInfo
            source.header = DISPLAYCONFIG_DEVICE_INFO_HEADER(
                1, ct.sizeof(source), info.adapterId, info.id
            )
            if not self.device(source.header) and source.viewGdiDeviceName == device:
                targets.append(path.targetInfo)
        return targets

    def _target(self, device: str):
        return next(iter(self._targets(device)), None)

    def _request(self, kind: int, structure, target):
        structure.header = DISPLAYCONFIG_DEVICE_INFO_HEADER(
            kind, ct.sizeof(structure), target.adapterId, target.id
        )
        return structure

    def read_sdr(self, device: str) -> int | None:
        """Brilho SDR em %, ou None se o HDR do Windows não está ligado nesse monitor."""
        target = self._target(device)
        if target is None:
            return None
        newer = self._request(15, AdvancedColorInfo2(), target)
        if not self.device(newer.header):
            hdr = newer.mode == 2
        else:
            color = self._request(9, AdvancedColorInfo(), target)
            # bit 1: cores avançadas ligadas; bit 2: só a gama ampla, sem HDR
            hdr = not self.device(color.header) and color.flags & 0b110 == 0b010
        if not hdr:
            return None
        white = self._request(11, _SdrWhiteLevel(), target)
        if self.device(white.header):
            return None
        nits = white.level * 80 / 1000
        return clamp_brightness(round((nits - SDR_MIN_NITS) * 100 / (SDR_MAX_NITS - SDR_MIN_NITS)))

    def write_sdr(self, device: str, percent: int) -> None:
        target = self._target(device)
        if target is None:
            raise OSError("Monitor HDR indisponível")
        nits = SDR_MIN_NITS + clamp_brightness(percent) * (SDR_MAX_NITS - SDR_MIN_NITS) / 100
        nits = 4 * round(nits / 4)  # o Windows só aceita múltiplos de 4
        request = _SetSdrWhiteLevel(level=nits * 1000 // 80, final=1)
        self._request(-18, request, target)
        if self.set_device(request.header):
            raise OSError("O Windows recusou o brilho SDR")

    def screens_off(self) -> None:
        self.post(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, 2)


def parse_capabilities(text: str) -> dict[int, list[int]]:
    """`vcp(10 12 60(11 0F))` -> {0x10: [], 0x12: [], 0x60: [0x11, 0x0F]}."""
    start = re.search(r"vcp\s*\(", text, re.IGNORECASE)
    if start is None:
        return {}
    codes: dict[int, list[int]] = {}
    depth, last = 1, None
    for token in re.findall(r"[()]|[0-9A-Fa-f]+", text[start.end() :]):
        if token == "(":
            depth += 1
        elif token == ")":
            depth -= 1
            if not depth:
                break
        elif depth == 1:
            last = int(token, 16)
            codes[last] = []
        elif depth == 2 and last is not None:
            codes[last].append(int(token, 16))
    return codes


def _curve(prefs: MonitorPrefs) -> list[tuple[int, int]]:
    """Pontos de calibração em ordem, com as pontas 0 e 100 completadas."""
    points = {0: 0, 100: 100, **{p.input: p.output for p in prefs.calibration}}
    return sorted(points.items())


def to_hardware(percent: int, prefs: MonitorPrefs) -> int:
    value = clamp_brightness(percent)
    curve = _curve(prefs)
    for (x1, y1), (x2, y2) in zip(curve, curve[1:], strict=False):
        if value <= x2:
            value = y1 + (value - x1) * (y2 - y1) / (x2 - x1)
            break
    return round(prefs.min + value * (prefs.max - prefs.min) / 100)


def from_hardware(percent: int, prefs: MonitorPrefs) -> int:
    value = max(0, min(100, (percent - prefs.min) * 100 / (prefs.max - prefs.min)))
    curve = _curve(prefs)
    for (x1, y1), (x2, y2) in zip(curve, curve[1:], strict=False):
        if min(y1, y2) <= value <= max(y1, y2):
            part = 0.5 if y1 == y2 else (value - y1) / (y2 - y1)
            return clamp_brightness(round(x1 + part * (x2 - x1)))
    # fora do que a curva alcança: a ponta mais próxima
    return min(curve, key=lambda point: abs(point[1] - value))[0]


def known_key(monitor: MonitorInfo) -> str:
    """Nome do "último brilho". O do software e o SDR ficam à parte: um monitor que só demorou a
    responder não pode perder o brilho real dele."""
    if monitor.kind in ("soft", "sdr"):
        return f"{monitor.kind}:{monitor.monitor_id}"
    return monitor.monitor_id


class DisplayManager(MonitorManager):
    """`MonitorManager` com nome, ordem, ocultar, limites (normalização) e SDR por monitor."""

    def __init__(
        self,
        settings: Callable[[], DisplaySettings],
        backend=None,
        hdr: WindowsHdr | None = None,
        **kwargs,
    ):
        if backend is None:  # com backend de fora e sem `hdr`, ninguém tem HDR
            backend = FullBackend()
            hdr = hdr or WindowsHdr(backend)
        super().__init__(backend, **kwargs)
        self._hdr = hdr
        self._settings = settings
        self.detected: tuple[MonitorInfo, ...] = ()  # todos, com nome original e ocultos
        self._special: dict[str, tuple[str, int]] = {}  # telas sem DDC/CI, pelo caminho
        self._soft: dict[str, int] = {}  # brilho por software escolhido, pelo caminho
        self.soft_levels: dict[str, int] = {}  # telas em uso assim agora: ver `soft_dim`

    def _read(self, path, physical):
        chosen = self._settings().prefs(path).brightness_code
        if chosen:
            with suppress(OSError):
                return self._retry(
                    lambda: (*self.backend.read(physical, chosen), chosen), enabled=True
                )
        # Sem escolha, ou o monitor não aceita o código escolhido: vale o automático.
        return super()._read(path, physical)

    def _controlled_elsewhere(self, path: str) -> bool:
        return path in self._special

    def _scan(self) -> tuple[MonitorInfo, ...]:
        """Todos os monitores com algum controle de brilho, seja qual for a tecnologia."""
        screens = [s for s in self.backend.displays() if not is_virtual_monitor(s[3], s[4])]
        self._special = self.backend.special_levels([path for *_, path in screens])
        self._ranges.clear()  # outro monitor pode ter entrado no lugar, ou o código mudou
        found = super().list_monitors()
        answered = {m.device_name for m in found}
        for _handle, device, primary, name, path in screens:
            if device in answered:
                continue
            kind, level = self._special.get(path, ("sdr", None))
            if level is None:  # sem nenhum controle, mas com HDR ligado: sobra o brilho SDR
                level = self.backend.read_sdr(device)
            if level is None:  # nenhum comando serve: o app escurece a imagem
                kind, level = "soft", self._soft.get(path or device, 100)
            label = name or ("Tela do notebook" if kind == "wmi" else device)
            found.append(
                MonitorInfo(device, label, primary, level, 0, 100, path or device, kind=kind)
            )
        self.soft_levels = {m.device_name: m.brightness for m in found if m.kind == "soft"}
        found.sort(key=lambda m: (not m.is_primary, m.friendly_name.casefold(), m.device_name))
        return tuple(found)

    def _uses_sdr(self, monitor: MonitorInfo) -> bool:
        """O controle principal deste monitor, agora, é o brilho SDR?"""
        if monitor.kind == "sdr":
            return True
        prefs = self._settings().prefs(monitor.monitor_id)
        return prefs.sdr_main and self.backend.read_sdr(monitor.device_name) is not None

    def _shown(self, monitor: MonitorInfo) -> MonitorInfo:
        prefs = self._settings().prefs(monitor.monitor_id)
        sdr = self.backend.read_sdr(monitor.device_name)
        value = from_hardware(monitor.brightness, prefs)
        if sdr is not None and (prefs.sdr_main or monitor.kind == "sdr"):
            value, sdr = sdr, None  # um controle só: o principal já é o SDR
        return replace(
            monitor,
            friendly_name=prefs.name or monitor.friendly_name,
            brightness=value,
            sdr=sdr,
            hdr=self._read_hdr(monitor.device_name),
        )

    def _read_hdr(self, device_name: str) -> bool | None:
        return None if self._hdr is None else self._hdr.read(device_name)

    def set_hdr(self, device_name: str, on: bool) -> None:
        """Liga ou desliga e só volta quando o Windows confirma."""
        monitor = self._find(device_name)
        label = device_name
        if monitor is not None:
            label = self._settings().prefs(monitor.monitor_id).name or monitor.friendly_name
        try:
            if self._hdr is None:
                raise OSError("O HDR não está disponível")
            self._hdr.write(device_name, on)
            for _ in range(HDR_CHECKS):
                if self._hdr.read(device_name) == on:
                    return
                self._sleep(HDR_CHECK_S)
            if self._hdr.read(device_name) != on:
                raise OSError("O Windows não confirmou a troca do HDR")
        except OSError as error:
            raise OSError(f"{label}: {error}") from error

    def list_monitors(self):
        settings = self._settings()
        self.detected = self._scan()
        visible = [m for m in self.detected if not settings.prefs(m.monitor_id).hidden]
        visible.sort(key=lambda m: settings.prefs(m.monitor_id).order)  # estável: empate = original
        return [self._shown(m) for m in visible]

    def quick_update(self, monitors) -> tuple[MonitorInfo, ...] | None:
        """Relê só o que o Windows responde na hora; None se for preciso procurar tudo de novo."""
        settings = self._settings()
        if any(
            m.kind in ("sdr", "soft") or settings.prefs(m.monitor_id).sdr_main for m in monitors
        ):
            return None
        special = {}
        if any(m.kind != "ddc" for m in monitors):  # teclas de brilho do notebook
            special = self.backend.special_levels([m.monitor_id for m in monitors])
        updated = []
        for m in monitors:
            level = m.brightness
            if m.monitor_id in special:
                level = from_hardware(special[m.monitor_id][1], settings.prefs(m.monitor_id))
            sdr, hdr = self.backend.read_sdr(m.device_name), self._read_hdr(m.device_name)
            updated.append(replace(m, brightness=level, sdr=sdr, hdr=hdr))
        return tuple(updated)

    def _find(self, device_name: str) -> MonitorInfo | None:
        if not self.detected:
            self.detected = self._scan()
        return next((m for m in self.detected if m.device_name == device_name), None)

    def set_monitor_brightness(self, device_name: str, percent: int) -> int:
        monitor = self._find(device_name)
        prefs = self._settings().prefs(monitor.monitor_id) if monitor else MonitorPrefs()
        if monitor is not None and self._uses_sdr(monitor):
            self.backend.write_sdr(device_name, percent)
        elif monitor is not None and monitor.kind == "soft":
            level = self._soft[monitor.monitor_id] = to_hardware(percent, prefs)
            self.soft_levels = {**self.soft_levels, device_name: level}
        elif monitor is not None and monitor.kind != "ddc":
            level = to_hardware(percent, prefs)
            self.backend.write_special(monitor.kind, monitor.monitor_id, level)
        else:
            super().set_monitor_brightness(device_name, to_hardware(percent, prefs))
        return clamp_brightness(percent)

    def set_all_brightness(self, percent: int) -> dict[str, int]:
        applied = {}
        settings = self._settings()
        if not self.detected:
            self.detected = self._scan()
        for monitor in self.detected:
            if settings.prefs(monitor.monitor_id).hidden:
                continue
            try:
                applied[monitor.device_name] = self.set_monitor_brightness(
                    monitor.device_name, percent
                )
            except OSError:
                continue
        return applied

    def _physical(self, device_name: str, operation):
        error = OSError(f"Monitor indisponível: {self._friendly_names.get(device_name, '')}")
        for handle, device, *_ in self.backend.displays():
            if device != device_name:
                continue
            with self.backend.physical(handle) as items:
                for item in items:
                    try:
                        return self._retry(lambda: operation(item.hPhysicalMonitor), True)  # noqa: B023
                    except OSError as exc:
                        error = exc
        raise error

    def read_feature(self, device_name: str, code: int) -> FeatureReading | None:
        if code == SDR_LEVEL:
            value = self.backend.read_sdr(device_name)
            return None if value is None else FeatureReading(device_name, code, value, 100)
        try:
            value, high = self._physical(device_name, lambda h: self.backend.read_vcp(h, code))
        except OSError:
            return None
        return FeatureReading(device_name, code, value, high)

    def write_feature(self, device_name: str, code: int, value: int) -> None:
        if code == SDR_LEVEL:
            self.backend.write_sdr(device_name, value)
        else:
            self._physical(device_name, lambda h: self.backend.write_vcp(h, code, value))

    def capabilities(self, device_name: str) -> dict[int, list[int]]:
        return parse_capabilities(self._physical(device_name, self.backend.capabilities))


DISPLAY_ACTIONS = frozenset({
    "refresh_monitors", "set_monitor_brightness", "set_all_brightness", "step_monitor_brightness",
    "step_all_brightness", "set_levels", "set_feature", "step_feature", "refresh_features",
    "screens_off", "detect_capabilities", "restore_known", "set_sdr", "refresh_levels", "set_hdr",
})  # fmt: skip


class DisplayService(DeskCtrlService):
    """O serviço do desk-ctrl com as ações extras de monitor."""

    def __init__(
        self,
        settings: Callable[[], DisplaySettings],
        manager=None,
        rgb=None,
        batteries=None,
        sleep=time.sleep,
    ):
        super().__init__(manager or DisplayManager(settings), rgb, batteries)
        self._settings = settings
        self._sleep_s = sleep
        self.locked = False  # tela de bloqueio: com a opção ligada, não mexe nos monitores
        # Quem está devolvendo o brilho de antes precisa saber que chegou um pedido mais novo.
        self.on_level_request: Callable = lambda action: None

    def submit(self, action):
        if self.locked and action.kind in DISPLAY_ACTIONS:
            return
        if action.kind in BRIGHTNESS_WRITE_ACTIONS and action.kind != "set_sdr":
            self.on_level_request(action)
        super().submit(action)

    # -- na thread de E/S --

    def _execute(self, action):
        kind = action.kind
        if kind == "refresh_features":
            self._read_features()
        elif kind == "set_feature":
            code, value = action.value
            self.manager.write_feature(action.device_name, code, value)
            self._store_feature(action.device_name, code, value)
        elif kind == "refresh_levels":
            self._refresh_levels()
        elif kind == "step_feature":
            self._step_feature(action)
        elif kind == "restore_known":
            self._restore_known(action.value)
        elif kind == "screens_off":
            self._screens_off(action.value)
        elif kind == "detect_capabilities":
            self._update(
                capabilities={
                    **self.state.capabilities,
                    action.device_name: self.manager.capabilities(action.device_name),
                }
            )
        else:
            try:
                super()._execute(action)
            finally:
                if kind == "set_hdr":
                    # Em qualquer desfecho, e só agora: os monitores relidos já estão no estado.
                    done = self.state.hdr_done
                    device = action.device_name
                    self._update(hdr_done={**done, device: done.get(device, 0) + 1})

    def _execute_display(self, action) -> bool:
        if action.kind == "set_sdr":
            self.manager.write_feature(action.device_name, SDR_LEVEL, action.value)
            self._store_feature(action.device_name, SDR_LEVEL, action.value)
            return True
        if action.kind == "set_hdr":  # quem chama relê os monitores, mesmo se der erro
            self.manager.set_hdr(action.device_name, action.value)
            return True
        if action.kind != "set_levels":
            return False
        levels, speed = action.value
        self._transition(levels, speed)
        return True

    def _wanted_features(self) -> tuple:
        """Os recursos comuns e os códigos extras de cada monitor."""
        settings = self._settings()
        return tuple(
            (m.device_name, code)
            for m in self.state.monitors
            for code in dict.fromkeys((*FEATURE_LABELS, *settings.prefs(m.monitor_id).features))
        )

    def _read_features(self) -> None:
        wanted = self._wanted_features()
        readings = [self.manager.read_feature(device, code) for device, code in wanted]
        self._update(features=tuple(r for r in readings if r is not None))

    def _store_feature(self, device: str, code: int, value: int) -> None:
        self._update(
            features=tuple(
                replace(f, value=value) if (f.device_name, f.code) == (device, code) else f
                for f in self.state.features
            )
        )
        if code == SDR_LEVEL:  # o mesmo valor aparece no painel
            self._update(
                monitors=tuple(
                    m if m.device_name != device
                    else replace(m, brightness=value) if m.sdr is None
                    else replace(m, sdr=value)
                    for m in self.state.monitors
                )
            )  # fmt: skip

    def _refresh_levels(self) -> None:
        monitors = self.manager.quick_update(self.state.monitors)
        if monitors is None:
            monitors = tuple(self.manager.list_monitors())
        if not self._brightness_actions_pending:  # pedido novo a caminho: a leitura já é velha
            self._update(monitors=monitors)

    def _targets(self, device: str | None) -> list[str]:
        return [m.device_name for m in self.state.monitors if device in (None, m.device_name)]

    def _step_feature(self, action) -> None:
        code, delta = action.value
        for device in self._targets(action.device_name):
            reading = self.manager.read_feature(device, code)
            if reading is None:
                raise OSError("O monitor não respondeu a esse recurso")
            value = max(0, min(reading.maximum or 100, reading.value + delta))
            self.manager.write_feature(device, code, value)
            self._store_feature(device, code, value)

    def _restore_known(self, known: dict[str, int]) -> None:
        """Devolve o brilho de cada monitor e conta quais confirmaram, relendo depois de gravar."""
        settings = self._settings()
        confirmed = set()
        try:
            monitors, wrote = self.manager.list_monitors(), False
            for m in monitors:
                level = known.get(known_key(m))
                if level is None:
                    continue
                if settings.prefs(m.monitor_id).skip_reapply:
                    confirmed.add((known_key(m), level))  # não é para mexer: nada a esperar
                elif level != m.brightness:
                    wrote = True
                    with suppress(OSError):  # um monitor sem resposta não impede os outros
                        self.manager.set_monitor_brightness(m.device_name, level)
            if wrote:
                monitors = self.manager.list_monitors()
            for m in monitors:
                level = known.get(known_key(m))
                if level is not None and abs(level - m.brightness) <= CLOSE_ENOUGH:
                    confirmed.add((known_key(m), level))
            self._update(monitors=tuple(monitors))
        finally:  # mesmo sem resposta nenhuma, quem pediu precisa saber que a tentativa acabou
            self._update(restored=(self.state.restored[0] + 1, frozenset(confirmed)))

    def _screens_off(self, how: str) -> None:
        if how in ("hardware", "both"):
            for device in self._targets(None):
                with suppress(OSError):  # nem todo monitor aceita: segue para os outros
                    self.manager.write_feature(device, VCP_POWER, self._settings().power_off_value)
        if how in ("software", "both"):
            self._sleep_s(0.5)  # soltar a tecla ou o botão não pode acordar a tela na hora
            self.manager.backend.screens_off()

    def _interrupted(self) -> bool:
        """Pedido novo de brilho (ou saída) corta a transição no meio."""
        return self._closing.is_set() or self._brightness_actions_pending > 1

    def _transition(self, levels: dict[str, int], speed: str) -> None:
        step, pause = TRANSITIONS.get(speed, TRANSITIONS["instant"])
        current = {m.device_name: m.brightness for m in self.state.monitors}
        goal = {d: clamp_brightness(v) for d, v in levels.items() if d in current}
        errors = []
        while goal:
            for device in list(goal):
                now, target = current[device], goal[device]
                nxt = min(target, now + step) if target > now else max(target, now - step)
                if nxt != now:
                    try:
                        self._set_monitor_brightness(device, nxt)
                    except OSError as exc:
                        errors.append(str(exc))
                        nxt = target
                current[device] = nxt
                if nxt == target:
                    del goal[device]
            if goal:
                if self._interrupted():
                    return
                self._sleep_s(pause)
        if errors:
            raise OSError(", ".join(errors))
