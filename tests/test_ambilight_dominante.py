"""Cada zona do Ambilight mostra a cor que mais ocupa a zona, e cor quente não vira branco."""

from __future__ import annotations

import colorsys
import itertools
import random

import pytest

from desk_ctrl import ajazz_wireless as sem_fio
from desk_ctrl import rgb_live as live

# vermelho, laranja, amarelo, verde, ciano, azul e roxo
SETE = ((229, 72, 77), (247, 107, 21), (255, 197, 61), (70, 167, 88), (0, 162, 199),
        (62, 99, 221), (142, 78, 198))
CINZA = (60, 60, 60)


def quadro(pontos):
    return b"".join(bytes((b, g, r, 255)) for r, g, b in pontos)


def cheia(cor):
    return quadro([cor] * 576)


def dividido(*partes):
    """`(cor, pontos)` na ordem das linhas."""
    pontos = [cor for cor, quantos in partes for _ in range(quantos)]
    assert len(pontos) == 576
    return quadro(pontos)


def tom(cor):
    return colorsys.rgb_to_hsv(*(c / 255 for c in cor))[0] * 360


def longe(a, b):
    return min(abs(a - b), 360 - abs(a - b))


def analise(pixels):
    return live.AmbilightAnalyzer().process(pixels)


def nas_teclas(pixels):
    return tom(live.keys_rgb(analise(pixels).solid))


def puro(cor):
    """O tom nas teclas com a cor na tela toda: a luz do LED não tem os mesmos graus da tela."""
    return nas_teclas(cheia(cor))


def ordens():
    sorteio = random.Random(8)
    yield SETE
    yield SETE[::-1]
    for _ in range(20):
        yield tuple(sorteio.sample(SETE, 7))


@pytest.mark.parametrize("altura", [18, 9, 5])  # faixas na tela toda ou só numa parte dela
@pytest.mark.parametrize("ordem", list(ordens()))
def test_c8_cada_zona_no_tom_da_sua_faixa(ordem, altura):
    linha = [ordem[x * 7 // 32] for x in range(32)]
    zonas = analise(quadro(linha * altura + [CINZA] * 32 * (18 - altura))).zones
    erros = [round(longe(tom(live.keys_rgb(z)), tom(c))) for z, c in zip(zonas, ordem, strict=True)]
    assert max(erros) <= 20, erros


def test_c8_trinta_e_seis_verdes_vencem_onze_cianos_na_mesma_zona():
    verde, ciano = SETE[3], SETE[4]
    pontos = [CINZA] * 576
    for y in range(18):  # a zona do meio vai da coluna 13 à 18
        pontos[y * 32 + 14] = pontos[y * 32 + 15] = verde
    for y in range(11):
        pontos[y * 32 + 18] = ciano
    assert longe(tom(live.keys_rgb(analise(quadro(pontos)).zones[3])), tom(verde)) <= 12


@pytest.mark.parametrize("cinzas", [0, 288])
@pytest.mark.parametrize(("maior", "menor"), list(itertools.permutations(SETE, 2)))
def test_c8_sessenta_e_cinco_por_cento_vence(maior, menor, cinzas):
    coloridos = 576 - cinzas
    a = round(.65 * coloridos)
    # Espalhados por igual, para cada zona também ter a mesma divisão.
    pontos, sorteio = [CINZA] * cinzas + [maior] * a + [menor] * (coloridos - a), random.Random(65)
    sorteio.shuffle(pontos)
    cor = nas_teclas(quadro(pontos))
    assert longe(cor, puro(maior)) <= 6
    assert longe(cor, puro(maior)) < longe(cor, puro(menor))


@pytest.mark.parametrize(
    ("maior", "menor"),
    [
        ((64, 128, 64), (255, 0, 255)),  # a maior no limite do croma, contra a cor mais viva
        ((255, 191, 191), (0, 0, 255)),  # clara contra pura
        ((64, 0, 0), (0, 255, 255)),  # escura contra clara
        ((0, 120, 184), (255, 255, 0)),
    ],
)
def test_c8_vale_para_qualquer_cor_de_croma_64(maior, menor):
    assert longe(nas_teclas(dividido((maior, 374), (menor, 202))), puro(maior)) <= 6


@pytest.mark.parametrize("divisa", range(0, 360, 15))
def test_tons_dos_dois_lados_de_uma_divisa_de_grupo_contam_juntos(divisa):
    def cor(h):
        return tuple(round(255 * c) for c in colorsys.hsv_to_rgb((h % 360) / 360, .8, .8))

    antes, depois, outra = cor(divisa - 2), cor(divisa + 2), cor(divisa + 180)
    saida = nas_teclas(dividido((antes, 173), (depois, 173), (outra, 230)))
    assert longe(saida, puro(cor(divisa))) <= 6


@pytest.mark.parametrize("viva", [(255, 0, 0), (70, 167, 88), (96, 32, 32), (32, 32, 96)])
@pytest.mark.parametrize(
    "apagada", [(100, 140, 160), (160, 140, 100), (63, 0, 0), (192, 192, 255), (140, 100, 150)],
)
def test_cor_viva_em_um_quarto_vence_o_fundo_apagado(viva, apagada):
    if longe(tom(viva), tom(apagada)) < 40:
        pytest.skip("mesmo tom: contam juntas")
    cor = nas_teclas(dividido((viva, 144), (apagada, 432)))
    # Um fundo de tom vizinho e mais claro ainda puxa um pouco a cor, sem tirar o lugar da viva.
    assert longe(cor, puro(viva)) <= 15
    assert longe(cor, puro(viva)) < longe(cor, puro(apagada))


@pytest.mark.parametrize(("a", "b"), list(itertools.combinations(SETE, 2)))
def test_divisa_quase_ao_meio_oscilando_um_ponto_nao_faz_a_cor_pular(a, b):
    for n in range(259, 317, 3):  # de 45% a 55%
        analisador = live.AmbilightAnalyzer()
        tons = [tom(live.keys_rgb(analisador.process(
            dividido((a, n + i % 2), (b, 576 - n - i % 2))).solid)) for i in range(8)]
        assert all(longe(x, y) <= 10 for x, y in itertools.pairwise(tons)), (n, tons)


@pytest.mark.parametrize(("antes", "depois"), list(itertools.permutations(SETE[::2], 2)))
def test_o_tom_de_antes_nao_segura_a_cor_que_perdeu_a_area(antes, depois):
    analisador = live.AmbilightAnalyzer()
    analisador.process(cheia(antes))
    saida = analisador.process(dividido((depois, 374), (antes, 202))).solid
    assert longe(tom(live.keys_rgb(saida)), puro(depois)) <= 6


def colunas(pixels):
    """As 15 colunas do teclado sem fio e a cor geral."""
    q = analise(pixels)
    fita = [live.keys_rgb(p) for p in live.interpolate_strip_pixels(q.zones, live.EXTRA_LEDS)]
    geral = live.keys_rgb(q.solid)
    return set(sem_fio.WirelessStream().encode(fita, geral, 0)) | {sem_fio.nearest(geral)}


@pytest.mark.parametrize("quente", [(224, 172, 140), (150, 100, 60)])
def test_c9_pele_e_madeira_dao_coluna_laranja(quente):
    assert colunas(cheia(quente)) == {0x08}


@pytest.mark.parametrize("claridade", range(0, 256, 5))
def test_c9_cinza_fica_branco_ou_apagado(claridade):
    sorteio = random.Random(claridade)
    base = min(claridade, 223)
    tingidos = [tuple(base + sorteio.randint(0, 32) for _ in range(3)) for _ in range(6)]
    for cinza in [(claridade,) * 3, *tingidos]:
        assert colunas(cheia(cinza)) <= {sem_fio.BLACK, sem_fio.WHITE}, cinza
