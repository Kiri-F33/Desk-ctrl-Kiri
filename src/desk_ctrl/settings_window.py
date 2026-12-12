"""Janela de configurações."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import (
    QFont,
    QGuiApplication,
    QKeyEvent,
    QKeySequence,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from desk_ctrl import autostart
from desk_ctrl.battery import ICON_KINDS
from desk_ctrl.config import (
    ALIAS_MAX,
    DEFAULT_VISUAL,
    MODE_TASKBAR,
    MODE_TRAY,
    THRESHOLD_MAX,
    THRESHOLD_MIN,
    VISUALS,
    Config,
    clean_alias,
    save_config,
)
from desk_ctrl.identity import APP_NAME
from desk_ctrl.monitor import DeviceStatus, detail_line
from desk_ctrl.visual import VISUAL_LABELS, Theme, make_font, metrics_for, theme_colors

WINDOW_TITLE = f"Configurações do {APP_NAME}"

INTERVAL_PRESETS = (
    (30, "30 segundos"),
    (60, "1 minuto"),
    (120, "2 minutos"),
    (300, "5 minutos"),
    (600, "10 minutos"),
    (900, "15 minutos"),
    (1800, "30 minutos"),
    (3600, "1 hora"),
)


def interval_label(seconds: int) -> str:
    for value, label in INTERVAL_PRESETS:
        if value == seconds:
            return label
    return f"{seconds} segundos"


ALIAS_AREA_MAX_HEIGHT = 156  # daí em diante a lista de apelidos rola

# (tipo gravado na config, texto da caixa); "" = Automático, o ícone de hoje.
_ICON_LABELS = {
    "mouse": "Mouse",
    "keyboard": "Teclado",
    "headphones": "Fone de ouvido",
    "headset_mic": "Headset",
    "speaker": "Caixa de som",
    "controller": "Controle",
    "phone": "Celular",
    "generic": "Outro",
}
ICON_CHOICES = (("", "Automático"), *((kind, _ICON_LABELS[kind]) for kind in _ICON_LABELS))
assert {kind for kind, _ in ICON_CHOICES[1:]} == set(ICON_KINDS)


def status_detail(status: DeviceStatus) -> str:
    """Leitura, via e estado, para reconhecer o dispositivo: `72% · 2.4 GHz · carregando`.

    Dormindo, a leitura já vem no estado (`dormindo · última leitura 64% …`).
    """
    detail = detail_line(status)
    if status.asleep:
        return detail
    return " · ".join(part for part in (f"{status.device.level}%", detail) if part)


class AliasRow(QWidget):
    """Nome original e última leitura à esquerda, apelido e ícone à direita."""

    def __init__(self, alias: str, icon: str = "") -> None:
        super().__init__()
        self.name_label = QLabel()
        self.detail_label = QLabel()
        for label in (self.name_label, self.detail_label):
            label.setTextFormat(Qt.TextFormat.PlainText)
        self.edit = QLineEdit()
        self.edit.setMaxLength(ALIAS_MAX)
        self.edit.setText(alias)
        self._alias = alias
        self._initial_text = self.edit.text()
        self.icon_combo = QComboBox()
        for kind, label in ICON_CHOICES:
            self.icon_combo.addItem(label, kind)
        self._icon = icon if self.icon_combo.findData(icon) >= 0 else ""
        self.icon_combo.setCurrentIndex(self.icon_combo.findData(self._icon))

        self._aligned = False
        self.text_host = QWidget()  # a coluna de texto; no Moderno, igual em todas as linhas
        texts = QVBoxLayout(self.text_host)
        texts.setContentsMargins(0, 0, 0, 0)
        texts.setSpacing(0)
        texts.addWidget(self.name_label)
        texts.addWidget(self.detail_label)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        row.addWidget(self.text_host, 1)
        row.addWidget(self.edit, 1)
        row.addWidget(self.icon_combo)

    def apply_visual(self, theme: Theme) -> None:
        """Moderno: o nome em destaque e a leitura discreta; Clássico: o texto como o sistema."""
        if metrics_for(theme.visual).modern:
            m = metrics_for(theme.visual)
            self.name_label.setFont(make_font(theme.visual, m.name_px, QFont.Weight.DemiBold))
            self.detail_label.setFont(make_font(theme.visual, m.sub_px))
            self.name_label.setStyleSheet(f"color: {theme.text.name()};")
            self.detail_label.setStyleSheet(f"color: {theme.subtext.name()};")
        else:
            for label in (self.name_label, self.detail_label):
                label.setFont(QFont())
                label.setStyleSheet("")
        self._aligned = metrics_for(theme.visual).modern
        if not self._aligned:
            self.text_host.setMinimumWidth(0)

    def text_width(self) -> int:
        """Largura que o texto pede sem cortar nem quebrar."""
        return max(self.name_label.sizeHint().width(), self.detail_label.sizeHint().width())

    def set_text_column(self, width: int) -> None:
        """Moderno: a coluna de texto tem a largura da maior linha, para o apelido alinhar."""
        self.text_host.setMinimumWidth(width if self._aligned else 0)

    def set_status(self, status: DeviceStatus) -> None:
        name = status.device.name
        self.name_label.setText(name)
        self.detail_label.setText(status_detail(status))
        self.edit.setPlaceholderText(name)
        self.edit.setAccessibleName(f"Apelido de {name}")
        self.icon_combo.setAccessibleName(f"Ícone de {name}")

    def alias(self) -> str | None:
        """Apelido digitado ("" = apagar), ou None se o campo não foi mudado."""
        text = self.edit.text()
        # Compara o texto do campo: ele pode cortar um apelido de emojis antes dos 40.
        if text == self._initial_text or clean_alias(text) == self._alias:
            return None
        return clean_alias(text)

    def icon(self) -> str | None:
        """Tipo escolhido ("" = Automático), ou None se a caixa não foi mexida."""
        kind = str(self.icon_combo.currentData())
        return None if kind == self._icon else kind


ALIAS_HINT = "Apelido e ícone dos dispositivos (vazio ou Automático = como está)"
FOLLOW_TTB_TEXT = "Fundo do painel segue o TranslucentTB (só no visual Moderno)"
FOLLOW_TTB_HELP = (
    "Com o TranslucentTB instalado, o fundo do painel acompanha o efeito que você escolheu\n"
    "para a barra de tarefas. Só tem efeito no visual Moderno; no Clássico nada muda."
)
MIN_WIDTH = 580
SETTING_CONTROL_WIDTH = 220  # Moderno: os controles à direita têm a mesma largura
SETTING_ROW_HEIGHT = 40


class SettingsWindow(QWidget):
    saved = Signal(object)  # Config gravada

    def __init__(
        self,
        config: Config,
        autostart_enabled: bool,
        apply_autostart: Callable[[bool], None] = autostart.set_enabled,
        save: Callable[[Config], None] = save_config,
        devices: Sequence[DeviceStatus] = (),
        reload: Callable[[], Config | None] | None = None,
    ) -> None:
        super().__init__()
        self.setWindowTitle(WINDOW_TITLE)
        self.setObjectName("settingsPage")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)  # o fundo do Moderno
        self._base = config
        self._visual = config.visual if config.visual in VISUALS else DEFAULT_VISUAL
        self._autostart_was = autostart_enabled  # estado real do registro ao abrir
        self._apply_autostart = apply_autostart
        self._save = save
        self._reload = reload  # relê o arquivo ao salvar; None = arquivo ausente ou inválido

        self.start_check = QCheckBox(f"Iniciar o {APP_NAME} com o Windows")
        self.start_check.setChecked(autostart_enabled)

        self.interval_combo = QComboBox()
        presets = {value for value, _ in INTERVAL_PRESETS}
        items = list(INTERVAL_PRESETS)
        if config.interval_s not in presets:
            items.append((config.interval_s, interval_label(config.interval_s)))
            items.sort()
        for value, label in items:
            self.interval_combo.addItem(label, value)
        self.interval_combo.setCurrentIndex(self.interval_combo.findData(config.interval_s))

        self.threshold_spin = QSpinBox()
        self.threshold_spin.setRange(THRESHOLD_MIN, THRESHOLD_MAX)
        self.threshold_spin.setSuffix("%")
        self.threshold_spin.setValue(config.alert_threshold)

        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Ícones na bandeja", MODE_TRAY)
        self.mode_combo.addItem("Widget na barra de tarefas", MODE_TASKBAR)
        self.mode_combo.setCurrentIndex(self.mode_combo.findData(config.mode))

        self.visual_combo = QComboBox()
        for key in VISUALS:
            self.visual_combo.addItem(VISUAL_LABELS[key], key)
        self.visual_combo.setCurrentIndex(self.visual_combo.findData(self._visual))

        self.asleep_check = QCheckBox("Mostrar dispositivos dormindo (com a última leitura)")
        self.asleep_check.setChecked(config.show_asleep)

        self.follow_check = QCheckBox(FOLLOW_TTB_TEXT)
        self.follow_check.setToolTip(FOLLOW_TTB_HELP)
        self.follow_check.setChecked(config.follow_translucenttb)

        self.alias_rows: dict[str, AliasRow] = {}
        self.no_devices_label = QLabel("Nenhum dispositivo conhecido ainda.")
        self.no_devices_label.setEnabled(False)
        self._alias_host = QWidget()
        self._alias_host.setObjectName("aliasHost")
        self._alias_layout = QVBoxLayout(self._alias_host)
        self._alias_layout.setContentsMargins(0, 0, 8, 0)
        self._alias_layout.setSpacing(10)
        self._alias_area = QScrollArea()
        self._alias_area.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # o Tab vai direto aos campos
        self._alias_area.setWidgetResizable(True)
        self._alias_area.setFrameShape(QFrame.Shape.NoFrame)
        self._alias_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._alias_area.setWidget(self._alias_host)

        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self._style_error()
        self.error_label.hide()
        self._last_minimum = 0  # última altura em que a janela estava na mínima

        self.save_button = QPushButton("Salvar")
        self.save_button.setDefault(True)
        self.cancel_button = QPushButton("Cancelar")

        # O corpo é refeito a cada troca de visual; os controles acima passam de um para o outro.
        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(0, 0, 0, 0)
        self._root.setSpacing(0)
        self._body: QWidget | None = None
        self._body_layout = QVBoxLayout()
        self._build_body()

        self.save_button.clicked.connect(self.save_clicked)
        self.cancel_button.clicked.connect(self.close)
        QGuiApplication.styleHints().colorSchemeChanged.connect(self._on_scheme_changed)
        self.set_devices(devices)

    # -- visual --

    def visual(self) -> str:
        return self._visual

    def _dark(self) -> bool:
        return self.palette().window().color().lightness() < 128

    def _theme(self) -> Theme:
        return theme_colors(self._dark(), self._visual)

    def set_visual(self, visual: str) -> None:
        """Troca o visual na hora, com a janela aberta; a caixa Visual acompanha."""
        if visual not in VISUALS or visual == self._visual:
            return
        self._visual = visual
        self.visual_combo.setCurrentIndex(self.visual_combo.findData(visual))
        self._build_body()

    def _on_scheme_changed(self, *_args) -> None:
        if metrics_for(self._visual).modern:
            self._build_body()  # as cores do Moderno são nossas, não do sistema
        else:
            self._style_error()

    def _build_body(self) -> None:
        """Monta (ou refaz) o corpo da janela no visual atual."""
        old = self._body
        theme = self._theme()
        body = QWidget()
        layout = QVBoxLayout(body)
        self._body_layout = layout
        if metrics_for(self._visual).modern:
            self._fill_modern(layout, theme)
        else:
            self._fill_classic(layout)
        self._root.addWidget(body)
        if old is not None:
            self._root.removeWidget(old)
            old.hide()
            old.deleteLater()  # os controles já passaram para o corpo novo
        self._body = body
        self.setStyleSheet(self._modern_sheet(theme) if metrics_for(self._visual).modern else "")
        self._style_error()
        for row in self.alias_rows.values():
            row.apply_visual(theme)
        self._align_alias_columns()
        self._sync_alias_visibility()
        if self.isVisible():
            body.show()
        self._set_tab_order()
        self._fit_initial_size()

    def _fit_initial_size(self) -> None:
        """Antes de abrir: pelo menos 580 px e a largura que o conteúdo pede, para não cortar."""
        self.setMinimumWidth(MIN_WIDTH)
        self._body_layout.activate()  # as medidas abaixo precisam do layout em dia
        self._root.activate()
        if self.isVisible():
            return  # o usuário (ou o programa) já escolheu o tamanho
        wanted = max(MIN_WIDTH, self._body_layout.totalMinimumSize().width())
        self.resize(wanted, max(self.sizeHint().height(), self.minimumSizeHint().height()))

    def _fill_classic(self, layout: QVBoxLayout) -> None:
        """O visual de sempre: um formulário, o título dos apelidos e a lista."""
        m = metrics_for(self._visual)
        for widget in (self.interval_combo, self.threshold_spin, self.mode_combo):
            widget.setMinimumWidth(0)
        self.visual_combo.setMinimumWidth(0)
        for button in (self.save_button, self.cancel_button):
            button.setMinimumWidth(0)  # o Moderno os alarga; ao voltar, voltam ao tamanho do estilo
        for check in (self.start_check, self.asleep_check, self.follow_check):
            check.setFont(QFont())
        form = QFormLayout()
        form.addRow(self.start_check)
        form.addRow("Ler os dispositivos a cada", self.interval_combo)
        form.addRow("Bateria baixa a partir de", self.threshold_spin)
        form.addRow("Mostrar como", self.mode_combo)
        form.addRow("Visual", self.visual_combo)
        form.addRow(self.asleep_check)
        form.addRow(self.follow_check)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.save_button)
        buttons.addWidget(self.cancel_button)
        self.save_button.setStyleSheet("")
        layout.setContentsMargins(*m.settings_margin)
        layout.setSpacing(m.settings_spacing)
        layout.addLayout(form)
        hint = QLabel(ALIAS_HINT)
        hint.setWordWrap(True)  # a janela nunca precisa ficar mais larga só por causa dele
        layout.addWidget(hint)
        layout.addWidget(self.no_devices_label)
        layout.addWidget(self._alias_area)
        layout.addWidget(self.error_label)
        layout.addLayout(buttons)
        self._alias_area.setStyleSheet("")
        self._alias_host.setStyleSheet("")

    def _fill_modern(self, layout: QVBoxLayout, theme: Theme) -> None:
        """O visual novo: seções em cartões, como o app Configurações do Windows."""
        m = metrics_for(self._visual)
        layout.setContentsMargins(*m.settings_margin)
        layout.setSpacing(m.settings_spacing)

        def font(px: int, weight: QFont.Weight | None = None) -> QFont:
            return make_font(self._visual, px, weight)

        def label(text: str, px: int, color, weight: QFont.Weight | None = None) -> QLabel:
            widget = QLabel(text)
            widget.setFont(font(px, weight))
            widget.setStyleSheet(f"color: {color.name()};")
            return widget

        def card() -> tuple[QFrame, QVBoxLayout]:
            frame = QFrame()
            frame.setObjectName("sectionCard")
            inner = QVBoxLayout(frame)
            inner.setContentsMargins(0, 0, 0, 0)
            inner.setSpacing(0)
            return frame, inner

        def divider() -> QFrame:
            line = QFrame()
            line.setObjectName("divider")
            line.setFixedHeight(1)
            return line

        def row(title: str | None, control: QWidget) -> QWidget:
            host = QWidget()
            host.setMinimumHeight(SETTING_ROW_HEIGHT)
            box = QHBoxLayout(host)
            box.setContentsMargins(16, 4, 16, 4)
            box.setSpacing(16)
            if title is None:  # caixa de marcar: o próprio texto dela é o rótulo
                box.setContentsMargins(12, 4, 16, 4)  # o quadrinho alinha com os rótulos
                control.setFont(font(14))
                box.addWidget(control)
            else:
                box.addWidget(label(title, 14, theme.text), 1)
                control.setMinimumWidth(SETTING_CONTROL_WIDTH)
                box.addWidget(control)
            return host

        layout.addWidget(label("Geral", 14, theme.text, QFont.Weight.DemiBold))
        general, general_layout = card()
        rows = [
            row(None, self.start_check),
            row("Ler os dispositivos a cada", self.interval_combo),
            row("Bateria baixa a partir de", self.threshold_spin),
            row("Mostrar como", self.mode_combo),
            row("Visual", self.visual_combo),
            row(None, self.asleep_check),
            row(None, self.follow_check),
        ]
        for index, widget in enumerate(rows):
            if index:
                general_layout.addWidget(divider())
            general_layout.addWidget(widget)
        layout.addWidget(general)

        layout.addSpacing(8)
        layout.addWidget(label("Dispositivos", 14, theme.text, QFont.Weight.DemiBold))
        hint = label(ALIAS_HINT, 12, theme.subtext)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        devices, devices_layout = card()
        devices_layout.setContentsMargins(16, 8, 8, 8)
        devices_layout.addWidget(self.no_devices_label)
        devices_layout.addWidget(self._alias_area)
        layout.addWidget(devices)
        self._alias_area.setStyleSheet("QScrollArea { background: transparent; }")
        self._alias_host.setStyleSheet("QWidget#aliasHost { background: transparent; }")

        layout.addWidget(self.error_label)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch(1)
        for button in (self.save_button, self.cancel_button):
            button.setMinimumWidth(96)
            buttons.addWidget(button)
        self.save_button.setStyleSheet(
            f"QPushButton {{ background: {theme.accent.name()}; color: {theme.on_accent.name()};"
            f" border: 1px solid {theme.accent.name()}; border-radius: 4px; padding: 5px 20px; }}"
            f"QPushButton:hover {{ background: {theme.accent.lighter(112).name()}; }}"
            f"QPushButton:pressed {{ background: {theme.accent.darker(112).name()}; }}"
            f"QPushButton:focus {{ border: 2px solid {theme.text.name()}; padding: 4px 19px; }}"
        )
        layout.addLayout(buttons)

    def _modern_sheet(self, theme: Theme) -> str:
        return (
            f"QWidget#settingsPage {{ background: {theme.page.name()}; }}"
            f"QFrame#sectionCard {{ background: {theme.section.name()};"
            f" border: 1px solid {theme.section_border.name()}; border-radius: 8px; }}"
            f"QFrame#divider {{ background: {theme.section_border.name()}; border: none; }}"
        )

    def _align_alias_columns(self) -> None:
        """Moderno: todas as linhas dão ao texto a largura da maior, e o campo começa no mesmo x."""
        rows = list(self.alias_rows.values())
        widest = max((row.text_width() for row in rows), default=0)
        for row in rows:
            row.set_text_column(widest)

    def _sync_alias_visibility(self) -> None:
        self.no_devices_label.setVisible(not self.alias_rows)
        self._alias_area.setVisible(bool(self.alias_rows))
        # Com a janela ainda fechada o Qt não avisa os layouts: sem isto a altura sai velha.
        holder = self._alias_area.parentWidget()
        if holder is not None:
            if holder.layout() is not None:
                holder.layout().invalidate()
            holder.updateGeometry()  # zera o tamanho que o layout de fora guardou do cartão
        self._body_layout.invalidate()

    def set_devices(self, statuses: Sequence[DeviceStatus]) -> None:
        """Atualiza a lista de apelidos; linhas já abertas ficam, com o que foi digitado."""
        for status in statuses:
            row = self.alias_rows.get(status.device.id)
            if row is None:
                row = AliasRow(
                    self._base.aliases.get(status.device.id, ""),
                    self._base.icons.get(status.device.id, ""),
                )
                self.alias_rows[status.device.id] = row
                row.apply_visual(self._theme())
                self._alias_layout.addWidget(row)
                row.edit.returnPressed.connect(self.save_clicked)
            row.set_status(status)
            # Com a janela aberta, sem isto o sizeHint abaixo ignora a linha nova. Depois do
            # texto: mostrada vazia, a linha ficaria com a largura mínima de sem texto.
            row.show()
        self._align_alias_columns()
        self._sync_alias_visibility()
        hint = self._alias_host.sizeHint()
        scroll_bar = self._alias_area.verticalScrollBar().sizeHint().width()
        self._alias_area.setMinimumWidth(self._alias_host.minimumSizeHint().width() + scroll_bar)
        self._alias_area.setFixedHeight(min(hint.height(), ALIAS_AREA_MAX_HEIGHT))
        self._set_tab_order()
        self._fit_initial_size()

    def _set_tab_order(self) -> None:
        """Tab na ordem da tela: opções, apelido e ícone de cada linha, Salvar e Cancelar."""
        fields = [w for row in self.alias_rows.values() for w in (row.edit, row.icon_combo)]
        chain = (
            self.start_check,
            self.interval_combo,
            self.threshold_spin,
            self.mode_combo,
            self.visual_combo,
            self.asleep_check,
            self.follow_check,
        )
        previous = chain[0]
        for widget in (*chain[1:], *fields, self.save_button, self.cancel_button):
            QWidget.setTabOrder(previous, widget)
            previous = widget

    def focusNextPrevChild(self, forward: bool) -> bool:
        moved = super().focusNextPrevChild(forward)
        focused = self.focusWidget()
        # O Qt só rola sozinho quando o foco já estava dentro da lista.
        if focused is not None and self._alias_host.isAncestorOf(focused):
            self._alias_area.ensureWidgetVisible(focused)
        return moved

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.matches(QKeySequence.StandardKey.Cancel):  # Esc fecha sem salvar
            self.close()
            return
        super().keyPressEvent(event)

    def _merged_aliases(self, current: Mapping[str, str]) -> dict[str, str]:
        """`current` com as mudanças feitas nesta janela; o resto fica como está."""
        aliases = dict(current)
        for device_id, row in self.alias_rows.items():
            alias = row.alias()
            if alias:
                aliases[device_id] = alias
            elif alias is not None:
                aliases.pop(device_id, None)
        return aliases

    def _merged_icons(self, current: Mapping[str, str]) -> dict[str, str]:
        """`current` com as escolhas de ícone feitas nesta janela; o resto fica como está."""
        icons = dict(current)
        for device_id, row in self.alias_rows.items():
            kind = row.icon()
            if kind:
                icons[device_id] = kind
            elif kind is not None:
                icons.pop(device_id, None)
        return icons

    def current_config(self) -> Config:
        return replace(
            self._base,
            start_with_windows=self.start_check.isChecked(),
            interval_s=int(self.interval_combo.currentData()),
            alert_threshold=self.threshold_spin.value(),
            mode=str(self.mode_combo.currentData()),
            visual=str(self.visual_combo.currentData()),
            show_asleep=self.asleep_check.isChecked(),
            follow_translucenttb=self.follow_check.isChecked(),
            aliases=self._merged_aliases(self._base.aliases),
            icons=self._merged_icons(self._base.icons),
        )

    def save_clicked(self) -> None:
        cfg = self.current_config()
        try:
            on_disk = self._reload() if self._reload else None
        except OSError as exc:
            self._show_error(f"Não foi possível ler as configurações gravadas: {exc}")
            return
        if on_disk is not None:
            cfg = replace(
                cfg,
                aliases=self._merged_aliases(on_disk.aliases),
                icons=self._merged_icons(on_disk.icons),
            )
        autostart_changed = cfg.start_with_windows != self._autostart_was
        try:
            # Sempre reaplica: ligado, regrava o comando (o projeto pode ter mudado de pasta).
            self._apply_autostart(cfg.start_with_windows)
        except OSError as exc:
            self._show_error(f"Não foi possível mudar o início com o Windows: {exc}")
            return
        try:
            self._save(cfg)
        except OSError as exc:
            message = f"Não foi possível gravar as configurações: {exc}"
            if autostart_changed:  # desfaz o registro para não divergir da config gravada
                try:
                    self._apply_autostart(self._autostart_was)
                except OSError as undo_exc:
                    message += (
                        f" O início com o Windows já tinha sido alterado e não foi possível"
                        f" desfazer: {undo_exc}"
                    )
            self._show_error(message)
            return
        self._autostart_was = cfg.start_with_windows
        self.saved.emit(cfg)
        self.close()

    def _style_error(self) -> None:
        """Vermelho do erro: o tom claro no fundo escuro, o mesmo do painel e do widget."""
        color = self._theme().low
        self.error_label.setStyleSheet(f"color: {color.name()};")

    def _show_error(self, message: str) -> None:
        self._style_error()
        # Na altura mínima, a janela pode acompanhar o texto; maior, foi o usuário quem quis.
        # Alargar a janela baixa a mínima: sem mudar a altura, vale a mínima de antes.
        minimum = self.minimumSizeHint().height()
        at_minimum = self.height() <= minimum or self.height() == self._last_minimum
        self.error_label.setText(message)
        self.error_label.show()
        self._fit_error()
        if at_minimum:
            self._body_layout.activate()
            self.layout().activate()
            # sizeHint daria a altura para a largura padrão, não para a atual.
            self.resize(self.width(), self.minimumSizeHint().height())

    def _fit_error(self) -> None:
        """Reserva a altura do erro quebrado em linhas; sem isso os campos são achatados."""
        margins = self._body_layout.contentsMargins()
        width = self.width() - margins.left() - margins.right()
        self.error_label.setMinimumHeight(0)  # heightForWidth nunca fica abaixo do mínimo atual
        self.error_label.setMinimumHeight(self.error_label.heightForWidth(width))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if not self.error_label.isHidden():
            self._fit_error()
        if self.height() <= self.minimumSizeHint().height():
            self._last_minimum = self.height()


class SettingsOpener:
    """Mantém uma única janela de configurações: reabrir só traz a existente para a frente."""

    def __init__(
        self,
        load: Callable[[], Config],
        on_saved: Callable[[Config], None],
        autostart_state: Callable[[], bool] = autostart.is_enabled,
        devices: Callable[[], Sequence[DeviceStatus]] = tuple,
        reload: Callable[[], Config | None] | None = None,
    ) -> None:
        self._load = load
        self._on_saved = on_saved
        self._autostart_state = autostart_state
        self._devices = devices
        self._reload = reload
        self.window: SettingsWindow | None = None
        self._visual: str | None = None  # escolhido pelo menu; vale mesmo se a gravação falhou

    def set_visual(self, visual: str) -> None:
        """O visual mudou fora desta janela: a aberta acompanha e as próximas abrem nele."""
        self._visual = visual
        if self.window is not None and self.window.isVisible():
            self.window.set_visual(visual)

    def update_devices(self) -> None:
        """Leitura nova: a janela aberta passa a listar quem apareceu."""
        if self.window is not None and self.window.isVisible():
            self.window.set_devices(self._devices())

    def open(self) -> SettingsWindow:
        if self.window is None or not self.window.isVisible():
            config = self._load()
            if self._visual is not None:
                config = replace(config, visual=self._visual)
            self.window = SettingsWindow(
                config,
                self._autostart_state(),
                devices=self._devices(),
                reload=self._reload,
            )
            self.window.saved.connect(self._on_saved)
            self.window.show()
        self.window.setWindowState(self.window.windowState() & ~Qt.WindowState.WindowMinimized)
        self.window.raise_()
        self.window.activateWindow()
        return self.window
