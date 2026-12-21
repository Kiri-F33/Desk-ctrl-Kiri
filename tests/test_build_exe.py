import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load():
    spec = importlib.util.spec_from_file_location("build_exe", ROOT / "tools" / "build_exe.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_argumentos_do_pyinstaller():
    build = _load()
    args = build.pyinstaller_args(ROOT, build.ICON, ROOT / "build" / "versao.txt")
    assert args[0].endswith("Desk-ctrl.pyw")
    assert "--windowed" in args and "--noconfirm" in args
    assert args[args.index("--name") + 1] == "Desk-ctrl"
    assert args[args.index("--paths") + 1] == str(ROOT / "src")
    assert "--exclude-module=PySide6.QtWebEngineCore" in args
    # Os módulos Qt que o app usa não podem ser excluídos.
    used = ("QtCore", "QtGui", "QtWidgets", "QtNetwork")
    assert not any(m.endswith(used) for m in build.EXCLUDED_MODULES)


def test_versao_e_a_mesma_em_todo_lugar(tmp_path):
    import tomllib

    from desk_ctrl.identity import APP_VERSION

    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["version"] == APP_VERSION
    text = _load().version_file(tmp_path / "v.txt").read_text(encoding="utf-8")
    compile(text, "v.txt", "eval")
    assert APP_VERSION in text


def test_instalador_usa_os_nomes_do_app():
    from desk_ctrl import aura_service, identity

    text = (ROOT / "tools" / "instalador.iss").read_text(encoding="utf-8")
    assert f'#define Nome "{identity.APP_NAME}"' in text
    assert identity.MUTEX_NAME == rf"Local\{identity.APP_NAME}.Tray"
    assert identity.APP_USER_MODEL_ID == f"{identity.APP_NAME}.Tray"
    assert aura_service.MARK in text
    assert _load().ICON.is_file()


def test_ponto_de_entrada_abre_a_bandeja_sem_argumentos():
    text = (ROOT / "Desk-ctrl.pyw").read_text(encoding="utf-8")
    assert 'main(sys.argv[1:] or ["--tray"])' in text



def test_o_pedido_de_administrador_usa_o_powershell_do_windows(monkeypatch):
    from desk_ctrl import aura_service

    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    caminho = Path(aura_service._powershell())
    assert caminho.is_absolute()  # um powershell.exe da pasta atual ou do PATH nunca é elevado
    assert caminho.parts[-4:] == ("System32", "WindowsPowerShell", "v1.0", "powershell.exe")


def test_os_textos_das_licencas_de_terceiros_vao_no_instalador():
    gpl = (ROOT / "licenses" / "GPL-3.0.txt").read_text(encoding="utf-8")
    lgpl = (ROOT / "licenses" / "LGPL-3.0.txt").read_text(encoding="utf-8")
    assert "GNU GENERAL PUBLIC LICENSE" in gpl[:80] and "Version 3, 29 June 2007" in gpl[:120]
    assert "GNU LESSER GENERAL PUBLIC LICENSE" in lgpl[:80] and "Version 3" in lgpl[:120]
    assert "END OF TERMS AND CONDITIONS" in gpl
    installer = (ROOT / "tools" / "instalador.iss").read_text(encoding="utf-8")
    assert r'Source: "..\licenses\*.txt"; DestDir: "{app}\licenses"' in installer
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    for trecho in ("licenses/GPL-3.0.txt", "licenses/LGPL-3.0.txt", "refs/tags/1.68.zip"):
        assert trecho in notices
