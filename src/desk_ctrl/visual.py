"""Visuais da interface (Clássico e Moderno): cores, medidas e fontes num só lugar.

Os widgets não guardam número de aparência: pedem a `Theme` (cores, por tema claro/escuro) e a
`Metrics` (medidas e fontes) do visual em uso. O Clássico é o visual de antes do redesenho e
precisa continuar igual; o Moderno é o visual novo, no estilo do Windows 11 (Fluent).
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtGui import QColor, QFont

from desk_ctrl.config import DEFAULT_VISUAL, VISUAL_CLASSICO, VISUAL_MODERNO, VISUALS

__all__ = [
    "COLOR_ASLEEP",
    "COLOR_LOW",
    "COLOR_LOW_ON_DARK",
    "COLOR_OK",
    "DEFAULT_VISUAL",
    "DISPLAY_FAMILIES",
    "VISUALS",
    "VISUAL_CLASSICO",
    "VISUAL_LABELS",
    "VISUAL_MODERNO",
    "Metrics",
    "Theme",
    "make_font",
    "metrics_for",
    "rgba",
    "theme_colors",
]

# Nome de cada visual na tela (menu e Configurações), na ordem em que aparecem.
VISUAL_LABELS = {VISUAL_MODERNO: "Moderno", VISUAL_CLASSICO: "Clássico"}

COLOR_OK = QColor("#16a34a")
COLOR_LOW = QColor("#dc2626")
COLOR_LOW_ON_DARK = QColor("#f87171")  # o mesmo vermelho, mais claro para contrastar no escuro
COLOR_ASLEEP = QColor("#6b7280")

# Fontes do Windows 11; sem a Variable (Windows 10), cai na Segoe UI.
MODERN_FAMILIES = ("Segoe UI Variable Text", "Segoe UI")
# Números grandes (o percentual) usam a Display, como os painéis do Windows 11.
DISPLAY_FAMILIES = ("Segoe UI Variable Display", "Segoe UI")


def rgba(color: QColor) -> str:
    """A cor em CSS do Qt, com a transparência: `rgba(r,g,b,a)` (a de 0 a 255)."""
    return f"rgba({color.red()},{color.green()},{color.blue()},{color.alpha()})"


@dataclass(frozen=True)
class Theme:
    """Cores de um visual num tema (claro ou escuro)."""

    text: QColor
    subtext: QColor
    card: QColor  # translúcido: deixa o tom do Mica aparecer por baixo
    solid_bg: QColor  # fundo quando o Mica não está disponível
    track: QColor
    low: QColor  # bateria baixa: texto, ícone e barra
    low_on_bar: QColor  # o mesmo vermelho, para o texto pequeno do widget sobre a barra de tarefas
    visual: str
    ok: QColor  # barra com a bateria em dia
    charge: QColor  # carregando
    asleep: QColor  # dormindo (leitura velha)
    border: QColor  # contorno do cartão (transparente no Clássico)
    accent: QColor  # foco, botão principal, escolha
    on_accent: QColor  # texto sobre o accent
    segment_bg: QColor  # fundo do controle de abas
    segment_on: QColor  # aba escolhida
    segment_on_border: QColor
    grid: QColor  # linhas do gráfico
    page: QColor  # fundo da janela de Configurações
    section: QColor  # cartão de uma seção das Configurações
    section_border: QColor

    def bar_color(
        self, level: int | None, asleep: bool, threshold: int, charging: bool = False
    ) -> QColor:
        """Cor da barra: apagada se dormindo, vermelha se baixa, senão verde/neutra."""
        if asleep or level is None:
            return self.asleep
        if level <= threshold:
            return self.low
        return self.charge if charging else self.ok


def theme_colors(dark: bool, visual: str = VISUAL_CLASSICO) -> Theme:
    if visual == VISUAL_MODERNO:
        return _modern_colors(dark)
    return _classic_colors(dark)


def _classic_colors(dark: bool) -> Theme:
    transparent = QColor(0, 0, 0, 0)
    common = {
        "visual": VISUAL_CLASSICO,
        "ok": COLOR_OK,
        "charge": COLOR_OK,
        "asleep": COLOR_ASLEEP,
        "border": transparent,
        "segment_bg": transparent,
        "segment_on": QColor(128, 128, 128, 56),
        "segment_on_border": transparent,
        "grid": QColor(128, 128, 128, 60),
        "accent": QColor("#60cdff") if dark else QColor("#0067c0"),
        "on_accent": QColor("#000000") if dark else QColor("#ffffff"),
    }
    if dark:
        return Theme(
            text=QColor("#ffffff"),
            subtext=QColor("#b8b8b8"),
            card=QColor(255, 255, 255, 15),
            solid_bg=QColor("#202020"),
            track=QColor("#4a4a4a"),
            low=COLOR_LOW_ON_DARK,
            low_on_bar=COLOR_LOW_ON_DARK,
            page=QColor("#202020"),
            section=QColor("#2b2b2b"),
            section_border=QColor("#363636"),
            **common,
        )
    return Theme(
        text=QColor("#1a1a1a"),
        subtext=QColor("#5c5c5c"),
        card=QColor(255, 255, 255, 170),
        solid_bg=QColor("#f3f3f3"),
        track=QColor("#d6d6d6"),
        low=COLOR_LOW,
        low_on_bar=COLOR_LOW,
        page=QColor("#f3f3f3"),
        section=QColor("#fbfbfb"),
        section_border=QColor("#e5e5e5"),
        **common,
    )


def _modern_colors(dark: bool) -> Theme:
    if dark:
        return Theme(
            text=QColor("#ffffff"),
            subtext=QColor("#c2c2c2"),
            card=QColor(255, 255, 255, 13),
            solid_bg=QColor("#202020"),
            track=QColor(255, 255, 255, 36),
            low=COLOR_LOW_ON_DARK,
            low_on_bar=COLOR_LOW_ON_DARK,
            visual=VISUAL_MODERNO,
            ok=QColor("#e6e6e6"),
            charge=QColor("#6ccb5f"),
            asleep=QColor("#8a8a8a"),
            border=QColor(255, 255, 255, 20),
            accent=QColor("#60cdff"),
            on_accent=QColor("#000000"),
            segment_bg=QColor(255, 255, 255, 15),
            segment_on=QColor(255, 255, 255, 30),
            segment_on_border=QColor(255, 255, 255, 20),
            grid=QColor(255, 255, 255, 28),
            page=QColor("#202020"),
            section=QColor("#2b2b2b"),
            section_border=QColor("#383838"),
        )
    return Theme(
        text=QColor("#1a1a1a"),
        subtext=QColor("#5c5c5c"),
        card=QColor(255, 255, 255, 178),
        solid_bg=QColor("#f3f3f3"),
        track=QColor(0, 0, 0, 26),
        low=QColor("#c42b1c"),  # um vermelho só por tema: 4,5:1 no cartão e na barra clara
        low_on_bar=QColor("#c42b1c"),
        visual=VISUAL_MODERNO,
        ok=QColor("#3d3d3d"),
        charge=QColor("#0f7b0f"),
        asleep=QColor("#9a9a9a"),
        border=QColor(0, 0, 0, 22),
        accent=QColor("#0067c0"),
        on_accent=QColor("#ffffff"),
        segment_bg=QColor(0, 0, 0, 12),
        segment_on=QColor(255, 255, 255, 235),
        segment_on_border=QColor(0, 0, 0, 20),
        grid=QColor(0, 0, 0, 22),
        page=QColor("#f3f3f3"),
        section=QColor("#fbfbfb"),
        section_border=QColor("#e5e5e5"),
    )


@dataclass(frozen=True)
class Metrics:
    """Medidas e fontes de um visual (em pixels). O Moderno segue a grade de 4 px."""

    visual: str
    modern: bool  # atalho: tudo o que só o Moderno faz
    families: tuple[str, ...]  # fontes de texto; vazio = a fonte única do Clássico
    # painel
    panel_spacing: int  # entre abas e conteúdo
    cards_spacing: int  # entre cartões
    # cartão de dispositivo
    card_margin_x: int
    card_margin_y: int
    card_inner_spacing: int  # entre a linha do nome e a barra
    card_gap: int  # entre ícone, texto e percentual
    icon_box: int
    icon_px: int
    name_px: int
    sub_px: int
    pct_px: int
    bar_height: int
    card_radius: int
    empty_height: int
    # histórico
    history_pad: int  # margem interna do cartão do gráfico
    history_spacing: int
    chart_px: int
    line_width: float
    # widget da barra de tarefas
    widget_glyph_px: int
    widget_text_px: int
    widget_item_gap: int
    widget_glyph_gap: int
    # abas segmentadas
    segment_pad: int  # margem do contêiner
    segment_gap: int
    # janela de Configurações
    settings_margin: tuple[int, int, int, int]
    settings_spacing: int


CLASSIC = Metrics(
    visual=VISUAL_CLASSICO,
    modern=False,
    families=(),
    panel_spacing=8,
    cards_spacing=8,
    card_margin_x=14,
    card_margin_y=12,
    card_inner_spacing=10,
    card_gap=10,
    icon_box=32,
    icon_px=22,
    name_px=14,
    sub_px=12,
    pct_px=22,
    bar_height=6,
    card_radius=6,
    empty_height=64,
    history_pad=0,
    history_spacing=6,
    chart_px=11,
    line_width=2.0,
    widget_glyph_px=16,
    widget_text_px=13,
    widget_item_gap=12,
    widget_glyph_gap=4,
    segment_pad=0,
    segment_gap=4,
    settings_margin=(20, 20, 20, 16),
    settings_spacing=14,
)

MODERN = Metrics(
    visual=VISUAL_MODERNO,
    modern=True,
    families=MODERN_FAMILIES,
    panel_spacing=8,
    cards_spacing=8,
    card_margin_x=16,
    card_margin_y=12,
    card_inner_spacing=8,
    card_gap=12,
    icon_box=32,
    icon_px=20,
    name_px=14,
    sub_px=12,
    pct_px=20,
    bar_height=4,
    card_radius=8,
    empty_height=88,
    history_pad=12,
    history_spacing=8,
    chart_px=11,
    line_width=2.0,
    widget_glyph_px=14,
    widget_text_px=13,
    widget_item_gap=12,
    widget_glyph_gap=4,
    segment_pad=2,
    segment_gap=2,
    settings_margin=(24, 12, 24, 12),
    settings_spacing=8,
)


def metrics_for(visual: str) -> Metrics:
    return MODERN if visual == VISUAL_MODERNO else CLASSIC


def make_font(
    visual: str, pixel_size: int, weight: QFont.Weight | None = None, display: bool = False
) -> QFont:
    """Fonte de texto do visual: Segoe UI no Clássico, Segoe UI Variable no Moderno.

    `display` pede a Segoe UI Variable Display (números grandes); o Clássico a ignora.
    """
    metrics = metrics_for(visual)
    if metrics.families:
        font = QFont()
        font.setFamilies(list(DISPLAY_FAMILIES if display else metrics.families))
    else:
        font = QFont("Segoe UI")
    font.setPixelSize(pixel_size)
    if weight is not None:
        font.setWeight(weight)
    return font
