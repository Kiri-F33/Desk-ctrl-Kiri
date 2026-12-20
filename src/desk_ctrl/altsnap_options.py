"""Todas as opções do `AltSnap.ini` (versão 1.68), com o texto que vai para a tela.

Cada `Option` é uma chave do arquivo. `MAIN` é o que fica à vista na página Janelas; `GROUPS` é o
resto, por assunto. Um teste confere que nenhuma chave do arquivo que vem no pacote ficou de fora e
que o padrão daqui é o mesmo de lá.
"""

from __future__ import annotations

from dataclasses import dataclass

SWITCH, CHOICE, NUMBER, TEXT, KEYS = "switch", "choice", "number", "text", "keys"


@dataclass(frozen=True)
class Option:
    section: str
    key: str
    title: str
    hint: str = ""
    kind: str = SWITCH
    default: str = "0"
    choices: tuple[tuple[str, str], ...] = ()  # valor no arquivo -> texto na tela
    low: int = 0
    high: int = 1

    @property
    def id(self) -> str:
        """Há chaves com o mesmo nome em seções diferentes (`Scroll`, `Lower`…)."""
        return f"{self.section}.{self.key}"


def switch(section: str, key: str, title: str, hint: str = "", default: str = "0") -> Option:
    return Option(section, key, title, hint, SWITCH, default)


def choice(section: str, key: str, title: str, hint: str, default: str, *choices) -> Option:
    return Option(section, key, title, hint, CHOICE, default, tuple(choices))


def number(
    section: str, key: str, title: str, hint: str, default: int, low: int, high: int
) -> Option:
    return Option(section, key, title, hint, NUMBER, str(default), (), low, high)


def text(section: str, key: str, title: str, hint: str = "", default: str = "") -> Option:
    return Option(section, key, title, hint, TEXT, default)


def keys(section: str, key: str, title: str, hint: str, default: str, *presets) -> Option:
    """Lista de teclas em hexadecimal: prontas para escolher, ou digitadas."""
    return Option(section, key, title, hint, KEYS, default, tuple(presets))


# -- ações do mouse --

ACTIONS = (
    ("Nothing", "Nada"),
    ("Move", "Mover a janela"),
    ("Resize", "Redimensionar a janela"),
    ("Restore", "Restaurar o tamanho"),
    ("Menu", "Menu de ações"),
    ("Close", "Fechar"),
    ("Minimize", "Minimizar"),
    ("Maximize", "Maximizar ou restaurar"),
    ("MaximizeHV", "Maximizar só na vertical"),
    ("Center", "Centralizar na área de trabalho"),
    ("Center2", "Centralizar no monitor"),
    ("AlwaysOnTop", "Manter sempre no topo"),
    ("Lower", "Mandar para trás"),
    ("Focus", "Dar o foco"),
    ("Borderless", "Tirar ou devolver a borda"),
    ("SideSnap", "Encaixar no lado ou canto mais próximo"),
    ("ExtendSnap", "Estender até a borda do monitor"),
    ("ExtendTNEdge", "Estender até a borda mais próxima"),
    ("MoveTNEdge", "Mover até a borda mais próxima"),
    ("MinAllOther", "Minimizar as outras janelas"),
    ("Mute", "Silenciar o som"),
    ("NStacked", "Próxima janela empilhada"),
    ("NStacked2", "Próxima janela empilhada (modo 2)"),
    ("PStacked", "Janela empilhada anterior"),
    ("PStacked2", "Janela empilhada anterior (modo 2)"),
    ("StackList", "Lista das janelas empilhadas"),
    ("StackList2", "Lista das janelas empilhadas (modo 2)"),
    ("AltTabList", "Lista de janelas"),
    ("AltTabFullList", "Lista de todas as janelas"),
    ("MLZone", "Mover para a zona à esquerda"),
    ("MTZone", "Mover para a zona de cima"),
    ("MRZone", "Mover para a zona à direita"),
    ("MBZone", "Mover para a zona de baixo"),
    ("XLZone", "Estender para a zona à esquerda"),
    ("XTZone", "Estender para a zona de cima"),
    ("XRZone", "Estender para a zona à direita"),
    ("XBZone", "Estender para a zona de baixo"),
    ("NLayout", "Próximo layout de zonas"),
    ("PLayout", "Layout de zonas anterior"),
    ("ASOnOff", "Ligar ou desligar o AltSnap"),
    ("MoveOnOff", "Travar ou destravar a janela no lugar"),
    ("RevealExe", "Mostrar o programa na pasta dele"),
    ("Pause", "Pausar o programa"),
    ("Resume", "Retomar o programa pausado"),
    ("Kill", "Encerrar o programa à força"),
)
WHEEL_ACTIONS = (
    ("Nothing", "Nada"),
    ("AltTab", "Trocar de janela"),
    ("Volume", "Volume"),
    ("Transparency", "Transparência da janela"),
    ("Zoom", "Aumentar e diminuir a janela"),
    ("Zoom2", "Aumentar e diminuir a janela (modo 2)"),
    ("Roll", "Enrolar a janela na barra de título"),
    ("Lower", "Mandar para trás ou trazer para a frente"),
    ("NPStacked", "Alternar entre as janelas empilhadas"),
    ("NPStacked2", "Alternar entre as janelas empilhadas (modo 2)"),
    ("NPLayout", "Trocar o layout de zonas"),
    ("HScroll", "Rolagem horizontal"),
)

BUTTONS = (
    ("LMB", "Botão esquerdo"),
    ("RMB", "Botão direito"),
    ("MMB", "Botão do meio"),
    ("MB4", "Botão lateral 4 (voltar)"),
    ("MB5", "Botão lateral 5 (avançar)"),
)
WHEELS = (("Scroll", "Roda do mouse"), ("HScroll", "Roda horizontal"))
# O que no arquivo não começa em "Nothing".
MOUSE_DEFAULTS = {
    "LMB": "Move",
    "MMB": "Menu",
    "RMB": "Resize",
    "MMBB": "AltTabList",
    "ScrollB": "Volume",
    "MMBT": "Lower",
    "ScrollT": "Roll",
    "LMBR": "SideSnap",
    "MMBR": "ExtendTNEdge",
    "ScrollM": "NPStacked2",
    "ScrollR": "Zoom",
}


def mouse(suffix: str, wheels: bool = True, only: tuple[str, ...] = ()) -> tuple[Option, ...]:
    """Uma opção por botão (e pela roda) para as chaves com este sufixo: `LMB` + `B` = `LMBB`."""
    made = []
    for names, actions in ((BUTTONS, ACTIONS), (WHEELS if wheels else (), WHEEL_ACTIONS)):
        for name, title in names:
            if only and name not in only:
                continue
            key = name + suffix
            default = MOUSE_DEFAULTS.get(key, "Nothing")
            made.append(Option("Input", key, title, "", CHOICE, default, actions))
    return tuple(made)


ALT = ("A4 A5", "Alt (qualquer um)")
KEY_PRESETS = (
    ALT,
    ("A4", "Alt esquerdo"),
    ("A5", "Alt direito (AltGr)"),
    ("5B 5C", "Tecla Windows"),
    ("A2 A3", "Ctrl"),
    ("A0 A1", "Shift"),
)
HEX = "Códigos de tecla em hexadecimal, separados por espaço."

# -- à vista na página --

MAIN: tuple[Option, ...] = (
    keys("Input", "Hotkeys", "Tecla para segurar", "Com ela pressionada, o mouse age na janela "
         "inteira, sem precisar mirar na barra de título. Aceita até 7 teclas.", "A4 A5",
         *KEY_PRESETS),
    *mouse("", wheels=False),
    *mouse("", only=("Scroll",)),
    switch("General", "Aero", "Encaixar nas bordas da tela", "Arraste até um lado ou canto do "
           "monitor para a janela ocupar aquela parte.", "1"),
    choice("Advanced", "AeroTopMaximizes", "Ao arrastar para o topo", "Segure Shift para inverter.",
           "1",
           ("1", "Maximiza"),
           ("0", "Ocupa a metade de cima"),
           ("2", "Metade de cima; o duplo clique direito inverte"),
           ("3", "Maximiza; o duplo clique direito inverte")),
    choice("General", "AutoSnap", "Grudar ao arrastar", "Sem isto, segure Shift para grudar.", "2",
           ("0", "Não grudar"),
           ("1", "Nas bordas da tela e na barra de tarefas"),
           ("2", "Também por fora das outras janelas"),
           ("3", "Também por dentro das outras janelas")),
    choice("General", "ResizeCenter", "Redimensionar pelo meio da janela", "", "1",
           ("1", "Cresce para todos os lados"),
           ("0", "Puxa o canto de baixo, à direita"),
           ("3", "Puxa o lado mais próximo"),
           ("2", "Move a janela")),
    switch("General", "AutoFocus", "Trazer para a frente a janela arrastada"),
)  # fmt: skip

# -- o resto, por assunto --

GENERAL = (
    text("General", "Language", "Idioma do AltSnap", "Auto segue o Windows; ou pt-BR, en-US…",
         "Auto"),
    text("General", "Theme", "Tema dos ícones do AltSnap", "Nome de uma pasta em Themes, como "
         "erasmion. Vazio usa os padrão; só vale depois de reabrir o AltSnap."),
    choice("General", "SmartAero", "Ajustar o encaixe às janelas vizinhas", "", "1",
           ("0", "Desativado"),
           ("1", "Ajusta ao tamanho das janelas já encaixadas"),
           ("3", "Também encaixa em mais janelas"),
           ("5", "Ajusta, e a janela encaixada não volta ao tamanho de antes"),
           ("7", "As duas coisas")),
    choice("General", "StickyResize", "Redimensionar junto as janelas grudadas", "", "0",
           ("0", "Desativado"),
           ("1", "Segurando Shift"),
           ("2", "Sempre; Shift desliga")),
    choice("General", "MMMaximize", "Maximizar durante o movimento", "", "1",
           ("0", "Desativado"),
           ("1", "Clicando com o outro botão enquanto arrasta"),
           ("2", "Um clique simples restaura a janela"),
           ("3", "As duas coisas")),
    number("General", "AeroHoffset", "Onde as janelas encaixadas se encontram, na horizontal",
           "Em % da largura do monitor. 33 deixa a da esquerda com um terço.", 50, 0, 100),
    number("General", "AeroVoffset", "Onde as janelas encaixadas se encontram, na vertical",
           "Em % da altura do monitor.", 50, 0, 100),
    switch("General", "InactiveScroll", "Rolar a janela sob o mouse sem dar foco",
           "Só para o Windows 8 ou anterior. Não use no Windows 10 ou 11."),
    switch("General", "MDI", "Agir nas janelas internas de um programa (MDI)", "", "1"),
    number("General", "CenterFraction", "Tamanho da região do meio ao redimensionar",
           "Em % da janela.", 24, 0, 100),
    number("General", "SidesFraction", "Tamanho das regiões dos lados ao redimensionar",
           "Em % da janela.", 24, 0, 100),
    number("General", "MoveTrans", "Transparência da janela enquanto é movida",
           "De 1 (quase invisível) a 254. 0 ou 255 desliga.", 255, 0, 255),
)  # fmt: skip

ALTERNATE = (
    keys("Input", "ModKey", "Tecla da segunda ação", "Com ela pressionada, cada botão faz a "
         "ação desta lista. " + HEX, "", *KEY_PRESETS),
    *mouse("B"),
)

TITLEBAR = (
    choice("Input", "TTBActions", "Ações ao clicar na barra de título", "", "0",
           ("0", "Desativado"),
           ("1", "Sem segurar a tecla"),
           ("2", "Segurando a tecla"),
           ("3", "Dos dois jeitos")),
    *mouse("T"),
    number("Advanced", "BLCapButtons", "Botões que não agem sobre minimizar, maximizar e fechar",
           "Soma: esquerdo 1, direito 2, meio 4, lateral 4 = 8, lateral 5 = 16. 0 nenhum, "
           "-1 todos.", 3, -1, 4194303),
    number("Advanced", "BLUpperBorder", "Botões que não agem na borda de cima da janela",
           "A mesma soma da opção anterior.", 3, -1, 4194303),
)
TITLEBAR_ALTERNATE = mouse("TB")

def _during() -> tuple[Option, ...]:
    """Chaves `...M` (já movendo) e `...R` (já redimensionando), lado a lado por botão."""
    made = []
    for moving, resizing in zip(mouse("M"), mouse("R"), strict=True):
        made.append(_retitle(moving, f"{moving.title}, enquanto move"))
        made.append(_retitle(resizing, f"{resizing.title}, enquanto redimensiona"))
    return tuple(made)


def _retitle(opt: Option, title: str) -> Option:
    return Option(
        opt.section, opt.key, title, opt.hint, opt.kind, opt.default, opt.choices, opt.low, opt.high
    )


WHILE_MOVING = (
    *_during(),
    *(
        Option("Input", key, title, hint, CHOICE, "Nothing", ACTIONS)
        for key, title, hint in (
            ("GrabWithAlt", "Ao só apertar a tecla, sem clicar",
             "Para touchpads: a ação começa sem precisar de botão."),
            ("GrabWithAltB", "Ao só apertar a tecla, com a da segunda ação", ""),
            ("MoveUp", "Ao soltar o botão de mover sem ter arrastado",
             "Vale no clique longo, ou com o clique atravessando ligado."),
            ("MoveUpB", "Soltar o de mover, com a tecla da segunda ação", ""),
            ("MoveUpT", "Soltar o de mover, na barra de título", ""),
            ("ResizeUp", "Ao soltar o botão de redimensionar sem ter arrastado", ""),
            ("ResizeUpB", "Soltar o de redimensionar, com a tecla da segunda ação", ""),
            ("ResizeUpT", "Soltar o de redimensionar, na barra de título", ""),
        )
    ),
)  # fmt: skip

WHEEL_SPLIT = (
    Option("Input", "ScrollUp", "Roda para cima", "Nada: vale a ação da roda.", CHOICE,
           "Nothing", WHEEL_ACTIONS),
    Option("Input", "HScroll", "Roda horizontal", "", CHOICE, "Nothing", WHEEL_ACTIONS),
    Option("Input", "HScrollUp", "Roda horizontal para a esquerda", "", CHOICE, "Nothing",
           WHEEL_ACTIONS),
)  # fmt: skip

KEYBOARD = (
    keys("Input", "Shiftkeys", "Tecla que gruda e inverte ações", HEX, "A0 A1", *KEY_PRESETS),
    text("Input", "Killkeys", "Teclas que cancelam o AltSnap", "Padrão: Tab (09) e Delete (2E). "
         "As letras de A a Z já cancelam sempre. " + HEX, "09 2E"),
    text("Input", "EndSendKey", "Tecla enviada ao terminar um movimento", "Evita abrir o menu da "
         "janela ou o Iniciar. FF é o recomendado; 00 não envia nada.", "FF"),
    text("Input", "Hotclicks", "Botões do mouse que ativam sem tecla", "Meio 04, lateral 4 = 05, "
         "lateral 5 = 06. Não use o esquerdo nem o direito. " + HEX),
    text("Input", "XXButtons", "Teclas que valem como botões extras do mouse", "Para mouses cujo "
         "driver manda teclas (F13 a F24). Viram os botões 6 em diante. " + HEX),
    switch("Input", "KeyCombo", "Exigir duas teclas ao mesmo tempo",
           "Precisa de pelo menos duas teclas em Tecla para segurar."),
    switch("Input", "LongClickMove", "Mover com um clique longo, sem tecla"),
    number("Advanced", "LongClickMoveDelay", "Tempo do clique longo", "Em milissegundos. 0 usa o "
           "tempo do duplo clique do Windows.", 0, 0, 10000),
    choice("Input", "ScrollLockState", "Desativar conforme o Scroll Lock", "", "0",
           ("0", "Não"),
           ("1", "Desativa com o Scroll Lock apagado"),
           ("3", "Desativa com o Scroll Lock aceso")),
    text("Input", "HScrollKey", "Tecla que vira a rolagem em horizontal",
         "Só vale com a rolagem de janela sem foco. " + HEX, "10"),
    text("Input", "MenuAccelMap", "Teclas de atalho da lista de janelas",
         "0 a 9 vão de 30 a 39; A a Z, de 41 a 5A. " + HEX),
    switch("Input", "UniKeyHoldMenu", "Menu de caracteres especiais ao segurar uma tecla"),
    number("Advanced", "MaxKeysNum", "Máximo de teclas apertadas para o clique valer",
           "0 é sem limite.", 0, 0, 255),
)  # fmt: skip

_SHORTCUT = "Código da tecla (decimal) + 256 Alt + 512 Ctrl + 1024 Shift + 2048 Win. 0 desliga."
SHORTCUTS = (
    switch("KBShortcuts", "UsePtWindow", "Atalhos agem na janela sob o mouse",
           "Desligado, agem na janela em uso."),
    number("KBShortcuts", "Menu", "Atalho do menu de ações", _SHORTCUT, 0, 0, 4095),
    number("KBShortcuts", "Lower", "Atalho de mandar para trás", _SHORTCUT, 0, 0, 4095),
    number("KBShortcuts", "Kill", "Atalho de encerrar o programa à força", _SHORTCUT, 0, 0, 4095),
)

SNAPPING = (
    choice("Advanced", "DragThreshold", "Exigir um pequeno arrasto antes de começar", "", "1",
           ("0", "Nunca"),
           ("1", "Só em janelas maximizadas ou encaixadas"),
           ("2", "Sempre ao mover"),
           ("3", "Também ao redimensionar")),
    number("Advanced", "DragOutThresholdPx", "Tamanho desse arrasto", "Em pixels.", 20, 0, 1000),
    number("Advanced", "SnapThreshold", "Distância em que a janela gruda", "Em pixels.", 20, 0,
           1000),
    number("Advanced", "AeroThreshold", "Distância da borda em que o encaixe começa",
           "Em pixels.", 5, 0, 1000),
    number("Advanced", "SnapGap", "Espaço entre duas janelas grudadas",
           "Em pixels; negativo sobrepõe.", 0, -128, 127),
    number("Advanced", "AeroMaxSpeed", "Velocidade acima da qual não encaixa", "Em pixels por "
           "intervalo. Baixe se a janela encaixa ao passar rápido entre monitores.", 65535, 0,
           65535),
    number("Advanced", "AeroSpeedTau", "Intervalo dessa medida de velocidade",
           "Em milissegundos.", 64, 1, 65535),
    switch("Advanced", "ShiftSnaps", "Shift gruda uma janela na outra", "", "1"),
    switch("Advanced", "AutoRemaximize", "Maximizar de novo ao mudar de monitor"),
    number("Advanced", "MinAlpha", "Transparência mínima da ação Transparência",
           "De 1 a 255.", 32, 1, 255),
    number("Advanced", "AlphaDelta", "Passo da ação Transparência", "", 64, -128, 127),
    number("Advanced", "AlphaDeltaShift", "Passo da Transparência com Shift", "", 8, -128, 127),
    number("Advanced", "ZoomFrac", "Passo da ação Aumentar e diminuir",
           "A janela muda de 1/N do tamanho: quanto maior, mais fino.", 16, 2, 255),
    number("Advanced", "ZoomFracShift", "Passo de Aumentar e diminuir com Shift", "", 64, 2, 255),
)  # fmt: skip

BEHAVIOR = (
    switch("Advanced", "ResizeAll", "Redimensionar também janelas sem borda", "", "1"),
    switch("Advanced", "FullScreen", "Agir em janelas em tela cheia"),
    switch("Advanced", "BLMaximized", "Ignorar janelas maximizadas",
           "Desligado, a janela maximizada é restaurada ao arrastar."),
    switch("Advanced", "PiercingClick", "O clique sem arrasto vai para o programa",
           "Ligado, as ações de duplo clique deixam de funcionar."),
    switch("Advanced", "AblockHotclick", "Nunca repassar o clique dos botões que ativam",
           "Desligado, o clique vai para o programa quando nenhuma ação foi feita."),
    switch("Advanced", "DragSendsAltCtrl", "Enviar Alt e Ctrl ao começar a arrastar",
           "Ajuda a fechar um menu que estava aberto."),
    choice("Advanced", "IgnoreMinMaxInfo", "Limites de tamanho que a janela pede", "", "0",
           ("0", "Respeitar"),
           ("1", "Ignorar o tamanho mínimo"),
           ("2", "Ignorar o tamanho máximo"),
           ("3", "Ignorar os dois")),
    switch("Advanced", "NotifyWinEvent", "Avisar o Windows do início e do fim do movimento",
           "Útil para outros programas de acessibilidade.", "1"),
    switch("Advanced", "MultipleInstances", "Permitir mais de um AltSnap aberto"),
    switch("Advanced", "AlwaysElevate", "Abrir sempre como administrador",
           "Necessário para agir em janelas de programas abertos como administrador."),
)

LOOK = (
    switch("Advanced", "TopmostIndicator", "Marca nas janelas sempre no topo", "", "1"),
    text("Input", "PinColor", "Cor e letra dessa marca",
         "RR GG BB em hexadecimal, mais o código da letra (54 é T).", "FF FF 00 54"),
    text("Input", "FrameColor", "Cor do contorno ao arrastar sem mostrar a janela",
         "RR GG BB em hexadecimal.", "80 00 88"),
    choice("Advanced", "UseCursor", "Cursor durante as ações", "", "1",
           ("1", "Todos os cursores do AltSnap"),
           ("2", "Sem a mão ao mover"),
           ("4", "Setas em cruz ao mover"),
           ("3", "Sempre o cursor normal"),
           ("0", "Não mexer no cursor")),
    number("Advanced", "MenuZoom", "Tamanho da lista de janelas", "Em %.", 100, 10, 1000),
    number("Advanced", "MaxMenuWidth", "Largura máxima da lista de janelas",
           "Em caracteres; 0 é sem limite.", 80, 0, 255),
    switch("Advanced", "NumberMenuItems", "Números em vez de letras na lista de janelas"),
    switch("Advanced", "MenuShowEmptyLabelWin", "Listar janelas sem título"),
    switch("Advanced", "MenuShowOffscreenWin", "Listar janelas fora da tela"),
    number("Advanced", "ACMenuItems", "Itens do menu de ações", "Soma: 1 sempre no topo, 2 sem "
           "borda, 4 e 8 centralizar, 16 enrolar, 32 para trás, 64 maximizar na vertical, 128 "
           "minimizar as outras, 256 encaixar, 1024 maximizar, 2048 minimizar, 4096 fechar, "
           "16384 encerrar à força, 65536 travar, 262144 clique original, 524288 nada. -1 mostra "
           "todos.", -1, -1, 1048575),
)  # fmt: skip

ZONES = (
    choice("Zones", "UseZones", "Zonas de encaixe", "Layouts próprios, no lugar das metades e "
           "cantos.", "0",
           ("0", "Desativado"),
           ("1", "Layout, segurando Shift"),
           ("9", "Layout, sem Shift (Shift desliga)"),
           ("5", "Layout, estendendo sem Ctrl"),
           ("13", "Layout, sem Shift e estendendo sem Ctrl"),
           ("3", "Grade, segurando Shift"),
           ("7", "Grade, estendendo sem Ctrl"),
           ("11", "Grade, sem Shift"),
           ("15", "Grade, sem Shift e estendendo sem Ctrl")),
    choice("Zones", "ZSnapMode", "Zona escolhida ao soltar", "", "1",
           ("0", "A que está sob o cursor"),
           ("1", "A de centro mais próximo do cursor")),
    number("Zones", "InterZone", "Faixa entre zonas que une as duas",
           "Em pixels. 0 não deixa ocupar mais de uma zona.", 32, -128, 127),
    switch("Zones", "ShowZonesPrevw", "Mostrar o layout ao arrastar", "", "1"),
    number("Zones", "ZonesPrevwOpacity", "Opacidade dessa prévia", "De 0 a 255.", 128, 0, 255),
    number("Zones", "ShowZonesOnChange", "Tempo de exibição ao trocar de layout",
           "Em décimos de segundo; 0 não mostra.", 12, 0, 255),
    text("Zones", "ZonesPrevwBGCol", "Cor de fundo da prévia", "RR GG BB em hexadecimal.",
         "FF FF FF"),
    text("Zones", "ZonesPrevwBDCol", "Cor da borda da prévia", "RR GG BB em hexadecimal.",
         "00 00 00"),
    number("Zones", "MaxLayouts", "Quantos layouts existem", "Até 10.", 4, 0, 10),
    number("Zones", "LayoutNumber", "Layout em uso", "Começa em 0.", 0, 0, 9),
    number("Zones", "GridNx", "Grade do layout 0: colunas", "", 3, 1, 64),
    number("Zones", "GridNy", "Grade do layout 0: linhas", "", 2, 1, 64),
    number("Zones", "GridNx1", "Grade do layout 1: colunas", "", 4, 1, 64),
    number("Zones", "GridNy1", "Grade do layout 1: linhas", "", 3, 1, 64),
    number("Zones", "GridNx2", "Grade do layout 2: colunas", "", 2, 1, 64),
    number("Zones", "GridNy2", "Grade do layout 2: linhas", "", 2, 1, 64),
    choice("Zones", "FancyZone", "Conviver com o FancyZones", "", "0",
           ("0", "Desativado"),
           ("1", "Restaurar janelas encaixadas pelo FancyZones"),
           ("2", "O mesmo, sem reajustar a escala da janela")),
    *(
        text("Zones", f"Zone{n}", f"Zona {n}", "ESQUERDA,CIMA,DIREITA,BAIXO, em pixels e "
             "terminando em vírgula. O jeito fácil é salvar pela janela do AltSnap.")
        for n in range(5)
    ),
)  # fmt: skip

_LIST = "Separados por vírgula, sem espaço depois dela. Formato: programa.exe ou título|classe."
EXCEPTIONS = (
    text("Blacklist", "Processes", "Programas em que o AltSnap não age", _LIST,
         "StartMenuExperienceHost.exe,SearchApp.exe,mstsc.exe,msrdc.exe,osk.exe,Virtual PC.exe,"
         "LeagueClient.exe,LeagueClientUx.exe,LeagueClientUxRender.exe"),
    text("Blacklist", "Windows", "Janelas em que o AltSnap não age", _LIST,
         "Program Manager|Progman,*|MultitaskingViewFrame,Volume Control|Tray Volume,"
         "*|TaskSwitcherWnd,*|TaskSwitcherOverlayWnd,|WorkerW,|Shell_TrayWnd,|BaseBar,|#32768,"
         "*|XamlExplorerHostIslandWindow,|MozillaDropShadowWindowClass,"
         "*|VistaSwitcher_SwitcherWnd,|TaskListThumbnailWnd,|NotifyIconOverflowWindow,"
         "*|Windows.UI.Core.CoreWindow,|NativeHWNDHost,*|Xaml_WindowedPopupClass,"
         "|Shell_SecondaryTrayWnd,"
         "*|SimpleWindowSwitcher_{BEA057BB-66C7-4758-A610-FAE6013E9F98},yui.exe:Yui|YuiWnd"),
    text("Blacklist", "Scroll", "Janelas que ignoram as ações da roda", _LIST),
    text("Blacklist", "IScroll", "Janelas sem a rolagem sem foco", _LIST,
         "*|ApplicationFrameWindow"),
    text("Blacklist", "MDIs", "Janelas em que não entra nas janelas internas", _LIST,
         "*|PPTFrameClass,*|MMCMainFrame,*|classFoxitReader"),
    text("Blacklist", "Pause", "Programas que nunca são pausados nem encerrados", _LIST,
         "taskmgr.exe,explorer.exe,dwm.exe,Virtual PC.exe,AltSnap.exe"),
    text("Blacklist", "Snaplist", "Janelas sem título em que as outras grudam",
         "*|* vale para todas as janelas sem borda. " + _LIST,
         "*|BaseWindow_RootWnd,*|SkinWnd,*|ChatSkinWnd,*|SpotifyMainWindow,*|USurface_*,"
         "*|Winamp*,*|M4W_MainWindow,*|SunAwtDialog"),
    text("Blacklist", "MMBLower", "Janelas sem ação na barra de título", _LIST,
         "*|CASCADIA_HOSTING_WINDOW_CLASS,*|MozillaDialogClass"),
    text("Blacklist", "AResize", "Janelas sempre redimensionáveis",
         "Só vale com Redimensionar também janelas sem borda desligado. " + _LIST,
         "*|SunAwtDialog"),
    text("Blacklist", "NResize", "Janelas nunca redimensionáveis",
         "Só vale com Redimensionar também janelas sem borda desligado. " + _LIST),
    text("Blacklist", "SSizeMove", "Janelas que não recebem o aviso de início e fim",
         "Mantenha o padrão, a não ser que saiba o que está fazendo. " + _LIST, "*|iTunes"),
    text("Blacklist", "NCHittest", "Janelas em que a barra de título é perguntada à janela mãe",
         "Padrão: os apps da Microsoft Store. " + _LIST, "*|ApplicationFrameWindow"),
    text("Blacklist", "Bottommost", "Janelas que ficam atrás das mandadas para trás", _LIST,
         "*|RainmeterMeterWindow"),
)  # fmt: skip

PERFORMANCE = (
    choice("Performance", "FullWin", "Mostrar a janela enquanto arrasta", "", "2",
           ("2", "Como estiver no Windows"),
           ("1", "Sempre"),
           ("0", "Nunca, só o contorno")),
    number("Performance", "TransWinOpacity", "Opacidade do contorno", "De 1 a 255; 0 é sem "
           "transparência.", 0, 0, 255),
    choice("Performance", "RezTimer", "Ritmo de atualização ao mover", "", "2",
           ("2", "Automático"),
           ("1", "A cada evento do mouse (melhor em 60 Hz)"),
           ("3", "Junto com os passos em pixels abaixo"),
           ("4", "Automático: 1 em 60 Hz, 3 nos outros"),
           ("0", "Só os passos em pixels abaixo")),
    number("Performance", "RefreshRate", "Intervalo mínimo entre duas atualizações",
           "Em milissegundos; 0 é o mais ágil.", 0, 0, 255),
    number("Performance", "MoveRate", "Pixels de espera antes de mover", "1 é imediato; de 1 a 5 "
           "é o recomendado.", 2, 1, 255),
    number("Performance", "ResizeRate", "Pixels de espera antes de redimensionar", "", 4, 1, 255),
    number("Performance", "PinRate", "Intervalo de atualização da marca de sempre no topo",
           "Em milissegundos.", 32, 1, 255),
)  # fmt: skip

# título do grupo, explicação, opções
GROUPS: tuple[tuple[str, str, tuple[Option, ...]], ...] = (
    ("Mais sobre o encaixe e o movimento", "", GENERAL),
    ("Roda para cima e roda horizontal", "", WHEEL_SPLIT),
    ("Segunda ação de cada botão", "Com uma segunda tecla pressionada.", ALTERNATE),
    ("Ações na barra de título", "", TITLEBAR),
    ("Segunda ação na barra de título", "Com a tecla da segunda ação.", TITLEBAR_ALTERNATE),
    ("Durante um movimento", "Outro botão apertado com a janela já em movimento.", WHILE_MOVING),
    ("Teclas", "", KEYBOARD),
    ("Atalhos de teclado", "", SHORTCUTS),
    ("Distâncias e passos", "", SNAPPING),
    ("Comportamento", "", BEHAVIOR),
    ("Aparência e menus", "", LOOK),
    ("Zonas", "", ZONES),
    ("Exceções", "Programas e janelas tratados de outro jeito.", EXCEPTIONS),
    ("Desempenho", "", PERFORMANCE),
)

OPTIONS: tuple[Option, ...] = (*MAIN, *(opt for _, _, group in GROUPS for opt in group))
