"""C9: carga na leitura HID, pelos frames reais das capturas (tools/provas/carga-*.md).

Sem cabo, `charging` fica False; com cabo, nas capturas de 01/12, o dongle ficou mudo e o
aparelho sai da lista (dormindo). O estado 3 ("carregando") do X11: tests/test_xenta_estado.py.
"""

from desk_ctrl.battery import Device
from desk_ctrl.hid_battery import (
    VIA_DONGLE,
    HidCollection,
    build_sonix_query,
    read_hid_devices,
)

SONIX_PATH = "sonix-ff60"
XENTA_PATH = "xenta-status"

# Coleções reais (VID, PID, página de uso, uso, entrada, saída) vistas no PC do usuário.
COLLECTIONS = [
    HidCollection("sonix-kbd", 0x05AC, 0x024F, 0x0001, 0x0006, 9, 2),
    HidCollection("sonix-ff60-65", 0x05AC, 0x024F, 0xFF60, 0x0061, 65, 65),
    HidCollection(SONIX_PATH, 0x05AC, 0x024F, 0xFF60, 0x0061, 33, 33),
    HidCollection("xenta-mouse", 0x1D57, 0xFA60, 0x0001, 0x0002, 8, 0),
    HidCollection(XENTA_PATH, 0x1D57, 0xFA60, 0x000A, 0x0000, 5, 0),
]

# Frames "sem cabo" copiados de tools/provas/carga-ak820.md e carga-x11.md.
# AK820: resposta de 33 bytes `00 20 01 00 2b`, zeros, último byte `4c` (bateria 43).
AK820_SEM_CABO = bytes([0x00, 0x20, 0x01, 0x00, 0x2B]) + bytes(27) + bytes([0x4C])
# X11: frame de status `03 55 40 01 64` (bateria 100).
X11_SEM_CABO = bytes([0x03, 0x55, 0x40, 0x01, 0x64])


class FakeHandle:
    def __init__(self, replies: list[bytes | None], accept_write: bool = True) -> None:
        self.replies = list(replies)
        self.accept_write = accept_write
        self.written: list[bytes] = []
        self.closed = False

    def write(self, data: bytes) -> bool:
        self.written.append(data)
        return self.accept_write

    def read(self, size: int, timeout_ms: int) -> bytes | None:
        return self.replies.pop(0) if self.replies else None

    def close(self) -> None:
        self.closed = True


class FakeBackend:
    def __init__(self, collections: list[HidCollection], handles: dict[str, FakeHandle]) -> None:
        self._collections = collections
        self.handles = handles

    def collections(self) -> list[HidCollection]:
        return self._collections

    def open(self, path: str) -> FakeHandle | None:
        return self.handles.get(path)


def test_frames_reais_sem_cabo_dao_nivel_e_charging_false():
    assert len(AK820_SEM_CABO) == 33
    sonix = FakeHandle([AK820_SEM_CABO])
    xenta = FakeHandle([X11_SEM_CABO])
    backend = FakeBackend(COLLECTIONS, {SONIX_PATH: sonix, XENTA_PATH: xenta})

    devices = read_hid_devices(backend)

    assert devices == [
        Device(
            id="sonix:05AC:024F",
            name="AJAZZ AK820 MAX",
            level=43,
            via=VIA_DONGLE,
            kind="keyboard",
        ),
        Device(id="xenta:FA60", name="Attack Shark X11", level=100, via=VIA_DONGLE, kind="mouse"),
    ]
    assert [d.charging for d in devices] == [False, False]
    assert sonix.written == [build_sonix_query(33)]


def test_com_cabo_dongles_mudos_ficam_de_fora_sem_charging():
    # Com cabo: o write é aceito, mas nenhum frame chega; o backend real devolve None no timeout.
    sonix = FakeHandle([])
    xenta = FakeHandle([])
    backend = FakeBackend(COLLECTIONS, {SONIX_PATH: sonix, XENTA_PATH: xenta})

    devices = read_hid_devices(backend)

    assert sonix.written == [build_sonix_query(33)]
    assert devices == []
    assert not any(d.charging for d in devices)
