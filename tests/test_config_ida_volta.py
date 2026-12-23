from dataclasses import fields

from desk_ctrl.config import PANEL_CLASSICO, VISUAL_CLASSICO, Config, load_config, save_config


def test_config_sobrevive_a_ida_e_volta(tmp_path):
    path = tmp_path / "sub" / "config.json"
    cfg = Config(
        start_with_windows=True,
        interval_s=60,
        dualsense_battery=True,
        alert_threshold=10,
        show_asleep=False,
        visual=VISUAL_CLASSICO,
        panel_style=PANEL_CLASSICO,
        follow_translucenttb=False,
        show_history=False,
        check_updates=False,
        altsnap_enabled=True,
        aliases={"xenta:FA60@B7A27E70": "Mouse da sala"},
        icons={"xenta:FA60@B7A27E70": "mouse"},
        off_bar=["mchose_v9"],
        lite_mode=True,
        motions={"panel": "cascade", "buttons": "none"},
    )
    # todos os campos fora do padrão (menos `mode`, que só tem um valor)
    assert all(
        getattr(cfg, f.name) != getattr(Config(), f.name)
        for f in fields(Config)
        if f.name != "mode"
    )

    save_config(cfg, path)
    lida = load_config(path)

    assert lida == cfg
