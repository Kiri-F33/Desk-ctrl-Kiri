"""Exercise the Qt tray offscreen with synthetic device state."""

from dataclasses import replace
import os
from pathlib import Path
import subprocess
import sys
from threading import Event
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QObject, QEventLoop, QPoint, QPointF, QRect, QSize, QTimer, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QPushButton

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import call
from desk_ctrl.monitors_ddcci import MonitorManager
from desk_ctrl import app, ui_qt
from desk_ctrl.battery_common import BatteryReading, format_battery_label
from desk_ctrl.monitors_ddcci import MonitorInfo
from desk_ctrl.rgb_ms_argb import RGB_BRIGHTNESS_LEVELS, RGB_MODES
from desk_ctrl.tray import AppState, MenuAction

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


class PanelHost(QObject):
    """O mínimo em volta do painel: estado do serviço -> painel, na thread da interface."""

    def __init__(self, app, service):
        super().__init__()
        self.service = service
        self.flyout = ui_qt.DeskCtrlFlyout(service.submit)
        self._bridge = ui_qt._StateBridge(self)
        self._bridge.state_updated.connect(self.refresh_state, Qt.ConnectionType.QueuedConnection)
        self._started = False
        self.refresh_state()

    def refresh_state(self):
        self.flyout.apply_state(self.service.state)

    def start(self):
        self._started = True
        self.service.start(self._bridge.state_updated.emit)

    def toggle_flyout(self):
        self.flyout.setVisible(not self.flyout.isVisible())

    def stop(self):
        self.flyout.hide()
        if self._started:
            self._started = False
            self.service.stop()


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
        self.host = PanelHost(self.qt, self.service)
        self.flyout = self.host.flyout
        self.addCleanup(self.dispose)

    def dispose(self):
        self.host.stop()
        self.flyout.deleteLater()
        self.host.deleteLater()

    def test_sections_and_battery_pills(self):
        self.assertEqual((self.flyout.minimumWidth(), self.flyout.maximumWidth()), (ui_qt.CARD_WIDTH, ui_qt.CARD_WIDTH))
        self.flyout.ensurePolished()
        self.flyout.adjustSize()
        self.assertLessEqual(self.flyout.minimumSizeHint().width(), ui_qt.CARD_WIDTH)
        flags = self.flyout.windowFlags()
        self.assertEqual(self.flyout.windowType(), Qt.WindowType.Tool)
        self.assertTrue(flags & Qt.WindowType.FramelessWindowHint)
        self.assertTrue(flags & Qt.WindowType.NoDropShadowWindowHint)
        self.assertTrue(flags & Qt.WindowType.WindowStaysOnTopHint)
        self.assertTrue(self.flyout.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground))
        pills = self.flyout.findChildren(QFrame, "batteryPill")
        self.assertEqual(len(pills), 4)
        self.assertEqual([p.property("lowBattery") for p in pills], [True, False, False, False])
        self.assertEqual([p.toolTip().splitlines()[0] for p in pills], [format_battery_label(r) for r in BATTERIES])
        self.assertEqual([[label.text() for label in p.findChildren(QLabel)] for p in pills],
                         [["V9 Pro", "20%"], ["X11", "20%"], ["Aula F75", "—"], ["GM2 pro", "100% ✓"]])
        for pill, reading in zip(pills, BATTERIES):
            self.assertIsInstance(pill, ui_qt.BatteryPill)
            icon = pill.findChild(ui_qt._DeviceIcon)
            self.assertEqual(icon.size(), QSize(15, 16))
            self.assertEqual(icon.charging, reading.state == "charging")
            self.assertEqual(icon.source, reading.source)
        self.assertEqual(ui_qt.short_battery_name(replace(BATTERIES[0], name="Periférico comprido")),
                         "Periférico…")
        self.flyout._refresh_btn.click()
        self.assertEqual([c.args[0].kind for c in self.service.submit.call_args_list],
                         ["refresh_batteries", "refresh_monitors", "rgb_check"])
        self.assertEqual(len(self.flyout.findChildren(ui_qt.WheelSlider)), 3)  # 2 monitores e o de todos
        self.assertTrue(self.flyout.link.isEnabled())

    def test_buttons_do_not_take_focus(self):
        buttons = self.flyout.findChildren(QPushButton)
        self.assertEqual(len(buttons), 15)  # 4 a mais: zonas do Ambilight
        for button in buttons:
            with self.subTest(button=button.accessibleName()):
                self.assertEqual(button.focusPolicy(), Qt.FocusPolicy.NoFocus)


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
        # o primeiro valor sai na hora; o último, ao soltar, sem esperar o intervalo
        self.service.submit.assert_called_once_with(MenuAction("set_monitor_brightness", 80, "lg"))
        slider.setSliderDown(False)
        self.service.submit.assert_called_with(MenuAction("set_monitor_brightness", 82, "lg"))
        self.wait_for_debounce()
        self.assertEqual(self.service.submit.call_count, 2)

    def test_interval_sends_while_moving_instead_of_waiting_for_a_pause(self):
        slider, _ = self.flyout._sliders["lg"]
        self.flyout._brightness_timer.setInterval(60)
        loop, values = QEventLoop(), iter(range(1, 41))
        timer = QTimer(interval=10)

        def move():
            value = next(values, None)
            loop.quit() if value is None else slider.setValue(value)

        timer.timeout.connect(move)
        timer.start()
        loop.exec()  # uns 400 ms sem nunca parar mais que 10 ms
        sent = [c.args[0].value for c in self.service.submit.call_args_list]
        self.assertEqual(sent[0], 1)
        self.assertTrue(4 <= len(sent) <= 12, sent)
        self.wait_for_debounce()
        self.assertEqual(self.service.submit.call_args.args[0].value, 40)

    def test_wheel_works_on_the_whole_row_and_adds_small_turns(self):
        slider, label = self.flyout._sliders["lg"]
        row = self.flyout._monitor_rows[0][0]
        self.wheel(row, 120)
        self.assertEqual(slider.value(), 79)
        for _ in range(3):
            self.wheel(row, 30)
        self.assertEqual(slider.value(), 79)  # roda livre: ainda não deu um dente
        self.wheel(row, 30)
        self.assertEqual(label.text(), "84%")
        self.wheel(row, -240)
        self.assertEqual(slider.value(), 74)

    def test_sdr_control_appears_only_with_hdr_on(self):
        self.assertEqual(self.flyout._sdr_rows, {})
        hdr = (replace(MONITORS[0], sdr=40), MONITORS[1])
        self.flyout.apply_state(replace(STATE, monitors=hdr))
        row = self.flyout._sdr_rows["lg"]
        self.assertEqual((row.slider.value(), row.percent.text()), (40, "40%"))
        self.service.submit.reset_mock()
        self.flyout.link.click()  # vincular junta os brilhos, não o SDR
        self.assertFalse(row.isHidden())
        self.service.submit.reset_mock()
        self.flyout._brightness_timer.stop()
        self.wheel(row, 120)
        self.service.submit.assert_called_once_with(MenuAction("set_sdr", 45, "lg"))
        self.assertFalse(self.flyout._monitor_rows[0][0].isHidden())

    def test_linked_wheel_moves_the_sdr_of_every_hdr_monitor(self):
        both = tuple(replace(m, sdr=30, brightness=74) for m in MONITORS)
        self.flyout.apply_state(replace(STATE, monitors=both))
        self.flyout.link.click()
        self.flyout._brightness_timer.stop()
        self.service.submit.reset_mock()
        self.wheel(self.flyout._sdr_rows["lg"], 120)
        self.assertEqual([c.args[0] for c in self.service.submit.call_args_list],
                         [MenuAction("set_sdr", 35, "lg"), MenuAction("set_sdr", 35, "samsung")])
        self.assertEqual(self.flyout._sdr_rows["samsung"].slider.value(), 35)
        self.flyout.link.click()
        self.flyout.apply_state(STATE)
        self.assertEqual(self.flyout._sdr_rows, {})

    def test_wheel_coalesces_and_clamps(self):
        slider, label = self.flyout._sliders["lg"]
        self.wheel(slider, 120)
        self.wheel(slider, -120)
        self.wheel(slider, 120)
        self.host.refresh_state()
        self.assertEqual(label.text(), "79%")
        self.assertEqual(self.service.submit.call_count, 1)
        self.wait_for_debounce()
        self.assertEqual(self.service.submit.call_count, 2)
        self.service.submit.assert_called_with(MenuAction("set_monitor_brightness", 79, "lg"))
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
        self.assertEqual([c.args[0] for c in self.service.submit.call_args_list],
                         [MenuAction("set_monitor_brightness", 61, "samsung"),
                          MenuAction("set_all_brightness", 74)])
        self.wheel(first, -120)
        self.wheel(first, -120)
        self.host.refresh_state()
        self.assertEqual((first.value(), second.value(), second_label.text()), (64, 64, "64%"))
        self.flyout.link.click()
        self.assertEqual(self.service.submit.call_args.args, (MenuAction("set_all_brightness", 64),))
        self.wait_for_debounce()
        self.assertEqual(self.service.submit.call_count, 3)

    def test_panel_keeps_its_size_when_linking_or_changing_devices(self):
        size = self.flyout.fitted_size()
        self.flyout.link.click()
        self.assertEqual(self.flyout.fitted_size(), size)
        for count in range(5):
            self.flyout.apply_state(replace(STATE, batteries=BATTERIES[:count]))
            self.assertEqual(self.flyout.fitted_size(), size, count)

    def test_linked_monitors_become_one_control_in_the_same_space(self):
        self.flyout.show()
        QApplication.processEvents()
        blocks = [block for block, *_ in self.flyout._monitor_rows]
        height = self.flyout._monitor_pages.height()
        self.flyout.link.click()
        QApplication.processEvents()
        group = self.flyout._group
        self.assertTrue(group.isVisible())
        self.assertFalse(any(block.isVisible() for block in blocks))
        self.assertEqual(self.flyout._monitor_pages.height(), height)
        self.assertEqual((group.slider.value(), group.percent.text()), (74, "74%"))
        self.flyout._brightness_timer.stop()
        self.service.submit.reset_mock()
        self.wheel(group, -120)
        self.service.submit.assert_called_once_with(MenuAction("set_all_brightness", 69))
        self.assertEqual([s.value() for s, _ in self.flyout._sliders.values()], [69, 69])
        self.flyout.link.click()
        QApplication.processEvents()
        self.assertFalse(group.isVisible())
        self.assertTrue(all(block.isVisible() for block in blocks))

    def test_dragging_the_linked_control_is_not_interrupted(self):
        self.flyout.link.click()
        self.flyout._group.slider.setSliderDown(True)
        self.assertTrue(self.flyout._editing())

    def test_linked_sdr_works_when_only_the_second_monitor_has_hdr(self):
        self.flyout.apply_state(replace(STATE, monitors=(MONITORS[0], replace(MONITORS[1], sdr=60))))
        self.flyout.link.click()
        self.assertEqual(self.flyout._group_sdr.slider.value(), 60)
        self.flyout._brightness_timer.stop()
        self.service.submit.reset_mock()
        self.wheel(self.flyout._group_sdr, 120)
        self.service.submit.assert_called_once_with(MenuAction("set_sdr", 65, "samsung"))

    def test_two_devices_use_a_full_row_each(self):
        self.flyout.apply_state(replace(STATE, batteries=BATTERIES[:2]))
        grid = self.flyout._battery_grid
        self.assertEqual([grid.getItemPosition(i) for i in range(grid.count())],
                         [(0, 0, 1, 2), (1, 0, 1, 2)])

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
                    # com a fila cheia, o 74 pode ser pulado: o 69 já veio por cima
                    wanted = expected_writes + [("lg", 90)]
                    self.assertIn(writes, (wanted, wanted[-2:]))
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
        self.assertEqual(card.width(), ui_qt.CARD_WIDTH)
        self.assertLess(card.height(), height)
        self.assertTrue(card._rgb_section.isHidden())
        self.assertTrue(card._status.isHidden())
        self.assertTrue(card.link.isEnabled() and card._refresh_btn.isEnabled())
        controls = [card.mode_button, card.off_button, card.color_bar,
                    *card._rgb_brightness_buttons.values()]
        self.assertFalse(any(button.isEnabled() for button in controls))
        card.apply_state(STATE)
        self.assertFalse(card._rgb_section.isHidden())
        self.assertTrue(all(button.isEnabled() for button in controls))

    def test_closing_mid_drag_does_not_freeze_the_color_bar(self):
        bar = self.flyout.color_bar
        self.flyout.show()
        bar.resize(254, 22)
        QTest.mousePress(bar, Qt.MouseButton.LeftButton, pos=QPoint(34, 11))
        self.assertTrue(bar._dragging)
        self.flyout.hide()  # Esc ou clique fora, com o botão ainda apertado
        self.assertFalse(bar._dragging)
        self.assertEqual(self.service.submit.call_args.args[0].kind, "rgb_color")
        bar.show_color((0, 0, 255))  # as cores seguintes voltam a aparecer
        self.assertEqual(QColor(*bar.color_at(bar._place)).hue(), 240)

    def test_rgb_controls_and_status(self):
        bar = self.flyout.color_bar
        bar.resize(254, 22)
        for x, rgb in ((2, (255, 255, 255)), (34, (255, 0, 0))):  # 22 px de bolinha nas pontas
            QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=QPoint(x, 11))
            color = self.service.submit.call_args.args[0].value
            self.assertLess(max(abs(a - b) for a, b in zip(color, rgb)), 20)
        bar.show_color((0, 0, 255))
        self.assertEqual(QColor(*bar.color_at(bar._place)).hue(), 240)
        self.assertTrue(self.flyout.rival_button.isHidden())
        self.flyout.apply_state(replace(STATE, rgb_blocked=True))
        self.assertFalse(self.flyout.rival_button.isHidden())
        self.flyout.rival_button.click()
        self.service.submit.assert_called_with(MenuAction("rgb_take_over"))
        self.flyout.apply_state(STATE)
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
        self.assertIsNotNone(bar._place)
        self.assertEqual([a.text() for a in modes if a.isChecked()], ["Respiração"])
        self.assertEqual(self.flyout._status.text(), "Falha DDC/CI")
        self.assertFalse(self.flyout._status.isHidden())
        mode_button = self.flyout.mode_button
        mode_text = mode_button.text()
        self.assertEqual(off.accessibleName(), "Desligar gabinete")
        self.flyout.apply_state(replace(STATE, rgb_mode="breathing", rgb_off=True, rgb_brightness=3))
        self.assertEqual(mode_button.text(), mode_text)
        self.assertFalse(mode_button.isEnabled())
        self.assertEqual(off.text(), "Ligar")
        self.assertEqual(off.accessibleName(), "Ligar gabinete")
        self.assertTrue(off.property("active"))
        off.click()
        self.service.submit.assert_called_with(MenuAction("rgb_on"))
        self.assertIsNone(bar._place)
        self.assertEqual([a.text() for a in modes if a.isChecked()], ["Respiração"])
        self.assertEqual([button.text() for button in segments if button.property("selected")], ["25%"])
        self.flyout.apply_state(AppState())
        self.assertFalse(modes[1].isEnabled())
        self.assertFalse(self.flyout.link.isEnabled())
        self.assertTrue(self.flyout.link.isHidden())
        self.assertTrue(self.flyout._status.isHidden())
        labels = [label.text() for label in self.flyout.findChildren(QLabel)]
        self.assertIn("Nenhuma bateria detectada", labels)
        self.assertIn("Nenhum monitor encontrado", labels)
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
                self.assertEqual(self.flyout.width(), ui_qt.CARD_WIDTH)
                self.assertLessEqual(self.flyout.minimumSizeHint().width(), ui_qt.CARD_WIDTH)
                for pill in self.flyout.findChildren(ui_qt.BatteryPill):
                    label = pill.findChild(ui_qt._ElidedLabel)
                    self.assertGreaterEqual(label.width(), label.fontMetrics().horizontalAdvance(label.text()))
                segments = self.flyout.findChildren(QPushButton, "segBtn")
                self.assertLessEqual(max(b.width() for b in segments) - min(b.width() for b in segments), 1)

    def test_charge_timer_running_only_when_visible_and_charging(self):
        ui_qt.motion.allowed = True  # o conftest desliga; e aqui só a carga importa
        ui_qt.motion.configure(False, {"panel": "none", "batteries": "none"})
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
        self.assertTrue(unknown_pill.findChild(ui_qt._DeviceIcon).charging)

    def test_standby_percent_and_fit_in_both_themes(self):
        standby = replace(BATTERIES[2], percent=82)
        self.flyout.apply_state(replace(STATE, batteries=(standby,)))
        pill, = self.flyout._battery_pills
        self.assertTrue(pill.property("standby"))
        self.assertEqual(pill.findChild(QLabel, "batteryValue").text(), "82% zZ")
        self.assertEqual(pill.toolTip().splitlines()[0], "Aula F75: 82% (Standby)")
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
                self.assertEqual(self.flyout.width(), ui_qt.CARD_WIDTH)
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
        self.service.submit.assert_any_call(MenuAction("refresh_batteries"))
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
        self.assertEqual(refresh.text(), ui_qt.ICON_BUSY)
        self.assertEqual(refresh.toolTip(), "Atualizando baterias...")
        self.assertFalse(refresh.isEnabled())
        refresh.click()
        self.service.submit.assert_not_called()
        self.flyout.apply_state(STATE)
        self.assertFalse(refresh.property("busy"))
        self.assertEqual(refresh.text(), ui_qt.ICON_REFRESH)
        self.assertEqual(refresh.toolTip(), "Atualizar baterias")
        self.assertTrue(refresh.isEnabled())


    def test_standalone_theme_button(self):
        flyout = ui_qt.DeskCtrlFlyout(Mock())
        self.addCleanup(flyout.deleteLater)
        flyout._theme_btn.click()
        self.assertFalse(flyout._dark)
        flyout._theme_btn.click()
        self.assertTrue(flyout._dark)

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
        host = PanelHost(self.qt, service)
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
            pass
            flyout.deleteLater()
            host.deleteLater()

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
                        monitors = (replace(MONITORS[0], brightness=value), MONITORS[1])

                batteries = Mock(poll=Mock(side_effect=refresh),
                                 current_readings=Mock(return_value=()))
                manager = Mock(list_monitors=Mock(side_effect=lambda: monitors),
                               set_monitor_brightness=Mock(side_effect=write))
                service = app.DeskCtrlService(manager, Mock(can_restore_default=lambda: False), batteries)
                service._execute(MenuAction("refresh_monitors"))
                host = PanelHost(self.qt, service)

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
                    self.assertFalse(host.flyout._pending)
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
                    final = 74 if write_fails else 82
                    self.assertEqual((slider.value(), label.text()), (final, f"{final}%"))
                    self.assertEqual(service.state.status_message, "DDC write failed" if write_fails else "")
                finally:
                    finish_refresh.set()
                    finish_write.set()
                    service.stop()
                    host.stop()
                    host.flyout.deleteLater()
                    pass
                    host.deleteLater()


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
            xenta_monitor=Mock(**{"probe.return_value": []}),
            bt_reader=Mock(**{"list_connected.return_value": []}),
            controller_reader=Mock(**{"list_connected.return_value": []}),
        )
        with patch("desk_ctrl.battery_unified.read_ak820", return_value=[]):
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


if __name__ == "__main__":
    unittest.main()
