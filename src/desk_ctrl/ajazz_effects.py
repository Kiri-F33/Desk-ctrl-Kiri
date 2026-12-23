"""Efeitos que o próprio teclado Ajazz AK820 Max já traz, pelo cabo ou pelo receptor.

Aqui o app não desenha nada: manda uma vez o efeito, a cor, o brilho, a velocidade e a direção, e o
teclado continua sozinho, até com o PC desligado. O teclado grava cada pedido na memória dele, que
aguenta um número limitado de gravações; por isso o envio espera a escolha parar de mudar, e os
modos vivos, que mudam sem parar, usam os outros comandos (`ajazz_light` e `ajazz_wireless`).

Protocolo escrito a partir de documentação pública (veja o THIRD_PARTY_NOTICES.md) e conferido num
AK820 Max de verdade: pelo cabo, lendo de volta a cor de cada tecla; sem fio, com uma câmera.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from desk_ctrl import ajazz_light, ajazz_wireless
from desk_ctrl.rgb_live import LIVE_RGB_MODE_KEYS, write_json
from desk_ctrl.rgb_ms_argb import RGB_BRIGHTNESS_LEVELS
from desk_ctrl.win32_hid import Win32HidDevice

log = logging.getLogger(__name__)

SETTLE_S = 0.35  # a escolha precisa parar de mudar por este tempo antes de ser gravada
RETRY_S, SLOW_RETRY_S = 2.0, 10.0  # teclado dormindo ou fora do PC
SLOW_AFTER_S = 60.0
JOIN_S = 1.5

FOLLOW = "case"  # acompanha os modos vivos do gabinete; fora deles, mostra o efeito gravado
AHEAD, BACK = 0, 1  # a documentação fala em quatro direções; 2 e 3 só repetem estas


@dataclass(frozen=True)
class Effect:
    code: int
    name: str
    moves: bool = True  # tem velocidade
    ways: str = ""  # as setas de BACK e de AHEAD, se ele aceita direção
    tints: bool = True  # aceita uma cor só; os outros são sempre arco-íris


EFFECTS = {
    "fixed": Effect(0x01, "Fixo", moves=False),
    "breath": Effect(0x07, "Respiração"),
    "wave": Effect(0x0B, "Onda", ways="←→"),
    "spectrum": Effect(0x08, "Espectro", tints=False),
    "colorful": Effect(0x06, "Colorido", tints=False),
    "scroll": Effect(0x0A, "Rolagem", ways="↑↓"),
    "tilt": Effect(0x12, "Inclinado", ways="←→"),
    "flow": Effect(0x10, "Fluxo", ways="←→"),
    "spin": Effect(0x0C, "Giro", ways="↻↺"),
    "outward": Effect(0x09, "Para fora"),
    "pulse": Effect(0x11, "Pulsação"),
    "shuttle": Effect(0x13, "Vaivém"),
    "glitter": Effect(0x04, "Cintilante"),
    "rain": Effect(0x05, "Chuva"),
    "press": Effect(0x02, "Acende ao tocar"),
    "release": Effect(0x03, "Apaga ao tocar"),
    "ripples": Effect(0x0F, "Ondulações ao tocar"),
    "explode": Effect(0x0D, "Explosão ao tocar"),
    "launch": Effect(0x0E, "Lançamento ao tocar"),
}
EFFECT_MODES = tuple((key, effect.name) for key, effect in EFFECTS.items())
STRENGTHS = {level: 1 + i for i, (_, level) in enumerate(RGB_BRIGHTNESS_LEVELS)}  # 1 a 5
SPEEDS = range(1, 6)
OFF = bytes(14) + b"\xaa\x55"
HEADER = bytes((0x05, 0x10, 0))
LIGHT_COMMAND, BEGIN, SAVE, FINISH = 0x13, 0x18, 0x02, 0xF0
PAUSE_S = 0.035


@dataclass(frozen=True)
class KeyboardChoice:
    """O que o usuário escolheu para o teclado."""

    mode: str = FOLLOW  # FOLLOW, um modo vivo ou um dos EFFECTS
    effect: str = "wave"  # o último dos EFFECTS: é o que fica por baixo dos modos vivos
    color: tuple[int, int, int] = (0x00, 0x44, 0xFF)
    rainbow: bool = True
    brightness: int = 0x00  # os mesmos níveis do gabinete
    speed: int = 3
    direction: int = AHEAD
    off: bool = False

    def __post_init__(self) -> None:
        color = self.color
        valid = (
            isinstance(self.mode, str)
            and (self.mode in EFFECTS or self.mode in LIVE_RGB_MODE_KEYS or self.mode == FOLLOW)
            and isinstance(self.effect, str)
            and self.effect in EFFECTS
            and isinstance(color, tuple)
            and len(color) == 3
            and all(type(c) is int and 0 <= c <= 255 for c in color)
            and type(self.rainbow) is type(self.off) is bool
            and type(self.brightness) is int
            and self.brightness in STRENGTHS
            and type(self.speed) is int
            and self.speed in SPEEDS
            and type(self.direction) is int
            and self.direction in (AHEAD, BACK)
        )
        if not valid:
            raise ValueError(f"Escolha inválida para o teclado: {self}")

    def changed(self, **changes) -> KeyboardChoice:
        """Com o que o usuário mudou agora; mexer em qualquer luz também liga o teclado."""
        new = replace(self, **{"off": False, **changes})
        if "color" in changes:
            new = replace(new, rainbow=False)
            # Como no gabinete: escolher uma cor sai do modo que não a usa.
            if new.mode not in EFFECTS or not EFFECTS[new.mode].tints:
                new = replace(new, mode="fixed")
        return replace(new, effect=new.mode) if new.mode in EFFECTS else new


def packet(choice: KeyboardChoice) -> bytes:
    """Os 16 bytes que dizem ao teclado o que mostrar; são os mesmos no cabo e no receptor."""
    if choice.off:
        return OFF
    head = bytes((EFFECTS[choice.effect].code, *choice.color, 0, 0, 0, 0))
    settings = (choice.rainbow, STRENGTHS[choice.brightness], choice.speed, choice.direction)
    return head + bytes(settings) + OFF[-4:]


class KeyboardStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> KeyboardChoice:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return KeyboardChoice(**{**data, "color": tuple(data["color"])})
        except (ValueError, TypeError, KeyError, OSError):
            return KeyboardChoice()

    def save(self, choice: KeyboardChoice) -> None:
        write_json(self.path, asdict(choice))


def _by_cable(body: bytes) -> bool:
    found = ajazz_light.find()
    if found is None:
        return False
    with Win32HidDevice.open(found.path) as device, ajazz_light.talking:
        ajazz_light.command(device, BEGIN, pause=PAUSE_S)
        ajazz_light.command(device, LIGHT_COMMAND, packets=1, pause=PAUSE_S)
        device.set_feature(b"\0" + body.ljust(64, b"\0"))
        time.sleep(PAUSE_S)
        ajazz_light.command(device, SAVE, pause=PAUSE_S)
        try:
            ajazz_light.command(device, FINISH, pause=PAUSE_S)
        except OSError:  # já gravou; esta resposta o próprio programa da Ajazz não confere
            log.debug("O teclado não confirmou o fim do comando")
    return True


def _by_radio(body: bytes) -> bool:
    found = ajazz_wireless.find()
    if found is None:
        return False
    with Win32HidDevice.open(found.path) as device:
        return ajazz_wireless.exchange(device, ajazz_wireless.message(HEADER, body))


def deliver(body: bytes) -> bool:
    """Manda pelo cabo ou, sem ele, pelo receptor; False se o teclado não respondeu."""
    for send in (_by_cable, _by_cable, _by_radio):  # no cabo, um tropeço raro passa na segunda vez
        try:
            if send(body):
                return True
        except OSError as error:
            log.info("O teclado Ajazz não aceitou o efeito: %s", error)
    return False


class EffectSender:
    """Entrega a última escolha, numa thread só dela, e insiste enquanto o teclado dorme."""

    def __init__(self, on_waiting: Callable[[bool], None] = lambda waiting: None) -> None:
        self._on_waiting = on_waiting  # True: o teclado ainda não recebeu
        self._wake = threading.Condition()
        self._sending = threading.Lock()  # quem cancela espera o envio que já começou
        self._body: bytes | None = None
        self._due = self._since = 0.0
        self._tried = self._waiting = self._closing = False
        self._thread: threading.Thread | None = None

    def send(self, body: bytes) -> None:
        with self._wake:
            if self._closing:
                return
            self._body, self._tried = body, False
            self._since = time.monotonic()
            self._due = self._since + max(SETTLE_S, ajazz_wireless.busy_for())
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._run, name="desk-ctrl-ajazz-efeito", daemon=True
                )
                self._thread.start()
            self._wake.notify()

    def cancel(self) -> None:
        with self._wake:
            self._body = None
        with self._sending:
            pass
        self._tell(False)

    def close(self) -> None:
        """Uma escolha recém-feita ainda sai; a que esperava o teclado acordar se perde."""
        with self._wake:
            self._closing = True
            self._wake.notify()
        if self._thread is not None:
            self._thread.join(JOIN_S)

    def _tell(self, waiting: bool) -> None:
        if waiting != self._waiting:
            self._waiting = waiting
            self._on_waiting(waiting)

    def _next(self) -> bytes | None:
        """Espera a hora de mandar; None quando é para encerrar."""
        with self._wake:
            while True:
                if self._closing:
                    return None if self._tried else self._body
                left = None if self._body is None else self._due - time.monotonic()
                if left is not None and left <= 0:
                    return self._body
                self._wake.wait(left)

    def _run(self) -> None:
        while (body := self._next()) is not None:
            with self._sending:
                if self._body is not body:
                    continue
                done = deliver(body)
                with self._wake:
                    if self._body is not body:  # mudou no meio: vale a escolha nova
                        continue
                    self._tried = True
                    if done:
                        self._body = None
                    else:
                        now = time.monotonic()
                        slow = now - self._since > SLOW_AFTER_S
                        self._due = now + (SLOW_RETRY_S if slow else RETRY_S)
                if not self._closing:
                    self._tell(not done)
