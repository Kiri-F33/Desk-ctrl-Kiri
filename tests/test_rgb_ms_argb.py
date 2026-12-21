import json
from tempfile import TemporaryDirectory
import ctypes as ct
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

src = str(Path(__file__).resolve().parents[1] / "src")
if src not in sys.path:
    sys.path.insert(0, src)

from desk_ctrl import rgb_ms_argb as r
from desk_ctrl.app import main


class FakeUsb:
    def __init__(self):
        self.calls = []
        self.values = {}
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed = True

    def read_register(self, addr, size):
        self.calls.append(("read", addr, size))
        return bytes([self.values.get(addr, addr & 255)]) * size

    def write_register(self, addr, data):
        self.calls.append(("write", addr, data))

    @property
    def writes(self):
        return [(a, data) for op, a, data in self.calls if op == "write"]


class RgbTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = r.RgbSnapshotStore(Path(folder.name) / "sub" / "rgb_default.json")
        self.usb = FakeUsb()
        self.controller = r.RgbController(lambda: self.usb, self.store)

    def test_stream(self):
        channels = r.selected_channels([4, 2, 4])
        self.assertEqual(channels, r.DEFAULT_CHANNELS[1::2])
        for bad in ([], (0,), [5], "1", [True], [1.0]):
            with self.assertRaises(ValueError):
                r.selected_channels(bad)
        with self.assertRaises(ValueError):
            r.prepare_live_stream(self.usb, channels, 8)
        r.prepare_live_stream(self.usb, channels, 3, self.store)
        self.assertTrue(self.store.exists())
        expected = []
        for c in channels:
            expected.extend((getattr(c, field), bytes([value])) for field, value in zip(r.FIELDS, (1, 0, 0, 3)))
            expected.extend([(c.address, bytes(3 * c.leds_const)), (c.commit, b"\1")])
        self.assertEqual(self.usb.writes, expected)
        for level in (None, 0):
            self.usb.calls.clear()
            r.write_live_frame(self.usb, (1, 2, 3), channels, level)
            expected = []
            for c in channels:
                expected.append(("write", c.address, b"\x01\x03\x02" * c.leds_const))
                if level is not None:
                    expected.append(("write", c.brightness, b"\0"))
                expected.append(("write", c.commit, b"\1"))
            self.assertEqual(self.usb.calls, expected)

    def test_channel_counts(self):
        for bad in ({0: 1}, {5: 1}, {True: 1}, {1: True}, {1: 0}, {1: 129}, {2: 129},
                    {3: 2}, {4: 2}, [(1, 2), (1, 3)], 1, [(1,)]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                r.validate_channel_led_counts(bad)
        counts = r.validate_channel_led_counts([(2, 128), (1, 64)])
        self.assertEqual(list(counts.items()), [(1, 64), (2, 128)])
        r.write_live_frame(self.usb, (1, 2, 3), r.DEFAULT_CHANNELS[:2], led_counts=counts)
        writes = dict(self.usb.writes)
        self.assertEqual(writes[0xE300], bytes([1, 3, 2]) * 64)
        self.assertEqual(writes[0xE480], bytes([1, 3, 2]) * 128)

    def test_encode_wire_pixels_swaps_and_pads_black(self):
        pixels = [(i, 100 + i, 200 + i) for i in range(26)]
        data = r.encode_wire_pixels(pixels, 64)
        self.assertEqual(len(data), 192)
        self.assertEqual(data[:6], bytes([0, 200, 100, 1, 201, 101]))
        self.assertEqual(data[:78], b"".join(bytes((p[0], p[2], p[1])) for p in pixels))
        self.assertEqual(data[78:], bytes(114))
        self.assertEqual(r.encode_wire_pixels([(1, 2, 3)], 1), bytes([1, 3, 2]))
        for bad_pixels, bad_wire in (([], 4), ([(0, 0, 0)] * 5, 4), ([(0, 0, 0)], 0),
                                     ([(0, 0, 0)], True), ([(0, 0, 0)], 2.0)):
            with self.subTest(pixels=len(bad_pixels), wire=bad_wire), self.assertRaises(ValueError):
                r.encode_wire_pixels(bad_pixels, bad_wire)

    def test_write_channel_pixels(self):
        channel = r.DEFAULT_CHANNELS[0]
        pixels = [(9, 8, 7)] * 26
        r.write_channel_pixels(self.usb, channel, pixels, 64)
        self.assertEqual(self.usb.writes, [(0xE300, bytes([9, 7, 8]) * 26 + bytes(114)), (channel.commit, b"\1")])
        self.usb.calls.clear()
        r.write_channel_pixels(self.usb, channel, pixels, brightness=3)
        self.assertEqual(self.usb.writes, [(0xE300, bytes([9, 7, 8]) * 26 + bytes(3 * 102)),
                                           (channel.brightness, b"\3"), (channel.commit, b"\1")])
        self.usb.calls.clear()
        for bad in (dict(wire_count=0), dict(wire_count=129), dict(wire_count=25), dict(brightness=9)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                r.write_channel_pixels(self.usb, channel, pixels, **bad)
        self.assertEqual(self.usb.calls, [])

    def test_write_live_channel_frames(self):
        channels = r.DEFAULT_CHANNELS[:2]
        gradient = [(i * 10, 0, 255 - i * 10) for i in range(26)]
        r.write_live_channel_frames(self.usb, {1: gradient, 2: (1, 2, 3)}, channels, 2,
                                    led_counts={1: 64})
        expected = [
            (0xE300, r.encode_wire_pixels(gradient, 64)), (channels[0].brightness, b"\2"),
            (channels[0].commit, b"\1"),
            (0xE480, bytes([1, 3, 2]) * 128), (channels[1].brightness, b"\2"), (channels[1].commit, b"\1"),
        ]
        self.assertEqual(self.usb.writes, expected)
        self.assertEqual(len(dict(self.usb.writes)[0xE300]), 192)
        self.assertEqual(len(dict(self.usb.writes)[0xE480]), 384)
        self.usb.calls.clear()
        r.write_live_channel_frames(self.usb, {2: (4, 5, 6)}, channels)
        self.assertEqual(self.usb.writes, [(0xE480, bytes([4, 6, 5]) * 128), (channels[1].commit, b"\1")])
        compat, direct = FakeUsb(), FakeUsb()
        r.write_live_frame(compat, (1, 2, 3), channels, 1, led_counts={1: 64})
        r.write_live_channel_frames(direct, {1: (1, 2, 3), 2: (1, 2, 3)}, channels, 1, led_counts={1: 64})
        self.assertEqual(compat.calls, direct.calls)
        with self.assertRaises(ValueError):
            r.write_live_channel_frames(self.usb, {1: gradient}, channels, 9)

    def test_probe_restore(self):
        seen = []

        def check(index):
            seen.append(index)
            latest = dict(self.usb.writes)
            for i, c in enumerate(r.DEFAULT_CHANNELS, 1):
                pixel = b"\0\xff\xdd" if i == index else bytes(3)
                self.assertEqual(latest[c.address], pixel * c.leds_const)
                self.assertEqual(latest[c.brightness], b"\0" if i == index else b"\x08")

        for fail in (False, True):
            seen.clear()
            wait = Mock(side_effect=RuntimeError if fail else None)
            if fail:
                with self.assertRaises(RuntimeError):
                    r.probe_channels(self.controller, sleep=wait, on_channel=check)
            else:
                self.assertEqual(r.probe_channels(self.controller, sleep=wait, on_channel=check),
                                 (1, 2, 3, 4))
            self.assertEqual(seen, [1] if fail else [1, 2, 3, 4])
            wait.assert_called_with(2.)
            latest = dict(self.usb.writes)
            for c in r.DEFAULT_CHANNELS:
                self.assertEqual(latest[c.address], bytes([c.address & 255]) * (3 * c.leds_const))
                for field in r.FIELDS:
                    addr = getattr(c, field)
                    self.assertEqual(latest[addr], bytes([addr & 255]))

    def test_wire(self):
        self.assertEqual(ct.sizeof(r.WinUsbSetupPacket), 8)
        for rgb, wire in (("ff0000", "ff0000"), ("00ff00", "0000ff"),
                          ("0044ff", "00ff44"), ("000000", "000000")):
            self.assertEqual(r.encode_wire_pixel(tuple(bytes.fromhex(rgb))), bytes.fromhex(wire))
        self.assertEqual([(label, bytes(rgb).hex()) for label, rgb in r.RGB_PRESETS], [
            ("Branco Quente", "ffb46b"), ("Branco Neutro", "ffffff"), ("Azul", "0044ff"),
            ("Ciano", "00ddff"), ("Verde", "00cc33"), ("Vermelho", "ff1010"),
            ("Roxo", "8800ff"), ("Âmbar", "ff6600"),
        ])

    def test_auto_capture(self):
        self.controller.set_color((0, 68, 255))
        self.assertTrue(self.usb.closed)
        self.assertEqual(self.usb.calls[0], ("read", 0xE021, 1))
        self.assertEqual(self.usb.writes[0], (0xE300, b"\x00\xff\x44" * 128))
        self.assertEqual(len(self.usb.writes), 40)
        self.assertEqual(self.store.load()[0].mode, 0x21)
        self.usb.values[0xE021] = 5
        self.assertFalse(r.capture_default_snapshot_if_needed(self.usb, self.store))
        self.assertEqual(self.store.load()[0].mode, 0x21)

    def test_already_static(self):
        for c in r.DEFAULT_CHANNELS:
            self.usb.values.update({c.mode: 1, c.speed: 0, c.direction: 0, c.brightness: 0})
        self.assertFalse(self.controller.capture_snapshot_if_needed())
        self.assertFalse(self.store.exists())
        self.usb.values[0xE052] = 1
        self.assertTrue(self.controller.capture_snapshot_if_needed())

    def test_restore(self):
        self.controller.capture_snapshot_if_needed()
        self.assertTrue(self.controller.restore_default())
        expected = []
        for c in r.DEFAULT_CHANNELS:
            expected.extend((a, bytes([a & 255])) for a in (c.mode, c.speed, c.direction, c.brightness))
            expected.append((c.commit, b"\x01"))
        self.assertEqual(self.usb.writes, expected)

    def test_factory_defaults(self):
        self.assertFalse(self.controller.has_default_snapshot())
        self.assertTrue(self.controller.can_restore_default())
        self.assertTrue(self.controller.restore_default())
        expected = []
        for channel, mode in zip(r.DEFAULT_CHANNELS, (5, 5, 1, 1)):
            expected.extend([
                (channel.mode, bytes([mode])), (channel.speed, bytes(1)),
                (channel.direction, bytes(1)), (channel.brightness, bytes(1)),
                (channel.commit, bytes([1])),
            ])
        self.assertEqual(self.usb.writes, expected)

    def test_no_fallback(self):
        controller = r.RgbController(lambda: self.usb, self.store, fallback_states=None)
        self.assertFalse(controller.can_restore_default())
        self.assertFalse(controller.restore_default())
        self.assertEqual(self.usb.calls, [])

    def test_invalid_data(self):
        self.controller.fallback_states = None
        self.controller.capture_snapshot_if_needed()
        data = json.loads(self.store.path.read_text())
        for bad in (-1, 256, True, "2"):
            data["channels"][0]["mode"] = bad
            self.store.path.write_text(json.dumps(data))
            self.assertFalse(self.controller.restore_default())
        self.assertEqual(self.usb.writes, [])

    def test_approved_modes_use_one_commit_per_channel(self):
        modes = {
            "static": (1, (1, 1, 1, 1), 0),
            "default": (0, (5, 5, 1, 1), 0),
            "breathing": (1, (2, 2, 2, 2), 1),
            "breathing_rainbow": (0, (6, 6, 6, 6), 1),
            "staggered": (1, (0x18,) * 4, 1),
        }
        self.assertEqual(tuple(modes), tuple(key for key, _ in r.RGB_MODES))
        for key, (writes_color, modes_by_channel, speed) in modes.items():
            with self.subTest(mode=key), patch.object(r, "send_commit_packet") as global_commit:
                usb = FakeUsb()
                r.apply_hardware_mode(usb, key, brightness=3)
                global_commit.assert_not_called()
                expected = []
                for channel, mode in zip(r.DEFAULT_CHANNELS, modes_by_channel):
                    if writes_color:
                        pixel = bytes.fromhex("00ff44")
                        payload = pixel * channel.leds_const
                        if key == "staggered" and channel.leds_const == 128:
                            payload = (pixel + bytes.fromhex("00ffdd")) * 64
                        expected.append((channel.address, payload))
                    expected.extend([
                        (channel.mode, bytes([mode])), (channel.speed, bytes([speed])),
                        (channel.direction, b"\x00"), (channel.brightness, b"\x03"),
                        (channel.commit, b"\x01"),
                    ])
                self.assertEqual(usb.writes, expected)
                self.assertEqual(usb.calls[0], ("read", 0xB500, 5))
                self.assertEqual(usb.calls.count(("read", 0xE0A2, 8)), 4)

    def test_native_brightness_and_off(self):
        registers = (0xE029, 0xE039, 0xE049, 0xE059)
        for level in (4, 3, 2, 1, 0, 8):
            with self.subTest(brightness=level):
                usb = FakeUsb()
                r.apply_static_color(usb, (1, 2, 3), brightness=level)
                self.assertEqual([(a, data) for a, data in usb.writes if a in registers],
                                 [(a, bytes([level])) for a in registers])
        with patch.object(r, "send_commit_packet") as global_commit:
            self.controller.turn_off()
            global_commit.assert_not_called()
        self.assertEqual(self.store.load()[0].mode, 0x21)
        self.assertEqual(dict(self.usb.writes), {
            address: value
            for channel in r.DEFAULT_CHANNELS
            for address, value in (
                (channel.address, bytes(channel.leds_const * 3)), (channel.mode, b"\x01"),
                (channel.speed, b"\x00"), (channel.direction, b"\x00"),
                (channel.brightness, b"\x08"), (channel.commit, b"\x01"),
            )
        })

    def test_invalid_brightness_and_mode_do_not_touch_hardware(self):
        for key in ("static", "default", "off"):
            for invalid in (5, 7, -1, "4", 4.0, False):
                with self.subTest(key=key, brightness=invalid), self.assertRaises(ValueError):
                    r.apply_hardware_mode(self.usb, key, brightness=invalid)
        with self.assertRaises(ValueError):
            r.apply_hardware_mode(self.usb, "unsupported")
        self.assertEqual(self.usb.calls, [])

    def test_staggered_palette_and_custom_color(self):
        colors = [rgb for _, rgb in r.RGB_PRESETS]
        self.assertEqual([r.staggered_secondary_color(rgb) for rgb in colors],
                         [colors[i] for i in (7, 2, 3, 6, 3, 7, 3, 5)])
        self.assertEqual(r.staggered_secondary_color((1, 2, 3)), (254, 253, 252))

    def test_default_overrides_brightness_without_changing_snapshot(self):
        self.controller.capture_snapshot_if_needed()
        before = self.store.load()
        self.assertTrue(self.controller.set_mode("default", brightness=4))
        writes = dict(self.usb.writes)
        for channel, saved in zip(r.DEFAULT_CHANNELS, before):
            self.assertEqual(writes[channel.mode], bytes([saved.mode]))
            self.assertEqual(writes[channel.speed], bytes([saved.speed]))
            self.assertEqual(writes[channel.direction], bytes([saved.direction]))
            self.assertEqual(writes[channel.brightness], b"\x04")
        self.assertEqual(self.store.load(), before)

    def test_restore_uses_fallback_after_switching_from_a_forced_state(self):
        for channel in r.DEFAULT_CHANNELS:
            self.usb.values.update({channel.mode: 1, channel.speed: 0,
                                    channel.direction: 0, channel.brightness: 8})
        self.controller.set_mode("breathing", brightness=3)
        self.usb.values.update({address: data[0] for address, data in self.usb.writes})
        self.controller.set_mode("staggered", brightness=3)
        self.assertFalse(self.store.exists())
        self.assertTrue(self.controller.restore_default(brightness=3))
        writes = dict(self.usb.writes)
        self.assertEqual([writes[channel.mode] for channel in r.DEFAULT_CHANNELS],
                         [b"\x05", b"\x05", b"\x01", b"\x01"])

    def test_probe_cli(self):
        with patch("desk_ctrl.app.RgbController", return_value=self.controller), patch("builtins.print") as output:
            self.assertEqual(main(["--probe-rgb"]), 0)
        result = json.loads(output.call_args.args[0])
        self.assertEqual(len(result["channels"]), 4)
        self.assertEqual(len(result["registers"]), 12)
        self.assertEqual(len(self.usb.calls), 28)
        self.assertFalse(self.store.exists())
        self.assertEqual(self.usb.writes, [])
        self.assertTrue(self.usb.closed)
