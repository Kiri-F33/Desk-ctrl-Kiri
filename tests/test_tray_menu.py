from contextlib import redirect_stdout
import ctypes as ct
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
from desk_ctrl.battery_common import BatteryManager, BatteryReading, format_battery_label
from desk_ctrl.monitors_ddcci import MonitorInfo
from desk_ctrl.rgb_ms_argb import RGB_PRESETS, RgbController, WinUsbTransport
from desk_ctrl.tray import (
    AppState, MenuAction, MenuItem, MenuSeparator, SubMenu, build_menu_spec,
    build_tooltip, WNDCLASSEXW, NOTIFYICONDATAW, Tray,
)


MONITORS = (MonitorInfo("a", "LG", True, 74, 0, 100),
            MonitorInfo("b", "Samsung", False, 56, 0, 100))


class TrayTests(unittest.TestCase):
    def test_layout(self):
        self.assertEqual(ct.sizeof(WNDCLASSEXW), 80)
        self.assertEqual(ct.sizeof(NOTIFYICONDATAW), 976)

    def test_menu(self):
        nodes, actions = build_menu_spec(AppState(MONITORS, True))
        menus = [node for node in nodes if isinstance(node, SubMenu)]
        self.assertEqual([m.label for m in menus],
                         ["Ambos os monitores", "LG (74%)", "Samsung (56%)", "Cor fixa"])
        for menu, device in zip(menus, [None, "a", "b"]):
            self.assertIsInstance(menu.children[5], MenuSeparator)
            choices = [n for n in menu.children if isinstance(n, MenuItem)]
            self.assertEqual([n.label for n in choices], ["20%", "40%", "60%", "80%", "100%", "+10%", "-10%"])
            target = "monitor" if device else "all"
            for node, value in zip(choices, [20, 40, 60, 80, 100, 10, -10]):
                kind = "step" if abs(value) == 10 else "set"
                self.assertEqual(actions[node.cmd_id], MenuAction(f"{kind}_{target}_brightness", value, device))
        self.assertEqual([(n.label, actions[n.cmd_id].value) for n in menus[-1].children], list(RGB_PRESETS))
        self.assertEqual({n.label: actions[n.cmd_id].kind for n in nodes if isinstance(n, MenuItem) and n.enabled},
                         {"Atualizar baterias": "refresh_batteries", "Atualizar monitores": "refresh_monitors", "Desligar LEDs": "rgb_off",
                          "Restaurar padrão da placa-mãe": "rgb_restore", "Sair": "exit"})

    def test_empty(self):
        nodes, actions = build_menu_spec(AppState())
        self.assertIn(MenuItem("Nenhum monitor DDC/CI detectado"), nodes)
        self.assertIn(MenuItem("Restaurar padrão (capture após boot)"), nodes)
        self.assertIn(MenuItem("Nenhuma bateria detectada"), nodes)
        self.assertNotIn(0, actions)
        nodes, _ = build_menu_spec(AppState(MONITORS[:1]))
        self.assertFalse(any(isinstance(n, SubMenu) and "Ambos" in n.label for n in nodes))

    def test_tooltip(self):
        monitors = (replace(MONITORS[0], friendly_name="LG FULL HD"),
                    replace(MONITORS[1], friendly_name="SMT22A550"))
        batteries = (
            BatteryReading("v9", "MCHOSE V9 PRO", 20, "battery", True, "mchose"),
            BatteryReading("x11", "Attack Shark X11", None, "charging", True, "xenta"),
            BatteryReading("f75", "Aula F75", 78, "standby", False, "aula"),
            BatteryReading("gm2", "thinkplus-GM2 pro", 90, "full", True, "bluetooth"),
        )
        state = AppState(monitors=monitors, batteries=batteries, has_rgb_snapshot=True)
        self.assertEqual(build_tooltip(state).splitlines(), [
            "desk-ctrl", "V9: 20%! · X11: ⚡ · F75: 78% zZ · GM2: 90%", "LG 74% · SMT 56%", "RGB: Padrão",
        ])
        tip = build_tooltip(replace(state, status_message="🚨" * 150, last_rgb_label="🟣" * 150))
        self.assertEqual(tip.splitlines()[0], "desk-ctrl — " + "🚨" * 20)
        self.assertEqual(len(tip.splitlines()), 4)
        self.assertLessEqual(len(tip.encode("utf-16-le")), 254)

    def test_generic_tooltip(self):
        names = ("DELL U2723QE", "DELL P2422H", "AOC 24G2", "BenQ XL", "ASUS VG", "")
        monitors = tuple(replace(MONITORS[0], friendly_name=n, device_name=r"\\.\DISPLAY1") for n in names)
        bt = BatteryReading("bt", "Headphone Test", 70, "battery", True, "bluetooth")
        state = AppState(monitors, batteries=(bt,))
        self.assertEqual(build_tooltip(state).splitlines()[1:], [
            "Headphone: 70%", "DELL U2723 74% · DELL P2422 74% · AOC 74% · BenQ 74% · ASUS 74% · DISPLAY1 74%",
        ])
        self.assertIn("DELL 74%", build_tooltip(AppState(monitors[:1])))
        self.assertIn("#2", build_tooltip(AppState(monitors[:1] * 2)))
        long_tip = build_tooltip(replace(state, batteries=(replace(bt, name="🎧" * 20),) * 8))
        self.assertLessEqual(len(long_tip.encode("utf-16-le")), 254)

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
            self.assertNotIn("RGB:", build_tooltip(service.state))
            menu, actions = build_menu_spec(service.state)
            self.assertIn(MenuItem("RGB MS-ARGB não detectado"), menu)
            self.assertFalse(any(a.kind.startswith("rgb_") for a in actions.values()))
            capture.side_effect = None
            service._execute(action)
            self.assertTrue(service.state.rgb_available)

    def test_rgb_off_tooltip_has_fallback_without_snapshot(self):
        state = AppState(rgb_mode="breathing", rgb_off=True)
        self.assertEqual(build_tooltip(state).splitlines(), ["desk-ctrl", "RGB: Desligado"])

    def test_brightness_pending_survives_read_failure_until_last_write_and_clears_on_stop(self):
        manager = Mock()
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

    def test_popup_cleanup(self):
        tray = object.__new__(Tray)
        tray.u = Mock()
        tray.hwnd = 1
        tray.service = Mock(state=AppState())
        tray._last_battery_refresh = float("-inf")
        tray.u.TrackPopupMenuEx.return_value = 2
        with patch("desk_ctrl.tray.monotonic", return_value=20):
            tray._popup()
            tray.u.TrackPopupMenuEx.return_value = 1
            tray._popup()
        self.assertEqual(tray.u.DestroyMenu.call_count, 2)
        self.assertEqual([c.args[0].kind for c in tray.service.submit.call_args_list],
                         ["refresh_batteries", "refresh_monitors", "refresh_batteries"])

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
        self.assertEqual([state.refreshing_batteries for _, state in results],
                         [False, True, False, False, False, False, False])
        self.assertEqual(service.state, AppState(MONITORS, True, "Azul", can_restore_rgb=True,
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
        self.assertEqual(build_tooltip(service.state).splitlines()[-1], "RGB: Desligado")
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

        batteries.refresh_on_demand.side_effect = refresh
        with self.assertRaisesRegex(OSError, "refresh failed"):
            service._execute(service._queue.get_nowait())
        service.on_state_changed.assert_not_called()
        self.assertEqual(service.state.batteries, (reading,))
        service.submit(silent)
        self.assertEqual(service._queue.qsize(), 1)
        self.assertEqual(service._queue.get_nowait(), manual)
        batteries.refresh_on_demand.side_effect = None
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
        manager = BatteryManager(mchose, xenta, aula, bt)
        active = (
            BatteryReading("v9", "MCHOSE V9 PRO", 0, "battery", True, "mchose"),
            BatteryReading("x11", "Attack Shark X11", 64, "charging", True, "xenta"),
            BatteryReading("f75", "Aula F75", 82, "battery", True, "aula"),
        )
        standby = tuple(replace(r, state="standby", percent=None, connected=False) for r in active)

        def set_readings(readings):
            mchose.read_battery.return_value, xenta.current_reading.return_value, aula.read_battery.return_value = readings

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
        self.assertEqual(build_tooltip(AppState(batteries=expected)),
                         "desk-ctrl\nV9: 0% zZ · X11: 64% zZ · F75: 82% zZ")

    def test_battery_manager_menu_and_tooltip(self):
        low = BatteryReading("mchose", "MCHOSE V9 PRO", 20, "battery", True, "mchose")
        charging = BatteryReading("xenta", "X11", 20, "charging", True, "xenta")
        aula = BatteryReading("aula_f75", "Aula F75", 84, "battery", True, "aula")
        gm2 = BatteryReading("bt:gm2", "thinkplus-GM2 pro", 90, "battery", True, "bluetooth")
        self.assertTrue(low.low_battery)
        self.assertFalse(charging.low_battery)
        mchose_reader, xenta_monitor, aula_reader, bt_reader = Mock(), Mock(), Mock(), Mock()
        mchose_reader.read_battery.return_value = low
        xenta_monitor.current_reading.return_value = charging
        aula_reader.read_battery.return_value = aula
        bt_reader.list_connected.return_value = [gm2]
        manager = BatteryManager(mchose_reader, xenta_monitor, aula_reader, bt_reader)
        on_passive_update = Mock()
        with patch("threading.Timer") as timer:
            manager.start(on_passive_update)
            try:
                self.assertEqual(manager.current_readings(), (charging,))
                mchose_reader.read_battery.assert_not_called()
                aula_reader.read_battery.assert_not_called()
                bt_reader.list_connected.assert_not_called()
                self.assertEqual(manager.refresh_on_demand(), (low, charging, aula, gm2))
                state = AppState(batteries=manager.current_readings())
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

        nodes, actions = build_menu_spec(state)
        self.assertEqual(nodes[2:6], [
            MenuItem("MCHOSE V9 PRO: 20% (Bateria baixa)"),
            MenuItem("X11: 20% (Carregando)"),
            MenuItem("Aula F75: 84%"),
            MenuItem("thinkplus-GM2 pro: 90%"),
        ])
        self.assertEqual(actions[nodes[6].cmd_id], MenuAction("refresh_batteries"))
        tip = build_tooltip(state)
        self.assertEqual(tip, "desk-ctrl\nV9: 20%! · X11: 20%⚡ · F75: 84% · GM2: 90%")

    def test_standby_battery_is_only_in_menu(self):
        standby = BatteryReading("aula_f75", "Aula F75", None, "standby", False, "aula")
        state = AppState(batteries=(standby,))
        nodes, _ = build_menu_spec(state)
        self.assertIn(MenuItem("Aula F75: Standby"), nodes)
        self.assertEqual(build_tooltip(state), "desk-ctrl")

    def test_probe_batteries_serializes_aula(self):
        reading = BatteryReading("aula_f75", "Aula F75", 84, "battery", True, "aula")
        with patch("desk_ctrl.app.BatteryManager") as manager:
            batteries = manager.return_value
            batteries.mchose_reader.read_battery.return_value = None
            batteries.xenta_monitor.probe.return_value = None
            batteries.bt_reader.list_connected.return_value = []
            for expected in (reading, None):
                with self.subTest(aula=expected):
                    batteries.aula_reader.read_battery.return_value = expected
                    output = io.StringIO()
                    with redirect_stdout(output):
                        self.assertEqual(main(["--probe-batteries"]), 0)
                    self.assertEqual(json.loads(output.getvalue()), {
                        "mchose": None,
                        "xenta": None,
                        "aula": {"key": "aula_f75", "name": "Aula F75", "percent": 84,
                                 "state": "battery", "connected": True, "source": "aula"} if expected else None,
                        "bluetooth": [],
                    })
