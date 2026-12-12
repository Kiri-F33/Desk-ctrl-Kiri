from dataclasses import replace
from pathlib import Path

from desk_ctrl.hid_battery import KNOWN_DONGLES, HidCollection, dongle_device_id
from tools import sonda_carga

AK820 = "AJAZZ AK820 MAX"
X11 = "Attack Shark X11"
DONGLE_X11 = next(d for d in KNOWN_DONGLES if d.name == X11)

SONIX_COL = HidCollection("sonix-ff60", 0x05AC, 0x024F, 0xFF60, 0x0061, 33, 33)
XENTA_COL = HidCollection("xenta-status", 0x1D57, 0xFA60, 0x000A, 0x0000, 5, 0)


class MuteHandle:
    def write(self, data: bytes) -> bool:
        return True

    def read(self, size: int, timeout_ms: int) -> bytes | None:
        return None

    def close(self) -> None:
        pass


class FakeBackend:
    def __init__(self, cols: list[HidCollection], handles: dict[str, MuteHandle]) -> None:
        self.cols = cols
        self.handles = handles

    def collections(self) -> list[HidCollection]:
        return self.cols

    def open(self, path: str) -> MuteHandle | None:
        return self.handles.get(path)


def test_secao_distingue_mudo_de_ausente() -> None:
    texto = sonda_carga.formatar_secao("com cabo", {AK820: [], X11: []}, presentes={AK820})
    ak, x11 = texto.split("### " + X11)
    assert "mudo" in ak and "ausente" not in ak
    assert "ausente" in x11 and "mudo" not in x11


def test_enumerados_lista_dongles_com_canal_mesmo_sem_abrir() -> None:
    assert sonda_carga.enumerados(FakeBackend([SONIX_COL], {})) == {AK820}
    assert sonda_carga.enumerados(FakeBackend([], {})) == set()


def test_cli_marca_mudo_so_quem_esta_enumerado(tmp_path: Path, monkeypatch) -> None:
    backend = FakeBackend([SONIX_COL], {"sonix-ff60": MuteHandle()})
    monkeypatch.setattr(sonda_carga, "_criar_backend", lambda: backend)
    monkeypatch.setattr(sonda_carga, "PROVAS_DIR", tmp_path)
    assert sonda_carga.main(["--rotulo", "com cabo"]) == 0
    ak = (tmp_path / "carga-ak820.md").read_text(encoding="utf-8")
    x11 = (tmp_path / "carga-x11.md").read_text(encoding="utf-8")
    assert "mudo: dongle enumerado" in ak
    assert "ausente" in x11 and "mudo: dongle" not in x11


def test_enumerados_lista_cada_x11_pelo_id() -> None:
    cols = [replace(XENTA_COL, path=i, instance=i) for i in ("inst-a", "inst-b")]
    backend = FakeBackend([SONIX_COL, *cols], {})
    ids = {dongle_device_id(DONGLE_X11, i) for i in ("inst-a", "inst-b")}
    assert len(ids) == 2
    assert sonda_carga.enumerados(backend) == {AK820} | ids


def test_mudo_e_ausente_valem_por_dongle_x11() -> None:
    id_a, id_b = (dongle_device_id(DONGLE_X11, i) for i in ("inst-a", "inst-b"))
    frames = {AK820: [], id_a: [], id_b: []}
    texto = sonda_carga.formatar_secao("com cabo", frames, so=X11, presentes={id_b})
    partes = {p.partition("\n")[0]: p for p in texto.split("#### ")[1:]}
    assert "ausente" in partes[id_a] and "mudo" not in partes[id_a]
    assert "mudo" in partes[id_b] and "ausente" not in partes[id_b]
