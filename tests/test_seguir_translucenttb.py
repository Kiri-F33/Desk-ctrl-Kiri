"""Opção "Fundo do painel segue o TranslucentTB": config e Configurações."""

import json

import pytest
from PySide6.QtWidgets import QApplication

from desk_ctrl.config import (
    Config,
    from_dict,
    load_config,
    save_config,
)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_ligada_por_padrao():
    assert Config().follow_translucenttb is True
    assert from_dict({}).follow_translucenttb is True
    assert from_dict(None).follow_translucenttb is True


@pytest.mark.parametrize("bad", ["false", 0, 1, None, [], {}, "não"])
def test_valor_invalido_volta_ao_padrao(bad):
    assert from_dict({"follow_translucenttb": bad}).follow_translucenttb is True


def test_false_valido_e_respeitado():
    assert from_dict({"follow_translucenttb": False}).follow_translucenttb is False


def test_ida_e_volta_no_arquivo(tmp_path):
    path = tmp_path / "config.json"
    save_config(Config(follow_translucenttb=False), path)
    assert json.loads(path.read_text(encoding="utf-8"))["follow_translucenttb"] is False
    assert load_config(path).follow_translucenttb is False
    save_config(Config(follow_translucenttb=True), path)
    assert load_config(path).follow_translucenttb is True
