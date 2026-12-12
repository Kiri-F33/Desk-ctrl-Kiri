"""Gráfico de histórico (24 h / 7 dias) para o painel flyout."""

from __future__ import annotations

import json
import zlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from desk_ctrl.config import app_dir, load_config
from desk_ctrl.history import LEGACY_BT_PREFIX, Sample
from desk_ctrl.text_wrap import break_long_words
from desk_ctrl.visual import MODERN_FAMILIES, VISUAL_CLASSICO, Theme, make_font, metrics_for, rgba

VIEW_WIDTH = 336  # largura útil do painel, sem as margens

PALETTE = ("#3b82f6", "#f59e0b", "#10b981", "#ef4444", "#8b5cf6", "#ec4899", "#14b8a6")


@dataclass(frozen=True)
class RangeDef:
    key: str
    label: str
    span: timedelta
    tick_step: timedelta  # os rótulos do eixo caem em múltiplos deste passo, desde a meia-noite
    tick_format: str

    @property
    def max_gap(self) -> timedelta:
        """Lacuna maior que isto (app fechado, por exemplo) quebra a linha em vez de ligá-la."""
        return self.span / 12


RANGES = (
    RangeDef("24h", "24h", timedelta(hours=24), timedelta(hours=6), "%Hh"),
    RangeDef("7d", "7 dias", timedelta(days=7), timedelta(days=1), "%d/%m"),
)


@dataclass(frozen=True)
class Series:
    device_id: str
    name: str
    color: QColor
    points: list[tuple[datetime, int]]


def series_colors(device_ids: list[str]) -> dict[str, QColor]:
    """Cor estável por dispositivo: a preferida sai do ID; se já estiver em uso, a próxima livre.

    Não depende da ordem da lista, então não troca quando outro dispositivo entra ou sai dela.
    """
    taken: set[int] = set()
    colors: dict[str, QColor] = {}
    for device_id in sorted(device_ids):
        index = zlib.crc32(device_id.encode("utf-8")) % len(PALETTE)
        while index in taken and len(taken) < len(PALETTE):
            index = (index + 1) % len(PALETTE)
        taken.add(index)
        colors[device_id] = QColor(PALETTE[index])
    return colors


class ColorStore:
    """Cor por dispositivo guardada em JSON (`{"id": "#rrggbb"}`): não muda entre reinícios.

    Cores de IDs que saíram da lista continuam reservadas. Falha de leitura ou gravação não
    levanta: segue só em memória, e o arquivo que não deu para ler fica como está.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self._can_save = True
        self._colors: dict[str, str] = self._load()

    def _load(self) -> dict[str, str]:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except OSError:  # preso por outro programa: não trocar as cores que estão lá
            self._can_save = False
            return {}
        except (ValueError, RecursionError):  # Recursion: JSON aninhado demais
            return {}
        if not isinstance(data, dict):
            return {}
        by_lower = {c.lower(): c for c in PALETTE}
        loaded: dict[str, str] = {}
        for device_id, value in data.items():
            if isinstance(value, str) and value.lower() in by_lower:
                loaded[device_id] = by_lower[value.lower()]
        return loaded

    def _save(self) -> None:
        if not self._can_save:
            return
        tmp = self._path.with_suffix(".tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(self._colors, indent=2), encoding="utf-8")
            tmp.replace(self._path)
        except OSError:
            pass

    def colors_for(self, device_ids: list[str]) -> dict[str, QColor]:
        ids = list(dict.fromkeys(device_ids))
        new_ids = sorted(d for d in ids if d not in self._colors)
        size = len(PALETTE)
        for device_id in new_ids:
            taken = set(self._colors.values())
            preferred = zlib.crc32(device_id.encode("utf-8")) % size
            order = [(preferred + step) % size for step in range(size)]
            free = [i for i in order if PALETTE[i] not in taken]
            if not free:
                in_list = {self._colors[d] for d in ids if d in self._colors}
                free = [i for i in order if PALETTE[i] not in in_list] or [preferred]
            self._colors[device_id] = PALETTE[free[0]]
        if new_ids:
            self._save()
        return {d: QColor(self._colors[d]) for d in ids}


def build_series(
    samples: list[Sample],
    names: dict[str, str],
    start: datetime,
    end: datetime,
    color_store: ColorStore | None = None,
    aliases: Mapping[str, str] | None = None,
) -> list[Series]:
    """Uma série por dispositivo com dados no período, mesmo que já tenha saído da lista.

    Ordem: os da lista atual (`names`, na ordem dela), depois os demais pela primeira amostra.
    Nome: o da lista atual (já com apelido) ou, para quem saiu dela, o apelido em `aliases` e, sem
    ele, o nome da amostra mais recente. IDs Bluetooth do
    app antigo (`bt:{GUID}`) ficam de fora: não correspondem a nenhum dispositivo atual.
    """
    by_device: dict[str, list[tuple[datetime, int]]] = {}
    latest_name: dict[str, str] = {}
    for sample in sorted(samples, key=lambda s: s.time):
        if sample.device_id.startswith(LEGACY_BT_PREFIX) or not start <= sample.time <= end:
            continue
        by_device.setdefault(sample.device_id, []).append((sample.time, sample.level))
        latest_name[sample.device_id] = sample.name or sample.device_id
    order = [d for d in names if d in by_device] + [d for d in by_device if d not in names]
    colors = color_store.colors_for(order) if color_store else series_colors(order)
    shown = {**latest_name, **(aliases or {}), **{d: n for d, n in names.items() if n}}
    return [Series(d, shown[d], colors[d], by_device[d]) for d in order]


def axis_ticks(start: datetime, end: datetime, rng: RangeDef) -> list[tuple[float, str]]:
    """(posição de 0 a 1, rótulo) alinhados ao relógio: 00h/06h/12h/18h ou cada meia-noite."""
    span = (end - start).total_seconds()
    tick = start.replace(hour=0, minute=0, second=0, microsecond=0)
    while tick < start:
        tick += rng.tick_step
    ticks = []
    while tick <= end:
        ticks.append(((tick - start).total_seconds() / span, tick.strftime(rng.tick_format)))
        tick += rng.tick_step
    return ticks


def split_segments(
    points: list[tuple[datetime, int]], max_gap: timedelta
) -> list[list[tuple[datetime, int]]]:
    segments: list[list[tuple[datetime, int]]] = []
    for point in points:
        if segments and point[0] - segments[-1][-1][0] <= max_gap:
            segments[-1].append(point)
        else:
            segments.append([point])
    return segments


def legend_html(
    series: list[Series],
    text_color: QColor,
    keep_together: Callable[[str], bool] | None = None,
) -> str:
    """Legenda em HTML. `keep_together(nome)` True: bolinha e nome formam um bloco sem quebra."""
    items = []
    for s in series:
        item = (
            f'<span style="color:{s.color.name()}">●</span> '
            f'<span style="color:{text_color.name()}">{_escape(s.name)}</span>'
        )
        if keep_together is not None and keep_together(s.name):
            item = f'<span style="white-space:nowrap">{item}</span>'
        items.append(item)
    return "&nbsp;&nbsp; ".join(items)


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


_MODERN_FAMILY_CSS = ", ".join(f'"{name}"' for name in MODERN_FAMILIES)


def segmented_style(theme: Theme) -> str:
    """Estilo dos botões de abas e de período: texto discreto, o escolhido ganha um fundo."""
    if theme.visual != VISUAL_CLASSICO:
        return (
            "QPushButton { background: transparent; border: 1px solid transparent;"
            " border-radius: 6px; padding: 4px 16px; font-size: 13px;"
            f" font-family: {_MODERN_FAMILY_CSS}; color: {theme.subtext.name()}; }}"
            f"QPushButton:focus {{ border: 2px solid {theme.accent.name()}; padding: 3px 15px; }}"
            f"QPushButton:checked {{ background: {rgba(theme.segment_on)};"
            f" border-color: {rgba(theme.segment_on_border)}; color: {theme.text.name()}; }}"
            "QPushButton:hover:!checked { background: rgba(128,128,128,30); }"
        )
    return (
        "QPushButton { background: transparent; border: 1px solid transparent;"
        f" border-radius: 6px; padding: 4px 11px; color: {theme.subtext.name()}; }}"
        f"QPushButton:focus {{ border-color: {theme.text.name()}; }}"
        f"QPushButton:checked {{ background: rgba(128,128,128,56); color: {theme.text.name()}; }}"
        "QPushButton:hover:!checked { background: rgba(128,128,128,30); }"
    )


class SegmentedControl(QFrame):
    """Botões exclusivos lado a lado; no Moderno, numa pastilha como a do Windows 11."""

    def __init__(self, items: tuple[tuple[str, str], ...]) -> None:
        super().__init__()
        self.setObjectName("segmented")
        self.buttons: dict[str, QPushButton] = {}
        self.group = QButtonGroup(self)  # `buttonClicked` diz qual botão foi clicado
        self.group.setExclusive(True)
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(4)
        for key, label in items:
            button = QPushButton(label)
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.group.addButton(button)
            self._row.addWidget(button)
            self.buttons[key] = button

    def apply_theme(self, theme: Theme) -> None:
        metrics = metrics_for(theme.visual)
        pad = metrics.segment_pad
        self._row.setContentsMargins(pad, pad, pad, pad)
        self._row.setSpacing(metrics.segment_gap)
        self.setStyleSheet(
            f"QFrame#segmented {{ background: {rgba(theme.segment_bg)}; border-radius: 8px; }}"
            if metrics.modern
            else ""
        )
        for button in self.buttons.values():
            button.setStyleSheet(segmented_style(theme))


class HistoryChart(QWidget):
    LEFT, RIGHT, TOP, BOTTOM = 34, 16, 8, 22  # RIGHT: cabe metade de um rótulo "02/12"

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumHeight(170)
        self._series: list[Series] = []
        self._start = datetime.now() - timedelta(hours=24)
        self._end = datetime.now()
        self._rng = RANGES[0]
        self._text = QColor("#ffffff")
        self._subtext = QColor("#b8b8b8")
        self._grid = QColor(128, 128, 128, 60)
        self._visual = VISUAL_CLASSICO
        self._font = make_font(self._visual, metrics_for(self._visual).chart_px)
        self._ring = QColor(0, 0, 0, 0)

    def set_data(
        self, series: list[Series], start: datetime, end: datetime, rng: RangeDef, theme: Theme
    ) -> None:
        self._series, self._start, self._end, self._rng = series, start, end, rng
        self._text, self._subtext, self._grid = theme.text, theme.subtext, theme.grid
        self._ring = theme.solid_bg
        if theme.visual != self._visual:
            self._visual = theme.visual
            self._font = make_font(self._visual, metrics_for(self._visual).chart_px)
        self.update()

    def _plot_rect(self) -> QRectF:
        return QRectF(
            self.LEFT,
            self.TOP,
            self.width() - self.LEFT - self.RIGHT,
            self.height() - self.TOP - self.BOTTOM,
        )

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(self._font)
        plot = self._plot_rect()

        for level in (0, 25, 50, 75, 100):
            y = plot.bottom() - plot.height() * level / 100
            painter.setPen(QPen(self._grid, 1))
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            if level in (0, 50, 100):
                painter.setPen(self._subtext)
                painter.drawText(
                    QRectF(0, y - 8, self.LEFT - 6, 16),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    f"{level}%",
                )

        span = (self._end - self._start).total_seconds()
        for fraction, label in axis_ticks(self._start, self._end, self._rng):
            x = plot.left() + plot.width() * fraction
            painter.setPen(self._subtext)
            painter.drawText(
                QRectF(x - 24, plot.bottom() + 4, 48, 16), Qt.AlignmentFlag.AlignCenter, label
            )

        if not self._series:
            painter.setPen(self._subtext)
            painter.drawText(plot, Qt.AlignmentFlag.AlignCenter, "Sem dados neste período")
            return

        def point_at(when: datetime, level: int) -> QPointF:
            x = plot.left() + plot.width() * (when - self._start).total_seconds() / span
            return QPointF(x, plot.bottom() - plot.height() * level / 100)

        modern = metrics_for(self._visual).modern
        for series in self._series:
            pen = QPen(series.color, metrics_for(self._visual).line_width)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            for segment in split_segments(series.points, self._rng.max_gap):
                if len(segment) == 1:
                    painter.setBrush(series.color)
                    painter.drawEllipse(point_at(*segment[0]), 2.5, 2.5)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    continue
                path = QPainterPath(point_at(*segment[0]))
                for when, level in segment[1:]:
                    path.lineTo(point_at(when, level))
                painter.drawPath(path)
            if modern and series.points:
                # Moderno: o último valor de cada linha ganha um ponto, com um anel do fundo.
                end = point_at(*series.points[-1])
                painter.setPen(QPen(self._ring, 2))
                painter.setBrush(series.color)
                painter.drawEllipse(end, 3.5, 3.5)
                painter.setBrush(Qt.BrushStyle.NoBrush)


class HistoryView(QWidget):
    """Botões de período + gráfico + legenda. No Moderno, tudo dentro de um cartão."""

    range_changed = Signal()

    def __init__(self, color_store: ColorStore | None = None) -> None:
        super().__init__()
        self._color_store = color_store or ColorStore(app_dir() / "cores.json")
        self._theme: Theme | None = None
        self.segments = SegmentedControl(tuple((rng.key, rng.label) for rng in RANGES))
        self.buttons = self.segments.buttons
        # Sinal ligado a sinal, sem lambda que captura `self`: a lambda prendia a janela num ciclo
        # que o Python só desfazia ao fechar, depois do Qt, e o processo morria (access violation).
        self.segments.group.buttonClicked.connect(self.range_changed)
        self.buttons[RANGES[0].key].setChecked(True)
        row = QHBoxLayout()
        row.setSpacing(0)
        row.addWidget(self.segments)
        row.addStretch(1)

        self.chart = HistoryChart()
        self.legend = QLabel()
        self.legend.setWordWrap(True)
        self.legend.setTextFormat(Qt.TextFormat.RichText)
        self._legend_visual = VISUAL_CLASSICO
        self.legend.setFont(make_font(VISUAL_CLASSICO, 12))

        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(6)
        self._layout.addLayout(row)
        self._layout.addWidget(self.chart)
        self._layout.addWidget(self.legend)

    def current_range(self) -> RangeDef:
        for rng in RANGES:
            if self.buttons[rng.key].isChecked():
                return rng
        return RANGES[0]

    def _apply_visual(self, theme: Theme) -> None:
        metrics = metrics_for(theme.visual)
        pad = metrics.history_pad
        self._layout.setContentsMargins(pad, pad, pad, pad)
        self._layout.setSpacing(metrics.history_spacing)
        if theme.visual != self._legend_visual:
            self._legend_visual = theme.visual
            self.legend.setFont(make_font(theme.visual, 12))
        self.segments.apply_theme(theme)

    def paintEvent(self, event) -> None:
        theme = self._theme
        if theme is None or not metrics_for(theme.visual).modern:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(theme.border, 1))
        painter.setBrush(theme.card)
        radius = metrics_for(theme.visual).card_radius
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

    def show_data(
        self, samples: list[Sample], names: dict[str, str], now: datetime, theme: Theme
    ) -> None:
        self._theme = theme
        self._apply_visual(theme)
        rng = self.current_range()
        start = now - rng.span
        series = build_series(samples, names, start, now, self._color_store, load_config().aliases)
        self.chart.set_data(series, start, now, rng, theme)
        # Quebra o nome antes do escape do HTML: depois, partiria um "&amp;" ao meio.
        width = VIEW_WIDTH - 2 * metrics_for(theme.visual).history_pad
        metrics = QFontMetrics(self.legend.font())
        room = width - metrics.horizontalAdvance("● ")
        fitted = [replace(s, name=break_long_words(s.name, metrics, room)) for s in series]
        # Só mantém o item inteiro se ele cabe numa linha; o que não cabe quebra nos espaços.
        legend_room = width - metrics.horizontalAdvance("●  ")

        def fits(name: str) -> bool:
            return metrics.horizontalAdvance(name) <= legend_room

        self.legend.setText(legend_html(fitted, theme.text, keep_together=fits))
        self.legend.setVisible(bool(series))
        self.update()
