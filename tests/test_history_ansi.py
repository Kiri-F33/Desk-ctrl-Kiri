from datetime import datetime
from pathlib import Path

import pytest

from desk_ctrl.history import HEADER, HistoryStore

NOW = datetime(2026, 11, 29, 20, 0, 0)
BOM = b"\xef\xbb\xbf"


@pytest.fixture
def store(tmp_path: Path) -> HistoryStore:
    return HistoryStore(tmp_path / "historico.csv")


def _head() -> bytes:
    return ",".join(HEADER).encode("utf-8") + b"\r\n"


def test_arquivo_ausente_devolve_lista_vazia(store):
    assert not store.path.exists()
    assert store.read() == []


def test_linha_em_cp1252_e_preservada_com_crlf_sem_perder_nenhuma(store):
    store.path.write_bytes(
        _head()
        + b"2026-11-29T19:00:00,A,Teclado \xe9,55,0\r\n"
        + b"2026-11-29T19:10:00,B,Mouse,40,1\r\n"
        + b"2026-11-29T19:20:00,C,Caf\xe9 \xe9 bom,30,0\r\n"
    )
    rows = store.read()
    assert [(r.device_id, r.name, r.level) for r in rows] == [
        ("A", "Teclado é", 55),
        ("B", "Mouse", 40),
        ("C", "Café é bom", 30),
    ]


def test_arquivo_misto_preserva_linhas_utf8_e_cp1252(store):
    store.path.write_bytes(
        _head()
        + "2026-11-29T19:00:00,A,Fone ação,20,0\r\n".encode()
        + b"2026-11-29T19:10:00,B,Teclado \xe9,55,0\r\n"
        + "2026-11-29T19:20:00,C,Mouse ç,30,0\r\n".encode()
    )
    assert [(r.device_id, r.name) for r in store.read()] == [
        ("A", "Fone ação"),
        ("B", "Teclado é"),
        ("C", "Mouse ç"),
    ]


def test_campo_entre_aspas_com_quebra_de_linha_em_cp1252_continua_valendo(store):
    store.path.write_bytes(
        _head()
        + b'2026-11-29T19:00:00,A,"Teclado \xe9\r\nespecial",55,0\r\n'
        + b"2026-11-29T19:10:00,B,Mouse,40,0\r\n"
    )
    assert [(r.device_id, r.name) for r in store.read()] == [
        ("A", "Teclado é\r\nespecial"),
        ("B", "Mouse"),
    ]


@pytest.mark.parametrize("byte", [b"\x81", b"\x8d", b"\x8f", b"\x90", b"\x9d"])
def test_byte_sem_mapeamento_em_cp1252_vira_substituto_so_naquele_caractere(store, byte):
    store.path.write_bytes(
        _head()
        + b"2026-11-29T19:00:00,A,Teclado \xe9 "
        + byte
        + b"x,55,0\r\n"
        + b"2026-11-29T19:10:00,B,Mouse,40,0\r\n"
    )
    assert [(r.device_id, r.name, r.level) for r in store.read()] == [
        ("A", "Teclado é �x", 55),
        ("B", "Mouse", 40),
    ]


def test_bom_no_inicio_e_removido_antes_de_decodificar(store):
    store.path.write_bytes(BOM + b"2026-11-29T19:00:00,A,Teclado \xe9,55,0\r\n")
    assert [(r.device_id, r.name) for r in store.read()] == [("A", "Teclado é")]


def test_prune_regrava_utf8_valido_sem_substituto_quando_origem_era_cp1252(store):
    store.path.write_bytes(
        _head()
        + b"2026-09-01T10:00:00,A,Velho,10,0\r\n"  # mais de 30 dias antes: sai na poda
        + b"2026-11-29T19:00:00,B,Teclado \xe9,55,0\r\n"
    )
    assert store.prune(NOW, days=30) == 1
    raw = store.path.read_bytes()
    assert raw.startswith(BOM)
    text = raw.decode("utf-8-sig")  # estrito: levanta erro se não for UTF-8 válido
    assert "Teclado é" in text
    assert "�" not in text
    assert [s.name for s in store.read()] == ["Teclado é"]
