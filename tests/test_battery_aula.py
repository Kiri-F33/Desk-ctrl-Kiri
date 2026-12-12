from dataclasses import replace
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from desk_ctrl import battery_aula as aula
from desk_ctrl.battery_common import BatteryReading
from desk_ctrl.win32_hid import HidCollection


TARGET = HidCollection("target", 0x3554, 0xFA09, 0, 0xFF02, 2, 20, 20, 0, "Aula F75")


def reply(command=0x4A, percent=76, state=0x01, packet_seq=0):
    frame = bytearray((0x13, command, packet_seq, 0, 0, percent, state)).ljust(20, b"\0")
    frame[19] = sum(frame[:19]) & 0xFF
    return frame


class AulaProtocolTests(unittest.TestCase):
    def test_request_layout(self):
        for sequence, checksum in ((0, 0x5D), (1, 0x5E), (3, 0x5E)):
            with self.subTest(sequence=sequence):
                request = aula.build_battery_request(sequence)
                self.assertEqual(request, bytes((0x13, 0x4A, sequence & 1)) + bytes(16) + bytes((checksum,)))

    def test_live_capture(self):
        frame = bytes.fromhex("134a0100025401000000000000000000000000b5")
        self.assertEqual(aula.decode_aula_reply(frame), (84, False))

    def test_decode_on_battery_and_charging(self):
        self.assertEqual(aula.decode_aula_reply(reply()), (76, False))
        self.assertEqual(aula.decode_aula_reply(reply(0xCA, 54, 0x10)), (54, True))
        self.assertEqual(aula.decode_aula_reply(reply(percent=100) + bytes(4)), (100, False))
        self.assertEqual(aula.decode_aula_reply(reply(percent=100, state=0x10)), (100, True))

    def test_decode_single_packet_checksum_exception(self):
        frame = reply(packet_seq=1)
        frame[19] = 0
        self.assertEqual(aula.decode_aula_reply(frame), (76, False))
        frame[3] = 1
        self.assertIsNone(aula.decode_aula_reply(frame))

    def test_invalid_frames(self):
        bad_checksum = reply()
        bad_checksum[19] ^= 1
        bad_report_id = reply()
        bad_report_id[0] = 0x14
        frames = (aula.build_battery_request(0), bad_checksum, reply(percent=0), reply(percent=150),
                  reply()[:19], reply(command=0x0A), bad_report_id)
        for frame in frames:
            with self.subTest(frame=frame.hex()):
                self.assertIsNone(aula.decode_aula_reply(frame))

    def test_selection(self):
        fallback = replace(TARGET, path="fallback", usage_page=0xFF04)
        larger = replace(TARGET, path="larger", input_len=24, output_len=24)
        invalid = [replace(TARGET, **changes) for changes in (
            {"usage": 1}, {"usage_page": 0xFF00}, {"input_len": 19}, {"output_len": 19},
            {"pid": 0xFA08}, {"vid": 0x3555},
        )]
        self.assertIs(aula.select_aula_collection([*invalid, fallback, larger, TARGET]), TARGET)
        self.assertIs(aula.select_aula_collection([*invalid, fallback]), fallback)
        self.assertIsNone(aula.select_aula_collection(invalid))


class AulaBatteryReaderTests(unittest.TestCase):
    def setUp(self):
        self.device = MagicMock()
        self.device.__enter__.return_value = self.device
        self.device.write.side_effect = lambda report, timeout: len(report)
        self.device.read.side_effect = self.read
        self.enumerate_hid = Mock(return_value=[TARGET])
        self.opener = Mock(spec=aula.Win32HidDevice)
        self.opener.open.return_value = self.device
        self.reader = aula.AulaBatteryReader(self.enumerate_hid, self.opener)
        self.now = 0.0
        self.frames = []
        clock = patch.object(aula, "monotonic", side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)

    def read(self, length, timeout):
        if self.frames:
            frame = self.frames.pop(0)
            if frame is not None:
                return frame
        self.now += timeout / 1000
        return None

    def test_on_battery_ignores_echo_and_resends_until_reply(self):
        self.frames = [aula.build_battery_request(0), None, None, reply()]
        self.assertEqual(self.reader.read_battery(),
                         BatteryReading("aula_f75", "Aula F75", 76, "battery", True, "aula"))
        self.enumerate_hid.assert_called_once_with(aula.VID, aula.PID)
        self.opener.open.assert_called_once_with("target", write=True)
        self.device.flush.assert_called_once_with()
        self.assertEqual([call.args[0] for call in self.device.write.call_args_list],
                         [aula.build_battery_request(seq) for seq in (0, 1, 0)])
        self.device.__exit__.assert_called_once_with(None, None, None)

    def test_charging_and_full(self):
        for percent, state in ((54, "charging"), (100, "full")):
            with self.subTest(percent=percent):
                self.frames = [reply(command=0xCA, percent=percent, state=0x10)]
                self.assertEqual(self.reader.read_battery(),
                                 BatteryReading("aula_f75", "Aula F75", percent, state, True, "aula"))

    def test_standby_shortens_next_wait_and_reply_restores_full_window(self):
        self.enumerate_hid.return_value = [replace(TARGET, input_len=24, output_len=32)]
        standby = BatteryReading("aula_f75", "Aula F75", None, "standby", False, "aula")
        for duration, sequences in ((aula.DEADLINE_MS, (0, 1, 0, 1)),
                                    (aula.UNANSWERED_DEADLINE_MS, (0, 1))):
            with self.subTest(duration=duration):
                self.now = 0.0
                self.device.write.reset_mock()
                self.assertEqual(self.reader.read_battery(), standby)
                self.assertAlmostEqual(self.now, duration / 1000, delta=0.0011)
                self.assertEqual([call.args[0] for call in self.device.write.call_args_list],
                                 [aula.build_battery_request(seq) + bytes(12) for seq in sequences])

        self.assertTrue(all(call.args[0] == 24 for call in self.device.read.call_args_list))
        self.frames = [reply()]
        self.assertEqual(self.reader.read_battery().percent, 76)
        self.now = 0.0
        self.assertEqual(self.reader.read_battery(), standby)
        self.assertAlmostEqual(self.now, aula.DEADLINE_MS / 1000, delta=0.0011)
        self.assertEqual(self.device.__exit__.call_count, 4)

    def test_missing_receiver_skips_open(self):
        self.enumerate_hid.return_value = []
        self.assertIsNone(self.reader.read_battery())
        self.opener.open.assert_not_called()

    def test_enumeration_and_open_errors_report_disconnected(self):
        disconnected = BatteryReading("aula_f75", "Aula F75", None, "disconnected", False, "aula")
        self.enumerate_hid.side_effect = OSError("enumeration failed")
        self.assertEqual(self.reader.read_battery(), disconnected)
        self.opener.open.assert_not_called()

        self.enumerate_hid.side_effect = None
        self.opener.open.side_effect = OSError("open failed")
        self.assertEqual(self.reader.read_battery(), disconnected)
        self.device.__enter__.assert_not_called()

    def test_io_error_closes_handle(self):
        error = OSError("read failed")
        self.device.read.side_effect = error
        self.assertEqual(self.reader.read_battery(),
                         BatteryReading("aula_f75", "Aula F75", None, "disconnected", False, "aula"))
        self.device.__exit__.assert_called_once()
        self.assertIs(self.device.__exit__.call_args.args[1], error)

    def test_short_write_closes_handle_without_reading(self):
        self.device.write.side_effect = None
        self.device.write.return_value = 19
        self.assertEqual(self.reader.read_battery().state, "disconnected")
        self.device.read.assert_not_called()
        self.device.__exit__.assert_called_once()


