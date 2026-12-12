"""Visuais Moderno e Clássico: config, menu, Configurações, troca ao vivo e Clássico intacto."""

import os
import subprocess
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QFont  # noqa: E402
from PySide6.QtWidgets import QApplication, QFrame  # noqa: E402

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
from desk_ctrl.flyout import DeviceCard, FlyoutPanel  # noqa: E402
from desk_ctrl.history_chart import segmented_style  # noqa: E402
from desk_ctrl.monitor import DeviceStatus  # noqa: E402
from desk_ctrl.settings_window import SettingsOpener, SettingsWindow  # noqa: E402
from desk_ctrl.taskbar_widget import TaskbarWidget, build_items  # noqa: E402
from desk_ctrl.tray_hub import TrayController, wire_visual  # noqa: E402
from desk_ctrl.visual import VISUAL_LABELS, make_font, metrics_for, theme_colors  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 5, 14, 30)


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def _status(level: int = 50, device_id: str = "a", **kw) -> DeviceStatus:
    asleep = kw.pop("asleep", False)
    return DeviceStatus(Device(device_id, "Mouse", level, via="2.4 GHz", **kw), NOW, asleep=asleep)


def _menu_visual(controller: TrayController):
    return [a for a in controller.menu.actions() if a.text() == "Visual"][0].menu()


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


def test_abas_do_classico_tem_o_mesmo_estilo_de_antes():
    theme = theme_colors(False)
    assert segmented_style(theme) == (
        "QPushButton { background: transparent; border: 1px solid transparent;"
        " border-radius: 6px; padding: 4px 11px; color: #5c5c5c; }"
        "QPushButton:focus { border-color: #1a1a1a; }"
        "QPushButton:checked { background: rgba(128,128,128,56); color: #1a1a1a; }"
        "QPushButton:hover:!checked { background: rgba(128,128,128,30); }"
    )


def test_cartao_do_classico_usa_barra_de_6_e_so_verde_ou_vermelho(qapp):
    card = DeviceCard()
    card.update_status(_status(80, charging=True), 20, theme_colors(False), NOW)
    assert card.bar.height() == 6
    assert card.bar._fill.name() == "#16a34a"  # carregando não ganha cor própria
    assert card.percent_label.styleSheet().count("#1a1a1a") == 1  # percentual em texto normal
    assert card.name_label.font().pixelSize() == 14
    assert card.layout().contentsMargins().left() == 14


def test_painel_classico_nao_tem_pastilha_nem_cartao_de_aviso(qapp):
    panel = FlyoutPanel(visual=VISUAL_CLASSICO)
    panel.set_error("falhou")
    assert panel._tabs.styleSheet() == ""
    assert "background: transparent" in panel._empty.styleSheet()
    assert "border" not in panel._empty.styleSheet()


def test_widget_classico_usa_fontes_e_cores_de_antes(qapp):
    widget = TaskbarWidget(visual=VISUAL_CLASSICO)
    assert widget._glyph_font.pixelSize() == 16 and widget._text_font.pixelSize() == 13
    assert widget._text_font.family() == "Segoe UI"
    charging = build_items([_status(97, charging=True)], 20, True)[0]
    assert charging.color.name() == "#1a1a1a"  # sem cor própria para carregando


# -- Moderno -----------------------------------------------------------------------------------


def test_cartao_moderno_tem_barra_fina_e_cor_so_onde_informa(qapp):
    theme = theme_colors(False, VISUAL_MODERNO)
    card = DeviceCard()
    card.update_status(_status(80), 20, theme, NOW)
    assert card.bar.height() == 4
    assert card.bar._fill.name() == theme.ok.name() != theme.charge.name()
    card.update_status(_status(80, charging=True), 20, theme, NOW)
    assert card.bar._fill.name() == theme.charge.name()
    assert theme.charge.name() in card.percent_label.styleSheet()
    card.update_status(_status(12), 20, theme, NOW)
    assert card.bar._fill.name() == theme.low.name()
    card.update_status(_status(12, charging=True), 20, theme, NOW)
    assert card.bar._fill.name() == theme.low.name()  # baixa vence carregando, como no widget
    card.update_status(_status(80, asleep=True), 20, theme, NOW)
    assert card.bar._fill.name() == theme.asleep.name()


def test_painel_moderno_tem_abas_em_pastilha_e_estados_em_cartao(qapp):
    panel = FlyoutPanel(visual=VISUAL_MODERNO)
    panel.set_error("falhou")
    assert "border-radius: 8px" in panel._tabs.styleSheet()
    assert "border-radius: 8px" in panel._empty.styleSheet()
    assert theme_colors(False, VISUAL_MODERNO).low.name() in panel._empty.styleSheet()


def test_widget_moderno_pinta_carregando_de_verde(qapp):
    theme = theme_colors(dark=False, visual=VISUAL_MODERNO)
    items = build_items([_status(97, charging=True)], 20, True, VISUAL_MODERNO)
    assert items[0].color.name() == theme.charge.name()
    low = build_items([_status(12)], 20, True, VISUAL_MODERNO)[0]
    assert low.color.name() == theme.low_on_bar.name()


# -- troca em tempo real: painel e widget ------------------------------------------------------


def test_painel_aberto_troca_de_visual_na_hora(qapp):
    panel = FlyoutPanel(visual=VISUAL_CLASSICO)
    panel.set_statuses([_status(50), _status(70, "b")])
    panel.show()
    try:
        card = next(iter(panel._cards.values()))
        height_before = panel.height()
        assert card.bar.height() == 6
        panel.set_visual(VISUAL_MODERNO)
        QApplication.processEvents()
        assert panel.visual() == VISUAL_MODERNO
        assert card.bar.height() == 4
        assert card.layout().contentsMargins().left() == 16
        assert "border-radius: 8px" in panel._tabs.styleSheet() or not panel._tabs.isVisible()
        assert panel.isVisible() and panel.height() != height_before
        panel.set_visual(VISUAL_CLASSICO)
        QApplication.processEvents()
        assert card.bar.height() == 6 and card.layout().contentsMargins().left() == 14
        assert panel.height() == height_before  # voltar ao Clássico devolve a altura de antes
    finally:
        panel.close()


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


def test_menu_tem_submenu_visual_com_os_dois_e_o_atual_marcado(qapp):
    controller = TrayController(lambda: Config(visual=VISUAL_CLASSICO), reader=lambda: [])
    submenu = _menu_visual(controller)
    assert [a.text() for a in submenu.actions()] == ["Moderno", "Clássico"]
    assert [a.isCheckable() for a in submenu.actions()] == [True, True]
    assert [a.isChecked() for a in submenu.actions()] == [False, True]
    assert submenu.actions()[0].actionGroup().isExclusive()


def test_escolher_no_menu_troca_marca_emite_e_grava(qapp):
    saved: list[Config] = []
    config = Config(visual=VISUAL_MODERNO, interval_s=90)
    controller = TrayController(lambda: config, reader=lambda: [], config_saver=saved.append)
    emitted: list[str] = []
    controller.visual_changed.connect(emitted.append)
    classic = _menu_visual(controller).actions()[1]
    classic.trigger()
    assert emitted == [VISUAL_CLASSICO] and controller.visual == VISUAL_CLASSICO
    assert [a.isChecked() for a in _menu_visual(controller).actions()] == [False, True]
    assert saved == [replace(config, visual=VISUAL_CLASSICO)]  # só o visual muda na gravação


def test_menu_grava_de_verdade_em_config_json(qapp):
    controller = TrayController(load_config, reader=lambda: [])
    _menu_visual(controller).actions()[1].trigger()
    assert load_config().visual == VISUAL_CLASSICO
    _menu_visual(controller).actions()[0].trigger()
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


def test_vindo_das_configuracoes_marca_o_menu_sem_regravar(qapp):
    saved: list[Config] = []
    controller = TrayController(Config, reader=lambda: [], config_saver=saved.append)
    controller.set_visual(VISUAL_CLASSICO, persist=False)
    assert [a.isChecked() for a in _menu_visual(controller).actions()] == [False, True]
    assert saved == []


# -- caixa Visual nas Configurações -----------------------------------------------------------


def _window(visual: str = VISUAL_MODERNO, devices=(), save=None):
    return SettingsWindow(
        Config(visual=visual),
        False,
        apply_autostart=lambda _e: None,
        save=save or (lambda _c: None),
        devices=devices,
    )


def test_caixa_visual_lista_os_dois_e_abre_no_da_config(qapp):
    for visual in VISUALS:
        window = _window(visual)
        combo = window.visual_combo
        assert [combo.itemText(i) for i in range(combo.count())] == ["Moderno", "Clássico"]
        assert combo.currentData() == visual


def test_caixa_visual_vai_para_a_config_gravada(qapp):
    saved: list[Config] = []
    window = _window(VISUAL_MODERNO, save=saved.append)
    window.visual_combo.setCurrentIndex(window.visual_combo.findData(VISUAL_CLASSICO))
    window.save_clicked()
    assert saved[-1].visual == VISUAL_CLASSICO


def test_configuracoes_trocam_de_visual_na_hora_sem_perder_o_digitado(qapp):
    device = _status(60)
    window = _window(VISUAL_MODERNO, devices=[device])
    window.show()
    try:
        window.alias_rows["a"].edit.setText("Meu mouse")
        window.interval_combo.setCurrentIndex(0)

        def cards() -> list[QFrame]:
            # o corpo antigo só é destruído no próximo laço de eventos: ele já está oculto
            return [
                f
                for f in window.findChildren(QFrame)
                if f.objectName() == "sectionCard" and f.isVisible()
            ]

        assert len(cards()) == 2 and window.styleSheet()
        window.set_visual(VISUAL_CLASSICO)
        QApplication.processEvents()
        assert cards() == [] and window.styleSheet() == ""
        assert window.visual_combo.currentData() == VISUAL_CLASSICO
        assert window.alias_rows["a"].edit.text() == "Meu mouse"
        assert window.interval_combo.currentIndex() == 0
        for widget in (
            window.start_check,
            window.interval_combo,
            window.threshold_spin,
            window.mode_combo,
            window.visual_combo,
            window.asleep_check,
            window.save_button,
            window.cancel_button,
            window._alias_area,
            window.alias_rows["a"],
        ):
            assert widget.isVisible() and window.isAncestorOf(widget)
        window.set_visual(VISUAL_MODERNO)
        QApplication.processEvents()
        assert len(cards()) == 2
        assert window.alias_rows["a"].isVisible() and window.save_button.isVisible()
        assert window.alias_rows["a"].edit.text() == "Meu mouse"
    finally:
        window.close()


def test_configuracoes_moderno_tem_secoes_em_cartoes_e_fonte_da_marca(qapp):
    window = _window(VISUAL_MODERNO)
    titles = {label.text(): label for label in window.findChildren(type(window.no_devices_label))}
    assert {"Geral", "Dispositivos"} <= set(titles)
    assert titles["Geral"].font().families()[0] == "Segoe UI Variable Text"
    classic = _window(VISUAL_CLASSICO)
    assert "Geral" not in {label.text() for label in classic.findChildren(type(titles["Geral"]))}


def test_erro_das_configuracoes_continua_visivel_nos_dois_visuais(qapp):
    for visual in VISUALS:
        window = _window(visual)
        window._show_error("falhou ao gravar")
        window.show()
        QApplication.processEvents()
        assert window.error_label.isVisible() and "falhou" in window.error_label.text()
        window.close()


def test_abrir_a_janela_usa_o_visual_escolhido_pelo_menu_mesmo_sem_gravar(qapp):
    opener = SettingsOpener(lambda: Config(visual=VISUAL_MODERNO), on_saved=lambda _c: None)
    opener.set_visual(VISUAL_CLASSICO)  # o menu escolheu, mas a gravação falhou
    window = opener.open()
    try:
        assert window.visual() == VISUAL_CLASSICO
        opener.set_visual(VISUAL_MODERNO)  # janela aberta acompanha
        assert window.visual() == VISUAL_MODERNO
        assert window.visual_combo.currentData() == VISUAL_MODERNO
    finally:
        window.close()


# -- tudo junto: o menu troca painel, widget e Configurações -----------------------------------


def test_escolha_no_menu_chega_ao_painel_ao_widget_e_as_configuracoes(qapp):
    controller = TrayController(Config, reader=lambda: [], config_saver=lambda _c: None)
    panel = FlyoutPanel(visual=controller.visual)
    widget = TaskbarWidget(visual=controller.visual)
    settings = SettingsOpener(Config, on_saved=lambda _c: None)
    wire_visual(controller, panel, widget, settings)
    window = settings.open()
    try:
        assert (panel.visual(), widget._visual, window.visual()) == (VISUAL_MODERNO,) * 3
        _menu_visual(controller).actions()[1].trigger()
        assert (panel.visual(), widget._visual, window.visual()) == (VISUAL_CLASSICO,) * 3
        assert window.visual_combo.currentData() == VISUAL_CLASSICO
    finally:
        window.close()


def test_salvar_nas_configuracoes_troca_o_visual_de_todos(qapp):
    controller = TrayController(Config, reader=lambda: [], config_saver=lambda _c: None)
    panel = FlyoutPanel(visual=controller.visual)
    widget = TaskbarWidget(visual=controller.visual)
    settings = SettingsOpener(Config, on_saved=lambda cfg: controller.set_visual(cfg.visual, False))
    wire_visual(controller, panel, widget, settings)
    window = settings.open()
    try:
        window.visual_combo.setCurrentIndex(window.visual_combo.findData(VISUAL_CLASSICO))
        window.save_button.click()
        assert (panel.visual(), widget._visual) == (VISUAL_CLASSICO, VISUAL_CLASSICO)
        assert [a.isChecked() for a in _menu_visual(controller).actions()] == [False, True]
    finally:
        window.close()


def test_fonte_padrao_do_qt_nao_e_tocada_no_classico(qapp):
    window = _window(VISUAL_CLASSICO, devices=[_status(60)])
    row = window.alias_rows["a"]
    assert row.name_label.styleSheet() == "" and row.detail_label.styleSheet() == ""
    assert row.name_label.font() == QFont() or row.name_label.font().family() == QFont().family()


# -- ferramenta de captura ---------------------------------------------------------------------


def test_captura_aceita_visual_moderno(tmp_path: Path) -> None:
    saida = tmp_path / "png"
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "APPDATA": str(tmp_path / "real")}
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "tools" / "captura_ui.py"),
            str(saida),
            "--visual",
            "moderno",
            "--tema",
            "claro",
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert (saida / "moderno-claro-painel-dispositivos.png").stat().st_size > 200
    assert (saida / "moderno-claro-configuracoes.png").stat().st_size > 200
    assert not list(saida.glob("classico-*"))
    assert not (tmp_path / "real").exists()


def test_captura_recusa_visual_desconhecido(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "captura_ui.py"), str(tmp_path), "--visual", "xyz"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode != 0 and "xyz" in result.stderr
