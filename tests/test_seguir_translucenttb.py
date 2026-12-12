"""Opção "Fundo do painel segue o TranslucentTB": config e Configurações."""

import json

import pytest
from PySide6.QtWidgets import QApplication, QWidget

from desk_ctrl.config import (
    VISUAL_CLASSICO,
    VISUAL_MODERNO,
    Config,
    from_dict,
    load_config,
    save_config,
)
from desk_ctrl.settings_window import SettingsWindow


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _window(cfg: Config) -> SettingsWindow:
    return SettingsWindow(cfg, False, lambda enabled: None, lambda c: None)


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


@pytest.mark.parametrize("visual", [VISUAL_MODERNO, VISUAL_CLASSICO])
def test_caixa_existe_nos_dois_visuais_e_diz_que_so_vale_no_moderno(qapp, visual):
    window = _window(Config(visual=visual))
    check = window.follow_check
    assert check.text().startswith("Fundo do painel segue o TranslucentTB")
    assert "Moderno" in check.text()
    assert check.isChecked() is True
    window.show()
    assert check.isVisible()
    assert check.parent() is not None


def test_caixa_reflete_a_config_e_vai_para_o_current_config(qapp):
    window = _window(Config(follow_translucenttb=False))
    assert window.follow_check.isChecked() is False
    window.follow_check.setChecked(True)
    assert window.current_config().follow_translucenttb is True
    window.follow_check.setChecked(False)
    assert window.current_config() == Config(follow_translucenttb=False)


def test_caixa_sobrevive_a_troca_de_visual(qapp):
    window = _window(Config(visual=VISUAL_MODERNO))
    window.follow_check.setChecked(False)
    window.set_visual(VISUAL_CLASSICO)
    window.set_visual(VISUAL_MODERNO)
    window.show()
    assert window.follow_check.isChecked() is False
    assert window.follow_check.isVisible()


def test_tab_passa_pela_caixa_entre_dormindo_e_salvar(qapp):
    window = _window(Config())
    window.show()
    chain = []
    w: QWidget = window.start_check
    for _ in range(120):
        chain.append(w)
        w = w.nextInFocusChain()
        if w is window.start_check:
            break
    assert window.follow_check in chain
    assert chain.index(window.asleep_check) < chain.index(window.follow_check)
    assert chain.index(window.follow_check) < chain.index(window.save_button)
