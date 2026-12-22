"""Aviso de versão nova nas telas: Configurações, menu do widget e aviso do Windows."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication, QPushButton
from test_unificado import Harness, wait_for

from desk_ctrl import app_setup
from desk_ctrl.config import Config, from_dict
from desk_ctrl.display_settings import DisplaySettings
from desk_ctrl.hub_settings import HubSettingsWindow
from desk_ctrl.update_check import STATE_NAME, UpdateCheck
from desk_ctrl.updater import Updater


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _window(
    config: Config | None = None, latest: str | None = None, installed: bool = False
) -> HubSettingsWindow:
    return HubSettingsWindow(
        config or Config(),
        DisplaySettings(),
        False,
        save=lambda *_: None,
        save_display=lambda *_: None,
        apply_autostart=lambda *_: None,
        updater=Updater(
            lambda: SimpleNamespace(available=lambda: latest), installed=lambda: installed
        ),
    )


def test_a_consulta_vem_ligada_e_aceita_so_sim_ou_nao():
    assert Config().check_updates is True
    assert from_dict({"check_updates": False}).check_updates is False
    assert from_dict({"check_updates": "não"}).check_updates is True


def test_configuracoes_sem_versao_nova_deixam_procurar(qapp):
    window = _window()
    assert window.about_card.hint.text() == "Veja se já saiu uma versão nova."
    assert window.about_card.findChild(QPushButton).text() == "Procurar atualização"


def test_desinstalar_pelas_configuracoes(qapp, monkeypatch):
    assert not _window().uninstall_button.isEnabled()  # rodando pelo código
    abertos = []
    monkeypatch.setattr(app_setup, "uninstaller", lambda: "unins000.exe")
    monkeypatch.setattr(app_setup, "uninstall", lambda: abertos.append(1))
    _window().uninstall_button.click()
    assert abertos == [1]


def test_configuracoes_mostram_a_versao_nova(qapp):
    window = _window(latest="0.2.0")
    assert window.about_card.hint.text().startswith("A versão 0.2.0 está disponível.")
    assert window.update_button.text() == "Baixar a 0.2.0"
    assert _window(latest="0.2.0", installed=True).update_button.text() == "Atualizar para a 0.2.0"


def test_o_interruptor_grava_a_escolha(qapp):
    config = Config(check_updates=False)
    window = _window(config)
    assert window.check_updates.isChecked() is False
    window.check_updates.setChecked(True)
    assert window.current_config(config).check_updates is True


class _Updates(UpdateCheck):
    def __init__(self, tmp_path, respostas):
        self.consultas = 0

        def fetch():
            self.consultas += 1
            return respostas.pop(0)

        super().__init__(tmp_path / STATE_NAME, fetch, lambda: 1000.0, "0.1.5")


@pytest.fixture
def app(qapp, monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    harness = Harness(qapp, monkeypatch, tmp_path)
    harness.avisos = []
    monkeypatch.setattr(
        harness.controller, "show_message", lambda *texts: harness.avisos.append(texts)
    )
    yield harness
    harness.close()


def test_sem_a_consulta_ligada_ao_app_o_menu_nao_mostra_nada(app):
    assert app.host.updates is None  # os testes nunca vão à internet
    app.host._check_update()
    assert app.host.update_action.isVisible() is False


def test_versao_nova_aparece_no_menu_e_avisa_uma_vez(app, tmp_path):
    app.host.updates = _Updates(tmp_path, ["0.2.0"])
    app.host._check_update()
    assert wait_for(lambda: app.host.update_action.isVisible())
    assert app.host.update_action.text() == "Baixar a 0.2.0"
    assert [title for title, _ in app.avisos] == ["Desk-ctrl 0.2.0 disponível"]
    app.host._show_update()
    assert len(app.avisos) == 1
    assert app.host._known_update() == "0.2.0"  # o que as Configurações mostram


def test_versao_igual_nao_mostra_nada(app, tmp_path):
    app.host.updates = updates = _Updates(tmp_path, ["0.1.5"])
    app.host._check_update()
    assert wait_for(lambda: not updates.due())
    QApplication.processEvents()
    assert app.host.update_action.isVisible() is False and app.avisos == []


def test_desligado_nas_configuracoes_nao_consulta_nem_mostra(app, tmp_path):
    app.host.updates = updates = _Updates(tmp_path, ["0.2.0"])
    updates.check()
    app.host._show_update(notify=False)
    assert app.host.update_action.isVisible() is True
    app.cfg = replace(app.cfg, check_updates=False)
    app.host._on_settings_saved(app.cfg, app.host.display)
    assert app.host.update_action.isVisible() is False
    assert app.host._known_update() is None
    updates._state.clear()  # mesmo com a consulta vencida
    app.host._check_update()
    assert updates.consultas == 1


def test_o_que_a_ultima_abertura_sabia_aparece_sem_aviso_do_windows(app, tmp_path):
    antes = _Updates(tmp_path, ["0.2.0"])
    antes.check()
    antes.should_notify()
    app.host.updates = _Updates(tmp_path, [])
    app.host._show_update(notify=False)
    assert app.host.update_action.isVisible() is True and app.avisos == []
