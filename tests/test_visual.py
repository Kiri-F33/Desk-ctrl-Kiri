"""Visuais Moderno e Clássico: config, menu, Configurações, troca ao vivo e Clássico intacto."""

import os
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from desk_ctrl.battery import Device  # noqa: E402
from desk_ctrl.config import (  # noqa: E402
    DEFAULT_VISUAL,
    VISUAL_CLASSICO,
    VISUAL_MODERNO,
    VISUALS,
    Config,
    from_dict,
    load_config,
    save_config,
)
from desk_ctrl.monitor import DeviceStatus  # noqa: E402
from desk_ctrl.taskbar_widget import TaskbarWidget, build_items  # noqa: E402
from desk_ctrl.tray_hub import TrayController
from desk_ctrl.visual import VISUAL_LABELS, make_font, metrics_for, theme_colors  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 5, 14, 30)


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def _status(level: int = 50, device_id: str = "a", **kw) -> DeviceStatus:
    asleep = kw.pop("asleep", False)
    return DeviceStatus(Device(device_id, "Mouse", level, via="2.4 GHz", **kw), NOW, asleep=asleep)


# -- config -----------------------------------------------------------------------------------


def test_padrao_e_moderno_e_os_dois_nomes_existem():
    assert Config().visual == DEFAULT_VISUAL == VISUAL_MODERNO
    assert VISUALS == (VISUAL_MODERNO, VISUAL_CLASSICO)


@pytest.mark.parametrize("valor", ["Moderno", "", "futuro", 3, None, ["moderno"], True])
def test_valor_invalido_no_arquivo_vira_o_padrao(valor):
    assert from_dict({"visual": valor}).visual == DEFAULT_VISUAL


@pytest.mark.parametrize("visual", VISUALS)
def test_visual_sobrevive_a_ida_e_volta(tmp_path, visual):
    path = tmp_path / "config.json"
    save_config(Config(visual=visual, interval_s=60), path)
    assert load_config(path).visual == visual
    assert load_config(path).interval_s == 60  # o resto não se perde


def test_config_sem_o_campo_abre_no_padrao(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"interval_s": 60}', encoding="utf-8")
    assert load_config(path).visual == DEFAULT_VISUAL


def test_visual_invalido_gravado_volta_corrigido(tmp_path):
    path = tmp_path / "config.json"
    save_config(Config(visual="xyz"), path)
    assert '"visual": "moderno"' in path.read_text(encoding="utf-8")


# -- ponto único de cores, medidas e fontes ----------------------------------------------------


def test_cada_visual_tem_nome_na_tela():
    assert VISUAL_LABELS == {VISUAL_MODERNO: "Moderno", VISUAL_CLASSICO: "Clássico"}


def _luminance(color: QColor) -> float:
    def channel(value: int) -> float:
        c = value / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return (
        0.2126 * channel(color.red())
        + 0.7152 * channel(color.green())
        + 0.0722 * channel(color.blue())
    )


def _contrast(a: QColor, b: QColor) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _over(top: QColor, bottom: QColor) -> QColor:
    """`top` (com transparência) sobre `bottom` opaco."""
    alpha = top.alpha() / 255
    mix = [
        round(t * alpha + b * (1 - alpha))
        for t, b in zip(top.getRgb()[:3], bottom.getRgb()[:3], strict=True)
    ]
    return QColor(*mix)


@pytest.mark.parametrize("dark", [False, True])
def test_moderno_tem_contraste_aa_nas_superficies_onde_o_texto_fica(dark):
    theme = theme_colors(dark, VISUAL_MODERNO)
    card = _over(theme.card, theme.solid_bg)
    for name in ("text", "subtext", "low", "charge"):
        assert _contrast(getattr(theme, name), card) >= 4.5, name
    assert _contrast(theme.text, theme.page) >= 4.5
    assert _contrast(theme.low, theme.section) >= 4.5  # o erro das Configurações
    assert _contrast(theme.on_accent, theme.accent) >= 4.5  # botão Salvar
    taskbar = QColor("#1c1c1c" if dark else "#eef1f6")
    assert _contrast(theme.low_on_bar, taskbar) >= 4.5
    assert _contrast(theme.charge, taskbar) >= 4.5


def test_moderno_usa_a_grade_de_4_px():
    m = metrics_for(VISUAL_MODERNO)
    for name in (
        "panel_spacing",
        "cards_spacing",
        "card_margin_x",
        "card_margin_y",
        "card_inner_spacing",
        "card_gap",
        "icon_box",
        "icon_px",
        "bar_height",
        "card_radius",
        "history_pad",
        "history_spacing",
        "widget_item_gap",
        "widget_glyph_gap",
        "settings_spacing",
    ):
        assert getattr(m, name) % 4 == 0, name
    assert all(v % 4 == 0 for v in m.settings_margin)


def test_o_estado_baixa_tem_um_vermelho_so_em_cada_visual_e_tema():
    # Entre telas (widget, painel, dica, Configurações) a cor é a mesma; entre visuais pode mudar.
    for visual in (VISUAL_MODERNO, VISUAL_CLASSICO):
        for dark in (False, True):
            theme = theme_colors(dark, visual)
            assert theme.low.name() == theme.low_on_bar.name(), (visual, dark)


def test_fonte_do_moderno_prefere_a_variable_e_a_do_classico_nao_mudou(qapp):
    modern, classic = make_font(VISUAL_MODERNO, 14), make_font(VISUAL_CLASSICO, 14)
    assert modern.families()[0] == "Segoe UI Variable Text"
    assert "Segoe UI" in modern.families()
    assert classic.family() == "Segoe UI" and classic.pixelSize() == 14


# -- Clássico inalterado -----------------------------------------------------------------------


def test_cores_do_classico_sao_as_de_antes():
    light, dark = theme_colors(False), theme_colors(True)
    assert (light.text.name(), light.subtext.name(), light.solid_bg.name()) == (
        "#1a1a1a",
        "#5c5c5c",
        "#f3f3f3",
    )
    assert (dark.text.name(), dark.subtext.name(), dark.solid_bg.name()) == (
        "#ffffff",
        "#b8b8b8",
        "#202020",
    )
    assert light.card.getRgb() == (255, 255, 255, 170) and dark.card.getRgb() == (255, 255, 255, 15)
    assert light.track.name() == "#d6d6d6" and dark.track.name() == "#4a4a4a"
    assert light.ok.name() == light.charge.name() == "#16a34a"  # verde para qualquer nível em dia


def test_medidas_do_classico_sao_as_de_antes():
    m = metrics_for(VISUAL_CLASSICO)
    assert (m.card_margin_x, m.card_margin_y, m.card_inner_spacing, m.card_gap) == (14, 12, 10, 10)
    assert (m.icon_box, m.icon_px, m.name_px, m.sub_px, m.pct_px) == (32, 22, 14, 12, 22)
    assert (m.bar_height, m.card_radius, m.segment_pad, m.segment_gap) == (6, 6, 0, 4)
    assert (m.widget_glyph_px, m.widget_text_px, m.widget_item_gap) == (16, 13, 12)
    assert m.settings_margin == (20, 20, 20, 16) and m.settings_spacing == 14


def test_widget_classico_usa_fontes_e_cores_de_antes(qapp):
    widget = TaskbarWidget(visual=VISUAL_CLASSICO)
    assert widget._glyph_font.pixelSize() == 16 and widget._text_font.pixelSize() == 13
    assert widget._text_font.family() == "Segoe UI"
    charging = build_items([_status(97, charging=True)], 20, True)[0]
    assert charging.color.name() == "#1a1a1a"  # sem cor própria para carregando


# -- Moderno -----------------------------------------------------------------------------------


def test_widget_moderno_so_pinta_o_numero_se_estiver_baixo(qapp):
    theme = theme_colors(dark=False, visual=VISUAL_MODERNO)
    items = build_items([_status(97, charging=True)], 20, True, VISUAL_MODERNO)
    assert items[0].charging and items[0].color.name() == "#1a1a1a"  # quem avisa é o raio
    low = build_items([_status(12)], 20, True, VISUAL_MODERNO)[0]
    assert low.color.name() == theme.low_on_bar.name()


# -- troca em tempo real: painel e widget ------------------------------------------------------


def test_widget_troca_de_visual_na_hora(qapp):
    widget = TaskbarWidget(visual=VISUAL_CLASSICO)
    widget.set_statuses([_status(50)])
    classic_glyph = widget._glyph_font.pixelSize()
    widget.set_visual(VISUAL_MODERNO)
    assert widget._glyph_font.pixelSize() < classic_glyph
    assert widget._text_font.families()[0] == "Segoe UI Variable Text"
    widget.set_visual(VISUAL_CLASSICO)
    assert widget._glyph_font.pixelSize() == classic_glyph
    assert widget._text_font.family() == "Segoe UI"


# -- menu do clique direito --------------------------------------------------------------------


def test_escolher_troca_emite_e_grava(qapp):
    saved: list[Config] = []
    config = Config(visual=VISUAL_MODERNO, interval_s=90)
    controller = TrayController(lambda: config, reader=lambda: [], config_saver=saved.append)
    emitted: list[str] = []
    controller.visual_changed.connect(emitted.append)
    controller.set_visual(VISUAL_CLASSICO)
    assert emitted == [VISUAL_CLASSICO] and controller.visual == VISUAL_CLASSICO
    assert saved == [replace(config, visual=VISUAL_CLASSICO)]  # só o visual muda na gravação


def test_grava_de_verdade_em_config_json(qapp):
    controller = TrayController(load_config, reader=lambda: [])
    controller.set_visual(VISUAL_CLASSICO)
    assert load_config().visual == VISUAL_CLASSICO
    controller.set_visual(VISUAL_MODERNO)
    assert load_config().visual == VISUAL_MODERNO


def test_escolher_o_que_ja_esta_nao_emite_nem_regrava(qapp):
    saved: list[Config] = []
    controller = TrayController(Config, reader=lambda: [], config_saver=saved.append)
    emitted: list[str] = []
    controller.visual_changed.connect(emitted.append)
    controller.set_visual(VISUAL_MODERNO)
    assert emitted == [] and saved == []


def test_visual_desconhecido_e_ignorado(qapp):
    controller = TrayController(Config, reader=lambda: [])
    controller.set_visual("xyz")
    assert controller.visual == VISUAL_MODERNO


def test_falha_ao_gravar_avisa_mas_o_visual_vale_na_sessao(qapp):
    def broken(_cfg: Config) -> None:
        raise OSError("disco cheio")

    controller = TrayController(Config, reader=lambda: [], config_saver=broken)
    errors: list[str] = []
    emitted: list[str] = []
    controller.visual_save_failed.connect(errors.append)
    controller.visual_changed.connect(emitted.append)
    controller.set_visual(VISUAL_CLASSICO)
    assert errors == ["disco cheio"] and emitted == [VISUAL_CLASSICO]


def test_vindo_das_configuracoes_nao_regrava(qapp):
    saved: list[Config] = []
    controller = TrayController(Config, reader=lambda: [], config_saver=saved.append)
    controller.set_visual(VISUAL_CLASSICO, persist=False)
    assert controller.visual == VISUAL_CLASSICO and saved == []


# -- caixa Visual nas Configurações -----------------------------------------------------------


# -- tudo junto: o menu troca painel, widget e Configurações -----------------------------------


# -- ferramenta de captura ---------------------------------------------------------------------
