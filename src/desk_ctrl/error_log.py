"""Registro de erros em arquivo: o app roda sem console, e sem isto uma falha some sem rastro.

`setup()` grava em `%APPDATA%\\<DATA_DIR_NAME>\\desk-ctrl.log` (com rodízio) tudo o que os módulos
mandam por `logging`, mais as exceções que ninguém tratou, em qualquer thread, e os avisos do Qt.
Uma queda nativa (dentro de uma DLL) deixa a pilha em `desk-ctrl-queda.log`.

Nem todo registro ali é queda: o `faulthandler` também anota erros que o Windows levanta e trata
sozinho. O `0x8001010d` é um deles (uma chamada COM recusada no meio de uma mensagem entre
janelas): o app continua aberto. Queda de verdade aparece também no Visualizador de Eventos.

Nada aqui levanta: sem conseguir gravar, o app abre do mesmo jeito, só sem registro.
"""

from __future__ import annotations

import faulthandler
import logging
import sys
import threading
import time
from collections.abc import Callable
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import TextIO

from desk_ctrl.config import app_dir
from desk_ctrl.identity import APP_NAME, APP_VERSION

LOG_NAME = "desk-ctrl.log"
CRASH_NAME = "desk-ctrl-queda.log"
MAX_BYTES = 512 * 1024
BACKUPS = 2  # desk-ctrl.log.1 e .2: no máximo 1,5 MB no disco
REPEAT_S = 600.0  # o mesmo erro, de uma leitura que falha a cada segundo, entra uma vez só
_REPEAT_KEYS = 200

_FORMAT = "%(asctime)s %(levelname)s [%(threadName)s] %(name)s: %(message)s"

log = logging.getLogger(__name__)
_handler: logging.Handler | None = None
_crash_file: TextIO | None = None
_previous_hooks: tuple | None = None  # o que estava antes do `setup`, para o `shutdown` devolver


def log_path() -> Path:
    return app_dir() / LOG_NAME


class RepeatFilter(logging.Filter):
    """Deixa passar um registro igual ao anterior só depois de `REPEAT_S` segundos."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        super().__init__()
        self._clock = clock
        self._seen: dict[tuple, float] = {}

    def filter(self, record: logging.LogRecord) -> bool:
        error = record.exc_info[1] if record.exc_info else None
        key = (record.name, record.levelno, record.getMessage(), type(error), str(error))
        now = self._clock()
        last = self._seen.get(key)
        if last is not None and now - last < REPEAT_S:
            return False
        if len(self._seen) >= _REPEAT_KEYS:
            self._seen.clear()
        self._seen[key] = now
        return True


def _log_uncaught(kind: str, exc_type, exc, traceback) -> None:
    if exc_type is not None and issubclass(exc_type, KeyboardInterrupt | SystemExit):
        return
    log.critical(kind, exc_info=(exc_type, exc, traceback))


def _install_hooks() -> None:
    global _previous_hooks
    _previous_hooks = (sys.excepthook, threading.excepthook, sys.unraisablehook)
    sys.excepthook = lambda t, e, tb: _log_uncaught("Erro não tratado", t, e, tb)
    threading.excepthook = lambda args: _log_uncaught(
        f"Erro não tratado na thread {args.thread.name if args.thread else '?'}",
        args.exc_type,
        args.exc_value,
        args.exc_traceback,
    )
    sys.unraisablehook = lambda args: _log_uncaught(
        f"Erro ignorado em {args.object!r}: {args.err_msg or ''}".rstrip(": "),
        args.exc_type,
        args.exc_value,
        args.exc_traceback,
    )


def _install_qt_handler() -> None:
    """Os avisos do Qt iriam para um console que não existe."""
    try:
        from PySide6.QtCore import QtMsgType, qInstallMessageHandler
    except ImportError:
        return
    levels = {
        QtMsgType.QtDebugMsg: logging.DEBUG,
        QtMsgType.QtInfoMsg: logging.INFO,
        QtMsgType.QtWarningMsg: logging.WARNING,
        QtMsgType.QtCriticalMsg: logging.ERROR,
        QtMsgType.QtFatalMsg: logging.CRITICAL,
    }
    qt_log = logging.getLogger("qt")

    def handle(mode, _context, message) -> None:
        qt_log.log(levels.get(mode, logging.WARNING), "%s", message)

    qInstallMessageHandler(handle)


def setup(path: Path | None = None) -> Path | None:
    """Liga o registro. Devolve o arquivo, ou None se não deu para gravar nele."""
    global _handler, _crash_file
    if _handler is not None:
        return Path(_handler.baseFilename)  # type: ignore[attr-defined]
    path = path or log_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            path, maxBytes=MAX_BYTES, backupCount=BACKUPS, encoding="utf-8"
        )
    except OSError:
        return None
    handler.setFormatter(logging.Formatter(_FORMAT))
    handler.addFilter(RepeatFilter())
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    logging.raiseExceptions = False  # falha ao gravar não vai para um stderr que não existe
    _handler = handler
    _install_hooks()
    _install_qt_handler()
    try:
        _crash_file = path.with_name(CRASH_NAME).open("a", encoding="utf-8")
        faulthandler.enable(_crash_file)
    except (OSError, RuntimeError):
        _crash_file = None
    log.info("%s %s iniciado (Python %s)", APP_NAME, APP_VERSION, sys.version.split()[0])
    return path


def shutdown() -> None:
    """Desfaz o `setup` (ao fechar o app e nos testes)."""
    global _handler, _crash_file, _previous_hooks
    if _handler is None:
        return
    if _previous_hooks is not None:
        sys.excepthook, threading.excepthook, sys.unraisablehook = _previous_hooks
        _previous_hooks = None
    try:
        from PySide6.QtCore import qInstallMessageHandler

        qInstallMessageHandler(None)
    except ImportError:
        pass
    if _crash_file is not None:
        faulthandler.disable()
        _crash_file.close()
        _crash_file = None
    logging.getLogger().removeHandler(_handler)
    _handler.close()
    _handler = None
