from dataclasses import fields

from desk_ctrl.config import MODE_TRAY, VISUAL_CLASSICO, Config, load_config, save_config


def test_modo_tray_sobrevive_a_ida_e_volta(tmp_path):
    path = tmp_path / "sub" / "config.json"
    cfg = Config(
        start_with_windows=True,
        interval_s=60,
        alert_threshold=10,
        mode=MODE_TRAY,
        show_asleep=False,
        visual=VISUAL_CLASSICO,
        follow_translucenttb=False,
        show_history=False,
        aliases={"xenta:FA60@B7A27E70": "Mouse da sala"},
        icons={"xenta:FA60@B7A27E70": "mouse"},
    )
    # todos os campos fora do padrão, então a prova tem força
    assert all(getattr(cfg, f.name) != getattr(Config(), f.name) for f in fields(Config))

    save_config(cfg, path)
    lida = load_config(path)

    assert lida.mode == "tray"
    assert lida == cfg
