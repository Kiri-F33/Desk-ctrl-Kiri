"""Opção "Mostrar o histórico no painel": config, Configurações e painel."""

import json
import os
from datetime import datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from desk_ctrl.battery import Device  # noqa: E402
from desk_ctrl.config import (  # noqa: E402
    Config,
    from_dict,
    load_config,
    save_config,
)
from desk_ctrl.monitor import DeviceStatus  # noqa: E402

NOW = datetime(2026, 11, 29, 20, 30)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _status(level: int = 70) -> DeviceStatus:
    return DeviceStatus(Device("A", "Mouse", level), NOW, False)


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
