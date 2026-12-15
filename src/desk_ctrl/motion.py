"""Animações da interface: uma escolha por bloco (ver `motion_blocks`) e o modo lite, sem nenhuma.

Toda animação é curta, só muda o desenho e nunca o valor: um controle que desliza já vale o
número final, e um quadro que entra já está no lugar dele.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from typing import NamedTuple

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap, QRegion
from PySide6.QtWidgets import QGraphicsEffect, QPushButton, QWidget

from desk_ctrl.motion_blocks import NONE, default_for

ENTER_MS = 220
SWAP_MS = 240
GLIDE_MS = 260
CLICK_MS = 200
MERGE_MS = 460
STAGGER_MS = 35  # entre um aparelho e o seguinte
REACH = 24  # até onde um quadro animado pode passar da própria borda

allowed = True  # os testes desligam: cobram o resultado na hora
_lite = False
_chosen: dict[str, str] = {}


def configure(lite: bool, motions: dict[str, str]) -> None:
    global _lite, _chosen
    _lite, _chosen = lite, dict(motions)


def enabled() -> bool:
    return allowed and not _lite


def style(block: str) -> str:
    """A animação escolhida para o bloco, ou "" se ele não anima."""
    if not enabled():
        return ""
    chosen = _chosen.get(block) or default_for(block)
    return "" if chosen == NONE else chosen


def smooth(t: float) -> float:
    return 1 - (1 - t) ** 3


def spring(t: float) -> float:
    """Passa um pouco do ponto e volta."""
    return 1 + 2.7 * (t - 1) ** 3 + 1.7 * (t - 1) ** 2


class Pose(NamedTuple):
    opacity: float = 1.0
    dx: float = 0.0
    dy: float = 0.0
    scale: float = 1.0


def enter_pose(kind: str, t: float) -> Pose:
    """Como um quadro que está entrando aparece no instante `t` (0 a 1)."""
    e = smooth(t)
    if kind == "up":
        return Pose(e, dy=14 * (1 - e))
    if kind == "side":
        return Pose(e, dx=-20 * (1 - e))
    if kind == "pop":
        return Pose(min(1.0, t * 2.5), scale=0.82 + 0.18 * spring(t))
    return Pose(e)


def click_scale(kind: str, t: float) -> float:
    wave = math.sin(math.pi * t)
    return 1 - 0.09 * wave if kind == "press" else 1 + 0.08 * wave


def animate(
    owner: QObject, ms: int, step: Callable[[float], None], done: Callable[[], None] | None = None
) -> QVariantAnimation:
    """Chama `step` com 0 a 1 e, no fim, `done`. Morre junto com `owner`."""
    run = QVariantAnimation(owner)
    run.setDuration(ms)
    run.setStartValue(0.0)
    run.setEndValue(1.0)
    run.setEasingCurve(QEasingCurve.Type.Linear)
    run.valueChanged.connect(step)
    if done is not None:
        run.finished.connect(done)
    run.finished.connect(run.deleteLater)
    run.start()
    return run


def halt(run: QVariantAnimation | None) -> None:
    """Para sem avisar ninguém."""
    if run is not None:
        run.blockSignals(True)
        run.stop()
        run.deleteLater()


# (pintor, imagem do widget agora, área dele, instante)
Paint = Callable[[QPainter, QPixmap, QRectF, float], None]


class _Effect(QGraphicsEffect):
    """Redesenha o widget por `paint` enquanto a animação dura; some no fim."""

    def __init__(self, widget: QWidget, paint: Paint, reach: int) -> None:
        super().__init__(widget)
        self._paint, self._reach = paint, reach
        self.t = 0.0
        self.run: QVariantAnimation | None = None

    def set_t(self, t: float) -> None:
        self.t = t
        self.update()

    def boundingRectFor(self, rect: QRectF) -> QRectF:
        r = self._reach
        return rect.adjusted(-r, -r, r, r)

    def draw(self, painter: QPainter) -> None:
        pixmap = self.sourcePixmap(
            Qt.CoordinateSystem.LogicalCoordinates, None, QGraphicsEffect.PixmapPadMode.NoPad
        )
        if pixmap.isNull():
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._paint(painter, pixmap, self.sourceBoundingRect(), self.t)
        painter.restore()


def finish(widget: QWidget) -> None:
    """Encerra a animação do widget já no desenho final."""
    effect = widget.graphicsEffect()
    if isinstance(effect, _Effect):
        halt(effect.run)
        widget.setGraphicsEffect(None)


def finish_inside(widget: QWidget) -> None:
    finish(widget)
    for child in widget.findChildren(QWidget):
        finish(child)


def _busy_above(widget: QWidget) -> bool:
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent.graphicsEffect(), _Effect):
            return True
        parent = parent.parentWidget()
    return False


def play(widget: QWidget, paint: Paint, ms: int, delay: int = 0, reach: int = REACH) -> bool:
    """Anima o desenho do widget. O Qt não aceita um efeito dentro do outro: vale o de fora."""
    if not widget.isVisible() or _busy_above(widget):
        return False
    finish_inside(widget)
    effect = _Effect(widget, paint, reach)
    total = delay + ms
    widget.setGraphicsEffect(effect)
    effect.run = animate(
        widget,
        total,
        lambda value: effect.set_t(max(0.0, value * total - delay) / ms),
        lambda: finish(widget),
    )
    return True


def paint_pose(painter: QPainter, pixmap: QPixmap, rect: QRectF, pose: Pose) -> None:
    painter.setOpacity(painter.opacity() * max(0.0, min(1.0, pose.opacity)))
    center = rect.center()
    painter.translate(center.x() + pose.dx, center.y() + pose.dy)
    painter.scale(pose.scale, pose.scale)
    painter.translate(-center.x(), -center.y())
    painter.drawPixmap(rect.topLeft(), pixmap)


def enter(widget: QWidget, kind: str, delay: int = 0) -> bool:
    return bool(kind) and play(
        widget,
        lambda painter, pixmap, rect, t: paint_pose(painter, pixmap, rect, enter_pose(kind, t)),
        ENTER_MS,
        delay,
    )


def _paint_at(
    painter: QPainter, pixmap: QPixmap, rect: QRectF, opacity: float, dx: float, dy: float
) -> None:
    painter.save()
    painter.setOpacity(opacity)
    painter.drawPixmap(rect.topLeft() + QPointF(dx, dy), pixmap)
    painter.restore()


def paint_swap(
    painter: QPainter, before: QPixmap, now: QPixmap, rect: QRectF, t: float, kind: str,
    forward: bool = True,
) -> None:  # fmt: skip
    """A passagem de `before` para `now` no mesmo espaço."""
    painter.setClipRect(rect)
    e = smooth(t)
    if kind == "side":
        way = rect.width() * (1 if forward else -1)
        _paint_at(painter, before, rect, 1.0, -way * e, 0)
        _paint_at(painter, now, rect, 1.0, way * (1 - e), 0)
    elif kind == "up":
        _paint_at(painter, before, rect, max(0.0, 1 - t * 2.5), 0, 0)
        _paint_at(painter, now, rect, e, 0, (18 if forward else -18) * (1 - e))
    elif kind == "circle":
        # O de fora e o de dentro nunca se sobrepõem: sobre o vidro, os dois textos apareceriam.
        origin = QPointF(rect.left() + rect.width() * 0.8, rect.top() + min(20, rect.height() / 4))
        radius = math.hypot(rect.width(), rect.height()) * e
        inside, outside = QPainterPath(), QPainterPath()
        inside.addEllipse(origin, radius, radius)
        outside.addRect(rect)
        for pixmap, area in ((before, outside.subtracted(inside)), (now, inside)):
            painter.save()
            painter.setClipPath(area, Qt.ClipOperation.IntersectClip)
            painter.drawPixmap(rect.topLeft(), pixmap)
            painter.restore()
    else:
        _paint_at(painter, before, rect, 1 - e, 0, 0)
        _paint_at(painter, now, rect, e, 0, 0)


def swap(widget: QWidget, kind: str, change: Callable[[], None], forward: bool = True) -> None:
    """Faz `change` (que muda o que o widget mostra) com uma passagem do antes para o depois."""
    if not kind or not widget.isVisible() or _busy_above(widget):
        change()
        return
    finish_inside(widget)
    before = widget.grab()
    change()
    play(
        widget,
        lambda painter, now, rect, t: paint_swap(painter, before, now, rect, t, kind, forward),
        SWAP_MS,
        reach=0,
    )


# -- bolinha dos controles --


class Knob(QObject):
    """Tamanho da bolinha de um controle e o pequeno atraso com que ela segue o valor.

    Cresce com o mouse em cima e ao segurar. `chase(dt)` é do controle: anda o desenho um passo
    na direção do valor e diz se ainda falta andar.
    """

    def __init__(
        self, widget: QWidget, chase: Callable[[float], bool] | None = None,
        hover: float = 1.15, held: float = 1.32,
    ) -> None:  # fmt: skip
        super().__init__(widget)
        self._widget, self._chase = widget, chase
        self._sizes = (1.0, hover, held)
        self.scale = 1.0
        self._hover = self._held = False
        self._timer = QTimer(self, interval=16)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)
        self._last = 0.0

    def set_hover(self, on: bool) -> None:
        self._hover = on
        self.kick()

    def set_held(self, on: bool) -> None:
        self._held = on
        self.kick()

    def kick(self) -> None:
        if not self._timer.isActive():
            self._last = time.perf_counter()
            self._timer.start()

    def _tick(self) -> None:
        now = time.perf_counter()
        dt = max(0.001, min(0.05, now - self._last))
        self._last = now
        moving = self._chase(dt) if self._chase is not None else False
        rest, hover, held = self._sizes
        target = held if self._held else hover if self._hover else rest
        if not style("knobs"):
            target = rest
        self.scale += (target - self.scale) * min(1.0, dt * 18)
        if abs(target - self.scale) < 0.004:
            self.scale = target
            if not moving:
                self._timer.stop()
        self._widget.update()


def follow(shown: float, target: float, dt: float) -> float | None:
    """Um passo do desenho atrás do valor (uns 45 ms de atraso); None quando já chegou."""
    shown += (target - shown) * min(1.0, dt * 22)
    return None if abs(target - shown) < 0.002 * max(1.0, abs(target)) + 0.01 else shown


def knob_shape(
    center: QPointF, radius: float, track: float, left: bool = True, right: bool = False,
    bend: float = 150.0, start: float | None = None, end: float | None = None,
) -> QPainterPath:  # fmt: skip
    """Bolinha que se liga à linha como uma gota: curvas suaves de cada lado pedido.

    `track` é a meia altura da linha. A curva sai do círculo no ângulo `bend` e encosta na linha
    reta, sem quina. `start` e `end` são as pontas da linha: o pescoço não passa delas.
    """
    r, h = radius, track
    a = math.radians(bend)
    top_y = -r * math.sin(a)
    reach = (r * math.sin(a) - h) / math.sin(a)  # da junção até onde a tangente toca a linha
    if reach <= 0.5:
        path = QPainterPath()
        path.addEllipse(center, r, r)
        return path
    joint = QPointF(r * math.cos(a), top_y)  # lado esquerdo, em cima
    control = QPointF(joint.x() - reach * math.sin(a), -h)
    foot = QPointF(control.x() - max(reach * 1.5, r * 1.1), -h)  # pescoço longo: gota marcada
    box = QRectF(-r, -r, 2 * r, 2 * r)

    def mirror(point: QPointF, x: bool = False, y: bool = False) -> QPointF:
        return QPointF(-point.x() if x else point.x(), -point.y() if y else point.y())

    def neck(edge: float | None, sign: int) -> tuple[QPointF, QPointF]:
        if edge is None:
            return control, foot
        limit = -max((center.x() - edge) * sign, -joint.x())
        return QPointF(max(control.x(), limit), -h), QPointF(max(foot.x(), limit), -h)

    (left_control, left_foot), (right_control, right_foot) = neck(start, 1), neck(end, -1)

    path = QPainterPath()
    if left:
        path.moveTo(mirror(left_foot, y=True))
        path.lineTo(left_foot)
        path.quadTo(left_control, joint)
    else:
        path.arcMoveTo(box, 180)
    up = bend if left else 180
    down = 180 - bend if right else 0
    path.arcTo(box, up, -(up - down))
    if right:
        path.quadTo(mirror(right_control, x=True), mirror(right_foot, x=True))
        path.lineTo(mirror(right_foot, x=True, y=True))
        path.quadTo(mirror(right_control, x=True, y=True), mirror(joint, x=True, y=True))
    end = 360 - bend if left else 180
    begin = -down
    path.arcTo(box, begin, -(begin - (end - 360)))
    if left:
        path.quadTo(mirror(left_control, y=True), mirror(left_foot, y=True))
    path.closeSubpath()
    circle = QPainterPath()  # perto da ponta o pescoço encolhe e o círculo continua inteiro
    circle.addEllipse(QPointF(0, 0), r, r)
    return path.united(circle).translated(center)


def paint_morph(painter: QPainter, x: float, area: QRectF, old: str, new: str, t: float) -> None:
    """`old` vira `new` a partir de `x`: só os caracteres que mudam se transformam."""
    start = 0
    while start < min(len(old), len(new)) and old[start] == new[start]:
        start += 1
    end = 0
    while end < min(len(old), len(new)) - start and old[-1 - end] == new[-1 - end]:
        end += 1
    keep, tail = new[:start], new[len(new) - end :]
    gone, come = old[start : len(old) - end], new[start : len(new) - end]
    metrics, e = painter.fontMetrics(), smooth(t)
    middle_y = area.center().y()
    left = QRectF(x, area.top(), area.right() - x, area.height())
    painter.drawText(left, Qt.AlignmentFlag.AlignVCenter, keep)
    mx = x + metrics.horizontalAdvance(keep)
    whole = painter.opacity()
    for text, opacity, scale in ((gone, 1 - e, 1 - 0.5 * e), (come, e, 1.5 - 0.5 * e)):
        width = metrics.horizontalAdvance(text)
        if not text or opacity <= 0:
            continue
        painter.save()
        painter.setOpacity(whole * opacity)
        painter.translate(mx + width / 2, middle_y)
        painter.scale(scale, scale)
        box = QRectF(-width / 2 - 2, -area.height() / 2, width + 4, area.height())
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()
    moved = metrics.horizontalAdvance(gone) + (
        metrics.horizontalAdvance(come) - metrics.horizontalAdvance(gone)) * e  # fmt: skip
    rest = QRectF(mx + moved, area.top(), area.right(), area.height())
    painter.drawText(rest, Qt.AlignmentFlag.AlignVCenter, tail)


# -- juntar quadros --


def merge(
    widget: QWidget, change: Callable[[], None], pieces: Callable[[], list[QWidget]],
    joining: bool, goal: Callable[[], QWidget | None] = lambda: None,
) -> None:  # fmt: skip
    """Os quadros de `pieces` se juntam e viram o que `change` mostra (ou o contrário).

    Com `goal` (um controle do quadro único), o primeiro para com o controle igual dele no mesmo
    lugar: na troca, as duas barras coincidem e não aparecem duas.
    """
    if not style("monitors") or not widget.isVisible() or _busy_above(widget):
        change()
        return
    finish_inside(widget)

    def place(piece: QWidget) -> QRectF:
        return QRectF(piece.geometry()).translated(
            QPointF(piece.parentWidget().mapTo(widget, QPoint(0, 0))))  # fmt: skip

    def arrange() -> None:  # a página que acabou de aparecer ainda não foi arrumada
        current = getattr(widget, "currentWidget", lambda: None)()
        if current is not None:
            current.setGeometry(widget.contentsRect())
            if current.layout() is not None:
                current.layout().activate()

    def cards() -> list[QWidget]:
        return [piece for piece in pieces() if not piece.isHidden()]

    def rows(card: QWidget) -> list[QWidget]:
        """Os controles do quadro que têm par no outro: esses não piscam na troca."""
        target = goal()
        if target is None:
            return []
        found = card.findChildren(type(target), options=Qt.FindChildOption.FindDirectChildrenOnly)
        return sorted((row for row in found if not row.isHidden()), key=lambda row: row.y())

    def layer(card: QWidget, draw: Callable[[QPixmap], None]) -> QPixmap:
        ratio = card.devicePixelRatioF()
        pixmap = QPixmap(round(card.width() * ratio), round(card.height() * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.GlobalColor.transparent)
        draw(pixmap)
        return pixmap

    def content(card: QWidget, children: list[QWidget]) -> QPixmap:
        def draw(pixmap: QPixmap) -> None:
            for child in children:
                child.render(pixmap, child.pos(), QRegion(), QWidget.RenderFlag.DrawChildren)

        return layer(card, draw)

    def frame(card: QWidget) -> QPixmap:  # só o fundo e a borda, sem o que há dentro
        flags = QWidget.RenderFlag.DrawWindowBackground
        return layer(card, lambda pixmap: card.render(pixmap, QPoint(), QRegion(), flags))

    def inside_of(card: QWidget) -> list[QWidget]:
        found = card.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
        return [child for child in found if not child.isHidden()]

    arrange()
    target = goal()
    if joining:
        parts = cards()
        if not parts:
            return change()
        first = parts[0]
        first_place, others = place(first), [(p.grab(), place(p)) for p in parts[1:]]
        paired = rows(first)
        back = frame(first)
        kept = content(first, paired)
        old = content(first, [c for c in inside_of(first) if c not in paired])
        change()
        if (layout := widget.layout()) is not None:
            layout.activate()
        arrange()
        if target is None:
            return
        single = target.parentWidget()
        single_place = place(single)
        new = content(
            single, [c for c in inside_of(single) if c not in rows(single)[: len(paired)]]
        )
    else:
        if target is None:
            return change()
        single = target.parentWidget()
        single_place, whole_rows, whole_inside = place(single), rows(single), inside_of(single)
        shot = {child: content(single, [child]) for child in whole_inside}
        change()
        arrange()
        parts = cards()
        if not parts:
            return
        first = parts[0]
        first_place, others = place(first), [(p.grab(), place(p)) for p in parts[1:]]
        paired = rows(first)
        back = frame(first)
        kept = content(first, paired)
        old = content(first, [c for c in inside_of(first) if c not in paired])

        def rest(pixmap: QPixmap) -> None:
            with QPainter(pixmap) as painter:
                for child in whole_inside:
                    if child not in whole_rows[: len(paired)]:
                        painter.drawPixmap(0, 0, shot[child])

        new = layer(single, rest)

    # Onde o topo do primeiro quadro fica quando os controles dele encontram os do quadro único.
    meeting = single_place.center().y() - first_place.height() / 2
    if paired and target is not None:
        meeting = single_place.top() + target.y() - paired[0].y()

    def stretched(painter: QPainter, pixmap: QPixmap, box: QRectF) -> None:
        """O fundo do quadro em outra altura, sem deformar os cantos."""
        ratio, cap = pixmap.devicePixelRatio(), 10.0
        height = pixmap.height() / ratio
        for source, size, top, tall in (
            (0.0, cap, box.top(), cap),
            (cap, height - 2 * cap, box.top() + cap, box.height() - 2 * cap),
            (height - cap, cap, box.bottom() - cap, cap),
        ):
            painter.drawPixmap(
                QRectF(box.left(), top, box.width(), tall), pixmap,
                QRectF(0, source * ratio, pixmap.width(), size * ratio))  # fmt: skip

    def paint(painter: QPainter, now: QPixmap, rect: QRectF, t: float) -> None:
        together = smooth(t) if joining else 1 - smooth(t)  # 0: separados; 1: juntos
        travel = min(1.0, together / 0.65)  # primeiro um se joga para dentro do outro...
        grow = smooth(max(0.0, (together - 0.65) / 0.35))  # ...depois o quadro cresce
        top = QRectF(first_place)
        top.moveTop(first_place.top() + (meeting - first_place.top()) * travel)
        box = QRectF(
            top.left(), top.top() + (single_place.top() - top.top()) * grow,
            top.width(), top.height() + (single_place.height() - top.height()) * grow)  # fmt: skip
        ratio = now.devicePixelRatio()
        sheet = QPixmap(round(rect.width() * ratio), round(rect.height() * ratio))
        sheet.setDevicePixelRatio(ratio)
        sheet.fill(Qt.GlobalColor.transparent)
        with QPainter(sheet) as inside:
            inside.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            for pixmap, spot in others:  # entram por baixo do primeiro, sem sumir antes
                y = spot.top() + (meeting - spot.top()) * travel
                hidden = QPainterPath()
                hidden.addRect(rect)
                cover = QPainterPath()
                cover.addRoundedRect(box, 8, 8)
                inside.save()
                inside.setClipPath(hidden.subtracted(cover))
                inside.drawPixmap(QPointF(spot.left(), y), pixmap)
                inside.restore()
            stretched(inside, back, box)
            inside.setClipRect(box)
            inside.drawPixmap(top.topLeft(), kept)
            for pixmap, spot, opacity in (
                (old, top.topLeft(), 1 - grow * 2),
                (new, single_place.topLeft(), grow * 2 - 1),
            ):
                if opacity > 0:
                    inside.setOpacity(min(1.0, opacity))
                    inside.drawPixmap(spot, pixmap)
        painter.drawPixmap(rect.topLeft(), sheet)

    play(widget, paint, MERGE_MS, reach=0)


# -- clique --


def paint_ripple(painter: QPainter, pixmap: QPixmap, rect: QRectF, t: float, spot: QPointF) -> None:
    image = QPixmap(pixmap)  # a onda fica só onde o botão tem desenho
    with QPainter(image) as inside:
        inside.setRenderHint(QPainter.RenderHint.Antialiasing)
        inside.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
        inside.setPen(Qt.PenStyle.NoPen)
        inside.setBrush(QColor(128, 128, 128, round(130 * (1 - t))))
        radius = 4 + smooth(t) * math.hypot(rect.width(), rect.height())
        inside.drawEllipse(spot, radius, radius)
    painter.drawPixmap(rect.topLeft(), image)


def click(widget: QWidget, spot: QPointF) -> None:
    kind = style("buttons")
    if kind == "ripple":
        play(widget, lambda p, pix, r, t: paint_ripple(p, pix, r, t, spot), CLICK_MS + 120)
    elif kind:
        play(
            widget,
            lambda p, pix, r, t: paint_pose(p, pix, r, Pose(scale=click_scale(kind, t))),
            CLICK_MS,
        )


class ClickMotion(QObject):
    """Anima os botões em que for instalado."""

    def watch(self, *buttons: QPushButton) -> None:
        for button in buttons:
            if not button.property("clickMotion"):
                button.setProperty("clickMotion", True)
                button.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        if (
            event.type() == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.LeftButton
            and watched.isEnabled()
        ):
            click(watched, event.position())
        return False


class Ghost(QWidget):
    """Foto do painel que termina a saída dele: a janela de verdade já fechou, sem esperar."""

    MS = 130

    def __init__(self, owner: QWidget) -> None:
        super().__init__(
            owner,  # morre com ele: solta, a janela caía junto com a animação no meio
            Qt.WindowType.ToolTip
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._pixmap = QPixmap()
        self._run: QVariantAnimation | None = None

    def leave(self, pixmap: QPixmap, place, drop: int) -> None:
        self.clear()
        self._pixmap = pixmap
        self.setGeometry(place)
        self.setWindowOpacity(1.0)
        self.show()
        self.repaint()  # na tela antes de o painel sumir

        def step(t: float) -> None:
            self.setWindowOpacity(1 - t)
            self.move(place.x(), place.y() + round(drop * t * t))

        self._run = animate(self, self.MS, step, self.clear)

    def clear(self) -> None:
        run, self._run = self._run, None
        halt(run)
        self.hide()
        self._pixmap = QPixmap()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(self.rect()), 8, 8)
        painter.setClipPath(shape)
        painter.drawPixmap(self.rect(), self._pixmap)
