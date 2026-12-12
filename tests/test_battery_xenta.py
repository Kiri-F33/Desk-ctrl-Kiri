from contextlib import contextmanager
from pathlib import Path
import sys
from threading import Event
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from desk_ctrl import battery_xenta as x
from desk_ctrl.win32_hid import HidCollection


COLLECTION = HidCollection("passive", x.VID, x.PID, 0, 0x000A, 0, 5, 0, 0, "")


class XentaTests(unittest.TestCase):
    def test_decode(self):
        cases = [
            ("03 55 40 01 4b", "", (75, "battery", 0x55)),
            ("03 10 40 02 07", "", (70, "full", 0x10)),
            ("03 55 41 03 07", " MS420DS ", (70, "charging", 0x55)),
            ("03 55 01 00 00", "", None),
            ("03 55 40 01 65", "", None),
            ("02 55 40 01 22", "", None),
            ("03 55 40", "", None),
            ("03 00 40 20 00", "", None),
        ]
        for status, percent in ((0x10, 25), (0x30, 50), (0x70, 75), (0xF0, 100)):
            cases.append((f"03 00 40 {status:02x} 00", "", (percent, "battery", 0)))
        for frame, product, result in cases:
            with self.subTest(frame=frame):
                self.assertEqual(x.decode_xenta_frame(bytes.fromhex(frame), product), result)

    def test_spike(self):
        spike = x.XentaSpikeFilter()
        hundred = (100, "battery", 0x55)
        normal = (85, "battery", 0x55)
        self.assertIsNone(spike.feed(*hundred))
        self.assertEqual(spike.feed(*normal), normal)
        self.assertIsNone(spike.feed(*hundred))
        self.assertEqual(spike.feed(*hundred), hundred)
        self.assertEqual(spike.feed(*hundred), hundred)
        self.assertEqual(spike.feed(100, "charging", 0x55), (100, "charging", 0x55))

    def test_passive_read_and_stop(self):
        stop, waiting, confirmed, closed = Event(), Event(), Event(), Event()
        frames = iter((bytes.fromhex("03 55 40 01 46"),))

        class Device:
            def read(self, length, timeout_ms, stop_event):
                if (length, timeout_ms, stop_event) != (5, x.INFINITE, stop):
                    raise AssertionError("expected an infinite cancellable read")
                frame = next(frames, None)
                if frame is None:
                    stop.wait(2)
                return frame

        @contextmanager
        def open_device(path, write):
            self.assertEqual((path, write), ("passive", False))
            try:
                yield Device()
            finally:
                closed.set()

        monitor = x.XentaPassiveMonitor(lambda *_: [COLLECTION], open_device)

        def notify():
            if monitor.current_reading().state == "waiting":
                waiting.set()
            else:
                confirmed.set()

        with (patch.object(x, "create_manual_event", return_value=stop),
              patch.object(x, "set_event", side_effect=Event.set),
              patch.object(x, "close_handle") as close,
              patch.object(x, "monotonic", return_value=10)):
            monitor.start(notify)
            try:
                self.assertTrue(waiting.wait(1))
                self.assertTrue(confirmed.wait(1))
                self.assertEqual(monitor.current_reading(now=100).percent, 70)
                self.assertTrue(monitor.current_reading(now=100).connected)
                self.assertEqual(monitor.current_reading(now=101).state, "standby")
                self.assertFalse(monitor.current_reading(now=101).connected)
            finally:
                monitor.stop()
            close.assert_called_once_with(stop)
        self.assertTrue(stop.is_set())
        self.assertTrue(closed.is_set())

