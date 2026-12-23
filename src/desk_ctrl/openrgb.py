"""Luzes de qualquer aparelho que o OpenRGB controle: teclado, mouse, fita, memória, placa.

O OpenRGB conhece os aparelhos; aqui só falamos com o servidor dele, que roda neste PC. Assim o
app não precisa saber o protocolo de cada marca. Escrito a partir da documentação do protocolo
(Documentation/OpenRGBSDK.md do projeto OpenRGB); nenhum código dele foi copiado.

Só entram aparelhos com o modo "Direct": é o feito para receber cores o tempo todo. Os outros
podem piscar ou gravar cada cor na memória do aparelho, que tem vida útil limitada.
"""

from __future__ import annotations

import logging
import select
import socket
import struct
import time
from collections.abc import Sequence
from dataclasses import dataclass

from desk_ctrl.frame_stream import FrameStream
from desk_ctrl.rgb_live import RgbConfigStore
from desk_ctrl.rgb_ms_argb import RGB_BRIGHTNESS_SCALES

log = logging.getLogger(__name__)

ADDRESS = ("127.0.0.1", 6742)
CONNECT_TIMEOUT_S = 0.3  # sem o servidor, o Windows insiste por 2 s antes de desistir
REPLY_TIMEOUT_S = 2.0
FAREWELL_S = 0.5  # quanto esperar o servidor ler tudo antes de fechar
MAGIC = b"ORGB"
HEADER = struct.Struct("<4sIII")
MAX_PACKET = 16 * 1024 * 1024
PROTOCOL = 3  # daqui em diante só muda o que o app não usa
COUNT, DATA, VERSION, CLIENT_NAME, LIST_UPDATED = 0, 1, 40, 50, 100
UPDATE_LEDS, SET_CUSTOM_MODE, UPDATE_MODE = 1050, 1100, 1101
PER_LED = 1  # `color_mode` em que cada LED tem a sua cor
MOTHERBOARD = 0
ZONE_SINGLE = 0
NO_LED = 0xFFFFFFFF
DIRECT = "direct"
CLIENT = b"Desk-ctrl\0"

Color = tuple[int, int, int]


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data, self.at = data, 0

    def take(self, size: int) -> bytes:
        end = self.at + size
        if end > len(self.data):
            raise OSError("Resposta incompleta do OpenRGB")
        part, self.at = self.data[self.at : end], end
        return part

    def unpack(self, fmt: str) -> tuple:
        layout = struct.Struct("<" + fmt)
        return layout.unpack(self.take(layout.size))

    def number(self, fmt: str) -> int:
        return self.unpack(fmt)[0]

    def text(self) -> str:
        return self.take(self.number("H")).split(b"\0")[0].decode("utf-8", "replace")

    def colors(self) -> tuple[Color, ...]:
        raw = self.take(4 * self.number("H"))
        return tuple((raw[i], raw[i + 1], raw[i + 2]) for i in range(0, len(raw), 4))


@dataclass(frozen=True)
class Mode:
    name: str
    raw: bytes  # do jeito que veio: o servidor quer de volta igual
    color_mode: int


@dataclass(frozen=True)
class Look:
    """Como o aparelho estava: o modo e a cor de cada LED."""

    mode_index: int
    mode: Mode
    colors: tuple[Color, ...]


@dataclass(frozen=True)
class Device:
    index: int
    kind: int
    name: str
    vendor: str
    key: tuple[str, str, str]
    modes: tuple[Mode, ...]
    active: int
    places: tuple[float | None, ...]  # 0 = esquerda, 1 = direita; None = sem lugar definido
    colors: tuple[Color, ...]

    @property
    def usable(self) -> bool:
        return bool(self.places) and any(m.name.lower() == DIRECT for m in self.modes)

    @property
    def is_asus_board(self) -> bool:
        return self.kind == MOTHERBOARD and "asus" in f"{self.vendor} {self.name}".lower()

    def look(self) -> Look | None:
        if not 0 <= self.active < len(self.modes):
            return None
        return Look(self.active, self.modes[self.active], self.colors)


def _read_mode(reader: _Reader, protocol: int) -> Mode:
    start = reader.at
    name = reader.text()
    fields = reader.unpack("12I" if protocol >= 3 else "9I")
    reader.colors()
    return Mode(name, reader.data[start : reader.at], fields[-1])


def _read_zone(reader: _Reader) -> list[float | None]:
    """O lugar de cada LED da zona, da esquerda para a direita."""
    reader.text()
    kind, _low, _high, count = reader.unpack("4I")
    matrix = _Reader(reader.take(reader.number("H")))
    if kind == ZONE_SINGLE or count < 2:
        return [None] * count
    if len(matrix.data) < 8:
        return [i / (count - 1) for i in range(count)]
    height, width = matrix.unpack("II")
    places: list[float | None] = [None] * count
    for cell, led in enumerate(matrix.unpack(f"{height * width}I")):
        if led != NO_LED and led < count and places[led] is None:
            places[led] = cell % width / max(1, width - 1)
    return places


def parse_device(index: int, data: bytes, protocol: int) -> Device:
    reader = _Reader(data)
    _size, kind = reader.unpack("II")
    name = reader.text()
    vendor = reader.text() if protocol >= 1 else ""
    _description, _version, serial, location = (reader.text() for _ in range(4))
    modes_count, active = reader.unpack("Hi")
    modes = tuple(_read_mode(reader, protocol) for _ in range(modes_count))
    places = [p for _ in range(reader.number("H")) for p in _read_zone(reader)]
    leds = reader.number("H")
    for _ in range(leds):
        reader.text()
        reader.number("I")
    colors = reader.colors()
    places = (places + [None] * leds)[:leds]  # as zonas cobrem os LEDs na ordem
    key = name, serial, location
    return Device(index, kind, name, vendor, key, modes, active, tuple(places), colors)


def frame_for(places: Sequence[float | None], strip: Sequence[Color] | None, solid: Color) -> list:
    """A cor de cada LED: a do ponto da tela em frente a ele, ou a cor geral."""
    if not strip:
        return [solid] * len(places)
    last = len(strip) - 1
    return [solid if p is None else strip[round(p * last)] for p in places]


def open_socket() -> socket.socket:
    return socket.create_connection(ADDRESS, CONNECT_TIMEOUT_S)


class OpenRgbStream:
    """Uma conexão com o servidor. `start` assume os aparelhos; `close` devolve como estavam."""

    lost = "O OpenRGB parou de responder. Confira se ele ainda está aberto."

    def __init__(self, sock: socket.socket, skip_board: bool = False) -> None:
        self._socket = sock
        self._skip_board = skip_board  # a placa ASUS já é do próprio app
        self._stale = False
        self._started = False
        self.originals: dict[tuple, Look] = {}
        sock.settimeout(REPLY_TIMEOUT_S)
        self._protocol = 0
        reply = self._ask(VERSION, data=struct.pack("<I", PROTOCOL))
        self._protocol = min(PROTOCOL, _Reader(reply).number("I"))
        self._send(CLIENT_NAME, data=CLIENT)
        self.devices = self._load()

    def _send(self, packet: int, device: int = 0, data: bytes = b"") -> None:
        self._socket.sendall(HEADER.pack(MAGIC, device, packet, len(data)) + data)

    def _receive(self, size: int) -> bytes:
        data = bytearray()
        while len(data) < size:
            part = self._socket.recv(size - len(data))
            if not part:
                raise ConnectionError("O OpenRGB fechou a conexão")
            data += part
        return bytes(data)

    def _read(self) -> tuple[int, int, bytes]:
        magic, device, packet, size = HEADER.unpack(self._receive(HEADER.size))
        if magic != MAGIC or size > MAX_PACKET:
            raise OSError("Resposta inesperada do OpenRGB")
        data = self._receive(size)
        if packet == LIST_UPDATED:  # pode chegar no meio de qualquer resposta
            self._stale = True
        return packet, device, data

    def _ask(self, packet: int, device: int = 0, data: bytes = b"") -> bytes:
        self._send(packet, device, data)
        deadline = time.monotonic() + REPLY_TIMEOUT_S
        while time.monotonic() < deadline:
            got, origin, reply = self._read()
            if got == packet and origin == device:
                return reply
        raise TimeoutError("O OpenRGB não respondeu")

    def _load(self) -> tuple[Device, ...]:
        self._stale = False
        count = _Reader(self._ask(COUNT)).number("I")
        version = struct.pack("<I", self._protocol)
        found = (
            parse_device(i, self._ask(DATA, i, version), self._protocol) for i in range(count)
        )
        return tuple(
            d for d in found if d.usable and not (self._skip_board and d.is_asus_board)
        )

    def _take(self, first: bool = False) -> None:
        for device in self.devices:
            look = device.look()
            if look is not None:
                self.originals.setdefault(device.key, look)
            # Só quem ainda não está em Direct: se a troca de modo gerasse outro aviso de lista
            # nova, reler e trocar de novo não teria fim.
            if first or look is None or look.mode.name.lower() != DIRECT:
                self._send(SET_CUSTOM_MODE, device.index)

    def start(self) -> None:
        self._started = True
        self._take(first=True)

    def _follow_changes(self) -> None:
        """Aparelho ligado ou tirado: os números deles mudam e a lista precisa ser lida de novo."""
        while select.select([self._socket], [], [], 0)[0]:
            self._read()
        if self._stale:
            self.devices = self._load()
            self._take()

    def _colors(self, device: Device, colors: Sequence[Color]) -> None:
        body = struct.pack("<H", len(colors)) + b"".join(bytes((*c, 0)) for c in colors)
        self._send(UPDATE_LEDS, device.index, struct.pack("<I", len(body) + 4) + body)

    def show(self, strip: Sequence[Color] | None, solid: Color, brightness: int = 0) -> None:
        """`strip` vai da esquerda para a direita; None pinta tudo com `solid`."""
        self._follow_changes()
        scale = RGB_BRIGHTNESS_SCALES[brightness]

        def dim(color):
            return tuple(round(max(0, min(255, c)) * scale) for c in color)

        strip, solid = [dim(c) for c in strip or ()], dim(solid)
        for device in self.devices:
            self._colors(device, frame_for(device.places, strip, solid))

    def restore(self, originals: dict[tuple, Look]) -> None:
        for device in self.devices:
            look = originals.get(device.key)
            if look is None:
                continue
            body = struct.pack("<i", look.mode_index) + look.mode.raw
            self._send(UPDATE_MODE, device.index, struct.pack("<I", len(body) + 4) + body)
            if look.mode.color_mode == PER_LED and look.colors:
                self._colors(device, look.colors)

    def close(self, restore: bool = True) -> None:
        try:
            if self._started and restore:
                self.restore(self.originals)
            # Fechar com algo por ler derruba a conexão antes de o servidor aplicar o que mandamos.
            self._socket.shutdown(socket.SHUT_WR)
            deadline = time.monotonic() + FAREWELL_S
            while (left := deadline - time.monotonic()) > 0:
                self._socket.settimeout(left)
                if not self._socket.recv(4096):
                    break
        except OSError as error:
            log.info("O OpenRGB não confirmou o encerramento: %s", error)
        finally:
            self._socket.close()


def connect(skip_board: bool = False) -> OpenRgbStream | None:
    """Conecta sem mexer nas luzes; None sem o OpenRGB aberto."""
    try:
        sock = open_socket()
    except OSError:
        return None
    try:
        return OpenRgbStream(sock, skip_board)
    except (OSError, struct.error) as error:
        sock.close()
        log.warning("O OpenRGB respondeu de um jeito inesperado: %s", error)
        return None


class OpenRgbFollower(FrameStream):
    """O OpenRGB acompanhando outra luz: pode abrir depois do modo, fechar e voltar.

    Fica conectado mesmo sem aparelho que sirva: ao abrir, o OpenRGB atende antes de terminar a
    procura dos aparelhos, e avisa quando a lista muda.
    """

    name = "openrgb"
    lost = OpenRgbStream.lost

    def __init__(self, skip_board: bool = False, first: OpenRgbStream | None = None) -> None:
        super().__init__(lambda: connect(skip_board))
        self._device = first

    def encode(self, strip: Sequence[Color] | None, solid: Color, brightness: int) -> tuple:
        return strip, solid, brightness

    def prepare(self) -> None:
        self._device.start()

    def send(self, body: tuple) -> None:
        self._device.show(*body)


def open_stream(skip_board: bool = False) -> OpenRgbStream | None:
    """Como `connect`, e também None se nenhum aparelho servir."""
    stream = connect(skip_board)
    if stream is None:
        return None
    if not stream.devices:
        stream.close()
        log.info("O OpenRGB está aberto, mas nenhum aparelho tem o modo Direct")
        return None
    return stream


def is_present() -> bool:
    stream = open_stream()
    if stream is None:
        return False
    stream.close()
    return True


class OpenRgbController:
    """As luzes do painel num PC sem controlador próprio: uma cor para todos os aparelhos."""

    modes = (("static", "Estático"), ("default", "Como estava"))
    color_modes = frozenset(("static",))
    dims_every_mode = False
    streams_live = False

    def __init__(self, config_store: RgbConfigStore | None = None) -> None:
        self._config = config_store or RgbConfigStore()
        self._first: dict[tuple, Look] = {}  # de antes da primeira mudança feita aqui

    def is_available(self) -> bool:
        return self._config.load().use_openrgb and is_present()

    def _open(self) -> OpenRgbStream:
        stream = open_stream()
        if stream is None:
            raise OSError("O OpenRGB não respondeu. Abra o OpenRGB e ligue o SDK Server.")
        return stream

    def _paint(self, color: Color, brightness: int = 0) -> None:
        stream = self._open()
        try:
            stream.start()
            self._first = {**stream.originals, **self._first}
            stream.show(None, color, brightness)
        finally:
            stream.close(restore=False)

    def set_mode(self, mode_key: str, rgb: Color = (0, 68, 255), brightness: int = 0) -> bool:
        if mode_key == "default":
            return self.restore_default(brightness)
        if mode_key != "static":
            raise ValueError(f"Modo RGB inválido: {mode_key}")
        if brightness not in RGB_BRIGHTNESS_SCALES:
            raise ValueError(f"Brilho RGB inválido: {brightness}")
        self._paint(tuple(rgb), brightness)
        return True

    def turn_off(self) -> None:
        self._paint((0, 0, 0))

    def restore_default(self, brightness: int | None = None) -> bool:
        if not self._first:
            return False
        stream = self._open()
        try:
            stream.restore(self._first)
        finally:
            stream.close(restore=False)
        return True

    def resume(self) -> None:
        """O próprio OpenRGB guarda a cor atual: abrir o app não muda nada."""

    def is_blocked(self) -> bool:
        return False

    def capture_snapshot_if_needed(self) -> bool:
        return False

    def has_default_snapshot(self) -> bool:
        return bool(self._first)

    def can_restore_default(self) -> bool:
        return bool(self._first)
