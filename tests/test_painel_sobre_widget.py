"""Painel aberto em cima do widget da barra: conta pura, widget, painel e fiação."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime  # noqa: E402

import pytest  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from desk_ctrl.battery import Device  # noqa: E402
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


PANEL_MARGIN_OFFSET = 12
