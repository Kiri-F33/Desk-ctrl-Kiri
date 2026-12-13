"""Iniciar com o Windows: entrada em HKCU\\...\\Run (vale só para o usuário atual).

O Gerenciador de Tarefas não apaga a entrada Run ao desabilitar um app de inicialização: ele
marca o valor em `Explorer\\StartupApproved\\Run` (primeiro byte ímpar = desabilitado). Por isso
`is_enabled` olha as duas chaves, e ligar pelo app remove essa marca.
"""

from __future__ import annotations

import sys
import winreg
from pathlib import Path

from desk_ctrl.config import PROJECT_ROOT
from desk_ctrl.identity import OLD_APP_NAME, RUN_VALUE_NAME

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
VALUE_NAME = RUN_VALUE_NAME

STARTUP_CODE = (
    "import sys; sys.path.insert(0, sys.argv[1]); from desk_ctrl.main import main; main(['--tray'])"
)


def startup_command(python: str | None = None, root: Path | None = None) -> str:
    """Comando que o Windows roda no logon: `pythonw` (sem console) abrindo a bandeja.

    A pasta do projeto vai como argumento (`sys.argv[1]`), não dentro do código: assim um
    caminho com aspas simples ou espaços não quebra o comando. O Windows não define a pasta de
    trabalho no logon, por isso ela entra no `sys.path` explicitamente.
    """
    if python is None and getattr(sys, "frozen", False):
        return f'"{sys.executable}"'  # empacotado: o próprio .exe já abre a bandeja
    exe = Path(python or sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    if pythonw.exists():
        exe = pythonw
    root = root or PROJECT_ROOT
    return f'"{exe}" -c "{STARTUP_CODE}" "{root}"'


def _approved_disabled(approved_key: str, name: str) -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, approved_key) as key:
            data = winreg.QueryValueEx(key, name)[0]
    except OSError:
        return False  # sem marca: vale a entrada Run
    return isinstance(data, bytes) and len(data) > 0 and data[0] % 2 == 1


def is_enabled(
    key_path: str | None = None, name: str = VALUE_NAME, approved_key: str | None = None
) -> bool:
    """Chaves `None` = as reais (resolvidas na hora, para os testes poderem trocá-las)."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path or RUN_KEY) as key:
            winreg.QueryValueEx(key, name)
    except OSError:
        return False
    return not _approved_disabled(approved_key or APPROVED_KEY, name)


def _delete_value(key_path: str, name: str) -> None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, name)
    except FileNotFoundError:
        pass  # já não existia


def point_to_this_app(key_path: str | None = None, approved_key: str | None = None) -> bool:
    """Com o início automático ligado para outra cópia (a do código-fonte), passa para esta."""
    key_path, command = key_path or RUN_KEY, startup_command()
    if not is_enabled(key_path, approved_key=approved_key):
        return False
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
        if winreg.QueryValueEx(key, VALUE_NAME)[0] == command:
            return False
    set_enabled(True, command, key_path, approved_key=approved_key)
    return True


def migrate_old_name(key_path: str | None = None, approved_key: str | None = None) -> bool:
    """Passa o "Iniciar com o Windows" do nome anterior para o atual; True se havia o que passar."""
    key_path = key_path or RUN_KEY
    approved_key = approved_key or APPROVED_KEY
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            winreg.QueryValueEx(key, OLD_APP_NAME)
    except OSError:
        return False
    if is_enabled(key_path, OLD_APP_NAME, approved_key):  # desabilitado continua desabilitado
        set_enabled(True, key_path=key_path, approved_key=approved_key)
    set_enabled(False, key_path=key_path, name=OLD_APP_NAME, approved_key=approved_key)
    return True


def set_enabled(
    enabled: bool,
    command: str | None = None,
    key_path: str | None = None,
    name: str = VALUE_NAME,
    approved_key: str | None = None,
) -> None:
    """Cria ou remove a entrada. Levanta OSError se o registro recusar."""
    key_path = key_path or RUN_KEY
    approved_key = approved_key or APPROVED_KEY
    if enabled:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, command or startup_command())
    else:
        _delete_value(key_path, name)
    # Ligar pelo app vence um "Desabilitado" antigo do Gerenciador de Tarefas; desligar não
    # deixa marca para trás.
    _delete_value(approved_key, name)
