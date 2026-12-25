"""Página Luzes das Configurações: ajustes dos modos vivos de RGB."""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import replace

from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QPushButton, QSlider, QWidget

from desk_ctrl import monitor_preview, screens
from desk_ctrl.monitor_preview import MonitorPicker
from desk_ctrl.rgb_live import AMBILIGHT_ZONES, AmbilightLook, RgbLiveConfig, sound_sources
from desk_ctrl.rgb_ms_argb import DEFAULT_CHANNELS
from desk_ctrl.screens import Screen
from desk_ctrl.settings_rows import (
    CONTROL_HEIGHT,
    LIVE,
    Card,
    LiveSlider,
    Page,
    Switch,
    Tabs,
    WheelGuard,
    combo,
    note,
    spin,
)

APPLY_DELAY_MS = 350  # junta as mudanças: girar um número não regrava a cada passo
VALUE_WIDTH = 36  # o número ao lado da faixa: do 0 ao 100, sempre no mesmo espaço
LOOK_CARDS = (  # campo de `AmbilightLook`, nome e o que ele muda na luz
    (
        "intensity", "Intensidade",
        "A força da luz. Não vale no teclado sem fio, que só tem cores prontas.",
    ),
    (
        "saturation", "Saturação",
        "O quanto a cor fica viva. No 0, a luz mostra a cor como está na tela.",
    ),
    (
        "smoothness", "Suavidade",
        "O tempo que a luz leva para seguir a tela. No 0, ela muda na hora.",
    ),
)  # fmt: skip
RESET_LOOK = "Voltar ao padrão"
PORT_MIN, PORT_MAX = 1024, 65535
CHANNELS = tuple(range(1, len(DEFAULT_CHANNELS) + 1))
FOLLOW_WINDOWS = "Seguir a saída do Windows (padrão)"


class LightsPage(Tabs):
    """Mostra um `RgbLiveConfig` e entrega outro, já validado, a cada mudança."""

    def __init__(
        self,
        config: RgbLiveConfig,
        apply: Callable[[RgbLiveConfig], None],
        show_error: Callable[[str], None] = lambda text: None,
        sources: Callable[[], tuple[tuple[str, str], ...]] = lambda: sound_sources(),
        monitors: Callable[[], tuple[Screen, ...]] = lambda: screens.screens(),
        grab: Callable[[Screen], QImage | None] = lambda s: monitor_preview.grab_screen(s),
    ) -> None:
        live = Page(
            "",
            "Ambilight, Música, Temperatura e Corrida são escolhidos no painel, em Luzes, e "
            "aparecem quando há um aparelho que os aceite: o gabinete (Maxsun MS-ARGB ou ASUS "
            "AURA), o teclado Ajazz AK820 Max ou os que o OpenRGB controla. Todos acendem "
            "juntos. Em teste.",
        )
        self.case, keyboard = Page(""), Page("")
        super().__init__(
            "Luzes", ("Modos vivos", live), ("Gabinete", self.case), ("Teclado", keyboard)
        )
        self._applied, self._sources = config, sources
        self._apply, self._show_error = apply, show_error
        self.problem = ""  # o que ainda impede gravar o que está na tela
        self._stale_zone: str | None = None  # zona de antes da última gravação
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(APPLY_DELAY_MS)
        self._guard = WheelGuard(self)
        self._clock = time.perf_counter
        self._due = 0.0  # antes desta hora de `_clock`, o prazo não grava
        self._timer.timeout.connect(self._expired)

        live.section("Ambilight")
        self.monitor = MonitorPicker(
            config.ambilight_monitor, config.ambilight_zone, monitors, grab
        )
        live.body.addWidget(Card(
            "Monitor do Ambilight",
            "As luzes acompanham este monitor. A prévia fica só na memória: não é gravada nem "
            "enviada.",
            self.monitor, below=True,
        ))  # fmt: skip
        self.zone = combo(AMBILIGHT_ZONES, config.ambilight_zone)
        live.card("Parte da tela", "As luzes acompanham a cor desta parte.", self.zone)
        self.intensity, self.saturation, self.smoothness = (
            self._level(live, title, hint, getattr(config.look, field))
            for field, title, hint in LOOK_CARDS
        )
        usual = AmbilightLook()
        self.reset_look = QPushButton(RESET_LOOK)
        self.reset_look.setMinimumSize(110, CONTROL_HEIGHT)
        self.reset_look.setAccessibleName(f"{RESET_LOOK} os ajustes do Ambilight")
        self.reset_look.setEnabled(config.look != usual)  # no padrão, nada a desfazer
        live.card(
            "Ajustes de fábrica",
            f"Intensidade {usual.intensity}, Saturação {usual.saturation} e Suavidade "
            f"{usual.smoothness}.",
            self.reset_look,
        )
        self.monitor.set_look(config.look)

        live.section("Música")
        self.source = combo((("", FOLLOW_WINDOWS),), "")
        self.source.setMaximumWidth(340)
        self._fill_sources(config.music_source, ())
        live.card(
            "Som que move as luzes",
            "Uma saída (fones, caixas) ou uma entrada (microfone, AUX). Se o aparelho escolhido "
            "for desligado, vale a saída do Windows até ele voltar.",
            self.source,
        )

        live.section("Corrida")
        self.port = spin(PORT_MIN, PORT_MAX, config.telemetry_port)
        live.card(
            "Porta da telemetria",
            "No Forza, ligue o Data Out com o IP 127.0.0.1 e esta porta.",
            self.port,
        )

        live.section("Outros aparelhos")
        self.openrgb = Switch(config.use_openrgb)
        live.card(
            "Usar os aparelhos do OpenRGB",
            "Instale o OpenRGB (openrgb.org), abra e ligue o SDK Server nele. Depois clique em "
            "Atualizar no painel. Ao sair do modo, cada aparelho volta a como estava.",
            self.openrgb,
        )

        self.ajazz = Switch(config.use_ajazz)
        keyboard.card(
            "Usar o teclado Ajazz AK820 Max",
            "Pelo cabo ou pelo receptor sem fio. Não precisa do OpenRGB nem do programa da Ajazz.",
            self.ajazz,
        )
        keyboard.body.addWidget(note(
            "Os efeitos do próprio teclado e o modo Música são iguais com e sem o cabo. No "
            "Ambilight, na Temperatura e na Corrida, o cabo dá a cor exata a cada tecla; sem fio, "
            "o teclado só aceita ao vivo uma cor pronta por coluna, sem ajuste de brilho."
        ))  # fmt: skip

        self.case.section("Sentido da fita")
        self.ambilight_reverse = Switch(config.ambilight_reverse)
        self.case.card(
            "Inverter no Ambilight",
            "Ligue se a esquerda da tela aparece na direita da fita.",
            self.ambilight_reverse,
        )
        self.telemetry_reverse = Switch(config.telemetry_reverse)
        self.case.card(
            "Inverter na Corrida",
            "Ligue se a barra de rotação enche do lado errado.",
            self.telemetry_reverse,
        )

        self.case.section("Canais do Maxsun MS-ARGB")
        self.channels: dict[int, Switch] = {}
        self.leds: dict[int, object] = {}
        for number in CHANNELS:
            limit = DEFAULT_CHANNELS[number - 1].leds_const
            self.channels[number] = Switch(number in config.active_channels)
            self.leds[number] = spin(1, limit, config.wire_count(number), " LEDs")
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(12)
            line.addWidget(self.leds[number])
            line.addWidget(self.channels[number])
            self.leds[number].setVisible(limit > 1)  # canal de uma cor só: nada a contar
            hint = f"Quantos LEDs o canal recebe (até {limit}) e se os modos vivos o usam."
            self.case.card(f"Canal {number}", hint if limit > 1 else "Uma cor só.", row)
            self.leds[number].setAccessibleName(f"LEDs do canal {number}")
            self.channels[number].setAccessibleName(f"Canal {number}")
            if number == 1:  # logo abaixo do canal de que depende
                self.strip = spin(1, limit, config.physical_count(1), " LEDs")
                self.case.card(
                    "LEDs da fita no canal 1",
                    "Quantos existem de verdade na fita. O Ambilight e a Corrida desenham só "
                    "neles.",
                    self.strip,
                )

        for control in self._controls():
            for part in (control, *control.findChildren(QLineEdit)):
                part.setProperty(LIVE, True)  # não vai para o config.json
        for switch in (
            self.openrgb, self.ajazz, self.ambilight_reverse, self.telemetry_reverse,
            *self.channels.values(),
        ):  # fmt: skip
            switch.toggled.connect(self._touch)
        for number, switch in self.channels.items():  # canal desligado: nada a contar
            for box in (self.leds[number], *((self.strip,) if number == 1 else ())):
                switch.toggled.connect(box.setEnabled)
                box.setEnabled(switch.isChecked())
        for box in (self.port, self.strip, *self.leds.values()):
            box.valueChanged.connect(self._touch)
        for box in (self.zone, self.source):
            box.currentIndexChanged.connect(self._touch)
        for slider in (self.intensity, self.saturation, self.smoothness):
            slider.valueChanged.connect(self._look_moved)
        self.reset_look.clicked.connect(self._reset_look)
        self.monitor.changed.connect(self._touch)
        self.zone.currentIndexChanged.connect(  # a prévia marca a parte na hora
            lambda: self.monitor.set_zone(self.zone.currentData())
        )

    def _level(self, page: Page, title: str, hint: str, value: int) -> QSlider:
        """Um ajuste de 0 a 100, igual aos recursos do monitor; devolve a faixa, que tem o foco."""
        row = LiveSlider(100)
        row.label.setFixedWidth(VALUE_WIDTH)  # o cartão não mexe quando o número ganha um dígito
        row.set_value(value)
        slider = row.slider
        slider.setAccessibleName(title)  # quem lê a tela ouve o nome na faixa, não na moldura
        slider.setAccessibleDescription(hint)
        slider.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # a roda não dá o foco
        slider.installEventFilter(self._guard)
        page.card(title, hint, row)
        return slider

    def _fill_sources(self, chosen: str, found: tuple[tuple[str, str], ...]) -> None:
        """Troca a lista sem mudar a escolha, mesmo que o aparelho não esteja ligado agora."""
        items = [("", FOLLOW_WINDOWS), *found]
        if chosen not in dict(items):
            items.append((chosen, "Aparelho escolhido (desligado)"))
        with QSignalBlocker(self.source):
            self.source.clear()
            for key, name in items:
                self.source.addItem(name, key)
            self.source.setCurrentIndex(self.source.findData(chosen))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._fill_sources(self.source.currentData(), self._sources())

    def _controls(self) -> tuple[QWidget, ...]:
        return (
            self.openrgb, self.ajazz, self.monitor, self.zone, self.source,
            self.intensity, self.saturation, self.smoothness,
            self.ambilight_reverse, self.port, self.telemetry_reverse, self.strip,
            *self.channels.values(), *self.leds.values(),
        )  # fmt: skip

    def _touch(self, *_args) -> None:
        self._arm()

    def _arm(self) -> None:
        self._due = self._clock() + APPLY_DELAY_MS / 1000
        self._timer.start(APPLY_DELAY_MS)

    def _expired(self) -> None:
        """O prazo venceu. O relógio do Qt adianta alguns milissegundos: sem conferir a hora,
        duas gravações de um mesmo arrasto sairiam a menos de `APPLY_DELAY_MS` uma da outra."""
        left = self._due - self._clock()
        if left > 0:
            self._timer.start(math.ceil(round(left * 1000, 3)))  # só o que falta
            return
        self.flush()

    def _look(self) -> AmbilightLook:
        return AmbilightLook(
            self.intensity.value(), self.saturation.value(), self.smoothness.value()
        )

    def _look_moved(self, *_args) -> None:
        look = self._look()
        self.monitor.set_look(look)  # a prévia muda na hora, antes de gravar
        self.reset_look.setEnabled(look != AmbilightLook())
        if not self._timer.isActive():  # num arrasto longo, grava a cada prazo: as luzes acompanham
            self._arm()

    def _reset_look(self) -> None:
        focused, usual = self.reset_look.hasFocus(), AmbilightLook()
        for field, _title, _hint in LOOK_CARDS:
            getattr(self, field).setValue(getattr(usual, field))
        if focused:  # o botão apagou: o foco fica nos ajustes, e não na seção de baixo
            self.intensity.setFocus(Qt.FocusReason.OtherFocusReason)

    def set_zone(self, zone: str) -> None:
        """A zona também muda pelo painel: a página acompanha sem regravar."""
        if zone == self._stale_zone:  # o estado ainda é o de antes do que acabou de ser aplicado
            return
        self._stale_zone = None
        if self._timer.isActive() or zone == self.zone.currentData():
            return
        with QSignalBlocker(self.zone):
            self.zone.setCurrentIndex(max(0, self.zone.findData(zone)))
        self.monitor.set_zone(self.zone.currentData())
        self._applied = replace(self._applied, ambilight_zone=zone)

    def current(self) -> RgbLiveConfig:
        """O que está na tela; `ValueError` com o motivo se não for uma combinação válida."""
        active = tuple(n for n in CHANNELS if self.channels[n].isChecked())
        if not active:
            raise ValueError("Deixe ao menos um canal ligado.")
        counts = {
            n: self.leds[n].value()
            for n in CHANNELS
            if self.leds[n].value() != DEFAULT_CHANNELS[n - 1].leds_const
        }
        wire = counts.get(1, DEFAULT_CHANNELS[0].leds_const)
        if self.strip.value() > wire:
            raise ValueError(f"A fita do canal 1 não pode ter mais LEDs que o canal ({wire}).")
        physical = {1: self.strip.value()} if self.strip.value() != wire else {}
        return RgbLiveConfig(
            active, counts, self.zone.currentData(), physical,
            self.ambilight_reverse.isChecked(), self.telemetry_reverse.isChecked(),
            self.port.value(), self.openrgb.isChecked(), self.ajazz.isChecked(),
            self.source.currentData(), self.monitor.chosen,
            self.intensity.value(), self.saturation.value(), self.smoothness.value(),
        )  # fmt: skip

    def flush(self) -> None:
        """Aplica o que mudou; chamado pelo prazo e ao fechar a janela."""
        waiting = self._timer.isActive()
        self._timer.stop()
        try:
            config = self.current()
        except ValueError as error:
            self._report(str(error))
            return
        if config == self._applied:
            if waiting or self.problem:
                self._report("")
            return
        try:
            self._apply(config)
        except OSError as error:
            self._report(str(error))
            return
        if config.ambilight_zone != self._applied.ambilight_zone:
            self._stale_zone = self._applied.ambilight_zone  # o painel ainda vai dizer a antiga
        self._applied = config
        self._report("")

    def _report(self, text: str) -> None:
        self.problem = text
        self._show_error(text)
