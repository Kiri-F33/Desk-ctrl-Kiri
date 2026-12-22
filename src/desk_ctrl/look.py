"""As cores do Desk-ctrl num lugar só: painel, aviso de brilho, Configurações e ícone.

Tudo em cinza neutro, para acompanhar a barra transparente. Cor, só com significado: verde e
vermelho nas baterias e as cores das luzes do gabinete.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Look:
    page: str  # fundo da janela ou do painel
    block: str  # quadro em cima dele
    border: str
    text: str
    secondary: str
    button: str
    hover: str
    groove: str  # trilho vazio
    active: str  # botão escolhido
    edge: str  # contorno dele
    accent: str  # trilho cheio, bolinha, chave ligada
    on_accent: str  # texto por cima do accent
    veil: tuple[int, int, int]  # sobre o vidro, botões e trilhos são um véu desta cor
    low: str
    charge: str


DARK = Look(
    page="#1C1C1F", block="#27272B", border="#34343A", text="#F2F2F4", secondary="#A1A1AA",
    button="#34343A", hover="#404047", groove="#46464D", active="#4A4A53", edge="#8E8E98",
    accent="#E4E4E7", on_accent="#18181B", veil=(255, 255, 255), low="#F87171", charge="#4ADE80",
)  # fmt: skip
LIGHT = Look(
    page="#F0F0F3", block="#FFFFFF", border="#DCDCE0", text="#18181B", secondary="#52525B",
    button="#E6E6EB", hover="#DADAE0", groove="#D4D4D8", active="#D8D8E0", edge="#71717A",
    accent="#3F3F46", on_accent="#F6F6F8", veil=(0, 0, 0), low="#C42B1C", charge="#15803D",
)  # fmt: skip


def look(dark: bool) -> Look:
    return DARK if dark else LIGHT
