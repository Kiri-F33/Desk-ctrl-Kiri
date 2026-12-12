"""Nomes longos ou parecidos com HTML, e o raio de carga no widget da barra."""

from datetime import datetime

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics, QTextDocumentFragment
from PySide6.QtGui import Qt as GuiQt
from PySide6.QtWidgets import QApplication

from desk_ctrl.battery import Device
from desk_ctrl.flyout import PANEL_WIDTH, DeviceCard, FlyoutPanel, theme_colors
from desk_ctrl.monitor import DeviceStatus
from desk_ctrl.taskbar_widget import TaskbarWidget, build_items, plain_tooltip, tooltip_for

NOW = datetime(2026, 12, 2, 12, 0)


@pytest.fixture(scope="module")
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def status(name: str, charging: bool = False, asleep: bool = False) -> DeviceStatus:
    return DeviceStatus(Device(id="x", name=name, level=80, charging=charging), NOW, asleep)


def test_nome_longo_quebra_a_linha_no_cartao(app):
    card = DeviceCard()
    card.setFixedWidth(PANEL_WIDTH - 24)
    card.update_status(
        status("Mouse do trabalho da mesa da sala grande"), 20, theme_colors(True), NOW
    )
    card.setFixedHeight(card.heightForWidth(card.width()))  # como o painel faz
    card.show()
    app.processEvents()
    label = card.name_label
    needed = QFontMetrics(label.font()).boundingRect(
        0, 0, label.width(), 1000, Qt.TextFlag.TextWordWrap, label.text()
    )
    card.hide()
    assert needed.width() <= label.width()
    assert needed.height() <= label.height()


def test_nome_com_html_e_texto(app):
    assert DeviceCard().name_label.textFormat() == Qt.TextFormat.PlainText
    assert plain_tooltip("A: 1%\nB & C: 2%") == "A: 1%\nB & C: 2%"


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


@pytest.mark.parametrize(
    "name", ["W" * 16, "W" * 40, "Mouse " + "M" * 34, "\U0001f468\u200d\U0001f4bb" * 13]
)
@pytest.mark.parametrize("charging", [False, True])
def test_palavra_longa_sem_espaco_cabe_no_painel(app, name, charging):
    panel = FlyoutPanel()
    panel.set_statuses([status(name, charging=charging)], 20)
    panel.show()
    app.processEvents()
    card = panel._cards["x"]
    label = card.name_label
    assert label.text().replace("\u200b", "") == name
    needed = QFontMetrics(label.font()).boundingRect(
        0, 0, label.width(), 1000, Qt.TextFlag.TextWordWrap, label.text()
    )
    assert card.width() <= PANEL_WIDTH - 24
    assert card.percent_label.geometry().right() < card.width()
    assert needed.width() <= label.width()
    assert needed.height() <= label.height()
    assert label.textFormat() == Qt.TextFormat.PlainText
    panel.hide()


def test_quebra_nao_separa_emoji_composto(app):
    emoji = "\U0001f468\u200d\U0001f4bb"
    card = DeviceCard()
    card.update_status(status(emoji * 30), 20, theme_colors(True), NOW)
    assert card.name_label.text() == "\u200b".join([emoji] * 30)


def test_nome_que_cabe_nao_muda(app):
    card = DeviceCard()
    card.update_status(status("Attack Shark X11 (2)"), 20, theme_colors(True), NOW)
    assert card.name_label.text() == "Attack Shark X11 (2)"
