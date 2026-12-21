"""Barra em auto-ocultar levantada com o painel aberto, e o fechamento do painel sem ativação.

O Explorer mantém a barra em auto-ocultar à vista enquanto ela é a janela em primeiro plano.
O painel abre sem ativar (não rouba o primeiro plano) e, com auto-ocultar, a barra passa a ser
o primeiro plano. Como o painel não é ativo, o Qt não o fecha sozinho: um gancho de troca de
primeiro plano (`SetWinEventHook`) e uma consulta do teclado e do mouse a cada 40 ms
(`GetAsyncKeyState`) fazem isso. Nada de ganchos de baixo nível nem de mudar a configuração do
Windows. Fora do Windows (ou na tela dos testes) tudo vira nada (`NullFocus`).
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import inspect
import logging
import sys
import weakref
from collections.abc import Callable

from PySide6.QtGui import QCursor, QGuiApplication

from desk_ctrl.taskbar import TASKBAR_CLASS, Rect

log = logging.getLogger(__name__)

POLL_MS = 40
SECONDARY_TASKBAR_CLASS = "Shell_SecondaryTrayWnd"
TASKBAR_CLASSES = (TASKBAR_CLASS, SECONDARY_TASKBAR_CLASS)

VK_LBUTTON = 0x01
VK_RBUTTON = 0x02
VK_MBUTTON = 0x04
VK_ESCAPE = 0x1B
MOUSE_KEYS = (VK_LBUTTON, VK_RBUTTON, VK_MBUTTON)
WATCHED_KEYS = (VK_ESCAPE, *MOUSE_KEYS)

ABM_GETSTATE = 0x00000004
ABS_AUTOHIDE = 0x0000001
HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
EVENT_SYSTEM_FOREGROUND = 0x0003
WINEVENT_OUTOFCONTEXT = 0x0000

# Por que o painel fechou (só Esc e o toggle devolvem o primeiro plano anterior).
CLOSE_ESC = "esc"
CLOSE_CLICK = "click"
CLOSE_FOREGROUND = "foreground"
CLOSE_TOGGLE = "toggle"
RESTORING_REASONS = (CLOSE_ESC, CLOSE_TOGGLE)


class NullFocus:
    """Sem Windows: ninguém em primeiro plano, nenhuma tecla, nenhum gancho."""

    def foreground(self) -> int:
        return 0

    def set_foreground(self, hwnd: int) -> bool:
        return False

    def restore_foreground(self, hwnd: int) -> bool:
        """Devolve o primeiro plano sem ter recebido a última entrada (o Esc foi para a barra)."""
        return self.set_foreground(hwnd)

    def is_window(self, hwnd: int) -> bool:
        return False

    def is_visible(self, hwnd: int) -> bool:
        return False

    def is_iconic(self, hwnd: int) -> bool:
        return False

    def class_name(self, hwnd: int) -> str:
        return ""

    def taskbar_hwnd(self) -> int:
        return 0

    def autohide(self) -> bool:
        return False

    def make_topmost(self, hwnd: int) -> bool:
        return False

    def key_state(self, vk: int) -> tuple[bool, bool]:
        """(apertada agora, apertada desde a consulta anterior); uma consulta só lê os dois."""
        return False, False

    def cursor_pos(self) -> tuple[int, int] | None:
        return None

    def hook_foreground(self, callback: Callable[[int], None]) -> object | None:
        return None

    def unhook(self, handle: object) -> None:
        return None


class _AppBarData(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("hWnd", wt.HWND),
        ("uCallbackMessage", wt.UINT),
        ("uEdge", wt.UINT),
        ("rc", wt.RECT),
        ("lParam", wt.LPARAM),
    ]


_WINEVENTPROC = (
    ctypes.WINFUNCTYPE(None, wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG, wt.LONG, wt.DWORD, wt.DWORD)
    if sys.platform == "win32"
    else None
)


class Win32Focus(NullFocus):
    """As chamadas de verdade (ctypes). Qualquer erro devolve o valor neutro, em silêncio."""

    def __init__(self) -> None:
        u = ctypes.WinDLL("user32", use_last_error=True, winmode=0x800)
        u.GetForegroundWindow.restype = wt.HWND
        u.SetForegroundWindow.argtypes = [wt.HWND]
        u.SetForegroundWindow.restype = wt.BOOL
        for name in ("IsWindow", "IsWindowVisible", "IsIconic"):
            getattr(u, name).argtypes = [wt.HWND]
            getattr(u, name).restype = wt.BOOL
        u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
        u.GetWindowThreadProcessId.restype = wt.DWORD
        u.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
        u.AttachThreadInput.restype = wt.BOOL
        u.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        u.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
        u.FindWindowW.restype = wt.HWND
        u.SetWindowPos.argtypes = [
            wt.HWND,
            wt.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wt.UINT,
        ]
        u.SetWindowPos.restype = wt.BOOL
        u.GetAsyncKeyState.argtypes = [ctypes.c_int]
        u.GetAsyncKeyState.restype = ctypes.c_short
        u.SetWinEventHook.argtypes = [
            wt.DWORD,
            wt.DWORD,
            wt.HMODULE,
            ctypes.c_void_p,
            wt.DWORD,
            wt.DWORD,
            wt.DWORD,
        ]
        u.SetWinEventHook.restype = wt.HANDLE
        u.UnhookWinEvent.argtypes = [wt.HANDLE]
        u.UnhookWinEvent.restype = wt.BOOL
        shell = ctypes.WinDLL("shell32", winmode=0x800)
        shell.SHAppBarMessage.argtypes = [wt.DWORD, ctypes.POINTER(_AppBarData)]
        shell.SHAppBarMessage.restype = ctypes.c_size_t
        kernel = ctypes.WinDLL("kernel32", winmode=0x800)
        kernel.GetCurrentThreadId.argtypes = []
        kernel.GetCurrentThreadId.restype = wt.DWORD
        self._user32, self._shell32, self._kernel32 = u, shell, kernel
        self._target: Callable[[int], None] | None = None
        # Um só thunk, vivo enquanto este objeto viver: soltá-lo dentro do próprio callback
        # (o painel fecha e desliga o gancho ali) derrubaria o processo.
        self._thunk = _WINEVENTPROC(self._dispatch)

    def foreground(self) -> int:
        try:
            return int(self._user32.GetForegroundWindow() or 0)
        except (OSError, AttributeError):
            return 0

    def set_foreground(self, hwnd: int) -> bool:
        try:
            return bool(self._user32.SetForegroundWindow(hwnd))
        except (OSError, AttributeError):
            return False

    def restore_foreground(self, hwnd: int) -> bool:
        """Com a fila de entrada ligada à de quem está em primeiro plano durante a troca.

        Com auto-ocultar, a barra (Explorer) é o primeiro plano e recebe o Esc; sem ter a última
        entrada, o `SetForegroundWindow` deste processo seria negado e o Windows só piscaria o
        botão da janela. Ligado à fila do primeiro plano, ele é aceito.
        """
        u = self._user32
        try:
            current = int(self._kernel32.GetCurrentThreadId())
            owner = int(u.GetWindowThreadProcessId(u.GetForegroundWindow(), None) or 0)
            attached = bool(
                owner and owner != current and u.AttachThreadInput(current, owner, True)
            )
            try:
                return bool(u.SetForegroundWindow(hwnd))
            finally:
                if attached:
                    u.AttachThreadInput(current, owner, False)
        except (OSError, AttributeError, ctypes.ArgumentError):
            return False

    def is_window(self, hwnd: int) -> bool:
        try:
            return bool(hwnd) and bool(self._user32.IsWindow(hwnd))
        except (OSError, AttributeError):
            return False

    def is_visible(self, hwnd: int) -> bool:
        try:
            return bool(hwnd) and bool(self._user32.IsWindowVisible(hwnd))
        except (OSError, AttributeError):
            return False

    def is_iconic(self, hwnd: int) -> bool:
        try:
            return bool(hwnd) and bool(self._user32.IsIconic(hwnd))
        except (OSError, AttributeError):
            return False

    def class_name(self, hwnd: int) -> str:
        try:
            buf = ctypes.create_unicode_buffer(256)
            self._user32.GetClassNameW(hwnd, buf, len(buf))
            return buf.value
        except (OSError, AttributeError):
            return ""

    def taskbar_hwnd(self) -> int:
        try:
            return int(self._user32.FindWindowW(TASKBAR_CLASS, None) or 0)
        except (OSError, AttributeError):
            return 0

    def autohide(self) -> bool:
        try:
            data = _AppBarData()
            data.cbSize = ctypes.sizeof(_AppBarData)
            return bool(
                self._shell32.SHAppBarMessage(ABM_GETSTATE, ctypes.byref(data)) & ABS_AUTOHIDE
            )
        except (OSError, AttributeError):
            return False

    def make_topmost(self, hwnd: int) -> bool:
        try:
            flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
            return bool(self._user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, flags))
        except (OSError, AttributeError):
            return False

    def key_state(self, vk: int) -> tuple[bool, bool]:
        # 0x8000: apertada agora; 0x0001: apertada desde a última consulta (pega o toque do
        # touchpad, que aperta e solta entre duas consultas). O bit baixo é melhor esforço: outro
        # programa que consulte a mesma tecla pode consumi-lo.
        try:
            state = int(self._user32.GetAsyncKeyState(vk))
            return bool(state & 0x8000), bool(state & 0x0001)
        except (OSError, AttributeError):
            return False, False

    def cursor_pos(self) -> tuple[int, int] | None:
        pos = QCursor.pos()  # em pixels lógicos, como a geometria do painel e do widget
        return pos.x(), pos.y()

    def hook_foreground(self, callback: Callable[[int], None]) -> object | None:
        try:
            self._target = callback
            handle = self._user32.SetWinEventHook(
                EVENT_SYSTEM_FOREGROUND,
                EVENT_SYSTEM_FOREGROUND,
                None,
                ctypes.cast(self._thunk, ctypes.c_void_p),
                0,
                0,
                WINEVENT_OUTOFCONTEXT,
            )
            return int(handle) if handle else None
        except (OSError, AttributeError):
            return None

    def unhook(self, handle: object) -> None:
        self._target = None
        try:
            self._user32.UnhookWinEvent(handle)
        except (OSError, AttributeError, ctypes.ArgumentError):
            pass

    def _dispatch(self, _hook, _event, hwnd, _obj, _child, _thread, _time) -> None:
        target = self._target
        if target is None:
            return
        try:
            target(int(hwnd or 0))
        except Exception:  # nada pode escapar de um callback do Windows
            log.warning("Aviso de foco do Windows falhou", exc_info=True)


def default_focus() -> NullFocus:
    """O de verdade só na tela do Windows (os testes rodam fora da tela e nunca mexem nela)."""
    if sys.platform != "win32" or QGuiApplication.platformName() != "windows":
        return NullFocus()
    try:
        return Win32Focus()
    except (OSError, AttributeError):
        return NullFocus()


def _inside(rect: Rect | None, x: int, y: int) -> bool:
    return rect is not None and rect.left <= x < rect.right and rect.top <= y < rect.bottom


class BarKeeper:
    """Mantém a barra levantada enquanto o painel está aberto e decide quando ele fecha.

    `close(motivo)` é quem esconde o painel. Tudo ligado em `opened` e desligado em `closed`.
    Um método ligado é guardado como referência fraca: o painel guarda esta vigia, e o ciclo
    painel -> vigia -> painel só se desfaria no coletor (nada o solta sozinho).
    """

    def __init__(self, api: NullFocus, close: Callable[[str], None]) -> None:
        self._api = api
        self._close_ref: Callable[[], Callable[[str], None] | None] = (
            weakref.WeakMethod(close) if inspect.ismethod(close) else (lambda: close)
        )
        self._previous = 0  # primeiro plano antes de abrir
        self._taskbar = 0
        self._panel = 0
        self._forced = False  # nós pusemos a barra em primeiro plano
        self._hook: object | None = None
        self._was_down: dict[int, bool] = {}
        self._open = False

    def _close(self, reason: str) -> None:
        close = self._close_ref()
        if close is not None:
            close(reason)

    @property
    def forced(self) -> bool:
        return self._forced

    def remember_foreground(self) -> None:
        """Antes do `show()`: quem estava em primeiro plano."""
        self._previous = self._api.foreground()

    def opened(self, panel_hwnd: int) -> None:
        """Depois do `show()`: painel no topo, barra levantada (com auto-ocultar) e vigia ligada."""
        api = self._api
        self._panel = panel_hwnd
        self._open = True
        self._forced = False
        api.make_topmost(panel_hwnd)
        self._taskbar = api.taskbar_hwnd()  # de novo a cada abertura: o Explorer pode reiniciar
        if self._taskbar and api.autohide() and self._previous != self._taskbar:
            self._forced = api.set_foreground(self._taskbar)
        self._hook = api.hook_foreground(self.on_foreground)
        # Tecla ou botão que já estava apertado na abertura não conta como novo aperto; esta
        # leitura também consome o "apertado desde a última consulta" do clique que abriu o painel.
        self._was_down = {vk: api.key_state(vk)[0] for vk in WATCHED_KEYS}

    def _is_taskbar(self, hwnd: int) -> bool:
        if hwnd and hwnd == self._taskbar:
            return True
        return self._api.class_name(hwnd) in TASKBAR_CLASSES

    def on_foreground(self, hwnd: int) -> None:
        """Outra janela veio para o primeiro plano: fecha, salvo se for a barra ou o painel."""
        if not self._open or not hwnd or hwnd == self._panel or self._is_taskbar(hwnd):
            return
        self._close(CLOSE_FOREGROUND)

    def poll(self, panel: Rect, anchor: Rect | None) -> None:
        """Esc (novo aperto) fecha; clique fora do painel e do widget da barra fecha."""
        if not self._open:
            return
        pressed: list[int] = []
        for vk in WATCHED_KEYS:
            down, since_last = self._api.key_state(vk)
            # Borda solto -> apertado, ou um aperto inteiro (apertou e soltou) entre duas consultas.
            if (down or since_last) and not self._was_down.get(vk, False):
                pressed.append(vk)
            self._was_down[vk] = down
        if VK_ESCAPE in pressed:
            self._close(CLOSE_ESC)
            return
        if not any(vk in MOUSE_KEYS for vk in pressed):
            return
        pos = self._api.cursor_pos()
        if pos is None:
            return
        x, y = pos
        # No widget, o clique segue para o `toggle` (que fecha e devolve o primeiro plano).
        if not _inside(panel, x, y) and not _inside(anchor, x, y):
            self._close(CLOSE_CLICK)

    def closed(self, reason: str | None) -> None:
        """No `hideEvent`: desliga a vigia e, por Esc ou toggle, devolve o primeiro plano.

        Só a uma janela que ainda existe, está visível e não está minimizada.
        """
        api = self._api
        was_open, self._open = self._open, False
        if self._hook is not None:
            api.unhook(self._hook)
            self._hook = None
        previous = self._previous
        if (
            was_open
            and reason in RESTORING_REASONS
            and self._forced
            and previous
            and previous != self._taskbar
            and api.is_window(previous)
            and api.is_visible(previous)  # ex.: o menu de ícones ocultos, que já se fechou
            and not api.is_iconic(previous)
            and not self._is_taskbar(previous)
        ):
            api.restore_foreground(previous)  # a barra volta a se esconder como sempre
        self._forced = False
        self._previous = 0
