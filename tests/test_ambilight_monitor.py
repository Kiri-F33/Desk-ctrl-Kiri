"""Ambilight no monitor escolhido: lista de monitores, as duas capturas e a escolha gravada.

Nada de tela, placa ou aparelho de verdade: o Windows é todo de mentira.
"""

from __future__ import annotations

import ctypes as ct
import json
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import pytest

from desk_ctrl import ajazz_light, ajazz_wireless, screens
from desk_ctrl import rgb_live as live
from desk_ctrl.app import DeskCtrlService
from desk_ctrl.tray import MenuAction

PRINCIPAL = screens.Screen(
    r"\\?\DISPLAY#GSM5CEA#1&UID1#{g}", r"\\.\DISPLAY2", "LG", (0, 0, 2560, 1440), True)
ESQUERDA = screens.Screen(
    r"\\?\DISPLAY#GSM5CEA#1&UID2#{g}", r"\\.\DISPLAY1", "LG", (-1920, 120, 1920, 1080), False)
COR = {PRINCIPAL.device: (255, 0, 0), ESQUERDA.device: (0, 0, 255)}


def solido(cor, largura=1, altura=1):
    return bytes((cor[2], cor[1], cor[0], 255)) * (largura * altura)


def rgb_de(quadro):
    """Os pontos `(r, g, b)` de um quadro BGRA 32x18."""
    return [(quadro[i + 2], quadro[i + 1], quadro[i]) for i in range(0, len(quadro), 4)]


class Mesa:
    """A área de trabalho de mentira: os monitores, a placa de vídeo e o GDI."""

    def __init__(self, monitores=(PRINCIPAL, ESQUERDA), placas=None):
        self.monitores = list(monitores)
        self.placas = placas  # nomes das saídas por placa; None: uma placa com todos os monitores
        self.giro = {}  # device -> DXGI_MODE_ROTATION
        self.superficie = {}  # device -> (largura, altura, bytes BGRA) como a placa entrega
        self.presente = []  # o LastPresentTime de cada quadro; acabou a lista: 1
        self.copiados = []  # retângulos pedidos ao GDI
        self.chamadas = []  # ordem das chamadas do GDI
        self.duplicados = []  # saídas duplicadas
        self.liberados = 0
        self.objetos = {}
        self.sem_dxgi = False
        self.bits = (ct.c_ubyte * (32 * 18 * 4))()

    def lista(self):
        return tuple(sorted(self.monitores, key=lambda s: not s.primary))

    def _novo(self, saida, *dados):
        number = len(self.objetos) + 1
        self.objetos[number] = dados
        ct.cast(saida, ct.POINTER(ct.c_void_p))[0] = number

    def _surface(self, device):
        return self.superficie.get(device) or (64, 36, solido(COR[device], 64, 36))

    # --- COM -------------------------------------------------------------------------------------

    def call(self, obj, slot, types=(), *args):
        kind, *dados = self.objetos[obj.value]
        if kind == "factory" and slot == 12:
            placas = self.placas or [[s.device for s in self.monitores]]
            self._filho(args[0], args[1], placas, "adapter")
        elif kind == "adapter" and slot == 7:
            self._filho(args[0], args[1], dados[0], "output")
        elif kind == "output" and slot == 7:
            desc = ct.cast(args[0], ct.POINTER(live._OutputDesc))[0]
            desc.name, desc.attached, desc.rotation = dados[0], 1, self.giro.get(dados[0], 1)
        elif kind == "output" and slot == 0:
            self._novo(args[1], "output1", dados[0])
        elif kind == "output1" and slot == 22:
            self.duplicados.append(dados[0])
            self._novo(args[1], "dup", dados[0])
        elif kind == "dup" and slot == 8:
            info = ct.cast(args[1], ct.POINTER(ct.c_uint64))
            info[0] = self.presente.pop(0) if self.presente else 1
            self._novo(args[2], "resource", dados[0])
        elif kind == "dup" and slot == 14:
            self.liberados += 1
        elif kind == "resource" and slot == 0:
            self._novo(args[1], "texture", dados[0])
        elif kind == "device" and slot == 5:
            self._novo(args[2], "staging")
        elif kind == "context" and slot == 14:
            largura, _, dados_bgra = self.atual
            self.mapa = ct.create_string_buffer(dados_bgra, len(dados_bgra))
            mapped = ct.cast(args[4], ct.POINTER(live._Mapped))[0]
            mapped.data, mapped.pitch = ct.addressof(self.mapa), largura * 4
        else:
            raise AssertionError((kind, slot))
        return 0

    def _filho(self, index, saida, itens, kind):
        if index >= len(itens):
            raise OSError(0x887A0002, "DXGI_ERROR_NOT_FOUND")
        self._novo(saida, kind, itens[index])

    def method(self, obj, slot, result, *types):
        def texture_desc(texture, desc):
            largura, altura, _ = self.atual = self._surface(self.objetos[texture.value][1])
            desc[0], desc[1] = largura, altura

        kind = self.objetos[obj.value][0]
        if kind == "texture" and slot == 10:
            return texture_desc
        assert kind == "context" and slot in (15, 47), (kind, slot)
        return lambda *args: None

    # --- DLLs ------------------------------------------------------------------------------------

    def dll(self, name):
        dll = MagicMock()

        def factory(iid, saida):
            if self.sem_dxgi:
                return -1
            self._novo(saida, "factory")
            return 0

        def device(adapter, *args):
            self._novo(args[6], "device")
            self._novo(args[8], "context")
            return 0

        def dib(dc, header, usage, bits, *args):
            ct.cast(bits, ct.POINTER(ct.c_void_p))[0] = ct.addressof(self.bits)
            return 1

        def stretch(mem, x, y, w, h, dc, sx, sy, sw, sh, rop):
            self.chamadas.append("StretchBlt")
            self.copiados.append((sx, sy, sw, sh))
            # Como no GDI de verdade, área sem monitor vem preta, sem erro.
            area = (sx, sy, sw, sh)
            cor = next((COR[s.device] for s in self.monitores if s.rect == area), (0, 0, 0))
            ct.memmove(self.bits, solido(cor, 32, 18), len(self.bits))
            return 1

        dll.CreateDXGIFactory1.side_effect = factory
        dll.D3D11CreateDevice.side_effect = device
        dll.CreateDIBSection.side_effect = dib
        dll.StretchBlt.side_effect = stretch
        def modo(dc, mode):
            self.chamadas.append(("modo", mode))
            return 1

        dll.SetStretchBltMode.side_effect = modo
        dll.GetSystemMetrics.side_effect = lambda i: PRINCIPAL.rect[2 + i]
        return dll


@pytest.fixture
def mesa(monkeypatch):
    mesa = Mesa()
    monkeypatch.setattr(live, "_dll", mesa.dll)
    monkeypatch.setattr(live, "_call", mesa.call)
    monkeypatch.setattr(live, "_method", mesa.method)
    monkeypatch.setattr(live, "_release", lambda obj: None)
    monkeypatch.setattr(live.screens, "screens", mesa.lista)
    return mesa


@pytest.fixture
def relogio(monkeypatch):
    agora = [1000.0]
    monkeypatch.setattr(live.time, "monotonic", lambda: agora[0])
    return agora


def dxgi(mesa, tela=None):
    captura = live._Dxgi()
    captura.screen = tela
    captura.open()
    return captura


# --- C6: a captura reserva não mistura pontos e a rápida não entrega quadro preto --------------


def test_c6_reserva_liga_coloroncolor_antes_de_copiar(mesa):
    captura = live._Gdi()
    captura.open()
    captura.read()
    assert mesa.chamadas == [("modo", 3), "StretchBlt"]


def test_c6_primeiro_quadro_sem_imagem_devolve_none_e_o_seguinte_le(mesa):
    mesa.presente = [0, 0, 5, 0]
    captura = dxgi(mesa)
    assert captura.read() is None
    assert captura.read() is None
    assert captura.last_pixels is None
    assert mesa.liberados == 2  # o quadro sem imagem também é devolvido ao Windows
    assert captura.read() is not None
    # Depois da primeira imagem, quadro só do mouse (0) traz a mesma área de trabalho: vale.
    assert captura.read() is not None
    assert rgb_de(captura.last_pixels) == [(255, 0, 0)] * 576
    assert mesa.liberados == 4
    captura.close()


def test_c6_motor_le_de_novo_e_nunca_mostra_o_quadro_preto(mesa):
    mesa.presente = [0, 0, 0]
    mostradas, erros, voltas = [], [], [0]

    def espera(segundos):
        voltas[0] += 1
        if voltas[0] > 6:
            motor._stop_event.set()

    extra = Mock(show=lambda fita, cor, nivel: mostradas.append(cor))
    motor = live.RgbLiveEngine(
        object(), Mock(load=Mock(return_value=live.RgbLiveConfig())), lock_checker=lambda: False,
        sleep=espera, timer_factory=Mock, extra_factory=lambda config: extra)
    motor._run("ambilight", erros.append)
    assert erros == []
    assert mostradas and set(mostradas) == {(255, 0, 0)}


# --- C7: o monitor escolhido é o capturado ------------------------------------------------------


class Windows:
    """O `Win32DdcCiBackend` de mentira: só o que a lista de monitores usa."""

    def __init__(self, telas, erro=False):
        self.telas, self.erro = telas, erro

    def displays(self):
        if self.erro:
            raise OSError("EnumDisplayMonitors")
        for handle, (device, primary, name, path, _) in enumerate(self.telas):
            yield handle, device, primary, name, path

    def info(self, handle, info):
        x, y, w, h = self.telas[handle][4]
        area = info._obj.rcMonitor if hasattr(info, "_obj") else info.rcMonitor
        area.left, area.top, area.right, area.bottom = x, y, x + w, y + h
        return 1


def test_c7_lista_com_principal_primeiro_coordenada_negativa_e_chaves_por_monitor():
    telas = [(ESQUERDA.device, False, "LG", ESQUERDA.key, ESQUERDA.rect),
             (PRINCIPAL.device, True, "LG", PRINCIPAL.key, PRINCIPAL.rect)]
    with patch.object(screens, "Win32DdcCiBackend", lambda: Windows(telas)):
        achadas = screens.screens()
    assert achadas == (PRINCIPAL, ESQUERDA)
    assert achadas[0].key != achadas[1].key  # mesmo modelo e mesmo nome, chaves diferentes
    assert achadas[1].rect[0] == -1920


def test_c7_sem_caminho_nem_nome_vale_o_aparelho_e_recusa_do_windows_da_vazio():
    telas = [(PRINCIPAL.device, True, "", "", PRINCIPAL.rect)]
    with patch.object(screens, "Win32DdcCiBackend", lambda: Windows(telas)):
        (tela,) = screens.screens()
    assert (tela.key, tela.name) == (PRINCIPAL.device, PRINCIPAL.device)
    with patch.object(screens, "Win32DdcCiBackend", lambda: Windows(telas, erro=True)):
        assert screens.screens() == ()


def test_c7_pick_escolhido_ou_principal():
    achadas = (PRINCIPAL, ESQUERDA)
    assert screens.pick(ESQUERDA.key, achadas) == ESQUERDA
    assert screens.pick("", achadas) == PRINCIPAL
    assert screens.pick(r"\\?\DISPLAY#SUMIU", achadas) == PRINCIPAL
    assert screens.pick("", (ESQUERDA, PRINCIPAL)) == PRINCIPAL
    assert screens.pick(ESQUERDA.key, ()) is None


@pytest.mark.parametrize("escolha, tela", [
    ("", PRINCIPAL), (ESQUERDA.key, ESQUERDA), (PRINCIPAL.key, PRINCIPAL), ("sumiu", PRINCIPAL)])
@pytest.mark.parametrize("sem_dxgi", [False, True])
def test_c7_as_duas_capturas_leem_o_monitor_escolhido(mesa, escolha, tela, sem_dxgi):
    mesa.sem_dxgi = sem_dxgi
    captura = live.ScreenCaptureProvider()
    captura.monitor = escolha
    captura.open()
    quadro = captura.read()
    assert rgb_de(captura.backend.last_pixels) == [COR[tela.device]] * 576
    assert quadro is not None
    if sem_dxgi:
        assert mesa.copiados == [tela.rect]  # inclusive x = -1920, à esquerda do principal
    else:
        assert mesa.duplicados == [tela.device] and mesa.copiados == []
    captura.close()


def test_c7_captura_rapida_acha_a_saida_em_outra_placa(mesa):
    mesa.placas = [[], [PRINCIPAL.device], [ESQUERDA.device]]
    captura = dxgi(mesa, ESQUERDA)
    captura.read()
    assert mesa.duplicados == [ESQUERDA.device]
    assert rgb_de(captura.last_pixels) == [(0, 0, 255)] * 576
    captura.close()


def test_c7_saida_que_a_placa_nao_tem_vai_para_a_reserva(mesa):
    mesa.placas = [[PRINCIPAL.device]]
    captura = live.ScreenCaptureProvider()
    captura.monitor = ESQUERDA.key
    captura.open()
    captura.read()
    assert isinstance(captura.backend, live._Gdi)
    assert mesa.copiados == [ESQUERDA.rect] and mesa.duplicados == []
    captura.close()


@pytest.mark.parametrize("sem_dxgi", [False, True])
def test_c7_monitor_ausente_volta_em_ate_5_s_sem_religar(mesa, relogio, sem_dxgi):
    mesa.sem_dxgi = sem_dxgi
    mesa.monitores = [PRINCIPAL]
    captura = live.ScreenCaptureProvider()
    captura.monitor = ESQUERDA.key
    captura.open()

    def cores():
        captura.read()
        return set(rgb_de(captura.backend.last_pixels))

    assert cores() == {(255, 0, 0)}
    mesa.monitores = [PRINCIPAL, ESQUERDA]
    voltou = relogio[0]
    while cores() != {(0, 0, 255)}:
        relogio[0] += .5
        assert relogio[0] - voltou <= 5
    mesa.monitores = [PRINCIPAL]  # desligado de novo: o principal, sem perder a escolha
    saiu = relogio[0]
    while cores() != {(255, 0, 0)}:
        relogio[0] += .5
        assert relogio[0] - saiu <= 5
    assert captura.monitor == ESQUERDA.key
    captura.close()


def test_c7_lista_recusada_por_um_instante_nao_troca_de_monitor(mesa, relogio):
    captura = live.ScreenCaptureProvider()
    captura.monitor = ESQUERDA.key
    captura.open()
    captura.read()
    mesa.monitores = []
    relogio[0] += 10
    captura.read()
    assert mesa.duplicados == [ESQUERDA.device]
    captura.close()


def test_c7_arquivo_antigo_sem_o_campo_usa_o_principal(tmp_path):
    caminho = tmp_path / "rgb_config.json"
    caminho.write_text(json.dumps({"version": 1, "active_channels": [1]}), encoding="utf-8")
    config = live.RgbConfigStore(caminho).load()
    assert (config.ambilight_monitor, config.active_channels) == ("", (1,))
    assert screens.pick(config.ambilight_monitor, (PRINCIPAL, ESQUERDA)) == PRINCIPAL


# --- Monitor girado -----------------------------------------------------------------------------

QUADRANTES = ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0))


def visto(x, y, largura, altura):
    """O que a pessoa vê: um quadrante de cada cor."""
    return QUADRANTES[(x >= largura // 2) + 2 * (y >= altura // 2)]


@pytest.mark.parametrize("giro", [1, 2, 3, 4])
def test_c7_monitor_girado_segue_o_que_a_pessoa_ve(mesa, giro):
    largura, altura = (72, 128) if giro in (2, 4) else (128, 72)  # a área que a pessoa vê
    fisica = (altura, largura) if giro in (2, 4) else (largura, altura)  # a imagem deitada da placa
    pontos = bytearray()
    for ys in range(fisica[1]):
        for xs in range(fisica[0]):
            # Da imagem da placa para a área de trabalho, como no exemplo DesktopDuplication da MS.
            x, y = {1: (xs, ys), 2: (largura - 1 - ys, xs),
                    3: (largura - 1 - xs, altura - 1 - ys), 4: (ys, altura - 1 - xs)}[giro]
            pontos += solido(visto(x, y, largura, altura))
    tela = screens.Screen("k", ESQUERDA.device, "LG", (-largura, 0, largura, altura), False)
    mesa.monitores = [PRINCIPAL, tela]
    mesa.giro[tela.device] = giro
    mesa.superficie[tela.device] = (*fisica, bytes(pontos))
    captura = dxgi(mesa, tela)
    quadro = captura.read()
    esperado = [visto(x, y, 32, 18) for y in range(18) for x in range(32)]
    assert rgb_de(captura.last_pixels) == esperado
    assert quadro.zones[0][2] == 0 and quadro.zones[0][0] > 0  # esquerda: vermelho e verde
    captura.close()


# --- C8: a escolha é gravada e vale com o Ambilight ligado --------------------------------------


def test_c8_escolha_gravada_com_o_codigo_estavel(tmp_path):
    loja = live.RgbConfigStore(tmp_path / "rgb_config.json")
    config = live.RgbLiveConfig([1], ambilight_monitor=ESQUERDA.key)
    loja.save(config)
    assert json.loads(loja.path.read_text(encoding="utf-8"))["ambilight_monitor"] == ESQUERDA.key
    assert loja.load() == config
    with pytest.raises(ValueError):
        live.RgbLiveConfig(ambilight_monitor=None)


class Luzes:
    def can_restore_default(self):
        return True

    def has_default_snapshot(self):
        return True

    def capture_snapshot_if_needed(self):
        pass


def test_c8_trocar_com_o_ambilight_ligado_passa_a_valer(mesa, tmp_path, monkeypatch):
    monkeypatch.setattr(ajazz_light, "is_present", lambda: False)
    monkeypatch.setattr(ajazz_wireless, "is_present", lambda: False)
    loja = live.RgbConfigStore(tmp_path / "rgb_config.json")
    loja.save(live.RgbLiveConfig(use_openrgb=False, use_ajazz=False))
    cores, chegou = [], {cor: threading.Event() for cor in COR.values()}

    def mostrar(fita, cor, nivel):
        cores.append(cor)
        if cor in chegou:
            chegou[cor].set()

    motor = live.RgbLiveEngine(
        object(), loja, lock_checker=lambda: False, timer_factory=Mock,
        gpu_factory=lambda: Mock(is_available=lambda: False),
        cpu_factory=lambda: Mock(is_available=lambda: False),
        extra_factory=lambda config: Mock(show=mostrar))
    servico = DeskCtrlService(SimpleNamespace(), Luzes(), SimpleNamespace(stop=lambda: None),
                              rgb_live=motor)
    try:
        servico._execute(MenuAction("capture_rgb_snapshot"))
        servico._execute(MenuAction("rgb_mode", "ambilight"))
        assert chegou[(255, 0, 0)].wait(5)
        novo = live.RgbLiveConfig(
            use_openrgb=False, use_ajazz=False, ambilight_monitor=ESQUERDA.key)
        servico._execute(MenuAction("rgb_apply_config", novo))
        assert chegou[(0, 0, 255)].wait(5)
        assert motor.is_running
        assert (servico.state.rgb_mode, servico.state.rgb_off) == ("ambilight", False)
        assert loja.load().ambilight_monitor == ESQUERDA.key
        assert cores[-1] == (0, 0, 255)
    finally:
        motor.stop()
