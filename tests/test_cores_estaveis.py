import json
import os
import zlib
from datetime import datetime, timedelta
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from desk_ctrl.flyout import theme_colors  # noqa: E402
from desk_ctrl.history import Sample  # noqa: E402
from desk_ctrl.history_chart import (  # noqa: E402
    PALETTE,
    ColorStore,
    HistoryView,
    build_series,
)

NOW = datetime(2026, 11, 29, 20, 30)


@pytest.fixture(scope="module")
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def pref(device_id: str) -> int:
    return zlib.crc32(device_id.encode("utf-8")) % len(PALETTE)


def same_pref(count: int) -> list[str]:
    """IDs distintos com a mesma cor preferida, em ordem alfabética."""
    ids = sorted(f"dev{i}" for i in range(400) if pref(f"dev{i}") == pref("dev0"))
    return ids[:count]


def hexes(colors: dict[str, QColor]) -> dict[str, str]:
    return {k: v.name() for k, v in colors.items()}


def sample(device_id: str) -> Sample:
    return Sample(NOW - timedelta(minutes=5), device_id, device_id.upper(), 50)


def test_c1_disputa_primeiro_fica_com_preferida_segundo_com_proxima(tmp_path: Path):
    a, b = same_pref(2)
    store = ColorStore(tmp_path / "cores.json")
    colors = hexes(store.colors_for([b, a]))
    assert colors[a] == PALETTE[pref(a)]
    assert colors[b] == PALETTE[(pref(a) + 1) % len(PALETTE)]


def test_c1_segundo_mantem_cor_quando_primeiro_sai(tmp_path: Path):
    a, b, c = same_pref(3)
    store = ColorStore(tmp_path / "cores.json")
    before = hexes(store.colors_for([a, b]))
    after = hexes(store.colors_for([b]))
    assert after[b] == before[b] != PALETTE[pref(b)]
    # a cor do ausente fica reservada: um novo com a mesma preferida não a toma
    assert hexes(store.colors_for([b, c]))[c] not in (before[a], before[b])


def test_c2_sobrevive_a_reinicio_com_outra_ordem(tmp_path: Path):
    path = tmp_path / "cores.json"
    a, b = same_pref(2)
    first = hexes(ColorStore(path).colors_for([a, b, "zzz", "mmm"]))
    second = hexes(ColorStore(path).colors_for(["mmm", b, "zzz"]))
    assert second == {k: first[k] for k in second}
    assert json.loads(path.read_text(encoding="utf-8")) == first


def test_c3_json_invalido_comeca_vazio(tmp_path: Path):
    path = tmp_path / "cores.json"
    path.write_text("{ nao e json", encoding="utf-8")
    colors = ColorStore(path).colors_for(["a", "b"])
    assert set(colors) == {"a", "b"}
    assert json.loads(path.read_text(encoding="utf-8")).keys() == {"a", "b"}


@pytest.mark.parametrize("content", [bytes([0xFF, 0xFE, 0x00]), b"[" * 100_000])
def test_c3_bytes_invalidos_ou_aninhado_demais(tmp_path: Path, content: bytes):
    path = tmp_path / "cores.json"
    path.write_bytes(content)
    colors = hexes(ColorStore(path).colors_for(["a", "b"]))
    assert set(colors) == {"a", "b"}
    assert json.loads(path.read_text(encoding="utf-8")) == colors


def test_c3_json_que_nao_e_objeto(tmp_path: Path):
    path = tmp_path / "cores.json"
    path.write_text("[1, 2]", encoding="utf-8")
    assert set(ColorStore(path).colors_for(["a"])) == {"a"}


def test_c3_valor_fora_da_paleta_ou_nao_string_vira_novo(tmp_path: Path):
    path = tmp_path / "cores.json"
    path.write_text(
        json.dumps({"a": "#000000", "b": 5, "c": ["#3b82f6"], "d": None}), encoding="utf-8"
    )
    colors = hexes(ColorStore(path).colors_for(["a", "b", "c", "d"]))
    assert set(colors) == {"a", "b", "c", "d"}
    assert all(v in PALETTE for v in colors.values())


def test_cor_gravada_em_maiuscula_e_valida(tmp_path: Path):
    path = tmp_path / "cores.json"
    path.write_text(json.dumps({"a": PALETTE[2].upper()}), encoding="utf-8")
    assert hexes(ColorStore(path).colors_for(["a"]))["a"] == PALETTE[2]


def test_c3_oserror_na_gravacao_nao_levanta(tmp_path: Path, monkeypatch):
    def boom(self: Path, *args: object, **kwargs: object) -> None:
        raise OSError("disco cheio")

    monkeypatch.setattr(Path, "write_text", boom)
    monkeypatch.setattr(Path, "replace", boom)
    store = ColorStore(tmp_path / "cores.json")
    colors = store.colors_for(["a", "b"])
    assert set(colors) == {"a", "b"}
    assert hexes(store.colors_for(["a", "b"])) == hexes(colors)


def test_c3_oserror_na_leitura_nao_levanta(tmp_path: Path, monkeypatch):
    path = tmp_path / "cores.json"
    path.write_text("{}", encoding="utf-8")

    def boom(self: Path, *args: object, **kwargs: object) -> None:
        raise OSError("sem acesso")

    monkeypatch.setattr(Path, "read_text", boom)
    assert set(ColorStore(path).colors_for(["a"])) == {"a"}


def test_arquivo_preso_ao_abrir_nao_e_trocado_pelas_cores_da_memoria(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    path = tmp_path / "cores.json"
    path.write_text(json.dumps({"a": PALETTE[3], "b": PALETTE[5]}), encoding="utf-8")
    before = path.read_bytes()

    def locked(self: Path, *args: object, **kwargs: object) -> str:
        raise PermissionError("preso por outro programa")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_text", locked)
        store = ColorStore(path)
    assert set(store.colors_for(["a", "novo"])) == {"a", "novo"}
    assert path.read_bytes() == before
    assert hexes(ColorStore(path).colors_for(["a", "b"])) == {"a": PALETTE[3], "b": PALETTE[5]}


def test_id_repetido_na_lista_gera_uma_cor_sem_duplicar(tmp_path: Path):
    path = tmp_path / "cores.json"
    colors = ColorStore(path).colors_for(["a", "a", "b", "a"])
    assert set(colors) == {"a", "b"}
    raw = path.read_text(encoding="utf-8")
    assert raw.count('"a"') == 1
    assert len(json.loads(raw)) == 2


def test_lista_vazia_nao_grava(tmp_path: Path):
    path = tmp_path / "cores.json"
    assert ColorStore(path).colors_for([]) == {}
    assert not path.exists()


def test_so_grava_quando_ha_id_novo(tmp_path: Path):
    path = tmp_path / "cores.json"
    store = ColorStore(path)
    store.colors_for(["a"])
    path.unlink()
    store.colors_for(["a"])
    assert not path.exists()
    store.colors_for(["a", "b"])
    assert path.exists()


def test_sem_cor_livre_usa_a_preferida_se_a_lista_atual_nao_a_usa(tmp_path: Path):
    path = tmp_path / "cores.json"
    old = [f"old{i}" for i in range(len(PALETTE))]
    path.write_text(json.dumps(dict(zip(old, PALETTE, strict=True))), encoding="utf-8")
    colors = hexes(ColorStore(path).colors_for(["novo"]))
    assert colors["novo"] == PALETTE[pref("novo")]


def test_sem_cor_livre_evita_a_usada_pela_lista_atual(tmp_path: Path):
    path = tmp_path / "cores.json"
    new = "novo"
    owner = "dono"
    store_data = {f"old{i}": PALETTE[i] for i in range(len(PALETTE)) if i != pref(new)}
    store_data[owner] = PALETTE[pref(new)]
    path.write_text(json.dumps(store_data), encoding="utf-8")
    colors = hexes(ColorStore(path).colors_for([owner, new]))
    assert colors[owner] == PALETTE[pref(new)]
    assert colors[new] == PALETTE[(pref(new) + 1) % len(PALETTE)]


def test_mais_ids_que_cores_nao_levanta(tmp_path: Path):
    ids = [f"d{i}" for i in range(len(PALETTE) + 5)]
    assert set(ColorStore(tmp_path / "cores.json").colors_for(ids)) == set(ids)


def test_c4_build_series_usa_cores_do_arquivo(tmp_path: Path):
    path = tmp_path / "cores.json"
    path.write_text(json.dumps({"a": PALETTE[4], "b": PALETTE[6]}), encoding="utf-8")
    series = build_series(
        [sample("a"), sample("b")],
        {"a": "A", "b": "B"},
        NOW - timedelta(hours=1),
        NOW,
        ColorStore(path),
    )
    assert {s.device_id: s.color.name() for s in series} == {"a": PALETTE[4], "b": PALETTE[6]}


def test_c4_history_view_usa_color_store(app, tmp_path: Path):
    path = tmp_path / "cores.json"
    path.write_text(json.dumps({"a": PALETTE[5]}), encoding="utf-8")
    view = HistoryView(ColorStore(path))
    view.show_data([sample("a")], {"a": "A"}, NOW, theme_colors(True))
    assert view.chart._series[0].color.name() == PALETTE[5]


def test_history_view_padrao_usa_appdata_isolado(app, tmp_path: Path):
    view = HistoryView()
    view.show_data([sample("a")], {"a": "A"}, NOW, theme_colors(True))
    assert (tmp_path / "appdata" / "TrayHub" / "cores.json").exists()
