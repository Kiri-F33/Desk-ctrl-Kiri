"""Como um aparelho aparece na tela: símbolo, cor da carga e textos."""

from __future__ import annotations

import re

from PySide6.QtGui import QColor

from desk_ctrl.battery import Device
from desk_ctrl.config import ICON_KINDS
from desk_ctrl.monitor import DeviceStatus, detail_line
from desk_ctrl.visual import COLOR_ASLEEP, COLOR_LOW, COLOR_OK

ICON_FONTS = ["Segoe Fluent Icons", "Segoe MDL2 Assets"]
GLYPHS = {
    "keyboard": "",
    "mouse": "",
    "headset": "",
    "controller": "",
    "phone": "",  # CellPhone
    "generic": "",
    "headphones": "",  # Headphone (o mesmo glifo do "headset" automático)
    "headset_mic": "",  # Headset
    "speaker": "",  # Speakers
}
GLYPH_CHARGING = (
    "⚡"  # o mesmo raio no painel e no widget (um glifo da fonte de ícones sairia vazio)
)

_KIND_WORDS = (
    ("controller", ("controller", "dualsense", "gamepad", "xbox")),
    ("headset", ("headset", "headphone", "fone", "buds", "airpods", "hands-free", "kiri", "alaxe")),
    ("mouse", ("mouse", "x11")),
    ("keyboard", ("keyboard", "teclado", "ak820")),
)


def level_color(level: int | None, asleep: bool, threshold: int, low: QColor = COLOR_LOW) -> QColor:
    if asleep or level is None:
        return COLOR_ASLEEP
    return low if level <= threshold else COLOR_OK


def device_kind(name: str) -> str:
    """Adivinha o tipo pelo nome: keyboard, mouse, headset... (só quando o Windows não informa)."""
    lowered = name.lower()
    for kind, words in _KIND_WORDS:
        # A palavra precisa começar ali ("telefone" não é "fone"); antes dela pode haver dígito
        # ("X11mouse2").
        if any(re.search(rf"(?<![a-z]){re.escape(word)}", lowered) for word in words):
            return kind
    return "generic"


def kind_of(device: Device) -> str:
    """Tipo informado pelo Windows ou pelo dongle; sem ele, o palpite pelo nome."""
    return device.kind if device.kind in GLYPHS else device_kind(device.name)


def glyph_for(device: Device) -> str:
    return GLYPHS[kind_of(device)]


INTERVAL_PRESETS = (
    (30, "30 segundos"),
    (60, "1 minuto"),
    (120, "2 minutos"),
    (300, "5 minutos"),
    (600, "10 minutos"),
    (900, "15 minutos"),
    (1800, "30 minutos"),
    (3600, "1 hora"),
)


def interval_label(seconds: int) -> str:
    for value, label in INTERVAL_PRESETS:
        if value == seconds:
            return label
    return f"{seconds} segundos"


# (tipo gravado na config, texto da caixa); "" = Automático, o ícone de hoje.
_ICON_LABELS = {
    "mouse": "Mouse",
    "keyboard": "Teclado",
    "headphones": "Fone de ouvido",
    "headset_mic": "Headset",
    "speaker": "Caixa de som",
    "controller": "Controle",
    "phone": "Celular",
    "generic": "Outro",
}
ICON_CHOICES = (("", "Automático"), *((kind, _ICON_LABELS[kind]) for kind in _ICON_LABELS))
assert {kind for kind, _ in ICON_CHOICES[1:]} == set(ICON_KINDS)


def status_detail(status: DeviceStatus) -> str:
    """Leitura, via e estado, para reconhecer o dispositivo: `72% · 2.4 GHz · carregando`.

    Dormindo, a leitura já vem no estado (`dormindo · última leitura 64% …`).
    """
    detail = detail_line(status)
    if status.asleep:
        return detail
    return " · ".join(part for part in (f"{status.device.level}%", detail) if part)
