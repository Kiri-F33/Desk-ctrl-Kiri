"""O painel Moderno segue o material do TranslucentTB; o Clássico fica como sempre."""

import pytest
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from desk_ctrl import flyout
from desk_ctrl.config import VISUAL_CLASSICO, VISUAL_MODERNO
from desk_ctrl.flyout import FlyoutPanel
from desk_ctrl.material import Material
from desk_ctrl.visual import theme_colors


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


class Native:
    """Troca as chamadas ao Windows por registros."""

    def __init__(self, monkeypatch, backdrop_ok=True, accent_ok=True):
        self.backdrop_ok, self.accent_ok = backdrop_ok, accent_ok
        self.calls: list[tuple] = []
        monkeypatch.setattr(flyout, "apply_backdrop", self.backdrop)
        monkeypatch.setattr(flyout, "apply_accent", self.accent)
        monkeypatch.setattr(flyout, "clear_accent", self.clear)

    def backdrop(self, hwnd, dark):
        self.calls.append(("backdrop", dark))
        return self.backdrop_ok

    def accent(self, hwnd, dark, material):
        self.calls.append(("accent", material.kind))
        return self.accent_ok

    def clear(self, hwnd):
        self.calls.append(("clear",))
        return True


class Finder:
    def __init__(self, *materials):
        self.materials = list(materials)
        self.calls: list[tuple] = []

    def __call__(self, hwnd, dark, text, subtext, backdrop=None):
        self.calls.append((dark, text, subtext))
        value = self.materials[min(len(self.calls), len(self.materials)) - 1]
        if isinstance(value, Exception):
            raise value
        return value


def make(qapp, finder=None, visual=VISUAL_MODERNO, follow=lambda: True) -> FlyoutPanel:
    panel = FlyoutPanel(visual=visual, material_finder=finder, follow=follow)
    panel._dark = False
    return panel


def corner_pixel(panel: FlyoutPanel) -> QColor:
    # Embaixo, no meio da margem: no topo o vidro ganhou um brilho leve, e na beirada, a borda
    # de 1 px (ver test_vidro_tem_brilho_no_topo_e_borda); aqui só a tinta.
    image = panel.grab().toImage()
    return image.pixelColor(image.width() // 2, image.height() - 2)


BLUR = Material("blur", (243, 243, 243, 179))
ACRYLIC = Material("acrylic", (30, 30, 30, 200))
OPAQUE = Material("opaque", (0, 40, 120, 255))


def test_sem_finder_o_painel_e_o_de_hoje(qapp, monkeypatch):
    native = Native(monkeypatch)
    panel = make(qapp)
    panel.show()
    assert native.calls == [("backdrop", False)]
    assert corner_pixel(panel).alpha() <= 2  # quase transparente: o Mica aparece
    panel.close()


def test_moderno_com_blur_aplica_o_acento_e_pinta_a_tinta(qapp, monkeypatch):
    native = Native(monkeypatch)
    panel = make(qapp, Finder(BLUR))
    panel.show()
    assert native.calls == [("accent", "blur")]  # sem Mica por baixo
    px = corner_pixel(panel)
    assert (px.red(), px.green(), px.blue()) == pytest.approx((243, 243, 243), abs=2)
    assert px.alpha() == pytest.approx(179, abs=2)
    panel.close()


def test_finder_recebe_tema_e_cores_do_texto(qapp, monkeypatch):
    Native(monkeypatch)
    finder = Finder(BLUR)
    panel = make(qapp, finder)
    panel._dark = True
    panel.show()
    theme = theme_colors(True, VISUAL_MODERNO)
    dark, text, subtext = finder.calls[0]
    assert dark is True
    assert text == (theme.text.red(), theme.text.green(), theme.text.blue())
    assert subtext == (theme.subtext.red(), theme.subtext.green(), theme.subtext.blue())
    panel.close()


def test_recalcula_o_material_a_cada_abertura(qapp, monkeypatch):
    native = Native(monkeypatch)
    finder = Finder(BLUR, ACRYLIC, None)
    panel = make(qapp, finder)
    panel.show()
    assert corner_pixel(panel).red() == pytest.approx(243, abs=2)
    panel.hide()
    panel.show()
    assert corner_pixel(panel).red() == pytest.approx(30, abs=2)  # o settings.json mudou
    panel.hide()
    panel.show()  # TranslucentTB sumiu: volta ao fundo de hoje, soltando o acento
    assert len(finder.calls) == 3
    assert native.calls == [
        ("accent", "blur"),
        ("accent", "acrylic"),
        ("clear",),
        ("backdrop", False),
    ]
    assert corner_pixel(panel).alpha() <= 2
    panel.close()


def test_classico_nao_consulta_nem_aplica_acento(qapp, monkeypatch):
    native = Native(monkeypatch)
    finder = Finder(BLUR)
    panel = make(qapp, finder, visual=VISUAL_CLASSICO)
    panel.show()
    assert finder.calls == []
    assert native.calls == [("backdrop", False)]
    assert corner_pixel(panel).alpha() <= 2
    panel.close()


def test_classico_sem_mica_pinta_o_fundo_solido_de_sempre(qapp, monkeypatch):
    Native(monkeypatch, backdrop_ok=False)
    panel = make(qapp, Finder(BLUR), visual=VISUAL_CLASSICO)
    panel.show()
    solid = theme_colors(False, VISUAL_CLASSICO).solid_bg
    assert corner_pixel(panel).rgb() == solid.rgb()
    panel.close()


def test_opcao_desligada_nao_consulta(qapp, monkeypatch):
    native = Native(monkeypatch)
    finder = Finder(BLUR)
    panel = make(qapp, finder, follow=lambda: False)
    panel.show()
    assert finder.calls == []
    assert native.calls == [("backdrop", False)]
    panel.close()


def test_opcao_e_relida_a_cada_abertura(qapp, monkeypatch):
    native = Native(monkeypatch)
    on = [True]
    panel = make(qapp, Finder(BLUR), follow=lambda: on[0])
    panel.show()
    on[0] = False
    panel.hide()
    panel.show()
    assert native.calls == [("accent", "blur"), ("clear",), ("backdrop", False)]
    panel.close()


def test_sem_translucenttb_finder_devolve_none_e_fica_o_de_hoje(qapp, monkeypatch):
    native = Native(monkeypatch)
    panel = make(qapp, Finder(None))
    panel.show()
    assert native.calls == [("backdrop", False)]
    panel.close()


def test_finder_que_quebra_nao_derruba_o_painel(qapp, monkeypatch):
    native = Native(monkeypatch)
    panel = make(qapp, Finder(OSError("x")))
    panel.show()
    assert native.calls == [("backdrop", False)]
    assert panel.isVisible()
    panel.close()


def test_acento_que_falha_cai_no_fundo_de_hoje(qapp, monkeypatch):
    native = Native(monkeypatch, accent_ok=False)
    panel = make(qapp, Finder(ACRYLIC))
    panel.show()
    assert native.calls == [("accent", "acrylic"), ("backdrop", False)]
    assert corner_pixel(panel).alpha() <= 2  # sem tinta: é o Mica de hoje
    panel.close()


def test_acento_que_falha_sem_mica_usa_fundo_solido(qapp, monkeypatch):
    Native(monkeypatch, accent_ok=False, backdrop_ok=False)
    panel = make(qapp, Finder(ACRYLIC))
    panel.show()
    assert corner_pixel(panel).rgb() == theme_colors(False, VISUAL_MODERNO).solid_bg.rgb()
    panel.close()


def test_opaque_pinta_solido_sobre_o_mica(qapp, monkeypatch):
    native = Native(monkeypatch)
    panel = make(qapp, Finder(OPAQUE))
    panel.show()
    assert native.calls == [("backdrop", False)]  # sem acento
    px = corner_pixel(panel)
    assert (px.red(), px.green(), px.blue(), px.alpha()) == (0, 40, 120, 255)
    panel.close()


def test_material_default_e_mica_ficam_como_hoje(qapp, monkeypatch):
    native = Native(monkeypatch)
    panel = make(qapp, Finder(Material("default", (0, 0, 0, 0)), Material("mica", (0, 0, 0, 0))))
    panel.show()
    panel.hide()
    panel.show()
    assert native.calls == [("backdrop", False), ("backdrop", False)]
    assert corner_pixel(panel).alpha() <= 2
    panel.close()


def test_trocar_de_visual_com_o_painel_aberto_reaplica(qapp, monkeypatch):
    native = Native(monkeypatch)
    panel = make(qapp, Finder(BLUR))
    panel.show()
    panel.set_visual(VISUAL_CLASSICO)
    assert native.calls == [("accent", "blur"), ("clear",), ("backdrop", False)]
    assert corner_pixel(panel).alpha() <= 2
    panel.set_visual(VISUAL_MODERNO)
    assert native.calls[-1] == ("accent", "blur")
    panel.close()


def test_troca_de_tema_reaplica_com_o_novo_tema(qapp, monkeypatch):
    Native(monkeypatch)
    finder = Finder(BLUR)
    panel = make(qapp, finder)
    panel.show()
    panel._dark = True
    panel._on_scheme_changed()
    assert [c[0] for c in finder.calls][0] is False
    assert finder.calls[-1][0] == panel._dark
    panel.close()


def test_tray_liga_o_painel_ao_material_e_a_opcao(monkeypatch, tmp_path):
    from desk_ctrl import tray_hub as tray
    from desk_ctrl.config import Config, save_config

    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert tray.follow_translucenttb() is True  # sem config: ligada
    save_config(Config(follow_translucenttb=False))
    assert tray.follow_translucenttb() is False
    from desk_ctrl.screen_windows import panel_material

    assert tray.panel_material is panel_material


GLASS = Material("acrylic", (60, 60, 60, 102), (46, 46, 46, 207))


def _rgba(values) -> str:
    return "rgba({},{},{},{})".format(*values)


def test_vidro_poe_a_superficie_em_cartoes_abas_e_avisos(qapp, monkeypatch, tmp_path):
    # Nenhum texto fica direto sobre o vidro: cartões, abas, estado vazio, aviso de erro e o
    # cartão do histórico usam a superfície do material, que carrega o contraste.
    from datetime import datetime

    from desk_ctrl.battery import Device
    from desk_ctrl.history import HistoryStore
    from desk_ctrl.monitor import DeviceStatus

    Native(monkeypatch)
    finder = Finder(GLASS, None)
    panel = FlyoutPanel(
        visual=VISUAL_MODERNO, material_finder=finder, history=HistoryStore(tmp_path / "h.csv")
    )
    panel._dark = True
    panel.show()
    surface = QColor(*GLASS.surface)
    assert panel._surface == surface
    assert _rgba(GLASS.surface) in panel._tabs.styleSheet()  # fundo do controle de abas
    assert _rgba(GLASS.surface) in panel._empty.styleSheet()
    panel.set_statuses([DeviceStatus(Device("a", "Teclado", 50), datetime(2026, 12, 5))])
    panel.set_error("x")
    assert _rgba(GLASS.surface) in panel._notice.styleSheet()
    card = next(iter(panel._cards.values()))
    assert card._card_color == surface
    panel._set_tab("history")
    assert panel._history_view._theme.card == surface
    panel._set_tab("devices")
    panel.hide()
    panel.show()  # sem TranslucentTB: volta o cartão do tema
    theme_card = theme_colors(True, VISUAL_MODERNO).card
    assert panel._surface is None
    assert card._card_color == theme_card
    assert _rgba(GLASS.surface) not in panel._tabs.styleSheet()
    panel.close()


@pytest.mark.parametrize("dark", [True, False])
def test_vidro_tem_brilho_no_topo_e_borda(qapp, monkeypatch, dark):
    Native(monkeypatch)
    panel = make(qapp, Finder(GLASS))
    panel._dark = dark
    panel.show()
    image = panel.grab().toImage()
    x = image.width() // 2
    top, edge, bottom = (image.pixelColor(x, y) for y in (2, 0, image.height() - 2))
    assert bottom.getRgb() == pytest.approx(GLASS.tint, abs=2)  # embaixo, só a tinta
    assert top.red() > bottom.red() and top.alpha() > bottom.alpha()  # brilho leve no topo
    if dark:
        assert edge.red() > top.red() + 10  # borda clara de 1 px
    else:
        assert edge.red() < top.red() - 10  # borda escura de 1 px (a do tema claro)
    panel.close()


def test_opaco_e_mica_nao_ganham_borda_nem_brilho(qapp, monkeypatch):
    Native(monkeypatch)
    panel = make(qapp, Finder(OPAQUE))
    panel.show()
    image = panel.grab().toImage()
    x = image.width() // 2
    assert image.pixelColor(x, 0).getRgb() == image.pixelColor(x, image.height() - 2).getRgb()
    panel.close()


def _over(image, rgb: tuple[int, int, int]):
    """A captura do painel (com alfa) sobre um fundo opaco, como a tela mostra."""
    from PySide6.QtGui import QImage, QPainter

    out = QImage(image.size(), QImage.Format.Format_RGB32)
    out.fill(QColor(*rgb))
    painter = QPainter(out)
    painter.drawImage(0, 0, image)
    painter.end()
    return out


def _luma_at(image, panel, widget, x: int, y: int) -> float:
    from PySide6.QtCore import QPoint

    point = widget.mapTo(panel, QPoint(x, y))
    c = image.pixelColor(point.x(), point.y())
    return 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()


@pytest.mark.parametrize("fundo", [(255, 255, 255), (31, 26, 36)])
def test_tema_claro_com_vidro_mostra_qual_aba_esta_escolhida(qapp, monkeypatch, tmp_path, fundo):
    # Tema claro com vidro: a pastilha das abas não pode ter a cor da aba escolhida (as duas
    # brancas), senão não se vê qual está escolhida, nas abas e nos botões de período.
    from desk_ctrl.history import HistoryStore
    from desk_ctrl.material import material_for
    from desk_ctrl.translucenttb import Appearance

    theme = theme_colors(False, VISUAL_MODERNO)
    text = (theme.text.red(), theme.text.green(), theme.text.blue())
    sub = (theme.subtext.red(), theme.subtext.green(), theme.subtext.blue())
    glass = material_for(Appearance("blur", (0, 0, 0, 0)), False, text, sub)
    Native(monkeypatch)
    panel = FlyoutPanel(
        visual=VISUAL_MODERNO,
        material_finder=Finder(glass),
        history=HistoryStore(tmp_path / "h.csv"),
    )
    panel._dark = False
    panel.show()
    assert panel._surface is not None  # é o caso do vidro
    image = _over(panel.grab().toImage(), fundo)
    on, off = panel._tab_buttons["devices"], panel._tab_buttons["history"]
    tabs_gap = _luma_at(image, panel, on, 6, 4) - _luma_at(image, panel, off, 6, 4)
    panel._set_tab("history")
    segments = panel._history_view.segments
    checked = next(b for b in segments.buttons.values() if b.isChecked())
    other = next(b for b in segments.buttons.values() if not b.isChecked())
    image = _over(panel.grab().toImage(), fundo)
    range_gap = _luma_at(image, panel, checked, 6, 4) - _luma_at(image, panel, other, 6, 4)
    panel.close()
    assert tabs_gap >= 10, tabs_gap  # aba escolhida mais clara que a pastilha
    assert range_gap >= 10, range_gap


NOTICE_GLASS = Material("acrylic", (60, 60, 60, 102), (54, 54, 54, 134), (45, 45, 45, 231))


def test_aviso_de_erro_usa_a_superficie_do_aviso(qapp, monkeypatch, tmp_path):
    # O vermelho do aviso de erro (e do estado vazio com erro) é texto normal de 13 px: fica
    # sobre a superfície do aviso, mais firme que a dos cartões, que continuam leves.
    from datetime import datetime

    from desk_ctrl.battery import Device
    from desk_ctrl.history import HistoryStore
    from desk_ctrl.monitor import DeviceStatus

    Native(monkeypatch)
    panel = FlyoutPanel(
        visual=VISUAL_MODERNO,
        material_finder=Finder(NOTICE_GLASS, None),
        history=HistoryStore(tmp_path / "h.csv"),
    )
    panel._dark = True
    panel.show()
    surface, notice = _rgba(NOTICE_GLASS.surface), _rgba(NOTICE_GLASS.notice)
    assert surface in panel._empty.styleSheet()  # sem erro: o texto fraco, sobre a superfície
    panel.set_error("x")  # sem cartões: o erro vai no estado vazio, em vermelho
    assert notice in panel._empty.styleSheet()
    panel.set_statuses([DeviceStatus(Device("a", "Teclado", 50), datetime(2026, 12, 5))])
    panel.set_error("x")
    assert notice in panel._notice.styleSheet()
    card = next(iter(panel._cards.values()))
    assert card._card_color == QColor(*NOTICE_GLASS.surface)  # os cartões não encorpam
    panel.hide()
    panel.show()  # sem TranslucentTB: o aviso volta ao cartão do tema
    assert notice not in panel._notice.styleSheet()
    panel.close()


# Duas aberturas com a mesma superfície dos cartões e avisos diferentes: no escuro, o fundo
# medido indo de cinza 0 para cinza 40 dá exatamente isso.
NOTICE_LIGHT = Material("acrylic", (60, 60, 60, 102), (255, 255, 255, 13), (146, 146, 146, 25))
NOTICE_FIRM = Material("acrylic", (60, 60, 60, 102), (255, 255, 255, 13), (47, 47, 47, 195))


def test_so_o_aviso_muda_entre_aberturas_e_ele_e_restilizado(qapp, monkeypatch, tmp_path):
    from datetime import datetime

    from desk_ctrl.battery import Device
    from desk_ctrl.history import HistoryStore
    from desk_ctrl.monitor import DeviceStatus

    Native(monkeypatch)
    panel = FlyoutPanel(
        visual=VISUAL_MODERNO,
        material_finder=Finder(NOTICE_LIGHT, NOTICE_FIRM),
        history=HistoryStore(tmp_path / "h.csv"),
    )
    panel._dark = True
    panel.set_error("x")
    panel.show()
    assert _rgba(NOTICE_LIGHT.notice) in panel._empty.styleSheet()
    panel.hide()
    panel.show()  # mesma superfície, aviso mais firme: o estado vazio com erro acompanha
    assert _rgba(NOTICE_FIRM.notice) in panel._empty.styleSheet()
    panel.set_statuses([DeviceStatus(Device("a", "Teclado", 50), datetime(2026, 12, 5))])
    panel.set_error("x")
    assert _rgba(NOTICE_FIRM.notice) in panel._notice.styleSheet()
    panel.close()


@pytest.mark.parametrize("dark", [True, False])
@pytest.mark.parametrize("fundo", [(31, 26, 36), (128, 128, 128), (255, 255, 255)])
def test_pastilha_de_periodo_se_ve_dentro_do_cartao_do_historico(
    qapp, monkeypatch, tmp_path, dark, fundo
):
    # No Histórico a pastilha do seletor de período fica dentro do cartão, que sobre o vidro é a
    # superfície. Com a pastilha igual à superfície (o que valia no escuro), ela sumia no cartão
    # (superfície sobre superfície: 3 níveis no papel de parede escuro). Nas abas do painel, sobre
    # o vidro, a aba escolhida continua distinta da pastilha.
    from PySide6.QtCore import QPoint

    from desk_ctrl.history import HistoryStore
    from desk_ctrl.material import backdrop_from_blocks, material_for
    from desk_ctrl.translucenttb import Appearance

    theme = theme_colors(dark, VISUAL_MODERNO)
    text = (theme.text.red(), theme.text.green(), theme.text.blue())
    sub = (theme.subtext.red(), theme.subtext.green(), theme.subtext.blue())
    measured = backdrop_from_blocks([fundo])
    glass = material_for(Appearance("blur", (0, 0, 0, 0)), dark, text, sub, measured)
    Native(monkeypatch)
    panel = FlyoutPanel(
        visual=VISUAL_MODERNO,
        material_finder=Finder(glass),
        history=HistoryStore(tmp_path / "h.csv"),
    )
    panel._dark = dark
    panel.show()
    assert panel._surface is not None  # é o caso do vidro
    image = _over(panel.grab().toImage(), fundo)
    on, off = panel._tab_buttons["devices"], panel._tab_buttons["history"]
    tabs_gap = _luma_at(image, panel, on, 6, 4) - _luma_at(image, panel, off, 6, 4)
    panel._set_tab("history")
    image = _over(panel.grab().toImage(), fundo)
    view, segments = panel._history_view, panel._history_view.segments
    other = next(b for b in segments.buttons.values() if not b.isChecked())
    pill = _luma_at(image, panel, other, 6, 4)  # botão sem fundo: aparece a pastilha
    row = segments.mapTo(view, QPoint(0, segments.height() // 2)).y()
    card = _luma_at(image, panel, view, view.width() - 8, row)  # à direita da pastilha
    panel.close()
    assert abs(pill - card) >= 10, (pill, card)
    assert abs(tabs_gap) >= 10, tabs_gap
