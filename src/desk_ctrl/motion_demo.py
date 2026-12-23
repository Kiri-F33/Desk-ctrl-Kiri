"""Amostra de cada animação nas Configurações: toca ao escolher e ao passar o mouse."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from desk_ctrl import motion
from desk_ctrl.look import look
from desk_ctrl.motion_blocks import NONE
from desk_ctrl.ui_qt import paint_ring

SIZE = QSize(76, 32)
DEMO_MS = 620  # mais devagar que na interface: dá para ver o movimento
CHARGE_MS = 3000  # duas voltas


class MotionDemo(QWidget):
    def __init__(self, block: str, style: str) -> None:
        super().__init__()
        self.block, self.style_name = block, style
        self.t = 1.0  # parada no fim
        self._run: QVariantAnimation | None = None
        self.setFixedSize(SIZE)
        self.setAccessibleName("Amostra da animação")

    def show_style(self, style: str) -> None:
        self.style_name = style
        self.replay()

    def replay(self) -> None:
        motion.halt(self._run)
        self._run = None
        self._step(1.0)
        # A amostra mostra a escolha mesmo antes de ela ser gravada; no modo lite, fica parada.
        if self.style_name != NONE and motion.enabled() and self.isVisible() and self.isEnabled():
            ms = CHARGE_MS if self.block == "charging" else DEMO_MS
            self._run = motion.animate(self, ms, self._step, self._done)

    def _step(self, t: float) -> None:
        self.t = t
        self.update()

    def _done(self) -> None:
        self._run = None

    def enterEvent(self, event) -> None:
        if self._run is None:
            self.replay()
        super().enterEvent(event)

    # -- desenho --

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(0.35)
        self._ink = self.palette().color(QPalette.ColorRole.WindowText)
        self._accent = self.palette().color(QPalette.ColorRole.Accent)
        paint = {
            "charging": self._charging,
            "sliders": self._slider,
            "knobs": self._knobs,
            "lights": self._lights,
            "switches": self._switch,
            "widget": self._number,
            "monitors": self._swap,
            "pages": self._swap,
            "theme": self._swap,
            "groups": self._group,
            "buttons": self._button,
            "panel": self._panel,
        }.get(self.block, self._tile)
        paint(painter, QRectF(self.rect()).adjusted(8, 5, -8, -5), self.style_name, self.t)

    def _soft(self, alpha: int = 46) -> QColor:
        color = QColor(self._ink)
        color.setAlpha(alpha)
        return color

    def _card(self, painter: QPainter, rect: QRectF, fill: QColor) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, 4, 4)

    def _picture(self, size: QRectF, paint) -> QPixmap:
        ratio = self.devicePixelRatioF()
        pixmap = QPixmap(round(size.width() * ratio), round(size.height() * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.GlobalColor.transparent)
        with QPainter(pixmap) as inside:
            inside.setRenderHint(QPainter.RenderHint.Antialiasing)
            paint(inside, QRectF(0, 0, size.width(), size.height()))
        return pixmap

    def _tile(self, painter, rect, style, t) -> None:
        picture = self._picture(rect, lambda p, r: self._card(p, r, self._accent))
        motion.paint_pose(painter, picture, rect, motion.enter_pose(style, t))

    def _panel(self, painter, rect, style, t) -> None:
        if style != "cascade":
            self._tile(painter, rect, "up" if style == "slide" else style, t)
            return
        height = (rect.height() - 4) / 3
        for line in range(3):
            place = QRectF(rect.left(), rect.top() + line * (height + 2), rect.width(), height)
            late = max(0.0, min(1.0, t * 2 - line * 0.5))
            picture = self._picture(place, lambda p, r: self._card(p, r, self._accent))
            painter.save()
            motion.paint_pose(painter, picture, place, motion.enter_pose("up", late))
            painter.restore()

    def _knobs(self, painter, rect, style, t) -> None:
        y = rect.center().y()
        place = (1 - math.cos(2 * math.pi * t)) / 2
        late = (1 - math.cos(2 * math.pi * max(0.0, t - 0.06))) / 2 if style == "soft" else place
        x = rect.left() + 9 + (rect.width() - 18) * late
        painter.setPen(QPen(self._soft(70), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(x, y), QPointF(rect.right(), y))
        painter.setPen(QPen(self._ink, 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(rect.left(), y), QPointF(x, y))
        grow = 1.0 if style == NONE else 1 + 0.32 * math.sin(math.pi * t)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._ink)
        painter.drawPath(motion.knob_shape(QPointF(x, y), 7 * grow, 2))

    def _swap(self, painter, rect, style, t) -> None:
        if style == "merge":
            self._merge(painter, rect, t)
            return
        before = self._picture(rect, lambda p, r: self._card(p, r, self._soft()))
        now = self._picture(rect, lambda p, r: self._card(p, r, self._accent))
        motion.paint_swap(painter, before, now, rect, t, style)

    def _merge(self, painter, rect, t) -> None:
        e = motion.smooth(t)
        height = (rect.height() - 2) / 2
        middle = rect.center().y() - height / 2
        for index, top in enumerate((rect.top(), rect.top() + height + 2)):
            y = top + (middle - top) * e
            painter.save()
            painter.setOpacity(painter.opacity() * (1.0 if index == 0 else max(0.0, 1 - e * 1.7)))
            self._card(painter, QRectF(rect.left(), y, rect.width(), height), self._accent)
            painter.restore()

    def _charging(self, painter, rect, style, t) -> None:
        side = min(rect.width(), rect.height())
        box = QRectF(0, 0, side, side)
        box.moveCenter(rect.center())
        charge = QColor(look(self._ink.lightness() > 128).charge)
        paint_ring(painter, box, 72, charge, self._soft(70), style, t * 2 % 1.0)

    def _slider(self, painter, rect, style, t) -> None:
        ease = motion.spring if style == "spring" else motion.smooth
        start, end = (0.0, 0.8) if style == "fill" else (0.2, 0.8)
        x = rect.left() + rect.width() * min(1.0, start + (end - start) * ease(t))
        y = rect.center().y()
        painter.setPen(QPen(self._soft(70), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
        painter.setPen(QPen(self._accent, 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(rect.left(), y), QPointF(x, y))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._ink)
        painter.drawEllipse(QPointF(x, y), 6, 6)

    def _lights(self, painter, rect, style, t) -> None:
        y, start, end = rect.center().y(), 0.1, 0.62
        painter.setPen(QPen(self._soft(70), 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
        place = start + (end - start) * motion.smooth(t) if style == "glide" else end
        radius = 7 + (3 * math.sin(math.pi * t) if style == "pulse" else 0)
        painter.setPen(QPen(QColor("white"), 2))
        painter.setBrush(QColor.fromHsvF(place, 1, 1))
        painter.drawEllipse(QPointF(rect.left() + rect.width() * place, y), radius, radius)

    def _switch(self, painter, rect, style, t) -> None:
        track = QRectF(rect.center().x() - 21, rect.center().y() - 10, 42, 20)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._accent)
        painter.drawRoundedRect(track, 10, 10)
        place = motion.spring(t) if style == "spring" else motion.smooth(t)
        painter.setBrush(QColor("black" if self._accent.lightness() > 140 else "white"))
        painter.drawEllipse(QRectF(track.left() + 4 + place * 22, track.top() + 4, 12, 12))

    def _number(self, painter, rect, style, t) -> None:
        if style == "morph":
            painter.setPen(self._ink)
            x = rect.center().x() - painter.fontMetrics().horizontalAdvance("79%") / 2
            motion.paint_morph(painter, x, rect, "80%", "79%", t)
            return
        shown = motion.smooth(t)
        half = rect.height() / 2 if style == "roll" else 0
        painter.setClipRect(rect)
        whole = painter.opacity()
        painter.setPen(self._ink)
        center = Qt.AlignmentFlag.AlignCenter
        painter.setOpacity(whole * (1 - shown))
        painter.drawText(rect.translated(0, -half * shown), center, "80%")
        painter.setOpacity(whole * shown)
        painter.drawText(rect.translated(0, half * (1 - shown)), center, "79%")

    def _group(self, painter, rect, style, t) -> None:
        head = QRectF(rect.left(), rect.top(), rect.width(), 6)
        self._card(painter, head, self._soft(90))
        body = QRectF(rect.left(), head.bottom() + 2, rect.width(), rect.height() - 8)
        e = motion.smooth(t)
        if style == "unfold":
            body.setHeight(body.height() * e)
        elif style == "fade":
            painter.setOpacity(painter.opacity() * e)
        self._card(painter, body, self._accent)

    def _button(self, painter, rect, style, t) -> None:
        picture = self._picture(rect, lambda p, r: self._card(p, r, self._soft(60)))
        if style == "ripple":
            spot = QPointF(rect.width() / 2, rect.height() / 2)
            motion.paint_ripple(painter, picture, rect, t, spot)
        else:
            scale = 1.0 if style == NONE else motion.click_scale(style, t)
            motion.paint_pose(painter, picture, rect, motion.Pose(scale=scale))
