"""Página Luzes das Configurações e a barra de zona do Ambilight no painel."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QApplication

from desk_ctrl import altsnap, ui_qt
from desk_ctrl.config import Config
from desk_ctrl.display_settings import DisplaySettings
from desk_ctrl.hub_settings import HubSettingsWindow
from desk_ctrl.rgb_live import RgbConfigStore, RgbLiveConfig
from desk_ctrl.rgb_ms_argb import DEFAULT_CHANNELS
from desk_ctrl.settings_lights import LightsPage
from desk_ctrl.tray import AppState, MenuAction


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _page(config=None):
    aplicados, avisos = [], []
    page = LightsPage(config or RgbLiveConfig(), aplicados.append, avisos.append)
    return page, aplicados, avisos


def test_a_pagina_mostra_o_que_esta_gravado(qapp) -> None:
    config = RgbLiveConfig(
        active_channels=(1, 3),
        channel_led_counts={1: 40},
        ambilight_zone="left",
        channel_physical_leds={1: 26},
        ambilight_reverse=True,
        telemetry_port=5400,
        use_openrgb=False,
        use_ajazz=False,
    )
    page, aplicados, _ = _page(config)
    assert not page.openrgb.isChecked() and not page.ajazz.isChecked()
    assert page.zone.currentData() == "left"
    assert page.ambilight_reverse.isChecked() and not page.telemetry_reverse.isChecked()
    assert page.port.value() == 5400
    assert [n for n, box in page.channels.items() if box.isChecked()] == [1, 3]
    assert page.leds[1].value() == 40 and page.strip.value() == 26
    assert page.leds[2].value() == DEFAULT_CHANNELS[1].leds_const  # sem ajuste: o máximo
    assert page.current() == config
    page.flush()
    assert aplicados == []  # só abrir não regrava


def test_mudancas_sao_aplicadas_juntas(qapp) -> None:
    page, aplicados, avisos = _page()
    page.zone.setCurrentIndex(page.zone.findData("center"))
    page.port.setValue(5500)
    page.telemetry_reverse.setChecked(True)
    page.channels[4].setChecked(False)
    page.leds[1].setValue(30)
    page.strip.setValue(20)
    assert aplicados == []  # espera juntar
    page.flush()
    assert aplicados == [
        RgbLiveConfig(
            active_channels=(1, 2, 3),
            channel_led_counts={1: 30},
            ambilight_zone="center",
            channel_physical_leds={1: 20},
            telemetry_reverse=True,
            telemetry_port=5500,
        )
    ]
    assert avisos[-1] == ""
    page.flush()
    assert len(aplicados) == 1  # nada novo: não aplica de novo


@pytest.mark.parametrize("caso", ["sem canal", "fita maior que o canal"])
def test_combinacao_invalida_avisa_e_nao_aplica(qapp, caso) -> None:
    page, aplicados, avisos = _page()
    if caso == "sem canal":
        for box in page.channels.values():
            box.setChecked(False)
    else:
        page.leds[1].setValue(10)  # a fita continua no máximo
    page.flush()
    assert aplicados == [] and avisos[-1]
    page.channels[1].setChecked(True)
    page.strip.setValue(5)
    page.flush()
    assert len(aplicados) == 1 and avisos[-1] == ""


def test_falha_ao_aplicar_aparece_e_deixa_tentar_de_novo(qapp) -> None:
    vezes = []

    def aplica(config):
        vezes.append(config)
        if len(vezes) == 1:
            raise OSError("disco cheio")

    avisos = []
    page = LightsPage(RgbLiveConfig(), aplica, avisos.append)
    page.port.setValue(5600)
    page.flush()
    assert avisos == ["disco cheio"]
    page._touch()
    page.flush()
    assert len(vezes) == 2 and avisos[-1] == ""


def test_zona_mudada_no_painel_aparece_na_pagina_sem_regravar(qapp) -> None:
    page, aplicados, _ = _page()
    page.set_zone("right")
    assert page.zone.currentData() == "right" and not page._timer.isActive()
    page.flush()
    assert aplicados == []
    page.port.setValue(5700)
    page.set_zone("left")  # com mudança na espera, o que o usuário mexeu na página vale
    assert page.zone.currentData() == "right"


@pytest.fixture
def janela(qapp, monkeypatch, tmp_path):
    monkeypatch.setattr(altsnap, "reload", lambda folder=None: None)
    store = RgbConfigStore(tmp_path / "rgb_config.json")
    window = HubSettingsWindow(
        Config(),
        DisplaySettings(),
        False,
        save=lambda *_: None,
        save_display=lambda *_: None,
        apply_autostart=lambda *_: None,
        load_lights=store.load,
        apply_lights=store.save,
    )
    window.show()
    window.nav.setCurrentRow(window.pages["Luzes"])
    QApplication.processEvents()
    return window, store


def test_as_configuracoes_tem_a_pagina_luzes(janela) -> None:
    window, store = janela
    assert window.stack.currentWidget() is window.lights
    window.lights.port.setValue(5800)
    assert not window._apply_timer.isActive()  # não é do config.json
    window.close()  # fechar grava o que estava na espera
    assert store.load().telemetry_port == 5800


def test_erro_da_pagina_luzes_aparece_na_janela(janela) -> None:
    window, store = janela
    for box in window.lights.channels.values():
        box.setChecked(False)
    window.lights.flush()
    assert "canal" in window.error_label.text() and not window.error_label.isHidden()
    assert not store.path.exists()


def test_barra_de_zona_so_aparece_no_ambilight(qapp) -> None:
    submit = Mock()
    flyout = ui_qt.DeskCtrlFlyout(submit)
    flyout.show()
    base = AppState(rgb_modes=AppState().rgb_modes + (("ambilight", "Ambilight"),))
    flyout.show_tab("lights")
    flyout.apply_state(replace(base, rgb_mode="static"))
    assert not flyout.case.zone_bar.isVisible()
    flyout.apply_state(replace(base, rgb_mode="ambilight", ambilight_zone="center"))
    assert flyout.case.zone_bar.isVisible()
    assert [k for k, b in flyout.case.zone_buttons.items() if b.property("selected")] == ["center"]
    assert flyout.case.mode_button.text().startswith("Ambilight")
    flyout.case.zone_buttons["left"].click()
    assert submit.call_args.args[0] == MenuAction("rgb_ambilight_zone", "left")
    flyout.apply_state(replace(base, rgb_mode="ambilight", rgb_off=True))
    assert not flyout.case.zone_bar.isVisible()
    flyout.close()
    flyout.deleteLater()



def test_zona_antiga_do_painel_nao_desfaz_a_que_acabou_de_ser_aplicada(qapp) -> None:
    page, aplicados, _ = _page()
    page.zone.setCurrentIndex(page.zone.findData("right"))
    page.flush()
    assert aplicados[-1].ambilight_zone == "right"
    page.set_zone("full")  # o serviço ainda não processou: o estado diz a zona de antes
    assert page.zone.currentData() == "right"
    page.set_zone("right")  # agora chegou
    page.set_zone("left")  # e uma troca de verdade pelo painel volta a aparecer
    assert page.zone.currentData() == "left"


def test_gravar_o_resto_nao_apaga_o_erro_da_pagina_luzes(janela) -> None:
    window, _ = janela
    for box in window.lights.channels.values():
        box.setChecked(False)
    window.lights.flush()
    window.apply_now()  # o prazo das outras páginas vence logo depois
    assert "canal" in window.error_label.text()
    window.lights.channels[1].setChecked(True)
    window.lights.flush()
    assert window.error_label.text() == "" and window.lights.problem == ""


def test_fechar_com_ajuste_invalido_avisa_uma_vez_antes_de_descartar(janela) -> None:
    window, store = janela
    for box in window.lights.channels.values():
        box.setChecked(False)
    assert not window.close() and window.isVisible()
    assert "Feche de novo" in window.error_label.text()
    assert window.close() and not store.path.exists()


def _estragar_luzes(window) -> None:
    for box in window.lights.channels.values():
        box.setChecked(False)


def test_aviso_de_descarte_volta_depois_de_corrigir(janela) -> None:
    window, _ = janela
    _estragar_luzes(window)
    assert not window.close()
    window.lights.channels[1].setChecked(True)
    window.lights.flush()
    assert window.error_label.text() == ""
    _estragar_luzes(window)
    assert not window.close()  # problema novo, aviso novo
    assert "Feche de novo" in window.error_label.text()


def test_falha_ao_gravar_as_configuracoes_segura_a_janela(janela, monkeypatch) -> None:
    window, _ = janela
    gravadas, real = [], window._save_display

    def cheio(settings) -> None:
        raise OSError("disco cheio")

    monkeypatch.setattr(window, "_save_display", cheio)
    window.event_delay.setValue(window.event_delay.value() + 1)
    window.apply_now()  # o prazo venceu e falhou; fechar tenta de novo e avisa
    assert not window.close() and window.isVisible()
    assert "disco cheio" in window.error_label.text()
    assert "Feche de novo" in window.error_label.text()
    monkeypatch.setattr(window, "_save_display", lambda s: (gravadas.append(s), real(s)))
    assert window.close() and len(gravadas) == 1  # voltou a dar certo: grava em vez de descartar


def test_luzes_validas_nao_escondem_a_falha_do_altsnap(janela, monkeypatch) -> None:
    from desk_ctrl import altsnap

    window, store = janela

    def ocupado(*_args) -> None:
        raise altsnap.AltSnapError("AltSnap.ini em uso")

    monkeypatch.setattr(altsnap, "write_option", ocupado)
    window._altsnap_pending[altsnap.OPTIONS[0].id] = altsnap.OPTIONS[0]
    window.lights.port.setValue(5801)
    assert not window.close() and window.isVisible()
    assert "em uso" in window.error_label.text()
    assert store.load().telemetry_port == 5801
    assert window.close()


def test_redefinir_fecha_mesmo_com_falha_anterior(janela, monkeypatch) -> None:
    from desk_ctrl import hub_settings

    window, _ = janela
    gravadas = []
    monkeypatch.setattr(window, "_save_display", gravadas.append)
    monkeypatch.setattr(
        hub_settings.QMessageBox,
        "question",
        lambda *_: hub_settings.QMessageBox.StandardButton.Yes,
    )
    window._save_problem = "falhou antes"
    _estragar_luzes(window)
    window._reset()
    assert not window.isVisible()
    assert gravadas == [hub_settings.DisplaySettings()]  # nada antigo por cima


def test_monitor_novo_nao_fecha_a_janela_com_mudanca_por_gravar() -> None:
    from desk_ctrl.hub_settings import HubSettingsOpener, HubSettingsWindow

    window = Mock(spec=HubSettingsWindow)
    window.place.return_value = (2, 1)
    window.save_pending.return_value = "Deixe ao menos um canal ligado."
    dono = Mock()
    HubSettingsOpener._rebuild(dono, window)
    HubSettingsOpener._rebuild(dono, window)
    window.close.assert_not_called()
    dono.open.assert_not_called()
    window.save_pending.return_value = ""
    HubSettingsOpener._rebuild(dono, window)
    window.close.assert_called_once_with()
    dono.open.assert_called_once()
    dono.open.return_value.go_to.assert_called_once_with(2, 1)  # na mesma aba


# -- de onde vem o som do modo Música --

FONES, MICROFONE = "{0.0.0.00000000}.{fones}", "{0.0.1.00000000}.{mic}"
SONS = ((FONES, "Saída: Fones"), (MICROFONE, "Entrada: Microfone"))


def _pagina_de_som(gravado, *listas):
    aplicados, listas = [], list(listas)
    config = RgbLiveConfig(music_source=gravado)
    page = LightsPage(config, aplicados.append, sources=lambda: listas.pop(0))
    return page, aplicados


def _nomes(page):
    return [page.source.itemText(i) for i in range(page.source.count())]


def test_o_som_segue_o_windows_ate_o_usuario_escolher(qapp) -> None:
    page, aplicados = _pagina_de_som("", SONS)
    page.show()
    assert page.source.currentData() == "" and "Windows" in page.source.currentText()
    assert _nomes(page)[1:] == ["Saída: Fones", "Entrada: Microfone"]
    page.flush()
    assert aplicados == []  # abrir a lista não regrava
    page.source.setCurrentIndex(page.source.findData(MICROFONE))
    page.flush()
    assert [c.music_source for c in aplicados] == [MICROFONE]
    page.close()


def test_aparelho_de_som_desligado_continua_escolhido(qapp) -> None:
    page, aplicados = _pagina_de_som(FONES, (), SONS)
    page.show()
    assert page.source.currentData() == FONES and "desligado" in page.source.currentText()
    page.hide()
    page.show()  # ligado de novo: aparece com o nome, uma vez só
    assert page.source.currentText() == "Saída: Fones" and len(_nomes(page)) == 3
    page.flush()
    assert aplicados == []
    page.close()


def test_canal_desligado_esmaece_os_leds_dele(janela) -> None:
    window, _ = janela
    luzes = window.lights
    assert luzes.leds[1].isEnabled() and luzes.strip.isEnabled()
    luzes.channels[1].setChecked(False)
    assert not luzes.leds[1].isEnabled() and not luzes.strip.isEnabled()
    assert luzes.leds[2].isEnabled()
    assert luzes.leds[2].accessibleName() == "LEDs do canal 2"
