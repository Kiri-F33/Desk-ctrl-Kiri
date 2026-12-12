"""Bateria de teclados e mouses ligados por dongle 2.4 GHz (HID, via hid.dll)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import hashlib
import re
import sys
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass, replace
from typing import Protocol

from desk_ctrl.battery import KIND_KEYBOARD, KIND_MOUSE, Device

VIA_DONGLE = "2.4 GHz"

SONIX = "sonix"
XENTA = "xenta"

SONIX_USAGE_PAGE = 0xFF60
SONIX_USAGE = 0x61
XENTA_FRAME_LEN = 5
XENTA_BATTERY_EVENT = 0x40
XENTA_STATE_CHARGING = 3

SONIX_READ_TIMEOUT_MS = 1000
SONIX_READ_ATTEMPTS = 5
XENTA_READ_TIMEOUT_MS = 3000
# Tetos por dongle: eventos do mouse não contam como tentativa, mas nunca prendem a leitura.
XENTA_TOTAL_TIMEOUT_MS = 9000
XENTA_MAX_FRAMES = 2000


@dataclass(frozen=True)
class KnownDongle:
    vid: int
    pid: int
    protocol: str
    name: str
    kind: str = ""


# Chaves no mesmo formato do app original, para o histórico continuar compatível.
KNOWN_DONGLES = (
    KnownDongle(0x05AC, 0x024F, SONIX, "AJAZZ AK820 MAX", KIND_KEYBOARD),
    KnownDongle(0x1D57, 0xFA60, XENTA, "Attack Shark X11", KIND_MOUSE),
)


@dataclass(frozen=True)
class HidCollection:
    path: str
    vid: int
    pid: int
    usage_page: int
    usage: int
    input_len: int
    output_len: int
    instance: str = ""  # identidade bruta do dongle (vazia = sem identidade)


class HidHandle(Protocol):
    def write(self, data: bytes) -> bool: ...
    def read(self, size: int, timeout_ms: int) -> bytes | None: ...
    def close(self) -> None: ...


class HidBackend(Protocol):
    def collections(self) -> list[HidCollection]: ...
    def open(self, path: str) -> HidHandle | None: ...


def device_key(dongle: KnownDongle) -> str:
    if dongle.protocol == SONIX:
        return f"sonix:{dongle.vid:04X}:{dongle.pid:04X}"
    return f"{dongle.protocol}:{dongle.pid:04X}"


def dongle_device_id(dongle: KnownDongle, instance: str) -> str:
    """ID do dongle. Com identidade, acrescenta `@` e hash curto dela (sem caixa)."""
    if not instance:
        return device_key(dongle)
    digest = hashlib.sha1(instance.upper().encode()).hexdigest()[:8].upper()
    return f"{device_key(dongle)}@{digest}"


_HID_PATH = re.compile(r"^\\\\[?.]\\hid#([^#]+)#([^#]+)#\{[0-9a-f-]+\}(?:\\.*)?$", re.IGNORECASE)
# O nó do dongle inteiro: o de uma interface tem `&MI_nn` antes da barra e não casa.
_USB_DEVICE = re.compile(r"^USB\\VID_[0-9A-F]{4}&PID_[0-9A-F]{4}\\", re.IGNORECASE)
_MAX_PARENT_LEVELS = 10


def hid_instance_id(path: str) -> str:
    """Caminho HID (`\\\\?\\hid#...#...#{guid}`) -> instância `HID\\...\\...` em maiúsculas."""
    match = _HID_PATH.match(path)
    if match is None:
        return ""
    return f"HID\\{match.group(1)}\\{match.group(2)}".upper()


def usb_parent_identity(instance_id: str, parent_of: Callable[[str], str | None]) -> str:
    """Sobe pelos pais até o dispositivo USB do dongle (`USB\\VID_..&PID_..\\...`, sem `&MI_`)."""
    current = instance_id
    for _ in range(_MAX_PARENT_LEVELS):
        parent = parent_of(current)
        if not parent:
            return ""
        if _USB_DEVICE.match(parent):
            return parent
        current = parent
    return ""


def choose_identities(ports: dict[str, str], serials: dict[str, str]) -> dict[str, str]:
    """Identidade final de cada dongle, indexada pela identidade de porta (maiúsculas).

    `ports` e `serials` usam a mesma chave (uma coleção): `ports[c]` é a porta do dongle da coleção
    e `serials[c]` o serial lido nela. O serial só vale se não vazio e diferente do de todos os
    outros dongles; senão vale a porta.
    """
    port_serial: dict[str, str] = {}
    for key, port in ports.items():
        port_serial.setdefault(port, "")
        serial = serials.get(key, "").strip().upper()
        if serial and not port_serial[port]:
            port_serial[port] = serial
    result: dict[str, str] = {}
    for port, serial in port_serial.items():
        others = {s for p, s in port_serial.items() if p != port}
        result[port.upper()] = serial if serial and serial not in others else port.upper()
    return result


def build_sonix_query(length: int = 33) -> bytes:
    """Pedido de bateria Sonix: report ID 0, comando `20 01`, último byte = soma dos anteriores."""
    report = bytearray(length)
    report[1], report[2] = 0x20, 0x01
    report[-1] = sum(report[1:-1]) & 0xFF
    return bytes(report)


def parse_sonix_reply(data: bytes) -> int | None:
    """Resposta `00 20 01 00 NN`: NN é a bateria. Zero é tratado como leitura inválida."""
    if len(data) < 5 or data[1] != 0x20 or data[2] != 0x01 or data[3] != 0x00:
        return None
    level = data[4]
    return level if 1 <= level <= 100 else None


def parse_xenta_status(data: bytes) -> tuple[int, bool] | None:
    """(bateria, carregando) do quadro `03 55 TT EE NN`; None se não for uma leitura válida.

    Só TT = 0x40 é status de bateria; os outros tipos são eventos do mouse. EE = 3 é carregando:
    o app oficial não usa NN nesse estado, então NN = 0 é descartado (evita um 0% falso) e só
    1 a 100 vale. Nos demais estados NN vai de 0 a 100; o significado de EE = 2 é desconhecido.
    """
    if len(data) < XENTA_FRAME_LEN or data[:3] != bytes([0x03, 0x55, XENTA_BATTERY_EVENT]):
        return None
    charging = data[3] == XENTA_STATE_CHARGING
    level = data[4]
    if level > 100 or (charging and level == 0):
        return None
    return level, charging


def _find_collection(
    collections: list[HidCollection], dongle: KnownDongle, match: Callable[[HidCollection], bool]
) -> HidCollection | None:
    for col in collections:
        if col.vid == dongle.vid and col.pid == dongle.pid and match(col):
            return col
    return None


def _is_sonix_channel(col: HidCollection) -> bool:
    return col.usage_page == SONIX_USAGE_PAGE and col.usage == SONIX_USAGE and col.output_len == 33


def _is_xenta_channel(col: HidCollection) -> bool:
    return col.input_len == XENTA_FRAME_LEN


def _read_sonix(handle: HidHandle, col: HidCollection) -> int | None:
    if not handle.write(build_sonix_query(col.output_len)):
        return None
    for _ in range(SONIX_READ_ATTEMPTS):
        data = handle.read(col.input_len, SONIX_READ_TIMEOUT_MS)
        if data is None:
            return None
        level = parse_sonix_reply(data)
        if level is not None:
            return level
    return None


def _read_xenta(
    handle: HidHandle, col: HidCollection, clock: Callable[[], float] = time.monotonic
) -> tuple[int, bool] | None:
    """Espera um status de bateria, pulando outros eventos. Silêncio de uma leitura = mudo."""
    deadline = clock() + XENTA_TOTAL_TIMEOUT_MS / 1000
    for _ in range(XENTA_MAX_FRAMES):
        remaining_ms = int((deadline - clock()) * 1000)
        if remaining_ms <= 0:
            return None
        data = handle.read(col.input_len, min(XENTA_READ_TIMEOUT_MS, remaining_ms))
        if data is None:
            return None
        status = parse_xenta_status(data)
        if status is not None:
            return status
    return None


def _read_channel[T](
    backend: HidBackend,
    col: HidCollection,
    reader: Callable[[HidHandle, HidCollection], T | None],
) -> T | None:
    handle = backend.open(col.path)
    if handle is None:
        return None
    try:
        return reader(handle, col)
    finally:
        handle.close()


def _xenta_groups(
    collections: list[HidCollection], dongle: KnownDongle
) -> list[tuple[str, HidCollection]]:
    """Canal Xenta de cada grupo do dongle. Sem identidade nenhuma, vale o grupo legado ""."""
    mine = [c for c in collections if c.vid == dongle.vid and c.pid == dongle.pid]
    identities = sorted({c.instance for c in mine if c.instance}) or [""]
    groups: list[tuple[str, HidCollection]] = []
    for instance in identities:
        channel = next((c for c in mine if c.instance == instance and _is_xenta_channel(c)), None)
        if channel is not None:
            groups.append((instance, channel))
    return groups


def _read_sonix_dongle(
    backend: HidBackend, collections: list[HidCollection], dongle: KnownDongle
) -> list[Device]:
    col = _find_collection(collections, dongle, _is_sonix_channel)
    if col is None:
        return []
    try:
        level = _read_channel(backend, col, _read_sonix)
    except OSError:
        return []
    if level is None:
        return []
    return [
        Device(
            id=device_key(dongle), name=dongle.name, level=level, via=VIA_DONGLE, kind=dongle.kind
        )
    ]


def _read_xenta_dongle(
    backend: HidBackend, collections: list[HidCollection], dongle: KnownDongle
) -> list[Device]:
    """Um Device por grupo X11 que responde. Número pela ordem dos IDs, contando os mudos."""
    groups = sorted(
        (
            (dongle_device_id(dongle, instance), col)
            for instance, col in _xenta_groups(collections, dongle)
        ),
        key=lambda group: group[0],
    )
    devices: list[Device] = []
    for number, (device_id, col) in enumerate(groups, start=1):
        try:
            status = _read_channel(backend, col, _read_xenta)
        except OSError:
            continue
        if status is None:
            continue
        level, charging = status
        name = dongle.name if number == 1 else f"{dongle.name} ({number})"
        devices.append(
            Device(
                id=device_id,
                name=name,
                level=level,
                charging=charging,
                via=VIA_DONGLE,
                kind=dongle.kind,
            )
        )
    return devices


def read_hid_devices(
    backend: HidBackend | None = None, protocols: Collection[str] | None = None
) -> list[Device]:
    """Lê os dongles conhecidos. Dongle ausente, ocupado ou dormindo fica de fora.

    `protocols` limita a leitura a certos dongles (`{SONIX}`); `None` lê todos. O app unificado
    pede só o Sonix: o receptor do X11 (1D57:FA60) é lido pelo `battery_xenta`, e abrir o mesmo
    canal duas vezes disputa o hardware.
    """
    if backend is None:
        if sys.platform != "win32":
            return []
        backend = WinHidBackend()
    try:
        collections = backend.collections()
    except OSError:
        return []
    devices: list[Device] = []
    for dongle in KNOWN_DONGLES:
        if protocols is not None and dongle.protocol not in protocols:
            continue
        if dongle.protocol == SONIX:
            devices.extend(_read_sonix_dongle(backend, collections, dongle))
        else:
            devices.extend(_read_xenta_dongle(backend, collections, dongle))
    return devices


# --- Acesso ao Windows (hid.dll / setupapi), sem cobertura de teste ---------------------------

_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_FILE_SHARE_READ_WRITE = 0x1 | 0x2
_OPEN_EXISTING = 3
_FILE_FLAG_OVERLAPPED = 0x40000000
_DIGCF_PRESENT_INTERFACE = 0x2 | 0x10
_ERROR_IO_PENDING = 997
_WAIT_OBJECT_0 = 0
_INVALID_HANDLE = wt.HANDLE(-1).value


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wt.DWORD),
        ("Data2", wt.WORD),
        ("Data3", wt.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _InterfaceData(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("InterfaceClassGuid", _GUID),
        ("Flags", wt.DWORD),
        ("Reserved", ctypes.c_void_p),
    ]


class _Attributes(ctypes.Structure):
    _fields_ = [
        ("Size", wt.ULONG),
        ("VendorID", wt.USHORT),
        ("ProductID", wt.USHORT),
        ("VersionNumber", wt.USHORT),
    ]


class _Caps(ctypes.Structure):
    _fields_ = [
        ("Usage", wt.USHORT),
        ("UsagePage", wt.USHORT),
        ("InputReportByteLength", wt.USHORT),
        ("OutputReportByteLength", wt.USHORT),
        ("FeatureReportByteLength", wt.USHORT),
        ("Reserved", wt.USHORT * 17),
        ("Counts", wt.USHORT * 10),
    ]


class _Overlapped(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_void_p),
        ("InternalHigh", ctypes.c_void_p),
        ("Offset", wt.DWORD),
        ("OffsetHigh", wt.DWORD),
        ("hEvent", wt.HANDLE),
    ]


class _WinHidHandle:
    def __init__(self, k32: ctypes.WinDLL, handle: int) -> None:
        self._k32 = k32
        self._handle = handle

    def _io(self, func: Callable[..., int], buf: ctypes.Array, timeout_ms: int) -> int | None:
        k32 = self._k32
        ov = _Overlapped(hEvent=k32.CreateEventW(None, True, False, None))
        done = wt.DWORD()
        try:
            ok = func(self._handle, buf, len(buf), None, ctypes.byref(ov))
            if not ok and ctypes.get_last_error() != _ERROR_IO_PENDING:
                return None
            if k32.WaitForSingleObject(ov.hEvent, timeout_ms) != _WAIT_OBJECT_0:
                k32.CancelIo(self._handle)
                k32.GetOverlappedResult(self._handle, ctypes.byref(ov), ctypes.byref(done), True)
                return None
            if not k32.GetOverlappedResult(
                self._handle, ctypes.byref(ov), ctypes.byref(done), False
            ):
                return None
            return done.value
        finally:
            k32.CloseHandle(ov.hEvent)

    def write(self, data: bytes) -> bool:
        buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
        return self._io(self._k32.WriteFile, buf, 1000) == len(data)

    def read(self, size: int, timeout_ms: int) -> bytes | None:
        buf = (ctypes.c_ubyte * size)()
        count = self._io(self._k32.ReadFile, buf, timeout_ms)
        return bytes(buf)[:count] if count else None

    def close(self) -> None:
        self._k32.CloseHandle(self._handle)


class WinHidBackend:
    """Enumera coleções HID e abre os dispositivos pelo `hid.dll` do Windows."""

    def __init__(self) -> None:
        self._setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
        self._hid = ctypes.WinDLL("hid", use_last_error=True)
        self._k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._cfgmgr = ctypes.WinDLL("cfgmgr32", use_last_error=True)
        self._declare()

    def _declare(self) -> None:
        sa, hid, k32 = self._setupapi, self._hid, self._k32
        sa.SetupDiGetClassDevsW.restype = wt.HANDLE
        sa.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(_GUID), wt.LPCWSTR, wt.HWND, wt.DWORD]
        sa.SetupDiEnumDeviceInterfaces.argtypes = [
            wt.HANDLE,
            ctypes.c_void_p,
            ctypes.POINTER(_GUID),
            wt.DWORD,
            ctypes.POINTER(_InterfaceData),
        ]
        sa.SetupDiGetDeviceInterfaceDetailW.argtypes = [
            wt.HANDLE,
            ctypes.POINTER(_InterfaceData),
            ctypes.c_void_p,
            wt.DWORD,
            ctypes.POINTER(wt.DWORD),
            ctypes.c_void_p,
        ]
        sa.SetupDiDestroyDeviceInfoList.argtypes = [wt.HANDLE]
        k32.CreateFileW.restype = wt.HANDLE
        k32.CreateFileW.argtypes = [
            wt.LPCWSTR,
            wt.DWORD,
            wt.DWORD,
            ctypes.c_void_p,
            wt.DWORD,
            wt.DWORD,
            wt.HANDLE,
        ]
        k32.CloseHandle.argtypes = [wt.HANDLE]
        k32.CreateEventW.restype = wt.HANDLE
        k32.CreateEventW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
        for name in ("ReadFile", "WriteFile"):
            getattr(k32, name).argtypes = [
                wt.HANDLE,
                ctypes.c_void_p,
                wt.DWORD,
                ctypes.POINTER(wt.DWORD),
                ctypes.POINTER(_Overlapped),
            ]
        k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
        k32.WaitForSingleObject.restype = wt.DWORD
        k32.GetOverlappedResult.argtypes = [
            wt.HANDLE,
            ctypes.POINTER(_Overlapped),
            ctypes.POINTER(wt.DWORD),
            wt.BOOL,
        ]
        k32.CancelIo.argtypes = [wt.HANDLE]
        hid.HidD_GetHidGuid.argtypes = [ctypes.POINTER(_GUID)]
        hid.HidD_GetAttributes.argtypes = [wt.HANDLE, ctypes.POINTER(_Attributes)]
        hid.HidD_GetPreparsedData.argtypes = [wt.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
        hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
        hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Caps)]
        for name in (
            "HidD_GetSerialNumberString",
            "HidD_GetProductString",
            "HidD_GetManufacturerString",
        ):
            getattr(hid, name).argtypes = [wt.HANDLE, ctypes.c_void_p, wt.ULONG]
        hid.HidD_GetFeature.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.ULONG]
        cfg = self._cfgmgr
        cfg.CM_Locate_DevNodeW.argtypes = [ctypes.POINTER(wt.DWORD), wt.LPCWSTR, wt.ULONG]
        cfg.CM_Get_Parent.argtypes = [ctypes.POINTER(wt.DWORD), wt.DWORD, wt.ULONG]
        cfg.CM_Get_Device_IDW.argtypes = [wt.DWORD, ctypes.c_void_p, wt.ULONG, wt.ULONG]

    def _paths(self) -> list[str]:
        sa = self._setupapi
        guid = _GUID()
        self._hid.HidD_GetHidGuid(ctypes.byref(guid))
        info = sa.SetupDiGetClassDevsW(ctypes.byref(guid), None, None, _DIGCF_PRESENT_INTERFACE)
        if info == _INVALID_HANDLE:
            return []
        paths: list[str] = []
        try:
            index = 0
            while True:
                data = _InterfaceData(cbSize=ctypes.sizeof(_InterfaceData))
                if not sa.SetupDiEnumDeviceInterfaces(
                    info, None, ctypes.byref(guid), index, ctypes.byref(data)
                ):
                    break
                index += 1
                need = wt.DWORD()
                sa.SetupDiGetDeviceInterfaceDetailW(
                    info, ctypes.byref(data), None, 0, ctypes.byref(need), None
                )
                if need.value == 0:
                    continue
                buf = ctypes.create_string_buffer(need.value)
                # cbSize do SP_DEVICE_INTERFACE_DETAIL_DATA_W: 8 em 64 bits, 6 em 32 bits.
                ctypes.cast(buf, ctypes.POINTER(wt.DWORD))[0] = (
                    8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
                )
                if sa.SetupDiGetDeviceInterfaceDetailW(
                    info, ctypes.byref(data), buf, need, None, None
                ):
                    paths.append(ctypes.wstring_at(ctypes.addressof(buf) + 4))
        finally:
            sa.SetupDiDestroyDeviceInfoList(info)
        return paths

    def _describe(self, path: str) -> HidCollection | None:
        k32, hid = self._k32, self._hid
        handle = k32.CreateFileW(path, 0, _FILE_SHARE_READ_WRITE, None, _OPEN_EXISTING, 0, None)
        if handle == _INVALID_HANDLE:
            return None
        try:
            attrs = _Attributes(Size=ctypes.sizeof(_Attributes))
            if not hid.HidD_GetAttributes(handle, ctypes.byref(attrs)):
                return None
            caps = _Caps()
            preparsed = ctypes.c_void_p()
            if hid.HidD_GetPreparsedData(handle, ctypes.byref(preparsed)):
                hid.HidP_GetCaps(preparsed, ctypes.byref(caps))
                hid.HidD_FreePreparsedData(preparsed)
            return HidCollection(
                path,
                attrs.VendorID,
                attrs.ProductID,
                caps.UsagePage,
                caps.Usage,
                caps.InputReportByteLength,
                caps.OutputReportByteLength,
            )
        finally:
            k32.CloseHandle(handle)

    def _read_string(self, path: str, which: str) -> str:
        """`which`: "serial", "product" ou "manufacturer". Devolve "" se falhar."""
        func = {
            "serial": self._hid.HidD_GetSerialNumberString,
            "product": self._hid.HidD_GetProductString,
            "manufacturer": self._hid.HidD_GetManufacturerString,
        }[which]
        handle = self._k32.CreateFileW(
            path, 0, _FILE_SHARE_READ_WRITE, None, _OPEN_EXISTING, 0, None
        )
        if handle == _INVALID_HANDLE:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(127)
            if not func(handle, buf, ctypes.sizeof(buf)):
                return ""
            return buf.value.strip()
        finally:
            self._k32.CloseHandle(handle)

    def read_string(self, path: str, which: str) -> str:
        return self._read_string(path, which)

    def feature_length(self, path: str) -> int:
        """FeatureReportByteLength da coleção (0 se não tiver ou falhar)."""
        handle = self._k32.CreateFileW(
            path, 0, _FILE_SHARE_READ_WRITE, None, _OPEN_EXISTING, 0, None
        )
        if handle == _INVALID_HANDLE:
            return 0
        try:
            caps = _Caps()
            preparsed = ctypes.c_void_p()
            if not self._hid.HidD_GetPreparsedData(handle, ctypes.byref(preparsed)):
                return 0
            self._hid.HidP_GetCaps(preparsed, ctypes.byref(caps))
            self._hid.HidD_FreePreparsedData(preparsed)
            return caps.FeatureReportByteLength
        finally:
            self._k32.CloseHandle(handle)

    def read_feature(self, path: str, length: int) -> bytes | None:
        """HidD_GetFeature (só leitura) com report ID 0. None se falhar."""
        handle = self._k32.CreateFileW(
            path, 0, _FILE_SHARE_READ_WRITE, None, _OPEN_EXISTING, 0, None
        )
        if handle == _INVALID_HANDLE:
            return None
        try:
            buf = (ctypes.c_ubyte * length)()
            if not self._hid.HidD_GetFeature(handle, buf, length):
                return None
            return bytes(buf)
        finally:
            self._k32.CloseHandle(handle)

    def _parent_of(self, instance_id: str) -> str | None:
        cfg = self._cfgmgr
        node = wt.DWORD()
        if cfg.CM_Locate_DevNodeW(ctypes.byref(node), instance_id, 0) != 0:
            return None
        parent = wt.DWORD()
        if cfg.CM_Get_Parent(ctypes.byref(parent), node, 0) != 0:
            return None
        buf = ctypes.create_unicode_buffer(512)
        if cfg.CM_Get_Device_IDW(parent, buf, len(buf), 0) != 0:
            return None
        return buf.value

    def port_identity(self, path: str) -> str:
        """Instância USB do dongle (porta física) de uma coleção; "" se não achar."""
        instance = hid_instance_id(path)
        if not instance:
            return ""
        try:
            return usb_parent_identity(instance, self._parent_of)
        except OSError:
            return ""

    def collections(self) -> list[HidCollection]:
        known = {(d.vid, d.pid) for d in KNOWN_DONGLES}
        found: list[HidCollection] = []
        for path in self._paths():
            col = self._describe(path)
            if col is not None and (col.vid, col.pid) in known:
                found.append(col)
        ports = {c.path: self.port_identity(c.path) for c in found}
        serials = {c.path: self._read_string(c.path, "serial") for c in found if ports[c.path]}
        final = choose_identities({k: v for k, v in ports.items() if v}, serials)
        return [replace(c, instance=final.get(ports[c.path].upper(), "")) for c in found]

    def open(self, path: str) -> HidHandle | None:
        handle = self._k32.CreateFileW(
            path,
            _GENERIC_READ | _GENERIC_WRITE,
            _FILE_SHARE_READ_WRITE,
            None,
            _OPEN_EXISTING,
            _FILE_FLAG_OVERLAPPED,
            None,
        )
        if handle == _INVALID_HANDLE:
            return None
        return _WinHidHandle(self._k32, handle)
