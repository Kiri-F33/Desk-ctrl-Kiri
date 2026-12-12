"""O parser rejeita o que o TranslucentTB rejeitaria (ele volta aos padrões).

O painel não segue um arquivo que a barra ignora."""

import json

import pytest

from desk_ctrl.translucenttb import parse_settings

BASE = {"maximized_window_appearance": {"enabled": True, "accent": "blur", "color": "#00000000"}}


def _with(**extra) -> str:
    return json.dumps({**BASE, **extra})


def test_arquivo_base_continua_valido():
    s = parse_settings(_with())
    assert s is not None and s.maximized.appearance.accent == "blur"


@pytest.mark.parametrize(
    "key",
    [
        "show_peek",
        "show_line",
        "enabled",
        "hide_tray",
        "disable_saving",
        "use_xaml_context_menu",
        "copy_dlls",
        "disable_explorer_crash_detection",
    ],
)
@pytest.mark.parametrize("bad", ["yes", 5, None, [], {}])
def test_booleano_com_tipo_errado_invalida(key, bad):
    assert parse_settings(_with(**{key: bad})) is None


@pytest.mark.parametrize("key", ["show_peek", "hide_tray", "disable_saving"])
def test_booleano_certo_vale(key):
    assert parse_settings(_with(**{key: True})) is not None


@pytest.mark.parametrize("bad", ["abc", True, None, [], {}])
def test_blur_radius_precisa_ser_numero(bad):
    assert parse_settings(_with(blur_radius=bad)) is None


@pytest.mark.parametrize("good", [0, 9, 9.5])
def test_blur_radius_numerico_vale(good):
    assert parse_settings(_with(blur_radius=good)) is not None


@pytest.mark.parametrize("key", ["verbosity", "language"])
def test_textos_com_tipo_errado_invalidam(key):
    assert parse_settings(_with(**{key: 3})) is None
    assert parse_settings(_with(**{key: "pt-BR"})) is not None


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
def test_nan_e_infinito_invalidam(token):
    assert parse_settings('{"blur_radius": ' + token + "}") is None


@pytest.mark.parametrize(
    "key",
    [
        "desktop_appearance",
        "visible_window_appearance",
        "maximized_window_appearance",
        "start_opened_appearance",
        "search_opened_appearance",
        "task_view_opened_appearance",
        "battery_saver_appearance",
    ],
)
def test_todas_as_aparencias_sao_validadas(key):
    assert parse_settings(_with(**{key: {"accent": "xx"}})) is None
    assert parse_settings(_with(**{key: {"color": "#12"}})) is None
    assert parse_settings(_with(**{key: 5})) is None
    assert parse_settings(_with(**{key: {"accent": "acrylic", "color": "#112233"}})) is not None


def test_comentario_de_bloco_sem_fim_invalida():
    assert parse_settings('{"show_peek": true} /* aberto') is None
    assert parse_settings('{"show_peek": true} /* fechado */') is not None
    assert parse_settings('{"a": "/* dentro de texto */"}') is not None
