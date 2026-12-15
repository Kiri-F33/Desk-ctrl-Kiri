"""A janela de Configurações é sempre escura, com o app (ou o Windows) em tema claro."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap

import pytest
from PySide6.QtCore import QEvent, QPoint
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QWidget

from desk_ctrl.config import Config
from desk_ctrl.display_settings import DisplaySettings, Hotkey
from desk_ctrl.hub_settings import HubSettingsWindow

DARK_LIMIT = 100  # claridade (0 a 255) abaixo da qual um fundo conta como escuro


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def lightness(window: QWidget, widget: QWidget, x: int = 4) -> int:
    """Claridade do fundo do `widget`, como a janela o desenha."""
    image = window.grab().toImage()
    spot = widget.mapTo(window, QPoint(x, widget.height() // 2)) * image.devicePixelRatio()
    return image.pixelColor(spot).lightness()


def test_janela_escura_com_a_paleta_do_app_clara(qapp):
    assert qapp.palette().color(QPalette.ColorRole.Window).lightness() > 128  # o app está claro
    window = HubSettingsWindow(
        Config(), DisplaySettings(theme="light"), False, save=lambda *_: None,
        save_display=lambda *_: None, apply_autostart=lambda *_: None,
    )  # fmt: skip
    window.show()
    qapp.processEvents()
    assert window.palette().color(QPalette.ColorRole.Window).lightness() < DARK_LIMIT
    assert window.palette().color(QPalette.ColorRole.WindowText).lightness() > 200
    assert lightness(window, window.nav) < DARK_LIMIT
    assert lightness(window, window.theme) < DARK_LIMIT
    # quem nasce depois também
    window.nav.setCurrentRow(window.pages["Atalhos e mouse"])
    window.hotkey_list.add_button.click()
    qapp.processEvents()
    assert lightness(window, window.hotkey_list.rows[0].action) < DARK_LIMIT
    # e o resto do app continua no tema dele
    assert qapp.palette().color(QPalette.ColorRole.Window).lightness() > 128
    window.close()


def test_apagar_um_controle_nao_perde_o_estilo(qapp, monkeypatch):
    errors = []  # erro dentro do filtro de eventos o Qt só imprime
    monkeypatch.setattr(sys, "excepthook", lambda *info: errors.append(info[1]))
    saved = [Hotkey("Ctrl+Alt+Up", "offset", 0x10, "all", 5, [])]
    window = HubSettingsWindow(
        Config(), DisplaySettings(theme="light", hotkeys=saved), False, save=lambda *_: None,
        save_display=lambda *_: None, apply_autostart=lambda *_: None,
    )  # fmt: skip
    window.show()
    window.nav.setCurrentRow(window.pages["Atalhos e mouse"])
    qapp.processEvents()
    # um atalho que já estava na janela ao abrir é apagado; o que vem depois ainda nasce escuro
    window.hotkey_list.remove(window.hotkey_list.rows[0])
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    window.hotkey_list.add_button.click()
    qapp.processEvents()
    assert not errors
    assert lightness(window, window.hotkey_list.rows[0].action) < DARK_LIMIT
    window.close()


# O estilo do Windows 11 só existe na plataforma de verdade: outro processo, nada aparece na tela.
NATIVE = textwrap.dedent(
    """
    import ctypes as ct

    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QMessageBox

    app = QApplication([])
    hints = app.styleHints()
    hints.setColorScheme(Qt.ColorScheme.Light)

    from desk_ctrl.config import Config
    from desk_ctrl.display_settings import DisplaySettings
    from desk_ctrl.hub_settings import HubSettingsWindow

    changes = []
    hints.colorSchemeChanged.connect(changes.append)

    def show(widget):
        widget.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        widget.show()
        QTest.qWait(50)

    def fill(top, widget):
        image = top.grab().toImage()
        spot = widget.mapTo(top, QPoint(4, widget.height() // 2)) * image.devicePixelRatio()
        return image.pixelColor(spot).lightness()

    window = HubSettingsWindow(
        Config(), DisplaySettings(theme="light"), False, save=lambda *_: None,
        save_display=lambda *_: None, apply_autostart=lambda *_: None,
    )
    show(window)
    print("combo", fill(window, window.theme))
    popup = window.theme.view().window()
    popup.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.theme.showPopup()
    QTest.qWait(50)
    print("lista", popup.grab().toImage().pixelColor(popup.width() // 2, 4).lightness())
    window.theme.hidePopup()

    window.nav.setCurrentRow(window.pages["Atalhos e mouse"])
    window.hotkey_list.add_button.click()
    QTest.qWait(400)
    keys = window.hotkey_list.rows[0].keys.findChild(QLineEdit)
    print("campo", fill(window, window.hotkey_list.rows[0].keys))
    menu = keys.createStandardContextMenu()
    show(menu)
    print("menu", menu.grab().toImage().pixelColor(menu.width() // 2, 3).lightness())
    menu.close()
    box = QMessageBox(QMessageBox.Icon.Question, "x", "Voltar ao padrão?",
                      QMessageBox.StandardButton.Yes, window)
    show(box)
    print("pergunta", box.grab().toImage().pixelColor(3, 3).lightness())
    box.close()

    plain = QComboBox()
    plain.addItem("x")
    show(plain)
    print("fora", fill(plain, plain))
    print("claro", int(hints.colorScheme() == Qt.ColorScheme.Light))
    print("avisos", len(changes))

    # o usuário troca o tema do app com a janela aberta
    for scheme in (Qt.ColorScheme.Dark, Qt.ColorScheme.Light):
        hints.setColorScheme(scheme)
        QTest.qWait(200)
    window.nav.setCurrentRow(window.pages["Geral"])
    QTest.qWait(400)
    print("depois", fill(window, window.theme))
    dark = ct.c_int(-1)  # 20: DWMWA_USE_IMMERSIVE_DARK_MODE, a barra de título escura
    handle = ct.c_void_p(int(window.winId()))
    ct.windll.dwmapi.DwmGetWindowAttribute(handle, 20, ct.byref(dark), 4)
    print("barra", dark.value)
    """
)


@pytest.mark.skipif(sys.platform != "win32", reason="estilo do Windows 11")
def test_controles_nativos_escuros_com_o_windows_claro(tmp_path):
    env = dict(os.environ, QT_QPA_PLATFORM="windows")
    done = subprocess.run(
        [sys.executable, "-c", NATIVE], env=env, capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    seen = {name: int(value) for name, value in (line.split() for line in done.stdout.splitlines())}
    for name in ("combo", "lista", "campo", "menu", "pergunta", "depois"):
        assert seen[name] < DARK_LIMIT, (name, seen)
    # o resto do app segue claro, sem ser avisado da troca de um instante
    assert seen["fora"] > 200 and seen["claro"] == 1 and seen["avisos"] == 0, seen
    assert seen["barra"] == 1, seen
