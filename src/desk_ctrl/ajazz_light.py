"""Luzes do teclado Ajazz AK820 Max ligado pelo cabo, tecla por tecla.

O comando usado (`04 20`) é o do modo de música do programa da Ajazz: as cores ficam só na tela
do teclado, nada é gravado, e poucos segundos depois do último quadro ele volta sozinho ao efeito
que o dono escolheu. Protocolo escrito a partir de documentação pública (veja o
THIRD_PARTY_NOTICES.md) e conferido num AK820 Max de verdade, lendo as cores de volta.

Pelo receptor 2,4 GHz este comando não existe: sem o cabo, quem cuida é o `ajazz_wireless`. Os
efeitos que o próprio teclado guarda e desenha ficam no `ajazz_effects`.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence

from desk_ctrl.frame_stream import Color, FrameStream
from desk_ctrl.rgb_ms_argb import RGB_BRIGHTNESS_SCALES
from desk_ctrl.win32_hid import HidCollection, Win32HidDevice, enumerate_hid_collections

VID, PID = 0x0C45, 0x8009
PRODUCT = "AK820 MAX"  # o mesmo código USB aparece em outros teclados, com outras teclas
USAGE_PAGE = 0xFF13
REPORT = 65  # número do relatório (0) e 64 bytes
FRAME_COMMAND, END_COMMAND = 0x20, 0x02
FRAME_PACKETS = 8
HEADER_S, PACKET_S = 0.005, 0.002  # os mesmos intervalos do programa da Ajazz
talking = threading.Lock()  # um comando e os dados dele não podem se misturar com os de outro
RED_GAIN = 1.5  # o teclado multiplica o vermelho; acima de 170 a conta estoura e ele escurece


def _row(first: int, *centers: float) -> dict[int, float]:
    return {first + i: center for i, center in enumerate(centers)}


# Centro de cada tecla, em larguras de tecla a partir da esquerda. A chave é o número da luz.
_CENTERS = {
    **_row(1, 0.5, 1.75, 2.75, 3.75, 4.75, 6, 7, 8, 9, 10.25, 11.25, 12.25, 13.25),  # Esc, F1–F12
    **_row(19, *(n + 0.5 for n in range(13))),  # ' 1–0 - =
    103: 14,  # Backspace
    **_row(37, 0.75, *range(2, 14)),  # Tab, Q–P, dois sinais
    67: 14.25,
    **_row(55, 0.875, *(n + 0.25 for n in range(2, 13))),  # Caps Lock, A–L, dois sinais
    110: 13.25,  # a tecla que só existe ao lado do Enter alto (ISO)
    85: 13.875,  # Enter
    **_row(73, 1.125, *(n + 0.75 for n in range(2, 12)), 13.125),  # Shift, Z até /, Shift
    **_row(91, 0.625, 1.875, 3.125, 6.875, 10.5, 11.5),  # Ctrl, Win, Alt, espaço, Alt, Fn
    **{98: 12.5, 99: 13.5, 100: 14.5, 101: 14.5, 102: 15.5},  # Ctrl e setas
    **{118: 15.5, 119: 15.5, 120: 15.5, 121: 15.5},  # coluna da direita
}
PLACES = {key: (center - 0.5) / 15 for key, center in _CENTERS.items()}


def frame(strip: Sequence[Color] | None, solid: Color, brightness: int = 0) -> bytes:
    """Os 512 bytes de um quadro: número da luz, vermelho, verde e azul de cada tecla."""
    scale = RGB_BRIGHTNESS_SCALES[brightness]

    def entry(key: int, color: Color) -> bytes:
        red, green, blue = (max(0, min(255, c)) * scale for c in color)
        return bytes((key, round(red / RED_GAIN), round(green), round(blue)))

    last = len(strip) - 1 if strip else 0
    body = b"".join(
        entry(key, strip[round(place * last)] if strip else solid) for key, place in PLACES.items()
    )
    return body.ljust(FRAME_PACKETS * 64, b"\0")


def find() -> HidCollection | None:
    """O canal de comandos do teclado, se ele estiver no cabo."""
    for item in enumerate_hid_collections(VID, PID):
        if (
            item.usage_page == USAGE_PAGE
            and item.feature_len == REPORT
            and PRODUCT in item.product.upper()
        ):
            return item
    return None


def is_present() -> bool:
    try:
        return find() is not None
    except OSError:
        return False


def _open() -> Win32HidDevice | None:
    found = find()
    return Win32HidDevice.open(found.path) if found is not None else None


def command(device, code: int, packets: int = 0, pause: float = HEADER_S) -> None:
    """Manda um comando e lê a confirmação: sem isso, o teclado descarta os dados que vêm depois."""
    body = bytearray(64)
    body[0], body[1], body[8] = 0x04, code, packets
    device.set_feature(b"\0" + bytes(body))
    time.sleep(pause)
    reply = device.get_feature(0, REPORT)
    if reply[1:3] != bytes((0x04, code)) or reply[4] != 1:
        raise OSError("O teclado Ajazz recusou o comando de luz")


class AjazzStream(FrameStream):
    name = "ajazz"
    lost = "O teclado Ajazz parou de responder. Confira o cabo."

    def __init__(self, level: Callable[[], int | None] = lambda: None) -> None:
        super().__init__(_open)
        self._level = level  # brilho escolhido só para o teclado; None: o do modo vivo
        self._seen: tuple[Sequence[Color] | None, Color] | None = None

    def encode(self, strip: Sequence[Color] | None, solid: Color, brightness: int) -> bytes:
        self._seen = strip, solid
        own = self._level()
        return frame(strip, solid, brightness if own is None else own)

    def colors(self) -> dict[int, Color]:
        """A cor de cada tecla agora, antes do brilho; vazio até o primeiro quadro."""
        if self._seen is None:
            return {}
        strip, solid = self._seen
        last = len(strip) - 1 if strip else 0
        return {key: strip[round(at * last)] if strip else solid for key, at in PLACES.items()}

    def send(self, body: bytes) -> None:
        with talking:
            command(self._device, FRAME_COMMAND, FRAME_PACKETS)
            for at in range(0, len(body), 64):
                self._device.set_feature(b"\0" + body[at : at + 64])
                time.sleep(PACKET_S)
            command(self._device, END_COMMAND)


def open_stream(
    wait: bool = False, level: Callable[[], int | None] = lambda: None
) -> AjazzStream | None:
    """None sem o teclado no cabo; com `wait`, fica à espera dele."""
    return AjazzStream(level) if wait or is_present() else None
