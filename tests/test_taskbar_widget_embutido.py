"""Widget embutido na barra de tarefas: itens, tooltip, encaixe (`embed` falso) e cliques."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime  # noqa: E402

import pytest  # noqa: E402
from PySide6.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QEnterEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu  # noqa: E402

from desk_ctrl.battery import Device  # noqa: E402
from desk_ctrl.device_view import COLOR_LOW, GLYPHS
from desk_ctrl.monitor import MAX_DEVICES, DeviceStatus  # noqa: E402
from desk_ctrl.taskbar import Rect, TaskbarInfo, widget_origin  # noqa: E402
from desk_ctrl.taskbar_widget import (  # noqa: E402
    HEIGHT,
    LOW_ON_DARK,
    MAX_ITEMS,
    TEXT_ON_DARK,
    TEXT_ON_LIGHT,
    TaskbarWidget,
    build_items,
)

NOW = datetime(2026, 11, 29, 20, 30)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def st(id_: str = "A", name: str = "Mouse", level: int = 80, asleep: bool = False) -> DeviceStatus:
    return DeviceStatus(Device(id_, name, level), NOW, asleep)


def make_info(hwnd: int = 1001, scale: float = 1.0) -> TaskbarInfo:
    bar = Rect(0, 1000, 1920, 1048)
    tray = Rect(1600, 1000, 1920, 1048)
    return TaskbarInfo(bar, tray, Rect(0, 0, 1920, 1080), scale, hwnd)


class FakeEmbed:
    def __init__(self, result: bool = True) -> None:
        self.calls: list[tuple[int, ...]] = []
        self.result = result
        self.log: list[tuple[str, int]] | None = None  # (evento, largura), junto dos redesenhos

    def __call__(self, hwnd: int, taskbar: int, x: int, y: int, w: int, h: int) -> bool:
        self.calls.append((hwnd, taskbar, x, y, w, h))
        if self.log is not None:
            self.log.append(("embed", w))
        return self.result


class FakeRedraw:
    """Anota os pedidos de redesenho ao Windows, na mesma lista de eventos do encaixe."""

    def __init__(self, log: list[tuple[str, int]]) -> None:
        self.log = log

    def __call__(self, hwnd: int) -> bool:
        self.log.append(("redraw", hwnd))
        return True


class Env:
    """Estado mutável que os fakes consultam: o teste muda `info`/`light` entre os ticks."""

    def __init__(self) -> None:
        self.info: TaskbarInfo | None = make_info()
        self.light = False
        self.embed = FakeEmbed()
        self.log: list[tuple[str, int]] = []
        self.redraw = FakeRedraw(self.log)
        self.embed.log = self.log

    def redraws(self) -> int:
        return sum(1 for kind, _ in self.log if kind == "redraw")


@pytest.fixture
def env() -> Env:
    return Env()


@pytest.fixture
def widget(qapp, env):
    w = TaskbarWidget(
        finder=lambda: env.info,
        light_theme=lambda: env.light,
        embed=env.embed,
        interval_ms=100000,
        redraw=env.redraw,
    )
    yield w
    w.set_enabled(False)
    w.close()


# -- build_items / tooltip --


def test_build_items_texto_e_glifo():
    items = build_items([st(level=80)], 20, False)
    assert len(items) == 1
    assert items[0].text == "80%"
    assert items[0].glyph == GLYPHS["mouse"]


def test_build_items_cores_no_tema_escuro():
    statuses = [st("A", level=80), st("B", "Fone", 10), st("C", level=50, asleep=True)]
    items = build_items(statuses, 20, False)
    assert items[0].color == TEXT_ON_DARK
    assert items[1].color == LOW_ON_DARK
    assert items[2].color.alpha() < 255
    assert items[2].color.rgb() == TEXT_ON_DARK.rgb()


def test_tema_claro_usa_texto_escuro_e_vermelho_da_marca():
    items = build_items([st("A", level=80), st("B", level=10)], 20, True)
    assert items[0].color == TEXT_ON_LIGHT
    assert items[1].color == COLOR_LOW


def test_limita_a_sete_itens():
    statuses = [st(str(i), f"Mouse{i}", 50) for i in range(10)]
    assert len(build_items(statuses, 20, False)) == 7


def test_limite_do_widget_igual_ao_do_monitor():
    assert MAX_ITEMS == MAX_DEVICES


def test_janela_sem_foco_e_sem_moldura(widget):
    flags = widget.windowFlags()
    assert flags & Qt.WindowType.FramelessWindowHint
    assert flags & Qt.WindowType.WindowDoesNotAcceptFocus


# -- (a) encaixe com escala --


def test_tick_encaixa_com_tamanho_escalado_e_origem(widget, env):
    env.info = make_info(hwnd=4321, scale=1.5)
    widget.set_enabled(True)
    widget.set_statuses([st()])
    assert env.embed.calls, "embed não foi chamado"
    hwnd, taskbar, x, y, w, h = env.embed.calls[-1]
    assert taskbar == 4321
    assert hwnd == int(widget.winId())
    assert w == round(widget.width() * 1.5)
    assert h == round(HEIGHT * 1.5)
    assert (x, y) == widget_origin(env.info, w, h)


# -- (b) escondido, embed não chamado --


def test_sem_dispositivos_fica_escondido(widget, env):
    widget.set_enabled(True)
    widget.set_statuses([])
    assert not widget.isVisible()
    assert env.embed.calls == []


def test_desabilitado_fica_escondido(widget, env):
    widget.set_statuses([st()])
    widget.set_enabled(False)
    widget.tick()
    assert not widget.isVisible()
    assert env.embed.calls == []


def test_finder_none_esconde_sem_embed(widget, env):
    widget.set_enabled(True)
    widget.set_statuses([st()])
    assert widget.isVisible()
    env.embed.calls.clear()
    env.info = None
    widget.tick()  # não pode levantar exceção
    assert not widget.isVisible()
    assert env.embed.calls == []


# -- (c) Explorer reiniciado --


def test_outro_hwnd_recria_janela_nativa(widget, env, monkeypatch):
    widget.set_enabled(True)
    widget.set_statuses([st()])
    assert widget._taskbar_hwnd == 1001

    recriou: list[bool] = []
    original = widget._recreate_native_window

    def spy() -> None:
        recriou.append(True)
        original()

    monkeypatch.setattr(widget, "_recreate_native_window", spy)
    env.embed.calls.clear()
    env.info = make_info(hwnd=2002)
    widget.tick()

    assert recriou == [True]
    assert env.embed.calls[-1][1] == 2002
    assert env.embed.calls[-1][0] == int(widget.winId())
    assert widget._taskbar_hwnd == 2002
    assert widget.isVisible()


def test_mesmo_hwnd_nao_recria(widget, env, monkeypatch):
    widget.set_enabled(True)
    widget.set_statuses([st()])
    chamadas: list[bool] = []
    monkeypatch.setattr(widget, "_recreate_native_window", lambda: chamadas.append(True))
    widget.tick()
    assert chamadas == []


# -- embed falhou --


def test_embed_false_nao_grava_hwnd_e_tenta_de_novo(widget, env):
    env.embed.result = False
    widget.set_enabled(True)
    widget.set_statuses([st()])
    assert widget._taskbar_hwnd == 0
    antes = len(env.embed.calls)
    widget.tick()
    assert len(env.embed.calls) == antes + 1
    env.embed.result = True
    widget.tick()
    assert widget._taskbar_hwnd == 1001


# -- (d) tema --


def test_troca_de_tema_refaz_as_cores(widget, env):
    widget.set_enabled(True)
    widget.set_statuses([st(level=80)])
    assert widget._items[0].color == TEXT_ON_DARK
    env.light = True
    widget.tick()
    assert widget._items[0].color == TEXT_ON_LIGHT
    env.light = False
    widget.tick()
    assert widget._items[0].color == TEXT_ON_DARK


# -- (e) cliques --


class FakeMenu(QMenu):
    def __init__(self) -> None:
        super().__init__()
        self.execs = 0

    def exec(self, *args, **kwargs):
        self.execs += 1


def test_clique_esquerdo_emite_clicked(widget):
    widget.set_enabled(True)
    widget.set_statuses([st()])
    recebidos: list[bool] = []
    widget.clicked.connect(lambda: recebidos.append(True))
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
    assert recebidos == [True]


def test_clique_direito_abre_menu_sem_emitir(widget):
    widget.set_enabled(True)
    widget.set_statuses([st()])
    menu = FakeMenu()
    widget.set_menu(menu)
    recebidos: list[bool] = []
    widget.clicked.connect(lambda: recebidos.append(True))
    QTest.mouseClick(widget, Qt.MouseButton.RightButton)
    assert menu.execs == 1
    assert recebidos == []


def test_clique_direito_sem_menu_nao_quebra(widget):
    widget.set_enabled(True)
    widget.set_statuses([st()])
    QTest.mouseClick(widget, Qt.MouseButton.RightButton)


# -- (f) tamanho --


def test_largura_cresce_com_dispositivos_e_altura_e_fixa(widget):
    larguras = []
    for n in (1, 2, 3):
        widget.set_statuses([st(str(i), f"Mouse{i}", 50) for i in range(n)])
        larguras.append(widget.width())
        assert widget.height() == HEIGHT
    assert larguras[0] < larguras[1] < larguras[2]


# -- (g) redesenho com o widget encaixado --
# Encaixada como filha da barra, a janela em camada não mostra o que o update() do Qt desenha:
# a tela ficava presa na primeira leitura (15% no widget, 56% no painel). Toda mudança do que
# aparece tem de pedir o redesenho ao Windows.


@pytest.fixture
def encaixado(widget, env):
    widget.set_enabled(True)
    widget.set_statuses([st(level=15)])
    assert widget.global_rect() is not None
    env.log.clear()
    return widget


def test_novo_valor_encaixado_pede_redesenho(encaixado, env):
    encaixado.set_statuses([st(level=57)])
    hwnd = int(encaixado.winId())
    assert env.log == [("redraw", hwnd), ("embed", encaixado.width())]


def test_largura_nova_redesenha_depois_do_reencaixe(encaixado, env):
    hwnd = int(encaixado.winId())
    encaixado.set_statuses([st("A", level=15), st("B", "Fone", 90)])
    # O redesenho que vale é o pedido depois do encaixe com a largura nova.
    assert env.log[-2:] == [("embed", encaixado.width()), ("redraw", hwnd)]


def test_troca_de_visual_encaixado_pede_redesenho(encaixado, env):
    encaixado.set_visual("classico")
    assert env.redraws() >= 1


def test_troca_de_tema_encaixado_pede_redesenho(encaixado, env):
    env.light = True
    encaixado.tick()
    assert env.redraws() >= 1


def test_hover_encaixado_pede_redesenho(encaixado, env):
    QApplication.sendEvent(encaixado, QEnterEvent(QPointF(1, 1), QPointF(1, 1), QPointF(1, 1)))
    assert env.redraws() == 1
    QApplication.sendEvent(encaixado, QEvent(QEvent.Type.Leave))
    assert env.redraws() == 2


def test_consulta_sem_mudanca_nao_redesenha(encaixado, env):
    for _ in range(3):
        encaixado.tick()
    assert env.redraws() == 0  # não redesenha a cada consulta da barra


def test_sem_encaixe_nao_pede_redesenho(widget, env):
    env.embed.result = False  # o Windows recusou: não é filha da barra
    widget.set_enabled(True)
    widget.set_statuses([st(level=15)])
    widget.set_statuses([st(level=57)])
    assert env.redraws() == 0


def test_desabilitado_nao_pede_redesenho(widget, env):
    widget.set_statuses([st(level=15)])
    widget.set_statuses([st(level=57)])
    widget.set_visual("classico")
    assert env.log == []


def test_desligado_depois_de_encaixado_nao_pede_redesenho(encaixado, env):
    """Modo bandeja: desligar esquece o encaixe; a leitura seguinte não redesenha a janela."""
    encaixado.set_enabled(False)
    assert not encaixado.isVisible()
    assert encaixado.global_rect() is None
    encaixado.set_statuses([st(level=33)])
    encaixado.set_visual("moderno")
    assert env.redraws() == 0


def test_primeiro_encaixe_pede_redesenho(widget, env):
    """O redesenho que a prova de tela mostra ser o que destrava a janela: o do 1º encaixe."""
    widget.set_enabled(True)
    widget.set_statuses([st(level=15)])
    hwnd = int(widget.winId())
    assert env.log[-2:] == [("embed", widget.width()), ("redraw", hwnd)]


@pytest.mark.parametrize(
    ("bar", "tray", "muda"),
    [
        # A bandeja cresce: o widget anda para a esquerda (outro x).
        (Rect(0, 1000, 1920, 1048), Rect(1500, 1000, 1920, 1048), 2),
        # A barra fica mais alta (ícones grandes): o widget desce dentro dela (outro y).
        (Rect(0, 980, 1920, 1048), Rect(1600, 980, 1920, 1048), 3),
    ],
    ids=["x", "y"],
)
def test_so_o_lugar_muda_pede_redesenho(encaixado, env, bar, tray, muda):
    """Mesma barra (mesmo HWND) e mesma largura; só o lugar do encaixe muda."""
    largura = encaixado.width()
    antes = env.embed.calls[-1]
    info = env.info
    env.info = TaskbarInfo(bar, tray, info.monitor, 1.0, info.hwnd)
    encaixado.tick()
    hwnd = int(encaixado.winId())
    depois = env.embed.calls[-1]
    assert depois[4:] == antes[4:]  # mesma largura e altura
    assert depois[muda] != antes[muda]
    assert [i for i in (2, 3) if depois[i] != antes[i]] == [muda]  # só essa coordenada
    assert env.log == [("embed", largura), ("redraw", hwnd)]


def test_barra_nova_redesenha_a_janela_nova(encaixado, env):
    """Explorer reiniciado: a janela recriada (HWND novo) também precisa do 1º redesenho.

    Lugar e largura iguais aos de antes: só a barra (e a nossa janela) é outra.
    """
    antigo = int(encaixado.winId())
    lugar = env.embed.calls[-1][2:]
    env.info = make_info(hwnd=2002)
    encaixado.tick()
    hwnd = int(encaixado.winId())
    assert hwnd != antigo  # a janela nativa foi recriada
    assert env.embed.calls[-1] == (hwnd, 2002, *lugar)
    assert env.log == [("embed", encaixado.width()), ("redraw", hwnd)]  # e não o HWND velho


def test_volta_da_bandeja_para_a_barra_pede_redesenho(encaixado, env):
    """Modo bandeja e de volta à barra: o reencaixe pede o redesenho com o valor novo."""
    encaixado.set_enabled(False)
    encaixado.set_statuses([st(level=16)])
    assert env.redraws() == 0
    lugar = env.embed.calls[-1][2:]
    encaixado.set_enabled(True)
    hwnd = int(encaixado.winId())
    assert env.embed.calls[-1][2:] == lugar  # mesmo lugar e largura: só a volta pede o redesenho
    assert env.log == [("embed", encaixado.width()), ("redraw", hwnd)]


def test_linha_de_nivel_so_no_moderno(qapp):
    from desk_ctrl.visual import VISUAL_CLASSICO, VISUAL_MODERNO

    def linha(visual, nivel):
        widget = TaskbarWidget(finder=lambda: None, light_theme=lambda: False, visual=visual)
        widget.set_statuses([st(level=nivel)])
        image = widget.grab().toImage()
        fim = widget._ends[0]
        return [image.pixelColor(x, 27).alpha() for x in (10, fim - 3)]

    assert linha(VISUAL_CLASSICO, 50) == [1, 1]
    cheia, vazia = linha(VISUAL_MODERNO, 50)
    assert cheia > 200 > vazia > 20
