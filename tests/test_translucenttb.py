"""Leitura do settings.json do TranslucentTB e estado da tela (lógica pura, sem Windows)."""

import os
from pathlib import Path

import pytest

from desk_ctrl.translucenttb import (
    Appearance,
    SettingsCache,
    WindowInfo,
    parse_color,
    parse_settings,
    read_settings,
    screen_appearance,
    settings_paths,
)

SETTINGS_REAL_ISH = """\ufeff// See https://TranslucentTB.github.io/config for more information
{
  "$schema": "https://TranslucentTB.github.io/settings.schema.json",
  "desktop_appearance": { "accent": "clear", "color": "#00000000", "show_peek": false },
  "visible_window_appearance": { "enabled": true, "accent": "clear", "color": "#00000000", },
  "maximized_window_appearance": { "enabled": true, "accent": "blur", "color": "#00000000" },
  "ignored_windows": {},
}
"""


# --- cor ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "rgba"),
    [
        ("#112233", (0x11, 0x22, 0x33, 255)),
        ("#11223344", (0x11, 0x22, 0x33, 0x44)),  # alfa por ÚLTIMO (RGBA), não ARGB
        ("#abc", (0xAA, 0xBB, 0xCC, 255)),
        ("#abcd", (0xAA, 0xBB, 0xCC, 0xDD)),
        ("  #00000000 ", (0, 0, 0, 0)),
    ],
)
def test_cor_aceita_os_quatro_formatos(text, rgba):
    assert parse_color(text) == rgba


@pytest.mark.parametrize("text", ["112233", "#12345", "#gggggg", "", "#", None, 5])
def test_cor_invalida_vira_none(text):
    assert parse_color(text) is None


# --- leitura -----------------------------------------------------------------------------


def test_le_arquivo_com_bom_comentario_e_virgula_sobrando():
    s = parse_settings(SETTINGS_REAL_ISH)
    assert s is not None
    assert s.desktop.accent == "clear"
    assert s.visible.enabled is True and s.visible.appearance.accent == "clear"
    assert s.maximized.enabled is True and s.maximized.appearance.accent == "blur"
    assert s.maximized.appearance.color == (0, 0, 0, 0)


def test_comentario_dentro_de_texto_nao_e_comentario():
    text = '{"desktop_appearance": {"accent": "clear", "color": "#112233"}, "x": "a // b /* c */"}'
    s = parse_settings(text)
    assert s is not None and s.desktop.color == (0x11, 0x22, 0x33, 255)


def test_comentario_de_bloco():
    s = parse_settings('/* oi */ {"desktop_appearance": {/* x */ "accent": "blur"}}')
    assert s is not None and s.desktop.accent == "blur"


def test_campos_ausentes_ficam_no_padrao_do_translucenttb():
    s = parse_settings("{}")
    assert s is not None
    assert (s.desktop.accent, s.desktop.color) == ("clear", (0, 0, 0, 0))
    assert s.visible.enabled is False and s.visible.appearance.accent == "clear"
    assert s.maximized.enabled is False and s.maximized.appearance.accent == "acrylic"
    assert s.ignored.window_class == s.ignored.window_title == s.ignored.process_name == ()


def test_appearance_parcial_usa_o_padrao_da_struct():
    s = parse_settings('{"maximized_window_appearance": {"enabled": true}}')
    assert s is not None
    assert s.maximized.enabled is True
    assert s.maximized.appearance == Appearance("acrylic", (0, 0, 0, 0))


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "{",
        "[]",
        "null",
        '{"desktop_appearance": {"accent": "vidro"}}',  # enum inválido: o TTB descarta tudo
        '{"desktop_appearance": {"color": "vermelho"}}',
        '{"visible_window_appearance": {"enabled": "sim"}}',
        '{"desktop_appearance": 3}',
        '{"ignored_windows": {"process_name": "a.exe"}}',
    ],
)
def test_arquivo_invalido_ou_com_tipo_errado_vira_none(text):
    assert parse_settings(text) is None


def test_chave_desconhecida_e_ignorada():
    s = parse_settings('{"coisa_nova": 1, "desktop_appearance": {"accent": "acrylic", "x": 1}}')
    assert s is not None and s.desktop.accent == "acrylic"


def test_regras_e_ignoradas_sao_lidas():
    s = parse_settings(
        """{"maximized_window_appearance": {"enabled": true, "accent": "blur",
             "rules": {"process_name": {"Code.exe": {"accent": "opaque", "color": "#202020"}},
                       "window_class": {"CabinetWClass": {"accent": "normal"}},
                       "window_title": {"Bloco": {}}}},
           "ignored_windows": {"window_class": ["Foo"], "process_name": ["x.exe"]}}"""
    )
    assert s is not None
    kinds = {(r.kind, r.key): r.appearance for r in s.maximized.rules}
    assert kinds[("process_name", "Code.exe")] == Appearance("opaque", (0x20, 0x20, 0x20, 255))
    assert kinds[("window_class", "CabinetWClass")].accent == "normal"
    assert kinds[("window_title", "Bloco")] == Appearance("normal", (0, 0, 0, 0))
    assert s.ignored.window_class == ("Foo",) and s.ignored.process_name == ("x.exe",)


def test_le_do_disco_ausente_vazio_e_invalido(tmp_path):
    assert read_settings(tmp_path / "nao_existe.json") is None
    vazio = tmp_path / "v.json"
    vazio.write_bytes(b"")
    assert read_settings(vazio) is None
    ruim = tmp_path / "r.json"
    ruim.write_bytes(b"\xff\xfe\x00 lixo")
    assert read_settings(ruim) is None
    assert read_settings(tmp_path) is None  # uma pasta no lugar do arquivo


def test_le_utf8_com_bom_do_disco(tmp_path):
    f = tmp_path / "settings.json"
    f.write_bytes(SETTINGS_REAL_ISH.encode("utf-8"))
    s = read_settings(f)
    assert s is not None and s.maximized.appearance.accent == "blur"


def test_leitura_nunca_grava(tmp_path):
    f = tmp_path / "settings.json"
    f.write_bytes(SETTINGS_REAL_ISH.encode("utf-8"))
    before = (f.read_bytes(), f.stat().st_mtime_ns)
    read_settings(f)
    assert (f.read_bytes(), f.stat().st_mtime_ns) == before
    assert [p.name for p in tmp_path.iterdir()] == ["settings.json"]


# --- onde fica o arquivo -----------------------------------------------------------------


def test_acha_o_da_store_e_o_portatil(tmp_path):
    store = (
        tmp_path / "local" / "Packages" / "28017CharlesMilette.TranslucentTB_abc123"
        / "RoamingState" / "settings.json"
    )  # fmt: skip
    store.parent.mkdir(parents=True)
    store.write_text("{}")
    portable = tmp_path / "prog" / "TranslucentTB" / "settings.json"
    portable.parent.mkdir(parents=True)
    portable.write_text("{}")
    found = settings_paths(tmp_path / "local", [tmp_path / "prog" / "TranslucentTB"])
    assert found == [store, portable]  # a da Store primeiro


def test_sem_nenhum_arquivo_nao_acha_nada(tmp_path):
    assert settings_paths(tmp_path / "local", [tmp_path / "prog"]) == []


# --- cache por mtime ---------------------------------------------------------------------


def test_cache_so_relê_quando_o_arquivo_muda(tmp_path, monkeypatch):
    f = tmp_path / "settings.json"
    f.write_text('{"desktop_appearance": {"accent": "blur"}}', encoding="utf-8")
    cache = SettingsCache(lambda: [f])
    first = cache.get()
    assert first is not None and first.desktop.accent == "blur"
    assert cache.get() is first  # mesmo objeto: não releu

    f.write_text('{"desktop_appearance": {"accent": "acrylic"}}', encoding="utf-8")
    os.utime(f, ns=(1, f.stat().st_mtime_ns + 5_000_000_000))  # mtime diferente garantido
    second = cache.get()
    assert second is not first
    assert second is not None and second.desktop.accent == "acrylic"


def test_cache_nota_mudanca_so_de_tamanho_com_mesmo_mtime(tmp_path):
    f = tmp_path / "settings.json"
    f.write_text('{"desktop_appearance": {"accent": "blur"}}', encoding="utf-8")
    stamp = f.stat().st_mtime_ns
    cache = SettingsCache(lambda: [f])
    assert cache.get().desktop.accent == "blur"
    f.write_text('{"desktop_appearance": {"accent": "acrylic"}}', encoding="utf-8")
    os.utime(f, ns=(stamp, stamp))
    assert cache.get().desktop.accent == "acrylic"


def test_cache_com_arquivo_que_some_e_volta(tmp_path):
    f = tmp_path / "settings.json"
    f.write_text("{}", encoding="utf-8")
    cache = SettingsCache(lambda: [f] if f.exists() else [])
    assert cache.get() is not None
    f.unlink()
    assert cache.get() is None
    f.write_text('{"desktop_appearance": {"accent": "blur"}}', encoding="utf-8")
    assert cache.get().desktop.accent == "blur"


def test_cache_nao_guarda_arquivo_invalido_como_bom(tmp_path):
    f = tmp_path / "settings.json"
    f.write_text("{ invalido", encoding="utf-8")
    cache = SettingsCache(lambda: [f])
    assert cache.get() is None
    f.write_text("{}", encoding="utf-8")
    os.utime(f, ns=(1, f.stat().st_mtime_ns + 7_000_000_000))
    assert cache.get() is not None


def test_cache_usa_o_primeiro_caminho_que_existe(tmp_path):
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    b.write_text('{"desktop_appearance": {"accent": "blur"}}', encoding="utf-8")
    cache = SettingsCache(lambda: [a, b])
    assert cache.get().desktop.accent == "blur"


# --- estado da tela ----------------------------------------------------------------------


def win(**kw) -> WindowInfo:
    base = dict(
        monitor=1,
        maximized=False,
        minimized=False,
        visible=True,
        cloaked=False,
        tool_window=False,
        no_activate=False,
        app_window=False,
        top_level=True,
        class_name="Cls",
        title="Titulo",
        process_name="app.exe",
        foreground=False,
    )
    base.update(kw)
    return WindowInfo(**base)


def settings(**extra):
    body = {
        "desktop_appearance": {"accent": "clear"},
        "visible_window_appearance": {"enabled": True, "accent": "blur"},
        "maximized_window_appearance": {"enabled": True, "accent": "acrylic"},
    }
    body.update(extra)
    import json

    s = parse_settings(json.dumps(body))
    assert s is not None
    return s


def test_sem_janelas_vale_a_area_de_trabalho():
    state, ap = screen_appearance(settings(), [], monitor=1)
    assert (state, ap.accent) == ("desktop", "clear")


def test_maximizada_vence_visivel():
    ws = [win(maximized=True), win()]
    assert screen_appearance(settings(), ws, 1)[0] == "maximized"


def test_janela_normal_da_estado_visivel():
    state, ap = screen_appearance(settings(), [win()], 1)
    assert (state, ap.accent) == ("visible", "blur")


def test_maximizada_em_outro_monitor_nao_conta():
    ws = [win(maximized=True, monitor=2)]
    assert screen_appearance(settings(), ws, 1)[0] == "desktop"
    assert screen_appearance(settings(), ws, 2)[0] == "maximized"


def test_janela_de_outro_monitor_nao_da_visivel():
    assert screen_appearance(settings(), [win(monitor=2)], 1)[0] == "desktop"


@pytest.mark.parametrize(
    "kw",
    [
        {"cloaked": True},  # outro desktop virtual ou UWP suspenso
        {"visible": False},
        {"tool_window": True},
        {"no_activate": True},
        {"top_level": False},
        {"class_name": "Windows.UI.Core.CoreWindow"},
        {"class_name": "Progman"},
        {"class_name": "Shell_TrayWnd"},
    ],
)
def test_janela_que_nao_e_de_usuario_nao_conta(kw):
    assert screen_appearance(settings(), [win(maximized=True, **kw)], 1)[0] == "desktop"
    assert screen_appearance(settings(), [win(**kw)], 1)[0] == "desktop"


def test_no_activate_com_app_window_conta():
    ws = [win(no_activate=True, app_window=True)]
    assert screen_appearance(settings(), ws, 1)[0] == "visible"


def test_minimizada_nao_conta_mesmo_se_marcada_maximizada():
    ws = [win(maximized=True, minimized=True)]
    assert screen_appearance(settings(), ws, 1)[0] == "desktop"
    ws = [win(minimized=True)]
    assert screen_appearance(settings(), ws, 1)[0] == "desktop"


def test_janela_ignorada_por_classe_exe_ou_titulo():
    ign = {"ignored_windows": {"window_class": ["Cls"]}}
    assert screen_appearance(settings(**ign), [win(maximized=True)], 1)[0] == "desktop"
    ign = {"ignored_windows": {"process_name": ["APP.EXE"]}}  # exe sem diferenciar maiúsculas
    assert screen_appearance(settings(**ign), [win(maximized=True)], 1)[0] == "desktop"
    ign = {"ignored_windows": {"window_title": ["tulo"]}}  # título: trecho
    assert screen_appearance(settings(**ign), [win(maximized=True)], 1)[0] == "desktop"
    ign = {"ignored_windows": {"window_class": ["cls"]}}  # classe diferencia maiúsculas
    assert screen_appearance(settings(**ign), [win(maximized=True)], 1)[0] == "maximized"


def test_estado_desligado_cai_para_o_proximo():
    s = settings(maximized_window_appearance={"enabled": False, "accent": "acrylic"})
    state, ap = screen_appearance(s, [win(maximized=True)], 1)
    assert (state, ap.accent) == ("visible", "blur")  # maximizada também é janela visível
    s = settings(
        maximized_window_appearance={"enabled": False},
        visible_window_appearance={"enabled": False},
    )
    assert screen_appearance(s, [win(maximized=True)], 1)[0] == "desktop"


def test_regra_da_janela_maximizada_mais_alta():
    rules = {"process_name": {"code.exe": {"accent": "opaque", "color": "#202020"}}}
    s = settings(maximized_window_appearance={"enabled": True, "accent": "blur", "rules": rules})
    topo = win(maximized=True, process_name="Code.exe")
    abaixo = win(maximized=True, process_name="outro.exe")
    state, ap = screen_appearance(s, [topo, abaixo], 1)
    assert (state, ap.accent) == ("maximized", "opaque")
    # a regra só olha a mais alta: com outra no topo vale o estado normal
    assert screen_appearance(s, [abaixo, topo], 1)[1].accent == "blur"


def test_regra_por_classe_e_por_titulo_e_ordem():
    rules = {
        "window_title": {"Bloco": {"accent": "opaque"}},
        "window_class": {"Cls": {"accent": "normal"}},
    }
    s = settings(maximized_window_appearance={"enabled": True, "accent": "blur", "rules": rules})
    # classe é testada antes do título
    assert screen_appearance(s, [win(maximized=True, title="Bloco de notas")], 1)[1].accent == (
        "normal"
    )
    rules = {"window_title": {"Bloco": {"accent": "opaque"}}}
    s = settings(maximized_window_appearance={"enabled": True, "accent": "blur", "rules": rules})
    assert screen_appearance(s, [win(maximized=True, title="Bloco de notas")], 1)[1].accent == (
        "opaque"
    )
    assert screen_appearance(s, [win(maximized=True, title="bloco")], 1)[1].accent == "blur"


def test_regra_do_visivel_usa_a_janela_em_primeiro_plano_sem_maximizada():
    rules = {"window_class": {"Cls": {"accent": "opaque"}}}
    s = settings(visible_window_appearance={"enabled": True, "accent": "blur", "rules": rules})
    assert screen_appearance(s, [win(foreground=True)], 1)[1].accent == "opaque"
    assert screen_appearance(s, [win(foreground=False)], 1)[1].accent == "blur"
    # com uma maximizada no monitor o estado visível não é o escolhido
    assert screen_appearance(s, [win(maximized=True, foreground=True, class_name="X")], 1)[0] == (
        "maximized"
    )


def test_regra_parcial_nao_herda_do_estado_pai():
    rules = {"window_class": {"Cls": {"accent": "blur"}}}
    s = settings(
        maximized_window_appearance={
            "enabled": True,
            "accent": "acrylic",
            "color": "#ff0000",
            "rules": rules,
        }
    )
    ap = screen_appearance(s, [win(maximized=True)], 1)[1]
    assert ap == Appearance("blur", (0, 0, 0, 0))


@pytest.mark.skipif(os.name != "nt", reason="só no Windows")
def test_enumeracao_win32_devolve_janelas_descritas():
    from desk_ctrl.screen_windows import list_windows

    ws = list_windows()
    assert isinstance(ws, list) and all(isinstance(w, WindowInfo) for w in ws)
    assert Path  # silencia import


def test_panel_material_sem_translucenttb_e_none():
    from desk_ctrl.screen_windows import panel_material

    assert panel_material(1, False, (0, 0, 0), (9, 9, 9), load=lambda: None) is None


def test_panel_material_junta_leitura_estado_e_mapa():
    from desk_ctrl.screen_windows import panel_material

    s = settings()  # visível = blur -> acrílico; maximizada = acrylic -> acrílico
    ws = [win(maximized=True)]
    m = panel_material(
        7, True, (255, 255, 255), (194, 194, 194), load=lambda: s, lister=lambda *a: ws,
        monitor_of=lambda h: 1,
    )  # fmt: skip
    assert m is not None and m.kind == "acrylic"
    m = panel_material(
        7, True, (255, 255, 255), (194, 194, 194), load=lambda: s, lister=lambda *a: ws,
        monitor_of=lambda h: 2,  # outro monitor: área de trabalho = clear -> blur
    )  # fmt: skip
    assert m is not None and m.kind == "blur"
