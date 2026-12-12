"""Vidro do painel Moderno: a superfície dos cartões escolhida pelo fundo real (borrado) atrás dele.

A tinta do vidro é baixa e fixa por material e tema; o fundo medido decide só quanto a superfície
de cartões, abas e avisos precisa encorpar para o texto continuar legível sobre a pilha real.
"""

import math

import pytest
from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QApplication

from desk_ctrl import backdrop as backdrop_mod
from desk_ctrl import flyout
from desk_ctrl.backdrop import blur_grid, grab_backdrop, measure_image
from desk_ctrl.config import VISUAL_CLASSICO, VISUAL_MODERNO
from desk_ctrl.flyout import FlyoutPanel
from desk_ctrl.material import (
    BACKDROP_DARKEST,
    BACKDROP_LIGHTEST,
    BACKDROP_MARGIN,
    CARD_DARK,
    CARD_LIGHT,
    GLASS_ALPHA,
    GLASS_ALPHA_LIGHT_ON_DARK,
    GLASS_GLOSS,
    MIN_CONTRAST_SUBTEXT,
    MIN_CONTRAST_TEXT,
    SEGMENT_HOVER,
    SEGMENT_ON_DARK,
    SEGMENT_ON_LIGHT,
    SEGMENT_SHADE_DARK,
    SEGMENT_SHADE_LIGHT,
    STATE_COLORS_DARK,
    STATE_COLORS_LIGHT,
    SURFACE_BASE_DARK,
    SURFACE_BASE_LIGHT,
    SURFACE_RESERVE_BACKDROP,
    Material,
    MeasuredBackdrop,
    backdrop_from_blocks,
    composite,
    contrast_ratio,
    layer,
    material_for,
)
from desk_ctrl.translucenttb import Appearance
from desk_ctrl.visual import VISUAL_MODERNO as MODERNO
from desk_ctrl.visual import theme_colors


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _texts(dark: bool):
    t = theme_colors(dark, MODERNO)
    def rgb(c):
        return (c.red(), c.green(), c.blue())
    return rgb(t.text), rgb(t.subtext)


def make(accent: str, dark: bool, backdrop=None, color=(0, 0, 0, 0)) -> Material:
    text, sub = _texts(dark)
    return material_for(Appearance(accent, color), dark, text, sub, backdrop)


def alpha(material: Material) -> float:
    return material.tint[3] / 255


def surface_alpha(material: Material) -> int:
    assert material.surface is not None
    return material.surface[3]


def flat(gray: int) -> MeasuredBackdrop:
    return MeasuredBackdrop.gray(gray, gray)


def readable(material: Material, dark: bool, backdrops) -> bool:
    """Texto 4,5:1, texto fraco e estados 3:1 sobre a superfície, nos fundos dados."""
    text, sub = _texts(dark)
    states = (STATE_COLORS_DARK if dark else STATE_COLORS_LIGHT)[:2]
    assert material.surface is not None
    for backdrop in backdrops:
        plain = composite(material.tint, backdrop)
        for glass in (plain, composite(GLASS_GLOSS, plain)):  # sem e com o brilho do topo
            under = composite(material.surface, glass)
            if contrast_ratio(text, under) < 4.5 or contrast_ratio(sub, under) < 3.0:
                return False
            if any(contrast_ratio(c, under) < 3.0 for c in states):
                return False
    return True


# --- Escolha da tinta e da superfície ---------------------------------------------------------


@pytest.mark.parametrize("accent", ["clear", "blur", "acrylic", "mica", "opaque", "normal"])
@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("color", [(0, 0, 0, 0), (0, 120, 215, 128), (255, 0, 80, 255)])
def test_sem_medicao_e_exatamente_a_regra_de_hoje(accent, dark, color):
    text, sub = _texts(dark)
    today = material_for(Appearance(accent, color), dark, text, sub)
    assert material_for(Appearance(accent, color), dark, text, sub, None) == today


def test_papel_de_parede_escuro_do_usuario_deixa_o_cartao_leve_e_o_vidro_mais_claro():
    # #1f1a24: o print do usuário. Antes a tinta ia a 84% sem medição e a 50% medida, da mesma
    # cor do fundo (painel liso). Agora a tinta é a mesma, o cartão fica na folga do fundo de
    # reserva (cinza médio: bem abaixo do pior caso) e o vidro fica mais claro que o papel.
    wall = (0x1F, 0x1A, 0x24)
    measured = backdrop_from_blocks([wall])
    m = BACKDROP_MARGIN
    assert measured == MeasuredBackdrop((31 - m, 26 - m, 36 - m), (31 + m, 26 + m, 36 + m))
    today = make("clear", True)
    glass = make("clear", True, measured)
    assert glass.tint == today.tint  # a tinta não depende do fundo
    assert glass.surface == make("clear", True, flat(128)).surface  # a folga, não o fundo escuro
    assert surface_alpha(glass) == 158 < surface_alpha(today) == 207
    # O cartão sobre o papel de parede muda poucos níveis em relação ao degrau zero (o brilho do
    # tema), e o vidro da margem não muda.
    card = composite(glass.surface, composite(glass.tint, wall))
    bare = composite(CARD_DARK, composite(glass.tint, wall))
    assert max(abs(card[i] - bare[i]) for i in range(3)) <= 7
    lifted = composite(glass.tint, wall)
    assert sum(lifted) - sum(wall) >= 3 * 8  # uns 8 níveis por canal acima do papel de parede


@pytest.mark.parametrize(("accent", "kind"), [("clear", "blur"), ("blur", "acrylic")])
@pytest.mark.parametrize(
    ("dark", "gray"),
    [(True, 0), (True, 60), (True, 128), (True, 200), (True, 255)]
    + [(False, 128), (False, 200), (False, 255)],  # o claro sobe sobre fundo escuro (abaixo)
)
def test_tinta_fixa_por_material_e_tema(accent, kind, dark, gray):
    # Valores escritos aqui (não lidos de GLASS_ALPHA): subir a tinta tem de reprovar.
    expected = {False: {"blur": 0.40, "acrylic": 0.50}, True: {"blur": 0.30, "acrylic": 0.40}}
    assert GLASS_ALPHA == expected
    assert alpha(make(accent, dark, flat(gray))) == pytest.approx(expected[dark][kind], abs=1 / 255)
    assert alpha(make(accent, dark, flat(gray))) >= expected[dark][kind]


@pytest.mark.parametrize("accent", ["clear", "blur"])
@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("color", [(0, 0, 0, 0), (0, 120, 215, 128), (200, 40, 40, 255)])
def test_teto_da_superficie_e_a_regra_sem_medicao(accent, dark, color):
    today = make(accent, dark, None, color)
    worst = flat(255) if dark else flat(0)  # o pior fundo de cada tema
    measured = make(accent, dark, worst, color)
    assert surface_alpha(measured) <= surface_alpha(today)
    if dark:  # no claro, o pior fundo (preto) é escuro e liso: a tinta encorpa (ver abaixo)
        assert measured == today
    for gray in range(0, 256, 15):
        assert surface_alpha(make(accent, dark, flat(gray), color)) <= surface_alpha(today)


def test_escuro_fundo_claro_encorpa_a_superficie():
    values = [surface_alpha(make("clear", True, flat(g))) for g in range(0, 256, 5)]
    assert values == sorted(values)  # quanto mais claro o fundo, mais firme o cartão
    # Até o cinza médio vale a folga do fundo de reserva; acima dele, o fundo medido.
    assert values[0] == values[128 // 5] == 158 and values[-1] > 200


def test_fundo_de_reserva_e_um_cinza_medio():
    # Valor escrito aqui: baixar a reserva (ou tirá-la) tem de reprovar.
    assert SURFACE_RESERVE_BACKDROP == (128, 128, 128)


@pytest.mark.parametrize("accent", ["clear", "blur"])
@pytest.mark.parametrize("measured", [0, 20, 40, 60, 90, 120])
def test_escuro_continua_legivel_se_o_fundo_clarear_depois_de_medido(accent, measured):
    # A medição é uma só, antes de abrir; com o painel aberto ela não se refaz. Fundo escuro
    # medido deixava a superfície no degrau zero (branco de alfa 13), legível só até um fundo de
    # uns 50; se o fundo clareasse (vídeo, janela de trás), o texto sumia. Agora a superfície
    # segura qualquer fundo até o cinza médio, mesmo medido no preto.
    material = make(accent, True, flat(measured))
    brighter = [(g, g, g) for g in range(measured, 129, 4)] + [(128, 128, 128)]
    assert readable(material, True, brighter)
    assert surface_alpha(material) < surface_alpha(make(accent, True))  # não volta ao pior caso


@pytest.mark.parametrize("accent", ["clear", "blur", "acrylic"])
def test_claro_ja_tem_folga_e_a_reserva_nao_muda_nada(accent):
    # No tema claro o cartão do tema já basta até sobre preto: a reserva não encorpa nada.
    for gray in (0, 60, 128, 200, 255):
        material = make(accent, False, flat(gray))
        assert material.surface == CARD_LIGHT
        assert readable(material, False, [(g, g, g) for g in range(0, 256, 15)])


def test_claro_fica_no_cartao_do_tema_em_qualquer_cinza():
    # O cartão claro do tema (70% de branco) já basta sobre o vidro claro, até sobre preto.
    for gray in range(0, 256, 5):
        assert make("clear", False, flat(gray)).surface == CARD_LIGHT
        assert make("blur", False, flat(gray)).surface == CARD_LIGHT


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("gray", range(0, 256, 5))
def test_superficie_em_degraus_de_cinco_centesimos(dark, gray):
    surface = make("clear", dark, flat(gray)).surface
    base = SURFACE_BASE_DARK if dark else SURFACE_BASE_LIGHT
    card = CARD_DARK if dark else CARD_LIGHT
    steps = {layer(card, (*base, math.ceil(k * 0.05 * 255 - 1e-6))) for k in range(21)}
    assert surface in steps


def test_fundo_colorido_conta_cada_canal():
    # Azul do Windows (0, 120, 215): menor e maior de cada canal, com a folga.
    measured = backdrop_from_blocks([(0, 120, 215)])
    assert measured == MeasuredBackdrop((0, 104, 199), (16, 136, 231))
    blue = make("clear", True, measured)
    assert CARD_DARK[3] < surface_alpha(blue) < surface_alpha(make("clear", True))


def test_blocos_de_cores_diferentes_juntam_o_pior_canal():
    # Cada canal vem do pior bloco para ele, mesmo que sejam blocos diferentes.
    measured = backdrop_from_blocks([(200, 30, 120), (40, 220, 130), (100, 100, 210)])
    assert measured == MeasuredBackdrop((24, 14, 104), (216, 236, 226))
    # A folga para em 0 e em 255.
    assert backdrop_from_blocks([(5, 250, 0)]) == MeasuredBackdrop((0, 234, 0), (21, 255, 16))
    assert backdrop_from_blocks([]) is None


@pytest.mark.parametrize("accent", ["clear", "blur"])
@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("color", [(255, 0, 0), (0, 0, 255), (200, 0, 200), (0, 120, 215)])
def test_fundo_de_cor_viva_continua_legivel_sobre_a_cor_real(accent, dark, color):
    # Um cinza de mesma luminância não basta: tinta clara sobre vermelho, azul ou magenta fica
    # mais escura que sobre o cinza, e as cores de estado caíam abaixo de 3:1 no tema claro.
    material = make(accent, dark, backdrop_from_blocks([color]))
    assert readable(material, dark, (color,))
    assert surface_alpha(material) <= surface_alpha(make(accent, dark))  # nunca acima do teto


@pytest.mark.parametrize("accent", ["clear", "blur"])
@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("color", [(0, 0, 0, 0), (0, 120, 215, 128)])
@pytest.mark.parametrize(("darkest", "lightest"), [(0, 40), (30, 90), (60, 200), (180, 255)])
def test_texto_legivel_sobre_o_fundo_medido(accent, dark, color, darkest, lightest):
    material = make(accent, dark, MeasuredBackdrop.gray(darkest, lightest), color)
    grays = [(g, g, g) for g in range(darkest, lightest + 1, 5)]
    assert readable(material, dark, grays)


def test_opaco_mica_e_normal_ignoram_a_medicao():
    for accent in ("opaque", "mica", "normal"):
        assert make(accent, True, flat(0)) == make(accent, True)


# --- Medidor (imagem sintética, sem tela) ----------------------------------------------------


def _image(width: int, height: int, color: tuple[int, int, int]) -> QImage:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(*color))
    return image


def _paint(image: QImage, rect: QRect, color: tuple[int, int, int]) -> None:
    for y in range(rect.top(), rect.bottom() + 1):
        for x in range(rect.left(), rect.right() + 1):
            image.setPixelColor(x, y, QColor(*color))


def test_medidor_acha_o_pior_bloco_claro_e_o_escuro(qapp):
    image = _image(240, 240, (20, 20, 20))
    _paint(image, QRect(0, 0, 240, 120), (128, 128, 128))  # metade de cima clara
    measured = measure_image(image)
    assert measured is not None
    for channel in range(3):
        assert measured.lightest[channel] == pytest.approx(128 + BACKDROP_MARGIN, abs=2)
        assert measured.darkest[channel] == pytest.approx(20 - BACKDROP_MARGIN, abs=2)


def test_medidor_respeita_a_escala_da_tela(qapp):
    # Quadrado branco de 24 px físicos: em 100% é um bloco inteiro; em 200% é 1/4 do bloco.
    # No canto, o borrão junta o bloco com 3 vizinhos: 1/4 de branco em 100%, 1/16 em 200%.
    image = _image(480, 480, (0, 0, 40))
    _paint(image, QRect(0, 0, 24, 24), (255, 255, 255))
    at_100 = measure_image(image, 1.0)
    at_200 = measure_image(image, 2.0)
    assert at_100 is not None and at_100.lightest[0] == pytest.approx(255 / 4 + 16, abs=3)
    assert at_200 is not None and at_200.lightest[0] == pytest.approx(255 / 16 + 16, abs=3)


def test_medidor_borra_como_o_vidro(qapp):
    # Faixa branca de 24 px no escuro: o vidro do DWM a espalha (σ ≈ 30 px medido na tela), então
    # o texto nunca a vê pura. A medida também a espalha, mas menos que o vidro (lado seguro).
    image = _image(240, 240, (20, 20, 20))  # quase preto (o preto exato seria DRM)
    _paint(image, QRect(120, 0, 24, 240), (255, 255, 255))
    measured = measure_image(image)
    assert measured is not None
    assert measured.lightest[0] - BACKDROP_MARGIN == pytest.approx((20 + 255 + 20) / 3, abs=2)


def test_borrao_da_grade_usa_so_os_vizinhos_que_existem():
    grid = [[(0, 0, 0), (90, 90, 90), (0, 0, 0)], [(0, 0, 0), (0, 0, 0), (0, 0, 0)]]
    blurred = blur_grid(grid)
    assert blurred[0][1] == (15, 15, 15)  # 90 entre 6 vizinhos (3 x 2)
    assert blurred[1][0] == (22, 22, 22)  # 90 entre 4 (o canto)
    assert blur_grid([]) == []


def test_captura_nula_descarta(qapp):
    assert measure_image(QImage()) is None


def test_captura_toda_preta_e_fundo_preto_com_superficie_no_pior_caso(qapp):
    # Papel de parede preto liso: 100% de blocos preto exato. Antes virava "DRM" (None) e o vidro
    # claro ficava cinza médio (40% de 243 sobre preto). Agora mede o preto para a tinta; a
    # superfície continua no pior caso, porque um vídeo protegido cobrindo tudo dá a mesma
    # captura e o que está atrás dele pode ser claro.
    for ratio in (1.0, 2.0):
        measured = measure_image(_image(360, 300, (0, 0, 0)), ratio)
        assert measured is not None and measured.uncertain
        assert measured.darkest == (0, 0, 0) and measured.lightest == (16, 16, 16)
        assert measured.backdrops() == (BACKDROP_DARKEST, BACKDROP_LIGHTEST)
    light = make("clear", False, measured)
    near_black = make("clear", False, measure_image(_image(360, 300, (1, 1, 1)), 1.0))
    assert light.tint == near_black.tint  # 1 nível de diferença não muda a tinta
    assert composite(light.tint, (0, 0, 0))[0] >= 170  # vidro claro, não cinza médio (97)
    assert readable(light, False, (BACKDROP_DARKEST, BACKDROP_LIGHTEST))
    for accent in ("clear", "blur"):
        # No escuro a tinta é fixa e a superfície fica no pior caso: igual a sem medição.
        assert make(accent, True, measured) == make(accent, True)


def test_muito_preto_exato_e_drm_e_descarta(qapp):
    image = _image(240, 240, (90, 90, 90))
    _paint(image, QRect(0, 0, 240, 72), (0, 0, 0))  # 3 de 10 linhas de blocos: 30%
    assert measure_image(image) is None
    image = _image(240, 240, (90, 90, 90))
    _paint(image, QRect(0, 0, 240, 48), (0, 0, 0))  # 20%: ainda mede
    measured = measure_image(image)
    assert measured is not None and measured.darkest == (0, 0, 0)


class FakeScreen:
    def __init__(self, geometry: QRect, pixmap: QPixmap | None = None) -> None:
        self._geometry = geometry
        self.pixmap = pixmap if pixmap is not None else QPixmap()
        self.grabs: list[tuple] = []

    def geometry(self) -> QRect:
        return self._geometry

    def grabWindow(self, *args):
        self.grabs.append(args)
        return self.pixmap


def test_captura_usa_coordenadas_da_tela(qapp):
    pixmap = QPixmap.fromImage(_image(120, 96, (200, 200, 200)))
    screen = FakeScreen(QRect(2560, 0, 1920, 1080), pixmap)
    measured = grab_backdrop(screen, QRect(3000, 500, 120, 96))
    assert screen.grabs == [(0, 440, 500, 120, 96)]
    assert measured is not None and measured.lightest == (216, 216, 216)


def test_captura_vazia_descarta(qapp):
    screen = FakeScreen(QRect(0, 0, 1920, 1080))
    assert grab_backdrop(screen, QRect(100, 100, 120, 96)) is None


def test_painel_entre_dois_monitores_descarta_sem_capturar(qapp):
    screen = FakeScreen(QRect(0, 0, 1920, 1080), QPixmap.fromImage(_image(8, 8, (9, 9, 9))))
    assert grab_backdrop(screen, QRect(1850, 100, 120, 96)) is None
    assert screen.grabs == []


def test_fora_da_tela_do_windows_nao_ha_medidor(qapp):
    assert backdrop_mod.default_meter() is None  # os testes rodam em "offscreen"


# --- Painel: quando mede e o que repassa -----------------------------------------------------


BLUR = Material("blur", (243, 243, 243, 179))
OPAQUE = Material("opaque", (0, 40, 120, 255))
MEASURED = MeasuredBackdrop.gray(10, 50)


class Finder:
    def __init__(self, material):
        self.material = material
        self.backdrops: list = []

    def __call__(self, hwnd, dark, text, subtext, backdrop=None):
        self.backdrops.append(backdrop)
        return self.material


class Meter:
    def __init__(self, panel_holder: dict, result=MEASURED):
        self.holder = panel_holder
        self.result = result
        self.calls: list[tuple] = []

    def __call__(self, screen, rect):
        panel = self.holder["panel"]
        self.calls.append((panel.isVisible(), QRect(rect)))
        return self.result


@pytest.fixture
def native(monkeypatch):
    monkeypatch.setattr(flyout, "apply_backdrop", lambda hwnd, dark: True)
    monkeypatch.setattr(flyout, "apply_accent", lambda hwnd, dark, material: True)
    monkeypatch.setattr(flyout, "clear_accent", lambda hwnd: True)


def _panel(finder, visual=VISUAL_MODERNO, follow=lambda: True, result=MEASURED):
    holder: dict = {}
    meter = Meter(holder, result)
    panel = FlyoutPanel(
        visual=visual,
        material_finder=finder,
        follow=follow,
        backdrop_meter=meter,
        taskbar_finder=lambda: None,
    )
    holder["panel"] = panel
    panel._dark = True
    return panel, meter


def test_mede_antes_de_mostrar_e_repassa_ao_material(qapp, native):
    finder = Finder(BLUR)
    panel, meter = _panel(finder)
    panel.show_at_corner()
    try:
        assert len(meter.calls) == 1
        visible, rect = meter.calls[0]
        assert visible is False  # a captura não pode pegar o próprio painel
        assert rect == panel.geometry()  # já no lugar e na altura de abrir
        assert finder.backdrops[-1] == MEASURED  # o material que vale recebe a medição
    finally:
        panel.hide()


def test_troca_de_tema_com_o_painel_aberto_usa_a_medicao_guardada(qapp, native):
    finder = Finder(BLUR)
    panel, meter = _panel(finder)
    panel.show_at_corner()
    try:
        panel._on_scheme_changed()
        panel.set_visual(VISUAL_CLASSICO)
        panel.set_visual(VISUAL_MODERNO)
        assert len(meter.calls) == 1  # não recaptura com o painel aberto
        assert finder.backdrops[-1] == MEASURED
    finally:
        panel.hide()


def test_mede_de_novo_a_cada_abertura(qapp, native):
    finder = Finder(BLUR)
    panel, meter = _panel(finder)
    for _ in range(2):
        panel.show_at_corner()
        panel.hide()
        panel._hidden_at = float("-inf")
    assert len(meter.calls) == 2


def test_medicao_descartada_cai_na_regra_de_hoje(qapp, native):
    finder = Finder(BLUR)
    panel, meter = _panel(finder, result=None)
    panel.show_at_corner()
    try:
        assert len(meter.calls) == 1
        assert finder.backdrops[-1] is None
    finally:
        panel.hide()


@pytest.mark.parametrize(
    ("visual", "follow"),
    [
        (VISUAL_CLASSICO, True),  # Clássico: nada muda
        (VISUAL_MODERNO, False),  # opção desligada
    ],
)
def test_nao_gasta_captura_a_toa(qapp, native, visual, follow):
    finder = Finder(BLUR)
    panel, meter = _panel(finder, visual=visual, follow=lambda: follow)
    panel.show_at_corner()
    try:
        assert meter.calls == []
        assert all(b is None for b in finder.backdrops)
    finally:
        panel.hide()


def test_sem_finder_do_translucenttb_nao_captura(qapp, native):
    holder: dict = {}
    meter = Meter(holder)
    panel = FlyoutPanel(visual=VISUAL_MODERNO, backdrop_meter=meter, taskbar_finder=lambda: None)
    holder["panel"] = panel
    panel.show_at_corner()
    try:
        assert meter.calls == []
    finally:
        panel.hide()


@pytest.mark.parametrize("material", [OPAQUE, None])
def test_material_sem_vidro_ignora_a_medicao(qapp, native, material):
    # Sem vidro, a medição chega ao finder mas não muda nada (`material_for` só a usa em blur e
    # acrílico; ver test_opaco_mica_e_normal_ignoram_a_medicao).
    finder = Finder(material)
    panel, _meter = _panel(finder)
    panel.show_at_corner()
    try:
        assert panel._tint == (QColor(*OPAQUE.tint) if material else None)
    finally:
        panel.hide()


class MonitorFinder(Finder):
    """Responde pelo monitor onde a janela nativa está: antes do `show()`, o da vez anterior."""

    def __init__(self, holder: dict, before_show, after_show):
        super().__init__(None)
        self.holder = holder
        self.before_show, self.after_show = before_show, after_show

    def __call__(self, hwnd, dark, text, subtext, backdrop=None):
        self.backdrops.append(backdrop)
        return self.after_show if self.holder["panel"].isVisible() else self.before_show


def test_mede_mesmo_que_o_monitor_anterior_nao_tenha_vidro(qapp, native):
    # Antes do show() a janela nativa ainda está no monitor da abertura anterior (opaco ali);
    # no monitor de destino o material é blur, e ele precisa receber a medição.
    holder: dict = {}
    finder = MonitorFinder(holder, OPAQUE, BLUR)
    meter = Meter(holder)
    panel = FlyoutPanel(
        visual=VISUAL_MODERNO,
        material_finder=finder,
        backdrop_meter=meter,
        taskbar_finder=lambda: None,
    )
    holder["panel"] = panel
    panel.show_at_corner()
    try:
        assert len(meter.calls) == 1
        assert finder.backdrops == [MEASURED]  # uma consulta só por abertura, já com a medição
    finally:
        panel.hide()


def test_painel_que_cresce_alem_da_area_medida_volta_a_regra_de_hoje(qapp, native):
    finder = Finder(BLUR)
    panel, meter = _panel(finder)
    panel.show_at_corner()
    try:
        before = panel.geometry()
        assert panel._measured == MEASURED
        panel._set_tab("history")  # o gráfico é mais alto que a lista vazia
        assert panel.geometry().height() > before.height()
        assert not before.contains(panel.geometry())
        assert panel._measured is None
        assert finder.backdrops[-1] is None  # a tinta volta ao teto (a regra de hoje)
        assert len(meter.calls) == 1  # não recaptura com o painel aberto
    finally:
        panel.hide()


def test_painel_que_continua_na_area_medida_mantem_a_medicao(qapp, native):
    finder = Finder(BLUR)
    panel, _meter = _panel(finder)
    panel.show_at_corner()
    try:
        panel.set_statuses([])  # mesma altura
        assert panel._measured == MEASURED
        assert finder.backdrops[-1] == MEASURED
    finally:
        panel.hide()


def test_medidor_que_quebra_nao_impede_de_abrir(qapp, native):
    finder = Finder(BLUR)
    holder: dict = {}

    def broken(screen, rect):
        raise RuntimeError("x")

    panel = FlyoutPanel(
        visual=VISUAL_MODERNO,
        material_finder=finder,
        backdrop_meter=broken,
        taskbar_finder=lambda: None,
    )
    holder["panel"] = panel
    panel.show_at_corner()
    try:
        assert panel.isVisible()
        assert finder.backdrops[-1] is None
    finally:
        panel.hide()


def test_panel_material_repassa_o_fundo_medido():
    from desk_ctrl.screen_windows import panel_material
    from desk_ctrl.translucenttb import parse_settings

    settings = parse_settings('{"desktop_appearance": {"accent": "clear", "color": "#00000000"}}')
    assert settings is not None
    text, sub = _texts(True)
    common = dict(load=lambda: settings, lister=lambda *a: [], monitor_of=lambda h: 1)
    today = panel_material(1, True, text, sub, **common)
    measured = panel_material(1, True, text, sub, MeasuredBackdrop.gray(12, 44), **common)
    assert today is not None and measured is not None
    assert today.kind == measured.kind == "blur"
    assert measured.tint == today.tint  # a tinta do vidro é fixa
    assert surface_alpha(measured) < surface_alpha(today)  # o fundo escuro alivia o cartão


@pytest.mark.parametrize(("accent", "kind"), [("clear", "blur"), ("blur", "acrylic")])
def test_vidro_claro_sobre_papel_de_parede_escuro_fica_claro(accent, kind):
    # Tema claro sobre #1f1a24: com a tinta baixa de sempre o vidro virava um cinza médio
    # (luminância 155 na tela), uma placa apagada. Os menus claros do Windows 11 ficam quase
    # brancos sobre fundo escuro: sobre fundo escuro medido, a tinta clara encorpa.
    wall = (0x1F, 0x1A, 0x24)
    glass = make(accent, False, backdrop_from_blocks([wall]))
    assert alpha(glass) >= GLASS_ALPHA_LIGHT_ON_DARK[kind] - 1 / 255
    lifted = composite(glass.tint, wall)
    assert 0.299 * lifted[0] + 0.587 * lifted[1] + 0.114 * lifted[2] >= 180
    assert readable(glass, False, [wall])


@pytest.mark.parametrize("accent", ["clear", "blur"])
def test_vidro_claro_sobre_fundo_colorido_ou_sem_medicao_fica_leve(accent):
    # Listras com branco e preto (o claro do fundo é claro): a tinta é a de sempre, e as cores
    # continuam passando. Sem medição também.
    stripes = backdrop_from_blocks([(0, 0, 0), (230, 57, 70), (255, 255, 255), (58, 134, 255)])
    base = make(accent, False).tint
    assert make(accent, False, stripes).tint == base
    assert alpha(make(accent, False, flat(128))) == pytest.approx(alpha(make(accent, False)))
    # Fundo escuro mas não liso (um ponto médio): sobe só um pouco, sem saltos.
    mid = alpha(make(accent, False, MeasuredBackdrop((10, 10, 10), (90, 90, 90))))
    assert alpha(make(accent, False)) < mid < alpha(make(accent, False, flat(20)))


# --- A superfície é a MAIS LEVE legível (não só uma que passa) ---------------------------------


def _legible_on(surface, glass, dark: bool, notice: bool = False) -> bool:
    """Regras da superfície, escritas aqui: texto 4,5:1; texto fraco e estados 3:1; abas (pastilha
    com a sombra, escolhida e sob o mouse), nas abas e no Histórico. No aviso, o vermelho é texto
    normal: 4,5:1."""
    text, sub = _texts(dark)
    states = (STATE_COLORS_DARK if dark else STATE_COLORS_LIGHT)[:2]
    under = composite(surface, glass)
    if notice:
        return contrast_ratio(states[0], under) >= MIN_CONTRAST_TEXT
    if contrast_ratio(text, under) < MIN_CONTRAST_TEXT:
        return False
    if contrast_ratio(sub, under) < MIN_CONTRAST_SUBTEXT:
        return False
    if any(contrast_ratio(c, under) < 3.0 for c in states):
        return False
    # Pastilhas: a das abas (no escuro, a própria superfície) e a do Histórico, dentro do cartão.
    shades = [(0, 0, 0, 0), SEGMENT_SHADE_DARK] if dark else [SEGMENT_SHADE_LIGHT]
    on = SEGMENT_ON_DARK if dark else SEGMENT_ON_LIGHT
    return all(
        contrast_ratio(sub, pill) >= MIN_CONTRAST_SUBTEXT
        and contrast_ratio(text, composite(on, pill)) >= MIN_CONTRAST_TEXT
        and contrast_ratio(sub, composite(SEGMENT_HOVER, pill)) >= MIN_CONTRAST_SUBTEXT
        for pill in (composite(shade, under) for shade in shades)
    )


def _steps(dark: bool) -> list:
    base = SURFACE_BASE_DARK if dark else SURFACE_BASE_LIGHT
    card = CARD_DARK if dark else CARD_LIGHT
    return [layer(card, (*base, math.ceil(k * 0.05 * 255 - 1e-6))) for k in range(21)]


def _glasses(tint, walls) -> list:
    plain = [composite(tint, wall) for wall in walls]
    return plain + [composite(GLASS_GLOSS, g) for g in plain]  # sem e com o brilho do topo


MINIMAL_BACKDROPS = [MeasuredBackdrop.gray(g, g) for g in range(0, 256, 15)] + [
    MeasuredBackdrop.gray(0, 40),
    MeasuredBackdrop.gray(30, 200),
    MeasuredBackdrop((0, 0, 0), (16, 16, 16), uncertain=True),
    MeasuredBackdrop.gray(60, 200),
    backdrop_from_blocks([(0, 120, 215)]),
    backdrop_from_blocks([(230, 57, 70), (58, 134, 255)]),
    None,
]


@pytest.mark.parametrize("accent", ["clear", "blur"])
@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("color", [(0, 0, 0, 0), (0, 120, 215, 128), (200, 40, 40, 255)])
def test_superficie_e_a_mais_leve_que_deixa_ler(accent, dark, color):
    # Um degrau a menos tem de reprovar: superfície mais pesada que o preciso (até opaca sobre
    # fundo claro no escuro) passava em todos os outros testes e escondia o vidro dos cartões.
    steps = _steps(dark)
    for backdrop in MINIMAL_BACKDROPS:
        material = make(accent, dark, backdrop, color)
        walls = _walls(backdrop)
        glasses = _glasses(material.tint, walls)
        for surface, notice in ((material.surface, False), (material.notice, True)):
            k = steps.index(surface)
            # O aviso também passa nas regras dos cartões (é uma superfície mais firme).
            rules = (False, True) if notice else (False,)
            assert all(_legible_on(surface, g, dark, n) for g in glasses for n in rules)
            if k > 0:
                below = steps[k - 1]
                ok = all(_legible_on(below, g, dark, n) for g in glasses for n in rules)
                assert not ok, (backdrop, notice, k)


def _walls(backdrop):
    """Os fundos em que a superfície tem de ser legível (sem medição: preto e branco puros).

    Com medição, os limites medidos e o cinza médio da folga (o fundo pode clarear depois).
    """
    if backdrop is None:
        return (BACKDROP_DARKEST, BACKDROP_LIGHTEST)
    return (*backdrop.backdrops(), (128, 128, 128))


@pytest.mark.parametrize(
    ("accent", "gray", "expected"),
    [
        ("clear", 0, 158),
        ("clear", 60, 158),
        ("clear", 130, 158),
        ("clear", 200, 195),
        ("blur", 0, 147),
        ("blur", 130, 147),
    ],
)
def test_superficie_do_escuro_em_valores_escritos(accent, gray, expected):
    # Valores escritos aqui (não lidos de `_SURFACE_STEP`): tema escuro, cinza liso medido.
    assert surface_alpha(make(accent, True, flat(gray))) == expected
