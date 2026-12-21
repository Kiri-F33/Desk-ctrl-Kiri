"""Racing telemetry over local UDP: Forza "Data Out" parser and RGB frame renderer (stdlib only)."""

from dataclasses import dataclass
import math
import select
import socket
import struct


FORZA_PACKET_SIZE = 324
DEFAULT_TELEMETRY_PORT = 5300
BOOST_FULL_SCALE_PSI = 25.0
STRONG_BRAKE = 180 / 255
PUDDLE_THRESHOLD = 0.15
SHIFT_LIGHT_RATIO = 0.93
SHIFT_LIGHT_HZ = 10.0
ARGB_BALANCE = (1.0, 0.88, 0.78)

RGB = tuple[int, int, int]


@dataclass(frozen=True)
class TelemetrySample:
    """One telemetry reading. `boost` is normalized to 0..1 (Forza PSI / 25 PSI, clamped)."""

    active: bool
    rpm_ratio: float
    boost: float
    brake: float
    puddle: float
    slip: float
    gear: int
    speed_mps: float


def _clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


def parse_forza_packet(data: bytes) -> TelemetrySample | None:
    """Parse a 324-byte Forza Horizon 'Data Out' datagram (little-endian); None when invalid."""
    if not isinstance(data, (bytes, bytearray, memoryview)) or len(data) != FORZA_PACKET_SIZE:
        return None
    is_race_on, = struct.unpack_from("<i", data, 0)
    max_rpm, idle_rpm, current_rpm = struct.unpack_from("<3f", data, 8)
    slip_ratios = struct.unpack_from("<4f", data, 84)
    puddles = struct.unpack_from("<4f", data, 132)
    speed, = struct.unpack_from("<f", data, 256)
    boost_psi, = struct.unpack_from("<f", data, 284)
    brake_raw, = struct.unpack_from("<B", data, 316)
    gear, = struct.unpack_from("<B", data, 319)
    values = (max_rpm, idle_rpm, current_rpm, speed, boost_psi, *slip_ratios, *puddles)
    if not all(math.isfinite(v) for v in values):
        return None
    if max_rpm <= 0:
        rpm_ratio = 0.0
    else:
        rpm_ratio = _clamp((current_rpm - idle_rpm) / max(1.0, max_rpm - idle_rpm))
    return TelemetrySample(
        active=is_race_on == 1,
        rpm_ratio=rpm_ratio,
        boost=_clamp(boost_psi / BOOST_FULL_SCALE_PSI),
        brake=brake_raw / 255.0,
        puddle=_clamp(max(puddles)),
        slip=max(abs(v) for v in slip_ratios),
        gear=gear,
        speed_mps=speed,
    )


MAX_DRAIN_DATAGRAMS = 256  # por leitura; o Forza manda no máximo ~60 por segundo

# Extensible registry: future protocols (e.g. "f1_2019") plug in here.
TELEMETRY_PROTOCOLS = {"forza": parse_forza_packet}


class UdpTelemetryProvider:
    """Non-blocking local UDP receiver that always returns the newest valid sample."""

    def __init__(self, port=DEFAULT_TELEMETRY_PORT, protocol="forza", host="127.0.0.1"):
        if protocol not in TELEMETRY_PROTOCOLS:
            raise ValueError(f"Protocolo de telemetria desconhecido: {protocol}")
        self.port = port
        self.host = host
        self.parser = TELEMETRY_PROTOCOLS[protocol]
        self._sock = None

    def open(self):
        self.close()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind((self.host, self.port))
            sock.setblocking(False)
        except OSError as error:
            sock.close()
            raise OSError(error.errno, f"Porta UDP {self.port} indisponível para a telemetria "
                                       f"(já em uso?): {error.strerror or error}") from error
        self._sock = sock
        self.port = sock.getsockname()[1]

    def read(self, timeout_s=0.0):
        sock = self._sock
        if sock is None:
            raise OSError("Telemetria UDP fechada")
        if timeout_s > 0 and not select.select([sock], [], [], timeout_s)[0]:
            return None
        latest = None
        # Limite: uma rajada sem fim de pacotes não pode prender quem chama (nem impedir a parada).
        for _ in range(MAX_DRAIN_DATAGRAMS):
            try:
                data = sock.recv(2048)
            except BlockingIOError:
                break
            except ConnectionResetError:  # Windows reports stale ICMP errors on UDP sockets
                continue
            sample = self.parser(data)
            if sample is not None:
                latest = sample
        return latest

    def close(self):
        sock, self._sock = self._sock, None
        if sock is not None:
            sock.close()


def _balanced(rgb):
    return tuple(max(0, min(255, round(v * gain))) for v, gain in zip(rgb, ARGB_BALANCE))


def _scale(rgb, factor):
    return tuple(v * factor for v in rgb)


def _mix(a, b, t):
    t = _clamp(t)
    return tuple(x + (y - x) * t for x, y in zip(a, b))


CALM_STRIP = (20.0, 28.0, 44.0)
CALM_SOLID = (26.0, 24.0, 34.0)
GREEN, AMBER, RED = (0.0, 220.0, 40.0), (255.0, 170.0, 0.0), (255.0, 20.0, 0.0)
SHIFT_BLUE, SHIFT_WHITE = (0.0, 90.0, 255.0), (255.0, 255.0, 255.0)
PUDDLE_COLOR = (0.0, 170.0, 255.0)
BRAKE_COLOR = (255.0, 0.0, 0.0)
ENGINE_BASE, ENGINE_HOT = (30.0, 110.0, 70.0), (255.0, 130.0, 20.0)
BOOST_BLUE, BOOST_PURPLE = (20.0, 70.0, 255.0), (150.0, 30.0, 255.0)


def _bar_color(position):
    if position < 0.60:
        return GREEN
    return AMBER if position < 0.85 else RED


def render_telemetry_frames(sample, strip_leds, strip_reverse=False, now=0.0):
    """Return (strip_pixels, solid_color) with the ARGB balance already applied."""
    if type(strip_leds) is not int or strip_leds < 1:
        raise ValueError("Quantidade de LEDs da fita inválida")
    if sample is None or not sample.active:
        strip = [CALM_STRIP] * strip_leds
        solid = CALM_SOLID
        if strip_reverse:
            strip = strip[::-1]
        return [_balanced(p) for p in strip], _balanced(solid)

    ratio = _clamp(sample.rpm_ratio)
    lit = ratio * strip_leds
    full = int(lit)
    strip = []
    for i in range(strip_leds):
        position = i / (strip_leds - 1) if strip_leds > 1 else 0.0
        color = _bar_color(position)
        if i < full:
            strip.append(color)
        elif i == full:
            strip.append(_scale(color, lit - full))
        else:
            strip.append((0.0, 0.0, 0.0))
    shift = ratio > SHIFT_LIGHT_RATIO
    if shift:
        phase_on = int(now * SHIFT_LIGHT_HZ * 2) % 2 == 0
        strip = [SHIFT_BLUE if phase_on else SHIFT_WHITE] * strip_leds
    puddle = sample.puddle if sample.puddle > PUDDLE_THRESHOLD else 0.0
    if puddle:
        strip = [_mix(p, PUDDLE_COLOR, 0.7 * puddle) for p in strip]
    hard_brake = sample.brake > STRONG_BRAKE
    if hard_brake:  # Applied after every overlay so no blue or green leaks into the brake red.
        pulse = 0.8 + 0.2 * math.sin(now * math.tau * SHIFT_LIGHT_HZ)
        tail = max(1, strip_leds // 5)
        for i in range(tail):
            strip[i] = _scale(BRAKE_COLOR, pulse)
    if strip_reverse:
        strip = strip[::-1]

    solid = _mix(ENGINE_BASE, ENGINE_HOT, ratio * 0.6)
    boost = _clamp(sample.boost)
    if boost:
        boosted = _mix(BOOST_BLUE, BOOST_PURPLE, (boost - 0.5) * 2)
        solid = _mix(solid, boosted, min(1.0, boost * 2))
    if puddle:
        solid = _mix(solid, PUDDLE_COLOR, 0.7 * puddle)
    if hard_brake:
        solid = _scale(BRAKE_COLOR, pulse)  # Replaces the mix: any leftover boost blue reads as pink.
    return [_balanced(p) for p in strip], _balanced(solid)
