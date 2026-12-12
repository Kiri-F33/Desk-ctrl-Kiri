import os
from collections.abc import Iterator
from datetime import datetime, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import (  # noqa: E402
    QColor,
    QFontDatabase,
    QFontMetrics,
    QTextDocumentFragment,
)
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from desk_ctrl.flyout import PANEL_MARGIN, PANEL_WIDTH, theme_colors  # noqa: E402
from desk_ctrl.history import Sample  # noqa: E402
from desk_ctrl.history_chart import (  # noqa: E402
    PALETTE,
    RANGES,
    HistoryChart,
    HistoryView,
    axis_ticks,
    build_series,
    legend_html,
    series_colors,
    split_segments,
)

NOW = datetime(2026, 11, 29, 20, 30)
H24, D7 = RANGES
SEGOE = "C:/Windows/Fonts/segoeui.ttf"
ZWSP = "\N{ZERO WIDTH SPACE}"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def sample(hours_ago, id_="A", level=80, name=""):
    return Sample(NOW - timedelta(hours=hours_ago), id_, name or id_, level)


def test_build_series_atuais_na_ordem_da_lista_depois_quem_saiu_dela():
    samples = [
        sample(30, "A"),  # fora das 24 h
        sample(5, "A", 70),
        sample(2, "A", 60),
        sample(3, "B", 50),
        sample(4, "velho", 90, name="Fone esquecido"),  # saiu da lista, mas tem dados
        sample(1, "bt:{42E32F55-EA06-5332-915E-3ACB01732574}", 40),  # ID do app antigo
    ]
    series = build_series(samples, {"B": "Teclado", "A": "Mouse"}, NOW - H24.span, NOW)
    assert [s.name for s in series] == ["Teclado", "Mouse", "Fone esquecido"]
    assert [level for _, level in series[1].points] == [70, 60]
    assert len({s.color.name() for s in series}) == 3  # cores diferentes


def test_build_series_nome_de_quem_saiu_vem_da_amostra_mais_recente():
    samples = [sample(5, "X", name="Nome velho"), sample(1, "X", name="Nome novo")]
    assert build_series(samples, {}, NOW - H24.span, NOW)[0].name == "Nome novo"


def test_cor_do_dispositivo_nao_muda_quando_outro_entra_ou_sai():
    sozinho = build_series([sample(1, "A")], {"A": "Mouse"}, NOW - H24.span, NOW)
    com_outros = build_series(
        [sample(1, "B"), sample(1, "A"), sample(2, "C")],
        {"B": "Teclado", "A": "Mouse"},
        NOW - H24.span,
        NOW,
    )
    cor_a = {s.device_id: s.color.name() for s in com_outros}["A"]
    assert sozinho[0].color.name() == cor_a


def test_series_colors_sem_repetir_enquanto_ha_cor_livre():
    ids = [f"dispositivo-{i}" for i in range(len(PALETTE))]
    colors = series_colors(ids)
    assert len({c.name() for c in colors.values()}) == len(PALETTE)
    assert series_colors(list(reversed(ids))) == colors  # não depende da ordem
    assert len(series_colors(ids + ["oitavo"])) == len(PALETTE) + 1  # sem cor livre: repete


def test_build_series_dispositivo_sem_dados_nao_vira_serie():
    assert (
        build_series([sample(1, "A")], {"A": "Mouse", "B": "Teclado"}, NOW - H24.span, NOW)[
            0
        ].device_id
        == "A"
    )
    assert build_series([], {"A": "Mouse"}, NOW - H24.span, NOW) == []


def test_ticks_de_24h_alinhados_ao_relogio():
    ticks = axis_ticks(NOW - H24.span, NOW, H24)
    assert [label for _, label in ticks] == ["00h", "06h", "12h", "18h"]
    # 00h de hoje está 3,5 h depois do início da janela (20:30 de ontem)
    assert ticks[0][0] == pytest.approx(3.5 / 24)
    assert all(0 <= fraction <= 1 for fraction, _ in ticks)


def test_ticks_de_7_dias_a_cada_meia_noite():
    ticks = axis_ticks(NOW - D7.span, NOW, D7)
    assert [label for _, label in ticks] == [f"{d}/11" for d in range(23, 30)]


def test_split_segments_quebra_nas_lacunas():
    t0 = NOW - timedelta(hours=10)
    points = [
        (t0, 50),
        (t0 + timedelta(minutes=30), 49),
        (t0 + timedelta(hours=6), 40),  # app ficou fechado
        (t0 + timedelta(hours=6, minutes=15), 39),
    ]
    segments = split_segments(points, H24.max_gap)
    assert [len(s) for s in segments] == [2, 2]
    assert split_segments([], H24.max_gap) == []
    assert H24.max_gap == timedelta(hours=2)
    assert D7.max_gap == timedelta(days=7) / 12


def test_legend_html_escapa_e_usa_a_cor_da_serie():
    series = build_series([sample(1, "A")], {"A": "Fone <b> & cia"}, NOW - H24.span, NOW)
    html = legend_html(series, QColor("#ffffff"))
    assert "Fone &lt;b&gt; &amp; cia" in html
    assert series[0].color.name() in html


@pytest.fixture(params=[False, True], ids=["sem-fonte", "segoe-ui"])
def legend_font(request: pytest.FixtureRequest, qapp: QApplication) -> Iterator[None]:
    """A plataforma offscreen não tem fontes: mede sem nenhuma e com a Segoe UI de verdade."""
    if not request.param:
        yield
        return
    font_id = QFontDatabase.addApplicationFont(SEGOE)
    if font_id < 0:
        pytest.skip("sem a Segoe UI nesta máquina")
    yield
    QFontDatabase.removeApplicationFont(font_id)


def _legend_text(legend: QLabel) -> str:
    return QTextDocumentFragment.fromHtml(legend.text()).toPlainText()


@pytest.mark.parametrize("letter", ["M", "W", "&"])
def test_legenda_quebra_palavra_longa(legend_font, letter):
    name = letter * 40
    view = HistoryView()
    view.show_data([sample(1, "A")], {"A": name}, NOW, theme_colors(True))
    content = PANEL_WIDTH - 2 * PANEL_MARGIN
    assert view.legend.minimumSizeHint().width() <= content
    assert ZWSP in view.legend.text()
    # A quebra vem antes do escape: nenhum "&amp;" foi partido e o nome segue inteiro.
    assert _legend_text(view.legend).replace(ZWSP, "") == f"● {name}"
    assert view.chart._series[0].name == name


def test_legenda_quebra_a_palavra_que_so_nao_cabe_ao_lado_da_bolinha(qapp):
    """O nome fica na mesma linha da bolinha, em vez de ir inteiro para a de baixo."""
    view = HistoryView()
    content = PANEL_WIDTH - 2 * PANEL_MARGIN
    letters = content // QFontMetrics(view.legend.font()).horizontalAdvance("W")
    view.show_data([sample(1, "A")], {"A": "W" * letters}, NOW, theme_colors(True))
    assert ZWSP in view.legend.text()


@pytest.mark.parametrize(
    "name", ["Attack Shark X11 (2)", "Mouse do trabalho da mesa da sala grande"]
)
def test_legenda_nao_muda_nome_normal(legend_font, name):
    view = HistoryView()
    view.show_data([sample(1, "A")], {"A": name}, NOW, theme_colors(True))
    assert name in view.legend.text()
    assert ZWSP not in view.legend.text()


def test_legenda_inteira_no_painel_aberto(qapp, tmp_path):
    from desk_ctrl.battery import Device
    from desk_ctrl.flyout import FlyoutPanel
    from desk_ctrl.history import HistoryStore
    from desk_ctrl.monitor import DeviceStatus

    store = HistoryStore(tmp_path / "historico.csv")
    store.append([sample(h, i) for h in (1, 2) for i in "ABC"])
    panel = FlyoutPanel(history=store, now=lambda: NOW, taskbar_finder=lambda: None)
    names = {"A": "W" * 40, "B": "&" * 40, "C": "Mouse"}
    panel.set_statuses([DeviceStatus(Device(i, n, 80), NOW) for i, n in names.items()], 20)
    qapp.processEvents()
    panel.show_at_corner()
    panel._tab_buttons["history"].click()
    qapp.processEvents()
    legend = panel._history_view.legend
    try:
        assert panel.isVisible()
        assert legend.minimumSizeHint().width() <= legend.width()
        assert legend.heightForWidth(legend.width()) <= legend.height()
    finally:
        panel.hide()


def test_rotulo_do_eixo_cabe_na_margem_direita(qapp):
    """À meia-noite a marca de hoje fica colada na borda, com o texto centrado nela."""
    font_id = QFontDatabase.addApplicationFont(SEGOE)
    if font_id < 0:
        pytest.skip("sem a Segoe UI nesta máquina")
    try:
        metrics = QFontMetrics(HistoryChart()._font)
        now = datetime(2026, 12, 2)
        for rng in RANGES:
            fraction, label = axis_ticks(now - rng.span, now, rng)[-1]
            assert fraction == 1
            assert metrics.horizontalAdvance(label) / 2 <= HistoryChart.RIGHT, label
    finally:
        QFontDatabase.removeApplicationFont(font_id)


def test_grafico_desenha_a_linha_na_cor_da_serie(qapp):
    series = build_series(
        [sample(5, "A", 20), sample(1, "A", 90)], {"A": "Mouse"}, NOW - H24.span, NOW
    )
    chart = HistoryChart()
    chart.resize(320, 190)
    chart.set_data(series, NOW - H24.span, NOW, H24, theme_colors(True))
    image = chart.grab().toImage()
    target = series[0].color
    hits = sum(
        1
        for x in range(image.width())
        for y in range(image.height())
        if QColor(image.pixelColor(x, y)).name() == target.name()
    )
    assert hits > 20


def test_view_alterna_periodo_e_emite_sinal(qapp):
    view = HistoryView()
    assert view.current_range() == H24
    changes = []
    view.range_changed.connect(lambda: changes.append(1))
    view.show()
    QTest.mouseClick(view.buttons["7d"], Qt.MouseButton.LeftButton)
    assert view.current_range() == D7
    assert changes == [1]
    view.close()


def test_view_mostra_legenda_so_quando_ha_dados(qapp):
    view = HistoryView()
    view.show_data([sample(1, "A")], {"A": "Mouse"}, NOW, theme_colors(True))
    assert not view.legend.isHidden()
    assert "Mouse" in view.legend.text()
    view.show_data([], {"A": "Mouse"}, NOW, theme_colors(True))
    assert view.legend.isHidden()
    assert view.chart._series == []
