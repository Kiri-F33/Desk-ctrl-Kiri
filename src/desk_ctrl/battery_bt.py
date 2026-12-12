"""Read connected Bluetooth peripherals' battery properties from SetupAPI."""

import ctypes as ct
from ctypes import wintypes as w
from functools import lru_cache
import re
from uuid import UUID

from .battery_common import BatteryReading
from .win32_common import Guid, bind, format_win32_error
from .win32_hid import (DIGCF_ALLCLASSES, DIGCF_PRESENT, ERROR_INSUFFICIENT_BUFFER,
                        ERROR_NO_MORE_ITEMS, INVALID_HANDLE, setup_api)


class DEVPROPKEY(ct.Structure):
    _fields_ = [("fmtid", Guid), ("pid", ct.c_uint32)]


class SP_DEVINFO_DATA(ct.Structure):
    _fields_ = [("cbSize", w.DWORD), ("ClassGuid", Guid), ("DevInst", w.DWORD),
                ("Reserved", ct.c_size_t)]


def _key(guid, pid):
    return DEVPROPKEY(Guid.from_buffer_copy(UUID(guid).bytes_le), pid)


DEVPKEY_Device_IsConnected = _key("83DA6326-97A6-4088-9453-A1923F573B29", 15)
DEVPKEY_Device_ContainerId = _key("8C7ED206-3F8A-4827-B3AB-AE9E1FAEFC6C", 2)
DEVPKEY_Bluetooth_Battery = _key("104EA319-6EE2-4701-BD47-8DDBF425BBE5", 2)
DEVPKEY_Device_FriendlyName = _key("A45C254E-DF1C-4EFD-8020-67D146A850E0", 14)
DEVPKEY_NAME = _key("B725F130-47EF-101A-A5F1-02608C9EEBAC", 10)
DEVPROP_TYPE_BOOLEAN, DEVPROP_TYPE_BYTE, DEVPROP_TYPE_GUID, DEVPROP_TYPE_STRING = 17, 3, 13, 18


def _service(short_uuid):
    return f"{{0000{short_uuid}-0000-1000-8000-00805f9b34fb}}"


def extract_bt_mac(instance_id: str) -> str | None:
    match = re.search(r"(?:\\dev_|&)([0-9a-f]{12})(?:[_\\]|$)", instance_id, re.IGNORECASE)
    return match[1].casefold() if match else None


def is_bt_classic_parent(instance_id: str) -> bool:
    return instance_id.casefold().startswith("bthenum\\dev_")


def is_bt_le_device(instance_id: str) -> bool:
    return instance_id.casefold().startswith("bthle\\dev_")


def is_supported_bt_peripheral(instance_id: str) -> bool:
    instance_id = instance_id.casefold()
    return _service("111f") not in instance_id and (
        is_bt_le_device(instance_id)
        or any(_service(profile) in instance_id for profile in ("111e", "180f", "1124"))
    )


def _is_relevant_node(instance_id: str) -> bool:
    return is_bt_classic_parent(instance_id) or is_supported_bt_peripheral(instance_id)


def clean_bt_friendly_name(raw_name: str) -> str:
    name = raw_name.strip()
    if name.startswith("@"):
        match = re.search(r";\((.*)\)$", name)
        if match:
            name = match[1].lstrip("\u200e\u200f\u202a\u202b\u202c\u202d\u202e").strip()
    name = re.sub(r"\s+(?:Hands-Free(?: AG)?|Mãos Livres(?: AG)?|Stereo|Audio)$",
                  "", name, flags=re.IGNORECASE).strip()
    return name.removeprefix("联想").lstrip() or name


@lru_cache
def _bt_setup_api():
    s = setup_api()
    info = ct.POINTER(SP_DEVINFO_DATA)
    dword = ct.POINTER(w.DWORD)
    bind(s.SetupDiEnumDeviceInfo, w.BOOL, w.HANDLE, w.DWORD, info)
    bind(s.SetupDiGetDeviceInstanceIdW, w.BOOL, w.HANDLE, info, w.LPWSTR, w.DWORD, dword)
    bind(s.SetupDiGetDevicePropertyW, w.BOOL, w.HANDLE, info, ct.POINTER(DEVPROPKEY),
         dword, ct.c_void_p, w.DWORD, dword, w.DWORD)
    return s


def _read_property(api, devices, info, key, expected_type):
    prop_type, size = w.DWORD(), w.DWORD()
    args = (devices, ct.byref(info), ct.byref(key), ct.byref(prop_type))
    if not api.SetupDiGetDevicePropertyW(*args, None, 0, ct.byref(size), 0):
        if ct.get_last_error() != ERROR_INSUFFICIENT_BUFFER:
            return None
    if not size.value:
        return None
    buffer = ct.create_string_buffer(size.value)
    if not api.SetupDiGetDevicePropertyW(*args, buffer, size, ct.byref(size), 0):
        return None
    if prop_type.value != expected_type:
        return None
    if expected_type == DEVPROP_TYPE_STRING:
        return buffer.raw[:size.value].decode("utf-16-le", errors="replace").rstrip("\0")
    if expected_type == DEVPROP_TYPE_GUID:
        if size.value != 16:
            return None
        guid = UUID(bytes_le=buffer.raw[:16])
        return str(guid).casefold() if guid.int else None
    return buffer.raw[0] if size.value == 1 else None


def _read_name(read):
    return (
        clean_bt_friendly_name(read(DEVPKEY_Device_FriendlyName, DEVPROP_TYPE_STRING) or "")
        or clean_bt_friendly_name(read(DEVPKEY_NAME, DEVPROP_TYPE_STRING) or "")
    )


def _device_properties(enumerator):
    api = _bt_setup_api()
    devices = api.SetupDiGetClassDevsW(None, enumerator, None, DIGCF_ALLCLASSES | DIGCF_PRESENT)
    if devices == INVALID_HANDLE:
        return
    try:
        index = 0
        instance = ct.create_unicode_buffer(200)  # MAX_DEVICE_ID_LEN
        while True:
            info = SP_DEVINFO_DATA(cbSize=ct.sizeof(SP_DEVINFO_DATA))
            if not api.SetupDiEnumDeviceInfo(devices, index, ct.byref(info)):
                if ct.get_last_error() == ERROR_NO_MORE_ITEMS:
                    return
                raise format_win32_error("SetupDiEnumDeviceInfo")
            index += 1
            if not api.SetupDiGetDeviceInstanceIdW(devices, ct.byref(info), instance, len(instance), None):
                continue
            if _is_relevant_node(instance.value):
                def read(key, expected_type):
                    return _read_property(api, devices, info, key, expected_type)

                yield instance.value, read
    finally:
        api.SetupDiDestroyDeviceInfoList(devices)


class BluetoothBatteryReader:
    def __init__(self, enumerate_devices=_device_properties):
        self.enumerate_devices = enumerate_devices

    def list_connected(self) -> list[BatteryReading]:
        connected_containers = {}
        connected_macs = {}
        ble_batteries = []
        service_batteries = []
        for enumerator in ("BTHENUM", "BTHLE", "BTHLEDEVICE"):
            try:
                for instance_id, read in self.enumerate_devices(enumerator):
                    if not _is_relevant_node(instance_id):
                        continue
                    classic_parent = is_bt_classic_parent(instance_id)
                    ble_device = is_bt_le_device(instance_id)
                    connected = bool(read(DEVPKEY_Device_IsConnected, DEVPROP_TYPE_BOOLEAN))
                    if (classic_parent or ble_device) and not connected:
                        continue

                    container = read(DEVPKEY_Device_ContainerId, DEVPROP_TYPE_GUID)
                    mac = extract_bt_mac(instance_id)
                    name = ""
                    if classic_parent or ble_device:
                        name = _read_name(read)
                        if container is not None:
                            connected_containers[container] = name
                        if mac is not None:
                            connected_macs[mac] = name
                    if classic_parent:
                        continue

                    percent = read(DEVPKEY_Bluetooth_Battery, DEVPROP_TYPE_BYTE)
                    if percent is None or not 0 <= percent <= 100:
                        continue
                    candidates = ble_batteries if ble_device else service_batteries
                    candidates.append((instance_id, container, mac, connected,
                                       name if ble_device else _read_name(read), percent))
            except OSError:
                continue

        readings = []
        seen_containers, seen_macs, seen_keys = set(), set(), set()
        for instance_id, container, mac, connected, name, percent in ble_batteries + service_batteries:
            if not (connected or container in connected_containers or mac in connected_macs):
                continue
            if not is_bt_le_device(instance_id):
                name = connected_containers.get(container) or connected_macs.get(mac) or name
            name = name or instance_id
            name_key = f"bt:{name.casefold()}"
            # O id é o MAC: renomear o aparelho no Windows não pode perder apelido nem alerta.
            # Sem MAC (raro), o nome é o que resta.
            key = f"bt:{mac}" if mac else name_key
            duplicate = container in seen_containers or mac in seen_macs or name_key in seen_keys
            if container is not None:
                seen_containers.add(container)
            if mac is not None:
                seen_macs.add(mac)
            if not duplicate:
                seen_keys.add(name_key)
                readings.append(BatteryReading(key, name, percent, "battery", True, "bluetooth"))
        return readings

