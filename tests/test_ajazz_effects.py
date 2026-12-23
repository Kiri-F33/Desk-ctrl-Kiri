"""Efeitos do próprio teclado: o pacote, os dois caminhos, a espera e o que o serviço decide."""

from __future__ import annotations

import time
from dataclasses import replace
from unittest.mock import Mock

import pytest
from test_ajazz_light import CANAL as CABO
from test_ajazz_light import _esperar, _servico
from test_ajazz_wireless import CANAL as RECEPTOR

from desk_ctrl import ajazz_effects as efeitos
from desk_ctrl import ajazz_light, ajazz_wireless
from desk_ctrl.ajazz_effects import BACK, KeyboardChoice
from desk_ctrl.app import CHECK_CONNECTIONS
from desk_ctrl.rgb_live import LIVE_RGB_MODES
from desk_ctrl.tray import MenuAction


class _Aparelho:
    def __enter__(self):
        return self

    def __exit__(self, *_) -> None:
        self.fechado = True


class NoCabo(_Aparelho):
    """Aceita o efeito só na ordem certa, com cada confirmação lida, e guarda o que gravou."""

    def __init__(self) -> None:
        self.comandos: list[int] = []
        self.recebido: bytes | None = None
        self.gravado: bytes | None = None
        self.sem_fim = self.fechado = False
        self._resposta = bytes(65)
        self._espera_dados = False

    def set_feature(self, relatorio: bytes) -> None:
        assert len(relatorio) == 65 and relatorio[0] == 0
        corpo = relatorio[1:]
        if self._espera_dados:
            self.recebido, self._espera_dados = corpo, False
            return
        assert corpo[0] == 4
        codigo = corpo[1]
        self.comandos.append(codigo)
        self._resposta = bytes((0, 4, codigo, 0, 1)).ljust(65, b"\0")
        if codigo == 0x13:
            assert corpo[8] == 1 and self.comandos[0] == 0x18
            self._espera_dados = True
        elif codigo == 0x02:
            self.gravado = self.recebido
        elif codigo == 0xF0 and self.sem_fim:
            self._resposta = bytes(65)

    def get_feature(self, numero: int, tamanho: int) -> bytes:
        return self._resposta


class SemFio(_Aparelho):
    def __init__(self) -> None:
        self.recebidos: list[bytes] = []
        self.dormindo = self.fechado = False
        self._resposta: bytes | None = None

    def write(self, relatorio: bytes) -> None:
        assert len(relatorio) == 33 and relatorio[32] == sum(relatorio[:32]) & 0xFF
        self.recebidos.append(relatorio)
        self._resposta = None if self.dormindo else relatorio[:4].ljust(33, b"\0")

    def read(self, tamanho: int, prazo_ms: int) -> bytes | None:
        resposta, self._resposta = self._resposta, None
        if resposta is None:
            time.sleep(prazo_ms / 1000)
        return resposta


@pytest.fixture
def cabo(monkeypatch) -> NoCabo:
    aparelho = NoCabo()
    monkeypatch.setattr(ajazz_light, "find", lambda: CABO)
    monkeypatch.setattr(efeitos, "PAUSE_S", 0)
    monkeypatch.setattr(efeitos, "Win32HidDevice", Mock(open=Mock(return_value=aparelho)))
    return aparelho


@pytest.fixture
def radio(monkeypatch) -> SemFio:
    aparelho = SemFio()
    monkeypatch.setattr(ajazz_wireless, "find", lambda: RECEPTOR)
    monkeypatch.setattr(ajazz_wireless, "REPLY_S", 0.002)
    monkeypatch.setattr(efeitos, "Win32HidDevice", Mock(open=Mock(return_value=aparelho)))
    return aparelho


# -- a escolha e o pacote --


def test_o_pacote_leva_tudo_o_que_o_painel_oferece() -> None:
    escolha = KeyboardChoice(
        "wave", "wave", (1, 2, 3), rainbow=False, brightness=0x00, speed=4, direction=BACK
    )
    esperado = bytes((0x0B, 1, 2, 3, 0, 0, 0, 0, 0, 5, 4, 1, 0, 0, 0xAA, 0x55))
    assert efeitos.packet(escolha) == esperado
    assert efeitos.packet(replace(escolha, rainbow=True))[8] == 1
    assert efeitos.packet(replace(escolha, off=True)) == bytes(14) + b"\xaa\x55"


def test_cada_efeito_e_cada_brilho_tem_o_seu_codigo() -> None:
    codigos = [efeitos.packet(KeyboardChoice(k, k))[0] for k in efeitos.EFFECTS]
    assert sorted(codigos) == list(range(0x01, 0x14))
    brilhos = [
        efeitos.packet(KeyboardChoice(brightness=nivel))[9]
        for _, nivel in efeitos.RGB_BRIGHTNESS_LEVELS
    ]
    assert brilhos == [1, 2, 3, 4, 5]



def test_mexer_na_luz_liga_o_teclado_e_escolher_cor_sai_do_arco_iris() -> None:
    desligado = KeyboardChoice("wave", "wave", off=True)
    assert not desligado.changed(speed=5).off
    assert desligado.changed(off=True).off
    com_cor = desligado.changed(color=(9, 9, 9))
    assert (com_cor.mode, com_cor.rainbow, com_cor.color) == ("wave", False, (9, 9, 9))
    assert KeyboardChoice("ambilight", "rain").changed(color=(9, 9, 9)).effect == "fixed"
    # Medido no teclado: o Espectro ignora a cor; ficar nele faria a barra de cor não servir.
    assert KeyboardChoice("spectrum", "spectrum").changed(color=(9, 9, 9)).mode == "fixed"
    vivo = KeyboardChoice("rain", "rain").changed(mode="ambilight")
    assert (vivo.mode, vivo.effect) == ("ambilight", "rain")  # a chuva fica por baixo


@pytest.mark.parametrize(
    "errado",
    [
        {"mode": "nada"},
        {"effect": "ambilight"},
        {"color": (1, 2)},
        {"color": (1, 2, 256)},
        {"brightness": 5},
        {"speed": 0},
        {"direction": 2},
        {"off": 1},
        {"mode": ["wave"]},
    ],
)
def test_escolha_errada_nao_chega_ao_teclado(errado) -> None:
    with pytest.raises(ValueError):
        KeyboardChoice(**errado)


def test_a_escolha_sobrevive_ao_fechamento_e_arquivo_ruim_vira_padrao(tmp_path) -> None:
    guarda = efeitos.KeyboardStore(tmp_path / "teclado.json")
    assert guarda.load() == KeyboardChoice()
    escolha = KeyboardChoice("rain", "rain", (1, 2, 3), False, 0x02, 5, BACK, True)
    guarda.save(escolha)
    assert guarda.load() == escolha
    for ruim in ("", "[]", "{}", '{"color": 3}', '{"color": [1, 2, 3], "novo": 1}'):
        guarda.path.write_text(ruim, encoding="utf-8")
        assert guarda.load() == KeyboardChoice()


# -- os dois caminhos --


def test_pelo_cabo_grava_na_ordem_do_protocolo(cabo) -> None:
    corpo = efeitos.packet(KeyboardChoice())
    assert efeitos.deliver(corpo)
    assert cabo.comandos == [0x18, 0x13, 0x02, 0xF0]
    assert cabo.gravado == corpo.ljust(64, b"\0") and cabo.fechado


def test_o_fim_sem_confirmacao_nao_conta_como_falha(cabo) -> None:
    cabo.sem_fim = True
    assert efeitos.deliver(efeitos.packet(KeyboardChoice())) and len(cabo.comandos) == 4


def test_um_tropeco_no_cabo_passa_na_segunda_vez(cabo) -> None:
    ler, vezes = cabo.get_feature, []

    def tropeca(numero, tamanho):
        vezes.append(1)
        return bytes(65) if len(vezes) == 1 else ler(numero, tamanho)

    cabo.get_feature = tropeca
    assert efeitos.deliver(efeitos.packet(KeyboardChoice()))
    assert cabo.gravado is not None


def test_sem_o_cabo_vai_pelo_receptor(radio) -> None:
    corpo = efeitos.packet(KeyboardChoice())
    assert efeitos.deliver(corpo)
    assert radio.recebidos == [ajazz_wireless.message(bytes((5, 16, 0)), corpo)]
    assert radio.recebidos[0][4:20] == corpo and radio.fechado


def test_dormindo_ou_sem_teclado_a_entrega_falha(radio, monkeypatch) -> None:
    radio.dormindo = True
    assert not efeitos.deliver(efeitos.OFF)
    monkeypatch.setattr(ajazz_wireless, "find", lambda: None)
    assert not efeitos.deliver(efeitos.OFF)
    monkeypatch.setattr(ajazz_light, "find", Mock(side_effect=OSError("USB")))
    assert not efeitos.deliver(efeitos.OFF)


# -- quem entrega --


@pytest.fixture
def entrega(monkeypatch):
    """`EffectSender` com uma entrega de mentira: (quem manda, o que chegou, avisos, acordado)."""
    monkeypatch.setattr(efeitos, "SETTLE_S", 0.05)
    monkeypatch.setattr(efeitos, "RETRY_S", 0.02)
    monkeypatch.setattr(ajazz_wireless, "_bars_at", float("-inf"))
    chegou, avisos, acordado = [], [], [True]

    def deliver(corpo):
        chegou.append(corpo)
        return acordado[0]

    monkeypatch.setattr(efeitos, "deliver", deliver)
    quem = efeitos.EffectSender(avisos.append)
    yield quem, chegou, avisos, acordado
    quem.close()
    assert quem._thread is None or not quem._thread.is_alive()


def test_arrastar_a_cor_grava_uma_vez_so(entrega) -> None:
    quem, chegou, avisos, _ = entrega
    for numero in range(20):
        quem.send(bytes((numero,)))
    _esperar(lambda: chegou)
    time.sleep(0.1)
    assert chegou == [bytes((19,))] and avisos == []


def test_depois_de_um_modo_vivo_sem_fio_espera_o_teclado_largar_dele(entrega, monkeypatch) -> None:
    # Visto na câmera: um efeito que chega antes vira colunas verdes por uns segundos.
    quem, chegou, _, _ = entrega
    monkeypatch.setattr(ajazz_wireless, "RELEASE_S", 0.25)
    monkeypatch.setattr(ajazz_wireless, "_bars_at", time.monotonic())
    quem.send(b"a")
    time.sleep(0.12)
    assert chegou == []
    _esperar(lambda: chegou == [b"a"])
    assert ajazz_wireless.busy_for() == 0


def test_insiste_ate_o_teclado_acordar_e_avisa(entrega) -> None:
    quem, chegou, avisos, acordado = entrega
    acordado[0] = False
    quem.send(b"a")
    _esperar(lambda: len(chegou) >= 3)
    assert avisos == [True]
    acordado[0] = True
    _esperar(lambda: avisos == [True, False])
    total = len(chegou)
    time.sleep(0.08)
    assert len(chegou) == total  # entregue: não manda de novo


def test_cancelar_tira_o_aviso_e_nao_manda_mais(entrega) -> None:
    quem, chegou, avisos, acordado = entrega
    acordado[0] = False
    quem.send(b"a")
    _esperar(lambda: avisos == [True])
    quem.cancel()
    total = len(chegou)
    time.sleep(0.08)
    assert len(chegou) == total and avisos == [True, False]


def test_fechar_entrega_a_escolha_recem_feita(entrega) -> None:
    quem, chegou, _, _ = entrega
    quem.send(b"a")
    quem.close()
    assert chegou == [b"a"]
    quem.send(b"b")
    assert chegou == [b"a"]


def test_fechar_nao_espera_um_teclado_dormindo(entrega) -> None:
    quem, chegou, _, acordado = entrega
    acordado[0] = False
    quem.send(b"a")
    _esperar(lambda: chegou)
    comeco = time.monotonic()
    quem.close()
    assert time.monotonic() - comeco < 0.5


# -- o serviço --


@pytest.fixture
def servico(monkeypatch):
    """Gabinete que aceita os modos vivos e teclado no cabo; os motores são de mentira."""
    monkeypatch.setattr(ajazz_light, "find", lambda: CABO)
    service = _servico()
    service.kb_live.start, service.kb_live.stop = Mock(), Mock()
    service.kb_live.resend, service.rgb_live.resend = Mock(), Mock()
    service._kb_sender = Mock()
    service._execute(MenuAction("capture_rgb_snapshot"))
    assert service.state.kb_link == "cable" and service.state.rgb_available
    return service


def _muda(service, **mudancas) -> None:
    service._execute(MenuAction("kb_set", mudancas))


def _enviado(service) -> bytes:
    return service._kb_sender.send.call_args.args[0]


def test_efeito_vai_para_o_teclado_e_fica_guardado(servico) -> None:
    _muda(servico, mode="rain")
    _muda(servico, color=(1, 2, 3))
    assert _enviado(servico)[:4] == bytes((0x05, 1, 2, 3))
    servico.kb_live.start.assert_not_called()
    assert servico._kb_store.load() == servico.state.keyboard
    assert servico.state.keyboard.mode == "rain"


def test_junto_do_gabinete_usa_um_motor_so(servico) -> None:
    servico._execute(MenuAction("rgb_mode", "ambilight"))
    assert servico._kb_shared
    servico.kb_live.start.assert_not_called()
    _muda(servico, mode="ambilight")  # o mesmo modo: a tela não é capturada duas vezes
    servico.kb_live.start.assert_not_called()
    assert servico.rgb_live.start.call_count == 1


def test_teclado_com_efeito_sai_do_motor_do_gabinete_e_volta(servico) -> None:
    servico._execute(MenuAction("rgb_mode", "ambilight"))
    _muda(servico, mode="wave")
    assert not servico._kb_shared and servico.rgb_live.start.call_count == 2
    assert _enviado(servico)[0] == 0x0B
    _muda(servico, mode="case")
    assert servico._kb_shared and servico.rgb_live.start.call_count == 3
    servico._kb_sender.cancel.assert_called_once_with()


def test_modo_vivo_so_no_teclado_tem_o_motor_dele(servico) -> None:
    _muda(servico, mode="ambilight", brightness=0x02)
    assert servico.kb_live.start.call_args.args == ("ambilight",)
    assert servico.kb_live.start.call_args.kwargs["brightness"] == 0x02
    servico.rgb_live.start.assert_not_called()
    servico.kb_live.resend.reset_mock()
    _muda(servico, brightness=0x00)
    servico.kb_live.resend.assert_called_once_with()
    servico._execute(MenuAction("rgb_mode", "ambilight"))  # agora o mesmo nos dois
    servico.kb_live.stop.assert_called_once_with()
    assert servico._kb_shared and servico._kb_mode is None
    servico._execute(MenuAction("rgb_off"))  # o gabinete apaga; o teclado continua
    assert servico.kb_live.start.call_count == 2 and servico._kb_mode == "ambilight"


def test_desligar_e_ligar_so_o_teclado(servico) -> None:
    servico._execute(MenuAction("rgb_mode", "ambilight"))
    _muda(servico, off=True)
    assert _enviado(servico) == efeitos.OFF and not servico._kb_shared
    assert servico.state.rgb_mode == "ambilight" and not servico.state.rgb_off
    _muda(servico, off=False)
    assert servico._kb_shared
    assert _enviado(servico)[0] == 0x0B  # o efeito de baixo volta junto


def test_modo_vivo_do_teclado_que_falha_aparece_desligado(servico) -> None:
    _muda(servico, mode="ambilight")
    servico._keyboard_failed(OSError("Sem captura de tela"))
    servico._execute(MenuAction("kb_sync"))
    assert servico.state.keyboard.off and "Sem captura" in servico.state.status_message
    servico.kb_live.stop.assert_called_once_with()
    assert not servico._kb_store.load().off  # na próxima abertura tenta de novo


def test_a_zona_vale_para_os_dois_motores(servico) -> None:
    servico.kb_live.set_ambilight_zone = Mock()
    servico._execute(MenuAction("rgb_ambilight_zone", "left"))
    servico.kb_live.set_ambilight_zone.assert_called_once_with("left")


def test_teclado_sem_luzes_no_gabinete(servico, monkeypatch) -> None:
    servico.rgb.is_available = Mock(return_value=False)
    servico._execute(MenuAction("capture_rgb_snapshot"))
    assert not servico.state.rgb_available and servico.state.kb_link == "cable"
    assert "ambilight" in dict(servico.state.kb_live)
    _muda(servico, mode="ambilight")
    servico.kb_live.start.assert_called_once()
    monkeypatch.setattr(ajazz_light, "find", lambda: None)
    servico._execute(CHECK_CONNECTIONS)
    assert servico.state.kb_link == "" and servico._kb_mode is None
    monkeypatch.setattr(ajazz_light, "find", lambda: CABO)
    servico._execute(CHECK_CONNECTIONS)
    assert servico._kb_mode == "ambilight"  # religado, volta sozinho


def test_modo_que_este_pc_nao_tem_e_recusado(servico) -> None:
    antes = servico.state.keyboard
    assert "temp_cpu" in dict(LIVE_RGB_MODES) and "temp_cpu" not in dict(servico.state.kb_live)
    with pytest.raises(OSError, match="indisponível"):
        servico._execute_keyboard(MenuAction("kb_set", {"mode": "temp_cpu"}))
    assert servico.state.keyboard == antes
    servico._kb_sender.send.assert_not_called()


def test_no_cabo_o_brilho_do_teclado_vence_o_do_gabinete(servico) -> None:
    _muda(servico, mode="ambilight", brightness=0x02)
    fluxo = servico._keyboard_streams(True)[0]
    assert max(fluxo.encode(None, (0, 200, 0), 0x00)) <= 121
    _muda(servico, mode="case")
    assert fluxo.encode(None, (0, 200, 0), 0x00)[2] == 200
    assert servico.keyboard_colors()[1] == (0, 200, 0)
