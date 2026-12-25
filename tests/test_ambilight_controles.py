"""Intensidade, Saturação e Suavidade do Ambilight nas Configurações, com a prévia na hora.

Nenhum teste lê a tela nem fala com luz de verdade: monitores e imagens entram por parâmetro.
"""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QSlider, QStyle, QStyleOptionSlider

from desk_ctrl import altsnap, monitor_preview, screens
from desk_ctrl.config import Config
from desk_ctrl.display_settings import DisplaySettings
from desk_ctrl.hub_settings import HubSettingsWindow
from desk_ctrl.monitor_preview import MonitorPicker
from desk_ctrl.rgb_live import (
    AMBILIGHT_ZONES,
    GRID_H,
    GRID_W,
    AmbilightAnalyzer,
    AmbilightLook,
    RgbConfigStore,
    RgbLiveConfig,
    keys_rgb,
)
from desk_ctrl.screens import Screen
from desk_ctrl.settings_lights import APPLY_DELAY_MS, LightsPage
from desk_ctrl.settings_rows import LIVE, Card

K_A, K_B = "tela-inventada-a", "tela-inventada-b"
TELA_A = Screen(K_A, r"\\.\DISPLAY1", "Monitor de teste A", (0, 0, 2560, 1440), True)
TELA_B = Screen(K_B, r"\\.\DISPLAY2", "Monitor de teste B", (2560, 0, 1920, 1080), False)
CORES = (  # nenhuma pura: em todas há o que a Saturação tirar; a última é cinza
    (224, 172, 140), (255, 105, 180), (120, 180, 255), (90, 160, 60),
    (120, 60, 200), (200, 120, 40), (60, 60, 60),
)  # fmt: skip
VERDE = (90, 160, 60)
NOMES = ("Intensidade", "Saturação", "Suavidade")
PADRAO = (100, 60, 40)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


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


def colorida() -> tuple[QImage, bytes]:
    """Sete faixas de cor, da esquerda para a direita."""
    return grade(lambda x, y: CORES[min(6, x * 7 // GRID_W)])


class Mundo:
    """Os monitores ligados e a imagem de cada um; conta cada leitura."""

    def __init__(self, *found: Screen) -> None:
        self.found = list(found)
        self.images: dict[str, QImage] = {}
        self.grabs: list[str] = []

    def screens(self) -> tuple[Screen, ...]:
        return tuple(self.found)

    def grab(self, screen: Screen):
        self.grabs.append(screen.key)
        return self.images.get(screen.key)


class Contador:
    """Fica no lugar da análise da prévia e conta quantas vezes ela foi pedida."""

    def __init__(self, real) -> None:
        self.real, self.vezes = real, 0

    def process(self, *args, **kwargs):
        self.vezes += 1
        return self.real.process(*args, **kwargs)


def _page(config=None, mundo=None, apply=None):
    mundo = mundo or Mundo(TELA_A, TELA_B)
    aplicados = []
    page = LightsPage(
        config or RgbLiveConfig(), apply or aplicados.append,
        monitors=mundo.screens, grab=mundo.grab,
    )  # fmt: skip
    return page, aplicados, mundo


def _com_imagem(config=None, zone="full"):
    """Página com o monitor A já lido uma vez; devolve também os 32x18 pontos dele."""
    imagem, bgra = colorida()
    mundo = Mundo(TELA_A, TELA_B)
    mundo.images = {K_A: imagem}
    config = config or RgbLiveConfig(ambilight_zone=zone)
    page, aplicados, _ = _page(config, mundo)
    page.monitor.refresh()
    return page, aplicados, mundo, bgra


def _controles(page) -> tuple[QSlider, QSlider, QSlider]:
    return page.intensity, page.saturation, page.smoothness


def _valores(page) -> tuple[int, int, int]:
    return tuple(control.value() for control in _controles(page))


def _cartao(control) -> Card:
    widget = control.parentWidget()
    while not isinstance(widget, Card):
        widget = widget.parentWidget()
    return widget


def _valor_a_vista(control) -> QLabel:
    """O número ao lado do controle, dentro do mesmo cartão."""
    fora = (_cartao(control).title, _cartao(control).hint)
    (label,) = (found for found in _cartao(control).findChildren(QLabel) if found not in fora)
    return label


def _botao(page) -> QPushButton:
    return page.reset_look


def _esperadas(bgra: bytes, look: AmbilightLook, zone: str = "full", vezes: int = 1) -> tuple:
    analise = AmbilightAnalyzer()
    for passo in range(vezes):
        quadro = analise.process(bgra, float(passo), zone)
    return tuple(keys_rgb(z, look) for z in quadro.zones)


def _ponto(widget, point) -> tuple[int, int, int]:
    color = widget.grab().toImage().pixelColor(point)
    return color.red(), color.green(), color.blue()


def _alca(slider: QSlider):
    option = QStyleOptionSlider()
    slider.initStyleOption(option)
    return slider.style().subControlRect(
        QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderHandle, slider
    )


def _roda(widget, passos: int) -> QWheelEvent:
    """Gira a roda sobre `widget`. Recusado (`isAccepted()` falso), o Qt passa o giro à página;
    com um giro feito pelo teste ele não passa, então é a recusa que se confere."""
    centro = QPointF(widget.rect().center())
    event = QWheelEvent(
        centro, QPointF(widget.mapToGlobal(centro.toPoint())), QPoint(0, 0),
        QPoint(0, 120 * passos), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase, False,
    )  # fmt: skip
    QApplication.sendEvent(widget, event)
    return event


# -- C8: os três controles, o valor à vista e "Voltar ao padrão" --


def test_c8_tres_controles_logo_abaixo_de_parte_da_tela(qapp) -> None:
    page, _, _ = _page()
    vivos = page.pages[0]
    ordem = [vivos.body.itemAt(i).widget() for i in range(vivos.body.count())]
    cartoes = [w for w in ordem if isinstance(w, Card)]
    titulos = [card.title.text() for card in cartoes]
    parte = titulos.index("Parte da tela")
    assert titulos[parte + 1 : parte + 4] == list(NOMES)  # logo abaixo, nesta ordem
    assert [_cartao(c) for c in _controles(page)] == cartoes[parte + 1 : parte + 4]
    assert _cartao(_botao(page)) is cartoes[parte + 4]
    secoes = {w.text(): ordem.index(w) for w in ordem if isinstance(w, QLabel)}
    for card in cartoes[parte + 1 : parte + 5]:  # tudo dentro da seção Ambilight
        assert secoes["Ambilight"] < ordem.index(card) < secoes["Música"]


def test_c8_cada_controle_tem_nome_explicacao_de_uma_linha_e_valor_a_vista(qapp) -> None:
    page, _, _ = _page(RgbLiveConfig(
        ambilight_intensity=35, ambilight_saturation=80, ambilight_smoothness=5
    ))  # fmt: skip
    for control, nome, valor in zip(_controles(page), NOMES, (35, 80, 5), strict=True):
        card = _cartao(control)
        assert isinstance(control, QSlider) and card.title.text() == nome
        assert (control.minimum(), control.maximum(), control.value()) == (0, 100, valor)
        explicacao = card.hint.text()
        assert 20 < len(explicacao) <= 120 and "\n" not in explicacao and not card.hint.isHidden()
        assert _valor_a_vista(control).text() == str(valor)
        control.setValue(valor + 7)
        assert _valor_a_vista(control).text() == str(valor + 7)  # acompanha na hora
    aviso = _cartao(page.intensity).hint.text()
    assert "sem fio" in aviso and "cores prontas" in aviso  # só a Intensidade avisa
    assert "sem fio" not in _cartao(page.saturation).hint.text()
    assert "sem fio" not in _cartao(page.smoothness).hint.text()


def test_c8_os_controles_tem_nome_acessivel_e_nao_vao_para_o_config_json(qapp) -> None:
    page, _, _ = _page()
    for control, nome in zip(_controles(page), NOMES, strict=True):
        assert control.accessibleName() == nome  # é o controle que recebe o foco quem diz o nome
        assert control.accessibleDescription() == _cartao(control).hint.text()
        assert control.property(LIVE)
        assert control.focusPolicy() == Qt.FocusPolicy.StrongFocus  # Tab e clique; a roda, não
    botao = _botao(page)
    assert botao.text() == "Voltar ao padrão"
    assert botao.accessibleName().startswith("Voltar ao padrão") and "Ambilight" in (
        botao.accessibleName()
    )


def test_c8_voltar_ao_padrao_so_fica_ativo_quando_algo_mudou(qapp) -> None:
    page, aplicados, _ = _page()
    botao = _botao(page)
    assert _valores(page) == PADRAO and not botao.isEnabled()
    for control, padrao in zip(_controles(page), PADRAO, strict=True):
        control.setValue(padrao - 13)
        assert botao.isEnabled()
        control.setValue(padrao)  # de volta com a mão: nada mais a desfazer
        assert not botao.isEnabled()
    page.intensity.setValue(20)
    page.saturation.setValue(100)
    page.smoothness.setValue(0)
    page.flush()
    assert botao.isEnabled() and aplicados[-1].look == AmbilightLook(20, 100, 0)
    QTest.mouseClick(botao, Qt.MouseButton.LeftButton)
    assert _valores(page) == PADRAO and not botao.isEnabled()
    assert [_valor_a_vista(c).text() for c in _controles(page)] == ["100", "60", "40"]
    page.flush()
    assert aplicados[-1].look == AmbilightLook() and len(aplicados) == 2


def test_c8_aberta_com_ajuste_gravado_o_botao_ja_vem_ativo(qapp) -> None:
    page, aplicados, _ = _page(RgbLiveConfig(ambilight_smoothness=41))
    assert _botao(page).isEnabled()
    page.flush()
    assert aplicados == []  # só abrir não regrava


def test_c8_arrastar_muda_o_valor(qapp) -> None:
    page, _, _ = _page(RgbLiveConfig(ambilight_saturation=20))
    page.resize(900, 700)
    page.show()
    QApplication.processEvents()
    control = page.saturation
    alca = _alca(control)
    QTest.mousePress(control, Qt.MouseButton.LeftButton, pos=alca.center())
    assert control.isSliderDown() and control.value() == 20  # pegar a alça não muda nada
    alvo = QPoint(control.width() - 12, alca.center().y())
    QTest.mouseMove(control, alvo)
    meio = control.value()
    assert meio > 70 and _valor_a_vista(control).text() == str(meio)
    QTest.mouseMove(control, QPoint(control.width() + 60, alvo.y()))  # passou da ponta
    assert control.value() == 100
    QTest.mouseRelease(control, Qt.MouseButton.LeftButton, pos=alvo)
    assert not control.isSliderDown() and page.current().ambilight_saturation == control.value()
    page.close()


def test_c8_o_teclado_muda_o_valor_e_passa_de_um_controle_ao_outro(qapp) -> None:
    page, _, _ = _page(RgbLiveConfig(ambilight_intensity=50))
    page.resize(900, 700)
    page.show()
    page.activateWindow()
    intensidade, saturacao, suavidade = _controles(page)
    intensidade.setFocus(Qt.FocusReason.TabFocusReason)
    QApplication.processEvents()
    assert QApplication.focusWidget() is intensidade
    QTest.keyClick(intensidade, Qt.Key.Key_Right)
    assert intensidade.value() == 51
    QTest.keyClick(intensidade, Qt.Key.Key_Left)
    QTest.keyClick(intensidade, Qt.Key.Key_Left)
    assert intensidade.value() == 49
    QTest.keyClick(intensidade, Qt.Key.Key_PageUp)
    assert intensidade.value() == 59  # passo largo: 10
    QTest.keyClick(intensidade, Qt.Key.Key_Home)
    assert intensidade.value() == 0
    QTest.keyClick(intensidade, Qt.Key.Key_End)
    assert intensidade.value() == 100 and _valor_a_vista(intensidade).text() == "100"
    QTest.keyClick(intensidade, Qt.Key.Key_Tab)
    assert QApplication.focusWidget() is saturacao
    QTest.keyClick(saturacao, Qt.Key.Key_Tab)
    assert QApplication.focusWidget() is suavidade
    QTest.keyClick(suavidade, Qt.Key.Key_Left)
    QTest.keyClick(suavidade, Qt.Key.Key_Tab)
    assert QApplication.focusWidget() is _botao(page)
    QTest.keyClick(_botao(page), Qt.Key.Key_Space)
    assert _valores(page) == PADRAO
    assert QApplication.focusWidget() in _controles(page)  # o foco não some com o botão apagado
    page.close()


def test_c8_a_roda_so_mexe_no_controle_com_foco_e_sem_foco_deixa_para_a_pagina(qapp) -> None:
    page, _, _ = _page()
    page.resize(820, 320)  # baixa: a página tem para onde rolar
    page.show()
    page.activateWindow()
    QApplication.processEvents()
    page.zone.setFocus()
    for control, valor in zip(_controles(page), PADRAO, strict=True):
        assert not control.hasFocus()
        for passos in (-1, 1, -3):
            giro = _roda(control, passos)
            assert not giro.isAccepted()  # recusado: quem rola é a página
            assert control.value() == valor and not control.hasFocus()  # a roda não dá o foco
    control = page.saturation
    control.setFocus(Qt.FocusReason.TabFocusReason)
    assert _roda(control, -1).isAccepted() and control.value() < 60
    antes = control.value()
    assert _roda(control, 1).isAccepted() and control.value() > antes
    assert _valor_a_vista(control).text() == str(control.value())
    assert page.intensity.value() == 100 and page.smoothness.value() == 40  # só o que tem foco
    page.close()


def test_c8_o_valor_a_vista_tem_largura_fixa_e_nada_muda_de_tamanho(qapp) -> None:
    page, _, _ = _page()
    page.resize(760 - 204, 700)  # a coluna das opções na menor janela
    page.show()
    QApplication.processEvents()
    pecas = [
        *(_cartao(c) for c in _controles(page)), *(_valor_a_vista(c) for c in _controles(page)),
        *_controles(page), _cartao(_botao(page)), _botao(page), page.monitor,
    ]  # fmt: skip

    def medidas():
        QApplication.processEvents()
        return [peca.geometry().getRect() for peca in pecas]

    antes = medidas()
    for valores in ((0, 0, 0), (100, 100, 100), (9, 10, 99), PADRAO):
        for control, valor in zip(_controles(page), valores, strict=True):
            control.setValue(valor)
        assert medidas() == antes, valores
    for control in _controles(page):
        label = _valor_a_vista(control)
        assert label.minimumWidth() == label.maximumWidth() > 0
        assert label.fontMetrics().horizontalAdvance("100") <= label.width()
    page.close()


def test_c8_gravar_outro_ajuste_nao_devolve_os_tres_ao_de_fabrica(qapp) -> None:
    config = RgbLiveConfig(
        ambilight_intensity=10, ambilight_saturation=20, ambilight_smoothness=30
    )
    page, aplicados, _ = _page(config)
    assert _valores(page) == (10, 20, 30) and page.current() == config
    page.flush()
    assert aplicados == []  # só abrir não regrava
    page.port.setValue(5444)
    page.flush()
    assert aplicados[-1].look == AmbilightLook(10, 20, 30) and aplicados[-1].telemetry_port == 5444


# -- C9: a prévia muda na hora, com as cores que as teclas recebem --


@pytest.mark.parametrize("zone", [key for key, _ in AMBILIGHT_ZONES])
@pytest.mark.parametrize("campo, valor", [
    ("intensity", 0), ("intensity", 37), ("saturation", 0), ("saturation", 100),
])  # fmt: skip
def test_c9_intensidade_e_saturacao_mudam_as_7_cores_na_hora(qapp, zone, campo, valor) -> None:
    page, aplicados, mundo, bgra = _com_imagem(zone=zone)
    picker = page.monitor
    antes = picker.colors
    assert antes == _esperadas(bgra, AmbilightLook(), zone) and len(antes) == 7
    analise = picker._analyzer = Contador(picker._analyzer)
    leituras = list(mundo.grabs)

    getattr(page, campo).setValue(valor)

    look = AmbilightLook(**{campo: valor})
    assert picker.colors == _esperadas(bgra, look, zone)  # as mesmas que as teclas recebem
    assert len(picker.colors) == 7 and picker.colors != antes
    assert aplicados == [] and page._timer.isActive()  # antes de gravar
    assert mundo.grabs == leituras and analise.vezes == 0  # sem ler nem analisar a tela de novo


def test_c9_os_dois_ajustes_juntos_e_voltar_ao_padrao(qapp) -> None:
    page, _, _, bgra = _com_imagem()
    picker = page.monitor
    page.intensity.setValue(55)
    page.saturation.setValue(90)
    assert picker.colors == _esperadas(bgra, AmbilightLook(intensity=55, saturation=90))
    page.reset_look.click()
    assert picker.colors == _esperadas(bgra, AmbilightLook())  # a prévia volta junto


def test_c9_as_casas_sao_pintadas_com_as_cores_do_ajuste(qapp) -> None:
    imagem, bgra = colorida()
    mundo = Mundo(TELA_A)
    mundo.images = {K_A: imagem}
    picker = MonitorPicker(screens=mundo.screens, grab=mundo.grab)
    picker.refresh()
    picker.resize(picker.sizeHint())
    casas = picker.swatch_rects()
    antes = [_ponto(picker, r.center()) for r in casas]
    picker.set_look(AmbilightLook(intensity=55, saturation=90))
    pintadas = [_ponto(picker, r.center()) for r in casas]
    assert pintadas == list(_esperadas(bgra, AmbilightLook(intensity=55, saturation=90)))
    assert len(pintadas) == 7 and pintadas != antes


def test_c9_a_leitura_seguinte_continua_com_o_ajuste(qapp) -> None:
    page, _, mundo, bgra = _com_imagem()
    picker = page.monitor
    page.saturation.setValue(15)
    picker.refresh()  # a tela foi lida de novo, pelo ritmo da prévia
    assert picker.colors == _esperadas(bgra, AmbilightLook(saturation=15), vezes=2)
    imagem, verde = grade(lambda x, y: VERDE)
    mundo.images[K_A] = imagem  # a tela mudou: imagem nova, o mesmo ajuste
    picker.refresh()
    assert picker.colors == _esperadas(verde, AmbilightLook(saturation=15))
    assert picker.colors != _esperadas(verde, AmbilightLook())


def test_c9_a_previa_abre_ja_com_o_ajuste_gravado(qapp) -> None:
    config = RgbLiveConfig(ambilight_intensity=30, ambilight_saturation=5)
    page, _, _, bgra = _com_imagem(config)
    assert page.monitor.colors == _esperadas(bgra, config.look)
    assert page.monitor.colors != _esperadas(bgra, AmbilightLook())


def test_c9_a_suavidade_nao_muda_a_cor_da_previa(qapp) -> None:
    page, _, mundo, _ = _com_imagem()
    picker = page.monitor
    antes, leituras = picker.colors, list(mundo.grabs)
    analise = picker._analyzer = Contador(picker._analyzer)
    for valor in (0, 100, 73):
        page.smoothness.setValue(valor)
        assert picker.colors == antes
    assert mundo.grabs == leituras and analise.vezes == 0


def test_c9_set_look_da_previa_refaz_so_a_saida(qapp) -> None:
    imagem, bgra = colorida()
    mundo = Mundo(TELA_A)
    mundo.images = {K_A: imagem}
    picker = MonitorPicker(screens=mundo.screens, grab=mundo.grab)
    picker.refresh()
    analise = picker._analyzer = Contador(picker._analyzer)
    for look in (AmbilightLook(0, 0, 0), AmbilightLook(100, 100, 100), AmbilightLook(42, 7, 40)):
        assert picker.set_look(look) is None
        assert picker.colors == _esperadas(bgra, look)
    assert analise.vezes == 0 and mundo.grabs == [K_A]


class Relogio:
    """Hora de mentira, em milissegundos, no lugar do relógio e do prazo da página.

    O arrasto dos testes anda nesta hora: o resultado não depende da velocidade do PC.
    `adianta`: quantos ms antes do combinado o prazo vence, como o do Qt faz de verdade.
    """

    def __init__(self, page: LightsPage, adianta: int = 0) -> None:
        self.page, self.adianta = page, adianta
        self.agora, self.vence, self.partidas = 0, None, 0
        page._timer.stop()
        page._timer, page._clock = self, lambda: self.agora / 1000

    def start(self, ms: int = APPLY_DELAY_MS) -> None:
        self.partidas += 1
        self.vence = self.agora + ms - (self.adianta if ms > 2 * self.adianta else 0)

    def stop(self) -> None:
        self.vence = None

    def isActive(self) -> bool:
        return self.vence is not None

    def passa(self, ms: int) -> None:
        fim = self.agora + ms
        while self.vence is not None and self.vence <= fim:
            self.agora, self.vence = max(self.agora, self.vence), None  # dispara uma vez só
            self.page._expired()
        self.agora = fim


def _arrasto(adianta: int = 0):
    """Página com a hora de mentira; cada gravação guarda a hora, o valor e o que a faixa dizia."""
    gravados = []
    page, _, _ = _page(apply=lambda c: gravados.append(
        (relogio.agora, c.ambilight_intensity, page.intensity.value())
    ))  # fmt: skip
    relogio = Relogio(page, adianta)
    return page, relogio, gravados


@pytest.mark.parametrize("adianta", [0, 1, 5, 17])
def test_c9_arrastar_grava_no_maximo_uma_vez_a_cada_350_ms(qapp, adianta) -> None:
    assert APPLY_DELAY_MS == 350
    page, relogio, gravados = _arrasto(adianta)
    control = page.intensity
    control.setSliderDown(True)
    valor = 100
    for passo in range(160):  # 1,6 s de arrasto, um passo a cada 10 ms, indo e voltando
        valor += -1 if passo < 90 else 1
        control.setValue(valor)
        relogio.passa(10)
    control.setSliderDown(False)
    durante = len(gravados)
    assert durante >= 3, gravados  # as luzes mudam enquanto a mão arrasta, sem esperar ela parar
    horas = [0, *(hora for hora, _, _ in gravados)]
    folgas = [b - a for a, b in zip(horas, horas[1:], strict=False)]
    assert min(folgas) >= APPLY_DELAY_MS, folgas  # nunca duas em menos de 350 ms
    assert max(folgas) <= APPLY_DELAY_MS + 10 + 2, folgas  # nem mais que um passo de atraso
    assert all(gravado == na_faixa for _, gravado, na_faixa in gravados)
    relogio.passa(APPLY_DELAY_MS + 50)
    assert gravados[-1][1] == valor == control.value()  # onde a mão parou fica gravado
    assert len(gravados) == durante + 1 and not relogio.isActive()
    assert gravados[-1][0] - gravados[-2][0] >= APPLY_DELAY_MS
    relogio.passa(5 * APPLY_DELAY_MS)
    assert len(gravados) == durante + 1  # parado, nada mais é gravado


def test_c9_cada_passo_do_arrasto_nao_recomeca_o_prazo(qapp) -> None:
    page, relogio, gravados = _arrasto()
    for valor in range(99, 69, -1):  # 30 passos em 300 ms: um prazo só
        page.intensity.setValue(valor)
        relogio.passa(10)
    assert relogio.partidas == 1 and gravados == []
    relogio.passa(50)
    assert gravados == [(350, 70, 70)]


def test_c9_prazo_que_vence_adiantado_espera_o_que_falta(qapp) -> None:
    """Visto com o PC carregado: o prazo do Qt venceu 5 ms antes, e a gravação saiu a 345 ms."""
    page, relogio, gravados = _arrasto(adianta=5)
    page.saturation.setValue(10)
    relogio.passa(345)
    assert gravados == [] and relogio.isActive()  # venceu cedo: espera, não grava
    relogio.passa(4)
    assert gravados == []
    relogio.passa(1)
    assert [hora for hora, _, _ in gravados] == [350]


def test_c9_o_prazo_de_verdade_e_de_350_ms_e_grava_sozinho(qapp) -> None:
    """Com o relógio do Qt, sem medir tempo: o prazo existe, é de um disparo só e grava."""
    page, aplicados, _ = _page()
    prazo = page._timer
    assert prazo.isSingleShot() and prazo.interval() == APPLY_DELAY_MS and not prazo.isActive()
    # O tipo preciso do Qt atrasa com o PC ocupado (o brilho do painel já ficou sem enviar).
    assert prazo.timerType() == Qt.TimerType.CoarseTimer
    page.smoothness.setValue(77)
    assert prazo.isActive() and prazo.interval() == APPLY_DELAY_MS and aplicados == []
    for _ in range(1000):  # espera a gravação, o tempo que o PC levar
        if aplicados:
            break
        QTest.qWait(10)
    assert [c.ambilight_smoothness for c in aplicados] == [77] and not prazo.isActive()
    page.smoothness.setValue(78)  # se o Qt adiantou, o prazo esperou só o que faltava;
    assert prazo.isActive() and prazo.interval() == APPLY_DELAY_MS  # o seguinte é inteiro
    page.flush()
    assert [c.ambilight_smoothness for c in aplicados] == [77, 78] and not prazo.isActive()


def test_c9_arrastar_e_voltar_ao_mesmo_valor_nao_regrava(qapp) -> None:
    gravados = []
    page, _, _ = _page(RgbLiveConfig(ambilight_saturation=70), apply=gravados.append)
    relogio = Relogio(page)
    for valor in (71, 90, 12, 70):
        page.saturation.setValue(valor)
        relogio.passa(10)
    assert relogio.isActive()
    relogio.passa(APPLY_DELAY_MS + 150)
    assert gravados == [] and not relogio.isActive()  # igual ao aplicado: não reinicia nada
    page.saturation.setValue(71)
    page.flush()
    page.saturation.setValue(72)
    page.saturation.setValue(71)
    page.flush()
    assert [c.ambilight_saturation for c in gravados] == [71]


def test_c9_o_prazo_dos_outros_ajustes_continua_recomecando(qapp) -> None:
    """Só os três não recomeçam o prazo: a porta digitada ainda espera a mão parar."""
    gravados = []
    page, _, _ = _page(apply=lambda c: gravados.append((relogio.agora, c)))
    relogio = Relogio(page)
    page.port.setValue(5301)
    relogio.passa(200)
    page.port.setValue(5302)  # recomeça: vence aos 550
    relogio.passa(200)
    assert gravados == [] and relogio.isActive()
    page.intensity.setValue(50)  # com o prazo correndo, o controle não o recomeça
    relogio.passa(149)
    assert gravados == []
    relogio.passa(1)
    assert [(h, c.telemetry_port, c.ambilight_intensity) for h, c in gravados] == [(550, 5302, 50)]


# -- Review Focus --


def test_zona_mudada_pelo_painel_nao_devolve_os_tres_ajustes(qapp) -> None:
    page, aplicados, _, bgra = _com_imagem()
    page.intensity.setValue(30)
    page.saturation.setValue(85)
    page.smoothness.setValue(10)
    page.flush()
    assert aplicados[-1].look == AmbilightLook(30, 85, 10)
    page.set_zone("right")  # o painel trocou a parte da tela
    assert page.zone.currentData() == "right" and _valores(page) == (30, 85, 10)
    assert page._applied.look == AmbilightLook(30, 85, 10)
    assert page.monitor.colors == _esperadas(bgra, AmbilightLook(30, 85, 10), "right")
    assert _botao(page).isEnabled()
    page.flush()
    assert len(aplicados) == 1  # acompanhar o painel não regrava
    page.port.setValue(5777)
    page.flush()
    assert aplicados[-1].look == AmbilightLook(30, 85, 10)
    assert aplicados[-1].ambilight_zone == "right"


def test_zona_mudada_pelo_painel_com_ajuste_ainda_na_espera(qapp) -> None:
    page, aplicados, _ = _page()
    page.intensity.setValue(64)
    assert page._timer.isActive()
    page.set_zone("left")
    assert _valores(page) == (64, 60, 40)
    page.flush()
    assert aplicados[-1].look == AmbilightLook(64, 60, 40)
    page.set_zone("center")
    page.set_zone("center")
    assert _valores(page) == (64, 60, 40) and page._applied.look == AmbilightLook(64, 60, 40)


@pytest.mark.parametrize("caso", ["nenhum monitor", "monitor sem imagem"])
def test_previa_vazia_e_controle_mexido_nada_quebra_e_grava(qapp, caso, tmp_path) -> None:
    store = RgbConfigStore(tmp_path / "rgb_config.json")
    mundo = Mundo() if caso == "nenhum monitor" else Mundo(TELA_A)
    page, _, _ = _page(mundo=mundo, apply=store.save)
    picker = page.monitor
    picker.refresh()
    assert picker.colors == ()
    legenda = picker.caption
    page.resize(700, 700)
    page.show()
    QApplication.processEvents()
    page.intensity.setValue(12)
    page.saturation.setValue(0)
    page.smoothness.setValue(100)
    QApplication.processEvents()
    picker.grab()  # desenha as casas vazias, sem erro
    assert picker.colors == () and picker.caption == legenda
    assert _botao(page).isEnabled() and not store.path.exists()
    page.flush()
    assert store.load().look == AmbilightLook(12, 0, 100)
    page.reset_look.click()
    page.flush()
    assert store.load().look == AmbilightLook() and picker.colors == ()
    page.close()


# -- na janela de Configurações --


@pytest.fixture
def janela(qapp, monkeypatch, tmp_path):
    imagem, bgra = colorida()
    mundo = Mundo(TELA_A, TELA_B)
    mundo.images = {K_A: imagem}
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
    yield window, store, bgra
    window._discard = True
    window.close()


def test_c8_na_janela_os_ajustes_sao_das_luzes_e_fechar_grava(janela) -> None:
    window, store, _ = janela
    window.lights.intensity.setValue(45)
    assert not window._apply_timer.isActive()  # não é do config.json
    assert window.lights._timer.isActive() and not store.path.exists()
    assert window.close()  # fechar grava o que estava na espera
    assert store.load().look == AmbilightLook(intensity=45)


@pytest.mark.parametrize("largura", [760, 1000, 1600])
def test_c8_na_janela_estreita_ou_larga_tudo_cabe_no_cartao(janela, largura) -> None:
    window, _, _ = janela
    window.resize(largura, 620)
    QApplication.processEvents()
    assert window.width() == largura and window.minimumWidth() == 760
    luzes = window.lights
    visor = luzes.pages[0].viewport()
    cartoes = [_cartao(c) for c in (*_controles(luzes), _botao(luzes))]
    parte = _cartao(luzes.zone)
    for card in cartoes:
        assert (card.x(), card.width()) == (parte.x(), parte.width())  # a mesma coluna
        assert card.width() <= visor.width()
        for peca in (card.title, card.hint, *card.findChildren(QSlider), *card.findChildren(
            QPushButton
        )):
            canto = peca.mapTo(card, QPoint(0, 0))
            assert card.rect().contains(peca.rect().translated(canto)), (largura, peca)
    faixas = [c.geometry().getRect()[2:] for c in _controles(luzes)]
    assert len(set(faixas)) == 1  # as três faixas do mesmo tamanho
    assert len({_valor_a_vista(c).mapTo(luzes, QPoint(0, 0)).x() for c in _controles(luzes)}) == 1


def test_c8_na_janela_a_roda_segue_a_regra_dos_outros_campos(janela) -> None:
    window, _, _ = janela
    window.resize(760, 480)
    QApplication.processEvents()
    luzes = window.lights
    luzes.port.setFocus()
    parte = luzes.zone.currentIndex()
    # a mesma resposta do campo vizinho, que a janela já protege: recusa e não muda
    assert not _roda(luzes.zone, -1).isAccepted() and luzes.zone.currentIndex() == parte
    for control, valor in zip(_controles(luzes), PADRAO, strict=True):
        assert not _roda(control, -1).isAccepted() and control.value() == valor
    luzes.smoothness.setFocus(Qt.FocusReason.TabFocusReason)
    assert _roda(luzes.smoothness, -1).isAccepted() and luzes.smoothness.value() < 40


def test_c9_na_janela_a_previa_muda_antes_de_gravar(janela) -> None:
    window, store, bgra = janela
    picker = window.lights.monitor
    picker.refresh()
    window.lights.saturation.setValue(100)
    window.lights.intensity.setValue(70)
    assert picker.colors == _esperadas(bgra, AmbilightLook(70, 100, 40))
    assert not store.path.exists()
