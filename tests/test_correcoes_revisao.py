"""Correções apontadas na revisão do visual Moderno (troca ao vivo, medidas, colunas, vermelho)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import gc  # noqa: E402
from collections.abc import Iterator  # noqa: E402
from datetime import datetime  # noqa: E402

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from desk_ctrl.battery import Device  # noqa: E402
from desk_ctrl.config import VISUAL_CLASSICO, VISUAL_MODERNO, Config  # noqa: E402
from desk_ctrl.flyout import FlyoutPanel  # noqa: E402
from desk_ctrl.history_chart import segmented_style  # noqa: E402
from desk_ctrl.monitor import DeviceStatus  # noqa: E402
from desk_ctrl.settings_window import AliasRow, SettingsWindow  # noqa: E402
from desk_ctrl.visual import MODERN_FAMILIES, metrics_for, theme_colors  # noqa: E402

NOW = datetime(2026, 12, 5, 14, 30)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _janelas_coletadas() -> Iterator[None]:
    yield
    gc.collect()


def _statuses() -> list[DeviceStatus]:
    old = datetime(2026, 12, 3, 21, 15)
    return [
        DeviceStatus(Device("a", "Teclado AK820", 32, via="2.4 GHz"), NOW, False),
        DeviceStatus(Device("b", "Mouse Logitech G305", 64, via="2.4 GHz"), old, True),
        DeviceStatus(Device("c", "Fone", 80, via="Bluetooth"), NOW, False),
    ]


def _window(visual: str) -> SettingsWindow:
    window = SettingsWindow(Config(visual=visual), False, lambda _e: None, lambda _c: None)
    window.set_devices(_statuses())
    window.show()
    QApplication.processEvents()
    return window


def _geometry(window: SettingsWindow) -> dict[str, tuple]:
    controls = {
        "save": window.save_button,
        "cancel": window.cancel_button,
        "interval": window.interval_combo,
        "threshold": window.threshold_spin,
        "mode": window.mode_combo,
        "visual": window.visual_combo,
        "start": window.start_check,
        "asleep": window.asleep_check,
    }
    result: dict[str, tuple] = {}
    for name, widget in controls.items():
        top = widget.mapTo(window, widget.rect().topLeft())
        result[name] = (widget.minimumWidth(), top.x(), widget.width(), widget.height())
    return result


def test_classico_depois_de_ir_ao_moderno_e_voltar_e_igual_ao_classico_novo(qapp):
    fresh = _window(VISUAL_CLASSICO)
    fresh_geometry = _geometry(fresh)
    fresh_sheet = fresh.save_button.styleSheet()
    fresh.close()

    window = _window(VISUAL_CLASSICO)
    window.set_visual(VISUAL_MODERNO)
    window.set_visual(VISUAL_CLASSICO)
    QApplication.processEvents()
    assert window.save_button.minimumWidth() == 0
    assert window.cancel_button.minimumWidth() == 0
    assert window.save_button.styleSheet() == fresh_sheet
    assert _geometry(window) == fresh_geometry
    window.close()


def test_medidas_do_moderno_sao_as_que_a_tela_usa(qapp):
    m = metrics_for(VISUAL_MODERNO)
    panel = FlyoutPanel()
    panel.set_visual(VISUAL_MODERNO)
    assert panel._layout.spacing() == m.panel_spacing
    assert panel._cards_layout.spacing() == m.cards_spacing
    window = _window(VISUAL_MODERNO)
    assert window._body_layout.spacing() == m.settings_spacing
    window.close()
    classic = _window(VISUAL_CLASSICO)
    assert classic._body_layout.spacing() == metrics_for(VISUAL_CLASSICO).settings_spacing
    classic.close()


def test_espacamentos_reais_do_moderno_estao_na_grade_de_4_px(qapp):
    panel = FlyoutPanel()
    panel.set_visual(VISUAL_MODERNO)
    window = _window(VISUAL_MODERNO)
    for spacing in (
        panel._layout.spacing(),
        panel._cards_layout.spacing(),
        window._body_layout.spacing(),
    ):
        assert spacing % 4 == 0
    window.close()


def test_familia_das_abas_vem_de_visual_py():
    style = segmented_style(theme_colors(False, VISUAL_MODERNO))
    family = ", ".join(f'"{name}"' for name in MODERN_FAMILIES)
    assert f"font-family: {family};" in style


def test_fontes_do_apelido_vem_das_medidas_do_moderno(qapp):
    m = metrics_for(VISUAL_MODERNO)
    row = AliasRow("")
    row.apply_visual(theme_colors(False, VISUAL_MODERNO))
    assert row.name_label.font().pixelSize() == m.name_px
    assert row.detail_label.font().pixelSize() == m.sub_px


@pytest.mark.parametrize("width", [580, 760])
def test_campos_de_apelido_do_moderno_comecam_no_mesmo_x(qapp, width):
    window = _window(VISUAL_MODERNO)
    window.resize(width, window.height())
    QApplication.processEvents()
    edits = [row.edit for row in window.alias_rows.values()]
    xs = {e.mapTo(window, e.rect().topLeft()).x() for e in edits}
    widths = {e.width() for e in edits}
    icons = {
        r.icon_combo.mapTo(window, r.icon_combo.rect().topLeft()).x()
        for r in window.alias_rows.values()
    }
    assert len(xs) == 1, xs
    assert len(widths) == 1, widths
    assert len(icons) == 1, icons
    window.close()


def test_vermelho_da_bateria_baixa_e_um_so_por_tema_em_cada_visual():
    for visual in (VISUAL_CLASSICO, VISUAL_MODERNO):
        for dark in (False, True):
            theme = theme_colors(dark, visual)
            assert theme.low.name() == theme.low_on_bar.name(), (visual, dark)


def test_vermelho_do_moderno_claro_passa_4_5_nas_duas_superficies():
    theme = theme_colors(False, VISUAL_MODERNO)

    def lum(c):
        def ch(v):
            v /= 255
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

        return 0.2126 * ch(c.red()) + 0.7152 * ch(c.green()) + 0.0722 * ch(c.blue())

    from PySide6.QtGui import QColor

    for bg in (QColor("#eef1f6"), QColor("#fbfbfb"), QColor("#f3f3f3")):
        hi, lo = sorted((lum(theme.low), lum(bg)), reverse=True)
        assert (hi + 0.05) / (lo + 0.05) >= 4.5, bg.name()
