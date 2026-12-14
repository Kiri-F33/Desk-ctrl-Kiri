"""Passive battery status reports from the Xenta wireless receiver."""

from dataclasses import replace
from math import ceil
from threading import Event, Lock, Thread
from time import monotonic

from .battery_common import BatteryReading
from .hid_battery import receiver_id
from .win32_hid import (INFINITE, Win32HidDevice, close_handle, create_manual_event,
                        enumerate_hid_collections, hid_paths, path_ids, set_event)


VID, PID = 0x1D57, 0xFA60
STATUS_USAGE_PAGE = 0x000A
ON_BATTERY, ON_POWER, CHARGING = 1, 2, 3
TENS_MODEL, FURY_MODEL = 0x10, 0x00
STALE_SECONDS, PROBE_WAIT_MS = 90.0, 5500
MODEL_NAMES = {
    0x55: "Attack Shark X11", 0x07: "Attack Shark X11 SE", 0xBE: "Attack Shark X11 Pro",
    0x02: "Attack Shark X8 SE", 0x06: "Attack Shark X8 Plus", 0x08: "Attack Shark X8 Pro",
    0x4E: "Attack Shark X3 Max", 0xE5: "Attack Shark V3 Pro", 0x24: "Attack Shark V6",
    0x10: "Attack Shark X6 / R1", 0x47: "IO Nova SE", 0x00: "ARDOR GAMING Fury V2",
}
GENERIC_NAME = "Mouse 2.4G"


def decode_xenta_frame(frame: bytes, product: str = "") -> tuple[int, str, int] | None:
    if len(frame) < 5 or frame[0] != 3:
        return None
    model, marker, status, level = frame[1:5]
    if model == FURY_MODEL and marker == 0x40 and status >= 0x10:
        percent = {1: 25, 3: 50, 7: 75, 15: 100}.get(status >> 4)
        return (percent, "battery", model) if percent is not None else None
    if marker not in (0x40, 0x41) or level > 100:
        return None
    if level <= 10 and (model == TENS_MODEL or product.strip().casefold() == "ms420ds"):
        level *= 10
    state = {ON_BATTERY: "battery", ON_POWER: "full", CHARGING: "charging"}.get(status, "battery")
    return level, state, model


class XentaSpikeFilter:
    def __init__(self):
        self.last_unconfirmed = None
        self.last_confirmed = None

    def feed(self, percent: int, state: str, model: int) -> tuple[int, str, int] | None:
        pair = (percent, state)
        if pair == (100, "battery") and pair not in (self.last_unconfirmed, self.last_confirmed):
            self.last_unconfirmed = pair
            return None
        self.last_unconfirmed = None
        self.last_confirmed = pair
        return percent, state, model


class XentaPassiveMonitor:
    """Escuta um receptor."""

    def __init__(self, enumerator=enumerate_hid_collections, device_opener=Win32HidDevice, key="xenta"):
        self.key = key
        self.enumerator = enumerator
        self.open_device = getattr(device_opener, "open", device_opener)
        self._lock = Lock()
        self._stopping = Event()
        self._rescan = Event()
        self._thread = None
        self._stop_handle = None
        self._reading = None
        self._last_seen = None

    def _select(self):
        return min(
            (c for c in self.enumerator(VID, PID) if (c.vid, c.pid) == (VID, PID)
             and (c.usage_page == STATUS_USAGE_PAGE or c.usage_page >= 0xFF00)
             and c.input_len >= 5),
            key=lambda c: c.usage_page != STATUS_USAGE_PAGE,
            default=None,
        )

    def start(self, on_update):
        if self._thread is not None:
            return
        self._stopping.clear()
        with self._lock:
            self._reading = self._last_seen = None
        try:
            self._stop_handle = create_manual_event()
        except OSError:
            return
        self._thread = Thread(target=self._listen, args=(on_update,), daemon=True, name="desk-ctrl-xenta")
        try:
            self._thread.start()
        except RuntimeError:
            self.stop()
            raise

    def stop(self):
        if self._thread is None:
            return
        self._stopping.set()
        self._rescan.set()
        set_event(self._stop_handle)
        if self._thread.ident is not None:
            self._thread.join()
        close_handle(self._stop_handle)
        self._thread = self._stop_handle = None

    def _make_reading(self, percent=None, state="waiting", model=None):
        return BatteryReading(self.key, MODEL_NAMES.get(model, GENERIC_NAME), percent,
                              state, percent is not None, "xenta")

    def rescan(self):
        """Procura o receptor de novo, se ele não estava sendo ouvido."""
        self._rescan.set()

    def _listen(self, on_update):
        while not self._stopping.is_set():
            self._rescan.clear()
            try:
                self._listen_once(on_update)
            except OSError:
                pass  # receptor tirado ou ocupado: tenta de novo no próximo aviso
            if not self._stopping.is_set():
                self._rescan.wait()

    def _listen_once(self, on_update):
        spike_filter = XentaSpikeFilter()
        collection = self._select()
        if self._stopping.is_set():
            return
        with self._lock:
            known = self._reading is not None
            if collection is None:
                self._reading = self._last_seen = None
            elif not known:
                self._reading = self._make_reading()
        if known != (collection is not None):
            on_update()
        if collection is None:
            return
        with self.open_device(collection.path, write=False) as device:
            while not self._stopping.is_set():
                frame = device.read(collection.input_len, INFINITE, stop_event=self._stop_handle)
                if not frame:
                    break
                decoded = decode_xenta_frame(frame, collection.product)
                if decoded is not None and (confirmed := spike_filter.feed(*decoded)) is not None:
                    reading = self._make_reading(*confirmed)
                    with self._lock:
                        now = monotonic()
                        changed = (reading != self._reading or self._last_seen is None
                                   or now - self._last_seen > STALE_SECONDS)
                        self._reading, self._last_seen = reading, now
                    if changed:
                        on_update()

    def current_reading(self, now=None) -> BatteryReading | None:
        with self._lock:
            reading, last_seen = self._reading, self._last_seen
        now = monotonic() if now is None else now
        if last_seen is not None and now - last_seen > STALE_SECONDS:
            return BatteryReading(reading.key, reading.name, reading.percent, "standby", False, reading.source)
        return reading

    def probe(self, timeout_ms: int = PROBE_WAIT_MS) -> BatteryReading | None:
        try:
            collection = self._select()
        except OSError:
            return None
        if collection is None:
            return None
        spike_filter = XentaSpikeFilter()
        try:
            with self.open_device(collection.path, write=False) as device:
                deadline = monotonic() + timeout_ms / 1000
                while (remaining := deadline - monotonic()) > 0:
                    frame = device.read(collection.input_len, ceil(remaining * 1000))
                    if not frame:
                        break
                    decoded = decode_xenta_frame(frame, collection.product)
                    if decoded is not None and (confirmed := spike_filter.feed(*decoded)) is not None:
                        return self._make_reading(*confirmed)
        except OSError:
            return self._make_reading(state="disconnected")
        return self._make_reading()


def attached_receivers() -> frozenset[str]:
    """Caminhos dos receptores ligados agora, sem abrir nenhum."""
    return frozenset(path for path in hid_paths() if path_ids(path) == (VID, PID))


class XentaReceivers:
    """Um `XentaPassiveMonitor` por receptor: cada mouse tem o seu, mesmo com modelos iguais.

    Os receptores não têm número de série, então quem separa um do outro é a porta USB.
    """

    def __init__(self, enumerator=enumerate_hid_collections, device_opener=Win32HidDevice,
                 attached=attached_receivers, identify=receiver_id):
        self.enumerator, self.device_opener = enumerator, device_opener
        self.attached, self.identify = attached, identify
        self._sync_lock = Lock()  # nunca segurada por quem só lê: os avisos chegam de outras threads
        self._monitors = {}  # chave -> (caminho, monitor); trocado inteiro, nunca alterado
        self._attached = None
        self._on_update = None

    def start(self, on_update):
        with self._sync_lock:
            if self._on_update is not None:
                return
            self._on_update = on_update
            self._sync()

    def stop(self):
        with self._sync_lock:
            self._on_update = self._attached = None
            monitors, self._monitors = self._monitors, {}
            for _path, monitor in monitors.values():
                monitor.stop()

    def rescan(self):
        """Nota receptor posto ou tirado e volta a ouvir quem tinha falhado."""
        with self._sync_lock:
            if self._on_update is not None:
                self._sync()

    def _channels(self):
        """Chave -> canal de bateria de cada receptor."""
        groups = {}
        for collection in self.enumerator(VID, PID):
            groups.setdefault(self.identify(collection.path), []).append(collection)
        chosen = {key: XentaPassiveMonitor(lambda *_, found=found: found)._select()
                  for key, found in groups.items()}
        return {key: chosen[key] for key in sorted(chosen) if chosen[key] is not None}

    def _sync(self):
        try:
            attached = self.attached()
            if attached == self._attached:
                for _path, monitor in self._monitors.values():
                    monitor.rescan()
                return
            channels = self._channels()
        except OSError:
            return  # tenta de novo no próximo aviso
        old, new = self._monitors, {}
        started = []
        for key, channel in channels.items():
            if key in old and old[key][0] == channel.path:
                new[key] = old[key]
                new[key][1].rescan()
                continue
            monitor = XentaPassiveMonitor(lambda *_, channel=channel: [channel], self.device_opener, key)
            new[key] = (channel.path, monitor)
            started.append(monitor)
        self._monitors, self._attached = new, attached
        for key, entry in old.items():
            if new.get(key) is not entry:
                entry[1].stop()
        for monitor in started:
            monitor.start(self._on_update)
        if old.keys() - new.keys():
            self._on_update()

    def current_readings(self) -> tuple[BatteryReading, ...]:
        """Uma leitura por receptor; modelos repetidos ganham número."""
        readings, seen = [], {}
        for _path, monitor in self._monitors.values():
            reading = monitor.current_reading()
            if reading is None:
                continue
            number = seen[reading.name] = seen.get(reading.name, 0) + 1
            readings.append(reading if number == 1 else replace(reading, name=f"{reading.name} {number}"))
        return tuple(readings)

    def probe(self) -> list[BatteryReading]:
        """Diagnóstico: espera um aviso de cada receptor, um de cada vez."""
        monitors = [XentaPassiveMonitor(lambda *_, c=channel: [c], self.device_opener, key)
                    for key, channel in self._channels().items()]
        return [reading for monitor in monitors if (reading := monitor.probe()) is not None]
