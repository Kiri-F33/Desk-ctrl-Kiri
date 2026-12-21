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
    return feitas


def _window(config: Config | None = None) -> HubSettingsWindow:
    window = HubSettingsWindow(
        config or Config(),
        DisplaySettings(),
        False,
        save=lambda *_: None,
        save_display=lambda *_: None,
        apply_autostart=lambda *_: None,
    )
    window.show()
    window.nav.setCurrentRow(window.pages["Janelas"])
    QApplication.processEvents()
    return window


def test_a_opcao_vem_desligada():
    assert Config().altsnap_enabled is False
    assert from_dict({"altsnap_enabled": True}).altsnap_enabled is True
    assert from_dict({"altsnap_enabled": 1}).altsnap_enabled is False


def test_abrir_a_pagina_deixa_o_altsnap_pronto_com_os_padroes(qapp, chamadas):
    window = _window()
    assert altsnap.up_to_date()
    assert window.altsnap_options["Input.LMB"].currentData() == "Move"
    assert window.altsnap_options["General.Aero"].isChecked() is True
    assert window.altsnap_switch.isChecked() is False and window.error_label.isHidden()
    window.altsnap_switch.setChecked(True)
    assert window.current_config(Config()).altsnap_enabled is True


def test_a_pagina_tem_um_controle_para_cada_opcao_com_o_valor_de_fabrica(qapp, chamadas):
    window = _window()
    assert set(window.altsnap_options) == {opt.id for opt in altsnap.OPTIONS}
    for opt in altsnap.OPTIONS:
        assert window._altsnap_value(opt) == opt.default, opt.id
    assert chamadas == [] and not window._altsnap_pending  # só abrir não grava nada
    assert list(window.altsnap_groups) == [title for title, _, _ in altsnap.GROUPS]


def test_pacote_ausente_aparece_na_janela_e_trava_as_opcoes(qapp, chamadas, monkeypatch):
    def falha(folder=None):
        raise altsnap.AltSnapError("O pacote do AltSnap não está com o app: sumiu")

    monkeypatch.setattr(altsnap, "ensure_installed", falha)
    window = _window()  # o aviso aparece ao entrar na página, sem precisar mexer em nada
    assert "não está com o app" in window.error_label.text()
    assert not window.altsnap_options["Input.LMB"].isEnabled()


def test_a_pagina_mostra_o_que_esta_no_arquivo_do_altsnap(qapp, chamadas):
    altsnap.install(_zip())
    altsnap.write_option("Input", "RMB", "Close")
    altsnap.write_option("General", "Aero", "0")
    altsnap.write_option("Input", "MMB", "Shrt3")  # só existe na janela do AltSnap
    altsnap.write_option("Input", "Hotkeys", "70 71")
    altsnap.write_option("Advanced", "SnapGap", "-4")
    altsnap.write_option("Blacklist", "Scroll", "*|Photoshop")
    window = _window()
    assert window.altsnap_options["Input.RMB"].currentData() == "Close"
    assert window.altsnap_options["General.Aero"].isChecked() is False
    assert window.altsnap_options["Input.MMB"].currentText() == "Personalizado (Shrt3)"
    assert window.altsnap_options["Input.Hotkeys"].currentText() == "70 71"
    assert window.altsnap_options["Advanced.SnapGap"].value() == -4
    assert window.altsnap_options["Blacklist.Scroll"].text() == "*|Photoshop"
    assert window._altsnap_value(altsnap.option("Input", "MMB")) == "Shrt3"  # e não se perde
    assert window._altsnap_value(altsnap.option("Input", "Hotkeys")) == "70 71"
    assert chamadas == []


def test_mudar_opcoes_grava_no_arquivo_e_recarrega_uma_vez(qapp, chamadas):
    altsnap.install(_zip())
    window = _window()
    wheel = window.altsnap_options["Input.Scroll"]
    wheel.setCurrentIndex(wheel.findData("Volume"))
    window.altsnap_options["General.Aero"].setChecked(False)
    window.altsnap_options["Advanced.SnapGap"].setValue(-1)
    keys = window.altsnap_options["Input.Hotkeys"]
    keys.setCurrentIndex(keys.findData("5B 5C"))
    window.altsnap_options["Input.ModKey"].setEditText("a2 a3")
    box = window.altsnap_options["Blacklist.Scroll"]
    box.setText("*|Photoshop ")
    box.textEdited.emit(box.text())
    assert chamadas == []  # espera juntar as mudanças
    window._flush_altsnap()
    assert altsnap.read_option("Input", "Scroll") == "Volume"
    assert altsnap.read_option("General", "Aero") == "0"
    assert altsnap.read_option("Advanced", "SnapGap") == "-1"
    assert altsnap.read_option("Input", "Hotkeys") == "5B 5C"
    assert altsnap.read_option("Input", "ModKey") == "a2 a3"
    assert altsnap.read_option("Blacklist", "Scroll") == "*|Photoshop"
    assert altsnap.read_option("Input", "LMB") == "Move"  # o que não mudou fica como estava
    assert chamadas == ["reload"]
    assert not window._apply_timer.isActive()  # nada disto vai para o config.json


def test_fechar_a_janela_grava_o_que_estava_na_espera(qapp, chamadas):
    altsnap.install(_zip())
    window = _window()
    window.altsnap_options["General.AutoFocus"].setChecked(True)
    window.close()
    assert altsnap.read_option("General", "AutoFocus") == "1" and chamadas == ["reload"]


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



def test_abrir_as_configuracoes_sem_ir_a_janelas_nao_mexe_no_altsnap(qapp, chamadas, monkeypatch):
    monkeypatch.setattr(altsnap, "ensure_installed", lambda folder=None: pytest.fail("preparou"))
    window = HubSettingsWindow(
        Config(), DisplaySettings(), False,
        save=lambda *_: None, save_display=lambda *_: None, apply_autostart=lambda *_: None,
    )  # fmt: skip
    window.show()
    QApplication.processEvents()
    window.close()
    assert not altsnap.installed() and chamadas == []


def test_gravacao_que_falha_nao_perde_as_outras_mudancas(qapp, chamadas, monkeypatch):
    window = _window()
    window.altsnap_options["Input.RMB"].setCurrentIndex(
        window.altsnap_options["Input.RMB"].findData("Close")
    )
    window.altsnap_options["Advanced.SnapGap"].setValue(-4)
    real, tentativas = altsnap.write_option, []

    def ocupado(section, key, value, path=None):
        tentativas.append(key)
        raise altsnap.AltSnapError("AltSnap.ini em uso")

    monkeypatch.setattr(altsnap, "write_option", ocupado)
    window._flush_altsnap()
    assert "em uso" in window.error_label.text() and len(window._altsnap_pending) == 2
    monkeypatch.setattr(altsnap, "write_option", real)
    window._flush_altsnap()  # a próxima tentativa (ou fechar a janela) grava as duas
    assert not window._altsnap_pending
    assert altsnap.read_option("Input", "RMB") == "Close"
    assert altsnap.read_option("Advanced", "SnapGap") == "-4"


def test_a_bolinha_do_interruptor_acompanha_o_valor_lido_do_arquivo(qapp, chamadas) -> None:
    window = _window()
    chaves = [o for o in altsnap.OPTIONS if o.kind == "switch"]
    assert {altsnap.current(o) != "0" for o in chaves} == {True, False}
    for opt in chaves:  # o valor entra com os sinais bloqueados
        for value in ("1", "0", "1"):
            window._altsnap_show(opt, value)
            control = window.altsnap_options[opt.id]
            assert control._knob() == float(control.isChecked()) == float(value)
