"""Painel aberto em cima do widget da barra: conta pura, widget, painel e fiação."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime  # noqa: E402

import pytest  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from desk_ctrl.battery import Device  # noqa: E402
from desk_ctrl.flyout import FlyoutPanel, flyout_origin, flyout_origin_over  # noqa: E402
from desk_ctrl.monitor import DeviceStatus  # noqa: E402
from desk_ctrl.taskbar import Rect, TaskbarInfo, widget_origin  # noqa: E402
from desk_ctrl.taskbar_widget import HEIGHT, TaskbarWidget  # noqa: E402

NOW = datetime(2026, 12, 5, 10, 0)
SCREEN = Rect(0, 0, 2560, 1440)
BOTTOM_AREA = Rect(0, 0, 2560, 1392)
TOP_AREA = Rect(0, 48, 2560, 1440)


def bar(top: int, bottom: int, monitor: Rect = SCREEN, scale: float = 1.0) -> TaskbarInfo:
    return TaskbarInfo(
        Rect(monitor.left, top, monitor.right, bottom),
        Rect(monitor.right - 270, top, monitor.right, bottom),
        monitor,
        scale,
        hwnd=77,
    )


# --- conta pura ---


def test_barra_embaixo_painel_centrado_acima_do_widget():
    widget = Rect(2000, 1400, 2200, 1432)  # centro x = 2100
    x, y = flyout_origin_over(widget, SCREEN, BOTTOM_AREA, 360, 400, bar(1392, 1440))
    assert x == 2100 - 180
    assert y + 400 <= widget.top  # acima do widget
    assert y == 1392 - 400 - 12  # e dentro da área útil, com a margem


def test_barra_em_cima_painel_abaixo_do_widget():
    widget = Rect(2000, 8, 2200, 40)
    x, y = flyout_origin_over(widget, SCREEN, TOP_AREA, 360, 400, bar(0, 48))
    assert x == 1920
    assert y >= widget.bottom and y == 48 + 12


def test_nao_sai_da_area_util_pela_direita_nem_pela_esquerda():
    right = flyout_origin_over(Rect(2400, 1400, 2540, 1432), SCREEN, BOTTOM_AREA, 360, 400, None)
    assert right[0] == 2560 - 360 - 12
    left = flyout_origin_over(Rect(20, 1400, 120, 1432), SCREEN, BOTTOM_AREA, 360, 400, None)
    assert left[0] == 12


def test_monitor_que_nao_comeca_em_zero():
    screen = Rect(2560, 0, 4480, 1080)
    area = Rect(2560, 0, 4480, 1032)
    x, _ = flyout_origin_over(Rect(2570, 1040, 2650, 1072), screen, area, 360, 400, None)
    assert x == 2560 + 12
    x, _ = flyout_origin_over(Rect(4400, 1040, 4470, 1072), screen, area, 360, 400, None)
    assert x == 4480 - 360 - 12


def test_sem_info_da_barra_decide_pelo_lado_do_widget():
    _, bottom_y = flyout_origin_over(Rect(1000, 1400, 1100, 1432), SCREEN, BOTTOM_AREA, 360, 400)
    assert bottom_y == 1392 - 400 - 12
    _, top_y = flyout_origin_over(Rect(1000, 8, 1100, 40), SCREEN, TOP_AREA, 360, 400)
    assert top_y == 48 + 12


def test_barra_em_auto_ocultar_reserva_a_faixa_dela():
    # Escondida, a área útil é a tela inteira; a barra aparece por cima ao clicar no widget.
    x, y = flyout_origin_over(
        Rect(2000, 1442, 2200, 1474), SCREEN, SCREEN, 360, 400, bar(1438, 1486)
    )
    assert y + 400 <= 1440 - 48
    assert x == 1920


def test_painel_mais_alto_que_a_area_mantem_o_topo_a_vista():
    area = Rect(0, 0, 1366, 720)
    _, y = flyout_origin_over(
        Rect(600, 730, 700, 760),
        Rect(0, 0, 1366, 768),
        area,
        360,
        900,
        bar(720, 768, Rect(0, 0, 1366, 768)),
    )
    assert y == 0


def test_o_canto_continua_igual():
    assert flyout_origin(SCREEN, BOTTOM_AREA, 360, 400, bar(1392, 1440)) == (
        2560 - 360 - 12,
        1392 - 400 - 12,
    )


# --- retângulo do widget na tela ---


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


class Embed:
    def __init__(self, ok: bool = True) -> None:
        self.ok = ok

    def __call__(self, *_args: int) -> bool:
        return self.ok


def make_widget(info: TaskbarInfo | None, embed: Embed | None = None) -> TaskbarWidget:
    widget = TaskbarWidget(
        finder=lambda: info,
        light_theme=lambda: False,
        embed=embed or Embed(),
        interval_ms=100000,
        redraw=lambda _hwnd: False,  # offscreen: winId() é um contador, não uma janela do Windows
    )
    widget.set_enabled(True)
    widget.set_statuses([DeviceStatus(Device("A", "Mouse", 80), NOW, False)], 20)
    return widget


def test_widget_de_teste_nao_chama_o_windows_com_handle_inventado(qapp, monkeypatch):
    # Na plataforma offscreen o winId() é um contador (1, 2, 3...), não um HWND: o redesenho do
    # widget de teste não pode ir ao RedrawWindow de verdade.
    from desk_ctrl import taskbar

    real = taskbar._user32
    chamadas: list[int] = []

    class Spy:
        def __getattr__(self, name: str):
            return getattr(real(), name)

        def RedrawWindow(self, hwnd, *args):  # noqa: N802 (nome da API do Windows)
            chamadas.append(hwnd)
            return 0

    monkeypatch.setattr(taskbar, "_user32", lambda: Spy())
    widget = make_widget(bar(1392, 1440))
    try:
        widget.set_statuses([DeviceStatus(Device("A", "Mouse", 40), NOW, False)], 20)
        assert chamadas == []
    finally:
        widget.close()


def test_widget_informa_onde_esta_na_tela(qapp):
    info = bar(1392, 1440)
    widget = make_widget(info)
    try:
        rect = widget.global_rect()
        x, y = widget_origin(info, widget.width(), HEIGHT)
        assert rect == Rect(x, 1392 + y, x + widget.width(), 1392 + y + HEIGHT)
        assert rect.bottom <= 1440 and rect.top >= 1392
    finally:
        widget.set_enabled(False)


def test_retangulo_do_widget_vem_em_pixels_logicos_com_escala(qapp):
    monitor = Rect(0, 0, 3840, 2160)  # 200%: a tela lógica é 1920x1080
    info = bar(2064, 2160, monitor, scale=2.0)
    widget = make_widget(info)
    try:
        rect = widget.global_rect()
        phys_w, phys_h = round(widget.width() * 2), round(HEIGHT * 2)
        x, y = widget_origin(info, phys_w, phys_h)
        assert rect == Rect(x // 2, (2064 + y) // 2, (x + phys_w) // 2, (2064 + y + phys_h) // 2)
        assert rect.bottom <= 1080
    finally:
        widget.set_enabled(False)


def test_sem_widget_visivel_nao_ha_retangulo(qapp):
    widget = make_widget(bar(1392, 1440))
    widget.set_enabled(False)
    assert widget.global_rect() is None
    nowhere = make_widget(None)
    assert nowhere.global_rect() is None
    refused = make_widget(bar(1392, 1440), Embed(ok=False))
    try:
        assert refused.global_rect() is None  # o Windows recusou o encaixe: não há onde apontar
    finally:
        refused.set_enabled(False)


# --- painel ---


def primary_geometry() -> tuple[Rect, Rect]:
    screen = QGuiApplication.primaryScreen()
    g, a = screen.geometry(), screen.availableGeometry()
    return (
        Rect(g.left(), g.top(), g.left() + g.width(), g.top() + g.height()),
        Rect(a.left(), a.top(), a.left() + a.width(), a.top() + a.height()),
    )


def statuses(count: int) -> list[DeviceStatus]:
    return [DeviceStatus(Device(f"D{i}", f"Disp {i}", 80 - i), NOW, False) for i in range(count)]


def test_painel_abre_centrado_acima_do_widget(qapp):
    geo, _ = primary_geometry()
    info = bar(geo.bottom - 48, geo.bottom, geo)
    centre = geo.left + geo.width // 2
    widget_rect = Rect(centre - 90, geo.bottom - 40, centre + 90, geo.bottom - 8)
    panel = FlyoutPanel(taskbar_finder=lambda: info, anchor_finder=lambda: widget_rect)
    panel.set_statuses(statuses(2), 20)
    qapp.processEvents()
    panel.show_at_corner()
    try:
        g = panel.geometry()
        assert g.left() + g.width() // 2 == centre
        assert g.bottom() < widget_rect.top
        assert g.bottom() + 1 == geo.bottom - 48 - 12
    finally:
        panel.hide()


def test_painel_preso_na_area_util_quando_o_widget_esta_na_ponta(qapp):
    geo, _ = primary_geometry()
    info = bar(geo.bottom - 48, geo.bottom, geo)
    widget_rect = Rect(geo.right - 70, geo.bottom - 40, geo.right - 4, geo.bottom - 8)
    panel = FlyoutPanel(taskbar_finder=lambda: info, anchor_finder=lambda: widget_rect)
    panel.show_at_corner()
    try:
        assert panel.geometry().right() + 1 == geo.right - 12
        assert panel.geometry().left() >= geo.left + 12
    finally:
        panel.hide()


def test_sem_widget_ou_no_modo_bandeja_o_canto_e_como_antes(qapp):
    geo, _ = primary_geometry()
    info = bar(geo.bottom - 48, geo.bottom, geo)
    corner = FlyoutPanel(taskbar_finder=lambda: info)
    none = FlyoutPanel(taskbar_finder=lambda: info, anchor_finder=lambda: None)
    for panel in (corner, none):
        panel.show_at_corner()
        try:
            assert panel.geometry().right() + 1 == geo.right - PANEL_MARGIN_OFFSET
            assert panel.geometry().bottom() + 1 == geo.bottom - 48 - 12
        finally:
            panel.hide()
        qapp.processEvents()


PANEL_MARGIN_OFFSET = 12


@pytest.mark.parametrize("edge", ["bottom", "top"])
def test_painel_aberto_continua_centrado_e_dentro_da_tela_quando_a_lista_muda(qapp, edge):
    geo, _ = primary_geometry()
    top = geo.top if edge == "top" else geo.bottom - 48
    info = bar(top, top + 48, geo)
    centre = geo.left + geo.width // 2
    widget_rect = Rect(centre - 90, top + 8, centre + 90, top + 40)
    panel = FlyoutPanel(taskbar_finder=lambda: info, anchor_finder=lambda: widget_rect)
    qapp.processEvents()
    panel.show_at_corner()
    try:
        for count in (0, 1, 3, 1):
            panel.set_statuses(statuses(count), 20)
            qapp.processEvents()
            g = panel.geometry()
            assert g.left() + g.width() // 2 == centre
            assert g.top() >= geo.top + (48 if edge == "top" else 0)
            if edge == "bottom":
                assert g.bottom() + 1 <= geo.bottom - 48 - 12 + 1
                assert g.bottom() < widget_rect.top
            else:
                assert g.top() > widget_rect.bottom
    finally:
        panel.hide()


def test_reabrir_usa_o_widget_de_agora(qapp):
    geo, _ = primary_geometry()
    info = bar(geo.bottom - 48, geo.bottom, geo)
    where = {"rect": Rect(geo.left + 100, geo.bottom - 40, geo.left + 280, geo.bottom - 8)}
    panel = FlyoutPanel(taskbar_finder=lambda: info, anchor_finder=lambda: where["rect"])
    panel.show_at_corner()
    first = panel.geometry().center().x()
    panel.hide()
    qapp.processEvents()
    where["rect"] = Rect(geo.left + 400, geo.bottom - 40, geo.left + 580, geo.bottom - 8)
    panel.show_at_corner()
    try:
        assert panel.geometry().center().x() > first
    finally:
        panel.hide()
