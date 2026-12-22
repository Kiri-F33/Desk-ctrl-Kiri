"""O ícone do Desk-ctrl: um "D" feito de uma tela vista de lado e da luz que sai dela.

O mesmo desenho vai nas janelas e no arquivo `assets/desk-ctrl.ico` (`.exe`, instalador e Menu
Iniciar), gerado por `scripts/install_shortcut.py --generate-icon`. O ícone da bandeja (a %
desenhada) fica em `desk_ctrl.tray_hub.render_icon`.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QIcon,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)

ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 256)
TILE, SCREEN, LIGHT = QColor("#27272B"), QColor("#F4F4F6"), QColor("#A1A1AA")


def _paint_mark(painter: QPainter, size: int) -> None:
    u = size / 16  # desenhado numa grade de 16; a barra e o corte da luz caem em pixels inteiros
    left, width, cut = round(4 * u), max(2, round(2 * u)), round(7 * u)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(SCREEN)
    painter.drawRoundedRect(QRectF(left, 3 * u, width, 10 * u), 0.8 * u, 0.8 * u)
    disc = QPainterPath(QPointF(cut, 3 * u))
    disc.arcTo(QRectF(cut - 5 * u, 3 * u, 10 * u, 10 * u), 90, -180)
    disc.closeSubpath()
    painter.fillPath(disc, LIGHT)


def render_icon_image(size: int) -> QImage:
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.setDotsPerMeterX(3780)
    image.setDotsPerMeterY(3780)
    image.fill(Qt.GlobalColor.transparent)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        tile = QPainterPath()
        tile.addRoundedRect(QRectF(0, 0, size, size), size * 0.23, size * 0.23)
        painter.fillPath(tile, TILE)
        if size >= 32:  # menor que isso, o contorno só borra o canto
            edge = max(1.0, size / 64)
            inside = QRectF(0, 0, size, size).adjusted(edge / 2, edge / 2, -edge / 2, -edge / 2)
            painter.setPen(QPen(QColor(255, 255, 255, 36), edge))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(inside, size * 0.225, size * 0.225)
        _paint_mark(painter, size)
    return image


def app_icon() -> QIcon:
    """Um desenho próprio por tamanho (pede uma QGuiApplication já criada)."""
    icon = QIcon()
    for size in ICON_SIZES:
        icon.addPixmap(QPixmap.fromImage(render_icon_image(size)))
    return icon
