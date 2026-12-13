"""Raio verde no canto do ícone: "está carregando", igual no widget da barra e no painel."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPainterPathStroker, QPolygonF

ON_DARK = QColor("#4ade80")
ON_LIGHT = QColor("#15803d")
GAP = 1.5  # folga entre o raio e o traço do ícone

_POINTS = ((5.2, 0), (0.8, 6.2), (3.6, 6.2), (2.6, 10.4), (7.4, 4.1), (4.5, 4.1))


def bolt_path(x: float, y: float, scale: float = 1.0) -> QPainterPath:
    path = QPainterPath()
    path.addPolygon(QPolygonF([QPointF(x + px * scale, y + py * scale) for px, py in _POINTS]))
    path.closeSubpath()
    return path


def clip_around(painter: QPainter, area: QRectF, bolt: QPainterPath) -> None:
    """Recorta o ícone em volta do raio: o fundo é transparente, não dá para pintar por cima."""
    stroker = QPainterPathStroker()
    stroker.setWidth(GAP * 2)
    stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    keep = QPainterPath()
    keep.addRect(area)
    painter.setClipPath(keep.subtracted(stroker.createStroke(bolt).united(bolt)))


def draw_bolt(painter: QPainter, bolt: QPainterPath, dark: bool) -> None:
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.fillPath(bolt, ON_DARK if dark else ON_LIGHT)
    painter.restore()
