"""Acesso à barra de tarefas do Windows (posição, visibilidade, tema, tela cheia)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import functools
import winreg
from dataclasses import dataclass

TASKBAR_CLASS = "Shell_TrayWnd"
TRAY_NOTIFY_CLASS = "TrayNotifyWnd"
GAP = 4  # px entre o widget e a bandeja do sistema


HWND_TOP = 0
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
GWL_STYLE = -16
WS_POPUP = 0x80000000
WS_CHILD = 0x40000000
WS_CLIPSIBLINGS = 0x04000000
MONITOR_DEFAULTTONEAREST = 2
RDW_INVALIDATE = 0x0001
PERSONALIZE_KEY = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"


@dataclass(frozen=True)
class Rect:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top


@dataclass(frozen=True)
class TaskbarInfo:
    bar: Rect  # a barra inteira (em pixels físicos)
    tray: Rect  # bandeja do sistema + relógio
    monitor: Rect  # o monitor onde a barra está
    scale: float = 1.0  # escala do monitor da barra (1.5 = 150%)
    hwnd: int = 0  # janela da barra (Shell_TrayWnd); muda se o Explorer reiniciar

    @property
    def edge(self) -> str:
        """Borda da tela onde a barra fica: "top" ou "bottom" (o Windows 11 não tem lateral)."""
        bar_center = self.bar.top + self.bar.bottom
        monitor_center = self.monitor.top + self.monitor.bottom
        return "top" if bar_center < monitor_center else "bottom"

    @property
    def thickness(self) -> int:
        """Altura da barra em pixels lógicos (os da interface Qt)."""
        return round(self.bar.height / self.scale)


def widget_origin(info: TaskbarInfo, width: int, height: int) -> tuple[int, int]:
    """Canto do widget DENTRO da barra (coordenadas dela): à esquerda da bandeja, centrado.

    O widget é janela filha da barra, como no app original; por isso as coordenadas são
    relativas à barra e ele acompanha o auto-ocultar sem precisar se esconder.
    """
    tray_left = info.tray.left if info.tray.width > 0 else info.bar.right
    x = tray_left - info.bar.left - GAP - width
    y = (info.bar.height - height) // 2
    return x, y


def widget_logical_rect(
    info: TaskbarInfo,
    x: int,
    y: int,
    width: int,
    height: int,
    screen_origin: tuple[int, int] = (0, 0),
) -> Rect:
    """Retângulo do widget na tela, em pixels lógicos (os do Qt).

    `x`, `y`, `width` e `height` são os físicos usados no encaixe (relativos à barra);
    `screen_origin` é o canto da tela do monitor da barra no sistema do Qt.
    """
    scale = info.scale or 1.0
    left = screen_origin[0] + round((info.bar.left + x - info.monitor.left) / scale)
    top = screen_origin[1] + round((info.bar.top + y - info.monitor.top) / scale)
    return Rect(left, top, left + round(width / scale), top + round(height / scale))


# --- Win32 --------------------------------------------------------------------------------


@functools.cache  # o widget consulta a barra a cada 500 ms: configurar a DLL uma vez só
def _user32():
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.FindWindowW.restype = wt.HWND
    u.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
    u.FindWindowExW.restype = wt.HWND
    u.FindWindowExW.argtypes = [wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR]
    u.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    u.MonitorFromWindow.restype = wt.HANDLE
    u.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
    u.GetMonitorInfoW.argtypes = [wt.HANDLE, ctypes.c_void_p]
    u.GetParent.restype = wt.HWND
    u.GetParent.argtypes = [wt.HWND]
    u.SetParent.restype = wt.HWND
    u.SetParent.argtypes = [wt.HWND, wt.HWND]
    u.IsWindow.argtypes = [wt.HWND]
    u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    u.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
    u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    u.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
    u.RedrawWindow.argtypes = [wt.HWND, ctypes.c_void_p, wt.HANDLE, wt.UINT]
    u.SetWindowPos.argtypes = [
        wt.HWND,
        wt.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wt.UINT,
    ]
    return u


@functools.cache
def _shcore():
    s = ctypes.WinDLL("shcore")
    s.GetDpiForMonitor.argtypes = [
        wt.HANDLE,
        ctypes.c_int,
        ctypes.POINTER(wt.UINT),
        ctypes.POINTER(wt.UINT),
    ]
    s.GetDpiForMonitor.restype = ctypes.c_long
    return s


MDT_EFFECTIVE_DPI = 0


def monitor_scale(monitor_handle) -> float:
    """Escala do monitor (DPI efetivo / 96). 1.0 se o Windows não informar."""
    try:
        dpi_x, dpi_y = wt.UINT(), wt.UINT()
        result = _shcore().GetDpiForMonitor(
            monitor_handle, MDT_EFFECTIVE_DPI, ctypes.byref(dpi_x), ctypes.byref(dpi_y)
        )
        if result == 0 and dpi_x.value:
            return dpi_x.value / 96
    except (OSError, AttributeError):
        pass
    return 1.0


class _MonitorInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("rcMonitor", wt.RECT),
        ("rcWork", wt.RECT),
        ("dwFlags", wt.DWORD),
    ]


def _rect_of(user32, hwnd) -> Rect:
    r = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return Rect(r.left, r.top, r.right, r.bottom)


def find_taskbar() -> TaskbarInfo | None:
    """Barra principal na horizontal, ou None (não achou, ou está na lateral)."""
    try:
        user32 = _user32()
        hwnd = user32.FindWindowW(TASKBAR_CLASS, None)
        if not hwnd:
            return None
        bar = _rect_of(user32, hwnd)
        if bar.width <= bar.height:
            return None
        tray_hwnd = user32.FindWindowExW(hwnd, None, TRAY_NOTIFY_CLASS, None)
        tray = (
            _rect_of(user32, tray_hwnd)
            if tray_hwnd
            else Rect(bar.right, bar.top, bar.right, bar.bottom)
        )
        monitor_handle = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
        info = _MonitorInfo()
        info.cbSize = ctypes.sizeof(_MonitorInfo)
        if not user32.GetMonitorInfoW(monitor_handle, ctypes.byref(info)):
            return None
        m = info.rcMonitor
        monitor = Rect(m.left, m.top, m.right, m.bottom)
        return TaskbarInfo(bar, tray, monitor, monitor_scale(monitor_handle), int(hwnd))
    except (OSError, AttributeError):
        return None


def taskbar_uses_light_theme() -> bool:
    """O tema da barra é independente do dos aplicativos (SystemUsesLightTheme)."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PERSONALIZE_KEY) as key:
            return bool(winreg.QueryValueEx(key, "SystemUsesLightTheme")[0])
    except OSError:
        return False


def embed_in_taskbar(hwnd: int, taskbar: int, x: int, y: int, width: int, height: int) -> bool:
    """Põe a janela DENTRO da barra (filha de `Shell_TrayWnd`, como o app original) e a posiciona.

    Coordenadas e tamanho em pixels físicos, relativos à barra. False se o Windows recusar.
    """
    try:
        u = _user32()
        if u.GetParent(hwnd) != taskbar:
            style = u.GetWindowLongPtrW(hwnd, GWL_STYLE)
            u.SetWindowLongPtrW(hwnd, GWL_STYLE, (style & ~WS_POPUP) | WS_CHILD | WS_CLIPSIBLINGS)
            if not u.SetParent(hwnd, taskbar):
                return False
        return bool(
            u.SetWindowPos(hwnd, HWND_TOP, x, y, width, height, SWP_NOACTIVATE | SWP_SHOWWINDOW)
        )
    except (OSError, AttributeError):
        return False


def redraw_window(hwnd: int) -> bool:
    """Pede ao Windows que redesenhe a janela (WM_PAINT). False se não deu.

    Janela em camada (fundo transparente do Qt) encaixada como filha de outra janela: sem este
    pedido, o que o Qt desenha por conta própria (`update()`) não chegava à tela, que ficava com
    o primeiro desenho (na barra real: widget em 15% com o painel em 56%). O WM_PAINT pedido aqui
    faz o Qt desenhar de novo pelo caminho que o Windows mostra. Medido em janela de teste: só
    RDW_INVALIDATE já basta, e o desenho sai quando a fila de eventos esvazia, depois do
    reencaixe (vale também quando a largura muda). Na janela de teste, depois do 1º pedido o
    `update()` já chega à tela; na barra real (janela do Explorer, outro processo) isso não foi
    medido, por isso o widget pede o redesenho a cada mudança (ver `TaskbarWidget._repaint`).
    """
    if not hwnd:
        return False  # com NULL o Windows redesenharia a área de trabalho inteira
    try:
        return bool(_user32().RedrawWindow(hwnd, None, None, RDW_INVALIDATE))
    except (OSError, AttributeError):
        return False


def window_alive(hwnd: int) -> bool:
    try:
        return bool(_user32().IsWindow(hwnd))
    except (OSError, AttributeError):
        return False
