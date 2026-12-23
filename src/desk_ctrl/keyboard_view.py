"""Miniatura do teclado Ajazz AK820 Max com as cores acesas.

Num modo vivo, as cores são as que o app está mandando. Nos efeitos do próprio teclado não há como
saber, sem o cabo, a cor de cada tecla: o desenho imita o efeito, de forma aproximada.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import cache
from math import atan2, cos, hypot, pi
from random import Random
from time import monotonic
from typing import NamedTuple

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from desk_ctrl import motion
from desk_ctrl.ajazz_effects import BACK, EFFECTS, FOLLOW, STRENGTHS, KeyboardChoice

WIDTH, HEIGHT = 166, 68  # medidas do desenho, antes de esticar
FRAME_MS = 80
UNIT, ROW = 9.9, 10.4
BODY, EDGE, KNOB, KNOB_EDGE = "#17171A", "#3B3B42", "#4A4A52", "#74747E"
DARK = (30, 30, 35)  # tecla apagada
RIGHT_COLUMN = 15.25


class Key(NamedTuple):
    number: int  # o da luz no teclado, como em `ajazz_light`
    box: QRectF
    x: float  # centro, de 0 a 1
    y: float
    row: int


def _row(row: int, *keys: tuple[int, float, float]) -> list[Key]:
    top = 3 + row * ROW + (row > 0)
    return [
        Key(number, QRectF(3 + left * UNIT, top, wide * UNIT - 1, 9),
            (left + wide / 2) / 16.25, row / 5, row)
        for number, left, wide in keys
    ]  # fmt: skip


def _run(first: int, start: float, count: int) -> list[tuple[int, float, float]]:
    return [(first + i, start + i, 1) for i in range(count)]


KEYS = [
    *_row(0, (1, 0, 1), *_run(2, 1.25, 4), *_run(6, 5.5, 4), *_run(10, 9.75, 4)),
    *_row(1, *_run(19, 0, 13), (103, 13, 2), (118, RIGHT_COLUMN, 1)),
    *_row(2, (37, 0, 1.5), *_run(38, 1.5, 12), (67, 13.5, 1.5), (119, RIGHT_COLUMN, 1)),
    *_row(3, (55, 0, 1.75), *_run(56, 1.75, 11), (85, 12.75, 2.25), (120, RIGHT_COLUMN, 1)),
    *_row(4, (73, 0, 2.25), *_run(74, 2.25, 10), (84, 12.25, 1.75), (101, 14.15, 1),
          (121, RIGHT_COLUMN, 1)),
    *_row(5, (91, 0, 1.25), (92, 1.25, 1.25), (93, 2.5, 1.25), (94, 3.75, 6.25), (95, 10, 1),
          (96, 11, 1), (98, 12, 1), (99, 13.05, 1), (100, 14.15, 1), (102, RIGHT_COLUMN, 1)),
]  # fmt: skip


@cache
def _dice(seed: int) -> float:
    return Random(seed).random()


def _wave(phase: float) -> float:
    return 0.5 + 0.5 * cos(2 * pi * phase)


def glow(effect: str, key: Key, t: float, back: bool) -> tuple[float, float, bool]:
    """(brilho de 0 a 1, tom do arco-íris de 0 a 1, o tom já mostra o movimento?)."""
    x, y, row, luck = key.x, key.y, key.row, _dice(key.number)
    way = 1 if back else -1  # de trás para a frente, a onda anda ao contrário
    dx, dy = (x - 0.5) * 2, y - 0.5
    far = hypot(dx, dy)
    # Ao tocar: umas poucas teclas por vez, como se alguém digitasse.
    turn = t * 0.6 + luck
    press = max(0.0, 1 - 3 * (turn % 1)) * (_dice(key.number * 97 + int(turn)) < 0.16)
    match effect:
        case "fixed":
            return 1, x, True
        case "press":
            return press, luck, True
        case "release":
            return 1 - press, x, True
        case "glitter":
            return _wave(t * 0.5 + luck) ** 3, _dice(key.number * 7), True
        case "rain":
            column = _dice(round(x * 15) * 31)
            return ((t * 0.6 - y * 0.6 + column) % 1) ** 3, column, True
        case "colorful":
            return 1, luck + t * 0.2, True
        case "breath":
            return _wave(t * 0.35), t * 0.1, True
        case "pulse":  # pontas de seta que sobem e se abrem
            return _wave(abs(dx) * 0.7 - y * 0.7 - t * 0.5), t * 0.1, True
        case "shuttle":  # um rastro por fileira, cada uma para um lado
            place = x if row % 2 == 0 else 1 - x
            return max(0.0, 1 - ((t * 0.5 - place) % 1) * 2), x, True
        case "flow":  # um rastro só, fileira por fileira
            place = (row + x) / 6
            return max(0.0, 1 - ((t * 0.12 - (1 - place if back else place)) % 1) * 7), x, True
        case "ripples":
            return _wave(far * 1.4 - t * 0.7) ** 2, far, True
        case "explode":
            return max(0.0, 1 - abs(far - (t * 0.6 % 1) * 1.5) * 5), far, True
        case "launch":
            shot = t * 0.8
            here = row == int(_dice(int(shot) + 5) * 6)
            return here * max(0.0, 1 - abs(abs(x - 0.5) - shot % 1 * 0.6) * 7), x, True
    phase = {
        "spectrum": t * 0.15,
        "outward": far * 0.6 - t * 0.4,
        "scroll": y * 0.8 + way * t * 0.4,
        "tilt": x * 2.5 - y * 0.8 + way * t * 0.6,
        "spin": atan2(dy, dx) / (2 * pi) - way * t * 0.3,
    }.get(effect, x + way * t * 0.4)
    return 0.12 + 0.88 * _wave(phase), phase, False


def effect_color(choice: KeyboardChoice, key: Key, t: float) -> tuple[float, float, float]:
    """A cor da tecla, já com o brilho da animação."""
    back = choice.direction == BACK
    amount, hue, both = glow(choice.effect, key, t * (0.4 + choice.speed * 0.2), back)
    if not choice.rainbow and EFFECTS[choice.effect].tints:
        return tuple(c * amount for c in choice.color)
    color = QColor.fromHsvF(hue % 1, 1, 1).getRgb()[:3]
    return tuple(c * amount for c in color) if both else color


class KeyboardView(QWidget):
    def __init__(self, width: int) -> None:
        super().__init__(accessibleName="Desenho do teclado aceso")
        self.setFixedSize(width, round(width * HEIGHT / WIDTH))
        self.live_colors: Callable[[], dict] = dict  # número da luz -> cor, nos modos vivos
        self._choice = KeyboardChoice()
        self._live = False
        self._dims = True
        self._timer = QTimer(self, interval=FRAME_MS)
        self._timer.timeout.connect(self.update)

    def show_choice(self, choice: KeyboardChoice, live: bool, dims: bool) -> None:
        """`live`: o app está mandando as cores. `dims`: o brilho escolhido vale agora."""
        self._choice, self._live, self._dims = choice, live, dims
        if live:
            hint = "As cores que o app está mandando agora"
        elif choice.mode == FOLLOW:
            hint = "Fora dos modos vivos, o teclado mostra o último efeito dele"
        else:
            hint = "Desenho aproximado do efeito, que é do próprio teclado"
        self.setToolTip("Teclado desligado" if choice.off else hint)
        self._sync_timer()
        self.update()

    def _sync_timer(self) -> None:
        moving = self._live or (EFFECTS[self._choice.effect].moves and motion.enabled())
        wanted = self.isVisible() and moving and not self._choice.off
        if wanted != self._timer.isActive():
            self._timer.start() if wanted else self._timer.stop()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def _colors(self) -> list[tuple[float, float, float]]:
        choice = self._choice
        if choice.off:
            return [(0, 0, 0)] * len(KEYS)
        if self._live:
            seen = self.live_colors()
            return [seen.get(key.number, (0, 0, 0)) for key in KEYS]
        t = monotonic() if motion.enabled() else 1.0
        return [effect_color(choice, key, t) for key in KEYS]

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(self.width() / WIDTH, self.width() / WIDTH)
        painter.setPen(QPen(QColor(EDGE), 1))
        painter.setBrush(QColor(BODY))
        painter.drawRoundedRect(QRectF(0.5, 0.5, WIDTH - 1, HEIGHT - 1), 4, 4)
        painter.setPen(QPen(QColor(KNOB_EDGE), 0.7))
        painter.setBrush(QColor(KNOB))
        painter.drawEllipse(QRectF(153, 3.4, 8.8, 8.8))
        painter.setPen(Qt.PenStyle.NoPen)
        level = STRENGTHS[self._choice.brightness] / 5 if self._dims else 1.0
        for key, color in zip(KEYS, self._colors(), strict=True):
            shown = (d + (max(d, c) - d) * (0.12 + 0.88 * level)
                     for d, c in zip(DARK, color, strict=True))  # fmt: skip
            painter.setBrush(QColor(*(round(min(255, c)) for c in shown)))
            painter.drawRoundedRect(key.box, 1.6, 1.6)
