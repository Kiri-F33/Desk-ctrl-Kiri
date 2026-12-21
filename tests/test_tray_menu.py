from contextlib import redirect_stdout
from dataclasses import replace
import io
import json
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import MagicMock, Mock, patch

src = str(Path(__file__).resolve().parents[1] / "src")
if src not in sys.path:
    sys.path.insert(0, src)

from desk_ctrl.app import DeskCtrlService, main
from desk_ctrl.battery import Device
from desk_ctrl.battery_common import BatteryManager, BatteryReading, format_battery_label
from desk_ctrl.monitors_ddcci import MonitorInfo
from desk_ctrl.rgb_ms_argb import RGB_PRESETS, RgbController, WinUsbTransport
from desk_ctrl.tray import AppState, MenuAction


MONITORS = (MonitorInfo("a", "LG", True, 74, 0, 100),
            MonitorInfo("b", "Samsung", False, 56, 0, 100))

NO_CONTROLLER = Mock(**{"list_connected.return_value": []})


class TrayTests(unittest.TestCase):


    def test_rgb_presence_without_write_handle(self):
        transport = WinUsbTransport()
        with patch.object(transport, "_load_api"), patch.object(transport, "_find_path") as find, \
                patch.object(transport, "_create_file", create=True) as opening:
            find.return_value = "usb#VID_0CF2&PID_7750&MI_00#dev"
            self.assertTrue(transport.is_present())
            find.return_value = "usb#VID_0CF2&PID_7750#dev"
            self.assertFalse(transport.is_present())
            find.side_effect = FileNotFoundError()
            self.assertFalse(transport.is_present())
            opening.assert_not_called()
        fallback = MagicMock(spec=["__enter__", "__exit__"])
        controller = RgbController(lambda: fallback, Mock())
        self.assertTrue(controller.is_available())
        fallback.__enter__.side_effect = OSError()
        self.assertFalse(controller.is_available())

    def test_missing_rgb_is_silent_and_recoverable(self):
        transport = Mock()
        rgb = RgbController(lambda: transport, Mock())
        service = DeskCtrlService(Mock(), rgb, Mock())
        action = MenuAction("capture_rgb_snapshot")
        with patch.object(rgb, "capture_snapshot_if_needed") as capture:
            transport.is_present.return_value = False
            service._execute(action)
            capture.assert_not_called()
            self.assertFalse(service.state.rgb_available)
            transport.is_present.return_value = True
            capture.side_effect = PermissionError("busy")
            service._execute(action)
            self.assertFalse(service.state.rgb_available)
            self.assertEqual(service.state.status_message, "")
            capture.side_effect = None
            service._execute(action)
            self.assertTrue(service.state.rgb_available)


    def test_brightness_pending_survives_read_failure_until_last_write_and_clears_on_stop(self):
        manager = Mock(set_all_brightness=Mock(return_value={"a": 80, "b": 80}))
        manager.list_monitors.side_effect = [OSError("DDC unavailable"), MONITORS]
        service = DeskCtrlService(manager, Mock(), Mock())
        service.submit(MenuAction("step_monitor_brightness", 10, "a"))
        service.submit(MenuAction("set_all_brightness", 80))
        self.assertTrue(service.state.applying_brightness)
        with self.assertRaisesRegex(OSError, "DDC unavailable"):
            service._execute(service._queue.get_nowait())
        self.assertTrue(service.state.applying_brightness)
        service._execute(service._queue.get_nowait())
        self.assertEqual(service.state.monitors, MONITORS)
        self.assertFalse(service.state.applying_brightness)
        service.submit(MenuAction("step_all_brightness", 10))
        service.stop()
        service.submit(MenuAction("set_monitor_brightness", 90, "a"))
        self.assertFalse(service.state.applying_brightness)
        self.assertEqual(service._brightness_actions_pending, 0)

    def test_partial_brightness_write_names_the_missing_monitor(self):
        lg, samsung = MONITORS
        manager = Mock(
            list_monitors=Mock(return_value=MONITORS),
            set_all_brightness=Mock(return_value={lg.device_name: 80}),
        )
        service = DeskCtrlService(manager, Mock(), Mock())
        service._update(monitors=MONITORS)
        with self.assertRaises(OSError) as raised:
            service._execute(MenuAction("set_all_brightness", 80))
        self.assertEqual(str(raised.exception), f"Monitor indisponível: {samsung.friendly_name}")

    def test_single_and_step_brightness_resolve_raw_display_errors(self):
        device = r"\\.\DISPLAY2"
        monitor = MonitorInfo(device, "Samsung", False, 40, 0, 100)
        manager = Mock(list_monitors=Mock(return_value=(monitor,)))
        service = DeskCtrlService(manager, Mock(), Mock())
        service._update(monitors=(monitor,))

        actions = (MenuAction("set_monitor_brightness", 50, device),
                   MenuAction("step_monitor_brightness", 10, device),
                   MenuAction("step_all_brightness", 10))
        for action in actions:
            for reported_name in (device, "Samsung"):
                with self.subTest(action=action, reported_name=reported_name):
                    manager.set_monitor_brightness.side_effect = OSError(
                        f"Monitor indisponível: {reported_name}"
                    )
                    with self.assertRaises(OSError) as raised:
                        service._execute(action)
                    self.assertEqual(str(raised.exception), "Monitor indisponível: Samsung")


    def test_serial_worker(self):
        manager, rgb = Mock(), Mock()
        manager.list_monitors.return_value = MONITORS
        rgb.has_default_snapshot.return_value = True
        rgb.turn_off.side_effect = OSError("busy")
        rgb.can_restore_default.return_value = True
        batteries = Mock()
        batteries.current_readings.return_value = ()
        service = DeskCtrlService(manager, rgb, batteries)
        done = threading.Event()
        results = []

        def finished():
            results.append((threading.current_thread(), service.state))
            if len(results) == 7:
                done.set()

        with patch("threading.Timer") as timer:
            service.start(finished)
            try:
                service.submit(MenuAction("step_all_brightness", 10))
                service.submit(MenuAction("rgb_off"))
                service.submit(MenuAction("rgb_color", RGB_PRESETS[2][1]))
                self.assertTrue(done.wait(2))
            finally:
                service.stop()
            timer.assert_not_called()
        self.assertFalse(service.worker.is_alive())
        self.assertTrue(all(t is service.worker for t, state in results))
        self.assertEqual([c.args for c in manager.set_monitor_brightness.call_args_list],
                         [("a", 84), ("b", 66)])
        self.assertEqual(results[5][1].status_message, "busy")
        manager.list_monitors.assert_called_once()  # gravar não obriga a reler
        stepped = (replace(MONITORS[0], brightness=84), replace(MONITORS[1], brightness=66))
        self.assertEqual([state.refreshing_batteries for _, state in results],
                         [False, True, False, False, False, False, False])
        self.assertEqual(service.state, AppState(stepped, True, "Azul", can_restore_rgb=True,
                                                rgb_mode="static"))
        batteries.start.assert_called_once()
        batteries.stop.assert_called_once()
        batteries.refresh_on_demand.assert_called_once_with()

    def test_rgb_session(self):
        rgb = Mock()
        service = DeskCtrlService(Mock(), rgb, Mock())
        red, cyan = RGB_PRESETS[5][1], RGB_PRESETS[3][1]

        service._execute(MenuAction("rgb_color", red))
        service._execute(MenuAction("rgb_brightness", 3))
        rgb.set_mode.assert_called_with("static", red, 3)
        for mode in ("breathing", "staggered"):
            with self.subTest(mode=mode):
                service._execute(MenuAction("rgb_mode", mode))
                rgb.set_mode.assert_called_with(mode, service.state.rgb_color, 3)
                service._execute(MenuAction("rgb_color", cyan))
                rgb.set_mode.assert_called_with(mode, cyan, 3)
                self.assertEqual((service.state.rgb_mode, service.state.last_rgb_label), (mode, "Ciano"))
        for mode, label in (("default", "Padrão"), ("breathing_rainbow", "Resp. Arco-íris")):
            with self.subTest(mode=mode):
                service._execute(MenuAction("rgb_mode", mode))
                rgb.set_mode.assert_called_with(mode, service.state.rgb_color, 3)
                self.assertEqual(service.state.last_rgb_label, label)
                service._execute(MenuAction("rgb_color", red))
                rgb.set_mode.assert_called_with("static", red, 3)
        service._execute(MenuAction("rgb_mode", "breathing"))
        service._execute(MenuAction("rgb_off"))
        rgb.turn_off.assert_called_once_with()
        self.assertTrue(service.state.rgb_off)
        self.assertEqual((service.state.rgb_mode, service.state.rgb_color, service.state.rgb_brightness),
                         ("breathing", red, 3))
        rgb.set_mode.reset_mock()
        service._execute(MenuAction("rgb_brightness", 4))
        rgb.set_mode.assert_not_called()
        self.assertEqual(service.state.rgb_brightness, 4)
        with self.assertRaises(ValueError):
            service._execute(MenuAction("rgb_brightness", 8))
        self.assertEqual(service.state.rgb_brightness, 4)
        service._execute(MenuAction("rgb_on"))
        rgb.set_mode.assert_called_once_with("breathing", red, 4)
        self.assertFalse(service.state.rgb_off)
        self.assertEqual((service.state.rgb_mode, service.state.last_rgb_label), ("breathing", "Vermelho"))
        service._execute(MenuAction("rgb_off"))
        service._execute(MenuAction("rgb_color", cyan))
        rgb.set_mode.assert_called_with("static", cyan, 4)
        self.assertFalse(service.state.rgb_off)
        self.assertEqual(service.state.rgb_mode, "static")
        service._execute(MenuAction("rgb_off"))
        service._execute(MenuAction("rgb_restore"))
        self.assertFalse(service.state.rgb_off)
        rgb.restore_default.assert_called_once_with(brightness=4)
        self.assertEqual((service.state.rgb_mode, service.state.last_rgb_label,
                          service.state.rgb_color, service.state.rgb_brightness),
                         ("default", "Padrão", cyan, 4))

    def test_battery_refresh_clears_busy_after_io_failure(self):
        batteries = Mock()
        service = DeskCtrlService(Mock(), Mock(), batteries)
        reading = BatteryReading("x11", "X11", 35, "charging", True, "xenta")
        batteries.current_readings.return_value = (reading,)
        service.on_state_changed = Mock(side_effect=lambda: self.assertTrue(service.state.refreshing_batteries))

        def refresh():
            service.on_state_changed.assert_called_once_with()
            raise OSError("refresh failed")

        batteries.refresh_on_demand.side_effect = refresh
        with self.assertRaisesRegex(OSError, "refresh failed"):
            service._execute(MenuAction("refresh_batteries"))
        self.assertFalse(service.state.refreshing_batteries)
        self.assertEqual(service.state.batteries, (reading,))

    def test_silent_refresh_coalesces_while_queued_or_running_and_recovers_after_error(self):
        reading = BatteryReading("x11", "X11", 35, "charging", True, "xenta")
        batteries = Mock()
        batteries.current_readings.return_value = (reading,)
        service = DeskCtrlService(Mock(), Mock(), batteries)
        service.on_state_changed = Mock()
        silent = MenuAction("refresh_batteries", "silent")
        manual = MenuAction("refresh_batteries")
        service.submit(silent)
        service.submit(silent)
        self.assertEqual(service._queue.qsize(), 1)

        def refresh():
            self.assertFalse(service.state.refreshing_batteries)
            service.submit(silent)
            self.assertTrue(service._queue.empty())
            service.submit(manual)
            raise OSError("refresh failed")

        batteries.poll.side_effect = refresh
        with self.assertRaisesRegex(OSError, "refresh failed"):
            service._execute(service._queue.get_nowait())
        service.on_state_changed.assert_not_called()
        self.assertEqual(service.state.batteries, (reading,))
        service.submit(silent)
        self.assertEqual(service._queue.qsize(), 1)
        self.assertEqual(service._queue.get_nowait(), manual)
        service._execute(manual)
        service.on_state_changed.assert_called_once_with()
        service.submit(silent)
        self.assertEqual(service._queue.get_nowait(), silent)
        service.stop()
        service.submit(silent)
        self.assertEqual(service._battery_refresh_active, 0)
        self.assertIsNone(service._queue.get_nowait())
        self.assertTrue(service._queue.empty())

    def test_battery_manager_preserves_session_percent_only_for_standby(self):
        mchose, xenta, aula, bt = Mock(), Mock(), Mock(), Mock()
        bt.list_connected.return_value = ()
        manager = BatteryManager(mchose, xenta, aula, bt, NO_CONTROLLER)
        active = (
            BatteryReading("v9", "MCHOSE V9 PRO", 0, "battery", True, "mchose"),
            BatteryReading("x11", "Attack Shark X11", 64, "charging", True, "xenta"),
            BatteryReading("f75", "Aula F75", 82, "battery", True, "aula"),
        )
        standby = tuple(replace(r, state="standby", percent=None, connected=False) for r in active)

        def set_readings(readings):
            mchose.read_battery.return_value, mouse, aula.read_battery.return_value = readings
            xenta.current_readings.return_value = (mouse,) if mouse else ()

        set_readings(standby)
        self.assertEqual(manager.refresh_on_demand(), standby)
        set_readings(active)
        self.assertEqual(manager.refresh_on_demand(), active)
        waiting = tuple(replace(r, state="waiting") for r in standby)
        set_readings(waiting)
        self.assertEqual(manager.refresh_on_demand(), waiting)
        set_readings(standby)
        expected = tuple(replace(r, percent=previous.percent) for r, previous in zip(standby, active))
        self.assertEqual(manager.refresh_on_demand(), expected)
        self.assertEqual(manager.current_readings(), expected)
        self.assertFalse(any(r.connected or r.low_battery for r in expected))
        self.assertEqual(format_battery_label(expected[2]), "Aula F75: 82% (Standby)")

    def test_battery_manager_reads_each_source_once(self):
        low = BatteryReading("mchose", "MCHOSE V9 PRO", 20, "battery", True, "mchose")
        charging = BatteryReading("xenta", "X11", 20, "charging", True, "xenta")
        aula = BatteryReading("aula_f75", "Aula F75", 84, "battery", True, "aula")
        gm2 = BatteryReading("bt:gm2", "thinkplus-GM2 pro", 90, "battery", True, "bluetooth")
        self.assertTrue(low.low_battery)
        self.assertFalse(charging.low_battery)
        mchose_reader, xenta_monitor, aula_reader, bt_reader = Mock(), Mock(), Mock(), Mock()
        mchose_reader.read_battery.return_value = low
        xenta_monitor.current_readings.return_value = (charging,)
        aula_reader.read_battery.return_value = aula
        bt_reader.list_connected.return_value = [gm2]
        manager = BatteryManager(
            mchose_reader, xenta_monitor, aula_reader, bt_reader, NO_CONTROLLER)
        on_passive_update = Mock()
        with patch("threading.Timer") as timer:
            manager.start(on_passive_update)
            try:
                self.assertEqual(manager.current_readings(), (charging,))
                mchose_reader.read_battery.assert_not_called()
                aula_reader.read_battery.assert_not_called()
                bt_reader.list_connected.assert_not_called()
                self.assertEqual(manager.refresh_on_demand(), (low, charging, aula, gm2))
                mchose_reader.read_battery.assert_called_once_with()
                aula_reader.read_battery.assert_called_once_with()
                bt_reader.list_connected.assert_called_once_with()
                aula_reader.read_battery.return_value = None
                self.assertEqual(manager.refresh_on_demand(), (low, charging, gm2))
            finally:
                manager.stop()
            timer.assert_not_called()
        xenta_monitor.start.assert_called_once_with(on_passive_update)
        xenta_monitor.stop.assert_called_once_with()


    def test_probe_batteries_serializes_aula(self):
        reading = BatteryReading("aula_f75", "Aula F75", 84, "battery", True, "aula")
        with patch("desk_ctrl.app.BatteryManager") as manager:
            batteries = manager.return_value
            batteries.mchose_reader.read_battery.return_value = None
            batteries.xenta_monitor.probe.return_value = []
            batteries.bt_reader.list_connected.return_value = []
            controle = BatteryReading("dualsense_1", "DualSense", 70, "battery", True, "dualsense")
            batteries.controller_reader.list_connected.return_value = [controle]
            teclado = Device("ak820", "AK820 Max", 55, via="dongle")
            ak820 = patch("desk_ctrl.battery_unified.read_ak820", return_value=[teclado])
            self.enterContext(ak820)
            for expected in (reading, None):
                with self.subTest(aula=expected):
                    batteries.aula_reader.read_battery.return_value = expected
                    output = io.StringIO()
                    with redirect_stdout(output):
                        self.assertEqual(main(["--probe-batteries"]), 0)
                    self.assertEqual(json.loads(output.getvalue()), {
                        "mchose": None,
                        "xenta": [],
                        "aula": {"key": "aula_f75", "name": "Aula F75", "percent": 84,
                                 "state": "battery", "connected": True, "source": "aula", "low_at": 20} if expected else None,
                        "bluetooth": [],
                        "dualsense": [{"key": "dualsense_1", "name": "DualSense", "percent": 70,
                                       "state": "battery", "connected": True,
                                       "source": "dualsense", "low_at": 20}],
                        "ak820": [{"id": "ak820", "name": "AK820 Max", "level": 55,
                                   "charging": False, "via": "dongle", "connected": True,
                                   "kind": ""}],
                    })
