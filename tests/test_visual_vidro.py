"""Moderno sobre o vidro: percentual em Display, Clássico intacto e simulação da captura."""

import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from desk_ctrl.battery import Device  # noqa: E402
from desk_ctrl.flyout import DeviceCard  # noqa: E402
from desk_ctrl.monitor import DeviceStatus  # noqa: E402
from desk_ctrl.visual import (  # noqa: E402
    DISPLAY_FAMILIES,
    VISUAL_CLASSICO,
    VISUAL_MODERNO,
    make_font,
    theme_colors,
)

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 5, 14, 30)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_display_so_no_moderno() -> None:
    assert make_font(VISUAL_MODERNO, 20, display=True).families()[0] == DISPLAY_FAMILIES[0]
    assert make_font(VISUAL_MODERNO, 14).families()[0] != DISPLAY_FAMILIES[0]
    # O Clássico ignora o pedido: a fonte dele não muda.
    assert make_font(VISUAL_CLASSICO, 22, display=True).family() == "Segoe UI"


def test_percentual_do_cartao_usa_display_no_moderno(app) -> None:
    status = DeviceStatus(Device("a", "Teclado", 50), NOW)
    card = DeviceCard()
    card.update_status(status, 20, theme_colors(False, VISUAL_MODERNO))
    assert card.percent_label.font().families()[0] == DISPLAY_FAMILIES[0]
    assert card.name_label.font().families()[0] != DISPLAY_FAMILIES[0]
    classic = DeviceCard()
    classic.update_status(status, 20, theme_colors(False, VISUAL_CLASSICO))
    assert classic.percent_label.font().family() == "Segoe UI"


def test_captura_moderno_gera_cada_material(tmp_path: Path) -> None:
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "APPDATA": str(tmp_path / "real")}
    saida = tmp_path / "png"
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "captura_ui.py"), str(saida)]
        + ["--visual", "moderno", "--tema", "claro"],
        capture_output=True,
        text=True,
        env=env,
        timeout=180,
    )
    assert result.returncode == 0, result.stderr
    for material in ("blur", "acrilico", "acrilico-cor", "opaco-cor", "mica", "normal"):
        for tela in ("dispositivos", "historico-7d"):
            png = saida / f"moderno-claro-vidro-{material}-{tela}.png"
            assert png.is_file() and png.stat().st_size > 2000, png
    assert not (tmp_path / "real").exists()


def test_captura_do_classico_nao_ganha_vidro(tmp_path: Path) -> None:
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "APPDATA": str(tmp_path / "real")}
    saida = tmp_path / "png"
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "captura_ui.py"), str(saida)]
        + ["--visual", "classico", "--tema", "claro"],
        capture_output=True,
        text=True,
        env=env,
        timeout=180,
    )
    assert result.returncode == 0, result.stderr
    assert not list(saida.glob("*vidro*"))
