"""As animações que o usuário pode escolher para cada bloco da interface (só dados, sem Qt)."""

from __future__ import annotations

from dataclasses import dataclass

NONE = "none"


@dataclass(frozen=True)
class Block:
    section: str
    title: str
    hint: str
    choices: tuple[tuple[str, str], ...]  # a primeira é a padrão; "Nenhuma" entra no fim


_PANEL, _BAR, _SETTINGS = "Painel", "Barra de tarefas e aviso", "Configurações e botões"

BLOCKS: dict[str, Block] = {
    "panel": Block(
        _PANEL, "Abrir e fechar o painel", "",
        (("slide", "Deslizar"), ("fade", "Surgir"), ("cascade", "Cascata")),
    ),
    "batteries": Block(
        _PANEL, "Aparelhos", "Ao abrir o painel e quando um aparelho é ligado.",
        (("up", "Subir"), ("side", "Entrar de lado"), ("pop", "Saltar"), ("fade", "Surgir")),
    ),
    "charging": Block(
        _PANEL, "Carregando", "No aparelho que está na tomada.",
        (("sweep", "Faixa de luz"), ("breathe", "Respirar"), ("stripes", "Listras")),
    ),
    "monitors": Block(
        _PANEL, "Vincular monitores", "A troca entre um quadro por monitor e um quadro só.",
        (("merge", "Juntar"), ("side", "Deslizar"), ("up", "Subir"), ("fade", "Surgir")),
    ),
    "knobs": Block(
        _PANEL, "Bolinha dos controles",
        "Cresce com o mouse em cima e segue o arrasto com um atraso pequeno.",
        (("soft", "Suave"), ("grow", "Só crescer")),
    ),
    "sliders": Block(
        _PANEL, "Controles de brilho", "Quando o valor muda sem você arrastar.",
        (("glide", "Deslizar"), ("spring", "Elástica"), ("fill", "Encher ao abrir")),
    ),
    "lights": Block(
        _PANEL, "Cor do gabinete", "Quando a cor muda sem você arrastar.",
        (("glide", "Deslizar"), ("pulse", "Pulsar")),
    ),
    "theme": Block(
        _PANEL, "Trocar o tema", "",
        (("circle", "Círculo"), ("fade", "Surgir")),
    ),
    "widget": Block(
        _BAR, "Aparelhos na barra", "Quando um aparelho entra ou a bateria muda.",
        (("fade", "Surgir"), ("roll", "Rolar"), ("morph", "Transformar")),
    ),
    "overlay": Block(
        _BAR, "Aviso com o valor do brilho", "",
        (("up", "Subir"), ("fade", "Surgir")),
    ),
    "pages": Block(
        _SETTINGS, "Trocar de página", "",
        (("up", "Subir"), ("side", "Deslizar"), ("fade", "Surgir")),
    ),
    "groups": Block(
        _SETTINGS, "Grupos que abrem e fecham", "",
        (("unfold", "Desenrolar"), ("fade", "Surgir")),
    ),
    "switches": Block(
        _SETTINGS, "Chaves", "Aqui e nas barras de opções do painel.",
        (("glide", "Deslizar"), ("spring", "Elástica")),
    ),
    "buttons": Block(
        _SETTINGS, "Clique nos botões", "Aqui, no painel e nos aparelhos.",
        (("press", "Afundar"), ("ripple", "Onda"), ("pop", "Saltar")),
    ),
}  # fmt: skip


def choices_for(block: str) -> tuple[tuple[str, str], ...]:
    (first, label), *rest = BLOCKS[block].choices
    return ((first, f"{label} (padrão)"), *rest, (NONE, "Nenhuma"))


def default_for(block: str) -> str:
    return BLOCKS[block].choices[0][0]


def clean_motions(value: object) -> dict[str, str]:
    """Só blocos e animações que existem, e só o que difere do padrão."""
    if not isinstance(value, dict):
        return {}
    return {
        block: style
        for block, style in value.items()
        if block in BLOCKS
        and isinstance(style, str)
        and style in dict(choices_for(block))
        and style != default_for(block)
    }
