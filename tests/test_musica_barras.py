"""Barras do modo Música: do som às teclas, iguais pelo cabo e sem fio."""

from __future__ import annotations

import math
from unittest.mock import Mock, patch

import pytest

from desk_ctrl import ajazz_light, ajazz_wireless, keyboard_view, live_outputs, music_bars
from desk_ctrl import rgb_live as live

ESCADA = tuple(1 + i % 6 for i in range(15))


def _tom(hz: float, volume: float = 0.5, quadros: int = 1600) -> list[float]:
    """Um som puro, em estéreo a 48 kHz."""
    onda = (volume * math.sin(2 * math.pi * hz * i / 48000) for i in range(quadros))
    return [v for amostra in onda for v in (amostra, amostra)]


def _coluna(hz: float) -> int:
    ponto = hz * music_bars.SIZE / music_bars.RATE
    return next(i for i, (_, fim) in enumerate(music_bars.BANDS) if ponto < fim)


@pytest.mark.parametrize("volume", [0.5, 0.01])
@pytest.mark.parametrize("hz", [60, 440, 1200, 3000])
def test_cada_tom_enche_a_sua_coluna_em_qualquer_volume(hz, volume) -> None:
    alturas = music_bars.SoundBars().feed(_tom(hz, volume), 0.03)
    assert len(alturas) == 15 and alturas[_coluna(hz)] == 6
    longe = [h for i, h in enumerate(alturas) if abs(i - _coluna(hz)) > 2]
    assert set(longe) == {1}


def test_silencio_abaixa_as_barras_aos_poucos_e_deixa_uma_fileira() -> None:
    barras = music_bars.SoundBars()
    cheia = barras.feed(_tom(440), 0.03)
    assert barras.feed((), 0.03) == cheia  # pausa curta entre dois pacotes
    descendo = barras.feed((), 0.1)[_coluna(440)]
    assert 1 < descendo < 6
    assert barras.feed((), 1) == (1,) * 15


def test_chiado_nao_acende() -> None:
    assert max(music_bars.SoundBars().feed(_tom(440, 0.00005), 0.03)) == 1


def test_as_fileiras_sao_as_do_desenho_do_teclado() -> None:
    assert ajazz_light.LINES.keys() == ajazz_light.PLACES.keys()
    assert all(ajazz_light.LINES[k.number] == 5 - k.row for k in keyboard_view.KEYS)


def test_as_barras_sao_as_mesmas_pelo_cabo_e_sem_fio() -> None:
    cabo, radio = ajazz_light.AjazzStream(), ajazz_wireless.WirelessStream()
    corpo = cabo.encode_bars(ESCADA, 0)
    assert corpo == ajazz_light.frame(ajazz_light.paint_bars(ESCADA)) and len(corpo) == 512
    radio.encode_bars(ESCADA, 0)
    assert cabo.colors() == radio.colors()
    esc, ctrl = cabo.colors()[1], cabo.colors()[91]  # em cima e embaixo na mesma coluna
    assert esc == (0, 0, 0) and ctrl == ajazz_light.BAR_COLORS[0]
    radio.encode(None, (255, 0, 0), 0)  # e outro modo volta a mostrar a cor dele
    assert set(radio.colors().values()) == {(255, 0, 0)}


def test_sem_fio_as_barras_vao_num_comando_so_e_nao_gravam(monkeypatch) -> None:
    mandados = []
    monkeypatch.setattr(ajazz_wireless, "exchange", lambda _, r: not mandados.append(r))
    radio = ajazz_wireless.WirelessStream()
    radio.send(radio.encode_bars(ESCADA, 0))
    radio.send(radio.encode_bars(ESCADA, 0))  # igual: não ocupa o rádio
    assert len(mandados) == 1
    assert mandados[0][1:7] == bytes((0x0B, 0x1C, 0, 0x02, 0x00, 0))
    assert tuple(mandados[0][7:22]) == ESCADA and not any(mandados[0][22:32])
    radio.send(radio.encode(None, (255, 0, 0), 0))  # da Música para outro modo: repinta tudo
    assert mandados[1] == ajazz_wireless.bars(0x07, range(15))


def test_quem_nao_desenha_barras_recebe_a_cor() -> None:
    teclado, fita = Mock(draws_bars=True), Mock(draws_bars=False)
    saidas = live_outputs.open_outputs(teclado, fita)
    saidas.show_bars(ESCADA, (1, 2, 3), 2)
    teclado.show_bars.assert_called_once_with(ESCADA, 2)
    fita.show.assert_called_once_with(None, (1, 2, 3), 2)
    teclado.show.assert_not_called()


def test_musica_baixa_acende_tanto_quanto_a_alta() -> None:
    luzes = [
        max(live.compute_music_frame(_tom(100, volume), 2, 48000, None, 0.2)[0])
        for volume in (0.5, 0.05)
    ]
    assert luzes[0] == luzes[1] > 190


# -- qual aparelho o app ouve --


class Som:
    """O Windows de mentira: a saída padrão pode mudar e um aparelho pode ser desligado."""

    def __init__(self) -> None:
        self.padrao, self.ligados = "fones", {"fones", "caixas", "{0.0.1.mic}"}

    def escolher(self, ouvinte):
        return ouvinte.source if ouvinte.source in self.ligados else self.padrao


@pytest.fixture
def som(monkeypatch):
    windows = Som()
    monkeypatch.setattr(
        live.WasapiLoopbackProvider, "_pick", lambda ouvinte, _stack: windows.escolher(ouvinte)
    )
    monkeypatch.setattr(live, "_source_id", lambda aparelho: aparelho)
    monkeypatch.setattr(live, "_sound_devices", lambda stack: None)
    monkeypatch.setattr(live, "_method", lambda *_: lambda *_: 0)
    monkeypatch.setattr(live, "SOURCE_CHECK_S", 0)
    monkeypatch.setattr(live.WasapiLoopbackProvider, "_samples", lambda self: ())
    abertos = []

    def chamar(_obj, slot, _tipos=(), *args):
        if slot == 3 and len(args) == 6:  # IAudioClient::Initialize
            abertos.append(bool(args[1] & 0x20000))

    monkeypatch.setattr(live, "_call", chamar)
    windows.abertos = abertos
    return windows


def test_trocar_a_saida_do_windows_troca_o_som_ouvido(som) -> None:
    ouvinte = live.WasapiLoopbackProvider()
    ouvinte.open()
    ouvinte.read(0.03)
    assert ouvinte._hearing == "fones" and som.abertos == [True]
    som.padrao = "caixas"
    ouvinte.read(0.03)
    assert ouvinte._hearing == "caixas" and len(som.abertos) == 2
    ouvinte.close()


def test_o_aparelho_escolhido_vence_e_cede_a_vez_se_for_desligado(som) -> None:
    ouvinte = live.WasapiLoopbackProvider()
    ouvinte.source = "{0.0.1.mic}"
    ouvinte.open()
    assert som.abertos == [False]  # entrada: ouve o som dela, e não o que o PC toca
    som.ligados.discard("{0.0.1.mic}")
    ouvinte.read(0.03)
    assert ouvinte._hearing == "fones"
    som.ligados.add("{0.0.1.mic}")
    ouvinte.read(0.03)
    assert ouvinte._hearing == "{0.0.1.mic}"
    ouvinte.close()


def test_o_modo_musica_leva_o_aparelho_e_as_barras_ao_teclado(som) -> None:
    config = live.RgbLiveConfig(music_source="caixas")
    saida = Mock()
    motor = live.RgbLiveEngine(
        object(), Mock(load=Mock(return_value=config)), lock_checker=lambda: False,
        extra_factory=lambda _: saida, sleep=lambda _s: motor._stop_event.set(),
    )  # fmt: skip
    erros = []
    with patch.object(live, "SOURCE_CHECK_S", 60):
        motor._run("music", erros.append)
    assert erros == []
    alturas, cor, brilho = saida.show_bars.call_args.args
    assert alturas == (1,) * 15 and len(cor) == 3 and brilho == 0
    saida.show.assert_not_called()


def test_a_lista_de_sons_nunca_derruba_a_janela(monkeypatch) -> None:
    monkeypatch.setattr(live, "_sound_devices", Mock(side_effect=OSError("sem serviço de áudio")))
    assert live.sound_sources() == ()


def test_configuracao_antiga_segue_o_windows(tmp_path) -> None:
    store = live.RgbConfigStore(tmp_path / "rgb_config.json")
    store.path.write_text('{"version": 1, "active_channels": [1]}')
    assert store.load().music_source == ""
    store.save(live.RgbLiveConfig(music_source="{0.0.1.mic}"))
    assert store.load().music_source == "{0.0.1.mic}"
    with pytest.raises(ValueError, match="som"):
        live.RgbLiveConfig(music_source=None)
