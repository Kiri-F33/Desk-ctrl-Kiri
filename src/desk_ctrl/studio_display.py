"""Brilho do Apple Studio Display, que não fala DDC/CI: vai por USB, num relatório HID."""

from __future__ import annotations

import ctypes as ct
import struct
from ctypes import wintypes as w

from desk_ctrl.win32_common import bind, format_win32_error
from desk_ctrl.win32_hid import Win32HidDevice, enumerate_hid_collections

APPLE, STUDIO_DISPLAY = 0x05AC, 0x1114
REPORT = struct.Struct("<BIH")  # número do relatório, brilho, reservado
LOW, HIGH = 400, 60000
BRIGHTNESS_INTERFACE = "mi_07"


def to_report(percent: int) -> bytes:
    return REPORT.pack(1, LOW + round(percent * (HIGH - LOW) / 100), 0)


def from_report(data: bytes) -> int:
    level = REPORT.unpack(data[: REPORT.size])[1]
    return max(0, min(100, round((level - LOW) * 100 / (HIGH - LOW))))


def is_apple(device_path: str) -> bool:
    return "#app" in device_path.casefold()


class StudioDisplays:
    def __init__(self) -> None:
        hid = ct.WinDLL("hid", use_last_error=True, winmode=0x800)
        self._get = bind(hid.HidD_GetFeature, ct.c_ubyte, w.HANDLE, ct.c_void_p, w.ULONG)
        self._set = bind(hid.HidD_SetFeature, ct.c_ubyte, w.HANDLE, ct.c_void_p, w.ULONG)

    def paths(self) -> list[str]:
        found = enumerate_hid_collections(APPLE, STUDIO_DISPLAY)
        return sorted(c.path for c in found if BRIGHTNESS_INTERFACE in c.path.casefold())

    def _send(self, path: str, operation, data: bytes) -> bytes:
        buffer = ct.create_string_buffer(data, REPORT.size)
        with Win32HidDevice.open(path) as device:
            if not operation(device.handle, buffer, REPORT.size):
                raise format_win32_error("Studio Display")
        return buffer.raw

    def read(self, path: str) -> int:
        return from_report(self._send(path, self._get, to_report(0)))

    def write(self, path: str, percent: int) -> None:
        self._send(path, self._set, to_report(percent))
