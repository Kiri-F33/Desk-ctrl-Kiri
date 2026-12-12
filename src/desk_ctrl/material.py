"""Material do fundo do painel a partir da aparência do TranslucentTB (funções puras, sem Qt).

Regra: o painel fica um degrau acima do efeito da barra. `clear` vira blur suave, `blur` vira
acrílico, `acrylic`, `mica` e `opaque` ficam iguais e `normal` usa o fundo de sempre. A cor do
TranslucentTB tinge o material na proporção do alfa dela; com alfa zero vale o tom do tema.

Blur e acrílico são vidro de verdade, como os menus do Windows 11: a tinta do painel é baixa e
fixa (o fundo borrado aparece na margem e entre os cartões; só o tema claro sobre fundo escuro
encorpa a tinta, para não virar um cinza apagado), e quem garante a leitura é a
superfície dos cartões, abas e avisos (`Material.surface`). Nenhum texto fica direto sobre o vidro.
A superfície é a mais leve que deixa tudo legível sobre a pilha real: superfície + tinta + fundo
borrado. Com o fundo medido (`MeasuredBackdrop`, já borrado como o DWM borra), ela fica tão leve
quanto ele deixa, mas nunca abaixo da folga do fundo de reserva (`SURFACE_RESERVE_BACKDROP`):
a medição é uma só, antes de abrir, e o fundo pode clarear com o painel aberto. Sem medição, vale
o pior fundo previsto (preto e branco puros). O aviso de erro tem superfície própria
(`Material.notice`): nele o vermelho de bateria baixa é texto normal.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from desk_ctrl.translucenttb import Appearance, Rgba

Rgb = tuple[int, int, int]

KIND_DEFAULT = "default"  # o fundo de hoje (Mica do Windows 11, ou cor sólida do tema)
KIND_BLUR = "blur"
KIND_ACRYLIC = "acrylic"
KIND_MICA = "mica"
KIND_OPAQUE = "opaque"

_KIND_BY_ACCENT = {
    "clear": KIND_BLUR,
    "blur": KIND_ACRYLIC,
    "acrylic": KIND_ACRYLIC,
    "mica": KIND_MICA,
    "opaque": KIND_OPAQUE,
}

# Tom do tema (o opaco e o fundo sólido usam este).
TONE_LIGHT: Rgb = (243, 243, 243)
TONE_DARK: Rgb = (32, 32, 32)
# Tom do vidro: no escuro, um pouco mais claro que o tema, para o painel se destacar como vidro
# sobre papel de parede escuro (com o tom do tema, tinta e fundo ficavam da mesma cor).
GLASS_TONE_LIGHT: Rgb = (243, 243, 243)
GLASS_TONE_DARK: Rgb = (60, 60, 60)
# Opacidade da tinta do vidro: baixa, para o fundo borrado aparecer (blur, o mais leve).
GLASS_ALPHA = {
    False: {KIND_BLUR: 0.40, KIND_ACRYLIC: 0.50},
    True: {KIND_BLUR: 0.30, KIND_ACRYLIC: 0.40},
}
# Tema claro sobre fundo escuro e liso (papel de parede escuro): a tinta encorpa, como a camada de
# luminosidade dos menus claros do Windows 11, para o painel não virar um cinza médio apagado.
# Entre os dois limites de luminância do lado claro do fundo medido, a tinta sobe aos poucos.
GLASS_ALPHA_LIGHT_ON_DARK = {KIND_BLUR: 0.72, KIND_ACRYLIC: 0.80}
DARK_BACKDROP_LUMINANCE = (0.05, 0.18)  # abaixo da 1ª: tinta cheia; acima da 2ª: a de sempre
# Acabamento do vidro, pintado pelo painel: brilho leve no topo e borda de 1 px.
# Brilho: alfa 20 dá uns 12 a 15 níveis no alto da margem sobre fundo escuro, sumindo para baixo;
# acima disso, sobre papel de parede escuro, o texto fraco das abas pede cartões mais densos.
GLASS_GLOSS: Rgba = (255, 255, 255, 20)  # no topo; some até `GLASS_GLOSS_DIPS`
GLASS_GLOSS_DIPS = 56
GLASS_BORDER_LIGHT: Rgba = (0, 0, 0, 36)
GLASS_BORDER_DARK: Rgba = (255, 255, 255, 44)
# Superfície que carrega o contraste: a base do tema numa opacidade calculada, com a camada do
# cartão do tema por cima (no escuro, o leve brilho branco dos cartões do Windows 11).
SURFACE_BASE_LIGHT: Rgb = (255, 255, 255)
SURFACE_BASE_DARK: Rgb = TONE_DARK
_SURFACE_STEP = 0.05  # a opacidade da base sobe em degraus (não varia a cada abertura)
BACKDROP_MARGIN = 16  # níveis somados a cada canal do fundo medido, na direção ruim
# Folga para o fundo que muda depois de medido: a medição é feita uma vez, antes do `show()`, e
# com o painel aberto não dá para recapturar (a captura pegaria o próprio painel). No tema escuro,
# com fundo escuro medido, a superfície ia ao degrau zero (só o brilho branco de alfa 13 do
# cartão) e o texto ficava ilegível se o fundo clareasse (vídeo, janela de trás que muda). Com
# este cinza médio (luminância 0,22) sempre entre os fundos, a superfície continua legível até
# um fundo borrado médio; sobre papel de parede escuro o cartão muda uns 5 níveis, e a margem e o
# vão entre os cartões (o vidro) não mudam. No tema claro não muda nada (o cartão do tema já
# serve até sobre preto). Sem medição, o pior fundo previsto (preto e branco) já cobre este.
SURFACE_RESERVE_BACKDROP: Rgb = (128, 128, 128)

# Fundos extremos que o vidro pode ter atrás: preto e branco puros (janela branca, papel escuro).
BACKDROP_DARKEST: Rgb = (0, 0, 0)
BACKDROP_LIGHTEST: Rgb = (255, 255, 255)

# Camada do cartão que o Moderno pinta sobre o vidro (a mesma de `theme_colors(...).card`).
CARD_LIGHT: Rgba = (255, 255, 255, 178)
CARD_DARK: Rgba = (255, 255, 255, 13)
# Aba escolhida e aba sob o mouse (as de `visual._modern_colors` e `history_chart`).
SEGMENT_ON_LIGHT: Rgba = (255, 255, 255, 235)
SEGMENT_ON_DARK: Rgba = (255, 255, 255, 30)
SEGMENT_HOVER: Rgba = (128, 128, 128, 30)
# Pastilha das abas sobre o vidro no tema claro: a superfície um pouco mais escura. A aba
# escolhida é branca, como a superfície clara; sem a sombra as duas ficavam iguais.
SEGMENT_SHADE_LIGHT: Rgba = (0, 0, 0, 20)
# Pastilha do seletor de período do Histórico no tema escuro: fica dentro do cartão, que já é a
# superfície, e é só esta sombra clara (como a pastilha do tema escuro). Igual à superfície, ela
# sumia no cartão (superfície sobre superfície: 3 níveis sobre papel de parede escuro). As abas do
# painel, sobre o vidro, continuam com a pastilha igual à superfície.
SEGMENT_SHADE_DARK: Rgba = (255, 255, 255, 20)

# Cores de estado de cada tema (as de `visual._modern_colors`): baixa, carregando e dormindo.
STATE_COLORS_LIGHT: tuple[Rgb, Rgb, Rgb] = ((196, 43, 28), (15, 123, 15), (154, 154, 154))
STATE_COLORS_DARK: tuple[Rgb, Rgb, Rgb] = ((248, 113, 113), (108, 203, 95), (138, 138, 138))

MIN_CONTRAST_TEXT = 4.5
MIN_CONTRAST_SUBTEXT = 3.0
MIN_CONTRAST_STATE = 3.0  # baixa e carregando: percentual grande e em negrito
# O mesmo vermelho de bateria baixa é texto normal (13 px) no aviso de erro e no estado vazio com
# erro: ali vale MIN_CONTRAST_TEXT, sobre a superfície do aviso (`Material.notice`).


@dataclass(frozen=True)
class MeasuredBackdrop:
    """Fundo real atrás do painel, já borrado como o vidro borra, canal a canal e com a margem.

    `darkest` junta o menor valor de cada canal entre os blocos (pior caso do tema claro) e
    `lightest` o maior (pior caso do tema escuro). A tinta mistura cada canal em separado e a
    luminância cresce com cada canal, então esses dois limitam qualquer bloco, inclusive os de
    cor viva (um cinza de mesma luminância não limita: tinta clara sobre vermelho fica mais escura
    que sobre o cinza equivalente).
    """

    darkest: Rgb
    lightest: Rgb
    # Captura toda preta: papel de parede preto ou vídeo protegido (DRM) cobrindo tudo, que dão a
    # mesma captura. A tinta usa a medida (o preto); a superfície, o pior fundo previsto.
    uncertain: bool = False

    @classmethod
    def gray(cls, darkest: int, lightest: int) -> MeasuredBackdrop:
        """Fundo de cinzas (os testes e os fundos sem cor)."""
        return cls((darkest,) * 3, (lightest,) * 3)

    def backdrops(self) -> tuple[Rgb, Rgb]:
        """Os fundos em que a superfície tem de ser legível."""
        if self.uncertain:
            return BACKDROP_DARKEST, BACKDROP_LIGHTEST
        return self.darkest, self.lightest


@dataclass(frozen=True)
class Material:
    kind: str
    tint: Rgba  # tinta pintada sobre o vidro; (0, 0, 0, 0) quando não há
    # Fundo de cartões e abas sobre o vidro (blur e acrílico); None = o cartão do tema.
    surface: Rgba | None = None
    # Fundo do aviso de erro e do estado vazio sobre o vidro: a superfície que também deixa o
    # vermelho de bateria baixa a 4,5:1 (texto normal ali). None = o mesmo fundo dos cartões.
    notice: Rgba | None = None


def _linear(value: int) -> float:
    c = value / 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def _luminance(rgb: Rgb) -> float:
    r, g, b = (_linear(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def backdrop_from_blocks(
    blocks: Sequence[Rgb], margin: int = BACKDROP_MARGIN
) -> MeasuredBackdrop | None:
    """Fundo medido a partir das cores dos blocos: mínimo e máximo de cada canal, com margem."""
    if not blocks:
        return None
    lo = [max(min(b[i] for b in blocks) - margin, 0) for i in range(3)]
    hi = [min(max(b[i] for b in blocks) + margin, 255) for i in range(3)]
    return MeasuredBackdrop((lo[0], lo[1], lo[2]), (hi[0], hi[1], hi[2]))


def contrast_ratio(a: Rgb, b: Rgb) -> float:
    """Razão de contraste do WCAG, de 1 a 21."""
    la, lb = _luminance(a), _luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def composite(tint: Rgba, backdrop: Rgb) -> Rgb:
    """A tinta (com alfa) sobre um fundo opaco."""
    a = tint[3] / 255
    r, g, b = (round(tint[i] * a + backdrop[i] * (1 - a)) for i in range(3))
    return (r, g, b)


def layer(top: Rgba, bottom: Rgba) -> Rgba:
    """Uma camada translúcida sobre outra, como uma camada só (o que o Qt pinta de uma vez)."""
    ta, ba = top[3] / 255, bottom[3] / 255
    alpha = ta + ba * (1 - ta)
    if alpha <= 0:
        return (0, 0, 0, 0)
    r, g, b = (round((top[i] * ta + bottom[i] * ba * (1 - ta)) / alpha) for i in range(3))
    return (r, g, b, round(alpha * 255))


@dataclass(frozen=True)
class _Ink:
    """O que precisa ser legível sobre o material: texto, texto fraco e cores de estado."""

    text: Rgb
    subtext: Rgb
    states: tuple[Rgb, ...]  # baixa e carregando
    card: Rgba


def _ink(dark: bool, text: Rgb, subtext: Rgb) -> _Ink:
    states = STATE_COLORS_DARK if dark else STATE_COLORS_LIGHT
    return _Ink(text, subtext, states[:2], CARD_DARK if dark else CARD_LIGHT)


_EXTREMES: tuple[Rgb, Rgb] = (BACKDROP_DARKEST, BACKDROP_LIGHTEST)


def _legible(rgb: Rgb, alpha: float, ink: _Ink, backdrops: tuple[Rgb, ...] = _EXTREMES) -> bool:
    """Tudo legível nos fundos dados, sem e com o cartão por cima (a regra do opaco)."""
    tint = (*rgb, round(alpha * 255))
    for backdrop in backdrops:
        glass = composite(tint, backdrop)
        for under in (glass, composite(ink.card, glass)):
            if contrast_ratio(ink.text, under) < MIN_CONTRAST_TEXT:
                return False
            if contrast_ratio(ink.subtext, under) < MIN_CONTRAST_SUBTEXT:
                return False
            if any(contrast_ratio(c, under) < MIN_CONTRAST_STATE for c in ink.states):
                return False
    return True


def _mix(base: Rgb, other: Rgb, weight: float) -> Rgb:
    r, g, b = (round(base[i] * (1 - weight) + other[i] * weight) for i in range(3))
    return (r, g, b)


def glass_under(tint: Rgba, backdrop: Rgb) -> tuple[Rgb, Rgb]:
    """O vidro sobre um fundo: sem e com o brilho do topo (onde ficam as abas)."""
    glass = composite(tint, backdrop)
    return glass, composite(GLASS_GLOSS, glass)


def _readable_on(
    surface: Rgba, glass: Rgb, ink: _Ink, segment_on: Rgba, shades: Sequence[Rgba] = ()
) -> bool:
    """Texto, texto fraco e estados sobre a superfície; abas escolhida e sob o mouse também.

    `shades` são as sombras das pastilhas sobre a superfície (`segment_shades`): sem nenhuma, a
    pastilha é a própria superfície.
    """
    under = composite(surface, glass)
    if contrast_ratio(ink.text, under) < MIN_CONTRAST_TEXT:
        return False
    if contrast_ratio(ink.subtext, under) < MIN_CONTRAST_SUBTEXT:
        return False
    if any(contrast_ratio(c, under) < MIN_CONTRAST_STATE for c in ink.states):
        return False
    for shade in shades or ((0, 0, 0, 0),):
        pill = composite(shade, under)
        if contrast_ratio(ink.subtext, pill) < MIN_CONTRAST_SUBTEXT:
            return False
        if contrast_ratio(ink.text, composite(segment_on, pill)) < MIN_CONTRAST_TEXT:
            return False
        if contrast_ratio(ink.subtext, composite(SEGMENT_HOVER, pill)) < MIN_CONTRAST_SUBTEXT:
            return False
    return True


def segment_shades(dark: bool) -> tuple[Rgba, Rgba]:
    """Sombras sobre a superfície: (pastilha das abas do painel, pastilha do Histórico).

    As abas do painel ficam sobre o vidro e a pastilha de período, dentro do cartão do Histórico
    (que já é a superfície); nos dois casos a pastilha é a sombra sobre a superfície.
    """
    if dark:
        return (0, 0, 0, 0), SEGMENT_SHADE_DARK
    return SEGMENT_SHADE_LIGHT, SEGMENT_SHADE_LIGHT


def _notice_readable_on(surface: Rgba, glass: Rgb, ink: _Ink) -> bool:
    """O vermelho de bateria baixa como texto normal (aviso de erro) sobre a superfície."""
    return contrast_ratio(ink.states[0], composite(surface, glass)) >= MIN_CONTRAST_TEXT


def surface_for(
    tint: Rgba, dark: bool, ink: _Ink, backdrops: tuple[Rgb, ...], notice: bool = False
) -> Rgba:
    """A superfície mais leve que deixa tudo legível sobre o vidro, nos fundos dados.

    Base do tema com opacidade em degraus de 0,05 (de 0 a 1), e o cartão do tema por cima. Com a
    base opaca a leitura é a do cartão sobre o fundo sólido do tema, que sempre serve. `notice`:
    a do aviso de erro, que também deixa o vermelho de bateria baixa a 4,5:1.
    """
    base = SURFACE_BASE_DARK if dark else SURFACE_BASE_LIGHT
    segment_on = SEGMENT_ON_DARK if dark else SEGMENT_ON_LIGHT
    shades = segment_shades(dark)
    glasses = [g for backdrop in backdrops for g in glass_under(tint, backdrop)]
    steps = round(1 / _SURFACE_STEP)
    surface = layer(ink.card, (*base, 255))
    for i in range(steps + 1):
        candidate = layer(ink.card, (*base, math.ceil(i * _SURFACE_STEP * 255 - 1e-6)))
        if all(
            _readable_on(candidate, g, ink, segment_on, shades)
            and (not notice or _notice_readable_on(candidate, g, ink))
            for g in glasses
        ):
            surface = candidate
            break
    return surface


def _light_glass_alpha(kind: str, lightest: Rgb) -> float:
    """Tinta do vidro claro pelo lado claro do fundo medido: mais encorpada sobre fundo escuro."""
    base, full = GLASS_ALPHA[False][kind], GLASS_ALPHA_LIGHT_ON_DARK[kind]
    low, high = DARK_BACKDROP_LUMINANCE
    weight = min(max((high - _luminance(lightest)) / (high - low), 0.0), 1.0)
    return base + (full - base) * weight


def material_for(
    appearance: Appearance | None,
    dark: bool,
    text: Rgb,
    subtext: Rgb,
    backdrop: MeasuredBackdrop | None = None,
) -> Material:
    """Material do painel para a aparência da barra. `text` e `subtext` são as cores do tema.

    `backdrop` é o fundo real medido (e borrado) atrás do painel; sem ele (None), vale o pior
    fundo previsto. Só blur e acrílico o usam: para a superfície (com a folga do fundo de
    reserva) e, no tema claro sobre fundo escuro, para encorpar a tinta (no resto, a tinta do
    vidro é fixa).
    """
    kind = _KIND_BY_ACCENT.get(appearance.accent, KIND_DEFAULT) if appearance else KIND_DEFAULT
    if appearance is None or kind == KIND_DEFAULT:
        return Material(KIND_DEFAULT, (0, 0, 0, 0))
    if kind == KIND_MICA:
        return Material(KIND_MICA, (0, 0, 0, 0))  # o Mica do Windows, como hoje
    ink = _ink(dark, text, subtext)
    color = appearance.color
    if kind == KIND_OPAQUE:
        # O TranslucentTB força alfa total no opaque; sem cor (alfa 0), o tom do tema.
        tone = TONE_DARK if dark else TONE_LIGHT
        weight = 1.0 if color[3] else 0.0
        while weight > 0 and not _legible(_mix(tone, color[:3], weight), 1.0, ink):
            weight -= 0.1
        return Material(KIND_OPAQUE, (*_mix(tone, color[:3], max(weight, 0.0)), 255))
    tone = GLASS_TONE_DARK if dark else GLASS_TONE_LIGHT
    rgb = _mix(tone, color[:3], color[3] / 255)
    alpha = GLASS_ALPHA[dark][kind]
    if not dark and backdrop is not None:
        alpha = _light_glass_alpha(kind, backdrop.lightest)
    tint = (*rgb, math.ceil(alpha * 255 - 1e-6))
    backdrops = _EXTREMES
    if backdrop is not None:
        backdrops = (*backdrop.backdrops(), SURFACE_RESERVE_BACKDROP)
    surface = surface_for(tint, dark, ink, backdrops)
    return Material(kind, tint, surface, surface_for(tint, dark, ink, backdrops, notice=True))
