"""A ferramenta tools/captura_ui.py desenha os PNG sem mostrar janelas e sem tocar nos dados."""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TELAS = (
    "painel-dispositivos",
    "painel-vazio",
    "painel-erro",
    "painel-historico-24h",
    "painel-historico-7d",
    "widget",
    "dica",
    "configuracoes",
)


def test_captura_gera_png_nao_vazios(tmp_path: Path) -> None:
    saida = tmp_path / "png"
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    env["APPDATA"] = str(tmp_path / "appdata-real")  # a ferramenta troca por outro temporário
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "captura_ui.py"), str(saida), "--tema", "escuro"],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    for tela in TELAS:
        png = saida / f"classico-escuro-{tela}.png"
        assert png.is_file() and png.stat().st_size > 200, png
        assert png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert (saida / "classico-escuro-dica.txt").read_text(encoding="utf-8").strip()
    assert not (saida / "classico-claro-widget.png").exists()  # só o tema pedido
    assert not (tmp_path / "appdata-real").exists()  # nada gravado no APPDATA recebido
