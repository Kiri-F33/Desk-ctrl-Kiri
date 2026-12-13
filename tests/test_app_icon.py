import pytest
from PySide6.QtWidgets import QApplication

from desk_ctrl.app_icon import ICON_SIZES, app_icon


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _lightness(icon, size):
    image = icon.pixmap(size, size).toImage()
    solid = [
        image.pixelColor(x, y).lightness()
        for x in range(image.width())
        for y in range(image.height())
        if image.pixelColor(x, y).alpha() == 255
    ]
    return sum(solid) / len(solid)


def test_tem_todos_os_tamanhos(qapp):
    assert sorted(s.width() for s in app_icon().availableSizes()) == sorted(ICON_SIZES)


@pytest.mark.parametrize("size", (16, 32, 256))
def test_aparece_na_barra_de_titulo_clara_e_na_escura(qapp, size):
    assert _lightness(app_icon(dark=True), size) > 200
    assert _lightness(app_icon(dark=False), size) < 60
