"""Histórico de bateria em CSV (legível em qualquer planilha) + importação do TSV antigo."""

from __future__ import annotations

import contextlib
import csv
import io
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from desk_ctrl.config import PROJECT_ROOT, app_dir
from desk_ctrl.monitor import DeviceStatus

RETENTION_DAYS = 30
MIN_WRITE_INTERVAL_S = 15 * 60  # sem mudança de nível nem de carga, grava a cada 15 min
HEADER = ["timestamp", "device_id", "name", "level", "charging"]
TIME_FORMAT = "%Y-%m-%dT%H:%M:%S"
UTF8_BOM = b"\xef\xbb\xbf"

LEGACY_BT_PREFIX = "bt:"
LEGACY_TSV = PROJECT_ROOT / "_original" / "dados-WirelessBattery" / "battery_history.tsv"


@dataclass(frozen=True)
class Sample:
    time: datetime
    device_id: str
    name: str
    level: int
    charging: bool = False


def history_path() -> Path:
    return app_dir() / "historico.csv"


def _to_row(sample: Sample) -> list[str]:
    return [
        sample.time.strftime(TIME_FORMAT),
        sample.device_id,
        sample.name,
        str(sample.level),
        "1" if sample.charging else "0",
    ]


def _parse_line(line: str) -> list[list[str]]:
    """Uma linha física do CSV, isolada das outras; linha estragada vira lista vazia."""
    try:
        return list(csv.reader([line], strict=True))
    except csv.Error:
        return []


def _decode_lines(raw: bytes) -> str:
    """Texto do CSV decodificado linha a linha: UTF-8 quando a linha é UTF-8 válida, senão cp1252.

    O Excel salva em ANSI (cp1252) e o app grava em UTF-8, então um arquivo pode misturar os dois.
    Byte que nem cp1252 mapeia vira U+FFFD só naquele caractere; a linha inteira não se perde.
    """
    if raw.startswith(UTF8_BOM):
        raw = raw[len(UTF8_BOM) :]
    lines: list[str] = []
    for line in raw.split(b"\n"):
        try:
            lines.append(line.decode("utf-8"))
        except UnicodeDecodeError:
            lines.append(line.decode("cp1252", errors="replace"))
    return "\n".join(lines)


def _from_row(row: list[str]) -> Sample | None:
    try:
        time_text, device_id, name, level_text, charging_text = row[:5]
        level = int(level_text)
        if not device_id or not 0 <= level <= 100:
            return None
        return Sample(
            datetime.strptime(time_text, TIME_FORMAT), device_id, name, level, charging_text == "1"
        )
    except ValueError:
        return None  # inclui cabeçalho, linhas curtas (unpack) e números inválidos


class HistoryStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or history_path()

    def append(self, samples: list[Sample]) -> None:
        if not samples:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new_file = not self.path.exists() or self.path.stat().st_size == 0
        # BOM só ao criar: faz o Excel abrir o UTF-8 certo; no append ele não pode se repetir.
        encoding = "utf-8-sig" if new_file else "utf-8"
        with self.path.open("w" if new_file else "a", encoding=encoding, newline="") as handle:
            writer = csv.writer(handle)
            if new_file:
                writer.writerow(HEADER)
            elif not self._ends_with_newline():
                handle.write("\r\n")  # linha cortada (queda de energia): não colar nela
            writer.writerows(_to_row(s) for s in samples)

    def _ends_with_newline(self) -> bool:
        """Diz se o último byte é quebra de linha. O arquivo não pode estar vazio."""
        with self.path.open("rb") as handle:
            handle.seek(-1, io.SEEK_END)
            return handle.read(1) in (b"\n", b"\r")

    def read(self, since: datetime | None = None) -> list[Sample]:
        """Amostras em ordem de tempo; linhas inválidas são ignoradas.

        Cada linha é decodificada como UTF-8 e, se não for UTF-8 válida, como cp1252 (CSV salvo em
        ANSI pelo Excel, com acentos); byte sem mapeamento vira "�" só naquele caractere. Assim um
        arquivo misto preserva todas as linhas e o app não cai por causa de acento.
        CSV malformado (por exemplo uma aspa sem fechar, que engoliria o resto do arquivo num
        campo só) é relido linha a linha: só a linha estragada se perde, e a poda seguinte
        regrava o arquivo já consertado.
        """
        try:
            text = _decode_lines(self.path.read_bytes())
        except OSError:
            return []
        try:
            rows = list(csv.reader(io.StringIO(text, newline=""), strict=True))
        except csv.Error:
            rows = [row for line in text.splitlines() for row in _parse_line(line)]
        samples = [s for row in rows if (s := _from_row(row)) is not None]
        if since is not None:
            samples = [s for s in samples if s.time >= since]
        samples.sort(key=lambda s: s.time)
        return samples

    def last_samples(self) -> dict[str, Sample]:
        return {s.device_id: s for s in self.read()}  # em ordem: a última de cada id vence

    def prune(self, now: datetime, days: int = RETENTION_DAYS) -> int:
        """Remove o que é mais antigo que `days`. Devolve quantas linhas saíram."""
        samples = self.read()
        keep = [s for s in samples if s.time >= now - timedelta(days=days)]
        removed = len(samples) - len(keep)
        if removed == 0:
            return 0
        tmp = self.path.with_suffix(".tmp")
        try:
            with tmp.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(HEADER)
                writer.writerows(_to_row(s) for s in keep)
            tmp.replace(self.path)
        except OSError:  # CSV aberto no Excel, por exemplo: fica como estava
            with contextlib.suppress(OSError):
                tmp.unlink()
            raise
        return removed


class HistoryRecorder:
    """Decide o que gravar a cada leitura: só dados novos, e só quando mudam ou a cada 15 min."""

    def __init__(self, store: HistoryStore, min_interval_s: int = MIN_WRITE_INTERVAL_S) -> None:
        self._store = store
        self._min_interval = timedelta(seconds=min_interval_s)
        self._last = store.last_samples()
        self._pruned_on: date | None = None  # último dia visto; a partida já podou o dela

    def _prune_daily(self, now: datetime) -> None:
        """Poda quando o dia vira com o app aberto; relógio para trás só acerta o dia."""
        previous, self._pruned_on = self._pruned_on, now.date()
        if previous is None or now.date() <= previous:
            return
        try:
            self._store.prune(now)
        except OSError:
            pass  # arquivo em uso: a poda fica para o dia seguinte

    def record(self, statuses: list[DeviceStatus]) -> int:
        awake = [s for s in statuses if not s.asleep]
        if awake:
            self._prune_daily(max(s.last_seen for s in awake))
        rows: list[Sample] = []
        for status in awake:  # leitura velha (dormindo) inventaria um ponto no gráfico
            device = status.device
            last = self._last.get(device.id)
            if (
                last is None
                or (device.level, device.charging) != (last.level, last.charging)
                or status.last_seen - last.time >= self._min_interval
            ):
                rows.append(
                    Sample(status.last_seen, device.id, device.name, device.level, device.charging)
                )
        if not rows:
            return 0
        try:
            self._store.append(rows)
        except OSError:
            return 0  # histórico é secundário: erro de disco não derruba o app
        for sample in rows:
            self._last[sample.device_id] = sample
        return len(rows)


# --- Importação do app antigo -------------------------------------------------------------


def _parse_tsv_line(line: str) -> Sample | None:
    """`epoch<TAB>id em UTF-32BE hexadecimal<TAB>nível<TAB>carregando`."""
    try:
        epoch, hex_id, level_text, charging_text = line.rstrip("\r\n").split("\t")[:4]
        device_id = bytes.fromhex(hex_id).decode("utf-32-be")
        level = int(level_text)
        # O app antigo identificava o Bluetooth por GUID (`bt:{...}`); o atual usa o MAC.
        if not device_id or device_id.startswith(LEGACY_BT_PREFIX) or not 0 <= level <= 100:
            return None
        return Sample(
            datetime.fromtimestamp(int(epoch)), device_id, device_id, level, charging_text == "1"
        )
    except (ValueError, OSError, OverflowError):
        return None


def import_tsv(
    tsv_path: Path, store: HistoryStore, now: datetime | None = None, days: int = RETENTION_DAYS
) -> int:
    """Copia o TSV antigo para o CSV (só o que cabe na retenção). Devolve as linhas importadas.

    Idempotente: amostra com o mesmo horário e dispositivo já presente no CSV não é regravada,
    então repetir a importação (marcador que não chegou a ser gravado) não duplica nada.
    """
    now = now or datetime.now()
    limit = now - timedelta(days=days)
    # Byte inválido vira "�" e a linha cai no parser como inválida, em vez de derrubar a partida.
    with tsv_path.open(encoding="utf-8", errors="replace") as handle:
        samples = [s for line in handle if (s := _parse_tsv_line(line)) and s.time >= limit]
    existing = {(s.time, s.device_id) for s in store.read(since=limit)}
    new = [s for s in samples if (s.time, s.device_id) not in existing]
    store.append(new)
    return len(new)


def import_legacy_once(
    tsv_path: Path, store: HistoryStore, now: datetime | None = None
) -> int | None:
    """Importa uma única vez. None se não há TSV ou já foi importado antes."""
    marker = store.path.with_name("tsv-importado.txt")
    if marker.exists() or not tsv_path.exists():
        return None
    try:
        count = import_tsv(tsv_path, store, now)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(f"Importado de {tsv_path}: {count} linhas\n", encoding="utf-8")
    except (OSError, ValueError):  # histórico é secundário: nada aqui pode impedir a partida
        return None
    return count


def start_history(
    store: HistoryStore | None = None,
    now: datetime | None = None,
    legacy_tsv: Path = LEGACY_TSV,
) -> tuple[HistoryStore, HistoryRecorder]:
    """Na partida do app: poda o antigo, importa o TSV (uma vez) e abre o gravador."""
    store = store or HistoryStore()
    try:
        store.prune(now or datetime.now())
    except OSError:
        pass  # arquivo em uso: a poda fica para a próxima partida
    import_legacy_once(legacy_tsv, store, now)
    return store, HistoryRecorder(store)
