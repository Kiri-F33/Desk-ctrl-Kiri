"""Barra de título do Windows na mesma cor da janela, em vez da cor de destaque do sistema."""

from __future__ import annotations

import ctypes as ct

from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import QWidget

DARK_MODE, CAPTION_COLOR, TEXT_COLOR = 20, 35, 36  # DWMWA_*; as cores pedem o Windows 11


def paint_title_bar(window: QWidget, background: QColor, text: QColor) -> None:
    """Em versões do Windows sem essas opções nada acontece: fica a barra padrão."""
    if QGuiApplication.platformName() != "windows":
        return
    hwnd = ct.c_void_p(int(window.winId()))
    for attribute, value in (
        (DARK_MODE, int(background.lightness() < 128)),
        (CAPTION_COLOR, _colorref(background)),
        (TEXT_COLOR, _colorref(text)),
    ):
        number = ct.c_int(value)
        dwm = ct.WinDLL("dwmapi", winmode=0x800)
        dwm.DwmSetWindowAttribute(hwnd, attribute, ct.byref(number), 4)


def _colorref(color: QColor) -> int:
    return color.red() | color.green() << 8 | color.blue() << 16
