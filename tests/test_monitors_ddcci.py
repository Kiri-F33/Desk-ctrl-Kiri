import ctypes as ct
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, call, patch

src = str(Path(__file__).resolve().parents[1] / "src")
if src not in sys.path:
    sys.path.insert(0, src)

from desk_ctrl import monitors_ddcci as d


class MonitorTests(unittest.TestCase):
    def test_layout(self):
        for struct, size in (
            (d.MONITORINFOEXW, 104), (d.PHYSICAL_MONITOR, 264),
            (d.LUID, 8), (d.DISPLAYCONFIG_RATIONAL, 8),
            (d.DISPLAYCONFIG_PATH_SOURCE_INFO, 20), (d.DISPLAYCONFIG_PATH_TARGET_INFO, 48),
            (d.DISPLAYCONFIG_PATH_INFO, 72), (d.DISPLAYCONFIG_MODE_INFO, 64),
            (d.DISPLAYCONFIG_DEVICE_INFO_HEADER, 20), (d.DISPLAYCONFIG_SOURCE_DEVICE_NAME, 84),
            (d.DISPLAYCONFIG_TARGET_DEVICE_NAME, 420),
        ):
            self.assertEqual(ct.sizeof(struct), size, struct.__name__)

    def test_limits(self):
        self.assertEqual([d.clamp_brightness(x) for x in (-5, 48, 200)], [0, 48, 100])
        self.assertEqual(d.step_brightness(95, 10), 100)
        self.assertEqual(d.step_brightness(6, -10), 0)
        self.assertEqual(d.step_brightness(56, -10), 46)

    def setUp(self):
        b = self.b = object.__new__(d.Win32DdcCiBackend)
        b.displays = Mock(return_value=[
            (1, "a", False, "Samsung", ""), (2, "b", True, "Z LG", ""),
            (3, "c", False, "PARSEC", ""), (4, "d", False, "", "sudoMaker"),
            (5, "e", False, "", ""), (6, "f", False, "Other", ""),
        ])

        def count(handle, n):
            n.value = 1
            return True

        def open_monitor(handle, n, items):
            items[0].hPhysicalMonitor = handle
            if handle == 5:
                items[0].szPhysicalMonitorDescription = "Virtual Monitor"
            return True

        def read(handle, code, kind, value, high):
            value.value, high.value = 80, 200
            return handle != 6

        b.count = Mock(side_effect=count)
        b.open = Mock(side_effect=open_monitor)
        b.destroy = Mock()
        b.get = Mock(return_value=False)
        b.get_vcp = Mock(side_effect=read)
        b.set = Mock(return_value=False)
        b.set_vcp = Mock(return_value=True)
        self.sleep = Mock()
        self.manager = d.MonitorManager(b, sleep=self.sleep)

    def test_filter_sort_fallback(self):
        result = self.manager.list_monitors()
        self.assertEqual([(m.device_name, m.brightness) for m in result], [("b", 40), ("a", 40)])
        self.assertEqual(self.b.open.call_count, 4)
        self.assertEqual(self.b.destroy.call_count, 4)
        # o que não responde é tentado com os outros códigos, duas vezes, só na primeira busca
        asked = [c.args[:2] for c in self.b.get_vcp.call_args_list]
        self.assertEqual(asked, [(1, 16), (2, 16)] + [(6, 16), (6, 19), (6, 107)] * 2)
        self.b.get_vcp.reset_mock()
        self.manager.list_monitors()
        asked = [c.args[:2] for c in self.b.get_vcp.call_args_list]
        self.assertEqual(asked, [(1, 16), (2, 16), (6, 16)])

    def test_known_monitor_is_written_without_reading_again(self):
        self.manager.list_monitors()
        self.b.read = Mock()
        for value in (10, 50):
            self.manager.set_monitor_brightness("a", value)
        self.b.read.assert_not_called()
        self.assertEqual([c.args for c in self.b.set_vcp.call_args_list], [(1, 16, 20), (1, 16, 100)])

    def test_model_and_fallback_brightness_codes(self):
        path = r"\\?\DISPLAY#FUS087C#5&1&0&UID1#{x}"
        self.assertEqual(d.monitor_model(path), "FUS087C")
        self.b.displays.return_value = [(1, "a", True, "Fujitsu", path), (2, "b", False, "Velho", "")]

        def read(handle, code, kind, value, high):
            value.value, high.value = 30, 60
            return (handle, code) in ((1, 0x10), (1, 0x6B), (2, 0x13))

        self.b.get_vcp.side_effect = read
        self.assertEqual([m.brightness for m in self.manager.list_monitors()], [50, 50])
        self.manager.set_all_brightness(100)
        self.assertEqual([c.args for c in self.b.set_vcp.call_args_list], [(1, 0x6B, 60), (2, 0x13, 60)])

    def test_write(self):
        self.assertEqual(self.manager.set_monitor_brightness("a", 120), 100)
        self.b.set_vcp.assert_called_once_with(1, 16, 200)
        self.b.read = Mock(return_value=(10, 20, 90))
        self.assertEqual(self.manager.set_all_brightness(25)["b"], 25)
        self.b.set_vcp.assert_any_call(2, 16, 30)
        self.assertEqual(self.b.destroy.call_count, 5)

    def test_cleanup_on_error(self):
        self.b.set.side_effect = RuntimeError("test")
        with self.assertRaises(RuntimeError):
            self.manager.set_monitor_brightness("a", 40)
        self.b.destroy.assert_called_once()

    def test_write_retries_with_the_same_physical_handle(self):
        self.b.write = Mock(side_effect=[OSError("DDC busy"), None])

        self.assertEqual(self.manager.set_monitor_brightness("a", 65), 65)

        self.assertEqual(self.b.write.call_args_list, [call(1, 130)] * 2)
        self.sleep.assert_called_once_with(0.1)
        self.b.open.assert_called_once()
        self.b.destroy.assert_called_once()

    def test_known_monitor_read_recovers_after_write(self):
        self.manager.set_monitor_brightness("a", 65)
        original_read = self.b.read

        def read(handle, code=0):
            if handle == 1 and self.b.read.call_count == 1:
                raise OSError("DDC busy")
            return original_read(handle, code)

        self.b.read = Mock(side_effect=read)
        self.assertEqual([m.device_name for m in self.manager.list_monitors()], ["b", "a"])
        self.assertEqual(self.b.read.call_args_list,
                         [call(1), call(1), call(2)] + [call(6), call(6, 19), call(6, 107)] * 2)
        self.assertEqual(self.sleep.call_count, 2)

    def test_persistent_write_uses_best_available_monitor_label(self):
        for name, description, expected in (("Samsung", "", "Samsung"),
                                             ("", "Samsung físico", "Samsung físico"),
                                             ("", "", "a")):
            with self.subTest(expected=expected):
                self.b.displays.return_value = [(1, "a", False, name, "")]

                def open_monitor(handle, count, items):
                    items[0].hPhysicalMonitor = handle
                    items[0].szPhysicalMonitorDescription = description
                    return True

                self.b.open.side_effect = open_monitor
                self.b.destroy.reset_mock()
                self.b.write = Mock(side_effect=OSError("DDC busy"))
                self.sleep.reset_mock()
                manager = d.MonitorManager(self.b, sleep=self.sleep)

                with self.assertRaises(OSError) as raised:
                    manager.set_monitor_brightness("a", 65)

                self.assertEqual(str(raised.exception), f"Monitor indisponível: {expected}")
                self.assertEqual(self.b.write.call_args_list, [call(1, 130)] * 2)
                self.sleep.assert_called_once_with(0.1)
                self.b.destroy.assert_called_once()

    def test_physical_open_retries_for_target_and_known_monitor(self):
        self.b.displays.return_value = [(1, "a", False, "Samsung", "")]
        original_open = self.b.open.side_effect

        def open_monitor(handle, count, items):
            if self.b.open.call_count % 2:
                return False
            return original_open(handle, count, items)

        self.b.open.side_effect = open_monitor
        self.assertEqual(self.manager.set_monitor_brightness("a", 65), 65)
        self.assertEqual([m.device_name for m in self.manager.list_monitors()], ["a"])
        self.assertEqual(self.b.open.call_count, 4)
        self.assertEqual(self.b.destroy.call_count, 2)
        self.assertEqual(self.sleep.call_args_list, [call(0.1)] * 2)

    def test_query_failure(self):
        self.b.sizes = Mock(return_value=0)
        self.b.query = Mock(return_value=5)
        self.assertEqual(self.b._names(), {})
