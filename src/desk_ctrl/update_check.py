"""Aviso de versão nova: pergunta ao GitHub, uma vez por dia ou a pedido, qual é a última.

A consulta segue o redirecionamento de `<Releases>/latest` e lê a versão no endereço final
(`.../releases/tag/v0.1.6`); quem baixa e instala, só num clique, é o `app_setup.py`.
O resultado fica em `atualizacao.json`, para o aviso aparecer já na abertura seguinte.

Nada aqui levanta: sem internet, o app só fica sem saber.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

from desk_ctrl.config import app_dir
from desk_ctrl.identity import APP_NAME, APP_VERSION, LATEST_RELEASE_URL, RELEASES_URL

log = logging.getLogger(__name__)

STATE_NAME = "atualizacao.json"
CHECK_EVERY_S = 24 * 3600
TIMEOUT_S = 10
_TAG_PREFIX = f"{RELEASES_URL}/tag/"
_ALLOWED_PREFIX = "https://github.com/"
_VERSION = re.compile(r"v?(\d+(?:\.\d+){1,3})")


def parse_version(text: object) -> tuple[int, ...] | None:
    """`"v0.1.6"` -> `(0, 1, 6)`; None para o que não for uma versão só de números."""
    if not isinstance(text, str):
        return None
    match = _VERSION.fullmatch(text.strip())
    return tuple(int(part) for part in match.group(1).split(".")) if match else None


def is_newer(latest: object, current: str = APP_VERSION) -> bool:
    new, old = parse_version(latest), parse_version(current)
    if new is None or old is None:
        return False
    size = max(len(new), len(old))
    return new + (0,) * (size - len(new)) > old + (0,) * (size - len(old))


def version_from_url(url: object) -> str | None:
    """A versão de `.../releases/tag/v0.1.6`; None se o endereço não for de uma versão daqui."""
    if not isinstance(url, str) or not url.startswith(_TAG_PREFIX):
        return None
    version = parse_version(url[len(_TAG_PREFIX) :])
    return ".".join(map(str, version)) if version else None


class _OnlyGitHub(urllib.request.HTTPRedirectHandler):
    """Só segue redirecionamento para o próprio GitHub, por HTTPS."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith(_ALLOWED_PREFIX):
            raise urllib.error.HTTPError(newurl, code, "redirecionamento recusado", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(request: urllib.request.Request, timeout: float):
    return urllib.request.build_opener(_OnlyGitHub).open(request, timeout=timeout)


def fetch_latest(opener: Callable = _open) -> str | None:
    """A última versão publicada, ou None (sem internet, nada publicado, resposta estranha)."""
    request = urllib.request.Request(
        LATEST_RELEASE_URL, method="HEAD", headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"}
    )
    try:
        with opener(request, timeout=TIMEOUT_S) as response:
            return version_from_url(response.url)
    except (OSError, ValueError) as error:
        log.info("Não deu para consultar a última versão: %s", error)
        return None


class UpdateCheck:
    """O que se sabe da última versão, guardado em arquivo entre uma abertura e outra."""

    def __init__(
        self,
        path: Path | None = None,
        fetch: Callable[[], str | None] = fetch_latest,
        clock: Callable[[], float] = time.time,
        current: str = APP_VERSION,
    ) -> None:
        self._path = path or app_dir() / STATE_NAME
        self._fetch, self._clock, self._current = fetch, clock, current
        self._lock = threading.Lock()
        self.failed = False  # a última consulta não teve resposta
        self._checking = False  # uma consulta por vez, mesmo com dois pedidos ao mesmo tempo
        self._state = self._load()

    def _load(self) -> dict:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temp = self._path.with_name(f"{self._path.name}.tmp")
            temp.write_text(json.dumps(self._state), encoding="utf-8")
            os.replace(temp, self._path)  # troca de uma vez: o arquivo nunca fica pela metade
        except OSError:
            pass  # sem gravar, a próxima abertura consulta de novo

    def available(self) -> str | None:
        """A versão nova já conhecida, ou None se esta é a última (ou ainda não se sabe)."""
        with self._lock:
            latest = self._state.get("latest")
        return latest if is_newer(latest, self._current) else None

    def due(self) -> bool:
        with self._lock:
            return self._due()

    def _due(self) -> bool:
        checked = self._state.get("checked_at")
        if not isinstance(checked, int | float) or isinstance(checked, bool):
            return True
        # Relógio do PC atrasado depois da consulta: não espera para sempre.
        return not 0 <= self._clock() - checked < CHECK_EVERY_S

    def check(self, force: bool = False) -> str | None:
        """Consulta se já passou um dia (ou com `force`). Devolve a versão nova, se houver."""
        with self._lock:
            start = not self._checking and (force or self._due())
            self._checking = self._checking or start
        if start:
            try:
                latest = self._fetch()
                with self._lock:
                    self.failed = latest is None
                    self._state["checked_at"] = self._clock()  # falhou: de novo só amanhã
                    if latest is not None:
                        self._state["latest"] = latest
                    self._save()
            finally:
                with self._lock:
                    self._checking = False
        return self.available()

    def should_notify(self) -> str | None:
        """A versão nova que ainda não teve aviso do Windows; marca como avisada."""
        version = self.available()
        with self._lock:
            if version is None or self._state.get("notified") == version:
                return None
            self._state["notified"] = version
            self._save()
        return version
