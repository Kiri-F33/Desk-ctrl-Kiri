import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtGui import QFont, QFontMetrics  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from desk_ctrl.text_wrap import break_long_words, graphemes  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ZWSP = "\N{ZERO WIDTH SPACE}"
EMOJI = "\N{MAN}\N{ZERO WIDTH JOINER}\N{PERSONAL COMPUTER}"  # um só na tela, três códigos


@pytest.fixture(scope="module")
def metrics() -> Iterator[QFontMetrics]:
    app = QApplication.instance() or QApplication([])
    yield QFontMetrics(QFont("Segoe UI"))
    del app


def test_graphemes_mantem_o_emoji_composto_inteiro():
    assert graphemes(f"a{EMOJI}é") == ["a", EMOJI, "é"]
    assert graphemes("") == []


def test_so_a_palavra_que_nao_cabe_ganha_quebra(metrics):
    width = metrics.horizontalAdvance("Mouse") + 1
    broken = break_long_words("Mouse " + "W" * 40, metrics, width)
    assert broken == "Mouse " + ZWSP.join("W" * 40)


def test_texto_que_cabe_nao_muda(metrics):
    text = "Attack Shark X11 (2)"
    assert break_long_words(text, metrics, metrics.horizontalAdvance(text)) == text


@pytest.mark.parametrize(
    "module", ["desk_ctrl.text_wrap", "desk_ctrl.history_chart", "desk_ctrl.flyout"]
)
def test_cada_modulo_importa_sozinho(module, tmp_path):
    """Import circular só aparece num processo novo, com o módulo importado primeiro."""
    env = {**os.environ, "APPDATA": str(tmp_path), "LOCALAPPDATA": str(tmp_path)}
    run = subprocess.run(
        [sys.executable, "-c", f"import {module}"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert run.returncode == 0, run.stderr
