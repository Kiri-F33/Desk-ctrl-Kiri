"""O painel clássico, de até a versão 0.1.9: tudo à vista, sem abas nem os controles do teclado.

Só a aparência é outra; monitores, animações, abrir e fechar vêm do `DeskCtrlFlyout`.
"""

from __future__ import annotations

from math import cos, pi

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout

from . import motion
from .glass import FAINT
from .look import look
from .material import GLASS_BORDER_DARK, GLASS_BORDER_LIGHT
from .ui_qt import (
    GLASS_RADIUS,
    SEGMENT_MOVING,
    SLIDER_INSET,
    BatteryRing,
    Block,
    DeskCtrlFlyout,
    LevelRow,
    _rgba,
    title_chip_style,
)

PILL_HEIGHT = 22
BATTERY_ROWS = 2  # linhas de bateria sempre reservadas no painel


def classic_stylesheet(dark: bool, glass=None) -> str:
    c = look(dark)
    bg, border, text, secondary, low = c.page, c.border, c.text, c.secondary, c.low
    button, hover, groove, active = c.button, c.hover, c.groove, c.active
    card, card_border, radius, title = bg, border, 10, secondary
    block, block_border, faint = c.block, border, secondary
    if glass is not None:
        card, title = _rgba(glass.tint), text
        if glass.surface is not None:
            block, radius = _rgba(glass.surface), GLASS_RADIUS
            card_border = block_border = _rgba(GLASS_BORDER_DARK if dark else GLASS_BORDER_LIGHT)
            button, hover, groove, active = (_rgba((*c.veil, a)) for a in (22, 44, 60, 52))
            # O cinza some sobre fundo claro.
            faint = _rgba((*QColor(text).getRgb()[:3], round(255 * FAINT)))
    return f"""
        QFrame#card {{
            background-color: {card}; border: 1px solid {card_border}; border-radius: {radius}px;
        }}
        QLabel, QPushButton {{ color: {text}; font-size: 12px; }}
        QFrame#battery QLabel {{ font-size: 11px; }}
        QLabel#batteryValue {{ font-family: "Segoe UI Symbol"; }}
        QPushButton#linkBtn, QPushButton#iconBtn {{
            font-family: "Segoe Fluent Icons", "Segoe MDL2 Assets"; font-size: 13px;
        }}
        QLabel#secondary {{ color: {faint}; }}
        QLabel#section {{ color: {title}; font-size: 12px; font-weight: 600; }}
        QLabel#section[main="true"] {{ color: {text}; font-size: 13px; }}
        QLabel#blockTitle {{ font-weight: 600; }}
        QWidget#block {{
            background-color: {block}; border: 1px solid {block_border}; border-radius: 8px;
        }}
        QLabel#statusToast {{
            background-color: {bg}; border: 1px solid {low}; color: {text};
            border-radius: 6px; padding: 4px 8px; font-size: 11px;
        }}
        QPushButton {{
            background-color: {button}; border: 1px solid transparent; border-radius: 6px;
            padding: 2px 6px;
        }}
        QFrame#battery[lowBattery="true"] QLabel {{ color: {low}; }}
        QFrame#battery[standby="true"] QLabel {{ color: {faint}; }}
        QPushButton:hover {{ background-color: {hover}; }}
        QPushButton:focus {{ outline: none; }}
        QPushButton:disabled {{ color: {secondary}; background-color: transparent; }}
        QPushButton#linkBtn:checked {{
            background-color: {c.accent}; color: {c.on_accent}; border-color: {c.accent};
        }}
        QPushButton#modeBtn, QPushButton#chipBtn, QPushButton#segBtn {{ font-size: 11px; }}
        QPushButton#modeBtn::menu-indicator {{ image: none; width: 0; }}
        QPushButton#iconBtn, QPushButton#linkBtn {{ min-width: 14px; min-height: 20px; }}
        QPushButton#iconBtn, QPushButton#linkBtn, QPushButton#modeBtn, QPushButton#chipBtn {{
            border-color: {"transparent" if dark else "#CFCFD6"};
        }}
        QPushButton#iconBtn[busy="true"] {{ background-color: {button}; }}
        QFrame#segmentedBar {{ background-color: {button}; border-radius: 6px; }}
        QPushButton#segBtn {{ padding: 1px 4px; background-color: transparent; }}
        QPushButton#segBtn:hover {{ background-color: {hover}; }}
        QPushButton#chipBtn[active="true"], QPushButton#segBtn[selected="true"] {{
            background-color: {active}; border-color: {c.edge};
        }}
        QPushButton#chipBtn[titleChip="true"][active="true"] {{
            background-color: {c.accent}; color: {c.on_accent}; border-color: {c.accent};
        }}
        {title_chip_style(text, button, c.accent, 6)}
        {SEGMENT_MOVING}
        QSlider::groove:horizontal {{
            height: 4px; margin: 0 {SLIDER_INSET}px; border-radius: 2px; background: {groove};
        }}
        QSlider::sub-page:horizontal {{ background: {c.accent}; border-radius: 2px; }}
        QSlider::handle:horizontal {{
            width: 16px; margin: -6px 0; background: transparent; border-radius: 8px;
        }}
        QMenu {{ background-color: {bg}; color: {text}; border: 1px solid {border}; padding: 4px; }}
        QMenu::item {{ padding: 5px 12px; }}
        QMenu::item:selected {{ background-color: {c.hover}; }}
        QMenu::separator {{ background: {border}; height: 1px; margin: 3px 5px; }}
    """


def paint_charge(painter, fill, phase, style, dark):
    """O verde de quem carrega, com a animação escolhida (`style`; outro valor fica parado)."""
    painter.fillRect(fill, QColor(34, 197, 94, 46) if dark else QColor(22, 163, 74, 36))
    light = 62 if dark else 100
    if style == "sweep":
        band = min(24.0, fill.width())
        left = fill.left() + (fill.width() + band) * phase - band
        sweep = QLinearGradient(left, 0, left + band, 0)
        sweep.setColorAt(0, QColor(134, 239, 172, 0))
        sweep.setColorAt(0.5, QColor(134, 239, 172, light))
        sweep.setColorAt(1, QColor(134, 239, 172, 0))
        painter.fillRect(fill, sweep)
    elif style == "breathe":
        strength = (1 - cos(2 * pi * phase)) / 2
        painter.fillRect(fill, QColor(134, 239, 172, round(light * 0.8 * strength)))
    elif style == "stripes":
        step, height = 14.0, fill.height()
        painter.save()
        painter.setClipRect(fill, Qt.ClipOperation.IntersectClip)
        painter.setPen(QPen(QColor(134, 239, 172, light // 2), 5))
        x = fill.left() - height - 2 * step + 2 * step * phase  # dois passos por volta: sem emenda
        while x < fill.right() + step:
            painter.drawLine(QPointF(x, fill.bottom() + 2), QPointF(x + height, fill.top() - 2))
            x += step
        painter.restore()


class BatteryPill(BatteryRing):
    """Um aparelho numa linha: ícone, nome e carga."""

    tall = PILL_HEIGHT

    def _lay_out(self, name, value):
        row = QHBoxLayout(self)
        row.setContentsMargins(5, 3, 5, 3)
        row.setSpacing(2)
        row.addWidget(self._icon)
        row.addWidget(name, 1)
        row.addWidget(value)

    def paintEvent(self, event):  # noqa: N802
        c, reading = look(self.dark), self.reading
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        outline = QPainterPath()
        outline.addRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
        painter.fillPath(outline, QColor(*self.surface) if self.surface else QColor(c.block))
        if reading.state == "charging":
            percent = 50 if reading.percent is None else max(0, min(100, reading.percent))
            if percent:
                painter.save()
                painter.setClipPath(outline)
                fill = QRectF(0, 0, self.width() * percent / 100, self.height())
                paint_charge(painter, fill, self._phase, motion.style("charging"), self.dark)
                painter.restore()
        if reading.low_battery or self.underMouse():
            edge = QColor(c.low if reading.low_battery else c.secondary)
        elif self.surface is None:
            edge = QColor(c.border)
        else:
            edge = QColor(*(GLASS_BORDER_DARK if self.dark else GLASS_BORDER_LIGHT))
        painter.strokePath(outline, QPen(edge, 1))


class ClassicBlock(Block):
    inside, row_gap = (12, 8, 12, 8), 4


class ClassicLevelRow(LevelRow):
    label_width, value_width = 38, 34


class ClassicFlyout(DeskCtrlFlyout):
    card_width, margins, gap, header_gap = 300, (12, 10, 12, 12), 6, 4
    min_height = header_height = 0  # sem abas, não há alturas para igualar
    battery_columns = 2
    battery_type, block_type, row_type = BatteryPill, ClassicBlock, ClassicLevelRow
    stylesheet = staticmethod(classic_stylesheet)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._pages["batteries"].layout().setContentsMargins(0, 0, 0, 6)
        self._pages["lights"].layout().setContentsMargins(0, 6, 0, 0)
        self._light_title.setText("Gabinete")
        self.case.setObjectName("block")  # as luzes ficam num quadro, como cada monitor
        self.case.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        # Não é um QFrame: a borda de 1 px não entra sozinha na margem.
        self.case.rows.setContentsMargins(*(side + 1 for side in ClassicBlock.inside))
        self.case.rows.setSpacing(ClassicBlock.row_gap)
        self._show_parts()
        self.apply_theme(self._dark)  # o quadro das luzes ganhou o nome depois da folha de estilo

    def _show_parts(self):
        """Tudo à vista, menos as abas e o teclado; sem gabinete, a parte dele some."""
        keyboard = self.keyboard
        for part in (self._tab_bar, self._light_bar,
                     keyboard, keyboard.mode_button, keyboard.off_button):
            part.hide()
        self._pages["lights"].setVisible(not self._light_buttons["case"].isHidden())
        self._settle_layout()
        self._sync_charge_timer()

    def _place_batteries(self):
        # Até 2 aparelhos, um por linha; de 3 a 4, dois: ligar ou tirar um não muda a altura.
        grid, count = self._battery_grid, len(self._battery_rings)
        columns = 1 if count <= BATTERY_ROWS else 2
        for index, pill in enumerate(self._battery_rings):
            grid.addWidget(pill, *divmod(index, columns), 1, 3 - columns)
        for row in range(BATTERY_ROWS):
            # A linha vazia não ganha o espaço entre linhas, então ele entra na altura dela.
            empty = row and count <= row
            grid.setRowMinimumHeight(row, PILL_HEIGHT + (grid.spacing() if empty else 0))
