"""Brilho em volta do painel, numa janela só dele.

Dentro da janela do painel, o brilho pediria uma margem transparente, e o vidro do Windows, que
cobre a janela inteira, apareceria nela. Esta janela fica por cima, vazia no meio, e não recebe
o mouse.
"""

from __future__ import annotations

from math import erfc, sqrt

from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

SPREAD = 26  # até onde o brilho chega
STRENGTH = 0.55


def strength_at(distance: float) -> float:
    """A força do brilho a esta distância da borda, como numa sombra desfocada."""
    return STRENGTH * erfc(distance / (SPREAD / 2 * sqrt(2))) / 2


class Halo(QWidget):
    def __init__(self, owner: QWidget, radius: int) -> None:
        super().__init__(
            owner,
            Qt.WindowType.ToolTip
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._color = QColor("white")
        self._radius = radius
        self._around = QRect()

    def set_look(self, color: str, radius: int) -> None:
        if (QColor(color), radius) != (self._color, self._radius):
            self._color, self._radius = QColor(color), radius
            self.update()

    def follow(self, panel: QRect) -> None:
        """Fica em volta deste retângulo, sem passar para o monitor do lado."""
        if panel == self._around:
            return
        self._around = QRect(panel)
        place = panel.adjusted(-SPREAD, -SPREAD, SPREAD, SPREAD)
        screen = QGuiApplication.screenAt(panel.center())
        self.setGeometry(place & screen.geometry() if screen is not None else place)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        edge = QRectF(self._around.translated(-self.geometry().topLeft()))
        color = QColor(self._color)
        for step in range(SPREAD):  # um contorno por pixel, cada vez mais fraco
            color.setAlphaF(strength_at(step + 0.5))
            painter.setPen(QPen(color, 1))
            out = step + 0.5
            radius = self._radius + out
            painter.drawRoundedRect(edge.adjusted(-out, -out, out, out), radius, radius)
