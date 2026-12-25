"""Ambilight: cor forte, cinza bem fraco e os ajustes de Intensidade, Saturação e Suavidade."""

from __future__ import annotations

import json
import time
from dataclasses import replace
from functools import partial
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from test_ambilight_cor import cheia, hsv, longe, motor, quadro

from desk_ctrl import ajazz_wireless as sem_fio
from desk_ctrl import rgb_live as live
from desk_ctrl.app import DeskCtrlService
from desk_ctrl.tray import MenuAction
from desk_ctrl.unified import UnifiedApp

CINZAS_C2 = [(30, 30, 46), (20, 17, 28), (60, 60, 70), (90, 90, 110), (120, 120, 130)]
CORES_C3 = [(20, 30, 70), (0, 43, 54), (70, 20, 25), (25, 60, 30)]
CORES_C4 = [(224, 172, 140), (255, 105, 180), (120, 180, 255), (0, 160, 60), (120, 60, 200)]


def ligado(pixels, usb=False, **ajustes):
    """O último envio do motor inteiro: `(fita, cor geral)` das teclas, ou o quadro do gabinete."""
    campos = {f"ambilight_{nome}": valor for nome, valor in ajustes.items()}
    with patch.object(live, "RgbLiveConfig", partial(live.RgbLiveConfig, **campos)):
        teclas, gabinete = motor([(1, pixels)], usb=usb)
    return gabinete[-1] if usb else teclas[-1][1:]


def teclas(cor, **ajustes):
    return ligado(cheia(cor), **ajustes)[1]


# --- C1 ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "tela", [(0, 0, 0), (20, 17, 28), (30, 30, 30), (30, 30, 46), (60, 60, 60)]
)
def test_c1_cinza_escuro_acende_bem_fraco(tela):
    fita, cor = ligado(cheia(tela))
    assert all(20 <= max(c) <= 60 for c in [cor, *fita]), (cor, fita)


def test_c1_cinza_medio_e_branco():
    assert 50 <= max(teclas((128, 128, 128))) <= 100
    assert teclas((255, 255, 255)) == (255, 255, 255)


def test_c1_cinza_mais_claro_nunca_acende_menos():
    picos = [
        max(live.keys_rgb(live.AmbilightAnalyzer().process(cheia((v, v, v))).solid))
        for v in range(256)
    ]
    assert picos == sorted(picos)


# --- C2 ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("cinza", [0, 12, 30, 60, 128, 200, 255])
def test_c2_neutro_puro_nao_ganha_cor(cinza):
    assert hsv(teclas((cinza,) * 3, saturation=100))[1] <= 0.02


@pytest.mark.parametrize("saturacao", [0, 60, 100])
@pytest.mark.parametrize("tela", CINZAS_C2)
def test_c2_cinza_tingido_continua_cinza(tela, saturacao):
    tom, sat, _ = hsv(teclas(tela, saturation=saturacao))
    assert sat <= 0.5
    assert longe(tom, hsv(tela)[0]) <= 20


# --- C3 e C4 -------------------------------------------------------------------------------------


@pytest.mark.parametrize("tela", CORES_C3)
def test_c3_cor_escura_e_cor(tela):
    fita, cor = ligado(cheia(tela))
    for saida in [cor, *fita]:
        tom, sat, pico = hsv(saida)
        assert sat >= 0.8 and pico >= 110, saida
        assert longe(tom, hsv(tela)[0]) <= 20, saida


@pytest.mark.parametrize("tela", CORES_C4)
def test_c4_cor_de_verdade_sai_mais_forte(tela):
    tom, sat, pico = hsv(teclas(tela))
    assert sat >= 0.75 and pico >= 160
    assert longe(tom, hsv(tela)[0]) <= 20


def test_c4_a_ponta_roxa_acende_tres_vezes_mais_que_a_cinza():
    linha = quadro(((124, 58, 237), 16), ((30, 30, 30), 16))[:128]
    fita, _ = ligado(linha * 18)
    assert min(max(c) for c in fita[:16]) >= 3 * max(max(c) for c in fita[-16:])


# --- Pastel claro --------------------------------------------------------------------------------

# (tela, saturação e pico que as teclas recebiam antes desta mudança, na tela toda)
PASTEIS = [
    ((200, 200, 240), 0.331, 245),
    ((240, 200, 200), 0.331, 245),
    ((200, 235, 200), 0.066, 242),
    ((255, 220, 170), 0.588, 255),
    ((150, 190, 150), 0.408, 213),
    ((160, 160, 200), 0.388, 219),
]


@pytest.mark.parametrize(("tela", "saturacao", "pico"), PASTEIS)
def test_pastel_claro_continua_cor(tela, saturacao, pico):
    fita, cor = ligado(cheia(tela))
    for saida in [cor, *fita]:
        tom, sat, forte = hsv(saida)
        assert round(sat, 3) >= saturacao and forte >= pico, saida
        assert longe(tom, hsv(tela)[0]) <= 20, saida


def test_toda_cor_clara_guarda_a_cor_nas_teclas():
    """Do croma 35 para cima, ponto claro tem o pico da curva de cor e a proporção da tela."""
    curva = ((0, 100), (16, 114), (46, 119), (255, 255))  # a curva de antes, para tudo
    niveis = range(0, 256, 12)
    for tela in [(r, g, b) for r in niveis for g in niveis for b in niveis]:
        maior, menor = max(tela), min(tela)
        if maior < 128 or maior - menor < 35:
            continue
        (a, inicio), (b, fim) = next(p for p in zip(curva, curva[1:], strict=False)
                                     if maior <= p[1][0])
        antes = inicio + (fim - inicio) * (maior - a) / (b - a)
        saida = live.keys_rgb(live.AmbilightAnalyzer().process(cheia(tela)).solid)
        assert max(saida) >= antes - 1, (tela, saida)
        assert hsv(saida)[1] >= 1 - (menor / maior) ** 2.2 - 0.01, (tela, saida)


# --- C5 ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("tela", CORES_C3 + CORES_C4)
def test_c5_saturacao_so_aumenta_e_nao_muda_o_tom(tela):
    saidas = [hsv(teclas(tela, saturation=s)) for s in range(0, 101, 10)]
    saturacoes = [sat for _, sat, _ in saidas]
    assert all(b >= a - 0.005 for a, b in zip(saturacoes, saturacoes[1:], strict=False)), saturacoes
    assert max(longe(tom, saidas[0][0]) for tom, _, _ in saidas) <= 6


@pytest.mark.parametrize("tela", CORES_C4)
def test_c5_em_zero_a_saturacao_guarda_a_proporcao_da_tela(tela):
    saida = teclas(tela, saturation=0)
    linear = [live._SRGB_TO_LINEAR[c] for c in tela]
    for numero, luz in zip(saida, linear, strict=True):
        assert numero / max(saida) == pytest.approx(luz / max(linear), abs=0.01)


@pytest.mark.parametrize("tela", CORES_C4)
def test_c5_intensidade(tela):
    picos = [max(teclas(tela, intensity=i)) for i in range(0, 101, 10)]
    assert picos == sorted(picos)
    assert 0.1 <= picos[0] / picos[-1] <= 0.3


def tempo_ate_90(suavidade):
    """Segundos, pelo relógio do motor, para a luz linear andar 90% de vermelho até azul."""
    passos, original = [], live._AmbilightSmoother.step

    def espia(self, strip, solid, dt):
        saida = original(self, strip, solid, dt)
        passos.append((solid[2], self.solid[0], self.solid[2], dt))
        return saida

    with patch.object(live._AmbilightSmoother, "step", espia), patch.object(
        live, "RgbLiveConfig", partial(live.RgbLiveConfig, ambilight_smoothness=suavidade)
    ):
        motor([(1, cheia((255, 0, 0))), (8, cheia((0, 0, 255)))])
    passou = 0.0
    for alvo, vermelho, azul, dt in passos:
        if alvo > 0.5:  # já é o quadro azul
            passou += dt
            if azul >= 0.9 and vermelho <= 0.1:
                return passou
    raise AssertionError("não chegou a 90%")


def test_c5_suavidade():
    assert tempo_ate_90(0) <= 0.15
    hoje = 0.28 * 2.302585  # o tau de hoje, até 90%
    assert tempo_ate_90(40) == pytest.approx(hoje, abs=0.04)
    assert 2 <= tempo_ate_90(100) <= 4


# --- C6 ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("cinza", [30, 60])
def test_c6_fita_do_gabinete_cinza_fraco(cinza):
    quadros = ligado(cheia((cinza,) * 3), usb=True)
    assert max(max(quadros[2]), *(max(c) for c in quadros[1])) <= 60


@pytest.mark.parametrize("tela", CORES_C4)
def test_c6_fita_do_gabinete_cor_forte(tela):
    assert hsv(ligado(cheia(tela), usb=True)[2])[1] >= 0.7


def test_c6_fita_branca_guarda_os_ganhos_e_segue_os_ajustes():
    assert ligado(cheia((255, 255, 255)), usb=True)[2] == (255, 224, 199)
    assert ligado(cheia((255, 255, 255)), usb=True, intensity=0)[2] == (51, 45, 40)
    assert live.strip_rgb((1.0, 1.0, 1.0)) == (255, 224, 199)
    linear = (0.5, 0.2, 0.1)
    assert live.strip_rgb(linear, live.AmbilightLook(saturation=0)) != live.strip_rgb(linear)


# --- C7 ------------------------------------------------------------------------------------------


def test_c7_os_tres_ficam_gravados(tmp_path):
    loja = live.RgbConfigStore(tmp_path / "rgb.json")
    config = live.RgbLiveConfig(ambilight_intensity=0, ambilight_saturation=100,
                                ambilight_smoothness=7)
    loja.save(config)
    assert loja.load() == config
    assert loja.load().look == live.AmbilightLook(0, 100, 7)
    assert live.RgbLiveConfig().look == live.AmbilightLook() == live.AmbilightLook(100, 60, 40)


def test_c7_arquivo_antigo_abre_com_os_de_fabrica_sem_perder_o_resto(tmp_path):
    loja = live.RgbConfigStore(tmp_path / "rgb.json")
    loja.path.write_text(json.dumps({
        "version": 1, "active_channels": [1], "ambilight_zone": "left", "telemetry_port": 6000,
    }), encoding="utf-8")
    assert loja.load() == live.RgbLiveConfig([1], ambilight_zone="left", telemetry_port=6000)


@pytest.mark.parametrize("estranho", ["50", -1, 999, 101, True, False, 50.0, None, [50]])
@pytest.mark.parametrize("campo", ["intensity", "saturation", "smoothness"])
def test_c7_valor_estranho_vira_o_de_fabrica_so_naquele_campo(tmp_path, campo, estranho):
    loja = live.RgbConfigStore(tmp_path / "rgb.json")
    loja.save(live.RgbLiveConfig([1], ambilight_intensity=10, ambilight_saturation=20,
                                 ambilight_smoothness=30, ambilight_zone="right"))
    dados = json.loads(loja.path.read_text(encoding="utf-8"))
    dados[f"ambilight_{campo}"] = estranho
    loja.path.write_text(json.dumps(dados), encoding="utf-8")
    valores = {"intensity": 10, "saturation": 20, "smoothness": 30}
    valores[campo] = getattr(live.AmbilightLook(), campo)
    assert loja.load().look == live.AmbilightLook(**valores)
    assert loja.load().ambilight_zone == "right" and loja.load().active_channels == (1,)


@pytest.mark.parametrize("estranho", [-1, 101, True, "1"])
def test_c7_ajuste_invalido_nao_entra_na_configuracao(estranho):
    with pytest.raises(ValueError):
        live.RgbLiveConfig(ambilight_intensity=estranho)
    with pytest.raises(ValueError):
        live.AmbilightLook(saturation=estranho)


def test_c7_o_ajuste_vale_no_quadro_seguinte_sem_reabrir_a_captura():
    aberturas, original = [], live.ScreenCaptureProvider.open

    def abrir(self):
        aberturas.append(1)
        original(self)

    fraco = live.AmbilightLook(intensity=0)
    with patch.object(
        live.RgbLiveEngine, "set_ambilight_zone", live.RgbLiveEngine.set_ambilight_look
    ), patch.object(live.ScreenCaptureProvider, "open", abrir):
        enviados, _ = motor([(2, cheia((255, 255, 255)))], zonas=[(0.5, fraco)])
    depois = [(hora, cor) for hora, _, cor in enviados if hora >= 0.5]
    assert depois[0][0] <= 0.5 + 2 / 30 and depois[0][1] == (51, 51, 51)
    assert aberturas == [1]


class Motor:
    def __init__(self, loja):
        self.config_store, self.feito = loja, []

    def set_ambilight_zone(self, zone):
        self.feito.append(("zona", zone))

    def set_ambilight_look(self, look):
        self.feito.append(("ajuste", look))

    def start(self, mode, **_):
        self.feito.append(("ligar", mode))

    def stop(self, timeout=2.0):
        self.feito.append(("parar",))


@pytest.fixture
def servico(tmp_path):
    loja = live.RgbConfigStore(tmp_path / "rgb.json")
    caso, teclado = Motor(loja), Motor(loja)
    service = DeskCtrlService(SimpleNamespace(), Mock(), SimpleNamespace(), rgb_live=caso,
                              kb_live=teclado)
    service._update(rgb_available=True, rgb_off=False, rgb_mode="ambilight",
                    rgb_modes=(("ambilight", "Ambilight"),))
    service._kb_mode = "ambilight"  # o teclado num motor só dele
    return service, caso, teclado


def pela_janela(service, config):
    """O caminho do app: a janela grava o arquivo e só depois o serviço trata a ação."""
    UnifiedApp._apply_lights(SimpleNamespace(service=service), config)
    service._rgb_action(service._queue.get_nowait())


def mudado(motor, **campos):
    return replace(motor.config_store.load(), **campos)


@pytest.mark.parametrize("campo", ["intensity", "saturation", "smoothness"])
def test_c7_mudar_um_ajuste_nao_reinicia_o_modo(servico, campo):
    service, caso, teclado = servico
    esperado = []
    for valor in (5, 30):  # duas mudanças seguidas
        novo = mudado(caso, **{f"ambilight_{campo}": valor})
        pela_janela(service, novo)
        esperado.append(("ajuste", novo.look))
        assert caso.config_store.load() == novo
    assert caso.feito == teclado.feito == esperado


def test_c7_outra_mudanca_junto_continua_reiniciando_com_o_ajuste_novo(servico):
    service, caso, teclado = servico
    novo = mudado(caso, ambilight_intensity=5, ambilight_reverse=True)
    pela_janela(service, novo)
    assert caso.feito.index(("ajuste", novo.look)) < caso.feito.index(("ligar", "ambilight"))
    assert ("parar",) in teclado.feito


def test_c7_outro_campo_depois_de_um_ajuste_ainda_reinicia(servico):
    service, caso, _ = servico
    pela_janela(service, mudado(caso, ambilight_intensity=5))
    caso.feito.clear()
    pela_janela(service, mudado(caso, ambilight_reverse=True))
    assert ("ligar", "ambilight") in caso.feito


def test_c7_parte_da_tela_trocada_no_painel_e_depois_um_ajuste_nao_reinicia(servico):
    service, caso, teclado = servico
    service._rgb_action(MenuAction("rgb_ambilight_zone", "left"))
    caso.feito.clear()
    teclado.feito.clear()
    novo = mudado(caso, ambilight_saturation=10)
    assert novo.ambilight_zone == "left"
    pela_janela(service, novo)
    assert caso.feito == teclado.feito == [("ajuste", novo.look)]


def test_c7_falha_no_meio_nao_deixa_a_proxima_mudanca_passar_por_so_aparencia(servico):
    service, caso, _ = servico
    ligar, caso.start = caso.start, Mock(side_effect=OSError("sem tela"))
    with pytest.raises(OSError, match="sem tela"):
        pela_janela(service, mudado(caso, ambilight_reverse=True))
    caso.start = ligar
    caso.feito.clear()
    novo = mudado(caso, ambilight_intensity=5)
    pela_janela(service, novo)
    assert ("ajuste", novo.look) in caso.feito and ("ligar", "ambilight") in caso.feito


def esperar(condicao):
    limite = time.monotonic() + 5
    while not condicao():
        assert time.monotonic() < limite, "não aconteceu a tempo"
        time.sleep(0.005)


def test_c7_com_o_motor_de_verdade_a_captura_nao_reabre(tmp_path):
    aberturas, enviados = [], []
    branco = live.AmbilightFrame(((1.0, 1.0, 1.0),) * 7, (1.0, 1.0, 1.0))

    def tela():
        return Mock(open=lambda: aberturas.append(1), read=lambda: branco)

    motor_vivo = live.RgbLiveEngine(
        object(), live.RgbConfigStore(tmp_path / "rgb.json"), screen_factory=tela,
        lock_checker=lambda: False, timer_factory=Mock,
        extra_factory=lambda config: Mock(show=lambda fita, cor, nivel: enviados.append(cor)))
    service = DeskCtrlService(SimpleNamespace(), Mock(), SimpleNamespace(), rgb_live=motor_vivo)
    service._update(rgb_available=True, rgb_off=False, rgb_modes=(("ambilight", "Ambilight"),))
    try:
        service._rgb_action(MenuAction("rgb_mode", "ambilight"))
        esperar(lambda: (255, 255, 255) in enviados)
        for intensidade, numero in ((75, 204), (50, 153), (0, 51)):
            pela_janela(service, mudado(motor_vivo, ambilight_intensity=intensidade))
            esperar(lambda n=numero: enviados[-1] == (n,) * 3)
    finally:
        motor_vivo.stop()
    assert aberturas == [1]


# --- Divisas -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("um", "outro"),
    [((20, 30, base), (20, 30, base + 1)) for base in range(48, 66)]
    + [((25, 25 + base, 25), (25, 26 + base, 25)) for base in range(28, 40)]
    + [((150, 150, base), (150, 150, base + 1)) for base in range(180, 190)]
    + [((220, 220, base), (220, 220, base + 1)) for base in range(250, 254)],
)
@pytest.mark.parametrize("suavidade", [0, 40])
def test_divisa_entre_cinza_e_cor_oscilando_nao_pisca(um, outro, suavidade):
    """A tela alterna a cada quadro entre dois pontos vizinhos: a luz quase não se mexe."""
    fases = [(1 / 30, cheia(um if i % 2 else outro)) for i in range(90)]
    with patch.object(
        live, "RgbLiveConfig", partial(live.RgbLiveConfig, ambilight_smoothness=suavidade)
    ):
        enviados, _ = motor(fases)
    antes = [cor for hora, _, cor in enviados if hora < 1.5][-1]  # o que já estava aceso
    picos = [max(c) for c in [antes, *(cor for hora, _, cor in enviados if hora >= 1.5)]]
    assert max(picos) - min(picos) <= 8, picos


def test_tela_meio_branca_e_meio_colorida():
    linha = quadro(((255, 255, 255), 16), ((0, 160, 60), 16))[:128]
    fita, _ = ligado(linha * 18)
    assert set(fita[:20]) == {(255, 255, 255)}
    assert fita[-20:] == (teclas((0, 160, 60)),) * 20


# --- Sem fio -------------------------------------------------------------------------------------


@pytest.mark.parametrize("intensidade", [0, 40, 100])
def test_sem_fio_a_intensidade_nao_apaga_nem_acende_coluna(intensidade):
    colunas = []

    def codigos(pixels):
        fluxo = sem_fio.WirelessStream()
        original = live.RgbLiveEngine._run

        def run(engine, mode, on_error):
            engine.extra_factory = lambda config: Mock(
                show=lambda fita, cor, nivel: colunas.append(set(fluxo.encode(fita, cor, nivel))))
            original(engine, mode, on_error)

        with patch.object(live.RgbLiveEngine, "_run", run), patch.object(
            live, "RgbLiveConfig", partial(live.RgbLiveConfig, ambilight_intensity=intensidade)
        ):
            motor([(1, pixels)])
        return colunas[-1]

    assert codigos(cheia((255, 255, 255))) == {sem_fio.WHITE}
    assert codigos(cheia((200, 200, 200))) == {sem_fio.WHITE}
    assert codigos(cheia((128, 128, 128))) == {sem_fio.BLACK}
    assert codigos(cheia((60, 60, 60))) == {sem_fio.BLACK}
    assert codigos(cheia((46, 30, 30))) == {sem_fio.BLACK}
    assert codigos(cheia((20, 30, 70))) == {0x0A}
    assert sem_fio.nearest((51, 51, 51)) == sem_fio.BLACK  # fora do motor nada ficou mudado
