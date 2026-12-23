"""Envio dos quadros dos modos vivos para um aparelho USB, numa thread só dele.

Cada quadro leva algumas dezenas de milésimos: no motor, um aparelho atrasaria os outros.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Sequence
from contextlib import suppress

log = logging.getLogger(__name__)

KEEP_S = 2.0  # tela parada: repete o quadro para o aparelho não voltar ao efeito dele
RETRY_S = 0.1
MAX_FAILURES = 3
RECONNECT_S = 2.0  # cabo tirado, ou outro programa falando com o aparelho ao mesmo tempo
JOIN_S = 1.0

Color = tuple[int, int, int]


class FrameStream:
    """Sem o aparelho, espera: quando ele voltar, recebe a cor do momento.

    `open_device` devolve o aparelho aberto ou None. Quem herda diz como montar e mandar o quadro.
    """

    name = "aparelho"
    lost = "O aparelho parou de responder."
    draws_bars = False  # sabe mostrar as barras do modo Música (`encode_bars`)

    def __init__(self, open_device: Callable[[], object | None]) -> None:
        self._open_device = open_device
        self._device = None
        self._frame: bytes | tuple | None = None
        self._wake = threading.Condition()
        self._closing = False
        self._thread: threading.Thread | None = None

    def encode(self, strip: Sequence[Color] | None, solid: Color, brightness: int) -> bytes | tuple:
        raise NotImplementedError

    def encode_bars(self, bars: Sequence[int], brightness: int) -> bytes | tuple:
        raise NotImplementedError

    def send(self, body: bytes | tuple) -> None:
        raise NotImplementedError

    def prepare(self) -> None:
        """O que o aparelho precisa ouvir antes do primeiro quadro."""

    def start(self) -> None:
        name = f"desk-ctrl-{self.name}"
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)
        self._thread.start()

    def show(self, strip: Sequence[Color] | None, solid: Color, brightness: int = 0) -> None:
        """Só o quadro mais novo importa: o anterior, se ainda não foi, é trocado."""
        self._queue(self.encode(strip, solid, brightness))

    def show_bars(self, bars: Sequence[int], brightness: int = 0) -> None:
        self._queue(self.encode_bars(bars, brightness))

    def _queue(self, body: bytes | tuple) -> None:
        with self._wake:
            self._frame = body
            self._wake.notify()

    def close(self) -> None:
        with self._wake:
            self._closing = True
            self._wake.notify()
        if self._thread is None:
            return
        self._thread.join(JOIN_S)  # quem fecha o aparelho é a thread, que pode estar no meio
        if self._thread.is_alive():
            log.warning("%s: o último quadro ainda não terminou", self.name)

    def _release(self) -> None:
        if self._device is not None:
            self._device.close()
            self._device = None

    def _connect(self) -> bool:
        with suppress(OSError):
            self._device = self._open_device()
        return self._device is not None

    def _pause(self, seconds: float) -> None:
        with self._wake:
            self._wake.wait_for(lambda: self._closing, seconds)

    def _run(self) -> None:
        failures, current, ready = 0, None, False
        try:
            while not self._closing:
                if self._device is None:
                    ready = False
                    if not self._connect():
                        self._pause(RECONNECT_S)
                        continue
                with self._wake:
                    if self._frame is None and not self._closing:
                        self._wake.wait(KEEP_S if current else None)
                    if self._closing:
                        return
                    current, self._frame = self._frame or current, None
                if current is None:
                    continue
                try:
                    if not ready:
                        self.prepare()
                        ready = True
                    self.send(current)
                    failures = 0
                except OSError as error:
                    with self._wake:
                        self._frame = self._frame or current  # tenta de novo já
                    failures += 1
                    if failures < MAX_FAILURES:
                        self._pause(RETRY_S)
                        continue
                    log.warning("%s (%s)", self.lost, error)
                    self._release()
                    failures = 0
                    self._pause(RECONNECT_S)
        finally:
            self._release()
