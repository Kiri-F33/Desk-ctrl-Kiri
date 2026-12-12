"""Quebra de palavras longas sem espaço, usada pelos cartões e pela legenda do gráfico."""

from __future__ import annotations

from PySide6.QtCore import QTextBoundaryFinder
from PySide6.QtGui import QFontMetrics

BREAK = "\N{ZERO WIDTH SPACE}"  # U+200B: invisível, só permite quebrar a linha ali


def graphemes(text: str) -> list[str]:
    """Caracteres como se veem: um emoji composto é um só. O Qt conta posições em UTF-16."""
    raw = text.encode("utf-16-le", "surrogatepass")
    finder = QTextBoundaryFinder(QTextBoundaryFinder.BoundaryType.Grapheme, text)
    parts: list[str] = []
    start = 0
    while (end := finder.toNextBoundary()) != -1:
        parts.append(raw[start * 2 : end * 2].decode("utf-16-le", "surrogatepass"))
        start = end
    return parts


def break_long_words(text: str, metrics: QFontMetrics, width: int) -> str:
    """Deixa quebrar no meio só a palavra que não cabe numa linha."""
    return " ".join(
        BREAK.join(graphemes(word)) if metrics.horizontalAdvance(word) > width else word
        for word in text.split(" ")
    )
