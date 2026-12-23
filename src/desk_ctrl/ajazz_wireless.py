"""Luzes do teclado Ajazz AK820 Max sem o cabo, pelo receptor de 2,4 GHz.

O receptor não tem comando de cor livre que sirva para os modos vivos: os que existem gravam na
memória do teclado a cada uso e a gastariam em horas. O único que não grava é o do modo de música
(`0B`), que desenha barras: uma cor pronta e a altura dela em cada coluna de teclas. Um código de
cor que o teclado não conhece deixa a tecla como estava, então cada quadro pinta só as colunas de
uma cor e não mexe nas outras. O resultado é uma cor por coluna, das sete que o teclado tem
(contando apagado).

O comando também não adia o sono do teclado: dormindo ele não responde, e as cores voltam quando
uma tecla o acorda. Uns 5 segundos depois do último quadro ele volta ao efeito que o dono escolheu.
"""

from __future__ import annotations

import colorsys
import time
from collections.abc import Sequence

from desk_ctrl import ajazz_light
from desk_ctrl.frame_stream import Color, FrameStream
from desk_ctrl.win32_hid import HidCollection, Win32HidDevice, enumerate_hid_collections

VID, PID = 0x05AC, 0x024F
PRODUCT = "AK820 MAX"  # teclados de outras marcas usam o mesmo código USB
USAGE_PAGE = 0xFF60
REPORT = 33  # número do relatório (0), 31 bytes e a soma deles
BARS = bytes((0x0B, 0x1C, 0))
COLUMNS, ROWS = 15, 6
REPLY_S = 0.12  # a resposta leva uns 13 ms
TRIES = 2
KEEP_S = 1.5  # o teclado volta ao efeito dele depois de uns 5 s sem quadro
MISSED_S = 0.1  # uma falha do rádio: tenta de novo logo
ASLEEP_S = 1.0  # duas seguidas: está dormindo, e basta chamar de vez em quando
CABLE_S = 2.0  # de quanto em quanto tempo confere se o cabo foi ligado

BLACK, WHITE, KEEP = 0x00, 0x06, 0x64
# Tom, em graus, de cada cor: vermelho, laranja, amarelo, verde e azul.
HUES = {0x07: 0, 0x08: 30, 0x09: 60, 0x0B: 120, 0x0A: 240}
STICKY = 10  # graus a mais que outra cor precisa ganhar para tomar o lugar da atual
DARK, DARK_GRAY = 20, 112  # o Ambilight clareia a cena preta até 110


def nearest(color: Color, before: int | None = None) -> int:
    """O código da cor pronta mais parecida. `before` é a de agora, que fica nos empates."""
    red, green, blue = (max(0, min(255, c)) for c in color)
    hue, saturation, _ = colorsys.rgb_to_hsv(red, green, blue)
    hue *= 360
    # O Ambilight mostra o cinza como luz quente, que pelo tom sozinho seria laranja.
    gray = saturation < 0.3 or (15 < hue < 45 and saturation < 0.68)
    if max(red, green, blue) < (DARK_GRAY if gray else DARK) + 8 * (before == BLACK):
        return BLACK
    if gray:
        return WHITE

    def distance(code: int) -> float:
        apart = abs(hue - HUES[code])
        return min(apart, 360 - apart) - STICKY * (code == before)

    return min(HUES, key=distance)


def bars(code: int, columns: Sequence[int]) -> bytes:
    """O comando que pinta de `code` só estas colunas, de cima a baixo."""
    heights = bytes(ROWS if column in columns else 0 for column in range(COLUMNS))
    body = (b"\0" + BARS + bytes((code, KEEP, 0)) + heights).ljust(REPORT - 1, b"\0")
    return body + bytes((sum(body) & 0xFF,))


def find() -> HidCollection | None:
    """O canal de comandos do receptor, se ele estiver ligado ao PC."""
    for item in enumerate_hid_collections(VID, PID):
        if (
            item.usage_page == USAGE_PAGE
            and item.output_len == REPORT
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


class WirelessStream(FrameStream):
    name = "ajazz-sem-fio"
    lost = "O receptor do teclado Ajazz parou de responder."

    def __init__(self) -> None:
        super().__init__(_open)
        self._chosen: list[int | None] = [None] * COLUMNS
        self._shown: bytes | None = None  # o que o teclado confirmou; None = não se sabe
        self._sent_at = self._cable_at = self._quiet_until = float("-inf")
        self._cable = False

    def encode(self, strip: Sequence[Color] | None, solid: Color, brightness: int) -> bytes:
        """O código de cor de cada coluna. O brilho não se aplica: as cores são prontas."""
        last = len(strip) - 1 if strip else 0
        self._chosen = [
            nearest(strip[round(column / (COLUMNS - 1) * last)] if strip else solid, before)
            for column, before in enumerate(self._chosen)
        ]
        return bytes(self._chosen)

    def prepare(self) -> None:
        self._shown = None

    def _yield_to_cable(self) -> bool:
        """Com o cabo, o teclado recebe a cor exata por lá."""
        now = time.monotonic()
        if now - self._cable_at >= CABLE_S:
            self._cable, self._cable_at = ajazz_light.is_present(), now
        return self._cable

    def _paint(self, report: bytes) -> bool:
        """Manda e espera o teclado confirmar; False se ele não respondeu."""
        for _ in range(TRIES):
            self._device.write(report)
            until = time.monotonic() + REPLY_S
            while (left := until - time.monotonic()) > 0:
                reply = self._device.read(REPORT, max(1, round(left * 1000)))
                # A leitura da bateria usa o mesmo canal: a resposta dela também passa por aqui.
                if reply is not None and reply[1:4] == BARS:
                    return True
        return False

    def send(self, body: bytes) -> None:
        now = time.monotonic()
        if self._yield_to_cable():
            self._shown = None
            return
        if now < self._quiet_until:
            return
        shown = self._shown
        columns = [c for c in range(COLUMNS) if shown is None or shown[c] != body[c]]
        if not columns:
            if now - self._sent_at < KEEP_S:
                return
            columns = list(range(COLUMNS))
        for code in dict.fromkeys(body[c] for c in columns):
            if not self._paint(bars(code, [c for c in columns if body[c] == code])):
                pause = ASLEEP_S if shown is None else MISSED_S
                self._shown, self._quiet_until = None, time.monotonic() + pause
                return
        self._shown, self._sent_at = body, time.monotonic()


def open_stream(wait: bool = False) -> WirelessStream | None:
    """None sem o receptor; com `wait`, fica à espera dele."""
    return WirelessStream() if wait or is_present() else None
