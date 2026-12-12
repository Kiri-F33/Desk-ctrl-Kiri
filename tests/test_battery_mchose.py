import ctypes as ct
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from desk_ctrl import battery_mchose as m
from desk_ctrl.win32_hid import HIDD_ATTRIBUTES, HIDP_CAPS, OVERLAPPED, HidCollection


class MchoseTests(unittest.TestCase):
    def test_abi_and_request(self):
        self.assertEqual(tuple(map(ct.sizeof, (HIDD_ATTRIBUTES, HIDP_CAPS, OVERLAPPED))), (12, 64, 32))
        self.assertEqual(m.build_battery_request(), bytes.fromhex("55 65 01") + bytes(61))

    def test_replies(self):
        for status, state in ((0, "charging"), (2, "battery"), (3, "charging"), (4, "full")):
            self.assertEqual(m.parse_mchose_reply(bytes((85, 101, 85, status))), (85, state, True))
        for frame in ("55 0a", "55 65 ff 1a"):
            self.assertEqual(m.parse_mchose_reply(bytes.fromhex(frame)), (None, "standby", False))
        for frame in ("55 11 50 02", "55 65 65 02", "55 65 50", "54 65 50 02"):
            self.assertIsNone(m.parse_mchose_reply(bytes.fromhex(frame)))

    def test_priority_retry_and_cleanup(self):
        candidates = [
            HidCollection("fallback", m.VID, m.PID, 0, 0xFF00, 0, 64, 64, 0, ""),
            HidCollection("primary", m.VID, m.PID, 0, 0xFF90, 0, 64, 64, 0, ""),
        ]
        device = Mock()
        device.write.return_value = 64
        device.read.side_effect = [b"\x55\x11", None, None, None, bytes.fromhex("55 65 21 02")]
        paths = []
        from contextlib import contextmanager

        @contextmanager
        def open_device(path, write):
            paths.append((path, write))
            try:
                yield device
            finally:
                device.close()

        reader = m.MchoseBatteryReader(lambda *_: candidates, open_device)
        self.assertEqual(reader.read_battery().state, "standby")
        self.assertEqual(device.write.call_count, 2)
        self.assertEqual(reader.read_battery().state, "standby")
        self.assertEqual(device.write.call_count, 3)
        self.assertEqual(reader.read_battery().percent, 33)
        self.assertEqual(paths, [("primary", True)] * 3)
        self.assertEqual(device.close.call_count, 3)

    def test_missing_or_blocked_receiver(self):
        self.assertIsNone(m.MchoseBatteryReader(lambda *_: []).read_battery())

        def blocked(*args):
            raise OSError("busy")

        self.assertEqual(m.MchoseBatteryReader(blocked).read_battery().state, "disconnected")

