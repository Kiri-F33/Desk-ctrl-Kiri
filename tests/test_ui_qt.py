"""Exercise the Qt tray offscreen with synthetic device state."""

from contextlib import nullcontext
from dataclasses import replace
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QEventLoop, QPoint, QPointF, QRect, QSize, QThread, QTimer, Qt
from PySide6.QtGui import QFont, QFontDatabase, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QPushButton, QSystemTrayIcon

from desk_ctrl import app, ui_qt
from desk_ctrl.battery_common import BatteryReading, format_battery_label
from desk_ctrl.monitors_ddcci import MonitorInfo, MonitorManager
from desk_ctrl.rgb_ms_argb import RGB_BRIGHTNESS_LEVELS, RGB_MODES, RGB_PRESETS
from desk_ctrl.tray import AppState, MenuAction, build_tooltip
from desk_ctrl.windows_integration import ICO_SIZES

MONITORS = (
    MonitorInfo("lg", "LG FULL HD", True, 74, 0, 100),
    MonitorInfo("samsung", "SMT22A550", False, 56, 0, 100),
)
BATTERIES = (
    BatteryReading("mchose", "MCHOSE V9 PRO", 20, "battery", True, "mchose"),
    BatteryReading("x11", "Attack Shark X11", 20, "charging", True, "xenta"),
    BatteryReading("aula", "Aula F75", None, "standby", False, "aula"),
    BatteryReading("gm2", "thinkplus-GM2 pro", 100, "full", True, "bluetooth"),
)
STATE = AppState(monitors=MONITORS, batteries=BATTERIES, can_restore_rgb=True)


class TestQtHelpers(unittest.TestCase):
    def test_taskbar_theme_and_fallback(self):
        with (
            patch.object(ui_qt.winreg, "OpenKey"),
            patch.object(ui_qt.winreg, "QueryValueEx", side_effect=[(0, 4), (1, 4), OSError()]) as query,
            patch.object(ui_qt, "detect_windows_dark_theme", return_value=False) as fallback,
        ):
            self.assertTrue(ui_qt.detect_windows_taskbar_dark_theme())
            self.assertFalse(ui_qt.detect_windows_taskbar_dark_theme())
            self.assertFalse(ui_qt.detect_windows_taskbar_dark_theme())
            self.assertEqual([c.args[-1] for c in query.call_args_list], ["SystemUsesLightTheme"] * 3)
            fallback.assert_called_once_with()

    def test_tray_battery_priority(self):
        battery, charging, standby, full = BATTERIES
        for readings, expected in (
            ((), "normal"),
            ((full, replace(battery, percent=31)), "normal"),
            ((replace(standby, percent=10), replace(battery, percent=None)), "normal"),
            ((charging, full), "charging"),
            ((replace(charging, percent=5),), "charging"),
            ((replace(charging, percent=None, connected=False),), "charging"),
            ((charging, replace(battery, percent=16), full), "low"),
            ((replace(battery, percent=30), charging, full), "low"),
            ((full, charging, battery, replace(battery, percent=15)), "critical"),
            ((replace(battery, percent=0), battery, charging), "critical"),
        ):
            with self.subTest(readings=readings):
                self.assertEqual(ui_qt.compute_tray_battery_state(readings), expected)

    def test_tray_fill_colors_and_height(self):
        for outline in ("#ffffff", "#18181b"):
            for state, color, top in (
                ("normal", outline, 3), ("charging", "#4ade80", 3),
                ("low", "#fbbf24", 8), ("critical", "#f87171", 11),
            ):
                with self.subTest(outline=outline, state=state):
                    image = ui_qt.render_icon_image(16, outline, state)
                    for y in range(16):
                        for x in range(10, 16):
                            pixel = image.pixelColor(x, y)
                            pin = y == 1 and 12 <= x <= 14
                            border = 11 <= x <= 15 and 2 <= y <= 14 and (x in (11, 15) or y in (2, 14))
                            if pin or border:
                                self.assertEqual((pixel.name(), pixel.alpha()), (outline, 255))
                            elif 12 <= x <= 14 and top <= y <= 13:
                                self.assertEqual((pixel.name(), pixel.alpha()), (color, 255))
                            else:
                                self.assertEqual(pixel.alpha(), 0)
        with self.assertRaises(ValueError):
            ui_qt.render_icon_image(16, state="unknown")

    def test_registry_theme_and_stylesheet(self):
        with patch.object(ui_qt.winreg, "OpenKey") as open_key, patch.object(
            ui_qt.winreg, "QueryValueEx", side_effect=[(0, 4), (1, 4), OSError()]
        ) as query:
            self.assertTrue(ui_qt.detect_windows_dark_theme())
            self.assertFalse(ui_qt.detect_windows_dark_theme())
            self.assertTrue(ui_qt.detect_windows_dark_theme())
            self.assertEqual(open_key.call_args.args[0], ui_qt.winreg.HKEY_CURRENT_USER)
            self.assertEqual(query.call_args.args[-1], "AppsUseLightTheme")
        self.assertIn("#1C1C1F", ui_qt.build_stylesheet(True))
        self.assertIn("#F6F6F8", ui_qt.build_stylesheet(False))
        self.assertNotIn("QtWebEngine", Path(ui_qt.__file__).read_text(encoding="utf-8"))

    def test_stylesheet_has_no_button_focus_border(self):
        for dark in (True, False):
            with self.subTest(dark=dark):
                style = ui_qt.build_stylesheet(dark)
                self.assertIn("QPushButton:focus { outline: none; }", style)
                self.assertNotRegex(style, r":focus[^}]*border-color")
                self.assertNotIn("QPushButton#rgbSwatch:focus", style)

    def test_position(self):
        area = QRect(-1920, 0, 1920, 1040)
        size = QSize(280, 260)
        self.assertEqual(ui_qt.compute_popup_position(area, size), QPoint(-289, 771))
        self.assertEqual(ui_qt.compute_popup_position(area, size, QRect()), QPoint(-289, 771))
        self.assertEqual(ui_qt.compute_popup_position(area, size, QRect(-30, 1040, 22, 40)),
                         QPoint(-289, 771))
        self.assertEqual(ui_qt.compute_popup_position(area, size, QRect(-1920, 1040, 22, 40)),
                         QPoint(-1912, 771))
        self.assertEqual(ui_qt.compute_popup_position(area, size, QRect(-901, 1040, 23, 40)),
                         QPoint(-1030, 771))
        self.assertEqual(ui_qt.compute_popup_position(QRect(-1920, 40, 1920, 1040), size,
                                                      QRect(-30, 0, 22, 40)), QPoint(-289, 48))
        self.assertEqual(ui_qt.compute_popup_position(QRect(0, 0, 100, 90), size), QPoint(8, 8))

    def test_checked_link_contrast(self):
        for dark, bg, text, border, hover in (
            (True, "#E4E4E7", "#18181B", "#FFFFFF", "#F2F2F4"),
            (False, "#27272A", "#F6F6F8", "#18181B", "#3F3F46"),
        ):
            with self.subTest(dark=dark):
                style = " ".join(ui_qt.build_stylesheet(dark).split())
                self.assertIn(
                    f"QPushButton#linkBtn:checked {{ background-color: {bg}; "
                    f"color: {text}; border-color: {border}; }}", style,
                )
                self.assertIn(f"QPushButton#linkBtn:checked:hover {{ background-color: {hover}; }}", style)


class TestFlyout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])
        cls.qt.setQuitOnLastWindowClosed(False)
        if cls.qt.platformName() == "offscreen":
            # Offscreen Qt on Windows starts with no system fonts registered.
            fonts = Path(os.environ["WINDIR"]) / "Fonts"
            for filename in ("segoeui.ttf", "seguisym.ttf"):
                if QFontDatabase.addApplicationFont(str(fonts / filename)) < 0:
                    raise RuntimeError(f"Fonte de teste indisponível: {filename}")
            cls.qt.setFont(QFont("Segoe UI"))

    def setUp(self):
        self.service = Mock(state=STATE)
        self.startup_reader = Mock(return_value=False)
        self.startup_writer = Mock()
        self.host = ui_qt.QtTrayHost(
            self.qt, self.service, startup_reader=self.startup_reader, startup_writer=self.startup_writer,
        )
        self.flyout = self.host.flyout
        self.addCleanup(self.dispose)

    def dispose(self):
        self.host.stop()
        self.host.menu.deleteLater()
        self.flyout.deleteLater()
        self.host.deleteLater()

    def test_sections_and_battery_pills(self):
        self.assertEqual((self.flyout.minimumWidth(), self.flyout.maximumWidth()), (280, 280))
        self.flyout.ensurePolished()
        self.flyout.adjustSize()
        self.assertLessEqual(self.flyout.minimumSizeHint().width(), 280)
        flags = self.flyout.windowFlags()
        self.assertEqual(self.flyout.windowType(), Qt.WindowType.Popup)
        self.assertTrue(flags & Qt.WindowType.FramelessWindowHint)
        self.assertTrue(flags & Qt.WindowType.NoDropShadowWindowHint)
        self.assertFalse(flags & Qt.WindowType.WindowStaysOnTopHint)
        self.assertTrue(self.flyout.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground))
        pills = self.flyout.findChildren(QFrame, "batteryPill")
        self.assertEqual(len(pills), 4)
        self.assertEqual([p.property("lowBattery") for p in pills], [True, False, False, False])
        self.assertEqual([p.toolTip() for p in pills], [format_battery_label(r) for r in BATTERIES])
        self.assertEqual([[label.text() for label in p.findChildren(QLabel)] for p in pills],
                         [["V9 Pro", "20%"], ["X11", "20% ⚡\ufe0e"], ["Aula F75", "—"], ["GM2 pro", "100% ✓"]])
        for pill, reading in zip(pills, BATTERIES):
            self.assertIsInstance(pill, ui_qt.BatteryPill)
            icon = pill.findChild(ui_qt._DeviceIcon)
            self.assertEqual(icon.size(), QSize(12, 12))
            self.assertEqual(icon.source, reading.source)
        self.assertEqual(ui_qt.short_battery_name(replace(BATTERIES[0], name="Periférico comprido")),
                         "Periférico…")
        self.flyout._refresh_btn.click()
        self.service.submit.assert_called_once_with(MenuAction("refresh_batteries"))
        self.assertEqual(len(self.flyout.findChildren(ui_qt.WheelSlider)), 2)
        self.assertTrue(self.flyout.link.isEnabled())

    def test_buttons_do_not_take_focus(self):
        buttons = self.flyout.findChildren(QPushButton)
        self.assertEqual(len(buttons), 18)
        for button in buttons:
            with self.subTest(button=button.accessibleName()):
                self.assertEqual(button.focusPolicy(), Qt.FocusPolicy.NoFocus)

    def test_open_flyout_keeps_position_and_resizes_from_bottom(self):
        area = self.qt.primaryScreen().availableGeometry()
        initial_tray_rect = QRect(area.center().x(), area.bottom(), 20, 20)
        with patch.object(self.host.tray, "geometry", return_value=initial_tray_rect) as tray_geometry:
            self.host.toggle_flyout()
            self.qt.processEvents()
            tray_geometry.assert_called_once_with()
        old_pos, old_height = self.flyout.pos(), self.flyout.height()
        with (
            patch.object(self.host, "position_flyout") as position,
            patch.object(self.host.tray, "geometry", return_value=QRect()) as tray_geometry,
            patch.object(self.flyout, "move", wraps=self.flyout.move) as move,
        ):
            self.host.refresh_state()
            self.assertEqual(self.flyout.pos(), old_pos)
            self.assertEqual(self.flyout.height(), old_height)
            move.assert_not_called()

            self.service.state = replace(STATE, batteries=BATTERIES[:1])
            self.host.refresh_state()
            self.assertLess(self.flyout.height(), old_height)
            self.assertEqual(self.flyout.x(), old_pos.x())
            self.assertEqual(self.flyout.y() + self.flyout.height(), old_pos.y() + old_height)

            self.flyout.move(old_pos.x(), area.top() + 8)
            self.service.state = STATE
            self.host.refresh_state()
            self.assertEqual(self.flyout.pos(), QPoint(old_pos.x(), area.top() + 8))
            position.assert_not_called()
            tray_geometry.assert_not_called()

    def test_error_toast_overlays_controls_without_relayout(self):
        self.host.toggle_flyout()
        self.qt.processEvents()
        status = self.flyout._status
        controls = [widget for kind in (QPushButton, ui_qt.WheelSlider, QLabel)
                    for widget in self.flyout.findChildren(kind) if widget is not status]
        size, pos = self.flyout.size(), self.flyout.pos()
        geometries = [widget.geometry() for widget in controls]
        for message in ("Falha DDC/CI", "Falha DDC/CI ao ajustar os monitores " * 4, ""):
            with self.subTest(message=message):
                self.service.state = replace(STATE, status_message=message)
                self.host.refresh_state()
                self.qt.processEvents()
                self.assertEqual((self.flyout.size(), self.flyout.pos()), (size, pos))
                self.assertEqual([widget.geometry() for widget in controls], geometries)
                self.assertEqual(status.isVisible(), bool(message))
                if message:
                    card = self.flyout._card
                    self.assertIs(status.parentWidget(), card)
                    self.assertEqual(status.objectName(), "statusToast")
                    self.assertTrue(status.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
                    self.assertEqual(status.width(), card.width() - 16)
                    self.assertEqual(status.y() + status.height(), card.height() - 8)

    def test_ddc_write_retry_success_and_persistent_error_toast(self):
        device = r"\\.\DISPLAY2"
        brightness = 40

        def apply_brightness(handle, raw):
            nonlocal brightness
            if backend.write.call_count == 1 or raw == 80:
                raise OSError("DDC busy")
            brightness = raw

        backend = Mock(
            displays=Mock(return_value=[(1, device, True, "SMT22A550", "")]),
            physical=Mock(side_effect=lambda _: nullcontext([
                SimpleNamespace(hPhysicalMonitor=1, szPhysicalMonitorDescription=""),
            ])),
            read=Mock(side_effect=lambda _: (0, brightness, 100)),
            write=Mock(side_effect=apply_brightness),
        )
        sleep = Mock()
        service = app.DeskCtrlService(
            MonitorManager(backend, sleep=sleep),
            Mock(can_restore_default=Mock(return_value=True), has_default_snapshot=Mock(return_value=False)),
            Mock(current_readings=Mock(return_value=())),
        )
        service._execute(MenuAction("refresh_monitors"))
        host = ui_qt.QtTrayHost(self.qt, service)
        flyout = host.flyout
        host.start()
        try:
            host.toggle_flyout()
            self.qt.processEvents()
            geometry = flyout.geometry()
            self.assertTrue(flyout.isVisible())
            self.assertEqual(flyout._sliders[device][0].value(), 40)
            self.assertFalse(flyout._status.isVisible())
            error_text = "Monitor indisponível: SMT22A550"
            for target, error in ((65, ""), (80, error_text)):
                with self.subTest(error=error):
                    backend.write.reset_mock()
                    sleep.reset_mock()
                    loop = QEventLoop()

                    def finish_when_applied():
                        state = service.state
                        if (backend.write.call_count == 2 and not state.applying_brightness
                                and state.status_message == error):
                            loop.quit()

                    host._bridge.state_updated.connect(finish_when_applied, Qt.ConnectionType.QueuedConnection)
                    try:
                        flyout._sliders[device][0].setValue(target)
                        flyout._flush_brightness()
                        QTimer.singleShot(2000, loop, loop.quit)
                        loop.exec()
                    finally:
                        host._bridge.state_updated.disconnect(finish_when_applied)
                    self.assertFalse(service.state.applying_brightness)
                    self.assertEqual(backend.write.call_args_list, [call(1, target)] * 2)
                    sleep.assert_called_once_with(0.1)
                    self.assertEqual(service.state.status_message, error)
                    self.assertEqual(flyout._status.isVisible(), bool(error))
                    if error:
                        self.assertEqual(flyout._status.text(), error)
                    self.assertEqual(flyout._sliders[device][0].value(), 65)
                    self.assertEqual(flyout.geometry(), geometry)
        finally:
            host.stop()
            host.menu.deleteLater()
            flyout.deleteLater()
            host.deleteLater()

    @staticmethod
    def wheel(slider, delta):
        event = QWheelEvent(QPointF(), QPointF(), QPoint(), QPoint(0, delta),
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                            Qt.ScrollPhase.NoScrollPhase, False)
        event.setAccepted(False)
        QApplication.sendEvent(slider, event)
        assert event.isAccepted()

    def wait_for_debounce(self):
        loop = QEventLoop()
        QTimer.singleShot(ui_qt.DEBOUNCE_MS + 60, loop.quit)
        loop.exec()

    def test_drag_flushes_once_and_preserves_local_value(self):
        slider, label = self.flyout._sliders["lg"]
        slider.setSliderDown(True)
        slider.setValue(80)
        slider.setValue(82)
        self.host.refresh_state()
        self.assertEqual((slider.value(), label.text()), (82, "82%"))
        self.service.submit.assert_not_called()
        slider.setSliderDown(False)
        self.service.submit.assert_called_once_with(MenuAction("set_monitor_brightness", 82, "lg"))
        self.wait_for_debounce()
        self.assertEqual(self.service.submit.call_count, 1)

    def test_silent_battery_refresh_keeps_released_slider_until_ddc_finishes(self):
        for write_fails in (False, True):
            with self.subTest(write_fails=write_fails):
                refreshing, finish_refresh = Event(), Event()
                writing, finish_write, settled = Event(), Event(), Event()
                readings = (BATTERIES[1],)
                monitors = MONITORS

                def refresh():
                    refreshing.set()
                    if finish_refresh.wait(3):
                        batteries.current_readings.return_value = readings

                def write(device, value):
                    nonlocal monitors
                    writing.set()
                    if finish_write.wait(3):
                        if write_fails:
                            raise OSError("DDC write failed")
                        monitors = (replace(MONITORS[0], brightness=value - 1), MONITORS[1])

                batteries = Mock(refresh_on_demand=Mock(side_effect=refresh),
                                 current_readings=Mock(return_value=()))
                manager = Mock(list_monitors=Mock(side_effect=lambda: monitors),
                               set_monitor_brightness=Mock(side_effect=write))
                service = app.DeskCtrlService(manager, Mock(can_restore_default=lambda: False), batteries)
                service._execute(MenuAction("refresh_monitors"))
                host = ui_qt.QtTrayHost(self.qt, service)

                def notify():
                    host._bridge.state_updated.emit()
                    if writing.is_set() and not service.state.applying_brightness:
                        settled.set()

                service.on_state_changed = notify
                service.worker.start()
                try:
                    service.submit(MenuAction("refresh_batteries", "silent"))
                    self.assertTrue(refreshing.wait(2))
                    slider, label = host.flyout._sliders["lg"]
                    slider.setSliderDown(True)
                    slider.setValue(82)
                    slider.setSliderDown(False)
                    self.assertIsNone(host.flyout._pending_action)
                    self.assertTrue(service.state.applying_brightness)

                    finish_refresh.set()
                    self.assertTrue(writing.wait(2))
                    self.qt.processEvents()
                    self.assertEqual(service.state.monitors, MONITORS)
                    self.assertEqual([pill.reading for pill in host.flyout._battery_pills], list(readings))
                    self.assertEqual((slider.value(), label.text()), (82, "82%"))

                    finish_write.set()
                    self.assertTrue(settled.wait(2))
                    self.qt.processEvents()
                    final = 74 if write_fails else 81
                    self.assertEqual((slider.value(), label.text()), (final, f"{final}%"))
                    self.assertEqual(service.state.status_message, "DDC write failed" if write_fails else "")
                finally:
                    finish_refresh.set()
                    finish_write.set()
                    service.stop()
                    host.stop()
                    host.flyout.deleteLater()
                    host.menu.deleteLater()
                    host.deleteLater()

    def test_wheel_coalesces_and_clamps(self):
        slider, label = self.flyout._sliders["lg"]
        self.wheel(slider, 120)
        self.wheel(slider, -120)
        self.wheel(slider, 120)
        self.host.refresh_state()
        self.assertEqual(label.text(), "79%")
        self.service.submit.assert_not_called()
        self.wait_for_debounce()
        self.service.submit.assert_called_once_with(MenuAction("set_monitor_brightness", 79, "lg"))
        slider.setValue(98)
        self.wheel(slider, 120)
        self.assertEqual(label.text(), "100%")
        slider.setValue(2)
        self.wheel(slider, -120)
        self.assertEqual(label.text(), "0%")
        self.wait_for_debounce()
        self.assertEqual(self.service.submit.call_args.args, (MenuAction("set_monitor_brightness", 0, "lg"),))

    def test_link_replaces_pending_individual_edit_and_flushes_on_unlink(self):
        first, _ = self.flyout._sliders["lg"]
        second, second_label = self.flyout._sliders["samsung"]
        self.wheel(second, 120)
        self.flyout.link.click()
        self.assertEqual((first.value(), second.value()), (74, 74))
        self.service.submit.assert_called_once_with(MenuAction("set_all_brightness", 74))
        self.assertFalse(self.flyout._brightness_timer.isActive())
        self.wheel(first, -120)
        self.wheel(first, -120)
        self.host.refresh_state()
        self.assertEqual((first.value(), second.value(), second_label.text()), (64, 64, "64%"))
        self.flyout.link.click()
        self.assertEqual(self.service.submit.call_args.args, (MenuAction("set_all_brightness", 64),))
        self.assertFalse(self.flyout._brightness_timer.isActive())
        self.wait_for_debounce()
        self.assertEqual(self.service.submit.call_count, 2)

    def test_link_skips_hardware_when_both_monitors_are_aligned(self):
        aligned = (MONITORS[0], replace(MONITORS[1], brightness=74))
        self.flyout.apply_state(replace(STATE, monitors=aligned))
        self.flyout.link.click()
        self.service.submit.assert_not_called()
        self.flyout.link.click()
        self.wheel(self.flyout._sliders["lg"][0], 120)
        self.wheel(self.flyout._sliders["samsung"][0], 120)
        self.service.submit.reset_mock()
        self.flyout.link.click()
        self.service.submit.assert_called_once_with(MenuAction("set_all_brightness", 79))

    def test_link_unchecks_after_partial_ddc_failure_and_can_resync(self):
        first, _ = self.flyout._sliders["lg"]
        second, _ = self.flyout._sliders["samsung"]
        self.flyout.link.click()
        self.service.submit.assert_called_once_with(MenuAction("set_all_brightness", 74))
        self.flyout.apply_state(replace(STATE, applying_brightness=True))
        self.assertTrue(self.flyout.link.isChecked())
        self.assertEqual((first.value(), second.value()), (74, 74))

        settled = replace(STATE, monitors=(replace(MONITORS[0], brightness=41), MONITORS[1]),
                          status_message="Falha DDC/CI")
        self.flyout.apply_state(settled)
        self.assertFalse(self.flyout.link.isChecked())
        self.assertEqual(self.flyout.link.toolTip(), "Vincular brilho dos monitores")
        self.assertEqual(self.flyout.link.accessibleName(), self.flyout.link.toolTip())
        self.assertEqual((first.value(), second.value()), (41, 56))
        self.assertEqual(self.service.submit.call_count, 1)

        self.flyout.link.click()
        self.assertTrue(self.flyout.link.isChecked())
        self.assertEqual((first.value(), second.value()), (41, 41))
        self.service.submit.assert_called_with(MenuAction("set_all_brightness", 41))
        self.assertEqual(self.service.submit.call_count, 2)

    def test_unlink_keeps_brightness_on_other_monitor_through_worker(self):
        for linked_edit, expected in ((False, 74), (True, 69)):
            with self.subTest(linked_edit=linked_edit):
                values = {monitor.device_name: monitor.brightness for monitor in MONITORS}
                writes = []

                def set_all(value):
                    writes.append(("all", value))
                    values.update(dict.fromkeys(values, value))
                    return values

                def set_one(device, value):
                    writes.append((device, value))
                    values[device] = value

                manager = Mock(
                    set_all_brightness=Mock(side_effect=set_all),
                    set_monitor_brightness=Mock(side_effect=set_one),
                    list_monitors=Mock(side_effect=lambda: tuple(
                        replace(m, brightness=values[m.device_name]) for m in MONITORS
                    )),
                )
                rgb = Mock(can_restore_default=Mock(return_value=True), has_default_snapshot=Mock(return_value=False))
                service = app.DeskCtrlService(manager, rgb, Mock(current_readings=Mock(return_value=())))
                ready, finished = Event(), Event()
                flyout = ui_qt.DeskCtrlFlyout(service.submit)

                def notify():
                    monitors = service.state.monitors
                    if monitors == MONITORS:
                        ready.set()
                    if monitors and monitors[0].brightness == 90:
                        finished.set()

                service.start(notify)
                try:
                    self.assertTrue(ready.wait(2))
                    flyout.apply_state(service.state)
                    first, _ = flyout._sliders["lg"]
                    flyout.link.click()
                    if linked_edit:
                        self.wheel(first, -120)
                    flyout.link.click()
                    first.setValue(90)
                    flyout._flush_brightness()
                    self.assertTrue(finished.wait(2))
                    flyout.apply_state(service.state)
                    self.assertEqual(flyout._sliders["samsung"][0].value(), expected)
                    expected_writes = [("all", 74)]
                    if linked_edit:
                        expected_writes.append(("all", 69))
                    self.assertEqual(writes, expected_writes + [("lg", 90)])
                finally:
                    service.stop()
                    flyout.deleteLater()

    def test_distinct_monitor_edits_are_preserved(self):
        self.wheel(self.flyout._sliders["lg"][0], 120)
        self.wheel(self.flyout._sliders["samsung"][0], -120)
        self.wait_for_debounce()
        self.assertEqual([call.args[0] for call in self.service.submit.call_args_list], [
            MenuAction("set_monitor_brightness", 79, "lg"),
            MenuAction("set_monitor_brightness", 51, "samsung"),
        ])

    def test_missing_rgb_compacts_card_and_disables_controls(self):
        card = self.flyout
        card.adjustSize()
        height = card.height()
        card.apply_state(replace(STATE, rgb_available=False))
        card.adjustSize()
        self.assertEqual(card.width(), 280)
        self.assertLess(card.height(), height)
        self.assertTrue(card._rgb_divider.isHidden() and card._rgb_section.isHidden())
        self.assertTrue(card._status.isHidden())
        self.assertTrue(card.link.isEnabled() and card._refresh_btn.isEnabled())
        controls = [card.mode_button, card.off_button, *card._swatches.values(),
                    *card._rgb_brightness_buttons.values()]
        self.assertFalse(any(button.isEnabled() for button in controls))
        card.apply_state(STATE)
        self.assertFalse(card._rgb_divider.isHidden() or card._rgb_section.isHidden())
        self.assertTrue(all(button.isEnabled() for button in controls))

    def test_rgb_controls_and_status(self):
        swatches = self.flyout.findChildren(QPushButton, "rgbSwatch")
        self.assertEqual([button.toolTip() for button in swatches], [name for name, _ in RGB_PRESETS])
        for button, (_, rgb) in zip(swatches, RGB_PRESETS):
            button.click()
            self.service.submit.assert_called_with(MenuAction("rgb_color", rgb))
        off = self.flyout.off_button
        off.click()
        self.service.submit.assert_called_with(MenuAction("rgb_off"))
        modes = self.flyout.mode_button.menu().actions()
        self.assertEqual([action.text() for action in modes],
                         ["Estático", "Padrão", "Respiração", "Resp. Arco-íris", "Staggered"])
        self.assertTrue(all(action.isCheckable() for action in modes))
        self.assertEqual([action.text() for action in modes if action.isChecked()], ["Padrão"])
        for action, (key, _) in zip(modes, RGB_MODES):
            action.trigger()
            self.service.submit.assert_called_with(MenuAction("rgb_mode", key))
        segments = self.flyout.findChildren(QPushButton, "segBtn")
        self.assertEqual([button.text() for button in segments], ["Mín", "25%", "50%", "75%", "100%"])
        for button, (_, level) in zip(segments, RGB_BRIGHTNESS_LEVELS):
            button.click()
            self.service.submit.assert_called_with(MenuAction("rgb_brightness", level))
        self.flyout.apply_state(replace(STATE, rgb_mode="breathing", rgb_brightness=3,
                                        last_rgb_label="Azul", status_message="Falha DDC/CI"))
        self.assertEqual([b.toolTip() for b in swatches if b.property("selected")], ["Azul"])
        self.assertEqual([a.text() for a in modes if a.isChecked()], ["Respiração"])
        self.assertEqual(self.flyout._status.text(), "Falha DDC/CI")
        self.assertFalse(self.flyout._status.isHidden())
        mode_button = self.flyout.mode_button
        mode_text = mode_button.text()
        self.assertEqual(off.accessibleName(), "Desligar gabinete")
        self.flyout.apply_state(replace(STATE, rgb_mode="breathing", rgb_off=True, rgb_brightness=3))
        self.assertEqual(mode_button.text(), mode_text)
        self.assertFalse(mode_button.isEnabled())
        self.assertEqual(off.text(), "On")
        self.assertEqual(off.accessibleName(), "Ligar gabinete")
        self.assertTrue(off.property("active"))
        off.click()
        self.service.submit.assert_called_with(MenuAction("rgb_on"))
        swatches[-1].click()
        self.service.submit.assert_called_with(MenuAction("rgb_color", RGB_PRESETS[-1][1]))
        self.assertFalse(any(button.property("selected") for button in swatches))
        self.assertEqual([a.text() for a in modes if a.isChecked()], ["Respiração"])
        self.assertEqual([button.text() for button in segments if button.property("selected")], ["25%"])
        self.flyout.apply_state(AppState())
        self.assertFalse(modes[1].isEnabled())
        self.assertFalse(self.flyout.link.isEnabled())
        self.assertTrue(self.flyout.link.isHidden())
        self.assertTrue(self.flyout._status.isHidden())
        labels = [label.text() for label in self.flyout.findChildren(QLabel)]
        self.assertIn("Nenhuma bateria detectada", labels)
        self.assertIn("Nenhum monitor DDC/CI detectado", labels)
        self.flyout.apply_state(AppState(has_rgb_snapshot=True))
        self.assertTrue(modes[1].isEnabled())

    def test_selector_menu_keeps_card_open_after_choice(self):
        self.flyout.show()
        menu = self.flyout.mode_button.menu()
        self.flyout.mode_button.showMenu()
        try:
            self.qt.processEvents()
            self.assertTrue(self.flyout.isVisible())
            self.assertTrue(menu.isVisible())
            pos = menu.actionGeometry(menu.actions()[-1]).center()
            QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=pos)
            self.service.submit.assert_called_once_with(MenuAction("rgb_mode", "staggered"))
            self.assertTrue(self.flyout.isVisible())
            self.assertFalse(menu.isVisible())
        finally:
            menu.close()

    def test_card_layout_fits_in_both_themes_at_full_charge(self):
        batteries = tuple(replace(reading, percent=100, state="charging") for reading in BATTERIES)
        self.flyout.apply_state(replace(STATE, batteries=batteries, rgb_mode="breathing_rainbow"))
        self.flyout.show()
        for dark in (True, False):
            with self.subTest(dark=dark):
                self.flyout.apply_theme(dark)
                self.flyout.adjustSize()
                self.qt.processEvents()
                self.assertEqual(self.flyout.width(), 280)
                self.assertLessEqual(self.flyout.minimumSizeHint().width(), 280)
                for pill in self.flyout.findChildren(ui_qt.BatteryPill):
                    label = pill.findChild(ui_qt._ElidedLabel)
                    self.assertGreaterEqual(label.width(), label.fontMetrics().horizontalAdvance(label.text()))
                segments = self.flyout.findChildren(QPushButton, "segBtn")
                self.assertLessEqual(max(b.width() for b in segments) - min(b.width() for b in segments), 1)

    def test_charge_timer_running_only_when_visible_and_charging(self):
        timer = self.flyout._charge_timer
        self.assertEqual(timer.interval(), 33)
        self.assertFalse(timer.isSingleShot())
        self.assertFalse(timer.isActive())
        self.flyout.show()
        self.assertTrue(timer.isActive())
        pill = next(p for p in self.flyout.findChildren(ui_qt.BatteryPill) if p.reading.state == "charging")
        initial = pill.grab().toImage()
        pill.set_charge_phase(0.5)
        self.assertNotEqual(pill.grab().toImage(), initial)
        self.flyout.hide()
        self.assertFalse(timer.isActive())
        self.flyout.show()
        self.assertTrue(timer.isActive())
        self.flyout.apply_state(replace(STATE, batteries=(BATTERIES[0],)))
        self.assertFalse(timer.isActive())
        unknown = replace(BATTERIES[1], percent=None)
        self.flyout.apply_state(replace(STATE, batteries=(unknown,)))
        self.assertTrue(timer.isActive())
        unknown_pill = self.flyout._charging_pills[0]
        self.assertFalse(unknown_pill.grab().isNull())
        self.assertIn("⚡", unknown_pill.findChild(QLabel, "batteryValue").text())

    def test_standby_percent_and_fit_in_both_themes(self):
        standby = replace(BATTERIES[2], percent=82)
        self.flyout.apply_state(replace(STATE, batteries=(standby,)))
        pill, = self.flyout._battery_pills
        self.assertTrue(pill.property("standby"))
        self.assertEqual(pill.findChild(QLabel, "batteryValue").text(), "82% zZ")
        self.assertEqual(pill.toolTip(), "Aula F75: 82% (Standby)")
        standby = replace(standby, percent=100)
        self.flyout.apply_state(replace(STATE, batteries=(BATTERIES[0], BATTERIES[1], standby, BATTERIES[3])))
        self.flyout.show()
        pill = self.flyout._battery_pills[2]
        for dark, secondary in ((True, "#a1a1aa"), (False, "#52525b")):
            with self.subTest(dark=dark):
                self.flyout.apply_theme(dark)
                self.flyout.adjustSize()
                self.qt.processEvents()
                label = pill.findChild(ui_qt._ElidedLabel)
                self.assertEqual(self.flyout.width(), 280)
                self.assertEqual(label.text(), "Aula F75")
                self.assertGreaterEqual(label.width(), label.fontMetrics().horizontalAdvance(label.text()))
                value = pill.findChild(QLabel, "batteryValue")
                self.assertEqual(value.text(), "100% zZ")
                self.assertEqual(value.palette().color(value.foregroundRole()).name(), secondary)

    def test_open_refresh_timer_and_busy_guard(self):
        timer = self.flyout._open_refresh_timer
        self.assertIn(timer.interval(), range(3000, 4001))
        self.assertFalse(timer.isSingleShot())
        self.assertFalse(timer.isActive())
        timer.timeout.emit()
        self.service.submit.assert_not_called()
        self.flyout.show()
        self.assertTrue(timer.isActive())
        refresh = self.flyout._refresh_btn
        idle_glyph = refresh.text()
        timer.timeout.emit()
        self.service.submit.assert_called_once_with(MenuAction("refresh_batteries", "silent"))
        pills = self.flyout._battery_pills.copy()
        self.flyout.apply_state(STATE)
        self.assertEqual(refresh.text(), idle_glyph)
        self.assertEqual(self.flyout._battery_pills, pills)
        self.flyout.apply_state(replace(STATE, refreshing_batteries=True))
        timer.timeout.emit()
        self.assertEqual(self.service.submit.call_count, 1)
        self.flyout.apply_state(STATE)
        with patch.object(timer, "start", wraps=timer.start) as start:
            refresh.click()
            start.assert_called_once_with()
        self.service.submit.assert_called_with(MenuAction("refresh_batteries"))
        self.wheel(self.flyout._sliders["lg"][0], 120)
        self.flyout.hide()
        self.assertFalse(any(t.isActive() for t in self.flyout.findChildren(QTimer)))
        calls = self.service.submit.call_count
        timer.timeout.emit()
        self.assertEqual(self.service.submit.call_count, calls)

    def test_busy_refresh_feedback(self):
        refresh = self.flyout._refresh_btn
        self.flyout.apply_state(replace(STATE, refreshing_batteries=True))
        self.assertTrue(refresh.property("busy"))
        self.assertEqual(refresh.text(), "…")
        self.assertEqual(refresh.toolTip(), "Atualizando baterias...")
        self.assertFalse(refresh.isEnabled())
        refresh.click()
        self.service.submit.assert_not_called()
        self.flyout.apply_state(STATE)
        self.assertFalse(refresh.property("busy"))
        self.assertEqual(refresh.text(), "↻")
        self.assertEqual(refresh.toolTip(), "Atualizar baterias")
        self.assertTrue(refresh.isEnabled())

    def test_native_menu_and_exit(self):
        self.assertIs(self.host.tray.contextMenu(), self.host.menu)
        actions = self.host.menu.actions()
        self.assertEqual([a.text() for a in actions],
                         ["Atualizar monitores", "Atualizar baterias", "Tema automático (Windows)",
                          "Iniciar com o Windows", "", "Sair"])
        self.assertTrue(actions[4].isSeparator())
        actions[0].trigger()
        self.service.submit.assert_called_with(MenuAction("refresh_monitors"))
        actions[1].trigger()
        self.service.submit.assert_called_with(MenuAction("refresh_batteries"))
        with patch.object(self.host.tray, "show"), patch.object(self.qt, "quit") as quit_app:
            self.host.start()
            actions[5].trigger()
        quit_app.assert_called_once()
        self.service.stop.assert_called_once()
        self.assertFalse(self.host.tray.isVisible())

    def test_app_icon_in_all_qt_surfaces_and_missing_file_fallback(self):
        self.service.state = replace(STATE, batteries=())
        with patch.object(ui_qt, "detect_windows_taskbar_dark_theme", return_value=True) as dark:
            self.host.use_auto_theme()
            icon = self.host.tray.icon()
            sizes = [QSize(n, n) for n in (16, 24, 32, 48)]
            self.assertCountEqual(icon.availableSizes(), sizes)
            for size in sizes:
                pixmap = icon.pixmap(size, 1.0)
                self.assertEqual(pixmap.size(), size)
                self.assertEqual(pixmap.devicePixelRatio(), 1.0)
                self.assertEqual(pixmap.toImage(), ui_qt.render_icon_image(size.width()).convertToFormat(
                    pixmap.toImage().format()))
            dark.return_value = False
            self.host.toggle_theme()
            light = self.host.tray.icon()
            self.assertEqual(sorted(s.width() for s in light.availableSizes()), [16, 24, 32, 48])
            self.assertEqual(light.pixmap(32).toImage(), ui_qt.create_tray_icon(False).pixmap(32).toImage())
            for window in (self.qt, self.flyout):
                self.assertCountEqual(window.windowIcon().availableSizes(), [QSize(n, n) for n in ICO_SIZES])
                self.assertEqual(window.windowIcon().pixmap(32).toImage(), icon.pixmap(32).toImage())
        with TemporaryDirectory() as directory:
            fallback = ui_qt.load_app_icon(True, Path(directory) / "missing.ico")
            self.assertEqual(fallback.pixmap(32).toImage(), ui_qt.create_tray_icon(True).pixmap(32).toImage())

    def test_refresh_tray_only_on_battery_or_taskbar_change(self):
        timers = self.host.findChildren(QTimer) + self.flyout.findChildren(QTimer)
        neutral = self.qt.windowIcon().cacheKey()
        with (
            patch.object(ui_qt, "detect_windows_taskbar_dark_theme", return_value=True) as dark,
            patch.object(self.host.tray, "setIcon", wraps=self.host.tray.setIcon) as update,
        ):
            for reading, state in (
                (BATTERIES[3], "normal"), (BATTERIES[1], "charging"),
                (BATTERIES[0], "low"), (replace(BATTERIES[0], percent=15), "critical"),
            ):
                self.service.state = replace(STATE, batteries=(reading,))
                self.host.refresh_state()
                self.host.refresh_state()
                update.assert_called_once()
                update.reset_mock()
                expected = ui_qt.create_tray_icon(True, state)
                self.assertEqual(self.host.tray.icon().pixmap(16).toImage(), expected.pixmap(16).toImage())
                self.assertEqual(self.qt.windowIcon().cacheKey(), neutral)
                self.assertEqual(self.flyout.windowIcon().cacheKey(), neutral)
            dark.return_value = False
            self.host.refresh_state()
            update.assert_called_once()
            expected = ui_qt.create_tray_icon(False, "critical")
            self.assertEqual(self.host.tray.icon().pixmap(16).toImage(), expected.pixmap(16).toImage())
        self.assertCountEqual(self.host.findChildren(QTimer) + self.flyout.findChildren(QTimer), timers)

    def test_startup_menu_syncs_checks_and_recovers_from_denied_write(self):
        action = self.host._startup_action
        self.startup_reader.assert_called_once_with()
        self.assertTrue(action.isCheckable())
        self.assertFalse(action.isChecked())
        self.startup_reader.return_value = True
        self.host.menu.aboutToShow.emit()
        self.assertTrue(action.isChecked())
        self.startup_writer.assert_not_called()

        def write(enabled):
            self.startup_reader.return_value = enabled

        self.startup_writer.side_effect = write
        action.trigger()
        self.startup_writer.assert_called_with(False)
        self.assertFalse(action.isChecked())
        action.trigger()
        self.startup_writer.assert_called_with(True)
        self.assertTrue(action.isChecked())

        error = PermissionError("Acesso negado")
        self.startup_writer.side_effect = error
        action.trigger()
        self.service.report_error.assert_called_once_with(error)
        self.assertTrue(action.isChecked())
        self.assertTrue(self.flyout.isVisible())

    def test_local_socket_reopens_and_raises_existing_flyout(self):
        name = f"desk_ctrl_test_{uuid4().hex}"
        host = ui_qt.QtTrayHost(self.qt, self.service, startup_reader=self.startup_reader,
                                instance_server_name=name)
        self.addCleanup(host.deleteLater)
        self.addCleanup(host.flyout.deleteLater)
        self.addCleanup(host.stop)
        self.assertTrue(host._instance_server.isListening())
        self.assertFalse(host.flyout.isVisible())
        self.assertEqual(host.findChildren(QTimer), [])

        def wait_for(predicate):
            for _ in range(300):
                if predicate():
                    return
                QTest.qWait(10)
            self.assertTrue(predicate())

        def notify():
            script = ("import sys\n"
                      "sys.path.insert(0, 'src')\n"
                      "from desk_ctrl.ui_qt import notify_existing_instance\n"
                      "sys.exit(not notify_existing_instance(sys.argv[1]))\n")
            with subprocess.Popen([sys.executable, "-B", "-c", script, name],
                                  cwd=Path(__file__).resolve().parents[1]) as client:
                # Windows completes the pipe write while the server processes events.
                wait_for(lambda: client.poll() is not None)
                self.assertEqual(client.returncode, 0)

        with patch.object(host.flyout, "activateWindow", wraps=host.flyout.activateWindow) as activate:
            notify()
            wait_for(host.flyout.isVisible)
            activate.assert_called_once_with()
            notify()
            wait_for(lambda: activate.call_count == 2)
            self.assertTrue(host.flyout.isVisible())
        self.service.submit.assert_called_once_with(MenuAction("refresh_batteries"))
        host.stop()
        self.assertFalse(host._instance_server.isListening())
        self.assertFalse(host.flyout.isVisible())
        self.assertFalse(ui_qt.notify_existing_instance(name, timeout_ms=30))

    def test_theme_button_and_windows_auto_theme(self):
        button = self.flyout._theme_btn
        auto = self.host._auto_theme_action
        scheme_changed = self.qt.styleHints().colorSchemeChanged
        with (
            patch.object(ui_qt, "detect_windows_dark_theme", return_value=True) as detect,
            patch.object(ui_qt, "detect_windows_taskbar_dark_theme", return_value=True),
        ):
            scheme_changed.emit(Qt.ColorScheme.Dark)
            self.assertTrue(auto.isCheckable())
            self.assertTrue(auto.isChecked())
            self.assertEqual(button.text(), "☀\ufe0e")
            self.assertEqual(button.toolTip(), "Usar tema claro")
            self.assertEqual(button.accessibleName(), button.toolTip())
            dark_icon_key = self.host.tray.icon().cacheKey()
            button.click()
            self.assertFalse(self.flyout._dark)
            self.assertFalse(auto.isChecked())
            self.assertEqual(button.text(), "☾")
            self.assertEqual(button.toolTip(), "Usar tema escuro")
            self.assertEqual(button.accessibleName(), button.toolTip())
            self.assertEqual(self.host.tray.icon().cacheKey(), dark_icon_key)
            scheme_changed.emit(Qt.ColorScheme.Dark)
            self.assertEqual(self.host.tray.icon().cacheKey(), dark_icon_key)
            self.assertFalse(self.flyout._dark)
            auto.trigger()
            self.assertTrue(auto.isChecked())
            self.assertTrue(self.flyout._dark)
            self.assertEqual(self.host.tray.icon().cacheKey(), dark_icon_key)
            detect.return_value = False
            scheme_changed.emit(Qt.ColorScheme.Light)
            self.assertFalse(self.flyout._dark)
            self.assertTrue(auto.isChecked())

    def test_standalone_theme_button(self):
        flyout = ui_qt.DeskCtrlFlyout(Mock())
        self.addCleanup(flyout.deleteLater)
        flyout._theme_btn.click()
        self.assertFalse(flyout._dark)
        flyout._theme_btn.click()
        self.assertTrue(flyout._dark)

    def test_toggle_debounce_and_on_demand_refresh(self):
        trigger = QSystemTrayIcon.ActivationReason.Trigger
        with patch.object(ui_qt, "monotonic", return_value=10) as clock:
            self.host.tray.activated.emit(trigger)
            self.assertTrue(self.flyout.isVisible())
            self.host.tray.activated.emit(trigger)
            self.assertFalse(self.flyout.isVisible())
            clock.return_value = 10.24
            self.host.tray.activated.emit(trigger)
            self.assertFalse(self.flyout.isVisible())
            clock.return_value = 10.26
            self.host.tray.activated.emit(trigger)
            self.assertTrue(self.flyout.isVisible())
            self.service.submit.assert_called_once_with(MenuAction("refresh_batteries"))
            self.flyout.hide()
            clock.return_value = 13
            self.host.tray.activated.emit(trigger)
            self.assertEqual(self.service.submit.call_count, 2)
        timers = self.flyout.findChildren(QTimer) + self.host.findChildren(QTimer)
        self.assertCountEqual(timers, [
            self.flyout._brightness_timer, self.flyout._charge_timer, self.flyout._open_refresh_timer,
        ])
        self.assertTrue(self.flyout._brightness_timer.isSingleShot())
        self.assertFalse(self.flyout._brightness_timer.isActive())

    def test_worker_callback_updates_tooltip_on_qt_thread(self):
        updated = replace(STATE, last_rgb_label="Azul")
        applied_on = []
        with patch.object(self.host.tray, "show"), patch.object(
            self.flyout, "apply_state", side_effect=lambda state: applied_on.append(QThread.currentThread())
        ):
            self.host.start()
            self.service.state = updated
            notify = self.service.start.call_args.args[0]
            worker = Thread(target=notify)
            worker.start()
            worker.join()
            self.assertEqual(applied_on, [])
            self.qt.processEvents()
            self.assertEqual(applied_on, [self.qt.thread()])
            self.assertEqual(self.host.tray.toolTip(), build_tooltip(updated))


class TestLazyQt(unittest.TestCase):
    def test_help_and_diagnostics_do_not_import_qt(self):
        script = """
import sys
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import Mock, patch

class BlockQt:
    def find_spec(self, name, *args):
        if name.startswith("PySide6") or name == "desk_ctrl.ui_qt":
            raise AssertionError("Unexpected Qt import: " + name)

sys.meta_path.insert(0, BlockQt())
sys.path.insert(0, "src")
from desk_ctrl.app import main

output = StringIO()
with redirect_stdout(output):
    try:
        main(["--help"])
    except SystemExit as error:
        assert error.code == 0
    assert "--legacy-tray" not in output.getvalue()  # a bandeja antiga deixou de ser oferecida
    with patch("desk_ctrl.app.MonitorManager") as monitors:
        monitors.return_value.list_monitors.return_value = ()
        assert main(["--list-monitors"]) == 0
    with patch("desk_ctrl.app.BatteryManager") as manager:
        manager.return_value = Mock(
            mchose_reader=Mock(**{"read_battery.return_value": None}),
            aula_reader=Mock(**{"read_battery.return_value": None}),
            xenta_monitor=Mock(**{"probe.return_value": None}),
            bt_reader=Mock(**{"list_connected.return_value": []}),
        )
        assert main(["--probe-batteries"]) == 0
    with patch("desk_ctrl.app.RgbController") as rgb:
        rgb.return_value.probe.return_value = {}
        assert main(["--probe-rgb"]) == 0
"""
        result = subprocess.run([sys.executable, "-B", "-c", script], capture_output=True, text=True,
                                cwd=Path(__file__).resolve().parents[1], timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_cli_rejects_removed_legacy_flag_and_opens_unified_by_default(self):
        with self.assertRaises(SystemExit) as raised, patch("sys.stderr"):
            app.main(["--legacy-tray"])
        self.assertEqual(raised.exception.code, 2)
        with patch("desk_ctrl.unified.run_unified", return_value=0) as run:
            self.assertEqual(app.main([]), 0)
            run.assert_called_once_with()

    def test_tray_default_explicit_legacy_and_import_fallback(self):
        calls = Mock()
        kernel = calls.kernel
        set_id = calls.shell.SetCurrentProcessExplicitAppUserModelID
        kernel.CreateMutexW.return_value = 1
        with (
            patch.object(app.ct, "WinDLL", side_effect=[kernel, calls.shell] * 3),
            patch.object(app.ct, "get_last_error", return_value=0),
            patch.object(app, "DeskCtrlService") as service,
            patch.object(app, "Tray") as legacy,
            patch.object(ui_qt, "run_qt_tray", return_value=23) as qt,
        ):
            calls.attach_mock(qt, "qt")
            calls.attach_mock(legacy, "legacy")
            legacy.return_value.run.return_value = 24
            self.assertEqual(app.run_tray(), 23)
            qt.assert_called_once_with(service.return_value)
            legacy.assert_not_called()
            self.assertEqual(app.run_tray(legacy=True), 24)
            with patch.dict(sys.modules, {"desk_ctrl.ui_qt": None}):
                self.assertEqual(app.run_tray(), 24)
            self.assertEqual(legacy.call_count, 2)
            self.assertEqual(qt.call_count, 1)
            self.assertEqual(kernel.CloseHandle.call_count, 3)
            self.assertEqual(set_id.call_args_list, [call("DeskCtrl.Tray")] * 3)
            startup_calls = [entry[0] for entry in calls.mock_calls if entry[0] in
                             ("kernel.CreateMutexW", "shell.SetCurrentProcessExplicitAppUserModelID",
                              "qt", "legacy")]
            for offset, host in enumerate(("qt", "legacy", "legacy")):
                self.assertEqual(startup_calls[3 * offset:3 * offset + 3], [
                    "kernel.CreateMutexW", "shell.SetCurrentProcessExplicitAppUserModelID", host,
                ])

    def test_missing_app_id_api_does_not_prevent_tray_start(self):
        kernel = Mock()
        kernel.CreateMutexW.return_value = 1
        for shell in (object(), OSError("shell32 unavailable")):
            with (
                self.subTest(shell=shell),
                patch.object(app.ct, "WinDLL", side_effect=[kernel, shell]),
                patch.object(app.ct, "get_last_error", return_value=0),
                patch.object(app, "DeskCtrlService"),
                patch.object(ui_qt, "run_qt_tray", return_value=23) as qt,
            ):
                self.assertEqual(app.run_tray(), 23)
                qt.assert_called_once()

    def test_duplicate_instance_notifies_qt_and_skips_service_and_tray_creation(self):
        kernel = Mock()
        kernel.CreateMutexW.return_value = 1
        with (
            patch.object(app.ct, "WinDLL", return_value=kernel) as dll,
            patch.object(app.ct, "get_last_error", return_value=183),
            patch.object(ui_qt, "notify_existing_instance") as notify,
            patch.object(ui_qt, "QtTrayHost") as host,
            patch.object(app, "DeskCtrlService") as service,
            patch.object(app, "Tray") as tray,
        ):
            self.assertEqual(app.run_tray(), 0)
            notify.assert_called_once_with()
            self.assertEqual(app.run_tray(legacy=True), 0)
            with patch.dict(sys.modules, {"desk_ctrl.ui_qt": None}):
                self.assertEqual(app.run_tray(), 0)
            notify.assert_called_once_with()
        self.assertEqual(dll.call_args_list, [call("kernel32", use_last_error=True)] * 3)
        self.assertEqual(kernel.CreateMutexW.call_args_list,
                         [call(None, False, r"Local\desk_ctrl_single_instance")] * 3)
        self.assertEqual(kernel.CloseHandle.call_args_list, [call(1)] * 3)
        host.assert_not_called()
        service.assert_not_called()
        tray.assert_not_called()


if __name__ == "__main__":
    unittest.main()
