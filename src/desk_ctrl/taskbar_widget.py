"""Widget dentro da barra de tarefas: glifo do tipo + % de cada dispositivo (como o original)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from PySide6.QtCore import QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QMouseEvent,
    QPainter,
    QWheelEvent,
)
from PySide6.QtWidgets import QMenu, QWidget

from desk_ctrl import motion
from desk_ctrl.charge_badge import bolt_path, clip_around, draw_bolt
from desk_ctrl.device_view import ICON_FONTS, glyph_for
from desk_ctrl.identity import TASKBAR_WINDOW_TITLE
from desk_ctrl.look import look
from desk_ctrl.monitor import MAX_DEVICES, DeviceStatus
from desk_ctrl.taskbar import (
    Rect,
    TaskbarInfo,
    embed_in_taskbar,
    find_taskbar,
    redraw_window,
    taskbar_uses_light_theme,
    widget_logical_rect,
    widget_origin,
)
from desk_ctrl.visual import (
    COLOR_LOW_ON_DARK,
    DEFAULT_VISUAL,
    VISUAL_CLASSICO,
    make_font,
    metrics_for,
    theme_colors,
)
from desk_ctrl.wheel import WheelSteps

# (janela do widget, janela da barra, x, y, largura, altura) -> encaixou?
Embedder = Callable[[int, int, int, int, int, int], bool]
# (janela do widget) -> pediu o redesenho ao Windows?
Redrawer = Callable[[int], bool]

MAX_ITEMS = MAX_DEVICES
HEIGHT = 32
PADDING = 8
POLL_MS = 500
HOVER_MS = 120

TEXT_ON_DARK = QColor("#ffffff")
TEXT_ON_LIGHT = QColor("#1a1a1a")
LOW_ON_DARK = COLOR_LOW_ON_DARK


@dataclass(frozen=True)
class Item:
    glyph: str
    text: str
    color: QColor
    charging: bool = False  # raio no canto do ícone
    key: str = field(default="", compare=False)  # id do aparelho
    level: int = field(default=0, compare=False)  # a linha embaixo, no Moderno


def build_items(
    statuses: list[DeviceStatus],
    threshold: int,
    light_theme: bool,
    visual: str = VISUAL_CLASSICO,
) -> list[Item]:
    base = TEXT_ON_LIGHT if light_theme else TEXT_ON_DARK
    theme = theme_colors(dark=not light_theme, visual=visual)
    low = theme.low_on_bar
    items: list[Item] = []
    for status in statuses[:MAX_ITEMS]:
        device = status.device
        if status.asleep:
            color = QColor(base)
            color.setAlpha(130)  # leitura velha: apagado
        elif device.level <= threshold:
            color = low
        else:
            color = base
        charging = device.charging and not status.asleep
        text = f"{device.level}%"
        items.append(Item(glyph_for(device), text, color, charging, device.id, device.level))
    return items


class TaskbarWidget(QWidget):
    """Janela filha da barra de tarefas (`Shell_TrayWnd`), à esquerda da bandeja, como o original.

    Por ser filha, acompanha a barra: no auto-ocultar e em tela cheia some e volta com ela.
    Um timer confere a posição (a bandeja muda de largura) e se a barra ainda é a mesma: se o
    Explorer reiniciar, a barra é recriada e a janela antiga morre junto; aí ela é recriada.
    """

    clicked = Signal()
    scrolled = Signal(int)  # roda do mouse: dentes, positivo para cima

    def __init__(
        self,
        finder: Callable[[], TaskbarInfo | None] = find_taskbar,
        light_theme: Callable[[], bool] = taskbar_uses_light_theme,
        embed: Embedder = embed_in_taskbar,
        interval_ms: int = POLL_MS,
        visual: str = DEFAULT_VISUAL,
        redraw: Redrawer = redraw_window,
    ) -> None:
        self._steps = WheelSteps()
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle(TASKBAR_WINDOW_TITLE)
        self._finder = finder
        self._light_theme = light_theme
        self._embed = embed
        self._redraw = redraw
        self._taskbar_hwnd = 0  # barra em que a janela está encaixada
        self._placed: tuple[TaskbarInfo, int, int, int, int] | None = None  # último encaixe
        self._light = light_theme()
        self._enabled = False
        self._statuses: list[DeviceStatus] = []
        self._threshold = 20
        self._items: list[Item] = []
        self._slots: list[tuple[int, int]] = []  # (x do glifo, x do texto) de cada item
        self._ends: list[int] = []  # onde cada item acaba
        self._menu: QMenu | None = None
        self._glow = 0.0  # fundo de quando o mouse está em cima, de 0 a 1
        self._glow_run = None
        self._old_texts: dict[str, str] = {}  # o que mudou agora: id -> texto de antes ("": novo)
        self._change = 1.0
        self._change_run = None
        self._visual = visual
        self._load_fonts()

        self._timer = QTimer(self)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self.tick)

    # -- estado --

    def _load_fonts(self) -> None:
        m = metrics_for(self._visual)
        self._glyph_font = QFont()
        self._glyph_font.setFamilies(ICON_FONTS)
        self._glyph_font.setPixelSize(m.widget_glyph_px)
        # Peso normal, como no original.
        self._text_font = make_font(self._visual, m.widget_text_px)

    def set_visual(self, visual: str) -> None:
        """Troca o visual na hora: refaz fontes, medidas e largura."""
        if visual != self._visual:
            self._visual = visual
            self._load_fonts()
            self._rebuild()
            self.tick()  # a largura mudou: reencaixa na barra

    def set_menu(self, menu: QMenu) -> None:
        self._menu = menu

    def set_statuses(self, statuses: list[DeviceStatus], threshold: int = 20) -> None:
        self._statuses = list(statuses)
        self._threshold = threshold
        self._rebuild()
        self.tick()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        if enabled:
            self._timer.start()
            self.tick()
        else:
            self._timer.stop()
            self._hide()  # esquece o encaixe: oculto, nada é pedido ao Windows

    def _rebuild(self) -> None:
        m = metrics_for(self._visual)
        before = {item.key: item.text for item in self._items}
        self._items = build_items(self._statuses, self._threshold, self._light, self._visual)
        self._animate_changes(before)
        glyph_metrics = QFontMetrics(self._glyph_font)
        text_metrics = QFontMetrics(self._text_font)
        x = PADDING
        self._slots, self._ends = [], []
        for item in self._items:
            glyph_w = glyph_metrics.horizontalAdvance(item.glyph)
            text_w = text_metrics.horizontalAdvance(item.text)
            self._slots.append((x, x + glyph_w + m.widget_glyph_gap))
            x += glyph_w + m.widget_glyph_gap + text_w
            self._ends.append(x)
            x += m.widget_item_gap
        width = max(x - m.widget_item_gap + PADDING, 1) if self._items else 1
        self.setFixedSize(width, HEIGHT)
        self._repaint()

    def _animate_changes(self, before: dict[str, str]) -> None:
        changed = {i.key: before.get(i.key, "") for i in self._items if before.get(i.key) != i.text}
        if not changed:
            return
        motion.halt(self._change_run)
        self._changed()
        if motion.style("widget") and self._placed is not None:
            self._old_texts, self._change = changed, 0.0

            def step(t: float) -> None:
                self._change = t
                self._repaint()

            def done() -> None:
                self._changed()
                self._repaint()

            self._change_run = motion.animate(self, motion.GLIDE_MS, step, done)

    def _changed(self) -> None:
        self._change_run, self._change, self._old_texts = None, 1.0, {}

    def _set_hover(self, on: bool) -> None:
        motion.halt(self._glow_run)
        self._glow_run = None
        start, end = self._glow, float(on)
        if not motion.style("widget") or self._placed is None:
            self._glow = end
            self._repaint()
            return

        def step(t: float) -> None:
            self._glow = start + (end - start) * t
            self._repaint()

        def done() -> None:
            self._glow_run = None

        self._glow_run = motion.animate(self, HOVER_MS, step, done)

    # -- posição e visibilidade --

    def tick(self) -> None:
        if not self._enabled or not self._items:
            self._hide()
            return
        info = self._finder()
        if info is None:
            self._hide()
            return
        light = self._light_theme()
        if light != self._light:
            self._light = light
            self._rebuild()
        # Escala do monitor da barra, não da tela onde o widget estava: com monitores de escalas
        # diferentes, o Windows redimensiona a janela ao chegar lá.
        scale = info.scale
        width, height = round(self.width() * scale), round(self.height() * scale)
        x, y = widget_origin(info, width, height)
        if self._taskbar_hwnd and self._taskbar_hwnd != info.hwnd:
            self._recreate_native_window()  # a barra antiga (e a nossa janela filha) morreu
        if not self.isVisible():
            self.show()
        if self._embed(int(self.winId()), info.hwnd, x, y, width, height):
            self._taskbar_hwnd = info.hwnd
            placed = (info, x, y, width, height)
            if placed != self._placed:
                self._placed = placed
                self._repaint()  # encaixe novo, outra largura ou outro lugar
        else:
            self._placed = None

    def taskbar(self) -> TaskbarInfo | None:
        """A barra de agora (leitura), ou None se não há barra."""
        return self._finder()

    def global_rect(self) -> Rect | None:
        """Onde o widget está na tela (pixels lógicos), ou None se não está à vista.

        Filho da barra do Windows, o Qt não sabe a posição real dele: a conta usa o mesmo
        retângulo físico que foi pedido ao Windows no encaixe.
        """
        if self._placed is None or not self.isVisible():
            return None
        origin = QGuiApplication.primaryScreen().geometry().topLeft()
        return widget_logical_rect(*self._placed, (origin.x(), origin.y()))

    def _recreate_native_window(self) -> None:
        self.hide()
        self.destroy(True, True)
        self.create()
        self._taskbar_hwnd = 0

    def _repaint(self) -> None:
        """Redesenha o widget, também quando ele está encaixado na barra.

        Encaixada como filha da barra, a janela em camada (fundo transparente) não mostrava o que
        o `update()` do Qt desenhava: a tela ficava presa na primeira leitura. Por isso, encaixado,
        pede também o redesenho ao Windows, e toda mudança do que aparece passa por aqui. A prova
        na tela (janela de teste) mostra que falta o 1º redesenho depois do encaixe; nela, um só
        já destrava os seguintes. Na barra real isso não foi medido: pedir a cada mudança é o
        lado seguro, e os testes `*_pede_redesenho` conferem que cada caminho pede.
        """
        self.update()
        if self._placed is not None:
            self._redraw(int(self.winId()))

    def _hide(self) -> None:
        self._placed = None
        for run in (self._change_run, self._glow_run):
            motion.halt(run)
        self._changed()
        self._glow, self._glow_run = 0.0, None
        if self.isVisible():
            self.hide()

    # -- desenho e cliques --

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        # Alfa 1 (não 0): janela totalmente transparente deixaria o clique passar para a barra.
        painter.fillRect(self.rect(), QColor(0, 0, 0, 1))
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        if self._glow and metrics_for(self._visual).modern:
            # Moderno: o fundo suave dos botões da barra do Windows 11 ao passar o mouse.
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            tint = QColor(TEXT_ON_LIGHT if self._light else TEXT_ON_DARK)
            tint.setAlpha(round(24 * self._glow))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(tint)
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(0, 3, 0, -3), 4, 4)
        if metrics_for(self._visual).modern:
            self._paint_levels(painter)
        shown = motion.smooth(self._change)
        rolling = motion.style("widget") == "roll"
        morphing = motion.style("widget") == "morph"
        for item, (glyph_x, text_x) in zip(self._items, self._slots, strict=True):
            old = self._old_texts.get(item.key)  # None: este não mudou
            painter.setOpacity(shown if old == "" else 1.0)
            painter.setPen(item.color)
            painter.setFont(self._glyph_font)
            painter.save()
            if item.charging:
                bolt = bolt_path(glyph_x + 9, 14)
                clip_around(painter, QRectF(self.rect()), bolt)
            painter.drawText(
                QRect(glyph_x, 0, text_x - glyph_x, HEIGHT),
                Qt.AlignmentFlag.AlignVCenter,
                item.glyph,
            )
            painter.restore()
            if item.charging:
                draw_bolt(painter, bolt, dark=not self._light)
            painter.setFont(self._text_font)
            place = QRect(text_x, 0, self.width() - text_x, HEIGHT)
            if old and morphing:
                painter.setOpacity(1.0)
                motion.paint_morph(painter, text_x, QRectF(place), old, item.text, self._change)
                continue
            if old is not None:
                travel = HEIGHT / 2 if rolling else 0
                if old:
                    painter.setOpacity(1 - shown)
                    above = place.translated(0, round(-travel * shown))
                    painter.drawText(above, Qt.AlignmentFlag.AlignVCenter, old)
                painter.setOpacity(shown)
                place.translate(0, round(travel * (1 - shown)))
            painter.drawText(place, Qt.AlignmentFlag.AlignVCenter, item.text)

    def _paint_levels(self, painter: QPainter) -> None:
        """A linha de nível embaixo de cada aparelho, como no painel."""
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        for item, (left, _), end in zip(self._items, self._slots, self._ends, strict=True):
            line = QRectF(left, HEIGHT - 6, end - left, 2)
            faint = QColor(TEXT_ON_LIGHT if self._light else TEXT_ON_DARK)
            faint.setAlpha(50)
            painter.setBrush(faint)
            painter.drawRoundedRect(line, 1, 1)
            line.setWidth(line.width() * max(0, min(100, item.level)) / 100)
            painter.setBrush(QColor(look(not self._light).charge) if item.charging else item.color)
            painter.drawRoundedRect(line, 1, 1)

    def enterEvent(self, event) -> None:
        self._set_hover(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._set_hover(False)
        super().leaveEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if steps := self._steps.add(event.angleDelta().y()):
            self.scrolled.emit(steps)
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        elif event.button() == Qt.MouseButton.RightButton and self._menu is not None:
            self._menu.exec(QCursor.pos())
