"""Moderno sobre o vidro: percentual em Display, Clássico intacto e simulação da captura."""

import os
from datetime import datetime
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from desk_ctrl.visual import (  # noqa: E402
    DISPLAY_FAMILIES,
    VISUAL_CLASSICO,
    VISUAL_MODERNO,
    make_font,
)

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 5, 14, 30)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_display_so_no_moderno() -> None:
    assert make_font(VISUAL_MODERNO, 20, display=True).families()[0] == DISPLAY_FAMILIES[0]
    assert make_font(VISUAL_MODERNO, 14).families()[0] != DISPLAY_FAMILIES[0]
    # O Clássico ignora o pedido: a fonte dele não muda.
    assert make_font(VISUAL_CLASSICO, 22, display=True).family() == "Segoe UI"
