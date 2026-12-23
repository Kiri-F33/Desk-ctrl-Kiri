"""Abas do painel, controles do teclado e o desenho dele."""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication

from desk_ctrl import ajazz_light, keyboard_view, motion
from desk_ctrl.ajazz_effects import AHEAD, BACK, EFFECTS, KeyboardChoice
from desk_ctrl.battery_common import BatteryReading
from desk_ctrl.monitors_ddcci import MonitorInfo
from desk_ctrl.rgb_live import LIVE_RGB_MODES
from desk_ctrl.tray import AppState, MenuAction
from desk_ctrl.ui_qt import DeskCtrlFlyout

SO_GABINETE = AppState(rgb_available=True, rgb_modes=AppState().rgb_modes + LIVE_RGB_MODES)
OS_DOIS = replace(SO_GABINETE, kb_link="cable", kb_live=LIVE_RGB_MODES)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    if app.platformName() == "offscreen":  # nasce sem fonte nenhuma, e as larguras sairiam erradas
        for name in ("segoeui.ttf", "seguisym.ttf", "verdana.ttf", "verdanab.ttf"):
            QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts" / name))
    return app


@pytest.fixture
def painel(qapp):
    pedidos = []
    flyout = DeskCtrlFlyout(pedidos.append)
    flyout.pedidos = pedidos
    flyout.apply_state(OS_DOIS)
    flyout.show_tab("lights")
    flyout.show_light("keyboard")
    flyout.show()
    qapp.processEvents()
    yield flyout
    flyout.hide()
    flyout.deleteLater()


def _com(**escolha) -> AppState:
    return replace(OS_DOIS, keyboard=KeyboardChoice(**escolha))


# -- abas --


def test_abre_nas_baterias_e_cada_aba_mostra_so_a_sua_parte(qapp) -> None:
    flyout = DeskCtrlFlyout(lambda _: None)
    flyout.apply_state(OS_DOIS)
    trocas = []
    flyout.page_changed.connect(lambda: trocas.append(flyout._tab))
    assert not flyout._pages["batteries"].isHidden()
    for aba in ("monitors", "lights", "batteries"):
        flyout._tabs[aba].click()
        assert [k for k, p in flyout._pages.items() if not p.isHidden()] == [aba]
        assert [k for k, b in flyout._tabs.items() if b.property("selected")] == [aba]
    flyout._tabs["batteries"].click()  # a mesma de novo não mexe na janela
    assert trocas == ["monitors", "lights", "batteries"]
    flyout.deleteLater()


def test_a_aba_luzes_so_oferece_os_aparelhos_que_existem(painel) -> None:
    assert painel._light_bar.isVisible() and painel.keyboard.isVisible()
    assert painel._light_title.text() == "Luzes" and not painel.case.isVisible()
    painel.apply_state(SO_GABINETE)
    assert not painel._light_bar.isVisible() and painel.case.isVisible()
    assert painel._light_title.text() == "Gabinete"
    painel.apply_state(replace(OS_DOIS, rgb_available=False))
    assert painel._light_title.text() == "Teclado" and painel.keyboard.isVisible()
    assert "case" not in painel.keyboard.mode_actions  # não há gabinete para acompanhar
    painel.apply_state(AppState(rgb_available=False))
    assert not painel._tabs["lights"].isVisible() and painel._pages["monitors"].isVisible()


# -- teclado --


def test_o_menu_traz_os_modos_vivos_e_todos_os_efeitos_do_teclado(painel) -> None:
    acoes = painel.keyboard.mode_actions
    assert list(acoes) == ["case", *dict(LIVE_RGB_MODES), *EFFECTS]
    acoes["rain"].trigger()
    assert painel.pedidos == [MenuAction("kb_set", {"mode": "rain"})]


def test_cada_controle_pede_a_sua_mudanca(painel) -> None:
    painel.apply_state(_com(mode="wave", effect="wave"))
    teclado = painel.keyboard
    teclado.speed_buttons[5].click()
    teclado.level_buttons[0x02].click()
    teclado.way_buttons[BACK].click()
    teclado.rainbow.click()
    teclado.off_button.click()
    assert [p.value for p in painel.pedidos] == [
        {"speed": 5},
        {"brightness": 0x02},
        {"direction": BACK},
        {"rainbow": False},
        {"off": True},
    ]


def test_so_aparece_o_que_o_efeito_aceita(painel) -> None:
    teclado = painel.keyboard

    def visto(**escolha):
        painel.apply_state(_com(**escolha))
        return (
            teclado.speed_row.isVisible(),
            "".join(b.text() for b in teclado.way_buttons.values() if b.isVisible()),
            teclado.level_bar.isVisible(),
            teclado.rainbow.isVisible(),
            teclado.zone_bar.isVisible(),
        )

    assert visto(mode="fixed", effect="fixed") == (False, "", True, True, False)
    assert visto(mode="wave", effect="wave") == (True, "←→", True, True, False)
    assert visto(mode="scroll", effect="scroll") == (True, "↑↓", True, True, False)
    assert visto(mode="breath", effect="breath") == (True, "", True, True, False)
    assert visto(mode="spectrum", effect="spectrum") == (True, "", True, False, False)
    assert visto(mode="ambilight") == (False, "", True, False, True)
    assert visto() == (False, "", False, False, False)  # junto do gabinete


def test_os_avisos_do_teclado(painel) -> None:
    nota = painel.keyboard.note
    painel.apply_state(_com(mode="wave", effect="wave"))
    assert not nota.isVisible()
    painel.apply_state(replace(_com(mode="wave", effect="wave"), kb_waiting=True))
    assert "dormindo" in nota.text() and nota.isVisible()
    painel.apply_state(replace(_com(mode="ambilight"), kb_link="radio"))
    assert "Sem o cabo" in nota.text() and not painel.keyboard.level_bar.isVisible()
    painel.apply_state(replace(_com(mode="music"), kb_link="radio"))
    assert not nota.isVisible()  # as barras são as mesmas com e sem o cabo


def test_nada_fica_cortado_na_largura_do_painel(painel) -> None:
    for chave in EFFECTS:
        painel.apply_state(_com(mode=chave, effect=chave))
        assert painel.minimumSizeHint().width() <= painel.width(), chave
        cabecalho = painel.keyboard.mode_button
        assert cabecalho.width() >= cabecalho.minimumSizeHint().width(), chave


# -- desenho --


def test_o_desenho_tem_as_mesmas_luzes_do_teclado() -> None:
    desenhadas = [tecla.number for tecla in keyboard_view.KEYS]
    assert len(set(desenhadas)) == len(desenhadas) == 81
    # A 110 só existe nos teclados com o Enter alto; o desenho é do modelo sem ela.
    assert set(ajazz_light.PLACES) - set(desenhadas) == {110}


@pytest.mark.parametrize("efeito", EFFECTS)
def test_todo_efeito_se_desenha_dentro_dos_limites(efeito) -> None:
    teto = (10, 200, 30) if EFFECTS[efeito].tints else (255, 255, 255)
    for direcao in (AHEAD, BACK):
        escolha = KeyboardChoice(efeito, efeito, (10, 200, 30), False, direction=direcao)
        for tempo in (0.0, 0.7, 13.3):
            for tecla in keyboard_view.KEYS:
                cor = keyboard_view.effect_color(escolha, tecla, tempo)
                assert all(-0.01 <= c <= m + 0.01 for c, m in zip(cor, teto, strict=True))


@pytest.mark.parametrize(
    ("efeito", "teclas"),
    [
        ("wave", range(56, 66)),  # A–L: medido no teclado, 0 anda para a direita
        ("flow", range(56, 66)),
        ("tilt", range(56, 66)),
        ("scroll", (2, 20, 38, 56, 74)),  # F1 até Z: para baixo
        ("spin", (92, 93, 94, 95)),  # embaixo do centro, para a direita: anti-horário
    ],
)
def test_o_desenho_anda_para_o_mesmo_lado_que_o_teclado(efeito, teclas) -> None:
    por_numero = {tecla.number: tecla for tecla in keyboard_view.KEYS}
    for direcao, sinal in ((AHEAD, 1), (BACK, -1)):
        escolha = KeyboardChoice(efeito, efeito, (0, 0, 255), False, direction=direcao)

        def brilho(numero, tempo, escolha=escolha):
            return keyboard_view.effect_color(escolha, por_numero[numero], tempo)[2]

        votos = 0
        for passo in range(400):
            tempo, depois = passo * 0.05, passo * 0.05 + 0.1
            for a, b in zip(teclas, list(teclas)[1:], strict=False):
                # Andando de `a` para `b`, o que está em `a` agora aparece em `b` logo depois.
                votos += brilho(a, tempo) * brilho(b, depois) - brilho(b, tempo) * brilho(a, depois)
        assert votos * sinal > 0, (efeito, direcao)


def test_o_desenho_usa_a_cor_viva_e_so_anda_a_vista(painel, monkeypatch) -> None:
    vista = painel.keyboard.view
    vista.live_colors = lambda: dict.fromkeys(ajazz_light.PLACES, (255, 0, 0))
    painel.apply_state(_com(mode="ambilight"))
    assert vista._timer.isActive()
    assert set(vista._colors()) == {(255, 0, 0)}
    foto = vista.grab().toImage()
    espaco = next(tecla.box.center() for tecla in keyboard_view.KEYS if tecla.number == 94)
    escala = foto.width() / keyboard_view.WIDTH
    cor = foto.pixelColor(round(espaco.x() * escala), round(espaco.y() * escala))
    assert cor.red() > 200 and cor.green() < 40
    painel.show_light("case")
    assert not vista._timer.isActive()  # escondido, não gasta nada
    painel.show_light("keyboard")
    assert vista._timer.isActive()
    painel.apply_state(_com(mode="ambilight", off=True))
    assert not vista._timer.isActive() and set(vista._colors()) == {(0, 0, 0)}
    painel.apply_state(_com(mode="wave", effect="wave"))
    assert not vista._timer.isActive()  # sem animações, o efeito fica parado
    monkeypatch.setattr(motion, "allowed", True)
    painel.apply_state(_com(mode="wave", effect="wave", speed=5))
    assert vista._timer.isActive()


# -- altura --


def test_as_abas_tem_a_mesma_altura_e_so_o_teclado_cresce(painel) -> None:
    aparelhos = tuple(BatteryReading(k, k, 50, "battery", True, "mouse") for k in "abc")
    telas = tuple(MonitorInfo(f"D{n}", f"T{n}", n == 1, 50, 0, 100, f"id{n}") for n in (1, 2))
    estado = replace(OS_DOIS, batteries=aparelhos, monitors=telas)
    painel.apply_state(estado)
    alturas = {}
    for aba in ("batteries", "monitors"):
        painel.show_tab(aba)
        alturas[aba] = painel.fitted_size().height()
    painel.show_tab("lights")
    painel.show_light("case")
    for modo in ("default", "ambilight"):
        painel.apply_state(replace(estado, rgb_mode=modo))
        alturas[modo] = painel.fitted_size().height()
    assert len(set(alturas.values())) == 1, alturas
    painel.show_light("keyboard")
    assert painel.fitted_size().height() > alturas["batteries"]
