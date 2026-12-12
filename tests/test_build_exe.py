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
    args = build.pyinstaller_args(ROOT, ROOT / "build" / "TrayHub.ico")
    assert args[0].endswith("TrayHub.pyw")
    assert "--windowed" in args and "--noconfirm" in args
    assert args[args.index("--name") + 1] == "TrayHub"
    assert args[args.index("--paths") + 1] == str(ROOT / "src")
    assert "--exclude-module=PySide6.QtWebEngineCore" in args
    # Os módulos Qt que o app usa não podem ser excluídos.
    used = ("QtCore", "QtGui", "QtWidgets", "QtNetwork")
    assert not any(m.endswith(used) for m in build.EXCLUDED_MODULES)


def test_ponto_de_entrada_abre_a_bandeja_sem_argumentos():
    text = (ROOT / "TrayHub.pyw").read_text(encoding="utf-8")
    assert 'main(sys.argv[1:] or ["--tray"])' in text
