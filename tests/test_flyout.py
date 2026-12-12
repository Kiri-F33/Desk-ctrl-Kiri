import os
from datetime import datetime
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from desk_ctrl.battery import Device  # noqa: E402
from desk_ctrl.flyout import (  # noqa: E402
    COLOR_ASLEEP,
    COLOR_LOW,
    COLOR_OK,
    GLYPH_CHARGING,
    GLYPHS,
    PANEL_WIDTH,
    REOPEN_GUARD_S,
    WINDOW_TITLE,
    DeviceCard,
    FlyoutPanel,
    apply_backdrop,
    device_kind,
    flyout_origin,
    glyph_for,
    kind_of,
    level_color,
    percent_text,
    status_line,
    theme_colors,
)
from desk_ctrl.monitor import DeviceStatus  # noqa: E402
from desk_ctrl.taskbar import Rect, TaskbarInfo  # noqa: E402

NOW = datetime(2026, 11, 29, 20, 30)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _status(id_="A", name="Mouse", level=80, asleep=False, charging=False, via="Bluetooth"):
    seen = datetime(2026, 11, 29, 8, 5) if asleep else NOW
    return DeviceStatus(Device(id_, name, level, charging=charging, via=via), seen, asleep)


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("X11mouse2", "mouse"),
        ("Attack Shark X11", "mouse"),
        ("AK820 MAX-3", "keyboard"),
        ("AJAZZ AK820 MAX", "keyboard"),
        ("Alaxe", "headset"),
        ("Kiri", "headset"),
        ("DualSense Wireless Controller", "controller"),
        ("Dispositivo qualquer", "generic"),
    ],
)
def test_device_kind(name, kind):
    assert device_kind(name) == kind


def test_level_color_por_faixa():
    assert level_color(80, False, 20) == COLOR_OK
    assert level_color(20, False, 20) == COLOR_LOW
    assert level_color(80, True, 20) == COLOR_ASLEEP
    assert level_color(None, False, 20) == COLOR_ASLEEP


def test_tema_claro_e_escuro_tem_texto_legivel():
    dark, light = theme_colors(True), theme_colors(False)
    assert dark.text.lightness() > 200 > 60 > light.text.lightness()
    assert dark.solid_bg.lightness() < 60 < 200 < light.solid_bg.lightness()


def test_status_line():
    assert status_line(_status(via="2.4 GHz"), NOW) == "2.4 GHz"
    assert status_line(_status(charging=True), NOW) == "Bluetooth · carregando"
    assert status_line(_status(asleep=True), NOW) == (
        "Bluetooth · dormindo · última leitura 80% às 08:05"
    )
    assert "em 29/11 às 08:05" in status_line(_status(asleep=True), datetime(2026, 11, 30, 9, 0))


def test_percent_text():
    assert percent_text(7) == "7%"


def test_card_mostra_nome_percentual_e_estado(qapp):
    card = DeviceCard()
    card.update_status(_status(name="AK820 MAX-3", level=48, via="2.4 GHz"), 20, theme_colors(True))
    assert card.name_label.text() == "AK820 MAX-3"
    assert card.percent_label.text() == "48%"
    assert card.sub_label.text() == "2.4 GHz"


def test_card_carregando_mostra_raio(qapp):
    card = DeviceCard()
    card.update_status(_status(charging=True), 20, theme_colors(True))
    assert card.percent_label.text().startswith(GLYPH_CHARGING)
    card.update_status(_status(charging=True, asleep=True), 20, theme_colors(True))
    assert GLYPH_CHARGING not in card.percent_label.text()


def test_painel_tem_titulo_fixo_e_largura(qapp):
    panel = FlyoutPanel()
    assert panel.windowTitle() == WINDOW_TITLE == "TrayHubFlyout"
    assert panel.width() == PANEL_WIDTH


def test_painel_cria_e_remove_cartoes(qapp):
    panel = FlyoutPanel()
    panel.set_statuses([_status("A", "Mouse"), _status("B", "Teclado", 50)], 20)
    assert len(panel._cards) == 2
    assert panel._empty.isHidden()
    two_height = panel.height()

    panel.set_statuses([_status("A", "Mouse")], 20)
    assert len(panel._cards) == 1
    assert panel.height() < two_height

    panel.set_statuses([], 20)
    assert panel._cards == {}
    assert not panel._empty.isHidden()
    assert "Nenhum dispositivo" in panel._empty.text()


def test_painel_atualiza_sem_recriar_cartoes(qapp):
    panel = FlyoutPanel()
    panel.set_statuses([_status("A", "Mouse", 80)], 20)
    card = panel._cards["A"]
    panel.set_statuses([_status("A", "Mouse", 75)], 20)
    assert panel._cards["A"] is card
    assert card.percent_label.text() == "75%"


def test_painel_mostra_erro_quando_nao_ha_dispositivos(qapp):
    panel = FlyoutPanel()
    panel.set_error("falhou")
    assert panel._empty.text() == "Erro ao ler a bateria: falhou"


def test_toggle_abre_fecha_e_nao_reabre_logo_apos_fechar(qapp):
    now = [100.0]
    panel = FlyoutPanel(clock=lambda: now[0])
    panel.set_statuses([_status()], 20)

    panel.toggle()
    assert panel.isVisible()
    panel.hide()  # o clique fora (que fecha o popup) vem antes do clique no ícone
    now[0] += REOPEN_GUARD_S / 2
    panel.toggle()
    assert not panel.isVisible()

    now[0] += 1
    panel.toggle()
    assert panel.isVisible()
    panel.toggle()
    assert not panel.isVisible()


def test_apply_backdrop_com_janela_invalida_devolve_false():
    assert apply_backdrop(0, True) is False


# --- Abas Dispositivos / Histórico ---------------------------------------------------------


def _panel_with_history(tmp_path):
    from desk_ctrl.history import HistoryStore, Sample

    store = HistoryStore(tmp_path / "historico.csv")
    store.append(
        [
            Sample(NOW.replace(hour=10), "A", "Mouse", 90),
            Sample(NOW.replace(hour=15), "A", "Mouse", 70),
            Sample(NOW.replace(hour=12), "OUTRO", "Fora da lista", 50),
        ]
    )
    panel = FlyoutPanel(history=store, now=lambda: NOW)
    panel.set_statuses([_status("A", "Mouse", 70)], 20)
    return panel


def test_sem_historico_nao_mostra_abas(qapp):
    panel = FlyoutPanel()
    assert panel._tabs.isHidden()


def test_com_historico_mostra_abas_e_comeca_em_dispositivos(qapp, tmp_path):
    panel = _panel_with_history(tmp_path)
    assert not panel._tabs.isHidden()
    assert not panel._cards_host.isHidden()
    assert panel._history_view.isHidden()


def test_aba_historico_troca_a_visao_e_alimenta_o_grafico(qapp, tmp_path):
    panel = _panel_with_history(tmp_path)
    cards_height = panel.height()

    panel._tab_buttons["history"].click()
    assert panel._cards_host.isHidden()
    assert not panel._history_view.isHidden()
    series = panel._history_view.chart._series
    # Quem saiu da lista (ex.: esquecido após 24 h dormindo) continua no gráfico, depois dos atuais.
    assert [s.name for s in series] == ["Mouse", "Fora da lista"]
    assert [level for _, level in series[0].points] == [90, 70]
    assert panel.height() != cards_height

    panel._tab_buttons["devices"].click()
    assert not panel._cards_host.isHidden()
    assert panel._history_view.isHidden()
    assert panel.height() == cards_height


def test_trocar_periodo_recarrega_o_grafico(qapp, tmp_path):
    panel = _panel_with_history(tmp_path)
    panel._tab_buttons["history"].click()
    panel._history_view.buttons["7d"].click()
    assert panel._history_view.current_range().key == "7d"
    assert panel._history_view.chart._rng.key == "7d"


def test_nova_leitura_atualiza_o_grafico_com_a_aba_aberta(qapp, tmp_path):
    panel = _panel_with_history(tmp_path)
    panel._tab_buttons["history"].click()
    panel.set_statuses([_status("A", "Mouse", 70), _status("B", "Teclado", 40)], 20)
    names = [s.name for s in panel._history_view.chart._series]
    assert names == ["Mouse", "Fora da lista"]  # Teclado ainda não tem histórico


def test_kind_of_prefere_o_tipo_informado_e_so_adivinha_sem_ele():
    from desk_ctrl.battery import Device

    # "Kiri" pelo nome seria fone; o Windows diz que é um celular.
    assert kind_of(Device("A", "Kiri", 50, kind="phone")) == "phone"
    assert kind_of(Device("A", "Kiri", 50)) == "headset"
    assert kind_of(Device("A", "Coisa", 50, kind="desconhecido")) == "generic"
    assert glyph_for(Device("A", "X", 50, kind="mouse")) == GLYPHS["mouse"]
    assert set(GLYPHS) >= {"keyboard", "mouse", "headset", "controller", "phone", "generic"}


# --- Posição do painel --------------------------------------------------------------------

SCREEN = Rect(0, 0, 2560, 1440)


def _bar(top, bottom, scale=1.0, monitor=SCREEN):
    bar = Rect(monitor.left, top, monitor.right, bottom)
    return TaskbarInfo(bar, Rect(monitor.right - 270, top, monitor.right, bottom), monitor, scale)


def test_painel_barra_fixa_embaixo_usa_a_area_util():
    available = Rect(0, 0, 2560, 1392)
    x, y = flyout_origin(SCREEN, available, 360, 400, _bar(1392, 1440))
    assert (x, y) == (2560 - 360 - 12, 1392 - 400 - 12)


def test_painel_barra_em_auto_ocultar_reserva_a_faixa_dela():
    # Escondida, a barra fica 2 px à mostra (1438-1486) e a área útil é a tela toda.
    x, y = flyout_origin(SCREEN, SCREEN, 360, 400, _bar(1438, 1486))
    assert y + 400 <= 1440 - 48  # não fica embaixo da barra quando ela aparece
    assert (x, y) == (2560 - 360 - 12, 1440 - 48 - 400 - 12)


def test_painel_barra_em_cima_abre_no_alto_a_direita():
    available = Rect(0, 48, 2560, 1440)
    x, y = flyout_origin(SCREEN, available, 360, 400, _bar(0, 48))
    assert (x, y) == (2560 - 360 - 12, 48 + 12)
    # Em cima e em auto-ocultar (escondida acima da tela).
    _, y = flyout_origin(SCREEN, SCREEN, 360, 400, _bar(-46, 2))
    assert y == 48 + 12


def test_painel_com_escala_de_150_converte_a_altura_da_barra():
    # 150%: a barra tem 72 px físicos = 48 lógicos; a tela lógica é 1707x960.
    screen = Rect(0, 0, 1707, 960)
    info = _bar(2088, 2160, scale=1.5, monitor=Rect(0, 0, 2560, 2160))
    _, y = flyout_origin(screen, screen, 360, 400, info)
    assert y == 960 - 48 - 400 - 12


def test_painel_sem_informacao_da_barra_segue_a_area_util():
    assert flyout_origin(SCREEN, Rect(0, 0, 2560, 1392), 360, 400)[1] == 1392 - 400 - 12
    assert flyout_origin(SCREEN, Rect(0, 48, 2560, 1440), 360, 400)[1] == 48 + 12


def test_painel_em_monitor_secundario_a_direita():
    screen = Rect(2560, 0, 4480, 1080)
    x, y = flyout_origin(screen, Rect(2560, 0, 4480, 1032), 360, 400, _bar(1392, 1440))
    assert x == 4480 - 360 - 12 and y == 1032 - 400 - 12


def test_show_at_corner_usa_a_barra_injetada(qapp):
    panel = FlyoutPanel(taskbar_finder=lambda: None)
    panel.show_at_corner()
    try:
        screen = QGuiApplication.screenAt(panel.geometry().center())
        assert screen is not None
        assert panel.geometry().bottom() < screen.availableGeometry().bottom()
    finally:
        panel.hide()


def test_painel_mais_alto_que_a_area_mantem_o_topo_visivel():
    available = Rect(0, 0, 1366, 720)
    _, y = flyout_origin(Rect(0, 0, 1366, 768), available, 360, 900, _bar(720, 768))
    assert y == 0


def test_painel_em_monitor_secundario_ignora_a_barra_do_principal(qapp, monkeypatch):
    calls = []
    panel = FlyoutPanel(taskbar_finder=lambda: calls.append(1) or _bar(1392, 1440))
    seen = {}

    def fake_origin(screen, available, width, height, taskbar=None, margin=12):
        seen["taskbar"] = taskbar
        return 0, 0

    monkeypatch.setattr("desk_ctrl.flyout.flyout_origin", fake_origin)
    monkeypatch.setattr("desk_ctrl.flyout._rect", lambda _q: Rect(0, 0, 1920, 1080))

    class FakeScreen:
        def geometry(self):
            return None

        def availableGeometry(self):
            return None

    fake = FakeScreen()
    monkeypatch.setattr(QGuiApplication, "screenAt", staticmethod(lambda _pos: fake))
    panel.show_at_corner()
    panel.hide()
    assert seen["taskbar"] is None and calls == []  # nem consultou a barra


# --- Painel já aberto: tamanho e posição acompanham o conteúdo -----------------------------


def _visible_panel(qapp: QApplication, tmp_path: Path, edge: str, count: int | None) -> FlyoutPanel:
    """Painel aberto com `count` dispositivos (None: ainda lendo) e a barra de 48 px em `edge`."""
    from desk_ctrl.history import HistoryStore, Sample

    store = HistoryStore(tmp_path / "historico.csv")
    store.append([Sample(NOW.replace(hour=h), i, f"D{i}", 90 - h) for h in (9, 12) for i in "AB"])
    geo = QGuiApplication.primaryScreen().geometry()
    monitor = Rect(geo.left(), geo.top(), geo.left() + geo.width(), geo.top() + geo.height())
    top = monitor.top if edge == "top" else monitor.bottom - 48
    bar = _bar(top, top + 48, monitor=monitor)
    panel = FlyoutPanel(history=store, now=lambda: NOW, taskbar_finder=lambda: bar)
    if count is not None:
        panel.set_statuses(_devices(count), 20)
    qapp.processEvents()  # o "perdi o foco" do painel anterior fecharia este
    panel.show_at_corner()
    qapp.processEvents()
    assert panel.isVisible()
    return panel


def _devices(count: int) -> list[DeviceStatus]:
    return [_status("ABCD"[i], f"Dispositivo {i}", 80 - 10 * i) for i in range(count)]


def _check_place(qapp: QApplication, panel: FlyoutPanel, edge: str) -> None:
    """Dentro da área útil menos a margem, colado na barra e igual ao painel reaberto."""
    qapp.processEvents()
    assert panel.isVisible()
    geo = panel.geometry()
    screen = panel.screen().availableGeometry()
    if edge == "top":
        assert geo.top() == screen.top() + 48 + 12
    else:
        assert geo.bottom() + 1 == screen.bottom() + 1 - 48 - 12
    assert geo.right() + 1 == screen.right() + 1 - 12
    if panel._tab == "devices":
        heights = [card.height() for card in panel._cards.values()]
        assert all(h > 50 for h in heights), heights
    panel.hide()
    qapp.processEvents()
    panel.show_at_corner()
    qapp.processEvents()
    assert panel.geometry() == geo


@pytest.mark.parametrize("edge", ["bottom", "top"])
@pytest.mark.parametrize(
    ("before", "after"), [(None, 3), (0, 1), (0, 3), (1, 2), (2, 3), (3, 4), (3, 2), (3, 0)]
)
def test_painel_aberto_acompanha_a_lista(qapp, tmp_path, edge, before, after):
    panel = _visible_panel(qapp, tmp_path, edge, before)
    try:
        panel.set_statuses(_devices(after), 20)
        _check_place(qapp, panel, edge)
    finally:
        panel.hide()


@pytest.mark.parametrize("edge", ["bottom", "top"])
@pytest.mark.parametrize("count", [1, 2, 3])
def test_painel_aberto_acompanha_a_troca_de_aba(qapp, tmp_path, edge, count):
    panel = _visible_panel(qapp, tmp_path, edge, count)
    opened = panel.geometry()
    try:
        panel._tab_buttons["history"].click()
        assert panel.height() != opened.height()
        _check_place(qapp, panel, edge)
        panel._tab_buttons["devices"].click()
        _check_place(qapp, panel, edge)
        assert panel.geometry() == opened
    finally:
        panel.hide()


@pytest.mark.parametrize("edge", ["bottom", "top"])
def test_lista_muda_com_o_historico_aberto(qapp, tmp_path, edge):
    """Os cartões nascem com a aba deles escondida e aparecem certos ao voltar."""
    panel = _visible_panel(qapp, tmp_path, edge, 1)
    try:
        panel._tab_buttons["history"].click()
        panel.set_statuses(_devices(3), 20)
        _check_place(qapp, panel, edge)
        panel._tab_buttons["devices"].click()
        _check_place(qapp, panel, edge)
    finally:
        panel.hide()


@pytest.mark.parametrize("tab", ["devices", "history"])
@pytest.mark.parametrize("edge", ["bottom", "top"])
def test_nome_que_passa_a_ocupar_mais_linhas(qapp, tmp_path, edge, tab):
    """A lista é a mesma, mas o cartão (ou a legenda) precisa de mais altura."""
    panel = _visible_panel(qapp, tmp_path, edge, 2)
    try:
        panel._tab_buttons[tab].click()
        before = panel.height()
        long_name = "Mouse do trabalho da mesa da sala grande"
        panel.set_statuses([_status("A", long_name), _status("B", long_name)], 20)
        _check_place(qapp, panel, edge)
        assert panel.height() > before
    finally:
        panel.hide()


@pytest.mark.parametrize("edge", ["bottom", "top"])
def test_mensagem_longa_com_o_painel_aberto(qapp, tmp_path, edge):
    panel = _visible_panel(qapp, tmp_path, edge, 0)
    try:
        panel.set_error("falha " * 40)
        _check_place(qapp, panel, edge)
    finally:
        panel.hide()


def test_painel_aberto_fica_na_tela_em_que_esta(qapp, tmp_path, monkeypatch):
    """Ao refazer a posição, o cursor pode já estar em outro monitor."""
    panel = _visible_panel(qapp, tmp_path, "bottom", 1)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(QGuiApplication, "screenAt", staticmethod(lambda _pos: object()))
            panel._tab_buttons["history"].click()
        _check_place(qapp, panel, "bottom")
    finally:
        panel.hide()


def test_painel_fechado_nao_consulta_a_barra(qapp):
    calls = []
    panel = FlyoutPanel(taskbar_finder=lambda: calls.append(1))
    panel.set_statuses(_devices(3), 20)
    assert calls == []


def test_cartao_que_saiu_some_na_hora(qapp, tmp_path):
    panel = _visible_panel(qapp, tmp_path, "bottom", 2)
    try:
        old = list(panel._cards.values())
        panel.set_statuses(_devices(1), 20)
        assert all(card.isHidden() for card in old)
    finally:
        panel.hide()


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("Telefone do João", "generic"),
        ("Fone JBL", "headset"),
        ("Fones Bluetooth", "headset"),
        ("X11mouse2", "mouse"),
        ("Megafone", "generic"),
    ],
)
def test_palpite_pelo_nome_so_casa_inicio_de_palavra(name, kind):
    assert device_kind(name) == kind
