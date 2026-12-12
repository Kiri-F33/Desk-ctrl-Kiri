"""Prova na tela real: o widget encaixado como filho de outra janela mostra cada mudança.

Roda tools/prova_tela_widget.py num subprocesso com a plataforma Qt do Windows (os outros testes
usam a offscreen, que não tem janela em camada nem encaixe). A ferramenta mostra uma janela-pai
de teste por poucos segundos no canto superior esquerdo, encaixa nela o widget real, troca o
conteúdo e compara a captura da tela com o desenho esperado. Não toca na barra real, no mouse
nem no teclado. Só é pulado fora do Windows; tela que não pode ser capturada reprova.

Alcance: na janela de teste, a prova mostra que sem o redesenho pedido ao Windows a tela fica
presa no 1º desenho, e que com ele cada mudança aparece. Ela NÃO separa "um redesenho por
mudança" de "só o primeiro" (ver `test_limite_da_prova_um_redesenho_ja_destrava_a_janela_de_teste`);
isso é conferido fora da tela, em `tests/test_taskbar_widget_embutido.py`.
"""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "prova_tela_widget.py"
MAX_DIFF = 3.0  # diferença média por canal aceita entre a tela e o desenho esperado
MIN_CHANGE = 0.5  # diferença média mínima entre dois passos para contar como mudança
MIN_INK = 2.0  # o widget tem de ter desenho (não pode ser só a cor da janela-pai)
MIN_CONTRAST = 4.5  # o pixel mais forte do widget contra a janela-pai (texto legível)

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="só há janela em camada no Windows")


def _run(tmp_path: Path, *extra: str) -> dict:
    env = {**os.environ, "QT_QPA_PLATFORM": "windows", "APPDATA": str(tmp_path / "appdata")}
    env["PYTHONIOENCODING"] = "utf-8"  # o JSON sai com acentos (ensure_ascii=False)
    result = subprocess.run(
        [sys.executable, str(TOOL), str(tmp_path / "tela"), *extra],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=120,
        cwd=ROOT,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    data = json.loads(result.stdout.strip().splitlines()[-1])
    assert "erro" not in data, data["erro"]
    assert data["fundo_capturado"], (
        "a janela de teste não apareceu na captura: tela bloqueada ou coberta? "
        "Sem captura não há prova; desbloqueie a tela e rode de novo."
    )
    assert len(data["passos"]) == 6, data
    return data


def _defeitos(data: dict) -> list[str]:
    """Passos em que a tela não mostrou o que o widget desenhou."""
    falhas = []
    for passo in data["passos"]:
        nome = passo["passo"]
        if passo["diferenca_do_esperado"] > MAX_DIFF:
            falhas.append(f"{nome}: tela difere do desenho ({passo['diferenca_do_esperado']})")
        if passo["tinta"] < MIN_INK:
            falhas.append(f"{nome}: widget vazio na tela (tinta {passo['tinta']})")
        mudou = passo["mudou_do_anterior"]
        if mudou is not None and mudou < MIN_CHANGE:
            falhas.append(f"{nome}: a tela não mudou depois da mudança ({mudou})")
        if passo["contraste"] < MIN_CONTRAST:
            falhas.append(f"{nome}: widget ilegível sobre a janela-pai ({passo['contraste']})")
    return falhas


def test_widget_encaixado_mostra_cada_mudanca_na_tela(tmp_path: Path) -> None:
    data = _run(tmp_path)
    assert _defeitos(data) == [], json.dumps(data, ensure_ascii=False, indent=1)
    assert data["redesenhos"]["reais"] == data["redesenhos"]["pedidos"] > 1, data["redesenhos"]
    # No tema claro a janela-pai imita a barra clara: a captura mostra a leitura real (texto
    # escuro sobre fundo claro), e não texto escuro sobre o azul-escuro dos outros passos.
    claro = data["passos"][-1]
    assert claro["passo"] == "6-tema-claro"
    assert claro["luma_pai"] >= 200, claro  # medido na captura da janela-pai
    assert all(p["luma_pai"] <= 60 for p in data["passos"][:-1]), data  # nos outros, escura


def test_prova_reprova_o_widget_sem_o_redesenho(tmp_path: Path) -> None:
    """Sem o redesenho pedido ao Windows, a mesma medição acusa a tela presa no 1º desenho."""
    data = _run(tmp_path, "--sem-correcao")
    assert data["redesenhos"]["reais"] == 0, data["redesenhos"]
    falhas = _defeitos(data)
    assert any(f.startswith("2-teclado-57") for f in falhas), falhas
    # Nos passos que mudam a largura, "a tela mudou" compara a região em comum na tela: presa no
    # 1º desenho, ela não muda (antes, tamanhos diferentes davam 255 e aprovavam sozinhos).
    for nome in ("3-dois-itens", "4-moderno"):
        assert f"{nome}: a tela não mudou" in " | ".join(falhas), falhas


def test_limite_da_prova_um_redesenho_ja_destrava_a_janela_de_teste(tmp_path: Path) -> None:
    """O que esta prova NÃO mostra: que cada mudança precisa do seu próprio redesenho.

    Com só o PRIMEIRO pedido de redesenho de verdade (o do encaixe) e todos os seguintes sem
    efeito, a janela de teste já mostra cada mudança: depois do primeiro WM_PAINT, o `update()`
    do Qt chega à tela nela. A prova de tela só prova que esse primeiro redesenho falta sem a
    correção. Que toda mudança (valores, visual, tema, hover, reencaixe) peça o redesenho é
    conferido fora da tela, em `tests/test_taskbar_widget_embutido.py` (`*_pede_redesenho`).
    Se este teste reprovar, a janela de teste passou a exigir um redesenho por mudança: a prova
    principal ficou mais forte, e este texto e o README devem mudar.
    """
    data = _run(tmp_path, "--so-primeiro-redesenho")
    assert data["redesenhos"]["reais"] == 1, data["redesenhos"]
    assert data["redesenhos"]["pedidos"] > 1, data["redesenhos"]  # os outros não fizeram nada
    assert _defeitos(data) == [], json.dumps(data, ensure_ascii=False, indent=1)


def test_captura_nula_nao_passa_como_medida() -> None:
    """Captura nula (0x0) não pode valer como "fundo capturado" nem como "tela não mudou"."""
    from PySide6.QtGui import QColor, QImage

    spec = importlib.util.spec_from_file_location("prova_tela_widget", TOOL)
    assert spec is not None and spec.loader is not None
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    null = QImage()
    assert tool._mean_diff(null, tool._plain(null)) == 255.0  # antes: 0, "igual à janela-pai"
    assert tool._common_diff(null, null) == 255.0
    assert "captura nula" in (tool.capture_problem(null) or "")
    image = QImage(4, 4, QImage.Format.Format_ARGB32)
    image.fill(QColor(tool.PARENT_COLOR))
    assert tool.capture_problem(image, image) is None
    assert tool._mean_diff(image, tool._plain(image)) == 0.0
