"""As cores do app: o que é texto se lê, e o que é controle se vê."""

import pytest
from PySide6.QtGui import QColor

from desk_ctrl.look import look


def _light(color: str) -> float:
    def linear(v: float) -> float:
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = (linear(v) for v in QColor(color).getRgbF()[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    high, low = sorted((_light(a), _light(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize("dark", [True, False])
def test_texto_tem_contraste_de_leitura(dark: bool) -> None:
    c = look(dark)
    for ink, ground in (
        (c.text, c.page), (c.text, c.block), (c.text, c.button), (c.text, c.hover),
        (c.secondary, c.page), (c.secondary, c.block), (c.low, c.block), (c.charge, c.block),
        (c.on_accent, c.accent),
    ):  # fmt: skip
        assert contrast(ink, ground) >= 4.5, (ink, ground)


@pytest.mark.parametrize("dark", [True, False])
def test_trilho_cheio_se_separa_do_vazio(dark: bool) -> None:
    c = look(dark)
    assert contrast(c.on_accent, c.accent) >= 7  # o miolo da bolinha marca o ponto exato
    assert contrast(c.accent, c.groove) >= 1.6
