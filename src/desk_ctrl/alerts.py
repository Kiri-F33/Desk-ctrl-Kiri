"""Alertas de bateria baixa: um aviso ao cruzar o limite, rearmado ao recarregar acima dele."""

from __future__ import annotations

from dataclasses import dataclass

from desk_ctrl.battery import Device
from desk_ctrl.monitor import DeviceStatus


@dataclass(frozen=True)
class Alert:
    device: Device
    threshold: int

    @property
    def title(self) -> str:
        return "Bateria baixa"

    @property
    def text(self) -> str:
        return f"{self.device.name}: {self.device.level}% (limite {self.threshold}%)"


class AlertTracker:
    """Guarda quais dispositivos já foram avisados.

    - Avisa quando o nível chega ao limite ou abaixo e o dispositivo ainda não foi avisado.
    - Rearma quando uma leitura nova mostra o nível acima do limite.
    - Leitura velha (dispositivo dormindo) não avisa nem rearma; carregando não avisa.
    """

    def __init__(self) -> None:
        self._alerted: set[str] = set()

    def check(self, statuses: list[DeviceStatus], threshold: int) -> list[Alert]:
        alerts: list[Alert] = []
        for status in statuses:
            if status.asleep:
                continue
            device = status.device
            if device.level > threshold:
                self._alerted.discard(device.id)
            elif device.id not in self._alerted and not device.charging:
                self._alerted.add(device.id)
                alerts.append(Alert(device, threshold))
        return alerts
