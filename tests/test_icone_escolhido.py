"""Ícone escolhido por dispositivo: config, Configurações, widget da barra e painel."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication, QComboBox  # noqa: E402

from desk_ctrl.battery import ICON_KINDS, Device  # noqa: E402
from desk_ctrl.config import Config, from_dict, load_config, save_config  # noqa: E402
from desk_ctrl.device_view import GLYPHS, glyph_for
from desk_ctrl.monitor import DeviceStatus  # noqa: E402
from desk_ctrl.taskbar_widget import build_items  # noqa: E402
from desk_ctrl.tray_hub import apply_aliases  # noqa: E402

NOW = datetime(2026, 12, 5, 10, 0)
ALAXE = Device("bt:alaxe", "Alaxe", 80)  # sem tipo do Windows: o nome faz virar "headset"
MOUSE = Device("hid:a", "Attack Shark X11", 72, via="2.4 GHz", kind="mouse")


def st(device: Device, asleep: bool = False) -> DeviceStatus:
    return DeviceStatus(device, NOW, asleep)


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


# --- config ---


def test_config_novo_nao_tem_icones():
    assert Config().icons == {}


def test_icones_invalidos_viram_automatico():
    raw = {
        "icons": {
            "a": "speaker",
            "b": "banana",  # tipo desconhecido
            "c": 5,  # tipo errado
            "d": "",  # vazio = Automático
            "e": None,
            "f": "headset",  # só o automático usa; não é uma escolha
            3: "mouse",  # chave que não é texto (JSON não deixa, mas o dict pode vir de fora)
            "": "mouse",
            "g": "headphones",
        }
    }
    assert from_dict(raw).icons == {"a": "speaker", "g": "headphones"}


@pytest.mark.parametrize("value", [None, [], "speaker", 3, [["a", "speaker"]]])
def test_icones_que_nao_sao_dicionario_viram_vazio(value):
    assert from_dict({"icons": value}).icons == {}


def test_icones_vao_e_voltam_sem_perda(tmp_path: Path):
    path = tmp_path / "config.json"
    cfg = Config(icons={f"id{i}": kind for i, kind in enumerate(ICON_KINDS)})
    save_config(cfg, path)
    assert load_config(path).icons == cfg.icons
    assert json.loads(path.read_text(encoding="utf-8"))["icons"] == cfg.icons


def test_gravar_descarta_icone_invalido_do_objeto(tmp_path: Path):
    path = tmp_path / "config.json"
    save_config(Config(icons={"a": "speaker", "b": "banana"}), path)
    assert json.loads(path.read_text(encoding="utf-8"))["icons"] == {"a": "speaker"}


# --- glifos ---


def test_caixa_de_som_fone_e_headset_tem_glifo_proprio():
    assert GLYPHS["speaker"] == ""  # Speakers
    assert GLYPHS["headphones"] == ""  # Headphone
    assert GLYPHS["headset_mic"] == ""  # Headset
    assert len({GLYPHS[k] for k in ("speaker", "headphones", "headset_mic")}) == 3


def test_todo_tipo_escolhivel_tem_glifo():
    assert set(ICON_KINDS) <= set(GLYPHS)


def test_automatico_mantem_o_glifo_de_hoje():
    # Sem escolha: o Alaxe continua com o glifo do tipo "headset" adivinhado pelo nome.
    assert glyph_for(ALAXE) == GLYPHS["headset"]
    assert GLYPHS["headset"] == ""


# --- ponto único de exibição ---


def test_icone_escolhido_troca_so_o_tipo():
    shown = apply_aliases([st(ALAXE)], {}, {"bt:alaxe": "speaker"})[0].device
    assert shown.kind == "speaker" and shown.name == "Alaxe" and shown.id == ALAXE.id
    assert glyph_for(shown) == GLYPHS["speaker"]


def test_icone_com_apelido_e_sem_apelido():
    both = apply_aliases(
        [st(ALAXE), st(MOUSE)], {"bt:alaxe": "Caixa da sala"}, {"bt:alaxe": "speaker"}
    )
    assert (both[0].device.name, both[0].device.kind) == ("Caixa da sala", "speaker")
    assert (both[1].device.name, both[1].device.kind) == (MOUSE.name, "mouse")


def test_sem_escolha_nada_muda():
    original = [st(ALAXE), st(MOUSE)]
    assert apply_aliases(original, {}, {}) == original
    assert apply_aliases(original, {}) == original  # chamada antiga, sem o terceiro argumento


def test_escolha_vale_para_dormindo_e_nao_mexe_na_lista_original():
    original = [st(ALAXE, asleep=True)]
    shown = apply_aliases(original, {}, {"bt:alaxe": "phone"})
    assert shown[0].asleep and shown[0].device.kind == "phone"
    assert original[0].device.kind == ""


# --- widget da barra e cartões ---


def test_widget_da_barra_desenha_o_icone_escolhido():
    shown = apply_aliases([st(ALAXE)], {}, {"bt:alaxe": "speaker"})
    assert build_items(shown, 20, False)[0].glyph == GLYPHS["speaker"]
    assert build_items([st(ALAXE)], 20, False)[0].glyph == GLYPHS["headset"]


class Mutable:
    def __init__(self, **kw) -> None:
        self.cfg = Config(**kw)

    def __call__(self) -> Config:
        return self.cfg


# --- Configurações ---

LABELS = [
    "Automático",
    "Mouse",
    "Teclado",
    "Fone de ouvido",
    "Headset",
    "Caixa de som",
    "Controle",
    "Celular",
    "Outro",
]


BOTH = (st(ALAXE), st(MOUSE))


def combo_kinds(combo: QComboBox) -> list[str]:
    return [combo.itemData(i) for i in range(1, combo.count())]
