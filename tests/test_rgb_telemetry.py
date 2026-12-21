from pathlib import Path
import socket
import struct
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from desk_ctrl import rgb_telemetry as tel


def packet(race_on=1, max_rpm=8000., idle_rpm=1000., rpm=4500., brake=0, puddle=0., boost=0.,
           gear=3, slip=0., speed=30., size=324):
    data = bytearray(324)
    struct.pack_into("<i", data, 0, race_on)
    struct.pack_into("<3f", data, 8, max_rpm, idle_rpm, rpm)
    struct.pack_into("<4f", data, 84, slip, -slip, 0., 0.)
    struct.pack_into("<4f", data, 132, 0., puddle, 0., 0.)
    struct.pack_into("<f", data, 256, speed)
    struct.pack_into("<f", data, 284, boost)
    data[316] = brake
    data[319] = gear
    return bytes(data[:size]) if size <= 324 else bytes(data) + bytes(size - 324)


def sample(**changes):
    values = dict(active=True, rpm_ratio=0., boost=0., brake=0., puddle=0., slip=0., gear=3, speed_mps=30.)
    values.update(changes)
    return tel.TelemetrySample(**values)


def render(s, leds=26, reverse=False, now=0.):
    return tel.render_telemetry_frames(s, leds, reverse, now)


class ParserTests(unittest.TestCase):
    def test_active_and_inactive(self):
        on = tel.parse_forza_packet(packet(race_on=1))
        off = tel.parse_forza_packet(packet(race_on=0))
        self.assertTrue(on.active)
        self.assertFalse(off.active)
        self.assertFalse(tel.parse_forza_packet(packet(race_on=2)).active)

    def test_fields(self):
        s = tel.parse_forza_packet(packet(rpm=4500., brake=255, puddle=.4, boost=12.5, gear=5,
                                          slip=1.7, speed=41.5))
        self.assertAlmostEqual(s.rpm_ratio, (4500 - 1000) / (8000 - 1000), places=6)
        self.assertEqual(s.brake, 1.)
        self.assertAlmostEqual(s.puddle, .4, places=6)
        self.assertAlmostEqual(s.boost, .5)
        self.assertEqual(s.gear, 5)
        self.assertAlmostEqual(s.slip, 1.7, places=6)
        self.assertAlmostEqual(s.speed_mps, 41.5)
        self.assertAlmostEqual(tel.parse_forza_packet(packet(brake=180)).brake, 180 / 255)

    def test_clamping(self):
        self.assertEqual(tel.parse_forza_packet(packet(rpm=20000.)).rpm_ratio, 1.)
        self.assertEqual(tel.parse_forza_packet(packet(rpm=100.)).rpm_ratio, 0.)
        self.assertEqual(tel.parse_forza_packet(packet(max_rpm=0.)).rpm_ratio, 0.)
        self.assertEqual(tel.parse_forza_packet(packet(max_rpm=-5.)).rpm_ratio, 0.)
        self.assertEqual(tel.parse_forza_packet(packet(boost=100.)).boost, 1.)
        self.assertEqual(tel.parse_forza_packet(packet(boost=-8.)).boost, 0.)
        self.assertEqual(tel.parse_forza_packet(packet(puddle=7.)).puddle, 1.)
        self.assertEqual(tel.parse_forza_packet(packet(puddle=-1.)).puddle, 0.)
        # idle >= max keeps the divisor at one instead of dividing by zero.
        self.assertEqual(tel.parse_forza_packet(packet(max_rpm=1000., idle_rpm=1000., rpm=1000.)).rpm_ratio, 0.)

    def test_rejects_wrong_size_and_non_finite(self):
        for size in (0, 100, 323, 325, 512):
            self.assertIsNone(tel.parse_forza_packet(packet(size=size)), size)
        self.assertIsNone(tel.parse_forza_packet(None))
        self.assertIsNone(tel.parse_forza_packet("x" * 324))
        for kwargs in (dict(rpm=float("nan")), dict(max_rpm=float("inf")), dict(boost=float("nan")),
                       dict(puddle=float("-inf")), dict(slip=float("nan")), dict(speed=float("inf")),
                       dict(idle_rpm=float("nan"))):
            self.assertIsNone(tel.parse_forza_packet(packet(**kwargs)), kwargs)

    def test_registry(self):
        self.assertIs(tel.TELEMETRY_PROTOCOLS["forza"], tel.parse_forza_packet)
        with self.assertRaises(ValueError):
            tel.UdpTelemetryProvider(protocol="f1_2019")


class RenderTests(unittest.TestCase):
    def test_calm_when_not_racing(self):
        for s in (None, sample(active=False, rpm_ratio=1., brake=1., puddle=1.)):
            strip, solid = render(s)
            self.assertEqual(len(strip), 26)
            self.assertEqual(len(set(strip)), 1)
            self.assertTrue(all(0 < c <= 60 for c in strip[0]), strip[0])
            self.assertTrue(all(0 < c <= 60 for c in solid), solid)
        self.assertEqual(render(None, 8, now=1.0), render(sample(active=False), 8, now=2.5))
        self.assertEqual(render(None, 5, reverse=True)[0], render(None, 5)[0])

    def test_rpm_bar_is_proportional_and_green_amber_red(self):
        for ratio, lit in ((0., 0), (.5, 13), (.9, 24)):
            strip, _ = render(sample(rpm_ratio=ratio))
            self.assertEqual(sum(1 for p in strip if any(p)), lit, ratio)
            self.assertEqual([any(p) for p in strip], [i < lit for i in range(26)])
        strip, _ = render(sample(rpm_ratio=.9))
        green, amber, red = strip[2], strip[18], strip[22]
        self.assertTrue(green[1] > green[0] and green[1] > 100)
        self.assertTrue(amber[0] > 200 and 80 < amber[1] < 200)
        self.assertTrue(red[0] > 200 and red[1] < 40)
        half, _ = render(sample(rpm_ratio=.51))
        self.assertTrue(all(p[1] > 100 for p in half[:13]))
        # The tip LED is partially lit.
        tip, _ = render(sample(rpm_ratio=.5 + .5 / 26))
        self.assertTrue(0 < max(tip[13]) < max(tip[12]))

    def test_shift_light_pulses_above_93_percent(self):
        quiet, _ = render(sample(rpm_ratio=.93), now=0.)
        self.assertTrue(any(p == (0, 0, 0) for p in quiet))
        frames = [render(sample(rpm_ratio=.95), now=t)[0] for t in (0., .05, .1, .15)]
        for strip in frames:
            self.assertEqual(len(set(strip)), 1)
            self.assertTrue(all(p[2] > 150 for p in strip))
        self.assertNotEqual(frames[0], frames[1])
        self.assertEqual(frames[0], frames[2])
        self.assertEqual(frames[1], frames[3])
        blue, white = frames[0][0], frames[1][0]
        self.assertTrue(blue[0] < 20 and white[0] > 200)

    def test_strong_brake_flashes_the_tail(self):
        calm, _ = render(sample(rpm_ratio=.5, brake=180 / 255))
        hard, solid = render(sample(rpm_ratio=.5, brake=181 / 255))
        self.assertEqual(calm, render(sample(rpm_ratio=.5))[0])
        self.assertNotEqual(calm, hard)
        for p in hard[:5]:
            self.assertTrue(p[0] > 150 and p[1] < 20 and p[2] < 20, p)
        self.assertEqual(hard[5:], calm[5:])
        self.assertTrue(solid[0] > 150 and solid[0] > solid[2] * 2)
        # Pulsing: intensity changes over time but stays intense.
        values = {render(sample(rpm_ratio=.5, brake=1.), now=t / 100)[0][0][0] for t in range(10)}
        self.assertGreater(len(values), 1)
        self.assertTrue(all(v > 150 for v in values))

    def test_hard_brake_is_pure_red_over_boost_puddle_and_shift_light(self):
        worst = sample(rpm_ratio=.98, boost=1., brake=1., puddle=1.)
        for now in (t / 100 for t in range(20)):  # both shift-light phases and the whole brake pulse
            for reverse in (False, True):
                strip, solid = render(worst, reverse=reverse, now=now)
                tail = strip[-5:] if reverse else strip[:5]
                for r, g, b in [*tail, solid]:
                    self.assertTrue(r > 0 and g == 0 and b == 0, (now, reverse, (r, g, b)))

    def test_puddle_overlay_is_proportional(self):
        dry, dry_solid = render(sample(rpm_ratio=.5, puddle=.15))
        self.assertEqual(dry, render(sample(rpm_ratio=.5))[0])
        light, light_solid = render(sample(rpm_ratio=.5, puddle=.3))
        deep, deep_solid = render(sample(rpm_ratio=.5, puddle=1.))
        self.assertNotEqual(dry, light)
        self.assertLess(light[0][2], deep[0][2])
        self.assertTrue(deep[0][2] > deep[0][0])
        self.assertTrue(deep_solid[2] > light_solid[2] > dry_solid[2])
        # Empty LEDs also receive the water tint.
        self.assertTrue(deep[-1][2] > 0 and render(sample(rpm_ratio=.5))[0][-1] == (0, 0, 0))

    def test_strip_reverse(self):
        s = sample(rpm_ratio=.5, brake=1.)
        forward, solid = render(s)
        backward, solid_back = render(s, reverse=True)
        self.assertEqual(backward, forward[::-1])
        self.assertEqual(solid, solid_back)
        self.assertTrue(forward[0][0] > 150 and backward[-1][0] > 150)

    def test_boost_drives_the_watercooler_color(self):
        base = render(sample(rpm_ratio=.3))[1]
        mid = render(sample(rpm_ratio=.3, boost=.5))[1]
        full = render(sample(rpm_ratio=.3, boost=1.))[1]
        self.assertTrue(mid[2] > base[2])
        self.assertTrue(mid[2] > mid[0] and mid[2] > mid[1])  # electric blue
        self.assertTrue(full[0] > mid[0] and full[2] > 150)  # purple
        self.assertTrue(full[1] < mid[1])

    def test_argb_balance_is_applied(self):
        strip, _ = render(sample(rpm_ratio=.9), 10)
        self.assertEqual(strip[0], (0, round(220 * .88), round(40 * .78)))

    def test_single_led_and_validation(self):
        strip, solid = render(sample(rpm_ratio=1.), 1)
        self.assertEqual(len(strip), 1)
        for bad in (0, -1, True, 2.5):
            with self.assertRaises(ValueError):
                render(sample(), bad)


class ProviderTests(unittest.TestCase):
    def open_provider(self):
        provider = tel.UdpTelemetryProvider(port=0)
        provider.open()
        self.addCleanup(provider.close)
        self.assertNotEqual(provider.port, 0)
        return provider

    def send(self, provider, *datagrams):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            for data in datagrams:
                sender.sendto(data, ("127.0.0.1", provider.port))

    def test_drains_queue_and_keeps_newest_valid(self):
        provider = self.open_provider()
        self.assertIsNone(provider.read())
        self.send(provider, packet(rpm=2000.), packet(rpm=3000.), b"junk", packet(rpm=6000.),
                  packet(size=100))
        got = provider.read(timeout_s=1.0)
        self.assertAlmostEqual(got.rpm_ratio, (6000 - 1000) / 7000, places=6)
        self.assertIsNone(provider.read())

    def test_timeout_waits_with_select_and_returns_none(self):
        provider = self.open_provider()
        with patch.object(tel.select, "select", wraps=tel.select.select) as select:
            self.assertIsNone(provider.read(timeout_s=.02))
            select.assert_called_once()
            select.reset_mock()
            provider.read()
            select.assert_not_called()

    def test_close_releases_the_port_and_is_idempotent(self):
        provider = self.open_provider()
        port = provider.port
        provider.close()
        provider.close()
        with self.assertRaises(OSError):
            provider.read()
        again = tel.UdpTelemetryProvider(port=port)
        again.open()
        again.close()

    def test_flood_does_not_trap_the_reader(self):
        provider = self.open_provider()
        calls = []

        class Endless:
            def recv(self, size):
                calls.append(size)
                return packet(rpm=3000.)

            def close(self):
                pass

        provider._sock, real = Endless(), provider._sock
        self.addCleanup(real.close)
        self.assertIsNotNone(provider.read())
        self.assertEqual(len(calls), tel.MAX_DRAIN_DATAGRAMS)

    def test_busy_port_has_friendly_error_and_does_not_leak(self):
        first = self.open_provider()
        second = tel.UdpTelemetryProvider(port=first.port)
        with self.assertRaises(OSError) as raised:
            second.open()
        self.assertIn(str(first.port), str(raised.exception))
        self.assertIn("Porta UDP", str(raised.exception))
        self.assertIsNone(second._sock)

    def test_reopen_replaces_the_socket(self):
        provider = self.open_provider()
        first = provider._sock
        provider.open()
        self.assertIsNot(provider._sock, first)
        self.assertEqual(first.fileno(), -1)

    def test_connection_reset_is_ignored(self):
        provider = self.open_provider()
        items = iter([ConnectionResetError(), packet(rpm=5000.), BlockingIOError()])

        class FakeSocket:
            def recv(self, size):
                item = next(items)
                if isinstance(item, Exception):
                    raise item
                return item

            def close(self):
                pass

        real, provider._sock = provider._sock, FakeSocket()
        real.close()
        self.assertAlmostEqual(provider.read().rpm_ratio, 4000 / 7000, places=6)


if __name__ == "__main__":
    unittest.main()
