import os
from pathlib import Path

import pytest

# Nenhum teste abre janela na tela do usuário, nem rodando um arquivo sozinho.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(autouse=True)
def _appdata_isolado(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nenhum teste grava no %APPDATA% real."""
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    src_dir = str(Path(__file__).resolve().parent.parent / "src")
    existing = os.environ.get("PYTHONPATH", "")
    parts = [
        src_dir,
        *(p for p in existing.split(os.pathsep) if p and p != src_dir),
    ]
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(parts))
