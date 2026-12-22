"""Atualizar e desinstalar pelo app. Nada aqui vai à internet nem abre instalador."""

from __future__ import annotations

import hashlib
import io
import json
import sys
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication
from test_unificado import wait_for

from desk_ctrl import app_setup
from desk_ctrl.identity import RELEASES_URL
from desk_ctrl.update_check import STATE_NAME, UpdateCheck
from desk_ctrl.updater import Updater

PROGRAMA = b"instalador de mentira" * 5000
NOME = "Desk-ctrl-Setup-0.2.0.exe"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _github(corpo: bytes = PROGRAMA, **troca):
    """O GitHub de mentira: a página da versão e o arquivo."""
    arquivo = {
        "name": NOME,
        "browser_download_url": f"{RELEASES_URL}/download/v0.2.0/{NOME}",
        "digest": "sha256:" + hashlib.sha256(PROGRAMA).hexdigest(),
        "size": len(PROGRAMA),
        **troca,
    }
    pedidos = []

    def abrir(url):
        pedidos.append(url)
        if url.startswith("https://api.github.com/"):
            assert url.endswith("/repos/Kiri-F33/Desk-ctrl-Kiri/releases/tags/v0.2.0")
            return io.BytesIO(json.dumps({"assets": [{"name": "outro.zip"}, arquivo]}).encode())
        return io.BytesIO(corpo)

    abrir.pedidos = pedidos
    return abrir


def test_baixa_confere_e_marca_como_vindo_da_internet(tmp_path) -> None:
    velho = tmp_path / "Desk-ctrl-Setup-0.1.9.exe"
    velho.write_bytes(b"antigo")
    outro = tmp_path / "meu.txt"
    outro.write_text("fica")
    partes = []
    caminho = app_setup.download("0.2.0", partes.append, _github(), tmp_path)
    assert caminho.name == NOME and caminho.read_bytes() == PROGRAMA
    assert partes[-1] == 100
    assert "ZoneId=3" in Path(f"{caminho}:Zone.Identifier").read_text()
    assert not velho.exists() and outro.exists()


@pytest.mark.parametrize(
    "github",
    [
        _github(PROGRAMA[:-1]),
        _github(PROGRAMA + b"x"),
        _github(b"y" * len(PROGRAMA)),
        _github(digest=None),
        _github(digest="md5:abc"),
        _github(size=0),
        _github(size=10**12),
        _github(size="grande"),
        _github(name="outro.exe"),
        _github(browser_download_url="https://exemplo.com/Desk-ctrl-Setup-0.2.0.exe"),
        lambda url: io.BytesIO(b"nao e json"),
        lambda url: io.BytesIO(b"{}"),
    ],
)
def test_o_que_nao_confere_e_recusado_e_nao_fica_no_disco(tmp_path, github) -> None:
    with pytest.raises(OSError):
        app_setup.download("0.2.0", opener=github, folder=tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_so_aceita_enderecos_do_github() -> None:
    assert app_setup._trusted("https://release-assets.githubusercontent.com/a")
    for ruim in (
        "http://github.com/a",
        "https://github.com.exemplo.com/a",
        "https://xgithubusercontent.com/a",
        "file:///c:/a",
    ):
        assert not app_setup._trusted(ruim)


def test_desinstalar_so_na_copia_instalada(tmp_path, monkeypatch) -> None:
    pasta = tmp_path / "Desk-ctrl"
    pasta.mkdir()
    programa = pasta / "unins000.exe"
    programa.write_bytes(b"")
    abertos = []
    monkeypatch.setattr(app_setup.os, "startfile", lambda *a: abertos.append(a), raising=False)
    monkeypatch.setattr(app_setup, "_registered", lambda: (pasta, programa))
    assert app_setup.uninstaller() is None  # rodando pelo código
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Desk-ctrl.exe"))
    assert app_setup.uninstaller() is None  # cópia solta, com outra instalada
    with pytest.raises(OSError):
        app_setup.uninstall()
    monkeypatch.setattr(sys, "executable", str(pasta / "Desk-ctrl.exe"))
    app_setup.uninstall()
    assert abertos == [(programa,)]
    monkeypatch.setattr(app_setup, "_registered", lambda: None)
    assert app_setup.uninstaller() is None


def _checagem(tmp_path, *respostas) -> UpdateCheck:
    fila = list(respostas)
    return UpdateCheck(tmp_path / STATE_NAME, lambda: fila.pop(0), lambda: 1000.0, "0.1.5")


def _botao(checagem, instalado=True, **extra) -> tuple[Updater, list]:
    feito = []
    extra.setdefault("download", lambda versao, avisar: feito.append(versao) or Path("x.exe"))
    botao = Updater(
        lambda: checagem,
        lambda: instalado,
        run=lambda caminho: feito.append(caminho),
        open_page=lambda: feito.append("página"),
        **extra,
    )
    return botao, feito


def test_procurar_mesmo_ja_tendo_consultado_hoje(qapp, tmp_path) -> None:
    checagem = _checagem(tmp_path, "0.1.5", None, "0.2.0")
    checagem.check()
    botao, feito = _botao(checagem)
    assert botao.button() == "Procurar atualização"
    botao.act()
    assert botao.busy and botao.button() == "Procurando…"
    assert wait_for(lambda: not botao.busy)
    assert botao.hint() == "Sem resposta do GitHub agora."
    botao.act()
    assert wait_for(lambda: not botao.busy)
    assert botao.button() == "Atualizar para a 0.2.0" and feito == []


def test_ja_na_ultima(qapp, tmp_path) -> None:
    botao, _ = _botao(_checagem(tmp_path, "0.1.5"))
    botao.act()
    assert wait_for(lambda: not botao.busy)
    assert botao.hint() == "Você já está na última."


def test_atualizar_baixa_e_abre_o_instalador(qapp, tmp_path) -> None:
    checagem = _checagem(tmp_path, "0.2.0")
    checagem.check()
    botao, feito = _botao(checagem)
    botao.act()
    botao.act()  # clique repetido não baixa duas vezes
    assert wait_for(lambda: not botao.busy)
    assert feito == ["0.2.0", Path("x.exe")]


def test_download_que_falha_diz_o_motivo_e_deixa_tentar_de_novo(qapp, tmp_path) -> None:
    def falhar(versao, avisar):
        raise OSError("sem internet")

    checagem = _checagem(tmp_path, "0.2.0")
    checagem.check()
    botao, feito = _botao(checagem, download=falhar)
    botao.act()
    assert wait_for(lambda: not botao.busy)
    assert botao.hint() == "Não deu certo: sem internet" and feito == []
    assert botao.button() == "Atualizar para a 0.2.0"


def test_copia_nao_instalada_so_abre_a_pagina(qapp, tmp_path) -> None:
    checagem = _checagem(tmp_path, "0.2.0")
    checagem.check()
    botao, feito = _botao(checagem, instalado=False)
    assert botao.button() == "Baixar a 0.2.0"
    botao.act()
    assert feito == ["página"]
