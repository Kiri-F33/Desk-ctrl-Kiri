"""O botão de atualizar, o mesmo nas Configurações e no menu do widget."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices

from desk_ctrl import app_setup
from desk_ctrl.identity import RELEASES_URL
from desk_ctrl.update_check import UpdateCheck

log = logging.getLogger(__name__)


def _open_page() -> None:
    QDesktopServices.openUrl(QUrl(RELEASES_URL))


class Updater(QObject):
    changed = Signal()
    _news = Signal(object)  # vem de outra thread; só a da interface mexe no estado

    def __init__(
        self,
        updates: Callable[[], UpdateCheck | None] = lambda: None,
        installed: Callable[[], bool] = lambda: app_setup.uninstaller() is not None,
        download: Callable[..., Path] = app_setup.download,
        run: Callable[[Path], None] = app_setup.run_installer,
        open_page: Callable[[], None] = _open_page,
    ) -> None:
        super().__init__()
        self._updates, self._installed = updates, installed
        self._download, self._run, self._open_page = download, run, open_page
        self._doing = ""  # o que o botão mostra enquanto trabalha
        self._note = ""
        self._news.connect(self._show, Qt.ConnectionType.QueuedConnection)

    @property
    def busy(self) -> bool:
        return bool(self._doing)

    def version(self) -> str | None:
        updates = self._updates()
        return updates.available() if updates is not None else None

    def button(self) -> str:
        if self._doing:
            return self._doing
        version = self.version()
        if version is None:
            return "Procurar atualização"
        return f"Atualizar para a {version}" if self._installed() else f"Baixar a {version}"

    def hint(self) -> str:
        if self._note:
            return self._note
        version = self.version()
        if version is None:
            return "Veja se já saiu uma versão nova."
        if self._installed():
            return f"A versão {version} está disponível. O app fecha, atualiza e abre de novo."
        return f"A versão {version} está disponível. Esta cópia não foi instalada: abre a página."

    @Slot()
    def act(self) -> None:
        """Um clique: procura; se já há versão nova, instala (ou abre a página)."""
        updates = self._updates()
        if self._doing:
            return
        version = self.version()
        if updates is None or (version is not None and not self._installed()):
            self._open_page()
        elif version is None:
            self._work("Procurando…", lambda: self._look(updates))
        else:
            self._work("Baixando…", lambda: self._install(version))

    def _work(self, doing: str, job: Callable[[], str]) -> None:
        self._doing, self._note = doing, ""
        self.changed.emit()

        def run() -> None:
            try:
                note = job()
            except OSError as error:
                log.warning("A atualização falhou", exc_info=True)
                note = f"Não deu certo: {error}"
            self._tell("", note)

        threading.Thread(target=run, name="desk-ctrl-atualizar", daemon=True).start()

    def _tell(self, doing: str, note: str) -> None:
        with suppress(RuntimeError):  # o app fechou no meio
            self._news.emit((doing, note))

    @Slot(object)
    def _show(self, news: tuple[str, str]) -> None:
        if news != (self._doing, self._note):
            self._doing, self._note = news
            self.changed.emit()

    @staticmethod
    def _look(updates: UpdateCheck) -> str:
        if updates.check(force=True) is not None:
            return ""
        return "Sem resposta do GitHub agora." if updates.failed else "Você já está na última."

    def _install(self, version: str) -> str:
        path = self._download(version, lambda percent: self._tell(f"Baixando… {percent}%", ""))
        self._run(path)
        return "O instalador foi aberto."
