"""Ícone escolhido por dispositivo: config, Configurações, widget da barra e painel."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QComboBox  # noqa: E402

from desk_ctrl.battery import ICON_KINDS, Device  # noqa: E402
from desk_ctrl.config import Config, from_dict, load_config, save_config  # noqa: E402
from desk_ctrl.flyout import GLYPHS, DeviceCard, FlyoutPanel, glyph_for, theme_colors  # noqa: E402
from desk_ctrl.history import HistoryRecorder, HistoryStore  # noqa: E402
from desk_ctrl.monitor import DeviceStatus  # noqa: E402
from desk_ctrl.settings_window import ICON_CHOICES, SettingsWindow  # noqa: E402
from desk_ctrl.taskbar_widget import build_items  # noqa: E402
from desk_ctrl.tray_hub import TrayController, apply_aliases  # noqa: E402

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


def test_cartao_do_painel_mostra_o_icone_escolhido(qapp):
    shown = apply_aliases([st(ALAXE)], {}, {"bt:alaxe": "speaker"})[0]
    card = DeviceCard()
    card.update_status(shown, 20, theme_colors(False))
    assert card.icon_label.text() == GLYPHS["speaker"]


class Mutable:
    def __init__(self, **kw) -> None:
        self.cfg = Config(**kw)

    def __call__(self) -> Config:
        return self.cfg


def test_icone_aparece_no_painel_e_no_widget_ao_salvar_e_volta_ao_automatico(qapp, tmp_path):
    conf = Mutable()
    controller = TrayController(conf, reader=lambda: [])
    store = HistoryStore(tmp_path / "h.csv")
    recorder = HistoryRecorder(store)
    panel = FlyoutPanel(history=store)
    seen = []
    controller.statuses_changed.connect(lambda s, _t: seen.append(s))
    controller.readings_changed.connect(recorder.record)
    controller.statuses_changed.connect(panel.set_statuses)
    controller._apply([st(ALAXE)])
    assert panel._cards[ALAXE.id].icon_label.text() == GLYPHS["headset"]

    conf.cfg = Config(icons={ALAXE.id: "speaker"})  # salvou nas Configurações
    controller.reapply()
    assert panel._cards[ALAXE.id].icon_label.text() == GLYPHS["speaker"]
    assert build_items(seen[-1], 20, False)[0].glyph == GLYPHS["speaker"]

    controller._apply([st(Device(ALAXE.id, ALAXE.name, 70))])  # leitura seguinte
    assert panel._cards[ALAXE.id].icon_label.text() == GLYPHS["speaker"]

    conf.cfg = Config()  # Automático de novo
    controller.reapply()
    assert panel._cards[ALAXE.id].icon_label.text() == GLYPHS["headset"]
    # O histórico guarda só nome e nível: o ícone não entra nele.
    assert {s.device_id: s.name for s in store.read()} == {ALAXE.id: "Alaxe"}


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


def _window(cfg: Config | None = None, devices=BOTH, reload=None):
    saved: list[Config] = []
    window = SettingsWindow(
        cfg or Config(), False, lambda _e: None, saved.append, devices=devices, reload=reload
    )
    return window, saved


def test_caixa_de_icone_tem_as_nove_opcoes_na_ordem(qapp):
    window, _ = _window()
    combo = window.alias_rows[ALAXE.id].icon_combo
    assert isinstance(combo, QComboBox)
    assert [combo.itemText(i) for i in range(combo.count())] == LABELS
    assert combo.itemData(0) == ""
    assert [combo.itemData(i) for i in range(1, combo.count())] == [
        "mouse",
        "keyboard",
        "headphones",
        "headset_mic",
        "speaker",
        "controller",
        "phone",
        "generic",
    ]
    assert [kind for kind, _ in ICON_CHOICES] == ["", *combo_kinds(combo)]


def combo_kinds(combo: QComboBox) -> list[str]:
    return [combo.itemData(i) for i in range(1, combo.count())]


def test_caixa_abre_no_valor_da_config_e_automatico_sem_ele(qapp):
    window, _ = _window(Config(icons={ALAXE.id: "speaker"}))
    assert window.alias_rows[ALAXE.id].icon_combo.currentData() == "speaker"
    assert window.alias_rows[MOUSE.id].icon_combo.currentData() == ""


def test_escolher_e_salvar_grava_por_id(qapp):
    window, saved = _window()
    row = window.alias_rows[ALAXE.id]
    row.icon_combo.setCurrentIndex(row.icon_combo.findData("speaker"))
    window.save_clicked()
    assert saved[0].icons == {ALAXE.id: "speaker"}


def test_nao_mexer_preserva_e_automatico_remove(qapp):
    cfg = Config(icons={ALAXE.id: "speaker", "ausente": "phone"})
    window, saved = _window(cfg)
    window.save_clicked()
    assert saved[0].icons == {ALAXE.id: "speaker", "ausente": "phone"}  # dispositivo fora da lista
    window, saved = _window(cfg)
    combo = window.alias_rows[ALAXE.id].icon_combo
    combo.setCurrentIndex(combo.findData(""))
    window.save_clicked()
    assert saved[0].icons == {"ausente": "phone"}


def test_icone_igual_ao_do_arquivo_nao_derruba_mudanca_de_fora(qapp):
    # A janela abriu sem escolha; enquanto isso o arquivo ganhou um ícone para outro aparelho.
    on_disk = Config(icons={MOUSE.id: "controller"})
    window, saved = _window(Config(), reload=lambda: on_disk)
    row = window.alias_rows[ALAXE.id]
    row.icon_combo.setCurrentIndex(row.icon_combo.findData("speaker"))
    window.save_clicked()
    assert saved[0].icons == {MOUSE.id: "controller", ALAXE.id: "speaker"}


def test_aparelho_novo_com_a_janela_aberta_ganha_a_caixa(qapp):
    window, _ = _window(devices=(st(MOUSE),))
    window.show()
    try:
        window.set_devices([st(MOUSE), st(ALAXE)])
        combo = window.alias_rows[ALAXE.id].icon_combo
        assert combo.count() == len(LABELS) and combo.currentData() == ""
        assert combo.accessibleName() == "Ícone de Alaxe"
    finally:
        window.close()


def test_janela_nao_fica_cortada(qapp):
    window, _ = _window()
    window.show()
    try:
        qapp.processEvents()
        assert window.width() >= window.minimumSizeHint().width()
        for row in window.alias_rows.values():
            assert row.width() >= row.minimumSizeHint().width()
            assert row.icon_combo.width() >= row.icon_combo.minimumSizeHint().width()
            right = row.icon_combo.mapTo(window, row.icon_combo.rect().topRight()).x()
            assert right <= window.width()
    finally:
        window.close()


def test_tab_passa_pela_caixa_e_enter_e_esc_continuam(qapp):
    window, saved = _window(devices=(st(ALAXE),))
    window.show()
    try:
        qapp.processEvents()
        row = window.alias_rows[ALAXE.id]
        order, widget = [], window.follow_check
        for _ in range(60):  # a cadeia dá a volta; só conta quem recebe Tab
            widget = widget.nextInFocusChain()
            if widget.focusPolicy() & Qt.FocusPolicy.TabFocus and widget.isVisible():
                order.append(widget)
            if widget is window.cancel_button:
                break
        assert order == [row.edit, row.icon_combo, window.save_button, window.cancel_button]
        row.edit.setFocus()
        QTest.keyClick(row.edit, Qt.Key.Key_Return)
        assert len(saved) == 1  # Enter no apelido salva
    finally:
        window.close()
    window, saved = _window(devices=(st(ALAXE),))
    window.show()
    qapp.processEvents()
    QTest.keyClick(window, Qt.Key.Key_Escape)
    assert not window.isVisible() and saved == []
