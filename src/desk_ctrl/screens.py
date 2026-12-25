"""Os monitores ligados agora, para o Ambilight copiar o escolhido."""

import ctypes as ct
from contextlib import contextmanager
from dataclasses import dataclass

from .monitors_ddcci import MONITORINFOEXW, Win32DdcCiBackend
from .win32_common import bind


@dataclass(frozen=True)
class Screen:
    key: str  # caminho estável do monitor, o mesmo de `MonitorInfo.monitor_id`
    device: str  # como `\\.\DISPLAY2`
    name: str
    rect: tuple[int, int, int, int]  # x, y, largura e altura em pontos físicos
    primary: bool


@contextmanager
def physical_points():
    """Nesta thread, o Windows fala em pontos físicos: com escala, viriam encolhidos."""
    try:
        user = ct.WinDLL("user32", winmode=0x800)
        set_context = bind(user.SetThreadDpiAwarenessContext, ct.c_void_p, ct.c_void_p)
    except (AttributeError, OSError):
        set_context = None
    old = set_context(ct.c_void_p(-4)) if set_context else None  # por monitor, versão 2
    try:
        yield
    finally:
        if old:
            set_context(old)


def screens() -> tuple[Screen, ...]:
    """O principal primeiro; vazio se o Windows recusar."""
    found = []
    try:
        with physical_points():
            windows = Win32DdcCiBackend()
            for handle, device, primary, name, path in windows.displays():
                info = MONITORINFOEXW(cbSize=ct.sizeof(MONITORINFOEXW))
                if not windows.info(handle, info):
                    continue
                area = info.rcMonitor
                rect = area.left, area.top, area.right - area.left, area.bottom - area.top
                found.append(Screen(path or device, device, name or device, rect, primary))
    except (AttributeError, OSError):
        return ()
    return tuple(sorted(found, key=lambda s: (not s.primary, s.rect)))


def pick(key: str, found: tuple[Screen, ...]) -> Screen | None:
    """O monitor escolhido; se não está ligado (ou não há escolha), o principal."""
    chosen = next((s for s in found if key and s.key == key), None)
    main = next((s for s in found if s.primary), found[0] if found else None)
    return chosen or main
