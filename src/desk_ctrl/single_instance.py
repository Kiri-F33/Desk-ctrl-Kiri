"""Uma instância só da bandeja: um mutex nomeado do Windows, válido na sessão do usuário."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt

from desk_ctrl.identity import MUTEX_NAME

ERROR_ALREADY_EXISTS = 183


def _kernel32():
    k32 = ctypes.WinDLL("kernel32", use_last_error=True, winmode=0x800)
    k32.CreateMutexW.restype = wt.HANDLE
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
    k32.CloseHandle.argtypes = [wt.HANDLE]
    return k32


class SingleInstance:
    """Segura o mutex enquanto o objeto viver. `acquired` False: já há outra bandeja aberta."""

    def __init__(self, name: str = MUTEX_NAME) -> None:
        self._k32 = _kernel32()
        self._handle = self._k32.CreateMutexW(None, False, name)
        already = ctypes.get_last_error() == ERROR_ALREADY_EXISTS
        # Sem handle (erro raro do Windows) não dá para saber: deixa abrir em vez de travar.
        self.acquired = not (self._handle and already)
        if self._handle and already:
            self.release()

    def release(self) -> None:
        if self._handle:
            self._k32.CloseHandle(self._handle)
            self._handle = None
