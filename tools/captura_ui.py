"""Desenha a interface do BatteryHub em PNG, com dados de exemplo, sem abrir janelas na tela.

Uso: .venv/Scripts/python tools/captura_ui.py <pasta>
     [--visual moderno|classico] [--tema claro|escuro]

Sem --tema, gera os dois. Nomes: <visual>-<tema>-<tela>.png (mais a dica em .txt).
No Moderno, saem também <visual>-<tema>-vidro-<material>-<tela>.png: o painel sobre um fundo
colorido de exemplo, com o vidro simulado (blur suave, acrílico, opaco com cor, Mica, normal),
para conferir o contraste. A simulação é desenhada em software; o vidro real só aparece na tela.
Os widgets nunca são mostrados: o desenho sai de QWidget.grab(). O relógio é fixo e o
%APPDATA% é uma pasta temporária, então nada do uso real é lido ou gravado.
Para ver as fontes do Windows (Segoe UI, Segoe Fluent Icons), não defina QT_QPA_PLATFORM.
"""

from __future__ import annotations

import argparse
import gc
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXED_NOW = datetime(2026, 12, 5, 14, 30)
VISUALS = ("moderno", "classico")
DEFAULT_VISUAL = "classico"  # o padrão do app é o Moderno; aqui o padrão não muda nomes antigos
THEMES = ("claro", "escuro")
# Cor da barra de tarefas do Windows 11 atrás do widget (que é transparente).
TASKBAR_BG = {"claro": "#eef1f6", "escuro": "#1c1c1c"}


def _example_devices():
    """(DeviceStatus, ...) de exemplo: um de cada situação que a interface mostra."""
    from desk_ctrl.battery import Device
    from desk_ctrl.monitor import DeviceStatus

    now = FIXED_NOW
    return [
        DeviceStatus(Device("kbd", "Teclado AK820", 32, via="2.4 GHz", kind="keyboard"), now),
        DeviceStatus(
            Device("mouse", "Mouse X11", 97, charging=True, via="2.4 GHz", kind="mouse"), now
        ),
        DeviceStatus(
            Device("mouse2", "Mouse Logitech G305", 64, via="2.4 GHz", kind="mouse"),
            datetime(2026, 12, 3, 21, 15),
            asleep=True,
        ),
        DeviceStatus(Device("box", "Caixa JBL Flip", 100, kind="speaker"), now),
        DeviceStatus(Device("fone", "Fone Kiri Pro", 12, kind="headphones"), now),
        DeviceStatus(
            Device(
                "pad",
                "Controle sem fio Edição Limitada Super Longa Com Nome Enorme",
                58,
                kind="controller",
            ),
            now,
        ),
    ]


def _write_history(path: Path, statuses) -> None:
    """Uma amostra a cada 30 min nos últimos 7 dias, com curvas diferentes por aparelho."""
    from desk_ctrl.history import HistoryStore, Sample

    samples = []
    start = FIXED_NOW - timedelta(days=7)
    steps = 7 * 48
    for index, status in enumerate(statuses):
        device = status.device
        end = status.last_seen
        for step in range(steps + 1):
            when = start + timedelta(minutes=30 * step)
            if when > end:
                break
            phase = (step * (1 + index % 2) / steps + index * 0.17) % 1.0
            charging = device.charging and phase > 0.8
            level = (
                round(100 - (85 - 9 * index) * phase)
                if not charging
                else round(15 + 85 * (phase - 0.8) * 5)
            )
            level = max(5, min(100, level))
            samples.append(Sample(when, device.id, device.name, level, charging))
    HistoryStore(path).append(samples)


def _flatten(pixmap, background: str):
    """O pixmap sobre um fundo sólido (para o que é transparente por natureza)."""
    from PySide6.QtGui import QColor, QPainter, QPixmap

    out = QPixmap(pixmap.size())
    out.setDevicePixelRatio(pixmap.devicePixelRatio())
    out.fill(QColor(background))
    painter = QPainter(out)
    painter.drawPixmap(0, 0, pixmap)
    painter.end()
    return out


def _enlarge(pixmap, factor: int = 2):
    """Aumenta o que é pequeno (widget, dica) para dar para ler a imagem."""
    from PySide6.QtCore import Qt

    return pixmap.scaled(
        pixmap.size() * factor,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def _save(pixmap, path: Path) -> None:
    if pixmap.isNull() or not pixmap.save(str(path), "PNG"):
        raise RuntimeError(f"não consegui gravar {path}")


def _force_theme(theme: str) -> None:
    """Força claro/escuro nos pontos em que o código consulta o Windows."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication

    import desk_ctrl.flyout
    import desk_ctrl.taskbar_widget

    dark = theme == "escuro"
    desk_ctrl.flyout.system_is_dark = lambda: dark
    desk_ctrl.taskbar_widget.taskbar_uses_light_theme = lambda: not dark
    scheme = Qt.ColorScheme.Dark if dark else Qt.ColorScheme.Light
    try:
        QGuiApplication.styleHints().setColorScheme(scheme)  # janelas comuns (Configurações)
    except AttributeError:
        pass


def _freeze_clock() -> None:
    """`last_seen_text` usa datetime.now(): troca por um relógio parado."""
    import desk_ctrl.monitor

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return FIXED_NOW

    desk_ctrl.monitor.datetime = FrozenDatetime


# Aparências do TranslucentTB simuladas atrás do painel: (nome do arquivo, accent, cor RGBA).
GLASS_CASES = (
    ("blur", "clear", (0, 0, 0, 0)),
    ("acrilico", "blur", (0, 0, 0, 0)),
    ("acrilico-cor", "acrylic", (214, 40, 120, 170)),
    ("opaco-cor", "opaque", (30, 90, 200, 255)),
    ("mica", "mica", (0, 0, 0, 0)),
    ("normal", "normal", (0, 0, 0, 0)),
)
GLASS_PAD = 48  # fundo de exemplo que aparece em volta do painel
GLASS_RADIUS = 8  # cantos do popup do Windows 11


def _sample_backdrop(width: int, height: int):
    """Fundo de exemplo com gradiente forte e faixas muito claras e muito escuras."""
    from PySide6.QtCore import QPointF, QRectF
    from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter

    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    grad = QLinearGradient(QPointF(0, 0), QPointF(width, height))
    for pos, color in (
        (0.0, "#ff1744"),
        (0.25, "#ffea00"),
        (0.5, "#00e5ff"),
        (0.75, "#2979ff"),
        (1.0, "#d500f9"),
    ):
        grad.setColorAt(pos, QColor(color))
    painter.fillRect(QRectF(0, 0, width, height), grad)
    painter.fillRect(QRectF(0, height * 0.30, width, height * 0.12), QColor("#ffffff"))
    painter.fillRect(QRectF(0, height * 0.62, width, height * 0.12), QColor("#050505"))
    painter.end()
    return image


def _blurred(image, radius: int):
    """Desfoque barato: reduz e amplia com suavização (passes repetidos)."""
    from PySide6.QtCore import Qt

    out = image
    for _ in range(3):
        small = out.scaled(
            max(1, out.width() // radius),
            max(1, out.height() // radius),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        out = small.scaled(
            image.size(),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    return out


def _glass_scene(panel_pixmap, kind: str, dark: bool, tone: tuple[int, int, int]):
    """O painel (com a tinta) sobre o fundo de exemplo, com o vidro do material simulado."""
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap

    ratio = panel_pixmap.devicePixelRatio()
    pw, ph = round(panel_pixmap.width() / ratio), round(panel_pixmap.height() / ratio)
    width, height = pw + 2 * GLASS_PAD, ph + 2 * GLASS_PAD
    backdrop = _sample_backdrop(width, height)
    out = QPixmap(width, height)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.drawImage(0, 0, backdrop)
    area = QRectF(GLASS_PAD, GLASS_PAD, pw, ph)
    clip = QPainterPath()
    clip.addRoundedRect(area, GLASS_RADIUS, GLASS_RADIUS)
    painter.setClipPath(clip)
    if kind == "blur":  # blur suave
        painter.drawImage(0, 0, _blurred(backdrop, 6))
    elif kind == "acrylic":  # desfoque forte (o ruído e o brilho não são simulados)
        painter.drawImage(0, 0, _blurred(backdrop, 16))
    elif kind == "mica":  # o papel de parede muito desfocado e lavado pelo tom do tema
        painter.drawImage(0, 0, _blurred(backdrop, 40))
        painter.fillRect(area, QColor(*tone, 190))
    elif kind == "default":
        painter.fillRect(area, QColor(*tone))
    painter.drawPixmap(GLASS_PAD, GLASS_PAD, panel_pixmap)
    painter.end()
    return out


def _glass_shots(theme: str, visual: str, statuses, history, out: Path) -> list[Path]:
    """Painel Moderno sobre cada material simulado, nas telas de dispositivos e histórico."""
    from PySide6.QtGui import QColor

    from desk_ctrl.material import TONE_DARK, TONE_LIGHT, material_for
    from desk_ctrl.translucenttb import Appearance
    from desk_ctrl.visual import theme_colors

    dark = theme == "escuro"
    colors = theme_colors(dark, visual)
    text = (colors.text.red(), colors.text.green(), colors.text.blue())
    sub = (colors.subtext.red(), colors.subtext.green(), colors.subtext.blue())
    saved: list[Path] = []
    for name, accent, color in GLASS_CASES:
        material = material_for(Appearance(accent, color), dark, text, sub)
        kind = material.kind
        for screen in ("dispositivos", "historico-7d"):
            panel = _new_panel(history, visual)
            panel.set_statuses(statuses)
            if screen != "dispositivos":
                panel._tab_buttons["history"].setChecked(True)
                panel._set_tab("history")
                panel._history_view.buttons["7d"].setChecked(True)
                panel._refresh()
            # Vidro do material: o Qt pinta só a tinta; o fundo vem do DWM (simulado abaixo).
            panel._backdrop = kind != "default"
            panel._tint = QColor(*material.tint) if kind in ("blur", "acrylic", "opaque") else None
            panel._accent = kind in ("blur", "acrylic")  # brilho e borda do vidro
            if kind == "mica":
                panel._backdrop = True
            # Sobre o vidro, cartões e abas usam a superfície do material (sem medição: o pior
            # fundo previsto).
            panel._surface = QColor(*material.surface) if material.surface else None
            panel._notice_surface = QColor(*material.notice) if material.notice else None
            panel._refresh()
            tone = TONE_DARK if dark else TONE_LIGHT
            pixmap = _glass_scene(panel.grab(), kind, dark, tone)
            path = out / f"{visual}-{theme}-vidro-{name}-{screen}.png"
            _save(pixmap, path)
            saved.append(path)
            panel.deleteLater()
    return saved


def _new_panel(history, visual: str):
    from desk_ctrl.flyout import FlyoutPanel

    return FlyoutPanel(history=history, now=lambda: FIXED_NOW, visual=visual)


def _render_theme(theme: str, visual: str, out: Path, work: Path) -> list[Path]:
    from PySide6.QtGui import QFont, QPixmap
    from PySide6.QtWidgets import QLabel

    from desk_ctrl.config import Config
    from desk_ctrl.history import HistoryStore
    from desk_ctrl.settings_window import SettingsWindow
    from desk_ctrl.taskbar_widget import TaskbarWidget, plain_tooltip, tooltip_for
    from desk_ctrl.tray_hub import tooltip_text

    _force_theme(theme)
    statuses = _example_devices()
    history_path = work / "historico.csv"
    if not history_path.exists():
        _write_history(history_path, statuses)
    history = HistoryStore(history_path)
    saved: list[Path] = []

    def done(pixmap: QPixmap, screen: str) -> None:
        path = out / f"{visual}-{theme}-{screen}.png"
        _save(pixmap, path)
        saved.append(path)

    panel = _new_panel(history, visual)
    panel.set_statuses(statuses)
    done(panel.grab(), "painel-dispositivos")

    panel.set_statuses(statuses)
    panel._set_tab("history")
    done(panel.grab(), "painel-historico-24h")
    panel._history_view.buttons["7d"].setChecked(True)
    panel._refresh()
    done(panel.grab(), "painel-historico-7d")

    empty = _new_panel(history, visual)
    empty.set_statuses([])
    done(empty.grab(), "painel-vazio")

    error = _new_panel(history, visual)
    error.set_error("PowerShell não respondeu em 30 segundos")
    done(error.grab(), "painel-erro")

    widget = TaskbarWidget(light_theme=lambda: theme == "claro", visual=visual)
    widget.set_statuses(statuses)
    done(_enlarge(_flatten(widget.grab(), TASKBAR_BG[theme])), "widget")

    # A dica real é um balão do sistema; aqui, o mesmo texto em um rótulo e em .txt.
    tip = plain_tooltip(tooltip_for(statuses))
    bandeja = "\n".join(tooltip_text(s, FIXED_NOW) for s in statuses)
    text_path = out / f"{visual}-{theme}-dica.txt"
    text_path.write_text(
        f"Dica do widget da barra:\n{tooltip_for(statuses)}\n\n"
        f"Dica do ícone da bandeja (um por aparelho):\n{bandeja}\n",
        encoding="utf-8",
    )
    saved.append(text_path)
    label = QLabel(tip)
    label.setFont(QFont("Segoe UI", 9))
    label.setContentsMargins(8, 6, 8, 6)
    label.setStyleSheet(
        "QLabel { background: #2b2b2b; color: #ffffff; border: 1px solid #555555; }"
        if theme == "escuro"
        else "QLabel { background: #f9f9f9; color: #1a1a1a; border: 1px solid #c8c8c8; }"
    )
    label.adjustSize()
    done(_enlarge(label.grab()), "dica")

    config = Config(
        visual=visual,
        aliases={"kbd": "Teclado do escritório", "mouse": "Mouse da mesa"},
        icons={"kbd": "keyboard", "box": "speaker", "fone": "headset_mic"},
    )
    settings = SettingsWindow(
        config,
        False,
        apply_autostart=lambda _enabled: None,
        save=lambda _cfg: None,
        devices=[statuses[0], statuses[1], statuses[3], statuses[4]],
    )
    # Não é adjustSize(): ele limita a 2/3 da tela, e a janela real abre no tamanho todo.
    settings.resize(settings.sizeHint().expandedTo(settings.minimumSizeHint()))
    done(settings.grab(), "configuracoes")
    if visual == "moderno":
        saved += _glass_shots(theme, visual, statuses, history, out)
    return saved


def _close_all(app) -> None:
    """Destrói as janelas agora, com o QApplication vivo: no fim do processo seria tarde demais."""
    from PySide6.QtCore import QCoreApplication, QEvent

    gc.collect()
    for widget in app.topLevelWidgets():
        widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    gc.collect()


def run(out: Path, visual: str = DEFAULT_VISUAL, themes: tuple[str, ...] = THEMES) -> list[Path]:
    """Gera os PNG em `out` e devolve os caminhos. Aponta o APPDATA para uma pasta temporária."""
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="batteryhub-captura-") as tmp:
        work = Path(tmp)
        for name in ("APPDATA", "LOCALAPPDATA"):
            os.environ[name] = str(work / name.lower())
        sys.path.insert(0, str(ROOT / "src"))
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication(sys.argv[:1])
        _freeze_clock()
        saved: list[Path] = []
        for theme in themes:
            saved += _render_theme(theme, visual, out, work / "appdata")
        app.processEvents()
        _close_all(app)
        return saved


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Desenha a interface do BatteryHub em PNG.")
    parser.add_argument("pasta", type=Path, help="pasta onde os PNG são gravados")
    parser.add_argument(
        "--visual",
        choices=VISUALS,
        default=DEFAULT_VISUAL,
        help=f"moderno ou classico (padrão: {DEFAULT_VISUAL})",
    )
    parser.add_argument("--tema", choices=THEMES, help="claro ou escuro (padrão: os dois)")
    args = parser.parse_args(argv)
    themes = (args.tema,) if args.tema else THEMES
    for path in run(args.pasta, args.visual, themes):
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
