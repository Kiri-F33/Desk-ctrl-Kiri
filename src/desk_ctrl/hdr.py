"""Ler e trocar o HDR do Windows de cada monitor. Roda na thread de E/S, nunca na interface."""

import ctypes as ct

from desk_ctrl.monitors_ddcci import DISPLAYCONFIG_DEVICE_INFO_HEADER, U32

# Pedidos do `DisplayConfigGetDeviceInfo`/`SetDeviceInfo` (wingdi.h)
GET_ADVANCED_COLOR_INFO, SET_ADVANCED_COLOR_STATE = 9, 10
GET_ADVANCED_COLOR_INFO_2, SET_HDR_STATE = 15, 16  # Windows 11 24H2 em diante
HDR_SUPPORTED = 1 << 4  # consulta 15: highDynamicRangeSupported
HDR_MODE = 2  # consulta 15: activeColorMode (0 SDR, 1 cores amplas, 2 HDR)


class AdvancedColorInfo(ct.Structure):
    _fields_ = [("header", DISPLAYCONFIG_DEVICE_INFO_HEADER), ("flags", U32), ("encoding", U32),
                ("bits", U32)]  # fmt: skip


class AdvancedColorInfo2(ct.Structure):
    """Windows 11 24H2: separa HDR de "gerenciar cores automaticamente", que não tem brilho SDR."""

    _fields_ = [("header", DISPLAYCONFIG_DEVICE_INFO_HEADER), ("flags", U32), ("encoding", U32),
                ("bits", U32), ("mode", U32)]  # fmt: skip


class _SetColorState(ct.Structure):
    _fields_ = [("header", DISPLAYCONFIG_DEVICE_INFO_HEADER), ("flags", U32)]  # bit 0: ligar


class WindowsHdr:
    def __init__(self, windows):
        self._windows = windows  # o `FullBackend`: acha o monitor e fala com o Windows

    def read(self, device: str) -> bool | None:
        """Se o HDR está ligado; None se o monitor não aceita (ou está duplicado ou sumiu)."""
        targets = self._windows._targets(device)
        # Tela duplicada é um nome só para dois monitores: não dá para saber qual trocar.
        return self._state(targets[0])[0] if len(targets) == 1 else None

    def write(self, device: str, on: bool) -> None:
        targets = self._windows._targets(device)
        if not targets:
            raise OSError("O monitor não está disponível")
        if len(targets) > 1:
            raise OSError("A tela está duplicada: pare de duplicar para trocar o HDR")
        current, request_kind = self._state(targets[0])
        if current is None:  # o pedido 10 ligaria cores amplas num monitor sem HDR
            raise OSError("O Windows diz que este monitor não aceita HDR")
        request = self._windows._request(request_kind, _SetColorState(flags=int(on)), targets[0])
        if self._windows.set_device(request.header):
            raise OSError(f"O Windows recusou {'ligar' if on else 'desligar'} o HDR")

    def _state(self, target) -> tuple[bool | None, int]:
        """(estado do HDR, pedido que o troca nesta versão do Windows)."""
        newer = self._windows._request(GET_ADVANCED_COLOR_INFO_2, AdvancedColorInfo2(), target)
        if not self._windows.device(newer.header):
            on = newer.mode == HDR_MODE if newer.flags & HDR_SUPPORTED else None
            return on, SET_HDR_STATE
        color = self._windows._request(GET_ADVANCED_COLOR_INFO, AdvancedColorInfo(), target)
        # bit 0: aceita cores avançadas; bit 2: só a gama ampla; bit 3: desativado à força
        if self._windows.device(color.header) or color.flags & 0b1101 != 0b0001:
            return None, SET_ADVANCED_COLOR_STATE
        return bool(color.flags & 0b0010), SET_ADVANCED_COLOR_STATE
