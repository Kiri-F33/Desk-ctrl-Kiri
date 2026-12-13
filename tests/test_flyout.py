import os
from datetime import datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from desk_ctrl.battery import Device  # noqa: E402
from desk_ctrl.device_view import (
    COLOR_ASLEEP,
    COLOR_LOW,
    COLOR_OK,
    GLYPHS,
    device_kind,
    glyph_for,
    kind_of,
    level_color,
)
from desk_ctrl.monitor import DeviceStatus  # noqa: E402
from desk_ctrl.taskbar import Rect, TaskbarInfo  # noqa: E402
from desk_ctrl.visual import theme_colors

NOW = datetime(2026, 11, 29, 20, 30)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _status(id_="A", name="Mouse", level=80, asleep=False, charging=False, via="Bluetooth"):
    seen = datetime(2026, 11, 29, 8, 5) if asleep else NOW
    return DeviceStatus(Device(id_, name, level, charging=charging, via=via), seen, asleep)


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("X11mouse2", "mouse"),
        ("Attack Shark X11", "mouse"),
        ("AK820 MAX-3", "keyboard"),
        ("AJAZZ AK820 MAX", "keyboard"),
        ("Alaxe", "headset"),
        ("Kiri", "headset"),
        ("DualSense Wireless Controller", "controller"),
        ("Dispositivo qualquer", "generic"),
    ],
)
def test_device_kind(name, kind):
    assert device_kind(name) == kind


def test_level_color_por_faixa():
    assert level_color(80, False, 20) == COLOR_OK
    assert level_color(20, False, 20) == COLOR_LOW
    assert level_color(80, True, 20) == COLOR_ASLEEP
    assert level_color(None, False, 20) == COLOR_ASLEEP


def test_tema_claro_e_escuro_tem_texto_legivel():
    dark, light = theme_colors(True), theme_colors(False)
    assert dark.text.lightness() > 200 > 60 > light.text.lightness()
    assert dark.solid_bg.lightness() < 60 < 200 < light.solid_bg.lightness()


# --- Abas Dispositivos / Histórico ---------------------------------------------------------


def test_kind_of_prefere_o_tipo_informado_e_so_adivinha_sem_ele():
    from desk_ctrl.battery import Device

    # "Kiri" pelo nome seria fone; o Windows diz que é um celular.
    assert kind_of(Device("A", "Kiri", 50, kind="phone")) == "phone"
    assert kind_of(Device("A", "Kiri", 50)) == "headset"
    assert kind_of(Device("A", "Coisa", 50, kind="desconhecido")) == "generic"
    assert glyph_for(Device("A", "X", 50, kind="mouse")) == GLYPHS["mouse"]
    assert set(GLYPHS) >= {"keyboard", "mouse", "headset", "controller", "phone", "generic"}


# --- Posição do painel --------------------------------------------------------------------

SCREEN = Rect(0, 0, 2560, 1440)


def _bar(top, bottom, scale=1.0, monitor=SCREEN):
    bar = Rect(monitor.left, top, monitor.right, bottom)
    return TaskbarInfo(bar, Rect(monitor.right - 270, top, monitor.right, bottom), monitor, scale)


# --- Painel já aberto: tamanho e posição acompanham o conteúdo -----------------------------


def _devices(count: int) -> list[DeviceStatus]:
    return [_status("ABCD"[i], f"Dispositivo {i}", 80 - 10 * i) for i in range(count)]


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("Telefone do João", "generic"),
        ("Fone JBL", "headset"),
        ("Fones Bluetooth", "headset"),
        ("X11mouse2", "mouse"),
        ("Megafone", "generic"),
    ],
)
def test_palpite_pelo_nome_so_casa_inicio_de_palavra(name, kind):
    assert device_kind(name) == kind
