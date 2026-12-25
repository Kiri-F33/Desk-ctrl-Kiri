"""App unificado: uma fonte de bateria, ícone/widget/painel iguais, instância única e encerramento.

Tudo com fakes: nenhum hardware, nenhuma janela na tela (Qt offscreen), nenhum registro real.
"""

import os
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QObject, QRect, Qt  # noqa: E402
from PySide6.QtNetwork import QLocalSocket  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QCheckBox, QPushButton, QSystemTrayIcon  # noqa: E402

from desk_ctrl import battery_unified as bu  # noqa: E402
from desk_ctrl import motion, ui_qt, unified  # noqa: E402
from desk_ctrl.app import DeskCtrlService  # noqa: E402
from desk_ctrl.battery import Device  # noqa: E402
from desk_ctrl.battery_common import BatteryReading  # noqa: E402
from desk_ctrl.config import (  # noqa: E402
    MODE_TASKBAR,
    MODE_TRAY,
    PANEL_CLASSICO,
    PANEL_NOVO,
    Config,
)
from desk_ctrl.identity import INSTANCE_SERVER_NAME  # noqa: E402
from desk_ctrl.monitors_ddcci import MonitorInfo  # noqa: E402
from desk_ctrl.taskbar import Rect  # noqa: E402
from desk_ctrl.taskbar_widget import TaskbarWidget  # noqa: E402
from desk_ctrl.tray import MenuAction  # noqa: E402
from desk_ctrl.ui_classic import ClassicFlyout  # noqa: E402
from desk_ctrl.ui_qt import BatteryRing, DeskCtrlFlyout, _DeviceIcon  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
MAIN_THREAD = threading.main_thread().ident

V9 = BatteryReading("mchose_v9", "MCHOSE V9 PRO", 80, "battery", True, "mchose")
X11 = BatteryReading("xenta", "Attack Shark X11", 55, "charging", True, "xenta")
GM2 = BatteryReading("bt:aabbccddeeff", "thinkplus-GM2 pro", 90, "battery", True, "bluetooth")
AK820 = Device("sonix:05AC:024F", "AJAZZ AK820 MAX", 61, via="2.4 GHz", kind="keyboard")
MONITOR = MonitorInfo("\\\\.\\DISPLAY1", "Monitor A", True, 40, 0, 100, "mon-a")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def wait_for(predicate, limit=5.0):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if predicate():
            return True
        QTest.qWait(10)
    return bool(predicate())


class FakeBase:
    """O `BatteryManager` do desk-ctrl: dono do X11 (Xenta). Anota em que thread é chamado."""

    def __init__(self, readings=(V9, X11)):
        self.readings = tuple(readings)
        self.threads = []
        self.stopped = False
        self.callback = None

    def start(self, callback):
        self.callback = callback

    def stop(self):
        self.stopped = True

    def refresh_on_demand(self):
        self.threads.append(threading.get_ident())
        return self.readings

    def current_readings(self):
        return self.readings


class FakeManager:
    def __init__(self):
        self.threads = []

    def list_monitors(self):
        self.threads.append(threading.get_ident())
        return (MONITOR,)

    def set_monitor_brightness(self, name, value):
        self.threads.append(threading.get_ident())

    def set_all_brightness(self, value):
        self.threads.append(threading.get_ident())
        return {MONITOR.device_name}


class FakeRgb:
    def __init__(self):
        self.threads = []

    def can_restore_default(self):
        return False

    def has_default_snapshot(self):
        return False

    def is_available(self):
        self.threads.append(threading.get_ident())
        return True

    def capture_snapshot_if_needed(self):
        self.threads.append(threading.get_ident())


class Harness:
    def __init__(
        self, qapp, monkeypatch, tmp_path, *, readings=(V9, X11), ak820=lambda: [AK820], cfg=None
    ):
        self.cfg = cfg or Config(mode=MODE_TRAY)
        self.base = FakeBase(readings)
        self.manager, self.rgb = FakeManager(), FakeRgb()
        self.ak_threads = []

        def ak_reader():
            self.ak_threads.append(threading.get_ident())
            return ak820()

        self.batteries = bu.UnifiedBatteries(
            self.base, bu.Ak820Source(ak_reader, min_gap_s=0, interval_s=lambda: 3600)
        )
        self.service = DeskCtrlService(self.manager, self.rgb, self.batteries)
        self.startup = {"enabled": False, "writes": []}
        self.widget = TaskbarWidget(
            finder=lambda: None,
            light_theme=lambda: False,
            embed=lambda *a: False,
            redraw=lambda hwnd: False,
        )
        self.saved = []
        self.quit_calls = []
        monkeypatch.setattr(QApplication, "quit", staticmethod(lambda: self.quit_calls.append(1)))
        self.host = unified.UnifiedApp(
            qapp,
            self.service,
            config_provider=lambda: self.cfg,
            config_saver=self.saved.append,
            config_reload=lambda: self.cfg,
            startup_reader=lambda: self.startup["enabled"],
            startup_writer=self._write_startup,
            server_name=f"deskctrl_test_{uuid4().hex}",
            widget=self.widget,
            dark_detector=lambda: True,
        )
        self.controller = self.host.controller

    @property
    def flyout(self):
        return self.host.flyout

    def _write_startup(self, enabled):
        self.startup["writes"].append(enabled)
        self.startup["enabled"] = enabled

    def start(self):
        self.host.start()

    def device_ids(self):
        return set(self.controller._icons)

    def close(self):
        if getattr(self, "_closed", False):
            return
        self._closed = True
        self.host.shutdown()
        self.controller._loop.stop(1.0)
        for icon in (*self.controller._icons.values(), self.controller._placeholder):
            if icon is not None:
                icon.hide()
        self.flyout.hide()
        self.widget.set_enabled(False)
        try:
            QApplication.instance().aboutToQuit.disconnect(self.host.shutdown)
        except (RuntimeError, TypeError):
            pass


@pytest.fixture
def make_app(qapp, monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))  # o snapshot RGB, nunca o real
    made = []

    def factory(**kwargs):
        harness = Harness(qapp, monkeypatch, tmp_path, **kwargs)
        made.append(harness)
        return harness

    yield factory
    for harness in made:
        harness.close()


def pill_for(flyout, key):
    return next(p for p in flyout.findChildren(BatteryRing) if p.reading.key == key)


# ---------- uma fonte, três telas ----------


def test_mesma_leitura_chega_ao_icone_ao_widget_e_ao_painel(make_app):
    app = make_app()
    app.start()
    assert wait_for(lambda: {"mchose_v9", "xenta", "sonix:05AC:024F"} <= app.device_ids())
    assert wait_for(lambda: len(app.widget._statuses) == 3)
    assert wait_for(lambda: len(app.flyout._battery_rings) == 3)

    tray_levels = {key: icon.toolTip() for key, icon in app.controller._icons.items()}
    assert "80%" in tray_levels["mchose_v9"]
    assert "55%" in tray_levels["xenta"] and "carregando" in tray_levels["xenta"]
    assert "61%" in tray_levels["sonix:05AC:024F"]
    widget_levels = {s.device.id: s.device.level for s in app.widget._statuses}
    assert widget_levels == {"mchose_v9": 80, "xenta": 55, "sonix:05AC:024F": 61}
    panel_levels = {p.reading.key: p.reading.percent for p in app.flyout._battery_rings}
    assert panel_levels == widget_levels  # os MESMOS dados nas três telas
    assert [r.key for r in app.service.state.batteries] == ["mchose_v9", "xenta", "sonix:05AC:024F"]


def test_mudanca_de_leitura_chega_as_tres_telas(make_app):
    app = make_app()
    app.start()
    assert wait_for(lambda: len(app.flyout._battery_rings) == 3)
    assert wait_for(lambda: len(app.controller._icons) == 3)  # o ícone chega depois do painel
    app.base.readings = (replace(V9, percent=77), X11)
    app.service.submit(MenuAction("refresh_batteries"))
    assert wait_for(lambda: "77%" in app.controller._icons["mchose_v9"].toolTip())
    assert wait_for(lambda: any(s.device.level == 77 for s in app.widget._statuses))
    assert wait_for(lambda: pill_for(app.flyout, "mchose_v9").reading.percent == 77)


def test_um_icone_por_aparelho_no_modo_bandeja(make_app):
    app = make_app(readings=(V9, X11, GM2))
    app.start()
    assert wait_for(lambda: len(app.controller._icons) == 4)
    assert app.device_ids() == {"mchose_v9", "xenta", "bt:aabbccddeeff", "sonix:05AC:024F"}
    assert all(icon.isVisible() for icon in app.controller._icons.values())
    assert not app.controller._placeholder.isVisible()


def test_modo_barra_liga_o_widget_e_esconde_os_icones(make_app):
    app = make_app(cfg=Config(mode=MODE_TASKBAR))
    app.start()
    assert wait_for(lambda: len(app.controller._icons) == 3)
    assert not any(icon.isVisible() for icon in app.controller._icons.values())
    assert app.widget._enabled is True


# ---------- cliques ----------


def test_clique_no_icone_e_no_widget_abre_e_fecha_o_mesmo_painel(make_app):
    app = make_app()
    app.start()
    assert wait_for(lambda: len(app.controller._icons) == 3)
    trigger = QSystemTrayIcon.ActivationReason.Trigger
    panels = {id(app.flyout)}

    app.controller._icons["mchose_v9"].activated.emit(trigger)
    assert app.flyout.isVisible()
    app.widget.clicked.emit()  # o widget fecha o painel que o ícone abriu
    assert not app.flyout.isVisible()
    app.flyout.last_hidden_at = float("-inf")
    app.widget.clicked.emit()
    assert app.flyout.isVisible()
    app.controller._icons["xenta"].activated.emit(trigger)  # e o ícone fecha o do widget
    assert not app.flyout.isVisible()
    assert panels == {id(app.flyout)}
    assert len(app.flyout.findChildren(BatteryRing)) == 3


def test_clique_com_o_botao_direito_nao_abre_o_painel(make_app):
    app = make_app()
    app.start()
    assert wait_for(lambda: len(app.controller._icons) == 3)
    app.controller._icons["xenta"].activated.emit(QSystemTrayIcon.ActivationReason.Context)
    assert not app.flyout.isVisible()


def test_sem_aparelho_o_icone_neutro_abre_o_painel(make_app):
    app = make_app(readings=(), ak820=lambda: [])
    app.start()
    assert wait_for(
        lambda: (
            app.controller._placeholder is not None
            and app.controller._placeholder.isVisible()
            and "nenhum" in app.controller._placeholder.toolTip()
        )
    )
    assert app.controller._icons == {}
    app.controller._placeholder.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
    assert app.flyout.isVisible()
    assert app.flyout.findChildren(BatteryRing) == []  # só o aviso; monitores e RGB seguem lá


def test_painel_abre_junto_de_onde_se_clicou(make_app, monkeypatch):
    app = make_app()
    app.start()
    assert wait_for(lambda: len(app.controller._icons) == 3)
    monkeypatch.setattr(QSystemTrayIcon, "geometry", lambda self: QRect(500, 570, 24, 24))
    app.controller._icons["xenta"].activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
    assert app.flyout.isVisible()
    from_icon = app.flyout.x()
    assert abs((from_icon + app.flyout.width() // 2) - 512) <= 1  # centrado no ícone
    app.flyout.hide()
    app.flyout.last_hidden_at = float("-inf")
    app.widget.global_rect = lambda: Rect(20, 570, 120, 600)
    app.widget.clicked.emit()
    assert app.flyout.isVisible()
    assert app.flyout.x() < from_icon  # agora junto do widget, mais à esquerda
    assert app.flyout.x() >= 8


def test_painel_muda_de_altura_e_lugar_num_passo_so(make_app):
    # Em dois passos (cresce, depois sobe) o painel pula na tela.
    app = make_app()
    app.host.show_panel(QRect(400, 570, 100, 24))
    flyout, seen = app.flyout, []
    bottom, before = flyout.geometry().bottom(), flyout.height()

    class Watch(QObject):
        def eventFilter(self, watched, event):  # noqa: N802
            if event.type() in (QEvent.Type.Move, QEvent.Type.Resize):
                seen.append(watched.geometry().bottom())
            return False

    watch = Watch()
    flyout.installEventFilter(watch)
    many = tuple(replace(V9, key=f"m{i}") for i in range(6))
    app.service._update(batteries=many)
    app.host.refresh_state()
    QApplication.processEvents()
    assert flyout.height() > before
    assert seen and set(seen) == {bottom}  # a base nunca sai do lugar


def test_abrir_painel_e_configuracoes_nao_pisca_janelas_soltas(make_app):
    # Um widget mostrado antes de ter pai vira uma janela do Windows e pisca na tela.
    app = make_app()
    app.start()
    shown = []

    class Watch(QObject):
        def eventFilter(self, watched, event):  # noqa: N802
            if event.type() == QEvent.Type.Show and watched.isWidgetType() and watched.isWindow():
                shown.append(type(watched).__name__)
            return False

    watch = Watch()
    QApplication.instance().installEventFilter(watch)
    try:
        app.host.show_panel()
        assert wait_for(lambda: app.flyout._sliders and app.flyout._battery_rings)
        app.host.open_settings()
        QApplication.processEvents()
    finally:
        QApplication.instance().removeEventFilter(watch)
    # O painel é uma janela só: nada em volta dele.
    assert sorted(set(shown) - {"TaskbarWidget"}) == ["DeskCtrlFlyout", "HubSettingsWindow"]


def test_reabrir_as_configuracoes_nao_acumula_janelas(make_app):
    app = make_app()
    gone = []
    for _ in range(3):
        app.host.open_settings()
        window = app.host.settings.window
        window.destroyed.connect(lambda *_: gone.append(1))
        window.close()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert len(gone) == 2  # só a última continua


# ---------- sem duplicar o receptor do X11, sem o AK820 derrubar nada ----------


def test_receptor_do_x11_nao_duplica(make_app, monkeypatch):
    chamadas = []

    def hid(backend=None, protocols=None):
        chamadas.append(protocols)
        return [AK820]  # o que o hid_battery devolveria só com o Sonix

    monkeypatch.setattr(bu, "read_hid_devices", hid)
    app = make_app(ak820=bu.read_ak820)
    app.start()
    assert wait_for(lambda: len(app.controller._icons) == 3)
    xentas = [k for k in app.controller._icons if k.startswith(("xenta", "sonix:1D57"))]
    assert xentas == ["xenta"]
    assert len([p for p in app.flyout.findChildren(BatteryRing) if "X11" in p.reading.name]) == 1
    assert chamadas and all(c == {"sonix"} for c in chamadas)


def test_falha_do_ak820_nao_afeta_os_outros(make_app):
    def quebra():
        raise OSError("hid.dll caiu")

    app = make_app(ak820=quebra)
    app.start()
    assert wait_for(lambda: app.device_ids() == {"mchose_v9", "xenta"})
    assert wait_for(lambda: len(app.flyout._battery_rings) == 2)
    assert "80%" in app.controller._icons["mchose_v9"].toolTip()
    assert app.service.state.status_message == ""  # a falha do AK820 não vira erro do app


def test_ak820_lento_nao_atrasa_os_outros(make_app):
    solta = threading.Event()

    def lento():
        solta.wait(5)
        return [AK820]

    app = make_app(ak820=lento)
    try:
        inicio = time.monotonic()
        app.start()
        assert wait_for(lambda: app.device_ids() == {"mchose_v9", "xenta"}, 3)
        assert time.monotonic() - inicio < 3
        assert "sonix:05AC:024F" not in app.device_ids()
        solta.set()
        assert wait_for(lambda: "sonix:05AC:024F" in app.device_ids())
    finally:
        solta.set()


# ---------- apelidos, ícones e ids ----------


def test_apelido_e_icone_escolhido_aparecem_no_painel_e_na_bandeja(make_app):
    cfg = Config(
        mode=MODE_TRAY,
        aliases={"mchose_v9": "Mouse da mesa", "xenta": "Mouse do sofá"},
        icons={"xenta": "speaker"},
    )
    app = make_app(cfg=cfg)
    app.start()
    assert wait_for(lambda: len(app.flyout._battery_rings) == 3)
    assert wait_for(lambda: len(app.device_ids()) == 3)  # a bandeja vem de outra thread
    v9 = pill_for(app.flyout, "mchose_v9")
    assert v9.reading.name == "Mouse da mesa"
    assert "Mouse da mesa" in v9.toolTip()
    assert v9.findChild(_DeviceIcon).source == "mchose"  # sem ícone escolhido: o do leitor
    x11 = pill_for(app.flyout, "xenta")
    assert x11.reading.name == "Mouse do sofá"
    assert x11.findChild(_DeviceIcon).source == "speaker"
    assert pill_for(app.flyout, "sonix:05AC:024F").reading.name == "AJAZZ AK820 MAX"
    assert "Mouse da mesa" in app.controller._icons["mchose_v9"].toolTip()
    assert "Mouse do sofá" in app.controller._icons["xenta"].toolTip()


def test_apelido_novo_salvo_nas_configuracoes_chega_ao_painel(make_app):
    app = make_app()
    app.start()
    assert wait_for(lambda: len(app.flyout._battery_rings) == 3)
    novo = replace(app.cfg, aliases={"mchose_v9": "Mouse renomeado"})
    app.cfg = novo
    app.host._on_settings_saved(novo, app.host.display)
    assert wait_for(lambda: pill_for(app.flyout, "mchose_v9").reading.name == "Mouse renomeado")


def test_trocar_o_painel_nas_configuracoes_vale_na_hora(make_app):
    app = make_app()
    app.start()
    novo = app.flyout
    assert type(novo) is DeskCtrlFlyout and wait_for(lambda: len(novo._battery_rings) == 3)
    app.host.show_panel()
    escolhas = ((PANEL_CLASSICO, ClassicFlyout), (PANEL_NOVO, DeskCtrlFlyout))
    for escolha, tipo in escolhas:
        antes = app.host.flyout
        fim = []
        antes.destroyed.connect(lambda *_, fim=fim: fim.append(1))
        app.cfg = replace(app.cfg, panel_style=escolha)
        app.host._on_settings_saved(app.cfg, app.host.display)
        painel = app.host.flyout
        assert type(painel) is tipo and painel is not antes and not painel.isVisible()
        assert painel._dark == antes._dark and len(painel._battery_rings) == 3
        assert wait_for(lambda fim=fim: bool(fim))  # o outro não fica guardado
        app.host.show_panel()
        assert painel.isVisible() and painel.size() == painel.fitted_size()
        app.host._on_settings_saved(app.cfg, app.host.display)
        assert app.host.flyout is painel  # salvar outra coisa não troca nada


def test_leitura_nova_no_meio_do_encolher_nao_prende_o_painel_grande(make_app, monkeypatch):
    app = make_app()
    app.start()
    assert wait_for(lambda: len(app.flyout._battery_rings) == 3)
    app.host.show_panel()
    painel = app.host.flyout
    normal, painel._body.floor = painel._body.floor, 420
    app.host._place_panel()
    assert painel.height() == 420
    monkeypatch.setattr(motion, "allowed", True)
    painel._body.floor = normal
    app.host._place_panel(shrink=True)  # outra aba, mais baixa
    assert painel.height() == 420 and painel._home.height() == painel.fitted_size().height()
    app.host._place_panel()  # uma leitura chegou com a janela ainda no caminho
    assert painel._home.height() == painel.fitted_size().height()
    assert wait_for(lambda: painel.size() == painel.fitted_size())


def test_o_painel_classico_ja_abre_quando_foi_o_escolhido(make_app):
    app = make_app(cfg=Config(panel_style=PANEL_CLASSICO))
    app.start()
    app.host.show_panel()
    assert type(app.host.flyout) is ClassicFlyout and app.host.flyout.isVisible()


def test_ids_sao_estaveis_entre_execucoes_e_nao_dependem_do_nome(make_app):
    primeira = make_app()
    primeira.start()
    assert wait_for(lambda: len(primeira.device_ids()) == 3)
    ids1 = primeira.device_ids()
    primeira.close()

    renomeado = tuple(replace(r, name=r.name + " (novo nome)") for r in (V9, X11))
    segunda = make_app(readings=renomeado)
    segunda.start()
    assert wait_for(lambda: len(segunda.device_ids()) == 3)
    assert segunda.device_ids() == ids1  # mesmo id, mesmo com outro nome

    dois = make_app(readings=(V9, replace(V9, key="mchose_v9_b")), ak820=lambda: [])
    dois.start()
    assert wait_for(lambda: len(dois.device_ids()) == 2)  # mesmo nome, ids diferentes: 2 aparelhos


# ---------- menu único ----------

MENU = [
    "Configurações",
    "Procurar atualização",  # escondido enquanto esta é a última
    "Desligar as telas",
    "Pausar brilho automático",  # escondido enquanto não há horário nem inatividade ligados
    "",
    "Sair",
]


def test_menu_e_o_mesmo_em_todos_os_icones_e_no_widget(make_app):
    app = make_app()
    app.start()
    assert wait_for(lambda: len(app.controller._icons) == 3)
    menu = app.controller.menu
    assert [a.text() for a in menu.actions()] == MENU
    assert all(icon.contextMenu() is menu for icon in app.controller._icons.values())
    assert app.controller._placeholder.contextMenu() is menu
    assert app.widget._menu is menu


def test_acoes_do_menu(make_app):
    app = make_app()
    app.start()
    acts = {a.text(): a for a in app.controller.menu.actions()}
    pause = acts["Pausar brilho automático"]
    assert not pause.isVisible()
    app.host._on_settings_saved(None, replace(app.host.display, idle_enabled=True))
    assert pause.isVisible()
    pause.trigger()
    assert app.host.automation.idle_paused and app.host.automation.schedule_paused
    app.host._on_settings_saved(None, replace(app.host.display, idle_enabled=False))
    assert not pause.isVisible() and not app.host.automation.idle_paused

    acts["Configurações"].trigger()
    assert app.host.settings.window is not None
    app.host.settings.window.close()


# ---------- sem histórico na interface ----------


def _textos(widget):
    from PySide6.QtWidgets import QLabel

    kinds = (QLabel, QPushButton, QCheckBox)
    return [w.text() for kind in kinds for w in widget.findChildren(kind)]


def test_nenhuma_tela_tem_historico(make_app):
    app = make_app()
    app.start()
    assert wait_for(lambda: len(app.flyout._battery_rings) == 3)
    app.host.show_panel()
    assert not any("istórico" in t for t in _textos(app.flyout))
    app.controller.settings_requested.emit()
    window = app.host.settings.window
    assert window is not None
    assert not hasattr(window, "history_check")
    assert not any("istórico" in t for t in _textos(window))
    assert "Desk-ctrl" in window.windowTitle()
    assert "BatteryHub" not in window.windowTitle()
    assert not any("BatteryHub" in t for t in _textos(window))
    window.close()


# ---------- E/S nunca na thread da interface ----------


def test_nenhuma_leitura_de_hardware_na_thread_da_interface(make_app):
    app = make_app()
    app.start()
    assert wait_for(lambda: len(app.controller._icons) == 3)
    app.service.submit(MenuAction("set_all_brightness", 50))
    app.service.submit(MenuAction("refresh_batteries"))
    assert wait_for(lambda: len(app.manager.threads) >= 2 and len(app.base.threads) >= 2)
    app.host.show_panel()
    app.host._poll_batteries()
    QTest.qWait(100)
    for registro in (app.manager.threads, app.base.threads, app.rgb.threads, app.ak_threads):
        assert registro
        assert MAIN_THREAD not in registro


def test_leitura_periodica_pede_so_ao_servico(make_app):
    app = make_app()
    submitted = []
    app.service.submit = submitted.append
    app.host._poll_batteries()
    assert submitted == [MenuAction("refresh_batteries", "silent")]
    assert app.host._poll.isActive()


# ---------- Sair ----------


def test_sair_encerra_todas_as_threads(make_app):
    app = make_app()
    app.start()
    assert wait_for(lambda: len(app.controller._icons) == 3)
    threads = [app.service.worker, app.batteries.ak820.thread, app.controller._loop._thread]
    assert all(t is not None and t.is_alive() for t in threads)
    sair = app.controller.menu.actions()[-1]
    assert sair.text() == "Sair"
    sair.trigger()
    assert wait_for(lambda: not any(t.is_alive() for t in threads), 3)
    assert app.base.stopped is True
    assert app.quit_calls == [1]
    assert not app.host._server.isListening()
    assert not app.flyout.isVisible()
    names = {t.name for t in threading.enumerate()}
    assert not names & {"desk-ctrl-io", "desk-ctrl-ak820", "ReadLoop"}
    app.host.shutdown()  # repetir não quebra nada


# ---------- instância única ----------


def test_segunda_instancia_mostra_o_painel_da_primeira(make_app):
    app = make_app()
    app.start()
    assert wait_for(lambda: len(app.controller._icons) == 3)
    assert app.host._server.isListening()
    name = app.host._server.serverName()
    script = (
        "import sys\n"
        "sys.path.insert(0, 'src')\n"
        "from desk_ctrl.unified import show_running_instance\n"
        # Prazo folgado: numa máquina lenta (CI) o meio segundo padrão às vezes não basta.
        "sys.exit(not show_running_instance(sys.argv[1], 5000))\n"
    )
    with subprocess.Popen([sys.executable, "-B", "-c", script, name], cwd=ROOT) as client:
        assert wait_for(lambda: client.poll() is not None, 10)
        assert client.returncode == 0
    assert wait_for(app.flyout.isVisible)


@pytest.mark.parametrize(("restam", "atendeu"), [(0, True), (1, False)])
def test_app_que_desliga_logo_depois_de_ler_conta_como_atendido(monkeypatch, restam, atendeu):
    """Quem recebe lê e desliga: às vezes isso chega antes da confirmação do envio."""

    class Socket(QLocalSocket):
        faltam = 1

        def connectToServer(self, name):
            pass

        def state(self):
            return QLocalSocket.LocalSocketState.ConnectedState

        def write(self, data):
            return len(data)

        def bytesToWrite(self):
            return self.faltam

        def waitForBytesWritten(self, ms):
            self.faltam = restam
            return False

    monkeypatch.setattr(ui_qt, "QLocalSocket", Socket)
    assert ui_qt.notify_existing_instance("deskctrl_test", 50) is atendeu

def test_pedido_do_instalador_fecha_o_app(make_app):
    app = make_app()
    app.start()
    quits = []
    app.controller.quit = lambda: quits.append(1)
    name = app.host._server.serverName()
    script = (
        "import sys\n"
        "sys.path.insert(0, 'src')\n"
        "from desk_ctrl.ui_qt import _QUIT_REQUEST, notify_existing_instance\n"
        "sys.exit(not notify_existing_instance(sys.argv[1], 1000, _QUIT_REQUEST))\n"
    )
    with subprocess.Popen([sys.executable, "-B", "-c", script, name], cwd=ROOT) as client:
        assert wait_for(lambda: client.poll() is not None, 10)
        assert client.returncode == 0
    assert wait_for(lambda: quits == [1])
    assert not app.flyout.isVisible()


@pytest.mark.parametrize("fecha_em, codigo", [(3.0, 0), (None, 1)])
def test_o_instalador_nao_espera_o_app_para_sempre(monkeypatch, fecha_em, codigo):
    """O instalador fica parado até o `--quit` terminar: com o app travado, ele tem de desistir."""
    agora, pedidos = [0.0], []

    class Aberta:
        def __init__(self):
            self.acquired = fecha_em is not None and agora[0] >= fecha_em

        def release(self):
            pass

    def pedir(name, timeout_ms, request):
        pedidos.append((name, request))
        agora[0] += timeout_ms / 1000
        return fecha_em is not None

    monkeypatch.setattr(unified, "SingleInstance", Aberta)
    monkeypatch.setattr(unified, "notify_existing_instance", pedir)
    monkeypatch.setattr(unified, "monotonic", lambda: agora[0])
    monkeypatch.setattr(
        unified, "time", SimpleNamespace(sleep=lambda s: agora.__setitem__(0, agora[0] + s))
    )
    assert unified.quit_running_instance() == codigo
    assert agora[0] <= 12
    assert set(pedidos) == {(INSTANCE_SERVER_NAME, ui_qt._QUIT_REQUEST)}
    assert codigo or len(pedidos) == 1  # pedido entregue não se repete


def test_segunda_execucao_nao_sobe_nada_e_chama_a_primeira(monkeypatch):
    chamadas = []

    class Ocupado:
        acquired = False

        def release(self):
            chamadas.append("release")

    def sem_qt(*args, **kwargs):
        raise AssertionError("a segunda instância não cria a interface")

    monkeypatch.setattr(unified, "SingleInstance", Ocupado)
    monkeypatch.setattr(unified, "show_running_instance", lambda *a: chamadas.append("mostrar"))
    monkeypatch.setattr(unified, "QApplication", sem_qt)
    monkeypatch.setattr(unified, "DisplayService", sem_qt)
    assert unified.run_unified() == 0
    assert chamadas == ["mostrar"]


def test_servidor_local_tem_nome_proprio():
    assert INSTANCE_SERVER_NAME == "Desk-ctrl_single_instance"
    assert unified.INSTANCE_SERVER_NAME == INSTANCE_SERVER_NAME


def test_partida_completa_com_o_servico_de_monitores(qapp, monkeypatch, tmp_path):
    """`run_unified` monta tudo e encerra; monitores, RGB e baterias são falsos."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    hosts = []

    class Service(unified.DisplayService):
        def __init__(self, settings, batteries):
            assert settings().theme == "system"  # antes de o app existir
            super().__init__(settings, FakeManager(), FakeRgb(), batteries, sleep=lambda s: None)

    class Host(unified.UnifiedApp):
        def __init__(self, app, service, system_window, updates, windows):
            super().__init__(
                app,
                service,
                system_window=system_window,
                startup_reader=lambda: False,
                server_name=None,
                widget=TaskbarWidget(finder=lambda: None, light_theme=lambda: False),
            )
            hosts.append(self)

    class Free:
        acquired = True

        def release(self):
            hosts.append("release")

    class App:
        def __new__(cls, args):
            return qapp

    def run():
        assert wait_for(lambda: hosts[0].flyout._sliders)
        hosts[0].flyout.settings_button.click()
        window = hosts[0].settings.window
        assert window.isVisible() and len(window.monitor_rows) == 1
        window.monitor_rows[0].name.setText("Mesa")
        window.close()  # grava o que ainda estava na espera
        key = MONITOR.monitor_id
        assert not window.isVisible() and hosts[0].display.monitors[key].name == "Mesa"
        assert unified.load_display_settings().monitors == hosts[0].display.monitors
        return 7

    monkeypatch.setattr(unified, "SingleInstance", Free)
    monkeypatch.setattr(unified, "QApplication", App)
    monkeypatch.setattr(unified.autostart, "migrate_old_name", lambda: False)  # registro real
    monkeypatch.setattr(unified, "set_app_user_model_id", lambda app_id: None)
    monkeypatch.setattr(unified, "DisplayService", Service)
    monkeypatch.setattr(unified, "UnifiedApp", Host)
    monkeypatch.setattr(
        unified,
        "UnifiedBatteries",
        lambda _base, _ak820: bu.UnifiedBatteries(
            FakeBase(), bu.Ak820Source(lambda: [AK820], min_gap_s=0)
        ),
    )
    monkeypatch.setattr(qapp, "exec", run, raising=False)
    try:
        assert unified.run_unified() == 7
    finally:
        hosts[0].controller._loop.stop(1.0)
        qapp.aboutToQuit.disconnect(hosts[0].shutdown)
    assert hosts[-1] == "release" and hosts[0].service._closing.is_set()


# ---------- fora da barra de tarefas ----------


def test_clique_no_aparelho_do_painel_tira_e_devolve_na_barra(make_app):
    app = make_app(cfg=Config(mode=MODE_TASKBAR))
    app.host._config_saver = lambda cfg: setattr(app, "cfg", cfg)
    app.start()
    assert wait_for(lambda: len(app.widget._statuses) == 3)
    assert wait_for(lambda: len(app.flyout._battery_rings) == 3)

    def click(key):
        QTest.mouseClick(pill_for(app.flyout, key), Qt.MouseButton.LeftButton)

    def on_bar():
        return {s.device.id for s in app.widget._statuses}

    click("xenta")
    assert app.cfg.off_bar == ["xenta"]
    assert on_bar() == {"mchose_v9", "sonix:05AC:024F"}
    assert pill_for(app.flyout, "xenta").findChild(_DeviceIcon).off_bar
    assert len(app.flyout._battery_rings) == 3  # no painel ele continua

    # Uma leitura nova refaz os aparelhos do painel: o risco e a escolha ficam.
    app.base.readings = (V9, replace(X11, percent=56))
    app.service.submit(MenuAction("refresh_batteries"))
    assert wait_for(lambda: pill_for(app.flyout, "xenta").reading.percent == 56)
    assert pill_for(app.flyout, "xenta").findChild(_DeviceIcon).off_bar
    assert "xenta" not in on_bar()

    click("mchose_v9")
    click("sonix:05AC:024F")
    assert on_bar() == set()
    assert app.controller._placeholder.isVisible()  # sem widget, sobra onde clicar

    click("xenta")
    assert on_bar() == {"xenta"}
    assert not app.controller._placeholder.isVisible()


def test_sem_conseguir_gravar_o_aparelho_fica_na_barra(make_app):
    def refuse(_cfg):
        raise OSError("disco cheio")

    app = make_app(cfg=Config(mode=MODE_TASKBAR))
    app.host._config_saver = refuse
    app.start()
    assert wait_for(lambda: len(app.flyout._battery_rings) == 3)
    pill = pill_for(app.flyout, "xenta")
    pill.clicked.emit("xenta")
    assert not pill.findChild(_DeviceIcon).off_bar
