import importlib.util
import os
import struct
from pathlib import Path
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtGui import QIcon, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from desk_ctrl import tray_hub as tray  # noqa: E402
from desk_ctrl.app_icon import (  # noqa: E402
    COLOR_BACKGROUND,
    COLOR_GLYPH,
    ICON_SIZES,
    SMOOTH_FROM,
    app_icon,
    ico_bytes,
    render_app_icon,
    save_ico,
)

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _opaque_colors(image: QImage) -> dict[int, int]:
    """Cor RGB -> quantos pixels totalmente opacos têm essa cor."""
    image = image.convertToFormat(QImage.Format.Format_ARGB32)
    counts: dict[int, int] = {}
    for y in range(image.height()):
        for x in range(image.width()):
            argb = image.pixel(x, y)
            if argb >> 24 == 0xFF:
                rgb = argb & 0xFFFFFF
                counts[rgb] = counts.get(rgb, 0) + 1
    return counts


def _rgb(color) -> int:
    return color.rgb() & 0xFFFFFF


def _is_blend(rgb: int, tolerance: int = 3) -> bool:
    """A cor fica no segmento entre o azul e o branco (mistura das duas, nada mais)."""
    a = [(_rgb(COLOR_BACKGROUND) >> s) & 0xFF for s in (16, 8, 0)]
    b = [(_rgb(COLOR_GLYPH) >> s) & 0xFF for s in (16, 8, 0)]
    c = [(rgb >> s) & 0xFF for s in (16, 8, 0)]
    # Proporção estimada pelo canal que mais muda; os outros têm de concordar.
    k = max(range(3), key=lambda i: abs(b[i] - a[i]))
    t = (c[k] - a[k]) / (b[k] - a[k])
    return -0.02 <= t <= 1.02 and all(
        abs(c[i] - (a[i] + t * (b[i] - a[i]))) <= tolerance for i in range(3)
    )


def _read_ico(data: bytes) -> dict[int, QImage]:
    """Lê de volta um .ico (ICONDIR + ICONDIRENTRY + PNGs): tamanho -> imagem."""
    reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    assert (reserved, kind) == (0, 1)
    images = {}
    for i in range(count):
        w, h, _cc, _r, planes, bits, length, offset = struct.unpack_from(
            "<BBBBHHII", data, 6 + 16 * i
        )
        assert (planes, bits) == (1, 32)
        image = QImage.fromData(data[offset : offset + length], "PNG")
        assert not image.isNull()
        side = w or 256
        assert image.width() == image.height() == side and (h or 256) == side
        images[side] = image
    return images


def test_cada_tamanho_e_desenhado_no_proprio_tamanho():
    for size in ICON_SIZES:
        image = render_app_icon(size)
        assert (image.width(), image.height()) == (size, size)


@pytest.mark.parametrize("size", ICON_SIZES)
def test_no_maximo_duas_cores_opacas(size):
    counts = _opaque_colors(render_app_icon(size))
    two = {_rgb(COLOR_BACKGROUND), _rgb(COLOR_GLYPH)}
    if size < SMOOTH_FROM:
        # Bateria sem antisserrilhado: nenhuma mistura das duas cores.
        assert set(counts) == two
    else:
        # Cantos arredondados da bateria: o antisserrilhado só mistura as duas cores
        # (nenhuma terceira cor) e é uma faixa fina.
        exact = sum(n for rgb, n in counts.items() if rgb in two)
        assert two <= set(counts)
        assert all(_is_blend(rgb) for rgb in counts)
        assert exact / sum(counts.values()) > 0.9


@pytest.mark.parametrize("size", ICON_SIZES)
def test_a_bateria_aparece_em_branco_no_meio(size):
    image = render_app_icon(size).convertToFormat(QImage.Format.Format_ARGB32)
    counts = _opaque_colors(image)
    # Branco suficiente para ler a bateria, e o azul domina o fundo.
    assert counts[_rgb(COLOR_GLYPH)] >= 0.12 * size * size
    assert counts[_rgb(COLOR_BACKGROUND)] > counts[_rgb(COLOR_GLYPH)]
    # Os cantos do ícone ficam transparentes (squircle, não quadrado cheio).
    assert image.pixel(0, 0) >> 24 == 0
    assert image.pixel(size - 1, size - 1) >> 24 == 0


def test_icone_tem_todos_os_tamanhos(qapp):
    icon = app_icon()
    assert sorted(s.width() for s in icon.availableSizes()) == sorted(ICON_SIZES)


def test_ico_lido_de_volta_tem_todos_os_tamanhos(tmp_path):
    path = tmp_path / "sub" / "app.ico"
    save_ico(path)
    images = _read_ico(path.read_bytes())
    assert sorted(images) == sorted(ICON_SIZES)
    for size, image in images.items():
        assert image.convertToFormat(QImage.Format.Format_ARGB32) == render_app_icon(
            size
        ).convertToFormat(QImage.Format.Format_ARGB32)


def test_ico_bytes_com_tamanhos_escolhidos():
    assert sorted(_read_ico(ico_bytes((16, 256)))) == [16, 256]


def test_build_exe_grava_o_ico_multi_tamanho(tmp_path):
    spec = importlib.util.spec_from_file_location("build_exe", ROOT / "tools" / "build_exe.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    path = tmp_path / "BatteryHub.ico"
    build.build_icon(path)
    assert sorted(_read_ico(path.read_bytes())) == sorted(ICON_SIZES)


def test_app_aplica_o_icone_antes_de_criar_janelas(qapp, monkeypatch):
    order = []
    fake_app = MagicMock()
    fake_app.return_value.setWindowIcon.side_effect = lambda icon: order.append(("icon", icon))
    fake_app.return_value.exec.return_value = 0

    def controller_factory() -> MagicMock:
        order.append(("controller", None))
        return MagicMock()

    def widget_factory(*_a, **_kw) -> MagicMock:
        order.append(("widget", None))
        return MagicMock()

    monkeypatch.setattr(tray, "QApplication", fake_app)
    monkeypatch.setattr(tray, "SingleInstance", MagicMock())
    monkeypatch.setattr(tray, "TrayController", controller_factory)
    monkeypatch.setattr(tray, "TaskbarWidget", widget_factory)
    monkeypatch.setattr(tray, "FlyoutPanel", MagicMock())
    monkeypatch.setattr(tray, "SettingsOpener", MagicMock())
    monkeypatch.setattr(tray, "wire_visual", MagicMock())
    monkeypatch.setattr(tray, "start_history", lambda: (MagicMock(), MagicMock()))
    assert tray.run_tray() == 0
    assert order[0][0] == "icon"  # antes do controlador e do widget
    icon = order[0][1]
    assert isinstance(icon, QIcon)
    assert sorted(s.width() for s in icon.availableSizes()) == sorted(ICON_SIZES)


def test_janela_real_herda_o_icone_do_app(qapp):
    from PySide6.QtWidgets import QWidget

    previous = qapp.windowIcon()
    try:
        qapp.setWindowIcon(app_icon())
        window = QWidget()
        sizes = sorted(s.width() for s in window.windowIcon().availableSizes())
        assert sizes == sorted(ICON_SIZES)
    finally:
        qapp.setWindowIcon(previous)
