"""Página Janelas das Configurações e o AltSnap no app: baixar, ligar e mudar opções."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication
from test_altsnap import _zip
from test_unificado import Harness, wait_for

from desk_ctrl import altsnap
from desk_ctrl.config import Config, from_dict
from desk_ctrl.display_settings import DisplaySettings
from desk_ctrl.hub_settings import HubSettingsWindow


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def chamadas(monkeypatch):
    """Nenhum teste abre, fecha ou baixa o AltSnap de verdade."""
    feitas = []
    monkeypatch.setattr(altsnap, "reload", lambda folder=None: feitas.append("reload"))
    monkeypatch.setattr(altsnap, "open_own_settings", lambda: feitas.append("opcoes") or False)
    monkeypatch.setattr(
        altsnap, "download_and_install", lambda folder=None: altsnap.install(_zip())
    )
    return feitas


def _window(config: Config | None = None, changed=lambda: None) -> HubSettingsWindow:
    window = HubSettingsWindow(
        config or Config(),
        DisplaySettings(),
        False,
        save=lambda *_: None,
        save_display=lambda *_: None,
        apply_autostart=lambda *_: None,
        altsnap_changed=changed,
    )
    window.show()
    window.nav.setCurrentRow(window.pages["Janelas"])
    QApplication.processEvents()
    return window


def test_a_opcao_vem_desligada():
    assert Config().altsnap_enabled is False
    assert from_dict({"altsnap_enabled": True}).altsnap_enabled is True
    assert from_dict({"altsnap_enabled": 1}).altsnap_enabled is False


def test_sem_o_altsnap_a_pagina_so_oferece_baixar(qapp, chamadas):
    window = _window()
    assert window._altsnap_install_card.isVisible()
    assert not any(card.isVisible() for card in window._altsnap_cards)


def test_baixar_instala_liga_e_mostra_as_opcoes(qapp, chamadas):
    avisos = []
    window = _window(changed=lambda: avisos.append(1))
    window.altsnap_button.click()
    assert wait_for(altsnap.installed)
    assert wait_for(lambda: not window._altsnap_install_card.isVisible())
    assert all(card.isVisible() for card in window._altsnap_cards)
    assert window.altsnap_switch.isChecked()  # quem baixou quer usar
    assert window.current_config(Config()).altsnap_enabled is True
    assert window.error_label.isHidden()


def test_baixar_com_a_opcao_ja_ligada_abre_na_hora(qapp, chamadas):
    avisos = []
    window = _window(Config(altsnap_enabled=True), changed=lambda: avisos.append(1))
    window.altsnap_button.click()
    assert wait_for(lambda: avisos == [1])


def test_falha_ao_baixar_aparece_na_janela_e_deixa_tentar_de_novo(qapp, chamadas, monkeypatch):
    def falha(folder=None):
        raise altsnap.AltSnapError("Não foi possível baixar o AltSnap: sem rede")

    monkeypatch.setattr(altsnap, "download_and_install", falha)
    window = _window()
    window.altsnap_button.click()
    assert wait_for(lambda: window.error_label.isVisible())
    assert "sem rede" in window.error_label.text()
    assert window.altsnap_button.isEnabled() and window.altsnap_button.text() == "Baixar"
    assert window._altsnap_install_card.isVisible()


def test_a_pagina_mostra_o_que_esta_no_arquivo_do_altsnap(qapp, chamadas):
    altsnap.install(_zip())
    altsnap.write_option("Input", "RMB", "Close")
    altsnap.write_option("General", "Aero", "0")
    altsnap.write_option("Input", "MMB", "StackList2")  # escolhido na janela do AltSnap
    window = _window()
    assert window.altsnap_options["RMB"].currentData() == "Close"
    assert window.altsnap_options["LMB"].currentData() == "Move"
    assert window.altsnap_options["Aero"].isChecked() is False
    assert window.altsnap_options["MMB"].currentText() == "Personalizado (StackList2)"
    assert chamadas == []  # só abrir a página não grava nem recarrega


def test_mudar_uma_opcao_grava_no_arquivo_e_recarrega(qapp, chamadas):
    altsnap.install(_zip())
    window = _window()
    box = window.altsnap_options["Scroll"]
    box.setCurrentIndex(box.findData("Volume"))
    window.altsnap_options["Aero"].setChecked(False)
    assert altsnap.read_option("Input", "Scroll") == "Volume"
    assert altsnap.read_option("General", "Aero") == "0"
    assert chamadas == ["reload", "reload"]
    assert not window._apply_timer.isActive()  # nada disto vai para o config.json


def test_abrir_as_opcoes_do_altsnap_fechado_explica(qapp, chamadas):
    altsnap.install(_zip())
    window = _window()
    window._open_altsnap_settings()
    assert chamadas == ["opcoes"]
    assert window.error_label.text() == "Ative o AltSnap para abrir as opções dele."


class _Gerente:
    def __init__(self, erro: OSError | None = None) -> None:
        self.pedidos, self.fechado, self.erro = [], 0, erro

    def sync(self, enabled: bool) -> None:
        self.pedidos.append(enabled)
        if self.erro:
            raise self.erro

    def close(self) -> None:
        self.fechado += 1


@pytest.fixture
def app(qapp, monkeypatch, tmp_path: Path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    harness = Harness(qapp, monkeypatch, tmp_path)
    yield harness
    harness.close()


def test_sem_gerente_o_app_nunca_mexe_no_altsnap(app):
    assert app.host.windows is None
    app.host._sync_altsnap()


def test_o_app_abre_ao_iniciar_acompanha_a_opcao_e_fecha_ao_sair(app):
    app.host.windows = gerente = _Gerente()
    app.cfg = replace(app.cfg, altsnap_enabled=True)
    app.start()
    assert gerente.pedidos == [True]
    app.cfg = replace(app.cfg, altsnap_enabled=False)
    app.host._on_settings_saved(app.cfg, app.host.display)
    assert gerente.pedidos == [True, False]
    app.host.shutdown()
    assert gerente.fechado == 1


def test_altsnap_que_nao_abre_vira_aviso_e_o_app_segue(app):
    app.host.windows = _Gerente(altsnap.AltSnapError("Não foi possível abrir o AltSnap: negado"))
    app.cfg = replace(app.cfg, altsnap_enabled=True)
    app.start()
    assert wait_for(lambda: "AltSnap" in app.host.service.state.status_message)
