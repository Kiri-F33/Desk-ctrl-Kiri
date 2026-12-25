"""Estado que o painel mostra e ações que ele pede ao serviço."""

from dataclasses import dataclass, field

from .ajazz_effects import KeyboardChoice
from .battery_common import BatteryReading

from .monitors_ddcci import MonitorInfo
from .rgb_ms_argb import COLOR_MODES, RGB_MODES


@dataclass(frozen=True)
class AppState:
    monitors: tuple[MonitorInfo, ...] = ()
    has_rgb_snapshot: bool = False
    last_rgb_label: str = ""
    status_message: str = ""
    batteries: tuple[BatteryReading, ...] = ()
    can_restore_rgb: bool = False
    rgb_mode: str = "default"
    rgb_color: tuple[int, int, int] = (0x00, 0x44, 0xFF)
    rgb_brightness: int = 0x00
    refreshing_batteries: bool = False
    applying_brightness: bool = False
    rgb_off: bool = False
    rgb_available: bool = True
    rgb_blocked: bool = False  # outro programa (o serviço da ASUS) controla as luzes
    rgb_modes: tuple = RGB_MODES  # os do controlador encontrado
    rgb_color_modes: frozenset = COLOR_MODES
    rgb_dims_every_mode: bool = True  # False: brilho só nos modos de uma cor
    finding_monitors: bool = False  # ainda na 1ª leitura: "procurando", não "nenhum"
    finding_batteries: bool = False
    features: tuple = ()  # FeatureReading dos recursos DDC/CI escolhidos
    capabilities: dict = field(default_factory=dict)  # monitor -> {código VCP: valores}
    # Quantas vezes o último brilho já foi reaplicado e quais monitores o confirmaram: (nome, brilho)
    restored: tuple = (0, frozenset())
    # Pedidos de HDR que o serviço já terminou (deu certo ou não), por monitor: o painel solta o botão
    hdr_done: dict = field(default_factory=dict)
    gpu_temp_available: bool = False  # há sensor para o modo vivo "Temp. GPU"
    cpu_temp_available: bool = False
    ambilight_zone: str = "full"  # parte da tela que o Ambilight acompanha
    applying_rgb_color: bool = False  # cor escolhida ainda a caminho das luzes
    keyboard: KeyboardChoice = KeyboardChoice()  # as luzes do teclado Ajazz
    kb_link: str = ""  # como ele está ligado: "cable", "radio" ou "" (não está)
    kb_live: tuple = ()  # modos vivos que ele pode ter: (chave, nome)
    kb_waiting: bool = False  # dormindo: a última escolha ainda não chegou nele


@dataclass(frozen=True)
class MenuAction:
    kind: str
    value: object = None
    device_name: str | None = None
