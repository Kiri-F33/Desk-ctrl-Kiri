"""Ícone do app (janelas e .exe): squircle azul com uma bateria branca.

Só duas cores sólidas. Cada tamanho é desenhado à parte, com a geometria pensada em
pixels inteiros: nos tamanhos pequenos a bateria não tem antisserrilhado, então não
aparece nenhuma mistura das duas cores; só a borda externa do squircle fica suave.
O ícone da bandeja (a % desenhada) continua em `desk_ctrl.tray_hub.render_icon`.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPainterPath, QPixmap

# O azul de destaque do Windows 11 (o mesmo "accent" do tema claro em src/visual.py):
# o branco por cima tem contraste de 5,6:1.
COLOR_BACKGROUND = QColor("#0067c0")
COLOR_GLYPH = QColor("#ffffff")

ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 256)
SMOOTH_FROM = 48  # a partir daqui a bateria ganha cantos arredondados (com antisserrilhado)
SQUIRCLE_EXPONENT = 5.0  # superelipse: entre o quadrado arredondado e o círculo


@dataclass(frozen=True)
class _Battery:
    """Geometria da bateria num tamanho, em pixels inteiros."""

    margin: int  # folga entre o squircle e a borda do ícone
    width: int  # corpo, sem o polo
    height: int
    stroke: int  # espessura do contorno
    gap: int  # folga entre o contorno e as barras
    cap_width: int  # polo (à direita)
    cap_height: int
    bars: int  # 1 bloco nos tamanhos minúsculos, 3 barras nos demais
    bar_gap: int


# Desenhado à mão para cada tamanho: as contas fecham em pixels inteiros
# (largura útil = barras × largura + vãos) e o corpo fica centrado na vertical.
_GEOMETRY = {
    16: _Battery(0, 10, 6, 1, 1, 1, 2, 1, 0),
    20: _Battery(1, 12, 8, 1, 1, 1, 4, 3, 1),
    24: _Battery(1, 15, 10, 1, 1, 2, 4, 3, 1),
    32: _Battery(1, 20, 12, 2, 1, 2, 4, 3, 1),
    40: _Battery(2, 24, 14, 2, 2, 3, 6, 3, 2),
    48: _Battery(2, 29, 18, 3, 2, 3, 8, 3, 2),
    64: _Battery(3, 41, 24, 4, 3, 4, 10, 3, 3),
    256: _Battery(12, 164, 96, 16, 12, 16, 40, 3, 12),
}


def squircle_path(rect: QRectF, exponent: float = SQUIRCLE_EXPONENT) -> QPainterPath:
    """Superelipse |x/a|^n + |y/b|^n = 1 dentro de `rect` (o "squircle" do Windows 11)."""
    a, b = rect.width() / 2, rect.height() / 2
    cx, cy = rect.center().x(), rect.center().y()
    path = QPainterPath()
    steps = 256
    for i in range(steps):
        t = 2 * math.pi * i / steps
        c, s = math.cos(t), math.sin(t)
        x = cx + a * math.copysign(abs(c) ** (2 / exponent), c)
        y = cy + b * math.copysign(abs(s) ** (2 / exponent), s)
        if i == 0:
            path.moveTo(QPointF(x, y))
        else:
            path.lineTo(QPointF(x, y))
    path.closeSubpath()
    return path


def _geometry(size: int) -> _Battery:
    if size in _GEOMETRY:
        return _GEOMETRY[size]
    # Tamanho fora da lista: a geometria de 256 em escala (só para usos avulsos).
    base = _GEOMETRY[256]
    k = size / 256
    return _Battery(
        *(max(1, round(v * k)) for v in (base.margin, base.width, base.height, base.stroke)),
        *(max(1, round(v * k)) for v in (base.gap, base.cap_width, base.cap_height)),
        base.bars,
        max(1, round(base.bar_gap * k)),
    )


def _bar_rects(g: _Battery, left: int, top: int) -> list[QRectF]:
    """As barras de carga, dentro do contorno, sem sobra de pixel."""
    inset = g.stroke + g.gap
    area_w, area_h = g.width - 2 * inset, g.height - 2 * inset
    bar_w = (area_w - (g.bars - 1) * g.bar_gap) / g.bars
    x0, y0 = left + inset, top + inset
    return [QRectF(x0 + i * (bar_w + g.bar_gap), y0, bar_w, area_h) for i in range(g.bars)]


def render_app_icon(size: int) -> QImage:
    """O ícone num tamanho, desenhado direto nele (sem escalar de outro tamanho)."""
    g = _geometry(size)
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setPen(Qt.PenStyle.NoPen)

    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    side = size - 2 * g.margin
    painter.fillPath(squircle_path(QRectF(g.margin, g.margin, side, side)), COLOR_BACKGROUND)

    # Corpo + polo centrados juntos na horizontal; o corpo centrado na vertical.
    left = (size - g.width - g.cap_width) // 2
    top = (size - g.height) // 2
    smooth = size >= SMOOTH_FROM
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, smooth)
    outer = QRectF(left, top, g.width, g.height)
    inner = outer.adjusted(g.stroke, g.stroke, -g.stroke, -g.stroke)
    cap = QRectF(left + g.width, top + (g.height - g.cap_height) / 2, g.cap_width, g.cap_height)
    outline = QPainterPath()
    outline.setFillRule(Qt.FillRule.OddEvenFill)
    if smooth:
        radius = g.stroke * 1.6
        outline.addRoundedRect(outer, radius, radius)
        outline.addRoundedRect(inner, radius - g.stroke, radius - g.stroke)
        # O polo entra um pouco no contorno para não sobrar fresta entre os dois.
        cap_path = QPainterPath()
        cap_path.addRoundedRect(cap.adjusted(-g.stroke, 0, 0, 0), g.stroke / 2, g.stroke / 2)
        painter.fillPath(outline, COLOR_GLYPH)
        painter.fillPath(cap_path, COLOR_GLYPH)
        bar_radius = max(1.0, (g.stroke - 1) / 2)
        for bar in _bar_rects(g, left, top):
            bar_path = QPainterPath()
            bar_path.addRoundedRect(bar, bar_radius, bar_radius)
            painter.fillPath(bar_path, COLOR_GLYPH)
    else:
        outline.addRect(outer)
        outline.addRect(inner)
        painter.fillPath(outline, COLOR_GLYPH)
        # Canto "arredondado" em pixel: tira o pixel de fora de cada canto e, com contorno
        # grosso, preenche o de dentro. Continua com só duas cores.
        right, bottom = left + g.width - 1, top + g.height - 1
        for x, y in ((left, top), (right, top), (left, bottom), (right, bottom)):
            painter.fillRect(x, y, 1, 1, COLOR_BACKGROUND)
        if g.stroke >= 2:
            s = g.stroke
            corners = ((left + s, top + s), (right - s, top + s))
            corners += ((left + s, bottom - s), (right - s, bottom - s))
            for x, y in corners:
                painter.fillRect(x, y, 1, 1, COLOR_GLYPH)
        painter.fillRect(cap, COLOR_GLYPH)
        for bar in _bar_rects(g, left, top):
            painter.fillRect(bar, COLOR_GLYPH)
    painter.end()
    return image


def app_icon(sizes: tuple[int, ...] = ICON_SIZES) -> QIcon:
    """QIcon com um desenho próprio por tamanho (pede uma QGuiApplication já criada)."""
    icon = QIcon()
    for size in sizes:
        icon.addPixmap(QPixmap.fromImage(render_app_icon(size)))
    return icon


def _png_bytes(image: QImage) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise OSError("não foi possível gerar o PNG do ícone")
    buffer.close()
    return bytes(data.data())


def ico_bytes(sizes: tuple[int, ...] = ICON_SIZES) -> bytes:
    """Arquivo .ico com uma entrada PNG por tamanho (o QPixmap.save grava só um).

    Formato: ICONDIR (6 bytes) + um ICONDIRENTRY (16 bytes) por imagem + os PNGs.
    Na entrada, largura e altura 0 querem dizer 256.
    """
    images = [_png_bytes(render_app_icon(size)) for size in sizes]
    header = struct.pack("<HHH", 0, 1, len(images))  # reservado, tipo 1 = ícone, quantidade
    offset = len(header) + 16 * len(images)
    entries = b""
    for size, png in zip(sizes, images, strict=True):
        side = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(png), offset)
        offset += len(png)
    return header + entries + b"".join(images)


def save_ico(path: Path, sizes: tuple[int, ...] = ICON_SIZES) -> None:
    """Grava o .ico multi-tamanho em `path` (cria a pasta se faltar)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(ico_bytes(sizes))
