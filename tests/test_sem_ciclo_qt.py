"""Janelas sem ciclo de referência por lambda ligada a sinal.

Uma lambda que captura `self` ligada a um sinal de um filho prende a janela até o Python fechar;
aí ela era destruída depois do Qt e o processo morria (access violation, código 139) no fim do
pytest. Sem o ciclo, a janela some assim que a última referência cai, sem esperar o `gc`.
"""

import gc
import weakref

import pytest
from PySide6.QtWidgets import QApplication

from desk_ctrl.flyout import FlyoutPanel
from desk_ctrl.history_chart import HistoryView


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])  # type: ignore[return-value]


@pytest.mark.parametrize("factory", [HistoryView, FlyoutPanel], ids=["historico", "painel"])
def test_janela_some_sem_esperar_o_coletor(qapp: QApplication, factory: type) -> None:
    gc.disable()
    try:
        window = factory()
        ref = weakref.ref(window)
        del window
        assert ref() is None
    finally:
        gc.enable()
