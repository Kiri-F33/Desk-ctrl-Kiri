"""Prova na tela real: o vidro do painel Moderno deixa o fundo aparecer e o texto continua legível.

Roda `tools/prova_tela_vidro.py` num subprocesso com a plataforma Qt do Windows: janelas próprias,
no topo e sem ativar, por uns segundos, na metade direita da tela (sem mouse, teclado nem a barra
real). As medidas vêm da captura da tela, pixel a pixel. Só é pulado fora do Windows; se a tela
não puder ser capturada (ex.: bloqueada), falha com a mensagem do motivo.

Com a regra antiga (tinta de 84% sobre listras, tinta da cor do fundo sobre o liso escuro, blur
como bloco quase preto) estes testes falham: croma do vidro 17 (blur: 1) e diferença de 3 níveis
sobre o liso.

O que a captura NÃO separa: no Windows 11 a borda de 1 px que se vê é a do DWM, no mesmo pixel
que a do painel (com e sem o acabamento a diferença da borda fica igual). Por isso a borda não é
conferida aqui: a do painel é provada fora da tela, em
`tests/test_flyout_material.py::test_vidro_tem_brilho_no_topo_e_borda` (tema escuro e claro). O
brilho do topo, sim, é medido (`brilho`), e a prova com o acabamento desligado mostra que a medida
o pega.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "prova_tela_vidro.py"

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="vidro do DWM só no Windows")

MIN_CHROMA = 40  # croma (maior canal menos o menor), percentil 90, na margem e entre cartões
MIN_GLASS_LIFT = 10  # níveis de luminância entre o vidro e o fundo liso
MIN_GLOSS = 8  # níveis entre a margem logo abaixo do topo (com brilho) e a de baixo, no escuro
MIN_LIGHT_GLASS = 185  # luminância do vidro claro sobre papel de parede escuro (não cinza médio)


def _run(tmp_path: Path, fundo: str, tema: str, material: str = "acrylic", *extra: str) -> dict:
    png = tmp_path / f"vidro-{tema}-{fundo}-{material}.png"
    temp = tmp_path / "temp"  # a pasta temporária da ferramenta tem de ser apagada no fim
    temp.mkdir()
    env = {**os.environ, "QT_QPA_PLATFORM": "windows", "TEMP": str(temp), "TMP": str(temp)}
    env["PYTHONIOENCODING"] = "utf-8"  # sem isto, o JSON de erro ("não") quebrava a leitura
    result = subprocess.run(
        [sys.executable, str(TOOL), str(png), "--fundo", fundo, "--tema", tema]
        + ["--material", material, *extra],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=60,
    )
    lines = [line for line in result.stdout.splitlines() if line.startswith("{")]
    assert lines, f"sem medida (código {result.returncode}): {result.stderr[-2000:]}"
    data = json.loads(lines[-1])
    assert "erro" not in data, f"tela não capturada: {data['erro']} ({result.stderr[-500:]})"
    assert result.returncode == 0, result.stderr[-2000:]
    assert list(temp.glob("batteryhub-prova-vidro-*")) == []  # nada fica em %TEMP%
    data["png"] = str(png)
    return data


def _assert_legible(data: dict) -> None:
    contrast = data["contraste"]
    for name in ("nome", "percentual", "aba"):  # texto principal
        assert contrast[name]["razao"] >= 4.5, (name, contrast[name], data["png"])
    assert contrast["detalhe"]["razao"] >= 3.0, (contrast["detalhe"], data["png"])


@pytest.mark.parametrize(
    ("tema", "material"), [("escuro", "acrylic"), ("escuro", "blur"), ("claro", "acrylic")]
)
def test_listras_coloridas_aparecem_atraves_do_vidro(tmp_path, tema, material):
    data = _run(tmp_path, "listras", tema, material)
    assert data["croma_vidro"] >= MIN_CHROMA, data
    assert data["croma_vao"] >= MIN_CHROMA, data  # entre os dois cartões
    _assert_legible(data)


@pytest.mark.parametrize("tema", ["escuro", "claro"])
def test_vidro_se_destaca_sobre_fundo_liso_escuro(tmp_path, tema):
    data = _run(tmp_path, "liso", tema)
    lift = data["luma_vidro"] - data["luma_fundo"]
    assert lift >= MIN_GLASS_LIFT, data  # mais claro que o papel de parede, nos dois temas
    if tema == "escuro":
        assert data["brilho"] >= MIN_GLOSS, data  # brilho do topo visível
    else:  # o vidro claro fica claro, como os menus claros do Windows 11, não cinza médio
        assert data["luma_vidro"] >= MIN_LIGHT_GLASS, data
    _assert_legible(data)


def test_vidro_claro_sobre_papel_de_parede_preto_nao_fica_cinza(tmp_path):
    """Preto puro (100% de blocos preto exato) era tratado como DRM: tinta de 50%, vidro cinza.

    Com a captura toda preta medida como preto (incerta: a superfície fica no pior caso), a
    tinta clara encorpa como sobre o papel de parede escuro. Uma captura preta por falha também
    reprova aqui: o vidro dela não fica claro.
    """
    data = _run(tmp_path, "preto", "claro")
    assert data["medido"] == [[0, 0, 0], [16, 16, 16]], data
    assert data["luma_vidro"] >= MIN_LIGHT_GLASS, data
    _assert_legible(data)


def test_medida_do_brilho_reprova_o_painel_sem_acabamento(tmp_path):
    """Sem o acabamento pintado pelo painel (brilho e borda), a medida do brilho cai a zero."""
    data = _run(tmp_path, "liso", "escuro", "acrylic", "--sem-acabamento")
    assert data["brilho"] < MIN_GLOSS, data


# Aviso de erro: o vermelho é texto normal de 13 px (4,5:1). Medido pelo fundo da caixa que a
# tela mostra contra a cor do tema (o texto fino não sai com a cor cheia na captura). Sem a
# superfície própria do aviso: 4,04 (claro, blur) e 3,58 (escuro, acrílico) sobre as listras.
NOTICE_CASES = [("claro", "blur"), ("escuro", "acrylic")]


@pytest.mark.parametrize(("tema", "material"), NOTICE_CASES)
def test_aviso_de_erro_legivel_sobre_o_vidro(tmp_path, tema, material):
    data = _run(tmp_path, "listras", tema, material, "--erro")
    assert data["contraste"]["aviso_cor"]["razao"] >= 4.5, data["contraste"]["aviso_cor"]
    _assert_legible(data)  # os cartões continuam legíveis com o aviso por cima


@pytest.mark.parametrize(("tema", "material"), NOTICE_CASES)
def test_medida_do_aviso_reprova_sem_a_superficie_do_aviso(tmp_path, tema, material):
    data = _run(tmp_path, "listras", tema, material, "--erro", "--sem-superficie-do-aviso")
    assert data["contraste"]["aviso_cor"]["razao"] < 4.5, data["contraste"]["aviso_cor"]


# Fundo que clareia depois de medido: o painel mede o papel de parede escuro e abre; só então o
# fundo vira cinza médio. Sem a folga (fundo de reserva), na tela: detalhe 2,51 e aba 3,33
# (acrílico); 2,43 e 3,24 (blur). Com ela: 3,86 e 5,18; 3,94 e 5,37.
@pytest.mark.parametrize("material", ["acrylic", "blur"])
def test_fundo_que_clareia_depois_de_medido_continua_legivel(tmp_path, material):
    data = _run(tmp_path, "liso", "escuro", material, "--clarear")
    assert max(data["medido"][1]) <= 64, data  # mediu o papel de parede escuro
    assert data["luma_fundo"] >= 120, data  # e o fundo clareou com o painel aberto
    _assert_legible(data)


def test_medida_reprova_sem_a_folga_do_fundo_que_clareia(tmp_path):
    data = _run(tmp_path, "liso", "escuro", "acrylic", "--clarear", "--sem-folga")
    assert data["contraste"]["detalhe"]["razao"] < 3.0, data["contraste"]


# Pastilha do seletor de período, dentro do cartão do Histórico (luminância mediana). Com a regra
# antiga, na tela: 2,2 níveis no escuro (a pastilha some) e 10,0 no claro.
MIN_PILL_GAP = 12


@pytest.mark.parametrize("tema", ["escuro", "claro"])
def test_pastilha_de_periodo_se_ve_no_cartao_do_historico(tmp_path, tema):
    data = _run(tmp_path, "liso", tema, "acrylic", "--historico")
    assert abs(data["historico"]["diferenca"]) >= MIN_PILL_GAP, data


def test_medida_da_pastilha_reprova_a_regra_antiga(tmp_path):
    data = _run(tmp_path, "liso", "escuro", "acrylic", "--historico", "--pastilha-antiga")
    assert abs(data["historico"]["diferenca"]) < MIN_PILL_GAP, data


@pytest.mark.parametrize("fundo", ["liso", "listras"])
def test_captura_preta_tenta_de_novo(tmp_path, fundo):
    """Uma captura toda preta (já aconteceu uma vez) não reprova: a ferramenta captura de novo.

    Nas listras também: o preto é uma das cores delas, e a captura preta passava como "fundo de
    teste na tela" e saía com medidas zeradas, sem nova tentativa nem erro.
    """
    data = _run(tmp_path, fundo, "escuro", "acrylic", "--simular-captura-preta", "1")
    assert data["capturas"] == 2, data
    if fundo == "liso":
        assert data["luma_vidro"] - data["luma_fundo"] >= MIN_GLASS_LIFT, data
    else:
        assert data["croma_vidro"] >= MIN_CHROMA, data


def _tool():
    import importlib.util

    spec = importlib.util.spec_from_file_location("prova_tela_vidro", TOOL)
    assert spec is not None and spec.loader is not None
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    return tool


def test_anel_todo_preto_nao_e_o_fundo_de_listras():
    """Sem janela: a conferência do fundo de teste recusa um anel todo preto nas listras."""
    tool = _tool()
    black = [(0, 0, 0)] * 1000
    assert (tool.backdrop_problem(black, "listras") or "").startswith(tool.BACKDROP_MISSING)
    assert (tool.backdrop_problem(black, "liso") or "").startswith(tool.BACKDROP_MISSING)
    assert tool.backdrop_problem(black, "preto") is None  # o fundo preto é preto mesmo
    assert tool.backdrop_problem([], "listras") is not None
    stripes = [tool.hex_rgb(c) for c in tool.STRIPES] * 100
    assert tool.backdrop_problem(stripes, "listras") is None
    plain = [tool.hex_rgb(tool.PLAIN)] * 1000
    assert tool.backdrop_problem(plain, "liso") is None
    # Só duas cores das listras (ex.: outra janela preta e branca por cima): não é o fundo.
    two = [(0, 0, 0), (255, 255, 255)] * 500
    assert tool.backdrop_problem(two, "listras") is not None


def test_contraste_usa_o_pior_ponto_do_fundo():
    """O pior ponto é o de menor contraste com o texto, não o de maior (estava invertido)."""
    tool = _tool()
    white, dark_bg, light_bg = (255, 255, 255), (20, 20, 20), (120, 120, 120)
    measured = tool.text_contrast([white] * 10 + [dark_bg] * 90, [dark_bg, light_bg], True)
    assert measured["fundo"] == light_bg  # o fundo mais claro é o pior para texto branco
    black = (0, 0, 0)
    measured = tool.text_contrast([black] * 10 + [light_bg] * 90, [(250,) * 3, light_bg], False)
    assert measured["fundo"] == light_bg  # no tema claro, o fundo mais escuro é o pior


def test_fundo_clareado_tem_de_aparecer_na_captura():
    """Sem janela: com `--clarear`, o anel tem de mostrar o cinza; o papel escuro não passa."""
    tool = _tool()
    gray = [tool.hex_rgb(tool.CLEARED)] * 1000
    dark = [tool.hex_rgb(tool.PLAIN)] * 1000
    assert tool.backdrop_problem(gray, "liso", tool.CLEARED) is None
    assert tool.backdrop_problem(dark, "liso", tool.CLEARED) is not None  # não clareou
    assert tool.backdrop_problem(gray, "liso") is not None
