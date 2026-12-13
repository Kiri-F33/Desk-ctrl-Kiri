import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import gc  # noqa: E402
from collections.abc import Iterator  # noqa: E402
from datetime import datetime  # noqa: E402

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from desk_ctrl.battery import Device  # noqa: E402
from desk_ctrl.config import Config  # noqa: E402
from desk_ctrl.device_view import interval_label
from desk_ctrl.monitor import DeviceStatus  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _janelas_coletadas() -> Iterator[None]:
    """Janela descartada some aqui: coletada na thread de outro teste, o Qt trava ou cai."""
    yield
    gc.collect()


class Recorder:
    def __init__(self):
        self.autostart_calls: list[bool] = []
        self.saved: list[Config] = []
        self.autostart_error: OSError | None = None
        self.save_error: OSError | None = None

    def apply_autostart(self, enabled: bool) -> None:
        if self.autostart_error:
            raise self.autostart_error
        self.autostart_calls.append(enabled)

    def save(self, cfg: Config) -> None:
        if self.save_error:
            raise self.save_error
        self.saved.append(cfg)


def test_interval_label():
    assert interval_label(60) == "1 minuto"
    assert interval_label(3600) == "1 hora"
    assert interval_label(45) == "45 segundos"


# --- janela aberta: lista que cresce, teclado e erro longo ---


def _statuses(count: int) -> list[DeviceStatus]:
    now = datetime(2026, 12, 2, 14, 30)
    return [
        DeviceStatus(Device(f"id{i}", f"Dispositivo {i}", 50, via="Bluetooth"), now, False)
        for i in range(count)
    ]


def _focus(widget: QWidget) -> None:
    widget.setFocus()
    QApplication.processEvents()
    assert QApplication.focusWidget() is widget


ESC_FIELDS = (
    "start_check",
    "interval_combo",
    "threshold_spin",
    "mode_combo",
    "asleep_check",
    "save_button",
    "cancel_button",
    "apelido",
)


LONG_ERROR = "[WinError 5] Acesso negado: " + "pasta com nome comprido / " * 20
