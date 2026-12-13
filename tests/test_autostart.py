import os
import subprocess
import sys
import winreg
from pathlib import Path

import pytest

from desk_ctrl import autostart

NAME = "BatteryHubTeste"
REAL_KEYS = (autostart.RUN_KEY, autostart.APPROVED_KEY)  # lidas antes de qualquer troca


def _delete_key(path: str) -> None:
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
    except FileNotFoundError:
        pass


@pytest.fixture(autouse=True)
def isolated_registry(monkeypatch):
    """Todo teste deste arquivo usa chaves temporárias: chamada sem chave explícita (que
    cairia nas chaves reais Run e StartupApproved) vai para elas, nunca para as do usuário."""
    run = rf"Software\BatteryHubTestRunDefault-{os.getpid()}"
    approved = rf"Software\BatteryHubTestApprovedDefault-{os.getpid()}"
    monkeypatch.setattr(autostart, "RUN_KEY", run)
    monkeypatch.setattr(autostart, "APPROVED_KEY", approved)
    yield
    _delete_key(run)
    _delete_key(approved)


@pytest.fixture
def temp_key():
    """Chave própria do teste: nunca toca na entrada Run real do usuário."""
    path = rf"Software\BatteryHubTest-{os.getpid()}"
    yield path
    _delete_key(path)


def _read(path: str) -> str:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
        return winreg.QueryValueEx(key, NAME)[0]


def test_ligar_e_desligar_na_chave_temporaria(temp_key):
    assert autostart.is_enabled(temp_key, NAME) is False

    autostart.set_enabled(True, "meu comando", temp_key, NAME)
    assert autostart.is_enabled(temp_key, NAME) is True
    assert _read(temp_key) == "meu comando"

    autostart.set_enabled(False, key_path=temp_key, name=NAME)
    assert autostart.is_enabled(temp_key, NAME) is False


def test_desligar_quando_ja_estava_desligado_nao_da_erro(temp_key):
    autostart.set_enabled(False, key_path=temp_key, name=NAME)  # chave nem existe
    autostart.set_enabled(True, "x", temp_key, NAME)
    autostart.set_enabled(False, key_path=temp_key, name=NAME)
    autostart.set_enabled(False, key_path=temp_key, name=NAME)  # valor já removido


def test_ligar_de_novo_sobrescreve_o_comando(temp_key):
    autostart.set_enabled(True, "antigo", temp_key, NAME)
    autostart.set_enabled(True, "novo", temp_key, NAME)
    assert _read(temp_key) == "novo"


def test_startup_command_abre_a_bandeja_a_partir_da_pasta_do_projeto(tmp_path):
    (tmp_path / "pythonw.exe").write_bytes(b"")
    command = autostart.startup_command(str(tmp_path / "python.exe"), Path(r"C:\Meu Projeto"))
    assert command.startswith(f'"{tmp_path / "pythonw.exe"}" -c "')
    assert "sys.path.insert(0, sys.argv[1])" in command
    assert "main(['--tray'])" in command
    assert command.endswith(r'"C:\Meu Projeto"')  # a pasta vai como argumento


def test_startup_command_roda_de_verdade_com_aspas_e_espacos_no_caminho(tmp_path):
    """Executa o comando gravado (trocando pythonw por python para ver a saída)."""
    root = tmp_path / "pasta d'água com espaço"
    (root / "desk_ctrl").mkdir(parents=True)
    (root / "desk_ctrl" / "__init__.py").write_text("", encoding="utf-8")
    (root / "desk_ctrl" / "main.py").write_text(
        "def main(argv):\n    print('abriu', argv)\n", encoding="utf-8"
    )
    command = autostart.startup_command(sys.executable, root).replace("pythonw.exe", "python.exe")
    other_cwd = tmp_path / "outra"
    other_cwd.mkdir()
    result = subprocess.run(
        command, cwd=other_cwd, capture_output=True, text=True, timeout=30, check=False
    )
    assert result.returncode == 0, result.stderr
    assert "abriu ['--tray']" in result.stdout


@pytest.fixture
def temp_approved():
    path = rf"Software\BatteryHubTestApproved-{os.getpid()}"
    yield path
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
    except FileNotFoundError:
        pass


def _mark(path: str, data: bytes) -> None:
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, NAME, 0, winreg.REG_BINARY, data)


def test_desabilitado_no_gerenciador_de_tarefas_conta_como_desligado(temp_key, temp_approved):
    autostart.set_enabled(True, "cmd", temp_key, NAME, temp_approved)
    assert autostart.is_enabled(temp_key, NAME, temp_approved)
    _mark(temp_approved, bytes([3]) + bytes(11))  # o que o Gerenciador grava ao desabilitar
    assert not autostart.is_enabled(temp_key, NAME, temp_approved)
    _mark(temp_approved, bytes([2]) + bytes(11))  # habilitado de novo por lá
    assert autostart.is_enabled(temp_key, NAME, temp_approved)


def test_ligar_pelo_app_remove_o_bloqueio_do_gerenciador(temp_key, temp_approved):
    autostart.set_enabled(True, "cmd", temp_key, NAME, temp_approved)
    _mark(temp_approved, bytes([3]) + bytes(11))
    autostart.set_enabled(True, "cmd", temp_key, NAME, temp_approved)
    assert autostart.is_enabled(temp_key, NAME, temp_approved)
    autostart.set_enabled(False, key_path=temp_key, name=NAME, approved_key=temp_approved)
    assert not autostart.is_enabled(temp_key, NAME, temp_approved)


def test_startup_command_sem_pythonw_usa_o_proprio_python(tmp_path):
    command = autostart.startup_command(str(tmp_path / "python.exe"), Path("C:/p"))
    assert command.startswith(f'"{tmp_path / "python.exe"}" -c')


def test_nome_da_entrada_real_nao_e_alterado_pelos_testes():
    assert autostart.VALUE_NAME == "Desk-ctrl"
    assert REAL_KEYS[0].endswith(r"CurrentVersion\Run")
    assert REAL_KEYS[1].endswith(r"StartupApproved\Run")


def test_chamada_sem_chave_explicita_nao_toca_nas_chaves_reais():
    assert autostart.RUN_KEY not in REAL_KEYS and autostart.APPROVED_KEY not in REAL_KEYS
    autostart.set_enabled(True, "cmd", name=NAME)  # cai nas chaves padrão (trocadas)
    assert autostart.is_enabled(name=NAME)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, autostart.RUN_KEY) as key:
        assert winreg.QueryValueEx(key, NAME)[0] == "cmd"
    autostart.set_enabled(False, name=NAME)
    assert not autostart.is_enabled(name=NAME)


def test_empacotado_o_autostart_aponta_para_o_exe(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Apps\BatteryHub\BatteryHub.exe")
    assert autostart.startup_command() == r'"C:\Apps\BatteryHub\BatteryHub.exe"'


def test_app_instalado_assume_o_inicio_da_copia_antiga(temp_key, temp_approved, monkeypatch):
    monkeypatch.setattr(autostart, "startup_command", lambda: '"novo.exe"')
    assert not autostart.point_to_this_app(temp_key, temp_approved)  # desligado continua desligado
    autostart.set_enabled(True, "antigo", temp_key, approved_key=temp_approved)
    assert autostart.point_to_this_app(temp_key, temp_approved)
    with autostart.winreg.OpenKey(autostart.winreg.HKEY_CURRENT_USER, temp_key) as key:
        assert autostart.winreg.QueryValueEx(key, autostart.VALUE_NAME)[0] == '"novo.exe"'
    assert not autostart.point_to_this_app(temp_key, temp_approved)
