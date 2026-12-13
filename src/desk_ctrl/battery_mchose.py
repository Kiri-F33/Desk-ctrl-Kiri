"""On-demand MCHOSE V9 PRO battery query."""

from math import ceil
from time import monotonic

from .battery_common import BatteryReading
from .win32_hid import Win32HidDevice, enumerate_hid_collections


VID, PID = 0x291D, 0x385D
BATTERY_USAGE_PAGE = 0xFF90
REPORT_ID, CMD_BATTERY, CMD_OFF, STATUS_OFF = 0x55, 0x65, 0x0A, 0x1A
REPORT_LEN, REPLY_TIMEOUT_MS = 64, 1000


def build_battery_request() -> bytes:
    return bytes((REPORT_ID, CMD_BATTERY, 1)).ljust(REPORT_LEN, b"\0")


def parse_mchose_reply(report: bytes) -> tuple[int | None, str, bool] | None:
    if len(report) < 2 or report[0] != REPORT_ID:
        return None
    if report[1] == CMD_OFF:
        return None, "standby", False
    if len(report) < 4 or report[1] != CMD_BATTERY:
        return None
    percent, status = report[2:4]
    if status == STATUS_OFF:
        return None, "standby", False
    if percent <= 100:
        state = {0: "charging", 3: "charging", 4: "full"}.get(status, "battery")
        return percent, state, True
    return None


class MchoseBatteryReader:
    def __init__(self, enumerator=enumerate_hid_collections, device_opener=Win32HidDevice,
                 max_attempts=2):
        self.enumerator = enumerator
        self.open_device = getattr(device_opener, "open", device_opener)
        self.max_attempts = max_attempts
        self._last_unanswered = False

    def present(self) -> bool:
        """O receptor está ligado ao PC?"""
        try:
            return bool(self.enumerator(VID, PID))
        except OSError:
            return False

    def read_battery(self) -> BatteryReading | None:
        def reading(percent, state, connected):
            return BatteryReading("mchose_v9", "MCHOSE V9 PRO", percent, state, connected, "mchose")

        try:
            collection = min(
                (c for c in self.enumerator(VID, PID)
                 if (c.vid, c.pid) == (VID, PID) and c.usage_page >= 0xFF00
                 and c.input_len == c.output_len == REPORT_LEN),
                key=lambda c: c.usage_page != BATTERY_USAGE_PAGE,
                default=None,
            )
        except OSError:
            return reading(None, "disconnected", False)
        if collection is None:
            return None
        try:
            with self.open_device(collection.path, write=True) as device:
                for _ in range(1 if self._last_unanswered else self.max_attempts):
                    device.flush()
                    try:
                        count = device.write(build_battery_request())
                    except TimeoutError:
                        continue
                    if count != REPORT_LEN:
                        raise OSError("Escrita HID incompleta")
                    deadline = monotonic() + REPLY_TIMEOUT_MS / 1000
                    while (remaining := deadline - monotonic()) > 0:
                        report = device.read(REPORT_LEN, ceil(remaining * 1000))
                        if report is None:
                            break
                        parsed = parse_mchose_reply(report)
                        if parsed is not None:
                            self._last_unanswered = False
                            return reading(*parsed)
        except OSError:
            return reading(None, "disconnected", False)
        self._last_unanswered = True
        return reading(None, "standby", False)

