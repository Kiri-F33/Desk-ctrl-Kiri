"""Uma única fonte de bateria para o app unificado.

O `BatteryManager` do desk-ctrl é quem lê o hardware (V9, X11 pelo `battery_xenta`, F75 e
Bluetooth). Aqui ele ganha o teclado AK820 (`05AC:024F`), que só o `hid_battery` sabe ler, e as
leituras viram `Device` para a bandeja do BatteryHub, sem um segundo laço sobre o mesmo aparelho.

Regras que este módulo garante:
- o receptor do X11 (`1D57:FA60`) é lido só pelo `battery_xenta`; o `hid_battery` é chamado
  apenas para o protocolo Sonix (AK820);
- o AK820 é lido numa thread própria: falha ou lentidão dele nunca atrasa os outros leitores;
- o id do `Device` é a chave da leitura, estável entre execuções (apelidos e alertas dependem dele).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace

from desk_ctrl.battery import KIND_HEADSET, KIND_KEYBOARD, KIND_MOUSE, VIA_BLUETOOTH, Device
from desk_ctrl.battery_common import BatteryManager, BatteryReading
from desk_ctrl.hid_battery import SONIX, VIA_DONGLE, read_hid_devices

AK820_SOURCE = "ak820"
AK820_MIN_GAP_S = 10.0  # o painel aberto pede leitura a cada poucos segundos; o teclado não precisa
AK820_DEFAULT_INTERVAL_S = 300
FIRST_READ_WAIT_S = 10.0  # a bandeja espera a 1ª leitura até aqui, para não piscar "nenhum"

# Tipo do ícone por origem da leitura (o Bluetooth fica vazio: o nome decide, como no BatteryHub).
_KIND_BY_SOURCE = {
    "mchose": KIND_HEADSET,
    "xenta": KIND_MOUSE,
    "aula": KIND_KEYBOARD,
    AK820_SOURCE: KIND_KEYBOARD,
}
_NOT_READING_STATES = frozenset({"standby", "waiting", "disconnected"})


def reading_to_device(reading: BatteryReading) -> Device | None:
    """Leitura do desk-ctrl -> `Device` da bandeja; None se o aparelho não está respondendo.

    Dormindo (standby), aguardando ou desconectado fica de fora: o `Monitor` da bandeja marca
    como dormindo quem sumiu da lista, com a última leitura, como no BatteryHub.
    """
    if reading.percent is None or not reading.connected or reading.state in _NOT_READING_STATES:
        return None
    bluetooth = reading.source == "bluetooth"
    return Device(
        id=reading.key,
        name=reading.name,
        level=max(0, min(100, reading.percent)),
        charging=reading.state == "charging",
        via=VIA_BLUETOOTH if bluetooth else VIA_DONGLE,
        connected=True,
        kind=_KIND_BY_SOURCE.get(reading.source, ""),
    )


def readings_to_devices(readings: Iterable[BatteryReading]) -> list[Device]:
    return [d for r in readings if (d := reading_to_device(r)) is not None]


def display_readings(
    readings: Iterable[BatteryReading],
    aliases: Mapping[str, str],
    icons: Mapping[str, str],
) -> tuple[BatteryReading, ...]:
    """Leituras para o painel, com o apelido no lugar do nome e o ícone escolhido.

    A chave nunca muda (é ela que liga o apelido ao aparelho). O ícone escolhido vai em
    `source`, que é o que o painel usa para desenhar; sem escolha, vale a origem do leitor.
    """
    shown = []
    for reading in readings:
        changes = {}
        if reading.key in aliases:
            changes["name"] = aliases[reading.key]
        if reading.key in icons:
            changes["source"] = icons[reading.key]
        shown.append(replace(reading, **changes) if changes else reading)
    return tuple(shown)


def read_ak820() -> list[Device]:
    """Só o teclado AK820 (protocolo Sonix); o X11 não passa por aqui."""
    return read_hid_devices(protocols={SONIX})


class Ak820Source:
    """Lê o AK820 numa thread própria e guarda a última leitura.

    `request()` só pede e volta na hora; o resultado chega por `on_update` quando muda.
    Entre duas leituras reais passam ao menos `min_gap_s` segundos.
    """

    def __init__(
        self,
        reader: Callable[[], list[Device]] = read_ak820,
        interval_s: Callable[[], int] = lambda: AK820_DEFAULT_INTERVAL_S,
        min_gap_s: float = AK820_MIN_GAP_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._reader = reader
        self._interval_s = interval_s
        self._min_gap_s = min_gap_s
        self._clock = clock
        self._lock = threading.Lock()
        self._reading: BatteryReading | None = None
        self._last_read = float("-inf")
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._on_update: Callable[[], None] = lambda: None
        self.thread: threading.Thread | None = None

    # -- uso pelo gerenciador --

    def start(self, on_update: Callable[[], None]) -> None:
        if self.thread is not None:
            return
        self._on_update = on_update
        self.thread = threading.Thread(target=self._run, name="desk-ctrl-ak820", daemon=True)
        self.thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        self._wake.set()
        if self.thread is not None:
            self.thread.join(timeout)

    def request(self) -> None:
        """Pede uma leitura sem esperar por ela."""
        self._wake.set()

    def current(self) -> BatteryReading | None:
        with self._lock:
            return self._reading

    def due(self) -> bool:
        """Já passou o intervalo mínimo desde a última leitura real?"""
        return self._clock() - self._last_read >= self._min_gap_s

    # -- leitura --

    def read_now(self) -> bool:
        """Lê agora (na thread de quem chama). True se a leitura guardada mudou."""
        self._last_read = self._clock()
        try:
            devices = self._reader()
        except Exception:  # falha do HID: o teclado fica como dormindo, nada mais é afetado
            devices = []
        device = next((d for d in devices if d.id.startswith("sonix:")), None)
        with self._lock:
            previous = self._reading
            if device is not None:
                new = BatteryReading(
                    device.id,
                    device.name,
                    device.level,
                    "charging" if device.charging else "battery",
                    True,
                    AK820_SOURCE,
                )
            elif previous is not None and previous.percent is not None:
                new = replace(previous, state="standby", connected=False)
            else:
                new = previous
            self._reading = new
            return new != previous

    def _run(self) -> None:
        while not self._stop.is_set():
            if self.read_now():
                self._notify()
            self._wake.wait(max(1, self._interval_s()))
            self._wake.clear()
            gap = self._last_read + self._min_gap_s - self._clock()
            if gap > 0 and not self._stop.is_set():
                self._stop.wait(gap)  # pedidos em rajada (painel aberto) viram uma leitura só

    def _notify(self) -> None:
        if self._stop.is_set():
            return
        try:
            self._on_update()
        except RuntimeError:  # o Qt já saiu
            pass


class UnifiedBatteries:
    """Mesma interface do `BatteryManager`, com o AK820 junto. O serviço usa esta classe."""

    def __init__(self, base: BatteryManager | None = None, ak820: Ak820Source | None = None):
        self.base = BatteryManager() if base is None else base
        self.ak820 = Ak820Source() if ak820 is None else ak820
        self.first_refresh = threading.Event()  # a 1ª atualização terminou (bem ou mal)

    def start(self, on_passive_update: Callable[[], None]) -> None:
        self.base.start(on_passive_update)
        self.ak820.start(on_passive_update)

    def stop(self) -> None:
        self.ak820.stop()
        self.base.stop()
        self.first_refresh.set()  # ninguém fica esperando uma leitura que não vem mais

    def refresh_on_demand(self) -> tuple[BatteryReading, ...]:
        self.ak820.request()  # não espera: o AK820 avisa por conta própria quando terminar
        try:
            self.base.refresh_on_demand()
        finally:
            self.first_refresh.set()
        return self.current_readings()

    def current_readings(self) -> tuple[BatteryReading, ...]:
        readings = tuple(self.base.current_readings())
        ak = self.ak820.current()
        return readings if ak is None else (*readings, ak)
