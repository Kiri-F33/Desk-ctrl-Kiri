"""Identidade própria do app: pasta, mutex, valor Run e servidor local; nada do BatteryHub."""

import ast
import os
import subprocess
import sys
import winreg
from pathlib import Path

import pytest

from desk_ctrl import autostart, config, identity, single_instance

SRC = Path(__file__).resolve().parents[1] / "src" / "desk_ctrl"
# Módulos que o app unificado carrega ou liga: nenhum pode citar o nome dos outros apps.
RUNTIME_MODULES = (
    "unified",
    "battery_unified",
    "config",
    "autostart",
    "single_instance",
    "taskbar_widget",
    "tray_hub",
    "app",
    "main",
    "hid_battery",
    "battery_bt",
    "reader_loop",
    "alerts",
)


def test_nome_numa_constante_so():
    assert identity.APP_NAME == "Desk-ctrl"
    assert identity.DATA_DIR_NAME == "Desk-ctrl"
    assert identity.MUTEX_NAME == r"Local\Desk-ctrl.Tray"
    assert identity.RUN_VALUE_NAME == "Desk-ctrl"
    assert identity.INSTANCE_SERVER_NAME == "Desk-ctrl_single_instance"


def test_pasta_de_dados_e_a_propria_e_nunca_a_do_battery_hub(tmp_path):
    base = tmp_path / "appdata"  # o conftest aponta o APPDATA para cá
    assert os.environ["APPDATA"] == str(base)
    assert config.app_dir() == base / "Desk-ctrl"
    assert config.config_path() == base / "Desk-ctrl" / "config.json"
    config.save_config(config.Config(interval_s=60))
    assert sorted(p.name for p in base.iterdir()) == ["Desk-ctrl"]  # nada de BatteryHub
    assert config.load_config().interval_s == 60


def test_migracao_do_python_da_store_olha_so_a_pasta_nova(tmp_path):
    local = tmp_path / "Local"
    package = local / "Packages" / "PythonSoftwareFoundation.Python.3.12_x"
    package = package / "LocalCache" / "Roaming"
    antigo = package / "BatteryHub"
    novo = package / "Desk-ctrl"
    antigo.mkdir(parents=True)
    novo.mkdir(parents=True)
    (antigo / "config.json").write_text("{}", encoding="utf-8")
    assert config.store_python_dirs(local) == [novo]  # a pasta do BatteryHub não é lida
    destino = tmp_path / "destino"
    assert config.migrate_store_python_data(destino, config.store_python_dirs(local)) == []
    assert not destino.exists() or not any(destino.iterdir())


def test_traz_as_configuracoes_do_nome_anterior_sem_sobrescrever(tmp_path):
    old = tmp_path / "appdata" / identity.OLD_APP_NAME
    old.mkdir(parents=True)
    for name in ("config.json", "monitores.json", "ultimo-brilho.json"):
        (old / name).write_text("{}", encoding="utf-8")
    copied = config.migrate_old_name_data()
    assert copied == ["config.json", "monitores.json", "ultimo-brilho.json"]
    config.config_path().write_text('{"interval_s": 60}', encoding="utf-8")
    assert config.migrate_old_name_data() == []
    assert config.load_config().interval_s == 60
    assert len(list(old.iterdir())) == 3  # a pasta antiga fica


@pytest.mark.parametrize("disabled", [False, True])
def test_inicio_automatico_passa_para_o_nome_novo(disabled):
    run = rf"Software\DeskCtrlTestRun-{os.getpid()}"
    approved = rf"Software\DeskCtrlTestApproved-{os.getpid()}"
    keys = {"key_path": run, "approved_key": approved}
    try:
        assert autostart.migrate_old_name(**keys) is False
        autostart.set_enabled(True, "antigo", name=identity.OLD_APP_NAME, **keys)
        if disabled:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, approved) as key:
                winreg.SetValueEx(key, identity.OLD_APP_NAME, 0, winreg.REG_BINARY, bytes([3]))
        assert autostart.migrate_old_name(**keys) is True
        assert autostart.is_enabled(run, approved_key=approved) is not disabled
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, run) as key, pytest.raises(OSError):
            winreg.QueryValueEx(key, identity.OLD_APP_NAME)
    finally:
        for path in (run, approved):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
            except FileNotFoundError:
                pass


def test_mutex_proprio():
    assert single_instance.MUTEX_NAME == identity.MUTEX_NAME
    assert "BatteryHub" not in single_instance.MUTEX_NAME
    nome = rf"Local\Desk-ctrlTeste-{os.getpid()}"
    primeira = single_instance.SingleInstance(nome)
    segunda = single_instance.SingleInstance(nome)
    assert primeira.acquired and not segunda.acquired
    primeira.release()


def test_valor_run_proprio_em_chave_temporaria():
    assert autostart.VALUE_NAME == identity.RUN_VALUE_NAME == "Desk-ctrl"
    run = rf"Software\Desk-ctrlTestRun-{os.getpid()}"
    approved = rf"Software\Desk-ctrlTestApproved-{os.getpid()}"
    try:
        autostart.set_enabled(True, "comando", key_path=run, approved_key=approved)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, run) as key:
            assert winreg.EnumValue(key, 0)[0] == "Desk-ctrl"
            with pytest.raises(OSError):
                winreg.EnumValue(key, 1)  # só um valor, e não é "BatteryHub"
        assert autostart.is_enabled(run, approved_key=approved) is True
        assert autostart.is_enabled(run, "BatteryHub", approved_key=approved) is False
    finally:
        for path in (run, approved):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
            except FileNotFoundError:
                pass


def _strings_fora_de_docstring(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                docstrings.add(id(body[0].value))
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstrings
    ]


@pytest.mark.parametrize("module", RUNTIME_MODULES)
def test_nenhum_modulo_cita_o_battery_hub_em_texto_ou_caminho(module):
    for text in _strings_fora_de_docstring(SRC / f"{module}.py"):
        assert "BatteryHub" not in text, (module, text)


def test_chave_run_e_mutex_antigos_so_aparecem_na_lista_de_proibidos():
    assert "BatteryHub" in identity.FOREIGN_APP_NAMES
    assert identity.APP_NAME not in identity.FOREIGN_APP_NAMES


def test_ponto_de_entrada_nao_oferece_mais_a_bandeja_antiga():
    code = (
        "import sys\nsys.path.insert(0, 'src')\n"
        "from desk_ctrl.app import main\n"
        "try:\n    main(['--help'])\nexcept SystemExit:\n    pass\n"
    )
    result = subprocess.run(
        [sys.executable, "-B", "-c", code],
        capture_output=True,
        text=True,
        cwd=SRC.parents[1],
        timeout=30,
    )
    assert "--legacy-tray" not in result.stdout
    for flag in ("--list-monitors", "--probe-rgb", "--probe-batteries"):
        assert flag in result.stdout
    assert "Desk-ctrl" in result.stdout
