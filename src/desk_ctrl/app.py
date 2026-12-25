"""Run the tray, diagnostics or RGB configuration."""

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
from .live_outputs import open_outputs
from .monitors_ddcci import MonitorManager, clamp_brightness, step_brightness
from . import ajazz_effects, ajazz_light, ajazz_wireless, openrgb
from .ajazz_effects import EFFECTS, FOLLOW, EffectSender, KeyboardStore
from .rgb_aura import AuraController, AuraStream, AutoRgb
from .rgb_live import (
    AMBILIGHT_ZONE_KEYS, LIVE_RGB_MODES, LIVE_RGB_MODE_KEYS, LiveChoiceStore, RgbConfigStore,
    RgbLiveConfig, RgbLiveEngine,
)
from .rgb_ms_argb import (
    RGB_BRIGHTNESS_LEVELS, RGB_MODES, RGB_PRESETS, RgbController, probe_channels, selected_channels,
)
from .tray import AppState, MenuAction
from .identity import APP_NAME
from .win32_common import bind

log = logging.getLogger(__name__)


APP_USER_MODEL_ID = "DeskCtrl.Tray"

CHECK_CONNECTIONS = MenuAction("refresh_batteries", "connections")
OWN_MODES = (AuraController, openrgb.OpenRgbController)  # com lista de modos própria
MESSAGE_S = 4.0  # tempo mínimo de um aviso no painel
KEEPS_MESSAGE = ("capture_rgb_snapshot", "kb_sync")  # não foram pedidas pelo usuário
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
    def __init__(self, manager=None, rgb=None, batteries=None, rgb_live=None, kb_live=None):
        self.manager = manager or MonitorManager()
        self.rgb = rgb or AutoRgb()
        # Modos vivos (Ambilight, Música, temperatura, Corrida): o app manda cada quadro.
        self.rgb_live = (RgbLiveEngine(self.rgb, extra_factory=self._open_outputs)
                         if rgb_live is None else rgb_live)
        # Um modo vivo só do teclado, diferente do que está no gabinete.
        self.kb_live = kb_live or RgbLiveEngine(
            None, self.rgb_live.config_store, extra_factory=self._open_keyboard)
        self._kb_mode = None  # o que `kb_live` está mostrando
        self._kb_shared = True  # o teclado recebe os quadros do motor do gabinete
        self._kb_streams = ()
        self._kb_store = KeyboardStore(self.rgb_live.config_store.path.with_name("teclado.json"))
        self._kb_sender = EffectSender(self._keyboard_waiting)
        self._live_given = rgb_live is not None  # nos testes, o motor vem de fora
        self._live_lock = threading.Lock()
        self.on_state_changed = lambda: None
        self.batteries = BatteryManager() if batteries is None else batteries
        self._state = AppState(can_restore_rgb=self.rgb.can_restore_default(),
                               finding_monitors=True, finding_batteries=True,
                               keyboard=self._kb_store.load())
        config = self.rgb_live.config_store.load()
        self._live_devices = config.use_openrgb, config.use_ajazz
        # O que os motores estão seguindo. O arquivo não serve para comparar: a janela grava nele
        # antes de pedir. None: a última aplicação falhou no meio.
        self._lights = config
        # O modo vivo da última vez volta uma vez só, assim que este PC puder oferecê-lo.
        self._live_choice = LiveChoiceStore(
            self.rgb_live.config_store.path.with_name("rgb_vivo.json"))
        self._live_to_resume = self._live_choice.load()
        zone = config.ambilight_zone
        if isinstance(zone, str) and zone in AMBILIGHT_ZONE_KEYS:
            self._state = replace(self._state, ambilight_zone=zone)
        self._pending_rgb_color = None  # só a última cor pedida chega às luzes
        self._rgb_color_queued = None
        self._rgb_color_in_flight = False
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
            if action.kind == "rgb_color":
                self._pending_rgb_color = action.value
                self._state = replace(self._state, applying_rgb_color=True)
                if self._rgb_color_queued is not None:
                    return
                action = self._rgb_color_queued = MenuAction("rgb_color")
            elif action.kind in ("rgb_off", "rgb_mode", "rgb_restore", "rgb_on"):
                # Invalidate the marker too. A later color must follow this command.
                self._pending_rgb_color = self._rgb_color_queued = None
                self._sync_rgb_pending()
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

    def _sync_rgb_pending(self):
        # Caller holds _lock. USB work always runs outside it.
        busy = self._rgb_color_in_flight or self._rgb_color_queued is not None
        self._state = replace(self._state, applying_rgb_color=busy)

    def stop(self):
        with self._lock:
            self._closing.set()
            self._battery_refresh_active = 0
            self._brightness_actions_pending = 0
            self._pending_rgb_color = self._rgb_color_queued = None
            self._state = replace(self._state, applying_brightness=False, applying_rgb_color=False)
        with self._live_lock:
            for engine in (self.rgb_live, self.kb_live):
                try:
                    engine.stop()
                except TimeoutError:  # o USB não soltou a tempo: fechar o app não pode travar nisso
                    log.warning("O modo vivo de RGB não parou a tempo", exc_info=True)
        self._kb_sender.close()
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
                elif action.kind not in KEEPS_MESSAGE:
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
                    self._check_keyboard()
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
            self._execute_rgb(action)
            return
        if kind.startswith("kb_"):
            self._execute_keyboard(action)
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

    def _execute_rgb(self, action):
        queued_color = action.kind == "rgb_color" and action.value is None
        if queued_color:
            with self._lock:
                if action is not self._rgb_color_queued:
                    return
                color = self._pending_rgb_color
                self._pending_rgb_color = self._rgb_color_queued = None
                if color is None:
                    self._sync_rgb_pending()
                    return
                self._rgb_color_in_flight = True
                action = MenuAction("rgb_color", color)
        try:
            self._rgb_action(action)
        finally:
            if queued_color:
                with self._lock:
                    self._rgb_color_in_flight = False
                    self._sync_rgb_pending()
            self._update(has_rgb_snapshot=self.rgb.has_default_snapshot(),
                         can_restore_rgb=self.rgb.can_restore_default(),
                         rgb_blocked=self._rgb_blocked())
            self._sync_keyboard()  # o que mudou no gabinete pode mudar de onde o teclado recebe

    def _live_capable(self):
        """Os modos vivos saem pelo gabinete (MS-ARGB ou AURA), pelo teclado Ajazz ou pelo OpenRGB."""
        use_openrgb, use_ajazz = self._live_devices
        return (self._live_given or isinstance(self._controller(), (RgbController, AuraController))
                or (use_ajazz and self._keyboard_present())
                or (use_openrgb and openrgb.is_present()))

    def _controller(self):
        return getattr(self.rgb, "active", self.rgb)

    def _open_outputs(self, config):
        controller = self._controller()
        case = AuraStream(controller) if isinstance(controller, AuraController) else None
        # Com outra luz para acompanhar, o modo já conta com quem ainda vai ser ligado ou aberto.
        lit = bool(case or getattr(controller, "streams_live", False))
        others = openrgb.open_stream() if config.use_openrgb and not lit else None
        keyboard = ()
        if config.use_ajazz and self._kb_shared:
            keyboard = self._keyboard_streams(
                lit or others is not None or self._keyboard_present())
        if config.use_openrgb and (lit or any(keyboard)):
            others = openrgb.OpenRgbFollower(skip_board=case is not None, first=others)
        return open_outputs(case, *keyboard, others)

    def _open_keyboard(self, config):
        return open_outputs(*self._keyboard_streams(True))

    def _keyboard_streams(self, wait):
        """Os dois ao mesmo tempo: com o cabo posto, o sem fio se cala; sem ele, é o contrário."""
        def level():
            keyboard = self.state.keyboard
            return None if keyboard.mode == FOLLOW else keyboard.brightness

        self._kb_streams = (ajazz_light.open_stream(wait, level), ajazz_wireless.open_stream(wait))
        return self._kb_streams

    def keyboard_colors(self):
        """A cor de cada tecla num modo vivo, para o desenho do painel; vazio se não há quadro."""
        streams = self._kb_streams
        stream = streams[self.state.kb_link == "radio"] if streams else None
        return stream.colors() if stream is not None else {}

    @staticmethod
    def _keyboard_link():
        return ("cable" if ajazz_light.is_present()
                else "radio" if ajazz_wireless.is_present() else "")

    def _keyboard_present(self):
        """O teclado Ajazz está no cabo, ou o receptor dele está ligado ao PC?"""
        return bool(self._keyboard_link())

    def _check_keyboard(self):
        """Teclado (ou receptor) posto ou tirado: aparece no painel sem precisar do Atualizar."""
        if not self._live_devices[1]:
            return
        link, before = self._keyboard_link(), self.state.kb_link
        if link == before:
            return
        self._update(kb_link=link)
        # Só trocou o cabo pelo receptor: nada a procurar. Em uso, o modo espera o teclado voltar.
        if bool(link) != bool(before) and (link or not self._case_mode()):
            self._detect_live()
        self._sync_keyboard()

    def _case_mode(self):
        """O modo vivo que está agora no gabinete, ou None."""
        state = self.state
        running = state.rgb_available and not state.rgb_off and state.rgb_mode in LIVE_RGB_MODE_KEYS
        return state.rgb_mode if running else None

    def _keyboard_wants(self, case):
        """O modo vivo que o teclado deve mostrar enquanto o gabinete mostra `case`, ou None."""
        keyboard = self.state.keyboard
        if keyboard.off or not self._live_devices[1]:
            return None
        if keyboard.mode == FOLLOW:
            return case
        return keyboard.mode if keyboard.mode in LIVE_RGB_MODE_KEYS else None

    def _stop_keyboard_live(self):
        if self._kb_mode is not None:
            self.kb_live.stop()
            self._kb_mode = None

    def _sync_keyboard(self):
        """Liga, desliga ou troca de motor o teclado, conforme a escolha dele e a do gabinete."""
        case = self._case_mode()
        wants = self._keyboard_wants(case)
        shared = wants is not None and wants == case
        if case and shared != self._kb_shared:
            state = self.state
            self._set_rgb_mode(case, state.rgb_color, state.rgb_brightness)
        own = wants if self.state.kb_link and not shared else None
        if own == self._kb_mode:
            return
        with self._live_lock:
            self._stop_keyboard_live()
            if own and not self._closing.is_set():
                self.kb_live.start(own, brightness=self.state.keyboard.brightness,
                                   on_error=self._keyboard_failed)
                self._kb_mode = own

    def _keyboard_failed(self, error):
        log.warning("Modo vivo do teclado parou: %s", error)
        self._update(keyboard=replace(self.state.keyboard, off=True))
        self.report_error(error)
        self.submit(MenuAction("kb_sync"))

    def _keyboard_waiting(self, waiting):
        self._update(kb_waiting=waiting)
        self.on_state_changed()

    def _execute_keyboard(self, action):
        if action.kind == "kb_sync":
            self._sync_keyboard()
            return
        if action.kind != "kb_set":
            raise ValueError(action.kind)
        before = self.state.keyboard
        choice = before.changed(**action.value)
        if choice.mode in LIVE_RGB_MODE_KEYS and choice.mode not in dict(self.state.kb_live):
            raise OSError("Modo RGB indisponível")
        native = choice.mode in EFFECTS
        if not native:  # um efeito ainda a caminho não pode chegar por cima do modo vivo
            self._kb_sender.cancel()
        self._update(keyboard=choice)
        try:
            self._sync_keyboard()  # o modo vivo para antes de o efeito ir
        finally:
            if choice.off or native or before.off:  # religando, volta também o efeito de baixo
                self._kb_sender.send(ajazz_effects.packet(choice))
            elif choice.brightness != before.brightness:
                (self.kb_live if self._kb_mode else self.rgb_live).resend()
        try:
            self._kb_store.save(choice)
        except OSError as error:  # as luzes já mudaram; só a próxima abertura perde a escolha
            log.warning("Não foi possível guardar a escolha do teclado: %s", error)

    def _stop_live(self):
        """Para o motor dos modos vivos; o fechamento do app pode pedir o mesmo em outra thread."""
        with self._live_lock:
            self.rgb_live.stop()

    def _detect_live(self):
        """Quais modos vivos este PC pode oferecer agora, no gabinete e no teclado."""
        controller = self._controller()
        base = controller.modes if isinstance(controller, OWN_MODES) else RGB_MODES
        link = self._keyboard_link() if self._live_devices[1] else ""
        self._update(kb_link=link)
        if not (self._live_capable() if self.state.rgb_available else link):
            self._update(gpu_temp_available=False, cpu_temp_available=False, rgb_modes=base,
                         kb_live=())
            return
        gpu, cpu = self.rgb_live.detect_temp_availability()
        sensors = {"temp_gpu": gpu, "temp_cpu": cpu}  # sem sensor, o modo nem aparece
        live = tuple(m for m in LIVE_RGB_MODES if sensors.get(m[0], True))
        self._update(gpu_temp_available=gpu, cpu_temp_available=cpu, rgb_modes=base + live,
                     kb_live=live if link else ())
        if self.state.rgb_available:
            self._resume_live()

    def _resume_live(self):
        """Religa o modo vivo que estava em uso quando o app fechou."""
        if self._live_to_resume is None:
            return
        mode, brightness = self._live_to_resume
        if mode not in dict(self.state.rgb_modes):
            return  # o teclado, o sensor ou o OpenRGB ainda pode aparecer
        self._live_to_resume = None
        self._update(rgb_brightness=brightness)
        try:
            self._set_rgb_mode(mode, self.state.rgb_color, brightness)
        except OSError as error:
            self._live_failed(error)

    def _remember_live(self, mode=None, brightness=0):
        """Guarda o modo vivo em uso, ou esquece quando a escolha passa a ser outra."""
        try:
            if mode is None:
                self._live_choice.clear()
            else:
                self._live_choice.save(mode, brightness)
        except OSError as error:  # as luzes já mudaram; só a próxima abertura perde a escolha
            log.warning("Não foi possível guardar o modo das luzes: %s", error)

    def _live_failed(self, error):
        log.warning("Modo vivo de RGB parou: %s", error)
        with self._lock:  # o painel não pode continuar mostrando o modo como ligado
            if self._state.rgb_mode in LIVE_RGB_MODE_KEYS and not self._state.rgb_off:
                self._state = replace(self._state, rgb_off=True, last_rgb_label="Parado")
        self.report_error(error)
        if self.state.keyboard.mode != FOLLOW:  # o teclado podia estar no mesmo motor
            self.submit(MenuAction("kb_sync"))

    def _rgb_action(self, action):
        kind = action.kind
        if kind == "rgb_check":  # só reler quem controla as luzes
            if action.value != "sensors":
                return
            # Pedido pelo botão Atualizar: o controlador ou um sensor pode ter aparecido depois.
            if not self.state.rgb_available:
                kind = "capture_rgb_snapshot"
            else:
                self._detect_live()
                return
        if kind == "rgb_take_over":
            self.rgb.take_over()
            return
        if kind == "capture_rgb_snapshot":
            self._stop_live()
            self._update(gpu_temp_available=False, cpu_temp_available=False)
            try:
                checker = getattr(self.rgb, "is_available", None)
                found = not callable(checker) or checker()
                if found:
                    self.rgb.capture_snapshot_if_needed()
            except OSError as error:
                log.info("Luzes do gabinete indisponíveis: %s", error)
                found = False
            self._update(rgb_available=bool(found))
            if found and isinstance(self._controller(), OWN_MODES):
                self._resume(self._controller())
            self._detect_live()
            return
        state = self.state
        if kind in ("rgb_off", "rgb_on", "rgb_restore", "rgb_brightness", "rgb_mode", "rgb_color"):
            self._live_to_resume = None  # quem mexeu nas luzes agora vale mais que a última vez
        if kind == "rgb_ambilight_zone":
            zone = action.value
            if not isinstance(zone, str) or zone not in AMBILIGHT_ZONE_KEYS:
                raise ValueError("Zona do Ambilight inválida")
            store = self.rgb_live.config_store
            store.save(replace(store.load(), ambilight_zone=zone))
            for engine in (self.rgb_live, self.kb_live):
                engine.set_ambilight_zone(zone)
            if self._lights is not None:
                self._lights = replace(self._lights, ambilight_zone=zone)
            self._update(ambilight_zone=zone)
        elif kind == "rgb_apply_config":
            config = action.value
            if not isinstance(config, RgbLiveConfig):
                raise ValueError("Configuração RGB inválida")
            previous, self._lights = self._lights, None  # volta só quando tudo der certo
            self.rgb_live.config_store.save(config)
            if previous is None or config.look != previous.look:
                for engine in (self.rgb_live, self.kb_live):
                    engine.set_ambilight_look(config.look)
                # Só a aparência mudou: o motor a lê no quadro seguinte, sem reiniciar o modo.
                if previous is not None and config == replace(
                        previous, ambilight_intensity=config.ambilight_intensity,
                        ambilight_saturation=config.ambilight_saturation,
                        ambilight_smoothness=config.ambilight_smoothness):
                    self._lights = config
                    return
            # A zona escolhida antes no painel fica na memória do motor e venceria a gravada.
            for engine in (self.rgb_live, self.kb_live):
                engine.set_ambilight_zone(config.ambilight_zone)
            with self._live_lock:
                self._stop_keyboard_live()  # volta no fim, já lendo os ajustes novos
            self._update(ambilight_zone=config.ambilight_zone)
            # A running live mode only reads the file when its thread starts.
            running = not state.rgb_off and state.rgb_mode in LIVE_RGB_MODE_KEYS
            devices = config.use_openrgb, config.use_ajazz
            if devices != self._live_devices:  # muda quem controla e o que é oferecido
                self._live_devices = devices
                self._rgb_action(MenuAction("capture_rgb_snapshot"))
                if running and not (self.state.rgb_available
                                    and state.rgb_mode in dict(self.state.rgb_modes)):
                    running = False
                    if self.state.rgb_mode == state.rgb_mode:
                        self._update(rgb_off=True, last_rgb_label="Parado")
            if running:
                self._set_rgb_mode(state.rgb_mode, state.rgb_color, state.rgb_brightness)
            self._lights = config
        elif kind == "rgb_off":
            self._stop_live()
            self.rgb.turn_off()
            self._update(rgb_off=True, last_rgb_label="Desligado")
            self._remember_live()
        elif kind == "rgb_on":
            self._set_rgb_mode(state.rgb_mode or "static", state.rgb_color, state.rgb_brightness)
        elif kind == "rgb_restore":
            self._stop_live()
            if not self.rgb.restore_default(brightness=state.rgb_brightness):
                raise OSError("Padrão RGB indisponível")
            self._update(rgb_mode="default", rgb_off=False, last_rgb_label=dict(state.rgb_modes)["default"])
            self._remember_live()
        elif kind == "rgb_brightness":
            level = action.value
            if type(level) is not int or level not in dict(RGB_BRIGHTNESS_LEVELS).values():
                raise ValueError(f"Brilho RGB inválido: {level}")
            self._update(rgb_brightness=level)
            if not state.rgb_off and state.rgb_mode in LIVE_RGB_MODE_KEYS:
                self.rgb_live.set_brightness(level)
                self._remember_live(state.rgb_mode, level)
            elif not state.rgb_off and state.rgb_mode:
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

    def _resume(self, controller):
        """Modos do AURA ou do OpenRGB e, no AURA, a última escolha, que a placa esquece."""
        # Sem escolha anterior o modo fica vazio: não há como saber o efeito atual.
        self._update(rgb_modes=controller.modes, rgb_color_modes=controller.color_modes,
                     rgb_dims_every_mode=controller.dims_every_mode, rgb_mode="")
        choice = controller.resume()
        if choice is not None:
            self._update(rgb_mode=choice.mode, rgb_color=choice.color,
                         rgb_brightness=choice.brightness, rgb_off=choice.off)

    def _set_rgb_mode(self, mode, color, brightness):
        if mode in LIVE_RGB_MODE_KEYS:
            state = self.state
            if not state.rgb_available or mode not in dict(state.rgb_modes):
                raise OSError("Modo RGB indisponível")
            with self._live_lock:
                if self._closing.is_set():
                    return
                # Com o mesmo modo nos dois, um motor só: a tela não pode ser capturada duas vezes.
                self._kb_shared = self._keyboard_wants(mode) == mode
                if self._kb_shared:
                    self._stop_keyboard_live()
                self.rgb_live.start(mode, brightness=brightness, on_error=self._live_failed)
                self._update(rgb_mode=mode, rgb_off=False, last_rgb_label=dict(LIVE_RGB_MODES)[mode])
            self._remember_live(mode, brightness)
            return
        label = dict(self.state.rgb_modes).get(mode)
        if label is None:
            raise ValueError(f"Modo RGB inválido: {mode}")
        if mode in self.state.rgb_color_modes:
            if not (isinstance(color, tuple) and len(color) == 3
                    and all(type(c) is int and 0 <= c <= 255 for c in color)):
                raise ValueError(f"Cor RGB inválida: {color}")
            label = next((name for name, rgb in RGB_PRESETS if rgb == color), "Cor própria")
        self._stop_live()
        applied = self.rgb.set_mode(mode, color, brightness)
        if mode == "default" and not applied:
            raise OSError("Padrão RGB indisponível")
        self._update(rgb_mode=mode, rgb_color=color, rgb_off=False, last_rgb_label=label)
        self._remember_live()


def set_app_user_model_id(app_id: str = APP_USER_MODEL_ID) -> None:
    try:
        shell = ct.WinDLL("shell32", winmode=0x800)
        set_id = bind(shell.SetCurrentProcessExplicitAppUserModelID, w.LONG, w.LPCWSTR)
        set_id(app_id)
    except (AttributeError, OSError):
        pass


def _parse_channel_counts(parser, text, example):
    counts = {}
    for pair in text.split(","):
        if not re.fullmatch(r"[1-4]:[1-9][0-9]{0,2}", pair):
            parser.error(f"Informe canal:LEDs separados por vírgula, ex. {example}")
        ch, count = map(int, pair.split(":"))
        if ch in counts:
            parser.error(f"Canal repetido: {ch}")
        counts[ch] = count
    return counts


def main(argv=None):
    parser = argparse.ArgumentParser(description=f"{APP_NAME} — bandeja do Windows")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--list-monitors", action="store_true", help="listar monitores e brilho DDC/CI")
    group.add_argument("--probe-rgb", action="store_true", help="ler registradores MS-ARGB")
    group.add_argument("--probe-rgb-channels", action="store_true", help="acender cada canal por 2 s")
    group.add_argument("--set-rgb-leds", metavar="1:64,2:128",
                       help="salvar quantidade de LEDs por canal nos modos vivos")
    group.add_argument("--set-rgb-channels", metavar="1,2", help="salvar canais ativos dos modos vivos")
    group.add_argument("--set-rgb-strip", metavar="1:26", help="salvar LEDs físicos ativos por canal")
    group.add_argument("--set-rgb-reverse", choices=("on", "off"),
                       help="inverter sentido da fita LED nos modos vivos")
    group.add_argument("--set-ambilight-reverse", choices=("on", "off"),
                       help="inverter sentido da fita no Ambilight")
    group.add_argument("--set-telemetry-reverse", choices=("on", "off"),
                       help="inverter sentido da fita no modo Corrida")
    group.add_argument("--set-telemetry-port", metavar="5300", help="salvar porta UDP do modo Corrida")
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
        elif args.probe_rgb_channels:
            probe_channels(RgbController(), on_channel=lambda n: print(f"Canal {n} ativo", flush=True))
            print("Salve os canais que acenderam com --set-rgb-channels 1,2 (exemplo)")
        elif args.set_rgb_channels is not None:
            try:
                channels = [int(n) for n in args.set_rgb_channels.split(",")]
                selected_channels(channels)
            except ValueError:
                parser.error("Informe canais de 1 a 4 separados por vírgula")
            store = RgbConfigStore()
            config = replace(store.load(), active_channels=channels)
            store.save(config)
            print("Canais salvos:", ",".join(map(str, config.active_channels)))
        elif args.set_rgb_leds is not None:
            counts = _parse_channel_counts(parser, args.set_rgb_leds, "1:64,2:128")
            store = RgbConfigStore()
            try:
                config = replace(store.load(), channel_led_counts=counts)
            except ValueError as error:
                parser.error(str(error))
            store.save(config)
            print("LEDs salvos:", ",".join(f"{ch}:{n}" for ch, n in config.channel_led_counts.items()))
        elif args.set_rgb_strip is not None:
            counts = _parse_channel_counts(parser, args.set_rgb_strip, "1:26")
            store = RgbConfigStore()
            try:
                config = replace(store.load(), channel_physical_leds=counts)
            except ValueError as error:
                parser.error(str(error))
            store.save(config)
            print("LEDs físicos salvos:", ",".join(f"{ch}:{n}" for ch, n in config.channel_physical_leds.items()))
        elif args.set_rgb_reverse is not None:
            store = RgbConfigStore()
            reverse = args.set_rgb_reverse == "on"
            store.save(replace(store.load(), ambilight_reverse=reverse, telemetry_reverse=reverse))
            print("Fita invertida:", "sim" if reverse else "não")
        elif args.set_ambilight_reverse is not None:
            store = RgbConfigStore()
            reverse = args.set_ambilight_reverse == "on"
            store.save(replace(store.load(), ambilight_reverse=reverse))
            print("Fita invertida no Ambilight:", "sim" if reverse else "não")
        elif args.set_telemetry_reverse is not None:
            store = RgbConfigStore()
            reverse = args.set_telemetry_reverse == "on"
            store.save(replace(store.load(), telemetry_reverse=reverse))
            print("Fita invertida no modo Corrida:", "sim" if reverse else "não")
        elif args.set_telemetry_port is not None:
            if not re.fullmatch(r"[0-9]{4,5}", args.set_telemetry_port):
                parser.error("Informe a porta UDP entre 1024 e 65535")
            store = RgbConfigStore()
            try:
                config = replace(store.load(), telemetry_port=int(args.set_telemetry_port))
            except ValueError as error:
                parser.error(str(error))
            store.save(config)
            print("Porta UDP salva:", config.telemetry_port)
        elif args.probe_rgb:
            print(json.dumps(RgbController().probe(), indent=2))
        elif args.probe_batteries:
            batteries = BatteryManager()
            mchose = batteries.mchose_reader.read_battery()
            aula = batteries.aula_reader.read_battery()
            bluetooth = batteries.bt_reader.list_connected()
            xenta = batteries.xenta_monitor.probe()
            from .battery_unified import read_ak820  # import tardio: só este diagnóstico usa

            print(json.dumps({
                "mchose": asdict(mchose) if mchose else None,
                "xenta": [asdict(reading) for reading in xenta],
                "aula": asdict(aula) if aula else None,
                "bluetooth": [asdict(reading) for reading in bluetooth],
                "dualsense": [
                    asdict(reading) for reading in batteries.controller_reader.list_connected()
                ],
                "ak820": [asdict(device) for device in read_ak820()],
            }, indent=2))
        else:
            from .unified import run_unified  # import tardio: os diagnósticos não precisam do Qt

            return run_unified()
    except OSError as error:
        if sys.stderr:
            print(error, file=sys.stderr)
        return 1
    return 0
