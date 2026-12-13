import json

from desk_ctrl.config import MODE_TASKBAR, MODE_TRAY, load_config


def test_arquivo_ausente_usa_taskbar_como_padrao(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))  # nunca toca na config real do usuário
    assert load_config().mode == MODE_TASKBAR


def test_json_sem_a_chave_mode_usa_taskbar(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"interval_s": 60}), encoding="utf-8")
    assert load_config(path).mode == MODE_TASKBAR


def test_mode_tray_antigo_volta_ao_widget(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"mode": MODE_TRAY}), encoding="utf-8")
    assert load_config(path).mode == MODE_TASKBAR


def test_mode_desconhecido_vira_taskbar(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"mode": "xyz"}), encoding="utf-8")
    assert load_config(path).mode == MODE_TASKBAR


def test_mode_de_tipo_errado_vira_taskbar(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"mode": 3}), encoding="utf-8")
    assert load_config(path).mode == MODE_TASKBAR
