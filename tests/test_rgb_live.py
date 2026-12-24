import ctypes as ct
import json
import math
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import Mock, MagicMock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from desk_ctrl import rgb_live as live
from desk_ctrl.rgb_ms_argb import DEFAULT_CHANNELS
from desk_ctrl.rgb_telemetry import TelemetrySample


def uniform(rgb):
    """An AmbilightFrame where every zone (and the solid color) is the given sRGB color."""
    linear = tuple((c / 255) ** 2.2 for c in rgb)
    return live.AmbilightFrame((linear,) * live.AMBILIGHT_ZONE_COUNT, linear)


def bgra(rgb):
    return bytes((rgb[2], rgb[1], rgb[0], 255))


class LiveTests(unittest.TestCase):
    def test_config(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "sub" / "rgb_config.json"
            store = live.RgbConfigStore(path)
            self.assertEqual(store.load().active_channels, (1, 2, 3, 4))
            store.save(live.RgbLiveConfig([4, 1, 4]))
            self.assertEqual(json.loads(path.read_text()), {
                "version": 1, "active_channels": [1, 4], "channel_led_counts": {}, "ambilight_zone": "full",
                "channel_physical_leds": {}, "ambilight_reverse": False,
                "telemetry_reverse": False, "telemetry_port": 5300, "use_openrgb": True, "use_ajazz": True, "music_source": ""})
            old = {"version": 1, "active_channels": [1, 4]}
            path.write_text(json.dumps(old))
            self.assertEqual(store.load(), live.RgbLiveConfig([1, 4]))
            for bad in ({"01": 1}, {"x": 1}, {"1": True}, {"2": 129}, None, []):
                path.write_text(json.dumps(dict(old, channel_led_counts=bad)))
                self.assertEqual(store.load(), live.RgbLiveConfig())
            config = live.RgbLiveConfig([1, 4], {1: 64}, "left")
            store.save(config)
            self.assertEqual(store.load(), config)
            with self.assertRaises(TypeError):
                config.channel_led_counts[1] = 1
            with patch.object(live.os, "replace", side_effect=PermissionError), self.assertRaises(OSError):
                store.save(live.RgbLiveConfig())
            self.assertEqual(store.load().active_channels, (1, 4))
            self.assertEqual(list(path.parent.glob("*.tmp")), [])
            for text in ("{", "null", '{"version":1,"active_channels":[0]}',
                         '{"version":2,"active_channels":[1]}'):
                path.write_text(text)
                self.assertEqual(store.load(), live.RgbLiveConfig())

    def test_colors(self):
        for t, expected in ((10, (0, 100, 255)), (45, (0, 100, 255)), (55, (0, 210, 80)),
                            (70, (255, 140, 0)), (75, (255, 80, 10)), (80, (255, 20, 20)),
                            (100, (255, 20, 20))):
            self.assertEqual(live.thermal_color(t), expected)
        self.assertEqual(live.compute_ambilight_color(bytes(4), 1, 1), (16, 11, 6))
        self.assertEqual(live.compute_ambilight_color(bytes([0, 0, 255, 0]) * 2, 2, 1), (255, 0, 0))

    def test_bgra_dominance(self):
        white = bytes([255] * 4)
        for pixel, expected in ((bytes([0, 0, 255, 255]), (255, 0, 0)),
                                (bytes([0, 255, 0, 255]), (0, 224, 0)),
                                (bytes([255, 0, 0, 255]), (0, 0, 199))):
            self.assertEqual(live.compute_ambilight_color(pixel, 1, 1), expected)
            for background in (white, bytes([0, 30, 0, 255])):
                frame = background * 85 + pixel * 15
                self.assertEqual(live.compute_ambilight_color(frame, 10, 10), expected)
        r, g, b = live.compute_ambilight_color(white, 1, 1)
        self.assertTrue(r > g > b)
        self.assertEqual(live.compute_ambilight_color(white, 1, 1, (0, 0, 190)), (0, 0, 171))
        seam = bytes([10, 0, 255, 255, 0, 10, 255, 255])
        self.assertEqual(live.compute_ambilight_color(seam, 2, 1), (255, 0, 0))
        screen = live._Gdi()
        screen.open()
        try:
            screen._color(pixel * 576)
            for _ in range(5):
                # Achromatic frames attenuate the last chromatic color once, never cumulatively.
                self.assertEqual(live._output_rgb(screen._color(white * 576).solid), (0, 0, 179))
        finally:
            screen.close()

    def test_music_envelope_and_gaps(self):
        compute = live.compute_music_frame
        _, attack = compute([1.] * 96, 2, 48000, None, .04)
        self.assertAlmostEqual(attack["level"], 1 - math.exp(-1))
        _, held = compute([], 2, 48000, attack, .04, False)
        self.assertEqual(held["target"], 1)
        self.assertGreater(held["level"], attack["level"])
        self.assertTrue(0 < held["hue"] - attack["hue"] < .002)
        _, released = compute([], 2, 48000, held, .025, False)
        self.assertEqual(released["target"], 0)
        self.assertAlmostEqual(released["level"], held["level"] * math.exp(-.025 / .28))
        _, silent = compute([0.] * 96, 2, 48000, held, .04)
        self.assertEqual((silent["gap"], silent["target"]), (0, 0))
        self.assertAlmostEqual(silent["level"], held["level"] * math.exp(-.04 / .28))
        color, _ = compute([], 2, 48000, dict(level=.2, hue=0., target=.2), .01, False)
        self.assertEqual(color[0], round(255 * (.06 + .94 * .2 ** 2.2)))
        self.assertLess(color[0], .2 * 255)

    def test_music(self):
        silence = [0.] * 4096
        quiet, state = live.compute_music_frame(silence, 2, 48000, None)
        self.assertTrue(0 < max(quiet) < 20)
        self.assertEqual(live.compute_music_frame([], 2, 48000, state)[0], quiet)
        loud, state = live.compute_music_frame([.3] * 4096, 2, 48000, state)
        fading, _ = live.compute_music_frame(silence, 2, 48000, state)
        self.assertTrue(max(quiet) < max(fading) < max(loud))

    def test_audio_silent_packet_and_device_change(self):
        provider = live.WasapiLoopbackProvider()
        provider.capture = object()
        sizes = iter([0, 48, 0])

        def packet(obj, slot, types, *args):
            if slot == 5:
                ct.cast(args[0], ct.POINTER(live.U))[0] = next(sizes)
            elif slot == 3:
                ct.cast(args[2], ct.POINTER(live.U))[0] = 2

        provider.state = dict(level=.5, target=1.)
        with patch.object(live, "_call", side_effect=packet):
            provider.read(.04)
            self.assertEqual(provider.state["target"], 1.)
            provider.read(.01)
            self.assertEqual(provider.state["target"], 0.)
            self.assertEqual(provider.state["gap"], 0.)
        provider.state = None
        with patch.object(provider, "_samples", side_effect=OSError(0x88890004, "changed")), \
                patch.object(provider, "close") as close, patch.object(provider, "open") as reopen:
            self.assertEqual(max(provider.read()), 12)
            close.assert_called_once()
            reopen.assert_called_once()

    def test_cpu(self):
        data = bytearray(44 + 264 + 316)
        data[:4] = b"SiWH"
        struct.pack_into("<6I", data, 20, 44, 264, 1, 308, 316, 1)
        struct.pack_into("<II", data, 308, 1, 0)
        data[320:331] = b"CPU Package"
        struct.pack_into("<d", data, 308 + 284, 64.)
        self.assertIsNone(live.parse_hwinfo(data[:-1]))
        self.assertEqual(live.parse_hwinfo(data), 64)
        hw = Mock(return_value=64)
        cpu = live.CpuTempProvider(Mock(side_effect=[49, OSError(), None]), hw)
        self.assertEqual(cpu.read(), 49)
        hw.assert_not_called()
        self.assertEqual(cpu.read(), 64)
        hw.return_value = None
        self.assertFalse(cpu.is_available())

    def test_cpu_from_libre_hardware_monitor(self):
        with patch.object(live, "Wmi") as wmi:
            wmi.return_value.query.return_value = [
                ("GPU Core", "/gpu-amd/0", 70.), ("Core (Tctl/Tdie)", "/amdcpu/0", 61.5), (None, None, None)]
            self.assertEqual(live._lhm(), 61.5)
            wmi.return_value.query.side_effect = OSError
            with self.assertRaises(OSError):
                live._lhm()
            self.assertEqual(wmi.return_value.close.call_count, 2)

    def test_gpu(self):
        adl = MagicMock()
        adl.ADL2_Main_Control_Create.return_value = 0

        def set_int(pointer, value):
            ct.cast(pointer, ct.POINTER(live.I))[0] = value
            return 0

        def pm(ctx, index, block):
            block[17], block[18] = 1, 62 if index == 2 else 0
            return 0

        adl.ADL2_Adapter_NumberOfAdapters_Get.side_effect = lambda ctx, ptr: set_int(ptr, 3)
        adl.ADL2_Adapter_ID_Get.side_effect = lambda ctx, i, ptr: set_int(ptr, 1 + i // 2)
        adl.ADL2_New_QueryPMLogData_Get.side_effect = pm
        adl.ADL2_OverdriveN_Temperature_Get.return_value = -8
        with patch.object(live, "_dll", return_value=adl):
            gpu = live.AmdGpuTempProvider()
            gpu.open()
            self.assertEqual(gpu.read(), 62)
            self.assertEqual([c.args[1] for c in adl.ADL2_New_QueryPMLogData_Get.call_args_list], [0, 2])
            gpu.close()
            adl.ADL2_Main_Control_Destroy.assert_called_once()
        with patch.object(live, "_dll", side_effect=OSError):
            self.assertFalse(live.AmdGpuTempProvider().is_available())

    def test_screen_fallback(self):
        with patch.object(live, "_Dxgi") as dx, patch.object(live, "_Gdi") as gdi:
            dx.return_value.open.side_effect = PermissionError()
            screen = live.ScreenCaptureProvider()
            screen.open()
            dx.return_value.close.assert_called_once()
            self.assertEqual(screen.read(), gdi.return_value.read.return_value)
            with patch.object(live.time, "monotonic", return_value=live.time.monotonic() + live.DXGI_RETRY_S):
                dx.return_value.open.side_effect = None  # a área de trabalho só demorou
                self.assertEqual(screen.read(), dx.return_value.read.return_value)
            screen.close()
            gdi.return_value.close.assert_called_once()

    def test_fast_capture_returns_after_being_lost(self):
        """Bloquear a tela ou trocar a resolução derruba a captura rápida; a lenta é só reserva."""
        lost = OSError(0x887A0026, "DXGI_ERROR_ACCESS_LOST")
        fast = [Mock(), Mock(), Mock(), Mock()]
        fast[0].read.side_effect = ["a", lost]
        fast[1].read.side_effect = ["b", lost]
        fast[2].open.side_effect = OSError("ainda sem a área de trabalho")
        fast[3].read.side_effect = ["d"]
        now, closed = [100.], []

        class Slow:
            open = set_zone = Mock()

            def read(self):
                return "lenta"

            def close(self):
                closed.append(self)

        with patch.object(live, "_Dxgi", side_effect=fast), patch.object(live, "_Gdi", Slow), \
                patch.object(live.time, "monotonic", lambda: now[0]):
            screen = live.ScreenCaptureProvider()
            screen.open()
            screen.set_zone("left")
            self.assertEqual([screen.read(), screen.read()], ["a", "b"])  # volta na mesma leitura
            fast[0].close.assert_called_once()
            fast[1].set_zone.assert_called_with("left")
            self.assertEqual([screen.read(), screen.read()], ["lenta", "lenta"])
            fast[2].close.assert_called_once()
            now[0] += live.DXGI_RETRY_S
            self.assertEqual(screen.read(), "d")
            self.assertEqual(len(closed), 1)
            screen.close()
            fast[3].close.assert_called_once()

    def blind_screen(self, now, works, tries):
        """Captura em que a rápida e a reserva falham juntas enquanto `works[0]` for falso."""
        class Backend:
            last_pixels = None

            def open(self):
                pass

            def close(self):
                pass

            def set_zone(self, zone):
                self.zone = zone

            def read(self):
                tries.append((type(self).__name__, now[0]))
                if not works[0]:
                    raise OSError("StretchBlt")
                return uniform((255, 0, 0))

        for patcher in (patch.object(live, "_Dxgi", type("Fast", (Backend,), {})),
                        patch.object(live, "_Gdi", type("Slow", (Backend,), {})),
                        patch.object(live.time, "monotonic", lambda: now[0])):
            patcher.start()
            self.addCleanup(patcher.stop)
        return live.ScreenCaptureProvider()

    def test_losing_both_captures_waits_for_the_screen_to_come_back(self):
        """O Windows trocando de tela derruba as duas: a leitura fica vazia até a tela voltar."""
        now, works, tries = [100.], [True], []
        screen = self.blind_screen(now, works, tries)
        screen.open()
        screen.set_zone("left")
        self.assertIsNotNone(screen.read())
        works[0] = False
        tries.clear()
        with self.assertLogs(live.log, "INFO") as logs:
            for _ in range(200):  # dez segundos de tela perdida, a 20 leituras por segundo
                self.assertIsNone(screen.read())
                now[0] += .05
            self.assertEqual(len(logs.output), 1)  # um aviso só, e não um por tentativa
            attempts = sorted({at for _, at in tries})
            self.assertLessEqual(len(attempts), 10 / live.SCREEN_RETRY_S + 1)
            works[0] = True
            now[0] += live.SCREEN_RETRY_S
            self.assertIsNotNone(screen.read())
            self.assertEqual(len(logs.output), 2)
        self.assertEqual(tries[-1][0], "Fast")  # volta direto na rápida
        self.assertEqual(screen.backend.zone, "left")
        self.assertIsNotNone(screen.read())
        screen.close()

    def test_reserve_capture_failing_alone_also_recovers(self):
        now, works, tries = [100.], [True], []
        screen = self.blind_screen(now, works, tries)
        screen.open()
        screen._fallback()
        self.assertIsNotNone(screen.read())
        works[0] = False
        self.assertIsNone(screen.read())
        works[0] = True
        now[0] += live.SCREEN_RETRY_S
        self.assertIsNotNone(screen.read())
        screen.close()

    def test_screen_that_never_worked_still_reports_the_error(self):
        screen = self.blind_screen([100.], [False], [])
        screen.open()
        with self.assertRaisesRegex(OSError, "StretchBlt"):
            screen.read()
        screen.close()

    def test_ambilight_survives_losing_the_screen(self):
        now, works = [100.], [True]
        screen = self.blind_screen(now, works, [])
        shown, errors = [], []

        def wait(seconds):
            now[0] += seconds
            works[0] = not 101 < now[0] < 111
            if now[0] > 120:
                engine._stop_event.set()

        extra = Mock(show=lambda strip, solid, level: shown.append((now[0], solid)))
        engine = live.RgbLiveEngine(
            object(), Mock(load=Mock(return_value=live.RgbLiveConfig())),
            screen_factory=lambda: screen, lock_checker=lambda: False, clock=lambda: now[0],
            sleep=wait, extra_factory=lambda config: extra)
        engine._run("ambilight", errors.append)
        self.assertEqual(errors, [])
        self.assertGreater(now[0], 120)
        self.assertEqual({solid for _, solid in shown}, {live.lift_dark((255, 0, 0))})
        self.assertIsNone(screen._retry_at)  # terminou na captura rápida

    def temperatures(self, values):
        provider, shown, errors = Mock(), [], []
        values = iter(values)

        def read():
            value = next(values, "fim")
            if value == "fim":
                engine._stop_event.set()
                return 50
            return value

        provider.read.side_effect = read
        extra = Mock(show=lambda strip, solid, level: shown.append(solid))
        now = [0.]
        engine = live.RgbLiveEngine(
            object(), Mock(load=Mock(return_value=live.RgbLiveConfig())),
            gpu_factory=lambda: provider, lock_checker=lambda: False, clock=lambda: now[0],
            sleep=lambda s: now.__setitem__(0, now[0] + s), extra_factory=lambda config: extra)
        engine._run("temp_gpu", errors.append)
        return shown, errors

    def test_a_missed_temperature_does_not_stop_the_mode(self):
        cold, hot = live.thermal_color(45), live.thermal_color(80)
        self.assertEqual(self.temperatures([45, None, None, 80]), ([cold, hot], []))
        self.assertEqual(self.temperatures([None, 80]), ([hot], []))
        shown, errors = self.temperatures([45] + [None] * 50)
        self.assertEqual(shown, [cold])
        self.assertIn("Sensor de temperatura", str(errors[0]))

    def simulate(self, mode, values, costs):
        controller = MagicMock()
        store = Mock(load=Mock(return_value=live.RgbLiveConfig((1, 2))))
        provider = Mock()
        now = 0.
        ticks, delays, writes = [], [], []

        def read():
            ticks.append(now)
            if len(ticks) > len(values):
                engine._stop_event.set()
                return None
            return values[len(ticks) - 1]

        def wait(seconds):
            nonlocal now
            delays.append(seconds)
            now += seconds

        def send(usb, color, channels, brightness, led_counts):
            nonlocal now
            now += costs[len(writes)]
            writes.append((len(ticks) - 1, color))
            return original(usb, color, channels, brightness, led_counts)

        def send_frames(usb, frames, channels, brightness, led_counts):
            nonlocal now
            now += costs[len(writes)]
            writes.append((len(ticks) - 1, frames[2]))
            return original_frames(usb, frames, channels, brightness, led_counts)

        original = live.write_live_frame
        original_frames = live.write_live_channel_frames
        provider.read.side_effect = read
        engine = live.RgbLiveEngine(controller, store, screen_factory=lambda: provider,
                                    music_factory=lambda: provider, lock_checker=lambda: False,
                                    clock=lambda: now, sleep=wait)
        errors = []
        with patch.object(live, "write_live_frame", side_effect=send), \
                patch.object(live, "write_live_channel_frames", side_effect=send_frames):
            engine._run(mode, errors.append)
        self.assertEqual(errors, [])
        usb = controller.transport_factory.return_value.__enter__.return_value
        registers = [c.args[0] for c in usb.write_register.call_args_list]
        allowed = {v for channel in DEFAULT_CHANNELS[:2] for v in vars(channel).values()}
        self.assertTrue(set(registers) <= allowed)
        for channel in DEFAULT_CHANNELS[:2]:
            self.assertEqual(registers.count(channel.commit), len(writes) + 1)
        return engine.last_stats, ticks, delays, writes

    def test_deadlines_and_channels(self):
        values = [(i, 0, 0) for i in range(100)]
        stats, ticks, delays, _ = self.simulate("music", values, [.020] * 100)
        self.assertEqual(stats["channels"], (1, 2))
        self.assertEqual(stats["mode"], "music")
        self.assertEqual(stats["frames_sent"], 100)
        self.assertAlmostEqual(stats["effective_fps"], 25, delta=.2)
        self.assertAlmostEqual(ticks[-1], 4.)
        self.assertEqual(len(delays), 100)
        for delay in delays:
            self.assertAlmostEqual(delay, .020)
        for overrun in (.070, .150):
            _, ticks, delays, _ = self.simulate("music", values[:3], [overrun, .005, .005])
            self.assertAlmostEqual(ticks[1], overrun)
            self.assertAlmostEqual(ticks[2], overrun + .04)
            self.assertEqual(len(delays), 2)

    def test_screen_ema_through_timeouts_and_idle(self):
        values = [uniform((255, 0, 0)), uniform((0, 0, 255))] + [None] * 80 + [uniform((255, 0, 0))]
        _, _, delays, writes = self.simulate("ambilight", values, [0.] * len(values))
        sent = dict(writes)
        self.assertEqual(sent[0], (255, 0, 0))
        previous = sent[0]
        for i in range(1, 70):  # before the idle phase stretches the frame interval
            ratio = math.exp(-i * .04 / .28)
            expected = (live._output_rgb((ratio, 0, 1 - ratio)))
            if i in sent:
                self.assertEqual(sent[i], expected)
                self.assertTrue(max(abs(a - b) for a, b in zip(sent[i], previous)) >= 2)
                previous = sent[i]
            else:
                self.assertLess(max(abs(a - b) for a, b in zip(expected, previous)), 2)
        self.assertGreater(len(sent), 5)
        settled = sent[max(tick for tick in sent if tick < 82)]
        self.assertEqual(settled[1], 0)
        self.assertLessEqual(settled[0], 3)
        self.assertGreaterEqual(settled[2], 196)
        self.assertGreater(sent[82][0], 50)  # a new frame wakes the stream from idle
        self.assertAlmostEqual(delays[-2], .5)
        self.assertAlmostEqual(delays[-1], .04)

    def test_zones(self):
        colors = [bytes([0, 0, 255, 0]), bytes([0, 255, 0, 0]), bytes([255, 0, 0, 0])]
        pixels = b"".join(colors) * 3
        for zone, pixel in zip(("left", "center", "right"), colors):
            self.assertEqual(live.compute_ambilight_color(pixels, 3, 3, zone=zone),
                             live.compute_ambilight_color(pixel, 1, 1))
        self.assertEqual(live.compute_ambilight_color(pixels, 3, 3, zone="full"), (255, 0, 0))
        self.assertEqual(live.ambilight_zone_bounds(32, "center"), (11, 21))
        self.assertEqual(live.ambilight_zone_bounds(1, "center"), (0, 1))
        with self.assertRaises(ValueError):
            live.RgbLiveConfig(ambilight_zone="bad")

    def test_dynamic_zone_and_counts(self):
        controller = MagicMock()
        store = Mock(load=Mock(return_value=live.RgbLiveConfig([1, 2], {1: 64, 2: 128}, "left")))
        provider = live.ScreenCaptureProvider()
        backend = live._ScreenBackend()
        pixels = (bytes([0, 0, 255, 0]) * 16 + bytes([255, 0, 0, 0]) * 16) * 18
        backend.read = Mock()
        now = 0.
        delays = []

        def wait(delay):
            nonlocal now
            now += delay
            delays.append(delay)
            if len(delays) == 1:
                engine.set_ambilight_zone("right")
            else:
                engine._stop_event.set()

        engine = live.RgbLiveEngine(controller, store, screen_factory=lambda: provider,
                                    lock_checker=lambda: False, clock=lambda: now, sleep=wait)
        errors = []
        with patch.object(live, "_Dxgi", return_value=backend) as factory:
            backend.read.side_effect = lambda: backend._color(pixels) if not delays else None
            engine._run("ambilight", errors.append)
            factory.assert_called_once()
        self.assertEqual(errors, [])
        self.assertEqual(delays, [1 / 30] * 2)
        writes = controller.transport_factory.return_value.__enter__.return_value.write_register.call_args_list
        for address, count in ((0xE300, 64), (0xE480, 128)):
            buffers = [c.args[1] for c in writes if c.args[0] == address]
            self.assertEqual(buffers, [bytes(384), bytes([255, 0, 0]) * count, bytes([0, 199, 0]) * count])
        self.assertEqual(live._target_fps(DEFAULT_CHANNELS, {}), 15)

    def test_timer_pairing(self):
        for result in (0, 1):
            with patch.object(live, "_dll") as dll:
                winmm = dll.return_value
                winmm.timeBeginPeriod.return_value = result
                timer = live._HighResTimer()
                timer.acquire()
                timer.release()
                timer.release()
                winmm.timeBeginPeriod.assert_called_once_with(1)
                self.assertEqual(winmm.timeEndPeriod.call_args_list, [] if result else [call(1)])

    def test_stream_lifecycle(self):
        timer = Mock()
        provider = Mock()
        provider.read.return_value = (1, 2, 3)
        usb = MagicMock()
        controller = Mock()
        controller.transport_factory.return_value = usb
        store = Mock()
        store.load.return_value = live.RgbLiveConfig((2,))
        delays, frames, errors = [], [], []
        done = threading.Event()
        now = 0.

        def wait(delay):
            nonlocal now
            now += delay
            delays.append(round(delay, 6))
            frames.append(usb.__enter__.return_value.write_register.call_count)
            if len(delays) == 2:
                engine.set_brightness(3)
            if len(delays) >= 4:
                done.set()
                engine._stop_event.wait(2)

        engine = live.RgbLiveEngine(controller, store, music_factory=lambda: provider,
                                    timer_factory=lambda: timer,
                                    lock_checker=Mock(side_effect=[False, True, False, False, False]),
                                    clock=lambda: now, sleep=wait)
        self.assertFalse(engine.is_running)
        engine.start("music", on_error=errors.append)
        try:
            self.assertTrue(done.wait(2), errors)
            self.assertTrue(engine.is_running)
            self.assertEqual(engine._thread.name, "desk-ctrl-rgb-live")
        finally:
            engine.stop()
        self.assertFalse(engine.is_running)
        self.assertIsNone(engine._thread)
        self.assertEqual(delays, [.5] + [round(1 / 35, 6)] * 3)
        self.assertEqual(frames, [0, 8, 11, 11])
        self.assertEqual(timer.mock_calls, [call.acquire(), call.release()] * 2)
        self.assertEqual(provider.read.call_count, 3)
        channel = DEFAULT_CHANNELS[1]
        writes = usb.__enter__.return_value.write_register.call_args_list
        self.assertEqual(writes[-2].args, (channel.brightness, b"\3"))
        self.assertTrue(all(c.args[0] in vars(channel).values() for c in writes))
        usb.__exit__.assert_called_once()
        provider.close.assert_called_once()
        self.assertEqual(errors, [])

    def test_start_locked_does_not_open_capture_or_usb(self):
        controller, screen = Mock(), Mock()
        timer = Mock()
        locked = threading.Event()
        engine = live.RgbLiveEngine(controller, Mock(load=Mock(return_value=live.RgbLiveConfig())),
                                    timer_factory=timer, screen_factory=screen, lock_checker=lambda: (locked.set() or True))
        engine.start("ambilight")
        try:
            self.assertTrue(locked.wait(2))
        finally:
            engine.stop()
        timer.assert_not_called()
        screen.assert_not_called()
        controller.transport_factory.assert_not_called()
        self.assertFalse(engine.is_running)

    def test_stop_during_lock_pause(self):
        timer = Mock()
        def wait(delay):
            self.assertEqual(delay, .5)
            self.assertEqual(timer.mock_calls, [call.acquire(), call.release()])
            engine._stop_event.set()

        engine = live.RgbLiveEngine(MagicMock(), Mock(load=Mock(return_value=live.RgbLiveConfig())),
                                    screen_factory=Mock, timer_factory=lambda: timer,
                                    lock_checker=Mock(side_effect=[False, True]), sleep=wait)
        errors = []
        engine._run("ambilight", errors.append)
        self.assertFalse(errors)
        self.assertEqual(timer.mock_calls, [call.acquire(), call.release()])

    def test_usb_retries(self):
        controller = MagicMock()
        gpu = Mock()
        gpu.read.return_value = 50
        wait = Mock()
        timer = Mock()
        engine = live.RgbLiveEngine(controller, Mock(load=Mock(return_value=live.RgbLiveConfig())),
                                    timer_factory=lambda: timer, gpu_factory=lambda: gpu, lock_checker=lambda: False,
                                    clock=lambda: wait.call_count, sleep=wait)
        errors = []
        with patch.object(live, "write_live_frame", side_effect=OSError("USB")) as send:
            engine._run("temp_gpu", errors.append)
        self.assertEqual(timer.mock_calls, [call.acquire(), call.release()])
        self.assertEqual(send.call_count, 3)
        self.assertEqual(len(errors), 1)
        wait.assert_called_with(1)
        gpu.close.assert_called_once()

    def test_linear_lut_roundtrip(self):
        self.assertEqual(len(live._SRGB_TO_LINEAR), 256)
        self.assertEqual((live._SRGB_TO_LINEAR[0], live._SRGB_TO_LINEAR[255]), (0., 1.))
        for i in range(256):
            self.assertEqual(live._linear_to_srgb_byte(live._SRGB_TO_LINEAR[i]), i)
        self.assertEqual((live._linear_to_srgb_byte(-1), live._linear_to_srgb_byte(2),
                          live._linear_to_srgb_byte(float("nan"))), (0, 255, 0))
        # Averaging black and white in linear light is brighter than the sRGB midpoint.
        self.assertTrue(180 <= live._linear_to_srgb_byte(.5) <= 190)
        self.assertEqual(live._output_rgb((1., 1., 1.)), (255, 224, 199))

    def test_multizone_gradient_full_and_vertical(self):
        red, blue = bytes([0, 0, 255, 255]), bytes([255, 0, 0, 255])
        side_by_side = (red * 16 + blue * 16) * 18
        frame = live.compute_ambilight_zones(side_by_side, 32, 18, "full")
        self.assertEqual(len(frame.zones), 7)
        self.assertEqual([tuple(round(c, 3) for c in z) for z in (frame.zones[0], frame.zones[-1])],
                         [(1., 0., 0.), (0., 0., 1.)])
        stacked = red * 32 * 9 + blue * 32 * 9
        vertical = live.compute_ambilight_zones(stacked, 32, 18, "left")
        self.assertEqual(len(vertical.zones), 7)
        self.assertEqual(vertical.zones[0], frame.zones[0])
        self.assertEqual(vertical.zones[-1], frame.zones[-1])
        for zones in (frame.zones, vertical.zones):
            strip = live.interpolate_strip_pixels(zones, 26)
            self.assertEqual(len(strip), 26)
            for end, zone in ((strip[0], zones[0]), (strip[-1], zones[-1])):
                for value, expected in zip(end, zone):
                    self.assertAlmostEqual(value, expected, places=9)
            reds = [p[0] for p in strip]
            blues = [p[2] for p in strip]
            self.assertEqual(reds, sorted(reds, reverse=True))
            self.assertEqual(blues, sorted(blues))
            self.assertTrue(any(0 < p[0] < 1 and 0 < p[2] < 1 for p in strip))
            self.assertEqual(live.interpolate_strip_pixels(zones, 26, reverse=True), strip[::-1])
        single = live.interpolate_strip_pixels(frame.zones, 1)
        self.assertEqual(len(single), 1)
        for bad in (0, True, 1.5):
            with self.assertRaises(ValueError):
                live.interpolate_strip_pixels(frame.zones, bad)

    def test_zone_selection_limits_region(self):
        red, blue, green = bytes([0, 0, 255, 255]), bytes([255, 0, 0, 255]), bytes([0, 255, 0, 255])
        row = red * 11 + green * 10 + blue * 11
        pixels = row * 18
        for zone, expected in (("left", (1., 0., 0.)), ("center", (0., 1., 0.)), ("right", (0., 0., 1.))):
            frame = live.compute_ambilight_zones(pixels, 32, 18, zone)
            self.assertEqual(tuple(round(c, 3) for c in frame.solid), expected)
            self.assertEqual(len(frame.zones), 7)

    def test_letterbox_hysteresis(self):
        def scene(top=0, bottom=0, left=0, right=0, color=(200, 120, 40)):
            rows = []
            for y in range(18):
                row = b"".join(bgra((0, 0, 0)) if (y < top or y >= 18 - bottom or x < left or x >= 32 - right)
                               else bgra(color) for x in range(32))
                rows.append(row)
            return b"".join(rows)

        analyzer = live.AmbilightAnalyzer()
        bars = scene(top=3, bottom=3)
        analyzer.process(bars, 0.)
        self.assertEqual(analyzer.letterbox.active, (0, 0, 0, 0))
        analyzer.process(bars, .9)
        self.assertEqual(analyzer.letterbox.active, (0, 0, 0, 0))
        analyzer.process(bars, 1.0)
        self.assertEqual(analyzer.letterbox.active, (3, 3, 0, 0))
        normal = scene()
        analyzer.process(normal, 1.1)
        analyzer.process(normal, 1.5)
        self.assertEqual(analyzer.letterbox.active, (3, 3, 0, 0))
        analyzer.process(normal, 1.6)
        self.assertEqual(analyzer.letterbox.active, (0, 0, 0, 0))
        # An isolated flicker never changes the crop.
        analyzer.process(bars, 2.0)
        analyzer.process(normal, 2.2)
        analyzer.process(normal, 5.0)
        self.assertEqual(analyzer.letterbox.active, (0, 0, 0, 0))
        pillar = scene(left=3, right=3)
        for t in range(0, 12):
            analyzer.process(pillar, 6 + t * .1)
        self.assertEqual(analyzer.letterbox.active, (0, 0, 3, 3))
        # A fully black scene is never cropped and bars are capped at four lines per side.
        black = live.AmbilightAnalyzer()
        for t in range(0, 6):
            black.process(bytes(4 * 576), t * .5)
        self.assertEqual(black.letterbox.active, (0, 0, 0, 0))
        capped = live.AmbilightAnalyzer()
        for t in range(0, 6):
            capped.process(scene(top=6, bottom=6), t * .5)
        top, bottom, left, right = capped.letterbox.active
        self.assertEqual((top, bottom), (4, 4))
        self.assertGreaterEqual(18 - top - bottom, 9)

    def test_letterbox_crop_restores_scene_color(self):
        bars = b"".join(bgra((0, 0, 0)) if y < 4 or y >= 14 else bgra((255, 60, 0)) for y in range(18)
                        for _ in range(32))
        analyzer = live.AmbilightAnalyzer()
        for t in range(0, 6):
            frame = analyzer.process(bars, t * .5)
        self.assertEqual(analyzer.letterbox.active, (4, 4, 0, 0))
        self.assertAlmostEqual(live._output_rgb(frame.solid)[0], 255, delta=2)

    def test_hud_mask_static_screen_keeps_every_weight(self):
        desktop = (bgra((255, 120, 0)) * 20 + bgra((20, 30, 90)) * 12) * 18
        analyzer = live.AmbilightAnalyzer()
        first = analyzer.process(desktop, 0.)
        for t in range(1, 40):
            last = analyzer.process(desktop, t * 1.0)
        self.assertEqual(last, first)
        self.assertIsNone(analyzer.hud.weights(range(576)))
        self.assertTrue(all(v == 0 for v in analyzer.hud.var))

    def test_hud_mask_attenuates_fixed_block_only_while_scene_moves(self):
        # 10 moving columns (31%) next to a large fixed red HUD block (69%).
        def frame(color):
            return (bgra(color) * 10 + bgra((255, 0, 0)) * 22) * 18

        a, b = (0, 60, 255), (0, 160, 255)
        fresh = live.AmbilightAnalyzer().process(frame(a), 0.)
        self.assertGreater(fresh.solid[0], fresh.solid[2])
        analyzer = live.AmbilightAnalyzer()
        for i in range(30):
            result = analyzer.process(frame(a if i % 2 else b), i * .5)
        weights = analyzer.hud.weights(range(576))
        self.assertIsNotNone(weights)
        self.assertEqual(weights[0], 1.)
        self.assertEqual(weights[20], live._HudMask.HUD_WEIGHT)
        self.assertGreater(result.solid[2], result.solid[0])
        # Back to a still screen: the scene stops moving and nothing stays attenuated for long.
        for i in range(30, 60):
            analyzer.process(frame(a), 15 + (i - 30) * 5.)
        self.assertIsNone(analyzer.hud.weights(range(576)))

    def test_light_hysteresis(self):
        a = (((10, 20, 30), (40, 50, 60)), (1, 2, 3))
        self.assertFalse(live._frames_differ(a, (((11, 19, 30), (40, 51, 60)), (2, 3, 2))))
        self.assertTrue(live._frames_differ(a, (((12, 20, 30), (40, 50, 60)), (1, 2, 3))))
        self.assertTrue(live._frames_differ(a, (((10, 20, 30), (40, 50, 60)), (1, 2, 5))))
        self.assertTrue(live._frames_differ(a, (((10, 20, 30),), (1, 2, 3))))
        self.assertTrue(live._frames_differ(a, (None, (1, 2, 3))))
        self.assertTrue(live._frames_differ(None, a))

    def test_engine_does_not_resend_sub_threshold_noise(self):
        noisy = [uniform((100, 50, 20)), uniform((101, 50, 20)), uniform((100, 51, 20)),
                 uniform((100, 50, 21))] * 5
        stats, _, _, writes = self.simulate("ambilight", noisy, [0.] * 40)
        self.assertEqual(stats["frames_sent"], 1)
        self.assertEqual(len(writes), 1)
        moved = [uniform((100, 50, 20))] * 3 + [uniform((140, 50, 20))] * 10
        stats, *_ = self.simulate("ambilight", moved, [0.] * 40)
        self.assertGreater(stats["frames_sent"], 1)

    def strip_run(self, ambilight_reverse=False, telemetry_reverse=False, mode="ambilight"):
        usb_controller = MagicMock()
        config = live.RgbLiveConfig((1, 2), {1: 64}, "full", {1: 26}, ambilight_reverse, telemetry_reverse)
        # Flat ends, so the spatial blur leaves the first and last LEDs pure.
        zones = ((1., 0., 0.),) * 3 + ((.5, 0., .5),) + ((0., 0., 1.),) * 3
        provider = Mock()
        provider.read.return_value = (live.AmbilightFrame(zones, (0., 1., 0.)) if mode == "ambilight"
                                      else TelemetrySample(True, .5, 0., 0., 0., 0., 3, 40.))
        engine = live.RgbLiveEngine(usb_controller, Mock(load=Mock(return_value=config)),
                                    screen_factory=lambda: provider, telemetry_factory=lambda cfg: provider,
                                    timer_factory=Mock, lock_checker=lambda: False,
                                    clock=lambda: 0., sleep=lambda s: engine._stop_event.set())
        errors = []
        engine._run(mode, errors.append)
        self.assertEqual(errors, [])
        writes = usb_controller.transport_factory.return_value.__enter__.return_value.write_register.call_args_list
        return [c.args[1] for c in writes if c.args[0] == 0xE300], [c.args[1] for c in writes if c.args[0] == 0xE480]

    def test_ambilight_sends_physical_strip_in_64_led_packet(self):
        for reverse in (False, True):
            first, second = self.strip_run(reverse)
            self.assertEqual(first[0], bytes(384))
            data = first[1]
            self.assertEqual(len(data), 192)
            head, tail = (bytes([0, 199, 0]), bytes([255, 0, 0])) if reverse else (bytes([255, 0, 0]), bytes([0, 199, 0]))
            self.assertEqual(data[:3], head)
            self.assertEqual(data[75:78], tail)
            self.assertEqual(data[78:], bytes(114))
            self.assertEqual(second[1], bytes([0, 0, 224]) * 128)
            self.assertEqual(len(second[1]), 384)

    def test_each_mode_follows_only_its_own_reverse_flag(self):
        for mode in ("ambilight", "telemetry"):
            forward = self.strip_run(mode=mode)[0][1][:78]
            backward = b"".join(forward[i:i + 3] for i in range(75, -1, -3))
            self.assertNotEqual(forward, backward)
            for ambilight, telemetry in ((True, False), (False, True)):
                with self.subTest(mode=mode, ambilight=ambilight, telemetry=telemetry):
                    data = self.strip_run(ambilight, telemetry, mode)[0][1][:78]
                    own = ambilight if mode == "ambilight" else telemetry
                    self.assertEqual(data, backward if own else forward)

    def test_legacy_strip_reverse_is_the_fallback_for_missing_fields(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "rgb_config.json"
            store = live.RgbConfigStore(path)

            def load(**fields):
                path.write_text(json.dumps(dict(version=1, active_channels=[1], **fields)))
                config = store.load()
                return config.active_channels, config.ambilight_reverse, config.telemetry_reverse

            self.assertEqual(load(strip_reverse=True), ((1,), True, True))
            self.assertEqual(load(ambilight_reverse=True, telemetry_reverse=False), ((1,), True, False))
            self.assertEqual(load(strip_reverse=True, ambilight_reverse=False), ((1,), False, True))
            self.assertEqual(load(strip_reverse=True, telemetry_reverse=False), ((1,), True, False))
            self.assertEqual(load(strip_reverse="on", ambilight_reverse=True, telemetry_reverse=True),
                             ((1,), True, True))
            for bad in (dict(ambilight_reverse=1), dict(telemetry_reverse="on"), dict(telemetry_reverse=None)):
                self.assertEqual(load(**bad), ((1, 2, 3, 4), False, False), bad)

    def test_spatial_smoothing_softens_steps_and_keeps_the_ends(self):
        red, blue = (1., 0., 0.), (0., 0., 1.)
        step = [red] * 3 + [blue] * 3
        self.assertEqual(live.smooth_strip_spatial(step),
                         [red, red, (.75, 0., .25), (.25, 0., .75), blue, blue])
        self.assertEqual(live.smooth_strip_spatial([red, blue]), [(.75, 0., .25), (.25, 0., .75)])
        for pixels, passes in (([], 1), ([red], 3), (step, 0), (step, -1)):
            result = live.smooth_strip_spatial(pixels, passes)
            self.assertEqual(result, pixels)
            self.assertIsNot(result, pixels)
        twice = live.smooth_strip_spatial(step, 2)
        reds = [p[0] for p in twice]
        self.assertEqual(reds, sorted(reds, reverse=True))
        self.assertTrue(all(0 <= c <= 1 for p in twice for c in p))
        zones = (red,) * 3 + (blue,) * 4
        raw = live.interpolate_strip_pixels(zones, 26, smooth_passes=0)
        soft = live.interpolate_strip_pixels(zones, 26)
        self.assertEqual(soft, live.smooth_strip_spatial(raw))
        self.assertEqual((soft[0], soft[-1]), (red, blue))

        def biggest_jump(strip):
            return max(abs(a[0] - b[0]) for a, b in zip(strip, strip[1:]))

        self.assertLess(biggest_jump(soft), biggest_jump(raw))

    def test_config_new_fields_persist_and_stay_backward_compatible(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "rgb_config.json"
            store = live.RgbConfigStore(path)
            config = live.RgbLiveConfig([1, 2], {1: 64}, "left", {1: 26}, True, False, 6000)
            store.save(config)
            data = json.loads(path.read_text())
            self.assertEqual((data["channel_physical_leds"], data["ambilight_reverse"],
                              data["telemetry_reverse"], data["telemetry_port"]), ({"1": 26}, True, False, 6000))
            self.assertNotIn("strip_reverse", data)
            self.assertEqual(store.load(), config)
            self.assertEqual((config.physical_count(1), config.wire_count(1), config.physical_count(2)),
                             (26, 64, 128))
            with self.assertRaises(TypeError):
                config.channel_physical_leds[1] = 2
            path.write_text(json.dumps({"version": 1, "active_channels": [1], "channel_led_counts": {"1": 64},
                                        "ambilight_zone": "right"}))
            old = store.load()
            self.assertEqual((dict(old.channel_physical_leds), old.ambilight_reverse, old.telemetry_reverse,
                              old.telemetry_port), ({}, False, False, 5300))
            self.assertEqual((old.ambilight_zone, dict(old.channel_led_counts)), ("right", {1: 64}))
            for bad in ({"channel_physical_leds": {"1": 65}}, {"channel_physical_leds": {"5": 1}},
                        {"channel_physical_leds": {"1": True}}, {"channel_physical_leds": []},
                        {"strip_reverse": 1}, {"strip_reverse": "on"},
                        {"telemetry_port": 80}, {"telemetry_port": "5300"}, {"telemetry_port": 70000}):
                path.write_text(json.dumps(dict(version=1, active_channels=[1], channel_led_counts={"1": 64}, **bad)))
                self.assertEqual(store.load(), live.RgbLiveConfig(), bad)

    def test_config_new_field_validation(self):
        for bad in (dict(channel_physical_leds={1: 129}), dict(channel_physical_leds={3: 2}),
                    dict(channel_led_counts={1: 64}, channel_physical_leds={1: 65}),
                    dict(ambilight_reverse=1), dict(ambilight_reverse=None),
                    dict(telemetry_reverse=1), dict(telemetry_reverse=None),
                    dict(telemetry_port=1023), dict(telemetry_port=65536), dict(telemetry_port=True),
                    dict(telemetry_port="5300"), dict(telemetry_port=5300.0)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                live.RgbLiveConfig(**bad)
        ok = live.RgbLiveConfig(channel_led_counts={1: 64}, channel_physical_leds={1: 64}, telemetry_port=1024)
        self.assertEqual(ok.physical_count(1), 64)
        self.assertEqual(live.RgbLiveConfig(telemetry_port=65535).telemetry_port, 65535)
        self.assertEqual(live.RgbLiveConfig(channel_physical_leds={1: 128}).physical_count(1), 128)

    def run_telemetry(self, sample_at, until):
        now = 0.
        calls, reads, delays, writes = [], [], [], []
        timer = Mock()
        timer.acquire.side_effect = lambda: calls.append(("acquire", now))
        timer.release.side_effect = lambda: calls.append(("release", now))

        class Provider:
            close = Mock()
            open = Mock()

            def read(self, timeout_s=0.):
                reads.append((now, timeout_s))
                return sample_at(now)

        provider = Provider()

        def wait(seconds):
            nonlocal now
            now += seconds
            delays.append(seconds)
            if now >= until:
                engine._stop_event.set()

        controller = MagicMock()
        config = live.RgbLiveConfig((1, 2), {1: 64}, "full", {1: 26})
        engine = live.RgbLiveEngine(controller, Mock(load=Mock(return_value=config)),
                                    telemetry_factory=lambda cfg: provider, timer_factory=lambda: timer,
                                    lock_checker=lambda: False, clock=lambda: now, sleep=wait)
        errors = []
        original = live.write_live_channel_frames

        def record(usb, frames, channels, brightness, led_counts):
            writes.append((now, frames))
            return original(usb, frames, channels, brightness, led_counts)

        with patch.object(live, "write_live_channel_frames", side_effect=record):
            engine._run("telemetry", errors.append)
        self.assertEqual(errors, [])
        provider.close.assert_called_once()
        return calls, reads, delays, writes

    def test_telemetry_releases_timer_while_idle_and_reacquires_in_race(self):
        def sample_at(now):
            if not 3. <= now < 6.:
                return None
            return TelemetrySample(True, (now * 3) % 1 * .8, 0., 0., 0., 0., 3, 40.)

        calls, reads, delays, writes = self.run_telemetry(sample_at, 10.)
        self.assertEqual([name for name, _ in calls], ["acquire", "release", "acquire", "release"])
        (_, _), (_, first_release), (_, resumed), (_, second_release) = calls
        self.assertTrue(1.5 < first_release < 2.0, first_release)
        self.assertTrue(3. <= resumed < 3.1, resumed)
        self.assertTrue(7.5 < second_release < 8.0, second_release)
        idle_reads = [t for now, t in reads if 2.0 < now < 3.0]
        racing_reads = [t for now, t in reads if 3.2 < now < 6.0]
        self.assertTrue(idle_reads and set(idle_reads) == {.05})
        self.assertTrue(racing_reads and set(racing_reads) == {0.})
        self.assertIn(.25, delays)
        racing_frames = [(t, f) for t, f in writes if 3.2 < t < 6.]
        self.assertGreater(len(racing_frames), 40)
        strip, solid = racing_frames[0][1][1], racing_frames[0][1][2]
        self.assertEqual(len(strip), 26)
        self.assertEqual(len(solid), 3)
        # Idle: a single calm frame, no rewrites.
        self.assertEqual(len([w for w in writes if w[0] < 3.]), 1)

    def test_telemetry_real_socket_thread_and_clean_stop(self):
        from desk_ctrl.rgb_telemetry import UdpTelemetryProvider
        provider = UdpTelemetryProvider(port=0)
        controller = MagicMock()
        usb = controller.transport_factory.return_value.__enter__.return_value
        engine = live.RgbLiveEngine(controller, Mock(load=Mock(return_value=live.RgbLiveConfig((1,), {1: 64}, "full", {1: 26}))),
                                    telemetry_factory=lambda cfg: provider, timer_factory=Mock,
                                    lock_checker=lambda: False)
        errors = []
        engine.start("telemetry", on_error=errors.append)
        try:
            for _ in range(200):
                if provider._sock is not None:
                    break
                threading.Event().wait(.01)
            self.assertIsNotNone(provider._sock)
            self.assertTrue(engine.is_running)
            import socket
            packet = bytearray(324)
            struct.pack_into("<i", packet, 0, 1)
            struct.pack_into("<3f", packet, 8, 8000., 1000., 5000.)
            lit = bytes([0, 31, 194])  # first LED of the RPM bar: green, ARGB-balanced, G/B swapped

            def strips():
                return [c.args[1] for c in usb.write_register.call_args_list
                        if c.args[0] == 0xE300 and len(c.args[1]) == 192]

            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                for _ in range(300):
                    sender.sendto(bytes(packet), ("127.0.0.1", provider.port))
                    if any(data[:3] == lit for data in strips()):
                        break
                    threading.Event().wait(.01)
            frames = [data for data in strips() if data[:3] == lit]
            self.assertTrue(frames)
            self.assertEqual(frames[-1][78:], bytes(114))
        finally:
            engine.stop()
        self.assertEqual(errors, [])
        self.assertFalse(engine.is_running)
        self.assertIsNone(provider._sock)
