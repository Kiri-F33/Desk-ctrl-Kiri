"""Aviso rápido do valor quando o brilho muda por atalho ou pela roda do mouse."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QVBoxLayout, QWidget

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
        row.setContentsMargins(14, 10, 14, 10)
        self.label, self.value = QLabel(), QLabel()
        self.bar = QProgressBar(textVisible=False)
        self.bar.setRange(0, 100)
        self.bar.setFixedSize(140, 5)
        self.value.setMinimumWidth(26)
        for widget in (self.label, self.bar, self.value):
            row.addWidget(widget)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(SHOW_MS)
        self._timer.timeout.connect(self.hide)

    def set_style(self, sheet: str) -> None:
        self.setStyleSheet(
            sheet + "QProgressBar { background: #55808080; border: none; border-radius: 2px; }"
            "QProgressBar::chunk { background: #0A84FF; border-radius: 2px; }"
        )

    def show_level(self, text: str, value: int) -> None:
        self.label.setText(text)
        self.value.setText(str(value))
        self.bar.setValue(max(0, min(100, value)))
        self.adjustSize()
        area = QGuiApplication.primaryScreen().availableGeometry()
        self.move(area.center().x() - self.width() // 2, area.bottom() - self.height() - BOTTOM_GAP)
        self.show()
        self._timer.start()
