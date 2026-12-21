"""As cores do Desk-ctrl num lugar só: painel, aviso de brilho, Configurações e ícone.

A ideia é a de uma lâmpada na mesa: fundo grafite e um âmbar que só aparece no que é luz ou está
ativo. Verde e vermelho ficam para as baterias.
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
    accent: str  # luz: trilho cheio, escolha, chave ligada
    accent_dim: str  # começo do trilho, ainda "apagado"
    on_accent: str  # texto e bolinha por cima do accent
    low: str
    charge: str


DARK = Look(
    page="#16191F", block="#1F232B", border="#2D323C", text="#F2F4F7", secondary="#A0A8B5",
    button="#292E38", hover="#353B47", groove="#363C48", accent="#FFB547", accent_dim="#8A5A1C",
    on_accent="#1C1305", low="#FF7A70", charge="#4ADE80",
)  # fmt: skip
LIGHT = Look(
    page="#EDEFF3", block="#FFFFFF", border="#D8DCE3", text="#171A20", secondary="#555D6A",
    button="#E1E5EB", hover="#D5DAE2", groove="#D3D8E0", accent="#EE930F", accent_dim="#F8D7A3",
    on_accent="#1C1305", low="#C42B1C", charge="#15803D",
)  # fmt: skip


def look(dark: bool) -> Look:
    return DARK if dark else LIGHT
