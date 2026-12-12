"""Declarative menu and Windows notification area host."""

from collections import Counter
import ctypes as ct
from ctypes import wintypes as w
from dataclasses import dataclass
from time import monotonic

from .battery_common import BatteryReading, format_battery_label

from .monitors_ddcci import BRIGHTNESS_PRESETS, BRIGHTNESS_STEP, MonitorInfo
from .rgb_ms_argb import RGB_MODES, RGB_PRESETS
from .win32_common import Guid, bind, format_win32_error


@dataclass(frozen=True)
class AppState:
    monitors: tuple[MonitorInfo, ...] = ()
    has_rgb_snapshot: bool = False
    last_rgb_label: str = ""
    status_message: str = ""
    batteries: tuple[BatteryReading, ...] = ()
    can_restore_rgb: bool = False
    rgb_mode: str = "default"
    rgb_color: tuple[int, int, int] = (0x00, 0x44, 0xFF)
    rgb_brightness: int = 0x00
    refreshing_batteries: bool = False
    applying_brightness: bool = False
    rgb_off: bool = False
    rgb_available: bool = True


@dataclass(frozen=True)
class MenuAction:
    kind: str
    value: int | str | tuple[int, int, int] | None = None
    device_name: str | None = None


@dataclass(frozen=True)
class MenuItem:
    label: str
    cmd_id: int = 0

    @property
    def enabled(self):
        return self.cmd_id != 0


@dataclass(frozen=True)
class MenuSeparator:
    pass


@dataclass(frozen=True)
class SubMenu:
    label: str
    children: list["MenuNode"]


MenuNode = MenuItem | MenuSeparator | SubMenu


def _short(text, limit):
    return text.encode("utf-16-le")[:2 * limit].decode("utf-16-le", "ignore")


def build_tooltip(state):
    title = "desk-ctrl"
    if state.status_message:
        title += " — " + _short(" ".join(state.status_message.splitlines()), 40)

    battery_names = {"mchose": "V9", "xenta": "X11", "aula": "F75"}
    battery_models = {
        "mchose v9 pro": "V9", "attack shark x11": "X11", "aula f75": "F75",
        "thinkplus-gm2 pro": "GM2",
    }
    batteries = []
    for reading in state.batteries:
        if reading.state == "charging":
            value = "⚡" if reading.percent is None else f"{reading.percent}%⚡"
        elif reading.percent is None:
            continue
        elif reading.state == "standby":
            value = f"{reading.percent}% zZ"
        elif reading.connected:
            value = f"{reading.percent}%" + ("!" if reading.low_battery else "")
        else:
            continue
        name = " ".join(reading.name.split())
        name = battery_names.get(reading.source) or battery_models.get(name.casefold()) or _short(name, 10).rstrip()
        batteries.append(f"{name}: {value}")

    labels = []
    for monitor in state.monitors:
        full = " ".join(monitor.friendly_name.split()) or monitor.device_name.removeprefix("\\\\.\\")
        brand = full.partition(" ")[0]
        short = next((p for p in ("LG", "SMT") if brand.upper().startswith(p)), _short(brand, 10))
        labels.append((short, full, monitor.brightness))

    counts = Counter(short.casefold() for short, _, _ in labels)
    names = [_short(full, 10).rstrip() if counts[short.casefold()] > 1 else short
             for short, full, _ in labels]
    counts = Counter(name.casefold() for name in names)
    monitors = []
    for index, (name, (_, _, brightness)) in enumerate(zip(names, labels), 1):
        if counts[name.casefold()] > 1:
            suffix = f" #{index}"
            name = _short(name, 10 - len(suffix)).rstrip() + suffix
        monitors.append(f"{name} {brightness}%")

    rgb = ""
    if state.rgb_available and (
        state.rgb_off or state.last_rgb_label or state.can_restore_rgb or state.has_rgb_snapshot
    ):
        label = state.last_rgb_label or (
            "Desligado" if state.rgb_off else dict(RGB_MODES).get(state.rgb_mode, "Desligado")
        )
        rgb = "RGB: " + " ".join(label.splitlines())
    lines = (title, " · ".join(batteries), " · ".join(monitors), rgb)
    return _short("\n".join(filter(None, lines)), 127).rstrip()


def build_menu_spec(state) -> tuple[list[MenuNode], dict[int, MenuAction]]:
    actions = {}

    def item(label, kind, value=None, device=None):
        key = len(actions) + 1
        actions[key] = MenuAction(kind, value, device)
        return MenuItem(label, key)

    def brightness(label, device=None):
        target = "monitor" if device else "all"
        choices = [item(f"{n}%", f"set_{target}_brightness", n, device) for n in BRIGHTNESS_PRESETS]
        choices.append(MenuSeparator())
        for delta in (BRIGHTNESS_STEP, -BRIGHTNESS_STEP):
            choices.append(item(f"{delta:+}%", f"step_{target}_brightness", delta, device))
        return SubMenu(label, choices)

    menu = [MenuItem("desk-ctrl")]
    if state.status_message:
        menu.append(MenuItem(_short(state.status_message, 80)))
    menu.append(MenuSeparator())
    if state.batteries:
        for reading in state.batteries:
            label = format_battery_label(reading)
            if reading.low_battery:
                label += " (Bateria baixa)"
            menu.append(MenuItem(label))
    else:
        menu.append(MenuItem("Nenhuma bateria detectada"))
    menu.extend([item("Atualizar baterias", "refresh_batteries"), MenuSeparator()])
    if len(state.monitors) >= 2:
        menu.append(brightness("Ambos os monitores"))
    for m in state.monitors:
        menu.append(brightness(f"{m.friendly_name} ({m.brightness}%)", m.device_name))
    if not state.monitors:
        menu.append(MenuItem("Nenhum monitor DDC/CI detectado"))
    menu.extend([
        item("Atualizar monitores", "refresh_monitors"),
        MenuSeparator(),
    ])
    if state.rgb_available:
        menu.extend([
            item("Desligar LEDs", "rgb_off"),
            SubMenu("Cor fixa", [item(label, "rgb_color", rgb) for label, rgb in RGB_PRESETS]),
            item("Restaurar padrão da placa-mãe", "rgb_restore") if state.can_restore_rgb or state.has_rgb_snapshot
            else MenuItem("Restaurar padrão (capture após boot)"),
        ])
    else:
        menu.append(MenuItem("RGB MS-ARGB não detectado"))
    menu.extend([MenuSeparator(), item("Sair", "exit")])
    return menu, actions


WM_TRAY = 0x8001
WM_APP_STATE_UPDATED = 0x8002
WM_CLOSE, WM_DESTROY = 0x10, 2
WM_LBUTTONUP, WM_RBUTTONUP = 0x202, 0x205
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
WNDPROC = ct.WINFUNCTYPE(ct.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class WNDCLASSEXW(ct.Structure):
    _fields_ = [
        ("cbSize", w.UINT), ("style", w.UINT), ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ct.c_int), ("cbWndExtra", ct.c_int), ("hInstance", w.HINSTANCE),
        ("hIcon", w.HICON), ("hCursor", w.HANDLE), ("hbrBackground", w.HBRUSH),
        ("lpszMenuName", w.LPCWSTR), ("lpszClassName", w.LPCWSTR), ("hIconSm", w.HICON),
    ]


class NOTIFYICONDATAW(ct.Structure):
    _fields_ = [
        ("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT), ("uFlags", w.UINT),
        ("uCallbackMessage", w.UINT), ("hIcon", w.HICON), ("szTip", w.WCHAR * 128),
        ("dwState", w.DWORD), ("dwStateMask", w.DWORD), ("szInfo", w.WCHAR * 256),
        ("uTimeout", w.UINT), ("szInfoTitle", w.WCHAR * 64), ("dwInfoFlags", w.DWORD),
        ("guidItem", Guid), ("hBalloonIcon", w.HICON),
    ]


def _user_api():
    u = ct.WinDLL("user32", use_last_error=True)
    bind(u.RegisterClassExW, w.WORD, ct.POINTER(WNDCLASSEXW))
    bind(u.UnregisterClassW, w.BOOL, w.LPCWSTR, w.HINSTANCE)
    bind(u.CreateWindowExW, w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
         ct.c_int, ct.c_int, ct.c_int, ct.c_int, w.HWND, w.HMENU, w.HINSTANCE, ct.c_void_p)
    bind(u.RegisterWindowMessageW, w.UINT, w.LPCWSTR)
    bind(u.DefWindowProcW, ct.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    bind(u.PostMessageW, w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    bind(u.PostQuitMessage, None, ct.c_int)
    bind(u.GetMessageW, ct.c_int, ct.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
    bind(u.TranslateMessage, w.BOOL, ct.POINTER(w.MSG))
    bind(u.DispatchMessageW, ct.c_ssize_t, ct.POINTER(w.MSG))
    bind(u.DestroyWindow, w.BOOL, w.HWND)
    bind(u.CreateIcon, w.HICON, w.HINSTANCE, ct.c_int, ct.c_int, w.BYTE, w.BYTE,
         ct.c_void_p, ct.c_void_p)
    bind(u.LoadIconW, w.HICON, w.HINSTANCE, ct.c_void_p)
    bind(u.DestroyIcon, w.BOOL, w.HICON)
    bind(u.CreatePopupMenu, w.HMENU)
    bind(u.AppendMenuW, w.BOOL, w.HMENU, w.UINT, ct.c_size_t, w.LPCWSTR)
    bind(u.DestroyMenu, w.BOOL, w.HMENU)
    bind(u.SetForegroundWindow, w.BOOL, w.HWND)
    bind(u.GetCursorPos, w.BOOL, ct.POINTER(w.POINT))
    bind(u.TrackPopupMenuEx, w.UINT, w.HMENU, w.UINT, ct.c_int, ct.c_int, w.HWND, ct.c_void_p)
    return u


def create_win32_menu(user, nodes):
    menu = user.CreatePopupMenu()
    if not menu:
        raise format_win32_error("CreatePopupMenu")
    try:
        for node in nodes:
            if isinstance(node, MenuSeparator):
                flags, key, label = 0x800, 0, None
            elif isinstance(node, SubMenu):
                flags, key, label = 0x10, create_win32_menu(user, node.children), node.label
            else:
                flags, key, label = 0 if node.enabled else 3, node.cmd_id, node.label
            if not user.AppendMenuW(menu, flags, key, label and label.replace("&", "&&")):
                error = format_win32_error("AppendMenuW")
                if isinstance(node, SubMenu):
                    user.DestroyMenu(key)
                raise error
        return menu
    except Exception:
        user.DestroyMenu(menu)
        raise


class Tray:
    def __init__(self, service):
        self.service = service
        self.u = _user_api()
        shell = ct.WinDLL("shell32", use_last_error=True)
        self.notify = bind(shell.Shell_NotifyIconW, w.BOOL, w.DWORD, ct.POINTER(NOTIFYICONDATAW))
        self.taskbar = self.u.RegisterWindowMessageW("TaskbarCreated")
        if not self.taskbar:
            raise format_win32_error("RegisterWindowMessageW")
        self.hwnd = None
        self.data = NOTIFYICONDATAW(cbSize=ct.sizeof(NOTIFYICONDATAW), uID=1,
                                    uFlags=7, uCallbackMessage=WM_TRAY)
        self.in_menu = False
        self._last_battery_refresh = float('-inf')

    def update(self):
        if self.hwnd:
            self.u.PostMessageW(self.hwnd, WM_APP_STATE_UPDATED, 0, 0)

    def _notify(self, command):
        self.data.szTip = build_tooltip(self.service.state)
        return self.notify(command, self.data)

    def _popup(self):
        point = w.POINT()
        if not self.u.GetCursorPos(point):
            return
        now = monotonic()
        if now - self._last_battery_refresh >= 3:
            self._last_battery_refresh = now
            self.service.submit(MenuAction("refresh_batteries"))
        nodes, actions = build_menu_spec(self.service.state)
        menu = create_win32_menu(self.u, nodes)
        try:
            self.u.SetForegroundWindow(self.hwnd)
            # TPM_RIGHTBUTTON | TPM_NONOTIFY | TPM_RETURNCMD
            key = self.u.TrackPopupMenuEx(menu, 0x182, point.x, point.y, self.hwnd, None)
            self.u.PostMessageW(self.hwnd, 0, 0, 0)
        finally:
            self.u.DestroyMenu(menu)
        if key in actions:
            if actions[key].kind == "exit":
                self.u.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
            else:
                self.service.submit(actions[key])

    def _proc(self, hwnd, msg, wp, lp):
        if msg == WM_TRAY:
            if lp in (WM_LBUTTONUP, WM_RBUTTONUP) and not self.in_menu:
                self.in_menu = True
                try:
                    self._popup()
                except OSError as error:
                    self.service.report_error(error)
                finally:
                    self.in_menu = False
        elif msg == self.taskbar:
            self._notify(NIM_ADD)
        elif msg == WM_APP_STATE_UPDATED:
            self._notify(NIM_MODIFY)
        elif msg == WM_CLOSE:
            self.u.PostQuitMessage(0)
        elif msg == WM_DESTROY:
            self.hwnd = None
            self.u.PostQuitMessage(0)
        else:
            return self.u.DefWindowProcW(hwnd, msg, wp, lp)
        return 0

    def run(self, instance):
        name = "DeskCtrlTray"
        callback = WNDPROC(self._proc)
        window = WNDCLASSEXW(cbSize=ct.sizeof(WNDCLASSEXW), lpfnWndProc=callback,
                             hInstance=instance, lpszClassName=name)
        if not self.u.RegisterClassExW(window):
            raise format_win32_error("RegisterClassExW")
        icon = None
        try:
            self.hwnd = self.u.CreateWindowExW(0, name, name, 0, 0, 0, 0, 0, None, None, instance, None)
            if not self.hwnd:
                raise format_win32_error("CreateWindowExW")
            # Monochrome screen silhouette with a transparent background.
            mask = bytes.fromhex("0000 0000 03c0 0180 7ffe 4002 4002 4002 4002 4002 4002 4002 4002 7ffe 0000 0000")
            icon = self.u.CreateIcon(instance, 16, 16, 1, 1, bytes(b ^ 255 for b in mask), mask)
            self.data.hIcon = icon or self.u.LoadIconW(None, 32512)
            self.data.hWnd = self.hwnd
            if not self._notify(NIM_ADD):
                raise format_win32_error("Shell_NotifyIconW")
            self.service.start(self.update)
            msg = w.MSG()
            while True:
                result = self.u.GetMessageW(msg, None, 0, 0)
                if result == -1:
                    raise format_win32_error("GetMessageW")
                if result == 0:
                    return int(msg.wParam)
                self.u.TranslateMessage(msg)
                self.u.DispatchMessageW(msg)
        finally:
            self.service.stop()
            if self.data.hWnd:
                self.notify(NIM_DELETE, self.data)
            if self.hwnd:
                self.u.DestroyWindow(self.hwnd)
            if icon:
                self.u.DestroyIcon(icon)
            self.u.UnregisterClassW(name, instance)
