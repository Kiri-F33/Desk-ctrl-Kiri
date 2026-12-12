import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import gc  # noqa: E402
import json  # noqa: E402
import threading  # noqa: E402
from collections.abc import Callable, Sequence  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402
from unittest.mock import MagicMock  # noqa: E402

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication, QScrollArea  # noqa: E402

from desk_ctrl import config  # noqa: E402
from desk_ctrl import tray_hub as tray  # noqa: E402
from desk_ctrl.battery import BatteryReadError, Device  # noqa: E402
from desk_ctrl.config import (  # noqa: E402
    ALIAS_MAX,
    Config,
    clean_alias,
    config_path,
    from_dict,
    load_config,
    reread_config,
    save_config,
)
from desk_ctrl.flyout import FlyoutPanel, kind_of  # noqa: E402
from desk_ctrl.history import HistoryRecorder, HistoryStore, Sample  # noqa: E402
from desk_ctrl.history_chart import ColorStore, HistoryView, build_series  # noqa: E402
from desk_ctrl.monitor import DeviceStatus  # noqa: E402
from desk_ctrl.reader_loop import ReadLoop  # noqa: E402
from desk_ctrl.settings_window import SettingsOpener, SettingsWindow  # noqa: E402
from desk_ctrl.taskbar_widget import tooltip_for  # noqa: E402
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


def test_apelido_aparece_em_tudo_e_some_no_reapply(qapp, tmp_path):
    conf = Mutable(aliases={"hid:b": "Jogos"})
    controller = TrayController(conf, reader=lambda: [])
    store = HistoryStore(tmp_path / "h.csv")
    recorder = HistoryRecorder(store)
    panel = FlyoutPanel(history=store)
    seen, alerts = [], []
    controller.statuses_changed.connect(lambda s, _t: seen.append(s))
    controller.readings_changed.connect(recorder.record)
    controller.statuses_changed.connect(panel.set_statuses)
    controller.alert_raised.connect(alerts.append)
    controller._apply(BOTH)

    assert "Jogos" in controller._icons["hid:b"].toolTip()
    assert panel._cards["hid:b"].name_label.text() == "Jogos"
    assert alerts[0].text.startswith("Jogos: 15%")
    assert "Jogos: 15%" in tooltip_for(seen[-1])
    assert {s.device_id: s.name for s in store.read()} == {
        "hid:a": "Attack Shark X11",
        "hid:b": "Attack Shark X11 (2)",  # o CSV guarda o nome original
    }
    assert [s.device.name for s in controller.known_statuses()] == [X11.name, X11_2.name]

    conf.cfg = Config(aliases={"hid:b": "Jogos", "hid:a": "Jogos"})  # iguais são permitidos
    controller.reapply()
    assert [s.device.name for s in seen[-1]] == ["Jogos", "Jogos"]

    conf.cfg = Config()
    controller.reapply()
    assert [s.device.name for s in seen[-1]] == [X11.name, X11_2.name]
    assert X11_2.name in controller._icons["hid:b"].toolTip()
    assert panel._cards["hid:b"].name_label.text() == X11_2.name
    assert len(alerts) == 1 and len(store.read()) == 2  # reapply não repete aviso nem amostra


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


def test_grafico_usa_apelido_atual_tambem_de_quem_saiu_da_lista(qapp, tmp_path):
    samples = [Sample(NOW, "hid:b", X11_2.name, 40), Sample(NOW, "hid:a", X11.name, 50)]
    aliases = {"hid:b": "Jogos", "hid:a": "Sala"}
    colors = ColorStore(tmp_path / "cores.json")
    before = build_series(samples, {}, NOW, NOW, colors)
    after = build_series(samples, {}, NOW, NOW, colors, aliases)
    assert {s.device_id: s.name for s in after} == aliases
    assert [(s.device_id, s.color) for s in before] == [(s.device_id, s.color) for s in after]
    # Quem está na lista já vem com o nome exibido.
    assert build_series(samples, {"hid:a": "Da lista"}, NOW, NOW, colors, aliases)[0].name == (
        "Da lista"
    )


def test_history_view_le_os_apelidos_da_config(qapp):
    from desk_ctrl.flyout import theme_colors

    save_config(Config(aliases={"hid:b": "Jogos"}))
    view = HistoryView()
    view.show_data([Sample(NOW, "hid:b", "velho", 40)], {}, NOW, theme_colors(True))
    assert "Jogos" in view.legend.text() and "velho" not in view.legend.text()


# --- janela ---


def window_for(
    statuses: Sequence[DeviceStatus], cfg: Config | None = None
) -> tuple[SettingsWindow, list[Config]]:
    saved = []
    window = SettingsWindow(
        cfg or Config(), False, lambda _on: None, saved.append, devices=statuses
    )
    return window, saved


def test_janela_lista_nome_original_leitura_e_via(qapp):
    window, _ = window_for(
        [status(X11), status(X11_2, asleep=True)], Config(aliases={"hid:b": "Jogos"})
    )
    row_a, row_b = window.alias_rows["hid:a"], window.alias_rows["hid:b"]
    assert row_a.name_label.text() == "Attack Shark X11"
    assert row_b.name_label.text() == "Attack Shark X11 (2)"
    assert row_a.edit.text() == "" and row_b.edit.text() == "Jogos"
    assert row_a.edit.placeholderText() == "Attack Shark X11"
    assert "72%" in row_a.detail_label.text() and "2.4 GHz" in row_a.detail_label.text()
    assert "dormindo" in row_b.detail_label.text() and "15%" in row_b.detail_label.text()
    assert "dormindo" not in row_a.detail_label.text()


def test_salvar_grava_limpa_e_preserva_ausentes(qapp):
    cfg = Config(interval_s=60, aliases={"hid:b": "Jogos", "ausente": "Outro"})
    window, saved = window_for(BOTH, cfg)
    window.alias_rows["hid:a"].edit.setText("  Sala  2 ")
    window.alias_rows["hid:b"].edit.setText("   ")
    window.save_button.click()
    assert saved[0].aliases == {"hid:a": "Sala 2", "ausente": "Outro"}
    assert saved[0].interval_s == 60
    assert cfg.aliases == {"hid:b": "Jogos", "ausente": "Outro"}  # a base não muda


def test_apelido_de_40_emojis_intocado_nao_e_cortado(qapp):
    alias = "\U0001f5b1" * 40
    window, _ = window_for([status(X11)], Config(aliases={"hid:a": alias}))
    assert window.current_config().aliases == {"hid:a": alias}


def test_campo_limita_a_40(qapp):
    window, _ = window_for([status(X11)])
    window.alias_rows["hid:a"].edit.setText("x" * 90)
    assert window.alias_rows["hid:a"].edit.text() == "x" * 40  # o campo corta, não só o salvar
    assert window.current_config().aliases == {"hid:a": "x" * 40}


def test_sem_dispositivos_avisa_e_lista_chega_depois_sem_perder_texto(qapp):
    window, _ = window_for([])
    assert not window.no_devices_label.isHidden()
    window.set_devices([status(X11)])
    assert window.no_devices_label.isHidden()
    row = window.alias_rows["hid:a"]
    row.edit.setText("Digitando")
    window.set_devices([status(X11)])  # leitura seguinte, com o mesmo X11
    assert window.alias_rows["hid:a"] is row and row.edit.text() == "Digitando"
    assert window._alias_layout.count() == 1
    window.set_devices([status(X11_2)])  # X11 sumiu; a linha dele continua
    assert window.alias_rows["hid:a"].edit.text() == "Digitando"
    assert list(window.alias_rows) == ["hid:a", "hid:b"]


def test_sete_dispositivos_cabem_numa_janela_com_rolagem(qapp):
    many = [status(Device(f"id{i}", f"Dispositivo {i}", 10 * i, via="Bluetooth")) for i in range(7)]
    window, _ = window_for(many)
    window.show()
    QApplication.processEvents()
    assert window.height() <= 640
    area = window.findChild(QScrollArea)
    assert area.verticalScrollBar().maximum() > 0
    assert area.horizontalScrollBar().maximum() == 0
    assert window.save_button.geometry().bottom() < window.height()
    window.close()


def test_nomes_com_marcacao_aparecem_literais(qapp):
    from PySide6.QtCore import Qt

    window, _ = window_for([status(Device("x", "<b>oi</b>", 5))])
    assert window.alias_rows["x"].name_label.textFormat() == Qt.TextFormat.PlainText


def test_opener_passa_os_dispositivos_e_atualiza_a_janela_aberta(qapp):
    known = [status(X11)]
    opener = SettingsOpener(Config, lambda c: None, lambda: False, devices=lambda: known)
    opener.update_devices()  # sem janela: nada acontece
    window = opener.open()
    assert list(window.alias_rows) == ["hid:a"]
    known.append(status(X11_2))
    opener.update_devices()
    assert list(window.alias_rows) == ["hid:a", "hid:b"]
    window.close()


def test_app_inteiro_salvar_aparece_na_hora_e_sobrevive(qapp, tmp_path, monkeypatch):
    """`run_tray` real (sem barra nem registro): salva pela janela e confere tudo."""
    made = {}
    refreshes = []

    def controller_factory() -> TrayController:
        made["controller"] = TrayController(load_config, reader=lambda: [X11, X11_2])
        monkeypatch.setattr(made["controller"]._loop, "start", lambda: None)
        monkeypatch.setattr(made["controller"]._loop, "refresh_now", lambda: refreshes.append(1))
        return made["controller"]

    def opener_factory(*args: Any, **kw: Any) -> SettingsOpener:
        made["opener"] = SettingsOpener(*args, autostart_state=lambda: False, **kw)
        return made["opener"]

    seen = []
    store = HistoryStore(tmp_path / "h.csv")

    def scenario() -> int:
        controller, opener = made["controller"], made["opener"]
        controller.statuses_changed.connect(lambda s, _t: seen.append(s))
        controller.settings_requested.emit()
        window = opener.window
        window._apply_autostart = lambda _on: None
        controller._apply(BOTH)  # a leitura chega com a janela aberta
        window.alias_rows["hid:b"].edit.setText("Jogos")
        save_config(Config(aliases={"fora": "F"}))  # mudado por fora com a janela aberta
        refreshes.clear()
        window.save_button.click()
        assert len(refreshes) == 1  # salvar pede uma leitura nova
        assert [s.device.name for s in seen[-1]] == [X11.name, "Jogos"]
        assert load_config().aliases == {"fora": "F", "hid:b": "Jogos"}  # releu o arquivo
        controller.settings_requested.emit()
        window = opener.window
        window._apply_autostart = lambda _on: None
        row = window.alias_rows["hid:b"]
        assert row.name_label.text() == X11_2.name and row.edit.text() == "Jogos"
        row.edit.clear()
        window.save_button.click()
        assert [s.device.name for s in seen[-1]] == [X11.name, X11_2.name]
        assert [s.name for s in store.read()] == [X11.name, X11_2.name]  # sem duplicar
        return 0

    fake_app = MagicMock()
    fake_app.return_value.exec.side_effect = scenario
    monkeypatch.setattr(tray, "QApplication", fake_app)
    monkeypatch.setattr(tray, "SingleInstance", MagicMock())
    monkeypatch.setattr(tray, "TaskbarWidget", MagicMock())
    monkeypatch.setattr(tray, "TrayController", controller_factory)
    monkeypatch.setattr(tray, "SettingsOpener", opener_factory)
    monkeypatch.setattr(tray, "start_history", lambda: (store, HistoryRecorder(store)))
    assert tray.run_tray() == 0
    assert len(seen) >= 3 and config_path().exists()


def test_texto_longo_de_quem_dorme_nao_e_cortado_e_fica_legivel(qapp):
    name = "Fone de ouvido com um nome bem comprido mesmo"
    old = DeviceStatus(Device("f", name, 100), datetime(2026, 1, 1, 20, 0), asleep=True)
    others = [status(Device(f"id{i}", "D", 5)) for i in range(6)]
    window, _ = window_for([old, *others])
    window.show()
    QApplication.processEvents()
    row = window.alias_rows["f"]
    assert row.width() <= window.findChild(QScrollArea).viewport().width()
    for label in (row.name_label, row.detail_label):
        assert label.width() >= label.sizeHint().width()
        assert label.isEnabled()
    window.close()


# --- revisão: histórico ---


def test_apelido_apagado_com_mouse_fora_da_lista_volta_ao_original_no_grafico(qapp, tmp_path):
    from desk_ctrl.flyout import theme_colors

    store = HistoryStore(tmp_path / "h.csv")
    recorder = HistoryRecorder(store)
    save_config(Config(aliases={"hid:b": "Jogos"}))
    controller = TrayController(load_config, reader=lambda: [])
    controller.readings_changed.connect(recorder.record)
    controller._apply(BOTH)
    view = HistoryView()
    view.show_data(store.read(), {}, NOW, theme_colors(True))
    assert "Jogos" in view.legend.text()
    save_config(Config())
    view.show_data(store.read(), {}, NOW, theme_colors(True))
    assert "Jogos" not in view.legend.text() and X11_2.name in view.legend.text()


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


def reloading(
    fresh: Callable[[], Config | None],
    base: Config,
    statuses: Sequence[DeviceStatus] = BOTH,
) -> tuple[SettingsWindow, list[Config], list[bool]]:
    saved, autostart_calls = [], []
    window = SettingsWindow(
        base, False, autostart_calls.append, saved.append, devices=statuses, reload=fresh
    )
    return window, saved, autostart_calls


def test_salvar_aplica_so_o_que_mudou_sobre_o_arquivo_atual(qapp):
    base = Config(aliases={"hid:a": "A", "hid:b": "B", "c": "C"})
    outside = Config(aliases={"hid:a": "A", "hid:b": "por fora", "novo": "N"})
    window, saved, _ = reloading(lambda: outside, base)
    window.alias_rows["hid:a"].edit.setText("Sala")
    window.save_button.click()
    # "c" foi apagado por fora e não volta; o intocado "hid:b" fica como está no arquivo.
    assert saved[0].aliases == {"hid:a": "Sala", "hid:b": "por fora", "novo": "N"}
    assert outside.aliases["hid:a"] == "A"


def test_apagar_um_apelido_nao_mexe_nos_outros(qapp):
    base = Config(aliases={"hid:a": "A", "hid:b": "B"})
    window, saved, _ = reloading(lambda: Config(aliases={"hid:a": "X", "hid:b": "B"}), base)
    window.alias_rows["hid:b"].edit.clear()
    window.save_button.click()
    assert saved[0].aliases == {"hid:a": "X"}


def test_arquivo_sumido_ou_invalido_ao_salvar_mantem_os_apelidos_da_janela(qapp, tmp_path):
    path = tmp_path / "config.json"
    assert reread_config(path) is None
    path.write_bytes(b"{")
    assert reread_config(path) is None
    window, saved, _ = reloading(lambda: reread_config(path), Config(aliases={"c": "C"}))
    window.alias_rows["hid:a"].edit.setText("Sala")
    window.save_button.click()
    assert saved[0].aliases == {"c": "C", "hid:a": "Sala"}


def test_arquivo_ilegivel_ao_salvar_mostra_erro_sem_mudar_nada(qapp):
    def fail() -> Config:
        raise PermissionError("em uso")

    window, saved, autostart_calls = reloading(fail, Config())
    window.save_button.click()
    assert saved == [] and autostart_calls == []
    assert "em uso" in window.error_label.text()


def test_app_preserva_apelido_mudado_por_fora_com_a_janela_aberta(qapp):
    opener = SettingsOpener(
        load_config, lambda c: None, lambda: False, devices=lambda: BOTH, reload=reread_config
    )
    window = opener.open()
    window._apply_autostart = lambda _on: None
    save_config(Config(aliases={"fora": "F"}))
    window.alias_rows["hid:a"].edit.setText("Sala")
    window.save_button.click()
    assert load_config().aliases == {"fora": "F", "hid:a": "Sala"}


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
