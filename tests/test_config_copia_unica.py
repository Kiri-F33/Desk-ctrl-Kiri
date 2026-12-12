from desk_ctrl.config import Config, save_config


def test_mesmo_arquivo_invalido_gera_uma_copia_so(tmp_path):
    path = tmp_path / "config.json"
    for _ in range(3):
        path.write_text("{quebrado", encoding="utf-8")
        save_config(Config(), path)
    path.write_text("{outro", encoding="utf-8")
    save_config(Config(), path)
    copias = sorted(p.name for p in tmp_path.glob("*.invalido*"))
    assert copias == ["config.json.invalido", "config.json.invalido2"]
