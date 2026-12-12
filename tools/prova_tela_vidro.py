"""Prova do vidro na tela real: o painel Moderno de verdade, com o blur/acrílico do DWM.

Uso: python tools/prova_tela_vidro.py SAIDA.png [--fundo listras|liso|preto] [--tema escuro|claro]
     [--material acrylic|blur] [--sem-acabamento] [--simular-captura-preta N]
     [--erro [--sem-superficie-do-aviso]] [--clarear [--sem-folga]]
     [--historico [--pastilha-antiga]]

Mostra, por uns segundos, um fundo de teste (listras coloridas, o papel de parede escuro do
usuário ou preto puro, como um papel de parede preto liso) e o painel perto do canto inferior
direito (metade direita da tela), os dois no topo e sem ativar: não toca no mouse, no teclado
nem na barra real. O material é o que `panel_material` daria para o TranslucentTB com cor
transparente (o fundo atrás do painel é medido de verdade, pela captura). Salva a captura e
imprime um JSON com as medidas:

- `croma_vidro`: croma (maior canal menos o menor) dos pixels de vidro (margem do painel e vão
  entre os cartões), percentil 90. Sobre listras coloridas, alto quer dizer que as cores passam.
- `contraste`: texto (o pixel mais forte do rótulo) contra o fundo do cartão no pior ponto
  atrás dele (linha de cima do rótulo, onde não há letra): o de MENOR contraste com o texto.
- `luma_vidro`, `luma_fundo`, `luma_borda`: médias de luminância do vidro, do fundo de teste
  longe do painel e da borda de 1 px. No Windows 11 a borda clara visível é a do DWM, no mesmo
  pixel que a do painel: `luma_borda` não distingue as duas.
- `brilho`: luminância da faixa da margem logo abaixo do topo menos a da faixa logo acima da
  base. Mede o brilho do topo pintado pelo painel (`--sem-acabamento` o desliga, para conferir
  que a medida o pega).

`--erro` mostra o aviso de erro em vermelho acima dos cartões e mede `contraste.aviso` (como
os outros rótulos) e `contraste.aviso_cor`: o vermelho do tema (#c42b1c no claro) contra o pior
ponto do fundo da caixa do aviso, na faixa sem letra de cima e de baixo. O texto de 13 px é fino
demais para a captura mostrar a cor cheia (o pixel mais forte sai rosado, uns 3,8:1 até sobre
branco); por isso a regra de 4,5:1 é medida pelo fundo que a tela mostra.
`--sem-superficie-do-aviso` tira do material a superfície própria do aviso (ele volta à dos
cartões), para conferir que a medida pega.

`--clarear` (com `--fundo liso`): o painel abre e mede o papel de parede escuro, e só depois o
fundo de teste vira cinza médio (`CLEARED`), com o painel aberto: o caso do fundo que clareia
depois de medido (vídeo, janela de trás que muda). As medidas são as de sempre, sobre o cinza.
`--sem-folga` tira da conta da superfície o fundo de reserva (`SURFACE_RESERVE_BACKDROP` preto
não encorpa nada no tema escuro), para conferir que a medida pega a falta da folga.

`--historico` abre o painel na aba Histórico e mede só `historico`: luminância (mediana) do botão
de período não escolhido (onde aparece a pastilha), do cartão à direita da pastilha e do botão
escolhido. `--pastilha-antiga` volta à regra de antes (no escuro, a pastilha igual à superfície,
dentro do cartão que também é a superfície), para conferir que a medida pega a pastilha sumida.

Se o fundo de teste não aparece na captura (nas listras: pelo menos 4 das cores delas no anel em
volta do painel, então uma captura toda preta não passa), tenta de novo (até 3 capturas, com meio
segundo entre elas; uma vez a captura saiu toda preta sem motivo aparente). Persistindo, sai com
código 3 e `{"erro": ...}` (ex.: tela bloqueada). `--simular-captura-preta N` troca as N
primeiras capturas por uma imagem preta, para testar essa nova tentativa.
%APPDATA% e %LOCALAPPDATA% ficam numa pasta temporária, apagada no fim: nada do uso real é lido
ou gravado.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAD = 72  # pixels de fundo em volta do painel na captura (a sombra do DWM fica dentro)
RING = 8  # faixa de fora da captura usada como "fundo"
STRIPES = ("#e63946", "#f1fa8c", "#2a9d8f", "#ffffff", "#3a86ff", "#000000", "#ff9f1c")
STRIPE_PX = 40
PLAIN = "#1f1a24"  # o papel de parede escuro do usuário
BLACK = "#000000"  # papel de parede preto liso (a captura toda preta também é a do DRM)
CLEARED = "#808080"  # `--clarear`: o fundo liso vira este cinza médio com o painel aberto
CAPTURE_ATTEMPTS = 3
BACKDROP_MISSING = "a captura não mostra o fundo de teste"
GLOSS_ROWS = (3, 7)  # faixa da margem medida no topo e na base (distância da beirada)
# Cores das listras que o anel em volta do painel tem de mostrar. O preto é uma delas: sem isto,
# uma captura toda preta passava como "listras na tela" (sem nova tentativa e com medidas zeradas).
MIN_STRIPE_COLORS = 4


def hex_rgb(color: str) -> tuple[int, int, int]:
    """'#rrggbb' para (r, g, b)."""
    return (int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16))


def backdrop_problem(
    ring: list[tuple[int, int, int]], fundo: str, color: str | None = None
) -> str | None:
    """Erro se o anel da captura (em volta do painel) não mostra o fundo de teste; senão None.

    Liso e preto: quase todo o anel na cor do fundo (`color`, se o fundo mudou de cor; senão a
    do fundo). Listras: quase todo o anel em cores das listras e pelo menos `MIN_STRIPE_COLORS`
    delas (um anel todo preto não é o fundo de listras).
    """
    missing = f"{BACKDROP_MISSING} (tela bloqueada ou coberta?)"
    if not ring:
        return missing
    if fundo != "listras":
        plain = hex_rgb(color or (PLAIN if fundo == "liso" else BLACK))
        off = [p for p in ring if max(abs(p[i] - plain[i]) for i in range(3)) > 8]
        return missing if len(off) > 0.05 * len(ring) else None
    colors = [hex_rgb(c) for c in STRIPES]
    seen: set[int] = set()
    off = 0
    for p in ring:
        distance, index = min(
            (max(abs(p[i] - c[i]) for i in range(3)), k) for k, c in enumerate(colors)
        )
        if distance > 12:
            off += 1
        else:
            seen.add(index)
    if off > 0.05 * len(ring) or len(seen) < MIN_STRIPE_COLORS:
        return missing
    return None


def color_contrast(color: tuple[int, int, int], background: list[tuple[int, int, int]]) -> dict:
    """Contraste de uma cor (a que o texto é pintado) contra o pior ponto do fundo medido."""
    from desk_ctrl.material import contrast_ratio

    worst = min(background, key=lambda b: contrast_ratio(color, b))
    return {"cor": color, "fundo": worst, "razao": round(contrast_ratio(color, worst), 2)}


def _luma(rgb: tuple[int, int, int]) -> float:
    return 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


def text_contrast(
    pixels: list[tuple[int, int, int]], bg_row: list[tuple[int, int, int]], dark: bool
) -> dict:
    """Contraste do texto de um rótulo contra o pior ponto do fundo atrás dele.

    Texto: o pixel mais forte do rótulo (o mais claro no tema escuro, o mais escuro no claro),
    deixando de fora 2% como ruído. Fundo: o ponto da linha sem letra com MENOR contraste com
    esse texto (o pior caso, não o melhor).
    """
    from desk_ctrl.material import contrast_ratio

    key = (lambda p: -_luma(p)) if dark else _luma
    text = sorted(pixels, key=key)[max(0, int(0.02 * len(pixels)) - 1)]
    worst_bg = min(bg_row, key=lambda b: contrast_ratio(text, b))
    return {
        "texto": text,
        "fundo": worst_bg,
        "razao": round(contrast_ratio(text, worst_bg), 2),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("saida")
    parser.add_argument("--fundo", choices=("listras", "liso", "preto"), default="listras")
    parser.add_argument("--tema", choices=("escuro", "claro"), default="escuro")
    parser.add_argument("--material", choices=("acrylic", "blur"), default="acrylic")
    parser.add_argument("--sem-acabamento", action="store_true")
    parser.add_argument("--simular-captura-preta", type=int, default=0)
    parser.add_argument("--erro", action="store_true")
    parser.add_argument("--sem-superficie-do-aviso", action="store_true")
    parser.add_argument("--clarear", action="store_true")
    parser.add_argument("--sem-folga", action="store_true")
    parser.add_argument("--historico", action="store_true")
    parser.add_argument("--pastilha-antiga", action="store_true")
    args = parser.parse_args()
    if args.clarear and args.fundo != "liso":
        parser.error("--clarear só com --fundo liso")
    temp = tempfile.mkdtemp(prefix="batteryhub-prova-vidro-")
    try:
        return _prove(args, temp)
    finally:
        shutil.rmtree(temp, ignore_errors=True)  # nada fica para trás em %TEMP%


def _prove(args: argparse.Namespace, temp: str) -> int:
    os.environ["APPDATA"] = str(Path(temp) / "appdata")
    os.environ["LOCALAPPDATA"] = str(Path(temp) / "localappdata")
    sys.path.insert(0, str(ROOT / "src"))

    from dataclasses import replace

    from PySide6.QtCore import QPoint, QRect, Qt, QTimer
    from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPaintEvent
    from PySide6.QtWidgets import QApplication, QWidget

    from desk_ctrl import material as material_mod
    from desk_ctrl.battery import Device
    from desk_ctrl.flyout import FlyoutPanel
    from desk_ctrl.history import HistoryStore
    from desk_ctrl.material import Material, MeasuredBackdrop, Rgb, material_for
    from desk_ctrl.monitor import DeviceStatus
    from desk_ctrl.taskbar import Rect
    from desk_ctrl.taskbar_focus import NullFocus
    from desk_ctrl.translucenttb import Appearance
    from desk_ctrl.visual import theme_colors

    app = QApplication(sys.argv[:1])
    if QGuiApplication.platformName() != "windows":
        print(json.dumps({"erro": "precisa da plataforma Qt 'windows' (tela real)"}))
        return 3
    dark = args.tema == "escuro"
    accent = "blur" if args.material == "acrylic" else "clear"  # um degrau acima, como o app
    if args.sem_folga:  # só para conferir que a medida pega a falta da folga
        material_mod.SURFACE_RESERVE_BACKDROP = (0, 0, 0)
    # Cor do fundo liso ou preto; `--clarear` a troca com o painel aberto.
    plain = {"cor": PLAIN if args.fundo == "liso" else BLACK}

    class Backdrop(QWidget):
        def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802 (nome do Qt)
            painter = QPainter(self)
            if args.fundo == "listras":
                for i, x in enumerate(range(0, self.width(), STRIPE_PX)):
                    color = QColor(STRIPES[i % len(STRIPES)])
                    painter.fillRect(x, 0, STRIPE_PX, self.height(), color)
            else:
                painter.fillRect(self.rect(), QColor(plain["cor"]))

    flags = (
        Qt.WindowType.WindowStaysOnTopHint
        | Qt.WindowType.FramelessWindowHint
        | Qt.WindowType.Tool
        | Qt.WindowType.WindowDoesNotAcceptFocus
    )
    backdrop = Backdrop(None, flags)
    backdrop.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    area = QGuiApplication.primaryScreen().availableGeometry()
    backdrop.setGeometry(area.right() - 640, area.bottom() - 560, 640, 560)  # canto inf. direito

    def finder(
        hwnd: int, dark_: bool, text: Rgb, subtext: Rgb, measured: MeasuredBackdrop | None = None
    ) -> Material:
        material = material_for(Appearance(accent, (0, 0, 0, 0)), dark_, text, subtext, measured)
        if args.sem_superficie_do_aviso:  # só para conferir que a medida do aviso pega a falta
            material = replace(material, notice=None)
        return material

    if args.pastilha_antiga:  # só para conferir que a medida pega a pastilha sumida no cartão
        FlyoutPanel._history_theme = lambda self, theme: theme
    if args.sem_acabamento:  # só para conferir que a medida do brilho pega a falta dele
        FlyoutPanel._paint_glass_finish = lambda self, painter: None
    history = HistoryStore(Path(temp) / "historico.csv")
    panel = FlyoutPanel(
        history=history,
        taskbar_finder=lambda: None,
        # Um "widget" de mentira acima da barra: o painel abre sobre ele, longe da barra real,
        # e o fundo de teste cobre toda a captura.
        anchor_finder=lambda: Rect(
            area.right() - 300, area.bottom() - 160, area.right() - 260, area.bottom() - 140
        ),
        visual="moderno",
        material_finder=finder,
        follow=lambda: True,
        focus=NullFocus(),
    )
    panel._dark = dark  # o tema vem do Windows; aqui, o do teste
    now = datetime.now()
    panel.set_statuses(
        [
            DeviceStatus(device=Device(id="a", name="Purple", level=56), last_seen=now),
            DeviceStatus(device=Device(id="b", name="Teclado", level=80), last_seen=now),
        ]
    )
    if args.historico:
        panel._tab_buttons["history"].setChecked(True)  # como o clique na aba
        panel._set_tab("history")  # antes de abrir: a altura e a medição já são as do Histórico
    if args.erro:
        panel.set_error("dongle desconectado")  # o aviso vermelho acima dos cartões
    result: dict = {}

    def open_panel() -> None:
        panel.show_at_corner()  # mede o fundo agora, antes de mostrar
        if args.clarear:  # o fundo clareia depois de medido, com o painel aberto
            plain["cor"] = CLEARED
            backdrop.repaint()
        QTimer.singleShot(1200, capture)

    def rect_in(widget: QWidget, origin: QPoint) -> QRect:
        top_left = widget.mapTo(panel, QPoint(0, 0)) + origin
        return QRect(top_left, widget.size())

    attempts = {"feitas": 0}

    def capture() -> None:
        attempts["feitas"] += 1
        try:
            data = measure()
        except Exception as error:  # noqa: BLE001 (o erro vai para o JSON)
            data = {"erro": f"falha ao medir: {error!r}"}
        if data.get("erro", "").startswith(BACKDROP_MISSING) and (
            attempts["feitas"] < CAPTURE_ATTEMPTS
        ):
            QTimer.singleShot(500, capture)  # captura toda preta às vezes: tenta de novo
            return
        result.update(data)
        result["capturas"] = attempts["feitas"]
        panel.hide()
        backdrop.hide()
        app.quit()

    def median_luma(rect: QRect, px: Callable[[int, int], tuple[int, int, int]]) -> float:
        values = sorted(
            _luma(px(x, y))
            for y in range(rect.top(), rect.bottom() + 1)
            for x in range(rect.left(), rect.right() + 1)
        )
        return round(values[len(values) // 2], 1) if values else 0.0

    def measure_history(origin: QPoint, px: Callable[[int, int], tuple[int, int, int]]) -> dict:
        """Pastilha de período contra o cartão do Histórico (mediana: as letras ficam de fora)."""
        view = panel._history_view
        buttons = list(view.segments.buttons.values())
        checked = next(b for b in buttons if b.isChecked())
        other = next(b for b in buttons if not b.isChecked())
        segments = rect_in(view.segments, origin)
        view_rect = rect_in(view, origin)
        card = QRect(
            segments.right() + 8,
            segments.top() + 2,
            view_rect.right() - 8 - (segments.right() + 8),
            segments.height() - 4,
        )
        pill = median_luma(rect_in(other, origin).adjusted(2, 2, -2, -2), px)
        card_luma = median_luma(card, px)
        return {
            "tema": args.tema,
            "fundo": args.fundo,
            "material": args.material,
            "superficie": list(panel._surface.getRgb()) if panel._surface is not None else None,
            "medido": [list(panel._measured.darkest), list(panel._measured.lightest)]
            if panel._measured is not None
            else None,
            "historico": {
                "pastilha": pill,
                "cartao": card_luma,
                "escolhida": median_luma(rect_in(checked, origin).adjusted(2, 2, -2, -2), px),
                "diferenca": round(pill - card_luma, 1),
            },
        }

    def measure() -> dict:
        geo = panel.frameGeometry()
        screen = QGuiApplication.primaryScreen()
        pixmap = screen.grabWindow(
            0, geo.x() - PAD, geo.y() - PAD, geo.width() + 2 * PAD, geo.height() + 2 * PAD
        )
        if pixmap.isNull():
            return {"erro": "captura nula (tela bloqueada ou sem acesso à tela?)"}
        if attempts["feitas"] <= args.simular_captura_preta:
            pixmap.fill(QColor("black"))  # simula a captura preta que já aconteceu uma vez
        pixmap.save(args.saida)
        image = pixmap.toImage()
        ratio = pixmap.devicePixelRatio() or 1.0

        def px(x: float, y: float) -> tuple[int, int, int]:
            c = image.pixelColor(round(x * ratio), round(y * ratio))
            return (c.red(), c.green(), c.blue())

        width, height = geo.width() + 2 * PAD, geo.height() + 2 * PAD
        ring = [
            px(x, y)
            for y in range(0, height, 2)
            for x in range(0, width, 2)
            if x < RING or y < RING or x >= width - RING or y >= height - RING
        ]
        # A tela capturada tem que mostrar o nosso fundo; senão (bloqueada, outra janela por
        # cima, captura toda preta), nada do que se medisse valeria.
        problem = backdrop_problem(ring, args.fundo, plain["cor"])
        if problem is not None:
            return {"erro": problem}

        origin = QPoint(PAD, PAD)
        if args.historico:
            return measure_history(origin, px)
        panel_rect = QRect(origin, geo.size())
        cards = list(panel._cards.values())
        solid = [rect_in(card, origin) for card in cards]
        solid.append(rect_in(panel._tabs, origin))
        if panel._notice.isVisible():
            solid.append(rect_in(panel._notice, origin))
        inner = panel_rect.adjusted(3, 3, -3, -3)  # sem a borda e o canto arredondado
        glass: list[tuple[int, int, int]] = []
        for y in range(inner.top(), inner.bottom() + 1):
            for x in range(inner.left(), inner.right() + 1):
                if any(r.adjusted(-2, -2, 2, 2).contains(x, y) for r in solid):
                    continue
                if not (inner.adjusted(8, 8, -8, -8).contains(x, y)) and (
                    (x - inner.left() < 8 or inner.right() - x < 8)
                    and (y - inner.top() < 8 or inner.bottom() - y < 8)
                ):
                    continue  # cantos arredondados
                glass.append(px(x, y))
        gap = []
        if len(solid) >= 3:  # vão entre os dois cartões
            first, second = solid[0], solid[1]
            for y in range(first.bottom() + 2, second.top() - 1):
                for x in range(first.left() + 8, first.right() - 8):
                    gap.append(px(x, y))
        border = [
            px(x, panel_rect.top()) for x in range(panel_rect.left() + 12, panel_rect.right() - 12)
        ]
        border += [
            px(x, panel_rect.bottom())
            for x in range(panel_rect.left() + 12, panel_rect.right() - 12)
        ]
        border += [
            px(panel_rect.left(), y) for y in range(panel_rect.top() + 12, panel_rect.bottom() - 12)
        ]
        border += [
            px(panel_rect.right(), y)
            for y in range(panel_rect.top() + 12, panel_rect.bottom() - 12)
        ]
        near_border = [
            px(x, panel_rect.bottom() - 3)
            for x in range(panel_rect.left() + 12, panel_rect.right() - 12)
        ]
        near_border += [
            px(panel_rect.left() + 3, y)
            for y in range(panel_rect.top() + 12, panel_rect.bottom() - 12)
        ]
        near_border += [
            px(panel_rect.right() - 3, y)
            for y in range(panel_rect.top() + 12, panel_rect.bottom() - 12)
        ]

        def label_contrast(label: QWidget, inset: int = 0) -> dict:
            r = rect_in(label, origin).adjusted(inset, inset, -inset, -inset)
            pixels = [
                px(x, y)
                for y in range(r.top(), r.bottom() + 1)
                for x in range(r.left(), r.right() + 1)
            ]
            # fundo: a linha de cima do rótulo, onde não há letra
            bg_row = [px(x, r.top()) for x in range(r.left() + inset * 3, r.right() - inset * 3)]
            return text_contrast(pixels, bg_row, dark)

        def margin_band(from_top: bool) -> list[tuple[int, int, int]]:
            near, far = GLOSS_ROWS
            rows = (
                range(panel_rect.top() + near, panel_rect.top() + far + 1)
                if from_top
                else range(panel_rect.bottom() - far, panel_rect.bottom() - near + 1)
            )
            return [
                px(x, y)
                for y in rows
                for x in range(panel_rect.left() + 12, panel_rect.right() - 12)
            ]

        top_band, bottom_band = margin_band(True), margin_band(False)

        def notice_color() -> dict:
            """O vermelho do tema contra o fundo da caixa do aviso, onde não há letra."""
            r = rect_in(panel._notice, origin).adjusted(3, 3, -3, -3)  # sem a borda e o canto
            rows = [*range(r.top(), r.top() + 6), *range(r.bottom() - 5, r.bottom() + 1)]
            background = [px(x, y) for y in rows for x in range(r.left() + 6, r.right() - 6)]
            low = theme_colors(dark, "moderno").low
            return color_contrast((low.red(), low.green(), low.blue()), background)

        card = cards[0]
        surface = getattr(panel, "_surface", None)  # versões antigas do painel não a têm
        checked = panel._tab_buttons["devices"]
        chroma = [max(p) - min(p) for p in glass]
        return {
            "tema": args.tema,
            "fundo": args.fundo,
            "cor_do_fundo": plain["cor"] if args.fundo != "listras" else None,
            "material": args.material,
            "tinta": list(panel._tint.getRgb()) if panel._tint is not None else None,
            "superficie": list(surface.getRgb()) if surface is not None else None,
            "medido": [list(panel._measured.darkest), list(panel._measured.lightest)]
            if panel._measured is not None
            else None,
            "painel": [geo.x(), geo.y(), geo.width(), geo.height()],
            "pixels_vidro": len(glass),
            "croma_vidro": _percentile([float(c) for c in chroma], 0.9),
            "croma_vao": _percentile([float(max(p) - min(p)) for p in gap], 0.9),
            "variacao_vidro": round(
                _percentile([_luma(p) for p in glass], 0.95)
                - _percentile([_luma(p) for p in glass], 0.05),
                1,
            ),
            "luma_vidro": round(sum(_luma(p) for p in glass) / max(1, len(glass)), 1),
            "luma_fundo": round(sum(_luma(p) for p in ring) / max(1, len(ring)), 1),
            "luma_borda": round(sum(_luma(p) for p in border) / max(1, len(border)), 1),
            "luma_junto_da_borda": round(
                sum(_luma(p) for p in near_border) / max(1, len(near_border)), 1
            ),
            "brilho": round(
                sum(_luma(p) for p in top_band) / max(1, len(top_band))
                - sum(_luma(p) for p in bottom_band) / max(1, len(bottom_band)),
                1,
            ),
            "contraste": {
                "nome": label_contrast(card.name_label),
                "percentual": label_contrast(card.percent_label),
                "detalhe": label_contrast(card.sub_label),
                "aba": label_contrast(checked, 2),  # dentro da borda e do canto da aba
                **(
                    {
                        "aviso": label_contrast(panel._notice, 3),  # dentro da borda do aviso
                        "aviso_cor": notice_color(),
                    }
                    if panel._notice.isVisible()
                    else {}
                ),
            },
        }

    backdrop.show()
    QTimer.singleShot(500, open_panel)
    QTimer.singleShot(15000, app.quit)  # rede de segurança: nunca fica aberto
    app.exec()
    if not result:
        result = {"erro": "o painel não chegou a ser medido"}
    print(json.dumps(result, ensure_ascii=False))
    return 3 if "erro" in result else 0


if __name__ == "__main__":
    raise SystemExit(main())
