"""Página Luzes das Configurações: ajustes dos modos vivos de RGB."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from PySide6.QtCore import QSignalBlocker, QTimer
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QWidget

from desk_ctrl.rgb_live import AMBILIGHT_ZONES, RgbLiveConfig, sound_sources
from desk_ctrl.rgb_ms_argb import DEFAULT_CHANNELS
from desk_ctrl.settings_rows import LIVE, Page, Switch, Tabs, combo, note, spin

APPLY_DELAY_MS = 350  # junta as mudanças: girar um número não regrava a cada passo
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
        self._timer.timeout.connect(self.flush)

        live.section("Ambilight")
        self.zone = combo(AMBILIGHT_ZONES, config.ambilight_zone)
        live.card("Parte da tela", "As luzes acompanham a cor desta parte.", self.zone)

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
            self.openrgb, self.ajazz, self.zone, self.source, self.ambilight_reverse, self.port,
            self.telemetry_reverse, self.strip,
            *self.channels.values(), *self.leds.values(),
        )  # fmt: skip

    def _touch(self, *_args) -> None:
        self._timer.start()

    def set_zone(self, zone: str) -> None:
        """A zona também muda pelo painel: a página acompanha sem regravar."""
        if zone == self._stale_zone:  # o estado ainda é o de antes do que acabou de ser aplicado
            return
        self._stale_zone = None
        if self._timer.isActive() or zone == self.zone.currentData():
            return
        with QSignalBlocker(self.zone):
            self.zone.setCurrentIndex(max(0, self.zone.findData(zone)))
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
            self.source.currentData(),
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
