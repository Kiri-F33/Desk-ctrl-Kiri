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
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)

ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 256)


def paint_mark(painter: QPainter, size: float, screen: QColor) -> None:
    """Só o "D", num quadrado de lado `size` a partir da origem; `screen` é a cor da barra."""
    u = size / 16  # desenhado numa grade de 16; a barra e o corte da luz caem em pixels inteiros
    left, width, cut = round(4 * u), max(2, round(2 * u)), round(7 * u)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(screen)
    painter.drawRoundedRect(QRectF(left, 3 * u, width, 10 * u), 0.8 * u, 0.8 * u)
    light = QLinearGradient(cut, 3 * u, cut + 5 * u, 13 * u)
    light.setColorAt(0, QColor("#FFD583"))
    light.setColorAt(1, QColor("#FF9A2B"))
    disc = QPainterPath(QPointF(cut, 3 * u))
    disc.arcTo(QRectF(cut - 5 * u, 3 * u, 10 * u, 10 * u), 90, -180)
    disc.closeSubpath()
    painter.fillPath(disc, light)


def render_icon_image(size: int) -> QImage:
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.setDotsPerMeterX(3780)
    image.setDotsPerMeterY(3780)
    image.fill(Qt.GlobalColor.transparent)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        tile = QPainterPath()
        tile.addRoundedRect(QRectF(0, 0, size, size), size * 0.23, size * 0.23)
        base = QLinearGradient(0, 0, 0, size)
        base.setColorAt(0, QColor("#333A47"))
        base.setColorAt(1, QColor("#14171D"))
        painter.fillPath(tile, base)
        glow = QRadialGradient(QPointF(size * 0.5, size * 0.5), size * 0.55)
        glow.setColorAt(0, QColor(255, 170, 60, 80))
        glow.setColorAt(1, QColor(255, 170, 60, 0))
        painter.fillPath(tile, glow)
        if size >= 32:  # menor que isso, o contorno só borra o canto
            edge = max(1.0, size / 64)
            inside = QRectF(0, 0, size, size).adjusted(edge / 2, edge / 2, -edge / 2, -edge / 2)
            painter.setPen(QPen(QColor(255, 255, 255, 34), edge))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(inside, size * 0.225, size * 0.225)
        paint_mark(painter, size, QColor("#F6F8FB"))
    return image


def app_icon() -> QIcon:
    """Um desenho próprio por tamanho (pede uma QGuiApplication já criada)."""
    icon = QIcon()
    for size in ICON_SIZES:
        icon.addPixmap(QPixmap.fromImage(render_icon_image(size)))
    return icon
