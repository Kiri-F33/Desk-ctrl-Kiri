"""Gera dist/TrayHub/TrayHub.exe com o PyInstaller.

Rodar com a .venv do projeto: `.venv/Scripts/python tools/build_exe.py`
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_NAME = "TrayHub"

# Módulos Qt que o app não usa: sem eles a pasta final fica bem menor.
EXCLUDED_MODULES = (
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.Qt3DCore",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtSql",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "tkinter",
)


def pyinstaller_args(root: Path, icon: Path) -> list[str]:
    build = root / "build"
    args = [
        str(root / "TrayHub.pyw"),
        "--name",
        APP_NAME,
        "--windowed",  # sem janela de console
        "--noconfirm",
        "--clean",
        "--icon",
        str(icon),
        "--paths",
        str(root / "src"),
        "--distpath",
        str(root / "dist"),
        "--workpath",
        str(build),
        "--specpath",
        str(build),
    ]
    args += [f"--exclude-module={module}" for module in EXCLUDED_MODULES]
    return args


def build_icon(path: Path) -> None:
    """O ícone do app (desk_ctrl/app_icon.py) como .ico com vários tamanhos, um PNG por tamanho."""
    from desk_ctrl.app_icon import save_ico

    save_ico(path)


def main() -> int:
    sys.path.insert(0, str(ROOT / "src"))
    icon = ROOT / "build" / f"{APP_NAME}.ico"
    build_icon(icon)
    import PyInstaller.__main__

    PyInstaller.__main__.run(pyinstaller_args(ROOT, icon))
    print(f"Pronto: {ROOT / 'dist' / APP_NAME / (APP_NAME + '.exe')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
