"""App de bandeja unificado: painel do desk-ctrl + bandeja do BatteryHub, numa fonte de bateria só.

- Painel: `DeskCtrlFlyout` (abas) ou `ClassicFlyout`, conforme `Config.panel_style`.
- Barra de tarefas: `TaskbarWidget`. O `TrayController` só mostra ícone nos avisos do Windows e
  quando não há aparelho (o widget some). Clique esquerdo abre/fecha o mesmo painel.
- Bateria: quem lê o hardware é o `DeskCtrlService`/`UnifiedBatteries`. O `TrayController`
  recebe um `reader` que só devolve o que já foi lido (nada de E/S na interface nem num
  segundo laço); quando o estado muda, `refresh_now` o faz reler esse cache.
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import replace
from datetime import datetime
from time import monotonic

from PySide6.QtCore import (
    QLibraryInfo,
    QObject,
    QRect,
    Qt,
    QTimer,
    QTranslator,
    Signal,
    Slot,
)
from PySide6.QtGui import QAction, QCursor
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QKeySequenceEdit

from desk_ctrl import altsnap, autostart, error_log, motion
from desk_ctrl.app import CHECK_CONNECTIONS, set_app_user_model_id
from desk_ctrl.app_icon import app_icon
from desk_ctrl.automation import Automation
from desk_ctrl.battery import Device
from desk_ctrl.battery_common import BatteryManager
from desk_ctrl.battery_dualsense import DualSenseBatteryReader
from desk_ctrl.battery_unified import (
    FIRST_READ_WAIT_S,
    Ak820Source,
    ChargeMemory,
    UnifiedBatteries,
    display_readings,
    readings_to_devices,
)
from desk_ctrl.config import (
    MODE_TASKBAR,
    PANEL_CLASSICO,
    Config,
    app_dir,
    load_config,
    migrate_old_name_data,
    migrate_store_python_data,
    reread_config,
    save_config,
)
from desk_ctrl.display_service import DisplayService
from desk_ctrl.display_settings import (
    DisplaySettings,
    load_display_settings,
    save_display_settings,
)
from desk_ctrl.glass import panel_glass
from desk_ctrl.hub_settings import HubSettingsOpener
from desk_ctrl.identity import APP_NAME, APP_USER_MODEL_ID, INSTANCE_SERVER_NAME
from desk_ctrl.monitor import DeviceStatus
from desk_ctrl.overlay import LevelOverlay
from desk_ctrl.single_instance import SingleInstance
from desk_ctrl.soft_dim import SoftDimmer
from desk_ctrl.taskbar_widget import TaskbarWidget
from desk_ctrl.tray import MenuAction
from desk_ctrl.tray_hub import TrayController
from desk_ctrl.ui_classic import ClassicFlyout
from desk_ctrl.ui_qt import (
    _QUIT_REQUEST,
    _SHOW_REQUEST,
    DeskCtrlFlyout,
    _StateBridge,
    area_without_taskbar,
    build_stylesheet,
    compute_popup_position,
    detect_windows_dark_theme,
    notify_existing_instance,
)
from desk_ctrl.update_check import UpdateCheck
from desk_ctrl.updater import Updater
from desk_ctrl.win_events import SystemWindow, TrayWheel, cursor_over

log = logging.getLogger(__name__)

REOPEN_GUARD_S = 0.25  # o clique que fecha o popup não pode reabri-lo
CONNECTIONS_MS = 5000  # de quanto em quanto tempo se nota quem foi ligado ou desligado
OPEN_REFRESH_GAP_S = 3.0
UPDATE_FIRST_CHECK_MS = 30_000  # depois de abrir: não disputa a partida com os aparelhos
UPDATE_RECHECK_MS = 6 * 3600 * 1000  # app aberto por dias: vê de novo se já passou um dia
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

    _update_checked = Signal()  # a consulta da versão nova terminou (vem de outra thread)

    def __init__(
        self,
        app: QApplication,
        service: DisplayService,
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
        display_loader: Callable[[], DisplaySettings] = load_display_settings,
        display_saver: Callable[[DisplaySettings], None] = save_display_settings,
        system_window: SystemWindow | None = None,
        queries=None,
        updates: UpdateCheck | None = None,
        windows: altsnap.Manager | None = None,
    ) -> None:
        super().__init__()
        self.windows = windows  # None: o app nunca abre o AltSnap (testes)
        self.updates = updates  # None: o app nunca consulta a internet (testes)
        self.updater = Updater(lambda: self.updates)
        self.app = app
        self.service = service
        self._config_provider = config_provider
        self._config_saver = config_saver
        self._startup_reader = startup_reader
        self._startup_writer = startup_writer
        self._dark_detector = dark_detector
        self._clock = clock
        self._display_saver = display_saver
        self.display = display_loader()
        self._started = False
        self._closed = False
        self._last_readings: tuple = ()
        self._last_battery_refresh = float("-inf")
        self._first_read_done = False
        self._attached: tuple[str, ...] = ()  # quem está ligado ao PC, respondendo ou não
        self._config = config_provider()
        motion.configure(self._config.lite_mode, self._config.motions)
        self._bridge = _StateBridge(self)
        self._bridge.state_updated.connect(self.refresh_state, Qt.ConnectionType.QueuedConnection)

        self.automation = Automation(
            service, lambda: self.display, window=system_window, queries=queries
        )
        self.automation.hotkeys_refused.connect(self._on_hotkeys_refused)
        self.overlay = LevelOverlay()
        self.dimmer = SoftDimmer()
        self.automation.overlay.connect(self._show_overlay)
        self._panel_place: tuple[QRect, QRect | None] | None = None  # área útil e âncora
        self.automation.link_broken.connect(lambda: self.flyout.break_link())

        self.controller = HubTrayController(
            config_provider,
            reader=self._read_devices,
            clock=clock,
            config_saver=config_saver,
            attached=lambda: self._attached,
        )
        self.controller.quit_requested.connect(self.shutdown)
        self.controller.icon_clicked.connect(self._on_icon_clicked)
        self.widget = widget if widget is not None else TaskbarWidget(visual=self.controller.visual)
        self.widget.set_menu(self.controller.menu)
        self.widget.clicked.connect(self._on_widget_clicked)
        self.flyout = self._make_panel()
        self.widget.scrolled.connect(self._on_scroll)
        self._wheel = TrayWheel(lambda: cursor_over(self.controller.icon_rects()))
        self._wheel.scrolled.connect(self._on_scroll, Qt.ConnectionType.QueuedConnection)
        self.controller.statuses_changed.connect(self.widget.set_statuses)
        self.controller.mode_changed.connect(self._on_mode_changed)
        self.controller.visual_changed.connect(self.widget.set_visual)

        self.settings = HubSettingsOpener(
            config_provider,
            on_saved=self._on_settings_saved,
            load_display=lambda: self.display,
            autostart_state=startup_reader,
            monitors=self._detected_monitors,
            read_features=lambda: service.submit(MenuAction("refresh_features")),
            send_feature=lambda monitor, code, value: service.submit(
                MenuAction("set_feature", (code, value), monitor.device_name)
            ),
            save=config_saver,
            save_display=display_saver,
            apply_autostart=startup_writer,
            detect=lambda device: service.submit(MenuAction("detect_capabilities", None, device)),
            devices=self._known_devices,
            reload=config_reload,
            updater=self.updater,
            load_lights=lambda: service.rgb_live.config_store.load(),
            apply_lights=self._apply_lights,
        )
        self.controller.visual_changed.connect(self.settings.set_visual)
        self.controller.settings_requested.connect(self.open_settings)
        self.controller.statuses_changed.connect(self._on_statuses)
        self._build_menu()

        self._poll = QTimer(self)
        self._poll.setSingleShot(True)
        self._poll.timeout.connect(self._poll_batteries)
        self._connections = QTimer(self, interval=CONNECTIONS_MS)
        self._connections.timeout.connect(
            lambda: service.submit(CHECK_CONNECTIONS)
        )
        self._update_timer = QTimer(self, interval=UPDATE_RECHECK_MS)
        self._update_timer.timeout.connect(self._check_update)
        self._update_checked.connect(self._show_update, Qt.ConnectionType.QueuedConnection)
        self._show_update(notify=False)  # o que a última abertura já sabia

        scheme_changed = getattr(app.styleHints(), "colorSchemeChanged", None)
        if scheme_changed is not None:
            scheme_changed.connect(self._on_system_theme_changed)
        app.aboutToQuit.connect(self.shutdown)
        app.focusChanged.connect(self._on_focus_changed)

        self._server: QLocalServer | None = None
        if server_name is not None:
            server = QLocalServer(self)
            QLocalServer.removeServer(server_name)
            if not server.listen(server_name):
                raise OSError(server.errorString())
            server.newConnection.connect(self._accept_instance_requests)
            self._server = server

        self._apply_display()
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
        readings = batteries.current_readings()
        self._attached = tuple(reading.key for reading in readings)
        return readings_to_devices(readings)

    def _known_devices(self) -> list[DeviceStatus]:
        """Para as Configurações: também quem está ligado sem informar a bateria."""
        known = self.controller.known_statuses()
        ids = {status.device.id for status in known}
        waiting = [
            DeviceStatus(Device(reading.key, reading.name, None), datetime.now(), False)
            for reading in self.service.batteries.current_readings()
            if reading.percent is None and reading.key not in ids
        ]
        return known + waiting

    def _poll_batteries(self) -> None:
        """Leitura de fundo a cada `interval_s`: é o único laço que pede o hardware."""
        self.service.submit(MenuAction("refresh_batteries", "silent"))
        self._arm_poll()

    def _arm_poll(self) -> None:
        if not self._closed:
            self._poll.start(max(1, self._config_provider().interval_s) * 1000)

    # -- menu único (o mesmo em todos os ícones e no widget) --

    def _build_menu(self) -> None:
        """Só o que se usa sem abrir nada; o resto mora nas Configurações e no painel."""
        menu = self.controller.menu
        quit_action = menu.actions()[-1]
        self.screens_off_action = QAction("Desligar as telas", menu)
        self.screens_off_action.triggered.connect(self._screens_off)
        self.pause_action = QAction("Pausar brilho automático", menu)
        self.pause_action.setCheckable(True)
        self.pause_action.toggled.connect(self.automation.set_schedule_paused)
        self.pause_action.toggled.connect(self.automation.set_idle_paused)
        self.update_action = QAction(menu)
        self.update_action.setVisible(False)
        self.update_action.triggered.connect(self.updater.act)
        self.updater.changed.connect(self._sync_update_action)
        menu.insertActions(
            quit_action, [self.update_action, self.screens_off_action, self.pause_action]
        )
        menu.insertSeparator(quit_action)

    # -- AltSnap --

    def _sync_altsnap(self) -> None:
        """Abre ou fecha o AltSnap conforme a opção; uma falha vira aviso no painel."""
        if self.windows is None:
            return
        try:
            self.windows.sync(self._config_provider().altsnap_enabled)
        except OSError as error:
            log.warning("AltSnap não abriu", exc_info=True)
            self.service.report_error(error)

    # -- versão nova --

    def _known_update(self) -> str | None:
        if self.updates is None or not self._config.check_updates:
            return None
        return self.updates.available()

    def _check_update(self) -> None:
        """Consulta fora da interface; a resposta volta por `_update_checked`."""
        updates = self.updates
        if updates is None or not self._config.check_updates or not updates.due():
            return

        def run() -> None:
            updates.check()
            with suppress(RuntimeError):  # o app fechou no meio da consulta
                self._update_checked.emit()

        threading.Thread(target=run, name="desk-ctrl-versao", daemon=True).start()

    @Slot()
    def _show_update(self, notify: bool = True) -> None:
        version = self._known_update()
        self._sync_update_action()
        if version is None:
            return
        if notify and self.updates is not None and self.updates.should_notify():
            self.controller.show_message(
                f"{APP_NAME} {version} disponível",
                f"Clique com o botão direito no widget e escolha {self.updater.button()}.",
            )

    @Slot()
    def _sync_update_action(self) -> None:
        self.update_action.setVisible(self._known_update() is not None)
        self.update_action.setText(self.updater.button())
        self.update_action.setEnabled(not self.updater.busy)

    # -- tema --

    @Slot()
    def _on_system_theme_changed(self) -> None:
        if self.display.theme == "system":
            self.apply_theme()

    @Slot()
    def toggle_theme(self) -> None:
        self._set_theme("light" if self.flyout._dark else "dark")

    def _set_theme(self, theme: str) -> None:
        self.display = replace(self.display, theme=theme)
        self.settings.set_theme(theme)
        try:
            self._display_saver(self.display)
        except OSError as error:  # vale nesta sessão, mas não foi gravado
            self.service.report_error(error)
        self.apply_theme()

    @Slot()
    def apply_theme(self) -> None:
        theme = self.display.theme
        dark = self._dark_detector() if theme == "system" else theme == "dark"
        scheme = Qt.ColorScheme.Dark if dark else Qt.ColorScheme.Light
        self.app.styleHints().setColorScheme(  # janelas e campos nativos acompanham
            Qt.ColorScheme.Unknown if theme == "system" else scheme
        )
        self.flyout.apply_theme(dark)
        self.overlay.set_style(build_stylesheet(dark), dark)
        self.controller.menu.setStyleSheet(build_stylesheet(dark))
        icon = app_icon()
        self.app.setWindowIcon(icon)
        self.flyout.setWindowIcon(icon)

    # -- opções de monitor --

    def _apply_display(self) -> None:
        """Leva as opções de monitor atuais para o painel, o menu e a roda do mouse."""
        display = self.display
        self.flyout.scroll_step = display.scroll_panel_amount
        self.screens_off_action.setVisible(display.off_action != "none")
        automatic = display.idle_enabled or (display.schedule_enabled and bool(display.schedule))
        self.pause_action.setVisible(automatic)
        if not automatic:  # sem o item no menu, não haveria como tirar a pausa
            self.pause_action.setChecked(False)
        self._wheel.set_enabled(self._started and display.scroll_enabled)
        self.apply_theme()

    def _find_glass(self, *args):
        return panel_glass(*args) if self._config.follow_translucenttb else None

    def _detected_monitors(self) -> tuple:
        """Todos os monitores, com o nome original e também os escondidos do painel."""
        return getattr(self.service.manager, "detected", ()) or self.service.state.monitors

    def _apply_lights(self, config) -> None:
        """Grava já, para a página saber se deu certo; o serviço só reinicia o modo vivo."""
        self.service.rgb_live.config_store.save(config)
        self.service.submit(MenuAction("rgb_apply_config", config))

    @Slot()
    def open_settings(self) -> None:
        self.flyout.hide()
        self.settings.open()

    @Slot()
    def _screens_off(self) -> None:
        self.flyout.hide()
        self.automation.turn_off()

    @Slot(int)
    def _on_scroll(self, steps: int) -> None:
        if self.display.scroll_enabled:
            self.automation.scroll(steps)

    @Slot(str, int)
    def _show_overlay(self, text: str, value: int) -> None:
        if not self.flyout.isVisible() and self.automation.may_show_overlay():
            self.overlay.show_level(text, value)

    @Slot(list)
    def _on_hotkeys_refused(self, keys: list[str]) -> None:
        self.controller.show_message(
            "Atalho em uso", f"Outro programa já usa: {', '.join(keys)}. Escolha outras teclas."
        )

    # -- estado -> painel --

    @Slot()
    def refresh_state(self) -> None:
        state = self.service.state
        self.automation.on_state()
        if self.dimmer.sync(getattr(self.service.manager, "soft_levels", {})):
            self.flyout.raise_()  # a película nova não pode cobrir o painel
        self.settings.update_state(state)
        if state.batteries != self._last_readings:
            self._last_readings = state.batteries
            self.controller.refresh_now()  # ícones, widget e alertas leem os MESMOS dados
        shown = replace(
            state,
            batteries=display_readings(
                state.batteries,
                self._config.aliases,
                self._config.icons,
                self._config.alert_threshold,
            ),
        )
        self.flyout.set_off_bar(self._config.off_bar)
        self.flyout.apply_state(shown)
        if self.flyout.isVisible():
            self._place_panel()

    def _make_panel(self) -> DeskCtrlFlyout:
        """O painel escolhido nas Configurações, já ligado ao resto do app."""
        classic = self._config.panel_style == PANEL_CLASSICO
        panel = (ClassicFlyout if classic else DeskCtrlFlyout)(
            self.service.submit, self.toggle_theme, on_settings=self.open_settings
        )
        panel.setWindowTitle(APP_NAME)
        panel.anchor_finder = self.widget.global_rect
        panel.glass_finder = self._find_glass
        panel.bar_toggled.connect(self._toggle_on_bar)
        panel.page_changed.connect(lambda: self._place_panel(shrink=True))
        panel.keyboard.view.live_colors = getattr(self.service, "keyboard_colors", dict)
        return panel

    def _change_panel(self) -> None:
        """Troca o painel pelo outro, fechado; `refresh_state` o preenche em seguida."""
        old, self.flyout = self.flyout, self._make_panel()
        self._panel_place = None
        old.hide()  # manda o brilho que ainda esperava
        old.deleteLater()
        self._apply_display()

    @Slot(str)
    def _toggle_on_bar(self, key: str) -> None:
        """Clique num aparelho do painel: tira da barra de tarefas ou põe de volta."""
        cfg = self._config_provider()
        off = [k for k in cfg.off_bar if k != key]
        if len(off) == len(cfg.off_bar):
            off.append(key)
        cfg = replace(cfg, off_bar=off)
        try:
            self._config_saver(cfg)
        except OSError as error:
            self.service.report_error(error)
            return
        self._config = cfg
        self.flyout.set_off_bar(off)
        self.controller.reapply()

    def _on_statuses(self, *_args) -> None:
        self.settings.update_devices()

    def _on_focus_changed(self, _old, new) -> None:
        self.automation.suspend_hotkeys(isinstance(new, QKeySequenceEdit))

    def _on_mode_changed(self, mode: str) -> None:
        self.widget.set_enabled(mode == MODE_TASKBAR)

    def _on_settings_saved(self, cfg: Config | None, display: DisplaySettings) -> None:
        old, self.display = self.display, display
        if display != old:
            self._apply_display()
            self.automation.settings_changed()
        if display.monitors != old.monitors:
            self.service.submit(MenuAction("refresh_monitors"))  # nomes, ordem e limites
        if cfg is None:  # só as opções de monitor mudaram
            return
        self._config = cfg
        motion.configure(cfg.lite_mode, cfg.motions)
        if isinstance(self.flyout, ClassicFlyout) != (cfg.panel_style == PANEL_CLASSICO):
            self._change_panel()
        self.controller.set_visual(cfg.visual, persist=False)  # já gravado pela janela
        self.controller.reapply()
        self.controller.refresh_now()
        self._arm_poll()
        self.refresh_state()  # apelidos e ícones novos, também no painel
        self._show_update(notify=False)  # o aviso foi ligado ou desligado
        self._check_update()
        self._sync_altsnap()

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
            self.flyout.close_panel()
            return
        # `last_hidden_at` é medido pelo painel com este mesmo relógio.
        if monotonic() - self.flyout.last_hidden_at > REOPEN_GUARD_S:
            self.show_panel(anchor)

    def position_panel(self, anchor: QRect | None) -> None:
        point = anchor.center() if anchor is not None and not anchor.isEmpty() else QCursor.pos()
        screen = self.app.screenAt(point) or self.app.primaryScreen()
        # A barra que sabemos medir é a do monitor principal.
        taskbar = self.widget.taskbar() if screen == self.app.primaryScreen() else None
        area = area_without_taskbar(screen.geometry(), screen.availableGeometry(), taskbar)
        self._panel_place = area, anchor
        self._place_panel()

    @Slot()
    def _place_panel(self, shrink: bool = False) -> None:
        """Tamanho e lugar num passo só: em dois, o painel pula na tela quando muda de altura."""
        if self._panel_place is None:
            return
        area, anchor = self._panel_place
        size = self.flyout.fitted_size()
        # Aberto, não encolhe: os botões sairiam de baixo do mouse. Só ao trocar de aba.
        if self.flyout.isVisible() and not shrink:
            size.setHeight(max(size.height(), self.flyout.settled_height()))
        self.flyout.place(QRect(compute_popup_position(area, size, anchor), size))

    def show_panel(self, anchor: QRect | None = None) -> None:
        was_visible = self.flyout.isVisible()
        if not was_visible:
            # Reler por DDC/CI é lento e fica por escolha; HDR e notebook respondem na hora.
            reread = "refresh_monitors" if self.display.check_on_open else "refresh_levels"
            self.service.submit(MenuAction(reread))
            self._config = self._config_provider()  # apelidos editados fora entram ao abrir
            self.refresh_state()
            self.position_panel(anchor)
            self.flyout.open_panel()
            self.service.submit(MenuAction("rgb_check"))
        self.flyout.raise_()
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
        if socket.bytesAvailable() >= len(_SHOW_REQUEST):  # os dois pedidos têm o mesmo tamanho
            request = socket.read(len(_SHOW_REQUEST))
            socket.disconnectFromServer()
            if request == _SHOW_REQUEST:
                self.show_panel()
            elif request == _QUIT_REQUEST:
                self.controller.quit()

    # -- ciclo de vida --

    def start(self) -> None:
        self._started = True
        self.service.start(self._bridge.state_updated.emit)
        self.controller.start()
        self.automation.start()
        self._wheel.set_enabled(self.display.scroll_enabled)
        self._arm_poll()
        self._connections.start()
        self._update_timer.start()
        QTimer.singleShot(UPDATE_FIRST_CHECK_MS, self, self._check_update)
        self._sync_altsnap()

    def shutdown(self) -> None:
        """Encerra serviço, leitores e laço da bandeja. Pode ser chamado mais de uma vez."""
        if self._closed:
            return
        self._closed = True
        self._poll.stop()
        self._connections.stop()
        self._update_timer.stop()
        if self.windows is not None:
            self.windows.close()
        self._wheel.set_enabled(False)
        self.automation.stop()
        self.overlay.hide()
        self.dimmer.sync({})
        if self._server is not None:
            self._server.close()
        self.flyout.hide()
        self.widget.set_enabled(False)
        if self._started:
            self._started = False
            self.service.stop()  # também para o X11 passivo e a thread do AK820


def quit_running_instance(wait_s: float = 10.0) -> int:
    """Fecha a instância que já roda e espera ela terminar (instalador e desinstalador)."""
    limit = monotonic() + wait_s
    asked = False
    while True:
        instance = SingleInstance()
        if instance.acquired:
            instance.release()
            return 0
        if monotonic() > limit:
            return 1
        if not asked:
            asked = notify_existing_instance(INSTANCE_SERVER_NAME, 1000, _QUIT_REQUEST)
        time.sleep(0.1)


def run_unified() -> int:
    """Abre o app. Se já houver uma instância, mostra o painel dela e sai."""
    instance = SingleInstance()
    if not instance.acquired:
        show_running_instance()
        return 0
    try:
        set_app_user_model_id(APP_USER_MODEL_ID)
        migrate_old_name_data()
        error_log.setup()  # depois da migração: a pasta de dados já é a definitiva
        with suppress(OSError):  # registro recusado: o app abre do mesmo jeito
            autostart.migrate_old_name()
        if getattr(sys, "frozen", False):
            try:
                migrate_store_python_data()
            except OSError:
                pass  # sem os dados do Python da Store o app começa do zero, mas abre
            with suppress(OSError):
                autostart.point_to_this_app()
        app = QApplication(sys.argv[:1])
        app.setQuitOnLastWindowClosed(False)
        app.setWindowIcon(app_icon())
        translator = QTranslator(app)  # botões padrão do Qt (Sim, Não, Cancelar)
        if translator.load(
            "qtbase_pt_BR", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
        ):
            app.installTranslator(translator)
        batteries = UnifiedBatteries(
            BatteryManager(
                controller_reader=DualSenseBatteryReader(
                    full_report=lambda: load_config().dualsense_battery
                )
            ),
            Ak820Source(
                interval_s=lambda: load_config().interval_s,
                memory=ChargeMemory(app_dir() / "carga.json"),
            ),
        )
        # A cada comando o serviço lê as opções que o app tem na memória, não o arquivo.
        host: UnifiedApp | None = None
        initial = load_display_settings()
        service = DisplayService(lambda: host.display if host else initial, batteries=batteries)
        host = UnifiedApp(
            app,
            service,
            system_window=SystemWindow(),
            updates=UpdateCheck(),
            windows=altsnap.Manager(),
        )
        try:
            host.start()
            return app.exec()
        finally:
            host.shutdown()
    except Exception:
        error_log.log.critical("O app fechou por um erro", exc_info=True)
        raise
    finally:
        error_log.shutdown()
        instance.release()
