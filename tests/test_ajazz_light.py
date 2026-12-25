"""Teclado Ajazz AK820 Max pelo cabo, com um teclado de mentira que segue o protocolo."""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from desk_ctrl import ajazz_light as ajazz
from desk_ctrl import frame_stream
from desk_ctrl import rgb_live as live
from desk_ctrl.app import CHECK_CONNECTIONS, DeskCtrlService
from desk_ctrl.live_outputs import LiveOutputs, open_outputs
from desk_ctrl.openrgb import OpenRgbController
from desk_ctrl.rgb_aura import AutoRgb
from desk_ctrl.tray import MenuAction
from desk_ctrl.win32_hid import HidCollection

VERMELHO, VERDE, AZUL = (255, 0, 0), (0, 255, 0), (0, 0, 255)


def _cores(dados: bytes) -> dict[int, tuple]:
    """O que o teclado mostra: ele multiplica o vermelho por 1,5 e, se passar de 255, estoura."""
    return {
        dados[i]: (round(dados[i + 1] * 1.5) % 256, dados[i + 2], dados[i + 3])
        for i in range(0, 512, 4)
        if dados[i]
    }


# As coleções do teclado de verdade, na ordem em que o Windows mostrou.
CANAL = HidCollection("canal", 0x0C45, 0x8009, 0x106, 0xFF13, 1, 65, 65, 65, "AK820 MAX")
TELA = HidCollection("tela", 0x0C45, 0x8009, 0x106, 0xFF68, 0x61, 65, 4097, 0, "AK820 MAX")
_achar = ajazz.find  # o conftest troca por um que nunca acha


class Teclado:
    """Como o de verdade: descarta o quadro cujo cabeçalho não teve a confirmação lida."""

    def __init__(self) -> None:
        self.quadros: list[dict] = []
        self.comandos: list[int] = []
        self.falhas = 0
        self.recusar = False
        self.fechado = False
        self._resposta = bytes(65)
        self._dados: bytearray | None = None
        self._lida = False

    def set_feature(self, relatorio: bytes) -> None:
        assert not self.fechado and len(relatorio) == 65 and relatorio[0] == 0
        if self.falhas:
            self.falhas -= 1
            raise OSError("cabo solto")
        corpo = relatorio[1:]
        if self._dados is not None and len(self._dados) < 512:
            self._dados += corpo
            return
        assert corpo[0] == 4
        self.comandos.append(corpo[1])
        self._resposta = bytes((0, 4, corpo[1], 0, not self.recusar)).ljust(65, b"\0")
        if corpo[1] == 0x20:
            assert corpo[8] == 8
            self._dados, self._lida = bytearray(), False
        elif self._dados is not None:
            dados, self._dados = self._dados, None
            if self._lida:
                self.quadros.append(_cores(dados))

    def get_feature(self, numero: int, tamanho: int) -> bytes:
        assert (numero, tamanho) == (0, 65)
        self._lida = True
        return self._resposta

    def close(self) -> None:
        self.fechado = True


def _esperar(condicao) -> None:
    limite = time.monotonic() + 5
    while not condicao():
        assert time.monotonic() < limite, "não aconteceu a tempo"
        time.sleep(0.005)


@pytest.fixture
def teclado(monkeypatch) -> Teclado:
    aparelho = Teclado()
    monkeypatch.setattr(ajazz, "find", lambda: CANAL)
    monkeypatch.setattr(ajazz, "Win32HidDevice", Mock(open=Mock(return_value=aparelho)))
    return aparelho


def test_acha_so_o_canal_de_comandos_deste_teclado(monkeypatch) -> None:
    outro = HidCollection("outro", 0x0C45, 0x8009, 1, 0xFF13, 1, 65, 65, 65, "Gaming Keyboard")
    ligados = [TELA, outro]
    monkeypatch.setattr(ajazz, "enumerate_hid_collections", lambda vid, pid: ligados)
    assert _achar() is None
    ligados.append(CANAL)
    assert _achar() is CANAL


def test_as_82_luzes_cabem_num_quadro_e_seguem_a_tela() -> None:
    assert len(ajazz.PLACES) == 82
    assert all(0 <= lugar <= 1 for lugar in ajazz.PLACES.values())
    dados = ajazz.frame(ajazz.paint([VERMELHO, VERDE, AZUL], VERDE))
    assert len(dados) == 512
    cores = _cores(dados)
    assert cores.keys() == ajazz.PLACES.keys()
    esc, g, espaco, enter, direita = 1, 60, 94, 85, 102
    assert cores[esc] == VERMELHO
    assert cores[g] == cores[espaco] == VERDE
    assert cores[enter] == cores[direita] == AZUL
    assert not any(dados[82 * 4 :])


def test_sem_faixa_o_teclado_fica_todo_da_cor_geral_com_o_brilho_do_painel() -> None:
    dados = ajazz.frame(ajazz.paint(None, (240, 300, -5)), 0x02)
    assert set(_cores(dados).values()) == {(120, 128, 0)}


def test_nenhum_vermelho_estoura_a_conta_do_teclado() -> None:
    for vermelho in range(256):
        mostrado = _cores(ajazz.frame(ajazz.paint(None, (vermelho, 0, 0))))[1][0]
        assert abs(mostrado - vermelho) <= 1


def test_manda_o_quadro_e_so_o_comando_que_nao_grava(teclado) -> None:
    stream = ajazz.open_stream()
    stream.start()
    stream.show(None, VERMELHO)
    _esperar(lambda: teclado.quadros)
    stream.close()
    assert set(teclado.quadros[0].values()) == {VERMELHO} and len(teclado.quadros[0]) == 82
    assert set(teclado.comandos) == {0x20, 0x02}
    assert teclado.fechado


def test_tela_parada_repete_o_quadro_para_o_teclado_nao_voltar_ao_efeito(
    teclado, monkeypatch
) -> None:
    monkeypatch.setattr(frame_stream, "KEEP_S", 0.02)
    stream = ajazz.open_stream()
    stream.start()
    stream.show(None, AZUL)
    _esperar(lambda: len(teclado.quadros) >= 3)
    stream.close()
    assert all(set(q.values()) == {AZUL} for q in teclado.quadros)


@pytest.mark.parametrize("motivo", ["cabo", "recusa"])
def test_teclado_que_some_volta_sozinho_com_a_cor_do_momento(teclado, monkeypatch, motivo) -> None:
    monkeypatch.setattr(frame_stream, "RECONNECT_S", 0.01)
    monkeypatch.setattr(frame_stream, "RETRY_S", 0.001)
    stream = ajazz.open_stream()
    stream.start()
    stream.show(None, VERDE)
    _esperar(lambda: teclado.quadros)
    ligado = [None]
    monkeypatch.setattr(ajazz, "find", lambda: ligado[0])
    if motivo == "cabo":
        teclado.falhas = 10_000
    else:
        teclado.recusar = True
    stream.show(None, VERMELHO)
    _esperar(lambda: teclado.fechado)
    stream.show(None, AZUL)  # a tela segue mudando sem ele
    novo = Teclado()
    monkeypatch.setattr(ajazz, "Win32HidDevice", Mock(open=Mock(return_value=novo)))
    ligado[0] = CANAL
    _esperar(lambda: novo.quadros)
    stream.close()
    assert set(novo.quadros[0].values()) == {AZUL} and novo.fechado


def test_um_tropeco_nao_solta_o_teclado(teclado) -> None:
    teclado.falhas = 2
    stream = ajazz.open_stream()
    stream.start()
    stream.show(None, VERDE)
    _esperar(lambda: teclado.quadros)
    assert not teclado.fechado
    stream.close()


def test_a_espera_do_teclado_tambem_fecha_na_hora(monkeypatch) -> None:
    stream = ajazz.open_stream(wait=True)
    stream.start()
    stream.show(None, VERDE)
    antes = time.monotonic()
    stream.close()
    assert time.monotonic() - antes < 0.9


def test_sem_o_teclado_ou_sem_conseguir_abrir(monkeypatch) -> None:
    assert ajazz.open_stream() is None and not ajazz.is_present()
    monkeypatch.setattr(ajazz, "find", lambda: CANAL)
    monkeypatch.setattr(ajazz, "Win32HidDevice", Mock(open=Mock(side_effect=OSError)))
    stream = ajazz.open_stream()  # outro programa está com ele: tenta até conseguir
    stream.start()
    stream.show(None, VERDE)
    stream.close()
    monkeypatch.setattr(ajazz, "find", Mock(side_effect=OSError))
    assert ajazz.open_stream() is None and not ajazz.is_present()


def test_um_aparelho_que_cai_nao_para_os_outros() -> None:
    ruim, bom = Mock(lost="o ruim caiu"), Mock(lost="o bom caiu")
    ruim.show.side_effect = OSError
    ruim.close.side_effect = OSError
    saidas = open_outputs(ruim, None, bom)
    saidas.start()
    saidas.show(None, VERDE)
    saidas.show(None, AZUL)
    assert (ruim.show.call_count, bom.show.call_count) == (1, 2)
    bom.show.side_effect = OSError
    with pytest.raises(OSError, match="o bom caiu"):
        saidas.show(None, VERDE)
    saidas.close()
    ruim.close.assert_called_once()
    bom.close.assert_called_once()
    assert open_outputs(None) is None


def test_ambilight_so_com_o_teclado(teclado) -> None:
    tela = Mock()
    tela.read.return_value = live.AmbilightFrame(
        ((1.0, 0.0, 0.0),) * 3 + ((0.5, 0.0, 0.5),) + ((0.0, 0.0, 1.0),) * 3, (0.0, 1.0, 0.0)
    )
    motor = live.RgbLiveEngine(
        SimpleNamespace(), Mock(load=Mock(return_value=live.RgbLiveConfig())),
        screen_factory=lambda: tela, timer_factory=Mock, lock_checker=lambda: False,
        extra_factory=lambda _config: LiveOutputs([ajazz.open_stream()]),
    )  # fmt: skip
    erros = []
    motor.start("ambilight", on_error=erros.append)
    _esperar(lambda: teclado.quadros)
    motor.stop()
    assert erros == [] and teclado.fechado
    quadro = teclado.quadros[-1]
    assert quadro[1][0] > 200 and quadro[1][2] < 20
    assert quadro[102][2] > 150 and quadro[102][0] < 20


def test_tela_escura_ainda_acende_as_teclas_no_mesmo_tom() -> None:
    def teclas(cor):  # a cor sRGB da tela, em luz linear, como o motor a entrega
        return live.keys_rgb(tuple(live._SRGB_TO_LINEAR[c] for c in cor))

    escuro = teclas((6, 11, 25))  # medido com o tema escuro do Windows
    assert max(escuro) >= 100
    assert escuro[0] / escuro[2] == pytest.approx((6 / 25) ** 2.2, abs=0.02)
    assert teclas((255, 40, 0)) == (255, 4, 0)  # a proporção entre os canais é em luz linear
    assert teclas((0, 0, 0)) == (28, 28, 28)  # preto: branco bem fraco, sem tom
    brilhos = [max(teclas((v, 0, 0))) for v in range(256)]
    assert brilhos == sorted(brilhos)  # nunca escurece quando a tela clareia


def _servico() -> DeskCtrlService:
    """Um PC em que nada além do teclado aceita os modos vivos."""
    luzes = MagicMock(spec=OpenRgbController, streams_live=False)
    luzes.modes, luzes.color_modes = OpenRgbController.modes, frozenset()
    luzes.dims_every_mode, luzes.resume.return_value = False, None
    service = DeskCtrlService(manager=Mock(), rgb=AutoRgb((luzes,)), batteries=Mock())
    service.rgb_live.detect_temp_availability = lambda: (False, False)
    service.rgb_live.start, service.rgb_live.stop = Mock(), Mock()
    return service


def test_o_teclado_traz_os_modos_vivos_e_o_ajuste_os_tira(teclado) -> None:
    service = _servico()
    service._execute(MenuAction("capture_rgb_snapshot"))
    assert "ambilight" in dict(service.state.rgb_modes)
    saidas = service._open_outputs(live.RgbLiveConfig())
    assert saidas is not None
    saidas.close()
    sem = live.RgbLiveConfig(use_ajazz=False)
    assert service._open_outputs(sem) is None
    service._execute(MenuAction("rgb_apply_config", sem))
    assert service.state.rgb_modes == OpenRgbController.modes


def test_ligar_o_cabo_ja_mostra_os_modos_vivos(monkeypatch) -> None:
    service = _servico()
    service._execute(MenuAction("capture_rgb_snapshot"))
    assert "ambilight" not in dict(service.state.rgb_modes)
    monkeypatch.setattr(ajazz, "find", lambda: CANAL)
    service._execute(CHECK_CONNECTIONS)
    assert "ambilight" in dict(service.state.rgb_modes)
    service._detect_live = Mock()
    service._execute(CHECK_CONNECTIONS)
    service._execute(MenuAction("rgb_mode", "ambilight"))
    monkeypatch.setattr(ajazz, "find", lambda: None)
    service._execute(CHECK_CONNECTIONS)
    service._detect_live.assert_not_called()  # em uso: o modo espera o cabo voltar
    assert service.state.rgb_mode == "ambilight" and not service.state.rgb_off
