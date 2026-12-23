"""As barras do modo Música no teclado: quanto som há em cada faixa, do grave ao agudo.

O desenho é o mesmo pelo cabo e sem fio, porque o teclado sabe fazer estas barras sozinho e, sem
fio, elas são o que ele mostra sem gravar nada na memória.
"""

from __future__ import annotations

import cmath
import math
from collections.abc import Sequence

COLUMNS, ROWS = 15, 6
STEP = 4  # de 48 mil para 12 mil amostras por segundo: sobra para as faixas daqui
RATE = 48000 // STEP
SIZE = 512  # 43 ms de som em cada conta
LOW_HZ, HIGH_HZ = 45, 5500
RANGE_DB = 24  # do topo da barra até ela sumir
FALL = 2.5  # quanto a barra desce por segundo; subir é na hora
REMEMBER_S = 4  # música baixa também enche as barras: a altura é medida pelo pico recente
QUIET = 0.002  # abaixo disto é chiado, e não música
GAP_S = 0.06  # pausa curta entre dois pacotes de som não é silêncio

_WINDOW = [0.5 - 0.5 * math.cos(2 * math.pi * i / SIZE) for i in range(SIZE)]
_TURNS = {
    n: [cmath.exp(-2j * math.pi * k / n) for k in range(n // 2)]
    for n in (2 << i for i in range(SIZE.bit_length() - 1))
}


def _bands() -> list[tuple[int, int]]:
    """As faixas, em posições da transformada; cada uma tem ao menos uma só dela."""
    edges = [
        round(LOW_HZ * (HIGH_HZ / LOW_HZ) ** (i / COLUMNS) * SIZE / RATE)
        for i in range(COLUMNS + 1)
    ]
    for i in range(1, len(edges)):
        edges[i] = max(edges[i], edges[i - 1] + 1)
    return list(zip(edges, edges[1:], strict=False))


BANDS = _bands()


def _transform(wave: list) -> list:
    """Transformada rápida de Fourier; o tamanho é uma potência de dois."""
    n = len(wave)
    if n == 1:
        return wave
    even, odd = _transform(wave[::2]), _transform(wave[1::2])
    turned = [t * o for t, o in zip(_TURNS[n], odd, strict=True)]
    return [e + t for e, t in zip(even, turned, strict=True)] + [
        e - t for e, t in zip(even, turned, strict=True)
    ]


class SoundBars:
    def __init__(self) -> None:
        self._wave = [0.0] * SIZE
        self._levels = [0.0] * COLUMNS
        self._top = 0.0
        self._gap = 0.0

    def _loudness(self) -> list[float]:
        spectrum = _transform([v * w for v, w in zip(self._wave, _WINDOW, strict=True)])
        scale = 4 / SIZE
        # O agudo tem menos energia que o grave em quase toda música: a raiz equilibra as colunas.
        return [
            max(abs(v) for v in spectrum[low:high]) * scale * math.sqrt(low / BANDS[0][0])
            for low, high in BANDS
        ]

    def feed(self, samples: Sequence[float], dt: float) -> tuple[int, ...]:
        """Som novo, em estéreo a 48 kHz -> quantas teclas acendem em cada coluna, de 1 a 6."""
        if len(samples):
            self._gap = 0.0
            parts = (list(samples[start::STEP * 2]) for start in (0, 1, STEP, STEP + 1))
            fresh = [(a + b + c + d) / 4 for a, b, c, d in zip(*parts, strict=False)]
            self._wave = (self._wave + fresh)[-SIZE:]
            loud = self._loudness()
            self._top = max(*loud, self._top * math.exp(-dt / REMEMBER_S))
            top = max(self._top, QUIET)
            wanted = [
                max(0.0, 1 + 20 * math.log10(v / top) / RANGE_DB) if v > 0 else 0.0 for v in loud
            ]
        else:
            self._gap += dt
            if self._gap <= GAP_S:
                wanted = self._levels
            else:
                self._wave, wanted = [0.0] * SIZE, [0.0] * COLUMNS
        self._levels = [
            max(new, old - FALL * dt) for new, old in zip(wanted, self._levels, strict=True)
        ]
        # A fileira de baixo fica acesa no silêncio: mostra que o modo está ligado.
        return tuple(1 + round(max(0.0, level) * (ROWS - 1)) for level in self._levels)
