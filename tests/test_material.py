"""Mapa de materiais do painel (função pura) e contraste do texto."""

import itertools
import math

import pytest

from desk_ctrl.material import (
    BACKDROP_DARKEST,
    BACKDROP_LIGHTEST,
    GLASS_GLOSS,
    GLASS_TONE_DARK,
    Material,
    composite,
    contrast_ratio,
    glass_under,
    material_for,
)
from desk_ctrl.translucenttb import Appearance
from desk_ctrl.visual import VISUAL_MODERNO, theme_colors


def _texts(dark: bool):
    t = theme_colors(dark, VISUAL_MODERNO)
    return (t.text.red(), t.text.green(), t.text.blue()), (
        t.subtext.red(),
        t.subtext.green(),
        t.subtext.blue(),
    )


# Tinta do vidro sem medição (escuro: blur 30%, acrílico 40%; claro: 40% e 50%).
GLASS_TINT = {False: {"blur": 0.40, "acrylic": 0.50}, True: {"blur": 0.30, "acrylic": 0.40}}


def make(accent: str, color=(0, 0, 0, 0), dark=False) -> Material:
    text, sub = _texts(dark)
    return material_for(Appearance(accent, color), dark, text, sub)


@pytest.mark.parametrize(
    ("accent", "kind"),
    [
        ("clear", "blur"),  # um degrau acima: vidro vira blur suave
        ("blur", "acrylic"),  # blur vira acrílico
        ("acrylic", "acrylic"),
        ("mica", "mica"),
        ("opaque", "opaque"),
        ("normal", "default"),  # fundo de hoje
    ],
)
def test_mapa_de_materiais(accent, kind):
    assert make(accent).kind == kind


def test_sem_aparencia_ou_accent_desconhecido_e_o_fundo_de_hoje():
    text, sub = _texts(False)
    assert material_for(None, False, text, sub).kind == "default"
    assert make("xyz").kind == "default"


def test_default_nao_tem_tinta():
    assert make("normal", (255, 0, 0, 255)).tint == (0, 0, 0, 0)


@pytest.mark.parametrize("kind", ["clear", "blur", "acrylic"])
def test_alfa_zero_usa_o_tom_do_vidro(kind):
    # No escuro o vidro é um pouco mais claro que o tema (32): com o tom do tema, sobre papel de
    # parede escuro, tinta e fundo ficavam da mesma cor e o painel não parecia vidro.
    assert make(kind, dark=False).tint[:3] == (243, 243, 243)
    assert make(kind, dark=True).tint[:3] == GLASS_TONE_DARK
    assert GLASS_TONE_DARK > (32, 32, 32)


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize(("accent", "kind"), [("clear", "blur"), ("blur", "acrylic")])
@pytest.mark.parametrize("color", [(0, 0, 0, 0), (0, 120, 215, 128), (255, 255, 0, 255)])
def test_vidro_tem_tinta_baixa_e_fixa(dark, accent, kind, color):
    # O fundo borrado tem que aparecer: tinta baixa, qualquer que seja a cor. Os valores ficam
    # escritos aqui (não lidos da tabela do código): subir a tinta tem de reprovar.
    tint = make(accent, color, dark).tint
    assert tint[3] == math.ceil(GLASS_TINT[dark][kind] * 255)  # nunca abaixo, por arredondar
    assert tint[3] <= 128


@pytest.mark.parametrize("dark", [False, True])
def test_blur_nunca_e_mais_pesado_que_acrilico(dark):
    # a legibilidade pode igualar as duas tintas; o que muda então é o efeito (blur x acrílico)
    assert make("clear", dark=dark).tint[3] <= make("blur", dark=dark).tint[3]


def test_cor_com_alfa_tinge_o_material():
    base = make("blur", dark=True).tint
    tinted = make("blur", (255, 0, 0, 160), dark=True).tint
    assert tinted[0] > base[0]  # mais vermelho
    assert tinted[1] <= base[1] and tinted[2] <= base[2]
    # a mesma cor com alfa 0 não tinge
    assert make("blur", (255, 0, 0, 0), dark=True).tint == base


def test_opaque_e_solido():
    assert make("opaque", dark=True).tint == (32, 32, 32, 255)
    assert make("opaque", (0, 40, 120, 255), dark=True).tint == (0, 40, 120, 255)


def test_contraste_conhecido():
    assert contrast_ratio((0, 0, 0), (255, 255, 255)) == pytest.approx(21.0)
    assert contrast_ratio((255, 255, 255), (255, 255, 255)) == pytest.approx(1.0)


def test_composicao():
    assert composite((255, 0, 0, 128), (0, 0, 0)) == (128, 0, 0)
    assert composite((10, 20, 30, 255), (200, 200, 200)) == (10, 20, 30)


COLORS = [
    (0, 0, 0, 255),
    (255, 255, 255, 255),
    (255, 255, 255, 40),
    (0, 0, 0, 10),
    (200, 30, 30, 200),
    (30, 30, 200, 90),
    (255, 255, 0, 255),
    (0, 0, 0, 0),
]


@pytest.mark.parametrize(
    ("accent", "color", "dark"),
    list(itertools.product(["clear", "blur", "acrylic", "opaque"], COLORS, [False, True])),
)
def test_texto_legivel_sobre_qualquer_fundo(accent, color, dark):
    """Pior caso: o fundo mais escuro e o mais claro previstos. Texto 4,5:1; texto fraco 3:1.

    No opaco o texto fica direto sobre a tinta. No vidro nenhum texto fica direto sobre ele: fica
    sobre a superfície (cartões, abas, avisos), que é o que se confere, com e sem o brilho do topo.
    """
    text, sub = _texts(dark)
    material = make(accent, color, dark)
    tint = material.tint
    assert 1 <= tint[3] <= 255
    for backdrop in (BACKDROP_DARKEST, BACKDROP_LIGHTEST):
        if material.kind == "opaque":
            unders = [composite(tint, backdrop)]
        else:
            assert material.surface is not None
            glass = composite(tint, backdrop)
            glossy = composite(GLASS_GLOSS, glass)
            unders = [composite(material.surface, g) for g in (glass, glossy)]
        for under in unders:
            assert contrast_ratio(text, under) >= 4.5
            assert contrast_ratio(sub, under) >= 3.0


def test_vidro_com_e_sem_o_brilho_do_topo():
    """`glass_under`: o vidro sobre o fundo e o mesmo vidro sob o brilho do topo (onde ficam as
    abas). Valores escritos aqui: a superfície tem de vencer os dois, e um brilho esquecido na
    conta deixava a superfície ilegível sob ele (o gabarito dos outros testes não o pegava)."""
    assert GLASS_GLOSS == (255, 255, 255, 20)
    # Tinta (60,60,60) a 30% sobre (100,0,200): 88,18,158; o brilho branco a 20/255 por cima.
    assert glass_under((60, 60, 60, 77), (100, 0, 200)) == ((88, 18, 158), (101, 37, 166))
    assert glass_under((60, 60, 60, 77), (0, 0, 0)) == ((18, 18, 18), (37, 37, 37))
    plain, glossy = glass_under((243, 243, 243, 102), (0, 0, 0))
    assert plain == (97, 97, 97) and glossy == composite(GLASS_GLOSS, plain)
