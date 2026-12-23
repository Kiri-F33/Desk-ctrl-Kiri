"""Peças da janela de Configurações: cartões, chaves liga/desliga e os blocos de cada opção."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import replace

from PySide6.QtCore import (
    QEasingCurve,
    QObject,
    QRect,
    QRectF,
    QRegularExpression,
    QSignalBlocker,
    QSize,
    Qt,
    QTime,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QKeySequence,
    QPainter,
    QPalette,
    QPixmap,
    QRegularExpressionValidator,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from desk_ctrl import motion
from desk_ctrl.config import INTERVAL_MAX_S, INTERVAL_MIN_S, clean_alias
from desk_ctrl.device_view import INTERVAL_PRESETS
from desk_ctrl.display_settings import (
    ALL_MONITORS,
    DEFAULT_INPUTS,
    FEATURE_LABELS,
    INPUT_LABELS,
    VCP_BRIGHTNESS,
    VCP_INPUT,
    VCP_POWER,
    CalibrationPoint,
    Hotkey,
    MonitorPrefs,
    ScheduleItem,
    feature_label,
)
from desk_ctrl.monitors_ddcci import MonitorInfo
from desk_ctrl.win_events import keys_text, parse_keys

OVERLAY_CHOICES = (
    ("safe", "Mostrar, menos em tela cheia"),
    ("aggressive", "Mostrar sempre"),
    ("disabled", "Não mostrar"),
)
SUN_CHOICES = (
    ("", "Horário fixo"),
    ("dawn", "Amanhecer"),
    ("sunrise", "Nascer do sol"),
    ("noon", "Meio-dia solar"),
    ("sunset", "Pôr do sol"),
    ("dusk", "Anoitecer"),
)
ACTION_CHOICES = (
    ("offset", "Aumentar ou diminuir"),
    ("set", "Definir valor"),
    ("cycle", "Percorrer valores"),
    ("off", "Desligar as telas"),
)
POWER_CHOICES = ((None, "Escolher"), (1, "Ligar"), (4, "Espera"), (5, "Desligar"))
ICON_FONTS = ["Segoe Fluent Icons", "Segoe MDL2 Assets"]
CONTROL_HEIGHT = 30
PAGE_WIDTH = 880  # largura máxima da coluna de opções
ORDER_ROW_HEIGHT = 44
LIVE_DELAY_MS = 120
SWITCH_MS = 130
SCROLL_S = 0.16  # tempo para a página chegar aonde a roda pediu
SCROLL_LINE_PX = 32
LIVE = "live"  # propriedade dos controles que falam direto com o monitor e não são gravados


def combo(choices, current) -> QComboBox:
    box = QComboBox()
    for value, label in choices:
        box.addItem(label, value)
    box.setCurrentIndex(max(0, box.findData(current)))
    box.setMinimumHeight(CONTROL_HEIGHT)
    return box


def spin(low: int, high: int, value: int, suffix: str = "") -> QSpinBox:
    box = QSpinBox()
    box.setRange(low, high)
    box.setSuffix(suffix)
    box.setValue(value)
    box.setMinimumSize(96, CONTROL_HEIGHT)
    return box


class ShortcutEdit(QKeySequenceEdit):
    """Um atalho gravado como número: a tecla, mais 256 Alt, 512 Ctrl, 1024 Shift e 2048 Win."""

    changed = Signal()
    rejected = Signal(str)  # a combinação não serve; o atalho de antes continua valendo

    def __init__(self) -> None:
        super().__init__()
        self.setMaximumSequenceLength(1)
        self.setClearButtonEnabled(True)
        self.setMinimumSize(220, CONTROL_HEIGHT)
        self._number = 0
        self._pressing = False
        self._line = self.findChild(QLineEdit)
        self.set_value(0)
        self.keySequenceChanged.connect(self._typed)
        self.editingFinished.connect(self._finished)

    def _read(self) -> int | None:
        """O número do que está escrito; 0 = vazio, None = combinação que não serve."""
        if self.keySequence().isEmpty():
            return 0
        portable = QKeySequence.SequenceFormat.PortableText
        mods, vk = parse_keys(self.keySequence().toString(portable)) or (0, 0)
        return mods << 8 | vk or None

    def keyPressEvent(self, event) -> None:
        # O Qt esvazia o campo no começo de cada combinação; isso não é apagar o atalho.
        self._pressing = True
        try:
            super().keyPressEvent(event)
        finally:
            self._pressing = False
        if self._read():
            self._typed()

    def _typed(self, *_args) -> None:
        number = self._read()
        if self._pressing or number is None or number == self._number:
            return
        self._number = number
        self._line.setPlaceholderText("Nenhum")
        self.changed.emit()

    def _finished(self) -> None:
        number = self._read()
        if not number:  # não serve, ou só um Ctrl solto: volta o que está valendo
            self.set_value(self._number)
        if number is None:
            self.rejected.emit("Esse atalho não serve: junte Alt, Ctrl, Shift ou Win a uma tecla.")

    def value(self) -> int:
        """O último atalho válido; 0 = sem atalho."""
        return self._number

    def set_value(self, number: int) -> None:
        # text None: não há como escrever em teclas; o número do arquivo fica como está
        text = keys_text(number >> 8, number & 0xFF) if number else ""
        portable = QKeySequence.SequenceFormat.PortableText
        with QSignalBlocker(self):
            self.setKeySequence(QKeySequence.fromString(text or "", portable))
        self._number = number
        self._line.setPlaceholderText("Nenhum" if text is not None else f"Código {number}")


class ColorEdit(QWidget):
    """Uma cor gravada como "RR GG BB"; com um 4º par, também a letra desenhada com ela."""

    changed = Signal()

    def __init__(self, default: str) -> None:
        super().__init__()
        self._default = self._text = default
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.letter: QLineEdit | None = None
        if len(default.split()) == 4:
            self.letter = QLineEdit()
            self.letter.setMaxLength(1)
            self.letter.setValidator(QRegularExpressionValidator(QRegularExpression("[!-~]?")))
            self.letter.setFixedSize(40, CONTROL_HEIGHT)
            self.letter.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.letter.textEdited.connect(self._typed)
            self.letter.editingFinished.connect(self._show)  # apagada: volta a que vale
            row.addWidget(self.letter)
        self.button = QPushButton()
        self.button.setMinimumSize(120, CONTROL_HEIGHT)
        self.button.clicked.connect(self._choose)
        row.addWidget(self.button)
        self._show()

    def setAccessibleName(self, name: str) -> None:
        super().setAccessibleName(name)
        self.button.setAccessibleName(name)
        if self.letter is not None:
            self.letter.setAccessibleName(f"{name}: letra")

    @staticmethod
    def _pairs(text: str, count: int) -> list[int] | None:
        pairs = text.split()
        try:
            numbers = [int(pair, 16) for pair in pairs]
        except ValueError:
            return None
        return numbers if len(numbers) == count and all(0 <= n <= 255 for n in numbers) else None

    def _numbers(self) -> list[int]:
        """Os pares do texto (a letra pode faltar), ou os de fábrica se ele não for uma cor."""
        count = len(self._default.split())
        return (
            self._pairs(self._text, count)
            or self._pairs(self._text, 3)
            or self._pairs(self._default, count)
        )

    def value(self) -> str:
        return self._text

    def set_value(self, text: str) -> None:
        self._text = text  # como está no arquivo; só muda se alguém escolher outra
        self._show()

    def color(self) -> QColor:
        return QColor(*self._numbers()[:3])

    def set_color(self, color: QColor) -> None:
        self._change([color.red(), color.green(), color.blue(), *self._numbers()[3:]])

    def _typed(self, letter: str) -> None:
        if letter:
            self._change([*self._numbers()[:3], ord(letter)])

    def _change(self, numbers: list[int]) -> None:
        self._text = " ".join(f"{n:02X}" for n in numbers)
        self._show()
        self.changed.emit()

    def _choose(self) -> None:
        color = QColorDialog.getColor(self.color(), self.window(), self.accessibleName())
        if color.isValid():
            self.set_color(color)

    def _show(self) -> None:
        color = self.color()
        swatch = QPixmap(32, 32)
        swatch.setDevicePixelRatio(2)
        swatch.fill(Qt.GlobalColor.transparent)
        painter = QPainter(swatch)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor(128, 128, 128))  # aparece no preto e no branco
        painter.setBrush(color)
        painter.drawRoundedRect(QRectF(0.5, 0.5, 15, 15), 3, 3)
        painter.end()
        self.button.setIcon(QIcon(swatch))
        self.button.setText(color.name().upper())
        letter = "".join(map(chr, self._numbers()[3:]))
        if self.letter is not None and self.letter.text() != letter:
            self.letter.setText(letter)


class _StayMenu(QMenu):
    """Menu de marcar: continua aberto a cada item, com o mouse ou com a barra de espaço."""

    def mouseReleaseEvent(self, event) -> None:
        action = self.actionAt(event.position().toPoint())
        if action is not None and action.isCheckable():
            action.trigger()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        action = self.activeAction()
        if event.key() == Qt.Key.Key_Space and action is not None and action.isCheckable():
            action.trigger()
            return
        super().keyPressEvent(event)


class MaskButton(QPushButton):
    """Itens para marcar, gravados como uma soma. `every`: a soma de tudo; -1 = todos."""

    changed = Signal()
    WIDTH = 280

    def __init__(self, items, every: int) -> None:
        super().__init__()
        self._value, self._every = 0, every
        self.setFixedSize(self.WIDTH, CONTROL_HEIGHT)
        menu = _StayMenu(self)
        self.all = menu.addAction("Todos")
        self.all.setCheckable(True)
        self.all.triggered.connect(lambda on: self._change(-1 if on else 0))
        menu.addSeparator()
        self.items = {}
        for bit, label in items:
            action = self.items[int(bit)] = menu.addAction(label)
            action.setCheckable(True)
            action.triggered.connect(lambda on, bit=int(bit): self._toggle(bit, on))
        self._known = sum(self.items)
        self.setMenu(menu)
        self.set_value(0)

    def value(self) -> int:
        return self._value

    def set_value(self, number: int) -> None:
        self._value = number
        on = [bit for bit in self.items if number & bit]  # em -1, todos os bits estão ligados
        for bit, action in self.items.items():
            action.setChecked(bit in on)
        self.all.setChecked(len(on) == len(self.items))
        names = ", ".join(self.items[bit].text() for bit in on)
        if len(on) == len(self.items):
            text = "Todos"
        else:
            text = names or ("Personalizado" if number else "Nenhum")
        room = self.WIDTH - 48  # menos a seta e as margens
        self.setText(self.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, room))
        self.setToolTip(names or (f"Soma gravada: {number}" if number else ""))

    def _toggle(self, bit: int, on: bool) -> None:
        # O que não está na lista (botões 6 em diante, divisórias) fica como estava.
        number = self._every if self._value < 0 else self._value
        number = number | bit if on else number & ~bit
        self._change(-1 if number & self._known == self._known else number)

    def _change(self, number: int) -> None:
        self.set_value(number)
        self.changed.emit()


class IntervalPicker(QWidget):
    """Tempos prontos ou, em "Personalizado", qualquer número de segundos."""

    CUSTOM = 0

    def __init__(self, seconds: int) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        ready = seconds in dict(INTERVAL_PRESETS)
        self.seconds = spin(INTERVAL_MIN_S, INTERVAL_MAX_S, seconds, " s")
        self.seconds.setAccessibleName("Segundos entre as leituras")
        self.choice = combo(
            (*INTERVAL_PRESETS, (self.CUSTOM, "Personalizado")), seconds if ready else self.CUSTOM
        )
        self.choice.setAccessibleName("Ler os dispositivos a cada")
        row.addWidget(self.seconds)
        row.addWidget(self.choice)
        self.seconds.setVisible(self.is_custom())
        self.choice.currentIndexChanged.connect(
            lambda: self.seconds.setVisible(self.is_custom())
        )

    def is_custom(self) -> bool:
        return self.choice.currentData() == self.CUSTOM

    def value(self) -> int:
        return self.seconds.value() if self.is_custom() else self.choice.currentData()


def named(widget: QWidget, name: str) -> QWidget:
    widget.setObjectName(name)
    return widget


def note(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("cardHint")
    label.setWordWrap(True)
    return label


def glyph_icon(glyph: str, color: QColor, selected: QColor | None = None) -> QIcon:
    """`selected`: a cor do item escolhido numa lista."""
    icon = QIcon()
    font = QFont()
    font.setFamilies(ICON_FONTS)
    font.setPixelSize(18)
    for mode, ink in ((QIcon.Mode.Normal, color), (QIcon.Mode.Selected, selected or color)):
        pixmap = QPixmap(40, 40)
        pixmap.setDevicePixelRatio(2)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setFont(font)
        painter.setPen(ink)
        painter.drawText(QRectF(0, 0, 20, 20), Qt.AlignmentFlag.AlignCenter, glyph)
        painter.end()
        icon.addPixmap(pixmap, mode)
    return icon


class Switch(QCheckBox):
    """Chave liga/desliga com o estado escrito ao lado, como no Windows 11."""

    ON, OFF = "Ativado", "Desativado"
    TRACK = QSize(42, 20)

    def __init__(self, checked: bool, name: str = "") -> None:
        super().__init__()
        self.setChecked(checked)
        self.setAccessibleName(name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._ring = False  # contorno de foco: só para quem chegou pelo teclado
        self._place = 1.0 if checked else 0.0  # botão: 0 à esquerda, 1 à direita
        self._move = QVariantAnimation(self)
        self._move.valueChanged.connect(self._moved)
        self.toggled.connect(self._slide)

    def focusInEvent(self, event) -> None:
        reasons = Qt.FocusReason
        self._ring = event.reason() in (
            reasons.TabFocusReason, reasons.BacktabFocusReason, reasons.ShortcutFocusReason,
        )  # fmt: skip
        super().focusInEvent(event)

    def _moved(self, place: float) -> None:
        self._place = place
        self.update()

    def _knob(self) -> float:
        """Onde desenhar o botão. Parado, vale o estado: `toggled` pode ter sido bloqueado."""
        if self._move.state() == QVariantAnimation.State.Running:
            return self._place
        return float(self.isChecked())

    def _slide(self, on: bool) -> None:
        if self._move.state() != QVariantAnimation.State.Running:
            self._place = float(not on)
        self._move.stop()
        style = motion.style("switches")
        if not style or not self.isVisible():
            self._moved(float(on))
            return
        bouncy = style == "spring"
        self._move.setDuration(SWITCH_MS * 2 if bouncy else SWITCH_MS)
        curve = QEasingCurve.Type.OutBack if bouncy else QEasingCurve.Type.OutCubic
        self._move.setEasingCurve(curve)
        self._move.setStartValue(self._place)
        self._move.setEndValue(float(on))
        self._move.start()

    def sizeHint(self) -> QSize:
        text = self.fontMetrics().horizontalAdvance(self.OFF)
        return QSize(text + 12 + self.TRACK.width() + 2, CONTROL_HEIGHT)

    minimumSizeHint = sizeHint

    def hitButton(self, pos) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette, on = self.palette(), self.isChecked()
        text = palette.color(QPalette.ColorRole.WindowText)
        if not self.isEnabled():
            text.setAlpha(90)
        w, h = self.TRACK.width(), self.TRACK.height()
        track = QRectF(self.width() - w - 1, (self.height() - h) / 2, w, h)
        painter.setPen(text)
        painter.drawText(
            QRectF(0, 0, track.left() - 12, self.height()),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            self.ON if on else self.OFF,
        )
        if on:
            accent = palette.color(QPalette.ColorRole.Accent)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(accent)
            painter.drawRoundedRect(track, h / 2, h / 2)
            knob = QColor("#000000" if accent.lightness() > 140 else "#FFFFFF")
        else:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(track.adjusted(0.5, 0.5, -0.5, -0.5), h / 2, h / 2)
            knob = text
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(knob)
        left = track.left() + 4 + self._knob() * (track.width() - h)
        painter.drawEllipse(QRectF(left, track.top() + 4, h - 8, h - 8))
        if self.hasFocus() and self._ring:
            painter.setPen(text)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)


class Card(QFrame):
    """Um cartão por opção: título e explicação à esquerda, controle à direita.

    Com `below`, o controle vai embaixo do texto e ocupa a largura toda.
    """

    def __init__(
        self, title: str, hint: str = "", control: QWidget | None = None, below: bool = False
    ) -> None:
        super().__init__()
        self.setObjectName("card")
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(16, 9, 16, 9)
        self._layout.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(20)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        self.title = QLabel(title)
        self.title.setObjectName("cardTitle")
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setWordWrap(True)
        self.hint = note(hint)
        if not hint:  # nunca mostrar aqui: ainda sem pai, o texto abriria uma janela própria
            self.hint.hide()
        texts.addStretch()
        texts.addWidget(self.title)
        texts.addWidget(self.hint)
        texts.addStretch()
        row.addLayout(texts, 1)
        if control is not None:
            if not control.accessibleName():
                control.setAccessibleName(title)
            if not below:
                row.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        self._layout.addLayout(row)
        if control is not None and below:
            self._layout.addWidget(control)


class Row(Card):
    """Uma opção dentro de um `Expander`: sem fundo próprio, separada por uma linha."""

    def __init__(
        self, title: str, hint: str = "", control: QWidget | None = None, below: bool = False
    ) -> None:
        super().__init__(title, hint, control, below)
        self.setObjectName("row")


class _FoldLayout(QVBoxLayout):
    """Coluna que pode pedir só uma parte da altura; o resto fica cortado, e não espremido."""

    part = 1.0

    def set_part(self, part: float) -> None:
        self.part = part
        self.invalidate()
        self.parentWidget().updateGeometry()

    def _cut(self, size: QSize) -> QSize:
        return size if self.part >= 1 else QSize(size.width(), round(size.height() * self.part))

    def sizeHint(self) -> QSize:
        return self._cut(super().sizeHint())

    def minimumSize(self) -> QSize:
        return self._cut(super().minimumSize())

    def heightForWidth(self, width: int) -> int:
        return round(super().heightForWidth(width) * self.part)

    def minimumHeightForWidth(self, width: int) -> int:
        return round(super().minimumHeightForWidth(width) * self.part)

    def setGeometry(self, rect) -> None:
        if self.part < 1:
            full = super().heightForWidth(rect.width()) if self.hasHeightForWidth() else -1
            height = max(full, super().sizeHint().height())
            rect = QRect(rect.topLeft(), QSize(rect.width(), height))
        super().setGeometry(rect)


class Expander(QFrame):
    """Cartão que guarda as opções que dependem dele.

    Com um `switch`, elas só aparecem com ele ligado; sem, abrem e fecham no clique. Com
    `fixed`, ficam sempre à vista.
    """

    def __init__(
        self, title: str, hint: str = "", switch: Switch | None = None, nested: bool = False,
        fixed: bool = False,
    ) -> None:  # fmt: skip
        super().__init__()
        self.setObjectName("row" if nested else "card")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.arrow = None
        if switch is None and not fixed:
            self.arrow = named(QPushButton(), "expandArrow")
            self.arrow.setCheckable(True)
            self.arrow.setFixedSize(CONTROL_HEIGHT, CONTROL_HEIGHT)
        self.header = Card(title, hint, switch or self.arrow)
        self.header.setObjectName("expandHeader")
        self.title, self.hint = self.header.title, self.header.hint
        self.body = QWidget()
        self._rows = _FoldLayout(self.body)
        self._fold: QVariantAnimation | None = None
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setSpacing(0)
        outer.addWidget(self.header)
        outer.addWidget(self.body)  # ganha o pai antes de aparecer ou sumir
        control = switch or self.arrow
        if control is not None:
            control.toggled.connect(self._show_body)
            self._show_body(control.isChecked())
        if self.arrow is not None:
            self.header.setCursor(Qt.CursorShape.PointingHandCursor)

    def _show_body(self, on: bool) -> None:
        if self.arrow is not None:
            self.arrow.setText("\ue70e" if on else "\ue70d")
        style = motion.style("groups") if self.isVisible() else ""
        if style == "unfold":
            self._unfold(on)
            return
        self._stop_fold()
        self.body.setVisible(on)
        if on:
            motion.enter(self.body, style)

    def _stop_fold(self) -> None:
        motion.halt(self._fold)
        self._fold = None
        if self._rows.part != 1.0:
            self._rows.set_part(1.0)

    def _unfold(self, on: bool) -> None:
        start = self._rows.part if self._fold is not None else float(not on)
        motion.halt(self._fold)
        self._rows.set_part(start)
        self.body.show()

        def done() -> None:
            if not on:
                self.body.hide()
            self._stop_fold()

        self._fold = motion.animate(
            self,
            motion.ENTER_MS,
            lambda t: self._rows.set_part(start + (float(on) - start) * motion.smooth(t)),
            done,
        )

    def mouseReleaseEvent(self, event) -> None:
        if self.arrow is not None and self.header.geometry().contains(event.position().toPoint()):
            self.arrow.toggle()
        super().mouseReleaseEvent(event)

    def add(
        self, title: str, hint: str = "", control: QWidget | None = None, below: bool = False
    ) -> Row:
        row = Row(title, hint, control, below)
        self._rows.addWidget(row)
        return row

    def add_widget(self, widget: QWidget, padded: bool = False) -> QWidget:
        """`padded`: conteúdo solto, alinhado com o texto das linhas."""
        if padded:
            holder = named(QFrame(), "row")
            inside = QVBoxLayout(holder)
            inside.setContentsMargins(16, 8, 16, 10)
            inside.addWidget(widget)
            self._rows.addWidget(holder)
        else:
            self._rows.addWidget(widget)
        return widget


class OrderList(QListWidget):
    """Monitores na ordem do painel: arraste, ou use Alt+seta."""

    moved = Signal()

    def __init__(self, monitors) -> None:
        super().__init__()
        self.setObjectName("orderList")
        self.setAccessibleName("Ordem dos monitores")
        self.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setIconSize(QSize(20, 20))
        for monitor_id, name in monitors:
            item = QListWidgetItem(name)
            item.setData(Qt.ItemDataRole.UserRole, monitor_id)
            item.setSizeHint(QSize(0, ORDER_ROW_HEIGHT))
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsDropEnabled)  # só entre os itens
            self.addItem(item)
        self.setFixedHeight(ORDER_ROW_HEIGHT * self.count() + 4)
        self.model().rowsMoved.connect(lambda *_: self.moved.emit())
        self.model().rowsInserted.connect(lambda *_: self.moved.emit())

    def ids(self) -> list[str]:
        return [self.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.count())]

    def rename(self, monitor_id: str, name: str) -> None:
        self.item(self.ids().index(monitor_id)).setText(name)

    def set_icon(self, icon: QIcon) -> None:
        for index in range(self.count()):
            self.item(index).setIcon(icon)

    def move(self, old: int, new: int) -> None:
        if 0 <= new < self.count() and old != new:
            self.insertItem(new, self.takeItem(old))
            self.setCurrentRow(new)

    def keyPressEvent(self, event) -> None:
        step = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}.get(event.key())
        if step and event.modifiers() & Qt.KeyboardModifier.AltModifier:
            self.move(self.currentRow(), self.currentRow() + step)
            return
        super().keyPressEvent(event)


class WheelGuard(QObject):
    """Rolar a página não pode mudar sem querer o campo embaixo do cursor."""

    def eventFilter(self, watched, event) -> bool:
        if event.type() == event.Type.Wheel and not watched.hasFocus():
            event.ignore()
            return True
        return False


class Page(QScrollArea):
    def __init__(self, title: str, hint: str = "") -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        host = named(QWidget(), "pageHost")
        self.setWidget(host)
        self.body = QVBoxLayout(host)
        self.body.setSpacing(4)
        self._center()
        if title:
            self.body.addWidget(named(QLabel(title), "pageTitle"))
        if hint:
            self.body.addWidget(note(hint))
        self.body.addSpacing(6)
        self._from = self._to = 0.0
        self._began = 0.0
        self._glide = QTimer(self)
        self._glide.setTimerType(Qt.TimerType.PreciseTimer)
        self._glide.timeout.connect(self._step)

    def _center(self) -> None:
        """Numa janela larga a coluna para de crescer: o controle fica perto do texto dele."""
        side = max(28, (self.width() - PAGE_WIDTH) // 2)
        self.body.setContentsMargins(side, 16, side, 24)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._center()

    def wheelEvent(self, event) -> None:
        """Roda comum: desliza até o ponto, um passo por quadro da tela, em vez de pular."""
        turn = event.angleDelta().y()
        still = not motion.enabled()  # modo lite: pula direto
        if not turn or still or event.hasPixelDelta() or event.modifiers():
            super().wheelEvent(event)
            return
        bar = self.verticalScrollBar()
        start = self._to if self._glide.isActive() else float(bar.value())
        lines = QApplication.wheelScrollLines()
        target = start - turn / 120 * lines * SCROLL_LINE_PX
        self._to = max(float(bar.minimum()), min(float(bar.maximum()), target))
        self._from, self._began = float(bar.value()), time.perf_counter()
        screen = self.screen()
        self._glide.start(max(4, round(1000 / max(screen.refreshRate(), 30.0))))
        event.accept()

    def _step(self) -> None:
        done = min(1.0, (time.perf_counter() - self._began) / SCROLL_S)
        eased = 1 - (1 - done) ** 3
        self.verticalScrollBar().setValue(round(self._from + (self._to - self._from) * eased))
        if done >= 1.0:
            self._glide.stop()

    def card(self, title: str, hint: str = "", control: QWidget | None = None) -> Card:
        card = Card(title, hint, control)
        self.body.addWidget(card)
        return card

    def section(self, title: str) -> None:
        self.body.addSpacing(10)
        label = named(QLabel(title), "sectionTitle")
        label.setIndent(0)  # com espaço no estilo, o Qt recua o texto e ele sai do alinhamento
        self.body.addWidget(label)


class Tabs(QWidget):
    """Várias páginas do mesmo assunto, com as abas fixas no topo."""

    shown = Signal(int)

    def __init__(self, title: str, *pages: tuple[str, Page]) -> None:
        super().__init__()
        self.pages = [page for _, page in pages]
        self._head = QVBoxLayout()
        self._head.setSpacing(8)
        self._head.addWidget(named(QLabel(title), "pageTitle"))
        row = QHBoxLayout()
        row.setSpacing(4)
        self.buttons: list[QPushButton] = []
        self.stack = QStackedWidget()
        for index, (name, page) in enumerate(pages):
            button = named(QPushButton(name), "pageTab")
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setAccessibleName(f"{title}: {name}")
            button.clicked.connect(lambda _checked=False, i=index: self.show_tab(i))
            self.buttons.append(button)
            row.addWidget(button)
            self.stack.addWidget(page)
        row.addStretch(1)
        self._head.addLayout(row)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addLayout(self._head)
        root.addWidget(self.stack, 1)
        self.buttons[0].setChecked(True)
        self._center()

    def _center(self) -> None:
        self._head.setContentsMargins(max(28, (self.width() - PAGE_WIDTH) // 2), 16, 28, 0)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._center()

    def current_tab(self) -> int:
        """A aba escolhida; durante a troca animada, já é a nova."""
        return next(i for i, button in enumerate(self.buttons) if button.isChecked())

    def show_tab(self, index: int) -> None:
        self.buttons[index].setChecked(True)
        if index != self.stack.currentIndex():
            motion.swap(
                self.stack,
                motion.style("pages"),
                lambda: self.stack.setCurrentIndex(index),
                forward=index > self.stack.currentIndex(),
            )
        self.shown.emit(index)


class LevelsEditor(QWidget):
    """Um brilho para todos ou um por monitor."""

    def __init__(self, monitors, brightness: int, levels: dict[str, int], individual: bool) -> None:
        super().__init__()
        self._saved = dict(levels)
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.all = spin(0, 100, brightness, "%")
        self.each: dict[str, QSpinBox] = {}
        if individual and monitors:
            self.all.setParent(self)
            self.all.hide()
            for monitor_id, name in monitors:
                box = spin(0, 100, levels.get(monitor_id, brightness), "%")
                self.each[monitor_id] = box
                form.addRow(name, box)
        else:
            form.addRow("Todos os monitores", self.all)

    def values(self) -> tuple[int, dict[str, int]]:
        levels = {**self._saved, **{i: box.value() for i, box in self.each.items()}}
        return self.all.value(), levels


class ItemList(QWidget):
    """Lista de cartões com "Adicionar" e "Remover" (horários, atalhos)."""

    changed = Signal()

    def __init__(
        self, add_text: str, make: Callable[[object], QWidget], new: Callable, nested: bool = False
    ) -> None:
        super().__init__()
        self._nested = nested  # dentro de um `Expander`, que já tem fundo e margens
        self._make = make
        self.rows: list[QWidget] = []
        self._boxes: list[QWidget] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self._items = QVBoxLayout()
        self._items.setSpacing(6)
        layout.addLayout(self._items)
        self.add_button = QPushButton(f"+  {add_text}")
        self.add_button.setMinimumHeight(CONTROL_HEIGHT)
        self.add_button.clicked.connect(lambda: self._add_new(new()))
        layout.addWidget(self.add_button, 0, Qt.AlignmentFlag.AlignLeft)

    def _add_new(self, item) -> None:
        self.add(item)
        box = self._boxes[-1]
        box.show()
        motion.enter(box, "up" if motion.style("groups") else "")

    def add(self, item) -> QWidget:
        row = self._make(item)
        remove = QPushButton("Remover")
        remove.clicked.connect(lambda: self.remove(row))
        box = named(QFrame(), "nestedItem" if self._nested else "card")
        layout = QVBoxLayout(box)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.addWidget(row)
        layout.addWidget(remove, 0, Qt.AlignmentFlag.AlignRight)
        self.rows.append(row)
        self._boxes.append(box)
        self._items.addWidget(box)
        self.changed.emit()
        return row

    def remove(self, row: QWidget) -> None:
        index = self.rows.index(row)
        self.rows.pop(index)
        box = self._boxes.pop(index)
        self._items.removeWidget(box)
        box.hide()
        box.deleteLater()
        self.changed.emit()

    def set_items(self, items) -> None:
        items = list(items)
        for row in list(self.rows):
            self.remove(row)
        for item in items:
            self.add(item)

    def values(self) -> list:
        return [row.value() for row in self.rows]


def _row_form(owner: QWidget) -> QFormLayout:
    form = QFormLayout(owner)
    form.setContentsMargins(0, 0, 0, 0)
    form.setVerticalSpacing(8)
    form.setHorizontalSpacing(20)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    return form


class ScheduleRow(QWidget):
    def __init__(self, item: ScheduleItem, monitors, individual: bool) -> None:
        super().__init__()
        form = _row_form(self)
        self.sun = combo(SUN_CHOICES, item.sun)
        self.time = QTimeEdit(QTime.fromString(item.time, "HH:mm"))
        self.time.setDisplayFormat("HH:mm")
        self.time.setMinimumHeight(CONTROL_HEIGHT)
        self.levels = LevelsEditor(monitors, item.brightness, item.levels, individual)
        self.sun.currentIndexChanged.connect(self._sync)
        form.addRow("Quando", self.sun)
        form.addRow("Hora", self.time)
        form.addRow("Brilho", self.levels)
        self._form = form
        self._sync()

    def _sync(self) -> None:
        self._form.setRowVisible(self.time, not self.sun.currentData())

    def value(self) -> ScheduleItem:
        brightness, levels = self.levels.values()
        return ScheduleItem(
            self.time.time().toString("HH:mm"), self.sun.currentData(), brightness, levels
        )


class HotkeyRow(QWidget):
    def __init__(self, item: Hotkey, monitors) -> None:
        super().__init__()
        self._form = form = _row_form(self)
        portable = QKeySequence.SequenceFormat.PortableText
        self.keys = QKeySequenceEdit(QKeySequence.fromString(item.keys, portable))
        self.keys.setMaximumSequenceLength(1)
        self.keys.setClearButtonEnabled(True)
        self.keys.setMinimumHeight(CONTROL_HEIGHT)
        self.action = combo(ACTION_CHOICES, item.action)
        targets = [(VCP_BRIGHTNESS, "Brilho"), *FEATURE_LABELS.items()]
        if item.target not in dict(targets):
            targets.append((item.target, feature_label(item.target)))
        self.target = combo(targets, item.target)
        known = [(ALL_MONITORS, "Todos os monitores"), *monitors]
        if item.monitor not in dict(known):
            known.append((item.monitor, "Monitor desconectado"))
        self.monitor = combo(known, item.monitor)
        self.amount = spin(-65535, 65535, item.value)
        self.values_edit = QLineEdit(", ".join(map(str, item.values)))
        self.values_edit.setPlaceholderText("Ex.: 0, 50, 100")
        self.values_edit.setMinimumHeight(CONTROL_HEIGHT)
        form.addRow("Teclas", self.keys)
        form.addRow("Ação", self.action)
        form.addRow("O que muda", self.target)
        form.addRow("Monitor", self.monitor)
        form.addRow("Valor (negativo diminui)", self.amount)
        form.addRow("Valores", self.values_edit)
        self.action.currentIndexChanged.connect(self._sync)
        self._sync()

    def _sync(self) -> None:
        action = self.action.currentData()
        for widget in (self.target, self.monitor):
            self._form.setRowVisible(widget, action != "off")
        self._form.setRowVisible(self.amount, action in ("offset", "set"))
        self._form.setRowVisible(self.values_edit, action == "cycle")

    def value(self) -> Hotkey:
        parts = self.values_edit.text().replace(";", ",").split(",")
        return Hotkey(
            self.keys.keySequence().toString(QKeySequence.SequenceFormat.PortableText),
            self.action.currentData(),
            self.target.currentData(),
            self.monitor.currentData(),
            self.amount.value(),
            [int(p) for p in parts if p.strip().isdecimal()],
        )

    def problem(self) -> str:
        value = self.value()
        if not value.keys:
            return "Há um atalho sem teclas. Ele só vale depois que você escolher as teclas."
        if parse_keys(value.keys) is None:
            return f"O atalho “{value.keys}” não serve. Use Ctrl, Alt ou Win com outra tecla."
        if value.action == "cycle" and not value.values:
            return f"O atalho “{value.keys}” precisa de valores, como 0, 50, 100."
        return ""


class CalibrationRow(QWidget):
    def __init__(self, point: CalibrationPoint) -> None:
        super().__init__()
        self.input, self.output = spin(0, 100, point.input, "%"), spin(0, 100, point.output, "%")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        for widget in (QLabel("Painel em"), self.input, QLabel("→ monitor em"), self.output):
            row.addWidget(widget)
        row.addStretch()

    def value(self) -> CalibrationPoint:
        return CalibrationPoint(self.input.value(), self.output.value())


KIND_LABELS = {
    "ddc": "DDC/CI",
    "wmi": "Tela do notebook (WMI)",
    "studio": "Apple Studio Display (USB)",
    "sdr": "Só brilho SDR",
    "soft": "Brilho por software",
}
BRIGHTNESS_CODE_CHOICES = (
    (0, "Automático"),
    (0x10, "0x10 (padrão)"),
    (0x13, "0x13 (luz de fundo)"),
    (0x6B, "0x6B (luz de fundo branca)"),
)


class MonitorRow(Expander):
    """Tudo de um monitor num cartão sempre aberto; o que quase ninguém muda fica em "Avançado"."""

    edited = Signal()  # um ponto de calibração entrou ou saiu

    def __init__(self, monitor: MonitorInfo, prefs: MonitorPrefs, send, detect) -> None:
        super().__init__(prefs.name or monitor.friendly_name, fixed=True)
        self.title.setObjectName("monitorTitle")  # o nome separa um monitor do outro
        self.monitor = monitor
        self._prefs = prefs
        self.name = QLineEdit(prefs.name)
        self.name.setPlaceholderText(monitor.friendly_name)
        self.name.setMinimumSize(220, CONTROL_HEIGHT)
        self.name.textChanged.connect(lambda text: self.title.setText(self.shown_name()))
        self.low, self.high = spin(0, 99, prefs.min, "%"), spin(1, 100, prefs.max, "%")
        self.low.valueChanged.connect(lambda value: self.high.setMinimum(value + 1))
        self.high.valueChanged.connect(lambda value: self.low.setMaximum(value - 1))
        self.high.setMinimum(prefs.min + 1)
        self.low.setMaximum(prefs.max - 1)
        self.hidden = Switch(prefs.hidden)
        self.sdr_main = Switch(prefs.sdr_main)
        self.skip = Switch(prefs.skip_reapply)
        self.advanced = Expander("Avançado", nested=True)
        self.features = FeatureBox(monitor, prefs, send, detect, self.advanced)

        if monitor.kind == "soft":
            self.add(
                "Este monitor não aceita comandos de brilho",
                "O app escurece a imagem no lugar. Para controlar o brilho de verdade, ligue o "
                "DDC/CI no menu do próprio monitor e evite adaptador ou dock no cabo de vídeo.",
            )
        self.add("Nome no painel", "", self.name)
        self.add("Esconder do painel", "", self.hidden)
        self.add_widget(self.features)
        self.add(
            "Brilho mínimo e máximo",
            "Limita o que o 0% e o 100% do painel significam neste monitor. Serve para igualar "
            "monitores diferentes.",
            self._side_by_side(self.low, self.high),
        )
        self.add_widget(self.advanced)
        self.advanced.add(
            "Ignorar o brilho automático",
            "A inatividade e a volta ao último brilho deixam este monitor como está.",
            self.skip,
        )
        self.advanced.add(
            "Brilho SDR no controle principal",
            "Com o HDR do Windows ligado, o painel mostra só o brilho SDR, sem o da tela.",
            self.sdr_main,
        )
        self.code = combo(BRIGHTNESS_CODE_CHOICES, prefs.brightness_code)
        if self.code.currentData() != prefs.brightness_code:  # escrito à mão no arquivo
            self.code.addItem(f"0x{prefs.brightness_code:02X}", prefs.brightness_code)
            self.code.setCurrentIndex(self.code.count() - 1)
        if monitor.kind in ("ddc", "soft"):
            self.advanced.add(
                "Código do brilho",
                "Troque só se o controle do painel não mudar o brilho deste monitor. Se ele não "
                "aceitar o código escolhido, vale o automático.",
                self.code,
            )
        self.advanced.add(
            "Calibração",
            "Para quando dois monitores só combinam nas pontas: diz qual brilho real corresponde "
            "a um valor do painel.",
        )
        self.calibration = ItemList(
            "Ponto de calibração", CalibrationRow, CalibrationPoint, nested=True
        )
        self.calibration.set_items(prefs.calibration)
        self.calibration.changed.connect(self.edited)
        self.advanced.add_widget(self.calibration, padded=True)
        self.advanced.add(
            "Detalhes",
            f"{monitor.friendly_name} · {monitor.device_name} · {KIND_LABELS[monitor.kind]}"
            f" · Faixa de {monitor.min_brightness} a {monitor.max_brightness}"
            + (" · Monitor principal" if monitor.is_primary else ""),
        )

    def shown_name(self) -> str:
        return clean_alias(self.name.text()) or self.monitor.friendly_name

    @staticmethod
    def _side_by_side(*widgets: QWidget) -> QWidget:
        host = QWidget()
        row = QHBoxLayout(host)
        row.setContentsMargins(0, 0, 0, 0)
        for widget in widgets:
            widget.setMinimumHeight(CONTROL_HEIGHT)
            row.addWidget(widget)
        return host

    def value(self) -> MonitorPrefs:
        return replace(
            self._prefs,
            name=self.name.text(),
            hidden=self.hidden.isChecked(),
            min=self.low.value(),
            max=self.high.value(),
            sdr_main=self.sdr_main.isChecked(),
            skip_reapply=self.skip.isChecked(),
            brightness_code=self.code.currentData(),
            calibration=self.calibration.values(),
        )


class LiveSlider(QWidget):
    """Controle que fala com o monitor enquanto é arrastado."""

    changed = Signal(int)

    def __init__(self, maximum: int) -> None:
        super().__init__()
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, maximum)
        self.slider.setFixedWidth(220)
        self.label = QLabel("0")
        self.label.setMinimumWidth(36)
        self.label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.slider)
        row.addWidget(self.label)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(LIVE_DELAY_MS)
        self._timer.timeout.connect(lambda: self.changed.emit(self.slider.value()))
        self.slider.valueChanged.connect(self._moved)

    def _moved(self, value: int) -> None:
        self.label.setText(str(value))
        if not self._timer.isActive():  # acompanha o arrasto, sem esperar a mão parar
            self._timer.start()

    def set_value(self, value: int) -> None:
        if self.slider.isSliderDown() or self._timer.isActive():
            return  # quem está mexendo manda
        with QSignalBlocker(self.slider):
            self.slider.setValue(value)
        self.label.setText(str(self.slider.value()))


class LiveChoice(QComboBox):
    """Entrada de vídeo ou energia: escolher já envia."""

    changed = Signal(int)

    def __init__(self, choices) -> None:
        super().__init__()
        self.setMinimumSize(220, CONTROL_HEIGHT)
        for value, label in choices:
            self.addItem(label, value)
        self.activated.connect(self._chosen)

    def _chosen(self) -> None:
        if self.currentData() is not None:
            self.changed.emit(self.currentData())

    def set_value(self, value: int) -> None:
        self.setCurrentIndex(max(0, self.findData(value)))  # 0 = "Escolher": o monitor não disse


FEATURE_HINTS = {
    VCP_POWER: "“Desligar” pode apagar a tela até você usar o botão do próprio monitor.",
    VCP_INPUT: "Trocar a entrada tira a imagem deste PC da tela.",
}


class FeatureBox(QWidget):
    """Recursos DDC/CI de um monitor, para usar na hora, e os códigos extras."""

    changed = Signal()  # a lista de códigos extras ou de entradas mudou

    def __init__(
        self, monitor: MonitorInfo, prefs: MonitorPrefs, send, detect, advanced: Expander
    ) -> None:
        """`advanced` recebe o que quase ninguém usa: códigos digitados e a lista do monitor."""
        super().__init__()
        self.monitor = monitor
        self.extra = [code for code in prefs.features if code not in FEATURE_LABELS]
        self.inputs = list(prefs.inputs)
        self._send = send
        self.controls: dict[int, LiveSlider | LiveChoice] = {}
        self._shape: tuple | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._cards = QVBoxLayout()
        self._cards.setSpacing(0)
        layout.addLayout(self._cards)
        self.waiting = Row("Lendo o monitor…")
        self._cards.addWidget(self.waiting)

        self.code = QLineEdit()
        self.code.setPlaceholderText("Ex.: 0x87")
        self.code.setProperty(LIVE, True)
        self.code.setFixedWidth(110)
        add = QPushButton("Adicionar")
        add.clicked.connect(self._add_typed)
        row = MonitorRow._side_by_side(self.code, add)
        self.extra_card = Row(
            "Adicionar recurso",
            "Código VCP do recurso. O app não confere se o monitor aceita: use por sua conta.",
            row,
        )
        advanced.add_widget(self.extra_card)
        self.detect_button = QPushButton("Detectar")
        self.detect_button.setMinimumHeight(CONTROL_HEIGHT)
        self.detect_button.clicked.connect(lambda: self._detect(detect))
        self.detect_card = Row(
            "Recursos que o monitor informa", "Pode levar alguns segundos.", self.detect_button
        )
        advanced.add_widget(self.detect_card)

    def _detect(self, detect) -> None:
        self.detect_card.hint.setText("Perguntando ao monitor…")
        detect(self.monitor.device_name)

    def _add_typed(self) -> None:
        try:
            code = int(self.code.text().strip().lower().removeprefix("0x"), 16)
        except ValueError:
            code = -1
        if not 0 < code <= 0xFF or code == VCP_BRIGHTNESS:
            self.extra_card.hint.setText("Código inválido. Use dois dígitos, como 0x87.")
            return
        if code in self.extra or code in FEATURE_LABELS:
            self.extra_card.hint.setText("Esse recurso já está na lista.")
            return
        self.extra.append(code)
        self.code.clear()
        self.extra_card.hint.setText(f"{feature_label(code)} adicionado.")
        self.changed.emit()

    def _remove_extra(self, code: int) -> None:
        self.extra.remove(code)
        self.changed.emit()

    def _choices(self, code: int):
        if code == VCP_POWER:
            return POWER_CHOICES
        codes = self.inputs or DEFAULT_INPUTS
        return ((None, "Escolher"), *((c, INPUT_LABELS.get(c, f"Entrada {c}")) for c in codes))

    def set_features(self, readings) -> None:
        """Leituras deste monitor: refaz os cartões só se mudou o que existe, não o valor."""
        shape = (*((r.code, r.maximum) for r in readings), tuple(self.inputs), tuple(self.extra))
        if shape != self._shape:
            self._shape = shape
            self._rebuild(readings)
        for reading in readings:
            self.controls[reading.code].set_value(reading.value)

    def _rebuild(self, readings) -> None:
        while self._cards.count():
            widget = self._cards.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        self.controls.clear()
        for reading in readings:
            code = reading.code
            if code in (VCP_INPUT, VCP_POWER):
                control = LiveChoice(self._choices(code))
            else:
                control = LiveSlider(reading.maximum or 100)
            for widget in (control, *control.findChildren(QWidget)):
                widget.setProperty(LIVE, True)
            control.changed.connect(lambda value, c=code: self._send(self.monitor, c, value))
            self.controls[code] = control
            self._cards.addWidget(Row(feature_label(code), FEATURE_HINTS.get(code, ""), control))
        answered = {r.code for r in readings}
        for code in self.extra:
            remove = QPushButton("Remover")
            remove.setMinimumHeight(CONTROL_HEIGHT)
            remove.clicked.connect(lambda checked=False, c=code: self._remove_extra(c))
            hint = "Adicionado por você." if code in answered else "O monitor não respondeu."
            self._cards.addWidget(Row(f"Código {feature_label(code)}", hint, remove))
        if not readings:
            self._cards.addWidget(Row("Este monitor não respondeu a nenhum recurso DDC/CI"))

    def set_capabilities(self, codes: dict[int, list[int]]) -> None:
        inputs = list(codes.get(VCP_INPUT, self.inputs))
        listed = ", ".join(f"0x{c:02X}" for c in sorted(codes)) or "nenhum"
        self.detect_card.hint.setText(f"Códigos: {listed}")
        if inputs != self.inputs:
            self.inputs = inputs
            self.changed.emit()
