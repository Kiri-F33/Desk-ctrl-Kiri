"""Teclado Ajazz AK820 Max sem o cabo, com um teclado de mentira que segue o protocolo."""

from __future__ import annotations

import time
from unittest.mock import Mock

import pytest
from test_ajazz_light import _esperar, _servico

from desk_ctrl import ajazz_light, frame_stream
from desk_ctrl import ajazz_wireless as sem_fio
from desk_ctrl import rgb_live as live
from desk_ctrl.app import CHECK_CONNECTIONS
from desk_ctrl.win32_hid import HidCollection

VERMELHO, VERDE, AZUL, BRANCO = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255)
R, G, B, W, APAGADO = 0x07, 0x0B, 0x0A, 0x06, 0x00


def _colecao(caminho: str, pagina: int, tamanho: int, nome: str) -> HidCollection:
    return HidCollection(caminho, 0x05AC, 0x024F, 1, pagina, 0x61, tamanho, tamanho, 0, nome)


# As coleções do receptor de verdade que se parecem com o canal.
CANAL = _colecao("canal", 0xFF60, 33, "AJAZZ AK820 MAX 2.4G ")
OUTRO_TAMANHO = _colecao("outro", 0xFF60, 65, "AJAZZ AK820 MAX 2.4G ")
_achar = sem_fio.find  # o conftest troca por um que nunca acha


class Teclado:
    """Código de cor desconhecido não pinta; só confere e confirma o comando de barras."""

    def __init__(self) -> None:
        self.teclas = [[None] * 6 for _ in range(15)]
        self.recebidos: list[bytes] = []
        self.dormindo = self.caiu = self.fechado = False
        self.respostas: list[bytes] = []

    def write(self, relatorio: bytes) -> int:
        assert not self.fechado and len(relatorio) == 33
        if self.caiu:
            raise OSError("receptor tirado")
        assert relatorio[0] == 0 and relatorio[32] == sum(relatorio[:32]) & 0xFF
        assert relatorio[1:4] == bytes((0x0B, 0x1C, 0)), "qualquer outro comando pode gravar"
        self.recebidos.append(relatorio)
        if self.dormindo:
            return 33
        frente, fundo, alturas = relatorio[4], relatorio[5], relatorio[7:24]
        for coluna, linhas in enumerate(self.teclas):
            for linha in range(6):
                cor = frente if alturas[coluna] > linha else fundo
                if cor <= 0x0B:
                    linhas[linha] = cor
        self.respostas += [bytes((0, 0x20, 1, 0, 80)).ljust(33, b"\0"), relatorio[:4].ljust(33)]
        return 33

    def read(self, tamanho: int, prazo_ms: int) -> bytes | None:
        if self.respostas:
            return self.respostas.pop(0)
        time.sleep(prazo_ms / 1000)
        return None

    def close(self) -> None:
        self.fechado = True

    @property
    def colunas(self) -> list:
        """A cor de cada coluna, que precisa ser a mesma nas seis linhas."""
        assert all(len(set(linhas)) == 1 for linhas in self.teclas)
        return [linhas[0] for linhas in self.teclas]


@pytest.fixture
def teclado(monkeypatch) -> Teclado:
    aparelho = Teclado()
    monkeypatch.setattr(sem_fio, "REPLY_S", 0.005)
    monkeypatch.setattr(sem_fio, "find", lambda: CANAL)
    monkeypatch.setattr(sem_fio, "Win32HidDevice", Mock(open=Mock(return_value=aparelho)))
    return aparelho


@pytest.fixture
def stream(teclado):
    saida = sem_fio.open_stream()
    saida.start()
    yield saida
    saida.close()
    assert teclado.fechado


def test_acha_so_o_canal_deste_teclado(monkeypatch) -> None:
    ligados = [OUTRO_TAMANHO, _colecao("k", 0xFF60, 33, "Keychron K2")]
    monkeypatch.setattr(sem_fio, "enumerate_hid_collections", lambda vid, pid: ligados)
    assert _achar() is None
    ligados.append(CANAL)
    assert _achar() is CANAL


@pytest.mark.parametrize(
    ("cor", "esperada"),
    [
        (VERMELHO, 0x07), ((240, 100, 0), 0x08), ((246, 206, 0), 0x09), ((6, 196, 29), 0x0B),
        ((0, 19, 119), 0x0A), ((255, 0, 20), 0x07), (BRANCO, W), ((0, 0, 0), APAGADO),
        ((300, -5, 0), 0x07),
    ],
)  # fmt: skip
def test_cor_pronta_mais_parecida(cor, esperada) -> None:
    assert sem_fio.nearest(cor) == esperada


def test_o_cinza_do_ambilight_vira_branco_e_a_cena_preta_apaga() -> None:
    def tela(cinza: int):
        pontos = bytes((cinza, cinza, cinza, 255)) * (32 * 18)
        return live.keys_rgb(live.AmbilightAnalyzer().process(pontos).solid)

    assert [sem_fio.nearest(tela(v)) for v in (0, 30, 128, 255)] == [APAGADO, APAGADO, APAGADO, W]


def test_na_divisa_entre_duas_cores_fica_a_de_agora() -> None:
    amarelado, esverdeado = (255, 240, 0), (225, 255, 0)
    assert sem_fio.nearest((200, 255, 0)) == sem_fio.nearest(esverdeado) == 0x09
    assert sem_fio.nearest((120, 255, 0)) == G
    assert sem_fio.nearest((120, 255, 0), before=0x09) == 0x09
    assert sem_fio.nearest((80, 255, 0), before=0x09) == G
    assert sem_fio.nearest(amarelado, before=G) == 0x09


def test_cada_coluna_segue_a_sua_parte_da_tela(teclado, stream, monkeypatch) -> None:
    monkeypatch.setattr(sem_fio, "REPLY_S", 5)  # num PC lento, a resposta atrasa e o app repetiria
    stream.show([VERMELHO, VERDE, AZUL], BRANCO)
    _esperar(lambda: None not in teclado.colunas)
    assert teclado.colunas == [R] * 4 + [G] * 7 + [B] * 4
    assert len(teclado.recebidos) == 3  # um comando por cor


def test_so_repinta_as_colunas_que_mudaram(teclado, stream) -> None:
    stream.show([VERMELHO, VERDE, AZUL], BRANCO)
    _esperar(lambda: len(teclado.recebidos) == 3)
    stream.show([VERMELHO, VERDE, BRANCO], BRANCO)
    _esperar(lambda: len(teclado.recebidos) == 4)
    assert teclado.colunas == [R] * 4 + [G] * 7 + [W] * 4
    assert list(teclado.recebidos[-1][7:24]) == [0] * 11 + [6] * 4 + [0] * 2
    for _ in range(5):
        stream.show([VERMELHO, VERDE, BRANCO], BRANCO)
        time.sleep(0.005)
    assert len(teclado.recebidos) == 4  # a mesma cor não ocupa o rádio


def test_tela_parada_repete_o_quadro_inteiro(teclado, monkeypatch) -> None:
    monkeypatch.setattr(frame_stream, "KEEP_S", 0.02)
    monkeypatch.setattr(sem_fio, "KEEP_S", 0.01)
    stream = sem_fio.open_stream()
    stream.start()
    stream.show(None, AZUL)
    _esperar(lambda: len(teclado.recebidos) >= 3)
    stream.close()
    assert set(teclado.recebidos) == {sem_fio.bars(B, range(15))}


def test_a_repeticao_vem_antes_de_o_teclado_desistir() -> None:
    assert sem_fio.KEEP_S <= frame_stream.KEEP_S < 5 - 1


def test_dormindo_o_app_espera_e_acordado_ele_recebe_tudo(teclado, monkeypatch, caplog) -> None:
    monkeypatch.setattr(frame_stream, "KEEP_S", 0.02)
    monkeypatch.setattr(sem_fio, "ASLEEP_S", 0.05)
    stream = sem_fio.open_stream()
    stream.start()
    stream.show([VERMELHO, VERDE, AZUL], BRANCO)
    _esperar(lambda: None not in teclado.colunas)
    teclado.dormindo = True
    antes = len(teclado.recebidos)
    fim = time.monotonic() + 0.3
    while time.monotonic() < fim:
        stream.show([VERMELHO, VERDE, BRANCO], BRANCO)
        time.sleep(0.005)
    assert 2 <= len(teclado.recebidos) - antes <= 14  # umas poucas chamadas, não uma por quadro
    teclado.teclas = [[None] * 6 for _ in range(15)]
    teclado.dormindo = False
    _esperar(lambda: None not in teclado.colunas)
    stream.close()
    assert teclado.colunas == [R] * 4 + [G] * 7 + [W] * 4
    assert caplog.records == []  # dormir é normal: não enche o registro de erros


def test_uma_falha_do_radio_nao_congela_as_cores(teclado, stream) -> None:
    stream.show(None, AZUL)
    _esperar(lambda: teclado.recebidos)
    teclado.dormindo = True
    stream.show(None, VERDE)
    _esperar(lambda: len(teclado.recebidos) == 1 + sem_fio.TRIES)
    teclado.dormindo = False
    antes = time.monotonic()
    while teclado.colunas != [R] * 15:  # a tela segue mudando
        stream.show(None, VERMELHO)
        time.sleep(0.005)
        assert time.monotonic() - antes < sem_fio.ASLEEP_S * 0.7


def test_com_o_cabo_o_sem_fio_se_cala_e_volta_quando_ele_sai(teclado, monkeypatch) -> None:
    monkeypatch.setattr(sem_fio, "CABLE_S", 0.0)
    cabo = [True]
    monkeypatch.setattr(ajazz_light, "is_present", lambda: cabo[0])
    stream = sem_fio.open_stream()
    stream.start()
    stream.show(None, AZUL)
    time.sleep(0.05)
    assert teclado.recebidos == []
    cabo[0] = False
    stream.show(None, AZUL)
    _esperar(lambda: teclado.recebidos)
    stream.close()


def test_so_um_quadro_recebido_segura_o_proximo_efeito(teclado, monkeypatch) -> None:
    monkeypatch.setattr(sem_fio, "_bars_at", float("-inf"))
    monkeypatch.setattr(sem_fio, "REPLY_S", 0.005)
    stream = sem_fio.WirelessStream()
    stream._device = teclado
    teclado.dormindo = True
    stream.send(bytes((R,)) * 15)
    assert sem_fio.busy_for() == 0
    teclado.dormindo, stream._quiet_until = False, 0
    stream.send(bytes((R,)) * 15)
    assert 4 < sem_fio.busy_for() <= sem_fio.RELEASE_S + 0.01  # a soma arredonda


def test_receptor_tirado_volta_sozinho(teclado, monkeypatch) -> None:
    monkeypatch.setattr(frame_stream, "RECONNECT_S", 0.01)
    monkeypatch.setattr(frame_stream, "RETRY_S", 0.001)
    stream = sem_fio.open_stream()
    stream.start()
    stream.show(None, VERDE)
    _esperar(lambda: teclado.recebidos)
    teclado.caiu = True
    stream.show(None, VERMELHO)
    _esperar(lambda: teclado.fechado)
    novo = Teclado()
    monkeypatch.setattr(sem_fio, "Win32HidDevice", Mock(open=Mock(return_value=novo)))
    _esperar(lambda: None not in novo.colunas)
    stream.close()
    assert novo.colunas == [R] * 15


def test_sem_o_receptor(monkeypatch) -> None:
    assert sem_fio.open_stream() is None and not sem_fio.is_present()
    assert sem_fio.open_stream(wait=True) is not None
    monkeypatch.setattr(sem_fio, "find", Mock(side_effect=OSError))
    assert not sem_fio.is_present()


def test_o_receptor_sozinho_traz_os_modos_vivos_e_aceita_o_cabo_depois(monkeypatch) -> None:
    service = _servico()
    service._execute(CHECK_CONNECTIONS)
    monkeypatch.setattr(sem_fio, "find", lambda: CANAL)
    service._execute(CHECK_CONNECTIONS)
    assert "ambilight" in dict(service.state.rgb_modes)
    saidas = service._open_outputs(live.RgbLiveConfig(use_openrgb=False))
    assert [type(s).__name__ for s in saidas._outputs] == ["AjazzStream", "WirelessStream"]
    saidas.close()
    assert service._open_outputs(live.RgbLiveConfig(use_ajazz=False)) is None
