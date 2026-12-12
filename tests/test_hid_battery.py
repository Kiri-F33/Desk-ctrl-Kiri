from desk_ctrl.battery import Device
from desk_ctrl.hid_battery import (
    KNOWN_DONGLES,
    VIA_DONGLE,
    HidCollection,
    build_sonix_query,
    device_key,
    parse_sonix_reply,
    parse_xenta_status,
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

SONIX_REPLY = bytes([0x00, 0x20, 0x01, 0x00, 0x16]) + bytes(28)
XENTA_FRAME = bytes([0x03, 0x55, 0x40, 0x01, 0x23])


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


def test_build_sonix_query():
    query = build_sonix_query()
    assert len(query) == 33
    assert query[:3] == bytes([0x00, 0x20, 0x01])
    assert query[3:32] == bytes(29)
    assert query[32] == 0x21


def test_parse_sonix_reply():
    assert parse_sonix_reply(SONIX_REPLY) == 22
    assert parse_sonix_reply(bytes([0x00, 0x20, 0x01, 0x00, 0x00])) is None  # zero = inválido
    assert parse_sonix_reply(bytes([0x00, 0x20, 0x01, 0x00, 0xFF])) is None
    assert parse_sonix_reply(bytes([0x00, 0x20, 0x02, 0x00, 0x16])) is None
    assert parse_sonix_reply(bytes([0x00, 0x20, 0x01])) is None


def test_parse_xenta_status():
    assert parse_xenta_status(XENTA_FRAME) == (35, False)
    assert parse_xenta_status(bytes([0x03, 0x55, 0x40, 0x01, 0x00])) == (0, False)
    assert parse_xenta_status(bytes([0x03, 0x55, 0x40, 0x01, 0x65])) is None
    assert parse_xenta_status(bytes([0x02, 0x55, 0x40, 0x01, 0x23])) is None
    assert parse_xenta_status(bytes([0x03, 0x55])) is None


def test_device_key_igual_ao_app_original():
    assert [device_key(d) for d in KNOWN_DONGLES] == ["sonix:05AC:024F", "xenta:FA60"]


def test_read_hid_devices_le_teclado_e_mouse():
    sonix = FakeHandle([bytes(33), SONIX_REPLY])  # primeiro um report qualquer, depois a resposta
    xenta = FakeHandle([XENTA_FRAME])
    backend = FakeBackend(COLLECTIONS, {SONIX_PATH: sonix, XENTA_PATH: xenta})

    assert read_hid_devices(backend) == [
        Device(
            id="sonix:05AC:024F", name="AJAZZ AK820 MAX", level=22, via=VIA_DONGLE, kind="keyboard"
        ),
        Device(id="xenta:FA60", name="Attack Shark X11", level=35, via=VIA_DONGLE, kind="mouse"),
    ]
    assert sonix.written == [build_sonix_query(33)]
    assert sonix.closed and xenta.closed


def test_read_hid_devices_dongle_ausente_ou_mudo():
    xenta = FakeHandle([None])  # mouse dormindo: nenhum frame
    backend = FakeBackend([c for c in COLLECTIONS if c.vid == 0x1D57], {XENTA_PATH: xenta})
    assert read_hid_devices(backend) == []
    assert xenta.closed


def test_read_hid_devices_sonix_escrita_recusada():
    sonix = FakeHandle([SONIX_REPLY], accept_write=False)
    backend = FakeBackend(COLLECTIONS, {SONIX_PATH: sonix})
    assert read_hid_devices(backend) == []


def test_read_hid_devices_nao_abre_e_erro_de_os():
    class Broken(FakeBackend):
        def open(self, path: str) -> FakeHandle | None:
            raise OSError("ocupado")

    assert read_hid_devices(FakeBackend(COLLECTIONS, {})) == []
    assert read_hid_devices(Broken(COLLECTIONS, {})) == []
