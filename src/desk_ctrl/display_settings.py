"""Opções de monitor vindas do Twinkle Tray, em %APPDATA%\\<app>\\monitores.json.

Arquivo próprio, separado do `config.json` das baterias. Tudo que muda o brilho sozinho
(inicialização, horários, inatividade, reaplicar) nasce desligado.
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from desk_ctrl.config import _backup_if_invalid, _parse, _retry, app_dir, clean_alias

THEMES = ("system", "dark", "light")
OFF_ACTIONS = ("software", "hardware", "both", "none")
OVERLAYS = ("safe", "aggressive", "disabled")
SPEEDS = ("instant", "very_fast", "fast", "normal", "slow", "very_slow")
HOTKEY_ACTIONS = ("offset", "set", "cycle", "off")
SUN_EVENTS = ("", "dawn", "sunrise", "noon", "sunset", "dusk")  # "" = horário fixo
UPDATE_INTERVALS_MS = (120, 250, 500, 1000, 2000)
ALL_MONITORS = "all"
SKIP_REAPPLY = ("#DEL41D9#",)  # travam se o brilho é reaplicado ao acordar (lista do Twinkle Tray)

VCP_BRIGHTNESS = 0x10
VCP_CONTRAST = 0x12
VCP_INPUT = 0x60
VCP_VOLUME = 0x62
VCP_POWER = 0xD6
SDR_LEVEL = 0x100  # não é VCP: brilho do conteúdo SDR com o HDR do Windows ligado
FEATURE_LABELS = {
    VCP_CONTRAST: "Contraste",
    VCP_VOLUME: "Volume",
    VCP_INPUT: "Entrada de vídeo",
    VCP_POWER: "Estado de energia",
    SDR_LEVEL: "Brilho SDR (com HDR ligado)",
}
INPUT_LABELS = {
    1: "VGA 1", 2: "VGA 2", 3: "DVI 1", 4: "DVI 2", 15: "DisplayPort 1", 16: "DisplayPort 2",
    17: "HDMI 1", 18: "HDMI 2", 27: "USB-C",
}  # fmt: skip
DEFAULT_INPUTS = (15, 16, 17, 18)


def feature_label(code: int) -> str:
    return FEATURE_LABELS.get(code, f"VCP 0x{code:02X}")


@dataclass
class CalibrationPoint:
    """Com o painel em `input`%, o monitor recebe `output`%."""

    input: int = 50
    output: int = 50


@dataclass
class MonitorPrefs:
    name: str = ""
    order: int = 999
    hidden: bool = False
    min: int = 0
    max: int = 100
    features: list[int] = field(default_factory=list)  # códigos VCP extras
    inputs: list[int] = field(default_factory=list)  # entradas que o monitor informou
    sdr_main: bool = False  # com HDR, o controle principal mexe no brilho SDR
    skip_reapply: bool = False
    calibration: list[CalibrationPoint] = field(default_factory=list)
    brightness_code: int = 0  # código VCP do brilho; 0 = automático


@dataclass
class ScheduleItem:
    time: str = "08:00"
    sun: str = ""
    brightness: int = 50
    levels: dict[str, int] = field(default_factory=dict)  # id do monitor -> brilho


@dataclass
class Hotkey:
    keys: str = ""
    action: str = "offset"
    target: int = VCP_BRIGHTNESS
    monitor: str = ALL_MONITORS
    value: int = 10
    values: list[int] = field(default_factory=list)  # só para "cycle"


@dataclass
class DisplaySettings:
    theme: str = "system"
    update_interval_ms: int = 120
    brightness_at_startup: bool = False
    scroll_enabled: bool = True
    scroll_amount: int = 2
    scroll_invert: bool = False
    scroll_panel_amount: int = 5
    check_on_open: bool = False
    power_off_value: int = 5
    monitors: dict[str, MonitorPrefs] = field(default_factory=dict)
    schedule_enabled: bool = True
    schedule: list[ScheduleItem] = field(default_factory=list)
    schedule_individual: bool = False
    schedule_speed: str = "normal"
    schedule_animate: bool = False
    schedule_at_startup: bool = True
    latitude: float = 0.0
    longitude: float = 0.0
    idle_enabled: bool = False
    idle_seconds: int = 300
    idle_brightness: int = 0
    idle_fullscreen_blocks: bool = True
    idle_media_blocks: bool = True
    hotkeys: list[Hotkey] = field(default_factory=list)
    hotkeys_break_link: bool = True
    off_action: str = "software"
    overlay: str = "safe"
    auto_refresh: bool = True  # ao acordar ou mudar de monitor, detecta de novo
    auto_apply: bool = False  # ... e reaplica o último brilho conhecido
    event_delay_s: int = 3
    disable_on_lock: bool = False

    def prefs(self, monitor_id: str) -> MonitorPrefs:
        saved = self.monitors.get(monitor_id)
        return saved or MonitorPrefs(skip_reapply=any(m in monitor_id for m in SKIP_REAPPLY))


_LIMITS = {
    "min": (0, 99), "max": (1, 100), "brightness": (0, 100), "idle_brightness": (0, 100),
    "order": (0, 999), "scroll_amount": (1, 25), "scroll_panel_amount": (1, 25),
    "input": (0, 100), "output": (0, 100), "power_off_value": (4, 5), "brightness_code": (0, 255),
    "idle_seconds": (5, 24 * 3600), "event_delay_s": (0, 120), "target": (0, SDR_LEVEL),
    "value": (-65535, 65535), "latitude": (-90, 90), "longitude": (-180, 180),
}  # fmt: skip
_CHOICES = {
    "theme": THEMES, "off_action": OFF_ACTIONS, "schedule_speed": SPEEDS,
    "update_interval_ms": UPDATE_INTERVALS_MS, "sun": SUN_EVENTS, "action": HOTKEY_ACTIONS,
}  # fmt: skip
_ITEM_TYPES = {
    "schedule": ScheduleItem, "hotkeys": Hotkey, "calibration": CalibrationPoint,
}  # fmt: skip
_TIME = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d")


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and value == value


def _clean(kind: type, data: object):
    """Monta `kind` aceitando só campos conhecidos, do tipo certo e dentro dos limites."""
    result = kind()
    if not isinstance(data, dict):
        return result
    for f in fields(kind):
        if f.name not in data:
            continue
        name, value, default = f.name, data[f.name], getattr(result, f.name)
        if name in _ITEM_TYPES:
            if isinstance(value, list):
                setattr(
                    result,
                    name,
                    [_clean(_ITEM_TYPES[name], v) for v in value if isinstance(v, dict)],
                )
            continue
        if name == "monitors":
            if isinstance(value, dict):
                result.monitors = {k: _clean(MonitorPrefs, v) for k, v in value.items() if k}
            continue
        if isinstance(default, bool):
            ok = isinstance(value, bool)
        elif isinstance(default, int):
            ok = isinstance(value, int) and not isinstance(value, bool)
        elif isinstance(default, float):
            ok = _is_number(value)
        elif isinstance(default, list):
            ok = isinstance(value, list)
            value = (
                [
                    v
                    for v in value
                    if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 65535
                ]
                if ok
                else value
            )
        elif isinstance(default, dict):
            ok = isinstance(value, dict)
            value = (
                {
                    k: max(0, min(100, v))
                    for k, v in value.items()
                    if isinstance(v, int) and not isinstance(v, bool)
                }
                if ok
                else value
            )
        else:
            ok = isinstance(value, str)
        if not ok or (name in _CHOICES and value not in _CHOICES[name]):
            continue
        if name in _LIMITS:
            low, high = _LIMITS[name]
            value = max(low, min(high, value))
        setattr(result, name, value)
    if kind is MonitorPrefs:
        result.name = clean_alias(result.name)
        if result.min >= result.max:
            result.min, result.max = 0, 100
    elif kind is ScheduleItem and not _TIME.fullmatch(result.time):
        result.time = "08:00"
    elif kind is DisplaySettings and result.overlay not in OVERLAYS:
        result.overlay = "safe"
    return result


def settings_from_dict(data: object) -> DisplaySettings:
    return _clean(DisplaySettings, data)


def settings_path() -> Path:
    return app_dir() / "monitores.json"


def known_levels_path() -> Path:
    return app_dir() / "ultimo-brilho.json"


_lock = threading.RLock()


def load_display_settings(path: Path | None = None) -> DisplaySettings:
    """Nunca levanta: arquivo ausente, ilegível ou inválido vira o padrão."""
    try:
        with _lock:
            return settings_from_dict(_parse(_retry((path or settings_path()).read_bytes)))
    except OSError:
        return DisplaySettings()


def _write_json(path: Path, data: object) -> None:
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        _backup_if_invalid(path)
        tmp = path.with_suffix(".tmp")
        _retry(lambda: tmp.write_text(json.dumps(data, indent=2), encoding="utf-8"))
        _retry(lambda: tmp.replace(path))


def save_display_settings(settings: DisplaySettings, path: Path | None = None) -> None:
    _write_json(path or settings_path(), asdict(_clean(DisplaySettings, asdict(settings))))


def load_known_levels(path: Path | None = None) -> dict[str, int]:
    """Último brilho conhecido de cada monitor (id -> %)."""
    try:
        data = _parse(_retry((path or known_levels_path()).read_bytes))
    except OSError:
        return {}
    return _clean(ScheduleItem, {"levels": data}).levels


def save_known_levels(levels: dict[str, int], path: Path | None = None) -> None:
    _write_json(path or known_levels_path(), levels)
