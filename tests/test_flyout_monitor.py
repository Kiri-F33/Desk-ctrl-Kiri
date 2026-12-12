"""O monitor do material vem da posição de destino do painel, não da janela nativa antiga."""

import pytest
from PySide6.QtWidgets import QApplication

from desk_ctrl import flyout
from desk_ctrl.config import VISUAL_MODERNO
from desk_ctrl.flyout import FlyoutPanel
from desk_ctrl.material import Material


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_na_segunda_abertura_o_finder_ve_a_janela_na_posicao_nova(qapp, monkeypatch):
    monkeypatch.setattr(flyout, "apply_backdrop", lambda hwnd, dark: True)
    monkeypatch.setattr(flyout, "apply_accent", lambda hwnd, dark, material: True)
    monkeypatch.setattr(flyout, "clear_accent", lambda hwnd: True)
    seen: list[tuple] = []
    holder: dict = {}

    def finder(hwnd, dark, text, subtext, backdrop=None):
        panel = holder["panel"]
        native = panel.windowHandle().position()
        seen.append(((native.x(), native.y()), (panel.x(), panel.y())))
        return Material("blur", (243, 243, 243, 179))

    panel = FlyoutPanel(visual=VISUAL_MODERNO, material_finder=finder)
    holder["panel"] = panel
    panel._dark = False
    # o canto muda a cada abertura (como mudaria entre dois monitores)
    targets = iter([(100, 100), (700, 300)])
    monkeypatch.setattr(panel, "_place", lambda screen: panel.move(*next(targets)))
    panel.show_at_corner()
    panel.hide()
    seen.clear()
    panel.show_at_corner()
    assert len(seen) == 1  # uma consulta por abertura, e já com a janela no lugar
    last_native, last_widget = seen[-1]
    assert last_widget == (700, 300)
    assert last_native == last_widget  # a janela nativa já está onde o painel vai ficar
    panel.close()
