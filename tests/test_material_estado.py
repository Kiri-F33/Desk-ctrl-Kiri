"""O material garante contraste também para as cores de estado (baixa, carregando, dormindo) e
para os fundos mais extremos (preto e branco puros)."""

import itertools

import pytest

from desk_ctrl.material import (
    BACKDROP_DARKEST,
    BACKDROP_LIGHTEST,
    CARD_DARK,
    CARD_LIGHT,
    GLASS_GLOSS,
    STATE_COLORS_DARK,
    STATE_COLORS_LIGHT,
    MeasuredBackdrop,
    composite,
    contrast_ratio,
    material_for,
)
from desk_ctrl.translucenttb import Appearance
from desk_ctrl.visual import VISUAL_MODERNO, theme_colors

COLORS = (
    (0, 0, 0, 0),
    (255, 255, 255, 255),
    (30, 90, 200, 255),
    (214, 40, 120, 170),
    (255, 160, 0, 255),
)


def _rgb(c):
    return (c.red(), c.green(), c.blue())


@pytest.mark.parametrize("dark", [False, True])
def test_cores_de_estado_iguais_as_do_tema(dark):
    t = theme_colors(dark, VISUAL_MODERNO)
    low, charge, asleep = STATE_COLORS_DARK if dark else STATE_COLORS_LIGHT
    assert (low, charge, asleep) == (_rgb(t.low), _rgb(t.charge), _rgb(t.asleep))


def test_fundos_extremos_sao_preto_e_branco():
    assert BACKDROP_DARKEST == (0, 0, 0)
    assert BACKDROP_LIGHTEST == (255, 255, 255)


@pytest.mark.parametrize(
    ("dark", "accent", "color"),
    list(itertools.product([False, True], ["clear", "blur", "acrylic", "opaque"], COLORS)),
)
def test_baixa_e_carregando_legiveis_em_texto_grande(dark, accent, color):
    t = theme_colors(dark, VISUAL_MODERNO)
    material = material_for(Appearance(accent, color), dark, _rgb(t.text), _rgb(t.subtext))
    tint = material.tint
    card = CARD_DARK if dark else CARD_LIGHT
    states = STATE_COLORS_DARK if dark else STATE_COLORS_LIGHT
    for backdrop in (BACKDROP_DARKEST, BACKDROP_LIGHTEST):
        if material.surface is None:  # opaco: o texto fica sobre a tinta e sobre o cartão
            glass = composite(tint, backdrop)
            unders = [glass, composite(card, glass)]
        else:  # vidro: só sobre a superfície (com e sem o brilho do topo)
            glass = composite(tint, backdrop)
            glossy = composite(GLASS_GLOSS, glass)
            unders = [composite(material.surface, g) for g in (glass, glossy)]
        for under in unders:
            assert contrast_ratio(_rgb(t.subtext), under) >= 3.0  # dormindo (título e leitura)
            assert contrast_ratio(_rgb(t.text), under) >= 4.5
            for state in states[:2]:  # baixa e carregando: texto grande e negrito, 3:1
                assert contrast_ratio(state, under) >= 3.0, (state, backdrop, tint)


def test_blur_escuro_deixa_o_fundo_aparecer_e_o_cartao_segura_o_contraste():
    # Antes a tinta do painel ia a 84% para o texto ler direto sobre o vidro, e o vidro sumia.
    # Agora a tinta fica baixa e quem fica firme sobre o fundo claro é a superfície do cartão.
    t = theme_colors(True, VISUAL_MODERNO)
    text, sub = _rgb(t.text), _rgb(t.subtext)
    material = material_for(Appearance("clear", (0, 0, 0, 0)), True, text, sub)
    assert material.tint[3] <= 80
    assert material.surface is not None and material.surface[3] >= 200
    # Sobre fundo escuro medido, o cartão alivia até a folga do fundo de reserva (cinza médio).
    dark_wall = material_for(
        Appearance("clear", (0, 0, 0, 0)), True, text, sub, MeasuredBackdrop.gray(10, 50)
    )
    assert dark_wall.surface is not None and CARD_DARK[3] < dark_wall.surface[3] < 200


# O vermelho de bateria baixa também é texto normal (13 px, peso normal) no aviso de erro
# (`_notice`) e no estado vazio com erro: ali vale 4,5:1, e não os 3:1 do percentual em negrito.
# Fica sobre a superfície própria do aviso (`Material.notice`), para os cartões não encorparem.
NOTICE_BACKDROPS = (
    None,
    MeasuredBackdrop.gray(0, 0),
    MeasuredBackdrop.gray(0, 40),
    MeasuredBackdrop.gray(30, 200),  # foto comum: no claro, o aviso caía a 3,86:1
    MeasuredBackdrop.gray(100, 140),
    MeasuredBackdrop.gray(128, 128),
    MeasuredBackdrop.gray(255, 255),
    MeasuredBackdrop((0, 0, 0), (16, 16, 16), uncertain=True),  # captura toda preta
)


@pytest.mark.parametrize(
    ("dark", "accent", "color", "backdrop"),
    list(itertools.product([False, True], ["clear", "blur"], COLORS, NOTICE_BACKDROPS)),
)
def test_aviso_de_erro_vermelho_legivel_como_texto_normal(dark, accent, color, backdrop):
    t = theme_colors(dark, VISUAL_MODERNO)
    material = material_for(
        Appearance(accent, color), dark, _rgb(t.text), _rgb(t.subtext), backdrop
    )
    assert material.notice is not None
    assert material.surface is not None and material.notice[3] >= material.surface[3]
    if backdrop is None or backdrop.uncertain:
        walls = [BACKDROP_DARKEST, BACKDROP_LIGHTEST]
    else:  # o fundo medido e os cinzas entre os dois limites dele
        lo, hi = backdrop.darkest[0], backdrop.lightest[0]
        walls = [(g, g, g) for g in range(lo, hi + 1, 5)] + [backdrop.lightest]
    for wall in walls:
        glass = composite(material.tint, wall)
        for under_glass in (glass, composite(GLASS_GLOSS, glass)):  # sem e com o brilho do topo
            under = composite(material.notice, under_glass)
            assert contrast_ratio(_rgb(t.low), under) >= 4.5, (wall, material)
            assert contrast_ratio(_rgb(t.subtext), under) >= 3.0  # estado vazio sem erro


@pytest.mark.parametrize("accent", ["clear", "blur"])
def test_aviso_tem_superficie_propria_e_nao_encorpa_os_cartoes(accent):
    # No escuro, exigir 4,5:1 do vermelho em todo cartão deixava os cartões quase opacos sobre
    # fundo de 40 (o vidro some deles). Só a caixa do aviso encorpa.
    t = theme_colors(True, VISUAL_MODERNO)
    text, sub = _rgb(t.text), _rgb(t.subtext)
    wall = MeasuredBackdrop.gray(40, 40)
    material = material_for(Appearance(accent, (0, 0, 0, 0)), True, text, sub, wall)
    assert material.surface is not None and material.surface[3] < 160  # a folga, não opaco
    assert material.notice is not None and material.notice[3] > material.surface[3]
    # No claro sem medição, o aviso fica mais firme que o cartão do tema (que deixava 3,63:1).
    t = theme_colors(False, VISUAL_MODERNO)
    light = material_for(Appearance(accent, (0, 0, 0, 0)), False, _rgb(t.text), _rgb(t.subtext))
    assert light.surface == CARD_LIGHT
    assert light.notice is not None and light.notice[3] > CARD_LIGHT[3]


def test_opaco_e_sem_vidro_nao_tem_superficie_do_aviso():
    t = theme_colors(False, VISUAL_MODERNO)
    for accent in ("opaque", "mica", "normal"):
        material = material_for(
            Appearance(accent, (0, 0, 0, 0)), False, _rgb(t.text), _rgb(t.subtext)
        )
        assert material.notice is None
