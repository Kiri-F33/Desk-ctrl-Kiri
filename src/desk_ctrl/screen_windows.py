"""Enumeração das janelas do Windows (ctypes) e o material do painel naquele momento.

A decisão do estado da tela fica em `translucenttb.py` (pura); aqui só se descreve o que o
Windows mostra agora. Tudo falha em silêncio: sem Windows ou com erro, devolve vazio/None.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import sys
from collections.abc import Callable

from desk_ctrl.material import Material, MeasuredBackdrop, Rgb, material_for
from desk_ctrl.translucenttb import Settings, WindowInfo, load_settings, screen_appearance

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_NOACTIVATE = 0x08000000
GA_ROOT = 2
DWMWA_CLOAKED = 14
MONITOR_DEFAULTTONULL = 0
MONITOR_DEFAULTTONEAREST = 2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _uses_process_names(settings: Settings) -> bool:
    ruled = (*settings.visible.rules, *settings.maximized.rules)
    return bool(settings.ignored.process_name) or any(r.kind == "process_name" for r in ruled)


def _uses_titles(settings: Settings) -> bool:
    ruled = (*settings.visible.rules, *settings.maximized.rules)
    return bool(settings.ignored.window_title) or any(r.kind == "window_title" for r in ruled)


def monitor_of_window(hwnd: int) -> int:
    """O monitor (HMONITOR) onde a janela está; 0 se não der para saber."""
    if sys.platform != "win32":
        return 0
    try:
        user32 = ctypes.WinDLL("user32", winmode=0x800)
        user32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
        user32.MonitorFromWindow.restype = wt.HANDLE
        return int(user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST) or 0)
    except (OSError, AttributeError):
        return 0


def list_windows(need_process: bool = True, need_title: bool = True) -> list[WindowInfo]:
    """Janelas de nível superior, do topo ao fundo; as deste processo ficam de fora."""
    if sys.platform != "win32":
        return []
    try:
        return _list_windows(need_process, need_title)
    except (OSError, AttributeError, ValueError):
        return []


def _list_windows(need_process: bool, need_title: bool) -> list[WindowInfo]:
    user32 = ctypes.WinDLL("user32", winmode=0x800)
    kernel32 = ctypes.WinDLL("kernel32", winmode=0x800)
    dwm = ctypes.WinDLL("dwmapi", winmode=0x800)
    user32.EnumWindows.argtypes = [ctypes.c_void_p, wt.LPARAM]
    user32.IsWindowVisible.argtypes = [wt.HWND]
    user32.IsZoomed.argtypes = [wt.HWND]
    user32.IsIconic.argtypes = [wt.HWND]
    user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
    user32.GetAncestor.restype = wt.HWND
    user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
    user32.MonitorFromWindow.restype = wt.HANDLE
    user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    user32.GetForegroundWindow.restype = wt.HWND
    dwm.DwmGetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]
    kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    kernel32.OpenProcess.restype = wt.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wt.HANDLE,
        wt.DWORD,
        wt.LPWSTR,
        ctypes.POINTER(wt.DWORD),
    ]
    kernel32.CloseHandle.argtypes = [wt.HANDLE]

    foreground = user32.GetForegroundWindow()
    own_pid = os.getpid()
    handles: list[int] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def collect(hwnd, _lparam):
        handles.append(hwnd)
        return True

    user32.EnumWindows(collect, 0)  # ordem de z: do topo para o fundo

    def text_of(fn: Callable, hwnd: int) -> str:
        buf = ctypes.create_unicode_buffer(512)
        fn(hwnd, buf, len(buf))
        return buf.value

    def exe_of(pid: int) -> str:
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wt.DWORD(len(buf))
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return os.path.basename(buf.value)
            return ""
        finally:
            kernel32.CloseHandle(handle)

    windows: list[WindowInfo] = []
    for hwnd in handles:
        pid = wt.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == own_pid:
            continue
        cloaked = wt.DWORD(0)
        dwm.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), 4)
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        windows.append(
            WindowInfo(
                monitor=int(user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONULL) or 0),
                maximized=bool(user32.IsZoomed(hwnd)),
                minimized=bool(user32.IsIconic(hwnd)),
                visible=bool(user32.IsWindowVisible(hwnd)),
                cloaked=cloaked.value != 0,
                tool_window=bool(ex & WS_EX_TOOLWINDOW),
                no_activate=bool(ex & WS_EX_NOACTIVATE),
                app_window=bool(ex & WS_EX_APPWINDOW),
                top_level=user32.GetAncestor(hwnd, GA_ROOT) == hwnd,
                class_name=text_of(user32.GetClassNameW, hwnd),
                title=text_of(user32.GetWindowTextW, hwnd) if need_title else "",
                process_name=exe_of(pid.value) if need_process else "",
                foreground=hwnd == foreground,
            )
        )
    return windows


def panel_material(
    hwnd: int,
    dark: bool,
    text: Rgb,
    subtext: Rgb,
    backdrop: MeasuredBackdrop | None = None,
    load: Callable[[], Settings | None] = load_settings,
    lister: Callable[..., list[WindowInfo]] = list_windows,
    monitor_of: Callable[[int], int] = monitor_of_window,
) -> Material | None:
    """Material do painel no estado atual da tela; None sem TranslucentTB (fundo de hoje).

    `backdrop` é o fundo real medido atrás do painel (None: o pior fundo previsto).
    """
    try:
        settings = load()
        if settings is None:
            return None
        windows = lister(_uses_process_names(settings), _uses_titles(settings))
        _state, appearance = screen_appearance(settings, windows, monitor_of(hwnd))
        return material_for(appearance, dark, text, subtext, backdrop)
    except (OSError, ValueError):
        return None
