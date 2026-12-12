"""App de bandeja unificado: painel do desk-ctrl + bandeja do BatteryHub, numa fonte de bateria só.

- Painel: `DeskCtrlFlyout` (BATERIA, MONITORES, GABINETE), sem histórico em lugar nenhum.
- Bandeja: `TrayController` (um ícone por aparelho) ou `TaskbarWidget`, conforme `Config.mode`.
  Clique esquerdo em qualquer um abre/fecha o mesmo painel, junto de onde se clicou.
- Bateria: quem lê o hardware é o `DeskCtrlService`/`UnifiedBatteries`. O `TrayController`
  recebe um `reader` que só devolve o que já foi lido (nada de E/S na interface nem num
  segundo laço); quando o estado muda, `refresh_now` o faz reler esse cache.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from dataclasses import replace
from time import monotonic

from PySide6.QtCore import QObject, QRect, QSignalBlocker, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QCursor
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from desk_ctrl import autostart
from desk_ctrl.app import DeskCtrlService, set_app_user_model_id
from desk_ctrl.app_icon import app_icon
from desk_ctrl.battery_unified import (
    FIRST_READ_WAIT_S,
    Ak820Source,
    UnifiedBatteries,
    display_readings,
    readings_to_devices,
)
from desk_ctrl.config import (
    MODE_TASKBAR,
    Config,
    load_config,
    migrate_store_python_data,
    reread_config,
    save_config,
)
from desk_ctrl.identity import APP_NAME, APP_USER_MODEL_ID, INSTANCE_SERVER_NAME
from desk_ctrl.settings_window import SettingsOpener
from desk_ctrl.single_instance import SingleInstance
from desk_ctrl.taskbar_widget import TaskbarWidget
from desk_ctrl.tray import MenuAction
from desk_ctrl.tray_hub import TrayController
from desk_ctrl.ui_qt import (
    _SHOW_REQUEST,
    DeskCtrlFlyout,
    _StateBridge,
    build_stylesheet,
    compute_popup_position,
    detect_windows_dark_theme,
    notify_existing_instance,
)

REOPEN_GUARD_S = 0.25  # o clique que fecha o popup não pode reabri-lo
OPEN_REFRESH_GAP_S = 3.0
CLICK_BOX = 24  # lado do retângulo em volta do cursor, quando o Windows não diz onde o ícone está


class HubTrayController(TrayController):
    """O `TrayController` do BatteryHub; "Sair" também avisa o app para encerrar tudo."""

    quit_requested = Signal()

    def quit(self) -> None:
        self.quit_requested.emit()  # encerra serviço e threads antes de fechar a interface
        super().quit()


def show_running_instance(server_name: str = INSTANCE_SERVER_NAME, timeout_ms: int = 500) -> bool:
    """Pede à instância que já roda para mostrar o painel. True se ela atendeu."""
    return notify_existing_instance(server_name, timeout_ms)


class UnifiedApp(QObject):
    """Liga serviço, bandeja, widget, painel, configurações e instância única."""

    def __init__(
        self,
        app: QApplication,
        service: DeskCtrlService,
        *,
        config_provider: Callable[[], Config] = load_config,
        config_saver: Callable[[Config], None] = save_config,
        config_reload: Callable[[], Config | None] = reread_config,
        startup_reader: Callable[[], bool] = autostart.is_enabled,
        startup_writer: Callable[[bool], None] = autostart.set_enabled,
        server_name: str | None = INSTANCE_SERVER_NAME,
        widget: TaskbarWidget | None = None,
        dark_detector: Callable[[], bool] = detect_windows_dark_theme,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__()
        self.app = app
        self.service = service
        self._config_provider = config_provider
        self._startup_reader = startup_reader
        self._startup_writer = startup_writer
        self._dark_detector = dark_detector
        self._clock = clock
        self._theme_override: bool | None = None
        self._started = False
        self._closed = False
        self._last_readings: tuple = ()
        self._last_battery_refresh = float("-inf")
        self._first_read_done = False
        self._config = config_provider()
        self._bridge = _StateBridge(self)
        self._bridge.state_updated.connect(self.refresh_state, Qt.ConnectionType.QueuedConnection)

        self.flyout = DeskCtrlFlyout(service.submit, self.toggle_theme)
        self.flyout.setWindowTitle(APP_NAME)

        self.controller = HubTrayController(
            config_provider, reader=self._read_devices, clock=clock, config_saver=config_saver
        )
        self.controller.quit_requested.connect(self.shutdown)
        self.controller.icon_clicked.connect(self._on_icon_clicked)
        self.widget = widget if widget is not None else TaskbarWidget(visual=self.controller.visual)
        self.widget.set_menu(self.controller.menu)
        self.widget.clicked.connect(self._on_widget_clicked)
        self.controller.statuses_changed.connect(self.widget.set_statuses)
        self.controller.mode_changed.connect(self._on_mode_changed)
        self.controller.visual_changed.connect(self.widget.set_visual)

        self.settings = SettingsOpener(
            config_provider,
            on_saved=self._on_settings_saved,
            autostart_state=startup_reader,
            devices=self.controller.known_statuses,
            reload=config_reload,
        )
        self.controller.visual_changed.connect(self.settings.set_visual)
        self.controller.settings_requested.connect(self.settings.open)
        self.controller.statuses_changed.connect(self._on_statuses)
        self._build_menu()

        self._poll = QTimer(self)
        self._poll.setSingleShot(True)
        self._poll.timeout.connect(self._poll_batteries)

        scheme_changed = getattr(app.styleHints(), "colorSchemeChanged", None)
        if scheme_changed is not None:
            scheme_changed.connect(self._on_system_theme_changed)
        app.aboutToQuit.connect(self.shutdown)

        self._server: QLocalServer | None = None
        if server_name is not None:
            server = QLocalServer(self)
            QLocalServer.removeServer(server_name)
            if not server.listen(server_name):
                raise OSError(server.errorString())
            server.newConnection.connect(self._accept_instance_requests)
            self._server = server

        self.apply_theme()
        self.refresh_state()

    # -- bateria: uma fonte só --

    def _read_devices(self) -> list:
        """O `reader` do `TrayController`: devolve o que o serviço já leu, sem tocar no hardware.

        Roda na thread do laço da bandeja (nunca na interface). Na 1ª vez espera a primeira
        atualização das baterias, para o ícone não mostrar "nenhum dispositivo" à toa.
        """
        batteries = self.service.batteries
        if not self._first_read_done:
            first = getattr(batteries, "first_refresh", None)
            if first is not None:
                first.wait(FIRST_READ_WAIT_S)
            self._first_read_done = True
        return readings_to_devices(batteries.current_readings())

    def _poll_batteries(self) -> None:
        """Leitura de fundo a cada `interval_s`: é o único laço que pede o hardware."""
        self.service.submit(MenuAction("refresh_batteries", "silent"))
        self._arm_poll()

    def _arm_poll(self) -> None:
        if not self._closed:
            self._poll.start(max(1, self._config_provider().interval_s) * 1000)

    # -- menu único (o mesmo em todos os ícones e no widget) --

    def _build_menu(self) -> None:
        menu = self.controller.menu
        visual = next(a for a in menu.actions() if a.menu() is not None)
        quit_action = menu.actions()[-1]
        self.refresh_monitors_action = menu.addAction("Atualizar monitores")
        self.refresh_monitors_action.triggered.connect(self._refresh_monitors)
        self.refresh_batteries_action = menu.addAction("Atualizar baterias")
        self.refresh_batteries_action.triggered.connect(self._refresh_batteries)
        self.auto_theme_action = menu.addAction("Tema automático")
        self.auto_theme_action.setCheckable(True)
        self.auto_theme_action.triggered.connect(self.use_auto_theme)
        self.startup_action = menu.addAction("Iniciar com o Windows")
        self.startup_action.setCheckable(True)
        self.startup_action.triggered.connect(self._toggle_startup)
        for action in (
            self.refresh_monitors_action,
            self.refresh_batteries_action,
            self.auto_theme_action,
            self.startup_action,
        ):
            menu.removeAction(action)
            menu.insertAction(visual, action)  # antes de "Visual"; "Sair" fica por último
        menu.insertSeparator(quit_action)
        menu.aboutToShow.connect(self._sync_startup)
        self._sync_startup()

    @Slot()
    def _refresh_monitors(self) -> None:
        self.service.submit(MenuAction("refresh_monitors"))

    @Slot()
    def _refresh_batteries(self) -> None:
        self.service.submit(MenuAction("refresh_batteries"))

    @Slot()
    def _sync_startup(self) -> None:
        with QSignalBlocker(self.startup_action):
            self.startup_action.setChecked(bool(self._startup_reader()))

    @Slot(bool)
    def _toggle_startup(self, checked: bool) -> None:
        try:
            self._startup_writer(checked)
        except OSError as error:
            self.service.report_error(error)
            self.show_panel()
        finally:
            self._sync_startup()

    # -- tema --

    @Slot()
    def _on_system_theme_changed(self) -> None:
        if self._theme_override is None:
            self.apply_theme()

    @Slot()
    def toggle_theme(self) -> None:
        self._theme_override = not self.flyout._dark
        self.apply_theme()

    @Slot()
    def use_auto_theme(self) -> None:
        self._theme_override = None
        self.apply_theme()

    @Slot()
    def apply_theme(self) -> None:
        dark = self._dark_detector() if self._theme_override is None else self._theme_override
        self.flyout.apply_theme(dark)
        self.controller.menu.setStyleSheet(build_stylesheet(dark))
        icon = app_icon()
        self.app.setWindowIcon(icon)
        self.flyout.setWindowIcon(icon)
        self.auto_theme_action.setChecked(self._theme_override is None)

    # -- estado -> painel --

    @Slot()
    def refresh_state(self) -> None:
        state = self.service.state
        if state.batteries != self._last_readings:
            self._last_readings = state.batteries
            self.controller.refresh_now()  # ícones, widget e alertas leem os MESMOS dados
        shown = replace(
            state,
            batteries=display_readings(state.batteries, self._config.aliases, self._config.icons),
        )
        old_pos = self.flyout.pos()
        old_height = self.flyout.height()
        self.flyout.apply_state(shown)
        if self.flyout.isVisible():
            self.flyout.layout().activate()
            self.flyout.adjustSize()
            height_change = old_height - self.flyout.height()
            if height_change:
                top = self.flyout.screen().availableGeometry().top() + 8
                self.flyout.move(old_pos.x(), max(top, old_pos.y() + height_change))

    def _on_statuses(self, *_args) -> None:
        self.settings.update_devices()

    def _on_mode_changed(self, mode: str) -> None:
        self.widget.set_enabled(mode == MODE_TASKBAR)

    def _on_settings_saved(self, cfg: Config) -> None:
        self._config = cfg
        self.controller.set_visual(cfg.visual, persist=False)  # já gravado pela janela
        self.controller.reapply()
        self.controller.refresh_now()
        self._arm_poll()
        self.refresh_state()  # apelidos e ícones novos, também no painel

    # -- painel: abrir, fechar, posicionar --

    def _cursor_box(self) -> QRect:
        point = QCursor.pos()
        return QRect(point.x() - CLICK_BOX // 2, point.y() - CLICK_BOX // 2, CLICK_BOX, CLICK_BOX)

    @Slot()
    def _on_icon_clicked(self) -> None:
        rect = self.controller.last_clicked_rect
        self.toggle_panel(rect if not rect.isEmpty() else self._cursor_box())

    @Slot()
    def _on_widget_clicked(self) -> None:
        rect = self.widget.global_rect()
        box = QRect(rect.left, rect.top, rect.width, rect.height) if rect is not None else None
        self.toggle_panel(box or self._cursor_box())

    def toggle_panel(self, anchor: QRect | None = None) -> None:
        if self.flyout.isVisible():
            self.flyout.hide()
            return
        # `last_hidden_at` é medido pelo painel com este mesmo relógio.
        if monotonic() - self.flyout.last_hidden_at > REOPEN_GUARD_S:
            self.show_panel(anchor)

    def position_panel(self, anchor: QRect | None) -> None:
        self.flyout.adjustSize()
        point = anchor.center() if anchor is not None and not anchor.isEmpty() else QCursor.pos()
        screen = self.app.screenAt(point) or self.app.primaryScreen()
        self.flyout.move(
            compute_popup_position(screen.availableGeometry(), self.flyout.size(), anchor)
        )

    def show_panel(self, anchor: QRect | None = None) -> None:
        was_visible = self.flyout.isVisible()
        if not was_visible:
            self._config = self._config_provider()  # apelidos editados fora entram ao abrir
            self.refresh_state()
            self.position_panel(anchor)
            self.flyout.show()
        self.flyout.raise_()
        self.flyout.activateWindow()
        if not was_visible:
            now = self._clock()
            if now - self._last_battery_refresh >= OPEN_REFRESH_GAP_S:
                self._last_battery_refresh = now
                self.service.submit(MenuAction("refresh_batteries"))

    # -- segunda instância --

    @Slot()
    def _accept_instance_requests(self) -> None:
        assert self._server is not None
        while self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            socket.readyRead.connect(self._read_instance_request)
            socket.disconnected.connect(socket.deleteLater)
            self._read_instance_request(socket)
            if socket.state() == QLocalSocket.LocalSocketState.UnconnectedState:
                socket.deleteLater()

    @Slot()
    def _read_instance_request(self, socket: QLocalSocket | None = None) -> None:
        if socket is None:
            socket = self.sender()
        if socket.bytesAvailable() >= len(_SHOW_REQUEST):
            request = socket.read(len(_SHOW_REQUEST))
            socket.disconnectFromServer()
            if request == _SHOW_REQUEST:
                self.show_panel()

    # -- ciclo de vida --

    def start(self) -> None:
        self._started = True
        self.service.start(self._bridge.state_updated.emit)
        self.controller.start()
        self._arm_poll()

    def shutdown(self) -> None:
        """Encerra serviço, leitores e laço da bandeja. Pode ser chamado mais de uma vez."""
        if self._closed:
            return
        self._closed = True
        self._poll.stop()
        if self._server is not None:
            self._server.close()
        self.flyout.hide()
        self.widget.set_enabled(False)
        if self._started:
            self._started = False
            self.service.stop()  # também para o X11 passivo e a thread do AK820


def run_unified() -> int:
    """Abre o app. Se já houver uma instância, mostra o painel dela e sai."""
    instance = SingleInstance()
    if not instance.acquired:
        show_running_instance()
        return 0
    try:
        set_app_user_model_id(APP_USER_MODEL_ID)
        if getattr(sys, "frozen", False):
            try:
                migrate_store_python_data()
            except OSError:
                pass  # sem os dados do Python da Store o app começa do zero, mas abre
        app = QApplication(sys.argv[:1])
        app.setQuitOnLastWindowClosed(False)
        app.setWindowIcon(app_icon())
        batteries = UnifiedBatteries(ak820=Ak820Source(interval_s=lambda: load_config().interval_s))
        host = UnifiedApp(app, DeskCtrlService(batteries=batteries))
        try:
            host.start()
            return app.exec()
        finally:
            host.shutdown()
    finally:
        instance.release()
