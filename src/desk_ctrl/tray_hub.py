"""Bandeja do sistema: um ícone por dispositivo, com a % desenhada."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import datetime

from PySide6.QtCore import QObject, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QFont,
    QIcon,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from desk_ctrl.alerts import Alert, AlertTracker
from desk_ctrl.app_icon import app_icon
from desk_ctrl.battery import read_all
from desk_ctrl.config import (
    MODE_TASKBAR,
    MODE_TRAY,
    VISUALS,
    Config,
    load_config,
    migrate_store_python_data,
    reread_config,
    save_config,
)
from desk_ctrl.flyout import FlyoutPanel, kind_of, level_color
from desk_ctrl.history import start_history
from desk_ctrl.identity import APP_NAME
from desk_ctrl.monitor import DeviceStatus, status_summary
from desk_ctrl.reader_loop import ReadLoop
from desk_ctrl.screen_windows import panel_material
from desk_ctrl.settings_window import SettingsOpener
from desk_ctrl.single_instance import SingleInstance
from desk_ctrl.taskbar_widget import TaskbarWidget
from desk_ctrl.visual import VISUAL_LABELS

COLOR_TEXT = QColor("#ffffff")
COLOR_BOLT = QColor("#facc15")
COLOR_BOLT_EDGE = QColor("#1f2937")
CHARGING_TEXT_WIDTH = 0.68  # fração do ícone para o número quando há raio

ICON_SIZE = 64
ALERT_DURATION_MS = 10_000
ALERT_ICON_HOLD_S = (ALERT_DURATION_MS + 1500) / 1000  # modo barra: ícone à mostra no aviso
QUIT_WAIT_S = 0.5  # "Sair" não espera a leitura (até 30 s); a thread é daemon


def _draw_bolt(painter: QPainter) -> None:
    """Raio amarelo no canto inferior direito: o dispositivo está carregando."""
    s = ICON_SIZE / 64  # coordenadas pensadas para 64 px
    bolt = QPolygonF(
        [
            QPointF(56 * s, 10 * s),
            QPointF(45 * s, 34 * s),
            QPointF(53 * s, 34 * s),
            QPointF(48 * s, 54 * s),
            QPointF(61 * s, 28 * s),
            QPointF(53 * s, 28 * s),
            QPointF(59 * s, 10 * s),
        ]
    )
    painter.setPen(QPen(COLOR_BOLT_EDGE, 3 * s))
    painter.setBrush(COLOR_BOLT)
    painter.drawPolygon(bolt)


def render_icon(
    level: int | None, asleep: bool = False, threshold: int = 20, charging: bool = False
) -> QIcon:
    """Quadrado arredondado colorido com a % escrita. `level=None` desenha um traço.

    `charging` reserva uma faixa à direita para o raio; o número vai para a esquerda, menor,
    sem nenhum algarismo coberto.
    """
    pixmap = QPixmap(ICON_SIZE, ICON_SIZE)
    pixmap.fill(Qt.GlobalColor.transparent)
    color = level_color(level, asleep, threshold)
    text = "–" if level is None else str(level)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawRoundedRect(QRectF(0, 0, ICON_SIZE, ICON_SIZE), 12, 12)
    font = QFont("Segoe UI")
    font.setBold(True)
    if charging:
        text_area = QRectF(0, 0, ICON_SIZE * CHARGING_TEXT_WIDTH, ICON_SIZE)
        font.setPixelSize(int(ICON_SIZE * (0.36 if len(text) >= 3 else 0.5)))
    else:
        text_area = QRectF(0, 0, ICON_SIZE, ICON_SIZE)
        font.setPixelSize(int(ICON_SIZE * (0.5 if len(text) >= 3 else 0.7)))
    painter.setFont(font)
    painter.setPen(COLOR_TEXT)
    painter.drawText(text_area, Qt.AlignmentFlag.AlignCenter, text)
    if charging:
        _draw_bolt(painter)
    painter.end()
    return QIcon(pixmap)


def tooltip_text(status: DeviceStatus, now: datetime | None = None) -> str:
    return status_summary(status, now)


def apply_aliases(
    statuses: list[DeviceStatus],
    aliases: Mapping[str, str],
    icons: Mapping[str, str] | None = None,
) -> list[DeviceStatus]:
    """Lista para exibição, com o apelido no lugar do nome e o ícone escolhido. A original não muda.

    Sem ícone escolhido, o tipo é fixado pelo nome original: um apelido não pode trocar o
    símbolo do dispositivo.
    """
    icons = icons or {}
    shown = []
    for s in statuses:
        device_id = s.device.id
        if device_id not in aliases and device_id not in icons:
            shown.append(s)
            continue
        changes = {"kind": icons.get(device_id) or kind_of(s.device)}
        if device_id in aliases:
            changes["name"] = aliases[device_id]
        shown.append(replace(s, device=replace(s.device, **changes)))
    return shown


class TrayController(QObject):
    """Mantém um QSystemTrayIcon por dispositivo (até 7) e um ícone neutro se não houver nenhum."""

    settings_requested = Signal()
    icon_clicked = Signal()  # clique esquerdo em qualquer ícone: abrir/fechar o painel
    readings_changed = Signal(object)  # lista de DeviceStatus com os nomes originais (histórico)
    statuses_changed = Signal(object, int)  # (lista de DeviceStatus, limite de alerta)
    error_occurred = Signal(str)
    alert_raised = Signal(object)  # Alert
    mode_changed = Signal(str)  # MODE_TRAY ou MODE_TASKBAR, quando a config muda
    visual_changed = Signal(str)  # o visual escolhido (um de VISUALS), na hora
    visual_save_failed = Signal(str)  # a escolha vale nesta sessão, mas não foi gravada
    _updated = Signal(object)
    _failed = Signal(str)

    def __init__(
        self,
        config_provider: Callable[[], Config] = load_config,
        reader: Callable[[], list] = read_all,
        clock: Callable[[], float] = time.monotonic,
        config_saver: Callable[[Config], None] = save_config,
    ) -> None:
        super().__init__()
        self._config_provider = config_provider
        self._config_saver = config_saver
        self._clock = clock
        self._alert_until: dict[str, float] = {}  # id -> até quando o ícone fica à mostra
        self._icons: dict[str, QSystemTrayIcon] = {}
        self._placeholder: QSystemTrayIcon | None = None
        self.last_clicked_rect = QRect()  # geometria do último ícone clicado (vazia: não sei)
        self._alerts = AlertTracker()
        self._mode: str | None = None
        self._last: list[DeviceStatus] = []  # com os nomes originais
        self._got_reading = False  # já chegou alguma leitura
        self._error = ""  # da última leitura; vazio se ela deu certo
        self._visual = config_provider().visual
        self._menu = QMenu()
        self._menu.addAction("Configurações", self.settings_requested.emit)
        self._visual_menu = self._menu.addMenu("Visual")
        self._visual_actions = {}
        group = self._visual_group = QActionGroup(self)  # exclusivo: só um visual marcado
        group.setExclusive(True)
        for key in VISUALS:
            action = self._visual_menu.addAction(VISUAL_LABELS[key])
            action.setCheckable(True)
            action.setChecked(key == self._visual)
            action.setData(key)
            group.addAction(action)
            self._visual_actions[key] = action
        # Método ligado, não lambda que captura `self`: ver `HistoryView.__init__`.
        group.triggered.connect(self._on_visual_action)
        self._menu.addAction("Sair", self.quit)
        self._updated.connect(self._on_reading)
        self._failed.connect(self._show_error)
        self._loop = ReadLoop(
            config_provider,
            on_update=self._updated.emit,
            on_error=self._failed.emit,
            reader=reader,
        )

    @property
    def menu(self) -> QMenu:
        return self._menu

    def _on_visual_action(self, action: QAction) -> None:
        self.set_visual(str(action.data()))

    @property
    def visual(self) -> str:
        return self._visual

    def set_visual(self, visual: str, persist: bool = True) -> None:
        """Troca o visual na hora (menu e Configurações) e, com `persist`, grava na config.

        Se a gravação falhar, o visual vale nesta sessão e `visual_save_failed` avisa.
        """
        if visual not in VISUALS:
            return
        self._visual_actions[visual].setChecked(True)
        if persist and visual != self._config_provider().visual:
            try:
                self._config_saver(replace(self._config_provider(), visual=visual))
            except OSError as exc:
                self.visual_save_failed.emit(str(exc))
        if visual != self._visual:
            self._visual = visual
            self.visual_changed.emit(visual)

    def start(self) -> None:
        # Também no modo barra: até a primeira leitura o widget não tem o que mostrar, e o ícone
        # neutro é o único lugar para abrir Configurações ou sair.
        self._show_placeholder(f"{APP_NAME}: lendo dispositivos…")
        self._loop.start()

    def reapply(self) -> None:
        """Reaplica a última leitura com a config atual (por exemplo, depois de salvar).

        Antes da primeira leitura não há o que reaplicar, e "lendo…" (ou o erro) fica na tela.
        Parte de todos os conhecidos: com "mostrar dormindo" desligado, o laço não os entrega.
        """
        if self._got_reading:
            self._apply(self.known_statuses())
            if self._error:  # salvar não apaga da tela um erro que continua valendo
                self._show_error(self._error)

    def known_statuses(self) -> list[DeviceStatus]:
        """Dispositivos conhecidos, inclusive dormindo, com o nome original (sem apelido)."""
        known = self._loop.known()
        ids = {s.device.id for s in known}
        return known + [s for s in self._last if s.device.id not in ids]

    def _tray_mode(self) -> bool:
        return self._config_provider().mode == MODE_TRAY

    def refresh_now(self) -> None:
        self._loop.refresh_now()

    def quit(self) -> None:
        self._loop.stop(timeout=QUIT_WAIT_S)
        for icon in self._icons.values():
            icon.hide()
        if self._placeholder is not None:
            self._placeholder.hide()
        QApplication.quit()

    def _new_icon(self) -> QSystemTrayIcon:
        icon = QSystemTrayIcon()
        icon.setContextMenu(self._menu)
        icon.activated.connect(self._on_activated)
        return icon

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            # Onde o ícone clicado está: quem abre o painel o posiciona junto dele.
            sender = self.sender()
            self.last_clicked_rect = (
                sender.geometry() if isinstance(sender, QSystemTrayIcon) else QRect()
            )
            self.icon_clicked.emit()

    def _show_placeholder(self, message: str) -> None:
        if self._placeholder is None:
            self._placeholder = self._new_icon()
        self._placeholder.setIcon(render_icon(None))
        self._placeholder.setToolTip(message)
        self._placeholder.show()

    def _on_reading(self, statuses: list[DeviceStatus]) -> None:
        self._error = ""  # se a leitura falhou, o aviso de erro vem logo depois
        self._apply(statuses)

    def _apply(self, statuses: list[DeviceStatus]) -> None:
        cfg = self._config_provider()
        threshold = cfg.alert_threshold
        show_icons = cfg.mode == MODE_TRAY
        self._got_reading = True
        self._last = list(statuses)
        self.readings_changed.emit(self._last)  # antes da exibição: o painel relê o histórico
        if not cfg.show_asleep:  # só na exibição: marcar de novo vale na hora
            statuses = [s for s in statuses if not s.asleep]
        # Ponto único: daqui em diante, exibição (apelido e ícone escolhidos).
        statuses = apply_aliases(statuses, cfg.aliases, cfg.icons)
        if cfg.mode != self._mode:
            self._mode = cfg.mode
            self.mode_changed.emit(cfg.mode)
        wanted = {s.device.id for s in statuses}
        for key in list(self._icons):
            if key not in wanted:
                self._icons.pop(key).hide()
        for status in statuses:
            icon = self._icons.get(status.device.id)
            if icon is None:
                icon = self._icons[status.device.id] = self._new_icon()
            charging = status.device.charging and not status.asleep
            icon.setIcon(
                render_icon(status.device.level, status.asleep, threshold, charging=charging)
            )
            icon.setToolTip(tooltip_text(status))
            icon.setVisible(show_icons or self._alert_showing(status.device.id))
        if statuses:
            if self._placeholder is not None:
                self._placeholder.hide()
        else:  # nos dois modos: sem dispositivo o widget some, e é preciso onde clicar
            # "respondendo": com "mostrar dormindo" desligado, pode haver dispositivos ocultos.
            self._show_placeholder(f"{APP_NAME}: nenhum dispositivo respondendo")
        self.statuses_changed.emit(statuses, threshold)
        for alert in self._alerts.check(statuses, threshold):
            self._notify(alert)

    def _notify(self, alert: Alert) -> None:
        """Notificação do Windows pelo ícone do próprio dispositivo.

        No modo barra os ícones ficam escondidos, mas só um ícone visível consegue notificar:
        ele aparece na bandeja apenas durante o aviso.
        """
        self.alert_raised.emit(alert)
        icon = self._icons.get(alert.device.id)
        if icon is None:
            return
        device_id = alert.device.id
        # Cada aviso estende o prazo: um segundo alerta não é cortado pelo timer do primeiro.
        self._alert_until[device_id] = self._clock() + ALERT_ICON_HOLD_S
        icon.show()
        QTimer.singleShot(int(ALERT_ICON_HOLD_S * 1000), lambda: self._hide_transient(device_id))
        icon.showMessage(
            alert.title, alert.text, QSystemTrayIcon.MessageIcon.Warning, ALERT_DURATION_MS
        )

    def _alert_showing(self, device_id: str) -> bool:
        return self._clock() < self._alert_until.get(device_id, float("-inf"))

    def _hide_transient(self, device_id: str) -> None:
        """Fim do prazo do aviso: no modo barra o ícone volta a se esconder."""
        if self._tray_mode():
            return
        if self._alert_showing(device_id):
            # Outro aviso chegou depois, ou o timer do Qt (impreciso acima de 2 s) disparou
            # antes do prazo: agenda de novo para o que falta, senão o ícone nunca some.
            remaining = self._alert_until[device_id] - self._clock()
            QTimer.singleShot(int(remaining * 1000) + 50, lambda: self._hide_transient(device_id))
            return
        self._alert_until.pop(device_id, None)
        icon = self._icons.get(device_id)
        if icon is not None:
            icon.hide()

    def _show_error(self, message: str) -> None:
        self._error = message
        self.error_occurred.emit(message)
        if not self._icons:  # nada na tela, mesmo que haja dormindo oculto
            self._show_placeholder(f"{APP_NAME}: erro ao ler a bateria ({message})"[:127])


def wire_visual(
    controller: TrayController,
    panel: FlyoutPanel,
    widget: TaskbarWidget,
    settings: SettingsOpener,
) -> None:
    """A troca de visual (menu ou Configurações) chega ao painel, ao widget e às Configurações."""
    controller.visual_changed.connect(panel.set_visual)
    controller.visual_changed.connect(widget.set_visual)
    controller.visual_changed.connect(settings.set_visual)


def follow_translucenttb() -> bool:
    """A opção "seguir o TranslucentTB", lida do arquivo a cada abertura do painel."""
    return load_config().follow_translucenttb


def run_tray() -> int:
    instance = SingleInstance()
    if not instance.acquired:
        return 0  # já há uma bandeja aberta (por exemplo, a do "Iniciar com o Windows")
    if getattr(sys, "frozen", False):
        try:
            migrate_store_python_data()
        except OSError:
            pass  # sem os dados antigos o app começa do zero, mas abre
    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(app_icon())  # antes de qualquer janela: Configurações herdam o ícone
    controller = TrayController()
    history, recorder = start_history()
    controller.readings_changed.connect(recorder.record)
    widget = TaskbarWidget(visual=controller.visual)
    panel = FlyoutPanel(
        history=history,
        anchor_finder=widget.global_rect,
        visual=controller.visual,
        material_finder=panel_material,
        follow=follow_translucenttb,
    )
    panel.set_history_enabled(load_config().show_history)  # a opção salva vale desde a abertura
    controller.statuses_changed.connect(panel.set_statuses)
    controller.error_occurred.connect(panel.set_error)
    controller.icon_clicked.connect(panel.toggle)
    widget.set_menu(controller.menu)
    controller.statuses_changed.connect(widget.set_statuses)
    controller.mode_changed.connect(lambda mode: widget.set_enabled(mode == MODE_TASKBAR))
    widget.clicked.connect(panel.toggle)

    def on_settings_saved(cfg: Config) -> None:
        controller.set_visual(cfg.visual, persist=False)  # já gravado pela janela
        panel.set_history_enabled(cfg.show_history)
        controller.reapply()
        controller.refresh_now()

    settings = SettingsOpener(
        load_config,
        on_saved=on_settings_saved,
        devices=controller.known_statuses,
        reload=reread_config,
    )
    wire_visual(controller, panel, widget, settings)
    controller.statuses_changed.connect(lambda *_args: settings.update_devices())
    controller.settings_requested.connect(settings.open)
    controller.start()
    try:
        return app.exec()
    finally:
        instance.release()
