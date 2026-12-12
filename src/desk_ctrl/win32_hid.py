"""SetupAPI enumeration and cancellable HID I/O."""

import ctypes as ct
from ctypes import wintypes as w
from dataclasses import dataclass
from functools import lru_cache

from .win32_common import Guid, bind, format_win32_error


INFINITE = 0xFFFFFFFF
INVALID_HANDLE = ct.c_void_p(-1).value
DIGCF_PRESENT = 2
DIGCF_ALLCLASSES = 4
DIGCF_DEVICEINTERFACE = 16
ERROR_NO_MORE_ITEMS = 259
ERROR_INSUFFICIENT_BUFFER = 122
WAIT_TIMEOUT = 258
ERROR_IO_PENDING = 997


class HIDD_ATTRIBUTES(ct.Structure):
    _fields_ = [("Size", ct.c_uint32), ("VendorID", ct.c_uint16),
                ("ProductID", ct.c_uint16), ("VersionNumber", ct.c_uint16)]


class HIDP_CAPS(ct.Structure):
    _fields_ = [(name, ct.c_uint16) for name in (
        "Usage", "UsagePage", "InputReportByteLength", "OutputReportByteLength",
        "FeatureReportByteLength",
    )] + [("Reserved", ct.c_uint16 * 17)] + [(name, ct.c_uint16) for name in (
        "NumberLinkCollectionNodes", "NumberInputButtonCaps", "NumberInputValueCaps",
        "NumberInputDataIndices", "NumberOutputButtonCaps", "NumberOutputValueCaps",
        "NumberOutputDataIndices", "NumberFeatureButtonCaps", "NumberFeatureValueCaps",
        "NumberFeatureDataIndices",
    )]


class OVERLAPPED(ct.Structure):
    _fields_ = [("Internal", ct.c_size_t), ("InternalHigh", ct.c_size_t),
                ("Offset", ct.c_uint32), ("OffsetHigh", ct.c_uint32), ("hEvent", w.HANDLE)]


class SP_DEVICE_INTERFACE_DATA(ct.Structure):
    _fields_ = [("cbSize", w.DWORD), ("InterfaceClassGuid", Guid),
                ("Flags", w.DWORD), ("Reserved", ct.c_size_t)]


@dataclass(frozen=True)
class HidCollection:
    path: str
    vid: int
    pid: int
    version: int
    usage_page: int
    usage: int
    input_len: int
    output_len: int
    feature_len: int
    product: str


@lru_cache
def setup_api():
    s = ct.WinDLL("setupapi", use_last_error=True)
    bind(s.SetupDiGetClassDevsW, w.HANDLE, ct.POINTER(Guid), w.LPCWSTR, w.HWND, w.DWORD)
    bind(s.SetupDiDestroyDeviceInfoList, w.BOOL, w.HANDLE)
    return s


@lru_cache
def _hid_api():
    h = ct.WinDLL("hid", use_last_error=True)
    bind(h.HidD_GetHidGuid, None, ct.POINTER(Guid))
    bind(h.HidD_GetAttributes, ct.c_ubyte, w.HANDLE, ct.POINTER(HIDD_ATTRIBUTES))
    bind(h.HidD_GetPreparsedData, ct.c_ubyte, w.HANDLE, ct.POINTER(ct.c_void_p))
    bind(h.HidD_FreePreparsedData, ct.c_ubyte, ct.c_void_p)
    bind(h.HidP_GetCaps, ct.c_long, ct.c_void_p, ct.POINTER(HIDP_CAPS))
    bind(h.HidD_GetProductString, ct.c_ubyte, w.HANDLE, ct.c_void_p, w.ULONG)
    bind(h.HidD_FlushQueue, ct.c_ubyte, w.HANDLE)
    return h


@lru_cache
def _kernel():
    k = ct.WinDLL("kernel32", use_last_error=True)
    bind(k.CreateFileW, w.HANDLE, w.LPCWSTR, w.DWORD, w.DWORD, ct.c_void_p,
         w.DWORD, w.DWORD, w.HANDLE)
    bind(k.CreateEventW, w.HANDLE, ct.c_void_p, w.BOOL, w.BOOL, w.LPCWSTR)
    bind(k.SetEvent, w.BOOL, w.HANDLE)
    bind(k.CloseHandle, w.BOOL, w.HANDLE)
    io_args = (w.HANDLE, ct.c_void_p, w.DWORD, ct.POINTER(w.DWORD), ct.POINTER(OVERLAPPED))
    bind(k.ReadFile, w.BOOL, *io_args)
    bind(k.WriteFile, w.BOOL, *io_args)
    bind(k.WaitForSingleObject, w.DWORD, w.HANDLE, w.DWORD)
    bind(k.WaitForMultipleObjects, w.DWORD, w.DWORD, ct.POINTER(w.HANDLE), w.BOOL, w.DWORD)
    bind(k.CancelIoEx, w.BOOL, w.HANDLE, ct.POINTER(OVERLAPPED))
    bind(k.GetOverlappedResult, w.BOOL, w.HANDLE, ct.POINTER(OVERLAPPED), ct.POINTER(w.DWORD), w.BOOL)
    return k


def _open_handle(path, access, flags):
    handle = _kernel().CreateFileW(path, access, 3, None, 3, flags, None)
    if handle == INVALID_HANDLE:
        raise format_win32_error("CreateFileW")
    return handle


def create_manual_event():
    event = _kernel().CreateEventW(None, True, False, None)
    if not event:
        raise format_win32_error("CreateEventW")
    return event


def set_event(handle):
    if not _kernel().SetEvent(handle):
        raise format_win32_error("SetEvent")


def close_handle(handle):
    _kernel().CloseHandle(handle)


def _collection(path, vid, pid, hid):
    try:
        handle = _open_handle(path, 0, 0x80)
    except OSError:
        return None
    try:
        attrs = HIDD_ATTRIBUTES(Size=ct.sizeof(HIDD_ATTRIBUTES))
        if not hid.HidD_GetAttributes(handle, ct.byref(attrs)):
            return None
        if (vid is not None and attrs.VendorID != vid) or (pid is not None and attrs.ProductID != pid):
            return None
        preparsed = ct.c_void_p()
        if not hid.HidD_GetPreparsedData(handle, ct.byref(preparsed)):
            return None
        try:
            caps = HIDP_CAPS()
            if hid.HidP_GetCaps(preparsed, ct.byref(caps)) != 0x00110000:
                return None
        finally:
            hid.HidD_FreePreparsedData(preparsed)
        product = ct.create_unicode_buffer(128)
        name = product.value if hid.HidD_GetProductString(handle, product, ct.sizeof(product)) else ""
        return HidCollection(path, attrs.VendorID, attrs.ProductID, attrs.VersionNumber,
                             caps.UsagePage, caps.Usage, caps.InputReportByteLength,
                             caps.OutputReportByteLength, caps.FeatureReportByteLength, name)
    finally:
        close_handle(handle)


def enumerate_hid_collections(vid: int | None = None, pid: int | None = None) -> list[HidCollection]:
    hid, setup = _hid_api(), setup_api()
    interface = ct.POINTER(SP_DEVICE_INTERFACE_DATA)
    enum = bind(setup.SetupDiEnumDeviceInterfaces, w.BOOL, w.HANDLE, ct.c_void_p,
                ct.POINTER(Guid), w.DWORD, interface)
    detail = bind(setup.SetupDiGetDeviceInterfaceDetailW, w.BOOL, w.HANDLE, interface,
                  ct.c_void_p, w.DWORD, ct.POINTER(w.DWORD), ct.c_void_p)
    guid = Guid()
    hid.HidD_GetHidGuid(ct.byref(guid))
    devices = setup.SetupDiGetClassDevsW(ct.byref(guid), None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE)
    if devices == INVALID_HANDLE:
        raise format_win32_error("SetupDiGetClassDevsW")
    collections = []
    try:
        index = 0
        while True:
            entry = SP_DEVICE_INTERFACE_DATA(cbSize=ct.sizeof(SP_DEVICE_INTERFACE_DATA))
            if not enum(devices, None, ct.byref(guid), index, ct.byref(entry)):
                if ct.get_last_error() == ERROR_NO_MORE_ITEMS:
                    return collections
                raise format_win32_error("SetupDiEnumDeviceInterfaces")
            index += 1
            size = w.DWORD()
            detail(devices, ct.byref(entry), None, 0, ct.byref(size), None)
            if not size.value:
                continue
            buffer = ct.create_string_buffer(size.value)
            w.DWORD.from_buffer(buffer).value = 8 if ct.sizeof(ct.c_void_p) == 8 else 6
            if detail(devices, ct.byref(entry), buffer, size, None, None):
                path = ct.wstring_at(ct.addressof(buffer) + ct.sizeof(w.DWORD))
                collection = _collection(path, vid, pid, hid)
                if collection is not None:
                    collections.append(collection)
    finally:
        setup.SetupDiDestroyDeviceInfoList(devices)


class Win32HidDevice:
    def __init__(self, handle):
        self.handle = handle

    @classmethod
    def open(cls, path, write=True):
        access = 0xC0000000 if write else 0x80000000
        return cls(_open_handle(path, access, 0x40000080))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        close_handle(self.handle)
        self.handle = None

    def flush(self):
        if not _hid_api().HidD_FlushQueue(self.handle):
            raise format_win32_error("HidD_FlushQueue")

    def _transfer(self, operation, buffer, length, timeout_ms, stop_event=None):
        kernel = _kernel()
        event = create_manual_event()
        ov = OVERLAPPED(hEvent=event)
        count = w.DWORD()
        try:
            if operation(self.handle, buffer, length, ct.byref(count), ct.byref(ov)):
                return count.value
            if ct.get_last_error() != ERROR_IO_PENDING:
                raise format_win32_error(operation.__name__)
            if stop_event is None:
                result = kernel.WaitForSingleObject(event, timeout_ms)
            else:
                handles = (w.HANDLE * 2)(event, stop_event)
                result = kernel.WaitForMultipleObjects(2, handles, False, timeout_ms)
            if result != 0:
                error = None if result in (1, WAIT_TIMEOUT) else format_win32_error("Wait HID")
                kernel.CancelIoEx(self.handle, ct.byref(ov))
                kernel.GetOverlappedResult(self.handle, ct.byref(ov), ct.byref(count), True)
                if error is not None:
                    raise error
                return None
            if not kernel.GetOverlappedResult(self.handle, ct.byref(ov), ct.byref(count), False):
                raise format_win32_error("GetOverlappedResult")
            return count.value
        finally:
            close_handle(event)

    def write(self, data: bytes, timeout_ms: int = 1000) -> int:
        count = self._transfer(_kernel().WriteFile, ct.create_string_buffer(data), len(data), timeout_ms)
        if count is None:
            raise TimeoutError("Tempo limite de escrita HID")
        return count

    def read(self, length: int, timeout_ms: int = 1000, stop_event=None) -> bytes | None:
        buffer = ct.create_string_buffer(length)
        count = self._transfer(_kernel().ReadFile, buffer, length, timeout_ms, stop_event)
        return None if count is None else buffer.raw[:count]
