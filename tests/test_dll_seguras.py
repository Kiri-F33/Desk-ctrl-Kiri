"""Toda DLL do Windows é carregada só da pasta do sistema."""

from __future__ import annotations

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "desk_ctrl"
LOAD = re.compile(r"\b(?:WinDLL|OleDLL|CDLL)\([^)]*\)")


def test_nenhuma_dll_e_procurada_fora_da_pasta_do_sistema() -> None:
    # 0x800 = LOAD_LIBRARY_SEARCH_SYSTEM32: uma DLL de mesmo nome largada na pasta
    # do app, ou na pasta de onde ele foi aberto, não é carregada no lugar da real.
    soltas = [
        f"{path.name}: {call}"
        for path in sorted(SRC.glob("*.py"))
        for call in LOAD.findall(path.read_text(encoding="utf-8"))
        if "winmode=0x800" not in call
    ]
    assert soltas == []


def test_nenhum_atalho_windll_que_nao_aceita_o_modo() -> None:
    atalhos = [
        path.name
        for path in sorted(SRC.glob("*.py"))
        if re.search(r"\bwindll\.", path.read_text(encoding="utf-8"))
    ]
    assert atalhos == []
