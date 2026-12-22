"""Control the Maxsun MS-ARGB lighting over WinUSB."""

import json
import os
from collections.abc import Mapping
from pathlib import Path
from .win32_common import Guid, bind, format_win32_error, get_app_data_dir
from contextlib import ExitStack
import ctypes as ct
from ctypes import wintypes as wt
from dataclasses import asdict, dataclass
import sys
import time
from uuid import UUID, uuid4


DEVICE_ID = "vid_0cf2&pid_7750"
INTERFACE_GUID = UUID("6987B675-8CBC-4BD3-A557-C627CEA223DC")
INVALID_HANDLE_VALUE = ct.c_void_p(-1).value
DIGCF_PRESENT = 0x02
DIGCF_DEVICEINTERFACE = 0x10
ERROR_INSUFFICIENT_BUFFER = 122
ERROR_NO_MORE_ITEMS = 259
GENERIC_READ_WRITE = 0xC0000000
FILE_SHARE_READ_WRITE = 0x03
OPEN_EXISTING = 3
FILE_ATTRIBUTE_NORMAL = 0x80
FILE_FLAG_OVERLAPPED = 0x40000000
PIPE_TRANSFER_TIMEOUT = 0x03


class DeviceInterfaceData(ct.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("InterfaceClassGuid", Guid),
        ("Flags", wt.DWORD),
        ("Reserved", ct.c_size_t),
    ]


class WinUsbSetupPacket(ct.Structure):
    _pack_ = 1
    _fields_ = [
        ("RequestType", ct.c_uint8),
        ("Request", ct.c_uint8),
        ("Value", ct.c_uint16),
        ("Index", ct.c_uint16),
        ("Length", ct.c_uint16),
    ]


class WinUsbTransport:
    def __init__(self):
        self.path = None
        self._handle = wt.HANDLE()
        self._resources = ExitStack()

    def _load_api(self):
        if sys.platform != "win32":
            raise OSError("WinUSB requires Windows.")
        if ct.sizeof(WinUsbSetupPacket) != 8:
            raise OSError("WINUSB_SETUP_PACKET must be 8 bytes.")

        setup = ct.WinDLL("setupapi", use_last_error=True, winmode=0x800)
        kernel = ct.WinDLL("kernel32", use_last_error=True, winmode=0x800)
        usb = ct.WinDLL("winusb", use_last_error=True, winmode=0x800)
        self._get_devices = bind(
            setup.SetupDiGetClassDevsW, wt.HANDLE,
            ct.POINTER(Guid), wt.LPCWSTR, wt.HWND, wt.DWORD,
        )
        self._enum_interfaces = bind(
            setup.SetupDiEnumDeviceInterfaces, wt.BOOL,
            wt.HANDLE, ct.c_void_p, ct.POINTER(Guid), wt.DWORD,
            ct.POINTER(DeviceInterfaceData),
        )
        self._get_detail = bind(
            setup.SetupDiGetDeviceInterfaceDetailW, wt.BOOL,
            wt.HANDLE, ct.POINTER(DeviceInterfaceData), ct.c_void_p,
            wt.DWORD, ct.POINTER(wt.DWORD), ct.c_void_p,
        )
        self._destroy_devices = bind(
            setup.SetupDiDestroyDeviceInfoList, wt.BOOL, wt.HANDLE,
        )
        self._create_file = bind(
            kernel.CreateFileW, wt.HANDLE,
            wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.c_void_p, wt.DWORD,
            wt.DWORD, wt.HANDLE,
        )
        self._close_file = bind(kernel.CloseHandle, wt.BOOL, wt.HANDLE)
        self._initialize = bind(
            usb.WinUsb_Initialize, wt.BOOL, wt.HANDLE, ct.POINTER(wt.HANDLE),
        )
        self._free = bind(usb.WinUsb_Free, wt.BOOL, wt.HANDLE)
        self._set_policy = bind(
            usb.WinUsb_SetPipePolicy, wt.BOOL,
            wt.HANDLE, ct.c_uint8, ct.c_uint32, ct.c_uint32, ct.c_void_p,
        )
        self._control = bind(
            usb.WinUsb_ControlTransfer, wt.BOOL,
            wt.HANDLE, WinUsbSetupPacket, ct.POINTER(ct.c_uint8),
            ct.c_uint32, ct.POINTER(ct.c_uint32), ct.c_void_p,
        )

    def _release(self, function, handle):
        if not function(handle):
            raise format_win32_error(function.__name__)

    def _find_path(self):
        guid = Guid.from_buffer_copy(INTERFACE_GUID.bytes_le)
        guid_pointer = ct.byref(guid)
        devices = self._get_devices(
            guid_pointer, None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE,
        )
        if devices == INVALID_HANDLE_VALUE:
            raise format_win32_error("SetupDiGetClassDevsW")

        fallback = None
        try:
            index = 0
            interface = DeviceInterfaceData(cbSize=ct.sizeof(DeviceInterfaceData))
            interface_pointer = ct.byref(interface)
            while self._enum_interfaces(devices, None, guid_pointer, index, interface_pointer):
                path = self._device_path(devices, interface_pointer)
                hardware_id = path.casefold().partition("#")[2].partition("#")[0]
                if hardware_id == DEVICE_ID + "&mi_00":
                    return path
                if fallback is None and hardware_id == DEVICE_ID:
                    fallback = path
                index += 1
            error = ct.get_last_error()
            if error != ERROR_NO_MORE_ITEMS:
                raise format_win32_error(f"SetupDiEnumDeviceInterfaces (index {index})", error)
        finally:
            self._release(self._destroy_devices, devices)

        if fallback is None:
            raise OSError(
                f"SetupDiEnumDeviceInterfaces: MS-ARGB (0CF2:7750) not found under {INTERFACE_GUID}."
            )
        return fallback

    def is_present(self) -> bool:
        try:
            self._load_api()
            path = self._find_path()
            return path.casefold().partition("#")[2].partition("#")[0] == DEVICE_ID + "&mi_00"
        except OSError:
            return False

    def _device_path(self, devices, interface):
        required = wt.DWORD()
        if self._get_detail(devices, interface, None, 0, ct.byref(required), None):
            raise OSError("SetupDiGetDeviceInterfaceDetailW unexpectedly accepted a zero-byte buffer.")
        error = ct.get_last_error()
        if error != ERROR_INSUFFICIENT_BUFFER:
            raise format_win32_error("SetupDiGetDeviceInterfaceDetailW (size query)", error)

        detail = ct.create_string_buffer(required.value)
        # DevicePath begins after the DWORD on both ABIs, regardless of cbSize.
        ct.cast(detail, ct.POINTER(wt.DWORD))[0] = 8 if ct.sizeof(ct.c_void_p) == 8 else 6
        if not self._get_detail(devices, interface, detail, required, None, None):
            raise format_win32_error(f"SetupDiGetDeviceInterfaceDetailW ({required.value} bytes)")
        return ct.wstring_at(ct.addressof(detail) + ct.sizeof(wt.DWORD))

    def __enter__(self):
        self._load_api()
        self.path = self._find_path()
        with ExitStack() as opening:
            file_handle = self._create_file(
                self.path, GENERIC_READ_WRITE, FILE_SHARE_READ_WRITE, None,
                OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OVERLAPPED, None,
            )
            if file_handle == INVALID_HANDLE_VALUE:
                raise format_win32_error(f"CreateFileW ({self.path})")
            opening.callback(self._release, self._close_file, file_handle)

            handle = wt.HANDLE()
            if not self._initialize(file_handle, ct.byref(handle)):
                raise format_win32_error("WinUsb_Initialize")
            opening.callback(self._release, self._free, handle)

            timeout = ct.c_uint32(1000)
            if not self._set_policy(
                handle, 0x00, PIPE_TRANSFER_TIMEOUT, ct.sizeof(timeout), ct.byref(timeout),
            ):
                raise format_win32_error("WinUsb_SetPipePolicy (pipe 0x00, timeout 1000 ms, 4 bytes)")
            self._resources = opening.pop_all()
            self._handle = handle
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()

    def close(self):
        self._handle = wt.HANDLE()
        self._resources.close()

    def _transfer(self, packet, buffer):
        if not self._handle:
            raise OSError("WinUSB transport is closed.")
        transferred = ct.c_uint32()
        operation = (
            f"WinUsb_ControlTransfer (request 0x{packet.RequestType:02X}/0x{packet.Request:02X}, "
            f"register 0x{packet.Index:04X}, {packet.Length} bytes)"
        )
        if not self._control(self._handle, packet, buffer, packet.Length, ct.byref(transferred), None):
            raise format_win32_error(operation)
        if transferred.value != packet.Length:
            raise OSError(f"{operation}: transferred {transferred.value} bytes.")
        return transferred.value

    def read_register(self, index, length):
        packet = WinUsbSetupPacket(0xC0, 0x81, 0, index, length)
        buffer = (ct.c_uint8 * length)()
        self._transfer(packet, buffer)
        return bytes(buffer)

    def write_register(self, index, data):
        packet = WinUsbSetupPacket(0x40, 0x80, 0, index, len(data))
        buffer = (ct.c_uint8 * len(data)).from_buffer_copy(data)
        return self._transfer(packet, buffer)


@dataclass(frozen=True)
class Channel:
    leds_const: int
    address: int
    mode: int
    speed: int
    direction: int
    brightness: int
    commit: int


DEFAULT_CHANNELS = (
    Channel(128, 0xE300, 0xE021, 0xE022, 0xE023, 0xE029, 0xE02F),
    Channel(128, 0xE480, 0xE031, 0xE032, 0xE033, 0xE039, 0xE03F),
    Channel(1, 0xE600, 0xE041, 0xE042, 0xE043, 0xE049, 0xE04F),
    Channel(1, 0xE603, 0xE051, 0xE052, 0xE053, 0xE059, 0xE05F),
)


def read_commit_long_packet(transport):
    registers = (
        (0xB500, 5),
        (0x4000, 1), (0x4001, 1), (0x0244, 1), (0xE0A1, 1), (0xE7A1, 1),
        (0xE0A2, 2), (0xE0A4, 2), (0xE0A6, 2), (0xE0A8, 2), (0xE0AA, 2),
    )
    return [(address, transport.read_register(address, size)) for address, size in registers]


def read_commit_packet(transport):
    return 0xE0A2, transport.read_register(0xE0A2, 8)


def send_control_commit(transport, channel):
    transport.write_register(channel.mode, b"\x01")
    transport.write_register(channel.speed, b"\x00")
    transport.write_register(channel.direction, b"\x00")
    transport.write_register(channel.brightness, b"\x00")
    transport.write_register(channel.commit, b"\x01")


def send_commit_packet(transport):
    for address in (0xE021, 0xE02F, 0xE031, 0xE03F):
        transport.write_register(address, b"\x01")


RGB_PRESETS = (
    ("Branco Quente", (0xFF, 0xB4, 0x6B)),
    ("Branco Neutro", (0xFF, 0xFF, 0xFF)),
    ("Azul", (0x00, 0x44, 0xFF)),
    ("Ciano", (0x00, 0xDD, 0xFF)),
    ("Verde", (0x00, 0xCC, 0x33)),
    ("Vermelho", (0xFF, 0x10, 0x10)),
    ("Roxo", (0x88, 0x00, 0xFF)),
    ("Âmbar", (0xFF, 0x66, 0x00)),
)
RGB_BRIGHTNESS_LEVELS = (
    ("Mín", 0x04),
    ("25%", 0x03),
    ("50%", 0x02),
    ("75%", 0x01),
    ("100%", 0x00),
)
# Para quem não tem comando de brilho: a própria cor é escurecida.
RGB_BRIGHTNESS_SCALES = {0x04: 0.1, 0x03: 0.25, 0x02: 0.5, 0x01: 0.75, 0x00: 1.0}
RGB_BRIGHTNESS_OFF = 0x08
RGB_MODES = (
    ("static", "Estático"),
    ("default", "Padrão"),
    ("breathing", "Respiração"),
    ("breathing_rainbow", "Resp. Arco-íris"),
    ("staggered", "Staggered"),
)
COLOR_MODES = frozenset(("static", "breathing", "staggered"))
STAGGERED_SECONDARY_COLORS = {
    (0xFF, 0xB4, 0x6B): (0xFF, 0x66, 0x00),
    (0xFF, 0xFF, 0xFF): (0x00, 0x44, 0xFF),
    (0x00, 0x44, 0xFF): (0x00, 0xDD, 0xFF),
    (0x00, 0xDD, 0xFF): (0x88, 0x00, 0xFF),
    (0x00, 0xCC, 0x33): (0x00, 0xDD, 0xFF),
    (0xFF, 0x10, 0x10): (0xFF, 0x66, 0x00),
    (0x88, 0x00, 0xFF): (0x00, 0xDD, 0xFF),
    (0xFF, 0x66, 0x00): (0xFF, 0x10, 0x10),
}
_MODE_SETTINGS = {
    "static": (0x01, 0x00),
    "breathing": (0x02, 0x01),
    "breathing_rainbow": (0x06, 0x01),
    "staggered": (0x18, 0x01),
}
_BRIGHTNESS_BYTES = tuple(level for _, level in RGB_BRIGHTNESS_LEVELS) + (RGB_BRIGHTNESS_OFF,)
FIELDS = ("mode", "speed", "direction", "brightness")


def encode_wire_pixel(rgb: tuple[int, int, int]) -> bytes:
    r, g, b = rgb
    return bytes((r, b, g))


def staggered_secondary_color(rgb):
    return STAGGERED_SECONDARY_COLORS.get(rgb, tuple(255 - value for value in rgb))


@dataclass(frozen=True)
class ChannelControlState:
    name: str
    mode: int
    speed: int
    direction: int
    brightness: int


FACTORY_DEFAULT_STATES = (
    ChannelControlState("Channel 1", mode=5, speed=0, direction=0, brightness=0),
    ChannelControlState("Channel 2", mode=5, speed=0, direction=0, brightness=0),
    ChannelControlState("Channel 3", mode=1, speed=0, direction=0, brightness=0),
    ChannelControlState("Channel 4", mode=1, speed=0, direction=0, brightness=0),
)


def read_channel_states(transport) -> tuple[ChannelControlState, ...]:
    return tuple(
        ChannelControlState(f"Channel {i}", *(
            transport.read_register(getattr(channel, field), 1)[0] for field in FIELDS
        ))
        for i, channel in enumerate(DEFAULT_CHANNELS, 1)
    )


def is_forced_static_state(states) -> bool:
    if len(states) != 4:
        return False
    brightness = states[0].brightness
    return brightness in _BRIGHTNESS_BYTES and all(
        (s.mode, s.speed, s.direction, s.brightness) == (1, 0, 0, brightness) for s in states
    )


class RgbSnapshotStore:
    def __init__(self, path: Path):
        self.path = path

    def exists(self) -> bool:
        return self.path.is_file()

    @staticmethod
    def _validate(states):
        if len(states) != 4:
            raise ValueError("Esperados quatro canais")
        for i, state in enumerate(states, 1):
            if state.name != f"Channel {i}":
                raise ValueError("Ordem de canais inválida")
            for field in FIELDS:
                value = getattr(state, field)
                if type(value) is not int or not 0 <= value <= 255:
                    raise ValueError("Registrador inválido")
        return states

    def load(self) -> tuple[ChannelControlState, ...] | None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if type(data["version"]) is not int or data["version"] != 1:
                return None
            return self._validate(tuple(ChannelControlState(**s) for s in data["channels"]))
        except (FileNotFoundError, ValueError, TypeError, KeyError):
            return None

    def save(self, states) -> None:
        data = {"version": 1, "channels": [asdict(s) for s in self._validate(states)]}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(f".{uuid4().hex}.tmp")
        try:
            temp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            os.replace(temp, self.path)
        finally:
            temp.unlink(missing_ok=True)


def capture_default_snapshot_if_needed(transport, store) -> bool:
    if store.load() is not None:
        return False
    states = read_channel_states(transport)
    if is_forced_static_state(states):
        return False
    store.save(states)
    return True


def apply_static_color(transport, rgb, snapshot_store=None, brightness=0x00):
    if brightness != 0x00:
        return apply_hardware_mode(transport, "static", rgb, brightness, snapshot_store)
    _validate_brightness(brightness)
    # Keep the original full-brightness sequence for callers of this legacy API.
    pixel = encode_wire_pixel(rgb)
    if snapshot_store is not None:
        capture_default_snapshot_if_needed(transport, snapshot_store)
    read_commit_long_packet(transport)
    for channel in DEFAULT_CHANNELS:
        read_commit_packet(transport)
        transport.write_register(channel.address, pixel * channel.leds_const)
        send_control_commit(transport, channel)
        send_commit_packet(transport)


def _validate_brightness(brightness):
    if type(brightness) is not int or brightness not in _BRIGHTNESS_BYTES:
        raise ValueError(f"Brilho RGB inválido: {brightness}")


def _apply_effect(transport, mode_key, rgb, brightness, snapshot_store):
    mode, speed = _MODE_SETTINGS[mode_key]
    pixel = encode_wire_pixel(rgb) if mode_key in COLOR_MODES else None
    pair = pixel + encode_wire_pixel(staggered_secondary_color(rgb)) if mode_key == "staggered" else None
    if snapshot_store is not None:
        capture_default_snapshot_if_needed(transport, snapshot_store)
    read_commit_long_packet(transport)
    for channel in DEFAULT_CHANNELS:
        read_commit_packet(transport)
        if pixel is not None:
            payload = pixel * channel.leds_const
            if pair is not None and channel.leds_const >= 2:
                payload = pair * (channel.leds_const // 2)
            transport.write_register(channel.address, payload)
        for field, value in zip(FIELDS, (mode, speed, 0, brightness)):
            transport.write_register(getattr(channel, field), bytes((value,)))
        # The global commit overwrites the first two channels' modes.
        transport.write_register(channel.commit, b"\x01")


def apply_off(transport, snapshot_store=None):
    _apply_effect(transport, "static", (0, 0, 0), RGB_BRIGHTNESS_OFF, snapshot_store)


def apply_hardware_mode(transport, mode_key, rgb=(0, 68, 255), brightness=0x00,
                        snapshot_store=None, fallback_states=FACTORY_DEFAULT_STATES):
    if mode_key == "default":
        return restore_default_effect(transport, snapshot_store, fallback_states, brightness)
    _validate_brightness(brightness)
    if mode_key == "off":
        return apply_off(transport, snapshot_store)
    if mode_key not in _MODE_SETTINGS:
        raise ValueError(f"Modo RGB inválido: {mode_key}")
    return _apply_effect(transport, mode_key, rgb, brightness, snapshot_store)


def restore_default_effect(transport, snapshot_store, fallback_states=FACTORY_DEFAULT_STATES,
                           brightness=None) -> bool:
    if brightness is not None:
        _validate_brightness(brightness)
    states = snapshot_store.load() if snapshot_store is not None else None
    if states is None:
        states = fallback_states
    if states is None:
        return False
    read_commit_long_packet(transport)
    for channel, state in zip(DEFAULT_CHANNELS, states):
        read_commit_packet(transport)
        for field in FIELDS:
            value = brightness if field == "brightness" and brightness is not None else getattr(state, field)
            transport.write_register(getattr(channel, field), bytes((value,)))
        # A global commit would force the first two modes back to static.
        transport.write_register(channel.commit, b"\x01")
    return True


def selected_channels(active_channels=(1, 2, 3, 4)) -> tuple[Channel, ...]:
    if (not isinstance(active_channels, (list, tuple)) or not active_channels
            or any(type(n) is not int or not 1 <= n <= 4 for n in active_channels)):
        raise ValueError("Informe canais de 1 a 4")
    return tuple(DEFAULT_CHANNELS[n - 1] for n in sorted(set(active_channels)))


def validate_channel_led_counts(channel_led_counts):
    if channel_led_counts is None:
        return {}
    pairs = channel_led_counts.items() if isinstance(channel_led_counts, Mapping) else channel_led_counts
    counts = {}
    try:
        for ch, count in pairs:
            if type(ch) is not int or not 1 <= ch <= len(DEFAULT_CHANNELS):
                raise ValueError("Canal RGB fora de 1 a 4")
            limit = DEFAULT_CHANNELS[ch - 1].leds_const
            if type(count) is not int or not 1 <= count <= limit:
                raise ValueError(f"Canal {ch} aceita de 1 a {limit} LEDs")
            if ch in counts and counts[ch] != count:
                raise ValueError(f"Quantidades conflitantes no canal {ch}")
            counts[ch] = count
    except TypeError as error:
        raise ValueError("Informe pares de canal e quantidade") from error
    return dict(sorted(counts.items()))


def validate_live_brightness(level):
    if type(level) is not int or not 0 <= level <= 4:
        raise ValueError(f"Brilho RGB inválido: {level}")
    return level


def prepare_live_stream(transport, channels=DEFAULT_CHANNELS, brightness=0, snapshot_store=None):
    validate_live_brightness(brightness)
    if snapshot_store is not None:
        capture_default_snapshot_if_needed(transport, snapshot_store)
    for channel in channels:
        for field, value in zip(FIELDS, (1, 0, 0, brightness)):
            transport.write_register(getattr(channel, field), bytes([value]))
        transport.write_register(channel.address, bytes(3 * channel.leds_const))
        transport.write_register(channel.commit, b"\x01")


def _write_pixels(transport, channel, pixel, brightness, count=None):
    transport.write_register(channel.address, pixel * (channel.leds_const if count is None else count))
    if brightness is not None:
        transport.write_register(channel.brightness, bytes([brightness]))
    transport.write_register(channel.commit, b"\x01")


def write_live_frame(transport, rgb, channels=DEFAULT_CHANNELS, brightness=None, led_counts=None):
    counts = validate_channel_led_counts(led_counts)
    if brightness is not None:
        validate_live_brightness(brightness)
    pixel = encode_wire_pixel(rgb)
    for channel in channels:
        count = counts.get(DEFAULT_CHANNELS.index(channel) + 1) if counts else None
        _write_pixels(transport, channel, pixel, brightness, count)


def encode_wire_pixels(pixels, wire_count) -> bytes:
    """Encode per-LED pixels, padding unused wire LEDs with black (exactly wire_count * 3 bytes)."""
    if type(wire_count) is not int or wire_count < 1:
        raise ValueError("Quantidade de LEDs no fio inválida")
    pixels = list(pixels)
    if not 1 <= len(pixels) <= wire_count:
        raise ValueError(f"Informe de 1 a {wire_count} pixels")
    data = b"".join(encode_wire_pixel(pixel) for pixel in pixels)
    return data + bytes(3 * (wire_count - len(pixels)))


def write_channel_pixels(transport, channel, pixels, wire_count=None, brightness=None):
    wire = channel.leds_const if wire_count is None else wire_count
    if type(wire) is not int or not 1 <= wire <= channel.leds_const:
        raise ValueError(f"O canal aceita de 1 a {channel.leds_const} LEDs")
    if brightness is not None:
        validate_live_brightness(brightness)
    transport.write_register(channel.address, encode_wire_pixels(pixels, wire))
    if brightness is not None:
        transport.write_register(channel.brightness, bytes([brightness]))
    transport.write_register(channel.commit, b"\x01")


def write_live_channel_frames(transport, channel_frames, channels=DEFAULT_CHANNELS, brightness=None,
                              led_counts=None):
    """Write a solid (r, g, b) or a per-LED pixel sequence for each channel index (1..4)."""
    counts = validate_channel_led_counts(led_counts)
    if brightness is not None:
        validate_live_brightness(brightness)
    for channel in channels:
        index = DEFAULT_CHANNELS.index(channel) + 1
        if index not in channel_frames:
            continue
        frame = channel_frames[index]
        if len(frame) == 3 and all(type(v) is int for v in frame):
            _write_pixels(transport, channel, encode_wire_pixel(frame), brightness, counts.get(index))
        else:
            write_channel_pixels(transport, channel, frame, counts.get(index), brightness)


def probe_channels(controller, duration_s=2.0, sleep=time.sleep, on_channel=None) -> tuple[int, ...]:
    with controller.transport_factory() as usb:
        states = read_channel_states(usb)
        buffers = [usb.read_register(c.address, 3 * c.leds_const) for c in DEFAULT_CHANNELS]
        if controller.store.load() is None and not is_forced_static_state(states):
            controller.store.save(states)
        try:
            apply_off(usb)
            for index, channel in enumerate(DEFAULT_CHANNELS, 1):
                write_live_frame(usb, (0, 221, 255), (channel,), 0)
                if on_channel:
                    on_channel(index)
                sleep(duration_s)
                _write_pixels(usb, channel, bytes(3), RGB_BRIGHTNESS_OFF)
        finally:
            try:
                for channel, data in zip(DEFAULT_CHANNELS, buffers):
                    usb.write_register(channel.address, data)
                restore_default_effect(usb, None, states)
            except OSError:
                restore_default_effect(usb, controller.store)
                raise
    return (1, 2, 3, 4)


def probe_device(transport) -> dict:
    packets = read_commit_long_packet(transport)
    packets.append(read_commit_packet(transport))
    return {
        "registers": [(f"0x{address:04X}", data.hex(" ")) for address, data in packets],
        "channels": [asdict(s) for s in read_channel_states(transport)],
    }


class RgbController:
    streams_live = True  # aceita os quadros dos modos vivos direto no USB

    def __init__(self, transport_factory=WinUsbTransport, snapshot_store=None,
                 fallback_states=FACTORY_DEFAULT_STATES):
        self.fallback_states = fallback_states
        self.transport_factory = transport_factory
        self.store = snapshot_store or RgbSnapshotStore(get_app_data_dir() / "rgb_default.json")
        self._baseline_resolved = False

    def is_available(self) -> bool:
        try:
            transport = self.transport_factory()
            checker = getattr(transport, "is_present", None)
            if callable(checker):
                return bool(checker())
            with transport:
                return True
        except OSError:
            return False

    def capture_snapshot_if_needed(self):
        if self.has_default_snapshot():
            return False
        with self.transport_factory() as transport:
            return capture_default_snapshot_if_needed(transport, self.store)

    def has_default_snapshot(self):
        return self.store.load() is not None

    def can_restore_default(self):
        return self.fallback_states is not None or self.has_default_snapshot()

    def _capture_before_write(self, transport):
        # Even when capture falls back to factory defaults, subsequent writes
        # in this session must never treat our own effect as the original one.
        if not self._baseline_resolved:
            capture_default_snapshot_if_needed(transport, self.store)
            self._baseline_resolved = True

    def turn_off(self):
        with self.transport_factory() as transport:
            self._capture_before_write(transport)
            apply_off(transport)

    def set_mode(self, mode_key, rgb=(0, 68, 255), brightness=0x00):
        _validate_brightness(brightness)
        if mode_key == "default":
            return self.restore_default(brightness)
        if mode_key == "off":
            return self.turn_off()
        if mode_key not in _MODE_SETTINGS:
            raise ValueError(f"Modo RGB inválido: {mode_key}")
        with self.transport_factory() as transport:
            self._capture_before_write(transport)
            return apply_hardware_mode(transport, mode_key, rgb, brightness)

    def set_color(self, rgb, brightness=0x00):
        _validate_brightness(brightness)
        with self.transport_factory() as transport:
            self._capture_before_write(transport)
            apply_static_color(transport, rgb, brightness=brightness)

    def restore_default(self, brightness=None):
        with self.transport_factory() as transport:
            restored = restore_default_effect(transport, self.store, self.fallback_states, brightness)
            if restored:
                self._baseline_resolved = True
            return restored

    def probe(self):
        with self.transport_factory() as transport:
            return probe_device(transport)
