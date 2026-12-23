"""Aparelhos fora do gabinete que recebem os modos vivos, tratados como um só pelo motor."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from typing import Protocol

log = logging.getLogger(__name__)

Color = tuple[int, int, int]


class Output(Protocol):
    lost: str  # o que dizer ao usuário se ele cair

    def start(self) -> None: ...
    def show(self, strip: Sequence[Color] | None, solid: Color, brightness: int = 0) -> None: ...
    def close(self) -> None: ...


class LiveOutputs:
    """Um que cai não derruba os outros; só quando não sobra nenhum é que o erro sobe."""

    def __init__(self, outputs: Sequence[Output]) -> None:
        self._outputs = list(outputs)

    def _each(self, act: Callable[[Output], None]) -> None:
        for output in tuple(self._outputs):
            try:
                act(output)
            except OSError as error:
                log.warning("%s (%s)", output.lost, error)
                self._outputs.remove(output)
                self._close(output)
                if not self._outputs:
                    raise OSError(output.lost) from error

    @staticmethod
    def _close(output: Output) -> None:
        try:
            output.close()
        except OSError as error:
            log.info("Uma das saídas de luz não fechou direito: %s", error)

    def start(self) -> None:
        self._each(lambda output: output.start())

    def show(self, strip: Sequence[Color] | None, solid: Color, brightness: int = 0) -> None:
        self._each(lambda output: output.show(strip, solid, brightness))

    def show_bars(self, bars: Sequence[int], solid: Color, brightness: int = 0) -> None:
        """A altura de cada coluna, para quem desenha barras; os outros recebem só a cor."""

        def act(output: Output) -> None:
            if getattr(output, "draws_bars", False):
                output.show_bars(bars, brightness)
            else:
                output.show(None, solid, brightness)

        self._each(act)

    def close(self) -> None:
        while self._outputs:
            self._close(self._outputs.pop())


def open_outputs(*outputs: Output | None) -> LiveOutputs | None:
    """Junta quem respondeu; None se ninguém respondeu."""
    found = [output for output in outputs if output is not None]
    return LiveOutputs(found) if found else None
