"""Estado dos dispositivos entre leituras (quem está ativo e quem está dormindo)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from desk_ctrl.battery import Device

MAX_DEVICES = 7
FORGET_AFTER = timedelta(hours=24)  # dormindo há mais que isso sai da lista e libera a vaga


@dataclass(frozen=True)
class DeviceStatus:
    device: Device  # última leitura conhecida
    last_seen: datetime
    asleep: bool = False  # True: não respondeu na última leitura; `device.level` é antigo


NBSP = " "  # espaço que não quebra a linha: a data e a hora nunca se separam


def last_seen_phrase(last_seen: datetime, now: datetime | None = None) -> str:
    """Quando foi a leitura, como frase: `às 21:14` se foi hoje, `em 03/12 às 21:15` se não."""
    now = now or datetime.now()
    hour = f"às{NBSP}{last_seen:%H:%M}"
    if last_seen.date() == now.date():
        return hour
    return f"em{NBSP}{last_seen:%d/%m} {hour}"


def state_text(status: DeviceStatus, now: datetime | None = None) -> str:
    """O estado, com as mesmas palavras em todas as telas (minúsculas); vazio se é o normal."""
    if status.asleep:
        when = last_seen_phrase(status.last_seen, now)
        return f"dormindo · última leitura {status.device.level}% {when}"
    return "carregando" if status.device.charging else ""


def detail_line(status: DeviceStatus, now: datetime | None = None) -> str:
    """`via · estado`: `2.4 GHz · carregando`. Sem via nem estado, vazio."""
    return " · ".join(part for part in (status.device.via, state_text(status, now)) if part)


def status_summary(status: DeviceStatus, now: datetime | None = None) -> str:
    """Linha das dicas (bandeja e widget): `Mouse: 97% · 2.4 GHz · carregando`.

    Dormindo, a leitura vem dentro do estado, então o percentual não se repete.
    """
    device = status.device
    parts = [] if status.asleep else [f"{device.level}%"]
    parts.append(detail_line(status, now))
    return f"{device.name}: " + " · ".join(part for part in parts if part)


class Monitor:
    """Junta leituras sucessivas. A ordem é a da primeira vez que cada dispositivo apareceu."""

    def __init__(self, forget_after: timedelta = FORGET_AFTER) -> None:
        self._known: dict[str, DeviceStatus] = {}
        # Quando o app notou que cada um dormiu. O tempo para esquecer conta daqui, e não da
        # última leitura: um PC que hibernou por dois dias não apaga a lista ao acordar.
        self._asleep_since: dict[str, datetime] = {}
        self._forget_after = forget_after

    def update(
        self, devices: list[Device], now: datetime, attached: Sequence[str] | None = None
    ) -> None:
        """`attached`: quem está ligado ao PC, na ordem de exibição (None: não se sabe).

        Quem não responde mas continua ligado está dormindo; quem saiu do PC some da lista.
        """
        seen = {d.id for d in devices}
        for key, status in self._known.items():
            if key not in seen and not status.asleep:
                self._put_to_sleep(key, status, now)
        for device in devices:
            self._known[device.id] = DeviceStatus(device, now)
            self._asleep_since.pop(device.id, None)
        self._forget_stale(now)
        if attached is not None:
            for key in [k for k in self._known if k not in attached]:
                self.forget(key)
            self._known = {k: self._known[k] for k in attached if k in self._known}

    def mark_all_asleep(self, now: datetime) -> bool:
        """Leitura falhou: ninguém foi visto agora. True se a lista mudou (dormiu ou saiu)."""
        changed = False
        for key, status in self._known.items():
            if not status.asleep:
                self._put_to_sleep(key, status, now)
                changed = True
        forgotten = self._forget_stale(now)
        return changed or forgotten

    def _put_to_sleep(self, key: str, status: DeviceStatus, now: datetime) -> None:
        self._known[key] = DeviceStatus(status.device, status.last_seen, asleep=True)
        self._asleep_since[key] = now

    def _forget_stale(self, now: datetime) -> bool:
        """Esquece quem dorme há `forget_after` ou mais. Se voltar a responder, reaparece no fim."""
        stale = [
            key
            for key, status in self._known.items()
            if status.asleep
            and now - self._asleep_since.get(key, status.last_seen) >= self._forget_after
        ]
        for key in stale:
            self.forget(key)
        return bool(stale)

    def statuses(self, show_asleep: bool = True) -> list[DeviceStatus]:
        """Até MAX_DEVICES, na ordem de chegada.

        Se faltar vaga, quem responde tem prioridade: saem primeiro os dormindo de leitura mais
        antiga. Assim um dispositivo que voltou depois de esquecido (e entrou no fim da ordem)
        não fica sem ícone nem alerta por causa de outro que está dormindo.
        """
        items = [s for s in self._known.values() if show_asleep or not s.asleep]
        if len(items) > MAX_DEVICES:
            awake = sum(not s.asleep for s in items)
            asleep = sorted((s for s in items if s.asleep), key=lambda s: s.last_seen, reverse=True)
            keep = {s.device.id for s in asleep[: max(0, MAX_DEVICES - awake)]}
            items = [s for s in items if not s.asleep or s.device.id in keep]
        return items[:MAX_DEVICES]

    def forget(self, device_id: str) -> None:
        self._known.pop(device_id, None)
        self._asleep_since.pop(device_id, None)
