from pathlib import Path

import pytest

from desk_ctrl.hid_battery import KNOWN_DONGLES, HidCollection, dongle_device_id
from tools import sonda_carga
from tools.sonda_carga import capturar, enumerados, formatar_hex, formatar_secao

AK820 = "AJAZZ AK820 MAX"
X11 = "Attack Shark X11"

SONIX_COL = HidCollection("sonix-ff60", 0x05AC, 0x024F, 0xFF60, 0x0061, 33, 33)
XENTA_COL = HidCollection("xenta-status", 0x1D57, 0xFA60, 0x000A, 0x0000, 5, 0)

SONIX_REPLY = bytes([0x00, 0x20, 0x01, 0x00, 0x16]) + bytes(28)
SONIX_OTHER = bytes([0x00, 0x99, 0x01, 0x00, 0x01]) + bytes(28)
XENTA_FRAME = bytes([0x03, 0x55, 0x40, 0x01, 0x23])
XENTA_OTHER = bytes([0x03, 0x77, 0x00, 0x00, 0x01])
XENTA_CARGA = bytes([0x03, 0x55, 0x40, 0x03, 0x39])
DONGLE_X11 = next(d for d in KNOWN_DONGLES if d.name == X11)


class FakeHandle:
    def __init__(self, replies: list[bytes | None]) -> None:
        self.replies = list(replies)
        self.written: list[bytes] = []
        self.closed = False

    def write(self, data: bytes) -> bool:
        self.written.append(data)
        return True

    def read(self, size: int, timeout_ms: int) -> bytes | None:
        return self.replies.pop(0) if self.replies else None

    def close(self) -> None:
        self.closed = True


class FakeBackend:
    def __init__(self, cols: list[HidCollection], handles: dict[str, FakeHandle]) -> None:
        self.cols = cols
        self.handles = handles

    def collections(self) -> list[HidCollection]:
        return self.cols

    def open(self, path: str) -> FakeHandle | None:
        return self.handles.get(path)


def test_formatar_hex() -> None:
    assert formatar_hex(bytes([0x00, 0x20, 0x0A, 0xFF])) == "00 20 0a ff"
    assert formatar_hex(b"") == ""


def test_captura_os_dois_dongles_com_frames_inteiros() -> None:
    sonix = FakeHandle([SONIX_REPLY] * 5)
    xenta = FakeHandle([XENTA_FRAME] * 5)
    backend = FakeBackend([SONIX_COL, XENTA_COL], {"sonix-ff60": sonix, "xenta-status": xenta})
    result = capturar(backend, amostras=5)
    assert result[AK820] == [SONIX_REPLY] * 5
    assert result[X11] == [XENTA_FRAME] * 5
    assert len(sonix.written) == 5  # um pedido 20 01 por amostra
    assert sonix.written[0][1:3] == bytes([0x20, 0x01])
    assert xenta.written == []  # Xenta só lê
    assert sonix.closed and xenta.closed


def test_guarda_frames_que_nao_passam_no_parse() -> None:
    sonix = FakeHandle([SONIX_OTHER, SONIX_REPLY])
    xenta = FakeHandle([XENTA_OTHER, XENTA_FRAME])
    backend = FakeBackend([SONIX_COL, XENTA_COL], {"sonix-ff60": sonix, "xenta-status": xenta})
    result = capturar(backend, amostras=2)
    assert SONIX_OTHER in result[AK820] and SONIX_REPLY in result[AK820]
    assert result[X11] == [XENTA_OTHER, XENTA_FRAME]


def test_dongle_ausente_fica_com_lista_vazia_e_o_outro_e_capturado() -> None:
    xenta = FakeHandle([XENTA_FRAME] * 3)
    backend = FakeBackend([XENTA_COL], {"xenta-status": xenta})
    result = capturar(backend, amostras=3)
    assert result[AK820] == []
    assert result[X11] == [XENTA_FRAME] * 3


def test_dongle_que_nao_abre_fica_vazio() -> None:
    backend = FakeBackend([SONIX_COL, XENTA_COL], {})
    assert capturar(backend, amostras=2) == {AK820: [], X11: []}


def test_secao_marca_ausente_e_rotula_frames() -> None:
    texto = sonda_carga.formatar_secao("sem cabo", {AK820: [], X11: [XENTA_FRAME, XENTA_OTHER]})
    assert "## sem cabo" in texto
    assert "ausente" in texto
    assert "03 55 40 01 23" in texto
    assert "bateria=35" in texto  # 0x23
    assert "não reconhecido" in texto


def test_cli_acrescenta_secao_em_cada_arquivo_de_prova(tmp_path: Path, monkeypatch) -> None:
    xenta = FakeHandle([XENTA_FRAME] * 10)
    backend = FakeBackend([XENTA_COL], {"xenta-status": xenta})
    monkeypatch.setattr(sonda_carga, "_criar_backend", lambda: backend)
    monkeypatch.setattr(sonda_carga, "PROVAS_DIR", tmp_path)
    assert sonda_carga.main(["--rotulo", "sem cabo"]) == 0
    assert sonda_carga.main(["--rotulo", "com cabo"]) == 0
    ak = (tmp_path / "carga-ak820.md").read_text(encoding="utf-8")
    x11 = (tmp_path / "carga-x11.md").read_text(encoding="utf-8")
    assert "## sem cabo" in ak and "## com cabo" in ak
    assert "ausente" in ak
    assert x11.count("03 55 40 01 23") == 10
    assert "Conclusão:" in ak and "Conclusão:" in x11


class ErroHandle(FakeHandle):
    """Canal que abre, mas falha na leitura."""

    def read(self, size: int, timeout_ms: int) -> bytes | None:
        raise OSError("desconectado")


class ErroAoAbrirBackend(FakeBackend):
    """Backend em que os caminhos sem handle levantam OSError ao abrir."""

    def open(self, path: str) -> FakeHandle | None:
        if path not in self.handles:
            raise OSError("ocupado")
        return self.handles[path]


def canal_x11(instance: str) -> HidCollection:
    """Canal de status de um X11; o caminho é a própria identidade."""
    return HidCollection(instance, 0x1D57, 0xFA60, 0x000A, 0x0000, 5, 0, instance)


def id_x11(instance: str) -> str:
    return dongle_device_id(DONGLE_X11, instance)


def subsecoes(texto: str) -> dict[str, str]:
    """Texto de cada subseção `#### ID`, indexado pelo ID."""
    partes = (p.partition("\n") for p in texto.split("#### ")[1:])
    return {titulo: corpo for titulo, _, corpo in partes}


def test_dois_x11_saem_cada_um_sob_o_seu_id_e_so_o_silencioso_e_mudo() -> None:
    mudo = FakeHandle([])
    ligado = FakeHandle([XENTA_CARGA] * 2)
    cols = [canal_x11("inst-a"), canal_x11("inst-b")]
    backend = FakeBackend(cols, {"inst-a": mudo, "inst-b": ligado})
    frames = capturar(backend, amostras=2)
    assert frames == {AK820: [], id_x11("inst-a"): [], id_x11("inst-b"): [XENTA_CARGA] * 2}

    texto = formatar_secao("com cabo", frames, so=X11, presentes=enumerados(backend))
    assert texto.count("### " + X11) == 1
    por_id = subsecoes(texto)
    assert list(por_id) == sorted([id_x11("inst-a"), id_x11("inst-b")])
    assert "mudo" in por_id[id_x11("inst-a")]
    assert "03 55 40 03 39" not in por_id[id_x11("inst-a")]
    assert por_id[id_x11("inst-b")].count("03 55 40 03 39") == 2
    assert "mudo" not in por_id[id_x11("inst-b")]
    assert "ausente" not in texto
    assert mudo.closed and ligado.closed
    assert mudo.written == ligado.written == []  # Xenta só lê


def test_subsecoes_seguem_a_ordem_dos_ids() -> None:
    assert id_x11("inst-d") < id_x11("inst-a")  # contrária à ordem das identidades
    backend = FakeBackend([canal_x11("inst-a"), canal_x11("inst-d")], {})
    texto = formatar_secao("x", capturar(backend, 1), so=X11, presentes=enumerados(backend))
    assert list(subsecoes(texto)) == [id_x11("inst-d"), id_x11("inst-a")]


def test_oserror_na_leitura_de_um_x11_nao_impede_o_outro() -> None:
    quebrado = ErroHandle([])
    ligado = FakeHandle([XENTA_FRAME])
    cols = [canal_x11("inst-a"), canal_x11("inst-b")]
    backend = FakeBackend(cols, {"inst-a": quebrado, "inst-b": ligado})
    frames = capturar(backend, amostras=1)
    assert frames[id_x11("inst-a")] == []
    assert frames[id_x11("inst-b")] == [XENTA_FRAME]
    assert quebrado.closed and ligado.closed


def test_oserror_ao_abrir_um_x11_nao_impede_o_outro() -> None:
    cols = [canal_x11("inst-a"), canal_x11("inst-b")]
    backend = ErroAoAbrirBackend(cols, {"inst-b": FakeHandle([XENTA_FRAME])})
    frames = capturar(backend, amostras=1)
    assert frames[id_x11("inst-a")] == []
    assert frames[id_x11("inst-b")] == [XENTA_FRAME]


def test_um_x11_sem_identidade_mantem_a_saida_sem_subsecao() -> None:
    backend = FakeBackend([XENTA_COL], {"xenta-status": FakeHandle([XENTA_FRAME])})
    texto = formatar_secao("x", capturar(backend, 1), so=X11, presentes=enumerados(backend))
    corpo = texto.partition("\n\n")[2]
    assert corpo == "### Attack Shark X11\n1. `03 55 40 01 23` (5 bytes) bateria=35\n\n"


def test_frames_aparecem_mesmo_se_a_identidade_muda_entre_captura_e_enumeracao() -> None:
    frames = {AK820: [], X11: [XENTA_FRAME]}
    texto = formatar_secao("x", frames, so=X11, presentes={id_x11("inst-a")})
    assert "03 55 40 01 23" in texto
    assert "mudo" in subsecoes(texto)[id_x11("inst-a")]


def test_cli_com_dois_x11_grava_e_imprime_por_id(tmp_path: Path, monkeypatch, capsys) -> None:
    handles = {"inst-a": FakeHandle([XENTA_FRAME]), "inst-b": FakeHandle([XENTA_CARGA])}
    backend = FakeBackend([canal_x11("inst-a"), canal_x11("inst-b")], handles)
    monkeypatch.setattr(sonda_carga, "_criar_backend", lambda: backend)
    monkeypatch.setattr(sonda_carga, "PROVAS_DIR", tmp_path)
    assert sonda_carga.main(["--rotulo", "com cabo"]) == 0
    por_id = subsecoes((tmp_path / "carga-x11.md").read_text(encoding="utf-8"))
    assert "03 55 40 01 23" in por_id[id_x11("inst-a")]
    assert "03 55 40 03 39" in por_id[id_x11("inst-b")]
    saida = capsys.readouterr().out
    assert f"{X11} {id_x11('inst-a')}: 1 frames" in saida
    assert f"{X11} {id_x11('inst-b')}: 1 frames" in saida
    assert f"{AK820}: 0 frames" in saida


@pytest.mark.parametrize(
    ("bruto", "rotulo"),
    [
        ("03 55 40 01 39", "bateria=57"),
        ("03 55 40 03 39", "bateria=57, carregando"),
        ("03 55 40 03 00", "carregando, nível descartado"),
        ("03 55 40 03 65", "carregando, nível descartado"),  # 101
        ("03 55 40 01 65", "não reconhecido (fora do parse do app)"),
        ("03 55 20 03 00", "não reconhecido (fora do parse do app)"),  # evento comum
        ("03 55 40 03", "não reconhecido (fora do parse do app)"),  # quadro cortado
    ],
)
def test_rotulo_do_x11_segue_o_parse_do_app(bruto: str, rotulo: str) -> None:
    texto = formatar_secao("x", {X11: [bytes.fromhex(bruto)]}, so=X11)
    assert f" bytes) {rotulo}\n" in texto


def test_ajuda_e_docstring_dizem_que_le_todos_os_x11(capsys) -> None:
    with pytest.raises(SystemExit):
        sonda_carga.main(["--help"])
    ajuda = " ".join(capsys.readouterr().out.split())
    assert "todos os dongles X11" in ajuda
    assert "todos os dongles X11" in " ".join((sonda_carga.__doc__ or "").split())
