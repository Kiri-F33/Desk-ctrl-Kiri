"""Consistência da interface: o mesmo estado, com as mesmas palavras e cores, em todas as telas."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime  # noqa: E402

import pytest  # noqa: E402
from PySide6.QtGui import QColor, QFontMetrics, QPalette  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from desk_ctrl.battery import Device  # noqa: E402
from desk_ctrl.flyout import (  # noqa: E402
    COLOR_LOW,
    COLOR_LOW_ON_DARK,
    GLYPH_CHARGING,
    DeviceCard,
    FlyoutPanel,
    status_line,
    theme_colors,
)
from desk_ctrl.history_chart import RANGES, legend_html, segmented_style  # noqa: E402
from desk_ctrl.monitor import (  # noqa: E402
    NBSP,
    DeviceStatus,
    detail_line,
    last_seen_phrase,
    state_text,
    status_summary,
)
from desk_ctrl.settings_window import SettingsWindow, status_detail  # noqa: E402
from desk_ctrl.taskbar_widget import build_items, tooltip_for  # noqa: E402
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


@pytest.mark.parametrize("asleep", [True, False])
def test_painel_bandeja_widget_e_configuracoes_dizem_o_mesmo(asleep):
    status = _status(asleep=asleep, charging=not asleep)
    state = state_text(status, NOW)
    assert state
    panel = status_line(status, NOW)
    tray = tooltip_text(status, NOW)
    settings = status_detail(status)  # relógio real: só a parte do estado sem hora é comparável
    assert state.lower() in panel.lower()
    assert state in tray
    if not asleep:
        assert state in settings
        assert state in tooltip_for([status])
    assert "lido" not in settings
    assert "2.4 GHz" in panel and "2.4 GHz" in tray and "2.4 GHz" in tooltip_for([status])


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


def test_painel_dormindo_comeca_com_maiuscula_so_quando_abre_a_linha():
    assert status_line(_status(asleep=True, via=""), NOW).startswith("Dormindo · última")
    assert status_line(_status(asleep=True), NOW).startswith("2.4 GHz · dormindo")


# -- símbolo de carregando ------------------------------------------------------------------


def test_carregando_usa_o_mesmo_simbolo_no_painel_e_no_widget(qapp):
    status = _status(charging=True, seen=NOW)
    card = DeviceCard()
    card.update_status(status, 20, theme_colors(False), NOW)
    text = card.percent_label.text()
    assert text.startswith(GLYPH_CHARGING)
    assert not any("" <= ch <= "" for ch in text)  # área privada: sai quadrado vazio
    assert build_items([status], 20, True)[0].text.startswith(GLYPH_CHARGING)


# -- cor de bateria baixa ---------------------------------------------------------------------


@pytest.mark.parametrize(("dark", "expected"), [(False, COLOR_LOW), (True, COLOR_LOW_ON_DARK)])
def test_baixa_pinta_icone_e_percentual_como_o_widget(qapp, dark, expected):
    theme = theme_colors(dark)
    assert theme.low == expected
    card = DeviceCard()
    card.update_status(_status(level=12, seen=NOW), 20, theme, NOW)
    assert expected.name() in card.percent_label.styleSheet()
    assert expected.name() in card.icon_label.styleSheet()
    assert build_items([_status(level=12, seen=NOW)], 20, not dark)[0].color == expected


def test_normal_e_dormindo_nao_ficam_vermelhos(qapp):
    theme = theme_colors(False)
    card = DeviceCard()
    card.update_status(_status(level=50, seen=NOW), 20, theme, NOW)
    assert COLOR_LOW.name() not in card.percent_label.styleSheet()
    card.update_status(_status(level=12, asleep=True), 20, theme, NOW)
    assert COLOR_LOW.name() not in card.percent_label.styleSheet()


@pytest.mark.parametrize(("dark", "expected"), [(False, COLOR_LOW), (True, COLOR_LOW_ON_DARK)])
def test_erro_das_configuracoes_segue_o_tema(qapp, dark, expected):
    from dataclasses import replace

    config = replace(_config(), visual="classico")  # o Moderno claro tem o seu vermelho
    window = SettingsWindow(config, False, apply_autostart=lambda _e: None)
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#202020" if dark else "#f3f3f3"))
    window.setPalette(palette)
    window._show_error("falhou")
    assert expected.name() in window.error_label.styleSheet()


# -- Configurações ------------------------------------------------------------------------------


def _config():
    from desk_ctrl.config import Config

    return Config()


def test_configuracoes_limite_sem_espaco_e_rotulo_que_fecha(qapp):
    window = SettingsWindow(_config(), False, apply_autostart=lambda _e: None)
    assert window.threshold_spin.suffix() == "%"
    labels = [label.text() for label in window.findChildren(QLabel)]
    assert "Mostrar como" in labels
    assert "Mostrar na" not in labels


# -- histórico ---------------------------------------------------------------------------


def test_legenda_mantem_cada_item_inteiro_quando_pedido():
    from desk_ctrl.history_chart import Series

    series = [Series("A", "Fone Kiri Pro", QColor("#3b82f6"), [])]
    together = legend_html(series, QColor("#ffffff"), keep_together=lambda _name: True)
    assert together.startswith('<span style="white-space:nowrap">')
    assert "white-space" not in legend_html(series, QColor("#ffffff"))  # sem pedir, como antes


def test_legenda_do_painel_marca_os_itens_que_cabem(qapp):
    from desk_ctrl.history import Sample
    from desk_ctrl.history_chart import HistoryView

    view = HistoryView()
    now = datetime(2026, 12, 5, 14, 30)
    samples = [Sample(now.replace(hour=13), "A", "Fone Kiri Pro", 50)]
    view.show_data(samples, {"A": "Fone Kiri Pro"}, now, theme_colors(False))
    assert "white-space:nowrap" in view.legend.text()


def test_qt_quebra_a_legenda_entre_itens_e_nao_dentro_do_nome(qapp):
    from PySide6.QtGui import QTextDocument

    from desk_ctrl.history_chart import Series

    names = ["Caixa JBL Flip", "Fone Kiri Pro", "Mouse Logitech G305"]
    series = [Series(str(i), n, QColor("#3b82f6"), []) for i, n in enumerate(names)]
    doc = QTextDocument()
    doc.setHtml(legend_html(series, QColor("#000000"), keep_together=lambda _n: True))
    widest = QFontMetrics(doc.defaultFont()).horizontalAdvance(f"● {names[-1]}")
    doc.setTextWidth(widest + 10)  # cabe o maior item, mas não dois
    doc.size()  # força o layout
    block = doc.firstBlock()
    layout, text = block.layout(), block.text().replace(NBSP, " ")
    lines = [
        text[layout.lineAt(i).textStart() :][: layout.lineAt(i).textLength()]
        for i in range(layout.lineCount())
    ]
    assert len(lines) > 1
    for name in names:  # bolinha e nome inteiro na mesma linha
        assert any(f"● {name}" in line for line in lines)


def test_botao_de_periodo_escreve_como_o_eixo():
    assert RANGES[0].label == "24h"  # o eixo escreve 00h, 06h...


def test_abas_e_periodos_mostram_o_foco():
    style = segmented_style(theme_colors(False))
    assert ":focus" in style


# -- erro com aparelhos na lista ----------------------------------------------------------------


def test_erro_continua_visivel_com_cartoes_e_some_na_leitura_seguinte(qapp):
    panel = FlyoutPanel()
    panel.set_statuses([_status(asleep=True), _status(name="Outro", asleep=True)], 20)
    assert panel._notice.isHidden()
    panel.set_error("PowerShell não respondeu")
    assert not panel._notice.isHidden()
    assert "PowerShell não respondeu" in panel._notice.text()
    panel.set_statuses([_status(seen=NOW)], 20)
    assert panel._notice.isHidden()


def test_erro_sem_aparelhos_continua_no_texto_central(qapp):
    panel = FlyoutPanel()
    panel.set_error("falhou")
    assert panel._notice.isHidden()
    assert panel._empty.text() == "Erro ao ler a bateria: falhou"
