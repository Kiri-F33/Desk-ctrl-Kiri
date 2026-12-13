"""Correções apontadas na revisão do visual Moderno (troca ao vivo, medidas, colunas, vermelho)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import gc  # noqa: E402
from collections.abc import Iterator  # noqa: E402
from datetime import datetime  # noqa: E402

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from desk_ctrl.battery import Device  # noqa: E402
from desk_ctrl.config import VISUAL_CLASSICO, VISUAL_MODERNO  # noqa: E402
from desk_ctrl.monitor import DeviceStatus  # noqa: E402
from desk_ctrl.visual import theme_colors  # noqa: E402

NOW = datetime(2026, 12, 5, 14, 30)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _janelas_coletadas() -> Iterator[None]:
    yield
    gc.collect()


def _statuses() -> list[DeviceStatus]:
    old = datetime(2026, 12, 3, 21, 15)
    return [
        DeviceStatus(Device("a", "Teclado AK820", 32, via="2.4 GHz"), NOW, False),
        DeviceStatus(Device("b", "Mouse Logitech G305", 64, via="2.4 GHz"), old, True),
        DeviceStatus(Device("c", "Fone", 80, via="Bluetooth"), NOW, False),
    ]


def test_vermelho_da_bateria_baixa_e_um_so_por_tema_em_cada_visual():
    for visual in (VISUAL_CLASSICO, VISUAL_MODERNO):
        for dark in (False, True):
            theme = theme_colors(dark, visual)
            assert theme.low.name() == theme.low_on_bar.name(), (visual, dark)


def test_vermelho_do_moderno_claro_passa_4_5_nas_duas_superficies():
    theme = theme_colors(False, VISUAL_MODERNO)

    def lum(c):
        def ch(v):
            v /= 255
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

        return 0.2126 * ch(c.red()) + 0.7152 * ch(c.green()) + 0.0722 * ch(c.blue())

    from PySide6.QtGui import QColor

    for bg in (QColor("#eef1f6"), QColor("#fbfbfb"), QColor("#f3f3f3")):
        hi, lo = sorted((lum(theme.low), lum(bg)), reverse=True)
        assert (hi + 0.05) / (lo + 0.05) >= 4.5, bg.name()
