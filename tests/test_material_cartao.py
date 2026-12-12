"""O contraste do material vale com a camada do cartão por cima, o que o usuário de fato vê."""

import itertools
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from desk_ctrl.material import (  # noqa: E402
    BACKDROP_DARKEST,
    BACKDROP_LIGHTEST,
    CARD_DARK,
    CARD_LIGHT,
    GLASS_GLOSS,
    MIN_CONTRAST_SUBTEXT,
    MIN_CONTRAST_TEXT,
    SEGMENT_HOVER,
    SEGMENT_ON_DARK,
    SEGMENT_ON_LIGHT,
    SEGMENT_SHADE_DARK,
    SEGMENT_SHADE_LIGHT,
    MeasuredBackdrop,
    composite,
    contrast_ratio,
    material_for,
)
from desk_ctrl.translucenttb import Appearance  # noqa: E402
from desk_ctrl.visual import VISUAL_MODERNO, theme_colors  # noqa: E402

ACCENTS = ("clear", "blur", "acrylic", "opaque")
COLORS = (
    (0, 0, 0, 0),
    (255, 255, 255, 255),
    (0, 0, 0, 255),
    (214, 40, 120, 170),
    (30, 90, 200, 255),
)


def _rgb(color) -> tuple[int, int, int]:
    return (color.red(), color.green(), color.blue())


@pytest.mark.parametrize("dark", [False, True])
def test_camada_do_cartao_igual_a_do_tema(dark: bool) -> None:
    card = theme_colors(dark, VISUAL_MODERNO).card
    expected = CARD_DARK if dark else CARD_LIGHT
    assert expected == (card.red(), card.green(), card.blue(), card.alpha())


@pytest.mark.parametrize("dark", [False, True])
def test_aba_escolhida_igual_a_do_tema(dark: bool) -> None:
    # A cor da aba escolhida usada na conta da superfície tem que ser a do tema (o contraste sob
    # ela é conferido em test_texto_legivel_nas_abas).
    on = theme_colors(dark, VISUAL_MODERNO).segment_on
    expected = SEGMENT_ON_DARK if dark else SEGMENT_ON_LIGHT
    assert expected == (on.red(), on.green(), on.blue(), on.alpha())


@pytest.mark.parametrize(
    ("dark", "accent", "color"), list(itertools.product([False, True], ACCENTS, COLORS))
)
def test_texto_legivel_sobre_o_cartao(dark: bool, accent: str, color) -> None:
    theme = theme_colors(dark, VISUAL_MODERNO)
    text, sub = _rgb(theme.text), _rgb(theme.subtext)
    material = material_for(Appearance(accent, color), dark, text, sub)
    # No vidro, o cartão é a superfície do material (ela carrega o contraste); no opaco, o do tema.
    layer = material.surface or (CARD_DARK if dark else CARD_LIGHT)
    for backdrop in (BACKDROP_DARKEST, BACKDROP_LIGHTEST):
        plain = composite(material.tint, backdrop)
        for glass in (plain, composite(GLASS_GLOSS, plain)):  # sem e com o brilho do topo
            under = composite(layer, glass)
            assert contrast_ratio(text, under) >= MIN_CONTRAST_TEXT
            assert contrast_ratio(sub, under) >= MIN_CONTRAST_SUBTEXT


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("accent", ["clear", "blur", "acrylic"])
def test_superficie_do_vidro_parte_do_cartao_do_tema(dark: bool, accent: str) -> None:
    # A superfície é a base do tema com o cartão do tema por cima: nunca mais leve que o cartão.
    theme = theme_colors(dark, VISUAL_MODERNO)
    material = material_for(
        Appearance(accent, (0, 0, 0, 0)), dark, _rgb(theme.text), _rgb(theme.subtext)
    )
    card = CARD_DARK if dark else CARD_LIGHT
    assert material.surface is not None and material.surface[3] >= card[3]


TAB_COLORS = (*COLORS, (200, 40, 40, 255))  # vermelho: no claro reprovava sem a conta das abas


@pytest.mark.parametrize(
    ("dark", "accent", "color", "measured"),
    list(
        itertools.product(
            [False, True], ("clear", "blur"), TAB_COLORS, (None, 0, 40, 128, 200, 255)
        )
    ),
)
def test_texto_legivel_nas_abas(dark: bool, accent: str, color, measured) -> None:
    """Abas sobre a superfície: pastilha (com a sombra no claro), aba escolhida e sob o mouse."""
    theme = theme_colors(dark, VISUAL_MODERNO)
    text, sub = _rgb(theme.text), _rgb(theme.subtext)
    backdrop = None if measured is None else MeasuredBackdrop.gray(measured, measured)
    material = material_for(Appearance(accent, color), dark, text, sub, backdrop)
    assert material.surface is not None
    segment_on = SEGMENT_ON_DARK if dark else SEGMENT_ON_LIGHT
    # Pastilhas: a das abas (no escuro, a superfície) e a do Histórico (dentro do cartão).
    shades = [(0, 0, 0, 0), SEGMENT_SHADE_DARK] if dark else [SEGMENT_SHADE_LIGHT]
    backdrops = (BACKDROP_DARKEST, BACKDROP_LIGHTEST) if backdrop is None else backdrop.backdrops()
    for wall in backdrops:
        plain = composite(material.tint, wall)
        for glass in (plain, composite(GLASS_GLOSS, plain)):  # as abas ficam sob o brilho
            for shade in shades:
                pill = composite(shade, composite(material.surface, glass))
                assert contrast_ratio(sub, pill) >= MIN_CONTRAST_SUBTEXT, (wall, glass)
                assert contrast_ratio(text, composite(segment_on, pill)) >= MIN_CONTRAST_TEXT
                hover = composite(SEGMENT_HOVER, pill)
                assert contrast_ratio(sub, hover) >= MIN_CONTRAST_SUBTEXT, (wall, glass)
