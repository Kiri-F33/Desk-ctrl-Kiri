"""O que muda o brilho sem o painel: horários, inatividade, atalhos e reaplicação.

Decide na thread da interface e só envia pedidos ao serviço; quem fala com o monitor é ele.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import datetime, timedelta

from PySide6.QtCore import QObject, Qt, QTimer, Signal

from desk_ctrl.display_service import known_key
from desk_ctrl.display_settings import (
    ALL_MONITORS,
    SDR_LEVEL,
    UPDATE_INTERVAL_MS,
    VCP_BRIGHTNESS,
    DisplaySettings,
    Hotkey,
    ScheduleItem,
    feature_label,
    load_known_levels,
    save_known_levels,
)
from desk_ctrl.tray import MenuAction
from desk_ctrl.win_events import SystemQueries, parse_keys

SCHEDULE_TICK_MS = 10_000
WATCH_TICK_MS = 1_000
SAVE_KNOWN_MS = 3_000
# Um monitor pode levar dezenas de segundos para responder depois de acordar.
RESTORE_MS = (2_000, 3_000, 5_000, 8_000, 12_000, 15_000)
SOFT, SDR = "soft:", "sdr:"  # ver `known_key`


def sun_times(day: datetime, latitude: float, longitude: float) -> dict[str, datetime]:
    """Horários do sol no dia de `day` (com fuso), pela fórmula do almanaque da NOAA.

    Perto dos polos pode faltar amanhecer ou pôr do sol: aí a chave não aparece.
    """
    noon_utc = day.replace(hour=12, minute=0, second=0, microsecond=0)
    gamma = 2 * math.pi / 365 * (day.timetuple().tm_yday - 1)
    equation = 229.18 * (
        0.000075 + 0.001868 * math.cos(gamma) - 0.032077 * math.sin(gamma)
        - 0.014615 * math.cos(2 * gamma) - 0.040849 * math.sin(2 * gamma)
    )  # fmt: skip
    declination = (
        0.006918 - 0.399912 * math.cos(gamma) + 0.070257 * math.sin(gamma)
        - 0.006758 * math.cos(2 * gamma) + 0.000907 * math.sin(2 * gamma)
        - 0.002697 * math.cos(3 * gamma) + 0.00148 * math.sin(3 * gamma)
    )  # fmt: skip
    offset = (day.utcoffset() or timedelta()).total_seconds() / 60
    noon_minutes = 720 - 4 * longitude - equation + offset
    midnight = noon_utc.replace(hour=0)
    times = {"noon": midnight + timedelta(minutes=noon_minutes)}
    lat = math.radians(latitude)
    for zenith, morning, evening in ((90.833, "sunrise", "sunset"), (96.0, "dawn", "dusk")):
        divisor = math.cos(lat) * math.cos(declination)
        if abs(divisor) < 1e-9:
            continue
        cosine = math.cos(math.radians(zenith)) / divisor - math.tan(lat) * math.tan(declination)
        if abs(cosine) > 1:
            continue
        half = timedelta(minutes=4 * math.degrees(math.acos(cosine)))
        times[morning], times[evening] = times["noon"] - half, times["noon"] + half
    return times


def event_minutes(item: ScheduleItem, now: datetime, settings: DisplaySettings) -> float | None:
    """Minuto do dia em que o horário dispara; None se o sol não faz isso hoje."""
    if not item.sun:
        hour, minute = item.time.split(":")
        return int(hour) * 60 + int(minute)
    if not (settings.latitude or settings.longitude):  # posição ainda não preenchida
        return None
    moment = sun_times(now, settings.latitude, settings.longitude).get(item.sun)
    return None if moment is None else (moment.hour * 60 + moment.minute + moment.second / 60)


def neighbours(settings: DisplaySettings, now: datetime):
    """(evento atual, próximo, fração entre eles, dia do disparo atual); None sem horários."""
    events = sorted(
        (
            (minutes, index)
            for index, item in enumerate(settings.schedule)
            if (minutes := event_minutes(item, now, settings)) is not None
        ),
    )
    if not events:
        return None
    minute = now.hour * 60 + now.minute + now.second / 60
    past = [e for e in events if e[0] <= minute]
    current = past[-1] if past else events[-1]  # antes do primeiro, vale o último de ontem
    following = next((e for e in events if e[0] > minute), events[0])
    span = (following[0] - current[0]) % 1440 or 1440
    fraction = ((minute - current[0]) % 1440) / span
    day = now.date() if past else now.date() - timedelta(days=1)
    return settings.schedule[current[1]], settings.schedule[following[1]], fraction, day


def event_marker(found) -> tuple | None:
    """Identifica um disparo: o mesmo horário conta de novo no dia seguinte."""
    return None if found is None else (found[0], found[3])


def hotkey_text(hotkey: Hotkey) -> str:
    return "Brilho" if hotkey.target == VCP_BRIGHTNESS else feature_label(hotkey.target)


class Automation(QObject):
    overlay = Signal(str, int)  # texto, valor (0 a 100)
    link_broken = Signal()  # um atalho mexeu num monitor só
    hotkeys_refused = Signal(list)

    def __init__(
        self,
        service,
        settings: Callable[[], DisplaySettings],
        window=None,
        queries=None,
        clock: Callable[[], datetime] = lambda: datetime.now().astimezone(),
        load_known: Callable[[], dict[str, int]] = load_known_levels,
        save_known: Callable[[dict[str, int]], None] = save_known_levels,
    ) -> None:
        super().__init__()
        self._service = service
        self._settings = settings
        self._window = window
        self._queries = queries if queries is not None else SystemQueries()
        self._clock = clock
        self._save_known = save_known
        self.known = load_known()
        self._started = False
        self._ready = False  # já chegou a primeira lista de monitores
        self._pending: dict[str, int] = {}  # monitor -> brilho pedido e ainda não enviado
        self._recent: dict[str, int] = {}  # último pedido, até o serviço confirmar
        self._cycle: dict[int, int] = {}
        self._refused: list[str] = []  # atalhos que o Windows recusou, já avisados
        self._hotkeys_suspended = False
        self._last_event: object = None
        self._last_animated: tuple | None = None
        self.schedule_paused = False
        self.idle_paused = False
        self.dimmed: dict[str, int] | None = None  # brilho de antes da inatividade
        self._dim_keys: dict[str, str] = {}  # monitor escurecido -> nome dele em `known`
        # Brilho a devolver, até o monitor confirmar. Enquanto isso, o que ele responde não vale
        # como escolha da pessoa: senão o brilho errado viraria o "último brilho".
        self._restoring: dict[str, int] = {}
        self._restore_tries = 0
        self._restore_sent = False  # tentativa a caminho do monitor
        self._restore_count = 0  # tentativas que o serviço já terminou
        self._settled: dict[str, int] = {}  # o que o monitor respondeu ao confirmar
        self._seen: set[str] = set()  # quem já respondeu desde que o app abriu
        service.on_level_request = self._on_level_request

        self._flush_timer = self._single(UPDATE_INTERVAL_MS, self._flush)
        self._known_timer = self._single(SAVE_KNOWN_MS, self._write_known)
        self._event_timer = self._single(0, self._after_event)
        self._restore_timer = self._single(RESTORE_MS[0], self._try_restore)
        self._schedule_timer = QTimer(self)
        self._schedule_timer.setInterval(SCHEDULE_TICK_MS)
        self._schedule_timer.timeout.connect(self.check_schedule)
        self._watch_timer = QTimer(self)
        self._watch_timer.setInterval(WATCH_TICK_MS)
        self._watch_timer.timeout.connect(self._watch)
        if window is not None:
            # Na fila: o aviso chega dentro de uma mensagem do Windows, não é hora de trabalhar.
            queued = Qt.ConnectionType.QueuedConnection
            window.hotkey.connect(self.on_hotkey, queued)
            window.resumed.connect(self.on_system_event, queued)
            window.displays_changed.connect(self.on_system_event, queued)
            window.lock_changed.connect(self.on_lock, queued)

    def _single(self, interval: int, slot) -> QTimer:
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(interval)
        timer.timeout.connect(slot)
        return timer

    # -- ciclo de vida --

    def start(self) -> None:
        self._started = True
        if self._window is not None:
            self._window.start()
        self.settings_changed()

    def stop(self) -> None:
        self._started = False
        for timer in (self._flush_timer, self._event_timer, self._schedule_timer,
                      self._watch_timer, self._restore_timer):  # fmt: skip
            timer.stop()
        if self._known_timer.isActive():
            self._known_timer.stop()
            self._write_known()
        if self._window is not None:
            self._window.stop()

    def settings_changed(self) -> None:
        if not self._started:
            return
        settings = self._settings()
        if self._window is not None:
            self._register_hotkeys()
        self._cycle.clear()
        self._last_animated = None
        if not settings.disable_on_lock:
            self._service.locked = False
        if not settings.idle_enabled:
            self._wake()
        if settings.schedule_enabled and settings.schedule:
            if self._ready:
                self._last_event = event_marker(
                    neighbours(settings, self._clock())
                )  # editar não dispara na hora
            self._schedule_timer.start()
        else:
            self._schedule_timer.stop()
        if settings.idle_enabled:
            self._watch_timer.start()
        else:
            self._watch_timer.stop()

    def _register_hotkeys(self) -> None:
        if self._hotkeys_suspended:
            return
        refused = self._window.set_hotkeys([h.keys for h in self._unique_keys(self._settings())])
        if new := [keys for keys in refused if keys not in self._refused]:
            self.hotkeys_refused.emit(new)  # cada mudança grava: não repetir o mesmo aviso
        self._refused = refused

    def suspend_hotkeys(self, suspended: bool) -> None:
        """Escolhendo teclas nas Configurações: um atalho que já existe não pode disparar."""
        if suspended == self._hotkeys_suspended or self._window is None or not self._started:
            return
        self._hotkeys_suspended = suspended
        if suspended:
            self._window.set_hotkeys(())
        else:
            self._register_hotkeys()

    @staticmethod
    def _unique_keys(settings: DisplaySettings) -> list[Hotkey]:
        """Um representante por combinação: a mesma tecla pode ter várias ações."""
        seen: dict[str, Hotkey] = {}
        for hotkey in settings.hotkeys:
            if parse_keys(hotkey.keys):  # incompleto: a janela de Configurações avisa
                seen.setdefault(hotkey.keys, hotkey)
        return list(seen.values())

    # -- estado dos monitores --

    def _monitors(self):
        return self._service.state.monitors

    def on_state(self) -> None:
        """Estado novo do serviço: guarda o brilho conhecido e faz os ajustes de partida."""
        state = self._service.state
        if not state.applying_brightness and not self._pending:
            self._recent.clear()
        current = {known_key(m): m.brightness for m in state.monitors}
        self._forget_sdr({SDR + key for key in current})
        if state.restored[0] != self._restore_count:
            self._after_restore(state.restored, current)
        if not current:
            return
        self._seen |= current.keys()
        if not self._ready:
            self._ready = True
            self._on_first_monitors()
            return
        if self.dimmed is None and not state.applying_brightness:
            self._hold_missing(current)
            levels = dict(self.known)
            for key, level in current.items():
                if key not in self._restoring and self._settled.get(key) != level:
                    self._settled.pop(key, None)
                    levels[key] = level
            if levels != self.known:
                self.known = levels
                self._known_timer.start()

    def _forget_sdr(self, answered: set[str]) -> None:
        """O monitor respondeu: o SDR guardado enquanto ele estava mudo não vale mais."""
        self._seen -= answered
        self._restoring = {k: v for k, v in self._restoring.items() if k not in answered}
        if answered & self.known.keys():
            self.known = {k: v for k, v in self.known.items() if k not in answered}
            self._known_timer.start()

    # -- devolver o brilho de antes --

    def _restore(self, levels: dict[str, int]) -> None:
        """Insiste até cada monitor confirmar o brilho pedido (nomes como os de `known`)."""
        self._restoring.update(levels)
        self._restore_tries = 0
        if self._restoring:
            self._restore_timer.start(RESTORE_MS[0])

    def _hold_known(self) -> None:
        """Daqui até confirmar, vale o último brilho e não o que o monitor responder."""
        seen = {key: level for key, level in self.known.items() if key in self._seen}
        self._restoring = {**seen, **self._restoring}

    def _hold_missing(self, current: dict[str, int]) -> None:
        """Quem sumiu recebe o brilho de volta quando reaparecer, mesmo sem aviso do Windows."""
        if self._settings().auto_apply:
            for key in self._seen - current.keys():
                if not key.startswith(SOFT) and key in self.known:
                    self._restoring.setdefault(key, self.known[key])
        idle = not self._restore_sent and not self._restore_timer.isActive()
        if idle and not self._event_timer.isActive() and self._restoring.keys() & current.keys():
            self._restore({})

    def _try_restore(self) -> None:
        self._restore_timer.stop()
        if self.dimmed is not None or self._restore_sent or not self._restoring:
            return  # escurecido: quem devolve o brilho é o `_wake`
        if self._service.locked:  # o pedido seria descartado
            self._restore_timer.start(RESTORE_MS[0])
            return
        self._restore_tries += 1
        last = self._restore_tries >= len(RESTORE_MS)
        # Monitor mudo aparece como "por software". Escurecer a imagem dele agora somaria com o
        # brilho de verdade assim que ele respondesse: só na última tentativa.
        levels = {
            key: level for key, level in self._restoring.items()
            if last or not (key.startswith(SOFT) and key.removeprefix(SOFT) in self._restoring)
        }  # fmt: skip
        self._restore_sent = True
        self._service.submit(MenuAction("restore_known", levels))

    def _after_restore(self, restored: tuple, current: dict[str, int]) -> None:
        self._restore_count, confirmed = restored
        self._restore_sent = False
        for key, level in confirmed:
            if self._restoring.get(key) == level:
                del self._restoring[key]
                self._restoring.pop(SOFT + key, None)
                if key in current:
                    self._settled[key] = current[key]
                if self.known.get(key) != level:  # o brilho pedido veio de um horário
                    self.known = {**self.known, key: level}
                    self._known_timer.start()
        if not self._restoring or self._restore_timer.isActive():
            return
        if self._restore_tries < len(RESTORE_MS):
            self._restore_timer.start(RESTORE_MS[self._restore_tries])
            return
        # Quem responde e não obedece fica como está; quem não apareceu continua esperado.
        self._restoring = {k: v for k, v in self._restoring.items() if k not in current}

    def _on_level_request(self, action: MenuAction) -> None:
        """Pedido novo de brilho (painel, roda, atalho, horário) vale mais que o de antes."""
        if action.kind == "set_levels":
            devices = action.value[0]
        else:
            devices = [m.device_name for m in self._monitors()
                       if action.device_name in (None, m.device_name)]  # fmt: skip
        for m in self._monitors():
            if m.device_name in devices:
                self._restoring.pop(known_key(m), None)
                self._settled.pop(known_key(m), None)

    def _write_known(self) -> None:
        try:
            self._save_known(self.known)
        except OSError:
            pass  # sem gravar, só se perde o "último brilho" na próxima abertura

    def _on_first_monitors(self) -> None:
        settings = self._settings()
        if settings.schedule_enabled and settings.schedule:
            found = neighbours(settings, self._clock())
            self._last_event = event_marker(found)
            if settings.schedule_at_startup and found is not None:
                self._last_event = None
                self.check_schedule()
                return
        if settings.brightness_at_startup:
            self.apply_known(respect_skip=False)
            self._restore(self.known)  # ligando o PC, o monitor também pode demorar

    def apply_ids(self, levels: dict[str, int], speed: str = "instant") -> None:
        """Aplica brilho por id de monitor (só nos que estão ligados)."""
        by_device = {
            m.device_name: levels[m.monitor_id]
            for m in self._monitors()
            if m.monitor_id in levels and m.brightness != levels[m.monitor_id]
        }
        if by_device:
            self._service.submit(MenuAction("set_levels", (by_device, speed)))

    def apply_known(self, respect_skip: bool = True) -> None:
        settings = self._settings()
        self.apply_ids({
            m.monitor_id: self.known[known_key(m)] for m in self._monitors()
            if known_key(m) in self.known
            and not (m.kind == "soft" and m.monitor_id in self.known)  # só demorou a responder
            and not (respect_skip and settings.prefs(m.monitor_id).skip_reapply)
        })  # fmt: skip

    def _levels_of(self, item, individual: bool) -> dict[str, int]:
        """O brilho de cada monitor no horário, também dos que sumiram da lista (dormindo)."""
        ids = [m.monitor_id for m in self._monitors()]
        seen = {key.removeprefix(SDR) for key in self._seen if not key.startswith(SOFT)}
        ids += sorted(seen - set(ids))
        return {
            i: item.levels.get(i, item.brightness) if individual else item.brightness for i in ids
        }

    # -- horários --

    def check_schedule(self) -> None:
        settings = self._settings()
        if (not self._ready or self.schedule_paused or not settings.schedule_enabled
                or self._service.locked):  # fmt: skip
            return
        found = neighbours(settings, self._clock())
        if found is None:
            return
        current, following, fraction, _day = found
        levels = self._levels_of(current, settings.schedule_individual)
        if settings.schedule_animate:
            goal = self._levels_of(following, settings.schedule_individual)
            levels = {i: round(v + (goal[i] - v) * fraction) for i, v in levels.items()}
            marker = tuple(levels.items())
            if marker == self._last_animated:
                return
            self._last_animated = marker
            speed = "instant"
        else:
            if event_marker(found) == self._last_event:
                return
            speed = settings.schedule_speed
        self._last_event = event_marker(found)
        if self.dimmed is not None:  # parado: guarda para quando a pessoa voltar
            self.dimmed = levels
            return
        self._apply_schedule(levels, speed, insist=not settings.schedule_animate)

    def _apply_schedule(self, levels: dict[str, int], speed: str, insist: bool) -> None:
        """Envia o horário e, como ele dispara uma vez só, insiste até cada monitor confirmar.

        Com a animação, quem está acordado recebe o próximo passo logo: só se espera quem dorme.
        """
        monitors = self._monitors()
        answers = self.known.keys() | self._seen  # já responderam: em "soft", só estão dormindo
        mute = {m.monitor_id for m in monitors if m.kind == "soft" and m.monitor_id in answers}
        asleep = mute | (levels.keys() - {m.monitor_id for m in monitors})
        soft = {m.monitor_id for m in monitors if m.kind == "soft"} - mute  # sem DDC/CI mesmo
        self.apply_ids({i: level for i, level in levels.items() if i not in mute}, speed)
        # Sem DDC/CI e com o HDR ligado, o brilho é o SDR: ele é que confirma, e não o monitor.
        gone = {SDR + i for i in asleep - mute} & answers
        sdr = {m.monitor_id for m in monitors if m.kind == "sdr"}
        sdr |= {key.removeprefix(SDR) for key in gone}
        soft |= sdr - answers
        settings = self._settings()
        wanted = {
            i: level for i, level in levels.items()
            if (insist or i in asleep) and not settings.prefs(i).skip_reapply
        }  # fmt: skip
        by_sdr = {SDR + i: wanted[i] for i in sdr & wanted.keys()}
        wanted = {i: level for i, level in wanted.items() if i not in soft}
        if wanted or by_sdr:
            by_soft = {SOFT + i: wanted[i] for i in mute & wanted.keys()}
            self._restore({**wanted, **by_soft, **by_sdr})

    # -- inatividade --

    def _watch(self) -> None:
        if self._service.locked:
            return  # os pedidos seriam descartados: espera o desbloqueio
        settings = self._settings()
        if settings.idle_enabled:
            self._check_idle(settings)

    def _check_idle(self, settings: DisplaySettings) -> None:
        idle = self._queries.idle_seconds()
        if self.dimmed is not None:
            if idle < settings.idle_seconds:
                self._wake()
            return
        if self.idle_paused or not self._ready or idle < settings.idle_seconds:
            return
        if settings.idle_fullscreen_blocks and self._queries.fullscreen():
            return
        if settings.idle_media_blocks and self._queries.media_playing():
            return
        self._dim_keys = {m.monitor_id: known_key(m) for m in self._monitors()}
        before = {
            m.monitor_id: self._restoring.get(known_key(m), m.brightness) for m in self._monitors()
        }
        dim = {
            i: min(v, settings.idle_brightness) for i, v in before.items()
            if not settings.prefs(i).skip_reapply
        }  # fmt: skip
        self.dimmed = {i: before[i] for i in dim}
        self.apply_ids(dim, "very_fast")

    def _wake(self) -> None:
        if self.dimmed is not None and self._monitors():  # sem monitor, espera ele voltar
            levels, self.dimmed = self.dimmed, None
            by_key = {self._dim_keys.get(i, i): level for i, level in levels.items()}
            # Sem comparar com o estado: o escurecimento pode ainda estar a caminho do monitor.
            by_device = {m.device_name: by_key[known_key(m)] for m in self._monitors()
                         if known_key(m) in by_key}  # fmt: skip
            if by_device:
                self._service.submit(MenuAction("set_levels", (by_device, "instant")))
            self._restore(by_key)  # a tela pode estar apagada ainda: confere e insiste

    def set_idle_paused(self, paused: bool) -> None:
        self.idle_paused = paused
        if paused:
            self._wake()

    def set_schedule_paused(self, paused: bool) -> None:
        self.schedule_paused = paused
        if not paused:
            self._last_event = self._last_animated = None
            self.check_schedule()

    def may_show_overlay(self) -> bool:
        mode = self._settings().overlay
        return mode == "aggressive" or (mode == "safe" and not self._queries.fullscreen())

    # -- atalhos e roda do mouse --

    def on_hotkey(self, number: int) -> None:
        settings = self._settings()
        unique = self._unique_keys(settings)
        if not 0 <= number < len(unique):
            return
        for index, hotkey in enumerate(settings.hotkeys):
            if hotkey.keys == unique[number].keys:
                self._run(index, hotkey, settings)

    def _run(self, index: int, hotkey: Hotkey, settings: DisplaySettings) -> None:
        if hotkey.action == "off":
            self.turn_off()
            return
        devices = [
            m.device_name for m in self._monitors()
            if hotkey.monitor in (ALL_MONITORS, m.monitor_id)
        ]  # fmt: skip
        if not devices:
            return
        if hotkey.monitor != ALL_MONITORS and settings.hotkeys_break_link:
            self.link_broken.emit()
        value = hotkey.value
        if hotkey.action == "cycle":
            if not hotkey.values:
                return
            position = self._cycle.get(index, -1) + 1
            self._cycle[index] = position % len(hotkey.values)
            value = hotkey.values[self._cycle[index]]
        relative = hotkey.action == "offset"
        if hotkey.target == VCP_BRIGHTNESS:
            self.adjust(devices, value, relative)
            return
        kind = "step_feature" if relative else "set_feature"
        for device in devices:
            self._service.submit(MenuAction(kind, (hotkey.target, value), device))
        if not relative and hotkey.target in (0x12, 0x62, SDR_LEVEL):
            self.overlay.emit(hotkey_text(hotkey), value)

    def scroll(self, steps: int) -> None:
        """`steps`: dentes da roda, positivo para cima."""
        settings = self._settings()
        if settings.scroll_invert:
            steps = -steps
        self.adjust([m.device_name for m in self._monitors()], steps * settings.scroll_amount)

    def adjust(self, devices: list[str], value: int, relative: bool = True) -> None:
        """Muda o brilho somando pedidos rápidos, para o monitor não ficar para trás."""
        current = {m.device_name: m.brightness for m in self._monitors()}
        for device in devices:
            if device not in current:
                continue
            base = self._recent.get(device, current[device]) if relative else 0
            self._recent[device] = self._pending[device] = max(0, min(100, base + value))
        if self._pending:
            self.overlay.emit("Brilho", self._pending[next(reversed(self._pending))])
            if not self._flush_timer.isActive():  # o primeiro passo sai na hora
                self._flush()

    def _flush(self) -> None:
        levels, self._pending = self._pending, {}
        if levels:
            self._flush_timer.start()
            self._service.submit(MenuAction("set_levels", (levels, "instant")))

    def turn_off(self) -> None:
        action = self._settings().off_action
        self._service.submit(MenuAction("screens_off", "software" if action == "none" else action))

    # -- energia, troca de monitor e bloqueio --

    def on_system_event(self) -> None:
        settings = self._settings()
        if settings.auto_apply and self.dimmed is None:
            self._hold_known()
        if settings.auto_refresh or settings.auto_apply:
            self._event_timer.start(settings.event_delay_s * 1000)

    def _after_event(self) -> None:
        self._event_timer.stop()
        self._service.submit(MenuAction("refresh_monitors"))
        if self.dimmed is None and self._restoring:
            self._restore_tries = 0
            self._try_restore()

    def on_lock(self, locked: bool) -> None:
        if not self._settings().disable_on_lock:
            return
        self._service.locked = locked
        if not locked:
            self.on_system_event()
