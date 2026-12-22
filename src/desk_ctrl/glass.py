"""Vidro atrás do painel, no mesmo efeito que o TranslucentTB põe na barra de tarefas.

O `settings.json` dele só é lido. O efeito é o do próprio Windows, ligado por
`SetWindowCompositionAttribute`; a tinta por cima é pintada pelo painel.
"""

from __future__ import annotations

import ctypes as ct
import math
from ctypes import wintypes as w
from dataclasses import dataclass

from desk_ctrl.material import (
    BACKDROP_DARKEST,
    BACKDROP_LIGHTEST,
    KIND_ACRYLIC,
    KIND_BLUR,
    KIND_OPAQUE,
    MIN_CONTRAST_SUBTEXT,
    MIN_CONTRAST_TEXT,
    SURFACE_BASE_DARK,
    SURFACE_BASE_LIGHT,
    SURFACE_RESERVE_BACKDROP,
    MeasuredBackdrop,
    Rgb,
    Rgba,
    composite,
    contrast_ratio,
    glass_under,
)
from desk_ctrl.screen_windows import panel_material
from desk_ctrl.win32_common import bind

FAINT = 200 / 255  # sobre o vidro, o texto fraco é o próprio texto com esta opacidade
ACCENT_DISABLED = 0
ACCENTS = {KIND_BLUR: 3, KIND_ACRYLIC: 4}
WCA_ACCENT_POLICY = 0x13
DWMWA_CORNERS, CORNERS_DEFAULT, CORNERS_ROUND = 33, 0, 2


@dataclass(frozen=True)
class Glass:
    """O que o painel precisa para se pintar sobre o vidro."""

    kind: str
    tint: Rgba
    surface: Rgba | None  # fundo dos blocos; None: o de sempre
    notice: Rgba | None = None  # o da bateria baixa, mais denso: o vermelho pede mais contraste


def readable_tint(tint: Rgba, text: Rgb, backdrop: MeasuredBackdrop | None) -> Rgba:
    """A tinta, encorpada só até os títulos, que ficam direto no vidro, continuarem legíveis."""
    under = backdrop.backdrops() if backdrop else (BACKDROP_DARKEST, BACKDROP_LIGHTEST)
    alpha = tint[3]
    while alpha < 255 and any(
        contrast_ratio(text, seen) < MIN_CONTRAST_TEXT
        for behind in under
        for seen in glass_under((*tint[:3], alpha), behind)
    ):
        alpha = min(255, alpha + math.ceil(255 * 0.04))
    return (*tint[:3], alpha)


def light_surface(
    tint: Rgba, dark: bool, text: Rgb, subtext: Rgb, backdrop: MeasuredBackdrop | None
) -> Rgba:
    """O fundo mais leve em que se lê o que os quadros do painel têm: textos e ícones.

    A superfície de `material_for` também serve ao vermelho e ao verde de estado, que os quadros
    não têm; por isso ela sai bem mais densa.
    """
    under = (BACKDROP_DARKEST, BACKDROP_LIGHTEST)
    if backdrop:  # a folga vale para um vídeo ou janela que clareie com o painel aberto
        under = (*backdrop.backdrops(), SURFACE_RESERVE_BACKDROP)
    glasses = [seen for behind in under for seen in glass_under(tint, behind)]
    base = SURFACE_BASE_DARK if dark else SURFACE_BASE_LIGHT

    def readable(surface: Rgba) -> bool:
        for glass in glasses:
            block = composite(surface, glass)
            faint = composite((*text, round(255 * FAINT)), block)
            if contrast_ratio(faint, block) < MIN_CONTRAST_TEXT:
                return False
            if contrast_ratio(subtext, block) < MIN_CONTRAST_SUBTEXT:
                return False
        return True

    steps = (round(255 * step / 20) for step in range(3, 21))
    return next((s for a in steps if readable(s := (*base, a))), (*base, 255))


def panel_glass(
    hwnd: int, dark: bool, text: Rgb, subtext: Rgb, backdrop: MeasuredBackdrop | None,
    find=panel_material,
) -> Glass | None:  # fmt: skip
    """O vidro para a tela como está agora; None: o fundo normal do painel."""
    material = find(hwnd, dark, text, subtext, backdrop)
    if material is None:
        return None
    if material.kind == KIND_OPAQUE:
        return Glass(material.kind, material.tint, None)
    if material.kind not in ACCENTS:
        return None
    tint = readable_tint(material.tint, text, backdrop)
    surface = light_surface(tint, dark, text, subtext, backdrop)
    return Glass(material.kind, tint, surface, material.notice or material.surface)


class _AccentPolicy(ct.Structure):
    _fields_ = [("state", ct.c_int), ("flags", ct.c_int), ("color", ct.c_uint),
                ("animation", ct.c_int)]  # fmt: skip


class _CompositionData(ct.Structure):
    _fields_ = [("attribute", ct.c_int), ("data", ct.c_void_p), ("size", ct.c_size_t)]


def apply_effect(hwnd: int, glass: Glass | None) -> bool:
    """Liga o efeito do Windows atrás da janela, ou desliga. False se o Windows não aceitar."""
    state = ACCENTS.get(glass.kind, ACCENT_DISABLED) if glass else ACCENT_DISABLED
    color = 0
    if state:  # com alfa 0 o acrílico não funciona
        red, green, blue = glass.tint[:3]
        color = 1 << 24 | blue << 16 | green << 8 | red
    try:
        corners = ct.c_int(CORNERS_ROUND if state else CORNERS_DEFAULT)
        ct.WinDLL("dwmapi", winmode=0x800).DwmSetWindowAttribute(
            w.HWND(hwnd), DWMWA_CORNERS, ct.byref(corners), 4
        )
        policy = _AccentPolicy(state, 0, color, 0)
        data = _CompositionData(
            WCA_ACCENT_POLICY, ct.cast(ct.byref(policy), ct.c_void_p), ct.sizeof(policy)
        )
        user = ct.WinDLL("user32", winmode=0x800)
        change = bind(user.SetWindowCompositionAttribute, w.BOOL, w.HWND, ct.c_void_p)
        return bool(change(hwnd, ct.byref(data)))
    except (OSError, AttributeError):
        return False
