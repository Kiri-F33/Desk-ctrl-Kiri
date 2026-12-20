"""Gera o programa em dist/Desk-ctrl/ e o instalador dist/Desk-ctrl-Setup-<versão>.exe.

Rodar com a .venv do projeto: `.venv/Scripts/python tools/build_exe.py`
O instalador precisa do Inno Setup 6 (gratuito); sem ele, só o programa é gerado.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from desk_ctrl.altsnap import ZIP_NAME as ALTSNAP_ZIP  # noqa: E402
from desk_ctrl.identity import APP_NAME, APP_VERSION  # noqa: E402

ICON = ROOT / "assets" / "desk-ctrl.ico"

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


# O PyInstaller traz junto com os plugins do Qt; o app desenha tudo sem eles.
LEFTOVERS = (
    "opengl32sw.dll",
    "Qt6OpenGL.dll",
    "Qt6Pdf.dll",
    "Qt6Qml*.dll",
    "Qt6Quick*.dll",
    "Qt6VirtualKeyboard*.dll",
    "plugins/imageformats/qpdf.dll",
    "plugins/platforminputcontexts/*",
    "plugins/platforms/qdirect2d.dll",
    "plugins/platforms/qminimal.dll",
    "translations/*",
)
KEPT_TRANSLATION = "qtbase_pt_BR.qm"


def trim(qt: Path) -> int:
    """Tira as sobras da pasta gerada; devolve quantos bytes saíram."""
    saved = 0
    for pattern in LEFTOVERS:
        for file in qt.glob(pattern):
            if file.name != KEPT_TRANSLATION:
                saved += file.stat().st_size
                file.unlink()
    return saved


def version_file(path: Path) -> Path:
    """O que o Windows mostra em Propriedades e no Gerenciador de Tarefas."""
    numbers = tuple(int(n) for n in APP_VERSION.split(".")) + (0,)
    strings = {
        "FileDescription": APP_NAME,
        "ProductName": APP_NAME,
        "FileVersion": APP_VERSION,
        "ProductVersion": APP_VERSION,
        "OriginalFilename": f"{APP_NAME}.exe",
        "LegalCopyright": "MIT License",
    }
    table = ", ".join(f"StringStruct({k!r}, {v!r})" for k, v in strings.items())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"VSVersionInfo(ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}), kids=["
        f"StringFileInfo([StringTable('041604B0', [{table}])]), "
        "VarFileInfo([VarStruct('Translation', [0x416, 1200])])])",
        encoding="utf-8",
    )
    return path


def pyinstaller_args(root: Path, icon: Path, version: Path) -> list[str]:
    build = root / "build"
    args = [
        str(root / "Desk-ctrl.pyw"),
        "--name",
        APP_NAME,
        "--windowed",  # sem janela de console
        "--noconfirm",
        "--clean",
        "--icon",
        str(icon),
        "--version-file",
        str(version),
        "--paths",
        str(root / "src"),
        "--hidden-import",  # o .pyw só importa o app depois de ajustar o caminho
        "desk_ctrl.unified",
        "--distpath",
        str(root / "dist"),
        "--workpath",
        str(build),
        "--specpath",
        str(build),
    ]
    # O pacote oficial do AltSnap vai inteiro; o app confere e descompacta ao usar.
    args += ["--add-data", f"{root / 'vendor' / ALTSNAP_ZIP}{os.pathsep}AltSnap"]
    args += [f"--exclude-module={module}" for module in EXCLUDED_MODULES]
    return args


def find_inno() -> Path | None:
    places = [shutil.which("ISCC")]
    for variable, folder in (
        ("LOCALAPPDATA", "Programs/Inno Setup 6"),
        ("ProgramFiles(x86)", "Inno Setup 6"),
        ("ProgramFiles", "Inno Setup 6"),
    ):
        if base := os.environ.get(variable):
            places.append(Path(base) / folder / "ISCC.exe")
    return next((Path(p) for p in places if p and Path(p).is_file()), None)


def main() -> int:
    import PyInstaller.__main__

    version = version_file(ROOT / "build" / "versao.txt")
    PyInstaller.__main__.run(pyinstaller_args(ROOT, ICON, version))
    saved = trim(ROOT / "dist" / APP_NAME / "_internal" / "PySide6")
    print(f"Sobras retiradas: {saved // 1_000_000} MB")
    print(f"Programa: {ROOT / 'dist' / APP_NAME / (APP_NAME + '.exe')}")
    inno = find_inno()
    if inno is None:
        print("Sem o Inno Setup 6: o instalador não foi gerado.")
        return 0
    script = ROOT / "tools" / "instalador.iss"
    subprocess.run([str(inno), "/Q", f"/DVersao={APP_VERSION}", str(script)], check=True)
    print(f"Instalador: {ROOT / 'dist' / f'{APP_NAME}-Setup-{APP_VERSION}.exe'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
