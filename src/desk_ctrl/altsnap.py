"""AltSnap: mover e redimensionar janelas segurando Alt, controlado daqui.

O AltSnap (https://github.com/RamonUnch/AltSnap, GNU GPL v3) é um programa à parte, de outro autor.
O Desk-ctrl traz o pacote oficial dele, sem mudar nada (o zip em `vendor/`), confere o SHA-256,
descompacta em `%APPDATA%\\<app>\\AltSnap` e o abre com o ícone escondido. As opções ficam no
`AltSnap.ini` dele, ao lado do executável; este módulo lê e grava nesse arquivo e manda o AltSnap
reler.

Quem já usa um AltSnap próprio continua com o dele: se já houver um aberto, este não abre outro.
"""

from __future__ import annotations

import ctypes
import hashlib
import io
import shutil
import subprocess
import sys
import time
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from desk_ctrl.config import app_dir

VERSION = "1.68"
SOURCE_URL = "https://github.com/RamonUnch/AltSnap"
ZIP_NAME = f"AltSnap{VERSION}bin_x64.zip"  # o pacote oficial, como publicado em Releases
ZIP_SHA256 = "7db3dad3746e7b23857db92fc05ee2d3e17eee1b28e237709a612366ba909c79"
ZIP_MAX_BYTES = 4 * 1024 * 1024  # o oficial tem ~210 KB
UNPACKED_MAX_BYTES = 16 * 1024 * 1024
MARKER_NAME = "desk-ctrl-versao.txt"  # qual versão o Desk-ctrl descompactou ali

EXE_NAME, INI_NAME = "AltSnap.exe", "AltSnap.ini"
REQUIRED = (EXE_NAME, "hooks.dll", INI_NAME, "License.txt")
WINDOW_CLASS = "AltSnap"  # a janela escondida que recebe os comandos
WM_CLOSE = 0x0010
WM_OPENCONFIG = 0x0400 + 6  # WM_USER+6, de hooks.h
_NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW
_QUERY_LIMITED = 0x1000  # PROCESS_QUERY_LIMITED_INFORMATION


class AltSnapError(OSError):
    """Não deu para baixar, instalar ou abrir o AltSnap; a mensagem vai para a tela."""


# -- onde fica --


def install_dir() -> Path:
    return app_dir() / "AltSnap"


def exe_path(folder: Path | None = None) -> Path:
    return (folder or install_dir()) / EXE_NAME


def ini_path(folder: Path | None = None) -> Path:
    return (folder or install_dir()) / INI_NAME


def installed(folder: Path | None = None) -> bool:
    folder = folder or install_dir()
    return all((folder / name).is_file() for name in REQUIRED)


# -- instalar o pacote que vem com o app --


def bundled_zip() -> Path:
    """O pacote oficial: dentro do programa gerado, ou em `vendor/` rodando pelo código."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "AltSnap" / ZIP_NAME
    return Path(__file__).resolve().parents[2] / "vendor" / ZIP_NAME


def check(data: bytes) -> None:
    if len(data) > ZIP_MAX_BYTES or hashlib.sha256(data).hexdigest() != ZIP_SHA256:
        raise AltSnapError("O pacote do AltSnap não é o oficial; nada foi instalado.")


def read_bundle(path: Path | None = None) -> bytes:
    """O zip que vem com o app, já conferido. Levanta `AltSnapError` se não for o oficial."""
    try:
        data = (path or bundled_zip()).read_bytes()
    except OSError as error:
        raise AltSnapError(f"O pacote do AltSnap não está com o app: {error}") from error
    check(data)
    return data


def _members(archive: zipfile.ZipFile) -> list[tuple[zipfile.ZipInfo, PurePosixPath]]:
    """Os arquivos do zip com o caminho já conferido: nada sai da pasta de destino."""
    members, total = [], 0
    for info in archive.infolist():
        if info.is_dir():
            continue
        path = PurePosixPath(info.filename.replace("\\", "/"))
        if path.is_absolute() or ".." in path.parts or ":" in info.filename:
            raise AltSnapError("O arquivo do AltSnap tem um caminho inesperado.")
        total += info.file_size
        if total > UNPACKED_MAX_BYTES:
            raise AltSnapError("O arquivo do AltSnap é maior do que deveria.")
        members.append((info, path))
    return members


def install(data: bytes, folder: Path | None = None) -> Path:
    """Descompacta o zip na pasta do AltSnap. Um `AltSnap.ini` que já existia é mantido."""
    folder = folder or install_dir()
    staging = folder.with_name(f"{folder.name}.{uuid.uuid4().hex}.instalando")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for info, path in _members(archive):
                target = staging.joinpath(*path.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.read(info))
        if not installed(staging):
            raise AltSnapError("O arquivo do AltSnap veio incompleto.")
        old_ini = ini_path(folder)
        if old_ini.is_file():
            shutil.copy2(old_ini, ini_path(staging))  # as escolhas do usuário ficam
        (staging / MARKER_NAME).write_text(VERSION, encoding="utf-8")
        if folder.exists():
            shutil.rmtree(folder)
        staging.replace(folder)
    except (OSError, zipfile.BadZipFile) as error:
        shutil.rmtree(staging, ignore_errors=True)
        if isinstance(error, AltSnapError):
            raise
        raise AltSnapError(f"Não foi possível instalar o AltSnap: {error}") from error
    return folder


def up_to_date(folder: Path | None = None) -> bool:
    """Está instalado, e na versão que vem com este Desk-ctrl?"""
    folder = folder or install_dir()
    try:
        return installed(folder) and (folder / MARKER_NAME).read_text(encoding="utf-8") == VERSION
    except OSError:
        return False


def ensure_installed(folder: Path | None = None) -> Path:
    """Descompacta o pacote na primeira vez e quando o Desk-ctrl traz uma versão nova."""
    folder = folder or install_dir()
    if up_to_date(folder):
        return folder
    data = read_bundle()
    if stop(folder):  # o executável antigo aberto impediria a troca
        limit = time.monotonic() + 3.0
        while running() and time.monotonic() < limit:
            time.sleep(0.05)
    return install(data, folder)


# -- o programa aberto --


def _user32():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.FindWindowW.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p)
    user32.FindWindowW.restype = ctypes.c_void_p
    user32.PostMessageW.argtypes = (
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_size_t,
        ctypes.c_ssize_t,
    )
    user32.PostMessageW.restype = ctypes.c_int
    return user32


def _window() -> int | None:
    return _user32().FindWindowW(WINDOW_CLASS, "") or None


def _window_exe(window: int) -> Path | None:
    """O executável dono da janela; None se o Windows não deixar ver."""
    user32 = _user32()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.QueryFullProcessImageNameW.argtypes = (
        ctypes.c_void_p, ctypes.c_uint, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint)
    )  # fmt: skip
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    pid = ctypes.c_uint(0)
    user32.GetWindowThreadProcessId(ctypes.c_void_p(window), ctypes.byref(pid))
    process = kernel32.OpenProcess(_QUERY_LIMITED, False, pid.value)
    if not process:
        return None
    try:
        buffer, size = ctypes.create_unicode_buffer(1024), ctypes.c_uint(1024)
        if not kernel32.QueryFullProcessImageNameW(process, 0, buffer, ctypes.byref(size)):
            return None
        return Path(buffer.value)
    finally:
        kernel32.CloseHandle(process)


def running() -> bool:
    """Há um AltSnap aberto nesta sessão (o daqui ou um que o usuário já tinha)?"""
    return _window() is not None


def managed(folder: Path | None = None) -> bool:
    """O AltSnap aberto é o que o Desk-ctrl instalou (e não um do próprio usuário)?"""
    window = _window()
    if window is None:
        return False
    exe = _window_exe(window)
    try:
        return exe is not None and exe.resolve() == exe_path(folder).resolve()
    except OSError:
        return False


def _run(*flags: str, folder: Path | None = None) -> None:
    exe = exe_path(folder)
    try:
        subprocess.Popen([str(exe), *flags], cwd=str(exe.parent), creationflags=_NO_WINDOW)
    except OSError as error:
        raise AltSnapError(f"Não foi possível abrir o AltSnap: {error}") from error


def start(folder: Path | None = None) -> bool:
    """Abre com o ícone escondido. False se já havia um aberto (nada é feito)."""
    if running():
        return False
    _run("-h", folder=folder)
    return True


def reload(folder: Path | None = None) -> None:
    """Manda o AltSnap daqui reler o `AltSnap.ini`; o de outra pasta não é tocado."""
    if managed(folder):
        _run("-h", "-r", folder=folder)  # com um já aberto, o segundo só passa o recado e sai


def stop(folder: Path | None = None) -> bool:
    """Fecha o AltSnap daqui. False se não havia, ou se o aberto é de outra pasta."""
    window = _window()
    if window is None or not managed(folder):
        return False
    _user32().PostMessageW(window, WM_CLOSE, 0, 0)
    return True


def open_own_settings() -> bool:
    """Abre a janela de opções do próprio AltSnap, que tem tudo o que não está aqui."""
    window = _window()
    if window is None:
        return False
    # lParam 1: vale mesmo com o ícone escondido.
    _user32().PostMessageW(window, WM_OPENCONFIG, 0, 1)
    return True


class Manager:
    """Mantém o AltSnap aberto enquanto a opção está ligada, e fecha o que abriu."""

    def __init__(self, folder: Path | None = None) -> None:
        self._folder = folder
        self._started = False

    def sync(self, enabled: bool) -> None:
        """Abre ou fecha conforme a opção. Levanta `AltSnapError` se não conseguir abrir."""
        if not enabled:
            stop(self._folder)
            self._started = False
        else:
            ensure_installed(self._folder)
            if start(self._folder):
                self._started = True

    def close(self) -> None:
        """Ao sair do Desk-ctrl: fecha só se foi este app que abriu."""
        if self._started:
            stop(self._folder)
            self._started = False


# -- opções (AltSnap.ini) --


def read_option(section: str, key: str, default: str = "", path: Path | None = None) -> str:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    buffer = ctypes.create_unicode_buffer(1024)
    kernel32.GetPrivateProfileStringW(
        section, key, default, buffer, len(buffer), str(path or ini_path())
    )
    return buffer.value.strip()


def write_option(section: str, key: str, value: str, path: Path | None = None) -> None:
    """Grava pelo Windows, que mantém os comentários e a codificação do arquivo."""
    path = path or ini_path()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    if not kernel32.WritePrivateProfileStringW(section, key, value, str(path)):
        raise AltSnapError(f"Não foi possível gravar em {path.name}: {ctypes.FormatError()}")
    kernel32.WritePrivateProfileStringW(None, None, None, str(path))  # descarrega o cache


@dataclass(frozen=True)
class Option:
    section: str
    key: str
    title: str
    hint: str
    choices: tuple[tuple[str, str], ...]  # valor no arquivo -> texto na tela
    default: str

    @property
    def switch(self) -> bool:
        return self.choices == SWITCH


SWITCH = (("0", "Desativado"), ("1", "Ativado"))

BUTTON_ACTIONS = (
    ("Nothing", "Nada"),
    ("Move", "Mover a janela"),
    ("Resize", "Redimensionar a janela"),
    ("Menu", "Menu de ações"),
    ("Close", "Fechar"),
    ("Minimize", "Minimizar"),
    ("Maximize", "Maximizar ou restaurar"),
    ("Center", "Centralizar na tela"),
    ("AlwaysOnTop", "Manter sempre no topo"),
    ("Lower", "Mandar para trás"),
    ("Borderless", "Tirar a borda"),
    ("SideSnap", "Encaixar no lado mais próximo"),
    ("MinAllOther", "Minimizar as outras janelas"),
    ("Mute", "Silenciar o som"),
    ("Kill", "Encerrar o programa à força"),
)
WHEEL_ACTIONS = (
    ("Nothing", "Nada"),
    ("AltTab", "Trocar de janela"),
    ("Volume", "Volume"),
    ("Transparency", "Transparência da janela"),
    ("Zoom", "Aumentar e diminuir a janela"),
    ("Roll", "Enrolar a janela na barra de título"),
    ("NPStacked", "Alternar entre as janelas empilhadas"),
    ("HScroll", "Rolagem horizontal"),
)
HOTKEYS = (
    ("A4 A5", "Alt (qualquer um)"),
    ("A4", "Alt esquerdo"),
    ("A5", "Alt direito (AltGr)"),
    ("5B 5C", "Tecla Windows"),
    ("A2 A3", "Ctrl"),
)

OPTIONS: tuple[Option, ...] = (
    Option("Input", "Hotkeys", "Tecla para segurar", "Com ela pressionada, o mouse age na janela "
           "inteira, sem precisar mirar na barra de título.", HOTKEYS, "A4 A5"),
    Option("Input", "LMB", "Botão esquerdo", "", BUTTON_ACTIONS, "Move"),
    Option("Input", "RMB", "Botão direito", "", BUTTON_ACTIONS, "Resize"),
    Option("Input", "MMB", "Botão do meio", "", BUTTON_ACTIONS, "Menu"),
    Option("Input", "MB4", "Botão lateral 4 (voltar)", "", BUTTON_ACTIONS, "Nothing"),
    Option("Input", "MB5", "Botão lateral 5 (avançar)", "", BUTTON_ACTIONS, "Nothing"),
    Option("Input", "Scroll", "Roda do mouse", "", WHEEL_ACTIONS, "Nothing"),
    Option("General", "Aero", "Encaixar nas bordas da tela", "Arraste até um lado ou canto do "
           "monitor para a janela ocupar aquela parte.", SWITCH, "1"),
    Option("Advanced", "AeroTopMaximizes", "Maximizar ao arrastar para o topo", "Desligado, a "
           "janela ocupa só a metade de cima.", SWITCH, "1"),
    Option("General", "AutoSnap", "Grudar ao arrastar", "Sem isto, segure Shift para grudar.", (
        ("0", "Não grudar"),
        ("1", "Nas bordas da tela e na barra de tarefas"),
        ("2", "Também por fora das outras janelas"),
        ("3", "Também por dentro das outras janelas"),
    ), "2"),
    Option("General", "ResizeCenter", "Redimensionar pelo meio da janela", "", (
        ("1", "Cresce para todos os lados"),
        ("0", "Puxa o canto de baixo, à direita"),
        ("3", "Puxa o lado mais próximo"),
        ("2", "Move a janela"),
    ), "1"),
    Option("General", "AutoFocus", "Trazer para a frente a janela arrastada", "", SWITCH, "0"),
)  # fmt: skip


def option(key: str) -> Option:
    return next(o for o in OPTIONS if o.key == key)


def current(opt: Option, path: Path | None = None) -> str:
    return read_option(opt.section, opt.key, opt.default, path) or opt.default
