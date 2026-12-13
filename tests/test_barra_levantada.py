"""Barra em auto-ocultar levantada com o painel aberto, e o fechamento do painel sem ativação.

Tudo com um Windows de mentira (`FakeFocus`): nenhum teste mexe no primeiro plano, no mouse ou
no teclado de verdade.
"""

import pytest
from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtWidgets import QApplication, QLabel

from desk_ctrl import taskbar_focus
from desk_ctrl.taskbar import Rect, TaskbarInfo
from desk_ctrl.taskbar_focus import (
    CLOSE_CLICK,
    CLOSE_ESC,
    CLOSE_FOREGROUND,
    CLOSE_TOGGLE,
    VK_ESCAPE,
    VK_LBUTTON,
    VK_MBUTTON,
    VK_RBUTTON,
    BarKeeper,
    NullFocus,
    Win32Focus,
)
from desk_ctrl.tray import AppState
from desk_ctrl.ui_qt import DeskCtrlFlyout, area_without_taskbar, compute_popup_position

BAR = 100  # Shell_TrayWnd
SECOND_BAR = 101  # Shell_SecondaryTrayWnd
PREVIOUS = 200  # janela em primeiro plano antes de abrir
OTHER = 300  # outra janela qualquer
WIDGET = Rect(1000, 1400, 1100, 1440)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


class FakeFocus(NullFocus):
    """O Windows de mentira: registra o que o painel pediu."""

    def __init__(self, autohide=True, foreground=PREVIOUS, allow=True):
        self._autohide = autohide
        self.current = foreground
        self.allow = allow
        self.alive = {BAR, SECOND_BAR, PREVIOUS, OTHER}
        self.hidden: set[int] = set()  # existem, mas invisíveis
        self.minimized: set[int] = set()
        self.down: set[int] = set()
        self.taps: set[int] = set()  # apertou e soltou entre duas consultas (bit 0x0001)
        self.cursor: tuple[int, int] | None = (0, 0)
        self.calls: list[tuple] = []
        self.callback = None
        self.hooks = 0

    def foreground(self):
        return self.current

    def set_foreground(self, hwnd):
        self.calls.append(("foreground", hwnd))
        if self.allow:
            self.current = hwnd
        return self.allow

    def restore_foreground(self, hwnd):
        self.calls.append(("restore", hwnd))
        return self.set_foreground(hwnd)

    def is_window(self, hwnd):
        return hwnd in self.alive

    def is_visible(self, hwnd):
        return hwnd in self.alive and hwnd not in self.hidden

    def is_iconic(self, hwnd):
        return hwnd in self.minimized

    def class_name(self, hwnd):
        return {BAR: "Shell_TrayWnd", SECOND_BAR: "Shell_SecondaryTrayWnd"}.get(hwnd, "App")

    def taskbar_hwnd(self):
        return BAR

    def autohide(self):
        return self._autohide

    def make_topmost(self, hwnd):
        self.calls.append(("topmost", hwnd))
        return True

    def key_state(self, vk):
        tapped = vk in self.taps
        self.taps.discard(vk)  # como no Windows, a consulta consome o "desde a última"
        return vk in self.down, tapped

    def cursor_pos(self):
        return self.cursor

    def hook_foreground(self, callback):
        self.callback = callback
        self.hooks += 1
        self.calls.append(("hook",))
        return "gancho"

    def unhook(self, handle):
        assert handle == "gancho"
        self.callback = None
        self.hooks -= 1
        self.calls.append(("unhook",))

    def forced_bar(self) -> bool:
        return ("foreground", BAR) in self.calls


def make(qapp, focus: FakeFocus, anchor: Rect | None = WIDGET) -> DeskCtrlFlyout:
    panel = DeskCtrlFlyout(lambda action: None, focus=focus)
    panel.anchor_finder = lambda: anchor
    panel.setGeometry(QRect(QPoint(900, 900), panel.fitted_size()))
    return panel


def opened(qapp, focus: FakeFocus, anchor: Rect | None = WIDGET) -> DeskCtrlFlyout:
    panel = make(qapp, focus, anchor)
    panel.open_panel()
    assert panel.isVisible()
    return panel


def inside(panel: DeskCtrlFlyout) -> tuple[int, int]:
    geo = panel.frameGeometry()
    return geo.x() + 10, geo.y() + 10


def press(qapp, panel: DeskCtrlFlyout, focus: FakeFocus, vk: int, pos=None) -> None:
    """Aperta (e solta) uma tecla ou botão, como o timer de 40 ms veria."""
    if pos is not None:
        focus.cursor = pos
    focus.down.add(vk)
    panel._poll_input()
    focus.down.discard(vk)
    panel._poll_input()
    qapp.processEvents()


# --- Janela ------------------------------------------------------------------------------------


def test_painel_nao_e_popup_e_nao_aceita_foco(qapp):
    panel = make(qapp, FakeFocus())
    flags = panel.windowFlags()
    # Os bits de Tool (0x0b) contêm os de Popup (0x09): o tipo é que conta.
    assert panel.windowType() == Qt.WindowType.Tool
    assert panel.windowType() != Qt.WindowType.Popup
    assert flags & Qt.WindowType.FramelessWindowHint
    assert flags & Qt.WindowType.WindowStaysOnTopHint
    assert flags & Qt.WindowType.WindowDoesNotAcceptFocus
    assert panel.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert panel.testAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips)
    assert panel.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)


def test_abrir_nao_ativa_o_painel(qapp, monkeypatch):
    called = []
    monkeypatch.setattr(DeskCtrlFlyout, "activateWindow", lambda self: called.append(1))
    panel = opened(qapp, FakeFocus())
    try:
        assert called == []
    finally:
        panel.hide()


def test_abrir_poe_o_painel_no_topo(qapp):
    focus = FakeFocus()
    panel = opened(qapp, focus)
    try:
        assert ("topmost", int(panel.winId())) in focus.calls
    finally:
        panel.hide()


# --- Barra levantada -------------------------------------------------------------------------


def test_com_auto_ocultar_a_barra_vira_o_primeiro_plano(qapp):
    focus = FakeFocus(autohide=True)
    panel = opened(qapp, focus)
    try:
        assert focus.forced_bar()
        assert focus.current == BAR
    finally:
        panel.hide()


def test_sem_auto_ocultar_nao_mexe_no_primeiro_plano(qapp):
    focus = FakeFocus(autohide=False)
    panel = opened(qapp, focus)
    try:
        assert not focus.forced_bar()
        assert focus.current == PREVIOUS
        assert ("hook",) in focus.calls  # o resto é igual: vigia ligada
    finally:
        panel.hide()


def test_barra_ja_em_primeiro_plano_nao_e_forcada(qapp):
    focus = FakeFocus(foreground=BAR)
    panel = opened(qapp, focus)
    try:
        assert not focus.forced_bar()
    finally:
        panel.hide()


def test_windows_que_nega_o_primeiro_plano_degrada_em_silencio(qapp):
    focus = FakeFocus(allow=False)
    panel = opened(qapp, focus)
    assert panel.isVisible()
    assert panel._keeper.forced is False  # vale o que o Windows respondeu, não o pedido
    press(qapp, panel, focus, VK_ESCAPE)  # Esc é um dos motivos que devolvem
    assert not panel.isVisible()
    assert focus.calls.count(("foreground", PREVIOUS)) == 0  # não mudou nada: não devolve


# --- Fechar ------------------------------------------------------------------------------------


def test_esc_fecha_e_devolve_o_primeiro_plano(qapp):
    focus = FakeFocus()
    panel = opened(qapp, focus)
    press(qapp, panel, focus, VK_ESCAPE)
    assert not panel.isVisible()
    assert focus.calls[-1] == ("foreground", PREVIOUS)
    assert focus.current == PREVIOUS


def test_esc_ja_apertado_na_abertura_nao_fecha(qapp):
    focus = FakeFocus()
    focus.down.add(VK_ESCAPE)
    panel = opened(qapp, focus)
    try:
        panel._poll_input()
        assert panel.isVisible()  # só a borda solto -> apertado conta
    finally:
        panel.hide()


@pytest.mark.parametrize("button", [VK_LBUTTON, VK_RBUTTON, VK_MBUTTON])
def test_clique_fora_fecha_sem_devolver(qapp, button):
    focus = FakeFocus()
    panel = opened(qapp, focus)
    press(qapp, panel, focus, button, pos=(5, 5))
    assert not panel.isVisible()
    assert ("foreground", PREVIOUS) not in focus.calls  # o usuário escolheu onde clicar


def test_clique_dentro_nao_fecha(qapp):
    focus = FakeFocus()
    panel = opened(qapp, focus)
    try:
        press(qapp, panel, focus, VK_LBUTTON, pos=inside(panel))
        assert panel.isVisible()
    finally:
        panel.hide()


def test_clique_fora_sem_widget_fecha(qapp):
    focus = FakeFocus()
    panel = opened(qapp, focus, anchor=None)
    press(qapp, panel, focus, VK_LBUTTON, pos=(1050, 1420))
    assert not panel.isVisible()


def test_outra_janela_em_primeiro_plano_fecha(qapp):
    focus = FakeFocus()
    panel = opened(qapp, focus)
    focus.callback(OTHER)
    qapp.processEvents()  # esconde fora do callback do Windows
    assert not panel.isVisible()
    assert ("foreground", PREVIOUS) not in focus.calls


@pytest.mark.parametrize("hwnd", [BAR, SECOND_BAR, 0])
def test_barra_em_primeiro_plano_nao_fecha(qapp, hwnd):
    focus = FakeFocus()
    panel = opened(qapp, focus)
    try:
        focus.callback(hwnd)
        qapp.processEvents()
        assert panel.isVisible()
    finally:
        panel.hide()


def test_o_proprio_painel_em_primeiro_plano_nao_fecha(qapp):
    focus = FakeFocus()
    panel = opened(qapp, focus)
    try:
        focus.callback(int(panel.winId()))
        qapp.processEvents()
        assert panel.isVisible()
    finally:
        panel.hide()


def test_gancho_e_timer_so_vivem_com_o_painel_aberto(qapp):
    focus = FakeFocus()
    panel = make(qapp, focus)
    assert focus.hooks == 0 and not panel._input_timer.isActive()
    panel.open_panel()
    assert focus.hooks == 1 and panel._input_timer.isActive()
    panel.hide()
    assert focus.hooks == 0 and not panel._input_timer.isActive()
    assert focus.callback is None


def test_janela_anterior_que_sumiu_nao_e_reativada(qapp):
    focus = FakeFocus()
    panel = opened(qapp, focus)
    focus.alive.discard(PREVIOUS)
    press(qapp, panel, focus, VK_ESCAPE)
    assert not panel.isVisible()
    assert ("foreground", PREVIOUS) not in focus.calls


def test_devolucao_usa_a_troca_que_funciona_sem_a_ultima_entrada(qapp):
    # Com a barra em primeiro plano, o Esc vai para o Explorer; um SetForegroundWindow simples
    # seria negado (o botão da janela só piscaria). A devolução usa `restore_foreground`.
    focus = FakeFocus()
    panel = opened(qapp, focus)
    press(qapp, panel, focus, VK_ESCAPE)
    assert ("restore", PREVIOUS) in focus.calls


@pytest.mark.parametrize("state", ["hidden", "minimized"])
def test_janela_anterior_invisivel_ou_minimizada_nao_e_reativada(qapp, state):
    # Ex.: o menu de ícones ocultos da bandeja, que se fecha sozinho depois do clique no ícone.
    focus = FakeFocus()
    panel = opened(qapp, focus)
    getattr(focus, state).add(PREVIOUS)
    press(qapp, panel, focus, VK_ESCAPE)
    assert not panel.isVisible()
    assert ("foreground", PREVIOUS) not in focus.calls
    assert ("restore", PREVIOUS) not in focus.calls


def tap(qapp, panel: DeskCtrlFlyout, focus: FakeFocus, vk: int, pos=None) -> None:
    """Aperto e soltura entre duas consultas (toque do touchpad): só o bit 0x0001 mostra."""
    if pos is not None:
        focus.cursor = pos
    focus.taps.add(vk)
    panel._poll_input()
    qapp.processEvents()


def test_toque_rapido_fora_fecha(qapp):
    focus = FakeFocus()
    panel = opened(qapp, focus)
    tap(qapp, panel, focus, VK_LBUTTON, pos=(5, 5))
    assert not panel.isVisible()


def test_esc_rapido_fecha(qapp):
    focus = FakeFocus()
    panel = opened(qapp, focus)
    tap(qapp, panel, focus, VK_ESCAPE)
    assert not panel.isVisible()


def test_toque_rapido_dentro_ou_no_widget_nao_fecha(qapp):
    focus = FakeFocus()
    panel = opened(qapp, focus)
    try:
        tap(qapp, panel, focus, VK_LBUTTON, pos=inside(panel))
        tap(qapp, panel, focus, VK_LBUTTON, pos=(1050, 1420))
        assert panel.isVisible()
    finally:
        panel.hide()


def test_clique_que_abriu_o_painel_nao_conta_como_toque(qapp):
    # O clique no widget (fora do painel, que ainda não existia) deixou o bit 0x0001 ligado.
    focus = FakeFocus()
    focus.cursor = (5, 5)
    focus.taps.update({VK_LBUTTON, VK_ESCAPE})
    panel = opened(qapp, focus)
    try:
        panel._poll_input()
        assert panel.isVisible()
    finally:
        panel.hide()


def test_sem_auto_ocultar_esc_nao_mexe_no_primeiro_plano(qapp):
    focus = FakeFocus(autohide=False)
    panel = opened(qapp, focus)
    press(qapp, panel, focus, VK_ESCAPE)
    assert not panel.isVisible()
    assert not any(c[0] == "foreground" for c in focus.calls)


def test_hide_por_codigo_nao_devolve(qapp):
    focus = FakeFocus()
    panel = opened(qapp, focus)
    panel.hide()
    assert ("foreground", PREVIOUS) not in focus.calls
    assert focus.hooks == 0


# --- A vigia sozinha ---------------------------------------------------------------------------


def test_vigia_anterior_era_a_barra_nao_devolve():
    focus = FakeFocus(foreground=SECOND_BAR)
    closed: list[str] = []
    keeper = BarKeeper(focus, closed.append)
    keeper.remember_foreground()
    keeper.opened(55)
    assert keeper.forced  # a barra principal foi posta em primeiro plano
    keeper.closed(CLOSE_TOGGLE)
    assert ("foreground", SECOND_BAR) not in focus.calls


def test_vigia_fechada_ignora_eventos_atrasados():
    focus = FakeFocus()
    closed: list[str] = []
    keeper = BarKeeper(focus, closed.append)
    keeper.remember_foreground()
    keeper.opened(55)
    callback = focus.callback
    keeper.closed(CLOSE_ESC)
    callback(OTHER)
    focus.down.add(VK_ESCAPE)
    keeper.poll(Rect(0, 0, 10, 10), None)
    assert closed == []


def test_vigia_motivos(qapp):
    focus = FakeFocus()
    closed: list[str] = []
    keeper = BarKeeper(focus, closed.append)
    keeper.remember_foreground()
    keeper.opened(55)
    focus.callback(OTHER)
    focus.cursor = (500, 500)
    focus.down.add(VK_LBUTTON)
    keeper.poll(Rect(0, 0, 10, 10), None)
    focus.down = {VK_ESCAPE}
    keeper.poll(Rect(0, 0, 10, 10), None)
    assert closed == [CLOSE_FOREGROUND, CLOSE_CLICK, CLOSE_ESC]


# --- A API de verdade, com um user32 de mentira -------------------------------------------------


class FakeUser32:
    def __init__(self, key_states=None, attach_ok=True):
        self.calls: list[tuple] = []
        self.key_states = key_states or {}
        self.attach_ok = attach_ok

    def GetForegroundWindow(self):
        return BAR

    def GetWindowThreadProcessId(self, hwnd, pid):
        self.calls.append(("owner", hwnd))
        return 7 if hwnd == BAR else 0

    def AttachThreadInput(self, attach, to, on):
        self.calls.append(("attach", attach, to, bool(on)))
        return self.attach_ok

    def SetForegroundWindow(self, hwnd):
        self.calls.append(("set", hwnd))
        return True

    def GetAsyncKeyState(self, vk):
        return self.key_states.get(vk, 0)


class FakeKernel32:
    def GetCurrentThreadId(self):
        return 3


def _win32(user32: FakeUser32) -> Win32Focus:
    focus = Win32Focus.__new__(Win32Focus)  # sem carregar DLL nenhuma
    focus._user32, focus._kernel32 = user32, FakeKernel32()
    return focus


def test_devolucao_liga_a_fila_de_entrada_ao_primeiro_plano_e_desliga_depois():
    user32 = FakeUser32()
    assert _win32(user32).restore_foreground(PREVIOUS) is True
    assert user32.calls == [
        ("owner", BAR),
        ("attach", 3, 7, True),
        ("set", PREVIOUS),
        ("attach", 3, 7, False),
    ]


def test_devolucao_sem_conseguir_ligar_a_fila_ainda_tenta_e_nao_desliga():
    user32 = FakeUser32(attach_ok=False)
    _win32(user32).restore_foreground(PREVIOUS)
    assert user32.calls[-1] == ("set", PREVIOUS)
    assert ("attach", 3, 7, False) not in user32.calls


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(0, (False, False)), (-32768, (True, False)), (1, (False, True)), (-32767, (True, True))],
)
def test_estado_da_tecla_le_os_dois_bits_numa_consulta(raw, expected):
    # GetAsyncKeyState devolve SHORT: 0x8000 é negativo.
    assert _win32(FakeUser32({VK_LBUTTON: raw})).key_state(VK_LBUTTON) == expected


def test_fora_da_tela_do_windows_nao_ha_api_real(qapp):
    assert type(taskbar_focus.default_focus()) is NullFocus  # testes em "offscreen"


# --- Lugar e tamanho do painel -----------------------------------------------------------------


def test_clique_no_widget_fecha_pelo_pedido_e_devolve_o_primeiro_plano(qapp):
    focus = FakeFocus()
    panel = opened(qapp, focus)
    press(qapp, panel, focus, VK_LBUTTON, pos=(1050, 1420))  # dentro do widget
    assert panel.isVisible()
    panel.close_panel()  # o clique do widget chega aqui
    assert not panel.isVisible()
    assert focus.calls[-1] == ("foreground", PREVIOUS)


def test_menu_de_modos_aberto_nao_fecha_o_painel(qapp):
    focus = FakeFocus()
    panel = opened(qapp, focus)
    try:
        menu = panel._mode_menu
        menu.popup(QPoint(100, 100))
        qapp.processEvents()
        focus.current = int(menu.winId())
        focus.callback(focus.current)
        qapp.processEvents()
        box = menu.frameGeometry()
        press(qapp, panel, focus, VK_LBUTTON, pos=(box.x() + 5, box.y() + 5))
        assert panel.isVisible()
        press(qapp, panel, focus, VK_LBUTTON, pos=(5, 5))
        assert not panel.isVisible() and not menu.isVisible()
    finally:
        panel.hide()


SCREEN = QRect(0, 0, 2560, 1440)


@pytest.mark.parametrize("bar_top", [1438, 1392])  # escondida e levantada
def test_painel_nao_cobre_a_barra_em_auto_ocultar(bar_top):
    bar = Rect(0, bar_top, 2560, bar_top + 48)
    info = TaskbarInfo(bar, bar, Rect(0, 0, 2560, 1440))
    area = area_without_taskbar(SCREEN, SCREEN, info)
    size = QRect(0, 0, 280, 300).size()
    anchor = QRect(2000, bar_top + 8, 120, 32)
    place = QRect(compute_popup_position(area, size, anchor), size)
    assert 1370 < place.bottom() < 1392


def test_painel_com_barra_em_cima_fica_abaixo_dela():
    bar = Rect(0, -46, 2560, 2)
    info = TaskbarInfo(bar, bar, Rect(0, 0, 2560, 1440))
    area = area_without_taskbar(SCREEN, SCREEN, info)
    size = QRect(0, 0, 280, 300).size()
    assert 48 <= compute_popup_position(area, size, QRect(2000, -38, 120, 32)).y() < 70


def test_sem_barra_conhecida_vale_a_area_util_do_windows():
    available = QRect(0, 0, 2560, 1392)
    assert area_without_taskbar(SCREEN, available, None) == available


def test_primeira_leitura_diz_procurando_e_depois_nenhum(qapp):
    panel = make(qapp, FakeFocus())

    def texts():
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        return {label.text() for label in panel.findChildren(QLabel)}

    panel.apply_state(AppState(finding_monitors=True, finding_batteries=True))
    assert {"Procurando monitores…", "Procurando baterias…"} <= texts()
    panel.apply_state(AppState())
    assert {"Nenhum monitor com controle de brilho", "Nenhuma bateria detectada"} <= texts()
