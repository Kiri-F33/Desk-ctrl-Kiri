"""Run the tray or a read-only diagnostic."""

import logging
import argparse
import ctypes as ct
from ctypes import wintypes as w
from dataclasses import asdict, replace
import json
import queue
import re
import sys
import threading
from time import monotonic

from .battery_common import BatteryManager
from .monitors_ddcci import MonitorManager, clamp_brightness, step_brightness
from .rgb_aura import AuraController, AutoRgb
from .rgb_ms_argb import RGB_BRIGHTNESS_LEVELS, RGB_PRESETS, RgbController
from .tray import AppState, MenuAction
from .identity import APP_NAME
from .win32_common import bind

log = logging.getLogger(__name__)


APP_USER_MODEL_ID = "DeskCtrl.Tray"

CHECK_CONNECTIONS = MenuAction("refresh_batteries", "connections")
MESSAGE_S = 4.0  # tempo mínimo de um aviso no painel
BRIGHTNESS_WRITE_ACTIONS = frozenset({
    "set_monitor_brightness", "set_all_brightness",
    "step_monitor_brightness", "step_all_brightness", "set_levels", "set_sdr",
})


def _covers(later, action, device):
    """`later` deixa sem efeito o que `action` faria no monitor `device`?"""
    if action.kind == "set_sdr" or later.kind == "set_sdr":
        return later.kind == action.kind and later.device_name == device
    if later.kind == "set_levels":
        return device in later.value[0]
    return (later.kind == "set_all_brightness"
            or (later.kind == "set_monitor_brightness" and later.device_name == device))


class DeskCtrlService:
    def __init__(self, manager=None, rgb=None, batteries=None):
        self.manager = manager or MonitorManager()
        self.rgb = rgb or AutoRgb()
        self.batteries = BatteryManager() if batteries is None else batteries
        self._state = AppState(can_restore_rgb=self.rgb.can_restore_default(),
                               finding_monitors=True, finding_batteries=True)
        self._lock = threading.Lock()
        self._queue = queue.Queue()
        self._closing = threading.Event()
        self._message_at = float("-inf")
        self._checking_connections = False  # à parte: não pode adiar a leitura da bateria
        self._battery_refresh_active = 0
        self._brightness_actions_pending = 0
        self._applied = {}  # brilho gravado na ação atual, por monitor
        self.worker = threading.Thread(target=self._run, name="desk-ctrl-io", daemon=True)

    @property
    def state(self):
        with self._lock:
            return self._state

    def _update(self, **changes):
        if changes.get("status_message"):
            self._message_at = monotonic()
        with self._lock:
            self._state = replace(self._state, **changes)

    def report_error(self, error):
        self._update(status_message=str(error))
        self.on_state_changed()

    def start(self, on_state_changed):
        self.on_state_changed = on_state_changed
        self.worker.start()
        self.batteries.start(self._on_passive_battery_update)
        self.submit(MenuAction("refresh_monitors"))
        self.submit(MenuAction("refresh_batteries"))
        self.submit(MenuAction("capture_rgb_snapshot"))

    def _update_batteries(self, **changes):
        with self._lock:
            self._state = replace(self._state, batteries=self.batteries.current_readings(), **changes)

    def _on_passive_battery_update(self):
        if not self._closing.is_set():
            self._update_batteries()
            self.on_state_changed()

    def submit(self, action):
        with self._lock:
            if self._closing.is_set():
                return
            if action == CHECK_CONNECTIONS:
                if self._checking_connections or self._battery_refresh_active:
                    return
                self._checking_connections = True
            elif action.kind == "refresh_batteries":
                if action.value == "silent" and self._battery_refresh_active:
                    return
                self._battery_refresh_active += 1
            if action.kind in BRIGHTNESS_WRITE_ACTIONS:
                self._brightness_actions_pending += 1
                self._state = replace(self._state, applying_brightness=True)
            self._queue.put(action)

    def stop(self):
        with self._lock:
            self._closing.set()
            self._battery_refresh_active = 0
            self._brightness_actions_pending = 0
            self._state = replace(self._state, applying_brightness=False)
        self.batteries.stop()
        self._queue.put(None)
        if self.worker.is_alive():
            self.worker.join(timeout=2.0)

    def _run(self):
        while (action := self._queue.get()) is not None:
            if self._closing.is_set():
                break
            background = action.kind == "refresh_batteries" and action.value is not None
            before = self.state
            try:
                self._execute(action)
                # Leitura de fundo não apaga um aviso que o usuário ainda não teve tempo de ler.
                if background and monotonic() - self._message_at < MESSAGE_S:
                    pass
                elif action.kind != "capture_rgb_snapshot":
                    self._update(status_message="")
            except Exception as error:
                log.warning("Ação %s falhou", action.kind, exc_info=True)
                self._update(status_message=str(error))
            # Leitura de fundo sem novidade não redesenha nada: ela pode acontecer a cada segundo.
            if not self._closing.is_set() and not (background and self.state == before):
                self.on_state_changed()

    def _execute(self, action):
        kind = action.kind
        if kind == "refresh_batteries":
            silent = action.value is not None
            try:
                if not silent:
                    self._update(refreshing_batteries=True)
                    if not self._closing.is_set():
                        self.on_state_changed()
                if action == CHECK_CONNECTIONS:
                    self.batteries.check_connections()
                elif silent:
                    self.batteries.poll()
                else:
                    self.batteries.refresh_on_demand()
            finally:
                self._update(finding_batteries=False)
                try:
                    if silent:
                        self._update_batteries()
                    else:
                        try:
                            self._update_batteries(refreshing_batteries=False)
                        except Exception:
                            self._update(refreshing_batteries=False)
                            raise
                finally:
                    with self._lock:
                        if action == CHECK_CONNECTIONS:
                            self._checking_connections = False
                        elif self._battery_refresh_active:
                            self._battery_refresh_active -= 1
            return
        if kind.startswith("rgb_") or kind == "capture_rgb_snapshot":
            try:
                self._rgb_action(action)
            finally:
                self._update(has_rgb_snapshot=self.rgb.has_default_snapshot(),
                             can_restore_rgb=self.rgb.can_restore_default(),
                             rgb_blocked=self._rgb_blocked())
            return

        done = False
        self._applied = {}
        try:
            if self._superseded(action):
                pass
            elif kind == "set_monitor_brightness":
                self._set_monitor_brightness(action.device_name, action.value)
            elif kind == "set_all_brightness":
                applied = self.manager.set_all_brightness(action.value)
                self._applied = dict.fromkeys(applied, clamp_brightness(action.value))
                missing = [m.friendly_name for m in self.state.monitors if m.device_name not in applied]
                if missing:
                    raise OSError(f"Monitor indisponível: {', '.join(missing)}")
                if not applied:
                    raise OSError("Falha ao ajustar um ou mais monitores")
            elif kind in ("step_monitor_brightness", "step_all_brightness"):
                errors = []
                for m in self.state.monitors:
                    if action.device_name is None or m.device_name == action.device_name:
                        try:
                            self._set_monitor_brightness(
                                m.device_name, step_brightness(m.brightness, action.value)
                            )
                        except OSError as error:
                            errors.append(str(error))
                if errors:
                    raise OSError(", ".join(errors))
            elif kind != "refresh_monitors" and not self._execute_display(action):
                raise ValueError(kind)
            done = True
        finally:
            monitors = None
            try:
                # Depois de gravar, o valor já é conhecido. Reler custa uns 60 ms por monitor, e
                # muitos ainda respondem o brilho antigo: o controle pularia para trás.
                if not done or kind not in BRIGHTNESS_WRITE_ACTIONS or not self.state.monitors:
                    monitors = tuple(self.manager.list_monitors())
                else:
                    monitors = tuple(
                        replace(m, brightness=self._applied.get(m.device_name, m.brightness))
                        for m in self.state.monitors
                    )
            finally:
                with self._lock:
                    if kind in BRIGHTNESS_WRITE_ACTIONS and self._brightness_actions_pending > 0:
                        self._brightness_actions_pending -= 1
                    self._state = replace(
                        self._state,
                        monitors=self._state.monitors if monitors is None else monitors,
                        applying_brightness=self._brightness_actions_pending > 0,
                        finding_monitors=False,
                    )

    def _execute_display(self, action) -> bool:
        """Ações extras de brilho (ver `display_service`); True se tratou a ação."""
        return False

    def _superseded(self, action):
        """Já há um pedido mais novo na fila para os mesmos monitores: este nem precisa sair."""
        if action.kind not in BRIGHTNESS_WRITE_ACTIONS or action.kind.startswith("step_"):
            return False
        if action.kind == "set_all_brightness":
            devices = [m.device_name for m in self.state.monitors]
        elif action.kind == "set_levels":
            devices = list(action.value[0])
        else:
            devices = [action.device_name]
        with self._queue.mutex:
            later = [a for a in self._queue.queue if a and a.kind in BRIGHTNESS_WRITE_ACTIONS]
        return bool(devices) and all(any(_covers(a, action, d) for a in later) for d in devices)

    def _set_monitor_brightness(self, device_name, value):
        try:
            self.manager.set_monitor_brightness(device_name, value)
            self._applied[device_name] = clamp_brightness(value)
        except OSError as error:
            if device_name:
                message = str(error)
                for monitor in self.state.monitors:
                    label = monitor.friendly_name
                    if monitor.device_name == device_name and label and label != device_name:
                        if message == f"Monitor indisponível: {label}":
                            break
                        pattern = rf"(?<!\w){re.escape(device_name)}(?!\w)"
                        updated = re.sub(pattern, lambda _: label, message)
                        if updated != message:
                            raise OSError(updated) from error
                        break
            raise

    def _rgb_blocked(self):
        aura = getattr(self.rgb, "active", None)
        return isinstance(aura, AuraController) and aura.is_blocked()

    def _rgb_action(self, action):
        kind = action.kind
        if kind == "rgb_check":  # só reler quem controla as luzes
            return
        if kind == "rgb_take_over":
            self.rgb.take_over()
            return
        if kind == "capture_rgb_snapshot":
            try:
                checker = getattr(self.rgb, "is_available", None)
                if callable(checker) and not checker():
                    self._update(rgb_available=False)
                    return
                self.rgb.capture_snapshot_if_needed()
            except OSError:
                self._update(rgb_available=False)
                return
            self._update(rgb_available=True)
            if isinstance(getattr(self.rgb, "active", None), AuraController):
                self._resume_aura(self.rgb.active)
            return
        state = self.state
        if kind == "rgb_off":
            self.rgb.turn_off()
            self._update(rgb_off=True, last_rgb_label="Desligado")
        elif kind == "rgb_on":
            self._set_rgb_mode(state.rgb_mode or "static", state.rgb_color, state.rgb_brightness)
        elif kind == "rgb_restore":
            if not self.rgb.restore_default(brightness=state.rgb_brightness):
                raise OSError("Padrão RGB indisponível")
            self._update(rgb_mode="default", rgb_off=False, last_rgb_label=dict(state.rgb_modes)["default"])
        elif kind == "rgb_brightness":
            level = action.value
            if type(level) is not int or level not in dict(RGB_BRIGHTNESS_LEVELS).values():
                raise ValueError(f"Brilho RGB inválido: {level}")
            self._update(rgb_brightness=level)
            if not state.rgb_off and state.rgb_mode:
                self._set_rgb_mode(state.rgb_mode, state.rgb_color, level)
        elif kind == "rgb_mode":
            self._set_rgb_mode(action.value, state.rgb_color, state.rgb_brightness)
        elif kind == "rgb_color":
            mode = "static"
            if not state.rgb_off and state.rgb_mode in state.rgb_color_modes:
                mode = state.rgb_mode
            self._set_rgb_mode(mode, action.value, state.rgb_brightness)
        else:
            raise ValueError(kind)

    def _resume_aura(self, aura):
        """Modos do AURA e a última escolha, que a placa esquece quando o PC desliga."""
        # Sem escolha anterior o modo fica vazio: o AURA não informa o efeito atual.
        self._update(rgb_modes=aura.modes, rgb_color_modes=aura.color_modes,
                     rgb_dims_every_mode=aura.dims_every_mode, rgb_mode="")
        choice = aura.resume()
        if choice is not None:
            self._update(rgb_mode=choice.mode, rgb_color=choice.color,
                         rgb_brightness=choice.brightness, rgb_off=choice.off)

    def _set_rgb_mode(self, mode, color, brightness):
        label = dict(self.state.rgb_modes).get(mode)
        if label is None:
            raise ValueError(f"Modo RGB inválido: {mode}")
        if mode in self.state.rgb_color_modes:
            if len(color) != 3 or not all(type(c) is int and 0 <= c <= 255 for c in color):
                raise ValueError(f"Cor RGB inválida: {color}")
            label = next((name for name, rgb in RGB_PRESETS if rgb == color), "Cor própria")
        applied = self.rgb.set_mode(mode, color, brightness)
        if mode == "default" and not applied:
            raise OSError("Padrão RGB indisponível")
        self._update(rgb_mode=mode, rgb_color=color, rgb_off=False, last_rgb_label=label)


def set_app_user_model_id(app_id: str = APP_USER_MODEL_ID) -> None:
    try:
        shell = ct.WinDLL("shell32", winmode=0x800)
        set_id = bind(shell.SetCurrentProcessExplicitAppUserModelID, w.LONG, w.LPCWSTR)
        set_id(app_id)
    except (AttributeError, OSError):
        pass


def main(argv=None):
    parser = argparse.ArgumentParser(description=f"{APP_NAME} — bandeja do Windows")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--list-monitors", action="store_true", help="listar monitores e brilho DDC/CI")
    group.add_argument("--probe-rgb", action="store_true", help="ler registradores MS-ARGB")
    group.add_argument("--probe-batteries", action="store_true", help="consultar baterias dos periféricos")
    args = parser.parse_args(argv)
    try:
        if args.list_monitors:
            monitors = MonitorManager().list_monitors()
            for m in monitors:
                primary = " (principal)" if m.is_primary else ""
                print(f"{m.device_name} {m.friendly_name}{primary}: {m.brightness}%")
            if not monitors:
                print("Nenhum monitor DDC/CI detectado")
        elif args.probe_rgb:
            print(json.dumps(RgbController().probe(), indent=2))
        elif args.probe_batteries:
            batteries = BatteryManager()
            mchose = batteries.mchose_reader.read_battery()
            aula = batteries.aula_reader.read_battery()
            bluetooth = batteries.bt_reader.list_connected()
            xenta = batteries.xenta_monitor.probe()
            print(json.dumps({
                "mchose": asdict(mchose) if mchose else None,
                "xenta": [asdict(reading) for reading in xenta],
                "aula": asdict(aula) if aula else None,
                "bluetooth": [asdict(reading) for reading in bluetooth],
            }, indent=2))
        else:
            from .unified import run_unified  # import tardio: os diagnósticos não precisam do Qt

            return run_unified()
    except OSError as error:
        if sys.stderr:
            print(error, file=sys.stderr)
        return 1
    return 0
