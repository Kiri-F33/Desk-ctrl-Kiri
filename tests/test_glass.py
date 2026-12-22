"""O vidro do painel: legibilidade, escolha do efeito e troca com o painel aberto."""

from unittest.mock import Mock, patch

import pytest
from PySide6.QtWidgets import QApplication

from desk_ctrl import ui_qt
from desk_ctrl.glass import FAINT, Glass, light_surface, panel_glass, readable_tint
from desk_ctrl.material import (
    Material,
    MeasuredBackdrop,
    composite,
    contrast_ratio,
    glass_under,
)

BLUR = Glass("blur", (60, 60, 60, 150), (45, 45, 45, 231))


@pytest.fixture
def flyout():
    QApplication.instance() or QApplication([])
    panel = ui_qt.DeskCtrlFlyout(Mock())
    panel._meter = None
    yield panel
    panel.hide()
    panel.deleteLater()


@pytest.mark.parametrize("dark", [True, False])
def test_titulo_fica_legivel_no_pior_fundo(dark):
    text = ui_qt.PANEL_INK[dark][0]
    tint = readable_tint((60, 60, 60, 40) if dark else (220, 220, 220, 40), text, None)
    assert tint[3] < 255
    for behind in ((0, 0, 0), (255, 255, 255)):
        assert min(contrast_ratio(text, seen) for seen in glass_under(tint, behind)) >= 4.5


@pytest.mark.parametrize(
    "kind, expected", [("blur", "blur"), ("acrylic", "acrylic"), ("opaque", "opaque"),
                       ("default", None), ("mica", None)],
)  # fmt: skip
def test_cada_efeito_da_barra(kind, expected):
    material = Material(kind, (60, 60, 60, 200), (45, 45, 45, 231))
    glass = panel_glass(1, True, (242,) * 3, (161,) * 3, None, find=lambda *_: material)
    assert (glass and glass.kind) == expected


def test_sem_translucenttb_fica_o_fundo_normal():
    assert panel_glass(1, True, (242,) * 3, (161,) * 3, None, find=lambda *_: None) is None


def test_liga_ao_abrir_e_desfaz_quando_a_opcao_e_desligada(flyout):
    normal = ui_qt.build_stylesheet(flyout._dark)
    flyout.glass_finder = lambda *_: BLUR
    with patch.object(ui_qt, "apply_effect", return_value=True) as effect:
        flyout.open_panel()
        assert "rgba(60, 60, 60, 150)" in flyout.styleSheet()
        flyout.hide()
        flyout.glass_finder = lambda *_: None
        flyout.open_panel()
    assert [c.args[1] for c in effect.call_args_list] == [BLUR, None]
    assert flyout.styleSheet() == normal


def test_windows_recusa_o_vidro(flyout):
    flyout.glass_finder = lambda *_: BLUR
    with patch.object(ui_qt, "apply_effect", return_value=False):
        flyout.open_panel()
    assert flyout.styleSheet() == ui_qt.build_stylesheet(flyout._dark)


@pytest.mark.parametrize("dark", [True, False])
@pytest.mark.parametrize("measured", [None, MeasuredBackdrop.gray(20, 90)])
def test_quadro_e_leve_mas_legivel(dark, measured):
    text, subtext = ui_qt.PANEL_INK[dark]
    tint = readable_tint((60, 60, 60, 77) if dark else (243, 243, 243, 102), text, measured)
    surface = light_surface(tint, dark, text, subtext, measured)
    for behind in measured.backdrops() if measured else ((0, 0, 0), (255, 255, 255)):
        for glass in glass_under(tint, behind):
            block = composite(surface, glass)
            faint = composite((*text, round(255 * FAINT)), block)
            assert contrast_ratio(faint, block) >= 4.5
            assert contrast_ratio(subtext, block) >= 3
    if dark and measured:
        assert surface[3] < 140  # o papel de parede aparece


def test_so_a_bateria_baixa_leva_o_fundo_denso(flyout):
    from desk_ctrl.battery_common import BatteryReading
    from desk_ctrl.tray import AppState

    flyout._glass = Glass("blur", (60, 60, 60, 80), (32, 32, 32, 90), (45, 45, 45, 231))
    flyout.apply_state(AppState(batteries=(
        BatteryReading("a", "Mouse", 80, "battery", True, "xenta"),
        BatteryReading("b", "Teclado", 9, "battery", True, "aula"),
    )))  # fmt: skip
    assert [p.reading.low_battery for p in flyout._battery_pills] == [False, True]
    assert [p.surface[3] for p in flyout._battery_pills] == [90, 231]
