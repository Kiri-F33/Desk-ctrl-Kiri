"""Brilho por software: uma película preta e transparente sobre a tela que não aceita comando.

Serve para TV, projetor, adaptador USB, dock e monitor com o DDC/CI desligado. A película deixa os
cliques passarem, não sai nas capturas de tela e some junto com o app.
"""

from __future__ import annotations

import ctypes as ct
from collections.abc import Callable, Mapping
from ctypes import wintypes as w

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QWidget

from desk_ctrl.monitors_ddcci import MONITORINFOEXW, EnumProc

DARKEST = 0.8  # 0% ainda deixa ver a tela: quem escurece demais precisa conseguir voltar
HWND_TOPMOST = -1
SWP_NOACTIVATE = 0x0010
WDA_EXCLUDEFROMCAPTURE = 0x11

Area = tuple[int, int, int, int]  # x, y, largura e altura, em pixels da tela


def opacity_for(percent: int) -> float:
    return DARKEST * (100 - max(0, min(100, percent))) / 100


def screen_areas() -> dict[str, Area]:
    r"""Onde fica cada tela: `\\.\DISPLAY1` -> área, do jeito que o Windows mede."""
    user = ct.WinDLL("user32", use_last_error=True, winmode=0x800)
    found: dict[str, Area] = {}

    @EnumProc
    def collect(handle, _dc, _rect, _data):
        info = MONITORINFOEXW(cbSize=ct.sizeof(MONITORINFOEXW))
        if user.GetMonitorInfoW(w.HMONITOR(handle), ct.byref(info)):
            r = info.rcMonitor
            found[info.szDevice] = r.left, r.top, r.right - r.left, r.bottom - r.top
        return True

    user.EnumDisplayMonitors(None, None, collect, 0)
    return found


def place_film(hwnd: int, area: Area) -> None:
    user = ct.WinDLL("user32", use_last_error=True, winmode=0x800)
    user.SetWindowDisplayAffinity(w.HWND(hwnd), WDA_EXCLUDEFROMCAPTURE)
    user.SetWindowPos(w.HWND(hwnd), w.HWND(HWND_TOPMOST), *area, SWP_NOACTIVATE)


class _Film(QWidget):
    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.Window, Qt.GlobalColor.black)
        self.setPalette(palette)
        self.area: Area | None = None


class SoftDimmer:
    """Mantém uma película por tela escurecida. Só na thread da interface."""

    def __init__(
        self,
        areas: Callable[[], dict[str, Area]] = screen_areas,
        place: Callable[[int, Area], None] = place_film,
    ) -> None:
        self._areas, self._place = areas, place
        self.films: dict[str, _Film] = {}

    def sync(self, levels: Mapping[str, int]) -> bool:
        """`levels`: tela -> brilho em %. True se alguma película entrou ou mudou de lugar."""
        wanted = {device: level for device, level in levels.items() if level < 100}
        if not wanted and not self.films:
            return False
        areas = self._areas()
        moved = False
        for device in self.films.keys() - (wanted.keys() & areas.keys()):
            film = self.films.pop(device)
            film.hide()
            film.deleteLater()
        for device, level in wanted.items():
            if device not in areas:
                continue
            film = self.films.get(device)
            if film is None:
                film = self.films[device] = _Film()
            film.setWindowOpacity(opacity_for(level))
            if film.area != areas[device]:
                film.area = areas[device]
                film.show()
                self._place(int(film.winId()), film.area)
                moved = True
        return moved
