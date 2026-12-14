"""Bateria do controle DualSense (PS5), que o Windows não informa.

Só escuta o que o controle já manda. Por Bluetooth, a bateria só vem no relatório completo
(`0x31`), que jogos e o próprio Windows ligam. Pedi-lo daqui pode deixar o controle sem resposta em
jogos antigos até ele ser desligado, então é uma opção das Configurações. Sem ela, o controle
aparece sem porcentagem enquanto ninguém mais ligar o relatório completo.
"""

from time import monotonic

from .battery_bt import (
    DEVPROP_TYPE_BOOLEAN,
    DEVPKEY_Device_IsConnected,
    bluetooth_nodes,
    extract_bt_mac,
    is_bt_classic_parent,
)
from .battery_common import BatteryReading
from .win32_hid import Win32HidDevice, enumerate_hid_collections

VID = 0x054C
MODELS = {0x0CE6: "DualSense", 0x0DF2: "DualSense Edge"}
SOURCE = "controller"
# Relatório -> onde fica o byte da bateria: metade baixa = décimos, metade alta = carregamento.
USB_REPORT, USB_LENGTH, USB_STATUS = 0x01, 64, 53
BT_REPORT, BT_STATUS = 0x31, 54
STATES = {1: "charging", 2: "full"}
READ_TIMEOUT_MS = 200
CALIBRATION = 0x05  # ler este dado faz o controle passar ao relatório completo
FULL_TRIES = 8  # relatórios curtos que ainda podem chegar logo depois do pedido
ASK_GAP_S = 10.0  # se não adiantou, não insiste a cada leitura


def decode_dualsense(report: bytes, input_len: int) -> tuple[int, str] | None:
    """(porcentagem aproximada, estado); None se o relatório não traz a bateria."""
    if report[:1] == bytes((BT_REPORT,)):
        place = BT_STATUS
    elif report[:1] == bytes((USB_REPORT,)) and input_len == USB_LENGTH:
        place = USB_STATUS  # por Bluetooth, o relatório 0x01 é o curto, sem bateria
    else:
        return None
    if len(report) <= place:
        return None
    level, charge = report[place] & 0x0F, report[place] >> 4
    state = STATES.get(charge, "battery")
    # O controle só informa faixas de 10%: vale o meio da faixa.
    return (100 if state == "full" else min(100, level * 10 + 5)), state


def connected_by_bluetooth(nodes=bluetooth_nodes) -> int:
    """Quantos controles estão mesmo conectados: desligado, o controle pareado continua na lista."""
    controllers, connected = set(), set()
    for instance_id, read in nodes("BTHENUM"):
        mac = extract_bt_mac(instance_id)
        if is_bt_classic_parent(instance_id):
            if read(DEVPKEY_Device_IsConnected, DEVPROP_TYPE_BOOLEAN):
                connected.add(mac)
        elif any(f"_vid&0002{VID:04x}_pid&{pid:04x}" in instance_id.casefold() for pid in MODELS):
            controllers.add(mac)
    return len(controllers & connected)


class DualSenseBatteryReader:
    def __init__(self, enumerator=enumerate_hid_collections, device_opener=Win32HidDevice,
                 bluetooth_count=connected_by_bluetooth,
                 full_report=lambda: False):  # fmt: skip
        self.full_report = full_report  # o usuário quer a bateria pelo Bluetooth?
        self._asked_at = {}  # caminho -> quando o relatório completo foi pedido
        self.bluetooth_count = bluetooth_count
        self.enumerator = enumerator
        self.open_device = getattr(device_opener, "open", device_opener)
        self._last = {}  # caminho -> última leitura boa

    def list_connected(self) -> list[BatteryReading]:
        try:
            found = sorted(
                (c for c in self.enumerator(VID, None)
                 if c.pid in MODELS and (c.usage_page, c.usage) == (1, 5)),
                key=lambda c: c.path,
            )  # fmt: skip
            by_bluetooth = sum(c.input_len != USB_LENGTH for c in found)
            connected = self.bluetooth_count() if by_bluetooth else 0
        except OSError:
            return []
        if not connected:
            found = [c for c in found if c.input_len == USB_LENGTH]
        results = {c.path: self._read(c) for c in found}
        # Com um ligado e outro desligado, o que está mudo é o desligado.
        for collection in sorted(found, key=lambda c: results[c.path] is not None):
            if by_bluetooth <= connected or not connected:
                break
            if collection.input_len != USB_LENGTH:
                found.remove(collection)
                by_bluetooth -= 1
        self._last = {c.path: self._last[c.path] for c in found if c.path in self._last}
        readings = []
        for number, collection in enumerate(found, 1):
            result = results[collection.path] or self._last.get(collection.path)
            if result is not None:
                self._last[collection.path] = result
            percent, state = result or (None, "waiting")
            extra = "" if number == 1 else f" {number}"
            readings.append(BatteryReading(
                f"dualsense{extra.replace(' ', ':')}", MODELS[collection.pid] + extra,
                percent, state, True, SOURCE,
            ))  # fmt: skip
        return readings

    def _read(self, collection) -> tuple[int, str] | None:
        try:
            with self.open_device(collection.path, write=False) as device:
                def read():
                    report = device.read(collection.input_len, READ_TIMEOUT_MS)
                    return decode_dualsense(report, collection.input_len) if report else None

                result = read()
                if result is None and self._may_ask(collection):
                    device.get_feature(CALIBRATION, collection.feature_len)
                    result = next((r for _ in range(FULL_TRIES) if (r := read())), None)
                return result
        except OSError:
            return None

    def _may_ask(self, collection) -> bool:
        now = monotonic()
        if collection.input_len == USB_LENGTH or not self.full_report():
            return False
        if now - self._asked_at.get(collection.path, float("-inf")) < ASK_GAP_S:
            return False
        self._asked_at[collection.path] = now
        return True
