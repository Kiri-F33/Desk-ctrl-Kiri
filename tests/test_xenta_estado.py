"""Quadro `03 55 TT EE NN` do X11: só TT=0x40 é bateria e EE=3 é "carregando"."""

import pytest

from desk_ctrl import hid_battery
from desk_ctrl.battery import Device
from desk_ctrl.hid_battery import HidCollection, parse_xenta_status, read_hid_devices

COL = HidCollection("x", 0x1D57, 0xFA60, 0x000A, 0x0000, 5, 0)
OUTROS_EVENTOS = (0x10, 0x20, 0x50, 0x60, 0x70, 0x80)


def quadro(tipo: int, estado: int, nivel: int) -> bytes:
    return bytes([0x03, 0x55, tipo, estado, nivel])


class Relogio:
    """Relógio falso em segundos, que só anda quando a leitura "espera"."""

    def __init__(self) -> None:
        self.agora = 100.0

    def __call__(self) -> float:
        return self.agora


class FakeHandle:
    """Cada item é (espera em ms, quadro). Sem itens ou espera maior que o prazo: silêncio."""

    def __init__(
        self,
        itens: list[tuple[int, bytes]],
        relogio: Relogio | None = None,
        repete: bool = False,
    ) -> None:
        self.itens = list(itens)
        self.relogio = relogio or Relogio()
        self.repete = repete
        self.leituras = 0

    def write(self, data: bytes) -> bool:
        raise AssertionError("o X11 só é lido, nunca escrito")

    def read(self, size: int, timeout_ms: int) -> bytes | None:
        assert timeout_ms > 0
        self.leituras += 1
        if not self.itens or self.itens[0][0] >= timeout_ms:
            self.relogio.agora += timeout_ms / 1000
            return None
        espera, dados = self.itens[0] if self.repete else self.itens.pop(0)
        self.relogio.agora += espera / 1000
        return dados

    def close(self) -> None:
        pass


class FakeBackend:
    def __init__(self, cols: list[HidCollection], handles: dict[str, FakeHandle]) -> None:
        self._cols = cols
        self._handles = handles

    def collections(self) -> list[HidCollection]:
        return self._cols

    def open(self, path: str) -> FakeHandle | None:
        return self._handles.get(path)


def nivel(dados: bytes) -> int | None:
    lido = parse_xenta_status(dados)
    return None if lido is None else lido[0]


def ler(*quadros: bytes) -> list[Device]:
    handle = FakeHandle([(1, q) for q in quadros])
    return read_hid_devices(FakeBackend([COL], {"x": handle}))


@pytest.mark.parametrize("tipo", [t for t in range(256) if t != 0x40])
def test_so_o_tipo_0x40_e_bateria(tipo):
    assert nivel(quadro(tipo, 1, 50)) is None
    assert nivel(quadro(tipo, 3, 0)) is None


@pytest.mark.parametrize("estado", [e for e in range(256) if e != 3])
def test_fora_do_estado_3_vale_0_a_100(estado):
    assert nivel(quadro(0x40, estado, 0)) == 0
    assert nivel(quadro(0x40, estado, 100)) == 100
    assert nivel(quadro(0x40, estado, 101)) is None


def test_carregando_vale_1_a_100():
    niveis = [nivel(quadro(0x40, 3, n)) for n in range(256)]
    assert niveis == [None, *range(1, 101), *[None] * 155]


@pytest.mark.parametrize(
    ("estado", "carregando"), [(0, False), (1, False), (2, False), (3, True), (4, False)]
)
def test_so_o_estado_3_marca_carregando(estado, carregando):
    (device,) = ler(quadro(0x40, estado, 100))
    assert (device.level, device.charging) == (100, carregando)


def test_device_carregando_mantem_id_nome_via_e_tipo():
    assert ler(quadro(0x40, 3, 57)) == [
        Device("xenta:FA60", "Attack Shark X11", 57, charging=True, via="2.4 GHz", kind="mouse")
    ]


@pytest.mark.parametrize("tipo", OUTROS_EVENTOS)
def test_evento_do_mouse_nao_vira_bateria_zero(tipo):
    assert ler(quadro(tipo, 1, 0)) == []
    (device,) = ler(quadro(tipo, 3, 0), quadro(0x40, 1, 64))
    assert (device.level, device.charging) == (64, False)


def test_carregando_com_zero_e_ignorado_e_espera_o_proximo():
    assert ler(quadro(0x40, 3, 0)) == []
    (device,) = ler(quadro(0x40, 3, 0), quadro(0x40, 3, 12))
    assert (device.level, device.charging) == (12, True)


def test_muitos_eventos_antes_do_status_nao_perdem_a_leitura():
    (device,) = ler(*[quadro(t, 1, 5) for t in OUTROS_EVENTOS * 20], quadro(0x40, 1, 80))
    assert device.level == 80


def test_dois_dongles_tem_estados_independentes():
    cols = [HidCollection(p, 0x1D57, 0xFA60, 0x000A, 0x0000, 5, 0, f"inst-{p}") for p in ("a", "b")]
    handles = {
        "a": FakeHandle([(1, quadro(0x10, 1, 0)), (1, quadro(0x40, 3, 40))]),
        "b": FakeHandle([(1, quadro(0x40, 2, 90))]),
    }
    devices = read_hid_devices(FakeBackend(cols, handles))
    assert {(d.level, d.charging) for d in devices} == {(40, True), (90, False)}


def test_dongle_mudo_custa_uma_leitura_de_3_s():
    relogio = Relogio()
    handle = FakeHandle([], relogio)
    assert hid_battery._read_xenta(handle, COL, relogio) is None
    assert handle.leituras == 1
    assert relogio.agora - 100.0 == pytest.approx(3.0)


@pytest.mark.parametrize("espera_ms", [8, 700, 2900])
def test_eventos_sem_fim_param_no_tempo_total(espera_ms):
    relogio = Relogio()
    handle = FakeHandle([(espera_ms, quadro(0x10, 1, 0))], relogio, repete=True)
    assert hid_battery._read_xenta(handle, COL, relogio) is None
    assert relogio.agora - 100.0 <= 9.0 + 1e-6


def test_leitura_que_volta_depois_do_prazo_nao_pede_outra():
    relogio = Relogio()
    handle = FakeHandle([(1, quadro(0x10, 1, 0)), (1, quadro(0x40, 1, 50))], relogio)
    le = handle.read

    def demorada(size: int, timeout_ms: int) -> bytes | None:
        relogio.agora += 60  # o PC suspendeu no meio da leitura
        return le(size, timeout_ms)

    handle.read = demorada
    assert hid_battery._read_xenta(handle, COL, relogio) is None
    assert handle.leituras == 1  # tempo negativo viraria espera de 49 dias no Windows


def test_enxurrada_com_relogio_parado_para_no_limite_de_quadros():
    relogio = Relogio()
    handle = FakeHandle([(0, quadro(0x10, 1, 0))], relogio, repete=True)
    assert hid_battery._read_xenta(handle, COL, relogio) is None
    assert handle.leituras == hid_battery.XENTA_MAX_FRAMES


def test_status_tardio_dentro_do_tempo_total_e_lido():
    relogio = Relogio()
    itens = [(1000, quadro(0x20, 1, 0))] * 8 + [(500, quadro(0x40, 1, 33))]
    assert hid_battery._read_xenta(FakeHandle(itens, relogio), COL, relogio) == (33, False)
