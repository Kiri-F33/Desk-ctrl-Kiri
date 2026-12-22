"""Exercise Windows integration without changing the user's settings."""

import os
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, Mock, patch

from PySide6.QtGui import QImage

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from desk_ctrl import windows_integration as windows
from scripts import install_shortcut
from desk_ctrl.app_icon import render_icon_image


class TestStartup(unittest.TestCase):
    def setUp(self):
        self.reg = MagicMock()
        self.key = self.reg.OpenKey.return_value.__enter__.return_value


    def test_pythonw_priority_and_quoted_launch_command(self):
        with TemporaryDirectory() as directory:
            root = Path(directory) / "desk ctrl"
            root.mkdir()
            executable = root / "python.exe"
            with patch.object(sys, "executable", str(executable)):
                self.assertEqual(windows.find_pythonw(root), executable)
                sibling = root / "pythonw.exe"
                sibling.touch()
                self.assertEqual(windows.find_pythonw(root), sibling)
                venv = root / ".venv" / "Scripts" / "pythonw.exe"
                venv.parent.mkdir(parents=True)
                venv.touch()
                main = root / "src" / "desk_ctrl" / "__main__.py"
                self.assertEqual(windows.build_launch_command(root), f'"{venv}" "{main}"')
        self.assertEqual(windows.project_root(), ROOT)


class TestIcon(unittest.TestCase):
    def test_repository_icon_and_generator_produce_decodable_frames(self):
        data = windows.find_icon_path().read_bytes()
        self.assertEqual(windows.parse_ico_sizes(data), (16, 24, 32, 48, 256))
        frames = {}
        for i, size in enumerate(windows.ICO_SIZES):
            dimension, height, colors, reserved, planes, bits, length, offset = struct.unpack_from(
                "<BBBBHHII", data, 6 + 16 * i,
            )
            self.assertEqual((dimension, height, colors, reserved, planes, bits), (size % 256,) * 2 + (0, 0, 1, 32))
            frames[size] = data[offset:offset + length]
            image = QImage.fromData(frames[size], "PNG")
            self.assertEqual((image.width(), image.height()), (size, size))
            self.assertEqual(image, render_icon_image(size))
            for x in (0, size - 1):
                for y in (0, size - 1):
                    self.assertEqual(image.pixelColor(x, y).alpha(), 0)

            self.assertTrue(image.hasAlphaChannel())

            def pixel(x, y, image=image, size=size):
                return image.pixelColor(int(x * size / 16), int(y * size / 16))

            self.assertGreater(pixel(5, 8).lightness(), 230)  # a tela
            self.assertLess(pixel(6.5, 8).lightness(), 110)  # o vão que separa a luz dela
            light = pixel(9, 8)
            self.assertTrue(130 < light.lightness() < 200, light.name())  # cinza: a luz
            self.assertLess(light.hslSaturation(), 30)
            self.assertLess(pixel(2, 8).lightness(), 90)  # o fundo
        self.assertEqual(windows.encode_ico(dict(reversed(tuple(frames.items())))), data)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "desk-ctrl.ico"
            first = install_shortcut.render_app_icon_ico(path).read_bytes()
            self.assertEqual(first, data)
            self.assertEqual(windows.parse_ico_sizes(first), windows.ICO_SIZES)
            self.assertEqual(install_shortcut.render_app_icon_ico(path).read_bytes(), first)

    def test_rejects_invalid_header_dimensions_and_payload(self):
        data = windows.find_icon_path().read_bytes()
        for damaged in (b"", b"\x01" + data[1:], data[:-1], data[:6] + b"\x11\x11" + data[8:],
                        data[:18] + bytes(4) + data[22:], data[:86] + b"\0" + data[87:]):
            with self.subTest(prefix=damaged[:8]), self.assertRaises(ValueError):
                windows.parse_ico_sizes(damaged)
        for frames in ({}, {0: b""}, {257: b""}, {16: b"invalid"}, {24: data[86:]}):
            with self.subTest(sizes=tuple(frames)), self.assertRaises(ValueError):
                windows.encode_ico(frames)


class TestShortcut(unittest.TestCase):
    def test_install_builds_powershell_command_with_escaped_paths(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve() / "User's desk\u2019s controls"
            pythonw = root / ".venv" / "Scripts" / "pythonw.exe"
            pythonw.parent.mkdir(parents=True)
            pythonw.touch()
            path = install_shortcut.start_menu_shortcut_path(root)
            self.assertEqual(path.relative_to(root).parts,
                             ("Microsoft", "Windows", "Start Menu", "Programs", "Desk-ctrl.lnk"))
            runner = Mock()
            self.assertEqual(install_shortcut.install_shortcut(path, root, runner), path)
            command, = runner.call_args.args
            self.assertEqual(command[:4], ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command"])
            self.assertEqual(runner.call_args.kwargs, {"check": True})
            base = str(root).replace("'", "''").replace("\u2019", "\u2019\u2019")
            for line in (
                "$shell = New-Object -ComObject WScript.Shell",
                f"$shortcut = $shell.CreateShortcut('{base}\\Microsoft\\Windows\\Start Menu\\Programs\\Desk-ctrl.lnk')",
                f"$shortcut.TargetPath = '{base}\\.venv\\Scripts\\pythonw.exe'",
                f"""$shortcut.Arguments = '"{base}\\src\\desk_ctrl\\__main__.py"'""",
                f"$shortcut.WorkingDirectory = '{base}'",
                f"$shortcut.IconLocation = '{base}\\assets\\desk-ctrl.ico,0'",
                "$shortcut.Description = 'Desk-ctrl - Brilho, baterias e RGB'",
                "$shortcut.Save()",
            ):
                self.assertIn(line, command[-1].splitlines())
            self.assertFalse(path.exists())

    def test_remove_cli_only_removes_temporary_shortcut(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, {"APPDATA": directory}):
            path = install_shortcut.start_menu_shortcut_path()
            self.assertFalse(install_shortcut.remove_shortcut())
            path.parent.mkdir(parents=True)
            path.touch()
            self.assertEqual(install_shortcut.main(["--remove"]), 0)
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
