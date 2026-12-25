"""O botão "HDR" ao lado do nome de cada monitor, no painel de vidro e no clássico."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
import test_hdr as windows_falso  # o Windows e os monitores falsos do F1
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from desk_ctrl import ui_qt
from desk_ctrl.battery_common import BatteryReading
from desk_ctrl.look import look
from desk_ctrl.monitors_ddcci import MonitorInfo
from desk_ctrl.tray import AppState, MenuAction
from desk_ctrl.ui_classic import ClassicFlyout

VISUAIS = (ui_qt.DeskCtrlFlyout, ClassicFlyout)
COMPRIDO = "Monitor Ultrawide Curvo de Estúdio Modelo XZ-49 Edição Especial de Aniversário"


def _monitor(device, nome, hdr, sdr=None):
    return MonitorInfo(device, nome, True, 60, 0, 100, sdr=sdr, hdr=hdr)


# Um desligado, um que não aceita e um ligado (que por isso já tem a linha "SDR").
TRES = (
    _monitor("a", "Aurora 27", False),
    _monitor("b", "Brisa 22", None),
    _monitor("c", "Cometa 32", True, sdr=40),
)
SEM_HDR = tuple(replace(m, hdr=None) for m in TRES)


def _fontes():
    app = QApplication.instance() or QApplication([])
    if app.platformName() == "offscreen":  # nasce sem fonte nenhuma, e as larguras sairiam erradas
        for name in ("segoeui.ttf", "seguisym.ttf"):
            QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts" / name))
    return app


@pytest.fixture
def abrir():
    """Abre painéis com os monitores dados e fecha todos no fim: nenhuma janela fica para trás."""
    app = _fontes()
    abertos = []

    def novo(visual, monitores, escuro=True, **estado):
        pedidos = []
        painel = visual(pedidos.append)
        painel._meter = None
        painel.pedidos = pedidos
        painel.estado = AppState(monitors=tuple(monitores), **estado)
        painel.apply_theme(escuro)
        painel.apply_state(painel.estado)
        painel.show_tab("monitors")
        painel.show()
        painel.resize(painel.sizeHint())
        app.processEvents()
        abertos.append(painel)
        return painel

    yield novo
    for painel in abertos:
        painel._hdr_timer.stop()
        painel.close()
        painel.deleteLater()
    app.processEvents()


def _quadros(painel):
    return [quadro for quadro, *_ in painel._monitor_rows]


def _botoes(painel):
    return [quadro.hdr_button for quadro in _quadros(painel)]


def _quadro_de_todos(painel):
    return painel._group.parentWidget()


def _chega(painel, terminou=(), **mudou):
    """Um estado novo do serviço; sem `monitors`, a lista é o mesmo objeto de antes.

    `terminou` são os monitores cujo pedido de HDR o serviço acabou de atender: a conta sobe.
    """
    conta = dict(painel.estado.hdr_done)
    for device in terminou:
        conta[device] = conta.get(device, 0) + 1
    if terminou:
        mudou["hdr_done"] = conta
    painel.estado = replace(painel.estado, **mudou)
    painel.apply_state(painel.estado)
    QApplication.processEvents()


def _relido(painel, **hdr):
    """Os monitores lidos de novo (lista nova), com o HDR de alguns trocado."""
    return tuple(replace(m, hdr=hdr.get(m.device_name, m.hdr)) for m in painel.estado.monitors)


def _clicar(botao):
    QTest.mouseClick(botao, Qt.MouseButton.LeftButton)


def _luz(cor: QColor) -> float:
    def canal(valor):
        valor /= 255
        return valor / 12.92 if valor <= 0.03928 else ((valor + 0.055) / 1.055) ** 2.4

    return 0.2126 * canal(cor.red()) + 0.7152 * canal(cor.green()) + 0.0722 * canal(cor.blue())


def _contraste(a: QColor, b: QColor) -> float:
    claro, escuro = sorted((_luz(a), _luz(b)), reverse=True)
    return (claro + 0.05) / (escuro + 0.05)


def _desenho(quadro):
    """As linhas do desenho do botão (a pílula) na foto do quadro, e a foto."""
    janela = quadro.window()  # o quadro do painel de vidro é transparente: a foto vem com o fundo
    canto = quadro.mapTo(janela, QPoint())
    foto = janela.grab().toImage().copy(canto.x(), canto.y(), quadro.width(), quadro.height())
    escala = foto.devicePixelRatio()
    botao = quadro.hdr_button
    x = round((botao.x() + 6) * escala)
    fundo = foto.pixelColor(
        round((botao.x() - 3) * escala), round(botao.geometry().center().y() * escala)
    )
    linhas = [
        y
        for y in range(round(botao.y() * escala), round((botao.y() + botao.height()) * escala))
        if foto.pixelColor(x, y) != fundo
    ]
    return linhas, foto, fundo


def _tinta(quadro):
    """Fundo e letra do botão, tirados da foto: a cor que mais aparece e a que mais contrasta."""
    linhas, foto, _ = _desenho(quadro)
    escala = foto.devicePixelRatio()
    botao = quadro.hdr_button
    meio = (linhas[0] + linhas[-1]) // 2
    colunas = range(
        round((botao.x() + 3) * escala), round((botao.x() + botao.width() - 3) * escala)
    )
    cores = [foto.pixelColor(x, y) for x in colunas for y in range(meio - 4, meio + 5)]
    fundo = max({c.rgb() for c in cores}, key=[c.rgb() for c in cores].count)
    fundo = QColor.fromRgb(fundo)
    letra = max(cores, key=lambda c: _contraste(c, fundo))
    return fundo, letra


# -- C4: onde o botão aparece e como ele é --


@pytest.mark.parametrize("visual", VISUAIS)
@pytest.mark.parametrize("escuro", (True, False))
def test_so_o_monitor_que_aceita_hdr_tem_o_botao(abrir, visual, escuro):
    painel = abrir(visual, TRES, escuro)
    desligado, nao_aceita, ligado = _botoes(painel)
    assert nao_aceita is None
    for botao, aceso in ((desligado, False), (ligado, True)):
        assert isinstance(botao, QPushButton) and botao.isVisible()
        assert (botao.text(), botao.objectName()) == ("HDR", "chipBtn")
        assert bool(botao.property("active")) is aceso
    assert (
        len(painel._pages["monitors"].findChildren(QPushButton, "chipBtn")) == 2 + 1
    )  # e o de todos


@pytest.mark.parametrize("visual", VISUAIS)
def test_o_botao_fica_na_linha_do_nome_encostado_na_direita(abrir, visual):
    painel = abrir(visual, TRES)
    for quadro in (_quadros(painel)[0], _quadros(painel)[2]):
        botao, nome, brilho = quadro.hdr_button, quadro.title, quadro.wheel_row
        assert botao.parentWidget() is quadro
        assert botao.geometry().right() == nome.geometry().right() == brilho.geometry().right()
        linhas, *_ = _desenho(quadro)
        centro = (linhas[0] + linhas[-1]) / 2
        assert abs(centro - (nome.geometry().top() + nome.geometry().bottom()) / 2) <= 1
        assert linhas[-1] < brilho.geometry().top()  # o desenho não entra na linha do brilho
        assert (
            16 <= linhas[-1] - linhas[0] + 1 <= 20
        )  # baixo como o nome, não como um botão do topo


@pytest.mark.parametrize("visual", VISUAIS)
def test_quem_nao_aceita_nao_tem_botao_nem_lugar_vazio(abrir, visual):
    painel = abrir(visual, TRES)
    com, sem, _ = _quadros(painel)
    assert sem.hdr_button is None
    assert sem.findChildren(QPushButton) == []
    assert sem.title.contentsRect().width() == sem.title.width() == sem.wheel_row.width()
    assert com.title.contentsRect().width() < com.title.width()


@pytest.mark.parametrize("visual", VISUAIS)
@pytest.mark.parametrize("quantos", (1, 2, 6))
def test_o_botao_nao_muda_a_altura_do_quadro_nem_do_painel(abrir, visual, quantos):
    monitores = tuple(_monitor(f"m{i}", f"Monitor {i}", bool(i % 2)) for i in range(quantos))
    com = abrir(visual, monitores)
    sem = abrir(visual, tuple(replace(m, hdr=None) for m in monitores))
    assert all(botao is not None for botao in _botoes(com))
    assert com.sizeHint() == sem.sizeHint()
    assert [q.geometry() for q in _quadros(com)] == [q.geometry() for q in _quadros(sem)]
    assert [q.sizeHint() for q in _quadros(com)] == [q.sizeHint() for q in _quadros(sem)]
    assert [q.title.geometry() for q in _quadros(com)] == [
        q.title.geometry() for q in _quadros(sem)
    ]


@pytest.mark.parametrize("visual", VISUAIS)
@pytest.mark.parametrize("quantos", (1, 6))
def test_a_area_de_clique_tem_24_px_e_fica_inteira_dentro_do_quadro(abrir, visual, quantos):
    monitores = tuple(_monitor(f"m{i}", f"Monitor {i}", bool(i % 2)) for i in range(quantos))
    painel = abrir(visual, monitores)
    assert len(_quadros(painel)) == quantos
    for quadro in _quadros(painel):
        botao = quadro.hdr_button
        area = botao.geometry()
        assert area.width() >= 24 and area.height() >= 24
        assert quadro.rect().contains(area)
        for canto in (area.topLeft(), area.topRight(), area.bottomLeft(), area.bottomRight()):
            assert quadro.childAt(canto) is botao  # nada por cima rouba o clique
        assert painel.rect().contains(area.translated(quadro.mapTo(painel, QPoint())))


@pytest.mark.parametrize("visual", VISUAIS)
@pytest.mark.parametrize("escuro", (True, False))
def test_aceso_e_apagado_sao_diferentes_e_a_letra_se_le(abrir, visual, escuro):
    painel = abrir(visual, TRES, escuro)
    apagado, _, aceso = _quadros(painel)
    fundo_apagado, letra_apagado = _tinta(apagado)
    fundo_aceso, letra_aceso = _tinta(aceso)
    assert fundo_aceso == QColor(look(escuro).accent)  # o mesmo aceso do botão de vincular
    assert _contraste(fundo_aceso, fundo_apagado) >= 3  # dá para ver qual está ligado sem ler
    assert _contraste(letra_aceso, fundo_aceso) >= 4.5
    assert _contraste(letra_apagado, fundo_apagado) >= 4.5


@pytest.mark.parametrize("visual", VISUAIS)
def test_nome_comprido_corta_com_reticencias_e_o_botao_fica_inteiro(abrir, visual):
    curto = abrir(visual, (_monitor("a", "Aurora 27", False),))
    painel = abrir(visual, (_monitor("a", COMPRIDO, False),))
    quadro = _quadros(painel)[0]
    botao, nome = quadro.hdr_button, quadro.title
    assert painel.width() == visual.card_width
    assert botao.size() == _botoes(curto)[0].size()
    assert quadro.rect().contains(botao.geometry())
    cabe = nome.contentsRect().width()
    assert nome.fontMetrics().horizontalAdvance(COMPRIDO) > cabe
    assert nome.fontMetrics().elidedText(COMPRIDO, Qt.TextElideMode.ElideRight, cabe).endswith("…")
    # Entre o nome e o botão sobra um respiro, e nenhuma letra passa por baixo do botão.
    fim_do_nome = nome.geometry().left() + nome.contentsRect().right()
    assert 4 <= botao.geometry().left() - fim_do_nome <= 12
    linhas, foto, fundo = _desenho(quadro)
    meio = (linhas[0] + linhas[-1]) // 2
    escala = foto.devicePixelRatio()
    respiro = range(round((fim_do_nome + 1) * escala), round(botao.x() * escala))
    assert all(foto.pixelColor(x, meio) == fundo for x in respiro)
    antes = [
        foto.pixelColor(x, meio)
        for x in range(round(nome.x() * escala), round(fim_do_nome * escala))
    ]
    assert any(cor != fundo for cor in antes)  # o nome está lá, cortado


@pytest.mark.parametrize("visual", VISUAIS)
def test_dica_e_nome_acessivel_dizem_o_monitor_e_o_que_o_clique_faz(abrir, visual):
    painel = abrir(visual, TRES)
    desligado, _, ligado = _botoes(painel)
    assert desligado.toolTip() == desligado.accessibleName() == "Ligar o HDR de Aurora 27"
    assert ligado.toolTip() == ligado.accessibleName() == "Desligar o HDR de Cometa 32"


@pytest.mark.parametrize("escala", ("1.25", "1.5", "2"))
def test_em_outra_escala_do_windows_o_botao_sai_inteiro(escala):
    roteiro = """
import os, sys
from pathlib import Path
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication
app = QApplication([])
for name in ("segoeui.ttf", "seguisym.ttf"):
    QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts" / name))
from desk_ctrl import motion, ui_qt
from desk_ctrl.monitors_ddcci import MonitorInfo
from desk_ctrl.tray import AppState
from desk_ctrl.ui_classic import ClassicFlyout
motion.allowed = False
motion.configure(False, {})
escala = float(sys.argv[1])
for visual in (ui_qt.DeskCtrlFlyout, ClassicFlyout):
    painel = visual(lambda acao: None)
    painel._meter = None
    painel.apply_state(AppState(monitors=(
        MonitorInfo("a", "Aurora 27 " * 12, True, 60, 0, 100, hdr=True, sdr=40),
        MonitorInfo("b", "Brisa 22", True, 60, 0, 100, hdr=False),
    )))
    painel.show_tab("monitors")
    painel.show()
    painel.resize(painel.sizeHint())
    app.processEvents()
    for quadro, *_ in painel._monitor_rows:
        botao = quadro.hdr_button
        assert quadro.rect().contains(botao.geometry()), botao.geometry()
        assert botao.width() >= 24 and botao.height() >= 24
        foto = quadro.grab().toImage()
        assert foto.devicePixelRatio() == escala, foto.devicePixelRatio()
        x = round((botao.x() + 6) * escala)
        meio = round(botao.geometry().center().y() * escala)
        fundo = foto.pixelColor(round((botao.x() - 3) * escala), meio)
        alturas = range(round(botao.y() * escala), round(botao.geometry().bottom() * escala))
        linhas = [y for y in alturas if foto.pixelColor(x, y) != fundo]
        alto = (linhas[-1] - linhas[0] + 1) / escala
        assert 16 <= alto <= 20, alto
        assert linhas[0] > 0 and linhas[-1] < foto.height() - 1  # as bordas cabem na foto
    painel.close()
print("inteiro")
"""
    ambiente = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_SCALE_FACTOR=escala)
    saida = subprocess.run(
        [sys.executable, "-c", roteiro, escala],
        env=ambiente,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert saida.returncode == 0, saida.stderr
    assert saida.stdout.strip() == "inteiro"


# -- C5: o clique, o teclado e o botão ocupado --


@pytest.mark.parametrize("visual", VISUAIS)
def test_clicar_pede_a_troca_so_daquele_monitor(abrir, visual):
    painel = abrir(visual, TRES)
    desligado, _, ligado = _botoes(painel)
    _clicar(desligado)
    assert painel.pedidos == [MenuAction("set_hdr", True, "a")]
    assert desligado.property("busy") is True and not ligado.property("busy")
    _clicar(ligado)  # o outro monitor continua livre
    assert painel.pedidos == [MenuAction("set_hdr", True, "a"), MenuAction("set_hdr", False, "c")]


@pytest.mark.parametrize("visual", VISUAIS)
def test_tab_chega_no_botao_e_espaco_pede_a_troca(abrir, visual):
    painel = abrir(visual, TRES)
    desligado, _, ligado = _botoes(painel)
    for botao in (desligado, ligado):
        assert botao.focusPolicy() & Qt.FocusPolicy.TabFocus
    visitados = []
    for _ in range(12):
        QTest.keyClick(painel.focusWidget() or painel, Qt.Key.Key_Tab)
        visitados.append(painel.focusWidget())
        if ligado in visitados:
            break
    assert desligado in visitados and ligado in visitados
    assert visitados.index(desligado) < visitados.index(ligado)  # na ordem dos monitores
    desligado.setFocus(Qt.FocusReason.TabFocusReason)
    QTest.keyClick(desligado, Qt.Key.Key_Space)
    assert painel.pedidos == [MenuAction("set_hdr", True, "a")]


@pytest.mark.parametrize("visual", VISUAIS)
@pytest.mark.parametrize("escuro", (True, False))
@pytest.mark.parametrize("qual", (0, 2), ids=("desligado", "ligado"))
def test_o_foco_do_teclado_aparece_no_botao(abrir, visual, escuro, qual):
    painel = abrir(visual, TRES, escuro)
    quadro = _quadros(painel)[qual]
    sem_foco = _desenho(quadro)[1]
    painel.activateWindow()
    quadro.hdr_button.setFocus(Qt.FocusReason.TabFocusReason)
    QApplication.processEvents()
    if not quadro.hdr_button.hasFocus():
        pytest.skip("a janela de teste não ficou ativa")
    com_foco = _desenho(quadro)[1]
    area = quadro.hdr_button.geometry()
    mudou = [
        (x, y)
        for x in range(area.left(), area.right() + 1)
        for y in range(area.top(), area.bottom() + 1)
        if sem_foco.pixelColor(x, y) != com_foco.pixelColor(x, y)
    ]
    assert len(mudou) >= 40  # um contorno inteiro, não um ponto
    marca = max(
        (com_foco.pixelColor(x, y) for x, y in mudou),
        key=lambda cor: _contraste(cor, sem_foco.pixelColor(area.left() - 3, area.center().y())),
    )
    assert _contraste(marca, sem_foco.pixelColor(area.left() - 3, area.center().y())) >= 3


@pytest.mark.parametrize("visual", VISUAIS)
def test_ocupado_nao_manda_outro_pedido_e_volta_com_a_leitura_nova(abrir, visual):
    painel = abrir(visual, TRES)
    botao = _botoes(painel)[0]
    tamanho = botao.geometry()
    _clicar(botao)
    _clicar(botao)
    QTest.keyClick(botao, Qt.Key.Key_Space)
    assert painel.pedidos == [MenuAction("set_hdr", True, "a")]
    assert botao.property("busy") is True
    assert botao.toolTip() == botao.accessibleName() == "Trocando o HDR de Aurora 27…"
    assert botao.geometry() == tamanho  # ocupado, do mesmo tamanho
    # Uma bateria nova no meio da troca não quer dizer que o Windows terminou.
    _chega(painel, batteries=(BatteryReading("m", "Mouse", 50, "battery", True, "xenta"),))
    assert botao.property("busy") is True
    _clicar(botao)
    assert len(painel.pedidos) == 1
    _chega(painel, monitors=_relido(painel, a=True), terminou=("a",))
    botao = _botoes(painel)[0]
    assert not botao.property("busy") and botao.property("active") is True
    assert botao.toolTip() == "Desligar o HDR de Aurora 27"
    _clicar(botao)
    assert painel.pedidos[1:] == [MenuAction("set_hdr", False, "a")]


@pytest.mark.parametrize("visual", VISUAIS)
def test_depois_de_erro_o_botao_volta_ao_estado_real_e_aceita_clique(abrir, visual):
    painel = abrir(visual, TRES)
    botao = _botoes(painel)[0]
    _clicar(botao)
    # O Windows recusou: os monitores foram relidos, com o HDR como estava, e veio o aviso.
    recusa = "Aurora 27: O Windows recusou ligar o HDR"
    _chega(painel, monitors=_relido(painel), status_message=recusa, terminou=("a",))
    assert _botoes(painel)[0] is botao  # nada foi reconstruído
    assert not botao.property("busy") and not botao.property("active")
    assert botao.toolTip() == "Ligar o HDR de Aurora 27"
    _clicar(botao)
    assert painel.pedidos == [MenuAction("set_hdr", True, "a")] * 2
    assert botao.property("busy") is True
    # A mesma recusa de novo, com o mesmo texto: a leitura nova solta na hora, sem o prazo.
    igual = "".join(["Aurora 27: ", "O Windows recusou ligar o HDR"])  # outro objeto de texto
    _chega(painel, monitors=_relido(painel), status_message=igual, terminou=("a",))
    assert not botao.property("busy") and not painel._hdr_timer.isActive()
    _clicar(botao)
    assert painel.pedidos == [MenuAction("set_hdr", True, "a")] * 3


@pytest.mark.parametrize("visual", VISUAIS)
def test_vinculados_recusa_repetida_com_o_mesmo_texto_solta_sem_esperar_o_prazo(abrir, visual):
    monitores = (_monitor("a", "Aurora 27", False), _monitor("c", "Cometa 32", False))
    painel = abrir(visual, monitores)
    painel.link.setChecked(True)
    botao = _quadro_de_todos(painel).hdr_button
    for vez in (1, 2):
        _clicar(botao)
        assert len(painel.pedidos) == 2 * vez and botao.property("busy") is True
        for device, nome in (("a", "Aurora 27"), ("c", "Cometa 32")):
            assert botao.property("busy") is True  # até o último responder
            aviso = "".join([nome, ": O Windows recusou ligar o HDR"])
            _chega(painel, monitors=_relido(painel), status_message=aviso, terminou=(device,))
        assert not botao.property("busy") and not botao.property("active")
        assert not painel._hdr_timer.isActive()


@pytest.mark.parametrize("visual", VISUAIS)
def test_lista_nova_com_o_mesmo_hdr_e_sem_aviso_nao_e_a_resposta(abrir, visual):
    painel = abrir(visual, TRES)
    botao = _botoes(painel)[0]
    _clicar(botao)
    # O brilho mexido logo antes do clique termina agora: monitores relidos, HDR igual, sem aviso.
    _chega(painel, monitors=_relido(painel))
    assert _botoes(painel)[0] is botao and botao.property("busy") is True
    assert botao.toolTip() == "Trocando o HDR de Aurora 27…"
    _clicar(botao)
    QTest.keyClick(botao, Qt.Key.Key_Space)
    assert painel.pedidos == [MenuAction("set_hdr", True, "a")]
    _chega(painel, monitors=_relido(painel, a=True), terminou=("a",))  # agora sim, a resposta
    assert not _botoes(painel)[0].property("busy")


@pytest.mark.parametrize("visual", VISUAIS)
def test_vinculados_lista_nova_com_o_mesmo_hdr_e_sem_aviso_nao_e_a_resposta(abrir, visual):
    painel = abrir(visual, TRES)  # "Aurora 27" desligado e "Cometa 32" ligado
    painel.link.setChecked(True)
    botao = _quadro_de_todos(painel).hdr_button
    _clicar(botao)
    assert painel.pedidos == [MenuAction("set_hdr", True, "a")]
    _chega(painel, monitors=_relido(painel))
    assert _quadro_de_todos(painel).hdr_button is botao and botao.property("busy") is True
    _clicar(botao)
    assert painel.pedidos == [MenuAction("set_hdr", True, "a")]
    _chega(painel, monitors=_relido(painel, a=True), terminou=("a",))
    assert not botao.property("busy") and botao.property("active") is True


@pytest.mark.parametrize("visual", VISUAIS)
def test_aviso_velho_de_antes_do_clique_nao_e_a_resposta(abrir, visual):
    velho = "Gabinete: as luzes não responderam"
    painel = abrir(visual, TRES, status_message=velho)
    botao = _botoes(painel)[0]
    _clicar(botao)
    _chega(painel, monitors=_relido(painel))  # lista nova, e o aviso velho ainda no estado
    assert botao.property("busy") is True
    # Aviso novo de outra parte do app, com a mesma lista de monitores: também não é a resposta.
    _chega(painel, status_message="Teclado: sem resposta")
    assert botao.property("busy") is True
    # Nem o erro de outra ação de monitor, que vem com a lista relida e aviso novo.
    _chega(painel, monitors=_relido(painel), status_message="Brisa 22: Monitor indisponível")
    assert botao.property("busy") is True
    _chega(painel, monitors=_relido(painel), hdr_done={"c": 1})  # a conta de outro monitor
    assert botao.property("busy") is True
    _clicar(botao)
    assert painel.pedidos == [MenuAction("set_hdr", True, "a")]
    recusa = "Aurora 27: O Windows recusou ligar o HDR"
    _chega(painel, monitors=_relido(painel), status_message=recusa, terminou=("a",))
    assert not botao.property("busy") and not botao.property("active")


@pytest.mark.parametrize("visual", VISUAIS)
def test_sem_resposta_o_prazo_solta_o_botao(abrir, visual, monkeypatch):
    monkeypatch.setattr(visual, "hdr_wait_ms", 40)
    painel = abrir(visual, TRES)  # tela bloqueada: o serviço descarta o pedido e não manda estado
    botao = _botoes(painel)[0]
    _clicar(botao)
    assert botao.property("busy") is True
    # Espera o prazo vencer, sem contar com a folga do relógio num PC ocupado.
    for _ in range(250):
        if not botao.property("busy"):
            break
        QTest.qWait(20)
    assert not botao.property("busy") and not botao.property("active")
    _clicar(botao)
    assert painel.pedidos == [MenuAction("set_hdr", True, "a")] * 2


def test_o_prazo_de_verdade_cobre_os_3_s_que_o_servico_espera():
    assert ui_qt.DeskCtrlFlyout.hdr_wait_ms >= 4000


@pytest.mark.parametrize("visual", VISUAIS)
def test_monitor_que_some_no_meio_da_troca_nao_deixa_nada_preso(abrir, visual):
    painel = abrir(visual, TRES)
    _clicar(_botoes(painel)[0])
    _chega(
        painel,
        monitors=painel.estado.monitors[1:],
        status_message="Aurora 27: monitor desconectado",
    )
    assert [q.title.text() for q in _quadros(painel)] == ["Brisa 22", "Cometa 32"]
    assert painel._hdr_busy == {} and not painel._hdr_timer.isActive()
    _clicar(_botoes(painel)[1])
    assert painel.pedidos[-1] == MenuAction("set_hdr", False, "c")


@pytest.mark.parametrize("visual", VISUAIS)
def test_trocar_o_hdr_sem_mudar_as_linhas_nao_reconstroi_o_painel(abrir, visual):
    painel = abrir(visual, TRES)
    quadros, botoes = _quadros(painel), _botoes(painel)
    _chega(painel, monitors=_relido(painel, a=True, c=False))
    assert _quadros(painel) == quadros and _botoes(painel) == botoes
    assert [bool(b.property("active")) for b in (botoes[0], botoes[2])] == [True, False]


@pytest.mark.parametrize("visual", VISUAIS)
def test_a_linha_sdr_aparece_e_o_foco_e_o_botao_continuam(abrir, visual):
    painel = abrir(visual, TRES)
    botao = _botoes(painel)[0]
    botao.setFocus(Qt.FocusReason.TabFocusReason)
    assert painel.focusWidget() is botao
    _clicar(_botoes(painel)[2])  # o terceiro fica ocupado enquanto o primeiro muda
    _clicar(botao)
    assert "a" not in painel._sdr_rows
    ligado = tuple(
        replace(m, hdr=True, sdr=55) if m.device_name == "a" else m for m in painel.estado.monitors
    )
    _chega(painel, monitors=ligado, terminou=("a",))
    novo = _botoes(painel)[0]
    assert novo is not botao and "a" in painel._sdr_rows  # o quadro ganhou a linha "SDR"
    assert painel.focusWidget() is novo  # o Tab seguinte parte de onde a pessoa estava
    assert novo.property("active") is True and not novo.property("busy")
    assert novo.toolTip() == "Desligar o HDR de Aurora 27"
    assert _quadros(painel)[0].rect().contains(novo.geometry())
    _clicar(novo)
    assert painel.pedidos[-1] == MenuAction("set_hdr", False, "a")


@pytest.mark.parametrize("visual", VISUAIS)
def test_arrastando_o_brilho_nada_muda_de_tamanho_enquanto_o_hdr_troca(abrir, visual):
    painel = abrir(visual, TRES)
    quadros, botao = _quadros(painel), _botoes(painel)[0]
    brilho = painel._sliders["b"][0]
    _clicar(botao)
    brilho.setSliderDown(True)
    antes = (
        painel.sizeHint(),
        [q.geometry() for q in quadros],
        botao.geometry(),
        brilho.geometry(),
    )
    ligado = tuple(
        replace(m, hdr=True, sdr=55) if m.device_name == "a" else m for m in painel.estado.monitors
    )
    _chega(painel, monitors=ligado, terminou=("a",))
    assert _quadros(painel) == quadros and "a" not in painel._sdr_rows  # a linha "SDR" espera
    assert (
        painel.sizeHint(),
        [q.geometry() for q in quadros],
        botao.geometry(),
        brilho.geometry(),
    ) == antes
    assert brilho.isSliderDown()
    assert botao.property("active") is True and not botao.property(
        "busy"
    )  # o botão já mostra o novo
    brilho.setSliderDown(False)
    _chega(painel, monitors=_relido(painel))
    assert "a" in painel._sdr_rows  # soltou: agora a linha aparece
    assert _botoes(painel)[0].property("active") is True


# -- C6: vinculados, um botão para todos --


@pytest.mark.parametrize("visual", VISUAIS)
def test_vinculados_um_botao_liga_todos_os_que_aceitam(abrir, visual):
    painel = abrir(visual, TRES)
    painel.link.setChecked(True)
    QApplication.processEvents()
    quadro = _quadro_de_todos(painel)
    botao = quadro.hdr_button
    assert quadro.isVisible() and botao.isVisible() and quadro.title.text() == "Todos os monitores"
    assert quadro.findChildren(QPushButton) == [botao]
    assert (botao.text(), botao.objectName()) == ("HDR", "chipBtn")
    assert not botao.property("active")  # um ligado e um desligado: apagado
    assert botao.toolTip() == botao.accessibleName() == "Ligar o HDR de Aurora 27 e Cometa 32"
    assert quadro.rect().contains(botao.geometry())
    assert botao.width() >= 24 and botao.height() >= 24
    _clicar(botao)
    # "Brisa 22" não aceita e não recebe pedido; "Cometa 32" já está ligado.
    assert painel.pedidos == [MenuAction("set_hdr", True, "a")]
    assert botao.property("busy") is True
    _clicar(botao)
    assert len(painel.pedidos) == 1
    _chega(painel, monitors=_relido(painel, a=True), terminou=("a",))
    botao = _quadro_de_todos(painel).hdr_button
    assert botao.property("active") is True and not botao.property("busy")  # todos ligados: aceso
    assert botao.toolTip() == "Desligar o HDR de Aurora 27 e Cometa 32"
    _clicar(botao)
    assert painel.pedidos[1:] == [
        MenuAction("set_hdr", False, "a"),
        MenuAction("set_hdr", False, "c"),
    ]


@pytest.mark.parametrize("visual", VISUAIS)
def test_vinculados_o_botao_fica_ocupado_ate_o_ultimo_monitor_responder(abrir, visual):
    monitores = (_monitor("a", "Aurora 27", False), _monitor("c", "Cometa 32", False))
    painel = abrir(visual, monitores)
    painel.link.setChecked(True)
    botao = _quadro_de_todos(painel).hdr_button
    _clicar(botao)
    assert painel.pedidos == [MenuAction("set_hdr", True, "a"), MenuAction("set_hdr", True, "c")]
    _chega(painel, monitors=_relido(painel, a=True), terminou=("a",))
    assert botao.property("busy") is True and not botao.property("active")
    _chega(painel, monitors=_relido(painel, c=True), terminou=("c",))
    assert not botao.property("busy") and botao.property("active") is True
    # Ao desligar, o Windows recusa o primeiro: o segundo continua esperando a resposta dele.
    _clicar(botao)
    assert painel.pedidos[2:] == [
        MenuAction("set_hdr", False, "a"),
        MenuAction("set_hdr", False, "c"),
    ]
    _chega(
        painel,
        monitors=_relido(painel),
        status_message="Aurora 27: O Windows recusou desligar o HDR",
        terminou=("a",),
    )
    assert botao.property("busy") is True and list(painel._hdr_busy) == ["c"]
    _chega(painel, monitors=_relido(painel, c=False), status_message="", terminou=("c",))
    assert not botao.property("busy") and not botao.property("active")  # um ligado, um não: apagado
    assert botao.toolTip() == "Ligar o HDR de Aurora 27 e Cometa 32"


@pytest.mark.parametrize("visual", VISUAIS)
def test_vinculados_sem_nenhum_que_aceite_nao_ha_botao(abrir, visual):
    painel = abrir(visual, SEM_HDR)
    painel.link.setChecked(True)
    QApplication.processEvents()
    quadro = _quadro_de_todos(painel)
    assert quadro.hdr_button is None and quadro.findChildren(QPushButton) == []
    assert quadro.title.contentsRect().width() == quadro.title.width()
    com = abrir(visual, TRES)
    com.link.setChecked(True)
    QApplication.processEvents()
    assert _quadro_de_todos(com).geometry() == quadro.geometry()  # o botão não muda o quadro único
    assert com.sizeHint() == painel.sizeHint()


@pytest.mark.parametrize("visual", VISUAIS)
def test_um_monitor_so_tem_o_botao_e_nao_tem_o_de_todos(abrir, visual):
    painel = abrir(visual, (_monitor("a", "Aurora 27", True, sdr=40),))
    assert _botoes(painel)[0].property("active") is True
    assert painel._group is None
    assert len(painel._pages["monitors"].findChildren(QPushButton, "chipBtn")) == 1


# -- C5, com o serviço e o laço de E/S de verdade: a conta de pedidos de HDR atendidos --


def _servico():
    """`DisplayService` de verdade sobre o Windows falso do F1; anota cada estado que ele monta."""
    windows = windows_falso.pc()
    feito = windows_falso.service(windows)
    vistos = []  # (conta, HDR de cada monitor), a cada mudança do estado
    de_verdade = feito._update

    def anotar(**mudou):
        de_verdade(**mudou)
        vistos.append((dict(feito.state.hdr_done), windows_falso.states(feito.state.monitors)))

    feito._update = anotar
    return windows, feito, vistos


def test_o_servico_conta_o_pedido_que_deu_certo_ja_com_a_lista_relida():
    windows, feito, vistos = _servico()
    assert feito.state.hdr_done == {}
    antes = feito.state.hdr_done
    windows_falso.run(feito, MenuAction("set_hdr", True, "D1"))
    assert feito.state.hdr_done == {"D1": 1} and feito.state.hdr_done is not antes
    assert antes == {}  # um dicionário novo a cada mudança: o de antes não foi mexido
    # O painel nunca vê a conta nova com a lista velha.
    assert all(hdr["D1"] is True for conta, hdr in vistos if conta.get("D1"))
    assert any(conta.get("D1") for conta, _ in vistos)
    windows_falso.run(feito, MenuAction("set_hdr", False, "D2"))
    assert feito.state.hdr_done == {"D1": 1, "D2": 1}


def test_o_servico_conta_a_recusa_e_a_recusa_repetida():
    windows, feito, _ = _servico()
    windows.refuse = True
    windows_falso.run(feito, MenuAction("set_hdr", True, "D1"))
    primeiro = feito.state.status_message
    assert (feito.state.hdr_done, primeiro) == ({"D1": 1}, "LG: O Windows recusou ligar o HDR")
    windows_falso.run(feito, MenuAction("set_hdr", True, "D1"))
    assert feito.state.hdr_done == {"D1": 2}
    assert feito.state.status_message == primeiro  # o mesmo texto: só a conta distingue
    assert windows_falso.states(feito.state.monitors)["D1"] is False


def test_o_servico_conta_quando_o_windows_nao_confirma():
    windows, feito, vistos = _servico()
    windows.lag = 10_000
    windows_falso.run(feito, MenuAction("set_hdr", True, "D1"))
    assert feito.state.hdr_done == {"D1": 1}
    assert feito.state.status_message == "LG: O Windows não confirmou a troca do HDR"


def test_o_servico_conta_quando_o_monitor_some():
    windows, feito, vistos = _servico()
    del windows.screens[0]
    del feito.manager.backend.screens[0]
    windows_falso.run(feito, MenuAction("set_hdr", True, "D1"))
    assert feito.state.hdr_done == {"D1": 1}
    assert all("D1" not in hdr for conta, hdr in vistos if conta.get("D1"))  # já sem o monitor


def test_releitura_e_brilho_nao_entram_na_conta():
    windows, feito, _ = _servico()
    windows_falso.run(feito, MenuAction("set_hdr", True, "D1"))
    conta = feito.state.hdr_done
    for acao in (
        MenuAction("refresh_monitors"),
        MenuAction("set_monitor_brightness", 40, "D1"),
        MenuAction("set_all_brightness", 30),
        MenuAction("refresh_levels"),
    ):
        windows_falso.run(feito, acao)
        assert feito.state.hdr_done is conta, acao.kind
    feito.locked = True  # tela bloqueada: o pedido nem entra na fila
    feito.submit(MenuAction("set_hdr", False, "D1"))
    assert feito.state.hdr_done == {"D1": 1}


@pytest.mark.parametrize("visual", VISUAIS)
def test_painel_e_servico_juntos_a_recusa_repetida_solta_o_botao_na_hora(abrir, visual):
    windows, feito, _ = _servico()
    painel = abrir(visual, ())
    painel.apply_state(feito.state)
    QApplication.processEvents()
    botao = _botoes(painel)[0]
    assert [b is not None for b in _botoes(painel)] == [True, True, False]  # LG, Acer; Dell não
    ocupado = []

    def atender(acao):
        """O que o app faz: o serviço atende na thread dele e o painel recebe o estado novo."""
        ocupado.append(botao.property("busy"))
        windows_falso.run(feito, acao)

    windows.refuse = True
    for vez in (1, 2, 3):  # três recusas seguidas, com o mesmo texto
        painel.pedidos.clear()
        _clicar(botao)
        assert painel.pedidos == [MenuAction("set_hdr", True, "D1")]
        assert botao.property("busy") is True
        # Um brilho que deu certo e uma bateria nova no meio: ainda não é a resposta.
        windows_falso.run(feito, MenuAction("set_monitor_brightness", 40 + vez, "D2"))
        painel.apply_state(feito.state)
        assert botao.property("busy") is True
        atender(painel.pedidos[0])
        painel.apply_state(feito.state)
        assert feito.state.status_message == "LG: O Windows recusou ligar o HDR"
        assert feito.state.hdr_done == {"D1": vez}
        assert not botao.property("busy") and not botao.property("active")
        assert not painel._hdr_timer.isActive()
    windows.refuse = False
    painel.pedidos.clear()
    _clicar(botao)
    atender(painel.pedidos[0])
    painel.apply_state(feito.state)
    QApplication.processEvents()
    botao = _botoes(painel)[0]
    assert botao.property("active") is True and not botao.property("busy")
    assert ocupado == [True] * 4
