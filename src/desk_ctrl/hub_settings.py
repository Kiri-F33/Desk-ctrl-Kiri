"""Configurações do app: as opções do BatteryHub e do Twinkle Tray numa janela só.

Um cartão por opção, com menu lateral. Cada mudança vale na hora, sem botão Salvar.
"""

from __future__ import annotations

import copy
import html
import json
from collections.abc import Callable, Sequence
from dataclasses import asdict, replace

from PySide6.QtCore import QEvent, QSignalBlocker, QSize, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QKeyEvent,
    QKeySequence,
    QPalette,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from desk_ctrl import altsnap, altsnap_options, app_setup, aura_service, autostart, motion
from desk_ctrl.altsnap_options import (
    COLOR,
    KEYS,
    LIST,
    MASK,
    NUMBER,
    SHORTCUT,
    SWITCH,
    TEXT,
)
from desk_ctrl.config import (
    ALIAS_MAX,
    PANEL_CLASSICO,
    PANEL_NOVO,
    THRESHOLD_MAX,
    THRESHOLD_MIN,
    VISUALS,
    Config,
    app_dir,
    clean_alias,
    save_config,
)
from desk_ctrl.dark_window import DarkDress
from desk_ctrl.device_view import (
    ICON_CHOICES,
    status_detail,
)
from desk_ctrl.display_settings import (
    DisplaySettings,
    Hotkey,
    ScheduleItem,
    load_display_settings,
    save_display_settings,
    settings_from_dict,
)
from desk_ctrl.error_log import LOG_NAME
from desk_ctrl.identity import APP_NAME, APP_VERSION
from desk_ctrl.look import DARK as LOOK
from desk_ctrl.monitor import DeviceStatus
from desk_ctrl.monitors_ddcci import MonitorInfo
from desk_ctrl.motion_blocks import BLOCKS, choices_for, clean_motions, default_for
from desk_ctrl.motion_demo import MotionDemo
from desk_ctrl.rgb_live import RgbConfigStore, RgbLiveConfig
from desk_ctrl.settings_lights import LightsPage
from desk_ctrl.settings_rows import (
    CONTROL_HEIGHT,
    KIND_LABELS,
    LIVE,
    OVERLAY_CHOICES,
    Card,
    ColorEdit,
    Expander,
    HotkeyRow,
    IntervalPicker,
    ItemList,
    MaskButton,
    MonitorRow,
    OrderList,
    Page,
    ScheduleRow,
    ShortcutEdit,
    Switch,
    Tabs,
    WheelGuard,
    combo,
    glyph_icon,
    named,
    note,
    spin,
)
from desk_ctrl.title_bar import paint_title_bar
from desk_ctrl.translucenttb import settings_paths
from desk_ctrl.updater import Updater
from desk_ctrl.visual import VISUAL_LABELS

PANEL_CHOICES = (
    (PANEL_NOVO, "Novo, com abas (padrão)"),
    (PANEL_CLASSICO, "Clássico"),
)
THEME_CHOICES = (
    ("system", "Preferências do sistema (padrão)"),
    ("dark", "Escuro"),
    ("light", "Claro"),
)
OFF_CHOICES = (
    ("software", "Sinal do Windows (padrão)"),
    ("hardware", "Desligar o monitor (DDC/CI)"),
    ("both", "Os dois"),
    ("none", "Nenhum (esconder do menu)"),
)
SPEED_CHOICES = (
    ("instant", "Instantâneo"),
    ("very_fast", "Muito rápido"),
    ("fast", "Rápido"),
    ("normal", "Normal"),
    ("slow", "Lento"),
    ("very_slow", "Muito lento"),
)
APPLY_DELAY_MS = 350
DARK = {  # a janela é sempre escura, seja qual for o tema do app
    "page": LOOK.page, "card": LOOK.block, "selected": LOOK.button,
    "line": LOOK.border, "hint": LOOK.secondary, "error": LOOK.low,
}  # fmt: skip


class DeviceCard(Card):
    """Apelido e ícone de um aparelho com bateria."""

    def __init__(self, status: DeviceStatus, alias: str, icon: str) -> None:
        self.edit = QLineEdit(alias)
        self.edit.setMaxLength(ALIAS_MAX)
        self.edit.setPlaceholderText("Apelido")
        self.edit.setMinimumSize(140, CONTROL_HEIGHT)
        self.icon = combo(ICON_CHOICES, icon)
        super().__init__("", " ", MonitorRow._side_by_side(self.edit, self.icon))
        self.set_status(status)

    def set_status(self, status: DeviceStatus) -> None:
        self.title.setText(status.device.name)
        self.hint.setText(status_detail(status))

    def set_gone(self) -> None:
        """Saiu do PC com a janela aberta: o apelido ainda pode ser mudado."""
        self.hint.setText("Desconectado")


class HubSettingsWindow(QWidget):
    saved = Signal(object, object)  # Config (None se não mudou), DisplaySettings
    features_wanted = Signal()  # reler os recursos DDC/CI

    def __init__(
        self,
        config: Config,
        settings: DisplaySettings,
        autostart_enabled: bool,
        monitors: Sequence[MonitorInfo] = (),
        devices: Sequence[DeviceStatus] = (),
        detect: Callable[[str], None] = lambda device: None,
        send_feature: Callable[[MonitorInfo, int, int], None] = lambda monitor, code, value: None,
        apply_autostart: Callable[[bool], None] = autostart.set_enabled,
        save: Callable[[Config], None] = save_config,
        save_display: Callable[[DisplaySettings], None] = save_display_settings,
        reload: Callable[[], Config | None] | None = None,
        updater: Updater | None = None,
        load_lights: Callable[[], RgbLiveConfig] = lambda: RgbConfigStore().load(),
        apply_lights: Callable[[RgbLiveConfig], None] = lambda c: RgbConfigStore().save(c),
    ) -> None:
        super().__init__()
        self._updater = updater or Updater()
        self._load_lights, self._apply_lights = load_lights, apply_lights
        self._altsnap_problem = ""  # por que o AltSnap não pôde ser preparado
        self._save_problem = ""  # por que o config.json ou as opções de monitor não gravaram
        self._altsnap_save_problem = ""  # idem para o AltSnap.ini
        self._discard = False  # fechar sem avisar (as opções acabaram de ser redefinidas)
        self._close_warned = ""  # o problema de que já se avisou: fechar de novo descarta
        self._altsnap_loaded = False  # só é preparado e lido ao abrir a aba Mover janelas
        self.setWindowTitle(f"{APP_NAME} · Configurações")
        self.setObjectName("hubSettings")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self._config = config
        self._base = copy.deepcopy(settings)
        self._save, self._save_display, self._reload = save, save_display, reload
        self._apply_autostart = apply_autostart
        self._detect, self._send_feature = detect, send_feature
        self._monitors = sorted(monitors, key=lambda m: settings.prefs(m.monitor_id).order)
        self._names = [
            (m.monitor_id, settings.prefs(m.monitor_id).name or m.friendly_name)
            for m in self._monitors
        ]
        self._guard = WheelGuard(self)
        self._clicks = motion.ClickMotion(self)
        self._apply_timer = QTimer(self)
        self._apply_timer.setSingleShot(True)
        self._apply_timer.setInterval(APPLY_DELAY_MS)
        self._apply_timer.timeout.connect(self.apply_now)

        self.nav = named(QListWidget(), "nav")
        self.nav.setIconSize(QSize(20, 20))
        self.stack = QStackedWidget()
        self.pages: dict[str, int] = {}
        self._glyphs: list[str] = []
        general = Tabs(
            "Geral",
            ("App", self._app_page(autostart_enabled)),
            ("Aparência", self._look_page()),
            ("Animações", self._motion_page()),
        )
        monitors_tabs = Tabs(
            "Monitores",
            ("Monitores", self._monitors_page()),
            ("Brilho automático", self._automatic_page()),
            ("Desligar e avançado", self._power_page()),
        )
        self.shortcuts = Tabs(
            "Atalhos e janelas",
            ("Teclas e mouse", self._hotkeys_page()),
            ("Mover janelas", self._windows_page()),
        )
        self.shortcuts.shown.connect(self._shortcuts_shown)
        for name, glyph, page in (
            ("Geral", "\ue713", general),
            ("Monitores", "\ue7f4", monitors_tabs),
            ("Luzes", "\ue82f", self._lights_page()),
            ("Baterias", "\ue83f", self._battery_page()),
            ("Atalhos e janelas", "\ue765", self.shortcuts),
            ("Ajuda", "\ue897", self._help_page()),
        ):
            for part in page.pages if isinstance(page, Tabs) else (page,):
                part.body.addStretch(1)
            self.pages[name] = self.stack.addWidget(page)
            self._glyphs.append(glyph)
            self.nav.addItem(QListWidgetItem(name))
        self.nav.currentRowChanged.connect(self._show_page)
        self.nav.setCurrentRow(0)

        self.error_label = named(QLabel(), "error")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        right = QVBoxLayout()
        right.setSpacing(0)
        right.addWidget(self.stack, 1)
        right.addWidget(self.error_label)
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.nav.setFixedWidth(204)
        root.addWidget(self.nav)
        root.addLayout(right, 1)
        DarkDress(self, follow_system=self._base.theme == "system")
        self._restyle()
        self.set_devices(devices)
        self._wire()
        self.setMinimumSize(760, 480)
        self.resize(1000, 700)

    def _restyle(self) -> None:
        palette = self.palette()  # a escura, posta por `DarkDress`
        text = palette.color(QPalette.ColorRole.WindowText)
        c = DARK
        accent = palette.color(QPalette.ColorRole.Accent).name()
        faded = palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText).name()
        self.setStyleSheet(
            f"QWidget#hubSettings, QWidget#pageHost {{ background: {c['page']}; }}"
            f"QScrollArea, QStackedWidget {{ background: {c['page']}; border: none; }}"
            f"QListWidget#nav {{ background: {c['page']}; border: none; }}"
            "QListWidget#nav { padding: 16px 8px; font-size: 13px; outline: none; }"
            "QListWidget#nav::item { height: 34px; padding-left: 8px; margin: 1px 0;"
            f" border-radius: 6px; color: {c['hint']}; }}"
            f"QListWidget#nav::item:hover {{ background: {c['card']}; color: {text.name()}; }}"
            f"QListWidget#nav::item:selected {{ background: {c['selected']};"
            f" color: {text.name()}; }}"
            f"QFrame#card {{ background: {c['card']}; border: none; border-radius: 6px; }}"
            f"QFrame#row {{ background: transparent; border: none;"
            f" border-top: 1px solid {c['line']}; }}"
            "QFrame#expandHeader { background: transparent; border: none; }"
            f"QFrame#nestedItem {{ background: {c['page']}; border: none; border-radius: 4px; }}"
            "QPushButton#expandArrow { font-family: 'Segoe Fluent Icons', 'Segoe MDL2 Assets';"
            " font-size: 12px; background: transparent; border: none; border-radius: 4px; }"
            f"QPushButton#expandArrow:hover {{ background: {c['selected']}; }}"
            "QListWidget#orderList { background: transparent; border: none; outline: none; }"
            "QListWidget#orderList::item { border-radius: 4px; padding-left: 8px;"
            f" color: {text.name()}; }}"
            f"QListWidget#orderList::item:hover, QListWidget#orderList::item:selected"
            f" {{ background: {c['selected']}; }}"
            "QLabel#pageTitle { font-size: 22px; font-weight: 600; }"
            "QPushButton#pageTab { font-size: 13px; background: transparent; border: none;"
            f" border-radius: 6px; padding: 7px 14px; color: {c['hint']}; }}"
            f"QPushButton#pageTab:hover {{ background: {c['card']}; color: {text.name()}; }}"
            f"QPushButton#pageTab:focus {{ background: {c['card']}; }}"
            f"QPushButton#pageTab:checked {{ background: {c['selected']}; color: {text.name()}; }}"
            "QLabel#sectionTitle { font-size: 13px; font-weight: 600; padding: 4px 0;"
            f" color: {accent}; }}"
            "QLabel#cardTitle { font-size: 13px; }"
            "QFrame#expandHeader QLabel#cardTitle { font-weight: 600; }"
            f"QLabel#cardTitle:disabled {{ color: {faded}; }}"
            "QLabel#monitorTitle { font-size: 15px; font-weight: 600; }"
            f"QLabel#cardHint {{ font-size: 12px; color: {c['hint']}; }}"
            f"QLabel#cardHint:disabled {{ color: {faded}; }}"
            f"QLabel#error {{ color: {c['error']}; padding: 10px 24px; }}"
        )
        self._title_bar()
        for index, glyph in enumerate(self._glyphs):
            self.nav.item(index).setIcon(glyph_icon(glyph, QColor(c["hint"]), QColor(accent)))
        if self.order is not None:
            self.order.set_icon(glyph_icon("\ue7f4", text))

    def _title_bar(self) -> None:
        text = self.palette().color(QPalette.ColorRole.WindowText)
        paint_title_bar(self, QColor(DARK["page"]), text)

    def event(self, event) -> bool:
        # Trocando o tema do app, o Qt repinta a barra de título com ele, depois destes avisos: a
        # janela refaz a dela na volta seguinte do laço, para continuar escura.
        if event.type() in (QEvent.Type.ThemeChange, QEvent.Type.ApplicationPaletteChange):
            QTimer.singleShot(0, self, self._title_bar)
        return super().event(event)

    def _wire(self) -> None:
        """Toda mudança em qualquer campo agenda a gravação. Pode ser chamado de novo."""
        for kind, signal in (
            (QCheckBox, "toggled"),
            (QComboBox, "currentIndexChanged"),
            (QSpinBox, "valueChanged"),
            (QDoubleSpinBox, "valueChanged"),
            (QTimeEdit, "timeChanged"),
            (QLineEdit, "textChanged"),
            (QKeySequenceEdit, "keySequenceChanged"),
        ):
            for widget in self.findChildren(kind):
                if widget.property("wired"):
                    continue
                widget.setProperty("wired", True)
                if kind in (QComboBox, QSpinBox, QDoubleSpinBox, QTimeEdit):
                    widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                    widget.installEventFilter(self._guard)
                if not widget.property(LIVE):
                    getattr(widget, signal).connect(self.touch)

        self._clicks.watch(*self.findChildren(QPushButton))

    def _show_page(self, index: int) -> None:
        if self.stack.widget(index) is self.shortcuts:
            self._shortcuts_shown(self.shortcuts.current_tab())
        motion.swap(
            self.stack,
            motion.style("pages"),
            lambda: self.stack.setCurrentIndex(index),
            forward=index > self.stack.currentIndex(),
        )

    def _shortcuts_shown(self, tab: int) -> None:
        if tab == 1 and not self._altsnap_loaded:
            self._load_altsnap()

    def place(self) -> tuple[int, int]:
        """O item do menu e a aba abertos agora."""
        row = self.nav.currentRow()
        page = self.stack.widget(row)
        return row, page.current_tab() if isinstance(page, Tabs) else 0

    def go_to(self, row: int, tab: int = 0) -> None:
        page = self.stack.widget(row)
        if isinstance(page, Tabs):
            page.show_tab(tab)
        self.nav.setCurrentRow(row)

    def touch(self, *_args) -> None:
        self._apply_timer.start()

    def _list_changed(self) -> None:
        self._wire()
        self.touch()

    # -- páginas --

    def _app_page(self, autostart_enabled: bool) -> Page:
        page = Page("")
        self.start = Switch(autostart_enabled)
        self.start.setProperty(LIVE, True)  # vai para o registro do Windows, não para o arquivo
        self.start.toggled.connect(self._toggle_autostart)
        page.card("Abrir ao iniciar o Windows", "", self.start)
        self.check_updates = Switch(self._config.check_updates)
        page.card(
            "Avisar quando sair uma versão nova",
            "Consulta o GitHub uma vez por dia. Nada é baixado sozinho.",
            self.check_updates,
        )
        return page

    def _look_page(self) -> Page:
        page = Page("")
        self.theme = combo(THEME_CHOICES, self._base.theme)
        page.card("Tema", "", self.theme)
        self.visual = combo([(key, VISUAL_LABELS[key]) for key in VISUALS], self._config.visual)
        page.card("Visual do widget", "Aparência na barra de tarefas.", self.visual)
        self.panel_style = combo(PANEL_CHOICES, self._config.panel_style)
        page.card(
            "Painel",
            "O clássico mostra tudo de uma vez, mas não tem os controles do teclado.",
            self.panel_style,
        )
        self.follow_glass = Switch(self._config.follow_translucenttb)
        card = page.card(
            "Painel segue o TranslucentTB",
            "O fundo do painel fica de vidro, com o efeito que você escolheu para a barra.",
            self.follow_glass,
        )
        card.setVisible(bool(settings_paths()))  # sem o TranslucentTB, não faria diferença
        return page

    def _help_page(self) -> Page:
        page = Page("Ajuda")
        self.update_button = QPushButton()
        self.update_button.setMinimumSize(170, CONTROL_HEIGHT)
        self.update_button.clicked.connect(self._updater.act)
        self.about_card = page.card(
            f"{APP_NAME} {APP_VERSION}", self._updater.hint(), self.update_button
        )
        self._updater.changed.connect(self._show_update)
        self._show_update()
        page.section("Solução de problemas")
        self.report_button, self.reset_button = QPushButton("Salvar…"), QPushButton("Redefinir…")
        for button in (self.report_button, self.reset_button):
            button.setMinimumSize(110, CONTROL_HEIGHT)
        self.report_button.clicked.connect(self._save_report)
        self.reset_button.clicked.connect(self._reset)
        page.card(
            "Gerar relatório", "Texto com os monitores e as opções deles.", self.report_button
        )
        logs_button = QPushButton("Abrir")
        logs_button.setMinimumSize(110, CONTROL_HEIGHT)
        logs_button.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(app_dir())))
        )
        page.card(
            "Registro de erros",
            f"Pasta com o {LOG_NAME}, para anexar ao pedir ajuda.",
            logs_button,
        )
        page.card(
            "Redefinir opções de monitor",
            "Apaga horários e atalhos. As opções de bateria ficam.",
            self.reset_button,
        )
        page.section("Remover")
        self.uninstall_button = QPushButton("Desinstalar")
        self.uninstall_button.setMinimumSize(110, CONTROL_HEIGHT)
        self.uninstall_button.clicked.connect(self._uninstall)
        installed = app_setup.uninstaller() is not None
        self.uninstall_button.setEnabled(installed)
        self.uninstall_card = page.card(
            f"Desinstalar o {APP_NAME}",
            "Pede confirmação e pergunta se você quer guardar suas configurações."
            if installed
            else "Esta cópia roda direto da pasta: não há instalação para remover.",
            self.uninstall_button,
        )
        return page

    @Slot()
    def _show_update(self) -> None:
        self.about_card.hint.setText(self._updater.hint())
        self.update_button.setText(self._updater.button())
        self.update_button.setEnabled(not self._updater.busy)

    def _uninstall(self) -> None:
        try:
            app_setup.uninstall()
        except OSError as error:
            self.uninstall_card.hint.setText(f"Não abriu: {error}")

    def _motion_page(self) -> Page:
        page = Page("")
        self.lite = Switch(self._config.lite_mode)
        page.card("Modo lite", "Tira todas as animações. Suas escolhas ficam guardadas.", self.lite)
        self.motions: dict[str, QComboBox] = {}
        self._motion_cards: list[Card] = []
        section = ""
        for key, block in BLOCKS.items():
            if block.section != section:
                section = block.section
                page.section(section)
            current = self._config.motions.get(key, default_for(key))
            box = self.motions[key] = combo(choices_for(key), current)
            box.setMinimumWidth(190)
            box.setAccessibleName(block.title)
            demo = MotionDemo(key, current)
            box.currentIndexChanged.connect(lambda _i, b=box, d=demo: d.show_style(b.currentData()))
            card = page.card(block.title, block.hint, MonitorRow._side_by_side(demo, box))
            self._motion_cards.append(card)
        self.lite.toggled.connect(self._sync_lite)
        self._sync_lite(self.lite.isChecked())
        return page

    def _sync_lite(self, lite: bool) -> None:
        for card in self._motion_cards:
            card.setEnabled(not lite)

    def _battery_page(self) -> Page:
        c = self._config
        page = Page("Baterias")
        self.interval = IntervalPicker(c.interval_s)
        card = page.card(
            "Ler os dispositivos a cada",
            "Abaixo de 30 segundos, gasta um pouquinho mais do PC e da bateria dos aparelhos.",
            self.interval,
        )
        self.interval.choice.currentIndexChanged.connect(
            lambda: card.hint.setVisible(self.interval.is_custom())
        )
        card.hint.setVisible(self.interval.is_custom())
        self.threshold = spin(THRESHOLD_MIN, THRESHOLD_MAX, c.alert_threshold, "%")
        page.card(
            "Bateria baixa a partir de", "O Windows avisa quando um aparelho chega nesse valor.",
            self.threshold,
        )  # fmt: skip
        self.asleep = Switch(c.show_asleep)
        page.card("Mostrar dispositivos dormindo", "Com a última leitura conhecida.", self.asleep)
        self.dualsense = Switch(c.dualsense_battery)
        page.card(
            "Ler a bateria do DualSense sem fio",
            "Muda o modo do controle até ele ser desligado. Alguns jogos antigos podem não "
            "reconhecê-lo.",
            self.dualsense,
        )
        page.section("Dispositivos")
        self.no_devices = note("Nenhum dispositivo conhecido ainda.")
        page.body.addWidget(self.no_devices)
        self.device_cards: dict[str, DeviceCard] = {}
        self._device_list = QVBoxLayout()
        self._device_list.setSpacing(6)
        page.body.addLayout(self._device_list)
        return page

    def _monitors_page(self) -> Page:
        page = Page("")
        self.order: OrderList | None = None
        if len(self._monitors) > 1:
            group = Expander("Reordenar monitores", "Arraste para mudar a ordem no painel.")
            self.order = OrderList(self._names)
            self.order.moved.connect(self.touch)
            group.add_widget(self.order, padded=True)
            page.body.addWidget(group)
        self.monitor_rows = [
            MonitorRow(m, self._base.prefs(m.monitor_id), self._send_feature, self._detect)
            for m in self._monitors
        ]
        self.feature_boxes = [row.features for row in self.monitor_rows]
        for row in self.monitor_rows:
            row.edited.connect(self._list_changed)
            row.features.changed.connect(self._features_edited)
            if self.order is not None:
                row.name.textChanged.connect(
                    lambda _text, r=row: self.order.rename(r.monitor.monitor_id, r.shown_name())
                )
            page.body.addWidget(row)
        if not self.monitor_rows:
            page.body.addWidget(note("Nenhum monitor encontrado."))
        return page

    def _features_edited(self) -> None:
        self.apply_now()
        self.features_wanted.emit()

    def _automatic_page(self) -> Page:
        s = self._base
        page = Page("")
        self.schedule_enabled = Switch(s.schedule_enabled)
        group = Expander(
            "Horários", "Muda o brilho sozinho nas horas escolhidas, todo dia.",
            self.schedule_enabled,
        )  # fmt: skip
        page.body.addWidget(group)
        self.individual = Switch(s.schedule_individual)
        self.schedule_list = ItemList(
            "Adicionar horário",
            self._schedule_row,
            ScheduleItem,
            nested=True,
        )
        self.schedule_list.set_items(s.schedule)
        self.schedule_list.changed.connect(self._list_changed)
        self.individual.toggled.connect(
            lambda: self.schedule_list.set_items(self.schedule_list.values())
        )
        group.add_widget(self.schedule_list, padded=True)
        self.latitude, self.longitude = QDoubleSpinBox(), QDoubleSpinBox()
        for box, limit, value in (
            (self.latitude, 90, s.latitude),
            (self.longitude, 180, s.longitude),
        ):
            box.setRange(-limit, limit)
            box.setDecimals(4)
            box.setValue(value)
            box.setMinimumWidth(110)
        self.locate_button = QPushButton("Detectar")
        self.locate_button.clicked.connect(self._locate)
        self.locate_card = group.add(
            "Sua localização",
            "Latitude e longitude, para calcular os horários do sol.",
            MonitorRow._side_by_side(self.latitude, self.longitude, self.locate_button),
        )
        self.speed = combo(SPEED_CHOICES, s.schedule_speed)
        self.animate = Switch(s.schedule_animate)
        self.schedule_startup = Switch(s.schedule_at_startup)
        self._schedule_options = [
            group.add("Um brilho para cada monitor", "", self.individual),
            group.add(
                "Mudar aos poucos o dia todo",
                "O brilho caminha de um horário até o próximo, em vez de trocar na hora.",
                self.animate,
            ),
            group.add("Aplicar também ao abrir o app", "", self.schedule_startup),
        ]
        self._speed_row = group.add("Velocidade da troca", "", self.speed)
        self.schedule_list.changed.connect(self._sync_schedule)
        self.animate.toggled.connect(self._sync_schedule)
        self._sync_schedule()

        self.idle_enabled = Switch(s.idle_enabled)
        group = Expander(
            "Escurecer com o PC parado", "Volta ao brilho de antes quando você mexe.",
            self.idle_enabled,
        )  # fmt: skip
        page.body.addWidget(group)
        self.idle_minutes = spin(0, 1439, s.idle_seconds // 60, " min")
        self.idle_secs = spin(0, 59, s.idle_seconds % 60, " s")
        group.add(
            "Escurecer depois de", "", MonitorRow._side_by_side(self.idle_minutes, self.idle_secs)
        )
        self.idle_brightness = spin(0, 100, s.idle_brightness, "%")
        group.add("Brilho quando parado", "", self.idle_brightness)
        self.idle_fullscreen = Switch(s.idle_fullscreen_blocks)
        group.add("Não escurecer em tela cheia", "", self.idle_fullscreen)
        self.idle_media = Switch(s.idle_media_blocks)
        group.add("Não escurecer com vídeo ou música", "", self.idle_media)

        page.section("Voltar ao último brilho")
        self.startup_brightness = Switch(s.brightness_at_startup)
        page.card("Ao abrir o app", "", self.startup_brightness)
        self.auto_apply = Switch(s.auto_apply)
        page.card("Ao acordar o PC ou conectar uma tela", "", self.auto_apply)
        return page

    def _schedule_row(self, item: ScheduleItem) -> ScheduleRow:
        row = ScheduleRow(item, self._names, self.individual.isChecked())
        row.sun.currentIndexChanged.connect(self._sync_schedule)
        return row

    def _sync_schedule(self, *_args) -> None:
        """Só mostra o que faz diferença para os horários que existem."""
        items = self.schedule_list.values()
        self.locate_card.setVisible(any(item.sun for item in items))
        for row in self._schedule_options:
            row.setVisible(bool(items))
        self._speed_row.setVisible(bool(items) and not self.animate.isChecked())

    def _hotkeys_page(self) -> Page:
        s = self._base
        page = Page("")
        page.section("Teclas de atalho")
        page.body.addWidget(
            note("Funcionam em qualquer programa. A mesma combinação pode ter mais de uma ação.")
        )
        self.hotkey_list = ItemList(
            "Adicionar tecla de atalho", lambda item: HotkeyRow(item, self._names), Hotkey
        )
        self.hotkey_list.set_items(s.hotkeys)
        self.hotkey_list.changed.connect(self._list_changed)
        page.body.addWidget(self.hotkey_list)
        self.break_link = Switch(s.hotkeys_break_link)
        self._break_link_card = page.card(
            "Atalho de um monitor só desfaz o vínculo",
            "Vale quando o painel está ajustando todos os monitores juntos.",
            self.break_link,
        )
        self._sync_hotkeys()
        self.hotkey_list.changed.connect(self._sync_hotkeys)
        page.section("Roda do mouse")
        self.scroll_enabled = Switch(s.scroll_enabled)
        group = Expander(
            "Sobre o widget da barra", "Muda o brilho de todos os monitores.", self.scroll_enabled
        )
        page.body.addWidget(group)
        self.scroll_amount = spin(1, 25, s.scroll_amount, "%")
        group.add("Quanto muda por passo", "", self.scroll_amount)
        self.scroll_invert = Switch(s.scroll_invert)
        group.add("Inverter o sentido", "", self.scroll_invert)
        self.panel_scroll = spin(1, 25, s.scroll_panel_amount, "%")
        page.card("Sobre os controles do painel", "Quanto muda por passo.", self.panel_scroll)
        page.section("Na tela")
        self.overlay = combo(OVERLAY_CHOICES, s.overlay)
        page.card(
            "Aviso com o valor do brilho", "Aparece ao usar um atalho ou a roda sobre o widget.",
            self.overlay,
        )  # fmt: skip
        return page

    def _sync_hotkeys(self, *_args) -> None:
        self._break_link_card.setVisible(bool(self.hotkey_list.rows))

    def _windows_page(self) -> Page:
        page = Page(
            "",
            "Mova e redimensione qualquer janela segurando uma tecla, sem mirar na borda. "
            f"Quem faz isso é o AltSnap {altsnap.VERSION}, de RamonUnch, que vem com o Desk-ctrl.",
        )
        self.altsnap_switch = Switch(self._config.altsnap_enabled)
        page.card(
            "Mover janelas com o teclado e o mouse",
            "O AltSnap abre junto com o Desk-ctrl e fecha com ele.",
            self.altsnap_switch,
        )
        self.altsnap_options: dict[str, QWidget] = {}
        self._altsnap_cards: list[QWidget] = []  # o que só serve com o AltSnap pronto
        self._altsnap_by_id = {opt.id: opt for opt in altsnap.OPTIONS}
        self._altsnap_pending: dict[str, altsnap.Option] = {}
        self._altsnap_timer = QTimer(self)
        self._altsnap_timer.setSingleShot(True)
        self._altsnap_timer.setInterval(APPLY_DELAY_MS)
        self._altsnap_timer.timeout.connect(self._flush_altsnap)
        page.section("Mouse")
        for opt in altsnap.MAIN:
            if opt.key == "Aero":
                page.section("Encaixe")
            self._altsnap_cards.append(page.card(opt.title, opt.hint, self._altsnap_control(opt)))
        page.section("Todas as outras opções")
        self.altsnap_groups: dict[str, Expander] = {}
        self._altsnap_rows: dict[str, QWidget] = {}
        for title, hint, options in altsnap.GROUPS:
            group = self.altsnap_groups[title] = Expander(title, hint)
            for opt in options:
                control = self._altsnap_control(opt)
                row = group.add(opt.title, opt.hint, control, below=opt.kind == LIST)
                self._altsnap_rows[opt.id] = row
            page.body.addWidget(group)
            self._altsnap_cards.append(group)
        for master in altsnap_options.DEPENDS:
            self._altsnap_follow(master)
        self._sync_altsnap_rows()
        more = QPushButton("Abrir")
        more.setMinimumSize(110, CONTROL_HEIGHT)
        more.clicked.connect(self._open_altsnap_settings)
        self._altsnap_cards.append(
            page.card(
                "Janela do próprio AltSnap",
                "Para identificar uma janela e salvar zonas a partir de janelas de teste. "
                "O AltSnap precisa estar ativado.",
                more,
            )
        )
        return page

    def _lights_page(self) -> Page:
        self.lights = LightsPage(
            self._load_lights(), self._apply_lights, lambda text: self._show_lights_error(text)
        )
        if aura_service.is_paused():
            give_back = QPushButton("Devolver")
            give_back.setMinimumSize(110, CONTROL_HEIGHT)
            give_back.clicked.connect(self._give_lights_back)
            self.lights.case.section("ASUS AURA")
            self.lights.case.card(
                "Devolver as luzes à ASUS",
                "Religa o serviço de luzes do Armoury Crate. O Windows vai pedir permissão.",
                give_back,
            )
        return self.lights

    def _show_lights_error(self, text: str) -> None:
        self._show_error(text or self._problem())

    def _altsnap_control(self, opt: altsnap.Option) -> QWidget:
        """O controle de uma opção do `AltSnap.ini`; mudou, vai para o arquivo dele."""

        def changed(*_args) -> None:
            self._altsnap_touch(opt)

        if opt.kind == SWITCH:
            control = Switch(False)
            control.toggled.connect(changed)
        elif opt.kind == NUMBER:
            control = spin(opt.low, opt.high, int(opt.default), opt.unit)
            control.valueChanged.connect(changed)
        elif opt.kind == SHORTCUT:
            control = ShortcutEdit()
            control.changed.connect(changed)
            control.rejected.connect(self._show_error)
        elif opt.kind == COLOR:
            control = ColorEdit(opt.default)
            control.changed.connect(changed)
        elif opt.kind == MASK:
            control = MaskButton(opt.choices, opt.high)
            control.changed.connect(changed)
        elif opt.kind in (TEXT, LIST):
            control = QLineEdit()
            control.setMinimumSize(280, CONTROL_HEIGHT)
            control.textEdited.connect(changed)
            if opt.kind == LIST:  # a lista inteira, com espaço para quebrar a linha
                control.textChanged.connect(
                    lambda text: control.setToolTip(html.escape(text).replace(",", ", "))
                )
        else:  # lista pronta; a de teclas também aceita o que for digitado
            control = combo(opt.choices, opt.default)
            control.setMinimumWidth(280)  # uma coluna só, em vez de uma largura por lista
            control.setMaximumWidth(360)
            if opt.kind == KEYS:
                control.setEditable(True)
                control.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
                control.editTextChanged.connect(changed)
            control.currentIndexChanged.connect(changed)
        for part in (control, *control.findChildren(QLineEdit)):  # a caixa de dentro também
            part.setProperty(LIVE, True)  # não vai para o config.json
        self.altsnap_options[opt.id] = control
        return control

    def _altsnap_follow(self, master: str) -> None:
        control = self.altsnap_options[master]
        if isinstance(control, Switch):
            control.toggled.connect(self._sync_altsnap_rows)
            return
        control.currentIndexChanged.connect(self._sync_altsnap_rows)
        if control.isEditable():
            control.editTextChanged.connect(self._sync_altsnap_rows)

    def _sync_altsnap_rows(self, *_args) -> None:
        """Esmaece o que não faz nada enquanto alguma opção de que depende estiver desligada."""
        idle: dict[str, bool] = {}
        for master, rows in altsnap_options.DEPENDS.items():
            off = self._altsnap_value(self._altsnap_by_id[master]) in ("", "0")
            for row in rows:
                idle[row] = idle.get(row, False) or off
        for row, off in idle.items():
            self._altsnap_rows[row].setEnabled(not off)

    def _altsnap_value(self, opt: altsnap.Option) -> str:
        control = self.altsnap_options[opt.id]
        if opt.kind == SWITCH:
            return "1" if control.isChecked() else "0"
        if opt.kind in (NUMBER, SHORTCUT, COLOR, MASK):
            return str(control.value())
        if opt.kind in (TEXT, LIST):
            return control.text().strip()
        if opt.kind == KEYS:
            typed = control.currentText().strip()
            index = control.findText(typed)
            return control.itemData(index) if index >= 0 else typed
        return control.currentData()

    def _altsnap_show(self, opt: altsnap.Option, value: str) -> None:
        control = self.altsnap_options[opt.id]
        with QSignalBlocker(control):
            if opt.kind == SWITCH:
                control.setChecked(value not in ("", "0"))
            elif opt.kind == NUMBER:
                try:
                    control.setValue(int(value))
                except ValueError:
                    control.setValue(int(opt.default))
            elif opt.kind == SHORTCUT:
                control.set_value(int(value) if value.isdecimal() else 0)
            elif opt.kind == COLOR:
                control.set_value(value)
            elif opt.kind == MASK:
                try:
                    control.set_value(int(value))
                except ValueError:
                    control.set_value(int(opt.default))
            elif opt.kind in (TEXT, LIST):
                control.setText(value)
                control.setCursorPosition(0)
                if opt.kind == LIST:
                    control.setToolTip(html.escape(value).replace(",", ", "))
            elif control.findData(value) >= 0:
                control.setCurrentIndex(control.findData(value))
            elif opt.kind == KEYS:
                control.setEditText(value)
            else:  # escolhido pela janela do próprio AltSnap, ou à mão no arquivo
                control.addItem(f"Personalizado ({value})", value)
                control.setCurrentIndex(control.count() - 1)

    def _load_altsnap(self) -> None:
        """Deixa o AltSnap pronto e traz as opções do `AltSnap.ini` para a tela."""
        self._altsnap_loaded = True
        try:
            altsnap.ensure_installed()
        except OSError as exc:
            self._altsnap_problem = str(exc)
            for card in self._altsnap_cards:
                card.setEnabled(False)
            self._show_error(self._altsnap_problem)  # sem isso a página fica travada sem explicação
            return
        for opt in altsnap.OPTIONS:
            self._altsnap_show(opt, altsnap.current(opt))
        self._sync_altsnap_rows()  # os valores entram com os sinais bloqueados
        old = self.altsnap_options[altsnap_options.OLD_MASTER].isChecked()
        for row in altsnap_options.OLD_WINDOWS:
            self._altsnap_rows[row].setVisible(old)

    def _altsnap_touch(self, opt: altsnap.Option) -> None:
        self._altsnap_pending[opt.id] = opt
        self._altsnap_timer.start()

    def _flush_altsnap(self) -> None:
        """Grava o que mudou e manda o AltSnap reler uma vez só."""
        self._altsnap_timer.stop()
        pending = list(self._altsnap_pending.values())
        if not pending:
            return
        try:
            for opt in pending:
                altsnap.write_option(opt.section, opt.key, self._altsnap_value(opt))
                del self._altsnap_pending[opt.id]  # o que falhar fica para a próxima tentativa
            self._altsnap_save_problem = ""
            altsnap.reload()
        except OSError as exc:
            if self._altsnap_pending:
                self._altsnap_save_problem = str(exc)
            self._show_error(str(exc))
            return
        self._show_error(self._problem())

    def _open_altsnap_settings(self) -> None:
        if not altsnap.open_own_settings():
            self._show_error("Ative o AltSnap para abrir as opções dele.")

    def _power_page(self) -> Page:
        s = self._base
        page = Page("")
        page.section("Desligar as telas")
        self.off_action = combo(OFF_CHOICES, s.off_action)
        page.card(
            "Como desligar",
            "O sinal do Windows acorda ao mexer no mouse. O DDC/CI corta a energia do monitor, e "
            "nem todos aceitam.",
            self.off_action,
        )
        self.power_off_value = combo(
            ((5, "Desligado (mais compatível)"), (4, "Espera (mais fácil de religar)")),
            s.power_off_value,
        )
        self._power_card = page.card("Sinal enviado por DDC/CI", "", self.power_off_value)
        self.off_action.currentIndexChanged.connect(self._sync_power)
        self._sync_power()
        page.section("Avançado")
        page.body.addWidget(note("Só mexa aqui se algo não estiver funcionando bem."))
        self.check_on_open = Switch(s.check_on_open)
        page.card(
            "Reler o brilho ao abrir o painel",
            "Ligue se você também muda o brilho pelo botão do monitor.",
            self.check_on_open,
        )
        self.auto_refresh = Switch(s.auto_refresh)
        page.card(
            "Procurar monitores de novo", "Ao acordar o PC ou conectar uma tela.",
            self.auto_refresh,
        )  # fmt: skip
        self.event_delay = spin(0, 120, s.event_delay_s, " s")
        page.card(
            "Esperar o monitor responder", "Tempo depois de acordar ou conectar.", self.event_delay
        )
        self.on_lock = Switch(s.disable_on_lock)
        page.card("Não mexer no brilho com o Windows bloqueado", "", self.on_lock)
        return page

    def _give_lights_back(self) -> None:
        try:
            aura_service.give_back()
        except OSError as exc:
            self._show_error(str(exc))

    def _sync_power(self, *_args) -> None:
        self._power_card.setVisible(self.off_action.currentData() in ("hardware", "both"))

    def _locate(self) -> None:
        from PySide6.QtPositioning import QGeoPositionInfoSource  # só carrega quando pedem

        self._position = source = QGeoPositionInfoSource.createDefaultSource(self)
        if source is None:
            self.locate_card.hint.setText("O Windows não ofereceu a localização neste PC.")
            return
        source.positionUpdated.connect(self._located)
        source.errorOccurred.connect(
            lambda *_: self.locate_card.hint.setText(
                "Sem resposta. Veja se a localização está ligada nas configurações do Windows."
            )
        )
        self.locate_card.hint.setText("Perguntando ao Windows…")
        source.requestUpdate(15_000)

    def _located(self, info) -> None:
        place = info.coordinate()
        self.latitude.setValue(place.latitude())
        self.longitude.setValue(place.longitude())
        self.locate_card.hint.setText("Coordenadas preenchidas.")

    # -- atualização com a janela aberta --

    def set_devices(self, statuses: Sequence[DeviceStatus]) -> None:
        for status in statuses:
            key = status.device.id
            if key in self.device_cards:
                self.device_cards[key].set_status(status)
                continue
            card = DeviceCard(
                status, self._config.aliases.get(key, ""), self._config.icons.get(key, "")
            )
            self.device_cards[key] = card
            self._device_list.addWidget(card)
        for key in self.device_cards.keys() - {s.device.id for s in statuses}:
            self.device_cards[key].set_gone()
        self.no_devices.setVisible(not self.device_cards)
        self._wire()

    def set_features(self, readings) -> None:
        for box in self.feature_boxes:
            box.set_features([r for r in readings if r.device_name == box.monitor.device_name])

    def set_capabilities(self, capabilities: dict) -> None:
        for box in self.feature_boxes:
            if box.monitor.device_name in capabilities:
                box.set_capabilities(capabilities[box.monitor.device_name])

    def set_theme(self, theme: str) -> None:
        """O tema mudou pelo painel: a janela não pode gravar o antigo por cima."""
        self._base.theme = theme
        with QSignalBlocker(self.theme):
            self.theme.setCurrentIndex(self.theme.findData(theme))

    def set_visual(self, visual: str) -> None:
        with QSignalBlocker(self.visual):
            self.visual.setCurrentIndex(self.visual.findData(visual))

    # -- gravação --

    def _show_error(self, message: str) -> None:
        if message and message == self._close_warned:
            message = f"{message} Feche de novo para descartar."
        else:  # resolvido, ou o problema agora é outro: fechar volta a avisar
            self._close_warned = ""
        self.error_label.setText(message)
        self.error_label.setVisible(bool(message))

    def _toggle_autostart(self, enabled: bool) -> None:
        try:
            self._apply_autostart(enabled)
        except OSError as exc:
            with QSignalBlocker(self.start):
                self.start.setChecked(not enabled)
            self._show_error(f"Não foi possível mudar o início com o Windows: {exc}")
            return
        self.touch()

    def current_config(self, base: Config) -> Config:
        """`base` com o que esta janela mostra; aparelhos fora da lista ficam como estão."""
        aliases, icons = dict(base.aliases), dict(base.icons)
        for key, card in self.device_cards.items():
            for target, value in (
                (aliases, clean_alias(card.edit.text())),
                (icons, card.icon.currentData()),
            ):
                if value:
                    target[key] = value
                else:
                    target.pop(key, None)
        return replace(
            base,
            start_with_windows=self.start.isChecked(),
            interval_s=self.interval.value(),
            alert_threshold=self.threshold.value(),
            visual=self.visual.currentData(),
            panel_style=self.panel_style.currentData(),
            show_asleep=self.asleep.isChecked(),
            dualsense_battery=self.dualsense.isChecked(),
            follow_translucenttb=self.follow_glass.isChecked(),
            check_updates=self.check_updates.isChecked(),
            altsnap_enabled=self.altsnap_switch.isChecked(),
            lite_mode=self.lite.isChecked(),
            motions=clean_motions({k: b.currentData() for k, b in self.motions.items()}),
            aliases=aliases,
            icons=icons,
        )

    def current_settings(self) -> DisplaySettings:
        monitors = dict(self._base.monitors)  # os desconectados ficam como estavam
        boxes = {box.monitor.monitor_id: box for box in self.feature_boxes}
        order = self.order.ids() if self.order is not None else []
        for index, row in enumerate(self.monitor_rows):
            box = boxes[row.monitor.monitor_id]
            if order:
                index = order.index(row.monitor.monitor_id)
            monitors[row.monitor.monitor_id] = replace(
                row.value(), order=index, features=list(box.extra), inputs=list(box.inputs)
            )
        return replace(
            self._base,
            theme=self.theme.currentData(),
            check_on_open=self.check_on_open.isChecked(),
            off_action=self.off_action.currentData(),
            scroll_enabled=self.scroll_enabled.isChecked(),
            scroll_amount=self.scroll_amount.value(),
            scroll_invert=self.scroll_invert.isChecked(),
            scroll_panel_amount=self.panel_scroll.value(),
            monitors=monitors,
            power_off_value=self.power_off_value.currentData(),
            schedule_enabled=self.schedule_enabled.isChecked(),
            schedule=self.schedule_list.values(),
            schedule_individual=self.individual.isChecked(),
            schedule_at_startup=self.schedule_startup.isChecked(),
            schedule_animate=self.animate.isChecked(),
            schedule_speed=self.speed.currentData(),
            latitude=self.latitude.value(),
            longitude=self.longitude.value(),
            idle_enabled=self.idle_enabled.isChecked(),
            idle_seconds=max(5, self.idle_minutes.value() * 60 + self.idle_secs.value()),
            idle_brightness=self.idle_brightness.value(),
            idle_fullscreen_blocks=self.idle_fullscreen.isChecked(),
            idle_media_blocks=self.idle_media.isChecked(),
            hotkeys=self.hotkey_list.values(),
            hotkeys_break_link=self.break_link.isChecked(),
            overlay=self.overlay.currentData(),
            brightness_at_startup=self.startup_brightness.isChecked(),
            auto_refresh=self.auto_refresh.isChecked(),
            auto_apply=self.auto_apply.isChecked(),
            event_delay_s=self.event_delay.value(),
            disable_on_lock=self.on_lock.isChecked(),
        )

    def _unsaved(self) -> str:
        """Por que há mudança que ainda não foi gravada e se perderia ao fechar."""
        return self._save_problem or self._altsnap_save_problem or self.lights.problem

    def _problem(self) -> str:
        """O que não foi gravado, ou ainda não vale por estar incompleto."""
        if problem := self._unsaved() or self._altsnap_problem:
            return problem
        for row in self.hotkey_list.rows:
            if problem := row.problem():
                return problem
        if any(item.sun for item in self.schedule_list.values()) and not (
            self.latitude.value() or self.longitude.value()
        ):
            return "Os horários do sol só valem depois de preencher a latitude e a longitude."
        return ""

    def apply_now(self) -> None:
        """Grava e aplica o que mudou, e só o que mudou."""
        self._apply_timer.stop()
        try:
            on_disk = self._reload() if self._reload else None
            config = self.current_config(on_disk or self._config)
            config_changed = config != (on_disk or self._config)
            if config_changed:
                self._save(config)
            settings = settings_from_dict(asdict(self.current_settings()))
            settings_changed = settings != self._base
            if settings_changed:
                self._save_display(settings)
        except OSError as exc:
            self._save_problem = f"Não foi possível gravar as configurações: {exc}"
            self._show_error(self._save_problem)
            return
        self._save_problem = ""
        self._show_error(self._problem())
        self._config, self._base = config, settings
        if config_changed or settings_changed:
            self.saved.emit(config if config_changed else None, copy.deepcopy(settings))

    def _reset(self) -> None:
        answer = QMessageBox.question(
            self,
            APP_NAME,
            "Voltar todas as opções de monitor ao padrão? Horários e atalhos serão "
            "apagados. As opções de bateria ficam como estão.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._apply_timer.stop()
        try:
            self._save_display(DisplaySettings())
        except OSError as exc:
            self._show_error(f"Não foi possível redefinir: {exc}")
            return
        self._save_problem = ""  # senão fechar gravaria as opções antigas por cima
        self.saved.emit(None, DisplaySettings())
        self._discard = True
        self.close()

    def report_text(self) -> str:
        lines = [APP_NAME, "", "Monitores:"]
        lines += [
            f"- {m.friendly_name} | {m.device_name} | {m.brightness}% "
            f"(faixa {m.min_brightness}-{m.max_brightness}) | "
            f"{KIND_LABELS[m.kind]} | {m.monitor_id}"
            for m in self._monitors
        ] or ["- nenhum"]
        options = json.dumps(asdict(self.current_settings()), indent=2, ensure_ascii=False)
        return "\n".join([*lines, "", "Opções de monitor:", options, ""])

    def _save_report(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Salvar relatório", f"{APP_NAME}-relatorio.txt", "Texto (*.txt)"
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as file:
                file.write(self.report_text())
        except OSError as exc:
            self._show_error(f"Não foi possível salvar o relatório: {exc}")

    def save_pending(self) -> str:
        """Grava já o que estiver na espera; devolve o motivo do que não deu, ou vazio."""
        if self._apply_timer.isActive() or self._save_problem:  # na espera, ou falhou antes
            self.apply_now()
        self._flush_altsnap()
        self.lights.flush()
        return self._unsaved()

    def closeEvent(self, event) -> None:
        warned = self._close_warned
        lost = self.save_pending()
        if lost and lost != warned and not self._discard:
            # Algo não pôde ser gravado: a janela fica aberta uma vez, com o motivo à vista.
            self._close_warned = lost
            self._show_error(lost)
            event.ignore()
            return
        super().closeEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.matches(QKeySequence.StandardKey.Cancel):
            self.close()
            return
        super().keyPressEvent(event)


class HubSettingsOpener:
    """Uma janela por vez: reabrir só traz a existente para a frente."""

    def __init__(
        self,
        load: Callable[[], Config],
        on_saved: Callable[[Config | None, DisplaySettings], None],
        load_display: Callable[[], DisplaySettings] = load_display_settings,
        autostart_state: Callable[[], bool] = autostart.is_enabled,
        devices: Callable[[], Sequence[DeviceStatus]] = tuple,
        monitors: Callable[[], Sequence[MonitorInfo]] = tuple,
        read_features: Callable[[], None] = lambda: None,
        **window_options,
    ) -> None:
        """`window_options` vai direto para a janela (`save`, `save_display`, `detect`…)."""
        self._load, self._on_saved, self._load_display = load, on_saved, load_display
        self._autostart_state, self._devices = autostart_state, devices
        self._monitors, self._read_features = monitors, read_features
        self._window_options = window_options
        self.window: HubSettingsWindow | None = None
        self._visual: str | None = None  # escolhido pelo menu; vale mesmo se a gravação falhou
        self._shown: tuple = (None, None)  # recursos e capacidades já na tela

    def _open_window(self) -> HubSettingsWindow | None:
        return self.window if self.window is not None and self.window.isVisible() else None

    def set_visual(self, visual: str) -> None:
        self._visual = visual
        if window := self._open_window():
            window.set_visual(visual)

    def set_theme(self, theme: str) -> None:
        if window := self._open_window():
            window.set_theme(theme)

    def update_devices(self) -> None:
        if window := self._open_window():
            window.set_devices(self._devices())

    def update_state(self, state) -> None:
        window = self._open_window()
        if window is None:
            return
        groups = self._monitors(), window._monitors
        now, shown = ({(m.monitor_id, m.kind) for m in group} for group in groups)
        if now != shown:  # um monitor entrou, saiu ou voltou a responder com a janela aberta
            self._rebuild(window)
            return
        features, capabilities = self._shown
        self._shown = state.features, state.capabilities
        if state.features is not features:
            window.set_features(state.features)
        if state.capabilities is not capabilities:
            window.set_capabilities(state.capabilities)
        window.lights.set_zone(state.ambilight_zone)

    def _rebuild(self, window: HubSettingsWindow) -> None:
        spot, place, active = window.place(), window.geometry(), window.isActiveWindow()
        if window.save_pending():  # algo não gravou: a janela fica como está, sem perder nada
            return
        window.close()
        new = self.open(activate=active)
        new.go_to(*spot)
        new.setGeometry(place)

    def open(self, activate: bool = True) -> HubSettingsWindow:
        window = self._open_window()
        if window is None:
            if self.window is not None:
                self.window.deleteLater()  # a anterior, já fechada: não acumula a cada abertura
            config = self._load()
            if self._visual is not None:
                config = replace(config, visual=self._visual)
            window = self.window = HubSettingsWindow(
                config,
                self._load_display(),
                self._autostart_state(),
                monitors=self._monitors(),
                devices=self._devices(),
                **self._window_options,
            )
            window.saved.connect(self._on_saved)
            window.features_wanted.connect(self._read_features)
            self._shown = (None, None)
            window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, not activate)
            window.show()
            self._read_features()  # a resposta chega por `update_state`
        if not activate:
            return window
        window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized)
        window.raise_()
        window.activateWindow()
        return window
