"""Declarative menu and Windows notification area host."""

import ctypes as ct
from ctypes import wintypes as w
from dataclasses import dataclass, field

from .battery_common import BatteryReading

from .monitors_ddcci import MonitorInfo
from .rgb_ms_argb import COLOR_MODES, RGB_MODES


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
    rgb_blocked: bool = False  # outro programa (o serviço da ASUS) controla as luzes
    rgb_modes: tuple = RGB_MODES  # os do controlador encontrado
    rgb_color_modes: frozenset = COLOR_MODES
    rgb_dims_every_mode: bool = True  # False: brilho só nos modos de uma cor
    finding_monitors: bool = False  # ainda na 1ª leitura: "procurando", não "nenhum"
    finding_batteries: bool = False
    features: tuple = ()  # FeatureReading dos recursos DDC/CI escolhidos
    capabilities: dict = field(default_factory=dict)  # monitor -> {código VCP: valores}


@dataclass(frozen=True)
class MenuAction:
    kind: str
    value: object = None
    device_name: str | None = None


WM_TRAY = 0x8001
WM_APP_STATE_UPDATED = 0x8002
WM_CLOSE, WM_DESTROY = 0x10, 2
WM_LBUTTONUP, WM_RBUTTONUP = 0x202, 0x205
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
WNDPROC = ct.WINFUNCTYPE(ct.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
