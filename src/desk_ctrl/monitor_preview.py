"""Escolha do monitor do Ambilight: um cartão por monitor, com a imagem dele ao vivo.

A imagem fica só na memória, já reduzida, e só é lida com a página à vista: não vai para arquivo
nem sai do computador.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Sequence

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, QSizeF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QImage,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
)
from PySide6.QtWidgets import QAbstractButton, QSizePolicy, QWidget

from desk_ctrl import motion
from desk_ctrl import screens as windows
from desk_ctrl.look import DARK as LOOK
from desk_ctrl.rgb_live import (
    GRID_H,
    GRID_W,
    AmbilightAnalyzer,
    AmbilightLook,
    ambilight_zone_bounds,
    keys_rgb,
)
from desk_ctrl.screens import Screen, pick

REFRESH_MS = 400  # o monitor escolhido ganha imagem nova neste prazo: 2,5 vezes por segundo
FIRST_MS = 60  # ao abrir, uma leitura por vez neste passo até todos terem imagem
REST = 3  # depois de cada leitura, a janela fica livre por 3 vezes o tempo que ela levou
MARK_MS = 130
GLIDE_MS = 200
GAP = 10  # entre um cartão e outro
THUMB = QSize(192, 108)  # 16:9; tela de outro formato cabe inteira, com sobra dos lados
PAD = 10
NOTE_GAP, NOTE_H, BAR_GAP, BAR_H, SWATCH_GAP = 10, 16, 6, 18, 3
WELL = "#111113"  # tela sem imagem
NO_IMAGE, OFF, NO_SCREEN = "Sem imagem", "Desligado", "Nenhum monitor"
NOTE_LIVE = "Cores que as luzes recebem agora."
NOTE_OFF = "Monitor escolhido desligado: as luzes seguem o principal."
NOTE_BLIND = "Sem imagem deste monitor agora."
NOTE_NONE = "Nenhum monitor encontrado."


def match_screen(screen: Screen, candidates: Sequence):
    """A tela do Qt que mostra `screen`: pelo aparelho e, se o Qt não o diz, pelo retângulo.

    O Qt dá o canto da tela em pontos físicos e o tamanho já dividido pela escala dela. Sem o
    canto igual, nenhuma serve: casar só pelo tamanho mostraria a tela de outro monitor.
    """
    for found in candidates:
        if found.name() == screen.device:
            return found
    x, y, width, height = screen.rect
    for found in candidates:
        area, ratio = found.geometry(), found.devicePixelRatio()
        wide, tall = area.width() * ratio, area.height() * ratio
        if (area.x(), area.y()) == (x, y) and abs(wide - width) <= 2 and abs(tall - height) <= 2:
            return found
    return None


def grab_screen(screen: Screen) -> QImage | None:
    """A imagem do monitor agora; None fora do Windows (nos testes) ou se ele não respondeu."""
    if QGuiApplication.platformName() != "windows":
        return None
    found = match_screen(screen, QGuiApplication.screens())
    if found is None:
        return None
    pixmap = found.grabWindow(0)
    return None if pixmap.isNull() else pixmap.toImage()


def frame_bytes(image: QImage) -> bytes:
    """Os 32x18 pontos BGRA que a análise do Ambilight recebe, sem misturar vizinhos."""
    small = image.scaled(
        GRID_W, GRID_H, Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.FastTransformation,
    ).convertToFormat(QImage.Format.Format_ARGB32)  # fmt: skip
    return bytes(small.constBits())[: GRID_W * GRID_H * 4]


def _sized(font: QFont, pixels: int) -> QFont:
    font = QFont(font)
    font.setPixelSize(pixels)
    return font


class MonitorCard(QAbstractButton):
    """Um monitor: a imagem dele, o nome e se é o principal. Todos do mesmo tamanho."""

    SIZE = QSize(THUMB.width() + 2 * PAD, THUMB.height() + 2 * PAD + 8 + 18 + 1 + 16)
    BADGE = 18

    def __init__(self, key: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.key = key
        self.name, self.detail, self.status = "", OFF, OFF
        self.live = False
        self.image: QImage | None = None  # já reduzida; a captura inteira não é guardada
        self._shape = (16, 9)  # largura e altura do monitor: a imagem nunca é esticada
        self._zone: str | None = None  # a parte marcada, só no monitor que as luzes seguem
        self._ring = False  # contorno de foco: só para quem chegou pelo teclado
        self._mark, self._fade = 0.0, 1.0
        self._marking = self._fading = None
        self.setCheckable(True)
        self.setFixedSize(self.SIZE)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)

    # -- o que mostra --

    def set_screen(self, screen: Screen | None, name: str = "") -> None:
        """`None`: o monitor não está ligado agora; o cartão fica, sem imagem."""
        self.live = screen is not None
        self.name = name or self.name or "Monitor escolhido"
        if screen is None:
            self.detail = OFF
            self.set_image(None)
        else:
            _x, _y, width, height = screen.rect
            if width > 0 and height > 0:
                self._shape = (width, height)
            kind = "Principal" if screen.primary else "Secundário"
            self.detail = f"{kind} · {width} × {height}"
            self.status = "" if self.image is not None else NO_IMAGE
        self.setAccessibleName(f"{self.name}, {self.detail}")
        self.setToolTip(self.name)
        self.update()

    def set_image(self, image: QImage | None) -> None:
        arrived = self.image is None and image is not None
        if image is None:
            self.image = None
        else:
            ratio = min(2.0, self.devicePixelRatioF())
            fit = self._fit()
            self.image = image.scaled(
                max(1, round(fit.width() * ratio)), max(1, round(fit.height() * ratio)),
                Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation,
            )  # fmt: skip
        self.status = "" if self.image is not None else NO_IMAGE if self.live else OFF
        if arrived and self.isVisible() and motion.enabled():  # entra sem estalo, no mesmo lugar
            self._fade = 0.0
            self._run("_fading", motion.ENTER_MS, lambda t: self._faded(motion.smooth(t)))
        self.update()

    def set_zone(self, zone: str | None) -> None:
        self._zone = zone
        self.update()

    def set_marked(self, on: bool) -> None:
        if on == self.isChecked():
            return
        self.setChecked(on)
        if self.isVisible() and motion.style("switches"):
            start = self._mark
            self._run(
                "_marking", MARK_MS,
                lambda t: self._marked(start + (float(on) - start) * motion.smooth(t)),
            )  # fmt: skip
        else:
            self._marked(float(on))

    def settle(self) -> None:
        """Encerra as animações já no desenho final: escondido, nada fica rodando."""
        for name in ("_marking", "_fading"):
            motion.halt(getattr(self, name))
            setattr(self, name, None)
        self._mark, self._fade = float(self.isChecked()), 1.0

    def _run(self, name: str, ms: int, step: Callable[[float], None]) -> None:
        motion.halt(getattr(self, name))
        setattr(self, name, motion.animate(self, ms, step, lambda: setattr(self, name, None)))

    def _marked(self, value: float) -> None:
        self._mark = value
        self.update()

    def _faded(self, value: float) -> None:
        self._fade = value
        self.update()

    # -- onde cada coisa fica --

    def thumb_rect(self) -> QRect:
        return QRect(PAD, PAD, THUMB.width(), THUMB.height())

    def _fit(self) -> QSizeF:
        """O maior retângulo com a proporção do monitor que cabe na miniatura."""
        width, height = self._shape
        scale = min(THUMB.width() / width, THUMB.height() / height)
        return QSizeF(width * scale, height * scale)

    def image_rect(self) -> QRectF | None:
        """Onde a imagem fica: na proporção do monitor (`Screen.rect`), centralizada."""
        if self.image is None:
            return None
        size = self._fit()
        box = QRectF(self.thumb_rect())
        return QRectF(
            box.center().x() - size.width() / 2, box.center().y() - size.height() / 2,
            size.width(), size.height(),
        )  # fmt: skip

    def zone_rect(self) -> QRectF | None:
        """A parte da tela que as luzes seguem, sobre a imagem; None se este não é o seguido."""
        area = self.image_rect()
        if area is None or self._zone is None:
            return None
        start, end = ambilight_zone_bounds(GRID_W, self._zone)
        left = area.left() + area.width() * start / GRID_W
        return QRectF(left, area.top(), area.width() * (end - start) / GRID_W, area.height())

    # -- mouse e teclado --

    def nextCheckState(self) -> None:
        """Quem marca é o `MonitorPicker`: clicar no já escolhido não o desmarca."""

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event) -> None:
        reasons = Qt.FocusReason
        self._ring = event.reason() in (
            reasons.TabFocusReason, reasons.BacktabFocusReason, reasons.ShortcutFocusReason,
        )  # fmt: skip
        super().focusInEvent(event)

    def sizeHint(self) -> QSize:
        return self.SIZE

    # -- desenho: tudo dentro do próprio cartão --

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        palette = self.palette()
        text = palette.color(QPalette.ColorRole.WindowText)
        accent = palette.color(QPalette.ColorRole.Accent)
        hint = QColor(LOOK.secondary)
        body = QRectF(self.rect())

        painter.setPen(QColor(LOOK.edge if self.underMouse() else LOOK.border))
        painter.setBrush(QColor(LOOK.page))
        painter.drawRoundedRect(body.adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
        if self._mark > 0:  # escolhido: borda mais grossa, na cor de destaque
            painter.setOpacity(self._mark)
            painter.setPen(QPen(accent, 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(body.adjusted(1, 1, -1, -1), 5, 5)
            painter.setOpacity(1.0)

        self._paint_thumb(painter, hint)

        left, top = PAD, PAD + THUMB.height() + 8
        room = THUMB.width() - self.BADGE - 8
        painter.setFont(_sized(self.font(), 13))
        painter.setPen(text)
        name = painter.fontMetrics().elidedText(self.name, Qt.TextElideMode.ElideRight, room)
        align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        painter.drawText(QRectF(left, top, room, 18), align, name)
        painter.setFont(_sized(self.font(), 12))
        painter.setPen(hint)
        detail = painter.fontMetrics().elidedText(self.detail, Qt.TextElideMode.ElideRight, room)
        painter.drawText(QRectF(left, top + 19, room, 16), align, detail)

        self._paint_badge(painter, QPointF(self.width() - PAD - self.BADGE / 2, top + 17.5), accent)

        if self.hasFocus() and self._ring:  # tracejado e por dentro: não parece a escolha
            ring = QPen(text, 2)
            ring.setDashPattern([3, 2])
            ring.setCapStyle(Qt.PenCapStyle.FlatCap)
            painter.setPen(ring)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(body.adjusted(4, 4, -4, -4), 3, 3)

    def _paint_thumb(self, painter: QPainter, hint: QColor) -> None:
        box = QRectF(self.thumb_rect())
        shape = QPainterPath()
        shape.addRoundedRect(box, 4, 4)
        painter.setClipPath(shape)
        painter.fillRect(box, QColor(WELL))
        area = self.image_rect()
        if area is None:
            painter.setFont(_sized(self.font(), 12))
            painter.setPen(hint)
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, self.status)
        else:
            painter.setOpacity(self._fade)
            painter.drawImage(area, self.image)
            zone = self.zone_rect()
            if zone is not None:
                veil = QColor(0, 0, 0, 165)  # o resto da tela fica escurecido
                painter.fillRect(
                    QRectF(area.left(), area.top(), zone.left() - area.left(), area.height()), veil
                )
                painter.fillRect(
                    QRectF(zone.right(), area.top(), area.right() - zone.right(), area.height()),
                    veil,
                )
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor(0, 0, 0, 150), 1))  # aparece em imagem clara
                painter.drawRect(zone.adjusted(2.5, 2.5, -2.5, -2.5))
                painter.setPen(QPen(QColor("#FFFFFF"), 2))
                painter.drawRect(zone.adjusted(1, 1, -1, -1))
            painter.setOpacity(1.0)
        painter.setClipping(False)

    def _paint_badge(self, painter: QPainter, center: QPointF, accent: QColor) -> None:
        """Bolinha de escolha: vazia, ou cheia com o visto. A marca não depende só da cor."""
        radius = self.BADGE / 2
        painter.setPen(QPen(QColor(LOOK.edge), 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(center, radius - 1, radius - 1)
        if self._mark <= 0:
            return
        painter.setOpacity(self._mark)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        painter.drawEllipse(center, radius, radius)
        tick = QPainterPath()
        tick.moveTo(center + QPointF(-4.2, 0.3))
        tick.lineTo(center + QPointF(-1.3, 3.2))
        tick.lineTo(center + QPointF(4.4, -3.0))
        ink = QColor("#000000" if accent.lightness() > 140 else "#FFFFFF")
        pen = QPen(ink, 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(tick)
        painter.setOpacity(1.0)


class MonitorPicker(QWidget):
    """Os cartões dos monitores e, embaixo, as 7 cores que as luzes recebem do escolhido.

    `chosen` é o código estável do monitor, ou vazio enquanto ninguém escolheu: aí vale o
    principal do Windows, e o cartão dele aparece marcado sem nada ser gravado.
    """

    changed = Signal()

    def __init__(
        self,
        chosen: str = "",
        zone: str = "full",
        screens: Callable[[], tuple[Screen, ...]] = lambda: windows.screens(),
        grab: Callable[[Screen], QImage | None] = lambda screen: grab_screen(screen),
    ) -> None:
        super().__init__()
        self.chosen, self.zone = chosen, zone
        self.cards: list[MonitorCard] = []
        self.followed: Screen | None = None  # o monitor que as luzes seguem agora
        self.colors: tuple[tuple[int, int, int], ...] = ()
        self.caption = NOTE_NONE
        self._screens, self._grab = screens, grab
        self._found: tuple[Screen, ...] = ()
        self._grids: dict[str, bytes] = {}  # os 32x18 pontos de cada monitor, para a conta
        self._analyzer = AmbilightAnalyzer()
        self._look = AmbilightLook()  # Intensidade e Saturação escolhidas na página
        self._linear: tuple = ()  # a última análise, em luz linear: muda só com imagem nova
        self._shown = self.colors  # as cores desenhadas: seguem `colors` com um deslize
        self._gliding = None
        self._synced = False  # os cartões já mostram a lista de `_found`
        self._turn = self._other = 0
        self._queue: list[str] = []  # ao abrir: quem ainda espera a primeira imagem
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._relist()

    # -- escolha --

    def set_zone(self, zone: str) -> None:
        if zone != self.zone:
            self.zone = zone
            self._follow()

    def set_look(self, look: AmbilightLook) -> None:
        """Os ajustes da luz mudaram: refaz as cores da última análise, sem ler a tela."""
        if look != self._look:
            self._look = look
            self._paint_colors(glide=False)  # quem arrasta o controle vê a cor na hora

    def _choose(self, card: MonitorCard) -> None:
        if card.isChecked():
            return
        self.chosen = card.key
        self._follow()
        self.changed.emit()

    def _card(self, key: str) -> MonitorCard | None:
        return next((card for card in self.cards if card.key == key), None)

    def _add(self, key: str) -> MonitorCard:
        card = MonitorCard(key, self)
        card.setProperty("live", self.property("live"))
        card.clicked.connect(lambda _checked=False, c=card: self._choose(c))
        self.cards.append(card)
        self._place()
        card.setVisible(True)
        self.updateGeometry()
        return card

    # -- monitores e imagens --

    def refresh(self) -> None:
        """Confere os monitores e lê a imagem de todos agora."""
        self._relist()
        for card in self.cards:
            self._capture(card)
        self._recolor()

    def _relist(self) -> None:
        found = tuple(self._screens())
        if not found and self._found:  # o Windows recusou agora: fica como está
            return
        if self._synced and found == self._found:  # nada ligou nem desligou
            return
        self._synced = True
        names: dict[str, int] = {}
        for index, screen in enumerate(found, 1):
            base = screen.name.strip() or f"Monitor {index}"  # o Windows não deu nome
            count = names[base] = names.get(base, 0) + 1
            name = base if count == 1 else f"{base} ({count})"  # dois do mesmo modelo
            (self._card(screen.key) or self._add(screen.key)).set_screen(screen, name)
        if self.chosen and self._card(self.chosen) is None:
            self._add(self.chosen)
        live = {screen.key for screen in found}
        for card in self.cards:
            if card.key not in live:  # desligado: o cartão fica, e a escolha também
                card.set_screen(None)
                self._grids.pop(card.key, None)
        self._found = found
        self._follow()

    def _follow(self) -> None:
        followed = pick(self.chosen, self._found)
        if followed != self.followed:
            self._analyzer = AmbilightAnalyzer()
        self.followed = followed
        marked = self.chosen or (followed.key if followed else "")
        for card in self.cards:
            card.set_marked(card.key == marked)
            card.set_zone(self.zone if followed and card.key == followed.key else None)
        self._recolor()

    def _capture(self, card: MonitorCard) -> None:
        screen = next((s for s in self._found if s.key == card.key), None)
        if screen is None:
            return
        try:
            image = self._grab(screen)
        except (OSError, RuntimeError):  # a captura falhou: o cartão avisa e a página segue
            image = None
        if image is None or image.isNull():
            card.set_image(None)
            self._grids.pop(card.key, None)
        else:
            card.set_image(image)
            self._grids[card.key] = frame_bytes(image)

    def _recolor(self) -> None:
        """As cores da faixa: a mesma conta que as teclas recebem, do monitor seguido."""
        grid = self._grids.get(self.followed.key) if self.followed else None
        self._linear = ()
        if grid:
            self._linear = self._analyzer.process(grid, time.monotonic(), self.zone).zones
        if self.followed is None:
            self.caption = NOTE_NONE
        elif self.chosen and self.followed.key != self.chosen:
            self.caption = NOTE_OFF
        else:
            self.caption = NOTE_LIVE if grid else NOTE_BLIND
        self.setAccessibleDescription(self.caption)
        self._paint_colors()

    def _paint_colors(self, glide: bool = True) -> None:
        """A saída da última análise com os ajustes de agora; a análise não é refeita."""
        colors = tuple(keys_rgb(zone, self._look) for zone in self._linear)
        before, self.colors = self._shown, colors
        motion.halt(self._gliding)
        self._gliding = None
        moving = glide and self.isVisible() and motion.style("lights")
        if before and colors and before != colors and moving:
            self._gliding = motion.animate(
                self, GLIDE_MS, lambda t: self._glide(before, motion.smooth(t)), self._glided
            )
        else:
            self._shown = colors
        self.update()

    def _glide(self, before: tuple, t: float) -> None:
        self._shown = tuple(
            tuple(round(a + (b - a) * t) for a, b in zip(old, new, strict=True))
            for old, new in zip(before, self.colors, strict=True)
        )
        self.update()

    def _glided(self) -> None:
        self._gliding, self._shown = None, self.colors

    # -- ritmo: só com a página à vista --

    def _tick(self) -> None:
        # Antes de cada leitura: com a lista velha, o cartão de um monitor que acabou de sair
        # mostraria a tela do que ficou no lugar dele.
        self._relist()
        card = self._next()
        cost = 0.0
        if card is not None:  # um monitor por vez: a janela nunca espera duas capturas seguidas
            began = time.perf_counter()
            self._capture(card)
            cost = time.perf_counter() - began
            if self.followed is not None and card.key == self.followed.key:
                self._recolor()
        # Em PC lento a prévia atrasa, mas a janela não trava: há folga depois de cada leitura.
        # O prazo conta do começo da leitura: por isso entra o tempo dela mais a folga.
        slow = round(cost * 1000 * (1 + REST))
        pace = max(FIRST_MS if self._queue else REFRESH_MS // 2, slow)
        if pace != self._timer.interval():  # mudar o prazo recomeça a contagem: só quando muda
            self._timer.setInterval(pace)

    def _next(self) -> MonitorCard | None:
        """De quem é a vez: o seguido uma vez sim, uma não; os outros se revezam no intervalo.

        Com 2 monitores ou com 6, são no máximo 5 leituras por segundo: o custo não cresce.
        """
        live = {card.key: card for card in self.cards if card.live}
        while self._queue:
            card = live.get(self._queue.pop(0))
            if card is not None:
                return card
        main = live.pop(self.followed.key, None) if self.followed is not None else None
        others = list(live.values())
        self._turn += 1
        if main is not None and self._turn % 2:
            return main
        if not others:
            return None
        self._other += 1
        return others[self._other % len(others)]

    def showEvent(self, event) -> None:
        super().showEvent(event)
        first = self.followed.key if self.followed is not None else ""
        keys = [card.key for card in self.cards if card.live]
        self._queue = sorted(keys, key=lambda key: key != first)  # o seguido primeiro
        self._turn = 0
        self._timer.start(0)

    def hideEvent(self, event) -> None:
        self._timer.stop()
        motion.halt(self._gliding)
        self._gliding, self._shown = None, self.colors
        for card in self.cards:
            card.settle()
        super().hideEvent(event)

    # -- lugar de cada coisa: a altura só depende da largura e de quantos cartões há --

    def _columns(self, width: int) -> int:
        return max(1, (width + GAP) // (MonitorCard.SIZE.width() + GAP))

    def _cards_height(self, width: int) -> int:
        rows = max(1, math.ceil(len(self.cards) / self._columns(width)))
        return rows * MonitorCard.SIZE.height() + (rows - 1) * GAP

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._cards_height(width) + NOTE_GAP + NOTE_H + BAR_GAP + BAR_H

    def sizeHint(self) -> QSize:
        count = max(1, len(self.cards))
        width = count * MonitorCard.SIZE.width() + (count - 1) * GAP
        return QSize(width, self.heightForWidth(width))

    def minimumSizeHint(self) -> QSize:
        return QSize(MonitorCard.SIZE.width(), self.sizeHint().height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place()

    def _place(self) -> None:
        columns = self._columns(self.width())
        size = MonitorCard.SIZE
        for index, card in enumerate(self.cards):
            row, column = divmod(index, columns)
            card.move(column * (size.width() + GAP), row * (size.height() + GAP))

    def swatch_rects(self) -> list[QRect]:
        """As 7 casas da faixa, da esquerda para a direita, na largura toda."""
        top = self._cards_height(self.width()) + NOTE_GAP + NOTE_H + BAR_GAP
        step = (self.width() + SWATCH_GAP) / 7
        return [
            QRect(round(i * step), top, round((i + 1) * step) - round(i * step) - SWATCH_GAP, BAR_H)
            for i in range(7)
        ]

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.cards:  # guarda o lugar do primeiro cartão
            painter.setPen(QColor(LOOK.border))
            size = MonitorCard.SIZE
            place = QRectF(0.5, 0.5, size.width() - 1, size.height() - 1)
            painter.drawRoundedRect(place, 6, 6)
            painter.setFont(_sized(self.font(), 12))
            painter.setPen(QColor(LOOK.secondary))
            painter.drawText(place, Qt.AlignmentFlag.AlignCenter, NO_SCREEN)
        top = self._cards_height(self.width()) + NOTE_GAP
        painter.setFont(_sized(self.font(), 12))
        painter.setPen(QColor(LOOK.secondary))
        note = painter.fontMetrics().elidedText(
            self.caption, Qt.TextElideMode.ElideRight, self.width()
        )
        align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        painter.drawText(QRectF(0, top, self.width(), NOTE_H), align, note)
        for index, rect in enumerate(self.swatch_rects()):
            painter.setPen(QColor(128, 128, 128))  # aparece no preto e no branco
            painter.setBrush(
                QColor(*self._shown[index]) if self._shown else QColor(LOOK.page)
            )
            painter.drawRoundedRect(QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
