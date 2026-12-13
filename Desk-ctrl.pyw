"""Ponto de entrada por clique duplo e do executável (PyInstaller): abre a bandeja."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV_PYTHONW = ROOT / ".venv" / "Scripts" / "pythonw.exe"


def open_app() -> int:
    if not getattr(sys, "frozen", False):
        # O clique duplo usa o Python do sistema, que não tem o PySide6: reabre com o da .venv.
        if VENV_PYTHONW.is_file() and Path(sys.prefix).resolve() != ROOT / ".venv":
            subprocess.Popen([str(VENV_PYTHONW), str(ROOT / "Desk-ctrl.pyw"), *sys.argv[1:]])
            return 0
        sys.path.insert(0, str(ROOT / "src"))
    from desk_ctrl.main import main

    return main(sys.argv[1:] or ["--tray"])


if __name__ == "__main__":
    sys.exit(open_app())
