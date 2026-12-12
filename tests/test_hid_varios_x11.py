import hashlib
import itertools

from desk_ctrl.battery import Device
from desk_ctrl.hid_battery import (
    KNOWN_DONGLES,
    VIA_DONGLE,
    HidCollection,
    dongle_device_id,
    read_hid_devices,
)

X11 = next(d for d in KNOWN_DONGLES if d.protocol == "xenta")
AK820 = next(d for d in KNOWN_DONGLES if d.protocol == "sonix")

# A ordem dos IDs (inst-d, inst-a) é contrária à das identidades e à dos caminhos (a, d).
PRIMEIRO, SEGUNDO = "inst-d", "inst-a"
CANAIS = {"inst-a": "a", "inst-d": "d"}
NIVEIS = {"inst-a": 35, "inst-d": 16}


def frame(level: int) -> bytes:
    """Frame de status Xenta `03 55 40 01 NN`, com a bateria em NN."""
    return bytes([0x03, 0x55, 0x40, 0x01, level])


def colunas_x11(instance: str, canal: str) -> list[HidCollection]:
    """Mouse e canal de status Xenta de um mesmo dongle, com a mesma identidade."""
    return [
        HidCollection(f"{canal}-mouse", 0x1D57, 0xFA60, 0x0001, 0x0002, 8, 0, instance),
        HidCollection(canal, 0x1D57, 0xFA60, 0x000A, 0x0000, 5, 0, instance),
    ]


def handles_x11() -> dict[str, "FakeHandle"]:
    return {canal: FakeHandle([frame(NIVEIS[inst])]) for inst, canal in CANAIS.items()}


def colunas_dos_dois() -> list[HidCollection]:
    """Coleções dos dois dongles, na ordem dos caminhos."""
    return [col for inst, canal in CANAIS.items() for col in colunas_x11(inst, canal)]


def _id(instance: str) -> str:
    return dongle_device_id(X11, instance)


def esperado_x11() -> list[Device]:
    """Os dois dongles: o 1º pela ordem dos IDs fica sem número, o 2º vira "(2)"."""
    return [
        Device(
            id=_id(PRIMEIRO),
            name="Attack Shark X11",
            level=NIVEIS[PRIMEIRO],
            via=VIA_DONGLE,
            kind="mouse",
        ),
        Device(
            id=_id(SEGUNDO),
            name="Attack Shark X11 (2)",
            level=NIVEIS[SEGUNDO],
            via=VIA_DONGLE,
            kind="mouse",
        ),
    ]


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
        self.opened: list[str] = []

    def collections(self) -> list[HidCollection]:
        return self._collections

    def open(self, path: str) -> FakeHandle | None:
        self.opened.append(path)
        return self.handles.get(path)


class FalhaBackend(FakeBackend):
    """Backend em que os caminhos de `ocupados` levantam OSError ao abrir."""

    def __init__(
        self,
        collections: list[HidCollection],
        handles: dict[str, FakeHandle],
        ocupados: set[str],
    ) -> None:
        super().__init__(collections, handles)
        self.ocupados = ocupados

    def open(self, path: str) -> FakeHandle | None:
        if path in self.ocupados:
            raise OSError("ocupado")
        return super().open(path)


def test_id_sem_identidade_e_o_legado():
    assert dongle_device_id(X11, "") == "xenta:FA60"
    assert dongle_device_id(AK820, "") == "sonix:05AC:024F"


def test_id_com_identidade_usa_hash_do_nome_em_maiusculas():
    digest = hashlib.sha1("abc-123".upper().encode()).hexdigest()[:8].upper()
    assert dongle_device_id(X11, "abc-123") == f"xenta:FA60@{digest}"
    assert dongle_device_id(X11, "ABC-123") == dongle_device_id(X11, "abc-123")


def test_dois_dongles_x11_viram_dois_devices_com_nomes_e_ids_distintos():
    backend = FakeBackend(colunas_dos_dois(), handles_x11())

    # as ordens são contrárias: só a dos IDs dá o resultado esperado
    assert _id(PRIMEIRO) < _id(SEGUNDO)
    assert PRIMEIRO > SEGUNDO
    assert CANAIS[PRIMEIRO] > CANAIS[SEGUNDO]
    assert read_hid_devices(backend) == esperado_x11()


def test_tres_dongles_numerados_pela_ordem_dos_ids():
    por_id = ["inst-a", "inst-c", "inst-b"]  # nem a ordem das identidades nem a inversa
    assert sorted(por_id, key=_id) == por_id
    canais = {"inst-a": "a", "inst-b": "b", "inst-c": "c"}
    colunas = [col for inst, canal in canais.items() for col in colunas_x11(inst, canal)]
    handles = {canal: FakeHandle([frame(50)]) for canal in canais.values()}

    devices = read_hid_devices(FakeBackend(colunas, handles))
    nomes = ["Attack Shark X11", "Attack Shark X11 (2)", "Attack Shark X11 (3)"]
    assert [(d.id, d.name) for d in devices] == list(
        zip([_id(inst) for inst in por_id], nomes, strict=True)
    )


def test_dongle_mudo_nao_impede_o_outro_e_nao_perde_o_numero():
    handles = handles_x11()
    handles[CANAIS[PRIMEIRO]] = FakeHandle([])  # mudo: nenhum frame
    backend = FakeBackend(colunas_dos_dois(), handles)

    assert read_hid_devices(backend) == [d for d in esperado_x11() if d.id == _id(SEGUNDO)]


def test_dongle_com_oserror_nao_impede_o_outro():
    backend = FalhaBackend(colunas_dos_dois(), handles_x11(), ocupados={CANAIS[PRIMEIRO]})

    assert read_hid_devices(backend) == [d for d in esperado_x11() if d.id == _id(SEGUNDO)]


def test_id_e_nome_nao_dependem_da_ordem_das_colecoes():
    for ordem in itertools.permutations(colunas_dos_dois()):
        backend = FakeBackend(list(ordem), handles_x11())
        assert read_hid_devices(backend) == esperado_x11()


def test_grupo_com_identidade_sem_canal_xenta_e_ignorado():
    sem_canal = [HidCollection("sem-canal", 0x1D57, 0xFA60, 0x0001, 0x0002, 8, 0, PRIMEIRO)]
    backend = FakeBackend(sem_canal + colunas_x11(SEGUNDO, CANAIS[SEGUNDO]), handles_x11())

    # o grupo sem canal não é enumerado, então SEGUNDO é o 1º e não ganha "(2)"
    assert read_hid_devices(backend) == [
        Device(
            id=_id(SEGUNDO),
            name="Attack Shark X11",
            level=NIVEIS[SEGUNDO],
            via=VIA_DONGLE,
            kind="mouse",
        )
    ]
    assert backend.opened == [CANAIS[SEGUNDO]]


def test_dois_dongles_sem_identidade_leem_um_so():
    cols = [
        HidCollection("p1", 0x1D57, 0xFA60, 0x000A, 0x0000, 5, 0),
        HidCollection("p2", 0x1D57, 0xFA60, 0x000A, 0x0000, 5, 0),
    ]
    second = FakeHandle([frame(20)])
    backend = FakeBackend(cols, {"p1": FakeHandle([frame(35)]), "p2": second})

    assert read_hid_devices(backend) == [
        Device(id="xenta:FA60", name="Attack Shark X11", level=35, via=VIA_DONGLE, kind="mouse")
    ]
    assert backend.opened == ["p1"]
    assert len(second.replies) == 1


def test_grupo_legado_ignorado_quando_ha_identidade():
    legado = [HidCollection("legado", 0x1D57, 0xFA60, 0x000A, 0x0000, 5, 0)]
    handles = {"legado": FakeHandle([frame(50)]), "a": FakeHandle([frame(35)])}
    backend = FakeBackend(legado + colunas_x11("inst-a", "a"), handles)

    assert read_hid_devices(backend) == [
        Device(id=_id("inst-a"), name="Attack Shark X11", level=35, via=VIA_DONGLE, kind="mouse")
    ]
    assert backend.opened == ["a"]
