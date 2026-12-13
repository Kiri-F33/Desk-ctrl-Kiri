"""Consistência da interface: o mesmo estado, com as mesmas palavras e cores, em todas as telas."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime  # noqa: E402

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from desk_ctrl.battery import Device  # noqa: E402
from desk_ctrl.monitor import (  # noqa: E402
    NBSP,
    DeviceStatus,
    detail_line,
    last_seen_phrase,
    state_text,
    status_summary,
)
from desk_ctrl.taskbar_widget import tooltip_for  # noqa: E402
from desk_ctrl.tray_hub import tooltip_text  # noqa: E402

NOW = datetime(2026, 12, 5, 14, 30)
SEEN_TODAY = datetime(2026, 12, 5, 9, 5)
SEEN_BEFORE = datetime(2026, 12, 3, 21, 15)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _status(level=64, asleep=False, charging=False, via="2.4 GHz", seen=SEEN_BEFORE, name="Mouse"):
    return DeviceStatus(Device("A", name, level, charging=charging, via=via), seen, asleep)


# -- frase da última leitura ----------------------------------------------------------------


def test_frase_da_leitura_usa_preposicao_certa_e_nao_separa_data_e_hora():
    assert last_seen_phrase(SEEN_TODAY, NOW) == f"às{NBSP}09:05"
    assert last_seen_phrase(SEEN_BEFORE, NOW) == f"em{NBSP}03/12 às{NBSP}21:15"


def test_estado_dormindo_e_carregando():
    asleep = _status(asleep=True)
    assert state_text(asleep, NOW) == f"dormindo · última leitura 64% em{NBSP}03/12 às{NBSP}21:15"
    assert state_text(_status(charging=True), NOW) == "carregando"
    assert state_text(_status(), NOW) == ""
    # carregando de quem dormiu não vale: a leitura é antiga
    assert "carregando" not in state_text(_status(asleep=True, charging=True), NOW)


def test_linha_via_estado():
    assert detail_line(_status(), NOW) == "2.4 GHz"
    assert detail_line(_status(charging=True), NOW) == "2.4 GHz · carregando"
    assert detail_line(_status(via="", charging=True), NOW) == "carregando"
    assert detail_line(_status(asleep=True), NOW).startswith("2.4 GHz · dormindo · última leitura")


# -- as quatro telas dizem o mesmo --------------------------------------------------------


def test_dormindo_do_widget_diz_a_leitura_e_a_hora():
    status = _status(asleep=True)
    tip = tooltip_for([status])
    assert "última leitura 64%" in tip
    assert f"às{NBSP}21:15" in tip


def test_dicas_da_bandeja_e_do_widget_sao_a_mesma_linha():
    for status in (_status(), _status(charging=True), _status(asleep=True)):
        assert tooltip_text(status, NOW) == status_summary(status, NOW)
        assert tooltip_for([status], NOW) == status_summary(status, NOW)


def test_dica_carregando_tem_via_e_estado():
    status = _status(level=97, charging=True, name="Mouse X11")
    assert tooltip_text(status, NOW) == "Mouse X11: 97% · 2.4 GHz · carregando"


# -- símbolo de carregando ------------------------------------------------------------------


# -- cor de bateria baixa ---------------------------------------------------------------------


# -- Configurações ------------------------------------------------------------------------------


def _config():
    from desk_ctrl.config import Config

    return Config()


# -- histórico ---------------------------------------------------------------------------


# -- erro com aparelhos na lista ----------------------------------------------------------------
