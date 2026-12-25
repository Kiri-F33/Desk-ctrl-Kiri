"""Cor do Ambilight: fiel à tela, sem cor inventada. Do quadro até as teclas, pelo motor inteiro."""

from __future__ import annotations

import colorsys
from unittest.mock import MagicMock, Mock, patch

import pytest

from desk_ctrl import ajazz_wireless as sem_fio
from desk_ctrl import rgb_live as live

FUNDO, ROXO = (20, 17, 28), (124, 58, 237)


def quadro(*partes):
    """Um quadro 32x18 com `(cor, pontos)` na ordem das linhas; `None` pontos = o resto."""
    pontos = []
    for cor, quantos in partes:
        pontos += [cor] * (576 - len(pontos) if quantos is None else quantos)
    return b"".join(bytes((b, g, r, 255)) for r, g, b in pontos)


def cheia(cor):
    return quadro((cor, None))


def motor(fases, zonas=(), usb=False):
    """Roda o motor com `(segundos, quadro)` em cada fase.

    Devolve o que foi para as teclas `(hora, fita, cor geral)` e para o gabinete.
    """
    agora, teclas, gabinete = [0.0], [], []
    fim = sum(segundos for segundos, _ in fases)
    trocas = dict(zonas)  # hora -> parte da tela

    class Tela(live._ScreenBackend):
        clock = staticmethod(lambda: agora[0])

        def read(self):
            limite = 0.0
            for segundos, pixels in fases:
                limite += segundos
                if agora[0] < limite:
                    return self._color(pixels)
            return self._color(fases[-1][1])

    def espera(segundos):
        agora[0] += segundos
        for hora in [h for h in trocas if h <= agora[0]]:
            engine.set_ambilight_zone(trocas.pop(hora))
        if agora[0] >= fim:
            engine._stop_event.set()

    extra = Mock(show=lambda fita, cor, nivel: teclas.append((agora[0], fita, cor)))
    erros = []
    with patch.object(live, "_Dxgi", Tela), patch.object(
        live, "write_live_channel_frames",
        side_effect=lambda dev, frames, *a, **k: gabinete.append(frames),
    ):
        engine = live.RgbLiveEngine(
            MagicMock() if usb else object(),
            Mock(load=Mock(return_value=live.RgbLiveConfig((1, 2)))),
            screen_factory=live.ScreenCaptureProvider, lock_checker=lambda: False,
            clock=lambda: agora[0], sleep=espera, timer_factory=Mock,
            extra_factory=lambda config: extra)
        engine._run("ambilight", erros.append)
    assert erros == []
    return teclas, gabinete


def nas_teclas(pixels):
    return motor([(1, pixels)])[0][-1][2]


def hsv(cor):
    h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in cor))
    return h * 360, s, v * 255


def longe(a, b):
    return min(abs(a - b), 360 - abs(a - b))


@pytest.mark.parametrize("tela", [(30, 30, 46), (20, 17, 28), (16, 16, 24)])
def test_c1_cinza_escuro_vira_branco_fraco_puxado_para_o_tom(tela):
    tom, saturacao, pico = hsv(nas_teclas(cheia(tela)))
    assert 0.03 <= saturacao <= 0.25
    assert longe(tom, hsv(tela)[0]) <= 20
    assert 20 <= pico <= 60


@pytest.mark.parametrize("cinza", [60, 128])
def test_c1_cinza_neutro_nao_ganha_cor(cinza):
    assert hsv(nas_teclas(cheia((cinza,) * 3)))[1] <= 0.02


def test_c2_a_cor_que_saiu_da_tela_nao_fica():
    rosa, cinza = cheia((255, 105, 180)), cheia((60, 60, 60))
    depois = motor([(3, rosa), (3, cinza)])[0][-1][2]
    novo = nas_teclas(cinza)
    assert all(abs(a - b) <= 2 for a, b in zip(depois, novo, strict=True)), (depois, novo)


@pytest.mark.parametrize(
    "tela",
    [(255, 0, 0), (255, 105, 180), (0, 160, 60), (120, 180, 255), (224, 172, 140), (120, 60, 200)],
)
def test_c3_cor_de_verdade_sai_forte(tela):
    tom, saturacao, pico = hsv(nas_teclas(cheia(tela)))
    assert longe(tom, hsv(tela)[0]) <= 20
    assert saturacao >= hsv(tela)[1]
    assert pico >= 160


def test_c3_branco_sai_branco():
    _, saturacao, pico = hsv(nas_teclas(cheia((255, 255, 255))))
    assert saturacao <= 0.02
    assert pico == 255


@pytest.mark.parametrize(
    "tela",
    [
        quadro(((255, 0, 0), 288), ((0, 255, 0), None)),  # em cima e embaixo
        b"".join(quadro(((255, 0, 0), 16), ((0, 255, 0), 16))[:128] for _ in range(18)),  # lados
    ],
)
def test_c4_vermelho_e_verde_nunca_dao_amarelo(tela):
    tom = hsv(nas_teclas(tela))[0]
    assert min(longe(tom, 0), longe(tom, 120)) <= 20


@pytest.mark.parametrize("pontos", [11, 12])  # 2% das 576 células
def test_c4_dois_por_cento_de_cor_quase_nao_pinta(pontos):
    assert hsv(nas_teclas(quadro((ROXO, pontos), (FUNDO, None))))[1] <= 0.40


def test_c4_um_quarto_de_cor_pinta():
    tela = quadro((ROXO, 144), (FUNDO, None))
    teclas = motor([(1, tela)])[0][-1]
    assert hsv(teclas[2])[1] >= 0.60
    assert all(hsv(c)[1] >= 0.60 for c in teclas[1])  # e cada parte, também com um quarto


def test_c4_a_rampa_e_suave():
    """Sem degrau entre "pouca cor" e "cor de verdade": um ponto a mais quase não muda a cor."""
    cores = [live.keys_rgb(live.AmbilightAnalyzer().process(
        quadro((ROXO, n), (FUNDO, None))).solid) for n in range(0, 160)]
    pares = zip(cores, cores[1:], strict=False)
    assert max(abs(a - b) for x, y in pares for a, b in zip(x, y, strict=True)) <= 12


def test_c5_a_fita_do_gabinete_guarda_os_ganhos_e_as_teclas_nao():
    teclas, gabinete = motor([(1, cheia((255, 255, 255)))], usb=True)
    assert gabinete[-1][2] == (255, 224, 199)
    assert set(gabinete[-1][1]) == {(255, 224, 199)}
    assert teclas[-1][2] == (255, 255, 255)
    assert set(teclas[-1][1]) == {(255, 255, 255)}
    assert live.strip_rgb((1.0, 1.0, 1.0)) == (255, 224, 199)
    assert live.keys_rgb((1.0, 1.0, 1.0)) == (255, 255, 255)


def test_tela_preta_fica_branco_fraco_neutro():
    for fases in ([(1, cheia((0, 0, 0)))], [(1, cheia((255, 40, 0))), (6, cheia((0, 0, 0)))]):
        cor = motor(fases)[0][-1][2]
        assert max(cor) - min(cor) <= 1 and 20 <= cor[0] <= 60, cor
    assert len(set(live.keys_rgb((0.0, 0.0, 0.0)))) == 1


def test_trocar_a_parte_da_tela_vale_na_hora():
    linha = quadro(((255, 0, 0), 11), ((0, 255, 0), 10), ((0, 0, 255), 11))[:128]
    teclas, _ = motor([(4, linha * 18)], zonas=[(0.5, "right"), (2.0, "center")])
    depois = [(hora, cor) for hora, _, cor in teclas if hora >= 0.5]
    assert depois[0][0] <= 0.6 and depois[0][1] == (0, 0, 255)
    centro = [cor for hora, cor in depois if hora >= 2.0]
    assert centro[0] == (0, 255, 0)


@pytest.mark.parametrize("cinza", [(30, 30, 46), (20, 17, 28), (16, 16, 24), (46, 30, 30),
                                   (30, 46, 30), (50, 40, 30), (0, 0, 0), (90, 90, 110)])
def test_sem_fio_cinza_escuro_nunca_vira_coluna_colorida(cinza):
    _, fita, cor = motor([(1, cheia(cinza))])[0][-1]
    assert {sem_fio.nearest(c) for c in [cor, *fita]} <= {sem_fio.BLACK, sem_fio.WHITE}
