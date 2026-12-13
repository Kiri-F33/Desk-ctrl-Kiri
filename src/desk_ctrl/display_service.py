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

from desk_ctrl.app import DeskCtrlService
from desk_ctrl.display_settings import (
    FEATURE_LABELS,
    SDR_LEVEL,
    VCP_POWER,
    DisplaySettings,
    MonitorPrefs,
)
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
)
from desk_ctrl.win32_common import bind, format_win32_error

# (passo em %, espera em s entre passos) de cada velocidade de transição
TRANSITIONS = {
    "instant": (100, 0.0),
    "very_fast": (20, 0.02),
    "fast": (10, 0.03),
    "normal": (5, 0.05),
    "slow": (2, 0.1),
    "very_slow": (1, 0.25),
}
SDR_MIN_NITS, SDR_MAX_NITS = 80, 480  # a mesma faixa do controle do Windows
HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER = 0xFFFF, 0x0112, 0xF170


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


class _AdvancedColorInfo(ct.Structure):
    _fields_ = [("header", DISPLAYCONFIG_DEVICE_INFO_HEADER), ("flags", U32), ("encoding", U32),
                ("bits", U32)]  # fmt: skip


class FullBackend(Win32DdcCiBackend):
    """O backend do desk-ctrl com VCP genérico, lista de recursos e brilho SDR."""

    def __init__(self):
        super().__init__()
        dx = ct.WinDLL("dxva2", use_last_error=True)
        user = ct.WinDLL("user32", use_last_error=True)
        self.caps_len = bind(dx.GetCapabilitiesStringLength, w.BOOL, w.HANDLE, P(U32))
        self.caps = bind(
            dx.CapabilitiesRequestAndCapabilitiesReply, w.BOOL, w.HANDLE, ct.c_char_p, U32
        )
        self.set_device = bind(
            user.DisplayConfigSetDeviceInfo, w.LONG, P(DISPLAYCONFIG_DEVICE_INFO_HEADER)
        )
        self.post = bind(user.PostMessageW, w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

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

    def _target(self, device: str):
        n, m = U32(), U32()
        if self.sizes(QDC_ONLY_ACTIVE_PATHS, n, m):
            return None
        paths, modes = (DISPLAYCONFIG_PATH_INFO * n.value)(), (DISPLAYCONFIG_MODE_INFO * m.value)()
        if self.query(QDC_ONLY_ACTIVE_PATHS, n, paths, m, modes, None):
            return None
        for path in paths[: n.value]:
            source = DISPLAYCONFIG_SOURCE_DEVICE_NAME()
            info = path.sourceInfo
            source.header = DISPLAYCONFIG_DEVICE_INFO_HEADER(
                1, ct.sizeof(source), info.adapterId, info.id
            )
            if not self.device(source.header) and source.viewGdiDeviceName == device:
                return path.targetInfo
        return None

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
        color = self._request(9, _AdvancedColorInfo(), target)
        if self.device(color.header) or not color.flags & 2:  # bit 1: HDR ligado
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


class DisplayManager(MonitorManager):
    """`MonitorManager` com nome, ordem, ocultar, limites (normalização) e SDR por monitor."""

    def __init__(self, settings: Callable[[], DisplaySettings], backend=None, **kwargs):
        super().__init__(backend or FullBackend(), **kwargs)
        self._settings = settings
        self.detected: tuple[MonitorInfo, ...] = ()  # todos, com nome original e ocultos

    def _sdr_main(self, monitor: MonitorInfo, prefs: MonitorPrefs) -> int | None:
        return self.backend.read_sdr(monitor.device_name) if prefs.sdr_main else None

    def _shown(self, monitor: MonitorInfo) -> MonitorInfo:
        prefs = self._settings().prefs(monitor.monitor_id)
        sdr = self._sdr_main(monitor, prefs)
        value = from_hardware(monitor.brightness, prefs) if sdr is None else sdr
        return replace(monitor, friendly_name=prefs.name or monitor.friendly_name, brightness=value)

    def list_monitors(self):
        settings = self._settings()
        self.detected = tuple(super().list_monitors())
        visible = [m for m in self.detected if not settings.prefs(m.monitor_id).hidden]
        visible.sort(key=lambda m: settings.prefs(m.monitor_id).order)  # estável: empate = original
        return [self._shown(m) for m in visible]

    def _find(self, device_name: str) -> MonitorInfo | None:
        if not self.detected:
            self.detected = tuple(super().list_monitors())
        return next((m for m in self.detected if m.device_name == device_name), None)

    def set_monitor_brightness(self, device_name: str, percent: int) -> int:
        monitor = self._find(device_name)
        prefs = self._settings().prefs(monitor.monitor_id) if monitor else MonitorPrefs()
        if monitor is not None and self._sdr_main(monitor, prefs) is not None:
            self.backend.write_sdr(device_name, percent)
        else:
            super().set_monitor_brightness(device_name, to_hardware(percent, prefs))
        return clamp_brightness(percent)

    def set_all_brightness(self, percent: int) -> dict[str, int]:
        applied = {}
        settings = self._settings()
        if not self.detected:
            self.detected = tuple(super().list_monitors())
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
    "screens_off", "detect_capabilities", "restore_known",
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

    def submit(self, action):
        if self.locked and action.kind in DISPLAY_ACTIONS:
            return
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
            super()._execute(action)

    def _execute_display(self, action) -> bool:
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
        settings = self._settings()
        for m in self.manager.list_monitors():
            level = known.get(m.monitor_id)
            if level not in (None, m.brightness) and not settings.prefs(m.monitor_id).skip_reapply:
                with suppress(OSError):  # um monitor sem resposta não impede os outros
                    self.manager.set_monitor_brightness(m.device_name, level)
        self._update(monitors=tuple(self.manager.list_monitors()))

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
                        self.manager.set_monitor_brightness(device, nxt)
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
