"""OpenRGB: o cliente contra um servidor de mentira, neste PC, que segue o protocolo publicado."""

from __future__ import annotations

import socket
import struct
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from desk_ctrl import frame_stream, openrgb
from desk_ctrl import rgb_live as live
from desk_ctrl.app import DeskCtrlService
from desk_ctrl.live_outputs import open_outputs
from desk_ctrl.openrgb import OpenRgbController
from desk_ctrl.rgb_aura import AURA_MODES, AuraController, AuraStream, AutoRgb
from desk_ctrl.tray import MenuAction

VERMELHO, AZUL, VERDE = (255, 0, 0), (0, 0, 255), (0, 200, 0)
APAGADO = (0, 0, 0)


def _texto(valor: str) -> bytes:
    dados = valor.encode() + b"\0"
    return struct.pack("<H", len(dados)) + dados


def _cores(cores) -> bytes:
    return struct.pack("<H", len(cores)) + b"".join(bytes((*c, 0)) for c in cores)


def _modo(nome: str, por_led: bool = False, cores=()) -> bytes:
    numeros = (7, 0x20 if por_led else 0x40, 0, 9, 0, 4, 0, 2, 5, 3, 0, 1 if por_led else 2)
    return _texto(nome) + struct.pack("<12I", *numeros) + _cores(cores)


def _zona(tipo: int, leds: int, matriz=None) -> bytes:
    mapa = b""
    if matriz:
        celulas = [openrgb.NO_LED if c is None else c for linha in matriz for c in linha]
        mapa = struct.pack(f"<II{len(celulas)}I", len(matriz), len(matriz[0]), *celulas)
    return _texto("zona") + struct.pack("<4IH", tipo, leds, leds, leds, len(mapa)) + mapa


class Aparelho:
    def __init__(self, nome, zonas, cores, tipo=5, marca="Marca", modos=None, ativo=1) -> None:
        self.nome, self.tipo, self.marca = nome, tipo, marca
        self.zonas, self.cores = zonas, list(cores)
        self.modos = modos or [_modo("Direct", por_led=True), _modo("Rainbow", cores=[VERDE])]
        self.ativo = ativo
        self.quadros: list = []

    def dados(self) -> bytes:
        corpo = struct.pack("<I", self.tipo)
        corpo += b"".join(map(_texto, (self.nome, self.marca, "", "1.0", "serie", self.nome)))
        corpo += struct.pack("<Hi", len(self.modos), self.ativo) + b"".join(self.modos)
        corpo += struct.pack("<H", len(self.zonas)) + b"".join(self.zonas)
        corpo += struct.pack("<H", len(self.cores))
        corpo += b"".join(_texto(f"LED {i}") + struct.pack("<I", i) for i in range(len(self.cores)))
        corpo += _cores(self.cores)
        return struct.pack("<I", len(corpo) + 4) + corpo


def teclado(**extra) -> Aparelho:
    matriz = [[0, 1, 2], [3, None, 4]]
    return Aparelho("Teclado", [_zona(2, 5, matriz)], [VERDE] * 5, **extra)


def mouse(**extra) -> Aparelho:
    return Aparelho("Mouse", [_zona(0, 1)], [VERDE], tipo=6, **extra)


class Servidor:
    """Guarda os aparelhos e anota tudo o que o cliente pede."""

    def __init__(self, *aparelhos: Aparelho, versao: int = 5) -> None:
        self.aparelhos, self.versao = list(aparelhos), versao
        self.pedidos: list = []
        self.erros: list = []
        self.mandar = None  # fala com o último que conectou
        self.avisar = threading.Event()
        self.derrubar = threading.Event()
        self._escuta = socket.create_server(("127.0.0.1", 0))
        self.endereco = self._escuta.getsockname()
        threading.Thread(target=self._aceitar, daemon=True).start()

    def _aceitar(self) -> None:
        while True:
            try:
                conexao, _ = self._escuta.accept()
            except OSError:
                return
            threading.Thread(target=self._atender, args=(conexao,), daemon=True).start()

    def _atender(self, conexao: socket.socket) -> None:
        def ler(tamanho):
            dados = b""
            while len(dados) < tamanho:
                parte = conexao.recv(tamanho - len(dados))
                if not parte:
                    raise EOFError
                dados += parte
            return dados

        def mandar(pacote, aparelho, dados=b""):
            conexao.sendall(openrgb.HEADER.pack(b"ORGB", aparelho, pacote, len(dados)) + dados)

        self.mandar = mandar
        with conexao:
            try:
                while True:
                    magia, aparelho, pacote, tamanho = openrgb.HEADER.unpack(ler(16))
                    assert magia == b"ORGB"
                    self._responder(mandar, pacote, aparelho, ler(tamanho))
                    if self.derrubar.is_set():
                        return
            except (EOFError, ConnectionError):
                pass
            except Exception as erro:  # um pedido malformado tem de aparecer no teste
                self.erros.append(erro)

    def _responder(self, mandar, pacote, numero, dados) -> None:
        self.pedidos.append((pacote, numero))
        if pacote == openrgb.VERSION:
            mandar(pacote, 0, struct.pack("<I", self.versao))
        elif pacote == openrgb.CLIENT_NAME:
            assert dados == b"Desk-ctrl\0"
        elif pacote == openrgb.COUNT:
            mandar(pacote, 0, struct.pack("<I", len(self.aparelhos)))
        elif pacote == openrgb.DATA:
            assert struct.unpack("<I", dados) == (openrgb.PROTOCOL,)
            if self.avisar.is_set():  # o aviso cai no meio da leitura
                self.avisar.clear()
                mandar(openrgb.LIST_UPDATED, 0)
            mandar(pacote, numero, self.aparelhos[numero].dados())
        elif pacote == openrgb.SET_CUSTOM_MODE:
            self.aparelhos[numero].ativo = 0
        elif pacote == openrgb.UPDATE_MODE:
            tamanho, indice = struct.unpack("<Ii", dados[:8])
            assert tamanho == len(dados)
            assert dados[8:] == self.aparelhos[numero].modos[indice]
            self.aparelhos[numero].ativo = indice
        elif pacote == openrgb.UPDATE_LEDS:
            tamanho, quantas = struct.unpack("<IH", dados[:6])
            assert tamanho == len(dados) == 6 + 4 * quantas
            cores = [tuple(dados[i : i + 3]) for i in range(6, len(dados), 4)]
            assert len(cores) == len(self.aparelhos[numero].cores)
            self.aparelhos[numero].cores = cores
            self.aparelhos[numero].quadros.append(cores)
        else:
            raise AssertionError(f"pacote inesperado {pacote}")

    def fechar(self) -> None:
        self._escuta.close()
        assert self.erros == []


@pytest.fixture
def abrir(monkeypatch):
    servidores = []

    def _abrir(*aparelhos, **extra) -> Servidor:
        servidor = Servidor(*aparelhos, **extra)
        servidores.append(servidor)
        monkeypatch.setattr(
            openrgb, "open_socket", lambda: socket.create_connection(servidor.endereco, 1)
        )
        return servidor

    yield _abrir
    for servidor in servidores:
        servidor.fechar()


def _esperar(condicao) -> None:
    limite = time.monotonic() + 5
    while not condicao():
        assert time.monotonic() < limite, "não aconteceu a tempo"
        time.sleep(0.005)


def test_le_os_aparelhos_e_o_lugar_de_cada_led(abrir) -> None:
    abrir(teclado(), mouse(), Aparelho("Fita", [_zona(1, 3), _zona(0, 1)], [VERDE] * 4, tipo=4))
    stream = openrgb.open_stream()
    tecla, rato, fita = stream.devices
    assert (tecla.name, tecla.vendor, tecla.kind) == ("Teclado", "Marca", 5)
    assert tecla.places == (0.0, 0.5, 1.0, 0.0, 1.0)  # pela coluna, não pela ordem
    assert rato.places == (None,)
    assert fita.places == (0.0, 0.5, 1.0, None)
    stream.close()


def test_so_conferir_se_existe_nao_mexe_nas_luzes(abrir) -> None:
    servidor = abrir(teclado())
    assert openrgb.is_present()
    assert not {p for p, _ in servidor.pedidos} & {
        openrgb.SET_CUSTOM_MODE, openrgb.UPDATE_LEDS, openrgb.UPDATE_MODE,
    }  # fmt: skip


def test_aparelho_sem_o_modo_direct_fica_de_fora(abrir) -> None:
    """Os outros modos podem gravar cada cor na memória do aparelho."""
    gasta = Aparelho("Grava", [_zona(0, 1)], [VERDE], modos=[_modo("Static")], ativo=0)
    abrir(gasta)
    assert openrgb.open_stream() is None
    servidor = abrir(gasta, mouse())
    stream = openrgb.open_stream()
    assert [d.name for d in stream.devices] == ["Mouse"]
    stream.start()
    stream.show(None, AZUL)
    stream.close()
    assert gasta.quadros == [] and servidor.aparelhos[1].quadros == [[AZUL]]


def test_sem_o_openrgb_aberto() -> None:
    assert openrgb.open_stream() is None and not openrgb.is_present()


def test_resposta_estranha_nao_derruba_o_app(monkeypatch) -> None:
    nosso, deles = socket.socketpair()
    deles.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")
    monkeypatch.setattr(openrgb, "open_socket", lambda: nosso)
    assert openrgb.open_stream() is None
    assert nosso.fileno() == -1  # fechado
    deles.close()


def test_cada_tecla_recebe_a_cor_da_tela_em_frente_a_ela(abrir) -> None:
    tecla, rato = teclado(), mouse()
    abrir(tecla, rato)
    stream = openrgb.open_stream()
    stream.start()
    stream.show([VERMELHO, VERDE, AZUL], (10, 20, 30))
    stream.show([VERMELHO, VERDE, AZUL], (100, 100, 100), 0x02)  # 50%
    stream.close()
    assert tecla.quadros[0] == [VERMELHO, VERDE, AZUL, VERMELHO, AZUL]
    assert rato.quadros[0] == [(10, 20, 30)]
    assert rato.quadros[1] == [(50, 50, 50)] and tecla.quadros[1][1] == (0, 100, 0)


def test_ao_fechar_cada_aparelho_volta_a_como_estava(abrir) -> None:
    efeito, cor_fixa = teclado(ativo=1), mouse(ativo=0)
    abrir(efeito, cor_fixa)
    stream = openrgb.open_stream()
    stream.start()
    stream.show(None, AZUL)
    stream.close()
    assert efeito.ativo == 1  # voltou ao arco-íris do próprio teclado
    assert cor_fixa.ativo == 0 and cor_fixa.cores == [VERDE]


def test_aparelho_ligado_no_meio_entra_e_o_original_nao_se_perde(abrir) -> None:
    rato = mouse(ativo=1)
    servidor = abrir(rato)
    stream = openrgb.open_stream()
    stream.start()
    stream.show(None, AZUL)
    _esperar(lambda: rato.quadros)
    tecla = teclado(ativo=1)
    servidor.aparelhos.insert(0, tecla)  # os números mudam
    stream._stale = True
    servidor.avisar.set()
    stream.show(None, VERMELHO)
    assert tecla.nome in [d.name for d in stream.devices]
    stream.show(None, VERMELHO)  # o aviso que caiu no meio da leitura também é atendido
    assert not stream._stale
    stream.close()
    assert tecla.quadros[0] == [VERMELHO] * 5 and rato.quadros[-1] == [VERMELHO]
    assert (tecla.ativo, rato.ativo) == (1, 1)


def _saidas(config):
    return open_outputs(openrgb.open_stream() if config.use_openrgb else None)


def _motor(controlador, config=None, **extra) -> tuple[live.RgbLiveEngine, list]:
    tela = Mock()
    tela.read.return_value = QUADRO
    loja = Mock(load=Mock(return_value=config or live.RgbLiveConfig()))
    motor = live.RgbLiveEngine(
        controlador, loja, screen_factory=lambda: tela, timer_factory=Mock,
        lock_checker=lambda: False, extra_factory=_saidas, **extra,
    )  # fmt: skip
    return motor, []


# As pontas repetidas deixam o primeiro e o último LED com a cor pura.
QUADRO = live.AmbilightFrame(
    ((1.0, 0.0, 0.0),) * 3 + ((0.5, 0.0, 0.5),) + ((0.0, 0.0, 1.0),) * 3, (0.0, 1.0, 0.0)
)


@pytest.mark.parametrize("invertida", [False, True])
def test_ambilight_so_com_teclado_e_mouse(abrir, invertida) -> None:
    """Sem controlador no gabinete; a inversão é da fita e não vale para o teclado."""
    tecla, rato = teclado(), mouse()
    abrir(tecla, rato)
    config = live.RgbLiveConfig(ambilight_reverse=invertida)
    motor, erros = _motor(SimpleNamespace(), config)
    motor.start("ambilight", on_error=erros.append)
    _esperar(lambda: tecla.quadros and rato.quadros)
    motor.stop()
    assert erros == []
    esquerda, _, direita, *_ = tecla.quadros[0]
    assert esquerda[0] > 200 and esquerda[2] < 20
    assert direita[2] > 150 and direita[0] < 20
    assert rato.quadros[0][0][1] > 150  # a cor geral da tela
    assert (tecla.ativo, rato.ativo) == (1, 1)


def test_openrgb_desligado_nas_configuracoes_nem_conecta(abrir) -> None:
    servidor = abrir(teclado())
    motor, erros = _motor(SimpleNamespace(), live.RgbLiveConfig(use_openrgb=False))
    motor._run("ambilight", erros.append)
    assert "OpenRGB" in str(erros[0]) and servidor.pedidos == []


def test_openrgb_fechado_no_meio(abrir) -> None:
    """Sozinho, o modo para com um aviso que diz o que fazer."""
    servidor = abrir(mouse())
    motor, erros = _motor(SimpleNamespace())
    cores = iter(range(10_000))
    tela = motor.factories["ambilight"]()
    tela.read.side_effect = lambda: live.AmbilightFrame(
        QUADRO.zones, (0.0, (next(cores) % 2) * 1.0, 0.0)
    )
    motor.start("ambilight", on_error=erros.append)
    _esperar(lambda: servidor.aparelhos[0].quadros)
    servidor.derrubar.set()
    _esperar(lambda: erros)
    motor.stop()
    assert "OpenRGB parou de responder" in str(erros[0])


def test_com_o_ms_argb_a_queda_do_openrgb_nao_para_o_gabinete() -> None:
    extra = Mock()
    extra.show.side_effect = ConnectionError
    gabinete = MagicMock()
    relogio = iter(n / 10 for n in range(10_000))
    motor, erros = _motor(gabinete, clock=lambda: next(relogio))
    motor.extra_factory = lambda _config: extra
    voltas = iter(range(20))
    motor._wait = lambda _s: motor._stop_event.set() if next(voltas) == 10 else None
    motor._run("ambilight", erros.append)
    assert erros == []
    extra.show.assert_called_once()
    extra.close.assert_called_once()
    usb = gabinete.transport_factory.return_value.__enter__.return_value
    assert usb.write_register.called


@pytest.fixture
def com_gabinete(monkeypatch):
    """Um modo vivo ligado no gabinete, com a tela mudando de cor o tempo todo."""
    monkeypatch.setattr(frame_stream, "RECONNECT_S", 0.01)
    monkeypatch.setattr(frame_stream, "RETRY_S", 0.001)
    monkeypatch.setattr(openrgb, "open_socket", Mock(side_effect=ConnectionRefusedError))
    gabinete = MagicMock(streams_live=True)
    motor, erros = _motor(gabinete, live.RgbLiveConfig(use_ajazz=False))
    motor.extra_factory = _servico(gabinete)._open_outputs
    motor.start("ambilight", on_error=erros.append)
    usb = gabinete.transport_factory.return_value.__enter__.return_value
    _esperar(lambda: usb.write_register.called)
    yield motor
    motor.stop()
    assert erros == []


def test_openrgb_aberto_com_o_modo_ja_ligado_entra_sozinho(abrir, com_gabinete) -> None:
    rato = mouse(ativo=1)
    abrir(rato)
    _esperar(lambda: rato.quadros)
    com_gabinete.stop()
    assert rato.quadros[0][0][1] > 150  # a cor da tela
    _esperar(lambda: rato.ativo == 1)  # ao sair, volta ao efeito dele


def test_openrgb_que_ainda_procura_os_aparelhos_nao_e_abandonado(abrir, com_gabinete) -> None:
    """Ao abrir, ele atende antes de achar os aparelhos e avisa quando a lista muda."""
    servidor = abrir()
    _esperar(lambda: (openrgb.COUNT, 0) in servidor.pedidos)
    rato = mouse()
    servidor.aparelhos.append(rato)
    servidor.mandar(openrgb.LIST_UPDATED, 0)
    _esperar(lambda: rato.quadros)
    assert servidor.pedidos.count((openrgb.CLIENT_NAME, 0)) == 1  # a mesma conexão


def test_openrgb_fechado_e_reaberto_volta_ao_modo(abrir, com_gabinete, monkeypatch) -> None:
    monkeypatch.setattr(frame_stream, "KEEP_S", 0.01)
    primeiro, segundo = mouse(), mouse()
    servidor = abrir(primeiro)
    _esperar(lambda: primeiro.quadros)
    servidor.derrubar.set()
    abrir(segundo)
    _esperar(lambda: segundo.quadros)


def test_painel_num_pc_so_com_aparelhos_do_openrgb(abrir) -> None:
    rato = mouse()
    abrir(rato)
    luzes = OpenRgbController()
    assert luzes.is_available() and not luzes.can_restore_default()
    assert not luzes.restore_default()
    luzes.set_mode("static", VERMELHO, 0x01)
    assert rato.cores == [(191, 0, 0)] and rato.ativo == 0
    luzes.turn_off()
    assert rato.cores == [APAGADO]
    assert luzes.can_restore_default()
    luzes.set_mode("default")
    assert rato.ativo == 1  # o de antes da primeira mudança, não o apagado
    with pytest.raises(ValueError):
        luzes.set_mode("breathing")


class _Ausente:
    def is_available(self) -> bool:
        return False

    def can_restore_default(self) -> bool:
        return False


def _servico(rgb) -> DeskCtrlService:
    service = DeskCtrlService(SimpleNamespace(), rgb, SimpleNamespace(stop=lambda: None))
    service.rgb_live.detect_temp_availability = lambda: (False, False)
    return service


def test_servico_sem_controlador_no_gabinete(abrir) -> None:
    abrir(mouse())
    service = _servico(AutoRgb((_Ausente(), OpenRgbController())))
    service._execute(MenuAction("capture_rgb_snapshot"))
    state = service.state
    assert state.rgb_available and state.rgb_mode == ""
    assert [k for k, _ in state.rgb_modes] == [
        "static", "default", "ambilight", "music", "telemetry",
    ]  # fmt: skip


def _aura(escolha=None) -> AuraController:
    aura = AuraController(find=lambda: "caminho", store=Mock(load=Mock(return_value=escolha)))
    aura.resume = Mock(return_value=escolha)
    aura.is_blocked = lambda: False
    return aura


def test_openrgb_aberto_depois_traz_os_modos_vivos_ao_atualizar(abrir, monkeypatch) -> None:
    controlador = MagicMock(modes=AURA_MODES, color_modes=frozenset(), dims_every_mode=False)
    controlador.resume.return_value = None
    service = _servico(controlador)
    service._controller = lambda: OpenRgbController()
    base = OpenRgbController.modes
    service._execute(MenuAction("capture_rgb_snapshot"))
    assert service.state.rgb_modes == base
    abrir(mouse())
    service._execute(MenuAction("rgb_check", "sensors"))
    assert "ambilight" in dict(service.state.rgb_modes)
    monkeypatch.setattr(openrgb, "open_socket", Mock(side_effect=ConnectionRefusedError))
    service._execute(MenuAction("rgb_check", "sensors"))
    assert service.state.rgb_modes == base


def test_com_o_aura_a_placa_asus_fica_com_o_app_e_nao_com_o_openrgb(abrir) -> None:
    placa = Aparelho("ASUS TUF", [_zona(0, 1)], [VERDE], tipo=0, marca="ASUS")
    rato = mouse()
    servidor = abrir(placa, rato)
    service = _servico(AutoRgb((_aura(),)))
    saidas = service._open_outputs(live.RgbLiveConfig(use_ajazz=False))
    gabinete, outros = saidas._outputs
    assert isinstance(gabinete, AuraStream)
    outros.start()
    outros.show(None, AZUL)
    _esperar(lambda: rato.quadros)
    outros.close()
    assert {n for p, n in servidor.pedidos if p == openrgb.UPDATE_MODE} == {1}
    assert not placa.quadros and rato.quadros


def test_desligar_o_openrgb_com_o_aura_mantem_o_modo_no_gabinete(abrir) -> None:
    rato = mouse()
    abrir(rato)
    service = _servico(AutoRgb((_aura(),)))
    motor = service.rgb_live
    motor.start, motor.stop = Mock(), Mock()
    service._execute(MenuAction("capture_rgb_snapshot"))
    service._execute(MenuAction("rgb_mode", "ambilight"))
    assert service.state.rgb_mode == "ambilight"
    service._execute(MenuAction("rgb_apply_config", live.RgbLiveConfig(use_openrgb=False)))
    assert service.state.rgb_mode == "ambilight" and not service.state.rgb_off
    assert motor.start.call_count == 2  # recomeça só com quem ficou
