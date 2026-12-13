import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import gc  # noqa: E402
import json  # noqa: E402
import threading  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from desk_ctrl import config  # noqa: E402
from desk_ctrl.battery import BatteryReadError, Device  # noqa: E402
from desk_ctrl.config import (  # noqa: E402
    ALIAS_MAX,
    Config,
    clean_alias,
    from_dict,
    load_config,
    reread_config,
    save_config,
)
from desk_ctrl.device_view import kind_of
from desk_ctrl.monitor import DeviceStatus  # noqa: E402
from desk_ctrl.reader_loop import ReadLoop  # noqa: E402
from desk_ctrl.tray_hub import TrayController, apply_aliases  # noqa: E402

NOW = datetime(2026, 12, 2, 14, 30)
X11 = Device("hid:a", "Attack Shark X11", 72, via="2.4 GHz", kind="mouse")
X11_2 = Device("hid:b", "Attack Shark X11 (2)", 15, via="2.4 GHz", kind="mouse")


def status(device: Device, asleep: bool = False) -> DeviceStatus:
    return DeviceStatus(device, NOW, asleep)


BOTH = [status(X11), status(X11_2)]


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


# --- config ---


def test_apelidos_tolerantes():
    raw = {
        "a": "  Mouse\n do   trabalho ",
        "b": "   ",
        "c": 5,
        "d": None,
        "e": "x" * 100,
        "": "sem id",
        7: "id errado",
        "f": "a\x00b\ud800c",
        "g": "y" * (ALIAS_MAX - 1) + " z",
    }
    assert from_dict({"aliases": raw}).aliases == {
        "a": "Mouse do trabalho",
        "e": "x" * 40,
        "f": "abc",
        "g": "y" * 39,
    }


@pytest.mark.parametrize("bad", [None, [], "texto", 3, True, [["a", "b"]]])
def test_campo_de_tipo_errado_vira_vazio_sem_perder_o_resto(bad):
    cfg = from_dict({"aliases": bad, "interval_s": 60})
    assert cfg.aliases == {} and cfg.interval_s == 60


def test_config_velho_abre_e_dict_nao_e_compartilhado(tmp_path):
    path = tmp_path / "c.json"
    path.write_text('{"interval_s": 60}', encoding="utf-8")
    cfg = load_config(path)
    assert cfg.interval_s == 60 and cfg.aliases == {}
    cfg.aliases["a"] = "x"
    assert Config().aliases == {} and from_dict({}).aliases == {}
    raw = {"a": "x"}
    copy = from_dict({"aliases": raw})
    copy.aliases["b"] = "y"
    assert raw == {"a": "x"}


def test_gravar_e_ler_preserva_tudo(tmp_path):
    path = tmp_path / "c.json"
    cfg = Config(interval_s=60, alert_threshold=33, aliases={"hid:a": "Mão", "ausente": "Outro"})
    save_config(cfg, path)
    assert load_config(path) == cfg
    assert json.loads(path.read_text(encoding="utf-8"))["aliases"]["ausente"] == "Outro"


# --- ponto único de saída ---


def test_apply_aliases_troca_so_o_nome_e_nao_mexe_na_lista_original():
    shown = apply_aliases(BOTH, {"hid:b": "Jogos"})
    assert [s.device.name for s in shown] == ["Attack Shark X11", "Jogos"]
    assert shown[1].device.id == "hid:b" and shown[1].last_seen == NOW
    assert BOTH[1].device.name == "Attack Shark X11 (2)"


@pytest.mark.parametrize("name", ["Teclado Foo", "Coisa"])
def test_apelido_nao_muda_o_simbolo_adivinhado_pelo_nome(name):
    device = Device("bt", name, 50)
    for alias in ("Mouse da sala", "Coisa"):
        shown = apply_aliases([status(device)], {"bt": alias})[0].device
        assert kind_of(shown) == kind_of(device)


# --- controller ---


class Mutable:
    def __init__(self, **kw: Any) -> None:
        self.cfg = Config(**kw)

    def __call__(self) -> Config:
        return self.cfg


def test_known_statuses_inclui_dormindo_oculto_pela_config(qapp):
    readings = [[X11, X11_2], [X11]]
    cfg = Config(show_asleep=False)
    controller = TrayController(lambda: cfg, reader=lambda: readings.pop(0))
    controller._loop._read_once()
    controller._loop._read_once()
    assert [s.device.id for s in controller._last] == ["hid:a"]
    assert [(s.device.id, s.asleep) for s in controller.known_statuses()] == [
        ("hid:a", False),
        ("hid:b", True),
    ]


def test_known_do_laco_acompanha_falha_de_leitura():
    def fail() -> list[Device]:
        raise BatteryReadError("x")

    loop = ReadLoop(lambda: Config(), lambda s: None, lambda m: None, reader=lambda: [X11])
    assert loop.known() == []
    loop._read_once()
    loop._reader = fail
    loop._read_once()
    assert [(s.device.id, s.asleep) for s in loop.known()] == [("hid:a", True)]


# --- gráfico ---


# --- janela ---


# --- revisão: histórico ---


# --- revisão: arquivo de config ---


def test_config_com_bom_abre(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"aliases": {"a": "Mão"}}', encoding="utf-8-sig")
    assert load_config(path).aliases == {"a": "Mão"}


@pytest.mark.parametrize("content", [b'{"aliases": {"a":', b"[1]", b"\xff\xfe\x00", b"[" * 100_000])
def test_config_invalido_ganha_copia_antes_de_ser_sobrescrito(tmp_path, content):
    path = tmp_path / "config.json"
    path.write_bytes(content)
    assert load_config(path) == Config()
    assert list(tmp_path.iterdir()) == [path]  # ler não cria nada
    save_config(Config(interval_s=60), path)
    assert (tmp_path / "config.json.invalido").read_bytes() == content
    assert load_config(path).interval_s == 60
    save_config(Config(interval_s=120), path)  # arquivo bom não gera cópia
    assert len(list(tmp_path.iterdir())) == 2
    path.write_bytes(b"outro ruim")
    save_config(Config(), path)
    assert (tmp_path / "config.json.invalido").read_bytes() == content  # não perde a primeira
    assert (tmp_path / "config.json.invalido2").read_bytes() == b"outro ruim"


def deny(monkeypatch: pytest.MonkeyPatch, name: str, times: int) -> None:
    """Faz `Path.<name>` dar PermissionError nas `times` primeiras chamadas."""
    real = getattr(Path, name)
    left = [times]

    def fake(self: Path, *args: Any, **kw: Any) -> Any:
        if left[0] > 0:
            left[0] -= 1
            raise PermissionError("em uso")
        return real(self, *args, **kw)

    monkeypatch.setattr(Path, name, fake)
    monkeypatch.setattr(config.time, "sleep", lambda s: None)


def test_disputa_curta_na_leitura_e_na_gravacao(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    cfg = Config(aliases={"a": "x"})
    with monkeypatch.context() as m:
        deny(m, "replace", 2)
        save_config(cfg, path)
    with monkeypatch.context() as m:
        deny(m, "read_bytes", 2)
        assert load_config(path) == cfg


def test_disputa_longa_usa_a_ultima_config_boa_e_nao_o_padrao(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    save_config(Config(aliases={"a": "x"}), path)
    assert load_config(path).aliases == {"a": "x"}
    with monkeypatch.context() as m:
        deny(m, "read_bytes", 10**6)
        first = load_config(path)
        assert first.aliases == {"a": "x"}
        first.aliases["b"] = "y"
        assert load_config(path).aliases == {"a": "x"}  # cópia, não a mesma
        with pytest.raises(PermissionError):
            reread_config(path)
        with pytest.raises(PermissionError):
            save_config(Config(), path)
    assert load_config(path).aliases == {"a": "x"}


def test_leitura_e_gravacao_ao_mesmo_tempo_nunca_cai_no_padrao(tmp_path):
    path = tmp_path / "config.json"
    save_config(Config(aliases={"a": "0"}), path)
    gc.collect()  # janelas de testes anteriores: coletadas nas threads abaixo, o Qt trava ou cai
    bad, errors, stop = [], [], threading.Event()

    def read() -> None:
        while not stop.is_set():
            if not load_config(path).aliases:
                bad.append(1)

    readers = [threading.Thread(target=read) for _ in range(3)]
    for thread in readers:
        thread.start()
    try:
        for i in range(150):
            save_config(Config(aliases={"a": str(i)}), path)
    except OSError as exc:
        errors.append(exc)
    finally:
        stop.set()
        for thread in readers:
            thread.join()
    assert not bad and not errors


# --- revisão: salvar relê o arquivo ---


# --- revisão: caracteres invisíveis ---

INVISIBLE = ["\u200b", "\u200d", "\u2060\ufeff", "\u00ad", "\u3164", "\u2800", "\ufe0f", "\u0301"]


@pytest.mark.parametrize("text", [*INVISIBLE, " \u200b \u00a0", "\u202e", "\x07"])
def test_apelido_sem_nada_visivel_e_descartado(text):
    assert clean_alias(text) == ""
    assert from_dict({"aliases": {"a": text}}).aliases == {}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Sa\u200bla\u202e", "Sala"),
        ("a \u200b b", "a b"),
        ("Ma\u0303o", "Ma\u0303o"),
        ("a\u200db", "ab"),
        ("\U0001f468\u200d\U0001f4bb Casa", "\U0001f468\u200d\U0001f4bb Casa"),
        ("\U0001f5b1\ufe0f Jogos", "\U0001f5b1\ufe0f Jogos"),
        ("x" * 38 + "\U0001f468\u200d\U0001f4bb", "x" * 38 + "\U0001f468"),
        ("\U0001f468\u200d", "\U0001f468"),
    ],
)
def test_limpeza_de_formatacao_sem_quebrar_emoji(text, expected):
    assert clean_alias(text) == expected
    assert clean_alias(expected) == expected
