import pytest
from PySide6.QtWidgets import QApplication

from desk_ctrl.app_icon import ICON_SIZES, app_icon


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_tem_todos_os_tamanhos(qapp):
    assert sorted(s.width() for s in app_icon().availableSizes()) == sorted(ICON_SIZES)


@pytest.mark.parametrize("size", (16, 32, 256))
def test_o_desenho_aparece_na_barra_clara_e_na_escura(qapp, size):
    image = app_icon().pixmap(size, size).toImage()
    shades = [
        image.pixelColor(x, y).lightness()
        for x in range(size) for y in range(size) if image.pixelColor(x, y).alpha() == 255
    ]  # fmt: skip
    assert min(shades) < 60 and max(shades) > 230  # fundo escuro e desenho claro no mesmo ícone
