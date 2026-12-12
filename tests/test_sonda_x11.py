from pathlib import Path

import pytest

from desk_ctrl.hid_battery import HidCollection
from tools.sonda_x11 import coletar, formatar, main

PORTA_A = r"USB\VID_1D57&PID_FA60\AAA"
PORTA_B = r"USB\VID_1D57&PID_FA60\BBB"

XENTA_A = HidCollection("xa", 0x1D57, 0xFA60, 0x000A, 0, 5, 0, "SERIALA")
FEAT_A = HidCollection("fa", 0x1D57, 0xFA60, 0xFF01, 1, 0, 0, "SERIALA")
XENTA_B = HidCollection("xb", 0x1D57, 0xFA60, 0x000A, 0, 5, 0, "PORTAB")
AK = HidCollection("ak", 0x05AC, 0x024F, 0xFF60, 0x61, 33, 33, "X")
FRAME = bytes([0x03, 0x55, 0x40, 0x01, 0x23])


class FakeHandle:
    def __init__(self, frames: list[bytes]) -> None:
        self.frames = list(frames)
        self.writes: list[bytes] = []
        self.closed = 0

    def write(self, data: bytes) -> bool:
        self.writes.append(data)
        return True

    def read(self, size: int, timeout_ms: int) -> bytes | None:
        return self.frames.pop(0) if self.frames else None

    def close(self) -> None:
        self.closed += 1


class FakeSonda:
    def __init__(self) -> None:
        self.cols = [XENTA_A, FEAT_A, XENTA_B, AK]
        self.handles = {"xa": FakeHandle([FRAME] * 8), "xb": FakeHandle([FRAME])}
        self.set_calls = 0

    def collections(self) -> list[HidCollection]:
        return self.cols

    def open(self, path: str) -> FakeHandle | None:
        return self.handles.get(path)

    def port_identity(self, path: str) -> str:
        return {"xa": PORTA_A, "fa": PORTA_A, "xb": PORTA_B}[path]

    def read_string(self, path: str, which: str) -> str:
        return "SERIALA" if which == "serial" else ""

    def feature_length(self, path: str) -> int:
        return 8 if path == "fa" else 0

    def read_feature(self, path: str, length: int) -> bytes | None:
        return bytes(length)


def test_coleta_agrupa_por_porta_e_ignora_outros_dongles() -> None:
    dongles = coletar(FakeSonda())
    assert [d.porta for d in dongles] == [PORTA_A, PORTA_B]
    assert [len(d.colecoes) for d in dongles] == [2, 1]
    assert dongles[0].identidade == "SERIALA"
    assert dongles[0].device_id.startswith("xenta:FA60@")
    assert dongles[0].device_id != dongles[1].device_id


def test_no_maximo_cinco_frames_e_nenhuma_escrita() -> None:
    sonda = FakeSonda()
    dongles = coletar(sonda, amostras=50)
    assert len(dongles[0].colecoes[0].frames) == 5
    assert len(dongles[1].colecoes[0].frames) == 1
    assert all(h.writes == [] for h in sonda.handles.values())


def test_feature_so_onde_existe() -> None:
    dongles = coletar(FakeSonda())
    assert dongles[0].colecoes[0].feature is None
    assert dongles[0].colecoes[1].feature == bytes(8)


def test_formatar_mostra_identidades_e_frames() -> None:
    texto = formatar(coletar(FakeSonda()), "teste")
    assert PORTA_A in texto
    assert "`SERIALA`" in texto
    assert "03 55 40 01 23" in texto
    assert "Dongles X11 presentes: 2" in texto


def test_sem_dongle() -> None:
    sonda = FakeSonda()
    sonda.cols = [AK]
    assert coletar(sonda) == []
    assert "presentes: 0" in formatar([], "vazio")


def test_handle_e_sempre_fechado() -> None:
    sonda = FakeSonda()
    coletar(sonda)
    assert [h.closed for h in sonda.handles.values()] == [1, 1]


def test_canal_ocupado_sai_como_sem_frames_e_nao_impede_o_outro() -> None:
    sonda = FakeSonda()
    del sonda.handles["xa"]  # open devolve None
    dongles = coletar(sonda)
    assert dongles[0].colecoes[0].frames == []
    assert dongles[1].colecoes[0].frames == [FRAME]
    assert "mudo ou ocupado" in formatar(dongles, "teste")


def test_erro_do_windows_na_enumeracao_vira_lista_vazia(monkeypatch: pytest.MonkeyPatch) -> None:
    sonda = FakeSonda()

    def falha() -> list[HidCollection]:
        raise OSError("sem acesso")

    monkeypatch.setattr(sonda, "collections", falha)
    assert coletar(sonda) == []


def test_main_mostra_e_acrescenta_no_arquivo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("tools.sonda_x11.WinHidBackend", FakeSonda)
    saida = tmp_path / "nova" / "prova.md"
    assert main(["--rotulo", "primeira", "--saida", str(saida)]) == 0
    assert main(["--rotulo", "segunda", "--saida", str(saida)]) == 0
    texto = saida.read_text(encoding="utf-8")
    assert texto.index("## primeira (") < texto.index("## segunda (")
    assert capsys.readouterr().out.count("Dongles X11 presentes: 2") == 2


def test_main_sem_saida_so_mostra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("tools.sonda_x11.WinHidBackend", FakeSonda)
    monkeypatch.chdir(tmp_path)
    assert main([]) == 0
    assert "## Captura (" in capsys.readouterr().out
    assert list(tmp_path.iterdir()) == []
