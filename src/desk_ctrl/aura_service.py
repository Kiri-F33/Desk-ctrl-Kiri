"""O serviço de luzes da ASUS (LightingService), que reenvia as cores dele por cima das nossas.

Ler o estado não pede permissão. Pausar e devolver só acontecem num clique do usuário, e o
próprio Windows pede a confirmação de administrador.
"""

from __future__ import annotations

import ctypes as ct
import os
import time
import winreg
from contextlib import suppress
from ctypes import wintypes as w
from pathlib import Path

from desk_ctrl.identity import APP_NAME

SERVICE = "LightingService"
STOPPED = 1
PAUSE = f"Set-Service {SERVICE} -StartupType Disabled; Stop-Service {SERVICE} -Force"
GIVE_BACK = f"Set-Service {SERVICE} -StartupType Automatic; Start-Service {SERVICE}"
WAIT_S = 20.0
MARK_KEY, MARK = rf"Software\{APP_NAME}", "LuzesDaAsusPausadas"  # lida pelo desinstalador


class _Status(ct.Structure):
    _fields_ = [
        (name, w.DWORD)
        for name in ("type", "state", "accepted", "exit", "specific", "checkpoint", "hint")
    ]


def _state() -> int | None:
    """Estado do serviço, ou None se ele não existe neste PC."""
    api = ct.WinDLL("advapi32", use_last_error=True, winmode=0x800)
    api.OpenSCManagerW.restype = api.OpenServiceW.restype = w.HANDLE
    api.OpenSCManagerW.argtypes = [w.LPCWSTR, w.LPCWSTR, w.DWORD]
    api.OpenServiceW.argtypes = [w.HANDLE, w.LPCWSTR, w.DWORD]
    api.QueryServiceStatus.argtypes = [w.HANDLE, ct.POINTER(_Status)]
    api.CloseServiceHandle.argtypes = [w.HANDLE]
    manager = api.OpenSCManagerW(None, None, 0x0001)  # só conectar
    if not manager:
        return None
    try:
        service = api.OpenServiceW(manager, SERVICE, 0x0004)  # só consultar
        if not service:
            return None
        try:
            status = _Status()
            return status.state if api.QueryServiceStatus(service, ct.byref(status)) else None
        finally:
            api.CloseServiceHandle(service)
    finally:
        api.CloseServiceHandle(manager)


def is_running() -> bool:
    return _state() not in (None, STOPPED)


def is_paused() -> bool:
    return _state() == STOPPED


def _powershell() -> str:
    """O do Windows, pelo caminho inteiro: é ele que recebe a permissão de administrador."""
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    return str(Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")


def _as_admin(command: str) -> None:
    shell = ct.WinDLL("shell32", winmode=0x800)
    shell.ShellExecuteW.restype = ct.c_ssize_t
    arguments = f'-NoProfile -WindowStyle Hidden -Command "{command}"'
    if shell.ShellExecuteW(None, "runas", _powershell(), arguments, None, 0) <= 32:
        raise OSError("O Windows não recebeu a permissão para mudar o serviço da ASUS")


def pause() -> None:
    """Para o serviço e impede que ele volte sozinho. Espera até ele parar."""
    _as_admin(PAUSE)
    limit = time.monotonic() + WAIT_S
    while is_running():
        if time.monotonic() > limit:
            raise OSError("O serviço de luzes da ASUS não parou")
        time.sleep(0.25)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, MARK_KEY) as key:
        winreg.SetValueEx(key, MARK, 0, winreg.REG_DWORD, 1)


def give_back() -> None:
    _as_admin(GIVE_BACK)
    with suppress(OSError):
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, MARK_KEY)
