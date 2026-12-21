"""Toda DLL do Windows é carregada só da pasta do sistema."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "desk_ctrl"
CLASSES = {"WinDLL", "OleDLL", "CDLL", "PyDLL"}
# `windll.user32` e parecidos não aceitam o modo de busca; `LoadLibrary` também não.
SHORTCUTS = {"windll", "oledll", "cdll", "pydll", "LoadLibrary", "LibraryLoader"}
SYSTEM32_ONLY = 0x800  # LOAD_LIBRARY_SEARCH_SYSTEM32


def _name(node: ast.AST) -> str:
    return node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", "")


def unsafe_loads(source: str) -> list[str]:
    """Cada carga de DLL que poderia pegar um arquivo de fora da pasta do sistema."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and _name(node.func) in CLASSES:
            modes = [k.value for k in node.keywords if k.arg == "winmode"]
            safe = (
                len(modes) == 1
                and isinstance(modes[0], ast.Constant)
                and modes[0].value == SYSTEM32_ONLY
            )
            if not safe:
                found.append(f"{node.lineno}: {ast.unparse(node)}")
        elif isinstance(node, ast.Name | ast.Attribute | ast.alias):
            name = node.name.rpartition(".")[2] if isinstance(node, ast.alias) else _name(node)
            if name in SHORTCUTS:
                found.append(f"{getattr(node, 'lineno', 0)}: {name}")
    return found


def test_nenhuma_dll_e_procurada_fora_da_pasta_do_sistema() -> None:
    # Uma DLL de mesmo nome largada na pasta do app, ou na pasta de onde ele foi
    # aberto, não é carregada no lugar da real.
    soltas = [
        f"{path.name}:{load}"
        for path in sorted(SRC.glob("*.py"))
        for load in unsafe_loads(path.read_text(encoding="utf-8"))
    ]
    assert soltas == []


@pytest.mark.parametrize(
    "linha",
    [
        'WinDLL("user32")',
        'ctypes.WinDLL("user32", use_last_error=True)',
        'ctypes.OleDLL(nome("ole32"))',  # parênteses dentro da chamada
        'ctypes.CDLL(str(pasta / "x.dll"), winmode=0)',
        'ctypes.WinDLL(nome("a"), winmode=modo())',
        "ctypes.windll.user32.MessageBeep(0)",
        "ctypes.oledll.ole32.CoInitialize(None)",
        "ctypes.cdll.msvcrt.puts(b'x')",
        'ctypes.WinDLL.LoadLibrary("user32")',
        "from ctypes import windll",
        "from ctypes import cdll as c",
        'biblioteca = ctypes.PyDLL("python3")',
    ],
)
def test_o_teste_pega_cada_jeito_de_carregar_sem_o_modo(linha: str) -> None:
    assert unsafe_loads(linha) != []


@pytest.mark.parametrize(
    "linha",
    [
        'ctypes.WinDLL("user32", use_last_error=True, winmode=0x800)',
        'ctypes.OleDLL(nome("ole32"), winmode=0x800)',
        'WinDLL("kernel32", winmode=2048)',
    ],
)
def test_o_modo_da_pasta_do_sistema_passa(linha: str) -> None:
    assert unsafe_loads(linha) == []
