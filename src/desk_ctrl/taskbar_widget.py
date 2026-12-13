"""Widget dentro da barra de tarefas: glifo do tipo + % de cada dispositivo (como o original)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from html import escape

from PySide6.QtCore import QEvent, QRect, QRectF, Qt, QTimer, Signal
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
from PySide6.QtWidgets import QMenu, QToolTip, QWidget

from desk_ctrl.device_view import GLYPH_CHARGING, ICON_FONTS, glyph_for
from desk_ctrl.identity import TASKBAR_WINDOW_TITLE
from desk_ctrl.monitor import MAX_DEVICES, DeviceStatus, status_summary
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

TEXT_ON_DARK = QColor("#ffffff")
TEXT_ON_LIGHT = QColor("#1a1a1a")
LOW_ON_DARK = COLOR_LOW_ON_DARK


@dataclass(frozen=True)
class Item:
    glyph: str
    text: str
    color: QColor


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
        elif metrics_for(visual).modern and device.charging:
            color = theme.charge  # no Moderno a cor só aparece onde informa
        else:
            color = base
        bolt = GLYPH_CHARGING if device.charging and not status.asleep else ""
        items.append(Item(glyph_for(device), f"{bolt}{device.level}%", color))
    return items


def tooltip_for(statuses: list[DeviceStatus], now: datetime | None = None) -> str:
    return "\n".join(status_summary(status, now) for status in statuses[:MAX_ITEMS])


def plain_tooltip(text: str) -> str:
    """Texto que o Qt mostra ao pé da letra, mesmo se um nome parecer HTML (`<b>x</b>`, `&lt;`)."""
    if "<" not in text and "&lt;" not in text:
        return text  # o Qt já o trata como texto puro
    return f"<qt>{escape(text).replace('\n', '<br>')}</qt>"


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
        self._menu: QMenu | None = None
        self._hover = False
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
        self._items = build_items(self._statuses, self._threshold, self._light, self._visual)
        glyph_metrics = QFontMetrics(self._glyph_font)
        text_metrics = QFontMetrics(self._text_font)
        x = PADDING
        self._slots = []
        for item in self._items:
            glyph_w = glyph_metrics.horizontalAdvance(item.glyph)
            text_w = text_metrics.horizontalAdvance(item.text)
            self._slots.append((x, x + glyph_w + m.widget_glyph_gap))
            x += glyph_w + m.widget_glyph_gap + text_w + m.widget_item_gap
        width = max(x - m.widget_item_gap + PADDING, 1) if self._items else 1
        self.setFixedSize(width, HEIGHT)
        self.setToolTip(plain_tooltip(tooltip_for(self._statuses)))
        self._repaint()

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
        if self._hover and metrics_for(self._visual).modern:
            # Moderno: o fundo suave dos botões da barra do Windows 11 ao passar o mouse.
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            tint = QColor(TEXT_ON_LIGHT if self._light else TEXT_ON_DARK)
            tint.setAlpha(24)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(tint)
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(0, 3, 0, -3), 4, 4)
        for item, (glyph_x, text_x) in zip(self._items, self._slots, strict=True):
            painter.setPen(item.color)
            painter.setFont(self._glyph_font)
            painter.drawText(
                QRect(glyph_x, 0, text_x - glyph_x, HEIGHT),
                Qt.AlignmentFlag.AlignVCenter,
                item.glyph,
            )
            painter.setFont(self._text_font)
            painter.drawText(
                QRect(text_x, 0, self.width() - text_x, HEIGHT),
                Qt.AlignmentFlag.AlignVCenter,
                item.text,
            )

    def event(self, event: QEvent) -> bool:
        # Dentro da barra o Qt não sabe a posição real da janela: a dica vai para o cursor.
        if event.type() == QEvent.Type.ToolTip:
            if self.toolTip():
                QToolTip.showText(QCursor.pos(), self.toolTip(), self)
            return True
        return super().event(event)

    def enterEvent(self, event) -> None:
        self._hover = True
        self._repaint()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover = False
        self._repaint()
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
