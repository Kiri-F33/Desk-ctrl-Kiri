"""Prova na tela real: o widget encaixado como filho de outra janela mostra cada mudança.

Uso: .venv/Scripts/python tools/prova_tela_widget.py [pasta]
     [--sem-correcao | --so-primeiro-redesenho]

Mostra por poucos segundos, no canto superior esquerdo, uma janela-pai de teste (sempre no topo,
sem foco) e encaixa nela o TaskbarWidget real com o `embed_in_taskbar` real, como na barra do
Windows. Depois troca o conteúdo (valores, largura, visual, hover, tema claro) e, a cada passo,
captura a tela e compara a região do widget com o desenho esperado (`widget.grab()` sobre a cor
da janela-pai). Não clica, não move o mouse, não manda teclas e não toca a barra de verdade.

Imprime um JSON por stdout. `--sem-correcao` desliga o redesenho pedido ao Windows, para
conferir que a prova reprova o defeito (widget preso no primeiro desenho).
`--so-primeiro-redesenho` deixa de verdade só o 1º pedido (o do encaixe) e anula os seguintes:
mostra o limite da prova (na janela de teste, depois do 1º WM_PAINT o `update()` do Qt já chega à
tela, então a prova não separa "um redesenho por mudança" de "só o primeiro"). `redesenhos`
conta os pedidos do widget e os que foram de fato ao Windows.

Por passo: `diferenca_do_esperado` (tela contra desenho), `mudou_do_anterior` (a captura do
widget contra a do passo anterior, na parte em comum a partir do canto da janela; mede a tela
presa também quando a largura muda), `tinta` (desenho visível) e `contraste` (o pixel do widget
mais distante da janela-pai contra a cor dela), além de `luma_pai` (luminância média da janela-pai
na captura). No tema claro a janela-pai fica clara como a barra clara do Windows (#f3f3f3); nos
outros passos, escura como a barra escura. Captura nula sai como `erro`.
Precisa da plataforma Qt do Windows: roda com QT_QPA_PLATFORM=windows.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

DEFAULT_OUT = ROOT / "tools" / "provas" / "tela"
# Escura como a barra escura do Windows 11, com um toque azul que não se confunde com o preto de
# uma tela bloqueada: se ela não aparece na captura, a tela não foi capturada.
PARENT_COLOR = "#1c2330"
PARENT_COLOR_LIGHT = "#f3f3f3"  # a barra clara do Windows 11, no passo do tema claro
PARENT_GEOMETRY = (60, 60, 360, 80)  # canto superior esquerdo, longe da barra
FIXED_NOW = datetime(2026, 12, 5, 14, 30)
MAX_DIFF = 3.0  # diferença média por canal (0 a 255) aceita entre tela e desenho esperado
SETTLE_S = 0.4


def _pump(app: QApplication, seconds: float) -> None:
    from PySide6.QtCore import QEventLoop

    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)
        time.sleep(0.01)


def _mean_diff(a: QImage, b: QImage) -> float:
    """Diferença média por canal entre duas imagens do mesmo tamanho (255 se vazia ou diferente).

    Imagem nula ou 0x0 conta como diferença máxima: sem pixel medido não há "igual".
    """
    from PySide6.QtGui import QImage

    if capture_problem(a, b) is not None:
        return 255.0
    fmt = QImage.Format.Format_RGB888
    da = a.convertToFormat(fmt)
    db = b.convertToFormat(fmt)
    if da.size() != db.size():
        return 255.0
    total = 0
    for y in range(da.height()):
        la = bytes(da.constScanLine(y))[: da.width() * 3]
        lb = bytes(db.constScanLine(y))[: db.width() * 3]
        total += sum(abs(p - q) for p, q in zip(la, lb, strict=True))
    return total / max(da.width() * da.height() * 3, 1)


def _common_diff(a: QImage, b: QImage) -> float:
    """Diferença média na parte que as duas capturas do widget têm em comum (a partir do canto).

    O desenho começa sempre na beirada esquerda da janela; quando a largura muda, a janela muda
    de lugar na tela, mas o conteúdo velho continua no mesmo ponto DELA. Comparar a região em
    comum da janela pega a tela presa também nesses passos (antes, tamanhos diferentes davam
    255 e o critério aprovava sozinho).
    """
    width, height = min(a.width(), b.width()), min(a.height(), b.height())
    return _mean_diff(a.copy(0, 0, width, height), b.copy(0, 0, width, height))


def _plain(image: QImage, color: str = PARENT_COLOR) -> QImage:
    """Imagem do mesmo tamanho, toda na cor da janela-pai (fundo sem desenho)."""
    from PySide6.QtGui import QColor, QImage

    plain = QImage(image.size(), QImage.Format.Format_ARGB32)
    plain.fill(QColor(color))
    return plain


def _contrast(image: QImage, color: str) -> float:
    """Contraste (WCAG) do pixel mais distante da cor da janela-pai contra ela."""
    from PySide6.QtGui import QColor, QImage

    from desk_ctrl.material import contrast_ratio

    base = QColor(color)
    back = (base.red(), base.green(), base.blue())
    rgb = image.convertToFormat(QImage.Format.Format_RGB888)
    best = 1.0
    for y in range(rgb.height()):
        line = bytes(rgb.constScanLine(y))[: rgb.width() * 3]
        for x in range(0, len(line), 3):
            best = max(best, contrast_ratio((line[x], line[x + 1], line[x + 2]), back))
    return best


def capture_problem(*images: QImage) -> str | None:
    """Motivo de a captura não valer (nula ou vazia), ou None se todas têm pixels."""
    if any(image.isNull() or image.width() <= 0 or image.height() <= 0 for image in images):
        return "captura nula (tela bloqueada ou sem acesso à tela?)"
    return None


def _mean_luma(image: QImage) -> float:
    """Luminância média (0 a 255) da imagem."""
    from PySide6.QtGui import QImage

    rgb = image.convertToFormat(QImage.Format.Format_RGB888)
    total = 0.0
    for y in range(rgb.height()):
        line = bytes(rgb.constScanLine(y))[: rgb.width() * 3]
        for x in range(0, len(line), 3):
            total += 0.299 * line[x] + 0.587 * line[x + 1] + 0.114 * line[x + 2]
    return total / max(rgb.width() * rgb.height(), 1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pasta", nargs="?", default=str(DEFAULT_OUT))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--sem-correcao", action="store_true")
    mode.add_argument("--so-primeiro-redesenho", action="store_true")
    args = parser.parse_args(argv)
    out = Path(args.pasta)
    out.mkdir(parents=True, exist_ok=True)
    prefix = "com-correcao"
    if args.sem_correcao:
        prefix = "sem-correcao"
    elif args.so_primeiro_redesenho:
        prefix = "so-primeiro-redesenho"

    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QEnterEvent, QGuiApplication, QPainter
    from PySide6.QtWidgets import QApplication, QWidget

    from desk_ctrl.battery import Device
    from desk_ctrl.monitor import DeviceStatus
    from desk_ctrl.taskbar import Rect, TaskbarInfo, _rect_of, _user32, redraw_window
    from desk_ctrl.taskbar_widget import TaskbarWidget
    from desk_ctrl.visual import VISUAL_CLASSICO, VISUAL_MODERNO

    app = QApplication.instance() or QApplication([])
    if QGuiApplication.platformName() != "windows":
        print(json.dumps({"erro": f"plataforma Qt {QGuiApplication.platformName()!r}"}))
        return 2

    parent = QWidget(
        None,
        Qt.WindowType.WindowStaysOnTopHint
        | Qt.WindowType.FramelessWindowHint
        | Qt.WindowType.Tool
        | Qt.WindowType.WindowDoesNotAcceptFocus,
    )
    parent.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    parent.setStyleSheet(f"background:{PARENT_COLOR}")
    parent.setGeometry(*PARENT_GEOMETRY)
    parent.show()
    _pump(app, 0.3)

    screen = QGuiApplication.primaryScreen()
    dpr = screen.devicePixelRatio()
    geo = screen.geometry()
    bar = _rect_of(_user32(), int(parent.winId()))  # pixels físicos, como os da barra real
    info = TaskbarInfo(
        bar,
        Rect(bar.right - 40, bar.top, bar.right, bar.bottom),
        Rect(0, 0, round(geo.width() * dpr), round(geo.height() * dpr)),
        dpr,
        int(parent.winId()),
    )
    state = {"light": False}
    redraws = {"pedidos": 0, "reais": 0}

    def redraw(hwnd: int) -> bool:
        redraws["pedidos"] += 1
        if args.sem_correcao or (args.so_primeiro_redesenho and redraws["reais"] >= 1):
            return False  # pedido anulado: o Windows não fica sabendo
        redraws["reais"] += 1
        return redraw_window(hwnd)

    widget = TaskbarWidget(
        finder=lambda: info,
        light_theme=lambda: state["light"],
        interval_ms=3_600_000,  # o teste chama tick() quando precisa
        visual=VISUAL_CLASSICO,
        redraw=redraw,
    )

    def statuses(*levels: int) -> list[DeviceStatus]:
        names = ("Teclado", "Mouse")
        return [
            DeviceStatus(Device(str(i), names[i], level), FIXED_NOW, False)
            for i, level in enumerate(levels)
        ]

    def hover() -> None:
        event = QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5))
        QApplication.sendEvent(widget, event)  # evento do Qt; o mouse de verdade fica parado

    colors = {"parent": PARENT_COLOR}

    def light_theme() -> None:
        colors["parent"] = PARENT_COLOR_LIGHT  # a barra clara, como no tema claro de verdade
        parent.setStyleSheet(f"background:{PARENT_COLOR_LIGHT}")
        state["light"] = True
        widget.tick()

    steps = [
        ("1-teclado-15", lambda: widget.set_statuses(statuses(15))),
        ("2-teclado-57", lambda: widget.set_statuses(statuses(57))),
        ("3-dois-itens", lambda: widget.set_statuses(statuses(100, 8))),
        ("4-moderno", lambda: widget.set_visual(VISUAL_MODERNO)),
        ("5-hover", hover),
        ("6-tema-claro", light_theme),
    ]

    widget.set_enabled(True)
    result: dict = {"dpr": dpr, "modo": prefix, "passos": []}
    previous: QImage | None = None
    background_ok = True
    for name, action in steps:
        action()
        _pump(app, SETTLE_S)
        rect = widget.global_rect()
        if rect is None:
            result["erro"] = f"{name}: widget não encaixou"
            break
        shot = screen.grabWindow(0, rect.left, rect.top, rect.width, rect.height).toImage()
        # Fundo de referência: uma faixa da janela-pai fora do widget tem de ter a cor dela.
        pg = parent.geometry()
        strip = screen.grabWindow(0, pg.x() + 4, pg.y() + 4, 40, 10).toImage()
        problem = capture_problem(shot, strip)
        if problem is not None:
            result["erro"] = f"{name}: {problem}"
            break
        color = colors["parent"]
        expected = _plain(shot, color)
        painter = QPainter(expected)
        painter.drawPixmap(expected.rect(), widget.grab())
        painter.end()
        background_ok = background_ok and _mean_diff(strip, _plain(strip, color)) < MAX_DIFF
        shot.save(str(out / f"{prefix}-{name}-tela.png"))
        expected.save(str(out / f"{prefix}-{name}-esperado.png"))
        result["passos"].append(
            {
                "passo": name,
                "diferenca_do_esperado": round(_mean_diff(shot, expected), 2),
                "mudou_do_anterior": (
                    None if previous is None else round(_common_diff(shot, previous), 2)
                ),
                "tinta": round(_mean_diff(shot, _plain(shot, color)), 2),
                "contraste": round(_contrast(shot, color), 2),
                "luma_pai": round(_mean_luma(strip), 1),  # medida na captura da janela-pai
            }
        )
        previous = shot

    result["fundo_capturado"] = background_ok
    result["redesenhos"] = redraws
    widget.set_enabled(False)
    widget.close()
    parent.close()
    _pump(app, 0.1)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
