"""Sonda da barra de tarefas: acha a janela BatteryHubTaskbar e mede o encaixe.

Uso: .venv/Scripts/python tools/conferir_barra.py [saida.png]
Imprime hwnds, pai e retangulos; salva o PNG do canto da barra.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

user32 = ctypes.windll.user32
user32.FindWindowW.restype = wintypes.HWND
user32.FindWindowExW.restype = wintypes.HWND
user32.GetParent.restype = wintypes.HWND
user32.GetParent.argtypes = [wintypes.HWND]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
user32.EnumChildWindows.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.LPARAM]
user32.IsWindowVisible.argtypes = [wintypes.HWND]

ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _text(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buf, 256)
    return buf.value


def _rect(hwnd: int) -> tuple[int, int, int, int]:
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def achar_por_titulo(titulo: str) -> list[int]:
    """Procura em janelas de topo e em todos os descendentes (EnumChildWindows)."""
    achados: list[int] = []

    def visita(hwnd: int, _l: int) -> bool:
        if _text(hwnd) == titulo:
            achados.append(hwnd)
        return True

    cb = ENUMPROC(visita)
    user32.EnumWindows(cb, 0)
    tray = user32.FindWindowW("Shell_TrayWnd", None)
    if tray:
        user32.EnumChildWindows(tray, cb, 0)
    return achados


def main() -> int:
    saida = sys.argv[1] if len(sys.argv) > 1 else "tools/provas/prova-barra.png"
    # Barra em auto-ocultar: encosta o cursor na borda inferior para ela aparecer.
    import time

    larg = user32.GetSystemMetrics(0)
    alt = user32.GetSystemMetrics(1)
    print(f"tela={larg}x{alt}")
    user32.SetCursorPos(larg // 2, alt - 1)
    time.sleep(1.5)
    tray = user32.FindWindowW("Shell_TrayWnd", None)
    notify = user32.FindWindowExW(tray, None, "TrayNotifyWnd", None) if tray else None
    if not tray or not notify:
        print("ERRO: Shell_TrayWnd/TrayNotifyWnd nao encontrados")
        return 2
    wins = achar_por_titulo("BatteryHubTaskbar")
    if not wins:
        print("ERRO: janela BatteryHubTaskbar nao encontrada")
        return 3
    hw = wins[0]
    pai = user32.GetParent(hw)
    rt, rn, rw = _rect(tray), _rect(notify), _rect(hw)
    print(f"BatteryHubTaskbar hwnd={hw:#x} visivel={bool(user32.IsWindowVisible(hw))}")
    print(f"GetParent={pai:#x}" if pai else "GetParent=None")
    print(f"Shell_TrayWnd hwnd={tray:#x} rect={rt}")
    print(f"TrayNotifyWnd hwnd={notify:#x} rect={rn}")
    print(f"Janela rect={rw}")
    print(f"pai_e_Shell_TrayWnd={pai == tray}")
    dentro = rw[0] >= rt[0] and rw[1] >= rt[1] and rw[2] <= rt[2] and rw[3] <= rt[3]
    print(f"dentro_da_barra={dentro}")
    print(f"borda_direita({rw[2]}) <= esquerda_bandeja({rn[0]}): {rw[2] <= rn[0]}")

    from PySide6.QtGui import QGuiApplication

    app = QGuiApplication.instance() or QGuiApplication([])
    x0 = max(rw[0] - 20, rt[0])
    x1 = rn[2]
    y0, y1 = rt[1], rt[3]
    pix = app.primaryScreen().grabWindow(0, x0, y0, x1 - x0, y1 - y0)
    ok = pix.save(saida)
    print(f"PNG={saida} salvo={ok} regiao=({x0},{y0},{x1 - x0}x{y1 - y0})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
