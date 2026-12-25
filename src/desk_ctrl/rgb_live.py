"""On-demand MS-ARGB streaming. Native resources belong to the capture thread."""

import colorsys
import ctypes as ct
from contextlib import ExitStack
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
import json
import logging
import math
import os
from pathlib import Path
import struct
import threading
import time
from uuid import UUID, uuid4

from . import ajazz_wireless, screens
from .music_bars import SoundBars
from .rgb_ms_argb import (
    DEFAULT_CHANNELS, RGB_BRIGHTNESS_LEVELS, prepare_live_stream, selected_channels,
    validate_channel_led_counts, validate_live_brightness, write_live_channel_frames, write_live_frame,
)
from .rgb_telemetry import UdpTelemetryProvider, render_telemetry_frames
from .win32_common import Guid, bind, get_app_data_dir
from .wmi_brightness import Wmi


log = logging.getLogger(__name__)

EXTRA_LEDS = 64  # detalhe da faixa mandada ao teclado quando não há fita no canal 1
KEYS_FLOOR = 100  # brilho mínimo da cor no teclado: com tema escuro, as teclas pareciam apagadas
KEYS_BLACK = 12  # a tela preta conta como este cinza: branco bem fraco, sem cor
# (brilho da tela, brilho nas teclas) do que tem cor
_KEYS_CURVE = ((0, KEYS_FLOOR), (16, 114), (46, 119), (255, 255))
_GRAY_FLOOR = 28  # o cinza acende pouco: daqui até 255, na proporção da luz da tela
# De cinza a cor, pela saturação em luz linear: o neutro tingido chega a .2 (`_TINT_MAX`).
_COLORED = (.22, .68)  # no claro o fim desce (`keys_rgb`): pastel é cor
_BRIGHT = (96, 128)  # do brilho em que a claridade não conta ao de "ponto claro"
_DIM = 16  # abaixo deste brilho da tela a cor passa, aos poucos, a valer como cinza
_SAT_CUT = .8  # quanto do menor canal a Saturação 100 tira
_DIMMEST = .2  # quanto sobra da luz com a Intensidade em 0
_TAUS = (.05, .28, 1.3)  # segundos da suavização com a Suavidade em 0, 40 e 100
# max-min em sRGB: de "cinza" a "cor de verdade". No escuro a diferença vale até `_DARK_BOOST` vezes
# mais (azul-marinho é cor), mas nunca até `_CHROMA[0]`: cinza tingido não vira cor.
_CHROMA = (32, 64)
_DARK_BOOST, _DARK_VALUE = 3, (48, 128)  # `croma * min(3, 128 / max(brilho, 48))`
_BOOSTED = (44, 74)  # de "cinza" a "cor", já com o reforço do escuro
_EDGE = 35  # croma sem reforço a partir do qual o reforço vale inteiro
# Na divisa, a zona fica como estava enquanto este tanto de croma a mais explicar o quadro
# anterior: sem isto, um ponto oscilando um nível pisca a luz.
_STICK = 2
_SHARE = (.02, .15)  # parte da zona com cor: de "só o neutro" a "só a cor"
# O tom que vence é o que ocupa mais pontos. Abaixo de `_CHROMA[1]` (cor apagada) o ponto vale um
# quarto; a viveza soma no máximo a metade, e só decide quando as áreas são parecidas.
_DULL, _VIVID = .25, .5
_HOLD = .1  # quanto outro tom precisa ganhar do atual: sem isto, a cor pula com a divisa quase ao meio
_TINT, _TINT_MAX = .45, .2  # quanto do tom da tela o neutro leva
EXTRA_PERIOD_S = 1 / 30  # teclados e mouses não acompanham mais que isto
DXGI_RETRY_S = 30  # a captura reserva gasta várias vezes mais CPU que a rápida
SCREEN_RETRY_S = 1  # com as duas capturas perdidas: de quanto em quanto tempo tentar de novo
SCREEN_CHECK_S = 2  # de quanto em quanto tempo confere se o monitor escolhido ligou ou desligou
SENSOR_MISSES = 5  # leituras seguidas sem temperatura (uma por segundo) até desistir
LHM_TIMEOUT_MS = 1000  # menos que a espera de `RgbLiveEngine.stop`
MUSIC_REMEMBER_S = 4  # a luz é medida pelo som mais forte destes segundos: volume baixo também serve
MUSIC_QUIET = .02  # abaixo disto é chiado, e não música
SOURCE_CHECK_S = 1  # de quanto em quanto tempo confere se a saída de som do Windows mudou
SOURCE_LIST_S = 2  # o Windows leva milésimos para listar os aparelhos de som

LIVE_RGB_MODES = (
    ("ambilight", "Ambilight"), ("music", "Música"),
    ("temp_gpu", "Temp. GPU"), ("temp_cpu", "Temp. CPU"), ("telemetry", "Corrida (UDP)"),
)
LIVE_RGB_MODE_KEYS = frozenset(k for k, _ in LIVE_RGB_MODES)


AMBILIGHT_ZONES = (
    ("full", "Tela inteira"), ("left", "Esquerda"), ("center", "Centro"), ("right", "Direita"),
)
AMBILIGHT_ZONE_KEYS = frozenset(k for k, _ in AMBILIGHT_ZONES)


def _validate_zone(zone):
    if not isinstance(zone, str) or zone not in AMBILIGHT_ZONE_KEYS:
        raise ValueError("Zona do Ambilight inválida")
    return zone


def _validate_physical_leds(physical, wire_counts):
    counts = validate_channel_led_counts(physical)
    for ch, count in counts.items():
        wire = wire_counts.get(ch, DEFAULT_CHANNELS[ch - 1].leds_const)
        if count > wire:
            raise ValueError(f"Canal {ch}: LEDs físicos ({count}) excedem o fio ({wire})")
    return counts


def _valid_level(value):
    return type(value) is int and 0 <= value <= 100


@dataclass(frozen=True)
class AmbilightLook:
    """Os ajustes da luz do Ambilight, de 0 a 100."""
    intensity: int = 100
    saturation: int = 60
    smoothness: int = 40

    def __post_init__(self):
        for name in ("intensity", "saturation", "smoothness"):
            if not _valid_level(getattr(self, name)):
                raise ValueError(f"{name} deve ser um inteiro de 0 a 100")


@dataclass(frozen=True)
class RgbLiveConfig:
    active_channels: tuple[int, ...] = (1, 2, 3, 4)
    channel_led_counts: Mapping[int, int] = field(default_factory=dict, hash=False)
    ambilight_zone: str = "full"
    channel_physical_leds: Mapping[int, int] = field(default_factory=dict, hash=False)
    ambilight_reverse: bool = False
    telemetry_reverse: bool = False
    telemetry_port: int = 5300
    use_openrgb: bool = True
    use_ajazz: bool = True
    music_source: str = ""  # aparelho de som do modo Música; vazio: a saída padrão do Windows
    ambilight_monitor: str = ""  # código estável do monitor do Ambilight; vazio: o principal
    ambilight_intensity: int = 100
    ambilight_saturation: int = 60
    ambilight_smoothness: int = 40

    def __post_init__(self):
        _validate_zone(self.ambilight_zone)
        counts = validate_channel_led_counts(self.channel_led_counts)
        object.__setattr__(self, "channel_led_counts", MappingProxyType(counts))
        physical = _validate_physical_leds(self.channel_physical_leds, counts)
        object.__setattr__(self, "channel_physical_leds", MappingProxyType(physical))
        for name in ("ambilight_reverse", "telemetry_reverse", "use_openrgb", "use_ajazz"):
            if type(getattr(self, name)) is not bool:
                raise ValueError(f"{name} deve ser booleano")
        if type(self.telemetry_port) is not int or not 1024 <= self.telemetry_port <= 65535:
            raise ValueError("Porta UDP deve estar entre 1024 e 65535")
        if not isinstance(self.music_source, str):
            raise ValueError("Aparelho de som inválido")
        if not isinstance(self.ambilight_monitor, str):
            raise ValueError("Monitor do Ambilight inválido")
        AmbilightLook(  # valida os três ajustes
            self.ambilight_intensity, self.ambilight_saturation, self.ambilight_smoothness)
        selected_channels(self.active_channels)
        object.__setattr__(self, "active_channels", tuple(sorted(set(self.active_channels))))

    @property
    def look(self) -> AmbilightLook:
        return AmbilightLook(
            self.ambilight_intensity, self.ambilight_saturation, self.ambilight_smoothness)

    def wire_count(self, channel_index):
        return self.channel_led_counts.get(channel_index, DEFAULT_CHANNELS[channel_index - 1].leds_const)

    def physical_count(self, channel_index):
        return self.channel_physical_leds.get(channel_index, self.wire_count(channel_index))


def _load_look(data):
    """Os três ajustes; o que faltar ou vier estranho fica o de fábrica, só naquele campo."""
    found = {name: data.get(f"ambilight_{name}") for name in ("intensity", "saturation",
                                                             "smoothness")}
    return AmbilightLook(**{name: value for name, value in found.items() if _valid_level(value)})


def _load_counts(data, key):
    counts = data.get(key, {})
    if not isinstance(counts, dict) or counts.keys() - {"1", "2", "3", "4"}:
        raise ValueError("Canais inválidos")
    return {int(k): v for k, v in counts.items()}


class RgbConfigStore:
    def __init__(self, path: Path | None = None):
        self.path = path or get_app_data_dir() / "rgb_config.json"

    def load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if type(data["version"]) is int and data["version"] == 1:
                legacy_reverse = data.get("strip_reverse", False)  # v2.1 single flag
                look = _load_look(data)
                return RgbLiveConfig(
                    data["active_channels"], _load_counts(data, "channel_led_counts"),
                    data.get("ambilight_zone", "full"), _load_counts(data, "channel_physical_leds"),
                    data.get("ambilight_reverse", legacy_reverse),
                    data.get("telemetry_reverse", legacy_reverse), data.get("telemetry_port", 5300),
                    data.get("use_openrgb", True), data.get("use_ajazz", True),
                    data.get("music_source", ""), data.get("ambilight_monitor", ""),
                    look.intensity, look.saturation, look.smoothness)
        except (ValueError, TypeError, KeyError, OSError):
            pass
        return RgbLiveConfig()

    def save(self, config):
        data = {"version": 1, "active_channels": config.active_channels,
                "channel_led_counts": dict(config.channel_led_counts), "ambilight_zone": config.ambilight_zone,
                "channel_physical_leds": dict(config.channel_physical_leds),
                "ambilight_reverse": config.ambilight_reverse,
                "telemetry_reverse": config.telemetry_reverse, "telemetry_port": config.telemetry_port,
                "use_openrgb": config.use_openrgb, "use_ajazz": config.use_ajazz,
                "music_source": config.music_source, "ambilight_monitor": config.ambilight_monitor}
        usual = AmbilightLook()
        for name in ("intensity", "saturation", "smoothness"):
            # Só o que saiu do de fábrica: o que falta no arquivo já abre como ele.
            if getattr(config.look, name) != getattr(usual, name):
                data[f"ambilight_{name}"] = getattr(config.look, name)
        write_json(self.path, data)


class LiveChoiceStore:
    """O modo vivo em uso, para voltar sozinho na próxima abertura; sem arquivo, nada volta."""

    def __init__(self, path: Path):
        self.path = path

    def load(self):
        """`(modo, brilho)` ou None."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            mode, brightness = data["mode"], data["brightness"]
        except (ValueError, TypeError, KeyError, OSError):
            return None
        valid = (isinstance(mode, str) and mode in LIVE_RGB_MODE_KEYS
                 and type(brightness) is int
                 and brightness in dict(RGB_BRIGHTNESS_LEVELS).values())
        return (mode, brightness) if valid else None

    def save(self, mode, brightness):
        write_json(self.path, {"mode": mode, "brightness": brightness})

    def clear(self):
        self.path.unlink(missing_ok=True)


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(f".{uuid4().hex}.tmp")
    try:
        temp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def blend_rgb(current, target, alpha):
    return tuple(round(a + (b - a) * alpha) for a, b in zip(current, target))


def thermal_color(celsius):
    stops = ((45, (0, 100, 255)), (55, (0, 210, 80)),
             (70, (255, 140, 0)), (80, (255, 20, 20)))
    for (low, start), (high, end) in zip(stops, stops[1:]):
        if celsius <= high:
            return blend_rgb(start, end, max(0, (celsius - low) / (high - low)))
    return stops[-1][1]


def _balanced(rgb):
    return tuple(max(0, min(255, round(v * gain * 255)))
                 for v, gain in zip(rgb, (1., .88, .78)))


def ambilight_zone_bounds(width: int, zone: str) -> tuple[int, int]:
    _validate_zone(zone)
    if type(width) is not int or width <= 0:
        raise ValueError("Largura inválida")
    third = max(1, round(width / 3))
    if zone == "full":
        return 0, width
    if zone == "left":
        return 0, min(width, third)
    if zone == "right":
        return max(0, width - third), width
    start = min(width - 1, third)
    return start, max(start + 1, width - third)


def compute_ambilight_color(bgra_bytes, width, height, zone="full"):
    """A cor de um quadro de qualquer tamanho, pela mesma conta das zonas, em sRGB com os ganhos
    da fita: é a cor da tela, sem a curva nem os ajustes das luzes."""
    start, end = ambilight_zone_bounds(width, zone)
    count = width * height
    if count <= 0 or len(bgra_bytes) != count * 4:
        raise ValueError("Frame BGRA inválido")
    cells = _cells(bgra_bytes, count)[1]
    indices = [y * width + x for y in range(height) for x in range(start, end)]
    linear = _zone_color(cells, indices, None)[0]
    return tuple(round(_linear_to_srgb_byte(v) * gain) for v, gain in zip(linear, _ARGB_GAINS))


GRID_W, GRID_H = 32, 18
AMBILIGHT_ZONE_COUNT = 7
_ZONE_OVERLAP = .20
_GAMMA = 2.2
_SRGB_TO_LINEAR = tuple((i / 255.0) ** _GAMMA for i in range(256))
_ARGB_GAINS = (1., .88, .78)


def _linear_to_srgb_byte(value):
    value = 0. if value != value else min(1., max(0., value))
    return round(255 * value ** (1 / _GAMMA))


def _dimming(look):
    """Quanto da luz sobra com a Intensidade escolhida."""
    return _DIMMEST + (1 - _DIMMEST) * look.intensity / 100


def strip_rgb(linear, look: AmbilightLook = AmbilightLook()):
    """Linear float RGB -> cor da fita do gabinete: a das teclas, com os ganhos dela por último."""
    return tuple(round(c * gain) for c, gain in zip(keys_rgb(linear, look), _ARGB_GAINS))


def keys_rgb(linear, look: AmbilightLook = AmbilightLook()) -> tuple[int, int, int]:
    """Cor das teclas e do OpenRGB. O LED acende em proporção ao número: os canais guardam a
    proporção em luz linear, e só o mais forte é escolhido aqui. No cinza ele segue a luz da tela,
    bem fraco; na cor, o brilho da tela, com piso. `look` traz a Intensidade e a Saturação."""
    peak, low = max(linear), max(0., min(linear))
    if peak <= 0:
        linear, peak, low = (1., 1., 1.), 1., 1.
        value = light = 0.
    else:
        light = min(1., peak)
        value = 255 * light ** (1 / _GAMMA)
    # Cor inteira a partir da saturação de um ponto de croma `_EDGE` com este brilho: de .68 no
    # escuro até .28 no branco, sempre acima do neutro tingido.
    pale = 1 - (1 - _EDGE / max(value, _EDGE)) ** _GAMMA
    start, end = _COLORED
    colored = _ramp((peak - low) / peak, start, min(end, pale)) * _ramp(value, 0, _DIM)
    (start_at, start), (end_at, end) = next(
        step for step in zip(_KEYS_CURVE, _KEYS_CURVE[1:]) if value <= step[1][0])
    bright = start + (end - start) * (value - start_at) / (end_at - start_at)
    gray = _GRAY_FLOOR + (255 - _GRAY_FLOOR) * light
    wanted = (gray + (bright - gray) * colored) * _dimming(look)
    cut = low * _SAT_CUT * colored * look.saturation / 100
    scale = wanted / (peak - cut)
    return tuple(round(scale * max(0., c - cut)) for c in linear)


@dataclass(frozen=True)
class AmbilightFrame:
    """Linear-light colors: one per zone along the main axis, plus the whole-region color."""
    zones: tuple[tuple[float, float, float], ...]
    solid: tuple[float, float, float]


class _LetterboxTracker:
    """Detects black bars on the 32x18 grid; the crop only changes after consistent frames."""
    DARK = .04
    MAX_LINES = 4
    SHRINK_S = 1.0
    EXPAND_S = .5

    def __init__(self):
        self.active = (0, 0, 0, 0)
        self._pending = None
        self._since = 0.

    def measure(self, luma):
        rows = [sum(luma[y * GRID_W:(y + 1) * GRID_W]) / GRID_W for y in range(GRID_H)]
        if max(rows) < self.DARK:
            return 0, 0, 0, 0
        top = bottom = 0
        while top < self.MAX_LINES and rows[top] < self.DARK:
            top += 1
        while bottom < self.MAX_LINES and rows[GRID_H - 1 - bottom] < self.DARK:
            bottom += 1
        y0, y1 = top, GRID_H - bottom
        cols = [sum(luma[y * GRID_W + x] for y in range(y0, y1)) / (y1 - y0) for x in range(GRID_W)]
        left = right = 0
        while left < self.MAX_LINES and cols[left] < self.DARK:
            left += 1
        while right < self.MAX_LINES and cols[GRID_W - 1 - right] < self.DARK:
            right += 1
        return top, bottom, left, right

    def update(self, luma, now):
        measured = self.measure(luma)
        if measured == self.active:
            self._pending = None
            return self.active
        if measured != self._pending:
            self._pending, self._since = measured, now
        needed = self.EXPAND_S if sum(measured) < sum(self.active) else self.SHRINK_S
        if now - self._since >= needed:
            self.active, self._pending = measured, None
        return self.active


class _HudMask:
    """Slow luma mean/variance per cell; static cells are attenuated only while the scene moves."""
    TAU = 5.0
    MOTION_VAR = .015
    STATIC_VAR = .008
    MOTION_FRACTION = .15
    HUD_WEIGHT = .08

    def __init__(self):
        self.mean = self.var = self._last = None

    def update(self, luma, now):
        if self.mean is None:
            self.mean, self.var, self._last = list(luma), [0.] * len(luma), now
            return
        alpha = 1 - math.exp(-max(0., now - self._last) / self.TAU)
        self._last = now
        mean, var = self.mean, self.var
        for i, x in enumerate(luma):
            delta = x - mean[i]
            mean[i] += alpha * delta
            var[i] = (1 - alpha) * (var[i] + alpha * delta * delta)

    def weights(self, indices):
        """Per-cell weights, or None (all 1.0) while the screen is mostly still."""
        var = self.var
        moving = sum(1 for i in indices if var[i] >= self.MOTION_VAR)
        if moving < self.MOTION_FRACTION * len(indices):
            return None
        return [self.HUD_WEIGHT if v < self.STATIC_VAR else 1. for v in var]


def _segments(start, end, count=AMBILIGHT_ZONE_COUNT, overlap=_ZONE_OVERLAP):
    step = (end - start) / count
    for i in range(count):
        low = max(start, round(start + (i - overlap / 2) * step))
        high = min(end, round(start + (i + 1 + overlap / 2) * step))
        yield low, max(high, min(end, low + 1))


def _ramp(value, low, high):
    """0 até `low`, 1 a partir de `high`, sem degrau no meio."""
    t = min(1., max(0., (value - low) / (high - low)))
    return t * t * (3 - 2 * t)


def _colorness(chroma, value):
    """0 (cinza) a 1 (cor) de um ponto, pelo croma e pelo maior canal dele."""
    low, high = _DARK_VALUE
    boosted = chroma * max(1., min(_DARK_BOOST, high / max(value, low)))
    return _ramp(chroma, _CHROMA[0], _EDGE) * max(
        _ramp(boosted, *_BOOSTED), _ramp(chroma, 48, 64), _ramp(value, *_BRIGHT))


def _tone_weight(part, chroma, r, g, b):
    """O grupo de tom de um ponto e o peso dele na escolha do tom."""
    h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    return int(h * 24) % 24, part * (1 + _VIVID * s * s * v) * (1 if chroma >= _CHROMA[1] else _DULL)


def _cells(bgra_bytes, count):
    """Por célula: a luma e `(r, g, b linear, quanto é cor, grupo de tom, peso no grupo, quanto
    seria cor com `_STICK` de croma a mais)`."""
    linear = _SRGB_TO_LINEAR
    luma, cells = [0.] * count, [None] * count
    for n in range(count):
        b, g, r = bgra_bytes[4 * n], bgra_bytes[4 * n + 1], bgra_bytes[4 * n + 2]
        luma[n] = (.2126 * r + .7152 * g + .0722 * b) / 255
        top = max(r, g, b)
        chroma = top - min(r, g, b)
        painted, bucket, weight, held = 0., 0, 0., 0.
        if chroma > _CHROMA[0] - _STICK:
            if chroma >= _CHROMA[1]:
                painted = held = 1.
            else:
                painted = _colorness(chroma, top)
                held = _colorness(chroma + _STICK, top + _STICK)
            if held:
                bucket, weight = _tone_weight(painted or held, chroma, r, g, b)
        cells[n] = linear[r], linear[g], linear[b], painted, bucket, weight, held
    return luma, cells


def _mix(painted, strength, total):
    """Quanto da zona tem cor, vezes o quanto essa cor é forte: sem isto, uma tela toda no meio do
    caminho já sairia como cor cheia."""
    return _ramp(painted / total, *_SHARE) * strength / painted if painted else 0.


def _zone_color(cells, indices, weights, before=None):
    """A cor de uma zona em luz linear: o neutro dela misturado com o tom de maior peso, conforme
    a parte que tem cor de verdade. Devolve a cor e o `(grupo de tom vencedor, mistura)`; `before`
    é o do quadro anterior, que só decide o que está na divisa: cor que saiu da tela não fica."""
    tone, kept = before or (None, None)
    bins = [[0., 0., 0., 0.] for _ in range(24)]
    total = red = green = blue = painted = strength = more = more_strength = 0.
    for i in indices:
        r, g, b, part, bucket, weight, held = cells[i]
        k = 1. if weights is None else weights[i]
        total += k
        red += r * k
        green += g * k
        blue += b * k
        if held:
            more += held * k
            more_strength += held * held * k
        if part:
            painted += part * k
            strength += part * part * k
            weight *= k
            slot = bins[bucket]
            slot[0] += weight
            slot[1] += r * weight
            slot[2] += g * weight
            slot[3] += b * weight
    mix = _mix(painted, strength, total)
    if kept is not None:
        mix = min(max(kept, mix), _mix(more, more_strength, total))
    if mix and not painted:  # só a cor do quadro anterior: o tom sai dos pontos da divisa
        for i in indices:
            r, g, b, _, bucket, weight, held = cells[i]
            if held:
                weight *= 1. if weights is None else weights[i]
                slot = bins[bucket]
                slot[0] += weight
                slot[1] += r * weight
                slot[2] += g * weight
                slot[3] += b * weight
    best = None
    if mix:
        # Pesa o grupo com os dois vizinhos: um tom na divisa de dois grupos não se divide. Entre
        # trios iguais, fica o de centro mais cheio.
        best = max(range(24), key=lambda i: (bins[i - 1][0] + 1.01 * bins[i][0] + bins[(i + 1) % 24][0])
                   * (1 + _HOLD * (i == tone)))
        # Na cor, o vizinho menor pesa bem menos: senão, puxa o tom do maior para o dele.
        trio = bins[best - 1], bins[best], bins[(best + 1) % 24]
        top = max(slot[0] for slot in trio)
        shares = [(slot[0] / top) ** 3 for slot in trio]
        weight, *sums = (sum(k * v for k, v in zip(shares, column)) for column in zip(*trio))
        color = tuple(c / weight for c in sums)
        if mix == 1:
            return color, (best, mix)
    mean = [(c / total) ** (1 / _GAMMA) for c in (red, green, blue)]
    hue, saturation, value = colorsys.rgb_to_hsv(*mean)
    ratio = colorsys.hsv_to_rgb(hue, min(_TINT_MAX, saturation * _TINT), 1.)
    value = max(value, KEYS_BLACK / 255)
    if mix:
        peak = max(color)
        ratio = [a + (c / peak - a) * mix for a, c in zip(ratio, color)]
        value += (peak ** (1 / _GAMMA) - value) * mix
    scale = value ** _GAMMA / max(ratio)
    return tuple(c * scale for c in ratio), (best, mix)


class AmbilightAnalyzer:
    """32x18 analysis: letterbox crop, anti-HUD weights and 7 linear-light zones."""

    def __init__(self):
        self.letterbox = _LetterboxTracker()
        self.hud = _HudMask()
        # `(tom que venceu, mistura)` de cada zona e do todo no quadro anterior
        self._tones = [None] * (AMBILIGHT_ZONE_COUNT + 1)

    def process(self, bgra_bytes, now=0., zone="full"):
        count = GRID_W * GRID_H
        if len(bgra_bytes) != count * 4:
            raise ValueError("Frame BGRA inválido")
        luma, values = _cells(bgra_bytes, count)
        top, bottom, left, right = self.letterbox.update(luma, now)
        self.hud.update(luma, now)
        zx0, zx1 = ambilight_zone_bounds(GRID_W, zone)
        x0, x1 = max(zx0, left), min(zx1, GRID_W - right)
        if x1 <= x0:
            x0, x1 = zx0, zx1
        y0, y1 = top, GRID_H - bottom
        indices = [y * GRID_W + x for y in range(y0, y1) for x in range(x0, x1)]
        weights = self.hud.weights(indices)
        horizontal = zone == "full"
        colors = []
        for zone_at, (low, high) in enumerate(_segments(*((x0, x1) if horizontal else (y0, y1)))):
            if horizontal:
                cells = [y * GRID_W + x for y in range(y0, y1) for x in range(low, high)]
            else:
                cells = [y * GRID_W + x for y in range(low, high) for x in range(x0, x1)]
            color, self._tones[zone_at] = _zone_color(values, cells, weights, self._tones[zone_at])
            colors.append(color)
        solid, self._tones[-1] = _zone_color(values, indices, weights, self._tones[-1])
        return AmbilightFrame(tuple(colors), solid)


def compute_ambilight_zones(bgra_bytes, width=GRID_W, height=GRID_H, zone="full", now=0., analyzer=None):
    """Pure helper: analyze one 32x18 BGRA frame (pass an analyzer to keep temporal state)."""
    if (width, height) != (GRID_W, GRID_H):
        raise ValueError("A análise multi-zona usa a grade 32x18")
    _validate_zone(zone)
    return (analyzer or AmbilightAnalyzer()).process(bgra_bytes, now, zone)


def smooth_strip_spatial(pixels, passes=1):
    """Light [1, 2, 1] / 4 blur in linear light; each end LED keeps 3/4 of itself."""
    result = list(pixels)
    if len(result) <= 1 or passes <= 0:
        return result
    for _ in range(passes):
        padded = [result[0], *result, result[-1]]
        result = [tuple(.25 * a + .5 * b + .25 * c for a, b, c in zip(left, mid, right))
                  for left, mid, right in zip(padded, padded[1:], padded[2:])]
    return result


def interpolate_strip_pixels(zones, led_count, reverse=False, smooth_passes=1):
    """Interpolate linear zone colors (first zone at LED 0, last at the last LED) to led_count LEDs."""
    if type(led_count) is not int or led_count < 1 or not zones:
        raise ValueError("Quantidade de LEDs inválida")
    last = len(zones) - 1
    pixels = []
    for j in range(led_count):
        position = last * (j / (led_count - 1) if led_count > 1 else .5)
        low = min(last - 1, int(position)) if last else 0
        frac = position - low if last else 0.
        a, b = zones[low], zones[min(last, low + 1)]
        pixels.append(tuple(x + (y - x) * frac for x, y in zip(a, b)))
    pixels = smooth_strip_spatial(pixels, smooth_passes)
    return pixels[::-1] if reverse else pixels


def _tau(smoothness):
    low, usual, high = _TAUS
    if smoothness <= 40:
        return low + (usual - low) * smoothness / 40
    return usual + (high - usual) * (smoothness - 40) / 60


class _AmbilightSmoother:
    """Per-LED EMA in linear light; `output` is for the case strip, `keys` for the keys."""

    def __init__(self, look: AmbilightLook = AmbilightLook()):
        self.look = look
        self.strip = self.solid = None

    def step(self, strip, solid, dt):
        if self.solid is None or (strip is None) != (self.strip is None) or (
                strip is not None and len(strip) != len(self.strip)):
            self.strip = None if strip is None else [list(p) for p in strip]
            self.solid = list(solid)
        else:
            alpha = 1 - math.exp(-dt / _tau(self.look.smoothness))
            for state, target in zip(([] if strip is None else self.strip) + [self.solid],
                                     ([] if strip is None else strip) + [solid]):
                for i, goal in enumerate(target):
                    state[i] += (goal - state[i]) * alpha
        return self.output()

    def output(self):
        look = self.look
        strip = None if self.strip is None else tuple(strip_rgb(p, look) for p in self.strip)
        return strip, strip_rgb(self.solid, look)

    def keys(self):
        look = self.look
        strip = None if self.strip is None else tuple(keys_rgb(p, look) for p in self.strip)
        return strip, keys_rgb(self.solid, look)


def _frames_differ(a, b, threshold=2):
    """True when any channel of any LED moved by at least `threshold` (light hysteresis)."""
    if a is None or b is None or (a[0] is None) != (b[0] is None):
        return True
    pairs = [(a[1], b[1])] + ([] if a[0] is None else list(zip(a[0], b[0])))
    if a[0] is not None and len(a[0]) != len(b[0]):
        return True
    return any(abs(x - y) >= threshold for p, q in pairs for x, y in zip(p, q))


def compute_music_frame(samples_float32, channels, sample_rate, prev_state, dt=None, has_packet=True):
    state = prev_state or {}
    low, peak = state.get("low", 0.), state.get("peak", 0.)
    step = 4
    gain = 1 - math.exp(-2 * math.pi * 150 / (sample_rate / step))
    energy = bass = 0.
    frames = len(samples_float32) // channels
    if dt is None:
        dt = frames / sample_rate if frames else 1 / 25
    indices = range(0, frames * channels, channels * step)
    for i in indices:
        mono = 0.
        for j in range(i, i + channels):
            sample = samples_float32[j]
            energy += sample * sample
            mono += sample
        low += gain * (mono / channels - low)
        bass += low * low
    gap = 0. if has_packet else state.get("gap", 0.) + dt
    if not has_packet and gap <= .060:
        target = state.get("target", 0.)
    elif not has_packet or not energy:
        low = target = 0.
    else:
        rms = math.sqrt(energy / (len(indices) * channels))
        loudness = rms * 2 + 3 * math.sqrt(bass / len(indices))
        peak = max(loudness, peak * math.exp(-dt / MUSIC_REMEMBER_S))
        target = loudness / max(peak, MUSIC_QUIET)
    level = state.get("level", 0.)
    level += (target - level) * (1 - math.exp(-dt / (.040 if target > level else .280)))
    hue = (state.get("hue", .61) + dt * (.012 + .035 * level)) % 1
    rgb = colorsys.hsv_to_rgb(hue, .86, .06 + .94 * level ** 2.2)
    return _balanced(rgb), dict(low=low, level=level, hue=hue, target=target, gap=gap, peak=peak)


P, U, I = ct.c_void_p, ct.c_uint32, ct.c_int32
ref = ct.byref


def _dll(name):
    return ct.WinDLL(name, winmode=0x800)


class _HighResTimer:
    def __init__(self, period_ms=1):
        self.period_ms = period_ms
        self._end = None

    def acquire(self):
        if self._end is not None:
            return
        try:
            winmm = _dll("winmm.dll")
            end = bind(winmm.timeEndPeriod, U, U)
            if bind(winmm.timeBeginPeriod, U, U)(self.period_ms) == 0:
                self._end = end
        except (OSError, AttributeError):
            pass

    def release(self):
        if self._end is not None:
            end, self._end = self._end, None
            try:
                end(self.period_ms)
            except (OSError, AttributeError):
                pass


def _target_fps(channels, led_counts):
    total = sum(led_counts.get(DEFAULT_CHANNELS.index(ch) + 1, ch.leds_const) for ch in channels)
    if total <= 128:
        return 35
    if total <= 200:
        return 30
    return 25 if total <= 256 else 15


def is_workstation_locked():
    user = _dll("user32.dll")
    desktop = bind(user.OpenInputDesktop, P, U, I, U)(0, False, 0x100)
    if not desktop:
        return True
    try:
        name = ct.create_unicode_buffer(256)
        query = bind(user.GetUserObjectInformationW, I, P, I, P, U, P)
        return not query(desktop, 2, name, ct.sizeof(name), ref(U())) or name.value != "Default"
    finally:
        bind(user.CloseDesktop, I, P)(desktop)


def _guid(value):
    return Guid.from_buffer_copy(UUID(value).bytes_le)


def _check(hr):
    if hr < 0:
        raise OSError(hr & 0xffffffff, f"HRESULT 0x{hr & 0xffffffff:08X}")
    return hr


def _method(obj, slot, result, *types):
    table = ct.cast(obj, ct.POINTER(ct.POINTER(P)))[0]
    return ct.WINFUNCTYPE(result, P, *types)(table[slot])


def _call(obj, slot, types=(), *args):
    return _check(_method(obj, slot, I, *types)(obj, *args))


def _release(obj):
    if obj:
        _method(obj, 2, U)(obj)


def _output(stack):
    obj = P()
    stack.callback(_release, obj)
    return obj


def _com_create(stack, clsid, iid):
    ole = _dll("ole32.dll")
    _check(bind(ole.CoInitializeEx, I, P, U)(None, 0))
    stack.callback(bind(ole.CoUninitialize, None))
    obj = _output(stack)
    create = bind(ole.CoCreateInstance, I, P, P, U, P, P)
    _check(create(ref(_guid(clsid)), None, 1, ref(_guid(iid)), ref(obj)))
    return obj


class _Provider:
    def open(self):
        self.resources = ExitStack()

    def close(self):
        self.resources.close()

    def is_available(self):
        try:
            self.open()
            return self.read() is not None
        except (AttributeError, OSError, ValueError):
            return False
        finally:
            self.close()


class _ScreenBackend(_Provider):
    clock = staticmethod(time.monotonic)
    screen = None  # o `screens.Screen` a copiar, posto antes de abrir; None: o principal

    def __init__(self):
        self.zone = "full"
        self.analyzer = AmbilightAnalyzer()
        self.last_pixels = None

    def open(self):
        super().open()
        self.__init__()

    def set_zone(self, zone):
        self.zone = zone

    def _color(self, pixels):
        # Both top-down BI_RGB and DXGI B8G8R8A8 use the same byte order.
        self.last_pixels = pixels
        return self.analyzer.process(pixels, self.clock(), self.zone)


class _Gdi(_ScreenBackend):
    def read(self):
        user, gdi = _dll("user32.dll"), _dll("gdi32.dll")
        metric = bind(user.GetSystemMetrics, I, I)
        with ExitStack() as stack:
            dc = bind(user.GetDC, P, P)(None)
            if not dc:
                raise OSError("GetDC")
            stack.callback(bind(user.ReleaseDC, I, P, P), None, dc)
            mem = bind(gdi.CreateCompatibleDC, P, P)(dc)
            if not mem:
                raise OSError("CreateCompatibleDC")
            stack.callback(bind(gdi.DeleteDC, I, P), mem)
            header = (I * 10)(40, 32, -18, (32 << 16) | 1)
            bits = P()
            bitmap = bind(gdi.CreateDIBSection, P, P, P, U, P, P, U)(dc, header, 0, ref(bits), None, 0)
            if not bitmap:
                raise OSError("CreateDIBSection")
            stack.callback(bind(gdi.DeleteObject, I, P), bitmap)
            select = bind(gdi.SelectObject, P, P, P)
            old = select(mem, bitmap)
            if not old:
                raise OSError("SelectObject")
            stack.callback(select, mem, old)
            # O modo padrão do Windows combina os pontos descartados e inventa cor.
            if not bind(gdi.SetStretchBltMode, I, P, I)(mem, 3):  # COLORONCOLOR
                raise OSError("SetStretchBltMode")
            stretch = bind(gdi.StretchBlt, I, P, I, I, I, I, P, I, I, I, I, U)
            with screens.physical_points():
                area = self.screen.rect if self.screen else (0, 0, metric(0), metric(1))
                if not stretch(mem, 0, 0, 32, 18, dc, *area, 0xCC0020):
                    raise OSError("StretchBlt")
            bind(gdi.GdiFlush, I)()
            return self._color(ct.string_at(bits, 32 * 18 * 4))


class _Mapped(ct.Structure):
    _fields_ = [("data", P), ("pitch", U), ("depth", U)]


class _OutputDesc(ct.Structure):  # DXGI_OUTPUT_DESC
    _fields_ = [("name", ct.c_wchar * 32), ("rect", I * 4), ("attached", I), ("rotation", U), ("monitor", P)]


def _children(stack, parent, slot):
    """As placas de vídeo da fábrica (slot 12) ou as saídas de uma placa (slot 7)."""
    index = 0
    while True:
        child = _output(stack)
        try:
            _call(parent, slot, (U, P), index, ref(child))
        except OSError as error:
            if error.errno == 0x887A0002:  # DXGI_ERROR_NOT_FOUND: acabou a lista
                return
            raise
        yield child
        index += 1


def _find_output(stack, factory, screen):
    """A placa, a saída e o giro do monitor pedido, em qualquer placa; sem pedido, a primeira."""
    for adapter in _children(stack, factory, 12):
        for output in _children(stack, adapter, 7):
            desc = _OutputDesc()
            _call(output, 7, (P,), ref(desc))
            if screen is None or desc.name == screen.device:
                return adapter, output, desc.rotation
    raise OSError("Monitor fora da captura rápida")


def _surface_point(rotation, a, b):
    """Do ponto visto na tela (frações em 64 e 36 avos) para o ponto na imagem da placa,
    que num monitor girado vem deitada. Devolve `(x, y)` como `(parte, total)`."""
    if rotation == 2:  # 90 graus
        return (b, 36), (64 - a, 64)
    if rotation == 3:  # 180 graus
        return (64 - a, 64), (36 - b, 36)
    if rotation == 4:  # 270 graus
        return (36 - b, 36), (a, 64)
    return (a, 64), (b, 36)


class _Dxgi(_ScreenBackend):
    def open(self):
        super().open()
        stack = self.resources
        dxgi = _dll("dxgi.dll")
        factory, output1, device, context, dup = [_output(stack) for _ in range(5)]
        create_factory = bind(dxgi.CreateDXGIFactory1, I, P, P)
        _check(create_factory(ref(_guid("770aae78-f26f-4dba-a829-253c83d1b387")), ref(factory)))
        adapter, output, self.rotation = _find_output(stack, factory, self.screen)
        _call(output, 0, (P, P), ref(_guid("00cddea8-939b-4b83-a340-a685226666cc")), ref(output1))
        create = bind(_dll("d3d11.dll").D3D11CreateDevice, I, P, U, P, U, P, U, U, P, P, P)
        _check(create(adapter, 0, None, 0, None, 0, 7, ref(device), None, ref(context)))
        _call(output1, 22, (P, P), device, ref(dup))
        self.device, self.context, self.dup = device, context, dup
        self.staging = None
        self.has_image = False

    def read(self):
        resource = P()
        info = (ct.c_uint64 * 6)()  # DXGI_OUTDUPL_FRAME_INFO; o primeiro é o LastPresentTime
        try:
            _call(self.dup, 8, (U, P, P), 4, info, ref(resource))
        except OSError as error:
            if error.errno == 0x887A0027:  # DXGI_ERROR_WAIT_TIMEOUT
                return None
            raise
        with ExitStack() as frame:
            frame.callback(_call, self.dup, 14)
            frame.callback(_release, resource)
            # Antes da primeira imagem, o quadro da duplicação nova vem preto.
            self.has_image = self.has_image or bool(info[0])
            if not self.has_image:
                return None
            texture = _output(frame)
            iid = _guid("6f15aaf2-d208-4e89-9ab4-489535d34f9c")
            _call(resource, 0, (P, P), ref(iid), ref(texture))
            if self.staging is None:
                desc = (U * 11)()
                _method(texture, 10, None, P)(texture, desc)
                self.width, self.height = desc[:2]
                desc[7:] = (3, 0, 0x20000, 0)  # STAGING, CPU_ACCESS_READ
                self.staging = _output(self.resources)
                _call(self.device, 5, (P, P, P), desc, None, ref(self.staging))
            ctx = self.context
            _method(ctx, 47, None, P, P)(ctx, self.staging, texture)
            mapped = _Mapped()
            _call(ctx, 14, (P, U, U, U, P), self.staging, 0, 1, 0, ref(mapped))
            frame.callback(_method(ctx, 15, None, P, U), ctx, self.staging, 0)
            pixels = (U * (32 * 18))()
            for y in range(18):
                for x in range(32):
                    (px, wide), (py, high) = _surface_point(self.rotation, 2 * x + 1, 2 * y + 1)
                    row = ct.cast(mapped.data + py * self.height // high * mapped.pitch, ct.POINTER(U))
                    pixels[y * 32 + x] = row[px * self.width // wide]
            return self._color(bytes(pixels))


class ScreenCaptureProvider(_Provider):
    monitor = ""  # o código estável do monitor escolhido; vazio: o principal

    def open(self):
        super().open()
        self.zone = "full"
        self._zone_changed = False
        self._retry_at = None  # na captura reserva: quando tentar a rápida de novo
        self._worked = self._lost = False  # já leu a tela alguma vez; perdeu as duas capturas
        self._choose(screens.screens())
        self.backend = _Dxgi()
        self.backend.screen = self._screen
        self.resources.callback(self.backend.close)
        try:
            self.backend.open()
        except (OSError, AttributeError):
            self._fallback()

    def _choose(self, found):
        self._asked = self.monitor
        self._screen = screens.pick(self.monitor, found)
        self._check_at = time.monotonic() + SCREEN_CHECK_S

    def _moved(self):
        """A escolha mudou, ou o escolhido ligou, desligou ou trocou de lugar?"""
        now = time.monotonic()
        if self.monitor == self._asked and now < self._check_at:
            return False
        self._asked, self._check_at = self.monitor, now + SCREEN_CHECK_S
        found = screens.screens()  # vazio: o Windows recusou agora, e a captura atual segue
        return bool(found) and screens.pick(self.monitor, found) != self._screen

    def set_zone(self, zone):
        if self.zone != zone:
            self.zone = zone
            self._zone_changed = True
            self.backend.set_zone(zone)

    def _fallback(self):
        self.resources.close()
        self.backend = _Gdi()
        self.backend.screen = self._screen
        self.backend.open()
        self.backend.set_zone(self.zone)
        self.resources.callback(self.backend.close)
        self._retry_at = time.monotonic() + DXGI_RETRY_S

    def _recover(self):
        """Bloqueio, pedido de administrador e troca de resolução derrubam a captura rápida."""
        self.resources.close()
        self._choose(screens.screens())
        self.backend = _Dxgi()
        self.backend.screen = self._screen
        self.resources.callback(self.backend.close)
        try:
            self.backend.open()
            self.backend.set_zone(self.zone)
            color = self.backend.read()
        except (OSError, AttributeError):
            try:
                self._fallback()
                color = self.backend.read()
            except OSError as error:
                if not self._worked:
                    raise
                return self._wait_screen(error)
        else:
            self._retry_at = None
        if self._lost:
            self._lost = False
            log.info("A captura da tela voltou")
        self._worked = True
        return color

    def _wait_screen(self, error):
        """Na troca de tela do Windows as duas capturas falham: as luzes ficam como estão."""
        if not self._lost:
            self._lost = True
            log.warning("A captura da tela parou; tentando de novo até ela voltar: %s", error)
        self._retry_at = time.monotonic() + SCREEN_RETRY_S

    def read(self):
        if (self._retry_at is not None and time.monotonic() >= self._retry_at) or self._moved():
            return self._recover()
        if self._lost:
            return None
        try:
            color = self.backend.read()
            if color is None and self._zone_changed and self.backend.last_pixels is not None:
                color = self.backend._color(self.backend.last_pixels)
            self._zone_changed = False
            self._worked = True
            return color
        except OSError:
            return self._recover()


def _sound_devices(stack):
    """O objeto do Windows que conhece os aparelhos de som."""
    return _com_create(stack, "BCDE0395-E52F-467C-8E3D-C4579291692E",
                       "A95664D2-9614-4F35-A746-DE8DB63617E6")


def _take_text(address):
    """Copia um texto que o Windows alocou e o devolve a ele."""
    text = ct.wstring_at(address)
    bind(_dll("ole32.dll").CoTaskMemFree, None, P)(address)
    return text


def _source_id(device):
    text = P()
    _call(device, 5, (P,), ref(text))
    return _take_text(text)


def _source_name(stack, device):
    store = _output(stack)
    _call(device, 4, (U, P), 0, ref(store))
    # PKEY_Device_FriendlyName; o valor é um PROPVARIANT com o texto no segundo bloco de 8 bytes.
    key = bytes(_guid("A45C254E-DF1C-4EFD-8020-67D146A850E0")) + struct.pack("<I", 14)
    value = (ct.c_uint64 * 3)()
    _call(store, 5, (P, P), key, value)
    return _take_text(P(value[1])) if value[0] & 0xffff == 31 and value[1] else "Sem nome"


def _is_input(source):
    """Microfone ou entrada de linha? O Windows põe o sentido do som no começo do código."""
    return source.startswith("{0.0.1.")


def sound_sources():
    """`(código, nome)` dos aparelhos ligados agora: primeiro as saídas, depois as entradas."""
    found = []

    def ask():
        try:
            with ExitStack() as stack:
                enum = _sound_devices(stack)
                for flow, kind in ((0, "Saída"), (1, "Entrada")):
                    group, count = _output(stack), U()
                    _call(enum, 3, (U, U, P), flow, 1, ref(group))  # 1 = só os ligados
                    _call(group, 3, (P,), ref(count))
                    for index in range(count.value):
                        device = _output(stack)
                        _call(group, 4, (U, P), index, ref(device))
                        found.append((_source_id(device), f"{kind}: {_source_name(stack, device)}"))
        except OSError as error:
            log.info("O Windows não listou os aparelhos de som: %s", error)

    # A tela já usa o COM de outro jeito na thread dela: a pergunta vai em outra.
    thread = threading.Thread(target=ask, name="desk-ctrl-sons", daemon=True)
    thread.start()
    thread.join(SOURCE_LIST_S)
    return tuple(found)


class WasapiLoopbackProvider(_Provider):
    source = ""  # o aparelho escolhido; vazio: a saída padrão do Windows
    _check_at = math.inf

    def _pick(self, stack):
        """O aparelho a ouvir agora. O escolhido, se foi desligado, dá lugar à saída padrão."""
        device = _output(stack)
        if self.source:
            state = U()
            try:
                _call(self.enum, 5, (ct.c_wchar_p, P), self.source, ref(device))
                _call(device, 6, (P,), ref(state))
            except OSError:
                pass
            if state.value == 1:
                return device
            device = _output(stack)
        _call(self.enum, 4, (U, U, P), 0, 0, ref(device))
        return device

    def _moved(self):
        now = time.monotonic()
        if now < self._check_at:
            return False
        self._check_at = now + SOURCE_CHECK_S
        try:
            with ExitStack() as stack:
                return _source_id(self._pick(stack)) != self._hearing
        except OSError:  # nenhuma saída neste instante: a captura de agora ainda vale
            return False

    def open(self):
        super().open()
        stack = self.resources
        self.enum = _sound_devices(stack)
        client, capture = _output(stack), _output(stack)
        device = self._pick(stack)
        self._hearing = _source_id(device)
        self._check_at = time.monotonic() + SOURCE_CHECK_S
        audio_id = _guid("1CB9AD4C-DBFA-4C32-B178-C2F568A703B2")
        _call(device, 3, (P, U, P, P), ref(audio_id), 23, None, ref(client))
        # WAVEFORMATEX, stereo IEEE float. Allow shared-mode conversion at other mix rates.
        fmt = struct.pack("<HHIIHHH", 3, 2, 48000, 384000, 8, 32, 0)
        loopback = 0 if _is_input(self._hearing) else 0x20000
        _call(client, 3, (U, U, ct.c_int64, ct.c_int64, P, P),
              0, loopback | 0x80000000, 2000000, 0, fmt, None)
        capture_id = _guid("C8ADBD64-E71E-48A0-A4DE-185C395CD317")
        _call(client, 14, (P, P), ref(capture_id), ref(capture))
        _call(client, 10)
        stack.callback(_method(client, 11, I), client)
        self.capture = capture
        self.state = None
        self.heard = ()  # o som da última leitura, para as barras do teclado
        self._bars = SoundBars()

    def bars(self, dt):
        """A altura de cada coluna do teclado, com o som da última leitura."""
        return self._bars.feed(self.heard, dt)

    def _samples(self):
        samples = bytearray()
        size, data, flags = U(), P(), U()
        while len(samples) < 48000 * 8 // 4:
            _call(self.capture, 5, (P,), ref(size))
            if not size.value:
                break
            _call(self.capture, 3, (P,) * 5, ref(data), ref(size), ref(flags), None, None)
            try:
                n = size.value * 8
                # AUDCLNT_BUFFERFLAGS_SILENT still represents a full packet.
                samples.extend(bytes(n) if flags.value & 2 else ct.string_at(data, n))
            finally:
                _call(self.capture, 4, (U,), size)
        return memoryview(samples).cast("f")

    def read(self, dt=None):
        try:
            if self._moved():
                self.close()
                self.open()
            samples = self._samples()
        except OSError as error:
            if error.errno != 0x88890004:
                raise
            self.close()
            self.open()
            samples = ()
        self.heard = samples
        color, self.state = compute_music_frame(samples, 2, 48000, self.state, dt, bool(samples))
        return color


class AmdGpuTempProvider(_Provider):
    def open(self):
        super().open()
        try:
            adl = _dll("atiadlxx.dll")
        except OSError:
            adl = _dll("atiadlxy.dll")
        self.context = P()
        self.alloc = bind(_dll("msvcrt.dll").malloc, P, ct.c_size_t)
        create = bind(adl.ADL2_Main_Control_Create, I, P, I, P)
        if create(self.alloc, 1, ref(self.context)):
            raise OSError("ADL2_Main_Control_Create")
        self.resources.callback(bind(adl.ADL2_Main_Control_Destroy, I, P), self.context)
        count = I()
        if bind(adl.ADL2_Adapter_NumberOfAdapters_Get, I, P, P)(self.context, ref(count)):
            raise OSError("ADL2_Adapter_NumberOfAdapters_Get")
        self.indices = []
        seen = set()
        get_id = getattr(adl, "ADL2_Adapter_ID_Get", None)
        for index in range(count.value):
            physical = I()
            if get_id and not bind(get_id, I, P, I, P)(self.context, index, ref(physical)):
                if physical.value and physical.value in seen:
                    continue
                seen.add(physical.value)
            self.indices.append(index)
        self.pm = getattr(adl, "ADL2_New_QueryPMLogData_Get", None)
        self.od = getattr(adl, "ADL2_OverdriveN_Temperature_Get", None)
        if self.pm:
            bind(self.pm, I, P, I, P)
        if self.od:
            bind(self.od, I, P, I, I, P)

    def read(self):
        for index in self.indices:
            block = (I * 513)()
            block[0] = ct.sizeof(block)
            if self.pm and not self.pm(self.context, index, block) and block[17]:
                if 0 < block[18] < 150:
                    return block[18]
            temp = I()
            if self.od and not self.od(self.context, index, 1, ref(temp)):
                if 0 < temp.value < 150000:
                    return temp.value / 1000
        return None


def _cpu_value(readings):
    ranked = []
    for name, parent, value in readings:
        name, parent = name.casefold(), parent.casefold()
        if "gpu" in parent or "gpu" in name or not 0 < value < 150:
            continue
        for rank, key in enumerate(("tctl/tdie", "package", "core average", "cpu", "core")):
            if key in name:
                ranked.append((rank, value))
                break
    return min(ranked)[1] if ranked else None


def parse_hwinfo(data):
    # Packed HWiNFO_SENSORS_SHARED_MEM2. Section strides vary by SDK version.
    if len(data) < 44 or data[:4] != b"SiWH":
        return None
    sensors, stride, count, readings, size, total = struct.unpack_from("<6I", data, 20)
    if (stride < 136 or size < 292 or sensors + count * stride > len(data)
            or readings + size * total > len(data)):
        return None

    def label(offset):
        return data[offset:offset + 128].split(b"\0", 1)[0].decode("latin1")

    values = []
    for i in range(total):
        pos = readings + size * i
        kind, index = struct.unpack_from("<II", data, pos)
        if kind == 1 and index < count:
            parent = label(sensors + index * stride + 8)
            values.append((label(pos + 12), parent, struct.unpack_from("<d", data, pos + 284)[0]))
    return _cpu_value(values)


def _hwinfo():
    kernel = _dll("kernel32.dll")
    with ExitStack() as stack:
        mapping = bind(kernel.OpenFileMappingW, P, U, I, ct.c_wchar_p)(4, 0, r"Global\HWiNFO_SENS_SM2")
        if not mapping:
            return None
        stack.callback(bind(kernel.CloseHandle, I, P), mapping)
        view = bind(kernel.MapViewOfFile, P, P, U, U, U, ct.c_size_t)
        unmap = bind(kernel.UnmapViewOfFile, I, P)
        # Map the header first and let Windows validate the requested extent.
        header = view(mapping, 4, 0, 0, 44)
        if not header:
            return None
        try:
            s, stride, count, r, size, total = struct.unpack_from("<6I", ct.string_at(header, 44), 20)
        finally:
            unmap(header)
        length = max(s + stride * count, r + size * total)
        if not 44 <= length <= 16 * 1024 * 1024:
            return None
        base = view(mapping, 4, 0, 0, length)
        if not base:
            return None
        stack.callback(unmap, base)
        return parse_hwinfo(ct.string_at(base, length))


def _lhm():
    wmi = Wmi(r"ROOT\LibreHardwareMonitor")
    try:
        rows = wmi.query("SELECT Name, Parent, Value FROM Sensor WHERE SensorType='Temperature'",
                         ("Name", "Parent", "Value"), LHM_TIMEOUT_MS)
    finally:
        wmi.close()
    return _cpu_value([(name or "", parent or "", value or 0) for name, parent, value in rows])


class CpuTempProvider(_Provider):
    def __init__(self, lhm_reader=_lhm, hwinfo_reader=_hwinfo):
        self.readers = lhm_reader, hwinfo_reader

    def read(self):
        for reader in self.readers:
            try:
                value = reader()
                if value is not None and 0 < value < 150:
                    return value
            except (AttributeError, OSError, ValueError):
                continue
        return None


class RgbLiveEngine:
    def __init__(self, controller, config_store=None, screen_factory=ScreenCaptureProvider,
                 music_factory=WasapiLoopbackProvider, gpu_factory=AmdGpuTempProvider,
                 cpu_factory=CpuTempProvider, lock_checker=is_workstation_locked,
                 clock=time.monotonic, sleep=None, timer_factory=_HighResTimer, telemetry_factory=None,
                 extra_factory=lambda config: None):
        self.extra_factory = extra_factory  # config -> LiveOutputs (teclado, OpenRGB) ou None
        self.timer_factory = timer_factory
        self.telemetry_factory = telemetry_factory or (
            lambda config: UdpTelemetryProvider(port=config.telemetry_port))
        self._zone = None
        self._look = None
        self.controller = controller
        self.config_store = config_store or RgbConfigStore()
        self.factories = dict(ambilight=screen_factory, music=music_factory,
                              temp_gpu=gpu_factory, temp_cpu=cpu_factory)
        self.lock_checker = lock_checker
        self.clock = clock
        self._thread = None
        self._stop_event = threading.Event()
        self._wait = sleep or self._stop_event.wait
        self._lock = threading.Lock()
        self._brightness = 0
        self._resend = False
        self.last_stats = {}

    def detect_temp_availability(self):
        return tuple(self.factories[k]().is_available() for k in ("temp_gpu", "temp_cpu"))

    @property
    def is_running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self, mode, brightness=0, on_error=None):
        if mode not in LIVE_RGB_MODE_KEYS:
            raise ValueError(mode)
        self.stop()
        self.set_brightness(brightness)
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, args=(mode, on_error),
                                        name="desk-ctrl-rgb-live", daemon=True)
        self._thread.start()

    def stop(self, timeout=2.0):
        self._stop_event.set()
        thread = self._thread
        if thread is not None:
            if thread is threading.current_thread():
                return
            thread.join(timeout)
            if thread.is_alive():
                raise TimeoutError("Aguardando liberação do USB RGB")
            self._thread = None

    def set_brightness(self, brightness):
        with self._lock:
            self._brightness = validate_live_brightness(brightness)

    def set_ambilight_zone(self, zone):
        with self._lock:
            self._zone = _validate_zone(zone)

    def set_ambilight_look(self, look: AmbilightLook) -> None:
        """Vale no quadro seguinte, sem reiniciar o modo nem a captura."""
        if not isinstance(look, AmbilightLook):
            raise ValueError("Ajuste do Ambilight inválido")
        with self._lock:
            self._look = look

    def resend(self):
        """Repete o quadro ao teclado mesmo com a tela parada: só o brilho dele mudou."""
        with self._lock:
            self._resend = True

    def _run(self, mode, on_error):
        try:
            config = self.config_store.load()
            channels = selected_channels(config.active_channels)
            while not self._stop_event.is_set() and self.lock_checker():
                self._wait(.5)
            if self._stop_event.is_set():
                return
            with ExitStack() as stack:
                provider = (self.telemetry_factory(config) if mode == "telemetry"
                            else self.factories[mode]())
                stack.callback(provider.close)
                if isinstance(provider, WasapiLoopbackProvider):
                    provider.source = config.music_source
                if isinstance(provider, ScreenCaptureProvider):
                    provider.monitor = config.ambilight_monitor
                provider.open()
                extra = self.extra_factory(config)
                if extra is not None:
                    stack.callback(extra.close)
                    extra.start()
                usb = None
                if getattr(self.controller, "streams_live", False):
                    usb = stack.enter_context(self.controller.transport_factory())
                if usb is None and extra is None:
                    raise OSError("Nenhum aparelho com luzes respondeu. Abra o OpenRGB e ligue o SDK "
                                  "Server, ou ligue o teclado Ajazz ou o receptor dele.")
                self._stream(mode, provider, usb, channels, config, extra)
        except Exception as error:
            if on_error and not self._stop_event.is_set():
                on_error(error)

    def _stream(self, mode, provider, usb, channels, config, extra=None):
        timer = self.timer_factory()
        with ExitStack() as cleanup:
            def acquire():
                timer.acquire()
                cleanup.callback(timer.release)

            acquire()
            try:
                self._frames(mode, provider, usb, channels, config, acquire, cleanup.close, extra)
            finally:
                ajazz_wireless.set_dimming(1.)

    def _frames(self, mode, provider, usb, channels, config, acquire, release, extra=None):
        led_counts = config.channel_led_counts
        zone = "full"
        thermal = mode.startswith("temp_")
        layered = mode in ("ambilight", "telemetry")
        fps = _target_fps(channels, led_counts) if usb is not None else 1 / EXTRA_PERIOD_S
        period = 1 if thermal else 1 / fps
        channel_ids = tuple(DEFAULT_CHANNELS.index(c) + 1 for c in channels)
        strip_leds = EXTRA_LEDS if extra is not None else 0
        if usb is not None and 1 in channel_ids:
            strip_leds = config.physical_count(1)
        # A inversão é da fita do gabinete; teclado e mouse estão sempre de frente para a tela.
        flipped = config.ambilight_reverse if mode == "ambilight" else config.telemetry_reverse
        extra_sent, extra_at = None, float("-inf")
        last = target = anchor = applied = None
        look = config.look
        smoother = _AmbilightSmoother(look)
        sample = sample_at = inactive_since = None
        idle = False
        timer_held = True
        changed = next_deadline = self.clock()
        prev_tick = next_deadline - period
        first_sent = None
        delay = period
        failures = frames_sent = misses = 0

        def hold_timer(wanted):
            nonlocal timer_held
            if wanted and not timer_held:
                acquire()
            elif timer_held and not wanted:
                release()
            timer_held = wanted

        while not self._stop_event.is_set():
            now = self.clock()
            dt = max(.001, min(.5, now - prev_tick))
            prev_tick = now
            if self.lock_checker():
                hold_timer(False)
                while True:
                    self._wait(.5)
                    if self._stop_event.is_set():
                        return
                    if not self.lock_checker():
                        break
                hold_timer(not idle)
                next_deadline = now = prev_tick = self.clock()
                dt = period
            if mode == "ambilight":
                with self._lock:
                    requested = self._zone or config.ambilight_zone
                    wanted_look = self._look or config.look
                if wanted_look != look:
                    look = smoother.look = wanted_look
                    last = extra_sent = None  # manda já, mesmo que a diferença seja pequena
                if zone != requested:
                    zone = requested
                    provider.set_zone(zone)
                    target = anchor = None
                    smoother = _AmbilightSmoother(look)
                ajazz_wireless.set_dimming(_dimming(look))
            if mode == "telemetry":
                value = provider.read(timeout_s=.05 if idle else 0.)
            elif isinstance(provider, WasapiLoopbackProvider):
                value = provider.read(dt)
            else:
                value = provider.read()
            old_delay, delay = delay, period
            color = current = value
            channel_frames = bars = None
            if extra is not None and isinstance(provider, WasapiLoopbackProvider):
                bars = provider.bars(dt)
            if thermal:
                misses = misses + 1 if value is None else 0
                if misses >= SENSOR_MISSES:
                    raise OSError("Sensor de temperatura indisponível")
                color = current = last if value is None else thermal_color(value)
            elif mode == "ambilight":
                if value is not None:
                    strip = (interpolate_strip_pixels(value.zones, strip_leds, config.ambilight_reverse)
                             if strip_leds else None)
                    target = strip, value.solid
                    flat = [c for p in ([] if strip is None else strip) + [value.solid]
                            for c in strip_rgb(p)]
                    if anchor is None or max(abs(a - b) for a, b in zip(flat, anchor)) >= 4:
                        anchor, changed = flat, now
                    elif now - changed >= 3:
                        delay = .5
                elif target is not None and now - changed >= 3:
                    delay = .5
                current = None
                if target is not None:
                    current = smoother.step(*target, dt)
                    if not _frames_differ(last, current):
                        current = last
            elif mode == "telemetry":
                if value is not None:
                    sample, sample_at = value, now
                running = sample is not None and sample.active and now - sample_at <= 1.5
                if running:
                    inactive_since = None
                    if idle:
                        idle = False
                        hold_timer(True)
                else:
                    if inactive_since is None:
                        # Stale race data counts as inactive since its last packet.
                        inactive_since = sample_at if sample is not None and sample.active else now
                    if not idle and now - inactive_since > 1.5:
                        idle = True
                        hold_timer(False)
                delay = .25 if idle else period
                strip, solid = render_telemetry_frames(sample if running else None, strip_leds or 1,
                                                       config.telemetry_reverse, now)
                current = (tuple(strip) if strip_leds else None), solid
            if layered and current is not None:
                strip, solid = current
                channel_frames = {i: strip if i == 1 and strip is not None else solid for i in channel_ids}
            if self._stop_event.is_set():
                break
            with self._lock:
                level = self._brightness
                if self._resend:
                    self._resend, extra_sent = False, None
            try:
                if usb is not None and current is not None and applied is None:
                    self.controller._capture_before_write(usb)
                    prepare_live_stream(usb, channels, level)
                    applied = level
                if current is not None and (failures or last != current or applied != level):
                    refresh = level if applied != level or failures else None
                    if usb is None:
                        pass
                    elif layered:
                        write_live_channel_frames(usb, channel_frames, channels, refresh,
                                                  led_counts=led_counts)
                    else:
                        write_live_frame(usb, color, channels, refresh, led_counts=led_counts)
                    last, applied = current, level
                    frames_sent += 1
                failures = 0
            except OSError:
                failures += 1
                if failures >= 3:
                    raise
            shown = None
            if extra is not None and current is not None:
                if mode == "ambilight":
                    # Teclas e OpenRGB saem da mesma luz suavizada, sem os ganhos da fita.
                    shown = smoother.keys()
                    if extra_sent is not None and not _frames_differ(extra_sent[0], shown):
                        shown = extra_sent[0]
                else:
                    shown = current if layered else (None, color)
            if (shown is not None and extra_sent != (shown, level, bars)
                    and now - extra_at >= EXTRA_PERIOD_S * .9):
                strip, solid = shown
                try:
                    if bars is not None:
                        extra.show_bars(bars, solid, level)
                    else:
                        extra.show(strip[::-1] if strip and flipped else strip, solid, level)
                    extra_sent, extra_at = (shown, level, bars), now
                except OSError as error:
                    if usb is None:
                        raise
                    log.warning("Só o gabinete continua no modo vivo: %s", error)
                    extra = None
            finished = self.clock()
            if frames_sent and first_sent is None:
                first_sent = finished
            elapsed = finished - first_sent if first_sent is not None else 0.
            with self._lock:
                self.last_stats = dict(mode=mode, channels=channel_ids, frames_sent=frames_sent,
                                       effective_fps=(frames_sent - 1) / elapsed if elapsed else 0.)
            next_deadline += delay
            if delay != old_delay:
                next_deadline = min(next_deadline, finished + delay)
            if finished > next_deadline + delay or finished - now > delay:
                next_deadline = finished
            wait_s = next_deadline - self.clock()
            if wait_s > 0:
                self._wait(wait_s)
