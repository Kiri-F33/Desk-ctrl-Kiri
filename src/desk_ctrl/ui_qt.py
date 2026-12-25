"""Compact Qt flyout for the Windows notification area."""

from math import cos, pi, sin
from time import monotonic, sleep
import winreg

from PySide6.QtCore import (
    QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSignalBlocker, QSize, Qt, QTimer,
    Signal,
)
from PySide6.QtGui import (
    QActionGroup, QColor, QLinearGradient, QPainter, QPainterPath, QPainterPathStroker, QPen,
)
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtWidgets import (
    QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu,
    QPushButton, QSizePolicy, QStackedWidget, QSlider, QStyle, QStyleOptionSlider,
    QVBoxLayout, QWidget,
)

from . import motion
from .ajazz_effects import AHEAD, BACK, EFFECT_MODES, EFFECTS, FOLLOW, SPEEDS
from .backdrop import default_meter
from .battery_common import BatteryReading, format_battery_label
from .charge_badge import bolt_path, clip_around, draw_bolt
from .display_settings import UPDATE_INTERVAL_MS
from .glass import apply_effect
from .keyboard_view import KeyboardView
from .look import look
from .material import GLASS_BORDER_DARK, GLASS_BORDER_LIGHT
from .rgb_live import AMBILIGHT_ZONES, LIVE_RGB_MODE_KEYS
from .rgb_ms_argb import RGB_BRIGHTNESS_LEVELS, RGB_MODES
from .taskbar import Rect
from .taskbar_focus import CLOSE_FOREGROUND, CLOSE_TOGGLE, POLL_MS as INPUT_POLL_MS, BarKeeper, default_focus
from .tray import AppState, MenuAction
from .wheel import WheelSteps
from .windows_integration import SINGLE_INSTANCE_NAME

CARD_WIDTH = 325
MIN_HEIGHT = 262  # a da aba Luzes no gabinete, com o Ambilight: Baterias e Monitores a acompanham
CARD_RADIUS, GLASS_RADIUS = 12, 8  # sobre o vidro, o canto é o que o Windows recorta
SIDE = 14  # margem dos lados do painel
GAP = 8
FONT = '"Verdana", "Segoe UI Symbol"'  # a segunda tem o ✓ e as setas
DEBOUNCE_MS = UPDATE_INTERVAL_MS
OPEN_REFRESH_MS = 3500
RING, RING_WIDTH = 40, 5
BATTERY_HEIGHT, BATTERY_COLUMNS = 74, 4
SLIDER_INSET = 3  # folga nas pontas do trilho para a bolinha não ser cortada
_SHOW_REQUEST = b"show\n"
_QUIT_REQUEST = b"quit\n"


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
    dark: tuple(QColor(c).getRgb()[:3] for c in (look(dark).text, look(dark).secondary))
    for dark in (True, False)
}


def _rgba(color) -> str:
    return "rgba({}, {}, {}, {})".format(*color)


# desenhos da "Segoe Fluent Icons" (Windows 11) e da "Segoe MDL2 Assets" (Windows 10)
ICON_REFRESH, ICON_BUSY, ICON_SETTINGS, ICON_LINK = "\ue72c", "\ue712", "\ue713", "\ue71b"
ICON_SUN, ICON_MOON = "\ue706", "\ue708"


HDR_HIT = 24  # altura de clique do botão "HDR"; o desenho dele é mais baixo, do tamanho do nome
HDR_GAP = 6  # entre o nome do monitor e o botão
HDR_WAIT_MS = 5000  # por monitor: o serviço espera o Windows até 3 s e pode nem responder


def title_chip_style(text, busy, accent, radius) -> str:
    """O botão ao lado do nome do monitor, nos dois painéis; vem depois das outras regras.

    A margem fica dentro do botão: o desenho tem 18 px e o clique vale nos 24 px.
    """
    return f"""
        QPushButton#chipBtn[titleChip="true"] {{
            margin: 1px 0 5px 0; padding: 0 7px; min-height: 0; border-radius: {radius}px;
        }}
        QPushButton#chipBtn[titleChip="true"][busy="true"] {{
            background-color: {busy}; color: {text}; border: 1px dashed {text};
        }}
        QPushButton#chipBtn[titleChip="true"]:focus {{
            border: 2px solid {text}; padding: 0 6px;
        }}
        QPushButton#chipBtn[titleChip="true"][active="true"]:focus {{
            border: 3px double {accent}; padding: 0 5px; background-clip: padding;
        }}
        QPushButton#chipBtn[titleChip="true"][busy="true"]:focus {{ border: 2px dashed {text}; }}
    """


# Vale nos dois painéis e vem depois das outras regras: com a marca a caminho, só ela tem fundo.
SEGMENT_MOVING = """
        QPushButton#segBtn[moving="true"] {
            background-color: transparent; border-color: transparent;
        }
"""


def build_stylesheet(dark: bool, glass=None) -> str:
    c = look(dark)
    bg, border, text, secondary, low = c.page, c.border, c.text, c.secondary, c.low
    button, hover, groove = c.button, c.hover, c.groove
    card, radius, faint, faint_low = bg, CARD_RADIUS, secondary, low
    if glass is not None:
        card = _rgba(glass.tint)
        if glass.surface is not None:
            radius = GLASS_RADIUS
            border = _rgba(GLASS_BORDER_DARK if dark else GLASS_BORDER_LIGHT)
            button, hover, groove = (_rgba((*c.veil, a)) for a in (22, 44, 60))
            # Sem quadro por baixo, só a cor do texto é garantida sobre o vidro.
            faint = faint_low = text
    return f"""
        QFrame#card {{
            background-color: {card}; border: 1px solid {border}; border-radius: {radius}px;
        }}
        QLabel, QPushButton, QMenu {{ font-family: {FONT}; font-size: 12px; }}
        QLabel, QPushButton {{ color: {text}; }}
        QPushButton#linkBtn, QPushButton#iconBtn {{
            font-family: "Segoe Fluent Icons", "Segoe MDL2 Assets"; font-size: 13px;
        }}
        QLabel#secondary {{ color: {faint}; }}
        QLabel#note {{ color: {faint}; font-size: 11px; }}
        QLabel#section, QLabel#blockTitle {{ font-weight: 600; }}
        QLabel#section[main="true"] {{ font-size: 13px; }}
        QFrame#block {{ background: transparent; border: none; }}
        QLabel#statusToast {{
            background-color: {bg}; border: 1px solid {low}; color: {text};
            border-radius: 8px; padding: 4px 8px; font-size: 11px;
        }}
        QFrame#battery QLabel {{ font-size: 11px; }}
        QFrame#battery QLabel#batteryName {{ color: {faint}; }}
        QFrame#battery[lowBattery="true"] QLabel#batteryValue {{ color: {faint_low}; }}
        QFrame#battery[standby="true"] QLabel#batteryValue {{ color: {faint}; }}
        QPushButton {{
            background-color: transparent; border: 1px solid {border}; border-radius: 12px;
            padding: 2px 9px; min-height: 19px;
        }}
        QPushButton:hover {{ background-color: {hover}; }}
        QPushButton:focus {{ outline: none; }}
        QPushButton:disabled {{ color: {secondary}; background-color: transparent; }}
        QPushButton#linkBtn:checked {{
            background-color: {c.accent}; color: {c.on_accent}; border-color: {c.accent};
        }}
        QPushButton#modeBtn, QPushButton#chipBtn, QPushButton#segBtn {{ font-size: 11px; }}
        QPushButton#modeBtn::menu-indicator {{ image: none; width: 0; }}
        QPushButton#iconBtn, QPushButton#linkBtn {{ min-width: 15px; padding: 2px 5px; }}
        QPushButton#iconBtn[busy="true"] {{ background-color: {button}; }}
        QFrame#segmentedBar {{ background-color: {button}; border-radius: 13px; }}
        QPushButton#segBtn {{
            padding: 1px 2px; min-height: 18px; border-color: transparent; border-radius: 11px;
        }}
        QPushButton#segBtn:disabled {{ border-color: transparent; }}
        QPushButton#chipBtn[active="true"], QPushButton#segBtn[selected="true"] {{
            background-color: {c.accent}; color: {c.on_accent}; border-color: {c.accent};
        }}
        QPushButton#segBtn[selected="true"]:disabled {{
            background-color: {groove}; color: {text}; border-color: transparent;
        }}
        {title_chip_style(text, button, c.accent, 9)}
        {SEGMENT_MOVING}
        QSlider::groove:horizontal {{
            height: 4px; margin: 0 {SLIDER_INSET}px; border-radius: 2px; background: {groove};
        }}
        QSlider::sub-page:horizontal {{ background: {c.accent}; border-radius: 2px; }}
        QSlider::handle:horizontal {{
            width: 16px; margin: -6px 0; background: transparent; border-radius: 8px;
        }}
        QMenu {{ background-color: {bg}; color: {text}; border: 1px solid {c.border}; padding: 4px; }}
        QMenu::item {{ padding: 4px 14px; }}
        QMenu::item:selected {{ background-color: {c.hover}; }}
        QMenu::separator {{ background: {c.border}; height: 1px; margin: 3px 5px; }}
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
        inside = self.contentsRect()  # a margem guarda o lugar de quem fica ao lado do texto
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, inside.width())
        painter.drawText(inside, self.alignment(), text)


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
        c = look(self.dark)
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
        pen = QPen(QColor(c.low if self.low_battery else c.secondary), 1.25)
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


def paint_ring(painter, box, percent, color, track, style="", phase=0.0):
    """Anel de bateria; `style` é a animação de quem carrega (outro valor fica parado)."""
    painter.save()
    painter.setBrush(Qt.BrushStyle.NoBrush)
    half = RING_WIDTH / 2
    ring = box.adjusted(half, half, -half, -half)
    flat, rounded = Qt.PenCapStyle.FlatCap, Qt.PenCapStyle.RoundCap

    def arc(start, end, ink, cap=rounded, dashes=None):
        pen = QPen(ink, RING_WIDTH, Qt.PenStyle.SolidLine, cap)
        if dashes is not None:
            pen.setDashPattern([1.0, 1.0])
            pen.setDashOffset(dashes)
        painter.setPen(pen)
        painter.drawArc(ring, round((90 - start) * 16), -round((end - start) * 16))

    painter.setPen(QPen(track, RING_WIDTH))
    painter.drawEllipse(ring)
    full = 360 * max(0, min(100, percent)) / 100
    if full:
        arc(0, full, color)
        if style == "sweep":
            head = (full + 50) * phase
            start, end = max(0.0, head - 50), min(full, head)
            if end > start:
                arc(start, end, QColor(255, 255, 255, 120))
        elif style == "breathe":
            arc(0, full, QColor(255, 255, 255, round(60 * (1 - cos(2 * pi * phase)))))
        elif style == "stripes":
            arc(0, full, QColor(255, 255, 255, 80), flat, -2 * phase)
    painter.restore()


class BatteryRing(QFrame):
    """Um aparelho; o clique tira ele da barra de tarefas ou põe de volta."""

    clicked = Signal(str)
    tall = BATTERY_HEIGHT

    def __init__(self, reading: BatteryReading, dark: bool):
        super().__init__(objectName="battery")
        self.setFixedHeight(self.tall)
        self.reading = reading
        self.dark = dark
        self.surface = None  # fundo do anel sobre o vidro; None: nenhum
        self._phase = 0.0
        self.setProperty("lowBattery", reading.low_battery)
        self.setProperty("standby", reading.state == "standby")
        self._icon = _DeviceIcon(reading.source, reading.low_battery, dark, reading.state == "charging")
        name = _ElidedLabel(short_battery_name(reading))
        name.setObjectName("batteryName")
        value = _plain_label(_battery_value(reading))
        value.setObjectName("batteryValue")
        self._lay_out(name, value)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)  # redesenha ao entrar e sair o mouse
        self.set_off_bar(False)

    def _lay_out(self, name, value):
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        above = (RING - self._icon.height()) // 2
        column.addSpacing(above)
        column.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignHCenter)
        column.addSpacing(RING - self._icon.height() - above + 2)
        for label in (name, value):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            column.addWidget(label, 1)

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
        c, reading = look(self.dark), self.reading
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF((self.width() - RING) / 2, 0, RING, RING)
        if self.surface is not None:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(*self.surface))
            painter.drawEllipse(box)
        charging = reading.state == "charging"
        color = c.charge if charging else c.low if reading.low_battery else c.accent
        if reading.state == "standby":
            color = c.secondary
        percent = reading.percent
        if percent is None:
            percent = 50 if charging else 0
        paint_ring(painter, box, percent, QColor(color),
                   QColor(c.secondary if self.underMouse() else c.groove),
                   motion.style("charging") if charging else "", self._phase)


class ColorBar(QWidget):
    """Barra única de cor: branco na ponta esquerda e todos os tons no resto."""

    picked = Signal(object)  # (r, g, b)
    WHITE = 0.08  # parte da barra que é branca
    KNOB = 30  # espaço da bolinha nas pontas

    def __init__(self, name="Cor do gabinete"):
        super().__init__(accessibleName=name, toolTip="Arraste para escolher a cor")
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
        color = QColor(look(dark).accent)  # a cor da parte cheia: viram uma peça só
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

    label_width = value_width = 42

    def __init__(self, label, accessible_name):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        caption = QLabel(label, objectName="secondary")
        caption.setFixedWidth(self.label_width)
        row.addWidget(caption)
        self.slider = WheelSlider(Qt.Orientation.Horizontal, accessibleName=accessible_name)
        self.slider.setRange(0, 100)
        self.slider.setSingleStep(5)
        self.slider.setPageStep(10)
        self.slider.setFixedHeight(24)
        row.addWidget(self.slider, 1)
        self.percent = QLabel("100%")
        self.percent.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.percent.setFixedWidth(self.value_width)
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
    """Os controles de um monitor, com o nome dele em cima."""

    inside, row_gap = (0, 2, 0, 2), 2
    hdr_button = None  # o "HDR" ao lado do nome, só em quem aceita

    def __init__(self, title=""):
        super().__init__(objectName="block")
        self.rows = QVBoxLayout(self)
        self.rows.setContentsMargins(*self.inside)
        self.rows.setSpacing(self.row_gap)
        self.title = _ElidedLabel(title)
        self.title.setObjectName("blockTitle")
        self.rows.addWidget(self.title)  # ganha o pai antes de aparecer ou sumir
        self.title.setVisible(bool(title))
        self.wheel_row = None  # quem responde à roda sobre o nome e as margens

    def add_hdr_button(self):
        """O botão fica por cima da linha do nome, fora do layout: o quadro não muda de altura."""
        button = self.hdr_button = QPushButton("HDR", self, objectName="chipBtn")
        button.setProperty("titleChip", True)
        # Só o Tab leva o foco: depois de um clique não fica marca nenhuma no botão.
        button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._place_hdr()
        return button

    def _place_hdr(self):
        button, line = self.hdr_button, self.title.geometry()
        button.ensurePolished()
        width = button.sizeHint().width()
        self.title.setContentsMargins(0, 0, width + HDR_GAP, 0)  # o nome corta antes do botão
        # O desenho de 18 px fica no meio da linha do nome; o que sobra do clique vai para baixo.
        top = max(0, line.center().y() - 9)
        button.setGeometry(line.right() + 1 - width, top, width, HDR_HIT)
        button.raise_()  # a linha do brilho nasce depois e ficaria por cima

    def event(self, event):
        handled = super().event(event)
        if self.hdr_button is not None and event.type() in _HDR_MOVES:
            self._place_hdr()
        return handled

    def wheelEvent(self, event):
        if self.wheel_row is not None:
            self.wheel_row.wheelEvent(event)


# Quando o nome muda de lugar ou a folha de estilo chega, o botão "HDR" vai junto.
_HDR_MOVES = (QEvent.Type.Resize, QEvent.Type.LayoutRequest, QEvent.Type.Show,
              QEvent.Type.Polish, QEvent.Type.StyleChange)


class SegmentBar(QFrame):
    """Botões lado a lado, dos quais um fica escolhido; a marca desliza de um para o outro.

    Parada, a marca é o próprio botão escolhido. A caminho, é uma janelinha por cima da barra que
    mostra os mesmos botões já escolhidos: cada letra troca de cor quando a borda passa por ela.
    """

    def __init__(self, items, label, on_pick, weights=None):
        super().__init__(objectName="segmentedBar", accessibleName=label)
        self.chosen = None
        self._run = None
        self._mark = QPushButton(self, objectName="segBtn")
        self._mark.setProperty("selected", True)
        self._mark.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._mark.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._mark.hide()
        self._inside = {}  # chave -> cópia do botão, dentro da marca
        row = QHBoxLayout(self)
        row.setContentsMargins(2, 2, 2, 2)
        row.setSpacing(2)
        self.buttons = {}
        for index, (key, text) in enumerate(items):
            button = QPushButton(text, objectName="segBtn", accessibleName=f"{label}: {text}")
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            button.clicked.connect(lambda checked=False, value=key: on_pick(value))
            self.buttons[key] = button
            row.addWidget(button, weights[index] if weights else 1)
            self._inside[key] = copy = QPushButton(self._mark, objectName="segBtn")
            copy.setProperty("selected", True)
            copy.setProperty("moving", True)
            copy.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def select(self, chosen):
        if chosen == self.chosen:
            return
        came, goal = self.buttons.get(self.chosen), self.buttons.get(chosen)
        self.chosen = chosen
        start = None
        if self._run is not None:
            start = self._mark.geometry()  # trocou no meio: segue de onde a marca está
        elif came is not None and came.isVisible():
            start = came.geometry()
        self.settle()
        style = motion.style("switches")
        if style and start is not None and goal is not None and goal.isVisible() and self.isEnabled():
            self._slide(start, goal, motion.spring if style == "spring" else motion.smooth)

    def settle(self, *_args):
        """A marca no lugar, tenha o caminho terminado ou sido interrompido."""
        run, self._run = self._run, None
        motion.halt(run)
        self._mark.hide()
        for key, button in self.buttons.items():
            _set_style_property(button, "moving", False)
            _set_style_property(button, "selected", key == self.chosen)

    def _slide(self, start, goal, ease):
        inside = self.rect().marginsRemoved(self.layout().contentsMargins())

        def step(t):
            e, end = ease(t), goal.geometry()  # o painel pode mudar de tamanho no caminho
            left = start.x() + (end.x() - start.x()) * e
            right = left + start.width() + (end.width() - start.width()) * e
            # A elástica passa do ponto: na ponta da barra, a marca se espreme em vez de sair.
            left, right = max(inside.x(), left), min(inside.x() + inside.width(), right)
            self._mark.setGeometry(round(left), end.y(), round(right) - round(left), end.height())
            for key, copy in self._inside.items():
                button = self.buttons[key]
                copy.setText(button.text())
                copy.setGeometry(button.geometry().translated(-self._mark.pos()))
                copy.setVisible(not button.isHidden())

        for button in self.buttons.values():
            _set_style_property(button, "selected", False)
            _set_style_property(button, "moving", True)
        step(0.0)
        self._mark.raise_()
        self._mark.show()
        self._run = motion.animate(self, motion.GLIDE_MS, step, self.settle)


class LightControls(QWidget):
    """Modo, cor, zona e brilho das luzes de um aparelho.

    `mode_button` e `off_button` ficam no cabeçalho, que é do painel; o resto, aqui dentro.
    """

    def __init__(self, who, on_mode, on_off, on_color, on_zone, on_level):
        super().__init__()
        self.who = who
        self.off = False
        self._on_mode = on_mode
        self._groups = ()
        self.mode_button = QPushButton(objectName="modeBtn", accessibleName=f"Modo do {who}")
        self.mode_menu = QMenu(self.mode_button)
        self.mode_actions = {}
        self.mode_button.setMenu(self.mode_menu)
        self.off_button = QPushButton("Desligar", objectName="chipBtn")
        self.off_button.clicked.connect(lambda: on_off(not self.off))
        for button in (self.mode_button, self.off_button):
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.rows = QVBoxLayout(self)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(GAP)
        self.color_bar = ColorBar(f"Cor do {who}")
        self.color_bar.picked.connect(on_color)
        self.color_row = QHBoxLayout()
        self.color_row.setSpacing(6)
        self.color_row.addWidget(self.color_bar, 1)
        self.rows.addLayout(self.color_row)
        self.zone_bar = SegmentBar(
            AMBILIGHT_ZONES, "Zona do Ambilight", on_zone, (76, 64, 52, 54))
        self.zone_buttons = self.zone_bar.buttons
        self.rows.addWidget(self.zone_bar)
        self.level_bar = SegmentBar(
            [(level, name) for name, level in RGB_BRIGHTNESS_LEVELS], f"Brilho do {who}", on_level)
        self.level_buttons = self.level_bar.buttons
        self.rows.addWidget(self.level_bar)

    def fill_modes(self, *groups):
        """Cada grupo de `(chave, nome)` fica separado do seguinte por uma linha."""
        groups = tuple(group for group in groups if group)
        if groups == self._groups:
            return
        self._groups = groups
        self.mode_menu.clear()
        self.mode_actions.clear()
        only_one = QActionGroup(self.mode_menu)
        for index, group in enumerate(groups):
            if index:
                self.mode_menu.addSeparator()
            for key, name in group:
                choice = self.mode_menu.addAction(name)
                choice.setCheckable(True)
                only_one.addAction(choice)
                choice.triggered.connect(lambda checked=False, mode=key: self._on_mode(mode))
                self.mode_actions[key] = choice

    def show_state(self, mode, off, color, level, zone):
        """`color` e `zone` são None quando o modo não usa."""
        self.off = off
        names = {key: name for group in self._groups for key, name in group}
        self.mode_button.setText(f'{names.get(mode, "Modo")} ▾')
        self.mode_button.setEnabled(not off)
        self.off_button.setText("Ligar" if off else "Desligar")
        self.off_button.setAccessibleName(f'{"Ligar" if off else "Desligar"} {self.who}')
        _set_style_property(self.off_button, "active", off)
        for key, choice in self.mode_actions.items():
            choice.setChecked(key == mode)
        self.color_bar.show_color(color)
        self.zone_bar.setVisible(zone is not None)
        self.zone_bar.select(zone)
        self.level_bar.select(level)


class KeyboardControls(LightControls):
    """As luzes do teclado: o mesmo do gabinete, mais o desenho e os ajustes dos efeitos dele."""

    def __init__(self, change, on_zone):
        super().__init__(
            "teclado",
            on_mode=lambda mode: change(mode=mode),
            on_off=lambda off: change(off=off),
            on_color=lambda rgb: change(color=rgb),
            on_zone=on_zone,
            on_level=lambda level: change(brightness=level),
        )
        self.view = KeyboardView(CARD_WIDTH - 2 * SIDE - 2)
        self.rows.insertWidget(0, self.view)
        self.rainbow = QPushButton("Arco-íris", objectName="chipBtn",
                                   toolTip="O efeito usa todas as cores")
        self.rainbow.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.rainbow.clicked.connect(lambda: change(rainbow=not self.rainbow.property("active")))
        self.color_row.addWidget(self.rainbow)
        speeds = [(speed, str(speed)) for speed in SPEEDS]
        self.speed_row, self.speed_bar = self._captioned(
            speeds, "Velocidade", lambda speed: change(speed=speed))
        self.way_row, self.way_bar = self._captioned(
            ((BACK, "←"), (AHEAD, "→")), "Direção", lambda way: change(direction=way))
        self.speed_buttons, self.way_buttons = self.speed_bar.buttons, self.way_bar.buttons
        self.note = QLabel(objectName="note")
        self.note.setWordWrap(True)
        self.rows.addWidget(self.note)

    def _captioned(self, items, caption, on_pick):
        bar = SegmentBar(items, f"{caption} do efeito do teclado", on_pick)
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(GAP)
        label = QLabel(caption, objectName="secondary")
        label.setFixedWidth(72)
        row.addWidget(label)
        row.addWidget(bar, 1)
        self.rows.addWidget(holder)
        return holder, bar

    def apply(self, state: AppState):
        choice, effect = state.keyboard, EFFECTS[state.keyboard.effect]
        native, follow = choice.mode in EFFECTS, choice.mode == FOLLOW
        case_live = (state.rgb_available and not state.rgb_off
                     and state.rgb_mode in LIVE_RGB_MODE_KEYS)
        live = not choice.off and (case_live if follow else not native)
        radio = state.kb_link == "radio"
        self.fill_modes(((FOLLOW, "Junto do gabinete"),) if state.rgb_available else (),
                        state.kb_live, EFFECT_MODES)
        plain = native and effect.tints and not choice.off and not choice.rainbow
        own_zone = live and choice.mode == "ambilight"
        self.show_state(choice.mode, choice.off, choice.color if plain else None,
                        choice.brightness, state.ambilight_zone if own_zone else None)
        self.rainbow.setVisible(native and effect.tints)
        _set_style_property(self.rainbow, "active", choice.rainbow)
        dims = native or not (follow or radio)
        self.level_bar.setVisible(dims)
        self.speed_row.setVisible(native and effect.moves)
        self.speed_bar.select(choice.speed)
        self.way_row.setVisible(native and bool(effect.ways))
        self.way_bar.select(choice.direction)
        for button, arrow in zip(self.way_buttons.values(), effect.ways, strict=False):
            button.setText(arrow)
            button.setAccessibleName(f"Direção do efeito do teclado: {arrow}")
        self.view.show_choice(choice, live, dims)
        text = ""
        if state.kb_waiting:
            text = "O teclado está dormindo. Aperte uma tecla nele para a escolha chegar."
        elif follow:
            text = "Acompanha os modos vivos do gabinete. Fora deles, fica o último efeito do teclado."
        elif live and radio and choice.mode != "music":  # as barras são iguais às do cabo
            text = "Sem o cabo, os modos vivos usam uma cor pronta por coluna, sem ajuste de brilho."
        self.note.setText(text)
        self.note.setVisible(bool(text))


def _as_rect(rect) -> Rect:
    return Rect(rect.x(), rect.y(), rect.x() + rect.width(), rect.y() + rect.height())


class _Body(QVBoxLayout):
    """O conteúdo do painel, sempre na altura que ele pede, tenha a janela o tamanho que tiver.

    Enquanto a janela cresce ou encolhe, o que não cabe fica cortado: ninguém é espremido nem
    muda de lugar. Se ela for maior, a sobra fica embaixo.
    """

    floor = 0  # altura mínima do painel: as abas pequenas ficam iguais

    def setGeometry(self, rect):
        border = self.parentWidget().height() - rect.height()
        height = self.sizeHint().height()
        if self.hasHeightForWidth():
            height = self.heightForWidth(rect.width())
        super().setGeometry(QRect(rect.topLeft(), QSize(rect.width(), max(height, self.floor - border))))


class DeskCtrlFlyout(QWidget):
    bar_toggled = Signal(str)  # clique num aparelho: a chave dele
    page_changed = Signal()  # outra aba, com outra altura
    scroll_step = 5  # quanto a roda do mouse muda nos controles

    # A aparência, que o painel clássico (`ui_classic`) troca.
    card_width, margins, gap, header_gap = CARD_WIDTH, (SIDE, 12, SIDE, SIDE), GAP, 5
    min_height, header_height = MIN_HEIGHT, 25  # o título na mesma linha, com ou sem botões
    battery_columns = BATTERY_COLUMNS
    battery_type, block_type, row_type = BatteryRing, Block, LevelRow
    stylesheet = staticmethod(build_stylesheet)
    hdr_wait_ms = HDR_WAIT_MS

    def __init__(self, submit, on_toggle_theme=None, on_settings=None, focus=None):
        # Não é Popup: um Popup toma o primeiro plano e a barra em auto-ocultar desce.
        flags = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                 | Qt.WindowType.NoDropShadowWindowHint | Qt.WindowType.WindowStaysOnTopHint
                 | Qt.WindowType.WindowDoesNotAcceptFocus)
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedWidth(self.card_width)
        self.last_hidden_at = float("-inf")
        self._submit = submit
        self._pending = {}  # brilho escolhido e ainda não enviado: (tipo, monitor) -> ação
        self._brightness_timer = QTimer(self)
        self._brightness_timer.setSingleShot(True)
        # O tipo preciso do Qt atrasa com o PC ocupado, e o último brilho ficava sem enviar.
        self._brightness_timer.setTimerType(Qt.TimerType.CoarseTimer)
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
        self._battery_rings = []
        self._off_bar = frozenset()  # aparelhos fora da barra de tarefas
        self._charging_rings = []
        self._sliders = {}
        self._sdr_rows = {}
        self._group = self._group_sdr = None  # controles do quadro "Todos os monitores"
        self._monitor_rows = []  # (quadro, rótulo do nome, nome)
        self._hdr = {}  # monitor -> HDR ligado ou não, só de quem aceita
        self._hdr_buttons = {}  # monitor -> (botão, de quem); None é o de "Todos os monitores"
        self._hdr_busy = {}  # monitor com troca pedida -> a conta dele (`hdr_done`) no clique
        self._hdr_timer = QTimer(self)
        self._hdr_timer.setSingleShot(True)
        self._hdr_timer.timeout.connect(self._hdr_gave_up)
        self._hdr_done = {}  # a conta de pedidos atendidos do último estado
        self._clicks = motion.ClickMotion(self)
        self._ghost = None  # a foto que termina a saída do painel
        self._home = None  # lugar do painel parado
        self._drift = 0  # quanto ele está fora do lugar, entrando
        self._arriving = None
        self._growing = None  # a janela a caminho de outra altura

        self._card = card = QFrame(objectName="card")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        # Sem isto o layout aumenta a janela sozinho, antes de ela mudar de lugar, e o painel pula.
        outer.setSizeConstraint(QVBoxLayout.SizeConstraint.SetNoConstraint)
        outer.addWidget(card)
        self._body = _Body(card)
        self._body.floor = self.min_height
        self._body.setContentsMargins(*self.margins)
        self._body.setSpacing(self.gap)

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
        self._add_header("Desk-ctrl", *header, layout=self._body, main=True)  # valem para o painel todo
        self._tab_bar = SegmentBar(
            (("batteries", "Baterias"), ("monitors", "Monitores"), ("lights", "Luzes")),
            "Parte do painel", self.show_tab)
        self._tabs = self._tab_bar.buttons
        self._body.addWidget(self._tab_bar)
        self._pages = {}
        for key in self._tabs:
            self._pages[key] = page = QWidget()
            column = QVBoxLayout(page)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(self.gap)
            self._body.addWidget(page, 1)

        batteries = self._pages["batteries"].layout()
        self._add_header("Baterias", layout=batteries)
        self._battery_grid = QGridLayout()
        self._battery_grid.setSpacing(6)
        for column in range(self.battery_columns):
            self._battery_grid.setColumnStretch(column, 1)
        batteries.addStretch()  # os aparelhos ficam no meio do espaço que sobra
        batteries.addLayout(self._battery_grid)
        batteries.addStretch()

        self.link = QPushButton(ICON_LINK, objectName="linkBtn", checkable=True,
                                toolTip="Vincular brilho dos monitores")
        self.link.setAccessibleName(self.link.toolTip())
        self.link.toggled.connect(self._link_brightness)
        self._add_header("Monitores", self.link, layout=self._pages["monitors"].layout())
        # Duas páginas no mesmo espaço (um quadro por monitor, ou um só): vincular não muda a altura.
        self._monitor_pages = QStackedWidget()
        self._pages["monitors"].layout().addWidget(self._monitor_pages)
        self._monitors, self._group_page = QVBoxLayout(), QVBoxLayout()
        for layout in (self._monitors, self._group_page):
            page = QWidget()
            page.setLayout(layout)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(6)
            self._monitor_pages.addWidget(page)

        def zone(value):
            submit(MenuAction("rgb_ambilight_zone", value))

        self.case = LightControls(
            "gabinete",
            on_mode=lambda mode: submit(MenuAction("rgb_mode", mode)),
            on_off=lambda off: submit(MenuAction("rgb_off" if off else "rgb_on")),
            on_color=lambda rgb: submit(MenuAction("rgb_color", rgb)),
            on_zone=zone,
            on_level=lambda level: submit(MenuAction("rgb_brightness", level)),
        )
        self.case.fill_modes(RGB_MODES)
        self.rival_button = QPushButton("A ASUS está controlando as luzes. Assumir", objectName="chipBtn")
        self.rival_button.setToolTip("Pausa o serviço de luzes da ASUS. O Windows vai pedir permissão.")
        self.rival_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.rival_button.clicked.connect(lambda: submit(MenuAction("rgb_take_over")))
        self.case.rows.addWidget(self.rival_button)
        self.keyboard = KeyboardControls(lambda **what: submit(MenuAction("kb_set", what)), zone)
        self._lights = {"case": self.case, "keyboard": self.keyboard}
        self._light = "case"  # de quem são os controles à vista
        lights = self._pages["lights"].layout()
        self._light_title = self._add_header(
            "Luzes", self.case.mode_button, self.case.off_button,
            self.keyboard.mode_button, self.keyboard.off_button, layout=lights)
        self._light_bar = SegmentBar(
            (("case", "Gabinete"), ("keyboard", "Teclado")), "Luzes de", self.show_light)
        self._light_buttons = self._light_bar.buttons
        for part in (self._light_bar, self.case, self.keyboard):
            lights.addWidget(part)
        lights.addStretch(1)
        self._tab = "batteries"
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

    def show_tab(self, key):
        """Mostra uma das partes do painel; as outras não ocupam lugar."""
        if key == self._tab:
            return
        self._tab = key
        self._show_parts()
        self.page_changed.emit()

    def show_light(self, key):
        """Troca, na aba Luzes, entre o gabinete e o teclado."""
        if key == self._light:
            return
        self._light = key
        self._show_parts()
        self.page_changed.emit()

    def _show_parts(self):
        """Deixa à vista só a aba escolhida e, nas luzes, só o aparelho escolhido."""
        there = [key for key, button in self._light_buttons.items() if not button.isHidden()]
        self._tabs["lights"].setVisible(bool(there))
        if self._tab == "lights" and not there:
            self._tab = "monitors"
        light = self._light if self._light in there or not there else there[0]
        both = len(there) > 1
        self._light_title.setText("Luzes" if both else self._light_buttons[light].text())
        self._light_bar.setVisible(both)
        for key, controls in self._lights.items():
            for part in (controls, controls.mode_button, controls.off_button):
                part.setVisible(key == light)
        for key, page in self._pages.items():
            page.setVisible(key == self._tab)
        self._light_bar.select(light)
        self._tab_bar.select(self._tab)
        self._settle_layout()
        self._sync_charge_timer()

    def _settle_layout(self):
        """Leva o tamanho novo de cada parte até a janela, mesmo escondida, antes de medir o painel."""
        # Os quadros dos monitores também: sem isto, a primeira abertura nascia baixa e crescia depois.
        self._monitor_pages.updateGeometry()
        for controls in self._lights.values():
            controls.layout().activate()
        for page in self._pages.values():
            page.layout().activate()
        self._body.invalidate()
        self._body.activate()
        self.layout().invalidate()

    def _add_header(self, title, *buttons, layout, main=False):
        row = QHBoxLayout()
        row.setSpacing(self.header_gap)
        row.addStrut(self.header_height)
        label = QLabel(title, objectName="section")
        label.setProperty("main", main)
        row.addWidget(label)
        row.addStretch()
        for button in buttons:
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            row.addWidget(button)
        layout.addLayout(row)
        return label

    def _update_batteries(self, readings):
        known = {ring.reading.key for ring in self._battery_rings}
        self._batteries = readings
        _clear_widgets(self._battery_grid)
        self._battery_rings.clear()
        self._charging_rings.clear()
        if not readings:
            placeholder = QLabel("Procurando baterias…" if self._finding[1] else "Nenhuma bateria detectada",
                                 objectName="secondary")
            self._battery_grid.addWidget(placeholder, 0, 0, 1, self.battery_columns)
            placeholder.show()
        for reading in readings:
            ring = self.battery_type(reading, self._dark)
            ring.surface = self._ring_surface(ring)
            ring.set_off_bar(reading.key in self._off_bar)
            ring.clicked.connect(self.bar_toggled)
            self._battery_rings.append(ring)
            if reading.state == "charging":
                ring.set_charge_phase(self._charge_phase)
                self._charging_rings.append(ring)
        self._place_batteries()  # com lugar no painel antes de aparecer: solto, viraria janela
        self._sync_charge_timer()
        for ring in self._battery_rings:
            ring.show()
            if ring.reading.key not in known:
                motion.enter(ring, motion.style("batteries"))

    def _place_batteries(self):
        for index, ring in enumerate(self._battery_rings):
            self._battery_grid.addWidget(ring, *divmod(index, self.battery_columns))
        # A primeira linha fica reservada: até 4 aparelhos, ligar ou tirar um não muda a altura.
        self._battery_grid.setRowMinimumHeight(0, BATTERY_HEIGHT)

    def set_off_bar(self, keys):
        if self._off_bar != frozenset(keys):
            self._off_bar = frozenset(keys)
            for ring in self._battery_rings:
                ring.set_off_bar(ring.reading.key in self._off_bar)

    def _sync_charge_timer(self):
        shown = self._pages["batteries"].isVisible()
        if shown and self._charging_rings and motion.style("charging"):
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
        for ring in self._charging_rings:
            ring.set_charge_phase(self._charge_phase)

    def _ring_surface(self, ring):
        """Sobre o vidro, só a bateria baixa leva o fundo mais denso, que o vermelho dela pede."""
        glass = self._glass
        if glass is None:
            return None
        return glass.notice or glass.surface if ring.reading.low_battery else glass.surface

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
        self.setStyleSheet(self.stylesheet(dark, self._glass))
        if not self._status.isHidden():
            self._position_status_toast()
        for ring in self._battery_rings:
            ring.set_look(dark, self._ring_surface(ring))

    def break_link(self):
        if self.link.isChecked():
            self._set_link_visual(False)

    def _rebuild_monitors(self, monitors, keys):
        self._monitor_keys = keys
        # Quem estava no "HDR" pelo teclado continua nele: a linha "SDR" refaz os quadros.
        focused = [d for d, (button, _) in self._hdr_buttons.items() if button is self.focusWidget()]
        _clear_widgets(self._monitors)
        self._sliders.clear()
        self._sdr_rows.clear()
        self._monitor_rows.clear()
        self._hdr_buttons.clear()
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
            block = self.block_type(monitor.friendly_name)
            row = self.row_type("Brilho", f"Brilho de {monitor.friendly_name}")
            if monitor.kind == "soft":
                row.setToolTip("Este monitor não aceita comandos de brilho: o app escurece a imagem.")
            row.slider.valueChanged.connect(
                lambda value, name=device: self._brightness_changed(name, value))
            row.slider.sliderReleased.connect(self._flush_brightness)
            block.rows.addWidget(row)
            block.wheel_row = row
            self._sliders[device] = row.slider, row.percent
            self._monitor_rows.append((block, block.title, monitor.friendly_name))
            if monitor.hdr is not None:
                self._hdr_button(block, device, monitor.friendly_name)
            if monitor.sdr is not None:
                self._sdr_rows[device] = self._sdr_row(block, device, monitor.friendly_name)
            self._monitors.addWidget(block)
            block.show()
        if can_link:
            self._build_group(monitors)
        for device in focused:
            if device in self._hdr_buttons:
                self._hdr_buttons[device][0].setFocus(Qt.FocusReason.OtherFocusReason)
        self._show_page()

    def _build_group(self, monitors):
        """O quadro único de quando os monitores estão vinculados."""
        first = monitors[0].device_name
        block = self.block_type("Todos os monitores")
        accept = [m.friendly_name for m in monitors if m.hdr is not None]
        if accept:  # um botão para todos os que aceitam HDR
            self._hdr_button(block, None, " e ".join(accept))
        names = _ElidedLabel(" · ".join(m.friendly_name for m in monitors))
        names.setObjectName("secondary")
        block.rows.addWidget(names)
        self._group = row = self.row_type("Brilho", "Brilho de todos os monitores")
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

    def _hdr_button(self, block, device, name):
        button = block.add_hdr_button()
        button.clicked.connect(lambda: self._toggle_hdr(device))
        self._clicks.watch(button)
        self._hdr_buttons[device] = button, name

    def _hdr_devices(self, device):
        """Os monitores de um botão "HDR": o dele, ou todos os que aceitam (`device` None)."""
        return list(self._hdr) if device is None else [d for d in (device,) if d in self._hdr]

    def _toggle_hdr(self, device):
        devices = self._hdr_devices(device)
        if not devices or any(d in self._hdr_busy for d in devices):
            return  # o Windows ainda está trocando: outro pedido só depois da resposta
        on = not all(self._hdr[d] for d in devices)
        for name in devices:
            if self._hdr[name] != on:  # quem já está como pedido não pisca à toa
                self._hdr_busy[name] = self._hdr_done.get(name, 0)
                self._submit(MenuAction("set_hdr", on, name))
        # Com a tela bloqueada o serviço descarta o pedido e não responde: o prazo solta o botão.
        self._hdr_timer.start(self.hdr_wait_ms * len(self._hdr_busy))
        self._show_hdr()

    def _hdr_gave_up(self):
        self._hdr_busy.clear()
        self._show_hdr()

    def _sync_hdr(self, state):
        """O HDR de cada monitor como o serviço leu; a troca termina quando o serviço diz.

        `hdr_done` conta, por monitor, os pedidos de HDR que o serviço terminou, tenham dado certo
        ou não, e só sobe com os monitores já relidos. Lista nova, bateria ou aviso de outra ação
        não mexem na conta e não soltam o botão; monitor que sumiu solta.
        """
        self._hdr = {m.device_name: m.hdr for m in state.monitors if m.hdr is not None}
        self._hdr_done = state.hdr_done
        for device, asked in list(self._hdr_busy.items()):
            if device not in self._hdr or self._hdr_done.get(device, 0) != asked:
                del self._hdr_busy[device]
        if not self._hdr_busy:
            self._hdr_timer.stop()
        self._show_hdr()

    def _show_hdr(self):
        """Aceso, apagado ou ocupado, sempre do mesmo tamanho: só a cor e a dica mudam."""
        for device, (button, name) in self._hdr_buttons.items():
            devices = self._hdr_devices(device)
            on = bool(devices) and all(self._hdr[d] for d in devices)
            busy = any(d in self._hdr_busy for d in devices)
            _set_style_property(button, "active", on)
            _set_style_property(button, "busy", busy)
            tip = f"{'Desligar' if on else 'Ligar'} o HDR de {name}"
            if busy:
                tip = f"Trocando o HDR de {name}…"
            button.setToolTip(tip)
            button.setAccessibleName(tip)

    def _sdr_row(self, block, device, name):
        row = self.row_type("SDR", f"Brilho SDR de {name}")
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
            keys = tuple((m.device_name, m.friendly_name, m.sdr is None, m.kind, m.hdr is None)
                         for m in state.monitors)
            if self._monitor_keys != keys or self._finding[0] != finding[0]:
                self._finding = (finding[0], self._finding[1])
                self._rebuild_monitors(state.monitors, keys)
            if self.link.isChecked() and len({m.brightness for m in state.monitors}) > 1:
                self._set_link_visual(False)
            for monitor in state.monitors:
                self._set_brightness_display(monitor.device_name, monitor.brightness, glide=True)
                if monitor.sdr is not None:
                    self._show_sdr(monitor.device_name, monitor.sdr, glide=True)
        self._sync_hdr(state)  # fora da trava acima: o botão não muda de tamanho
        self._sync_charge_timer()
        busy = state.refreshing_batteries
        _set_style_property(self._refresh_btn, "busy", busy)
        self._refresh_btn.setText(ICON_BUSY if busy else ICON_REFRESH)
        self._refresh_btn.setToolTip("Atualizando baterias..." if busy else "Atualizar baterias")
        self._refresh_btn.setEnabled(not busy)
        self._apply_case(state)
        self.keyboard.apply(state)
        self._light_buttons["case"].setVisible(state.rgb_available)
        self._light_buttons["keyboard"].setVisible(bool(state.kb_link))
        self._show_parts()
        self._status.setText(state.status_message)
        if state.status_message:
            self._position_status_toast()
        self._status.setVisible(bool(state.status_message))

    def _apply_case(self, state: AppState):
        case, mode, off = self.case, state.rgb_mode, state.rgb_off
        for part in (case, case.mode_button, case.off_button):
            part.setEnabled(state.rgb_available)
        case.fill_modes(state.rgb_modes)
        plain = not off and mode in state.rgb_color_modes
        zone = state.ambilight_zone if not off and mode == "ambilight" else None
        case.show_state(mode, off, state.rgb_color if plain else None, state.rgb_brightness, zone)
        case.mode_button.setEnabled(state.rgb_available and not off)
        case.mode_actions["default"].setEnabled(state.can_restore_rgb or state.has_rgb_snapshot)
        case.level_bar.setEnabled(state.rgb_dims_every_mode or not mode
                                  or mode in state.rgb_color_modes or mode in LIVE_RGB_MODE_KEYS)
        self.rival_button.setVisible(state.rgb_blocked)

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
            height = layout.totalHeightForWidth(self.card_width)
        return QSize(self.card_width, max(height, self._body.floor))

    def settled_height(self):
        """A altura do painel, ou a que ele vai ter quando acabar de crescer ou encolher."""
        return self.height() if self._growing is None else self._home.height()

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
        if self._growing is not None and target == self._home:
            return
        self._home = QRect(target)
        target = target.translated(0, self._drift)
        if target == self.geometry():
            self._grown()
        elif (motion.style("switches") and self.isVisible() and self._arriving is None
              and target.height() != self.height()):
            self._grow(self.geometry(), target)
        else:
            self._grown()
            self.setGeometry(target)

    def _grow(self, start, end):
        """A janela vai à altura nova no tempo da marca que desliza nas abas."""
        motion.halt(self._growing)

        def step(t):
            e = motion.smooth(t)
            now = QRect(end)
            # Cada borda por si: a que fica junto da barra de tarefas não treme.
            now.setTop(round(start.top() + (end.top() - start.top()) * e))
            now.setBottom(round(start.bottom() + (end.bottom() - start.bottom()) * e))
            self.setGeometry(now)

        self._growing = motion.animate(self, motion.GLIDE_MS, step, self._grown)

    def _grown(self):
        """Na altura final, tenha o caminho terminado ou sido interrompido."""
        run, self._growing = self._growing, None
        if run is not None:
            motion.halt(run)
            self.setGeometry(self._home.translated(0, self._drift))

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
            self.setGeometry(self._home)

    def _greet(self, style):
        """O que entra dentro do painel que acabou de abrir."""
        if not self.isVisible():
            return
        if style == "cascade":
            # Cada parte inteira, e não os quadros dentro dela: a parte cortaria o que passa da borda.
            parts = [self._tab_bar, self._monitor_pages, self._light_bar, *self._battery_rings]
            parts += self._lights.values()
            parts += [
                w
                for holder in (self._card, *self._pages.values())
                for w in holder.findChildren(
                    QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly
                )
                if w.objectName() in ("section", "iconBtn", "linkBtn", "modeBtn", "chipBtn")
            ]
            parts = [w for w in parts if w.isVisible()]
            tops = {w: w.mapTo(self._card, QPoint()).y() // 24 for w in parts}
            order = sorted(set(tops.values()))
            for part in parts:
                motion.enter(
                    part,
                    "fade" if isinstance(part, QPushButton) else "up",
                    order.index(tops[part]) * motion.STAGGER_MS * 2,
                )
        else:
            for index, ring in enumerate(self._battery_rings):
                if ring.isVisible():
                    motion.enter(ring, motion.style("batteries"), index * motion.STAGGER_MS)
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
        self._grown()
        self._open_refresh_timer.stop()
        self._charge_timer.stop()
        self._input_timer.stop()
        for controls in self._lights.values():
            controls.mode_menu.close()
        reason, self._close_reason = self._close_reason, None
        self._keeper.closed(reason)
        self._flush_brightness()
        self._brightness_timer.stop()
        for controls in self._lights.values():
            controls.color_bar.finish_drag()  # senão a barra ignora as cores seguintes para sempre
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
        sent = socket.waitForBytesWritten(max(0, int((deadline - monotonic()) * 1000)))
        # Quem recebe lê e desliga: isso pode chegar antes da confirmação, com tudo já enviado.
        if not sent and socket.bytesToWrite():
            socket.abort()
            return False
    socket.disconnectFromServer()
    return True
