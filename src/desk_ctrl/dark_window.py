"""Uma janela sempre escura, mesmo com o app (ou o Windows) em tema claro.

O estilo do Windows 11 não usa a paleta para pintar combos, campos e botões: usa o esquema de
cores que valia quando a instância dele nasceu. Então nasce uma no escuro, por um instante, e ela
veste só esta janela e o que ela abre; o resto do app continua no tema dele.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QDialog, QStyle, QStyleFactory, QWidget

from desk_ctrl.look import DARK as LOOK
from desk_ctrl.title_bar import paint_title_bar

_STYLE_NAME = "deskDarkStyle"
# Fundos que o windows11 pinta com as cores dele enquanto ninguém os põe à mão: postos num controle
# da janela, campos e botões sairiam num tom diferente do escuro de sempre. Já as janelas à parte
# (lista, menu, pergunta) pintam o fundo pela paleta: sem eles, sairiam claras.
_STYLE_FILLS = (
    QPalette.ColorRole.Window,
    QPalette.ColorRole.Base,
    QPalette.ColorRole.Button,
)
_palettes: tuple[QPalette, QPalette] | None = None


def dark_style() -> QStyle | None:
    """O estilo escuro, filho do app.

    Pedido a cada uso: o PySide trata o widget como dono do objeto Python do estilo e o invalida
    quando o widget é apagado, embora o estilo continue vivo.
    """
    return QApplication.instance().findChild(
        QStyle, _STYLE_NAME, Qt.FindChildOption.FindDirectChildrenOnly
    )


def dark_palettes(follow_system: bool) -> tuple[QPalette, QPalette]:
    """A paleta completa e a dos controles; na primeira vez, faz nascer também o `dark_style`.

    `follow_system`: o app está em "Preferências do sistema", e é para lá que o esquema volta.
    """
    global _palettes
    if _palettes is None or dark_style() is None:
        hints = QGuiApplication.styleHints()
        before = hints.colorScheme()
        flip = before != Qt.ColorScheme.Dark
        hints.blockSignals(True)  # a troca dura um instante: ninguém precisa reagir
        try:
            if flip:
                hints.setColorScheme(Qt.ColorScheme.Dark)
            _palettes = _capture()
        finally:
            if flip:
                hints.setColorScheme(Qt.ColorScheme.Unknown if follow_system else before)
            hints.blockSignals(False)
    return _palettes


def _capture() -> tuple[QPalette, QPalette]:
    source = QGuiApplication.palette()
    style, fills = QStyleFactory.create("windows11"), _STYLE_FILLS
    if style is None or source.color(QPalette.ColorRole.Window).lightness() > 127:
        # O Qt não tem tema escuro aqui (outra plataforma): Fusion obedece à paleta.
        style, fills = QStyleFactory.create("Fusion"), ()
        source = QPalette(QColor("#3A3A3A"), QColor("#202020"))
        for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text):
            source.setColor(role, QColor("white"))
        source.setColor(QPalette.ColorRole.ButtonText, QColor("white"))
    style.setObjectName(_STYLE_NAME)
    style.setParent(QApplication.instance())  # nenhum widget é dono dele
    return _marked(source, ()), _marked(source, fills)


def _marked(source: QPalette, leave: tuple) -> QPalette:
    """`source` com os papéis postos à mão: só assim valem sobre a paleta do app."""
    dark = QPalette()
    for group in (
        QPalette.ColorGroup.Active,
        QPalette.ColorGroup.Disabled,
        QPalette.ColorGroup.Inactive,
    ):
        for role in QPalette.ColorRole:
            if role not in (QPalette.ColorRole.NColorRoles, *leave):
                dark.setBrush(group, role, source.brush(group, role))
        if group != QPalette.ColorGroup.Disabled:
            dark.setColor(group, QPalette.ColorRole.Accent, QColor(LOOK.accent))
    return dark


class DarkDress(QObject):
    """Veste a janela e tudo o que nasce nela: o estilo de um widget não passa para os filhos."""

    def __init__(self, window: QWidget, follow_system: bool) -> None:
        super().__init__(window)
        self._full, self._controls = dark_palettes(follow_system)
        self._wear(window)

    def _wear(self, widget: QWidget) -> None:
        if widget.property("darkDress"):
            return
        widget.setProperty("darkDress", True)
        widget.installEventFilter(self)
        widget.setStyle(dark_style())
        # A paleta vai um por um: com folha de estilo, o filho não herda a do pai. E entra entre o
        # `unpolish` e o `polish`, senão a folha devolve a clara por cima (ou perde as cores dela).
        apart = widget.isWindow() or widget.window().windowType() == Qt.WindowType.Popup
        widget.style().unpolish(widget)
        widget.setPalette(self._full if apart else self._controls)
        widget.style().polish(widget)
        if isinstance(widget, QDialog):  # a pergunta de "Redefinir" tem barra de título própria
            roles = QPalette.ColorRole
            paint_title_bar(
                widget, self._full.color(roles.Window), self._full.color(roles.WindowText)
            )
        for child in widget.children():
            if child.isWidgetType():
                self._wear(child)

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if kind == QEvent.Type.ChildPolished and event.child().isWidgetType():
            self._wear(event.child())
        elif kind == QEvent.Type.Show and watched.isWindow() and watched is not self.parent():
            watched.setPalette(self._full)  # o combo devolve à lista a paleta do app
        return False
