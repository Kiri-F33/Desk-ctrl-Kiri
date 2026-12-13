"""Ícone das janelas: o desenho do desk-ctrl (monitor e bateria), na cor que a barra pede.

O do `.exe`, do instalador e do Menu Iniciar é o arquivo `assets/desk-ctrl.ico`, com o mesmo
desenho em branco. O ícone da bandeja (a % desenhada) fica em `desk_ctrl.tray_hub.render_icon`.
"""

from __future__ import annotations

from PySide6.QtGui import QIcon, QPixmap

from desk_ctrl.ui_qt import render_icon_image

ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 256)
ON_DARK, ON_LIGHT = "#FFFFFF", "#1F1F1F"


def app_icon(dark: bool = True) -> QIcon:
    """Um desenho próprio por tamanho (pede uma QGuiApplication já criada)."""
    icon = QIcon()
    for size in ICON_SIZES:
        image = render_icon_image(size, ON_DARK if dark else ON_LIGHT)
        icon.addPixmap(QPixmap.fromImage(image))
    return icon
