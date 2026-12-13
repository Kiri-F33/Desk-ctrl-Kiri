"""Luzes do gabinete pelo controlador ASUS AURA da placa-mãe (USB 0B05:19AF).

Tem a mesma interface do `RgbController` (Maxsun), então o painel e o serviço servem para os dois.
O protocolo (pacotes de 65 bytes começando em 0xEC) foi documentado pelo projeto OpenRGB.

As cores valem até o PC desligar: nada é gravado na memória da placa, que tem vida útil limitada.
Por isso a última escolha fica num arquivo e volta quando o app abre.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import uuid4

from desk_ctrl import aura_service
from desk_ctrl.config import app_dir
from desk_ctrl.rgb_ms_argb import RGB_BRIGHTNESS_LEVELS, RgbController
from desk_ctrl.win32_hid import Win32HidDevice, enumerate_hid_collections

VENDOR, PRODUCT = 0x0B05, 0x19AF
USAGE_PAGE = 0xFF72
REPORT_SIZE = 65
PREFIX = 0xEC
CMD_EFFECT, CMD_COLOR, CMD_ENABLE, CMD_FIRST_GENERATION = 0x35, 0x36, 0x38, 0x52
ASK_FIRMWARE, ASK_CONFIG = 0x82, 0xB0
PACKET_GAP_S = 0.004  # a placa perde pacotes enviados sem intervalo
REPLY_TIMEOUT_MS, REPLY_TRIES = 500, 8
CONFIG_OFFSET = 4
CONFIG_ARGB_HEADERS, CONFIG_BOARD_LEDS = 0x02, 0x1B
MAX_COLOR_SLOTS = 16  # a máscara de cores tem 16 bits

EFFECT_OFF = 0
EFFECTS = {
    "static": 1,
    "breathing": 2,
    "cycle": 4,
    "default": 5,
    "breathing_rainbow": 6,
    "chase": 7,
}
AURA_MODES = (
    ("static", "Estático"),
    ("default", "Arco-íris"),
    ("cycle", "Ciclo de cores"),
    ("breathing", "Respiração"),
    ("breathing_rainbow", "Resp. Arco-íris"),
    ("chase", "Perseguição"),
)
AURA_COLOR_MODES = frozenset(("static", "breathing", "chase"))
# O AURA não tem comando de brilho: nos modos de uma cor, a própria cor é escurecida.
SCALES = dict(zip((v for _, v in RGB_BRIGHTNESS_LEVELS), (0.1, 0.25, 0.5, 0.75, 1.0), strict=True))


@dataclass(frozen=True)
class Zone:
    channel: int  # número do canal no comando de efeito
    first_slot: int  # posição da cor dele no comando de cor
    slots: int


@dataclass(frozen=True)
class RgbChoice:
    mode: str
    color: tuple[int, int, int]
    brightness: int
    off: bool = False


def packet(*values: int) -> bytes:
    return bytes((PREFIX, *values)).ljust(REPORT_SIZE, b"\0")


def zones_from(config: bytes) -> tuple[Zone, ...]:
    """Zonas da placa a partir das respostas dela: os LEDs fixos e cada saída ARGB."""
    headers, board = config[CONFIG_ARGB_HEADERS], config[CONFIG_BOARD_LEDS]
    if board + headers > MAX_COLOR_SLOTS:
        raise OSError("Configuração AURA desconhecida")
    fixed = (Zone(0, 0, board),) if board else ()
    return (*fixed, *(Zone(len(fixed) + i, board + i, 1) for i in range(headers)))


def effect_packets(
    zones: tuple[Zone, ...], effect: int, color: tuple[int, int, int]
) -> list[bytes]:
    packets = [packet(CMD_FIRST_GENERATION, 0x53, 0, 1)]
    for zone in zones:
        packets.append(packet(CMD_EFFECT, zone.channel, 0, 0, effect))
        mask = ((1 << zone.slots) - 1) << zone.first_slot
        before = bytes(3 * zone.first_slot)
        packets.append(packet(CMD_COLOR, mask >> 8, mask & 0xFF, 0, *before, *(color * zone.slots)))
    return packets


def find_aura_path() -> str | None:
    for found in enumerate_hid_collections(VENDOR, PRODUCT):
        if found.usage_page == USAGE_PAGE and found.output_len == REPORT_SIZE:
            return found.path
    return None


class ChoiceStore:
    """A última escolha feita no painel."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or app_dir() / "rgb_aura.json"

    def load(self) -> RgbChoice | None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            choice = RgbChoice(
                data["mode"], tuple(data["color"]), data["brightness"], data["off"] is True
            )
            valid = (
                choice.mode in EFFECTS
                and choice.brightness in SCALES
                and len(choice.color) == 3
                and all(type(c) is int and 0 <= c <= 255 for c in choice.color)
            )
        except (OSError, ValueError, TypeError, KeyError):
            return None
        return choice if valid else None

    def save(self, choice: RgbChoice) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(f".{uuid4().hex}.tmp")
        try:
            temp.write_text(json.dumps(asdict(choice)), encoding="utf-8")
            os.replace(temp, self.path)
        finally:
            temp.unlink(missing_ok=True)


class AuraController:
    modes, color_modes = AURA_MODES, AURA_COLOR_MODES
    dims_every_mode = False

    def __init__(
        self, find=find_aura_path, open_device=Win32HidDevice.open, store=None, rival=aura_service
    ) -> None:
        self._find, self._open = find, open_device
        self.rival = rival  # o serviço da ASUS
        self._start: list[bytes] = []  # o que esta placa precisa receber antes das cores
        self.store = store or ChoiceStore()
        self._zones: tuple[Zone, ...] = ()
        self._last = RgbChoice("default", (0, 68, 255), 0)

    def is_available(self) -> bool:
        try:
            return self._find() is not None
        except OSError:
            return False

    def _device(self):
        path = self._find()
        if path is None:
            raise OSError("Controlador AURA não encontrado")
        return self._open(path)

    @staticmethod
    def _ask(device, command: int) -> bytes:
        device.write(packet(command))
        for _ in range(REPLY_TRIES):  # respostas a outros programas podem vir no meio
            reply = device.read(REPORT_SIZE, REPLY_TIMEOUT_MS)
            if reply is None:
                break
            if len(reply) == REPORT_SIZE and reply[:2] == bytes((PREFIX, command & 0x7F)):
                return reply
        raise OSError("O controlador AURA não respondeu")

    def _read_zones(self, device) -> tuple[Zone, ...]:
        device.flush()
        firmware = self._ask(device, ASK_FIRMWARE)[2:18]
        if firmware.startswith(b"AULA3-AR32"):  # habilita as luzes, como no teste que funcionou
            self._start = [packet(CMD_ENABLE, 1, 1), packet(CMD_ENABLE, 0, 1)]
        return zones_from(self._ask(device, ASK_CONFIG)[CONFIG_OFFSET:])

    def _apply(self, choice: RgbChoice) -> None:
        if choice.off:
            effect, color = EFFECT_OFF, (0, 0, 0)
        else:
            effect, scale = EFFECTS[choice.mode], SCALES[choice.brightness]
            r, g, b = (round(c * scale) for c in choice.color)
            color = (r, g, b)
            if choice.mode not in AURA_COLOR_MODES:
                color = (0, 0, 0)
        with self._device() as device:
            if not self._zones:
                self._zones = self._read_zones(device)
            for data in (*self._start, *effect_packets(self._zones, effect, color)):
                device.write(data)
                time.sleep(PACKET_GAP_S)
        self._last = choice
        self.store.save(choice)

    def set_mode(self, mode_key, rgb=(0, 68, 255), brightness=0) -> bool:
        if mode_key not in EFFECTS:
            raise ValueError(f"Modo RGB inválido: {mode_key}")
        if brightness not in SCALES:
            raise ValueError(f"Brilho RGB inválido: {brightness}")
        self._apply(RgbChoice(mode_key, tuple(rgb), brightness))
        return True

    def turn_off(self) -> None:
        last = self._last
        self._apply(RgbChoice(last.mode, last.color, last.brightness, off=True))

    def restore_default(self, brightness=None) -> bool:
        return self.set_mode("default", self._last.color, brightness or 0)

    def is_blocked(self) -> bool:
        return self.rival.is_running()

    def take_over(self) -> RgbChoice | None:
        """Para o serviço da ASUS (o Windows pede permissão) e aplica a última escolha."""
        self.rival.pause()
        return self.resume()

    def resume(self) -> RgbChoice | None:
        """Reaplica a última escolha; None se nunca houve uma (aí nada muda nas luzes)."""
        choice = self.store.load()
        if choice is not None:
            self._apply(choice)
        return choice

    # Não há como ler o efeito atual do AURA, então não existe cópia do original para guardar.
    def capture_snapshot_if_needed(self) -> bool:
        return False

    def has_default_snapshot(self) -> bool:
        return False

    def can_restore_default(self) -> bool:
        return True


class AutoRgb:
    """O controlador presente neste PC: o Maxsun do desk-ctrl original ou o ASUS AURA."""

    def __init__(self, controllers=None) -> None:
        self._all = controllers or (RgbController(), AuraController())
        self.active = self._all[0]

    def is_available(self) -> bool:
        for controller in self._all:
            if controller.is_available():
                self.active = controller
                return True
        return False

    def __getattr__(self, name):
        return getattr(self.__dict__["active"], name)
