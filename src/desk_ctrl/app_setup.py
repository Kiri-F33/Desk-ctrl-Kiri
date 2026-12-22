"""Baixa e abre o instalador da versão nova, e abre o desinstalador.

O arquivo só é aberto se vier da página de versões do projeto e bater com o SHA-256 que o GitHub
publica. Ele leva a marca de "veio da internet", para o Windows e o antivírus o conferirem como
fariam com um baixado pelo navegador.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
import winreg
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

from desk_ctrl.config import app_dir
from desk_ctrl.identity import APP_NAME, APP_VERSION, RELEASES_URL

UNINSTALL_KEY = (
    r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    r"\{6E0B7C52-3C0B-4E0C-9A57-2F0C7B1D8E41}_is1"  # o AppId de tools/instalador.iss
)
API_URL = RELEASES_URL.replace("https://github.com/", "https://api.github.com/repos/")
MAX_BYTES = 300 * 1024 * 1024
CHUNK = 256 * 1024
TIMEOUT_S = 20
INSTALLER_ARGUMENTS = "/SILENT /SUPPRESSMSGBOXES /NORESTART /ATUALIZAR=1"  # reabre o app no fim


def _trusted(url: str) -> bool:
    parts = urlsplit(url)
    host = parts.hostname or ""
    return parts.scheme == "https" and (
        host in ("github.com", "api.github.com") or host.endswith(".githubusercontent.com")
    )


class _OnlyGitHub(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _trusted(newurl):
            raise urllib.error.HTTPError(newurl, code, "redirecionamento recusado", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str):
    request = urllib.request.Request(url, headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"})
    return urllib.request.build_opener(_OnlyGitHub).open(request, timeout=TIMEOUT_S)


def _find_asset(version: str, opener: Callable) -> tuple[str, str, str, int]:
    """Nome, endereço, SHA-256 e tamanho do instalador publicado nessa versão."""
    name = f"{APP_NAME}-Setup-{version}.exe"
    with opener(f"{API_URL}/tags/v{version}") as response:
        release = json.loads(response.read(2 * 1024 * 1024))
    for asset in release["assets"]:
        if asset["name"] != name:
            continue
        kind, _, digest = str(asset.get("digest")).partition(":")
        url, size = asset["browser_download_url"], asset["size"]
        if kind != "sha256" or len(digest) != 64:
            raise OSError("O GitHub não informou o SHA-256 do instalador")
        if not url.startswith(f"{RELEASES_URL}/download/") or not 0 < size <= MAX_BYTES:
            raise OSError("O instalador publicado não é o esperado")
        return name, url, digest.lower(), size
    raise OSError(f"A versão {version} não tem instalador")


def download(
    version: str,
    progress: Callable[[int], None] = lambda percent: None,
    opener: Callable = _open,
    folder: Path | None = None,
) -> Path:
    """Baixa e confere o instalador. Levanta OSError com o motivo; nada errado fica no disco."""
    try:
        name, url, digest, size = _find_asset(version, opener)
        folder = folder or app_dir() / "instalador"
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob(f"{APP_NAME}-Setup-*"):  # de atualizações anteriores
            old.unlink(missing_ok=True)
        partial, seen, total = folder / f"{name}.parte", hashlib.sha256(), 0
        try:
            with opener(url) as response, partial.open("wb") as file:
                while chunk := response.read(CHUNK):
                    total += len(chunk)
                    if total > size:
                        break
                    seen.update(chunk)
                    file.write(chunk)
                    progress(total * 100 // size)
            if total != size or seen.hexdigest() != digest:
                raise OSError("O arquivo baixado não confere com o publicado")
            target = folder / name
            os.replace(partial, target)
        finally:
            partial.unlink(missing_ok=True)
        mark = f"[ZoneTransfer]\r\nZoneId=3\r\nHostUrl={url}\r\n"
        Path(f"{target}:Zone.Identifier").write_text(mark, encoding="ascii", newline="")
        return target
    except (ValueError, KeyError, TypeError) as error:
        raise OSError("Resposta inesperada do GitHub") from error


def run_installer(path: Path) -> None:
    """O instalador fecha este app, troca os arquivos e o abre de novo."""
    os.startfile(path, "open", INSTALLER_ARGUMENTS, str(path.parent))


def _registered() -> tuple[Path, Path] | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
            folder = Path(winreg.QueryValueEx(key, "InstallLocation")[0])
            return folder, Path(str(winreg.QueryValueEx(key, "UninstallString")[0]).strip('"'))
    except OSError:
        return None


def uninstaller() -> Path | None:
    """O desinstalador desta cópia; None se ela roda pela pasta do projeto ou solta."""
    found = _registered()
    if found is None or not getattr(sys, "frozen", False):
        return None
    folder, program = found
    here = Path(sys.executable).resolve().parent
    if folder.resolve() != here or program.resolve().parent != here or not program.is_file():
        return None
    return program


def uninstall() -> None:
    program = uninstaller()
    if program is None:
        raise OSError("Esta cópia não foi instalada pelo instalador")
    os.startfile(program)
