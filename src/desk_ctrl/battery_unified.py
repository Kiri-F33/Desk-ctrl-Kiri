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

import json
import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from pathlib import Path
from statistics import median_low

from desk_ctrl.battery import (
    KIND_CONTROLLER,
    KIND_HEADSET,
    KIND_KEYBOARD,
    KIND_MOUSE,
    VIA_BLUETOOTH,
    Device,
)
from desk_ctrl.battery_common import BatteryManager, BatteryReading
from desk_ctrl.battery_dualsense import SOURCE as CONTROLLER_SOURCE
from desk_ctrl.hid_battery import SONIX, VIA_DONGLE, read_hid_devices
from desk_ctrl.win32_hid import hid_attached

log = logging.getLogger(__name__)

AK820_SOURCE = "ak820"
AK820_MIN_GAP_S = 10.0  # o painel aberto pede leitura a cada poucos segundos; o teclado não precisa
AK820_DEFAULT_INTERVAL_S = 300
ASLEEP_AFTER_S = 15.0  # uma falha solta não é sono: o teclado às vezes pula uma resposta
RESTED_AFTER_S = 600.0  # mudo por mais que isso, a história da carga recomeça
FIRST_READ_WAIT_S = 10.0  # a bandeja espera a 1ª leitura até aqui, para não piscar "nenhum"

# Tipo do ícone por origem da leitura (o Bluetooth fica vazio: o nome decide, como no BatteryHub).
_KIND_BY_SOURCE = {
    "mchose": KIND_HEADSET,
    "xenta": KIND_MOUSE,
    "aula": KIND_KEYBOARD,
    AK820_SOURCE: KIND_KEYBOARD,
    CONTROLLER_SOURCE: KIND_CONTROLLER,
}
_NOT_READING_STATES = frozenset({"standby", "waiting", "disconnected"})


def reading_to_device(reading: BatteryReading) -> Device | None:
    """Leitura do desk-ctrl -> `Device` da bandeja; None se o aparelho não está respondendo.

    Dormindo (standby), aguardando ou desconectado fica de fora: o `Monitor` da bandeja marca
    como dormindo quem sumiu da lista, com a última leitura, como no BatteryHub.
    """
    if reading.percent is None or not reading.connected or reading.state in _NOT_READING_STATES:
        return None
    # O controle pode estar no cabo ou no Bluetooth: sem certeza, a via fica em branco.
    via = {"bluetooth": VIA_BLUETOOTH, CONTROLLER_SOURCE: ""}.get(reading.source, VIA_DONGLE)
    return Device(
        id=reading.key,
        name=reading.name,
        level=max(0, min(100, reading.percent)),
        charging=reading.state == "charging",
        via=via,
        connected=True,
        kind=_KIND_BY_SOURCE.get(reading.source, ""),
    )


def readings_to_devices(readings: Iterable[BatteryReading]) -> list[Device]:
    return [d for r in readings if (d := reading_to_device(r)) is not None]


def display_readings(
    readings: Iterable[BatteryReading],
    aliases: Mapping[str, str],
    icons: Mapping[str, str],
    low_at: int = 20,
) -> tuple[BatteryReading, ...]:
    """Leituras para o painel, com o apelido no lugar do nome e o ícone escolhido.

    A chave nunca muda (é ela que liga o apelido ao aparelho). O ícone escolhido vai em
    `source`, que é o que o painel usa para desenhar; sem escolha, vale a origem do leitor.
    """
    shown = []
    for reading in readings:
        changes = {} if reading.low_at == low_at else {"low_at": low_at}
        if reading.key in aliases:
            changes["name"] = aliases[reading.key]
        if reading.key in icons:
            changes["source"] = icons[reading.key]
        shown.append(replace(reading, **changes) if changes else reading)
    return tuple(shown)


def read_ak820() -> list[Device]:
    """Só o teclado AK820 (protocolo Sonix); o X11 não passa por aqui."""
    return read_hid_devices(protocols={SONIX})


def ak820_present() -> bool:
    """O receptor (ou o cabo) do AK820 está ligado ao PC?"""
    try:
        return hid_attached(0x05AC, 0x024F)
    except OSError:
        return True  # na dúvida, o teclado fica como dormindo em vez de sumir


class ChargeGuess:
    """Deduz pela subida da bateria se um aparelho está carregando.

    O AK820 só informa a porcentagem, que oscila 1 ponto, às vezes cai 2 por um instante, sobe no
    cabo e cai quando ele sai. Vale a mediana dos últimos minutos: uma leitura solta não decide
    nada. Por isso "carregando" aparece alguns minutos depois de ligar o cabo.
    """

    RISE = 3  # pontos acima do menor valor recente para dizer que está carregando
    DROP = 2  # pontos abaixo do maior valor para dizer que parou
    QUIET_S = 30 * 60  # sem novo máximo por esse tempo: bateria cheia ou cabo fora
    WINDOW_S, MIN_SAMPLES = 120, 3

    def __init__(self) -> None:
        self.charging = False
        self._low: int | None = None
        self._peak = 0
        self._peak_at = 0.0
        self._samples: deque[tuple[float, int]] = deque()

    def rested(self) -> None:
        """Ficou mudo por muito tempo: se não carregava, pode ter carregado longe daqui."""
        self._samples.clear()
        if not self.charging:
            self._low = None

    def add(self, reading: int, now: float) -> bool:
        samples = self._samples
        samples.append((now, reading))
        while len(samples) > self.MIN_SAMPLES and now - samples[0][0] > self.WINDOW_S:
            samples.popleft()
        if len(samples) < self.MIN_SAMPLES:
            return self.charging
        level = median_low(value for _, value in samples)
        if self._low is None:
            self._low = level
        if self.charging:
            if level > self._peak:
                self._peak, self._peak_at = level, now
            elif level <= self._peak - self.DROP or now - self._peak_at > self.QUIET_S:
                self.charging, self._low = False, level
        else:
            self._low = min(self._low, level)
            if level >= self._low + self.RISE:
                self.charging, self._peak, self._peak_at = True, level, now
        return self.charging

    def dump(self, now: float) -> dict | None:
        if self._low is None:
            return None
        quiet = now - self._peak_at if self.charging else 0.0
        return {"charging": self.charging, "low": self._low, "peak": self._peak, "quiet_s": quiet}

    def restore(self, saved: dict, now: float) -> None:
        self.charging, self._low = bool(saved["charging"]), int(saved["low"])
        self._peak, self._peak_at = int(saved["peak"]), now - float(saved["quiet_s"])


class ChargeMemory:
    """Guarda a dedução num arquivo: reabrir o app não pode apagar o "carregando"."""

    MAX_AGE_S = ChargeGuess.QUIET_S

    def __init__(self, path: Path, clock: Callable[[], float] = time.time) -> None:
        self._path, self._clock = path, clock
        self._saved: tuple | None = None

    def load(self, guess: ChargeGuess, now: float) -> None:
        try:
            saved = json.loads(self._path.read_text(encoding="utf-8"))
            age = self._clock() - float(saved["at"])
            if 0 <= age <= self.MAX_AGE_S:
                guess.restore({**saved, "quiet_s": float(saved["quiet_s"]) + age}, now)
        except (OSError, ValueError, KeyError, TypeError):
            pass  # sem arquivo, ou estragado: começa do zero

    def save(self, guess: ChargeGuess, now: float, force: bool = False) -> None:
        """Só grava quando algo mudou (ou ao fechar), não a cada leitura."""
        state = guess.dump(now)
        if state is None:
            return
        key = (state["charging"], state["low"], state["peak"])
        if key == self._saved and not force:
            return
        self._saved = key
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps({**state, "at": self._clock()}), encoding="utf-8")
        except OSError:
            pass  # sem gravar, só se perde a lembrança


class Ak820Source:
    """Lê o AK820 numa thread própria e guarda a última leitura.

    `request()` só pede e volta na hora; o resultado chega por `on_update` quando muda.
    Entre duas leituras reais passam ao menos `min_gap_s` segundos, ou menos se o usuário escolheu
    um intervalo menor. Teclado que não responde (dormindo) sempre espera o `min_gap_s` inteiro.
    """

    def __init__(
        self,
        reader: Callable[[], list[Device]] = read_ak820,
        interval_s: Callable[[], int] = lambda: AK820_DEFAULT_INTERVAL_S,
        min_gap_s: float = AK820_MIN_GAP_S,
        clock: Callable[[], float] = time.monotonic,
        present: Callable[[], bool] = ak820_present,
        memory: ChargeMemory | None = None,
    ) -> None:
        self._present = present
        self._charge = ChargeGuess()
        self._memory = memory
        self._silent = False
        self._answered_at: float | None = None  # última resposta do teclado
        self._was_present = True  # a 1ª leitura, ao abrir, já procura o teclado
        self._reader = reader
        self._interval_s = interval_s
        self._min_gap_s = min_gap_s
        self._clock = clock
        self._lock = threading.Lock()
        self._reading: BatteryReading | None = None
        self._last_read = float("-inf")
        self._wake = threading.Event()
        self._stop = threading.Event()
        if memory is not None:
            memory.load(self._charge, clock())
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
        if self._memory is not None:
            self._memory.save(self._charge, self._clock(), force=True)

    def request(self) -> None:
        """Pede uma leitura sem esperar por ela."""
        self._wake.set()

    def check_connection(self) -> None:
        """Tirado do PC, some na hora; de volta, pede uma leitura."""
        present = self._present()
        with self._lock:
            if not present:
                self._reading = None
        back, self._was_present = present and not self._was_present, present
        if back:  # só na volta: um teclado desligado não pode ser chamado sem parar
            self.request()

    def current(self) -> BatteryReading | None:
        with self._lock:
            return self._reading

    def due(self) -> bool:
        """Já passou o intervalo mínimo desde a última leitura real?"""
        return self._clock() - self._last_read >= self._gap_s()

    def _gap_s(self) -> float:
        return self._min_gap_s if self._silent else min(self._min_gap_s, max(1, self._interval_s()))

    # -- leitura --

    def read_now(self) -> bool:
        """Lê agora (na thread de quem chama). True se a leitura guardada mudou."""
        self._last_read = now = self._clock()
        try:
            devices = self._reader()
        except Exception:  # falha do HID: o teclado fica como dormindo, nada mais é afetado
            log.warning("Leitura do AK820 falhou", exc_info=True)
            devices = []
        device = next((d for d in devices if d.id.startswith("sonix:")), None)
        charging = False
        if device is None:
            since = float("inf") if self._answered_at is None else now - self._answered_at
            self._silent = since >= ASLEEP_AFTER_S
        else:
            if self._answered_at is not None and self._silent:
                if now - self._answered_at >= RESTED_AFTER_S:
                    self._charge.rested()
            self._silent, self._answered_at = False, now
            charging = self._charge.add(device.level, now) or device.charging
            if self._memory is not None:
                self._memory.save(self._charge, now)
        with self._lock:
            previous = self._reading
            if device is not None:
                new = BatteryReading(
                    device.id,
                    device.name,
                    device.level,
                    "charging" if charging else "battery",
                    True,
                    AK820_SOURCE,
                )
            elif not self._present():
                new = None
            elif self._silent and previous is not None and previous.percent is not None:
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
            gap = self._last_read + self._gap_s() - self._clock()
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
        return self._refresh(self.base.refresh_on_demand)

    def poll(self) -> tuple[BatteryReading, ...]:
        return self._refresh(self.base.poll)

    def _refresh(self, read: Callable[[], object]) -> tuple[BatteryReading, ...]:
        self.ak820.request()  # não espera: o AK820 avisa por conta própria quando terminar
        try:
            read()
        finally:
            self.first_refresh.set()
        return self.current_readings()

    def check_connections(self) -> tuple[BatteryReading, ...]:
        self.ak820.check_connection()
        self.base.check_connections()
        return self.current_readings()

    def current_readings(self) -> tuple[BatteryReading, ...]:
        readings = tuple(self.base.current_readings())
        ak = self.ak820.current()
        return readings if ak is None else (*readings, ak)
