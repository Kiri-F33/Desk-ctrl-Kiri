"""Active display discovery and short-lived DDC/CI transactions."""

from contextlib import contextmanager, ExitStack
import ctypes as ct
from ctypes import wintypes as w
from dataclasses import dataclass, field
import time

from .win32_common import bind, format_win32_error

BRIGHTNESS_PRESETS = (20, 40, 60, 80, 100)
BRIGHTNESS_STEP = 10
DDC_RETRY_DELAY_S = 0.1
VIRTUAL_ADAPTER_KEYWORDS = (
    "parsec", "sudomaker", "virtual display", "virtual monitor", "indirect display",
)
U32 = ct.c_uint32
P = ct.POINTER
QDC_ONLY_ACTIVE_PATHS = 2
VCP_BRIGHTNESS = 0x10


class MONITORINFOEXW(ct.Structure):
    _fields_ = [("cbSize", w.DWORD), ("rcMonitor", w.RECT), ("rcWork", w.RECT),
                ("dwFlags", w.DWORD), ("szDevice", w.WCHAR * 32)]


class PHYSICAL_MONITOR(ct.Structure):
    _fields_ = [("hPhysicalMonitor", w.HANDLE), ("szPhysicalMonitorDescription", w.WCHAR * 128)]


class LUID(ct.Structure):
    _fields_ = [("LowPart", U32), ("HighPart", ct.c_int32)]


class DISPLAYCONFIG_RATIONAL(ct.Structure):
    _fields_ = [("Numerator", U32), ("Denominator", U32)]


class DISPLAYCONFIG_PATH_SOURCE_INFO(ct.Structure):
    _fields_ = [("adapterId", LUID), ("id", U32), ("modeInfoIdx", U32), ("statusFlags", U32)]


class DISPLAYCONFIG_PATH_TARGET_INFO(ct.Structure):
    _fields_ = [("adapterId", LUID), ("id", U32), ("modeInfoIdx", U32),
                ("outputTechnology", U32), ("rotation", U32), ("scaling", U32),
                ("refreshRate", DISPLAYCONFIG_RATIONAL), ("scanLineOrdering", U32),
                ("targetAvailable", w.BOOL), ("statusFlags", U32)]


class DISPLAYCONFIG_PATH_INFO(ct.Structure):
    _fields_ = [("sourceInfo", DISPLAYCONFIG_PATH_SOURCE_INFO),
                ("targetInfo", DISPLAYCONFIG_PATH_TARGET_INFO), ("flags", U32)]


class DISPLAYCONFIG_MODE_INFO(ct.Structure):
    # Only the aligned storage of the mode union is needed for QueryDisplayConfig.
    _fields_ = [("infoType", U32), ("id", U32), ("adapterId", LUID), ("mode", ct.c_uint64 * 6)]


class DISPLAYCONFIG_DEVICE_INFO_HEADER(ct.Structure):
    _fields_ = [("type", ct.c_int32), ("size", U32), ("adapterId", LUID), ("id", U32)]


class DISPLAYCONFIG_SOURCE_DEVICE_NAME(ct.Structure):
    _fields_ = [("header", DISPLAYCONFIG_DEVICE_INFO_HEADER), ("viewGdiDeviceName", w.WCHAR * 32)]


class DISPLAYCONFIG_TARGET_DEVICE_NAME(ct.Structure):
    _fields_ = [("header", DISPLAYCONFIG_DEVICE_INFO_HEADER), ("flags", U32),
                ("outputTechnology", U32), ("edidManufactureId", ct.c_uint16),
                ("edidProductCodeId", ct.c_uint16), ("connectorInstance", U32),
                ("monitorFriendlyDeviceName", w.WCHAR * 64), ("monitorDevicePath", w.WCHAR * 128)]


@dataclass(frozen=True)
class MonitorInfo:
    device_name: str
    friendly_name: str
    is_primary: bool
    brightness: int
    min_brightness: int
    max_brightness: int
    monitor_id: str = field(default="", compare=False)  # estável entre reinícios


def clamp_brightness(value: int) -> int:
    return max(0, min(100, value))


def step_brightness(current: int, delta: int) -> int:
    return clamp_brightness(current + delta)


def is_virtual_monitor(friendly_name: str, device_path: str = "", description: str = "") -> bool:
    text = " ".join((friendly_name, device_path, description)).casefold()
    return any(word in text for word in VIRTUAL_ADAPTER_KEYWORDS)


EnumProc = ct.WINFUNCTYPE(w.BOOL, w.HMONITOR, w.HDC, P(w.RECT), w.LPARAM)


class Win32DdcCiBackend:
    def __init__(self):
        user = ct.WinDLL("user32", use_last_error=True)
        dx = ct.WinDLL("dxva2", use_last_error=True)
        self.sizes = bind(user.GetDisplayConfigBufferSizes, w.LONG, U32, P(U32), P(U32))
        self.query = bind(user.QueryDisplayConfig, w.LONG, U32, P(U32), P(DISPLAYCONFIG_PATH_INFO),
                          P(U32), P(DISPLAYCONFIG_MODE_INFO), P(U32))
        self.device = bind(user.DisplayConfigGetDeviceInfo, w.LONG, P(DISPLAYCONFIG_DEVICE_INFO_HEADER))
        self.enum = bind(user.EnumDisplayMonitors, w.BOOL, w.HDC, P(w.RECT), EnumProc, w.LPARAM)
        self.info = bind(user.GetMonitorInfoW, w.BOOL, w.HMONITOR, P(MONITORINFOEXW))
        self.count = bind(dx.GetNumberOfPhysicalMonitorsFromHMONITOR, w.BOOL, w.HMONITOR, P(U32))
        self.open = bind(dx.GetPhysicalMonitorsFromHMONITOR, w.BOOL, w.HMONITOR, U32, P(PHYSICAL_MONITOR))
        self.destroy = bind(dx.DestroyPhysicalMonitors, w.BOOL, U32, P(PHYSICAL_MONITOR))
        self.get = bind(dx.GetMonitorBrightness, w.BOOL, w.HANDLE, P(U32), P(U32), P(U32))
        self.get_vcp = bind(dx.GetVCPFeatureAndVCPFeatureReply, w.BOOL, w.HANDLE, w.BYTE,
                            P(U32), P(U32), P(U32))
        self.set = bind(dx.SetMonitorBrightness, w.BOOL, w.HANDLE, U32)
        self.set_vcp = bind(dx.SetVCPFeature, w.BOOL, w.HANDLE, w.BYTE, U32)

    def _names(self):
        flags = QDC_ONLY_ACTIVE_PATHS
        n, m = U32(), U32()
        if self.sizes(flags, n, m):
            return {}
        paths = (DISPLAYCONFIG_PATH_INFO * n.value)()
        modes = (DISPLAYCONFIG_MODE_INFO * m.value)()
        if self.query(flags, n, paths, m, modes, None):
            return {}
        names = {}
        for path in paths[:n.value]:
            source = DISPLAYCONFIG_SOURCE_DEVICE_NAME()
            target = DISPLAYCONFIG_TARGET_DEVICE_NAME()
            for kind, request, endpoint in ((1, source, path.sourceInfo), (2, target, path.targetInfo)):
                request.header = DISPLAYCONFIG_DEVICE_INFO_HEADER(
                    kind, ct.sizeof(request), endpoint.adapterId, endpoint.id
                )
                if self.device(request.header):
                    break
            else:
                names[source.viewGdiDeviceName] = (target.monitorFriendlyDeviceName, target.monitorDevicePath)
        return names

    def displays(self):
        try:
            names = self._names()
        except OSError:
            names = {}
        handles = []

        @EnumProc
        def collect(handle, dc, rect, data):
            handles.append(handle)
            return True

        if not self.enum(None, None, collect, 0):
            raise format_win32_error("EnumDisplayMonitors")
        for handle in handles:
            info = MONITORINFOEXW(cbSize=ct.sizeof(MONITORINFOEXW))
            if self.info(handle, info):
                yield handle, info.szDevice, bool(info.dwFlags & 1), *names.get(info.szDevice, ("", ""))

    @contextmanager
    def physical(self, handle):
        count = U32()
        if not self.count(handle, count) or not count.value:
            raise format_win32_error("GetNumberOfPhysicalMonitorsFromHMONITOR")
        items = (PHYSICAL_MONITOR * count.value)()
        if not self.open(handle, count, items):
            raise format_win32_error("GetPhysicalMonitorsFromHMONITOR")
        try:
            yield items
        finally:
            self.destroy(count, items)

    def read(self, handle):
        low, value, high = U32(), U32(), U32()
        if not self.get(handle, low, value, high):
            low.value = 0
            if not self.get_vcp(handle, VCP_BRIGHTNESS, None, value, high):
                raise format_win32_error("GetVCPFeatureAndVCPFeatureReply")
        if high.value <= low.value:
            raise OSError("Faixa de brilho inválida")
        return low.value, value.value, high.value

    def write(self, handle, raw):
        if not self.set(handle, raw) and not self.set_vcp(handle, VCP_BRIGHTNESS, raw):
            raise format_win32_error("SetVCPFeature")


class MonitorManager:
    def __init__(self, backend=None, retry_delay: float = DDC_RETRY_DELAY_S, sleep=time.sleep):
        self.backend = backend or Win32DdcCiBackend()
        self.retry_delay = retry_delay
        self._sleep = sleep
        self._friendly_names: dict[str, str] = {}
        self._known_ddc_devices: set[str] = set()

    def _retry(self, operation, enabled):
        try:
            return operation()
        except OSError:
            if not enabled:
                raise
            self._sleep(self.retry_delay)
        return operation()

    def _brightness(self, device, physical, percent):
        low, raw, high = self.backend.read(physical)
        self._known_ddc_devices.add(device)
        if percent is None:
            value = clamp_brightness(round(100 * (raw - low) / (high - low)))
        else:
            value = clamp_brightness(percent)
            self.backend.write(physical, low + round(value * (high - low) / 100))
        return value, low, high

    def _visit(self, device_name=None, percent=None):
        result = []
        for handle, device, primary, name, path in self.backend.displays():
            if device_name is not None and device_name != device:
                continue
            if is_virtual_monitor(name, path):
                continue
            if name:
                self._friendly_names[device] = name
            retry_open = device == device_name or device in self._known_ddc_devices
            try:
                with ExitStack() as stack:
                    items = self._retry(
                        lambda: stack.enter_context(self.backend.physical(handle)), retry_open
                    )
                    for item in items:
                        description = item.szPhysicalMonitorDescription
                        if is_virtual_monitor(name, path, description):
                            continue
                        if name or description:
                            self._friendly_names[device] = name or description
                        retry_brightness = percent is not None or device in self._known_ddc_devices
                        physical = item.hPhysicalMonitor
                        try:
                            value, low, high = self._retry(
                                lambda: self._brightness(device, physical, percent), retry_brightness
                            )
                        except OSError:
                            continue
                        result.append(MonitorInfo(device, name or description or device,
                                                  primary, value, low, high, path or device))
            except OSError:
                continue
        return result

    def list_monitors(self):
        return sorted(self._visit(), key=lambda m: (not m.is_primary, m.friendly_name.casefold(), m.device_name))

    def set_monitor_brightness(self, device_name: str, percent: int) -> int:
        updated = self._visit(device_name, percent)
        if not updated:
            label = self._friendly_names.get(device_name) or device_name
            raise OSError(f"Monitor indisponível: {label}")
        return updated[0].brightness

    def set_all_brightness(self, percent: int) -> dict[str, int]:
        return {m.device_name: m.brightness for m in self._visit(percent=percent)}
