import os
import threading
import time
from collections.abc import Callable
from datetime import datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtGui import QColor, QFontDatabase  # noqa: E402
from PySide6.QtWidgets import QApplication, QSystemTrayIcon  # noqa: E402

from desk_ctrl.battery import BatteryReadError, Device  # noqa: E402
from desk_ctrl.config import Config  # noqa: E402
from desk_ctrl.flyout import FlyoutPanel  # noqa: E402
from desk_ctrl.monitor import DeviceStatus  # noqa: E402
from desk_ctrl.tray_hub import (  # noqa: E402
    ALERT_ICON_HOLD_S,
    CHARGING_TEXT_WIDTH,
    ICON_SIZE,
    QUIT_WAIT_S,
    TrayController,
    render_icon,
    tooltip_text,
)

NOW = datetime(2026, 11, 29, 20, 30)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    # A plataforma offscreen não tem fontes: sem isto o texto sai como quadradinhos.
    QFontDatabase.addApplicationFont(r"C:\Windows\Fonts\segoeuib.ttf")
    yield app


def _image(level, asleep=False, threshold=20):
    return render_icon(level, asleep, threshold).pixmap(ICON_SIZE, ICON_SIZE).toImage()


def _edge_color(image):
    return QColor(image.pixelColor(4, ICON_SIZE // 2)).name()


def _white_pixels(image):
    return sum(
        1
        for x in range(ICON_SIZE)
        for y in range(ICON_SIZE)
        if QColor(image.pixelColor(x, y)).name() == "#ffffff"
    )


def test_icone_cor_por_faixa(qapp):
    assert _edge_color(_image(80)) == "#16a34a"
    assert _edge_color(_image(20)) == "#dc2626"
    assert _edge_color(_image(5)) == "#dc2626"
    assert _edge_color(_image(80, asleep=True)) == "#6b7280"
    assert _edge_color(_image(None)) == "#6b7280"


def test_icone_respeita_limite_configurado(qapp):
    assert _edge_color(_image(30, threshold=30)) == "#dc2626"
    assert _edge_color(_image(31, threshold=30)) == "#16a34a"


def test_icone_tem_canto_transparente_e_texto(qapp):
    image = _image(48)
    assert image.pixelColor(0, 0).alpha() == 0
    assert _white_pixels(image) > 20  # a % foi desenhada


def test_icone_de_tres_digitos_desenha_texto(qapp):
    assert _white_pixels(_image(100)) > 20


def test_icone_muda_com_o_numero(qapp):
    assert _image(48) != _image(49)
    assert _image(48) == _image(48)


def test_tooltip_ativo():
    status = DeviceStatus(Device("A", "Mouse", 80, via="Bluetooth"), NOW)
    assert tooltip_text(status, NOW) == "Mouse: 80% · Bluetooth"


def test_tooltip_carregando():
    status = DeviceStatus(Device("A", "Mouse", 80, charging=True), NOW)
    assert "carregando" in tooltip_text(status, NOW)


def test_tooltip_dormindo_hoje_e_outro_dia():
    seen = datetime(2026, 11, 29, 8, 5)
    status = DeviceStatus(Device("A", "Mouse", 80), seen, asleep=True)
    assert tooltip_text(status, NOW) == (
        "Mouse: Bluetooth · dormindo · última leitura 80% às 08:05"
    )
    assert "em 29/11 às 08:05" in tooltip_text(status, datetime(2026, 11, 30, 9, 0))


def test_controller_cria_e_remove_icones_por_dispositivo(qapp):
    controller = TrayController(lambda: Config(), reader=lambda: [])
    mouse = DeviceStatus(Device("A", "Mouse", 80), NOW)
    teclado = DeviceStatus(Device("B", "Teclado", 10), NOW, asleep=True)

    controller._apply([mouse, teclado])
    assert set(controller._icons) == {"A", "B"}
    assert controller._icons["A"].toolTip() == "Mouse: 80% · Bluetooth"
    assert "dormindo" in controller._icons["B"].toolTip()

    controller._apply([mouse])
    assert set(controller._icons) == {"A"}

    controller._apply([])
    assert controller._icons == {}
    assert controller._placeholder is not None
    assert "nenhum dispositivo respondendo" in controller._placeholder.toolTip()


def test_menu_so_tem_configuracoes_e_sair(qapp):
    controller = TrayController(lambda: Config(), reader=lambda: [])
    assert [a.text() for a in controller._menu.actions()] == ["Configurações", "Visual", "Sair"]


def test_clique_esquerdo_emite_icon_clicked_e_direito_nao(qapp):
    controller = TrayController(lambda: Config(), reader=lambda: [])
    clicks = []
    controller.icon_clicked.connect(lambda: clicks.append(1))
    controller._on_activated(QSystemTrayIcon.ActivationReason.Trigger)
    controller._on_activated(QSystemTrayIcon.ActivationReason.Context)
    assert clicks == [1]


def test_controller_emite_estado_e_erro_para_o_painel(qapp):
    controller = TrayController(lambda: Config(alert_threshold=30), reader=lambda: [])
    states, errors = [], []
    controller.statuses_changed.connect(lambda s, t: states.append((s, t)))
    controller.error_occurred.connect(errors.append)
    status = DeviceStatus(Device("A", "Mouse", 80), NOW)
    controller._apply([status])
    controller._show_error("falhou")
    assert states == [([status], 30)]
    assert errors == ["falhou"]


def test_controller_emite_alerta_uma_vez_ate_recarregar(qapp):
    controller = TrayController(lambda: Config(alert_threshold=20), reader=lambda: [])
    alerts = []
    controller.alert_raised.connect(alerts.append)

    controller._apply([DeviceStatus(Device("A", "Mouse", 18), NOW)])
    controller._apply([DeviceStatus(Device("A", "Mouse", 17), NOW)])
    assert [a.text for a in alerts] == ["Mouse: 18% (limite 20%)"]

    controller._apply([DeviceStatus(Device("A", "Mouse", 90), NOW)])
    controller._apply([DeviceStatus(Device("A", "Mouse", 19), NOW)])
    assert len(alerts) == 2


def test_controller_mostra_a_notificacao_no_icone_do_dispositivo(qapp, monkeypatch):
    controller = TrayController(lambda: Config(alert_threshold=20), reader=lambda: [])
    shown = []
    monkeypatch.setattr(
        QSystemTrayIcon,
        "showMessage",
        lambda self, title, text, icon, msecs: shown.append((self, title, text)),
    )
    controller._apply([DeviceStatus(Device("A", "Mouse", 10), NOW)])
    assert shown == [(controller._icons["A"], "Bateria baixa", "Mouse: 10% (limite 20%)")]


class MutableConfig:
    def __init__(self, mode):
        self.cfg = Config(mode=mode, alert_threshold=20)

    def __call__(self):
        return self.cfg


def test_modo_bandeja_mostra_os_icones(qapp):
    controller = TrayController(MutableConfig("tray"), reader=lambda: [])
    controller._apply([DeviceStatus(Device("A", "Mouse", 80), NOW)])
    assert controller._icons["A"].isVisible()


def test_modo_barra_esconde_icones_mas_sem_dispositivo_mostra_o_neutro(qapp):
    controller = TrayController(MutableConfig("taskbar"), reader=lambda: [])
    modes = []
    controller.mode_changed.connect(modes.append)
    controller._apply([DeviceStatus(Device("A", "Mouse", 80), NOW)])
    assert not controller._icons["A"].isVisible()
    assert controller._placeholder is None or not controller._placeholder.isVisible()
    # Sem dispositivo o widget some: o ícone neutro é o único lugar para abrir o menu.
    controller._apply([])
    assert controller._placeholder is not None and controller._placeholder.isVisible()
    assert modes == ["taskbar"]  # emitido uma vez só


def test_modo_barra_partida_e_erro_sem_dispositivo_mostram_o_neutro(qapp):
    controller = TrayController(MutableConfig("taskbar"), reader=lambda: [])
    controller._loop.start = lambda: None  # sem thread de leitura no teste
    controller.start()
    assert controller._placeholder.isVisible()
    assert "lendo" in controller._placeholder.toolTip()
    controller._show_error("falhou")
    assert "falhou" in controller._placeholder.toolTip()


def test_sair_nao_espera_a_leitura_em_andamento(qapp, monkeypatch):
    controller = TrayController(lambda: Config(), reader=lambda: [])
    timeouts = []
    controller._loop.stop = lambda timeout=5.0: timeouts.append(timeout)
    monkeypatch.setattr(QApplication, "quit", staticmethod(lambda: None))
    controller.quit()
    assert timeouts == [QUIT_WAIT_S] and QUIT_WAIT_S <= 1


def test_reapply_troca_de_modo_sem_nova_leitura(qapp):
    config = MutableConfig("tray")
    controller = TrayController(config, reader=lambda: [])
    modes = []
    controller.mode_changed.connect(modes.append)
    controller._apply([DeviceStatus(Device("A", "Mouse", 80), NOW)])
    assert controller._icons["A"].isVisible()

    config.cfg.mode = "taskbar"
    controller.reapply()
    assert not controller._icons["A"].isVisible()
    config.cfg.mode = "tray"
    controller.reapply()
    assert controller._icons["A"].isVisible()
    assert modes == ["tray", "taskbar", "tray"]


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def _taskbar_controller(monkeypatch, shown):
    clock = FakeClock()
    controller = TrayController(MutableConfig("taskbar"), reader=lambda: [], clock=clock)
    monkeypatch.setattr(
        QSystemTrayIcon, "showMessage", lambda self, title, text, icon, msecs: shown.append(text)
    )
    return controller, clock


def test_alerta_no_modo_barra_mostra_o_icone_so_durante_o_aviso(qapp, monkeypatch):
    shown = []
    controller, clock = _taskbar_controller(monkeypatch, shown)
    controller._apply([DeviceStatus(Device("A", "Mouse", 10), NOW)])
    icon = controller._icons["A"]
    assert shown == ["Mouse: 10% (limite 20%)"]
    assert icon.isVisible()  # visível para poder notificar

    controller._hide_transient("A")  # timer disparou antes do prazo: continua à mostra
    assert icon.isVisible()
    clock.now += ALERT_ICON_HOLD_S
    controller._hide_transient("A")
    assert not icon.isVisible()


def test_leitura_nova_no_meio_do_aviso_nao_esconde_o_icone(qapp, monkeypatch):
    shown = []
    controller, clock = _taskbar_controller(monkeypatch, shown)
    controller._apply([DeviceStatus(Device("A", "Mouse", 10), NOW)])
    clock.now += 2
    controller._apply([DeviceStatus(Device("A", "Mouse", 9), NOW)])
    assert controller._icons["A"].isVisible()


def test_segundo_alerta_nao_e_cortado_pelo_timer_do_primeiro(qapp, monkeypatch):
    shown = []
    controller, clock = _taskbar_controller(monkeypatch, shown)
    controller._apply([DeviceStatus(Device("A", "Mouse", 10), NOW)])
    clock.now += 8
    controller._apply([DeviceStatus(Device("A", "Mouse", 90), NOW)])  # rearma
    controller._apply([DeviceStatus(Device("A", "Mouse", 15), NOW)])  # segundo aviso
    assert len(shown) == 2
    clock.now += ALERT_ICON_HOLD_S - 8  # prazo do primeiro acabou, o do segundo não
    controller._hide_transient("A")
    assert controller._icons["A"].isVisible()
    clock.now += 8
    controller._hide_transient("A")
    assert not controller._icons["A"].isVisible()


def test_menu_exposto_para_o_widget_da_barra(qapp):
    controller = TrayController(lambda: Config(), reader=lambda: [])
    assert [a.text() for a in controller.menu.actions()] == ["Configurações", "Visual", "Sair"]


def test_icone_carregando_desenha_o_raio(qapp):
    normal = render_icon(80).pixmap(ICON_SIZE, ICON_SIZE).toImage()
    charging = render_icon(80, charging=True).pixmap(ICON_SIZE, ICON_SIZE).toImage()
    assert normal != charging
    bolt = sum(
        1
        for x in range(ICON_SIZE)
        for y in range(ICON_SIZE)
        if QColor(charging.pixelColor(x, y)).name() == "#facc15"
    )
    assert bolt > 15


@pytest.mark.parametrize("level", [8, 85, 100])
def test_raio_nao_cobre_nenhum_algarismo(qapp, level):
    image = render_icon(level, charging=True).pixmap(ICON_SIZE, ICON_SIZE).toImage()
    split = int(ICON_SIZE * CHARGING_TEXT_WIDTH)
    white_right = [
        (x, y)
        for x in range(split, ICON_SIZE)
        for y in range(ICON_SIZE)
        if QColor(image.pixelColor(x, y)).name() == "#ffffff"
    ]
    yellow_left = [
        (x, y)
        for x in range(split)
        for y in range(ICON_SIZE)
        if QColor(image.pixelColor(x, y)).name() == "#facc15"
    ]
    assert white_right == [] and yellow_left == []
    assert _white_pixels(image) > 20  # o número continua desenhado


def test_controller_passa_carga_so_de_quem_esta_acordado(qapp, monkeypatch):
    calls = []
    import desk_ctrl.tray_hub as tray_module

    real = tray_module.render_icon
    monkeypatch.setattr(
        tray_module,
        "render_icon",
        lambda level, asleep=False, threshold=20, charging=False: (
            calls.append((level, asleep, charging)) or real(level, asleep, threshold, charging)
        ),
    )
    controller = TrayController(lambda: Config(), reader=lambda: [])
    controller._apply(
        [
            DeviceStatus(Device("A", "Mouse", 80, charging=True), NOW),
            DeviceStatus(Device("B", "Fone", 50, charging=True), NOW, asleep=True),
        ]
    )
    assert (80, False, True) in calls
    assert (50, True, False) in calls  # dormindo: leitura velha, sem raio


def test_timer_que_dispara_cedo_reagenda_e_o_icone_some_depois(qapp, monkeypatch):
    shown = []
    controller, clock = _taskbar_controller(monkeypatch, shown)
    scheduled = []
    monkeypatch.setattr(
        "desk_ctrl.tray_hub.QTimer.singleShot", lambda ms, fn: scheduled.append((ms, fn))
    )
    controller._apply([DeviceStatus(Device("A", "Mouse", 10), NOW)])
    icon = controller._icons["A"]
    clock.now += ALERT_ICON_HOLD_S * 0.95  # timer impreciso: 5% antes do prazo
    scheduled.pop()[1]()
    assert icon.isVisible()
    ms, again = scheduled.pop()  # reagendou para o que falta
    assert 0 < ms <= ALERT_ICON_HOLD_S * 0.05 * 1000 + 100
    clock.now += ALERT_ICON_HOLD_S * 0.05
    again()
    assert not icon.isVisible()


# --- "Mostrar dispositivos dormindo" ao salvar ---


def test_desmarcar_mostrar_dormindo_vale_no_reapply_e_marcar_de_novo_tambem(qapp):
    config = MutableConfig("tray")
    config.cfg.aliases = {"A": "Jogos"}
    controller = TrayController(config, reader=lambda: [])
    readings, shown = [], []
    controller.readings_changed.connect(readings.append)
    controller.statuses_changed.connect(lambda s, _t: shown.append([x.device.name for x in s]))
    mouse = DeviceStatus(Device("A", "Mouse", 80), NOW, asleep=True)
    teclado = DeviceStatus(Device("B", "Teclado", 50), NOW)
    controller._apply([mouse, teclado])

    config.cfg.show_asleep = False
    controller.reapply()
    assert shown[-1] == ["Teclado"] and set(controller._icons) == {"B"}

    config.cfg.show_asleep = True
    controller.reapply()
    assert shown[-1] == ["Jogos", "Teclado"] and set(controller._icons) == {"A", "B"}
    # O histórico recebe sempre a lista inteira, com os nomes originais.
    assert readings == [[mouse, teclado]] * 3


def test_todos_dormindo_e_ocultos_mostram_o_icone_neutro_com_o_erro(qapp):
    config = MutableConfig("tray")
    controller = TrayController(config, reader=lambda: [])
    controller._apply([DeviceStatus(Device("A", "Mouse", 80), NOW, asleep=True)])
    config.cfg.show_asleep = False
    controller.reapply()
    assert controller._icons == {}
    assert controller._placeholder is not None and controller._placeholder.isVisible()
    controller._show_error("falhou")  # a leitura segue falhando: o ícone neutro diz o motivo
    assert "falhou" in controller._placeholder.toolTip()


def test_marcar_mostrar_dormindo_vale_na_hora_mesmo_com_a_leitura_falhando(qapp):
    """O laço, com a opção desligada, entrega a lista vazia; o reapply usa todos os conhecidos."""
    config = MutableConfig("tray")
    config.cfg.show_asleep = False
    readings = [[Device("A", "Mouse", 80)], BatteryReadError("falhou")]

    def reader() -> list[Device]:
        item = readings.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    controller = TrayController(config, reader=reader)
    controller._loop._read_once()
    controller._loop._read_once()
    assert controller._icons == {}

    config.cfg.show_asleep = True
    controller.reapply()
    assert "dormindo" in controller._icons["A"].toolTip()


# --- reapply antes da primeira leitura ---


def _wait_until(qapp: QApplication, condition: Callable[[], bool]) -> None:
    limit = time.monotonic() + 5
    while not condition() and time.monotonic() < limit:
        qapp.processEvents()
        time.sleep(0.005)
    assert condition()


def test_reapply_antes_da_primeira_leitura_mantem_lendo_dispositivos(qapp):
    release = threading.Event()

    def reader() -> list[Device]:
        release.wait(5)
        return [Device("A", "Mouse", 80)]

    controller = TrayController(lambda: Config(), reader=reader)
    panel = FlyoutPanel()
    controller.statuses_changed.connect(panel.set_statuses)
    before = panel._message
    controller.start()
    try:
        controller.reapply()
        assert "lendo" in controller._placeholder.toolTip()
        assert panel._message == before
        release.set()
        _wait_until(qapp, lambda: "A" in controller._icons)
    finally:
        release.set()
        controller._loop.stop()
    assert not controller._placeholder.isVisible()


def test_reapply_nao_apaga_o_erro_da_primeira_leitura(qapp):
    controller = TrayController(lambda: Config(), reader=lambda: [])
    controller._loop.start = lambda: None  # sem thread de leitura no teste
    panel = FlyoutPanel()
    controller.statuses_changed.connect(panel.set_statuses)
    controller.error_occurred.connect(panel.set_error)
    controller.start()
    controller._show_error("falhou")
    controller.reapply()
    assert "falhou" in controller._placeholder.toolTip()
    assert "falhou" in panel._message


# --- erro e ordem dos avisos ---


def test_salvar_com_a_leitura_falhando_mantem_o_erro_na_tela(qapp):
    config = MutableConfig("tray")
    controller = TrayController(config, reader=lambda: [])
    panel = FlyoutPanel()
    controller.statuses_changed.connect(panel.set_statuses)
    controller.error_occurred.connect(panel.set_error)
    controller._updated.emit([DeviceStatus(Device("A", "Mouse", 80), NOW, asleep=True)])
    controller._failed.emit("falhou")

    config.cfg.show_asleep = False
    controller.reapply()
    assert "falhou" in panel._message
    assert "falhou" in controller._placeholder.toolTip()

    controller._updated.emit([])  # leitura boa: o erro velho não pode voltar ao salvar
    controller.reapply()
    assert panel._message == "Nenhum dispositivo respondendo."
    assert "respondendo" in controller._placeholder.toolTip()


def test_o_historico_recebe_a_leitura_antes_da_tela(qapp):
    controller = TrayController(lambda: Config(), reader=lambda: [])
    order: list[str] = []
    controller.readings_changed.connect(lambda _s: order.append("histórico"))
    controller.statuses_changed.connect(lambda _s, _t: order.append("tela"))
    controller._updated.emit([DeviceStatus(Device("A", "Mouse", 80), NOW)])
    assert order == ["histórico", "tela"]  # o painel relê o CSV ao se atualizar
