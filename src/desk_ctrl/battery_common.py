"""Battery readings and coordination of passive and on-demand sources."""

from dataclasses import dataclass, replace
from threading import Lock
from time import monotonic

SILENT_GAP_S = 10.0  # quem dorme não responde, e cada tentativa segura a fila do brilho


@dataclass(frozen=True)
class BatteryReading:
    key: str
    name: str
    percent: int | None
    state: str
    connected: bool
    source: str
    low_at: int = 20  # daqui para baixo é "bateria baixa" (opção das Configurações)

    @property
    def low_battery(self) -> bool:
        return self.percent is not None and self.percent <= self.low_at and self.state == "battery"


def format_battery_label(reading: BatteryReading) -> str:
    status = {
        "charging": "Carregando", "full": "Cheio", "standby": "Standby",
        "waiting": "Aguardando...", "disconnected": "Desconectado",
    }.get(reading.state, "")
    if reading.percent is None:
        value = status
    else:
        value = f"{reading.percent}%"
        if status:
            value += f" ({status})"
    return f"{reading.name}: {value}"


class BatteryManager:
    def __init__(self, mchose_reader=None, xenta_monitor=None, aula_reader=None, bt_reader=None,
                 controller_reader=None):
        from .battery_aula import AulaBatteryReader
        from .battery_bt import BluetoothBatteryReader
        from .battery_dualsense import DualSenseBatteryReader
        from .battery_mchose import MchoseBatteryReader
        from .battery_xenta import XentaReceivers

        self.mchose_reader = MchoseBatteryReader() if mchose_reader is None else mchose_reader
        self.xenta_monitor = XentaReceivers() if xenta_monitor is None else xenta_monitor
        self.aula_reader = AulaBatteryReader() if aula_reader is None else aula_reader
        self.bt_reader = BluetoothBatteryReader() if bt_reader is None else bt_reader
        self.controller_reader = controller_reader or DualSenseBatteryReader()
        self._lock = Lock()
        self._last_percents: dict[str, int] = {}
        self._mchose = None
        self._aula = None
        self._bluetooth = ()
        self._asked_at = {"_mchose": float("-inf"), "_aula": float("-inf")}

    def start(self, on_passive_update):
        self.xenta_monitor.start(on_passive_update)

    def stop(self):
        self.xenta_monitor.stop()

    def _apply_cached_percent(self, reading: BatteryReading | None) -> BatteryReading | None:
        if reading is None:
            return None
        if reading.percent is not None:
            self._last_percents[reading.key] = reading.percent
        elif reading.state == "standby" and reading.key in self._last_percents:
            return replace(reading, percent=self._last_percents[reading.key])
        return reading

    def refresh_on_demand(self) -> tuple[BatteryReading, ...]:
        return self._refresh(self._asked_at)

    def poll(self) -> tuple[BatteryReading, ...]:
        """Leitura de fundo: quem não respondeu agora há pouco não é chamado de novo."""
        now = monotonic()
        return self._refresh([
            name for name, asked_at in self._asked_at.items()
            if (last := getattr(self, name)) is None or last.connected
            or now - asked_at >= SILENT_GAP_S
        ])

    def _refresh(self, names) -> tuple[BatteryReading, ...]:
        readings = {}
        for name in tuple(names):
            readings[name] = getattr(self, f"{name[1:]}_reader").read_battery()
            self._asked_at[name] = monotonic()
        windows = self._read_windows()
        with self._lock:
            for name, reading in readings.items():
                setattr(self, name, self._apply_cached_percent(reading))
            self._bluetooth = windows
        return self.current_readings()

    def _read_windows(self):
        """O que o Windows ou o controle já informa: leva poucos milissegundos."""
        return (*self.bt_reader.list_connected(), *self.controller_reader.list_connected())

    def check_connections(self) -> tuple[BatteryReading, ...]:
        """Nota quem foi ligado ou desligado, sem pedir a bateria de novo a quem continua aqui."""
        self.xenta_monitor.rescan()
        windows = self._read_windows()
        with self._lock:
            self._bluetooth = windows
        for name in ("_mchose", "_aula"):
            reader = getattr(self, f"{name[1:]}_reader")
            if reader.present() != (getattr(self, name) is not None):
                reading = reader.read_battery()
                with self._lock:
                    setattr(self, name, self._apply_cached_percent(reading))
        return self.current_readings()

    def current_readings(self) -> tuple[BatteryReading, ...]:
        with self._lock:
            mice = map(self._apply_cached_percent, self.xenta_monitor.current_readings())
            return tuple(reading for reading in (self._mchose, *mice, self._aula, *self._bluetooth)
                         if reading is not None)

