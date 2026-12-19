"""Mede o fundo real atrás do painel (uma captura da tela, antes de o painel aparecer).

A captura do Windows já vem composta pelo DWM e inclui janelas em camadas: com o painel
visível, ela mediria o próprio painel. Por isso só se mede antes do `show()`. Qualquer dúvida
(captura vazia, vídeo protegido sobre parte do fundo, painel entre dois monitores) devolve None, e
o material cai na regra de sempre (o pior fundo previsto). Captura toda preta mede o preto para a
tinta, mas marca a medida como incerta: a superfície fica no pior fundo previsto.

O vidro do DWM borra muito o fundo (medido na tela: borda preto/branco vira uma rampa de σ ≈ 30
px), e o que fica atrás do texto é esse fundo borrado. Por isso a medida é a média de blocos de
24 DIP, borrada de novo com os vizinhos (σ ≈ 21 DIP, abaixo do real: a estimativa fica do lado
seguro), e só então o menor e o maior de cada canal.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QGuiApplication, QImage, QScreen

from desk_ctrl.material import MeasuredBackdrop, Rgb, backdrop_from_blocks

log = logging.getLogger(__name__)

BLOCK_DIPS = 24  # lado do bloco medido, em pixels lógicos (o desfoque real é mais largo)
BLUR_BLOCKS = 1  # raio, em blocos, da média com os vizinhos que imita o borrão do vidro
BLACK_SHARE_MAX = 0.25  # mais que isso de blocos preto exato: vídeo protegido (DRM)

# (tela, retângulo do painel em pixels lógicos globais) -> fundo medido, ou None
BackdropMeter = Callable[[QScreen, QRect], "MeasuredBackdrop | None"]


def blur_grid(grid: list[list[Rgb]], radius: int = BLUR_BLOCKS) -> list[list[Rgb]]:
    """Média de cada bloco com os vizinhos até `radius`; na borda, só os que existem."""
    rows, cols = len(grid), len(grid[0]) if grid else 0
    out: list[list[Rgb]] = []
    for y in range(rows):
        line: list[Rgb] = []
        for x in range(cols):
            near = [
                grid[j][i]
                for j in range(max(0, y - radius), min(rows, y + radius + 1))
                for i in range(max(0, x - radius), min(cols, x + radius + 1))
            ]
            r, g, b = (round(sum(c[k] for c in near) / len(near)) for k in range(3))
            line.append((r, g, b))
        out.append(line)
    return out


def measure_image(
    image: QImage, device_pixel_ratio: float = 1.0, block_dips: int = BLOCK_DIPS
) -> MeasuredBackdrop | None:
    """Menor e maior valor de cada canal do fundo borrado; None se a imagem for nula ou DRM."""
    if image.isNull() or image.width() <= 0 or image.height() <= 0:
        return None
    ratio = device_pixel_ratio if device_pixel_ratio > 0 else 1.0
    block = block_dips * ratio  # o bloco em pixels físicos da captura
    cols = max(1, round(image.width() / block))
    rows = max(1, round(image.height() / block))
    small = image.scaled(
        cols,
        rows,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    ).convertToFormat(QImage.Format.Format_RGB32)
    grid: list[list[Rgb]] = []
    for y in range(small.height()):
        line: list[Rgb] = []
        for x in range(small.width()):
            value = small.pixel(x, y)
            line.append(((value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF))
        grid.append(line)
    blocks = [rgb for line in grid for rgb in line]
    black = sum(rgb == (0, 0, 0) for rgb in blocks)  # antes de borrar: o DRM é preto exato
    if not blocks:
        return None
    if black == len(blocks):
        # Tudo preto: papel de parede preto liso ou DRM cobrindo tudo (a captura é a mesma). A
        # tinta segue o preto; a superfície fica no pior caso (`uncertain`).
        measured = backdrop_from_blocks(blocks)
        return None if measured is None else replace(measured, uncertain=True)
    if black > BLACK_SHARE_MAX * len(blocks):
        return None  # parte preta sobre conteúdo: um retângulo de vídeo protegido
    return backdrop_from_blocks([rgb for line in blur_grid(grid) for rgb in line])


def grab_backdrop(screen: QScreen, rect: QRect) -> MeasuredBackdrop | None:
    """Captura a área do painel na tela e mede; None se não der (falha em silêncio)."""
    try:
        area = screen.geometry()
        if not area.contains(rect):
            return None  # painel entre dois monitores (ou fora desta tela)
        pixmap = screen.grabWindow(
            0, rect.x() - area.x(), rect.y() - area.y(), rect.width(), rect.height()
        )
        if pixmap.isNull():
            return None
        return measure_image(pixmap.toImage(), pixmap.devicePixelRatio())
    except Exception:  # a medição nunca pode impedir o painel de abrir
        log.warning("Medição do fundo do painel falhou", exc_info=True)
        return None


def default_meter() -> BackdropMeter | None:
    """O medidor de verdade só na tela do Windows (nos testes, fora da tela, não há fundo)."""
    if QGuiApplication.platformName() != "windows":
        return None
    return grab_backdrop
