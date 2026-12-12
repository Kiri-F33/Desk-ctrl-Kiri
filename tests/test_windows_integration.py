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
from desk_ctrl.ui_qt import render_icon_image


class TestStartup(unittest.TestCase):
    def setUp(self):
        self.reg = MagicMock()
        self.key = self.reg.OpenKey.return_value.__enter__.return_value

    def test_reads_nonempty_string_from_current_user(self):
        for value, enabled in (("desk-ctrl.exe", True), ("", False), (42, False)):
            with self.subTest(value=value):
                self.reg.QueryValueEx.return_value = (value, self.reg.REG_SZ)
                self.assertIs(windows.is_startup_enabled(self.reg), enabled)
        self.reg.OpenKey.assert_called_with(self.reg.HKEY_CURRENT_USER, windows.RUN_KEY_PATH, 0, self.reg.KEY_READ)
        self.reg.QueryValueEx.assert_called_with(self.key, "DeskCtrl")

    def test_missing_or_unreadable_startup(self):
        self.reg.OpenKey.side_effect = FileNotFoundError
        self.assertFalse(windows.is_startup_enabled(self.reg))
        self.reg.OpenKey.side_effect = None
        for error in (FileNotFoundError, PermissionError):
            self.reg.QueryValueEx.side_effect = error
            self.assertFalse(windows.is_startup_enabled(self.reg))

    def test_writes_default_or_explicit_launch_command(self):
        key = self.reg.CreateKeyEx.return_value.__enter__.return_value
        for command in (None, "desk-ctrl.exe"):
            with self.subTest(command=command):
                self.assertTrue(windows.set_startup_enabled(True, command, self.reg))
                self.reg.SetValueEx.assert_called_with(
                    key, "DeskCtrl", 0, self.reg.REG_SZ, command or windows.build_launch_command(),
                )
        self.reg.CreateKeyEx.assert_called_with(
            self.reg.HKEY_CURRENT_USER, windows.RUN_KEY_PATH, 0, self.reg.KEY_SET_VALUE,
        )

    def test_removes_startup_and_handles_already_removed(self):
        self.assertFalse(windows.set_startup_enabled(False, reg=self.reg))
        self.reg.OpenKey.assert_called_once_with(
            self.reg.HKEY_CURRENT_USER, windows.RUN_KEY_PATH, 0, self.reg.KEY_SET_VALUE,
        )
        self.reg.DeleteValue.assert_called_once_with(self.key, "DeskCtrl")
        self.reg.DeleteValue.side_effect = FileNotFoundError
        self.assertFalse(windows.set_startup_enabled(False, reg=self.reg))
        self.reg.OpenKey.side_effect = FileNotFoundError
        self.assertFalse(windows.set_startup_enabled(False, reg=self.reg))

    def test_write_and_delete_propagate_access_errors(self):
        self.reg.SetValueEx.side_effect = PermissionError
        self.reg.DeleteValue.side_effect = PermissionError
        for enabled in (True, False):
            with self.subTest(enabled=enabled), self.assertRaises(PermissionError):
                windows.set_startup_enabled(enabled, reg=self.reg)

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

            if size == 16:
                for y in range(16):
                    for x in range(16):
                        monitor = (x == 0 and 2 <= y <= 10) or (1 <= x <= 9 and y in (1, 11))
                        stand = (x in (4, 5) and y in (12, 13)) or (2 <= x <= 7 and y == 14)
                        pin = 12 <= x <= 14 and y == 1
                        battery = 11 <= x <= 15 and 2 <= y <= 14
                        expected = 0xFFFFFFFF if monitor or stand or pin or battery else 0
                        self.assertEqual(image.pixel(x, y), expected, (x, y))
                continue

            scale = size / 16
            for x in (4.5, 13.5):
                rows = [y for y in range(size) if image.pixelColor(int(x * scale), y).alpha()]
                self.assertEqual((rows[0], rows[-1]), (int(scale), size - 1 - int(scale)))
            for x in range(int(10 * scale), int(11 * scale)):
                self.assertTrue(all(image.pixelColor(x, y).alpha() == 0 for y in range(size)))
            for x in (12.5, 13.5, 14.5):
                for y in (3.5, 7.5, 13.5):
                    self.assertEqual(image.pixelColor(int(x * scale), int(y * scale)).alpha(), 255)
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
                             ("Microsoft", "Windows", "Start Menu", "Programs", "desk-ctrl.lnk"))
            runner = Mock()
            self.assertEqual(install_shortcut.install_shortcut(path, root, runner), path)
            command, = runner.call_args.args
            self.assertEqual(command[:4], ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command"])
            self.assertEqual(runner.call_args.kwargs, {"check": True})
            base = str(root).replace("'", "''").replace("\u2019", "\u2019\u2019")
            for line in (
                "$shell = New-Object -ComObject WScript.Shell",
                f"$shortcut = $shell.CreateShortcut('{base}\\Microsoft\\Windows\\Start Menu\\Programs\\desk-ctrl.lnk')",
                f"$shortcut.TargetPath = '{base}\\.venv\\Scripts\\pythonw.exe'",
                f"""$shortcut.Arguments = '"{base}\\src\\desk_ctrl\\__main__.py"'""",
                f"$shortcut.WorkingDirectory = '{base}'",
                f"$shortcut.IconLocation = '{base}\\assets\\desk-ctrl.ico,0'",
                "$shortcut.Description = 'desk-ctrl - Brilho, baterias e RGB'",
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
