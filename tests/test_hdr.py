"""Ler e trocar o HDR, com um Windows falso: nada aqui fala com o monitor de verdade."""

import ctypes as ct
from contextlib import contextmanager
from ctypes import wintypes as w
from types import SimpleNamespace

import pytest

from desk_ctrl import display_service
from desk_ctrl.display_service import DisplayManager, DisplayService, FullBackend
from desk_ctrl.display_settings import DisplaySettings, MonitorPrefs
from desk_ctrl.hdr import WindowsHdr
from desk_ctrl.monitors_ddcci import MonitorInfo
from desk_ctrl.tray import MenuAction

UNKNOWN = 87  # ERROR_INVALID_PARAMETER: o Windows não conhece o pedido
# Lidos num PC de verdade: a LG aceita HDR (desligado), a Dell só cores amplas.
LG = {"flags15": 0b01010001, "mode": 0, "flags9": 0b0001}
LG_ON = {"flags15": 0b01110001, "mode": 2, "flags9": 0b0011}
DELL = {"flags15": 0b01000101, "mode": 0, "flags9": 0b0101}


def word(address, offset):
    return ct.c_uint32.from_address(address + offset)


class Screen:
    def __init__(self, device, adapter, target, flags15=0, mode=0, flags9=0):
        self.device, self.adapter, self.target = device, adapter, target
        self.flags15, self.mode, self.flags9 = flags15, mode, flags9


class Windows(FullBackend):
    """O `FullBackend` de verdade (`_target`, `_request`), com as chamadas do Windows falsas."""

    def __init__(self, *screens, modern=True, old=True):
        self.screens = list(screens)
        self.modern, self.old = modern, old  # conhece as consultas 15/16 e 9/10
        self.sent = []  # (pedido, (adaptador baixo, alto), alvo, valor, tamanho)
        self.refuse = False
        self.lag = 0  # leituras que ainda respondem o estado antigo depois do pedido
        self._late = None
        self.broken = False

    def sizes(self, flags, n, m):
        n.value, m.value = len(self.screens), 0
        return 5 if self.broken else 0

    def query(self, flags, n, paths, m, modes, topology):
        for i, screen in enumerate(self.screens):
            source, target = paths[i].sourceInfo, paths[i].targetInfo
            source.adapterId.LowPart, source.adapterId.HighPart = screen.adapter
            source.id = int(screen.device[-1])
            target.adapterId.LowPart, target.adapterId.HighPart = screen.adapter
            target.id = screen.target
        return 0

    def _screen(self, header):
        adapter = header.adapterId.LowPart, header.adapterId.HighPart
        return next(s for s in self.screens if s.adapter == adapter and s.target == header.id)

    def device(self, header):
        address, kind = ct.addressof(header), header.type
        if kind == 1:
            adapter = header.adapterId.LowPart, header.adapterId.HighPart
            screen = next(
                s for s in self.screens if s.adapter == adapter and int(s.device[-1]) == header.id
            )
            (w.WCHAR * 32).from_address(address + 20).value = screen.device
            return 0
        if kind == 15 and self.modern and header.size == 36:
            if self._late:
                if self.lag:
                    self.lag -= 1
                else:
                    self._late, late = None, self._late
                    late()
            screen = self._screen(header)
            word(address, 20).value, word(address, 32).value = screen.flags15, screen.mode
            return 0
        if kind == 9 and self.old and header.size == 32:
            word(address, 20).value = self._screen(header).flags9
            return 0
        return UNKNOWN

    def set_device(self, header):
        kind, value = header.type, word(ct.addressof(header), 20).value
        adapter = header.adapterId.LowPart, header.adapterId.HighPart
        self.sent.append((kind, adapter, header.id, value, header.size))
        if self.refuse:
            return 5
        screen = self._screen(header)

        def apply():
            on = value & 1
            screen.mode = 2 if on else 0
            screen.flags15 = screen.flags15 | 0b100000 if on else screen.flags15 & ~0b100000
            screen.flags9 = screen.flags9 | 0b10 if on else screen.flags9 & ~0b10

        if self.lag:
            self._late = apply
        else:
            apply()
        return 0


def pc(**kwargs):
    """Duas placas com o mesmo número de alvo, mais a tela do notebook na primeira."""
    return Windows(
        Screen("D1", (1, 0), 100, **LG),
        Screen("D2", (2, 7), 100, **LG_ON),
        Screen("D3", (1, 0), 200, **DELL),
        **kwargs,
    )


class Backend:
    """Brilho dos monitores D1, D2, D3 (DDC/CI falso)."""

    def __init__(self):
        self.screens = [(1, "D1", True, "LG", "id-1"), (2, "D2", False, "Acer", "id-2"),
                        (3, "D3", False, "Dell", "id-3")]  # fmt: skip

    def displays(self):
        yield from self.screens

    @contextmanager
    def physical(self, handle):
        yield [SimpleNamespace(hPhysicalMonitor=handle, szPhysicalMonitorDescription="")]

    def special_levels(self, paths):
        return {}

    def read(self, handle, code=0x10):
        return 0, 50, 100

    def read_sdr(self, device):
        return None


def manager(windows, settings=None, waits=None):
    settings = settings or DisplaySettings()
    return DisplayManager(
        lambda: settings,
        Backend(),
        hdr=None if windows is None else WindowsHdr(windows),
        retry_delay=0,
        sleep=(waits.append if waits is not None else lambda s: None),
    )


def service(windows, **kwargs):
    rgb = SimpleNamespace(can_restore_default=lambda: False, has_default_snapshot=lambda: False)
    made = DisplayService(
        DisplaySettings, manager(windows, **kwargs), rgb, SimpleNamespace(),
        sleep=lambda s: None,
    )  # fmt: skip
    run(made, MenuAction("refresh_monitors"))
    return made


def run(made, action):
    """O laço da thread de E/S de verdade, na thread do teste: um pedido e sai."""
    made.submit(action)
    made._queue.put(None)
    made._run()


def states(monitors):
    return {m.device_name: m.hdr for m in monitors}


# -- C1: ler


@pytest.mark.parametrize(
    ("screen", "expected"),
    [
        (LG, False),
        (LG_ON, True),
        (DELL, None),
        ({"flags15": 0b11000011, "mode": 1, "flags9": 0b0011}, None),  # cores amplas ligadas
        ({"flags15": 0b00010000, "mode": 1}, False),  # aceita HDR, mas está em WCG
    ],
)
def test_le_pela_consulta_15(screen, expected):
    assert WindowsHdr(Windows(Screen("D1", (1, 0), 100, **screen))).read("D1") is expected


@pytest.mark.parametrize(
    ("flags9", "expected"),
    [
        (0b0001, False),
        (0b0011, True),
        (0b0101, None),  # só cores amplas
        (0b0111, None),  # cores amplas ligadas
        (0b1001, None),  # HDR desativado à força
        (0b0000, None),
    ],
)
def test_le_pela_consulta_9_quando_a_15_nao_existe(flags9, expected):
    windows = Windows(Screen("D1", (1, 0), 100, flags9=flags9), modern=False)
    assert WindowsHdr(windows).read("D1") is expected


def test_sem_nenhuma_consulta_monitor_desconhecido_ou_falha_fica_sem_hdr():
    assert WindowsHdr(pc(modern=False, old=False)).read("D1") is None
    assert WindowsHdr(pc()).read("D9") is None
    broken = pc()
    broken.broken = True
    assert WindowsHdr(broken).read("D1") is None


def test_monitor_nasce_sem_hdr():
    assert MonitorInfo("D1", "LG", True, 50, 0, 100).hdr is None


def test_o_gerente_mostra_o_estado_de_cada_monitor_e_o_quick_update_rele():
    windows = pc()
    made = manager(windows)
    monitors = made.list_monitors()
    assert states(monitors) == {"D1": False, "D2": True, "D3": None}
    windows.screens[0].mode = 2  # ligado nas Configurações do Windows
    assert states(made.quick_update(monitors)) == {"D1": True, "D2": True, "D3": None}


def test_backend_injetado_sem_hdr_nao_toca_o_windows():
    made = manager(None)
    monitors = made.list_monitors()
    assert states(monitors) == {"D1": None, "D2": None, "D3": None}
    assert states(made.quick_update(monitors)) == states(monitors)
    with pytest.raises(OSError, match="HDR"):
        made.set_hdr("D1", True)


def test_o_hdr_de_verdade_so_nasce_junto_com_o_backend_de_verdade(monkeypatch):
    windows = pc()
    monkeypatch.setattr(display_service, "FullBackend", lambda: windows)
    made = DisplayManager(DisplaySettings)
    assert isinstance(made._hdr, WindowsHdr)
    assert made._hdr.read("D2") is True


def sem_tela_hdr():
    return Windows(
        Screen("D1", (1, 0), 100, **DELL), Screen("D2", (1, 0), 101), Screen("D3", (1, 0), 102)
    )  # fmt: skip


@pytest.mark.parametrize("make", [sem_tela_hdr, lambda: pc(modern=False, old=False)])
def test_pc_sem_nenhum_hdr_nao_tem_aviso(make):
    made = service(make())
    assert states(made.state.monitors) == {"D1": None, "D2": None, "D3": None}
    assert made.state.status_message == ""


# -- C2: trocar


@pytest.mark.parametrize(
    ("device", "on", "adapter", "target"),
    [("D1", True, (1, 0), 100), ("D2", False, (2, 7), 100)],
)
def test_manda_o_16_so_para_o_alvo_do_monitor(device, on, adapter, target):
    windows = pc()
    WindowsHdr(windows).write(device, on)
    assert windows.sent == [(16, adapter, target, int(on), 24)]


@pytest.mark.parametrize("on", [True, False])
def test_sem_a_consulta_15_usa_o_pedido_10(on):
    windows = pc(modern=False)
    WindowsHdr(windows).write("D1", on)
    assert windows.sent == [(10, (1, 0), 100, int(on), 24)]


@pytest.mark.parametrize("modern", [True, False])
def test_nao_manda_nada_a_monitor_que_nao_aceita_hdr(modern):
    windows = pc(modern=modern)
    with pytest.raises(OSError, match="não aceita HDR"):
        WindowsHdr(windows).write("D3", True)
    assert windows.sent == []


@pytest.mark.parametrize("on", [True, False])
def test_recusa_vira_oserror_em_portugues(on):
    windows = pc()
    windows.refuse = True
    with pytest.raises(OSError, match=f"O Windows recusou {'ligar' if on else 'desligar'} o HDR"):
        WindowsHdr(windows).write("D1", on)


def test_tela_duplicada_nao_tem_hdr_e_nao_recebe_pedido():
    windows = Windows(Screen("D1", (1, 0), 100, **LG), Screen("D1", (1, 0), 101, **LG))
    hdr = WindowsHdr(windows)
    assert hdr.read("D1") is None
    with pytest.raises(OSError, match="duplicada"):
        hdr.write("D1", True)
    assert windows.sent == []


# -- C3: reler e avisar


def test_o_clique_troca_so_um_e_o_painel_mostra_o_confirmado():
    windows = pc()
    made = service(windows)
    run(made, MenuAction("set_hdr", True, "D1"))
    assert states(made.state.monitors) == {"D1": True, "D2": True, "D3": None}
    assert made.state.status_message == ""
    run(made, MenuAction("set_hdr", False, "D2"))
    assert states(made.state.monitors) == {"D1": True, "D2": False, "D3": None}
    assert [sent[:3] for sent in windows.sent] == [(16, (1, 0), 100), (16, (2, 7), 100)]


def test_espera_o_windows_confirmar():
    windows, waits = pc(), []
    made = service(windows, waits=waits)
    waits.clear()
    windows.lag = 3
    run(made, MenuAction("set_hdr", True, "D1"))
    assert states(made.state.monitors)["D1"] is True
    assert made.state.status_message == ""
    assert waits == [0.1] * 3


def test_desiste_de_esperar_em_3_segundos_e_avisa():
    windows, waits = pc(), []
    made = service(windows, waits=waits)
    waits.clear()
    windows.lag = 10_000
    run(made, MenuAction("set_hdr", True, "D1"))
    assert sum(waits) == pytest.approx(3.0)
    assert made.state.status_message == "LG: O Windows não confirmou a troca do HDR"
    assert states(made.state.monitors)["D1"] is False


def test_recusa_vira_aviso_com_o_botao_no_estado_real():
    windows = pc()
    made = service(windows)
    windows.refuse = True
    seen = []
    made.on_state_changed = lambda: seen.append(made.state.status_message)
    run(made, MenuAction("set_hdr", False, "D2"))
    assert seen == ["Acer: O Windows recusou desligar o HDR"]
    assert states(made.state.monitors) == {"D1": False, "D2": True, "D3": None}


def test_monitor_desconectado_entre_o_clique_e_o_pedido_vira_aviso():
    windows = pc()
    made = service(windows)
    del windows.screens[0]
    del made.manager.backend.screens[0]
    run(made, MenuAction("set_hdr", True, "D1"))
    assert made.state.status_message == "LG: O monitor não está disponível"
    assert states(made.state.monitors) == {"D2": True, "D3": None}
    assert windows.sent == []


def test_monitor_duplicado_entre_o_clique_e_o_pedido_vira_aviso():
    windows = pc()
    made = service(windows)
    windows.screens.append(Screen("D1", (1, 0), 101, **LG))
    run(made, MenuAction("set_hdr", True, "D1"))
    assert "duplicada" in made.state.status_message
    assert states(made.state.monitors)["D1"] is None
    assert windows.sent == []


def test_o_aviso_usa_o_nome_dado_pelo_usuario():
    windows = pc()
    windows.refuse = True
    made = manager(windows, DisplaySettings(monitors={"id-1": MonitorPrefs(name="Principal")}))
    with pytest.raises(OSError, match="^Principal: O Windows recusou ligar o HDR$"):
        made.set_hdr("D1", True)


def test_tela_bloqueada_nao_troca_o_hdr():
    windows = pc()
    made = service(windows)
    made.locked = True
    made.submit(MenuAction("set_hdr", True, "D1"))
    assert made._queue.empty()
    assert windows.sent == []
