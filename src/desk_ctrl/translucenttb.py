"""Leitura (só leitura) do settings.json do TranslucentTB e o estado da tela.

O formato e as regras seguem o código do TranslucentTB 2026.4 (`Common/config`,
`taskbarattributeworker.cpp`). Nada aqui grava na pasta do TranslucentTB, nem toca o Windows:
a enumeração das janelas fica em `screen_windows.py`, e este módulo só recebe a lista pronta.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

Rgba = tuple[int, int, int, int]

STORE_GLOB = "Packages/28017CharlesMilette.TranslucentTB_*/RoamingState/settings.json"
SETTINGS_NAME = "settings.json"
ACCENTS = ("normal", "opaque", "clear", "blur", "acrylic")

# Janelas do próprio shell: o TranslucentTB não as trata como janela do usuário.
_SHELL_CLASSES = frozenset(
    {"Windows.UI.Core.CoreWindow", "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}
)


@dataclass(frozen=True)
class Appearance:
    accent: str = "normal"
    color: Rgba = (0, 0, 0, 0)


@dataclass(frozen=True)
class Rule:
    kind: str  # "window_class" | "process_name" | "window_title"
    key: str
    appearance: Appearance


@dataclass(frozen=True)
class RuledAppearance:
    enabled: bool
    appearance: Appearance
    rules: tuple[Rule, ...] = ()


@dataclass(frozen=True)
class IgnoredWindows:
    window_class: tuple[str, ...] = ()
    window_title: tuple[str, ...] = ()
    process_name: tuple[str, ...] = ()


@dataclass(frozen=True)
class Settings:
    desktop: Appearance = Appearance("clear")
    visible: RuledAppearance = field(
        default_factory=lambda: RuledAppearance(False, Appearance("clear"))
    )
    maximized: RuledAppearance = field(
        default_factory=lambda: RuledAppearance(False, Appearance("acrylic"))
    )
    ignored: IgnoredWindows = IgnoredWindows()


@dataclass(frozen=True)
class WindowInfo:
    """Uma janela como o Windows a descreve, em ordem de z (a primeira da lista é a mais alta)."""

    monitor: int
    maximized: bool
    minimized: bool
    visible: bool
    cloaked: bool
    tool_window: bool
    no_activate: bool
    app_window: bool
    top_level: bool
    class_name: str
    title: str
    process_name: str  # só o nome do arquivo (code.exe)
    foreground: bool = False


# --- leitura ------------------------------------------------------------------------------


class _Invalid(Exception):
    pass


def parse_color(text: object) -> Rgba | None:
    """`#RGB`, `#RGBA`, `#RRGGBB` ou `#RRGGBBAA` (alfa por último, como no TranslucentTB)."""
    if not isinstance(text, str):
        return None
    text = text.strip()
    digits = text[1:]
    if not text.startswith("#") or len(digits) not in (3, 4, 6, 8):
        return None
    if any(c not in "0123456789abcdefABCDEF" for c in digits):
        return None
    if len(digits) <= 4:
        digits = "".join(c * 2 for c in digits)
    values = [int(digits[i : i + 2], 16) for i in range(0, len(digits), 2)]
    if len(values) == 3:
        values.append(255)
    return (values[0], values[1], values[2], values[3])


def _strip_json(text: str) -> str:
    """Tira comentários `//` e `/* */` e vírgulas sobrando, sem mexer dentro de textos."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i : j + 1])
            i = j + 1
        elif text.startswith("//", i):
            while i < n and text[i] not in "\r\n":
                i += 1
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end < 0:
                raise _Invalid  # comentário que não fecha: o TranslucentTB recusa o arquivo
            i = end + 2
            out.append(" ")
        else:
            out.append(c)
            i += 1
    cleaned = "".join(out)
    # vírgula antes de } ou ]: o TranslucentTB aceita (kParseTrailingCommasFlag)
    result: list[str] = []
    i, n = 0, len(cleaned)
    while i < n:
        c = cleaned[i]
        if c == '"':
            j = i + 1
            while j < n and cleaned[j] != '"':
                j += 2 if cleaned[j] == "\\" else 1
            result.append(cleaned[i : j + 1])
            i = j + 1
            continue
        if c == ",":
            j = i + 1
            while j < n and cleaned[j] in " \t\r\n":
                j += 1
            if j < n and cleaned[j] in "}]":
                i += 1
                continue
        result.append(c)
        i += 1
    return "".join(result)


def _appearance(value: object, base: Appearance) -> Appearance:
    if not isinstance(value, dict):
        raise _Invalid
    accent, color = base.accent, base.color
    if "accent" in value:
        accent = value["accent"]
        if accent not in ACCENTS:
            raise _Invalid
    if "color" in value:
        parsed = parse_color(value["color"])
        if parsed is None:
            raise _Invalid
        color = parsed
    return Appearance(accent, color)


_RULE_BASE = Appearance("normal", (0, 0, 0, 0))  # o padrão da struct: a regra não herda do pai
_RULE_KINDS = ("window_class", "process_name", "window_title")


def _ruled(data: dict, key: str, default: RuledAppearance) -> RuledAppearance:
    if key not in data:
        return default
    value = data[key]
    if not isinstance(value, dict):
        raise _Invalid
    enabled = value.get("enabled", default.enabled)
    if not isinstance(enabled, bool):
        raise _Invalid
    appearance = _appearance(value, default.appearance)
    rules: list[Rule] = []
    raw_rules = value.get("rules", {})
    if not isinstance(raw_rules, dict):
        raise _Invalid
    for kind in _RULE_KINDS:
        group = raw_rules.get(kind, {})
        if not isinstance(group, dict):
            raise _Invalid
        for rule_key, rule_value in group.items():
            rules.append(Rule(kind, rule_key, _appearance(rule_value, _RULE_BASE)))
    return RuledAppearance(enabled, appearance, tuple(rules))


def _strings(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise _Invalid
    return tuple(value)


def _ignored(data: dict) -> IgnoredWindows:
    value = data.get("ignored_windows", {})
    if not isinstance(value, dict):
        raise _Invalid
    return IgnoredWindows(
        window_class=_strings(value.get("window_class", [])),
        window_title=_strings(value.get("window_title", [])),
        process_name=_strings(value.get("process_name", [])),
    )


_BOOL_KEYS = (
    "show_peek",
    "show_line",
    "enabled",
    "hide_tray",
    "disable_saving",
    "use_xaml_context_menu",
    "copy_dlls",
    "disable_explorer_crash_detection",
)
_STRING_KEYS = ("verbosity", "language")
# Aparências que o painel não usa, mas que o TranslucentTB valida junto com o resto do arquivo.
_OTHER_APPEARANCES = (
    "start_opened_appearance",
    "search_opened_appearance",
    "task_view_opened_appearance",
    "battery_saver_appearance",
)


def _reject_constant(name: str) -> None:
    raise _Invalid  # NaN e Infinity não são JSON; o TranslucentTB recusa


def _check_known_types(data: dict) -> None:
    """Tipo errado numa chave que o TranslucentTB valida: ele descarta o arquivo inteiro."""
    for key in _BOOL_KEYS:
        if key in data and not isinstance(data[key], bool):
            raise _Invalid
    for key in _STRING_KEYS:
        if key in data and not isinstance(data[key], str):
            raise _Invalid
    if "blur_radius" in data:
        radius = data["blur_radius"]
        if isinstance(radius, bool) or not isinstance(radius, int | float):
            raise _Invalid
    base = RuledAppearance(False, Appearance("normal"))
    for key in _OTHER_APPEARANCES:
        _ruled(data, key, base)


def parse_settings(text: str) -> Settings | None:
    """Lê o texto do settings.json; None se não servir (o TranslucentTB cairia nos padrões)."""
    try:
        data = json.loads(_strip_json(text.lstrip("\ufeff")), parse_constant=_reject_constant)
        if not isinstance(data, dict):
            return None
        _check_known_types(data)
        base = Settings()
        desktop = base.desktop
        if "desktop_appearance" in data:
            desktop = _appearance(data["desktop_appearance"], base.desktop)
        return Settings(
            desktop=desktop,
            visible=_ruled(data, "visible_window_appearance", base.visible),
            maximized=_ruled(data, "maximized_window_appearance", base.maximized),
            ignored=_ignored(data),
        )
    except (_Invalid, ValueError, RecursionError):
        return None


def _decode(raw: bytes) -> str:
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig")


def read_settings(path: Path) -> Settings | None:
    """Settings do arquivo; None se ausente, ilegível ou inválido. Nunca levanta, nunca grava."""
    try:
        return parse_settings(_decode(path.read_bytes()))
    except (OSError, ValueError):
        return None


def settings_paths(
    local_appdata: Path | None = None, program_dirs: Sequence[Path] | None = None
) -> list[Path]:
    """Onde o settings.json existe: Store primeiro; depois ao lado do .exe (versão comum)."""
    base = local_appdata or Path(os.environ.get("LOCALAPPDATA") or Path.home())
    found = sorted(p for p in base.glob(STORE_GLOB) if p.is_file())
    if program_dirs is None:
        program_dirs = [base / "Programs" / "TranslucentTB"]
        if os.environ.get("ProgramFiles"):
            program_dirs.append(Path(os.environ["ProgramFiles"]) / "TranslucentTB")
    found += [d / SETTINGS_NAME for d in program_dirs if (d / SETTINGS_NAME).is_file()]
    return found


class SettingsCache:
    """Guarda a leitura e só relê quando o arquivo muda (mtime ou tamanho)."""

    def __init__(self, paths: Callable[[], Sequence[Path]] = settings_paths) -> None:
        self._paths = paths
        self._key: tuple[Path, int, int] | None = None
        self._value: Settings | None = None

    def get(self) -> Settings | None:
        path = next((p for p in self._paths() if p.is_file()), None)
        if path is None:
            self._key, self._value = None, None
            return None
        try:
            st = path.stat()
            key = (path, st.st_mtime_ns, st.st_size)
            if key == self._key:
                return self._value
            raw = path.read_bytes()
        except OSError:
            return self._value  # arquivo preso agora: tenta de novo na próxima abertura
        try:
            self._value = parse_settings(_decode(raw))
        except ValueError:
            self._value = None
        self._key = key
        return self._value


_cache = SettingsCache()


def load_settings() -> Settings | None:
    """Settings atuais do TranslucentTB (relidos só se o arquivo mudou); None se não houver."""
    return _cache.get()


# --- estado da tela -----------------------------------------------------------------------


def _is_user_window(w: WindowInfo) -> bool:
    return (
        w.visible
        and not w.cloaked
        and not w.tool_window
        and w.top_level
        and (not w.no_activate or w.app_window)
        and w.class_name not in _SHELL_CLASSES
    )


def _is_ignored(w: WindowInfo, ignored: IgnoredWindows) -> bool:
    exe = w.process_name.casefold()
    return (
        w.class_name in ignored.window_class
        or any(exe == name.casefold() for name in ignored.process_name)
        or any(part in w.title for part in ignored.window_title)
    )


def _find_rule(rules: Sequence[Rule], w: WindowInfo) -> Appearance | None:
    """Primeira regra que casa: classe (exata), exe (sem maiúsculas), título (trecho)."""
    for rule in rules:
        if rule.kind == "window_class" and rule.key == w.class_name:
            return rule.appearance
    for rule in rules:
        if rule.kind == "process_name" and rule.key.casefold() == w.process_name.casefold():
            return rule.appearance
    for rule in rules:
        if rule.kind == "window_title" and rule.key in w.title:
            return rule.appearance
    return None


def screen_appearance(
    settings: Settings, windows: Sequence[WindowInfo], monitor: int
) -> tuple[str, Appearance]:
    """Estado da tela no monitor e a aparência que o TranslucentTB daria à barra nele.

    Ordem do TranslucentTB: maximizada > visível > área de trabalho. `windows` vem do topo
    para o fundo. Devolve ("maximized" | "visible" | "desktop", aparência).
    """
    mine = [
        w
        for w in windows
        if w.monitor == monitor and _is_user_window(w) and not _is_ignored(w, settings.ignored)
    ]
    # Minimizada fica fora dos dois grupos, mesmo se o Windows ainda a marca como maximizada.
    maximized = [w for w in mine if w.maximized and not w.minimized]
    normal = [w for w in mine if not w.maximized and not w.minimized]

    if settings.maximized.enabled and maximized:
        rule = _find_rule(settings.maximized.rules, maximized[0])  # só a mais alta
        return "maximized", rule or settings.maximized.appearance
    if settings.visible.enabled and (maximized or normal):
        if not maximized and settings.visible.rules:
            front = next((w for w in normal if w.foreground), None)
            rule = _find_rule(settings.visible.rules, front) if front else None
            if rule:
                return "visible", rule
        return "visible", settings.visible.appearance
    return "desktop", settings.desktop
