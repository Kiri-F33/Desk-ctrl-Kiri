"""Configurações do app, guardadas em JSON em %APPDATA%\\<DATA_DIR_NAME> (ver `identity`)."""

from __future__ import annotations

import contextlib
import copy
import json
import os
import shutil
import threading
import time
import unicodedata
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from desk_ctrl.battery import ICON_KINDS
from desk_ctrl.identity import DATA_DIR_NAME, OLD_APP_NAME
from desk_ctrl.motion_blocks import clean_motions

PROJECT_ROOT = Path(__file__).resolve().parent.parent

MODE_TRAY = "tray"
MODE_TASKBAR = "taskbar"
MODES = (MODE_TASKBAR,)  # "tray" saiu: quem tinha essa escolha volta ao widget

VISUAL_MODERNO = "moderno"
VISUAL_CLASSICO = "classico"
VISUALS = (VISUAL_MODERNO, VISUAL_CLASSICO)
DEFAULT_VISUAL = VISUAL_MODERNO

PANEL_NOVO = "novo"
PANEL_CLASSICO = "classico"  # o painel de até a versão 0.1.9
PANELS = (PANEL_NOVO, PANEL_CLASSICO)

INTERVAL_MIN_S, INTERVAL_MAX_S = 1, 3600
THRESHOLD_MIN, THRESHOLD_MAX = 5, 50
ALIAS_MAX = 40  # caracteres de um apelido


@dataclass
class Config:
    start_with_windows: bool = False
    interval_s: int = 300
    alert_threshold: int = 20
    mode: str = MODE_TASKBAR  # como o app original: dispositivos dentro da barra
    show_asleep: bool = True
    aliases: dict[str, str] = field(default_factory=dict)  # id do dispositivo -> apelido
    icons: dict[str, str] = field(default_factory=dict)  # id -> tipo do ícone; ausente = automático
    off_bar: list[str] = field(default_factory=list)  # ids que o usuário tirou da barra
    visual: str = DEFAULT_VISUAL  # aparência da interface: um de VISUALS
    panel_style: str = PANEL_NOVO  # o painel que abre no clique: um de PANELS
    follow_translucenttb: bool = True  # fundo do painel (só no Moderno) segue o TranslucentTB
    dualsense_battery: bool = False  # põe o controle no modo completo para ler a bateria sem fio
    lite_mode: bool = False  # sem nenhuma animação
    motions: dict[str, str] = field(default_factory=dict)  # bloco -> animação; ausente = padrão
    show_history: bool = True  # aba Histórico no painel; a gravação continua mesmo desligada
    check_updates: bool = True  # pergunta ao GitHub, uma vez por dia, se há versão nova
    altsnap_enabled: bool = False  # mantém o AltSnap aberto (mover janelas com Alt)


def app_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / DATA_DIR_NAME


# O Python da Microsoft Store redireciona %APPDATA% para dentro do pacote dele; o .exe grava no
# %APPDATA% real. Ao abrir, o .exe copia de lá os dados que ainda não tem.
STORE_PYTHON_DATA_GLOB = f"PythonSoftwareFoundation.Python.*/LocalCache/Roaming/{DATA_DIR_NAME}"
MIGRATED_FILES = (
    "config.json",
    "monitores.json",
    "ultimo-brilho.json",
    "rgb_aura.json",
    "historico.csv",
    "cores.json",
    "tsv-importado.txt",
)


def store_python_dirs(local_appdata: Path | None = None) -> list[Path]:
    base = local_appdata or Path(os.environ.get("LOCALAPPDATA") or Path.home())
    return sorted((base / "Packages").glob(STORE_PYTHON_DATA_GLOB))


def _copy_whole(origin: Path, destination: Path) -> None:
    """Copia por um temporário só seu: o destino aparece inteiro ou não aparece."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Sem tempfile: numa pasta que nega criar arquivos, o do Windows tenta nomes sem fim.
    tmp = destination.with_name(f"{destination.name}.{uuid.uuid4().hex}.copiando")
    try:
        _retry(lambda: shutil.copy2(origin, tmp))
        _retry(lambda: tmp.replace(destination))
    except OSError:
        with contextlib.suppress(OSError):
            tmp.chmod(0o600)  # a cópia herda o "somente leitura", que impede apagar
            tmp.unlink()
        raise


def migrate_store_python_data(
    target: Path | None = None, sources: list[Path] | None = None
) -> list[str]:
    """Copia config, histórico e cores do Python da Store; nunca sobrescreve.

    Um arquivo que falha não impede os outros. Devolve o que copiou.
    """
    target = target or app_dir()
    copied: list[str] = []
    for source in store_python_dirs() if sources is None else sources:
        for name in MIGRATED_FILES:
            origin, destination = source / name, target / name
            try:
                if origin.is_file() and not destination.exists():
                    _copy_whole(origin, destination)
                    copied.append(name)
            except OSError:
                # A origem fica intacta. A próxima partida tenta de novo, mas só se o app ainda
                # não tiver criado o arquivo dele no destino.
                continue
    return copied


def migrate_old_name_data() -> list[str]:
    """Copia as configurações da pasta do nome anterior; a pasta antiga fica como está."""
    target = app_dir()
    return migrate_store_python_data(target, [target.with_name(OLD_APP_NAME)])


def config_path() -> Path:
    return app_dir() / "config.json"


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


_ZWJ = "\u200d"  # liga as partes de um emoji composto
# O Unicode classifica como letra ou símbolo, mas são desenhados em branco.
_BLANK = set("\u115f\u1160\u3164\uffa0\u2800")


def _emoji_part(char: str) -> bool:
    return char == "\ufe0f" or unicodedata.category(char) in ("So", "Sk")


def _keep_char(text: str, i: int) -> bool:
    char = text[i]
    if char == _ZWJ:  # só entre partes de emoji
        return 0 < i < len(text) - 1 and _emoji_part(text[i - 1]) and _emoji_part(text[i + 1])
    return char not in _BLANK and unicodedata.category(char) not in ("Cc", "Cf", "Cs")


def clean_alias(text: str) -> str:
    """Apelido sem espaços sobrando nem caracteres invisíveis, com até ALIAS_MAX caracteres.

    Devolve "" se não sobrar nada visível (só espaços, acentos soltos, formatação).
    """
    text = " ".join(text.split())
    text = "".join(c for i, c in enumerate(text) if _keep_char(text, i))
    text = " ".join(text.split())[:ALIAS_MAX].rstrip(_ZWJ + " ")
    visible = any(unicodedata.category(c)[0] in "LNPS" for c in text)
    return text if visible else ""


def _clean_aliases(value: object) -> dict[str, str]:
    """Só pares texto -> texto com apelido não vazio; sempre um dict novo."""
    if not isinstance(value, dict):
        return {}
    aliases: dict[str, str] = {}
    for device_id, text in value.items():
        if isinstance(device_id, str) and device_id and isinstance(text, str):
            alias = clean_alias(text)
            if alias:
                aliases[device_id] = alias
    return aliases


def _clean_icons(value: object) -> dict[str, str]:
    """Só pares id -> tipo conhecido; o resto é Automático (fica de fora)."""
    if not isinstance(value, dict):
        return {}
    return {
        device_id: kind
        for device_id, kind in value.items()
        if isinstance(device_id, str) and device_id and isinstance(kind, str) and kind in ICON_KINDS
    }


def _clean_ids(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(key for key in value if isinstance(key, str) and key))


def from_dict(data: object) -> Config:
    """Monta a Config aceitando só campos conhecidos e do tipo certo; o resto vira padrão."""
    cfg = Config()
    if not isinstance(data, dict):
        return cfg
    cfg.aliases = _clean_aliases(data.get("aliases"))
    cfg.icons = _clean_icons(data.get("icons"))
    cfg.off_bar = _clean_ids(data.get("off_bar"))
    cfg.motions = clean_motions(data.get("motions"))
    for f in fields(Config):
        if f.name in ("aliases", "icons", "off_bar", "motions"):
            continue
        value = data.get(f.name)
        default = getattr(cfg, f.name)
        if isinstance(default, bool):
            if isinstance(value, bool):
                setattr(cfg, f.name, value)
        elif isinstance(default, int):
            if isinstance(value, int) and not isinstance(value, bool):
                setattr(cfg, f.name, value)
        elif isinstance(value, type(default)):
            setattr(cfg, f.name, value)
    cfg.interval_s = _clamp(cfg.interval_s, INTERVAL_MIN_S, INTERVAL_MAX_S)
    cfg.alert_threshold = _clamp(cfg.alert_threshold, THRESHOLD_MIN, THRESHOLD_MAX)
    if cfg.mode not in MODES:
        cfg.mode = MODE_TASKBAR
    if cfg.visual not in VISUALS:
        cfg.visual = DEFAULT_VISUAL
    if cfg.panel_style not in PANELS:
        cfg.panel_style = PANEL_NOVO
    return cfg


_RETRIES, _RETRY_WAIT_S = 5, 0.04  # antivírus ou outro processo segurando o arquivo
_lock = threading.RLock()  # leitura (thread do laço) e gravação (interface) não se cruzam
_last_good: dict[Path, Config] = {}


def _retry[T](action: Callable[[], T]) -> T:
    for _ in range(_RETRIES - 1):
        try:
            return action()
        except PermissionError:
            time.sleep(_RETRY_WAIT_S)
    return action()


def _parse(raw: bytes) -> dict | None:
    """O objeto JSON do arquivo, ou None se o conteúdo não servir."""
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def reread_config(path: Path | None = None) -> Config | None:
    """Config do arquivo; None se ele não existe ou é inválido. Arquivo ilegível levanta OSError."""
    path = path or config_path()
    with _lock:
        try:
            data = _parse(_retry(path.read_bytes))
        except FileNotFoundError:
            data = None
        if data is None:
            _last_good.pop(path, None)
            return None
        cfg = from_dict(data)
        _last_good[path] = copy.deepcopy(cfg)
        return cfg


def load_config(path: Path | None = None) -> Config:
    """Nunca levanta: sem arquivo ou com arquivo inválido, o padrão; ilegível, a última boa."""
    path = path or config_path()
    with _lock:
        try:
            return reread_config(path) or Config()
        except OSError:
            return copy.deepcopy(_last_good.get(path, Config()))


def _backup_if_invalid(path: Path) -> None:
    """Guarda `config.json.invalido` (2, 3...) antes que a gravação apague o conteúdo."""
    try:
        raw = _retry(path.read_bytes)
    except FileNotFoundError:
        return
    if _parse(raw) is not None:
        return
    number = 1
    while True:
        backup = path.with_name(f"{path.name}.invalido{number if number > 1 else ''}")
        if not backup.exists():
            backup.write_bytes(raw)
            return
        if backup.read_bytes() == raw:  # já guardado: salvar de novo não cria outra cópia
            return
        number += 1


def save_config(cfg: Config, path: Path | None = None) -> None:
    path = path or config_path()
    text = json.dumps(asdict(from_dict(asdict(cfg))), indent=2)
    tmp = path.with_suffix(".tmp")
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        _backup_if_invalid(path)
        _retry(lambda: tmp.write_text(text, encoding="utf-8"))
        _retry(lambda: tmp.replace(path))
