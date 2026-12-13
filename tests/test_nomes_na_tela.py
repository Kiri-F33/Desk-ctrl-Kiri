"""Nomes longos ou parecidos com HTML, e o raio de carga no widget da barra."""

from datetime import datetime

import pytest
from PySide6.QtWidgets import QApplication

from desk_ctrl.battery import Device
from desk_ctrl.monitor import DeviceStatus
from desk_ctrl.taskbar_widget import TaskbarWidget, build_items

NOW = datetime(2026, 12, 2, 12, 0)


@pytest.fixture(scope="module")
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def status(name: str, charging: bool = False, asleep: bool = False) -> DeviceStatus:
    return DeviceStatus(Device(id="x", name=name, level=80, charging=charging), NOW, asleep)


def test_widget_nao_abre_dica(app):
    """O painel já mostra tudo; a dica só cobria a barra."""
    widget = TaskbarWidget(lambda: None, lambda: False, lambda *_args: True)
    widget.set_statuses([status("Mouse")])
    assert widget.toolTip() == ""


def test_widget_mostra_carga_so_acordado():
    awake = build_items([status("M", charging=True)], 20, False)[0]
    asleep = build_items([status("M", charging=True, asleep=True)], 20, False)[0]
    assert (awake.text, awake.charging) == ("80%", True)
    assert (asleep.text, asleep.charging) == ("80%", False)


def test_raio_aparece_sem_mudar_a_largura(app):
    widget = TaskbarWidget(lambda: None, lambda: False, lambda *_args: True)
    widget.set_statuses([status("M")])
    plain, width = widget.grab().toImage(), widget.width()
    widget.set_statuses([status("M", charging=True)])
    assert widget.width() == width
    assert widget.grab().toImage() != plain
