"""Movimento na janela de Configurações: rolagem e interruptores em vários quadros."""

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from desk_ctrl import motion
from desk_ctrl.settings_rows import SCROLL_LINE_PX, Page, Switch


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def animacoes_ligadas(monkeypatch, _sem_animacoes):
    monkeypatch.setattr(motion, "allowed", True)


def turn(page, angle):
    page.wheelEvent(
        QWheelEvent(
            QPointF(50, 50),
            QPointF(50, 50),
            QPoint(),
            QPoint(0, angle),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
    )


def test_roda_desliza_a_pagina_em_varios_quadros_e_chega_no_ponto(qapp):
    page = Page("Página")
    for number in range(40):
        page.card(f"Opção {number}")
    page.resize(500, 300)
    page.show()
    qapp.processEvents()
    bar, seen = page.verticalScrollBar(), []
    bar.valueChanged.connect(seen.append)
    turn(page, -120)
    turn(page, -120)  # dois dentes seguidos somam, sem perder o primeiro
    QTest.qWait(300)
    assert bar.value() == 2 * QApplication.wheelScrollLines() * SCROLL_LINE_PX
    assert len(seen) >= 4 and seen == sorted(seen)
    for _ in range(9):
        turn(page, 120)
    QTest.qWait(300)
    assert bar.value() == 0 and not page._glide.isActive()
    page.close()


def test_interruptor_desliza_so_quando_visivel(qapp):
    switch = Switch(False)
    switch.setChecked(True)
    assert switch._place == 1.0
    switch.show()
    qapp.processEvents()
    switch.setChecked(False)
    assert switch._place > 0.0
    QTest.qWait(250)
    assert switch._place == 0.0
    switch.close()
