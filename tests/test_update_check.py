"""Aviso de versão nova: compara versões, consulta no máximo uma vez por dia e nunca levanta."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from desk_ctrl import update_check as uc
from desk_ctrl.identity import LATEST_RELEASE_URL, RELEASES_URL


@pytest.mark.parametrize(
    ("text", "version"),
    [("v0.1.6", (0, 1, 6)), ("0.2", (0, 2)), (" v1.0.0 ", (1, 0, 0)), ("1.2.3.4", (1, 2, 3, 4))],
)
def test_versao_so_de_numeros(text: str, version: tuple[int, ...]) -> None:
    assert uc.parse_version(text) == version


@pytest.mark.parametrize(
    "text", ["", "v", "1", "0.1.6-beta", "latest", "1.2.x", None, 16, "v1.2.3.4.5"]
)
def test_o_que_nao_e_versao(text: object) -> None:
    assert uc.parse_version(text) is None


@pytest.mark.parametrize(
    ("latest", "current", "newer"),
    [
        ("0.1.6", "0.1.5", True),
        ("v0.2", "0.1.5", True),
        ("0.1.10", "0.1.9", True),  # número, não texto
        ("0.1.5", "0.1.5", False),
        ("0.1.5.0", "0.1.5", False),
        ("0.1.4", "0.1.5", False),
        ("0.1.6-beta", "0.1.5", False),
        (None, "0.1.5", False),
    ],
)
def test_so_avisa_de_versao_maior(latest: object, current: str, newer: bool) -> None:
    assert uc.is_newer(latest, current) is newer


def test_versao_vem_do_endereco_da_pagina() -> None:
    assert uc.version_from_url(f"{RELEASES_URL}/tag/v0.1.6") == "0.1.6"


@pytest.mark.parametrize(
    "url",
    [
        RELEASES_URL,  # sem nenhuma versão publicada, o GitHub manda para a lista
        "https://github.com/outro/projeto/releases/tag/v9.9.9",
        f"{RELEASES_URL}/tag/v0.1.6/../../x",
        f"{RELEASES_URL}/tag/nightly",
        None,
    ],
)
def test_endereco_que_nao_e_de_uma_versao_daqui(url: object) -> None:
    assert uc.version_from_url(url) is None


class _Resposta:
    def __init__(self, url: str) -> None:
        self.url = url

    def __enter__(self) -> _Resposta:
        return self

    def __exit__(self, *_args) -> None:
        return None


def test_a_consulta_so_pede_o_cabecalho_e_le_o_endereco_final() -> None:
    pedidos = []

    def opener(request, timeout):
        pedidos.append((request.full_url, request.get_method(), timeout))
        return _Resposta(f"{RELEASES_URL}/tag/v0.2.0")

    assert uc.fetch_latest(opener) == "0.2.0"
    assert pedidos == [(LATEST_RELEASE_URL, "HEAD", uc.TIMEOUT_S)]


def test_so_segue_redirecionamento_para_o_github() -> None:
    import urllib.error
    import urllib.request

    handler = uc._OnlyGitHub()
    pedido = urllib.request.Request(LATEST_RELEASE_URL, method="HEAD")
    novo = handler.redirect_request(
        pedido, None, 302, "Found", {}, f"{RELEASES_URL}/tag/v0.2.0"
    )
    assert novo.full_url == f"{RELEASES_URL}/tag/v0.2.0"
    for fora in ("http://github.com/x", "https://github.com.exemplo.com/x", "file:///c:/x"):
        with pytest.raises(urllib.error.HTTPError):
            handler.redirect_request(pedido, None, 302, "Found", {}, fora)


def test_sem_internet_a_consulta_devolve_none() -> None:
    def opener(request, timeout):
        raise OSError("sem rede")

    assert uc.fetch_latest(opener) is None


def _check(tmp_path: Path, respostas: list, relogio: list[float], current: str = "0.1.5"):
    def fetch():
        return respostas.pop(0)

    return uc.UpdateCheck(tmp_path / uc.STATE_NAME, fetch, lambda: relogio[0], current)


def test_acha_a_versao_nova_e_guarda_para_a_proxima_abertura(tmp_path: Path) -> None:
    relogio = [1000.0]
    check = _check(tmp_path, ["0.1.6"], relogio)
    assert check.available() is None
    assert check.check() == "0.1.6"
    again = _check(tmp_path, [], relogio)  # outra abertura: nem consulta
    assert again.available() == "0.1.6" and not again.due()


def test_consulta_no_maximo_uma_vez_por_dia(tmp_path: Path) -> None:
    relogio = [1000.0]
    respostas = ["0.1.5", "0.1.6"]
    check = _check(tmp_path, respostas, relogio)
    assert check.check() is None
    relogio[0] += uc.CHECK_EVERY_S - 1
    assert check.check() is None and respostas == ["0.1.6"]
    relogio[0] += 1
    assert check.check() == "0.1.6"


def test_consulta_que_falha_espera_o_dia_seguinte_e_nao_apaga_o_que_sabia(tmp_path: Path) -> None:
    relogio = [1000.0]
    check = _check(tmp_path, ["0.1.6", None], relogio)
    check.check()
    relogio[0] += uc.CHECK_EVERY_S
    assert check.check() == "0.1.6"
    assert not check.due()


def test_depois_de_atualizar_o_aviso_some(tmp_path: Path) -> None:
    relogio = [1000.0]
    _check(tmp_path, ["0.1.6"], relogio).check()
    assert _check(tmp_path, [], relogio, current="0.1.6").available() is None


def test_relogio_que_voltou_no_tempo_nao_trava_a_consulta(tmp_path: Path) -> None:
    relogio = [1000.0]
    check = _check(tmp_path, ["0.1.5", "0.1.6"], relogio)
    check.check()
    relogio[0] = 10.0
    assert check.due() and check.check() == "0.1.6"


def test_o_aviso_do_windows_sai_uma_vez_por_versao(tmp_path: Path) -> None:
    relogio = [1000.0]
    check = _check(tmp_path, ["0.1.6", "0.1.7"], relogio)
    assert check.should_notify() is None  # nada novo ainda
    check.check()
    assert check.should_notify() == "0.1.6"
    assert check.should_notify() is None
    assert _check(tmp_path, [], relogio).should_notify() is None  # nem na abertura seguinte
    relogio[0] += uc.CHECK_EVERY_S
    check.check()
    assert check.should_notify() == "0.1.7"


@pytest.mark.parametrize(
    "conteudo", ["", "{", "[]", '"texto"', '{"checked_at": "ontem", "latest": 7}']
)
def test_arquivo_estragado_e_como_nunca_ter_consultado(tmp_path: Path, conteudo: str) -> None:
    path = tmp_path / uc.STATE_NAME
    path.write_text(conteudo, encoding="utf-8")
    check = uc.UpdateCheck(path, lambda: "0.1.6", lambda: 1000.0, "0.1.5")
    assert check.available() is None and check.due()
    assert check.check() == "0.1.6"
    assert json.loads(path.read_text(encoding="utf-8"))["latest"] == "0.1.6"


def test_pasta_que_nao_aceita_arquivos_nao_levanta(tmp_path: Path) -> None:
    blocked = tmp_path / "arquivo"
    blocked.write_text("não é pasta", encoding="utf-8")
    check = uc.UpdateCheck(blocked / uc.STATE_NAME, lambda: "0.1.6", lambda: 1000.0, "0.1.5")
    assert check.check() == "0.1.6"


def test_o_arquivo_padrao_fica_na_pasta_de_dados() -> None:
    from desk_ctrl.config import app_dir

    assert uc.UpdateCheck()._path == app_dir() / "atualizacao.json"


def test_dois_pedidos_ao_mesmo_tempo_fazem_uma_consulta_so(tmp_path: Path) -> None:
    import threading

    entrou, pode_sair, consultas = threading.Event(), threading.Event(), []

    def fetch():
        consultas.append(1)
        entrou.set()
        pode_sair.wait(5)
        return "0.1.6"

    check = uc.UpdateCheck(tmp_path / uc.STATE_NAME, fetch, lambda: 1000.0, "0.1.5")
    primeiro = threading.Thread(target=check.check)
    primeiro.start()
    assert entrou.wait(5)
    assert check.check() is None  # a outra consulta ainda não voltou: não começa uma segunda
    pode_sair.set()
    primeiro.join(5)
    assert consultas == [1] and check.available() == "0.1.6"


def test_consulta_que_estoura_nao_trava_as_proximas(tmp_path: Path) -> None:
    respostas = [RuntimeError("inesperado"), "0.1.6"]

    def fetch():
        resposta = respostas.pop(0)
        if isinstance(resposta, Exception):
            raise resposta
        return resposta

    check = uc.UpdateCheck(tmp_path / uc.STATE_NAME, fetch, lambda: 1000.0, "0.1.5")
    with pytest.raises(RuntimeError):
        check.check()
    assert check.check() == "0.1.6"


def test_gravacao_troca_o_arquivo_de_uma_vez(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / uc.STATE_NAME
    path.write_text('{"latest": "0.1.6", "checked_at": 1}', encoding="utf-8")
    check = uc.UpdateCheck(path, lambda: "0.1.7", lambda: 10**9, "0.1.5")

    def falha(origem, destino):
        raise OSError("disco cheio")

    monkeypatch.setattr(uc.os, "replace", falha)
    assert check.check() == "0.1.7"
    assert json.loads(path.read_text(encoding="utf-8"))["latest"] == "0.1.6"  # o antigo, inteiro
    monkeypatch.undo()
    check.should_notify()
    assert json.loads(path.read_text(encoding="utf-8"))["latest"] == "0.1.7"
    assert [p.name for p in tmp_path.iterdir()] == [uc.STATE_NAME]
