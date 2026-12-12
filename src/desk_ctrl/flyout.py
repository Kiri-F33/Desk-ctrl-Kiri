"""Painel flyout (estilo Windows 11): um cartão por dispositivo, com fundo Mica nativo.

O painel abre sem ativar (não tira o primeiro plano de ninguém): assim a barra em auto-ocultar
continua levantada enquanto ele está aberto. O fechamento por clique fora, Esc e troca de janela
fica em `taskbar_focus.BarKeeper`.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import re
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPen,
    QScreen,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from desk_ctrl.backdrop import BackdropMeter, default_meter
from desk_ctrl.battery import Device
from desk_ctrl.history import HistoryStore
from desk_ctrl.history_chart import VIEW_WIDTH, HistoryView, SegmentedControl
from desk_ctrl.identity import APP_NAME
from desk_ctrl.material import (
    GLASS_BORDER_DARK,
    GLASS_BORDER_LIGHT,
    GLASS_GLOSS,
    GLASS_GLOSS_DIPS,
    KIND_ACRYLIC,
    KIND_BLUR,
    KIND_OPAQUE,
    Material,
    MeasuredBackdrop,
    Rgb,
    layer,
    segment_shades,
)
from desk_ctrl.monitor import DeviceStatus, detail_line
from desk_ctrl.taskbar import Rect, TaskbarInfo, find_taskbar
from desk_ctrl.taskbar_focus import (
    CLOSE_FOREGROUND,
    CLOSE_TOGGLE,
    POLL_MS,
    BarKeeper,
    NullFocus,
    default_focus,
)
from desk_ctrl.text_wrap import break_long_words
from desk_ctrl.visual import (
    COLOR_ASLEEP,
    COLOR_LOW,
    COLOR_LOW_ON_DARK,  # noqa: F401 (outros módulos importam daqui)
    COLOR_OK,
    DEFAULT_VISUAL,
    VISUAL_CLASSICO,
    VISUAL_MODERNO,
    Theme,
    make_font,
    metrics_for,
    rgba,
    theme_colors,
)

# Título fixo: serve de referência para uma regra do Mica For Everyone (a classe da janela
# é gerada pelo Qt e não dá para fixar).
WINDOW_TITLE = f"{APP_NAME}Flyout"
PANEL_MARGIN = 12
PANEL_WIDTH = VIEW_WIDTH + 2 * PANEL_MARGIN
SCREEN_MARGIN = 12
WIDGET_GAP = 8  # px entre o painel e o widget que o abriu
REOPEN_GUARD_S = 0.35  # clique no ícone que acabou de fechar o painel não o reabre

ICON_FONTS = ["Segoe Fluent Icons", "Segoe MDL2 Assets"]
GLYPHS = {
    "keyboard": "",
    "mouse": "",
    "headset": "",
    "controller": "",
    "phone": "",  # CellPhone
    "generic": "",
    "headphones": "",  # Headphone (o mesmo glifo do "headset" automático)
    "headset_mic": "",  # Headset
    "speaker": "",  # Speakers
}
GLYPH_CHARGING = (
    "⚡"  # o mesmo raio no painel e no widget (um glifo da fonte de ícones sairia vazio)
)

_KIND_WORDS = (
    ("controller", ("controller", "dualsense", "gamepad", "xbox")),
    ("headset", ("headset", "headphone", "fone", "buds", "airpods", "hands-free", "kiri", "alaxe")),
    ("mouse", ("mouse", "x11")),
    ("keyboard", ("keyboard", "teclado", "ak820")),
)


def level_color(level: int | None, asleep: bool, threshold: int, low: QColor = COLOR_LOW) -> QColor:
    if asleep or level is None:
        return COLOR_ASLEEP
    return low if level <= threshold else COLOR_OK


def device_kind(name: str) -> str:
    """Adivinha o tipo pelo nome: keyboard, mouse, headset... (só quando o Windows não informa)."""
    lowered = name.lower()
    for kind, words in _KIND_WORDS:
        # A palavra precisa começar ali ("telefone" não é "fone"); antes dela pode haver dígito
        # ("X11mouse2").
        if any(re.search(rf"(?<![a-z]){re.escape(word)}", lowered) for word in words):
            return kind
    return "generic"


def kind_of(device: Device) -> str:
    """Tipo informado pelo Windows ou pelo dongle; sem ele, o palpite pelo nome."""
    return device.kind if device.kind in GLYPHS else device_kind(device.name)


def glyph_for(device: Device) -> str:
    return GLYPHS[kind_of(device)]


def system_is_dark() -> bool:
    return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark


def css(color: QColor) -> str:
    return color.name()


def percent_text(level: int) -> str:
    return f"{level}%"


def status_line(status: DeviceStatus, now: datetime | None = None) -> str:
    text = detail_line(status, now)
    return text[:1].upper() + text[1:]  # maiúscula só se o texto abre a linha (sem via)


def _usable_band(
    screen: Rect, available: Rect, taskbar: TaskbarInfo | None
) -> tuple[int, int, str]:
    """(topo, base, borda da barra) da faixa vertical onde o painel pode ficar.

    Com a barra em auto-ocultar, a área útil do Windows é a tela inteira; mesmo assim a barra
    aparece por cima quando o usuário clica no ícone, então a faixa dela é reservada.
    """
    area_top, area_bottom = available.top, available.bottom
    if taskbar is not None:
        edge = taskbar.edge
        if edge == "bottom":
            area_bottom = min(area_bottom, screen.bottom - taskbar.thickness)
        else:
            area_top = max(area_top, screen.top + taskbar.thickness)
    else:  # sem informação da barra: o lado que a área útil perdeu
        edge = "top" if available.top > screen.top else "bottom"
    return area_top, area_bottom, edge


def flyout_origin(
    screen: Rect,
    available: Rect,
    width: int,
    height: int,
    taskbar: TaskbarInfo | None = None,
    margin: int = SCREEN_MARGIN,
) -> tuple[int, int]:
    """Canto superior esquerdo do painel (pixels lógicos), à direita e junto da barra."""
    area_top, area_bottom, edge = _usable_band(screen, available, taskbar)
    x = available.right - width - margin
    y = area_top + margin if edge == "top" else area_bottom - height - margin
    # Painel mais alto que a área: o topo (com as abas) fica sempre à vista.
    return x, max(y, area_top)


def flyout_origin_over(
    widget: Rect,
    screen: Rect,
    available: Rect,
    width: int,
    height: int,
    taskbar: TaskbarInfo | None = None,
    margin: int = SCREEN_MARGIN,
) -> tuple[int, int]:
    """Canto superior esquerdo do painel centrado no widget da barra (pixels lógicos).

    Acima do widget quando a barra está embaixo, abaixo dele quando está em cima; sempre dentro
    da área útil menos a margem. Sem informação da barra, o lado vem da posição do widget.
    """
    area_top, area_bottom, edge = _usable_band(screen, available, taskbar)
    if taskbar is None:
        edge = "bottom" if widget.top + widget.bottom > screen.top + screen.bottom else "top"
    centre = (widget.left + widget.right) // 2
    low, high = available.left + margin, available.right - width - margin
    x = max(low, min(centre - width // 2, high))
    if edge == "top":
        y = min(max(widget.bottom + WIDGET_GAP, area_top + margin), area_bottom - height)
    else:
        y = max(min(widget.top - height - WIDGET_GAP, area_bottom - height - margin), area_top)
    # Painel mais alto que a área: o topo (com as abas) fica sempre à vista.
    return x, max(y, area_top)


def _rect(qrect) -> Rect:
    return Rect(qrect.x(), qrect.y(), qrect.x() + qrect.width(), qrect.y() + qrect.height())


# --- Mica via DWM -------------------------------------------------------------------------

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_SYSTEMBACKDROP_TYPE = 38
DWMWCP_ROUND = 2
DWMSBT_MAINWINDOW = 2  # Mica


class _Margins(ctypes.Structure):
    _fields_ = [(n, ctypes.c_int) for n in ("left", "right", "top", "bottom")]


def apply_backdrop(hwnd: int, dark: bool) -> bool:
    """Liga o Mica, os cantos arredondados e o modo escuro. False se o Windows não suportar."""
    if sys.platform != "win32":
        return False
    try:
        dwm = ctypes.WinDLL("dwmapi")
        dwm.DwmSetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]
        dwm.DwmSetWindowAttribute.restype = ctypes.c_long
        dwm.DwmExtendFrameIntoClientArea.argtypes = [wt.HWND, ctypes.c_void_p]
        dwm.DwmExtendFrameIntoClientArea.restype = ctypes.c_long

        def set_attr(attr: int, value: int) -> bool:
            val = ctypes.c_int(value)
            return dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), 4) == 0

        set_attr(DWMWA_USE_IMMERSIVE_DARK_MODE, int(dark))
        set_attr(DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND)
        ok = set_attr(DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_MAINWINDOW)
        if ok:
            margins = _Margins(-1, -1, -1, -1)  # estende o vidro por toda a janela
            dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(margins))
        return ok
    except (OSError, AttributeError):
        return False


# --- Vidro do TranslucentTB (SetWindowCompositionAttribute) --------------------------------

WCA_ACCENT_POLICY = 0x13
ACCENT_DISABLED = 0
ACCENT_ENABLE_BLURBEHIND = 3
ACCENT_ENABLE_ACRYLICBLURBEHIND = 4
DWMSBT_NONE = 1
ACCENT_FOR_KIND = {
    KIND_BLUR: ACCENT_ENABLE_BLURBEHIND,
    KIND_ACRYLIC: ACCENT_ENABLE_ACRYLICBLURBEHIND,
}


class _AccentPolicy(ctypes.Structure):
    _fields_ = [
        ("AccentState", ctypes.c_int),
        ("AccentFlags", ctypes.c_int),
        ("GradientColor", ctypes.c_uint),  # ABGR: R no byte menos significativo
        ("AnimationId", ctypes.c_int),
    ]


class _CompositionAttribData(ctypes.Structure):
    _fields_ = [
        ("Attrib", ctypes.c_int),
        ("pvData", ctypes.c_void_p),
        ("cbData", ctypes.c_size_t),
    ]


def _set_accent(hwnd: int, state: int, abgr: int = 0, flags: int = 0) -> bool:
    user32 = ctypes.WinDLL("user32")
    user32.SetWindowCompositionAttribute.argtypes = [wt.HWND, ctypes.c_void_p]
    user32.SetWindowCompositionAttribute.restype = wt.BOOL
    policy = _AccentPolicy(state, flags, abgr, 0)
    data = _CompositionAttribData(
        WCA_ACCENT_POLICY, ctypes.cast(ctypes.byref(policy), ctypes.c_void_p), ctypes.sizeof(policy)
    )
    return bool(user32.SetWindowCompositionAttribute(hwnd, ctypes.byref(data)))


def apply_accent(hwnd: int, dark: bool, material: Material) -> bool:
    """Liga blur ou acrílico atrás da janela, como o TranslucentTB faz na barra.

    Também desliga o Mica (os dois juntos se anulam) e mantém cantos arredondados e modo escuro.
    False se o Windows não aceitar: quem chama volta ao fundo de hoje.
    """
    state = ACCENT_FOR_KIND.get(material.kind)
    if sys.platform != "win32" or state is None:
        return False
    try:
        dwm = ctypes.WinDLL("dwmapi")
        dwm.DwmSetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]
        dwm.DwmSetWindowAttribute.restype = ctypes.c_long
        dwm.DwmExtendFrameIntoClientArea.argtypes = [wt.HWND, ctypes.c_void_p]
        dwm.DwmExtendFrameIntoClientArea.restype = ctypes.c_long

        def set_attr(attr: int, value: int) -> bool:
            val = ctypes.c_int(value)
            return dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), 4) == 0

        set_attr(DWMWA_USE_IMMERSIVE_DARK_MODE, int(dark))
        set_attr(DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND)
        set_attr(DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_NONE)
        dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(_Margins(0, 0, 0, 0)))
        # O acrílico não funciona com alfa 0 (o TranslucentTB também sobe para 1): a tinta
        # de verdade é pintada pelo Qt por cima, onde dá para conferir o contraste.
        r, g, b = material.tint[:3]
        abgr = (1 << 24) | (b << 16) | (g << 8) | r
        # Sem flags nos dois: com a flag 2 o blur saía como um bloco quase preto (medido na tela:
        # branco atrás do painel virava 13 de 255), sem nada do fundo.
        return _set_accent(hwnd, state, abgr, 0)
    except (OSError, AttributeError):
        return False


def clear_accent(hwnd: int) -> bool:
    """Tira o blur ou acrílico da janela."""
    if sys.platform != "win32":
        return False
    try:
        return _set_accent(hwnd, ACCENT_DISABLED)
    except (OSError, AttributeError):
        return False


# (janela, tema escuro, texto, texto fraco, fundo medido ou None) -> material, ou None
MaterialFinder = Callable[[int, bool, Rgb, Rgb, "MeasuredBackdrop | None"], "Material | None"]


# --- Widgets ------------------------------------------------------------------------------


class BatteryBar(QWidget):
    HEIGHT = 6

    def __init__(self) -> None:
        super().__init__()
        self._height = self.HEIGHT
        self.setFixedHeight(self._height)
        self._level = 0
        self._fill = COLOR_OK
        self._track = QColor("#d6d6d6")

    def set_value(self, level: int, fill: QColor, track: QColor, height: int | None = None) -> None:
        self._level, self._fill, self._track = level, fill, track
        if height is not None and height != self._height:
            self._height = height
            self.setFixedHeight(height)
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        height = self._height
        radius = height / 2
        painter.setBrush(self._track)
        painter.drawRoundedRect(QRectF(self.rect()), radius, radius)
        width = self.width() * max(0, min(100, self._level)) / 100
        if width > 0:
            painter.setBrush(self._fill)
            painter.drawRoundedRect(QRectF(0, 0, max(width, height), height), radius, radius)


class DeviceCard(QWidget):
    """Cartão de um dispositivo. O visual em uso vem do tema dado a `update_status`."""

    def __init__(self) -> None:
        super().__init__()
        self._theme: Theme | None = None
        self._card_color = QColor("#fbfbfb")
        self._visual = ""  # nenhum aplicado ainda
        self._metrics = metrics_for(VISUAL_CLASSICO)
        self.icon_label = QLabel()
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.name_label = QLabel()
        self.name_label.setTextFormat(Qt.TextFormat.PlainText)  # apelido é texto, não HTML
        self.name_label.setWordWrap(True)  # apelido longo quebra a linha em vez de ser cortado
        self.sub_label = QLabel()
        self.sub_label.setWordWrap(True)
        self.percent_label = QLabel()
        self.percent_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.bar = BatteryBar()

        texts = QVBoxLayout()
        texts.setSpacing(0)
        texts.addWidget(self.name_label)
        texts.addWidget(self.sub_label)
        self._top = QHBoxLayout()
        self._top.addWidget(self.icon_label)
        self._top.addLayout(texts, 1)
        self._top.addWidget(self.percent_label)
        self._outer = QVBoxLayout(self)
        self._outer.addLayout(self._top)
        self._outer.addWidget(self.bar)
        self._apply_metrics(VISUAL_CLASSICO)

    def _apply_metrics(self, visual: str) -> None:
        """Fontes e medidas do visual; só mexe no que mudou."""
        if visual == self._visual:
            return
        self._visual = visual
        m = self._metrics = metrics_for(visual)
        self.icon_label.setFixedWidth(m.icon_box)
        icon_font = QFont()
        icon_font.setFamilies(ICON_FONTS)
        icon_font.setPixelSize(m.icon_px)
        self.icon_label.setFont(icon_font)
        self.name_label.setFont(make_font(visual, m.name_px, QFont.Weight.DemiBold))
        self.sub_label.setFont(make_font(visual, m.sub_px))
        self.percent_label.setFont(make_font(visual, m.pct_px, QFont.Weight.DemiBold, display=True))
        self._top.setSpacing(m.card_gap)
        self._outer.setContentsMargins(
            m.card_margin_x, m.card_margin_y, m.card_margin_x, m.card_margin_y
        )
        self._outer.setSpacing(m.card_inner_spacing)

    def update_status(
        self, status: DeviceStatus, threshold: int, theme: Theme, now: datetime | None = None
    ) -> None:
        device = status.device
        self._apply_metrics(theme.visual)
        m = self._metrics
        self._theme = theme
        self._card_color = theme.card
        main = theme.subtext if status.asleep else theme.text
        # Bateria baixa: o ícone e o percentual avisam como no widget, não só a barra.
        low = not status.asleep and device.level <= threshold
        charging = device.charging and not status.asleep
        accent = theme.low if low else main
        if m.modern and charging and not low:
            accent = theme.charge  # no Moderno a cor só aparece onde informa
        self.icon_label.setText(glyph_for(device))
        self.icon_label.setStyleSheet(f"color: {css(accent)}; background: transparent;")
        self.name_label.setStyleSheet(f"color: {css(main)}; background: transparent;")
        self.sub_label.setText(status_line(status, now))
        self.sub_label.setStyleSheet(f"color: {css(theme.subtext)}; background: transparent;")
        pct = percent_text(device.level)
        if charging:
            pct = f"{GLYPH_CHARGING}{pct}"
        self.percent_label.setText(pct)
        self.percent_label.setStyleSheet(f"color: {css(accent)}; background: transparent;")
        # Depois do percentual: o espaço do nome depende da largura dele.
        taken = 2 * m.card_margin_x + m.icon_box + 2 * m.card_gap
        room = VIEW_WIDTH - taken - self.percent_label.sizeHint().width()
        self.name_label.setText(
            break_long_words(device.name, QFontMetrics(self.name_label.font()), room)
        )
        self.bar.set_value(
            device.level,
            theme.bar_color(device.level, status.asleep, threshold, charging),
            theme.track,
            m.bar_height,
        )
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        radius = self._metrics.card_radius
        rect = QRectF(self.rect())
        if self._metrics.modern and self._theme is not None:
            painter.setPen(QPen(self._theme.border, 1))
            rect = rect.adjusted(0.5, 0.5, -0.5, -0.5)  # o contorno de 1 px cai dentro do cartão
        else:
            painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._card_color)
        painter.drawRoundedRect(rect, radius, radius)


class FlyoutPanel(QWidget):
    """Janela sem moldura, sempre no topo e sem ativar: fecha ao clicar fora, com Esc, pelo
    widget ou quando outra janela vem para o primeiro plano; segue o tema do Windows."""

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        history: HistoryStore | None = None,
        now: Callable[[], datetime] = datetime.now,
        taskbar_finder: Callable[[], TaskbarInfo | None] = find_taskbar,
        anchor_finder: Callable[[], Rect | None] = lambda: None,
        visual: str = DEFAULT_VISUAL,
        material_finder: MaterialFinder | None = None,
        follow: Callable[[], bool] = lambda: True,
        backdrop_meter: BackdropMeter | None = None,
        focus: NullFocus | None = None,
    ) -> None:
        # Não é Qt.Popup: o Popup sempre toma o primeiro plano ao abrir, e aí a barra em
        # auto-ocultar desce. Janela de ferramenta, no topo e que não aceita foco.
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        # Antes de qualquer winId(): o Qt só copia estes atributos ao criar a janela nativa.
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips)  # dicas do gráfico
        # Janela translúcida: é o que deixa o Mica (desenhado pelo DWM) aparecer.
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._visual = visual
        self._material_finder = material_finder  # material do TranslucentTB; None = sem ele
        self._follow = follow  # a opção "seguir o TranslucentTB", lida a cada abertura
        self._tint: QColor | None = None  # tinta pintada sobre o vidro; None = fundo de hoje
        # Fundo de cartões, abas e avisos sobre o vidro (blur e acrílico); None = o do tema.
        self._surface: QColor | None = None
        # Fundo do aviso de erro (vermelho em texto normal: 4,5:1); None = o de `_surface`.
        self._notice_surface: QColor | None = None
        self._accent = False  # há blur ou acrílico ligado nesta janela
        self._taskbar_finder = taskbar_finder
        self._anchor_finder = anchor_finder  # onde está o widget da barra (None: sem widget)
        self._anchor: Rect | None = None  # o que valeu na abertura; a altura muda depois
        self._opening = False  # dentro de show_at_corner: o material espera a janela nativa chegar
        # Fundo real medido na abertura (só no Moderno com a opção ligada); vale até a próxima,
        # enquanto o painel couber na área medida.
        self._meter = backdrop_meter if backdrop_meter is not None else default_meter()
        self._measured: MeasuredBackdrop | None = None
        self._measured_rect = QRect()
        self._keeper = BarKeeper(
            focus if focus is not None else default_focus(), self._keeper_close
        )
        self._close_reason: str | None = None
        self._input_timer = QTimer(self)
        self._input_timer.setInterval(POLL_MS)
        self._input_timer.timeout.connect(self._poll_input)  # método ligado, sem lambda
        self.setObjectName(WINDOW_TITLE)
        self.setWindowTitle(WINDOW_TITLE)
        self.setFixedWidth(PANEL_WIDTH)
        self._clock = clock
        self._hidden_at = float("-inf")
        self._dark = system_is_dark()
        self._backdrop = False
        self._cards: dict[str, DeviceCard] = {}
        self._statuses: list[DeviceStatus] = []
        self._threshold = 20
        self._message = "Lendo dispositivos…"
        self._error = ""  # da última leitura; vazio se ela deu certo
        self._history = history
        self._now = now
        self._tab = "devices"

        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(PANEL_MARGIN, PANEL_MARGIN, PANEL_MARGIN, PANEL_MARGIN)
        self._layout.setSpacing(8)

        self._tabs = SegmentedControl((("devices", "Dispositivos"), ("history", "Histórico")))
        self._tab_buttons = self._tabs.buttons
        # Método ligado, sem lambda que captura `self` (ver `HistoryView.__init__`).
        self._tabs.group.buttonClicked.connect(self._on_tab_clicked)
        self._tab_buttons["devices"].setChecked(True)
        self._history_enabled = True  # opção "Mostrar o histórico no painel"
        self._tabs.setVisible(self._tabs_wanted())
        tabs_row = QHBoxLayout()
        tabs_row.setSpacing(0)
        tabs_row.addWidget(self._tabs)
        tabs_row.addStretch(1)
        self._layout.addLayout(tabs_row)

        self._cards_host = QWidget()
        self._cards_layout = QVBoxLayout(self._cards_host)
        self._cards_layout.setContentsMargins(0, 0, 0, 0)
        self._cards_layout.setSpacing(8)
        self._layout.addWidget(self._cards_host)

        self._history_view = HistoryView()
        self._history_view.setVisible(False)
        self._history_view.range_changed.connect(self._refresh)
        self._layout.addWidget(self._history_view)

        self._empty = QLabel()
        self._empty.setWordWrap(True)
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.setMinimumHeight(64)
        self._cards_layout.addWidget(self._empty)
        # Aviso de erro por cima dos cartões: com aparelhos na lista, `_empty` fica oculto.
        self._notice = QLabel()
        self._notice.setWordWrap(True)
        self._notice.hide()
        self._cards_layout.insertWidget(0, self._notice)
        QGuiApplication.styleHints().colorSchemeChanged.connect(self._on_scheme_changed)
        self._refresh()

    # -- estado --

    def set_statuses(self, statuses: list[DeviceStatus], threshold: int = 20) -> None:
        self._statuses = list(statuses)
        self._threshold = threshold
        self._message = "Nenhum dispositivo respondendo."  # pode haver dormindo oculto
        self._error = ""  # leitura nova: se ela falhou, o erro chega logo depois
        self._refresh()

    def set_error(self, message: str) -> None:
        self._message = self._error = f"Erro ao ler a bateria: {message}"
        self._refresh()

    def visual(self) -> str:
        return self._visual

    def _tabs_wanted(self) -> bool:
        """O controle de abas só existe com histórico disponível e a opção ligada."""
        return self._history is not None and self._history_enabled

    def set_history_enabled(self, enabled: bool) -> None:
        """Mostra ou esconde o Histórico na hora; desligado, volta para Dispositivos."""
        if enabled == self._history_enabled:
            return
        self._history_enabled = enabled
        if enabled:
            self._tabs.setVisible(self._tabs_wanted())
            self._refresh()
        else:
            self._tab_buttons["devices"].setChecked(True)
            self._tabs.setVisible(False)
            self._set_tab("devices")  # já faz o _refresh e o ajuste de altura

    def set_visual(self, visual: str) -> None:
        """Troca o visual na hora, com o painel aberto ou fechado."""
        if visual != self._visual:
            self._visual = visual
            if self.isVisible():
                self._apply_native()  # o material só vale no Moderno
            self._refresh()

    def _style_states(self, theme: Theme) -> None:
        """Estado vazio e aviso de erro: texto solto no Clássico, cartão no Moderno.

        Sobre o vidro, o vermelho do erro (texto normal de 13 px) fica na superfície do aviso,
        mais firme que a dos cartões; o estado vazio sem erro, na dos cartões.
        """
        m = metrics_for(theme.visual)
        self._empty.setMinimumHeight(m.empty_height)
        notice_card = theme.card
        if self._notice_surface is not None and self._surface is not None:
            if self._visual == VISUAL_MODERNO:
                notice_card = self._notice_surface

        def box(card: QColor) -> str:
            if not m.modern:
                return "background: transparent;"
            return (
                f"background: {rgba(card)}; border: 1px solid {rgba(theme.border)};"
                f" border-radius: {m.card_radius}px; padding: 12px 16px;"
            )

        font = make_font(theme.visual, 13) if m.modern else QFont()
        self._empty.setFont(font)
        self._notice.setFont(font)
        # No Moderno, o erro sem cartões também fica vermelho, como o aviso que vai sobre eles.
        empty_error = m.modern and bool(self._error)
        empty_color = theme.low if empty_error else theme.subtext
        empty_box = box(notice_card if empty_error else theme.card)
        self._empty.setStyleSheet(f"color: {css(empty_color)}; {empty_box}")
        self._notice.setStyleSheet(f"color: {css(theme.low)}; {box(notice_card)}")

    def _theme(self) -> Theme:
        """Cores do visual; sobre o vidro, cartões, abas e avisos usam a superfície do material."""
        theme = theme_colors(self._dark, self._visual)
        if self._surface is None or self._visual != VISUAL_MODERNO:
            return theme
        # No claro, a aba escolhida é branca como a superfície: a pastilha fica mais escura.
        tabs_shade = segment_shades(self._dark)[0]
        segment = layer(tabs_shade, self._surface.getRgb())
        return replace(theme, card=QColor(self._surface), segment_bg=QColor(*segment))

    def _history_theme(self, theme: Theme) -> Theme:
        """Cores do Histórico: sobre o vidro, a pastilha de período fica dentro do cartão.

        O cartão já é a superfície; ali a pastilha é só a sombra do Histórico. Igual à pastilha
        das abas (no escuro, a superfície), ela sumia no cartão do tema escuro (superfície sobre
        superfície: 3 níveis sobre papel de parede escuro).
        """
        if self._surface is None or self._visual != VISUAL_MODERNO:
            return theme
        return replace(theme, segment_bg=QColor(*segment_shades(self._dark)[1]))

    def _refresh(self) -> None:
        theme = self._theme()
        m = metrics_for(self._visual)
        self._layout.setSpacing(m.panel_spacing)
        self._cards_layout.setSpacing(m.cards_spacing)
        self._style_states(theme)
        ids = [s.device.id for s in self._statuses]
        if ids != list(self._cards):
            for card in self._cards.values():
                self._cards_layout.removeWidget(card)
                card.hide()  # o deleteLater só age depois: sem isto o cartão velho pisca
                card.deleteLater()
            self._cards = {}
            for status in self._statuses:
                card = DeviceCard()
                self._cards[status.device.id] = card
                self._cards_layout.addWidget(card)
                card.show()  # com o painel aberto, o Qt só o mostraria depois da medida
        for status in self._statuses:
            self._cards[status.device.id].update_status(status, self._threshold, theme)
        self._empty.setVisible(not self._statuses)
        self._empty.setText(self._message)
        self._notice.setVisible(bool(self._error and self._statuses))
        self._notice.setText(self._error)
        self._tabs.apply_theme(theme)
        if self._tab == "history":
            self._refresh_history(self._history_theme(theme))
        self._fit_height()
        self.update()

    def _on_tab_clicked(self, button: QAbstractButton) -> None:
        for key, tab_button in self._tab_buttons.items():
            if tab_button is button:
                self._set_tab(key)

    def _set_tab(self, tab: str) -> None:
        self._tab = tab
        self._cards_host.setVisible(tab == "devices")
        self._history_view.setVisible(tab == "history")
        self._refresh()

    def _refresh_history(self, theme: Theme) -> None:
        now = self._now()
        span = self._history_view.current_range().span
        samples = self._history.read(now - span) if self._history else []
        names = {s.device.id: s.device.name for s in self._statuses}
        self._history_view.show_data(samples, names, now, theme)

    def _fit_height(self) -> None:
        # Layouts aninhados só recalculam depois de ativados, de dentro para fora.
        for widget in (*self._cards.values(), self._cards_host, self._history_view, self):
            widget.layout().activate()
        height = self._layout.totalHeightForWidth(PANEL_WIDTH)
        self.setFixedHeight(height if height > 0 else self._layout.sizeHint().height())
        if self.isVisible():
            self._place(self.screen())  # cresceu ou encolheu: continua junto da barra
            self._drop_stale_measure()

    def _drop_stale_measure(self) -> None:
        """Painel aberto que passou da área medida (ex.: aba Histórico): volta à regra de sempre.

        Recapturar não serve: com o painel visível, a captura mediria o próprio painel.
        """
        if self._measured is not None and not self._measured_rect.contains(self.geometry()):
            self._measured = None
            self._apply_native()

    # -- tema e fundo --

    def _on_scheme_changed(self, *_args) -> None:
        self._dark = system_is_dark()
        self._apply_native()
        self._refresh()

    def _wanted_material(self, backdrop: MeasuredBackdrop | None = None) -> Material | None:
        """Material do TranslucentTB para esta abertura; None = o fundo de hoje."""
        if self._visual != VISUAL_MODERNO or self._material_finder is None:
            return None
        try:
            if not self._follow():
                return None
            theme = theme_colors(self._dark, VISUAL_MODERNO)
            text = (theme.text.red(), theme.text.green(), theme.text.blue())
            sub = (theme.subtext.red(), theme.subtext.green(), theme.subtext.blue())
            return self._material_finder(int(self.winId()), self._dark, text, sub, backdrop)
        except Exception:  # o fundo nunca pode impedir o painel de abrir
            return None

    def _measure_backdrop(self, screen: QScreen) -> MeasuredBackdrop | None:
        """Mede o fundo atrás do painel, antes do `show()`, no Moderno com a opção ligada.

        Não pergunta antes o material: antes do `show()` a janela nativa ainda está no monitor
        da abertura anterior, e o finder veria o estado da barra do monitor errado (além de
        custar uma enumeração de janelas a mais). A captura é barata, e o material que vale, o
        de `_apply_native` depois do `show()`, só usa a medição se for blur ou acrílico.
        """
        if self._meter is None or self._visual != VISUAL_MODERNO or self._material_finder is None:
            return None
        try:
            if not self._follow():
                return None
            return self._meter(screen, self.geometry())
        except Exception:  # a medição nunca pode impedir o painel de abrir
            return None

    def _apply_native(self) -> None:
        hwnd = int(self.winId())
        material = self._wanted_material(self._measured)  # a medição desta abertura, se houver
        self._tint = None
        surface: QColor | None = None
        if material is not None and material.kind in ACCENT_FOR_KIND:
            if apply_accent(hwnd, self._dark, material):
                self._accent, self._backdrop = True, True
                self._tint = QColor(*material.tint)
                if material.surface is not None:
                    surface = QColor(*material.surface)
                notice = QColor(*material.notice) if material.notice is not None else None
                self._set_surface(surface, notice)
                return
        if self._accent:
            clear_accent(hwnd)  # voltou ao fundo normal: o Mica de baixo precisa aparecer
            self._accent = False
        self._backdrop = apply_backdrop(hwnd, self._dark)
        if material is not None and material.kind == KIND_OPAQUE:
            self._tint = QColor(*material.tint)
        self._set_surface(surface)

    def _set_surface(self, surface: QColor | None, notice: QColor | None = None) -> None:
        """Troca o fundo de cartões e abas (e o do aviso); só reestiliza se algum mudou."""
        if surface != self._surface or notice != self._notice_surface:
            self._surface, self._notice_surface = surface, notice
            self._refresh()  # já chama update()
        else:
            self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        if self._tint is not None:
            painter.fillRect(self.rect(), self._tint)
            if self._accent:
                self._paint_glass_finish(painter)
        elif self._backdrop:
            # Quase transparente (alfa 1, não 0) para a janela continuar recebendo cliques.
            painter.fillRect(self.rect(), QColor(0, 0, 0, 1))
        else:
            painter.fillRect(self.rect(), theme_colors(self._dark, self._visual).solid_bg)

    def _paint_glass_finish(self, painter: QPainter) -> None:
        """Brilho leve no topo e borda clara de 1 px: o vidro se destaca até sobre fundo liso."""
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        gloss = QLinearGradient(0, 0, 0, GLASS_GLOSS_DIPS)
        gloss.setColorAt(0, QColor(*GLASS_GLOSS))
        gloss.setColorAt(1, QColor(*GLASS_GLOSS[:3], 0))
        painter.fillRect(QRect(0, 0, self.width(), GLASS_GLOSS_DIPS), gloss)
        painter.setPen(QPen(QColor(*(GLASS_BORDER_DARK if self._dark else GLASS_BORDER_LIGHT)), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        radius = metrics_for(VISUAL_MODERNO).card_radius  # o canto arredondado do DWM (8 px)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

    # -- abrir e fechar --

    def toggle(self) -> None:
        if self.isVisible():
            self._close_reason = CLOSE_TOGGLE
            self.hide()
        elif self._clock() - self._hidden_at >= REOPEN_GUARD_S:
            self.show_at_corner()

    def _place(self, screen: QScreen) -> None:
        """Posiciona o painel na tela dada: sobre o widget, ou no canto sem ele."""
        # A barra que sabemos medir é a do monitor principal; nos outros vale a área útil deles.
        primary = QGuiApplication.primaryScreen()
        taskbar = self._taskbar_finder() if screen == primary else None
        place = flyout_origin
        args: tuple = ()
        if self._anchor is not None:
            place, args = flyout_origin_over, (self._anchor,)
        x, y = place(
            *args,
            _rect(screen.geometry()),
            _rect(screen.availableGeometry()),
            self.width(),
            self.height(),
            taskbar,
        )
        self.move(x, y)

    def show_at_corner(self) -> None:
        """Abre sobre o widget da barra, se houver; senão, no canto junto da barra."""
        self._anchor = self._anchor_finder()
        if self._anchor is not None:
            centre = QPoint((self._anchor.left + self._anchor.right) // 2, self._anchor.top)
            screen = QGuiApplication.screenAt(centre) or QGuiApplication.primaryScreen()
        else:
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        self._fit_height()
        self._place(screen)
        # Antes do show(): a captura da tela incluiria o próprio painel.
        self._measured = self._measure_backdrop(screen)
        self._measured_rect = QRect(self.geometry())
        self._keeper.remember_foreground()
        self._close_reason = None
        self._opening = True
        try:
            self.show()
        finally:
            self._opening = False
        # Só agora a janela nativa está no monitor de destino (no showEvent ela ainda está onde
        # o painel abriu da vez anterior), e o estado da tela e o material dependem desse monitor.
        self._apply_native()
        # Sem activateWindow(): o primeiro plano fica com a barra (auto-ocultar) ou com quem
        # já o tinha; o painel só sobe para o topo.
        self._keeper.opened(int(self.winId()))
        self._input_timer.start()

    def _keeper_close(self, reason: str) -> None:
        """A vigia pediu para fechar (Esc, clique fora ou outra janela em primeiro plano)."""
        if not self.isVisible():
            return
        self._close_reason = reason
        if reason == CLOSE_FOREGROUND:
            # Veio de um callback do Windows: esconde fora dele, na volta ao laço do Qt.
            QTimer.singleShot(0, self._hide_requested)
        else:
            self.hide()

    def _hide_requested(self) -> None:
        if self.isVisible():
            self.hide()

    def _poll_input(self) -> None:
        if not self.isVisible():
            return
        try:
            anchor = self._anchor_finder()
        except Exception:
            anchor = None
        self._keeper.poll(_rect(self.frameGeometry()), anchor or self._anchor)

    def showEvent(self, event) -> None:
        if not self._opening:
            self._apply_native()
        super().showEvent(event)

    def hideEvent(self, event) -> None:
        self._hidden_at = self._clock()
        self._input_timer.stop()
        reason, self._close_reason = self._close_reason, None
        self._keeper.closed(reason)  # desliga o gancho; por Esc ou toggle devolve o primeiro plano
        super().hideEvent(event)
