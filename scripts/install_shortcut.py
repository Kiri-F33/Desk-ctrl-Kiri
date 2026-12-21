"""Manage the current user's Start Menu shortcut and render its icon."""

import argparse
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from desk_ctrl.windows_integration import ICO_SIZES, encode_ico, find_icon_path, find_pythonw, project_root

_POWERSHELL_QUOTES = str.maketrans({quote: quote * 2 for quote in "'\u2018\u2019\u201a\u201b"})


def render_app_icon_ico(output_path: Path | None = None) -> Path:
    from PySide6.QtCore import QBuffer, QIODevice
    from desk_ctrl.app_icon import render_icon_image

    frames = {}
    for size in ICO_SIZES:
        image = render_icon_image(size)
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not image.save(buffer, "PNG"):
            raise OSError(f"Falha ao renderizar o ícone de {size} px")
        frames[size] = bytes(buffer.data())

    path = output_path or find_icon_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encode_ico(frames))
    return path


def start_menu_shortcut_path(appdata: Path | None = None) -> Path:
    return (appdata or Path(os.environ["APPDATA"])) / "Microsoft/Windows/Start Menu/Programs/Desk-ctrl.lnk"


def _powershell_literal(value: str | Path) -> str:
    return "'" + str(value).translate(_POWERSHELL_QUOTES) + "'"


def install_shortcut(shortcut_path=None, root=None, runner=subprocess.run) -> Path:
    path = (shortcut_path or start_menu_shortcut_path()).resolve()
    root = (root or project_root()).resolve()
    main_py = root / "src" / "desk_ctrl" / "__main__.py"
    arguments = f'"{main_py}"'
    command = "\n".join((
        "$ErrorActionPreference = 'Stop'",
        "$shell = New-Object -ComObject WScript.Shell",
        f"$shortcut = $shell.CreateShortcut({_powershell_literal(path)})",
        f"$shortcut.TargetPath = {_powershell_literal(find_pythonw(root))}",
        f"$shortcut.Arguments = {_powershell_literal(arguments)}",
        f"$shortcut.WorkingDirectory = {_powershell_literal(root)}",
        f"$shortcut.IconLocation = {_powershell_literal(f'{find_icon_path(root)},0')}",
        "$shortcut.Description = 'Desk-ctrl - Brilho, baterias e RGB'",
        "$shortcut.Save()",
    ))
    path.parent.mkdir(parents=True, exist_ok=True)
    runner(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command], check=True)
    return path


def remove_shortcut(shortcut_path=None) -> bool:
    try:
        (shortcut_path or start_menu_shortcut_path()).unlink()
    except FileNotFoundError:
        return False
    return True


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Gerenciar o atalho do Desk-ctrl no Menu Iniciar")
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--remove", action="store_true", help="remover o atalho")
    options.add_argument("--generate-icon", action="store_true", help="gerar o ícone do aplicativo")
    args = parser.parse_args(argv)
    if args.generate_icon:
        render_app_icon_ico()
    elif args.remove:
        remove_shortcut()
    else:
        install_shortcut()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
