"""README e TRANSFERENCIA têm de falar do ícone do app e do estado desta tarefa."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(name: str) -> str:
    return (ROOT / "docs" / "batteryhub" / name).read_text(encoding="utf-8")


def test_readme_documenta_o_icone_do_app() -> None:
    text = _read("README.md")
    for needle in ("src/app_icon.py", "setWindowIcon", "build_icon", "tools/provas/icone.png"):
        assert needle in text, needle
    assert ".ico" in text


def test_transferencia_documenta_icone_e_exe_pendente() -> None:
    text = _read("TRANSFERENCIA.md")
    for needle in (
        "src/app_icon.py",
        "setWindowIcon",
        "build_icon",
        "tools/provas/icone.png",
        "SURFACE_RESERVE_BACKDROP",
        "_history_theme",
        "RDW_INVALIDATE",
    ):
        assert needle in text, needle


def test_transferencia_nao_diz_que_o_exe_antigo_basta() -> None:
    top = "\n".join(_read("TRANSFERENCIA.md").splitlines()[:4])
    assert "ícone novo" in top
