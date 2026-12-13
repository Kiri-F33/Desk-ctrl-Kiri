"""On-demand Aula F75 battery query over the USB receiver."""

from collections.abc import Iterable
from math import ceil
from time import monotonic

from .battery_common import BatteryReading
from .win32_hid import HidCollection, Win32HidDevice, enumerate_hid_collections


VID, PID = 0x3554, 0xFA09
VALID_USAGE_PAGES, TARGET_USAGE = (0xFF02, 0xFF04), 0x0002
REPORT_ID, CMD_BATTERY, REPORT_LEN = 0x13, 0x4A, 20
DEADLINE_MS, UNANSWERED_DEADLINE_MS, RESEND_MS = 4000, 1500, 1300


def build_battery_request(packet_seq: int = 0) -> bytes:
    payload = bytes((REPORT_ID, CMD_BATTERY, packet_seq & 1)).ljust(REPORT_LEN - 1, b"\0")
    return payload + bytes((sum(payload) & 0xFF,))


def decode_aula_reply(report: bytes) -> tuple[int, bool] | None:
    if len(report) < REPORT_LEN or report[0] != REPORT_ID or (report[1] & 0x7F) != CMD_BATTERY:
        return None
    if not any(report[4:19]):
        return None

    valid_checksum = report[19] == (sum(report[:19]) & 0xFF)
    single_packet = report[19] == 0 and report[2] == 1 and report[3] == 0
    if not (valid_checksum or single_packet) or not 1 <= report[5] <= 100:
        return None
    return report[5], (report[6] >> 4) == 1


def select_aula_collection(collections: Iterable[HidCollection]) -> HidCollection | None:
    return min(
        (collection for collection in collections
         if (collection.vid, collection.pid) == (VID, PID)
         and collection.usage_page in VALID_USAGE_PAGES and collection.usage == TARGET_USAGE
         and collection.input_len >= REPORT_LEN and collection.output_len >= REPORT_LEN),
        key=lambda collection: (collection.usage_page != VALID_USAGE_PAGES[0],
                                not collection.input_len == collection.output_len == REPORT_LEN),
        default=None,
    )


class AulaBatteryReader:
    def __init__(self, enumerator=enumerate_hid_collections, device_opener=Win32HidDevice):
        self.enumerator = enumerator
        self.open_device = getattr(device_opener, "open", device_opener)
        self._last_unanswered = False

    def present(self) -> bool:
        """O receptor está ligado ao PC?"""
        try:
            return bool(self.enumerator(VID, PID))
        except OSError:
            return False

    def read_battery(self) -> BatteryReading | None:
        def reading(percent, state, connected):
            return BatteryReading("aula_f75", "Aula F75", percent, state, connected, "aula")

        try:
            collection = select_aula_collection(self.enumerator(VID, PID))
            if collection is None:
                return None
            with self.open_device(collection.path, write=True) as device:
                reply = self._query(device, collection)
        except OSError:
            return reading(None, "disconnected", False)

        self._last_unanswered = reply is None
        if reply is None:
            return reading(None, "standby", False)
        percent, charging = reply
        state = "battery"
        if charging:
            state = "full" if percent == 100 else "charging"
        return reading(percent, state, True)

    def _query(self, device, collection: HidCollection) -> tuple[int, bool] | None:
        device.flush()
        next_send = monotonic()
        duration_ms = UNANSWERED_DEADLINE_MS if self._last_unanswered else DEADLINE_MS
        deadline = next_send + duration_ms / 1000
        packet_seq = 0

        while (now := monotonic()) < deadline:
            if now >= next_send:
                request = build_battery_request(packet_seq).ljust(collection.output_len, b"\0")
                if device.write(request, ceil((deadline - now) * 1000)) != len(request):
                    raise OSError("Escrita HID incompleta")
                packet_seq ^= 1
                next_send = now + RESEND_MS / 1000

            remaining_ms = ceil((min(deadline, next_send) - monotonic()) * 1000)
            if remaining_ms <= 0:
                continue
            report = device.read(collection.input_len, remaining_ms)
            if report is not None:
                decoded = decode_aula_reply(report)
                if decoded is not None:
                    return decoded
        return None
