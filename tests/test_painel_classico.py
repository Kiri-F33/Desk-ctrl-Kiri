"""O painel clássico: tudo à vista, sem abas nem os controles do teclado."""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication

from desk_ctrl import motion, ui_qt
from desk_ctrl.battery_common import BatteryReading
from desk_ctrl.config import PANEL_CLASSICO, PANEL_NOVO, Config, from_dict
from desk_ctrl.glass import Glass
from desk_ctrl.hub_settings import HubSettingsWindow
from desk_ctrl.monitors_ddcci import MonitorInfo
from desk_ctrl.rgb_live import LIVE_RGB_MODES
from desk_ctrl.tray import AppState, MenuAction
from desk_ctrl.ui_classic import (
    PILL_HEIGHT,
    BatteryPill,
    ClassicFlyout,
    classic_stylesheet,
)

ESTADO = AppState(
    monitors=(
        MonitorInfo("a", "LG FULL HD", True, 74, 0, 100),
        MonitorInfo("b", "SMT22A550", False, 56, 0, 100),
    ),
    rgb_available=True,
    rgb_mode="static",
    rgb_modes=AppState().rgb_modes + LIVE_RGB_MODES,
    kb_link="cable",
    kb_live=LIVE_RGB_MODES,
)


def _baterias(quantas: int) -> tuple[BatteryReading, ...]:
    return tuple(
        BatteryReading(f"m{i}", f"Mouse {i}", 50 + i, "charging", True, "xenta")
        for i in range(quantas)
    )


@pytest.fixture
def painel():
    app = QApplication.instance() or QApplication([])
    if app.platformName() == "offscreen":  # nasce sem fonte nenhuma, e as larguras sairiam erradas
        for name in ("segoeui.ttf", "seguisym.ttf"):
            QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts" / name))
    pedidos = []
    flyout = ClassicFlyout(pedidos.append)
    flyout._meter = None
    flyout.pedidos = pedidos
    flyout.apply_state(ESTADO)
    flyout.show()
    app.processEvents()
    yield flyout
    flyout.hide()
    flyout.deleteLater()


def test_mostra_tudo_de_uma_vez_sem_abas_nem_teclado(painel) -> None:
    assert all(pagina.isVisible() for pagina in painel._pages.values())
    assert painel.case.isVisible() and painel.case.mode_button.isVisible()
    assert painel._light_title.text() == "Gabinete"
    teclado = painel.keyboard
    for parte in (painel._tab_bar, painel._light_bar, teclado, teclado.mode_button,
                  teclado.off_button, painel._halo):  # fmt: skip
        assert not parte.isVisible()
    assert not teclado.view._timer.isActive()
    assert painel.fitted_size().width() == painel.width() == 300
    assert painel.minimumSizeHint().width() <= 300


def test_sem_gabinete_a_parte_dele_some(painel) -> None:
    alto = painel.fitted_size().height()
    painel.apply_state(replace(ESTADO, rgb_available=False))
    assert not painel._pages["lights"].isVisible() and not painel.case.mode_button.isVisible()
    assert painel._pages["batteries"].isVisible() and painel._pages["monitors"].isVisible()
    assert painel.fitted_size().height() < alto
    painel.apply_state(ESTADO)
    assert painel.fitted_size().height() == alto


def test_as_baterias_em_linhas_nao_mudam_a_altura_ate_quatro(painel) -> None:
    alturas = set()
    for quantas in range(5):
        painel.apply_state(replace(ESTADO, batteries=_baterias(quantas)))
        QApplication.processEvents()
        alturas.add(painel.fitted_size().height())
        pilulas = painel._battery_rings
        assert len(pilulas) == quantas and all(type(p) is BatteryPill for p in pilulas)
        assert {p.height() for p in pilulas} <= {PILL_HEIGHT}
        assert len({p.x() for p in pilulas}) == min(quantas, 1 if quantas < 3 else 2)
    assert len(alturas) == 1


@pytest.mark.parametrize("estilo", ["sweep", "breathe", "stripes", ""])
@pytest.mark.parametrize("escuro", [True, False])
def test_a_carga_se_desenha_em_todas_as_animacoes(painel, monkeypatch, estilo, escuro) -> None:
    monkeypatch.setattr(motion, "style", lambda bloco: estilo if bloco == "charging" else "")
    painel.apply_theme(escuro)
    painel.apply_state(replace(ESTADO, batteries=_baterias(1)))
    pilula = painel._battery_rings[0]
    painel._advance_charge()
    foto = pilula.grab().toImage()
    escala = foto.width() / pilula.width()

    def cor(parte):
        return foto.pixelColor(round(pilula.width() * parte * escala), round(4 * escala))

    cheia, vazia = cor(0.4), cor(0.75)  # carga em 50%
    assert cheia.green() - cheia.red() > 10 + vazia.green() - vazia.red()


def test_os_controles_mandam_o_mesmo_que_no_painel_novo(painel) -> None:
    painel.apply_state(replace(ESTADO, batteries=_baterias(1)))
    painel.case.mode_actions["ambilight"].trigger()
    painel.case.off_button.click()
    painel._sliders["a"][0].setValue(30)
    painel._flush_brightness()
    assert painel.pedidos[:2] == [MenuAction("rgb_mode", "ambilight"), MenuAction("rgb_off")]
    assert [(p.value, p.device_name) for p in painel.pedidos[2:]] == [(30, "a")]


def test_vidro_e_temas_usam_a_folha_do_classico(painel) -> None:
    painel.hide()
    vidro = Glass("blur", (60, 60, 60, 150), (45, 45, 45, 231))
    painel.glass_finder = lambda *_: vidro
    with patch.object(ui_qt, "apply_effect", return_value=True):
        painel.open_panel()
        assert painel.styleSheet() == classic_stylesheet(True, vidro)
        assert "rgba(60, 60, 60, 150)" in painel.styleSheet()
        painel.glass_finder = None
        painel.apply_theme(False)
    assert painel.styleSheet() == classic_stylesheet(False) != ui_qt.build_stylesheet(False)


def test_a_escolha_invalida_volta_ao_painel_novo() -> None:
    assert Config().panel_style == PANEL_NOVO
    assert from_dict({"panel_style": PANEL_CLASSICO}).panel_style == PANEL_CLASSICO
    for valor in ("xyz", 3, None):
        assert from_dict({"panel_style": valor}).panel_style == PANEL_NOVO


def test_a_opcao_nas_configuracoes_e_salva() -> None:
    from test_monitores_avancado import window

    QApplication.instance() or QApplication([])
    made = window()
    assert isinstance(made.window, HubSettingsWindow)
    escolha = made.window.panel_style
    assert escolha.currentData() == PANEL_NOVO
    escolha.setCurrentIndex(escolha.findData(PANEL_CLASSICO))
    made.window.apply_now()
    assert made.config[-1].panel_style == PANEL_CLASSICO
