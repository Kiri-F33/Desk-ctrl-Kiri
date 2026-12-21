"""Aviso rápido do valor quando o brilho muda por atalho ou pela roda do mouse."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QVBoxLayout, QWidget

from desk_ctrl import motion
from desk_ctrl.look import look

SHOW_MS = 1500
BOTTOM_GAP = 60


class LevelOverlay(QWidget):
    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.ToolTip
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        card = QFrame(objectName="card")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(card)
        row = QHBoxLayout(card)
        row.setContentsMargins(18, 12, 18, 12)
        row.setSpacing(12)
        self.sun = QLabel("\ue706", objectName="overlaySun")
        self.label, self.value = QLabel(), QLabel(objectName="levelValue")
        self.bar = QProgressBar(textVisible=False)
        self.bar.setRange(0, 100)
        self.bar.setFixedSize(180, 8)
        self.value.setMinimumWidth(34)
        self.value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        for widget in (self.sun, self.label, self.bar, self.value):
            row.addWidget(widget)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(SHOW_MS)
        self._timer.timeout.connect(self._leave)
        self._run = None
        self._leaving = False

    def set_style(self, sheet: str, dark: bool = True) -> None:
        c = look(dark)
        self.setStyleSheet(
            f"{sheet} QProgressBar {{ background: {c.groove}; border: none; border-radius: 4px; }}"
            "QProgressBar::chunk { border-radius: 4px; background: qlineargradient(x1:0, y1:0,"
            f" x2:1, y2:0, stop:0 {c.accent_dim}, stop:1 {c.accent}); }}"
            f"QLabel#overlaySun {{ color: {c.accent}; font-size: 18px;"
            " font-family: 'Segoe Fluent Icons', 'Segoe MDL2 Assets'; }"
        )

    def show_level(self, text: str, value: int) -> None:
        self.label.setText(text)
        self.value.setText(str(value))
        self.bar.setValue(max(0, min(100, value)))
        self.adjustSize()
        area = QGuiApplication.primaryScreen().availableGeometry()
        x = area.center().x() - self.width() // 2
        y = area.bottom() - self.height() - BOTTOM_GAP
        entering = not self.isVisible()
        if self._leaving:
            self._stop()
            self.setWindowOpacity(1.0)
        if entering and (style := motion.style("overlay")):
            self._travel(x, y, style, 0.0, 1.0)
        elif self._run is None:  # durante a entrada, só o valor muda
            self.setWindowOpacity(1.0)
            self.move(x, y)
        self.show()
        self._timer.start()

    def _stop(self) -> None:
        motion.halt(self._run)
        self._run, self._leaving = None, False

    def _travel(self, x: int, y: int, style: str, start: float, end: float) -> None:
        """Entra (0 a 1) ou sai (1 a 0); em "Subir", vindo de baixo."""

        def step(t: float) -> None:
            shown = start + (end - start) * motion.smooth(t)
            self.setWindowOpacity(shown)
            self.move(x, y + (round(22 * (1 - shown)) if style == "up" else 0))

        step(0.0)
        self._leaving = end == 0.0
        self._run = motion.animate(
            self, motion.ENTER_MS, step, self.hide if self._leaving else self._stop
        )

    def _leave(self) -> None:
        self._stop()
        if self.isVisible() and (style := motion.style("overlay")):
            self._travel(self.x(), self.y(), style, 1.0, 0.0)
        else:
            self.hide()

    def hideEvent(self, event) -> None:
        self._stop()
        super().hideEvent(event)
