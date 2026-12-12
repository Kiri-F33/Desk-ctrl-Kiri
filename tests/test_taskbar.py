from desk_ctrl import taskbar
from desk_ctrl.taskbar import Rect, TaskbarInfo, widget_origin

MONITOR = Rect(0, 0, 2560, 1440)
BAR_SHOWN = Rect(0, 1392, 2560, 1440)
BAR_HIDDEN = Rect(0, 1438, 2560, 1486)  # medido no Windows 11 com a barra em auto-ocultar
TRAY = Rect(2286, 1392, 2560, 1440)


def test_rect_largura_e_altura():
    assert (BAR_SHOWN.width, BAR_SHOWN.height) == (2560, 48)


def test_origem_e_relativa_a_barra_a_esquerda_da_bandeja_e_centrada():
    info = TaskbarInfo(BAR_SHOWN, TRAY, MONITOR)
    x, y = widget_origin(info, 200, 32)
    assert x == TRAY.left - taskbar.GAP - 200
    assert y == (48 - 32) // 2  # coordenada dentro da barra, não da tela


def test_origem_nao_muda_com_a_barra_escondida_no_auto_ocultar():
    hidden_tray = Rect(2286, 1438, 2560, 1486)
    shown = widget_origin(TaskbarInfo(BAR_SHOWN, TRAY, MONITOR), 200, 32)
    hidden = widget_origin(TaskbarInfo(BAR_HIDDEN, hidden_tray, MONITOR), 200, 32)
    assert shown == hidden  # filho da barra: acompanha ela sem reposicionar


def test_origem_com_barra_que_nao_comeca_no_zero():
    bar = Rect(2560, 1032, 4480, 1080)  # monitor à direita
    info = TaskbarInfo(bar, Rect(4200, 1032, 4480, 1080), Rect(2560, 0, 4480, 1080))
    assert widget_origin(info, 100, 32)[0] == 4200 - 2560 - taskbar.GAP - 100


def test_origem_sem_bandeja_usa_a_borda_direita_da_barra():
    info = TaskbarInfo(BAR_SHOWN, Rect(2560, 1392, 2560, 1440), MONITOR)
    x, _ = widget_origin(info, 100, 32)
    assert x == 2560 - taskbar.GAP - 100


def test_find_taskbar_devolve_barra_horizontal_ou_none():
    info = taskbar.find_taskbar()
    assert info is None or (info.bar.width > info.bar.height and info.hwnd != 0)


def test_consultas_do_windows_devolvem_booleanos():
    assert isinstance(taskbar.taskbar_uses_light_theme(), bool)
    assert taskbar.window_alive(0) is False


def test_encaixar_janela_invalida_nao_levanta():
    assert taskbar.embed_in_taskbar(0, 0, 0, 0, 10, 10) is False


def test_dlls_do_windows_sao_configuradas_uma_vez_so():
    assert taskbar._user32() is taskbar._user32()
    assert taskbar._shcore() is taskbar._shcore()


def test_borda_e_espessura_da_barra():
    assert TaskbarInfo(BAR_SHOWN, TRAY, MONITOR).edge == "bottom"
    assert TaskbarInfo(BAR_HIDDEN, TRAY, MONITOR).edge == "bottom"  # escondida também
    top = TaskbarInfo(Rect(0, 0, 2560, 48), Rect(2286, 0, 2560, 48), MONITOR)
    assert top.edge == "top"
    assert TaskbarInfo(BAR_SHOWN, TRAY, MONITOR).thickness == 48
    big = TaskbarInfo(Rect(0, 2088, 3840, 2160), TRAY, Rect(0, 0, 3840, 2160), scale=1.5)
    assert big.thickness == 48  # 72 px físicos a 150%


def test_escala_do_monitor_real_e_um_numero_valido():
    info = taskbar.find_taskbar()
    if info is None:
        return  # sem barra horizontal nesta máquina
    assert 1.0 <= info.scale <= 5.0
    assert taskbar.monitor_scale(None) == 1.0  # monitor inválido: padrão


def test_redesenho_pede_wm_paint_ao_windows(monkeypatch):
    chamadas: list[tuple] = []

    class FakeUser32:
        def RedrawWindow(self, *args):  # noqa: N802 (nome da API do Windows)
            chamadas.append(args)
            return 1

    monkeypatch.setattr(taskbar, "_user32", lambda: FakeUser32())
    assert taskbar.redraw_window(1234) is True
    # O valor da API (RDW_INVALIDATE = 0x0001), não a constante do módulo: com flag 0 o Windows
    # não invalida nada e o widget volta a ficar preso no 1º desenho.
    assert chamadas == [(1234, None, None, 0x0001)]


def test_redesenho_de_janela_invalida_nao_levanta():
    assert taskbar.redraw_window(0) is False  # NULL nem chega ao Windows
    # Handle não nulo e inválido (ex.: a filha morreu junto com a barra num reinício do
    # Explorer): chega ao RedrawWindow de verdade, que falha, e a função devolve False.
    invalid = 0x7FFFFFFFFFF0
    assert not taskbar._user32().IsWindow(invalid)
    assert taskbar.redraw_window(invalid) is False
