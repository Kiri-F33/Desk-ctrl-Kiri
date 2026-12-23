"""Animações por bloco e modo lite: passam por todas as opções com as telas de verdade."""

from __future__ import annotations

import sys
from dataclasses import replace
from datetime import datetime

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, Qt, qInstallMessageHandler
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QStyle, QWidget

from desk_ctrl import motion
from desk_ctrl.ajazz_effects import KeyboardChoice
from desk_ctrl.battery import Device
from desk_ctrl.battery_common import BatteryReading
from desk_ctrl.config import Config, from_dict
from desk_ctrl.display_settings import DisplaySettings
from desk_ctrl.hub_settings import HubSettingsWindow
from desk_ctrl.monitor import DeviceStatus
from desk_ctrl.monitors_ddcci import MonitorInfo
from desk_ctrl.motion_blocks import BLOCKS, NONE, choices_for, default_for
from desk_ctrl.motion_demo import MotionDemo
from desk_ctrl.overlay import LevelOverlay
from desk_ctrl.settings_rows import Expander, Switch
from desk_ctrl.taskbar import Rect, TaskbarInfo
from desk_ctrl.taskbar_widget import TaskbarWidget
from desk_ctrl.tray import AppState
from desk_ctrl.ui_classic import ClassicFlyout
from desk_ctrl.ui_qt import DeskCtrlFlyout, WheelSlider

EVERY = [(block, key) for block in BLOCKS for key, _ in choices_for(block)]
DONE_MS = 900  # mais que a animação mais longa, com os atrasos


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def ligadas(qapp, monkeypatch, _sem_animacoes):
    """Liga as animações e reprova qualquer aviso de pintura do Qt."""
    monkeypatch.setattr(motion, "allowed", True)
    warnings: list[str] = []
    old = qInstallMessageHandler(lambda _kind, _context, text: warnings.append(text))
    yield
    qInstallMessageHandler(old)
    assert not [w for w in warnings if "QPainter" in w or "QWidgetEffect" in w]


def monitor(number, name, brightness=50):
    return MonitorInfo(f"D{number}", name, number == 1, brightness, 0, 100, f"id{number}", sdr=None)


def battery(key, state="battery", percent=50):
    return BatteryReading(key, key, percent, state, True, "mouse")


STATE = AppState(
    monitors=(monitor(1, "LG", 30), monitor(2, "DELL", 70)),
    batteries=(battery("a"), battery("b", "charging")),
    rgb_available=True,
)


@pytest.fixture
def panel(qapp):
    sent = []
    flyout = DeskCtrlFlyout(sent.append)
    flyout.sent = sent
    flyout.apply_state(STATE)
    flyout.place(flyout.geometry().adjusted(0, 0, 0, 200))
    yield flyout
    motion.allowed = False
    flyout.hide()
    flyout.deleteLater()


def effects(widget: QWidget) -> list[QWidget]:
    return [w for w in (widget, *widget.findChildren(QWidget)) if w.graphicsEffect() is not None]


def press(widget):
    spot = QPointF(5, 5)
    left = Qt.MouseButton.LeftButton
    for kind, held in (
        (QEvent.Type.MouseButtonPress, left),
        (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton),
    ):
        event = QMouseEvent(
            kind, spot, widget.mapToGlobal(spot), left, held, Qt.KeyboardModifier.NoModifier
        )
        QApplication.sendEvent(widget, event)


# -- escolhas --


def test_padrao_lite_e_nenhuma():
    assert motion.style("panel") == "slide"
    motion.configure(False, {"panel": "fade", "buttons": NONE})
    assert motion.style("panel") == "fade" and motion.style("buttons") == ""
    motion.configure(True, {"panel": "fade"})
    assert not any(motion.style(block) for block in BLOCKS)


def test_config_guarda_so_animacao_que_existe_e_difere_do_padrao():
    raw = {"panel": "fade", "buttons": "press", "theme": "x", "nada": "fade", "pages": ["up"]}
    assert from_dict({"motions": raw}).motions == {"panel": "fade"}
    assert from_dict({"motions": "fade"}).motions == {}


def test_toda_opcao_tem_rotulo_diferente_e_um_padrao():
    for block in BLOCKS:
        labels = [label for _, label in choices_for(block)]
        assert len(set(labels)) == len(labels) >= 3
        assert "(padrão)" in labels[0] and labels[-1] == "Nenhuma"


# -- painel --


@pytest.mark.parametrize(("block", "style"), EVERY)
def test_painel_passa_por_toda_opcao_e_termina_limpo(panel, monkeypatch, block, style):
    for name in ("ENTER_MS", "SWAP_MS", "GLIDE_MS", "MERGE_MS"):
        monkeypatch.setattr(motion, name, 60)
    monkeypatch.setattr(motion, "STAGGER_MS", 5)
    motion.configure(False, {block: style})
    home = panel._home
    panel.show_tab("batteries" if block in ("batteries", "charging") else "monitors")
    panel.open_panel()
    QTest.qWait(40)
    panel.grab()
    panel.apply_theme(not panel._dark)
    panel.link.setChecked(True)
    QTest.qWait(40)
    panel.grab()
    QTest.qWait(250)
    assert not effects(panel)
    assert panel.windowOpacity() == 1.0 and panel.geometry() == home
    panel.hide()
    assert not panel.isVisible()  # a janela fecha na hora; quem some aos poucos é a foto
    assert (panel._ghost is not None) == bool(motion.style("panel"))
    QTest.qWait(250)
    assert panel._ghost is None or not panel._ghost.isVisible()


def test_desligar_a_carga_com_o_painel_aberto_para_o_relogio(panel):
    panel.open_panel()
    assert panel._charge_timer.isActive()
    motion.configure(False, {"charging": NONE})
    QTest.qWait(100)
    assert not panel._charge_timer.isActive()
    motion.configure(False, {})
    panel.apply_state(STATE)
    assert panel._charge_timer.isActive()


def test_modo_lite_nao_cria_efeito_nem_relogio(panel):
    motion.configure(True, {})
    panel.open_panel()
    panel.apply_theme(not panel._dark)
    panel.link.setChecked(True)
    press(panel._refresh_btn)
    assert not effects(panel) and not panel._charge_timer.isActive()
    assert panel.windowOpacity() == 1.0 and panel.geometry() == panel._home
    panel.hide()
    assert panel._ghost is None


def test_fechar_no_meio_da_entrada_deixa_o_painel_pronto_para_abrir(panel):
    panel.open_panel()
    assert panel.windowOpacity() < 1.0
    panel.hide()
    assert panel.windowOpacity() == 1.0 and panel.geometry() == panel._home


def test_painel_muda_de_lugar_durante_a_entrada_e_para_no_lugar_novo(panel):
    panel.open_panel()
    target = panel._home.translated(-30, -40)
    panel.place(target)
    QTest.qWait(DONE_MS)
    assert panel.geometry() == target


def test_controle_que_desliza_ja_vale_o_final_e_nao_manda_nada(panel):
    panel.show_tab("monitors")
    panel.open_panel()
    QTest.qWait(DONE_MS)
    panel.sent.clear()
    slider, percent = panel._sliders["D1"]
    panel.apply_state(replace(STATE, monitors=(monitor(1, "LG", 90), STATE.monitors[1])))
    assert slider.value() == 90 and percent.text() == "90%"
    assert slider._shown == 30
    QTest.qWait(80)
    assert 30 < slider._shown < 90
    QTest.qWait(DONE_MS)
    assert slider._shown is None and not panel.sent


def test_arrastar_durante_o_deslize_manda_o_valor_do_mouse(panel):
    panel.show_tab("monitors")
    panel.open_panel()
    slider = panel._sliders["D1"][0]
    slider.glide(90)
    assert slider._shown is not None
    slider.setValue(40)
    assert slider._run is None and panel.sent[-1].value == 40  # o deslize para


def test_so_o_aparelho_novo_entra_animado(panel):
    panel.open_panel()
    QTest.qWait(DONE_MS)
    new = replace(STATE, batteries=(battery("a", percent=49), battery("b"), battery("c")))
    panel.apply_state(new)
    assert [pill.reading.key for pill in effects(panel)] == ["c"]


def test_clique_no_botao_anima_e_continua_funcionando(panel):
    panel.open_panel()
    QTest.qWait(DONE_MS)
    press(panel._refresh_btn)
    assert effects(panel) == [panel._refresh_btn]
    assert {a.kind for a in panel.sent} >= {"refresh_batteries", "refresh_monitors"}


def test_primeira_abertura_ja_nasce_no_tamanho_final(qapp):
    flyout = DeskCtrlFlyout(lambda action: None)
    flyout.apply_state(AppState(finding_monitors=True))
    qapp.processEvents()
    flyout.apply_state(STATE)
    before = flyout.fitted_size()
    flyout.place(QRect(QPoint(0, 0), before))
    flyout.open_panel()
    QTest.qWait(50)
    assert flyout.fitted_size() == before
    motion.allowed = False
    flyout.hide()


# -- barra de tarefas --


@pytest.mark.parametrize("style", ["fade", "roll", NONE])
def test_widget_da_barra_anima_so_o_que_mudou(qapp, style):
    motion.configure(False, {"widget": style})
    info = TaskbarInfo(Rect(0, 1040, 1920, 1080), Rect(1700, 1040, 1920, 1080),
                       Rect(0, 0, 1920, 1080), 1.0, 1)  # fmt: skip
    widget = TaskbarWidget(lambda: info, lambda: False, lambda *_: True, redraw=lambda _: True)

    def show(*levels):
        now = datetime.now()
        widget.set_statuses(
            [DeviceStatus(Device(f"d{i}", "x", level), now, False) for i, level in levels]
        )

    show((1, 80))
    widget.set_enabled(True)
    show((1, 79), (2, 50))
    assert widget._old_texts == ({} if style == NONE else {"d1": "80%", "d2": ""})
    QTest.qWait(60)
    widget.grab()
    QTest.qWait(400)
    assert widget._change == 1.0 and not widget._old_texts and widget._change_run is None
    show((1, 79), (2, 50))
    assert widget._change_run is None
    widget.set_enabled(False)


# -- aviso --


@pytest.mark.parametrize("style", ["up", "fade", NONE])
def test_aviso_entra_e_sai(qapp, style):
    motion.configure(False, {"overlay": style})
    overlay = LevelOverlay()
    overlay._timer.setInterval(300)
    overlay.show_level("Brilho", 40)
    assert (overlay.windowOpacity() < 1) == (style != NONE)
    QTest.qWait(260)
    assert overlay.windowOpacity() == 1.0
    place = overlay.pos()
    overlay.show_level("Brilho", 45)
    overlay._leave()
    QTest.qWait(40)
    if style != NONE:
        overlay.show_level("Brilho", 50)  # mudou de novo enquanto saía
        assert overlay.isVisible() and overlay.windowOpacity() == 1.0 and overlay.pos() == place
        QTest.qWait(700)
    assert not overlay.isVisible()


# -- Configurações --


@pytest.mark.parametrize("style", ["unfold", "fade", NONE])
def test_grupo_abre_e_fecha_no_tamanho_certo(qapp, style):
    motion.configure(False, {"groups": style})
    group = Expander("Título", "Explicação")
    for i in range(3):
        group.add(f"Opção {i}", "Uma explicação comprida que quebra de linha. " * 3)
    group.setFixedWidth(420)
    group.show()
    QTest.qWait(20)
    closed = group.sizeHint().height()
    group.arrow.setChecked(True)
    QTest.qWait(60)
    group.grab()
    QTest.qWait(400)
    open_height = group.heightForWidth(420)
    assert open_height > closed + 100 and group._rows.part == 1.0
    group.arrow.setChecked(False)
    group.arrow.setChecked(True)  # mudou de ideia no meio
    group.arrow.setChecked(False)
    QTest.qWait(400)
    assert not group.body.isVisible() and group._rows.part == 1.0
    group.arrow.setChecked(True)
    QTest.qWait(400)
    assert group.heightForWidth(420) == open_height


def settings(config, saved=None):
    return HubSettingsWindow(
        config, DisplaySettings(), False, save=(saved or []).append, save_display=lambda *_: None,
        apply_autostart=lambda *_: None,
    )  # fmt: skip


@pytest.mark.parametrize("style", ["up", "side", "fade", NONE])
def test_troca_de_pagina(qapp, style):
    motion.configure(False, {"pages": style})
    window = settings(Config())
    window.show()
    for row in (1, 2, 0):
        window.nav.setCurrentRow(row)
        assert window.stack.currentIndex() == row
        QTest.qWait(50)
        window.grab()
    QTest.qWait(400)
    assert not effects(window)
    window.close()


def test_pagina_de_animacoes_grava_escolhas_e_lite(qapp):
    saved = []
    window = HubSettingsWindow(
        Config(), DisplaySettings(), False, save=saved.append, save_display=lambda *_: None,
        apply_autostart=lambda *_: None,
    )  # fmt: skip
    assert set(window.motions) == set(BLOCKS)
    box = window.motions["panel"]
    box.setCurrentIndex(box.findData("cascade"))
    window.lite.setChecked(True)
    window.apply_now()
    assert saved[-1].motions == {"panel": "cascade"} and saved[-1].lite_mode
    assert not box.isEnabled()
    window.lite.setChecked(False)
    assert box.isEnabled() and box.currentData() == "cascade"  # a escolha não se perde
    window.close()


@pytest.mark.parametrize("style", ["glide", "spring", NONE])
def test_chave(qapp, style):
    motion.configure(False, {"switches": style})
    switch = Switch(False)
    switch.show()
    switch.setChecked(True)
    assert (switch._place < 1.0) == (style != NONE)
    QTest.qWait(400)
    assert switch._place == 1.0


@pytest.mark.parametrize(("block", "style"), EVERY)
def test_amostra_desenha_e_para(qapp, block, style):
    demo = MotionDemo(block, default_for(block))
    demo.show()
    demo.show_style(style)
    assert (demo._run is not None) == (style != NONE)
    for t in (0.0, 0.3, 0.7, 1.0):
        demo._step(t)
        demo.grab()
    motion.halt(demo._run)


def test_widget_apagado_no_meio_da_animacao_nao_quebra(qapp):
    host = QWidget()
    button, slider = QPushButton("x", host), WheelSlider(Qt.Orientation.Horizontal, host)
    host.show()
    motion.enter(button, "up")
    slider.glide(80)
    button.deleteLater()
    slider.deleteLater()
    QTest.qWait(400)
    host.close()


# -- bolinha dos controles --


def drag(widget, xs):
    left = Qt.MouseButton.LeftButton
    y = widget.height() / 2
    events = [(QEvent.Type.MouseButtonPress, xs[0], left)]
    events += [(QEvent.Type.MouseMove, x, left) for x in xs[1:]]
    for kind, x, held in events:
        spot = QPointF(x, y)
        QApplication.sendEvent(
            widget, QMouseEvent(kind, spot, widget.mapToGlobal(spot), left, held,
                                Qt.KeyboardModifier.NoModifier))  # fmt: skip
        QTest.qWait(16)


def release(widget):
    spot = QPointF(widget.width() - 5, widget.height() / 2)
    QApplication.sendEvent(
        widget, QMouseEvent(QEvent.Type.MouseButtonRelease, spot, widget.mapToGlobal(spot),
                            Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier))  # fmt: skip


@pytest.mark.parametrize("style", ["soft", "grow", NONE])
def test_bolinha_cresce_segue_com_atraso_e_volta(panel, style):
    motion.configure(False, {"knobs": style})
    panel.open_panel()
    QTest.qWait(300)
    for tab, widget in (("monitors", panel._sliders["D1"][0]), ("lights", panel.case.color_bar)):
        panel.show_tab(tab)
        QTest.qWait(30)
        knob = widget._knob
        if widget is panel.case.color_bar:
            xs = [widget.width() * 0.3 + 12 * i for i in range(12)]
        else:
            start = QStyle.sliderPositionFromValue(
                widget.minimum(), widget.maximum(), widget.value(), widget.width()
            )
            xs = [start - 12 * i for i in range(12)]  # fmt: skip
        drag(widget, xs)
        assert knob.scale > 1.1 if style != NONE else knob.scale == 1.0
        assert (widget._shown is not None) == (style == "soft")  # o desenho vem atrás
        release(widget)
        QTest.qWait(500)
        assert widget._shown is None and knob.scale == 1.0 and not knob._timer.isActive()


def test_seguir_chega_e_para():
    shown, steps = 0.0, 0
    while shown is not None:
        shown, steps = motion.follow(shown, 100.0, 0.016), steps + 1
    assert 3 < steps < 40


def test_gota_liga_a_bolinha_na_linha():
    esquerda = motion.knob_shape(QPointF(50, 10), 6, 2).boundingRect()
    assert esquerda.left() < 50 - 6 - 2 and esquerda.right() <= 56.5
    dos_dois = motion.knob_shape(QPointF(50, 10), 6, 2, left=True, right=True).boundingRect()
    assert dos_dois.left() < 42 and dos_dois.right() > 58


def test_transformar_termina_igual_ao_texto_novo():
    def ink(draw) -> tuple[int, int]:
        image = QImage(200, 40, QImage.Format.Format_ARGB32)
        image.fill(0)
        with QPainter(image) as painter:
            painter.setPen(QColor("white"))
            draw(painter)
        xs = [x for x in range(200) for y in range(40) if image.pixelColor(x, y).alpha() > 60]
        return min(xs), max(xs)

    area = QRectF(0, 0, 200, 40)
    text = area.adjusted(10, 0, 0, 0)
    for old, new in (("80%", "79%"), ("100%", "99%"), ("5%", "6%")):
        plain = ink(lambda p, n=new: p.drawText(text, Qt.AlignmentFlag.AlignVCenter, n))
        done = ink(lambda p, o=old, n=new: motion.paint_morph(p, 10, area, o, n, 1.0))
        start = ink(lambda p, o=old, n=new: motion.paint_morph(p, 10, area, o, n, 0.0))
        before = ink(lambda p, o=old: p.drawText(text, Qt.AlignmentFlag.AlignVCenter, o))
        assert abs(done[0] - plain[0]) <= 2 and abs(done[1] - plain[1]) <= 2
        assert abs(start[0] - before[0]) <= 2 and abs(start[1] - before[1]) <= 2


def test_juntar_monitores_termina_na_pagina_certa(panel, monkeypatch):
    errors = []  # erro dentro de um sinal ou da pintura o Qt só imprime
    monkeypatch.setattr(sys, "excepthook", lambda *info: errors.append(info[1]))
    motion.configure(False, {"monitors": "merge"})
    panel.show_tab("monitors")
    panel.open_panel()
    QTest.qWait(300)
    for on in (True, False):
        panel.link.setChecked(on)
        assert effects(panel)  # a junção está rodando
        for _ in range(6):
            QTest.qWait(30)
            panel.grab()  # pinta no meio do caminho
        QTest.qWait(450)
        assert panel._monitor_pages.currentIndex() == int(on) and not effects(panel)
    assert not errors


# -- barras de opções do painel --


def bars(panel):
    """Toda barra de opções à vista, com a aba Luzes aberta no teclado."""
    wave = KeyboardChoice(mode="wave", effect="wave")
    panel.apply_state(replace(STATE, kb_link="cable", keyboard=wave))
    panel.show_tab("lights")
    panel.show_light("keyboard")
    panel.show()
    QApplication.processEvents()
    keyboard = panel.keyboard
    found = [panel._tab_bar, panel._light_bar, keyboard.level_bar, keyboard.speed_bar,
             keyboard.way_bar]  # fmt: skip
    assert all(bar.isVisible() for bar in found)
    for bar in found:
        bar.settle()
    return found


def marked(bar):
    return [key for key, button in bar.buttons.items() if button.property("selected")]


def other_end(bar):
    """A opção mais longe da escolhida."""
    keys = list(bar.buttons)
    return keys[0] if bar.chosen == keys[-1] else keys[-1]


def test_a_marca_desliza_igual_em_toda_barra(panel):
    for bar in bars(panel):
        came, key = bar.buttons[bar.chosen].geometry(), other_end(bar)
        goal = bar.buttons[key].geometry()
        bar.select(key)
        assert bar.chosen == key  # o valor não espera o desenho
        assert bar._mark.isVisible() and bar._mark.geometry() == came
        bar._run.pause()
        bar._run.setCurrentTime(bar._run.duration() // 4)
        x = bar._mark.x()
        assert min(came.x(), goal.x()) < x < max(came.x(), goal.x())
        for option, copy in bar._inside.items():  # as letras da marca ficam em cima das da barra
            assert copy.geometry().translated(bar._mark.pos()) == bar.buttons[option].geometry()
            assert copy.text() == bar.buttons[option].text()
        bar._run.setCurrentTime(bar._run.duration())
        assert bar._mark.geometry() == goal
        bar.settle()
        assert not bar._mark.isVisible() and marked(bar) == [key]
        assert not any(button.property("moving") for button in bar.buttons.values())


def test_a_marca_elastica_nao_sai_da_barra(panel):
    motion.configure(False, {"switches": "spring"})
    for bar in bars(panel):
        bar.select(other_end(bar))
        bar._run.pause()
        for tenth in range(11):
            bar._run.setCurrentTime(bar._run.duration() * tenth // 10)
            assert bar.rect().adjusted(2, 2, -2, -2).contains(bar._mark.geometry())
        bar.settle()


def test_trocar_no_meio_continua_de_onde_a_marca_esta(panel):
    bar = bars(panel)[3]
    bar.select(5)
    bar._run.pause()
    bar._run.setCurrentTime(bar._run.duration() // 3)
    halfway = bar._mark.geometry()
    bar.select(1)
    assert bar._mark.geometry() == halfway and bar.chosen == 1
    bar.select(1)  # o mesmo estado chegando de novo não recomeça nada
    assert bar._run is not None
    QTest.qWait(DONE_MS)
    assert bar._run is None and marked(bar) == [1]


@pytest.mark.parametrize(("lite", "motions"), [(True, {}), (False, {"switches": NONE})])
def test_sem_animacao_a_marca_pula(panel, lite, motions):
    motion.configure(lite, motions)
    for bar in bars(panel):
        key = other_end(bar)
        bar.select(key)
        assert bar._run is None and not bar._mark.isVisible() and marked(bar) == [key]


def test_a_marca_vale_tambem_no_painel_classico(qapp):
    flyout = ClassicFlyout(lambda action: None)
    flyout.apply_state(STATE)
    flyout.show()
    qapp.processEvents()
    bar = flyout.case.level_bar
    bar.settle()
    bar.select(other_end(bar))
    assert bar._mark.isVisible()
    bar.settle()
    motion.allowed = False
    flyout.hide()
    flyout.deleteLater()


# -- altura do painel ao trocar de aba --


def taller(panel, by=160):
    """O mesmo lugar com o topo mais alto: a barra de tarefas fica embaixo."""
    return panel._home.adjusted(0, -by, 0, 0)


def test_a_altura_muda_aos_poucos_sem_mexer_no_conteudo(panel):
    bars(panel)
    panel.place(QRect(QPoint(100, 100), panel.fitted_size()))
    panel._grown()
    before, goal = panel.geometry(), taller(panel)
    inside = [bar.mapTo(panel, QPoint()) for bar in (panel._tab_bar, panel.keyboard.way_bar)]
    for target in (goal, before):  # cresce e encolhe
        start = panel.geometry()
        panel.place(target)
        assert panel.geometry() == start and panel._home == target
        panel._growing.pause()
        panel._growing.setCurrentTime(panel._growing.duration() // 4)
        now = panel.geometry()
        assert min(start.top(), target.top()) < now.top() < max(start.top(), target.top())
        assert now.bottom() == target.bottom()  # a borda junto da barra não treme
        assert inside == [
            bar.mapTo(panel, QPoint()) for bar in (panel._tab_bar, panel.keyboard.way_bar)
        ]
        panel.place(target)  # o mesmo lugar pedido de novo não recomeça nada
        assert panel.geometry() == now
        panel._growing.setCurrentTime(panel._growing.duration())
        panel._grown()
        assert panel.geometry() == target


def test_conteudo_maior_que_a_janela_e_cortado_e_nao_espremido(panel):
    bars(panel)
    full = panel.fitted_size()
    panel.resize(full)
    QApplication.processEvents()
    places = [w.geometry() for w in (panel._tab_bar, panel.keyboard.view, panel.keyboard.way_bar)]
    panel.resize(full.width(), full.height() - 150)
    QApplication.processEvents()
    assert places == [
        w.geometry() for w in (panel._tab_bar, panel.keyboard.view, panel.keyboard.way_bar)
    ]


@pytest.mark.parametrize(("lite", "motions"), [(True, {}), (False, {"switches": NONE})])
def test_sem_animacao_a_altura_pula(panel, lite, motions):
    motion.configure(lite, motions)
    bars(panel)
    goal = taller(panel)
    panel.place(goal)
    assert panel.geometry() == goal and panel._growing is None


def test_fechar_no_meio_da_mudanca_de_altura_deixa_o_painel_no_lugar(panel):
    bars(panel)
    goal = taller(panel)
    panel.place(goal)
    assert panel.geometry() != goal
    panel.hide()
    assert panel._growing is None and panel.geometry() == goal
