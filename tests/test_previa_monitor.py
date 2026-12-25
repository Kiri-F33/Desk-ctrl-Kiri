"""Escolha do monitor do Ambilight com prévia: os cartões, a parte destacada e a faixa de cores.

Nenhum teste lê a tela de verdade: a lista de monitores e as imagens entram por parâmetro.
"""

from __future__ import annotations

import builtins
import json
import socket
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QRect, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QImage, QPainter, QPalette, QPixmap, QScreen
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from desk_ctrl import altsnap, monitor_preview, motion, screens
from desk_ctrl.config import Config
from desk_ctrl.display_settings import DisplaySettings
from desk_ctrl.hub_settings import HubSettingsWindow
from desk_ctrl.monitor_preview import MonitorCard, MonitorPicker
from desk_ctrl.rgb_live import (
    AMBILIGHT_ZONES,
    GRID_H,
    GRID_W,
    AmbilightAnalyzer,
    RgbConfigStore,
    RgbLiveConfig,
    ambilight_zone_bounds,
    keys_rgb,
)
from desk_ctrl.screens import Screen
from desk_ctrl.settings_lights import LightsPage
from desk_ctrl.settings_rows import LIVE, Card

K_LG = r"\\?\DISPLAY#GSM5CEA#1&UID1#{g}"
K_DELL = r"\\?\DISPLAY#DELF05A#1&UID2#{g}"
K_FORA = r"\\?\DISPLAY#ACR0001#1&UID9#{g}"
LG = Screen(K_LG, r"\\.\DISPLAY2", "LG ULTRAGEAR+", (0, 0, 2560, 1440), True)
DELL = Screen(K_DELL, r"\\.\DISPLAY1", "DELL SE2216H", (2560, 0, 1920, 1080), False)
ARCO_IRIS = (
    (255, 0, 0), (255, 140, 0), (255, 230, 0), (0, 200, 60),
    (0, 190, 255), (40, 60, 255), (190, 0, 255),
)  # fmt: skip


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def lisa(cor) -> QImage:
    image = QImage(320, 180, QImage.Format.Format_RGB32)
    image.fill(QColor(*cor))
    return image


def grade(cor_da_celula) -> tuple[QImage, bytes]:
    """Imagem de 320x180 em blocos de 10x10 e os mesmos 32x18 pontos em BGRA, feitos à mão."""
    image = QImage(GRID_W * 10, GRID_H * 10, QImage.Format.Format_RGB32)
    bgra = bytearray()
    with QPainter(image) as painter:
        for y in range(GRID_H):
            for x in range(GRID_W):
                r, g, b = cor_da_celula(x, y)
                painter.fillRect(x * 10, y * 10, 10, 10, QColor(r, g, b))
                bgra += bytes((b, g, r, 255))
    return image, bytes(bgra)


def faixas() -> tuple[QImage, bytes]:
    return grade(lambda x, y: ARCO_IRIS[min(6, x * 7 // GRID_W)])


def esperadas(bgra: bytes, zone: str = "full") -> tuple:
    return tuple(keys_rgb(z) for z in AmbilightAnalyzer().process(bgra, 0.0, zone).zones)


class Mundo:
    """Os monitores ligados e a imagem de cada um, trocáveis no meio do teste."""

    def __init__(self, *found: Screen, **images) -> None:
        self.found = list(found)
        self.images: dict[str, QImage] = {}
        self.grabs: list[str] = []
        self.lists = 0

    def screens(self) -> tuple[Screen, ...]:
        self.lists += 1
        return tuple(self.found)

    def grab(self, screen: Screen):
        self.grabs.append(screen.key)
        return self.images.get(screen.key)


def _picker(chosen="", zone="full", mundo=None):
    mundo = mundo or Mundo(LG, DELL)
    picker = MonitorPicker(chosen, zone, screens=mundo.screens, grab=mundo.grab)
    mudou = []
    picker.changed.connect(lambda: mudou.append(picker.chosen))
    return picker, mundo, mudou


def _page(config=None, mundo=None):
    mundo = mundo or Mundo(LG, DELL)
    aplicados = []
    page = LightsPage(
        config or RgbLiveConfig(), aplicados.append, monitors=mundo.screens, grab=mundo.grab
    )
    return page, aplicados, mundo


def _card(picker, key) -> MonitorCard:
    return next(card for card in picker.cards if card.key == key)


def _marcados(picker) -> list[str]:
    return [card.key for card in picker.cards if card.isChecked()]


def _ponto(widget, point) -> tuple[int, int, int]:
    color = widget.grab().toImage().pixelColor(point)
    return color.red(), color.green(), color.blue()


def _anel(card) -> int:
    """Quantos pontos da linha do contorno de foco (4 px para dentro da borda) têm a cor dele."""
    tinta = card.palette().color(QPalette.ColorRole.WindowText).rgb()
    image = card.grab().toImage()
    return sum(image.pixelColor(x, 4).rgb() == tinta for x in range(12, card.width() - 12))


def _ativos(widget) -> list:
    timers = [t for t in widget.findChildren(QTimer) if t.isActive()]
    running = QVariantAnimation.State.Running
    return timers + [a for a in widget.findChildren(QVariantAnimation) if a.state() == running]


# -- C9: um cartão por monitor, escolher com o mouse ou com o teclado --


def test_c9_um_cartao_por_monitor_com_nome_e_se_e_o_principal(qapp) -> None:
    picker, _, _ = _picker()
    assert [card.key for card in picker.cards] == [K_LG, K_DELL]
    lg, dell = picker.cards
    assert lg.name == "LG ULTRAGEAR+" and lg.detail == "Principal · 2560 × 1440"
    assert dell.name == "DELL SE2216H" and dell.detail == "Secundário · 1920 × 1080"
    assert "LG ULTRAGEAR+" in lg.accessibleName() and "Principal" in lg.accessibleName()
    assert "Secundário" in dell.accessibleName()
    assert lg.isCheckable() and lg.focusPolicy() & Qt.FocusPolicy.TabFocus


def test_c9_com_um_monitor_so_ha_um_cartao(qapp) -> None:
    picker, _, mudou = _picker(mundo=Mundo(LG))
    assert [card.key for card in picker.cards] == [K_LG]
    assert _marcados(picker) == [K_LG] and picker.chosen == ""
    QTest.mouseClick(picker.cards[0], Qt.MouseButton.LeftButton)
    assert picker.chosen == "" and mudou == []  # já é o que vale: clicar não regrava


def test_c9_dois_monitores_do_mesmo_modelo_tem_nomes_diferentes(qapp) -> None:
    gemeo = Screen(K_FORA, r"\\.\DISPLAY3", "LG ULTRAGEAR+", (-2560, 0, 2560, 1440), False)
    picker, _, _ = _picker(mundo=Mundo(LG, gemeo))
    assert [card.name for card in picker.cards] == ["LG ULTRAGEAR+", "LG ULTRAGEAR+ (2)"]


def test_c9_a_pagina_luzes_tem_monitor_do_ambilight_em_modos_vivos(qapp) -> None:
    page, _, _ = _page()
    vivos = page.pages[0]
    assert page.buttons[0].text() == "Modos vivos"
    cartao = next(c for c in vivos.findChildren(Card) if c.title.text() == "Monitor do Ambilight")
    assert page.monitor.parentWidget() is cartao and isinstance(page.monitor, MonitorPicker)
    assert page.monitor.accessibleName() == "Monitor do Ambilight"
    # dentro da seção Ambilight: depois do título dela e antes de "Música"
    ordem = [vivos.body.itemAt(i).widget() for i in range(vivos.body.count())]
    titulos = {w.text(): i for i, w in enumerate(ordem) if isinstance(w, QLabel)}
    assert titulos["Ambilight"] < ordem.index(cartao) < titulos["Música"]
    assert page.monitor.property(LIVE)  # não vai para o config.json


def test_c9_clicar_escolhe_marca_e_grava(qapp, tmp_path) -> None:
    store = RgbConfigStore(tmp_path / "rgb_config.json")
    mundo = Mundo(LG, DELL)
    page = LightsPage(RgbLiveConfig(), store.save, monitors=mundo.screens, grab=mundo.grab)
    picker = page.monitor
    assert _marcados(picker) == [K_LG]
    QTest.mouseClick(_card(picker, K_DELL), Qt.MouseButton.LeftButton)
    assert picker.chosen == K_DELL and _marcados(picker) == [K_DELL]
    assert page._timer.isActive() and not store.path.exists()  # o mesmo prazo dos outros ajustes
    page.flush()
    assert json.loads(store.path.read_text(encoding="utf-8"))["ambilight_monitor"] == K_DELL
    assert store.load().ambilight_monitor == K_DELL
    QTest.mouseClick(_card(picker, K_LG), Qt.MouseButton.LeftButton)
    page.flush()
    assert store.load().ambilight_monitor == K_LG and _marcados(picker) == [K_LG]


def test_c9_clicar_no_ja_escolhido_nao_desmarca_nem_avisa(qapp) -> None:
    picker, _, mudou = _picker(K_DELL)
    QTest.mouseClick(_card(picker, K_DELL), Qt.MouseButton.LeftButton)
    assert picker.chosen == K_DELL and _marcados(picker) == [K_DELL] and mudou == []


def test_c9_tab_e_espaco_escolhem_e_o_foco_aparece(qapp) -> None:
    picker, _, mudou = _picker()
    picker.resize(picker.sizeHint())
    picker.show()
    picker.activateWindow()
    lg, dell = picker.cards
    lg.setFocus(Qt.FocusReason.TabFocusReason)
    QApplication.processEvents()
    assert QApplication.focusWidget() is lg
    QTest.keyClick(lg, Qt.Key.Key_Tab)
    assert QApplication.focusWidget() is dell
    assert _anel(dell) > 60 and _anel(lg) == 0  # o contorno de foco, tracejado, só em quem tem
    assert mudou == []  # só passar o foco não escolhe
    QTest.keyClick(dell, Qt.Key.Key_Space)
    assert picker.chosen == K_DELL and _marcados(picker) == [K_DELL] and mudou == [K_DELL]
    QTest.keyClick(dell, Qt.Key.Key_Backtab)
    assert QApplication.focusWidget() is lg
    QTest.keyClick(lg, Qt.Key.Key_Return)
    assert picker.chosen == K_LG and mudou == [K_DELL, K_LG]
    picker.close()


def test_c9_foco_do_mouse_nao_desenha_o_contorno(qapp) -> None:
    picker, _, _ = _picker()
    picker.resize(picker.sizeHint())
    picker.show()
    picker.activateWindow()
    QApplication.processEvents()
    dell = _card(picker, K_DELL)
    QTest.mouseClick(dell, Qt.MouseButton.LeftButton)
    dell.setFocus(Qt.FocusReason.MouseFocusReason)
    QApplication.processEvents()
    assert dell.hasFocus() and _anel(dell) == 0
    picker.close()


def test_c9_o_cartao_mostra_a_imagem_ao_vivo_do_monitor_dele(qapp) -> None:
    picker, mundo, _ = _picker()
    mundo.images = {K_LG: lisa((200, 30, 30)), K_DELL: lisa((30, 60, 200))}
    picker.refresh()
    lg, dell = picker.cards
    assert lg.image is not None and dell.image is not None
    assert _ponto(dell, dell.thumb_rect().center()) == (30, 60, 200)
    assert _ponto(lg, lg.thumb_rect().center()) == (200, 30, 30)
    mundo.images[K_DELL] = lisa((10, 220, 90))  # a tela mudou
    picker.refresh()
    assert _ponto(dell, dell.thumb_rect().center()) == (10, 220, 90)


def test_c9_sem_imagem_o_cartao_diz_e_nao_muda_de_tamanho(qapp) -> None:
    picker, mundo, _ = _picker()
    picker.refresh()
    dell = _card(picker, K_DELL)
    antes = picker.sizeHint(), dell.size(), picker.heightForWidth(900)
    assert dell.image is None and dell.status == "Sem imagem"
    mundo.images[K_DELL] = lisa((10, 220, 90))
    picker.refresh()
    assert dell.status == ""
    assert (picker.sizeHint(), dell.size(), picker.heightForWidth(900)) == antes


def test_c9_abrir_a_pagina_marca_o_principal_sem_regravar(qapp) -> None:
    page, aplicados, _ = _page()
    assert page.monitor.chosen == "" and _marcados(page.monitor) == [K_LG]
    assert page.current() == RgbLiveConfig()
    page.show()
    QTest.qWait(30)
    page.flush()
    assert aplicados == [] and not page._timer.isActive()
    page.close()


def test_c9_mexer_em_outro_ajuste_nao_perde_o_monitor(qapp) -> None:
    page, aplicados, _ = _page(RgbLiveConfig(ambilight_monitor=K_DELL))
    assert page.monitor.chosen == K_DELL and _marcados(page.monitor) == [K_DELL]
    assert page.current().ambilight_monitor == K_DELL
    page.port.setValue(5444)
    page.zone.setCurrentIndex(page.zone.findData("left"))
    page.flush()
    assert [c.ambilight_monitor for c in aplicados] == [K_DELL]
    assert aplicados[-1].telemetry_port == 5444 and aplicados[-1].ambilight_zone == "left"


def test_c9_cartoes_do_mesmo_tamanho_e_dentro_da_caixa(qapp) -> None:
    mundo = Mundo(LG, DELL)
    mundo.images = {K_LG: lisa((200, 30, 30))}  # um com imagem, um sem, um desligado
    picker, _, _ = _picker(K_FORA, mundo=mundo)
    picker.refresh()
    assert len(picker.cards) == 3 and len({card.size().toTuple() for card in picker.cards}) == 1
    assert min(picker.cards[0].size().toTuple()) >= 24  # alvo de clique
    picker.show()
    for width in (picker.sizeHint().width(), 470, MonitorCard.SIZE.width()):
        picker.resize(width, picker.heightForWidth(width))
        QApplication.processEvents()
        for card in picker.cards:
            assert picker.rect().contains(card.geometry()), (width, card.geometry())
        assert not any(
            a.geometry().intersects(b.geometry())
            for a in picker.cards for b in picker.cards if a is not b
        )  # fmt: skip
        assert all(picker.rect().contains(rect) for rect in picker.swatch_rects())
    assert picker.heightForWidth(470) > picker.heightForWidth(picker.sizeHint().width())
    picker.close()


# -- Review Focus: monitor desligado com a janela aberta --


def test_monitor_escolhido_desligado_com_a_janela_aberta_nao_perde_a_escolha(qapp) -> None:
    mundo = Mundo(LG, DELL)
    imagem, bgra = faixas()
    mundo.images = {K_LG: imagem, K_DELL: lisa((30, 60, 200))}
    page, aplicados, _ = _page(RgbLiveConfig(ambilight_monitor=K_DELL), mundo)
    picker = page.monitor
    mudou = []
    picker.changed.connect(lambda: mudou.append(picker.chosen))
    picker.refresh()
    dell = _card(picker, K_DELL)
    tamanho = picker.sizeHint(), picker.heightForWidth(600), dell.size()
    assert dell.live and picker.followed == DELL and picker.caption == monitor_preview.NOTE_LIVE

    mundo.found = [LG]  # desligou
    picker.refresh()
    assert [card.key for card in picker.cards] == [K_LG, K_DELL]  # o cartão continua lá
    assert not dell.live and dell.detail == "Desligado" and dell.status == "Desligado"
    assert dell.name == "DELL SE2216H" and dell.image is None
    assert picker.chosen == K_DELL and _marcados(picker) == [K_DELL] and mudou == []
    assert picker.followed == LG and picker.caption == monitor_preview.NOTE_OFF
    assert picker.colors == esperadas(bgra)  # as luzes seguem o principal: é dele a faixa
    assert _card(picker, K_LG).zone_rect() is not None and dell.zone_rect() is None
    assert (picker.sizeHint(), picker.heightForWidth(600), dell.size()) == tamanho
    page.flush()
    assert aplicados == [] and page.current().ambilight_monitor == K_DELL

    mundo.found = [LG, DELL]  # voltou
    picker.refresh()
    assert dell.live and dell.detail == "Secundário · 1920 × 1080" and dell.image is not None
    assert picker.followed == DELL and picker.chosen == K_DELL and mudou == []
    assert picker.caption == monitor_preview.NOTE_LIVE


def test_escolhido_que_ja_estava_desligado_ao_abrir_tem_cartao_proprio(qapp) -> None:
    page, aplicados, _ = _page(RgbLiveConfig(ambilight_monitor=K_FORA), Mundo(LG))
    picker = page.monitor
    assert [card.key for card in picker.cards] == [K_LG, K_FORA]
    fora = _card(picker, K_FORA)
    assert fora.name == "Monitor escolhido" and fora.detail == "Desligado" and not fora.live
    assert _marcados(picker) == [K_FORA] and picker.followed == LG
    page.show()
    QTest.qWait(30)
    page.flush()
    assert aplicados == [] and page.current().ambilight_monitor == K_FORA
    page.close()


def test_monitor_nao_escolhido_que_some_vira_desligado_sem_mexer_na_pagina(qapp) -> None:
    picker, mundo, mudou = _picker()
    altura = picker.heightForWidth(600)
    mundo.found = [LG]
    picker.refresh()
    dell = _card(picker, K_DELL)
    assert not dell.live and dell.detail == "Desligado" and len(picker.cards) == 2
    assert picker.chosen == "" and _marcados(picker) == [K_LG] and mudou == []
    assert picker.heightForWidth(600) == altura


def test_windows_recusar_a_lista_por_um_instante_nao_muda_nada(qapp) -> None:
    picker, mundo, mudou = _picker(K_DELL)
    mundo.images = {K_DELL: lisa((30, 60, 200))}
    picker.refresh()
    mundo.found = []
    picker.refresh()
    assert all(card.live for card in picker.cards) and picker.followed == DELL
    assert picker.chosen == K_DELL and mudou == []


def test_sem_nenhum_monitor_a_caixa_guarda_o_lugar_e_nao_da_erro(qapp) -> None:
    picker, mundo, _ = _picker(mundo=Mundo())
    assert picker.cards == [] and picker.followed is None and picker.colors == ()
    assert picker.caption == monitor_preview.NOTE_NONE
    altura = picker.heightForWidth(600)
    picker.resize(600, altura)
    picker.grab()
    mundo.found = [LG]
    picker.refresh()
    assert [card.key for card in picker.cards] == [K_LG]
    assert picker.heightForWidth(600) == altura  # o cartão entra no lugar guardado


# -- C10: a parte destacada, a faixa de 7 cores, o ritmo e a privacidade --


@pytest.mark.parametrize("zone", [key for key, _ in AMBILIGHT_ZONES])
def test_c10_a_previa_destaca_a_parte_da_tela_escolhida(qapp, zone) -> None:
    picker, mundo, _ = _picker(K_DELL, zone)
    mundo.images = {K_LG: lisa((255, 255, 255)), K_DELL: lisa((255, 255, 255))}
    picker.refresh()
    lg, dell = picker.cards
    assert lg.zone_rect() is None  # só o monitor acompanhado tem a parte marcada
    area, parte = dell.image_rect(), dell.zone_rect()
    start, end = ambilight_zone_bounds(GRID_W, zone)
    assert parte.left() == pytest.approx(area.left() + area.width() * start / GRID_W, abs=0.01)
    assert parte.right() == pytest.approx(area.left() + area.width() * end / GRID_W, abs=0.01)
    assert (parte.top(), parte.bottom()) == (area.top(), area.bottom())
    y = round(area.center().y())
    dentro = _ponto(dell, QPoint(round(parte.center().x()), y))
    assert dentro == (255, 255, 255)
    for x in (area.left() + 6, area.right() - 6):  # fora da parte, a imagem fica escurecida
        fora = _ponto(dell, QPoint(round(x), y))
        if parte.left() + 4 <= x <= parte.right() - 4:
            assert fora == (255, 255, 255)
        else:
            assert max(fora) < 130


def test_c10_trocar_a_parte_muda_o_destaque_na_hora(qapp) -> None:
    page, _, mundo = _page()
    mundo.images = {K_LG: lisa((255, 255, 255))}
    picker = page.monitor
    picker.refresh()
    lg = _card(picker, K_LG)
    inteira = lg.zone_rect()
    page.zone.setCurrentIndex(page.zone.findData("right"))  # pela página
    assert picker.zone == "right" and lg.zone_rect().left() > inteira.left()
    page.flush()
    page.set_zone("right")
    page.set_zone("left")  # pelo painel
    assert picker.zone == "left" and lg.zone_rect().right() < inteira.right()


@pytest.mark.parametrize("zone", [key for key, _ in AMBILIGHT_ZONES])
def test_c10_a_faixa_mostra_as_7_cores_que_as_teclas_recebem(qapp, zone) -> None:
    imagem, bgra = grade(
        lambda x, y: ARCO_IRIS[(x * 7 // GRID_W + y * 7 // GRID_H) % 7]  # muda nos dois sentidos
    )
    picker, mundo, _ = _picker(K_DELL, zone)
    mundo.images = {K_LG: lisa((255, 255, 255)), K_DELL: imagem}
    assert picker.colors == ()  # sem imagem ainda
    picker.refresh()
    assert monitor_preview.frame_bytes(imagem) == bgra  # os mesmos 32x18 pontos da captura
    assert picker.colors == esperadas(bgra, zone) and len(picker.colors) == 7
    assert len(set(picker.colors)) > 1
    picker.resize(picker.sizeHint())
    rects = picker.swatch_rects()
    assert len(rects) == 7 and all(r.top() > picker.cards[0].geometry().bottom() for r in rects)
    assert [r.left() for r in rects] == sorted(r.left() for r in rects)
    assert [_ponto(picker, r.center()) for r in rects] == list(picker.colors)


def test_c10_a_faixa_e_do_monitor_escolhido(qapp) -> None:
    imagem, bgra = faixas()
    picker, mundo, _ = _picker()
    mundo.images = {K_LG: imagem, K_DELL: lisa((0, 160, 60))}
    picker.refresh()
    assert picker.colors == esperadas(bgra)
    QTest.mouseClick(_card(picker, K_DELL), Qt.MouseButton.LeftButton)
    assert picker.followed == DELL
    verde = keys_rgb(AmbilightAnalyzer().process(bytes((60, 160, 0, 255)) * 576, 0.0).solid)
    assert picker.colors == (verde,) * 7  # na hora, sem esperar a próxima leitura
    assert _card(picker, K_DELL).zone_rect() is not None
    assert _card(picker, K_LG).zone_rect() is None


def test_c10_atualiza_pelo_menos_2_vezes_por_segundo_com_a_pagina_a_vista(qapp) -> None:
    picker, mundo, _ = _picker()
    mundo.images = {K_LG: lisa((200, 30, 30)), K_DELL: lisa((30, 60, 200))}
    assert monitor_preview.REFRESH_MS <= 500
    assert _ativos(picker) == []  # fora da tela, nada roda
    picker.show()
    QApplication.processEvents()
    mundo.grabs.clear()
    inicio = time.perf_counter()
    while time.perf_counter() - inicio < 1.0:
        QTest.qWait(20)
    vistas = list(mundo.grabs)
    picker.close()
    assert vistas.count(K_LG) >= 2 and vistas.count(K_DELL) >= 2, vistas
    mundo.images[K_DELL] = lisa((1, 2, 3))
    assert _card(picker, K_DELL).image.pixelColor(5, 5) != QColor(1, 2, 3)


def test_c10_a_lista_de_monitores_e_conferida_sozinha(qapp) -> None:
    picker, mundo, _ = _picker(K_DELL)
    picker.show()
    mundo.found = [LG]
    QTest.qWait(monitor_preview.REFRESH_MS + 250)
    assert not _card(picker, K_DELL).live and picker.chosen == K_DELL
    picker.close()


@pytest.fixture
def janela(qapp, monkeypatch, tmp_path):
    mundo = Mundo(LG, DELL)
    mundo.images = {K_LG: lisa((200, 30, 30)), K_DELL: lisa((30, 60, 200))}
    monkeypatch.setattr(altsnap, "reload", lambda folder=None: None)
    monkeypatch.setattr(screens, "screens", mundo.screens)
    monkeypatch.setattr(monitor_preview, "grab_screen", mundo.grab)
    store = RgbConfigStore(tmp_path / "rgb_config.json")
    window = HubSettingsWindow(
        Config(),
        DisplaySettings(),
        False,
        save=lambda *_: None,
        save_display=lambda *_: None,
        apply_autostart=lambda *_: None,
        load_lights=store.load,
        apply_lights=store.save,
    )
    window.show()
    window.nav.setCurrentRow(window.pages["Luzes"])
    QApplication.processEvents()
    yield window, store, mundo
    window._discard = True
    window.close()


def _parado(window, picker) -> bool:
    """Nada da página nem da prévia roda, e esta prévia não leu imagem nova.

    Olha só o que é desta janela: outras Configurações abertas no mesmo processo (de outros
    testes) têm a prévia delas à vista, e essa continua lendo, como deve.
    """
    if _ativos(picker):  # na hora de esconder, sem esperar
        return False
    antes = [card.image for card in picker.cards]
    QTest.qWait(monitor_preview.REFRESH_MS + 150)
    mesmas = all(a is b for a, b in zip(antes, (c.image for c in picker.cards), strict=True))
    return _ativos(window.lights) == [] and mesmas


@pytest.mark.parametrize("animado", [False, True])
def test_c10_para_com_a_pagina_escondida_ou_a_janela_fechada(janela, monkeypatch, animado) -> None:
    window, store, mundo = janela
    if animado:  # nem as animações ficam rodando
        monkeypatch.setattr(motion, "allowed", True)
    picker = window.lights.monitor
    assert picker.isVisible() and _ativos(picker)
    QTest.qWait(monitor_preview.REFRESH_MS + 150)
    assert mundo.grabs and picker.cards[0].image is not None
    lida = picker.cards[0].image
    QTest.qWait(monitor_preview.REFRESH_MS + 150)
    assert picker.cards[0].image is not lida  # à vista, cada leitura traz uma imagem nova
    QTest.mouseClick(_card(picker, K_DELL), Qt.MouseButton.LeftButton)  # começa uma animação

    window.lights.show_tab(1)  # outra aba da mesma página
    QTest.qWait(motion.SWAP_MS + 80 if animado else 0)
    assert not picker.isVisible() and _parado(window, picker)
    window.lights.show_tab(0)
    QTest.qWait(motion.SWAP_MS + 80 if animado else 0)
    assert picker.isVisible() and _ativos(picker)

    window.nav.setCurrentRow(0)  # outra página das Configurações
    QTest.qWait(motion.SWAP_MS + 80 if animado else 0)
    assert not picker.isVisible() and _parado(window, picker)
    window.nav.setCurrentRow(window.pages["Luzes"])
    QTest.qWait(motion.SWAP_MS + 80 if animado else 0)
    assert picker.isVisible() and _ativos(picker)

    window.showMinimized()
    QApplication.processEvents()
    window.hide()
    assert _parado(window, picker)
    window.show()
    QApplication.processEvents()
    assert _ativos(picker)

    assert window.close()  # janela fechada
    assert _parado(window, picker)
    assert store.load().ambilight_monitor == K_DELL  # fechar grava o que estava na espera


def test_c10_a_imagem_nunca_e_gravada_em_disco_nem_enviada(qapp, monkeypatch, tmp_path) -> None:
    usos = []
    abrir = builtins.open

    def vigia(file, mode="r", *args, **kwargs):
        if set(mode) & set("wax+"):
            usos.append(("open", str(file), mode))
        return abrir(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", vigia)
    for kind in (QImage, QPixmap):
        monkeypatch.setattr(kind, "save", lambda *a, **k: usos.append(("save", a)), raising=True)
    monkeypatch.setattr(socket, "socket", lambda *a, **k: usos.append(("socket", a)))
    antes = sorted(p for p in tmp_path.rglob("*"))

    imagem, _ = faixas()
    picker, mundo, _ = _picker()
    mundo.images = {K_LG: imagem, K_DELL: lisa((30, 60, 200))}
    picker.show()
    QTest.qWait(monitor_preview.REFRESH_MS * 2)
    QTest.mouseClick(_card(picker, K_DELL), Qt.MouseButton.LeftButton)
    picker.set_zone("center")
    picker.refresh()
    picker.grab()
    picker.close()
    assert len(mundo.grabs) > 2 and picker.colors
    assert usos == []
    assert sorted(p for p in tmp_path.rglob("*")) == antes
    assert QApplication.clipboard().image().isNull()

    fonte = Path(monitor_preview.__file__).read_text(encoding="utf-8")
    proibidos = (
        ".save(", "open(", "socket", "urllib", "http", "QNetwork", "QBuffer", "QFile",
        "QImageWriter", "clipboard", "tempfile", "pickle", "subprocess",
    )  # fmt: skip
    assert [palavra for palavra in proibidos if palavra in fonte] == []


def test_c10_em_offscreen_a_pagina_abre_sem_capturar_a_tela_de_verdade(qapp, monkeypatch) -> None:
    capturas = []
    monkeypatch.setattr(QScreen, "grabWindow", lambda *a, **k: capturas.append(a) or QPixmap())
    assert QApplication.platformName() == "offscreen"
    assert monitor_preview.grab_screen(LG) is None
    page = LightsPage(RgbLiveConfig(), lambda config: None, monitors=lambda: (LG, DELL))
    page.show()
    QTest.qWait(monitor_preview.REFRESH_MS + 100)
    assert capturas == [] and all(card.image is None for card in page.monitor.cards)
    assert all(card.status == "Sem imagem" for card in page.monitor.cards)
    page.close()


# -- a tela do Qt que corresponde a cada monitor --


class _TelaQt:
    def __init__(self, name: str, x: int, y: int, w: int, h: int, ratio: float = 1.0) -> None:
        self._name, self._rect, self._ratio = name, QRect(x, y, w, h), ratio

    def name(self) -> str:
        return self._name

    def geometry(self) -> QRect:
        return self._rect

    def devicePixelRatio(self) -> float:
        return self._ratio


def test_a_tela_do_qt_e_casada_pelo_aparelho_e_depois_pelo_retangulo() -> None:
    por_nome = [_TelaQt(r"\\.\DISPLAY1", 0, 0, 10, 10), _TelaQt(r"\\.\DISPLAY2", 50, 0, 10, 10)]
    assert monitor_preview.match_screen(LG, por_nome) is por_nome[1]
    # o Qt novo dá o nome do modelo: vale o retângulo, com a escala de cada tela
    telas = [
        _TelaQt("LG ULTRAGEAR+", 0, 0, 1707, 960, 1.5),  # 2560x1440 a 150%
        _TelaQt("DELL SE2216H", 2560, 0, 1920, 1080),
        _TelaQt("LG ULTRAGEAR+", -2560, 0, 2048, 1152, 1.25),  # o gêmeo, à esquerda
    ]
    gemeo = Screen(K_FORA, r"\\.\DISPLAY3", "LG ULTRAGEAR+", (-2560, 0, 2560, 1440), False)
    assert monitor_preview.match_screen(LG, telas) is telas[0]
    assert monitor_preview.match_screen(DELL, telas) is telas[1]
    assert monitor_preview.match_screen(gemeo, telas) is telas[2]
    sumiu = Screen(K_FORA, r"\\.\DISPLAY9", "X", (9000, 0, 800, 600), False)
    assert monitor_preview.match_screen(sumiu, telas) is None
    assert monitor_preview.match_screen(LG, []) is None


# -- a grande maioria dos PCs: muitos monitores, formatos, escalas, nomes e falhas --


def _tela(n: int, width: int = 1920, height: int = 1080, name: str | None = None) -> Screen:
    nome = f"Monitor {chr(64 + n)}" if name is None else name
    return Screen(
        f"chave-{n}", rf"\\.\DISPLAY{n}", nome, ((n - 1) * 1920, 0, width, height), n == 1
    )


@pytest.mark.parametrize("quantos", [1, 2, 3, 6])
@pytest.mark.parametrize("largura", [760, 1000, 1600])
def test_c9_de_1_a_6_monitores_cabem_sem_cortar_nem_alargar_a_janela(
    janela, quantos, largura
) -> None:
    window, _, mundo = janela
    mundo.found = [_tela(n) for n in range(1, quantos + 1)]
    mundo.images = {s.key: lisa((200, 30, 30)) for s in mundo.found}
    minima = window.minimumSize()
    window.resize(largura, 600)
    picker = window.lights.monitor
    picker.refresh()
    for _ in range(500):  # a página se arruma em algumas voltas; com o PC ocupado, demora mais
        QTest.qWait(10)
        if picker.height() == picker.heightForWidth(picker.width()):
            break
    vivos = [card for card in picker.cards if card.live]
    assert len(vivos) == quantos and window.width() == largura
    assert window.minimumSize() == minima  # mais cartões não alargam a janela
    pagina = window.lights.pages[0]
    assert picker.width() <= pagina.viewport().width()
    assert picker.height() == picker.heightForWidth(picker.width())
    assert {card.size().toTuple() for card in picker.cards} == {MonitorCard.SIZE.toTuple()}
    for card in picker.cards:
        assert picker.rect().contains(card.geometry()), (quantos, largura, card.geometry())
    assert not any(
        a.geometry().intersects(b.geometry())
        for a in picker.cards for b in picker.cards if a is not b
    )  # fmt: skip
    assert all(picker.rect().contains(rect) for rect in picker.swatch_rects())
    colunas = len({card.x() for card in picker.cards})
    assert colunas == min(len(picker.cards), picker._columns(picker.width())) >= 1


FORMATOS = {
    "16:9": (2560, 1440), "21:9": (3440, 1440), "32:9": (5120, 1440),
    "4:3": (1600, 1200), "em pé": (1080, 1920), "16:10": (1920, 1200),
}  # fmt: skip


@pytest.mark.parametrize("formato", list(FORMATOS))
def test_c9_a_imagem_fica_na_proporcao_do_monitor_sem_esticar(qapp, formato) -> None:
    width, height = FORMATOS[formato]
    tela = Screen("chave-x", r"\\.\DISPLAY5", "Tela", (-width, 0, width, height), False)
    mundo = Mundo(LG, tela)
    captura = QImage(width // 8, height // 8, QImage.Format.Format_RGB32)
    captura.fill(QColor(10, 220, 90))
    mundo.images = {K_LG: lisa((200, 30, 30)), "chave-x": captura}
    picker, _, _ = _picker("chave-x", mundo=mundo)
    picker.refresh()
    lg, card = picker.cards
    area, caixa = card.image_rect(), card.thumb_rect()
    assert area.width() / area.height() == pytest.approx(width / height, rel=0.001)  # Screen.rect
    assert caixa.toRectF().adjusted(-0.01, -0.01, 0.01, 0.01).contains(area)
    cheia = (
        area.width() == pytest.approx(caixa.width()),
        area.height() == pytest.approx(caixa.height()),
    )
    assert any(cheia)  # ocupa o que dá, sem passar da miniatura
    assert area.center().x() == pytest.approx(caixa.toRectF().center().x())
    assert card.size() == lg.size() == MonitorCard.SIZE and card.thumb_rect() == lg.thumb_rect()
    assert _ponto(card, area.center().toPoint()) == (10, 220, 90)
    if not cheia[0]:  # sobra dos lados: fundo de tela apagada, não imagem esticada
        assert _ponto(card, QPoint(caixa.left() + 2, caixa.center().y())) == (17, 17, 19)
    if not cheia[1]:
        assert _ponto(card, QPoint(caixa.center().x(), caixa.top() + 2)) == (17, 17, 19)
    assert card.zone_rect() == area  # tela inteira: a parte marcada é a imagem toda


def test_c9_captura_de_outro_formato_nao_muda_a_proporcao_do_cartao(qapp) -> None:
    larga = Screen("chave-x", r"\\.\DISPLAY5", "Ultralarga", (0, 0, 3440, 1440), True)
    mundo = Mundo(larga)
    mundo.images = {"chave-x": lisa((1, 2, 3))}  # 16:9, de um monitor 21:9
    picker, _, _ = _picker(mundo=mundo)
    picker.refresh()
    area = picker.cards[0].image_rect()
    assert area.width() / area.height() == pytest.approx(3440 / 1440, rel=0.001)


def test_escalas_de_100_150_e_200_misturadas_e_coordenada_negativa() -> None:
    # O Qt dá o canto em pontos físicos e o tamanho dividido pela escala da tela.
    casos = [  # chave, retângulo físico, e o que o Qt diz: largura, altura e escala
        ("a", (0, 0, 3840, 2160), 1920, 1080, 2.0),
        ("b", (3840, 0, 2560, 1440), 1707, 960, 1.5),
        ("c", (-1920, -200, 1920, 1080), 1920, 1080, 1.0),
        ("d", (-1920, 880, 1920, 1200), 960, 600, 2.0),
        ("e", (0, -1440, 2560, 1440), 2048, 1152, 1.25),
    ]
    pares = [
        (
            Screen(key, rf"\\.\DISPLAY{n}", key.upper(), rect, n == 1),
            _TelaQt(key.upper(), rect[0], rect[1], wide, tall, ratio),
        )
        for n, (key, rect, wide, tall, ratio) in enumerate(casos, 1)
    ]
    telas = [qt for _, qt in pares]
    for screen, qt in pares:
        assert monitor_preview.match_screen(screen, telas) is qt
        assert monitor_preview.match_screen(screen, telas[::-1]) is qt
    # se o canto não bater, nenhuma serve, nem a única daquele tamanho: seria a tela de outro
    deslocada = Screen("b", r"\\.\DISPLAY2", "B", (3841, 7, 2560, 1440), False)
    assert monitor_preview.match_screen(deslocada, telas[:4]) is None
    assert monitor_preview.match_screen(deslocada, telas) is None


def test_c9_nome_vazio_comprido_ou_repetido_ainda_diz_qual_e_qual(qapp) -> None:
    comprido = "Monitor Ultralargo Curvo Profissional de 49 Polegadas Modelo XYZ-49000-PRO-HDR"
    mundo = Mundo(
        _tela(1, name="DELL U2412M"), _tela(2, name=""), _tela(3, name="DELL U2412M"),
        _tela(4, 3440, 1440, name=comprido), _tela(5, name="   "), _tela(6, name="DELL U2412M"),
    )  # fmt: skip
    picker, _, _ = _picker(mundo=mundo)
    nomes = [card.name for card in picker.cards]
    assert nomes == [
        "DELL U2412M", "Monitor 2", "DELL U2412M (2)", comprido, "Monitor 5", "DELL U2412M (3)",
    ]  # fmt: skip
    assert len(set(nomes)) == 6 and all(nomes)
    assert len({card.accessibleName() for card in picker.cards}) == 6
    longo = picker.cards[3]
    assert longo.size() == MonitorCard.SIZE and picker.sizeHint().height() == picker.heightForWidth(
        2000
    )
    assert (
        longo.toolTip() == comprido and comprido in longo.accessibleName()
    )  # inteiro para quem pede
    assert longo.detail == "Secundário · 3440 × 1440"
    picker.resize(picker.sizeHint())
    longo.grab()  # desenha com reticências, sem erro


@pytest.mark.parametrize("falha", ["None", "vazia", "erro do Windows", "erro do Qt"])
def test_c9_captura_que_falha_vira_aviso_curto_sem_erro_nem_mudar_de_tamanho(qapp, falha) -> None:
    mundo = Mundo(LG, DELL)
    mundo.images = {K_LG: lisa((200, 30, 30)), K_DELL: lisa((30, 60, 200))}
    quebrada = [False]

    def grab(screen):
        if quebrada[0] and screen.key == K_DELL:
            if falha == "erro do Windows":
                raise OSError("BitBlt")
            if falha == "erro do Qt":
                raise RuntimeError("tela removida")
            return None if falha == "None" else QImage()
        return mundo.images[screen.key]

    picker = MonitorPicker(K_DELL, screens=mundo.screens, grab=grab)
    picker.refresh()
    dell = _card(picker, K_DELL)
    antes = picker.sizeHint(), picker.heightForWidth(600), dell.size()
    assert dell.status == "" and len(picker.colors) == 7
    quebrada[0] = True
    picker.refresh()
    assert dell.image is None and dell.status == "Sem imagem" and dell.live
    assert picker.colors == () and picker.caption == monitor_preview.NOTE_BLIND
    assert picker.chosen == K_DELL and _marcados(picker) == [K_DELL]
    assert _card(picker, K_LG).image is not None  # o outro segue ao vivo
    assert (picker.sizeHint(), picker.heightForWidth(600), dell.size()) == antes
    picker.show()  # e o temporizador continua rodando por cima da falha
    QTest.qWait(monitor_preview.REFRESH_MS + 150)
    assert _ativos(picker) and dell.status == "Sem imagem"
    quebrada[0] = False
    QTest.qWait(monitor_preview.REFRESH_MS + 150)
    assert dell.status == "" and len(picker.colors) == 7
    picker.close()


def test_c10_com_6_monitores_o_custo_nao_cresce_e_o_escolhido_segue_a_2_por_segundo(qapp) -> None:
    mundo = Mundo(*(_tela(n) for n in range(1, 7)))
    mundo.images = {s.key: lisa((200, 30, 30)) for s in mundo.found}
    picker, _, _ = _picker("chave-4", mundo=mundo)
    picker.show()
    QTest.qWait(monitor_preview.FIRST_MS * 6 + 200)
    assert all(card.image is not None for card in picker.cards)  # todos ganham imagem logo
    assert mundo.grabs[0] == "chave-4"  # o escolhido primeiro
    mundo.grabs.clear()
    inicio = time.perf_counter()
    while time.perf_counter() - inicio < 2.0:
        QTest.qWait(20)
    vistas = list(mundo.grabs)
    picker.close()
    assert vistas.count("chave-4") >= 4, vistas  # 2 por segundo ou mais
    assert len(vistas) <= 11, vistas  # 5 leituras por segundo no total, com 2 ou com 6
    assert len(set(vistas)) == 6  # os outros se revezam


def test_c10_em_pc_lento_a_previa_atrasa_mas_deixa_a_janela_livre(qapp) -> None:
    mundo = Mundo(*(_tela(n) for n in range(1, 7)))
    imagem = lisa((200, 30, 30))
    gasto = []

    def lenta(screen):
        time.sleep(0.1)  # uma captura de 100 ms
        gasto.append(time.perf_counter())
        return imagem

    picker = MonitorPicker(screens=mundo.screens, grab=lenta)
    picker.show()
    inicio = time.perf_counter()
    while time.perf_counter() - inicio < 2.0:
        QTest.qWait(10)
    total = time.perf_counter() - inicio
    picker.close()
    assert picker._timer.interval() >= 400  # a leitura de 100 ms e mais 3 vezes isso de folga
    assert 3 <= len(gasto) <= 6 and len(gasto) * 0.1 / total <= 0.30, gasto


# -- dois monitores iguais: a imagem de um nunca aparece no cartão do outro --

G_A, G_B = "gemeo-a", "gemeo-b"
COR_A, COR_B = (200, 30, 30), (30, 60, 200)


@pytest.mark.parametrize("desliga", ["o secundário", "o principal"])
def test_c9_gemeo_que_desliga_com_a_pagina_a_vista_nunca_mostra_a_tela_do_outro(
    qapp, desliga
) -> None:
    """O Windows e o Qt mudam juntos; a captura casa a tela como `grab_screen` faz de verdade."""
    a = Screen(G_A, r"\\.\DISPLAY1", "DELL U2412M", (0, 0, 1920, 1080), True)
    b = Screen(G_B, r"\\.\DISPLAY2", "DELL U2412M", (1920, 0, 1920, 1080), False)
    ligados = [a, b]
    cores = {G_A: COR_A, G_B: COR_B}

    def captura(screen: Screen):
        # O Qt daqui dá o nome do modelo, não o aparelho: sobra o retângulo para casar.
        telas = [_TelaQt(s.name, *s.rect) for s in ligados]
        achada = monitor_preview.match_screen(screen, telas)
        return None if achada is None else lisa(cores[ligados[telas.index(achada)].key])

    picker = MonitorPicker(screens=lambda: tuple(ligados), grab=captura)
    picker.resize(picker.sizeHint())
    picker.show()
    QTest.qWait(monitor_preview.REFRESH_MS + 200)
    cartao_a, cartao_b = _card(picker, G_A), _card(picker, G_B)

    def visto(card):
        return None if card.image is None else _ponto(card, card.thumb_rect().center())

    assert (visto(cartao_a), visto(cartao_b)) == (COR_A, COR_B)
    if desliga == "o secundário":
        ligados[:] = [a]
        fora, fica, cor_de_quem_fica = cartao_b, cartao_a, COR_A
    else:  # o gêmeo vira o principal e passa para (0,0), o lugar do que saiu
        ligados[:] = [Screen(G_B, r"\\.\DISPLAY2", "DELL U2412M", (0, 0, 1920, 1080), True)]
        fora, fica, cor_de_quem_fica = cartao_a, cartao_b, COR_B
    trocas = []
    inicio = time.perf_counter()
    while time.perf_counter() - inicio < 2.6:  # mais que o prazo antigo de conferir a lista
        QTest.qWait(10)
        if visto(fora) == cor_de_quem_fica:
            trocas.append(round(time.perf_counter() - inicio, 2))
        assert visto(fica) in (cor_de_quem_fica, None)
    picker.close()
    assert trocas == [], f"imagem do outro no cartão: {trocas[0]} a {trocas[-1]} s"
    assert not fora.live and fora.detail == "Desligado" and fora.image is None
    assert fica.live and visto(fica) == cor_de_quem_fica
    assert [card.key for card in picker.cards] == [G_A, G_B]  # nenhum cartão some
