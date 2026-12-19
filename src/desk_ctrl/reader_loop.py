"""Laço de leitura em segundo plano (sem Qt): lê, atualiza o Monitor e avisa por callback."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Sequence
from datetime import datetime

from desk_ctrl.battery import Device, read_all
from desk_ctrl.config import Config
from desk_ctrl.monitor import DeviceStatus, Monitor

log = logging.getLogger(__name__)

UpdateCallback = Callable[[list[DeviceStatus]], None]
ErrorCallback = Callable[[str], None]

IDLE_LOOP_S = 30


class ReadLoop:
    """Lê os dispositivos a cada `config.interval_s` segundos numa thread própria.

    `on_update` e `on_error` rodam na thread do laço: quem usa Qt deve repassar por sinal.
    Depois de `stop()` nenhum dos dois é chamado, mesmo que uma leitura ainda termine.
    """

    def __init__(
        self,
        config_provider: Callable[[], Config],
        on_update: UpdateCallback,
        on_error: ErrorCallback,
        reader: Callable[[], list[Device]] = read_all,
        clock: Callable[[], datetime] = datetime.now,
        attached: Callable[[], Sequence[str] | None] = lambda: None,
    ) -> None:
        self._attached = attached  # chamado logo depois de `reader`; ver `Monitor.update`
        self._config_provider = config_provider
        self._on_update = on_update
        self._on_error = on_error
        self._reader = reader
        self._clock = clock
        self._monitor = Monitor()
        self._known: list[DeviceStatus] = []  # trocada inteira a cada rodada, nunca alterada
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="ReadLoop", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def refresh_now(self) -> None:
        """Pede uma leitura imediata, sem esperar o intervalo."""
        self._wake.set()

    def known(self) -> list[DeviceStatus]:
        """Todos os conhecidos na última rodada, inclusive dormindo (ignora `show_asleep`)."""
        return list(self._known)

    def _run(self) -> None:
        while not self._stop.is_set():
            cfg = self._config_provider()
            self._read_once()
            # `refresh_now` avisa quando algo muda; a volta sozinha só atualiza "há quanto tempo".
            self._wake.wait(max(IDLE_LOOP_S, cfg.interval_s))
            self._wake.clear()

    def _read_once(self) -> None:
        try:
            devices = self._reader()
            self._monitor.update(devices, self._clock(), self._attached())
            statuses = self._visible()
            self._known = self._monitor.statuses()
        except Exception as exc:  # a thread não pode morrer por uma leitura ruim
            log.warning("Leitura das baterias falhou", exc_info=True)
            # Sem leitura nova, o que estava "ao vivo" vira dormindo (última leitura conhecida).
            # O on_update vem antes: ele troca a mensagem do painel, e o erro tem de ficar por cima.
            changed = self._monitor.mark_all_asleep(self._clock())
            self._known = self._monitor.statuses()
            if changed:
                self._notify(self._on_update, self._visible())
            self._notify(self._on_error, str(exc) or type(exc).__name__)
            return
        self._notify(self._on_update, statuses)

    def _visible(self) -> list[DeviceStatus]:
        """Quem vai para a tela, pela config de agora: ela pode mudar no meio da leitura."""
        return self._monitor.statuses(show_asleep=self._config_provider().show_asleep)

    def _notify[T](self, callback: Callable[[T], None], value: T) -> None:
        """Avisa quem usa o laço, menos depois da parada: aí o objeto Qt pode já não existir."""
        if self._stop.is_set():
            return
        try:
            callback(value)
        except RuntimeError:  # o Qt sumiu entre a checagem e o aviso
            if not self._stop.is_set():
                raise
