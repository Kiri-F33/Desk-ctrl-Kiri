"""O vidro do painel: legibilidade, escolha do efeito e troca com o painel aberto."""

from unittest.mock import Mock, patch

import pytest
from PySide6.QtWidgets import QApplication

from desk_ctrl import ui_qt
from desk_ctrl.glass import Glass, panel_glass, readable_tint
from desk_ctrl.material import Material, contrast_ratio, glass_under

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
