"""Opção "Mostrar o histórico no painel": config, Configurações e painel."""

import json
import os
from datetime import datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from desk_ctrl.battery import Device  # noqa: E402
from desk_ctrl.config import (  # noqa: E402
    VISUAL_CLASSICO,
    VISUAL_MODERNO,
    Config,
    from_dict,
    load_config,
    save_config,
)
from desk_ctrl.flyout import FlyoutPanel  # noqa: E402
from desk_ctrl.history import HistoryRecorder, HistoryStore, Sample  # noqa: E402
from desk_ctrl.monitor import DeviceStatus  # noqa: E402
from desk_ctrl.settings_window import SettingsWindow  # noqa: E402

NOW = datetime(2026, 11, 29, 20, 30)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _status(level: int = 70) -> DeviceStatus:
    return DeviceStatus(Device("A", "Mouse", level), NOW, False)


def _panel(tmp_path, visual: str = VISUAL_MODERNO) -> FlyoutPanel:
    store = HistoryStore(tmp_path / "historico.csv")
    store.append([Sample(NOW.replace(hour=10), "A", "Mouse", 90)])
    panel = FlyoutPanel(history=store, now=lambda: NOW, visual=visual)
    panel.set_statuses([_status()], 20)
    return panel


def test_config_padrao_mostra_o_historico():
    assert Config().show_history is True
    assert from_dict(None).show_history is True


def test_config_antigo_sem_o_campo_mostra_o_historico(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"interval_s": 60, "show_asleep": False}), encoding="utf-8")
    cfg = load_config(path)
    assert cfg.show_history is True
    assert cfg.interval_s == 60


@pytest.mark.parametrize("bad", ["false", 0, 1, None, []])
def test_valor_invalido_volta_ao_padrao(bad):
    assert from_dict({"show_history": bad}).show_history is True


def test_ida_e_volta_no_json(tmp_path):
    path = tmp_path / "config.json"
    save_config(Config(show_history=False), path)
    assert json.loads(path.read_text(encoding="utf-8"))["show_history"] is False
    assert load_config(path).show_history is False
    save_config(Config(show_history=True), path)
    assert load_config(path).show_history is True


def test_configuracoes_nao_tem_mais_a_caixa_do_historico_e_preservam_o_valor_salvo(qapp):
    # O app unificado não mostra histórico em lugar nenhum: a caixa saiu das Configurações.
    # O campo continua na config (dado já gravado), e salvar não o altera.
    window = SettingsWindow(Config(show_history=False), False, lambda enabled: None, lambda c: None)
    assert not hasattr(window, "history_check")
    assert window.current_config().show_history is False
    window2 = SettingsWindow(Config(show_history=True), False, lambda e: None, lambda c: None)
    assert window2.current_config().show_history is True


@pytest.mark.parametrize("visual", [VISUAL_MODERNO, VISUAL_CLASSICO])
def test_painel_esconde_abas_e_volta_para_dispositivos(qapp, tmp_path, visual):
    panel = _panel(tmp_path, visual)
    assert not panel._tabs.isHidden()
    panel._tab_buttons["history"].click()
    assert panel._tab == "history"
    panel.set_history_enabled(False)
    assert panel._tabs.isHidden()
    assert panel._tab == "devices"
    assert panel._tab_buttons["devices"].isChecked()
    assert not panel._cards_host.isHidden()
    assert panel._history_view.isHidden()


@pytest.mark.parametrize("visual", [VISUAL_MODERNO, VISUAL_CLASSICO])
def test_painel_mostra_de_novo_ao_ligar(qapp, tmp_path, visual):
    panel = _panel(tmp_path, visual)
    panel.set_history_enabled(False)
    panel.set_history_enabled(True)
    assert not panel._tabs.isHidden()
    panel._tab_buttons["history"].click()
    assert panel._tab == "history"


def test_altura_se_ajusta_ao_esconder_as_abas(qapp, tmp_path):
    panel = _panel(tmp_path)
    com_abas = panel.height()
    panel.set_history_enabled(False)
    assert panel.height() < com_abas
    panel.set_history_enabled(True)
    assert panel.height() == com_abas


def test_sem_historico_nem_a_opcao_mostra_abas(qapp):
    panel = FlyoutPanel()
    panel.set_history_enabled(True)
    assert panel._tabs.isHidden()


def test_gravacao_continua_com_o_historico_escondido(qapp, tmp_path):
    panel = _panel(tmp_path)
    panel.set_history_enabled(False)
    store = HistoryStore(tmp_path / "gravado.csv")
    HistoryRecorder(store).record([_status(55)])
    assert [s.level for s in store.read(NOW.replace(hour=0))] == [55]
