"""Avisos e consultas do Windows: atalhos globais, energia, bloqueio, inatividade e roda do mouse.

Nada aqui muda o brilho; quem decide é o `automation`.
"""

from __future__ import annotations

import ctypes as ct
import time
import uuid
from collections.abc import Callable, Iterable
from ctypes import wintypes as wt

from PySide6.QtCore import QKeyCombination, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QKeySequence
from PySide6.QtWidgets import QWidget

from desk_ctrl.wheel import WheelSteps

WM_DISPLAYCHANGE, WM_POWERBROADCAST, WM_HOTKEY = 0x007E, 0x0218, 0x0312
WM_WTSSESSION_CHANGE, WTS_LOCK, WTS_UNLOCK = 0x02B1, 7, 8
PBT_RESUME = (7, 18)  # RESUMESUSPEND, RESUMEAUTOMATIC
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN = 1, 2, 4, 8
ES_DISPLAY_REQUIRED = 2
GWL_STYLE, WS_THICKFRAME = -16, 0x00040000
SILENCE_S = 10  # pausa entre falas ou músicas ainda conta como tocando
WH_MOUSE_LL, WM_MOUSEWHEEL = 14, 0x020A

_K = Qt.Key
_VK = {
    _K.Key_Up: 0x26, _K.Key_Down: 0x28, _K.Key_Left: 0x25, _K.Key_Right: 0x27,
    _K.Key_PageUp: 0x21, _K.Key_PageDown: 0x22, _K.Key_End: 0x23, _K.Key_Home: 0x24,
    _K.Key_Insert: 0x2D, _K.Key_Delete: 0x2E, _K.Key_Space: 0x20, _K.Key_Tab: 0x09,
    _K.Key_Return: 0x0D, _K.Key_Enter: 0x0D, _K.Key_Escape: 0x1B, _K.Key_Backspace: 0x08,
    _K.Key_Pause: 0x13, _K.Key_Print: 0x2C, _K.Key_VolumeMute: 0xAD, _K.Key_VolumeDown: 0xAE,
    _K.Key_VolumeUp: 0xAF, _K.Key_MediaNext: 0xB0, _K.Key_MediaPrevious: 0xB1,
    _K.Key_MediaPlay: 0xB3, _K.Key_MediaTogglePlayPause: 0xB3,
}  # fmt: skip


def parse_keys(text: str) -> tuple[int, int] | None:
    """`Ctrl+Alt+Up` -> (modificadores, código virtual da tecla); None se não dá para usar."""
    sequence = QKeySequence.fromString(text, QKeySequence.SequenceFormat.PortableText)
    if sequence.count() != 1:
        return None
    combination: QKeyCombination = sequence[0]
    key, modifiers = combination.key(), combination.keyboardModifiers()
    mods = 0
    for flag, value in (
        (Qt.KeyboardModifier.AltModifier, MOD_ALT),
        (Qt.KeyboardModifier.ControlModifier, MOD_CONTROL),
        (Qt.KeyboardModifier.ShiftModifier, MOD_SHIFT),
        (Qt.KeyboardModifier.MetaModifier, MOD_WIN),
    ):
        if modifiers & flag:
            mods |= value
    code = int(key)
    if key in _VK:
        vk = _VK[key]
    elif int(_K.Key_F1) <= code <= int(_K.Key_F24):
        vk = 0x70 + code - int(_K.Key_F1)
    elif 0x21 <= code <= 0xFF:
        scan = ct.WinDLL("user32", winmode=0x800).VkKeyScanW
        scan.argtypes, scan.restype = [wt.WCHAR], ct.c_short
        found = scan(chr(code).lower())
        if found == -1:
            return None
        vk = found & 0xFF
    else:
        return None
    # Letra ou símbolo sem modificador roubaria a tecla de todos os programas.
    if not mods and 0x20 <= code <= 0xFF:
        return None
    return mods, vk


def keys_text(mods: int, vk: int) -> str | None:
    """O contrário de `parse_keys`: o texto da combinação; None se não há como escrevê-la."""
    names = [k for k, code in _VK.items() if code == vk]
    if names:
        key = int(names[0])
    elif 0x70 <= vk <= 0x87:
        key = int(_K.Key_F1) + vk - 0x70
    else:
        to_char = ct.WinDLL("user32", winmode=0x800).MapVirtualKeyW
        to_char.argtypes, to_char.restype = [wt.UINT, wt.UINT], wt.UINT
        key = ord(chr(to_char(vk, 2) & 0x7FFF).upper()[0])  # 2 = MAPVK_VK_TO_CHAR
        if not 0x21 <= key <= 0xFF:
            return None
    flags = Qt.KeyboardModifier.NoModifier
    for flag, value in (
        (Qt.KeyboardModifier.AltModifier, MOD_ALT),
        (Qt.KeyboardModifier.ControlModifier, MOD_CONTROL),
        (Qt.KeyboardModifier.ShiftModifier, MOD_SHIFT),
        (Qt.KeyboardModifier.MetaModifier, MOD_WIN),
    ):
        if mods & value:
            flags |= flag
    sequence = QKeySequence(QKeyCombination(flags, Qt.Key(key)))
    text = sequence.toString(QKeySequence.SequenceFormat.PortableText)
    return text if parse_keys(text) == (mods, vk) else None


class SystemWindow(QWidget):
    """Janela nunca mostrada que recebe os avisos do Windows."""

    hotkey = Signal(int)
    resumed = Signal()
    displays_changed = Signal()
    lock_changed = Signal(bool)

    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.Tool)
        self._user32 = ct.WinDLL("user32", use_last_error=True, winmode=0x800)
        self._user32.RegisterHotKey.argtypes = [wt.HWND, ct.c_int, wt.UINT, wt.UINT]
        self._user32.UnregisterHotKey.argtypes = [wt.HWND, ct.c_int]
        self._registered: list[int] = []
        self._session = False

    def start(self) -> None:
        wts = ct.WinDLL("wtsapi32", winmode=0x800)
        wts.WTSRegisterSessionNotification.argtypes = [wt.HWND, wt.DWORD]
        self._session = bool(wts.WTSRegisterSessionNotification(int(self.winId()), 0))

    def stop(self) -> None:
        self.set_hotkeys(())
        if self._session:
            wts = ct.WinDLL("wtsapi32", winmode=0x800)
            wts.WTSUnRegisterSessionNotification.argtypes = [wt.HWND]
            wts.WTSUnRegisterSessionNotification(int(self.winId()))
            self._session = False

    def set_hotkeys(self, keys: Iterable[str]) -> list[str]:
        """Registra os atalhos (o id é a posição). Devolve os que o Windows recusou."""
        hwnd = int(self.winId())
        for number in self._registered:
            self._user32.UnregisterHotKey(hwnd, number)
        self._registered = []
        refused = []
        for number, text in enumerate(keys):
            parsed = parse_keys(text)
            if parsed and self._user32.RegisterHotKey(hwnd, number, *parsed):
                self._registered.append(number)
            else:
                refused.append(text)
        return refused

    def nativeEvent(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            msg = wt.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY:
                self.hotkey.emit(int(msg.wParam))
            elif msg.message == WM_DISPLAYCHANGE:
                self.displays_changed.emit()
            elif msg.message == WM_POWERBROADCAST and msg.wParam in PBT_RESUME:
                self.resumed.emit()
            elif msg.message == WM_WTSSESSION_CHANGE and msg.wParam in (WTS_LOCK, WTS_UNLOCK):
                self.lock_changed.emit(msg.wParam == WTS_LOCK)
        return super().nativeEvent(event_type, message)


class _LastInput(ct.Structure):
    _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]


class _MonitorInfo(ct.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("monitor", wt.RECT), ("work", wt.RECT), ("flags", wt.DWORD)]


def _guid(text: str) -> ct.Array:
    return ct.create_string_buffer(uuid.UUID(text).bytes_le, 16)


class SoundMeter:
    """Volume que está saindo agora na saída de som padrão (API de áudio do Windows)."""

    def __init__(self) -> None:
        self._ole = ct.OleDLL("ole32", winmode=0x800)

    @staticmethod
    def _call(pointer, index: int, *args) -> None:
        """Chama o método `index` da interface COM; os tipos vêm dos próprios argumentos."""
        table = ct.cast(pointer, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
        prototype = ct.WINFUNCTYPE(ct.HRESULT, ct.c_void_p, *(type(a) for a in args))
        prototype(table[index])(pointer, *args)

    @staticmethod
    def _release(pointer) -> None:
        if pointer:
            table = ct.cast(pointer, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
            ct.WINFUNCTYPE(wt.ULONG, ct.c_void_p)(table[2])(pointer)

    def playing(self) -> bool:
        devices, output, meter = ct.c_void_p(), ct.c_void_p(), ct.c_void_p()
        peak = ct.c_float()
        try:
            self._ole.CoCreateInstance(
                _guid("BCDE0395-E52F-467C-8E3D-C4579291692E"), None, 1,
                _guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), ct.byref(devices),
            )  # fmt: skip
            self._call(devices, 4, ct.c_int(0), ct.c_int(1), ct.pointer(output))
            iid = ct.cast(_guid("C02216F6-8C67-4B5B-9D00-D008E73E0064"), ct.c_void_p)
            self._call(output, 3, iid, wt.DWORD(1), ct.c_void_p(), ct.pointer(meter))
            self._call(meter, 3, ct.pointer(peak))
        except OSError:  # sem saída de som
            return False
        finally:
            for pointer in (meter, output, devices):
                self._release(pointer)
        return peak.value > 0.0001


class SystemQueries:
    """Perguntas rápidas ao Windows (sem tocar nos monitores)."""

    def __init__(self) -> None:
        self._user32 = u = ct.WinDLL("user32", winmode=0x800)
        self._sound = SoundMeter()
        self._asked = self._silent_since = float("-inf")
        self._kernel32 = k = ct.WinDLL("kernel32", winmode=0x800)
        self._power = ct.WinDLL("powrprof", winmode=0x800)
        k.GetTickCount.restype = wt.DWORD
        k.OpenProcess.argtypes, k.OpenProcess.restype = [wt.DWORD, wt.BOOL, wt.DWORD], wt.HANDLE
        k.CloseHandle.argtypes = [wt.HANDLE]
        k.QueryFullProcessImageNameW.argtypes = [
            wt.HANDLE, wt.DWORD, wt.LPWSTR, ct.POINTER(wt.DWORD),
        ]  # fmt: skip
        u.GetForegroundWindow.restype = wt.HWND
        u.GetWindowThreadProcessId.argtypes = [wt.HWND, ct.POINTER(wt.DWORD)]
        u.IsZoomed.argtypes = [wt.HWND]
        u.GetWindowLongW.argtypes = [wt.HWND, ct.c_int]
        u.GetWindowRect.argtypes = [wt.HWND, ct.POINTER(wt.RECT)]
        u.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ct.c_int]
        u.MonitorFromWindow.argtypes, u.MonitorFromWindow.restype = [wt.HWND, wt.DWORD], wt.HANDLE
        u.GetMonitorInfoW.argtypes = [wt.HANDLE, ct.POINTER(_MonitorInfo)]

    def idle_seconds(self) -> float:
        info = _LastInput(ct.sizeof(_LastInput))
        if not self._user32.GetLastInputInfo(ct.byref(info)):
            return 0.0
        return ((self._kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000

    def media_playing(self) -> bool:
        """Vídeo (pede ao Windows para não apagar a tela) ou som saindo, com tolerância a pausas."""
        now = time.monotonic()
        if now - self._asked > 5:  # primeira pergunta depois de um tempo: começa a ouvir agora
            self._silent_since = now
        self._asked = now
        if self._keeps_screen_on() or self._sound.playing():
            self._silent_since = now
        return now - self._silent_since < SILENCE_S

    def _keeps_screen_on(self) -> bool:
        state = wt.ULONG()
        if self._power.CallNtPowerInformation(16, None, 0, ct.byref(state), ct.sizeof(state)):
            return False
        return bool(state.value & ES_DISPLAY_REQUIRED)

    def fullscreen(self) -> bool:
        hwnd = self._user32.GetForegroundWindow()
        if not hwnd:
            return False
        name = ct.create_unicode_buffer(64)
        self._user32.GetClassNameW(hwnd, name, 64)
        maximized = self._user32.IsZoomed(hwnd)
        if maximized and self._user32.GetWindowLongW(hwnd, GWL_STYLE) & WS_THICKFRAME:
            return False  # com a barra oculta, a janela maximizada também cobre a tela toda
        if name.value in ("Progman", "WorkerW"):  # a área de trabalho
            return False
        rect, info = wt.RECT(), _MonitorInfo(cbSize=ct.sizeof(_MonitorInfo))
        monitor = self._user32.MonitorFromWindow(hwnd, 2)
        if not self._user32.GetWindowRect(hwnd, ct.byref(rect)) or not self._user32.GetMonitorInfoW(
            monitor, ct.byref(info)
        ):
            return False
        m = info.monitor
        return (rect.left <= m.left and rect.top <= m.top
                and rect.right >= m.right and rect.bottom >= m.bottom)  # fmt: skip


class _MouseData(ct.Structure):
    _fields_ = [("pt", wt.POINT), ("mouseData", wt.DWORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("extra", ct.c_size_t)]  # fmt: skip


class TrayWheel(QObject):
    """Roda do mouse sobre os ícones da bandeja, que não recebem essa mensagem do Windows.

    O gancho do mouse só existe enquanto o cursor está em cima de um ícone; fora dali, há apenas
    uma olhada na posição do cursor, quatro vezes por segundo.
    """

    scrolled = Signal(int)  # dentes da roda: positivo para cima

    def __init__(self, hover: Callable[[], bool]) -> None:
        super().__init__()
        self._hover = hover
        self._steps = WheelSteps()
        self._hook = None
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.check)
        self._user32 = u = ct.WinDLL("user32", use_last_error=True, winmode=0x800)
        result = ct.c_ssize_t
        self._proc_type = ct.WINFUNCTYPE(result, ct.c_int, wt.WPARAM, wt.LPARAM)
        u.SetWindowsHookExW.argtypes = [ct.c_int, self._proc_type, wt.HINSTANCE, wt.DWORD]
        u.SetWindowsHookExW.restype = wt.HANDLE
        u.UnhookWindowsHookEx.argtypes = [wt.HANDLE]
        u.CallNextHookEx.argtypes = [wt.HANDLE, ct.c_int, wt.WPARAM, wt.LPARAM]
        u.CallNextHookEx.restype = result
        self._proc = self._proc_type(self._on_mouse)

    def set_enabled(self, enabled: bool) -> None:
        if enabled:
            self._timer.start()
        else:
            self._timer.stop()
            self._unhook()

    def check(self) -> None:
        if not self._hover():
            self._unhook()
        elif self._hook is None:
            module = ct.WinDLL("kernel32", winmode=0x800).GetModuleHandleW
            module.restype, module.argtypes = wt.HMODULE, [wt.LPCWSTR]
            self._hook = self._user32.SetWindowsHookExW(WH_MOUSE_LL, self._proc, module(None), 0)

    def _unhook(self) -> None:
        if self._hook is not None:
            self._user32.UnhookWindowsHookEx(self._hook)
            self._hook = None

    def _on_mouse(self, code: int, kind: int, data: int) -> int:
        if code == 0 and kind == WM_MOUSEWHEEL and self._hover():
            delta = ct.c_short(_MouseData.from_address(data).mouseData >> 16).value
            if steps := self._steps.add(delta):
                self.scrolled.emit(steps)
        return self._user32.CallNextHookEx(None, code, kind, data)


def cursor_over(rects: Iterable) -> bool:
    position = QCursor.pos()
    return any(rect.contains(position) for rect in rects)
