"""Nomes longos ou parecidos com HTML, e o raio de carga no widget da barra."""

from datetime import datetime

import pytest
from PySide6.QtGui import Qt as GuiQt
from PySide6.QtGui import QTextDocumentFragment
from PySide6.QtWidgets import QApplication

from desk_ctrl.battery import Device
from desk_ctrl.monitor import DeviceStatus
from desk_ctrl.taskbar_widget import TaskbarWidget, build_items, tooltip_for

NOW = datetime(2026, 12, 2, 12, 0)


@pytest.fixture(scope="module")
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def status(name: str, charging: bool = False, asleep: bool = False) -> DeviceStatus:
    return DeviceStatus(Device(id="x", name=name, level=80, charging=charging), NOW, asleep)


@pytest.mark.parametrize(
    "names", [["<b>x</b>"], ["a < b & c"], ["<b>x</b>", "Outro"], ["a &lt; b"], ["a", "&lt;"]]
)
def test_dica_do_widget_mostra_o_nome_ao_pe_da_letra(app, names):
    widget = TaskbarWidget(lambda: None, lambda: False, lambda *_args: True)
    widget.set_statuses([status(name) for name in names])
    tip = widget.toolTip()
    rich = GuiQt.mightBeRichText(tip)  # é assim que o QToolTip decide
    shown = QTextDocumentFragment.fromHtml(tip).toPlainText() if rich else tip
    assert shown.splitlines() == [f"{name}: 80% · Bluetooth" for name in names]


def test_widget_mostra_carga_so_acordado():
    assert build_items([status("M", charging=True)], 20, False)[0].text == "⚡80%"
    assert build_items([status("M", charging=True, asleep=True)], 20, False)[0].text == "80%"
    assert "· carregando" in tooltip_for([status("M", charging=True)])
