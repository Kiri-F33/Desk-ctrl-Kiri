"""Compact Qt flyout for the Windows notification area."""

from math import cos, pi, sin
from time import monotonic, sleep
import winreg

from PySide6.QtCore import (
    QObject, QPoint, QPointF, QRect, QRectF, QSignalBlocker, QSize, Qt, QTimer, Signal,
)
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPainterPathStroker, QPen
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtWidgets import (
    QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu,
    QPushButton, QSizePolicy, QStackedWidget, QSlider, QStyle, QStyleOptionSlider,
    QVBoxLayout, QWidget,
)

from . import motion
from .backdrop import default_meter
from .battery_common import BatteryReading, format_battery_label
from .charge_badge import bolt_path, clip_around, draw_bolt
from .display_settings import UPDATE_INTERVAL_MS
from .glass import apply_effect
from .material import GLASS_BORDER_DARK, GLASS_BORDER_LIGHT
from .rgb_live import AMBILIGHT_ZONES
from .rgb_ms_argb import RGB_BRIGHTNESS_LEVELS, RGB_MODES
from .taskbar import Rect
from .taskbar_focus import CLOSE_FOREGROUND, CLOSE_TOGGLE, POLL_MS as INPUT_POLL_MS, BarKeeper, default_focus
from .tray import AppState, MenuAction
from .wheel import WheelSteps
from .windows_integration import SINGLE_INSTANCE_NAME

CARD_WIDTH = 300
DEBOUNCE_MS = UPDATE_INTERVAL_MS
OPEN_REFRESH_MS = 3500
PILL_HEIGHT = 22
SLIDER_INSET = 3  # folga nas pontas do trilho para a bolinha não ser cortada
BATTERY_ROWS = 2  # linhas de bateria sempre reservadas no painel
_SHOW_REQUEST = b"show\n"
_QUIT_REQUEST = b"quit\n"
BATTERY_COLORS = {
    True: ("#27272B", "#34343A", "#A1A1AA", "#F87171"),
    False: ("#FFFFFF", "#DCDCE0", "#52525B", "#DC2626"),
}


def _windows_dark_theme(setting: str) -> bool:
    path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
        value, _ = winreg.QueryValueEx(key, setting)
    return value != 1


def detect_windows_dark_theme() -> bool:
    try:
        return _windows_dark_theme("AppsUseLightTheme")
    except OSError:
        return True


PANEL_INK = {  # texto e texto fraco de cada tema, por cima do vidro
    True: ((242, 242, 244), (161, 161, 170)),
    False: ((24, 24, 27), (82, 82, 91)),
}


def _rgba(color) -> str:
    return "rgba({}, {}, {}, {})".format(*color)


# desenhos da "Segoe Fluent Icons" (Windows 11) e da "Segoe MDL2 Assets" (Windows 10)
ICON_REFRESH, ICON_BUSY, ICON_SETTINGS, ICON_LINK = "\ue72c", "\ue712", "\ue713", "\ue71b"
ICON_SUN, ICON_MOON = "\ue706", "\ue708"


def build_stylesheet(dark: bool, glass=None) -> str:
    (bg, border, text, secondary, button, hover, separator, groove,
     fill, handle, active, active_border) = (
        ("#1C1C1F", "#34343A", "#F2F2F4", "#A1A1AA", "#34343A", "#404047",
         "#2C2C32", "#46464D", "#E4E4E7", "#FFFFFF", "#4A4A53", "#8E8E98")
        if dark else
        ("#F0F0F3", "#DCDCE0", "#18181B", "#52525B", "#E6E6EB", "#DADAE0",
         "#E2E2E6", "#D4D4D8", "#3F3F46", "#18181B", "#D8D8E0", "#71717A")
    )
    link_bg, link_text, link_border, link_hover = (
        ("#E4E4E7", "#18181B", "#FFFFFF", "#F2F2F4") if dark else
        ("#27272A", "#F6F6F8", "#18181B", "#3F3F46")
    )
    block, block_border, _, low = BATTERY_COLORS[dark]
    card, card_border, radius, title = bg, border, 10, secondary
    if glass is not None:
        card, title = _rgba(glass.tint), text
        if glass.surface is not None:
            block, radius = _rgba(glass.surface), 8  # 8: o canto que o Windows recorta
            card_border = block_border = _rgba(GLASS_BORDER_DARK if dark else GLASS_BORDER_LIGHT)
    return f"""
        QFrame#card {{
            background-color: {card}; border: 1px solid {card_border}; border-radius: {radius}px;
        }}
        QLabel, QPushButton {{ color: {text}; font-size: 12px; }}
        QFrame#batteryPill QLabel {{ font-size: 11px; }}
        QLabel#batteryValue {{ font-family: "Segoe UI Symbol"; }}
        QPushButton#linkBtn, QPushButton#iconBtn {{
            font-family: "Segoe Fluent Icons", "Segoe MDL2 Assets"; font-size: 13px;
        }}
        QLabel#section, QLabel#secondary {{ color: {secondary}; }}
        QLabel#section {{ color: {title}; font-size: 12px; font-weight: 600; }}
        QLabel#blockTitle {{ font-weight: 600; }}
        QFrame#block {{
            background-color: {block}; border: 1px solid {block_border}; border-radius: 8px;
        }}
        QLabel#statusToast {{
            background-color: {bg}; border: 1px solid {low}; color: {text};
            border-radius: 6px; padding: 4px 8px; font-size: 11px;
        }}
        QPushButton {{
            background-color: {button}; border: 1px solid transparent; border-radius: 6px;
        }}
        QFrame#batteryPill[lowBattery="true"] QLabel {{ color: {low}; }}
        QFrame#batteryPill[standby="true"] QLabel {{ color: {secondary}; }}
        QPushButton {{ padding: 2px 6px; }}
        QPushButton:hover {{ background-color: {hover}; }}
        QPushButton:focus {{ outline: none; }}
        QPushButton:disabled {{ color: {secondary}; background-color: transparent; }}
        QPushButton#linkBtn:checked {{
            background-color: {link_bg}; color: {link_text}; border-color: {link_border};
        }}
        QPushButton#linkBtn:checked:hover {{ background-color: {link_hover}; }}
        QPushButton#modeBtn, QPushButton#chipBtn, QPushButton#segBtn, QPushButton#zoneBtn {{ font-size: 11px; }}
        QPushButton#modeBtn::menu-indicator {{ image: none; width: 0; }}
        QPushButton#iconBtn, QPushButton#linkBtn {{ min-width: 14px; min-height: 20px; }}
        QPushButton#iconBtn, QPushButton#linkBtn, QPushButton#modeBtn, QPushButton#chipBtn {{
            border-color: {"transparent" if dark else "#CFCFD6"};
        }}
        QPushButton#iconBtn[busy="true"] {{ background-color: {button}; }}
        QFrame#segmentedBar {{ background-color: {button}; border-radius: 6px; }}
        QPushButton#segBtn, QPushButton#zoneBtn {{ padding: 1px 4px; }}
        QPushButton#chipBtn[active="true"], QPushButton#segBtn[selected="true"],
        QPushButton#zoneBtn[selected="true"] {{
            background-color: {active}; border-color: {active_border};
        }}
        QSlider::groove:horizontal {{
            height: 4px; margin: 0 {SLIDER_INSET}px; border-radius: 2px; background: {groove};
        }}
        QSlider::sub-page:horizontal {{ background: {fill}; border-radius: 2px; }}
        QSlider::handle:horizontal {{
            width: 16px; margin: -6px 0; background: transparent; border-radius: 8px;
        }}
        QMenu {{ background-color: {bg}; color: {text}; border: 1px solid {border}; padding: 4px; }}
        QMenu::item {{ padding: 5px 12px; }}
        QMenu::item:selected {{ background-color: {hover}; }}
        QMenu::separator {{ background: {separator}; height: 1px; margin: 3px 5px; }}
    """


def area_without_taskbar(screen, available, taskbar) -> QRect:
    """Área útil sem a barra, também em auto-ocultar (aí o Windows diz que a tela toda é livre)."""
    area = QRect(available)
    if taskbar is None:
        return area
    if taskbar.edge == "top":
        area.setTop(max(area.top(), screen.top() + taskbar.thickness))
    else:
        area.setBottom(min(area.bottom(), screen.bottom() - taskbar.thickness))
    return area


def compute_popup_position(available_rect, popup_size, tray_rect=None, margin=8) -> QPoint:
    left = available_rect.left() + margin
    right = max(left, available_rect.right() - popup_size.width() - margin)
    top = available_rect.top() + margin
    bottom = max(top, available_rect.bottom() - popup_size.height() - margin)
    if tray_rect is not None and not tray_rect.isEmpty():
        x = tray_rect.center().x() - popup_size.width() // 2
        y = top if tray_rect.bottom() <= available_rect.top() + 4 else bottom
        return QPoint(max(left, min(x, right)), y)
    return QPoint(right, bottom)


def render_icon_image(size: int, color: str = "#FFFFFF", state: str = "normal") -> QImage:
    fills = {
        "normal": (color, 11),
        "charging": ("#4ADE80", 11),
        "low": ("#FBBF24", 6),
        "critical": ("#F87171", 3),
    }
    if state not in fills:
        raise ValueError(f"Invalid tray icon state: {state!r}")
    fill, height = fills[state]
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.setDotsPerMeterX(3780)
    image.setDotsPerMeterY(3780)
    image.fill(Qt.GlobalColor.transparent)
    ink = QColor(color)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, size > 16)
        if size == 16:
            # Native tray pixels, with column 10 left clear between the shapes.
            painter.fillRect(0, 2, 1, 9, ink)
            painter.fillRect(1, 1, 9, 1, ink)
            painter.fillRect(1, 11, 9, 1, ink)
            painter.fillRect(4, 12, 2, 2, ink)
            painter.fillRect(2, 14, 6, 1, ink)

            painter.fillRect(12, 1, 3, 1, ink)
            painter.fillRect(11, 2, 5, 1, ink)
            painter.fillRect(11, 14, 5, 1, ink)
            painter.fillRect(11, 2, 1, 13, ink)
            painter.fillRect(15, 2, 1, 13, ink)
            painter.fillRect(12, 14 - height, 3, height, QColor(fill))
            return image

        painter.scale(size / 16, size / 16)
        pen = QPen(ink, 1.0)
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        painter.setPen(pen)

        monitor = QPainterPath(QPointF(10, 1.5))
        monitor.lineTo(1.5, 1.5)
        monitor.quadTo(0.5, 1.5, 0.5, 2.5)
        monitor.lineTo(0.5, 10.5)
        monitor.quadTo(0.5, 11.5, 1.5, 11.5)
        monitor.lineTo(10, 11.5)
        painter.drawPath(monitor)
        painter.fillRect(QRectF(4, 12, 2, 2), ink)
        painter.fillRect(QRectF(2, 14, 6, 1), ink)

        painter.fillRect(QRectF(12, 14 - height, 3, height), QColor(fill))
        painter.fillRect(QRectF(12, 1, 3, 1), ink)
        painter.drawRoundedRect(QRectF(11.5, 2.5, 4, 12), 0.75, 0.75)
    return image


def short_battery_name(reading: BatteryReading) -> str:
    name = reading.name.strip()
    number = ""  # o segundo aparelho do mesmo modelo: "Attack Shark X11 2"
    if name[-2:-1] == " " and name[-1:].isdigit():
        name, number = name[:-2], name[-2:]
    name = {
        "mchose v9 pro": "V9 Pro",
        "attack shark x11": "X11",
        "aula f75": "Aula F75",
        "thinkplus-gm2 pro": "GM2 pro",
        "ajazz ak820 max": "AK820",
    }.get(name.casefold(), name) + number
    return name if len(name) <= 12 else name[:11].rstrip() + "…"


def _battery_value(reading: BatteryReading) -> str:
    if reading.state == "standby" and reading.percent is not None:
        return f"{reading.percent}% zZ"
    if reading.state in ("standby", "waiting", "disconnected"):
        return "—"
    if reading.percent is None and reading.state != "charging":
        return "—"
    suffix = " ✓" if reading.state == "full" else ""
    value = "—" if reading.percent is None else f"{reading.percent}%"
    return value + suffix


def _plain_label(text=""):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def _clear_widgets(layout):
    while layout.count():
        widget = layout.takeAt(0).widget()
        widget.hide()
        widget.deleteLater()


def _set_style_property(widget, name, value):
    if widget.property(name) != value:
        widget.setProperty(name, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()


class _ElidedLabel(QLabel):
    def __init__(self, text):
        super().__init__(text)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width())
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignVCenter, text)


# Desenho de cada origem (leitor) ou tipo de aparelho; o apelido/ícone escolhido troca a origem.
DEVICE_SHAPES = {
    "mchose": "headset", "xenta": "mouse", "aula": "keyboard", "ak820": "keyboard",
    "bluetooth": "earbuds",
    "mouse": "mouse", "keyboard": "keyboard", "headphones": "headset", "headset": "headset",
    "headset_mic": "headset", "speaker": "speaker", "controller": "controller",
    "phone": "phone", "generic": "generic",
}


class _DeviceIcon(QWidget):
    def __init__(self, source, low_battery, dark, charging=False):
        super().__init__()
        self.charging = charging
        self.source = source
        self.low_battery = low_battery
        self.dark = dark
        self.off_bar = False
        self.setFixedSize(15, 16)  # desenho de 12×12 e, no canto, o raio de quem carrega

    def paintEvent(self, event):
        _, _, secondary, low = BATTERY_COLORS[self.dark]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.charging:
            bolt = bolt_path(8, 7, 0.85)
            draw_bolt(painter, bolt, self.dark)
            clip_around(painter, QRectF(self.rect()), bolt)
        painter.translate(0, 2)
        if self.off_bar:
            # A linha que corta o ícone sobe para a direita: não passa pelo raio, no outro canto.
            slash = QPainterPath(QPointF(1, 11))
            slash.lineTo(11, 1)
            painter.save()
            painter.setPen(QPen(QColor(*PANEL_INK[self.dark][0]), 1.5, Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap))
            painter.drawPath(slash)
            painter.restore()
            around = QPainterPathStroker()
            around.setWidth(4)
            keep = QPainterPath()
            keep.addRect(QRectF(0, -2, 15, 16))
            painter.setClipPath(keep.subtracted(around.createStroke(slash)),
                                Qt.ClipOperation.IntersectClip if self.charging
                                else Qt.ClipOperation.ReplaceClip)
        pen = QPen(QColor(low if self.low_battery else secondary), 1.25)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        shape = DEVICE_SHAPES.get(self.source, "generic")
        if shape == "headset":
            painter.drawArc(QRectF(1.5, 1.5, 9, 9), 0, 180 * 16)
            painter.drawRoundedRect(QRectF(1.5, 6, 2.2, 4), 0.7, 0.7)
            painter.drawRoundedRect(QRectF(8.3, 6, 2.2, 4), 0.7, 0.7)
        elif shape == "mouse":
            painter.drawRoundedRect(QRectF(3, 1, 6, 10), 3, 3)
            painter.drawLine(QPointF(6, 3), QPointF(6, 5))
        elif shape == "keyboard":
            painter.drawRoundedRect(QRectF(1, 3, 10, 6), 1.1, 1.1)
            for y in (5, 7):
                for x in (3.5, 6, 8.5):
                    painter.drawPoint(QPointF(x, y))
        elif shape == "earbuds":
            painter.drawRoundedRect(QRectF(1, 2, 3.6, 3.2), 1.3, 1.3)
            painter.drawRoundedRect(QRectF(7.4, 2, 3.6, 3.2), 1.3, 1.3)
            painter.drawLine(QPointF(3.8, 5), QPointF(3.8, 10))
            painter.drawLine(QPointF(8.2, 5), QPointF(8.2, 10))
        elif shape == "speaker":
            painter.drawRoundedRect(QRectF(2.5, 1, 7, 10), 1.3, 1.3)
            painter.drawEllipse(QRectF(4, 5.2, 4, 4))
            painter.drawPoint(QPointF(6, 3))
        elif shape == "controller":
            painter.drawRoundedRect(QRectF(1, 3, 10, 6), 3, 3)
            painter.drawLine(QPointF(3.5, 5), QPointF(3.5, 7))
            painter.drawLine(QPointF(2.5, 6), QPointF(4.5, 6))
            painter.drawPoint(QPointF(8, 5.3))
            painter.drawPoint(QPointF(9, 6.7))
        elif shape == "phone":
            painter.drawRoundedRect(QRectF(3, 0.8, 6, 10.4), 1.2, 1.2)
            painter.drawPoint(QPointF(6, 9.4))
        else:
            painter.drawEllipse(QRectF(2, 2, 8, 8))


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


class BatteryPill(QFrame):
    """Um aparelho; o clique tira ele da barra de tarefas ou põe de volta."""

    clicked = Signal(str)

    def __init__(self, reading: BatteryReading, dark: bool):
        super().__init__(objectName="batteryPill")
        self.setFixedHeight(PILL_HEIGHT)
        self.reading = reading
        self.dark = dark
        self.surface = None  # fundo sobre o vidro; None: o do tema
        self._phase = 0.0
        self.setProperty("lowBattery", reading.low_battery)
        self.setProperty("standby", reading.state == "standby")
        row = QHBoxLayout(self)
        row.setContentsMargins(5, 3, 5, 3)
        row.setSpacing(2)
        self._icon = _DeviceIcon(reading.source, reading.low_battery, dark, reading.state == "charging")
        row.addWidget(self._icon)
        row.addWidget(_ElidedLabel(short_battery_name(reading)), 1)
        value = _plain_label(_battery_value(reading))
        value.setObjectName("batteryValue")
        row.addWidget(value)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)  # redesenha ao entrar e sair o mouse
        self.set_off_bar(False)

    def set_off_bar(self, off):
        self._icon.off_bar = off
        action = "Clique para mostrar na barra de tarefas" if off else "Clique para tirar da barra de tarefas"
        self.setToolTip(f"{format_battery_label(self.reading)}\n{action}")
        self.setAccessibleName(self.toolTip())
        self._icon.update()

    def mousePressEvent(self, event):
        event.accept()  # sem aceitar, o soltar do botão não chega aqui
        if event.button() == Qt.MouseButton.LeftButton:
            motion.click(self, event.position())

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.reading.key)

    def set_look(self, dark, surface):
        self.dark = self._icon.dark = dark
        self.surface = surface
        self._icon.update()
        self.update()

    def set_charge_phase(self, phase: float):
        self._phase = phase
        self.update()

    def paintEvent(self, event):
        background, border, secondary, low = BATTERY_COLORS[self.dark]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        outline = QPainterPath()
        outline.addRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
        painter.fillPath(outline, QColor(*self.surface) if self.surface else QColor(background))
        if self.reading.state == "charging":
            percent = 50 if self.reading.percent is None else max(0, min(100, self.reading.percent))
            fill_width = self.width() * percent / 100
            if fill_width:
                fill = QRectF(0, 0, fill_width, self.height())
                painter.save()
                painter.setClipPath(outline)
                paint_charge(painter, fill, self._phase, motion.style("charging"), self.dark)
                painter.restore()
        edge = low if self.reading.low_battery else secondary if self.underMouse() else border
        painter.strokePath(outline, QPen(QColor(edge), 1))


class ColorBar(QWidget):
    """Barra única de cor: branco na ponta esquerda e todos os tons no resto."""

    picked = Signal(object)  # (r, g, b)
    WHITE = 0.08  # parte da barra que é branca
    KNOB = 30  # espaço da bolinha nas pontas

    def __init__(self):
        super().__init__(accessibleName="Cor do gabinete", toolTip="Arraste para escolher a cor")
        self.setFixedHeight(32)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._place = None  # 0 a 1; None: o modo atual não usa cor
        self._dragging = False
        self._waiting = None
        self._shown = None  # onde o botão está desenhado, indo para `_place`
        self._swell = 0.0  # quanto ele está maior, pulsando
        self._run = None
        self._knob = motion.Knob(self, self._chase, hover=1.2, held=1.4)
        self._timer = QTimer(self, singleShot=True, interval=DEBOUNCE_MS)
        self._timer.timeout.connect(self._send)

    def color_at(self, place):
        if place < self.WHITE:
            return 255, 255, 255
        hue = (place - self.WHITE) / (1 - self.WHITE)
        return QColor.fromHsvF(min(hue, 0.999), 1, 1).getRgb()[:3]

    def show_color(self, rgb):
        """Cor aplicada agora. Escolhendo, quem manda é o mouse."""
        if self._dragging or self._waiting is not None:
            return
        if rgb is None:
            self._settle()
            self._place = None
        elif self._place is None or self.color_at(self._place) != tuple(rgb):
            color = QColor(*rgb)
            white = color.hsvSaturationF() < 0.3
            hue = max(0.0, color.hsvHueF())
            before = self._place
            self._place = self.WHITE / 2 if white else self.WHITE + hue * (1 - self.WHITE)
            self._move_from(before)
        self.update()

    def _settle(self):
        motion.halt(self._run)
        self._run, self._shown, self._swell = None, None, 0.0
        self.update()

    def _move_from(self, before):
        style = motion.style("lights")
        start = before if self._shown is None else self._shown
        self._settle()
        if not style or not self.isVisible():
            return

        def swell(t):
            self._swell = sin(pi * t)
            self.update()

        def travel(t):
            self._shown = start + (self._place - start) * motion.smooth(t)
            self.update()

        if style == "pulse":
            self._run = motion.animate(self, motion.GLIDE_MS, swell, self._settle)
        elif start is not None:
            self._run = motion.animate(self, motion.GLIDE_MS, travel, self._settle)

    def _chase(self, dt):
        if self._run is not None or self._shown is None or self._place is None:
            return False
        self._shown = motion.follow(self._shown, self._place, dt)
        return self._shown is not None

    def _pick(self, event):
        shown = self._shown if self._shown is not None else self._place
        self._settle()
        span = max(1, self.width() - self.KNOB)
        self._place = max(0.0, min(1.0, (event.position().x() - self.KNOB / 2) / span))
        self._waiting = self.color_at(self._place)
        if shown is not None and motion.style("knobs") == "soft":
            self._shown = shown  # o desenho vai atrás, com um atraso pequeno
            self._knob.kick()
        if not self._timer.isActive():  # a cor acompanha o arrasto sem encher a fila
            self._timer.start()
        self.update()

    def _send(self):
        if self._waiting is not None:
            color, self._waiting = self._waiting, None
            self.picked.emit(color)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._knob.set_held(True)
            self._pick(event)

    def mouseMoveEvent(self, event):
        if self._dragging:
            self._pick(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            self._knob.set_held(False)
            self._timer.stop()
            self._send()

    def finish_drag(self):
        """O painel fechou no meio de um arrasto: vale a cor em que o mouse estava."""
        if self._dragging:
            self._dragging = False
            self._knob.set_held(False)
        self._timer.stop()
        self._send()

    def enterEvent(self, event):
        self._knob.set_hover(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._knob.set_hover(False)
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        half = self.KNOB / 2
        track = QRectF(half - 4, self.height() / 2 - 4, self.width() - self.KNOB + 8, 8)
        colors = QLinearGradient(half, 0, self.width() - half, 0)
        colors.setColorAt(0, QColor("white"))
        colors.setColorAt(self.WHITE - 0.001, QColor("white"))
        for step in range(13):
            place = self.WHITE + (1 - self.WHITE) * step / 12
            colors.setColorAt(min(place, 1.0), QColor(*self.color_at(place)))
        painter.setBrush(colors)
        painter.setPen(QPen(QColor(128, 128, 128, 120), 1))  # o branco aparece no tema claro
        painter.drawRoundedRect(track, 4, 4)
        if self._place is not None:
            place = self._place if self._shown is None else self._shown
            x = half + place * (self.width() - self.KNOB)
            radius = min(half, 9 * self._knob.scale + 3 * self._swell)  # inteira nas pontas
            center = QPointF(x, self.height() / 2)
            shape = motion.knob_shape(
                center, radius, 4, right=True, start=track.left() + 4, end=track.right() - 4
            )
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colors)  # dos lados, a bolinha continua a linha de cor
            painter.drawPath(shape)
            painter.setBrush(QColor(*self.color_at(place)))
            painter.drawEllipse(center, radius - 0.5, radius - 0.5)


class WheelSlider(QSlider):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._wheel = WheelSteps()
        self._shown = None  # valor desenhado enquanto desliza; `value()` já é o final
        self._run = None
        self._knob = motion.Knob(self, self._chase, hover=1.25, held=1.45)
        self._drawn = self.value()  # o valor da última pintura
        self.valueChanged.connect(self._changed)

    def _changed(self, value):
        start = self._shown if self._shown is not None else self._drawn
        self.settle()
        if motion.style("knobs") == "soft" and self.isVisible() and start != value:
            self._shown = start  # o desenho vai atrás, com um atraso pequeno
            self._knob.kick()

    def _chase(self, dt):
        if self._run is not None or self._shown is None:
            return False
        self._shown = motion.follow(self._shown, self.value(), dt)
        return self._shown is not None

    def settle(self, *_args):
        if self._run is not None:
            motion.halt(self._run)
            self._run = self._shown = None
            self.update()

    def glide(self, value, start=None):
        """Muda o valor sem avisar ninguém; na tela, o botão desliza até ele."""
        if start is None:
            if value == self.value():
                return
            start = self.value() if self._shown is None else self._shown
        self.settle()
        with QSignalBlocker(self):
            self.setValue(value)
        style, end = motion.style("sliders"), self.value()
        if not style or not self.isVisible() or start == end:
            return
        ease = motion.spring if style == "spring" else motion.smooth

        def step(t):
            self._shown = max(self.minimum(), min(self.maximum(), start + (end - start) * ease(t)))
            self.update()

        step(0.0)
        self._run = motion.animate(self, motion.GLIDE_MS + 80, step, self.settle)

    def initStyleOption(self, option):
        super().initStyleOption(option)
        if self._shown is not None:  # décimos: sem isto o botão anda aos trancos
            option.minimum, option.maximum = self.minimum() * 10, self.maximum() * 10
            option.sliderPosition = option.sliderValue = round(self._shown * 10)

    def enterEvent(self, event):
        self._knob.set_hover(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._knob.set_hover(False)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        self.settle()
        self._knob.set_held(True)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._knob.set_held(False)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)  # trilho e parte cheia; a bolinha do estilo é transparente
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        handle = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderHandle, self
        )
        center = QRectF(handle).center()
        self._drawn = self.value() if self._shown is None else self._shown
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        dark = getattr(self.window(), "_dark", True)
        color = QColor("#E4E4E7" if dark else "#3F3F46")  # a cor da parte cheia: viram uma peça só
        if not self.isEnabled():
            color.setAlpha(110)
        painter.setBrush(color)
        painter.drawPath(motion.knob_shape(center, 7 * self._knob.scale, 2, start=SLIDER_INSET + 2))

    def wheelEvent(self, event):
        steps = self._wheel.add(event.angleDelta().y() or event.angleDelta().x())
        if steps:
            step = getattr(self.window(), "scroll_step", self.singleStep())
            self.setValue(self.value() + steps * step)
        event.accept()


class LevelRow(QWidget):
    """Rótulo, controle e valor numa linha; a roda vale na linha toda, não só no trilho."""

    def __init__(self, label, accessible_name):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        caption = QLabel(label, objectName="secondary")
        caption.setFixedWidth(38)
        row.addWidget(caption)
        self.slider = WheelSlider(Qt.Orientation.Horizontal, accessibleName=accessible_name)
        self.slider.setRange(0, 100)
        self.slider.setSingleStep(5)
        self.slider.setPageStep(10)
        self.slider.setFixedHeight(24)
        row.addWidget(self.slider, 1)
        self.percent = QLabel("100%")
        self.percent.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.percent.setFixedWidth(34)
        row.addWidget(self.percent)

    def wheelEvent(self, event):
        self.slider.wheelEvent(event)

    def show_value(self, value, glide=False):
        if glide:
            self.slider.glide(value)
        else:
            self.slider.settle()
            with QSignalBlocker(self.slider):
                self.slider.setValue(value)
        self.percent.setText(f"{self.slider.value()}%")


class Block(QFrame):
    """Um quadro do painel; o de cada monitor tem o nome em cima."""

    def __init__(self, title=""):
        super().__init__(objectName="block")
        self.rows = QVBoxLayout(self)
        self.rows.setContentsMargins(12, 8, 12, 8)
        self.rows.setSpacing(4)
        self.title = _ElidedLabel(title)
        self.title.setObjectName("blockTitle")
        self.rows.addWidget(self.title)  # ganha o pai antes de aparecer ou sumir
        self.title.setVisible(bool(title))
        self.wheel_row = None  # quem responde à roda sobre o nome e as margens

    def wheelEvent(self, event):
        if self.wheel_row is not None:
            self.wheel_row.wheelEvent(event)


def _as_rect(rect) -> Rect:
    return Rect(rect.x(), rect.y(), rect.x() + rect.width(), rect.y() + rect.height())


class DeskCtrlFlyout(QWidget):
    bar_toggled = Signal(str)  # clique num aparelho: a chave dele
    scroll_step = 5  # quanto a roda do mouse muda nos controles

    def __init__(self, submit, on_toggle_theme=None, on_settings=None, focus=None):
        # Não é Popup: um Popup toma o primeiro plano e a barra em auto-ocultar desce.
        flags = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                 | Qt.WindowType.NoDropShadowWindowHint | Qt.WindowType.WindowStaysOnTopHint
                 | Qt.WindowType.WindowDoesNotAcceptFocus)
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedWidth(CARD_WIDTH)
        self.last_hidden_at = float("-inf")
        self._submit = submit
        self._pending = {}  # brilho escolhido e ainda não enviado: (tipo, monitor) -> ação
        self._brightness_timer = QTimer(self)
        self._brightness_timer.setSingleShot(True)
        self._brightness_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._brightness_timer.setInterval(DEBOUNCE_MS)
        self._brightness_timer.timeout.connect(self._send_interval)
        self._charge_timer = QTimer(self, interval=33)
        self._charge_timer.timeout.connect(self._advance_charge)
        self._open_refresh_timer = QTimer(self, interval=OPEN_REFRESH_MS)
        self._open_refresh_timer.timeout.connect(self._refresh_batteries_silently)
        self.anchor_finder = lambda: None  # retângulo do widget da barra
        self.glass_finder = None  # ver `glass.panel_glass`; None: sem vidro
        self._meter = default_meter()
        self._behind = None  # cores do que está atrás do painel, medidas antes de abrir
        self._glass = None
        self._opening = False
        self._focus = focus if focus is not None else default_focus()
        self._keeper = BarKeeper(self._focus, self._keeper_close)
        self._close_reason = None
        self._input_timer = QTimer(self, interval=INPUT_POLL_MS)
        self._input_timer.timeout.connect(self._poll_input)
        self._charge_phase = 0.0
        self._dark = True
        self._monitor_keys = None
        self._batteries = None
        self._finding = (False, False)  # monitores e baterias ainda na 1ª leitura
        self._battery_pills = []
        self._off_bar = frozenset()  # aparelhos fora da barra de tarefas
        self._charging_pills = []
        self._sliders = {}
        self._sdr_rows = {}
        self._group = self._group_sdr = None  # controles do quadro "Todos os monitores"
        self._monitor_rows = []  # (quadro, rótulo do nome, nome)
        self._rgb_off = False
        self._clicks = motion.ClickMotion(self)
        self._ghost = None  # a foto que termina a saída do painel
        self._home = None  # lugar do painel parado
        self._drift = 0  # quanto ele está fora do lugar, entrando
        self._arriving = None

        self._card = card = QFrame(objectName="card")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        # Sem isto o layout aumenta a janela sozinho, antes de ela mudar de lugar, e o painel pula.
        outer.setSizeConstraint(QVBoxLayout.SizeConstraint.SetNoConstraint)
        outer.addWidget(card)
        self._body = QVBoxLayout(card)
        self._body.setContentsMargins(12, 10, 12, 12)
        self._body.setSpacing(6)

        self._refresh_btn = QPushButton(ICON_REFRESH, objectName="iconBtn", toolTip="Atualizar baterias e monitores",
                                        accessibleName="Atualizar baterias e monitores")
        self._refresh_btn.clicked.connect(self._refresh_batteries_manually)
        self._theme_btn = QPushButton(objectName="iconBtn")
        if on_toggle_theme is None:
            on_toggle_theme = lambda: self.apply_theme(not self._dark)
        self._theme_btn.clicked.connect(on_toggle_theme)
        header = [self._theme_btn, self._refresh_btn]
        if on_settings is not None:
            self.settings_button = QPushButton(ICON_SETTINGS, objectName="iconBtn", toolTip="Configurações",
                                               accessibleName="Configurações")
            self.settings_button.clicked.connect(on_settings)
            header.append(self.settings_button)
        self._add_header("Desk-ctrl", *header)  # valem para o painel todo
        self._add_header("Baterias")
        self._battery_grid = QGridLayout()
        self._battery_grid.setSpacing(6)
        self._battery_grid.setColumnStretch(0, 1)
        self._battery_grid.setColumnStretch(1, 1)
        self._body.addLayout(self._battery_grid)
        self._body.addSpacing(6)

        self.link = QPushButton(ICON_LINK, objectName="linkBtn", checkable=True,
                                toolTip="Vincular brilho dos monitores")
        self.link.setAccessibleName(self.link.toolTip())
        self.link.toggled.connect(self._link_brightness)
        self._add_header("Monitores", self.link)
        # Duas páginas no mesmo espaço (um quadro por monitor, ou um só): vincular não muda a altura.
        self._monitor_pages = QStackedWidget()
        self._body.addWidget(self._monitor_pages)
        self._monitors, self._group_page = QVBoxLayout(), QVBoxLayout()
        for layout in (self._monitors, self._group_page):
            page = QWidget()
            page.setLayout(layout)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(6)
            self._monitor_pages.addWidget(page)
        self._rgb_section = QWidget()
        self._body.addWidget(self._rgb_section)
        section = QVBoxLayout(self._rgb_section)
        section.setContentsMargins(0, 6, 0, 0)
        section.setSpacing(self._body.spacing())
        lights = Block()

        self.mode_button = QPushButton(objectName="modeBtn", accessibleName="Modo do gabinete")
        self._mode_menu = QMenu(self.mode_button)
        self._mode_actions = {}
        self._rgb_modes = ()
        self._fill_modes(RGB_MODES)
        self.mode_button.setMenu(self._mode_menu)
        self.off_button = QPushButton("Desligar", objectName="chipBtn")
        self.off_button.clicked.connect(lambda: submit(MenuAction("rgb_on" if self._rgb_off else "rgb_off")))
        self._add_header("Gabinete", self.mode_button, self.off_button, layout=section)
        self.color_bar = ColorBar()
        self.color_bar.picked.connect(lambda rgb: submit(MenuAction("rgb_color", rgb)))
        section.addWidget(lights)
        lights.rows.addWidget(self.color_bar)
        self._zone_bar = QFrame(objectName="segmentedBar", accessibleName="Zona do Ambilight")
        zones = QHBoxLayout(self._zone_bar)
        zones.setContentsMargins(2, 2, 2, 2)
        zones.setSpacing(2)
        self._zone_buttons = {}
        for key, name in AMBILIGHT_ZONES:
            button = QPushButton(name, objectName="zoneBtn", accessibleName=f"Ambilight: {name}")
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            button.clicked.connect(lambda checked=False, value=key: submit(MenuAction("rgb_ambilight_zone", value)))
            self._zone_buttons[key] = button
            zones.addWidget(button, {"full": 72, "left": 62, "center": 52, "right": 52}[key])
        lights.rows.addWidget(self._zone_bar)
        self._rgb_bar = bar = QFrame(objectName="segmentedBar", accessibleName="Brilho do gabinete")
        segments = QHBoxLayout(bar)
        segments.setContentsMargins(2, 2, 2, 2)
        segments.setSpacing(2)
        self._rgb_brightness_buttons = {}
        for name, level in RGB_BRIGHTNESS_LEVELS:
            button = QPushButton(name, objectName="segBtn", accessibleName=f"Brilho do gabinete {name}")
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            button.clicked.connect(lambda checked=False, value=level: submit(MenuAction("rgb_brightness", value)))
            self._rgb_brightness_buttons[level] = button
            segments.addWidget(button, 1)
        lights.rows.addWidget(bar)
        self.rival_button = QPushButton("A ASUS está controlando as luzes. Assumir", objectName="chipBtn")
        self.rival_button.setToolTip("Pausa o serviço de luzes da ASUS. O Windows vai pedir permissão.")
        self.rival_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.rival_button.clicked.connect(lambda: submit(MenuAction("rgb_take_over")))
        lights.rows.addWidget(self.rival_button)
        self._body.addStretch()  # com o painel aberto, a sobra de altura fica embaixo
        self._status = _plain_label()
        self._status.setParent(self._card)
        self._status.setObjectName("statusToast")
        self._status.setWordWrap(True)
        self._status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._status.hide()
        self._clicks.watch(*self.findChildren(QPushButton))
        self.apply_state(AppState())
        self.apply_theme(self._dark)

    def _fill_modes(self, modes):
        if modes == self._rgb_modes:
            return
        self._rgb_modes = modes
        self._mode_menu.clear()
        self._mode_actions.clear()
        for key, name in modes:
            choice = self._mode_menu.addAction(name)
            choice.setCheckable(True)
            choice.triggered.connect(
                lambda checked=False, mode=key: self._submit(MenuAction("rgb_mode", mode)))
            self._mode_actions[key] = choice

    def _add_header(self, title, *buttons, layout=None):
        row = QHBoxLayout()
        row.setSpacing(4)
        row.addWidget(QLabel(title, objectName="section"))
        row.addStretch()
        for button in buttons:
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            row.addWidget(button)
        (layout if layout is not None else self._body).addLayout(row)

    def _update_batteries(self, readings):
        known = {pill.reading.key for pill in self._battery_pills}
        self._batteries = readings
        _clear_widgets(self._battery_grid)
        self._battery_pills.clear()
        self._charging_pills.clear()
        if not readings:
            placeholder = QLabel("Procurando baterias…" if self._finding[1] else "Nenhuma bateria detectada",
                                 objectName="secondary")
            self._battery_grid.addWidget(placeholder, 0, 0, 1, 2)
            placeholder.show()
        # Até 2 aparelhos, um por linha; de 3 a 4, dois: ligar ou tirar um não muda a altura.
        columns = 1 if len(readings) <= BATTERY_ROWS else 2
        for index, reading in enumerate(readings):
            pill = BatteryPill(reading, self._dark)
            pill.surface = self._glass.surface if self._glass else None
            pill.set_off_bar(reading.key in self._off_bar)
            pill.clicked.connect(self.bar_toggled)
            self._battery_pills.append(pill)
            if reading.state == "charging":
                pill.set_charge_phase(self._charge_phase)
                self._charging_pills.append(pill)
            self._battery_grid.addWidget(pill, index // columns, index % columns, 1, 3 - columns)
            pill.show()
        for row in range(BATTERY_ROWS):
            # A linha vazia não ganha o espaço entre linhas, então ele entra na altura dela.
            empty = row and len(readings) <= row
            gap = self._battery_grid.spacing() if empty else 0
            self._battery_grid.setRowMinimumHeight(row, PILL_HEIGHT + gap)
        self._sync_charge_timer()
        for pill in self._battery_pills:
            if pill.reading.key not in known:
                motion.enter(pill, motion.style("batteries"))

    def set_off_bar(self, keys):
        if self._off_bar != frozenset(keys):
            self._off_bar = frozenset(keys)
            for pill in self._battery_pills:
                pill.set_off_bar(pill.reading.key in self._off_bar)

    def _sync_charge_timer(self):
        if self.isVisible() and self._charging_pills and motion.style("charging"):
            if not self._charge_timer.isActive():
                self._charge_timer.start()
        else:
            self._charge_timer.stop()

    def _refresh_batteries_silently(self):
        if self.isVisible() and not self._refresh_btn.property("busy"):
            self._submit(MenuAction("refresh_batteries", "silent"))

    def _refresh_batteries_manually(self):
        if self._open_refresh_timer.isActive():
            self._open_refresh_timer.start()
        self._submit(MenuAction("refresh_batteries"))
        self._submit(MenuAction("refresh_monitors"))
        self._submit(MenuAction("rgb_check", "sensors"))  # controlador ou sensor ligado depois

    def _advance_charge(self):
        if not motion.style("charging"):  # desligada nas Configurações com o painel aberto
            self._charge_timer.stop()
        self._charge_phase = (self._charge_phase + self._charge_timer.interval() / 1500) % 1.0
        for pill in self._charging_pills:
            pill.set_charge_phase(self._charge_phase)

    def _update_glass(self):
        """Procura o efeito para a tela como está agora e o liga atrás da janela."""
        if self.glass_finder is None:
            return None
        hwnd = int(self.winId())
        glass = self.glass_finder(hwnd, self._dark, *PANEL_INK[self._dark], self._behind)
        # Nada ligado antes nem agora: não há o que desfazer na janela.
        if (glass or self._glass) and not apply_effect(hwnd, glass) and glass and glass.surface:
            return None  # o Windows recusou o vidro: fica o fundo normal
        return glass

    def apply_theme(self, dark):
        if dark == self._dark:
            self._paint_theme(dark)
        else:
            motion.swap(self._card, motion.style("theme"), lambda: self._paint_theme(dark))

    def _paint_theme(self, dark):
        self._dark = dark
        self._glass = self._update_glass() if self._opening or self.isVisible() else None
        self._theme_btn.setText(ICON_SUN if dark else ICON_MOON)
        theme_label = "Usar tema claro" if dark else "Usar tema escuro"
        self._theme_btn.setToolTip(theme_label)
        self._theme_btn.setAccessibleName(theme_label)
        self.setStyleSheet(build_stylesheet(dark, self._glass))
        if not self._status.isHidden():
            self._position_status_toast()
        for pill in self._battery_pills:
            pill.set_look(dark, self._glass.surface if self._glass else None)

    def break_link(self):
        if self.link.isChecked():
            self._set_link_visual(False)

    def _rebuild_monitors(self, monitors, keys):
        self._monitor_keys = keys
        _clear_widgets(self._monitors)
        self._sliders.clear()
        self._sdr_rows.clear()
        self._monitor_rows.clear()
        _clear_widgets(self._group_page)
        self._group = self._group_sdr = None
        can_link = len(monitors) >= 2
        self.link.setVisible(can_link)
        self.link.setEnabled(can_link)
        if not can_link:
            self.link.setChecked(False)
        if not monitors:
            placeholder = QLabel("Procurando monitores…" if self._finding[0]
                                 else "Nenhum monitor encontrado", objectName="secondary")
            self._monitors.addWidget(placeholder)
            placeholder.show()
        for monitor in monitors:
            device = monitor.device_name
            block = Block(monitor.friendly_name)
            row = LevelRow("Brilho", f"Brilho de {monitor.friendly_name}")
            if monitor.kind == "soft":
                row.setToolTip("Este monitor não aceita comandos de brilho: o app escurece a imagem.")
            row.slider.valueChanged.connect(
                lambda value, name=device: self._brightness_changed(name, value))
            row.slider.sliderReleased.connect(self._flush_brightness)
            block.rows.addWidget(row)
            block.wheel_row = row
            self._sliders[device] = row.slider, row.percent
            self._monitor_rows.append((block, block.title, monitor.friendly_name))
            if monitor.sdr is not None:
                self._sdr_rows[device] = self._sdr_row(block, device, monitor.friendly_name)
            self._monitors.addWidget(block)
            block.show()
        if can_link:
            self._build_group(monitors)
        self._show_page()

    def _build_group(self, monitors):
        """O quadro único de quando os monitores estão vinculados."""
        first = monitors[0].device_name
        block = Block("Todos os monitores")
        names = _ElidedLabel(" · ".join(m.friendly_name for m in monitors))
        names.setObjectName("secondary")
        block.rows.addWidget(names)
        self._group = row = LevelRow("Brilho", "Brilho de todos os monitores")
        row.slider.valueChanged.connect(lambda value: self._brightness_changed(first, value))
        row.slider.sliderReleased.connect(self._flush_brightness)
        block.rows.addWidget(row)
        block.wheel_row = row
        if self._sdr_rows:
            self._group_sdr = self._sdr_row(block, next(iter(self._sdr_rows)), "todos os monitores")
        block.rows.insertStretch(0)
        block.rows.addStretch()
        self._group_page.addWidget(block)
        block.show()

    def _show_page(self):
        page = int(self.link.isChecked() and self._group is not None)
        if page != self._monitor_pages.currentIndex() and motion.style("monitors") == "merge":
            motion.merge(
                self._monitor_pages,
                lambda: self._monitor_pages.setCurrentIndex(page),
                lambda: [
                    w
                    for w in self._monitor_pages.widget(0).findChildren(Block)
                    if w.parentWidget() is self._monitor_pages.widget(0)
                ],
                joining=bool(page),
                goal=lambda: self._group,
            )
        elif page != self._monitor_pages.currentIndex():
            motion.swap(
                self._monitor_pages,
                motion.style("monitors"),
                lambda: self._monitor_pages.setCurrentIndex(page),
                forward=bool(page),
            )

    def _sdr_row(self, block, device, name):
        row = LevelRow("SDR", f"Brilho SDR de {name}")
        row.setToolTip("Brilho do que não é HDR, com o HDR do Windows ligado")
        row.slider.valueChanged.connect(lambda value: self._sdr_changed(device, value))
        row.slider.sliderReleased.connect(self._flush_brightness)
        block.rows.addWidget(row)
        return row

    def _set_brightness_display(self, device, value, glide=False):
        slider, percent = self._sliders[device]
        if glide:
            slider.glide(value)
        else:
            slider.settle()
            with QSignalBlocker(slider):
                slider.setValue(value)
        percent.setText(f"{slider.value()}%")
        if self._group is not None and device == next(iter(self._sliders)):
            self._group.show_value(value, glide)

    def _show_linked_brightness(self, value):
        for device in self._sliders:
            self._set_brightness_display(device, value)

    def _set_link_visual(self, checked):
        with QSignalBlocker(self.link):
            self.link.setChecked(checked)
        tooltip = "Desvincular brilho dos monitores" if checked else "Vincular brilho dos monitores"
        self.link.setToolTip(tooltip)
        self.link.setAccessibleName(tooltip)
        self._show_page()

    def _link_brightness(self, checked):
        self._set_link_visual(checked)
        if checked and self._sliders:
            first_slider, _ = next(iter(self._sliders.values()))
            target = first_slider.value()
            differs = any(slider.value() != target for slider, _ in self._sliders.values())
            for device in self._sliders:
                self._set_brightness_display(device, target, glide=True)
            had_pending_action = bool(self._pending)
            self._pending = {k: a for k, a in self._pending.items() if a.kind == "set_sdr"}
            if differs or had_pending_action:
                self._submit(MenuAction("set_all_brightness", target))
        elif not checked:
            self._flush_brightness()

    def _brightness_changed(self, device, value):
        if self.link.isChecked():
            self._show_linked_brightness(value)
            action = MenuAction("set_all_brightness", value)
        else:
            self._set_brightness_display(device, value)
            action = MenuAction("set_monitor_brightness", value, device)
        self._queue_level(action)

    def _sdr_changed(self, device, value):
        devices = list(self._sdr_rows) if self.link.isChecked() else [device]
        for name in devices:
            self._show_sdr(name, value)
        # todos na fila antes do primeiro envio: saem juntos
        self._pending.update({("set_sdr", d): MenuAction("set_sdr", value, d) for d in devices})
        self._start_sending()

    def _show_sdr(self, device, value, glide=False):
        self._sdr_rows[device].show_value(value, glide)
        if self._group_sdr is not None and device == next(iter(self._sdr_rows)):
            self._group_sdr.show_value(value, glide)

    def _queue_level(self, action):
        """O primeiro valor sai na hora; os seguintes, um por intervalo; o último sempre sai."""
        self._pending[action.kind, action.device_name] = action
        self._start_sending()

    def _start_sending(self):
        if not self._brightness_timer.isActive():
            self._send_interval()

    def _send_interval(self):
        if self._pending:
            self._brightness_timer.start()
            self._flush_brightness()

    def _flush_brightness(self):
        pending, self._pending = self._pending, {}
        for action in pending.values():
            self._submit(action)

    def _editing(self):
        sliders = [slider for slider, _ in self._sliders.values()]
        sliders += [row.slider for row in self._sdr_rows.values()]
        sliders += [row.slider for row in (self._group, self._group_sdr) if row is not None]
        return any(slider.isSliderDown() for slider in sliders)

    def apply_state(self, state: AppState):
        dragging = self._editing()
        finding = (state.finding_monitors, state.finding_batteries)
        # Arrastando, nada muda de tamanho: o controle sairia de baixo do mouse.
        if not dragging and (
            self._batteries != state.batteries or self._finding[1] != finding[1]
        ):
            self._finding = (self._finding[0], finding[1])
            self._update_batteries(state.batteries)
        # Keep active controls alive and ignore stale readings while editing.
        if (not state.applying_brightness and not self._pending
                and not dragging):
            keys = tuple((m.device_name, m.friendly_name, m.sdr is None, m.kind) for m in state.monitors)
            if self._monitor_keys != keys or self._finding[0] != finding[0]:
                self._finding = (finding[0], self._finding[1])
                self._rebuild_monitors(state.monitors, keys)
            if self.link.isChecked() and len({m.brightness for m in state.monitors}) > 1:
                self._set_link_visual(False)
            for monitor in state.monitors:
                self._set_brightness_display(monitor.device_name, monitor.brightness, glide=True)
                if monitor.sdr is not None:
                    self._show_sdr(monitor.device_name, monitor.sdr, glide=True)
        self._sync_charge_timer()
        busy = state.refreshing_batteries
        _set_style_property(self._refresh_btn, "busy", busy)
        self._refresh_btn.setText(ICON_BUSY if busy else ICON_REFRESH)
        self._refresh_btn.setToolTip("Atualizando baterias..." if busy else "Atualizar baterias")
        self._refresh_btn.setEnabled(not busy)
        self._rgb_section.setVisible(state.rgb_available)
        self._rgb_section.setEnabled(state.rgb_available)
        self._rgb_off = state.rgb_off
        self._fill_modes(state.rgb_modes)
        self.mode_button.setText(f'{dict(state.rgb_modes).get(state.rgb_mode, "Modo")} ▾')
        self.mode_button.setEnabled(not state.rgb_off)
        self.off_button.setText("Ligar" if state.rgb_off else "Desligar")
        self.off_button.setAccessibleName("Ligar gabinete" if state.rgb_off else "Desligar gabinete")
        self._mode_actions["default"].setEnabled(state.can_restore_rgb or state.has_rgb_snapshot)
        for key, choice in self._mode_actions.items():
            choice.setChecked(key == state.rgb_mode)
        _set_style_property(self.off_button, "active", state.rgb_off)
        show_color = not state.rgb_off and state.rgb_mode in state.rgb_color_modes
        self.color_bar.show_color(state.rgb_color if show_color else None)
        self.rival_button.setVisible(state.rgb_blocked)
        # Só o Ambilight tem zona; nos outros modos a barra some.
        self._zone_bar.setVisible(not state.rgb_off and state.rgb_mode == "ambilight")
        for key, button in self._zone_buttons.items():
            _set_style_property(button, "selected", key == state.ambilight_zone)
        self._rgb_bar.setEnabled(state.rgb_dims_every_mode or not state.rgb_mode
                                 or state.rgb_mode in state.rgb_color_modes)
        for level, button in self._rgb_brightness_buttons.items():
            _set_style_property(button, "selected", level == state.rgb_brightness)
        # Propagate nested layout hints before sizing the popup, even while hidden.
        # Os quadros dos monitores também: sem isto, a primeira abertura nascia baixa e crescia depois.
        self._monitor_pages.updateGeometry()
        self._rgb_section.layout().activate()
        self._body.invalidate()
        self._body.activate()
        self.layout().invalidate()
        self._status.setText(state.status_message)
        if state.status_message:
            self._position_status_toast()
        self._status.setVisible(bool(state.status_message))

    def _position_status_toast(self):
        width = max(1, self._card.width() - 16)
        height = self._status.heightForWidth(width)
        if height < 0:
            height = self._status.sizeHint().height()
        self._status.setGeometry(8, max(8, self._card.height() - height - 8), width, height)
        self._status.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._status.isHidden():
            self._position_status_toast()

    def fitted_size(self):
        """Tamanho que o conteúdo pede, sem mexer na janela."""
        self.ensurePolished()
        layout = self.layout()
        layout.activate()
        height = layout.sizeHint().height()
        if layout.hasHeightForWidth():
            height = layout.totalHeightForWidth(CARD_WIDTH)
        return QSize(CARD_WIDTH, height)

    def open_panel(self):
        """Mostra sem tomar o foco e mantém a barra em auto-ocultar levantada."""
        self._keeper.remember_foreground()
        self._close_reason = None
        if self._ghost is not None:
            self._ghost.clear()
        if self.glass_finder is not None or self._glass is not None:
            # Antes de aparecer: depois, a captura da tela pegaria o próprio painel.
            self._behind = self._meter(self.screen(), self.geometry()) if self._meter else None
            self._opening = True
            self.apply_theme(self._dark)
            self._opening = False
        style = motion.style("panel")
        if style in ("slide", "fade"):
            self._arrive(style)
        self.show()
        self._keeper.opened(int(self.winId()))
        self._input_timer.start()
        self._greet(style)

    def place(self, target):
        """Lugar e tamanho do painel; entrando, ele continua a caminho deste lugar."""
        self._home = QRect(target)
        target = target.translated(0, self._drift)
        if target != self.geometry():
            self.setGeometry(target)

    def _away(self):
        """Para que lado fica a barra de tarefas: é de lá que o painel vem e para lá que vai."""
        home = self._home if self._home is not None else self.geometry()
        return -1 if home.center().y() < self.screen().geometry().center().y() else 1

    def _arrive(self, style):
        self._arrived()
        if self._home is None:
            self._home = self.geometry()
        distance = 26 * self._away() if style == "slide" else 0

        def step(t):
            eased = motion.smooth(t)
            self.setWindowOpacity(min(1.0, eased * 1.1))
            self._drift = round(distance * (1 - eased))
            self.place(self._home)

        step(0.0)
        self._arriving = motion.animate(self, motion.ENTER_MS, step, self._arrived)

    def _arrived(self):
        """No lugar e opaco, tenha a entrada terminado ou sido interrompida."""
        run, self._arriving = self._arriving, None
        if run is not None:
            motion.halt(run)
            self._drift = 0
            self.setWindowOpacity(1.0)
            self.place(self._home)

    def _greet(self, style):
        """O que entra dentro do painel que acabou de abrir."""
        if not self.isVisible():
            return
        if style == "cascade":
            # Cada parte inteira, e não os quadros dentro dela: a parte cortaria o que passa da borda.
            parts = [self._monitor_pages, self._rgb_section, *self._battery_pills]
            parts += [
                w
                for w in self._card.findChildren(
                    QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly
                )
                if w.objectName() in ("section", "iconBtn", "linkBtn")
            ]
            parts = [w for w in parts if w.isVisible()]
            tops = {w: w.y() // 24 for w in parts}
            order = sorted(set(tops.values()))
            for part in parts:
                motion.enter(
                    part,
                    "fade" if isinstance(part, QPushButton) else "up",
                    order.index(tops[part]) * motion.STAGGER_MS * 2,
                )
        else:
            for index, pill in enumerate(self._battery_pills):
                motion.enter(pill, motion.style("batteries"), index * motion.STAGGER_MS)
        if motion.style("sliders") == "fill":
            for slider in self.findChildren(WheelSlider):
                if slider.isVisible():
                    slider.glide(slider.value(), start=slider.minimum())

    def hide(self):
        style = motion.style("panel")
        if style and self.isVisible():
            if self._ghost is None:
                self._ghost = motion.Ghost(self)
            self._ghost.leave(
                self._photo(), self.geometry(), 20 * self._away() if style == "slide" else 0
            )
        super().hide()

    def _photo(self):
        """O painel como está na tela: só assim o vidro vem junto."""
        if QApplication.platformName() != "windows" or self._arriving is not None:
            return self.grab()
        corner = self.geometry().topLeft() - self.screen().geometry().topLeft()
        return self.screen().grabWindow(0, corner.x(), corner.y(), self.width(), self.height())

    def close_panel(self):
        """Fecha a pedido do usuário e devolve o primeiro plano a quem o tinha."""
        self._close_reason = CLOSE_TOGGLE
        self.hide()

    def _keeper_close(self, reason):
        if not self.isVisible():
            return
        popup = QApplication.activePopupWidget()
        if reason == CLOSE_FOREGROUND:
            if popup is not None and self._focus.foreground() == int(popup.winId()):
                return  # foi só o menu de modos que abriu
            self._close_reason = reason
            QTimer.singleShot(0, self.hide)  # fora do callback do Windows
            return
        self._close_reason = reason
        self.hide()

    def _poll_input(self):
        if not self.isVisible():
            return
        popup = QApplication.activePopupWidget()
        anchor = _as_rect(popup.frameGeometry()) if popup is not None else self.anchor_finder()
        self._keeper.poll(_as_rect(self.frameGeometry()), anchor)

    def showEvent(self, event):
        super().showEvent(event)
        if self.isVisible():
            self._open_refresh_timer.start()
        self._sync_charge_timer()

    def hideEvent(self, event):
        self._arrived()
        self._open_refresh_timer.stop()
        self._charge_timer.stop()
        self._input_timer.stop()
        self._mode_menu.close()
        reason, self._close_reason = self._close_reason, None
        self._keeper.closed(reason)
        self._flush_brightness()
        self._brightness_timer.stop()
        self.color_bar.finish_drag()  # senão a barra ignora as cores seguintes para sempre
        self.last_hidden_at = monotonic()
        super().hideEvent(event)


class _StateBridge(QObject):
    state_updated = Signal()


def notify_existing_instance(server_name: str = SINGLE_INSTANCE_NAME, timeout_ms: int = 500,
                             request: bytes = _SHOW_REQUEST) -> bool:
    deadline = monotonic() + max(0, timeout_ms) / 1000
    socket = QLocalSocket()
    while True:
        socket.connectToServer(server_name)
        if (socket.state() == QLocalSocket.LocalSocketState.ConnectedState
                or socket.waitForConnected(max(0, int((deadline - monotonic()) * 1000)))):
            break
        socket.abort()
        remaining = deadline - monotonic()
        if remaining <= 0:
            return False
        # The first process may have acquired the mutex before opening its pipe.
        sleep(min(0.025, remaining))
    if socket.write(request) != len(request):
        socket.abort()
        return False
    while socket.bytesToWrite():
        if not socket.waitForBytesWritten(max(0, int((deadline - monotonic()) * 1000))):
            socket.abort()
            return False
    socket.disconnectFromServer()
    return True
