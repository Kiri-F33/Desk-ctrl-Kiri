"""Ligar o HDR não troca o brilho salvo de cada monitor pelo brilho SDR do Windows (tudo falso)."""

from datetime import datetime

import pytest
from PySide6.QtWidgets import QApplication
from test_monitores_avancado import (
    BRT,
    DOIS_HORARIOS,
    IDLE,
    Queries,
    Robot,
    Service,
    anoitece,
    wake,
)

from desk_ctrl.automation import Automation
from desk_ctrl.display_settings import DisplaySettings, MonitorPrefs
from desk_ctrl.tray import MenuAction


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def le(robot):
    robot.service.run(MenuAction("refresh_monitors"))
    robot.auto.on_state()


def liga_hdr(robot, sdr=30):
    """O monitor 2 entra no HDR e para de responder ao DDC/CI: só sobra o brilho SDR."""
    robot.service.backend.sdr["D2"] = sdr
    robot.service.backend.mute.add(2)
    le(robot)
    assert robot.service.state.monitors[1].kind == "sdr"


def volta(robot):
    robot.service.backend.mute.clear()
    le(robot)


def so_hdr(settings, known=None, clock=None):
    """Uma TV sem DDC/CI, com o HDR ligado: o brilho dela é sempre o SDR."""
    made = Service(settings)
    made.backend.mute.add(2)
    made.backend.sdr["D2"] = 60
    made.run(MenuAction("refresh_monitors"))
    auto = Automation(
        made, lambda: settings, queries=Queries(),
        clock=clock or (lambda: datetime(2026, 12, 12, 12, 0, tzinfo=BRT)),
        load_known=lambda: dict(known or {}), save_known=lambda levels: None,
    )  # fmt: skip
    auto.start()
    auto.on_state()
    return made, auto


def test_ligar_o_hdr_nao_troca_o_brilho_salvo(qapp):
    robot = Robot(DisplaySettings())
    robot.auto.on_state()
    liga_hdr(robot)
    assert robot.auto.known["id-2"] == 70 and robot.auto.known["sdr:id-2"] == 30
    volta(robot)
    assert robot.auto.known == {"id-1": 40, "id-2": 70}  # o SDR dele não fica para trás
    robot.auto.stop()
    assert robot.saved[-1] == {"id-1": 40, "id-2": 70}


def test_reaplicar_com_o_monitor_mudo_nao_mexe_no_sdr(qapp):
    robot = Robot(DisplaySettings(auto_apply=True))
    robot.auto.on_state()
    robot.service.backend.sdr["D2"] = 30
    robot.service.backend.mute.add(2)
    robot.auto.on_system_event()  # trocar o HDR faz o Windows avisar que as telas mudaram
    robot.auto._after_event()
    robot.auto.on_state()
    robot.retry(3)
    assert robot.service.backend.sdr["D2"] == 30
    robot.service.backend.vcp[2, 0x10][0] = 100  # e o monitor volta com outro brilho
    volta(robot)
    robot.retry()
    assert robot.screens() == {1: 40, 2: 70} and robot.service.backend.sdr["D2"] == 30
    assert not robot.auto._restoring


def test_mexer_no_sdr_com_o_monitor_mudo_nao_vira_o_brilho_dele(qapp):
    robot = Robot(DisplaySettings(auto_apply=True))
    robot.auto.on_state()
    liga_hdr(robot)
    robot.service.run(MenuAction("set_monitor_brightness", 55, "D2"))
    robot.auto.on_state()
    assert robot.service.backend.sdr["D2"] == 55 and robot.auto.known["sdr:id-2"] == 55
    volta(robot)
    robot.retry()
    assert robot.screens()[2] == 70 and robot.auto.known["id-2"] == 70
    robot.auto.on_system_event()
    robot.auto._after_event()
    robot.retry()
    assert robot.service.backend.sdr["D2"] == 55  # nem o SDR antigo volta depois


def test_abrir_o_app_com_o_monitor_mudo_no_hdr(qapp):
    settings = DisplaySettings(brightness_at_startup=True)
    made, auto = so_hdr(settings, known={"id-1": 12, "id-2": 33})
    auto.on_state()
    auto._try_restore()
    auto.on_state()
    assert made.backend.sdr["D2"] == 60 and auto.known["id-2"] == 33
    made.backend.mute.clear()
    auto._try_restore()
    auto.on_state()
    assert made.backend.vcp[2, 0x10][0] == 33


def test_abrir_o_app_com_o_monitor_ja_respondendo_ignora_o_sdr_guardado(qapp):
    settings = DisplaySettings(brightness_at_startup=True)
    robot = Robot(settings, known={"id-1": 12, "id-2": 33, "sdr:id-2": 5})
    robot.service.backend.sdr["D2"] = 80
    robot.retry(6)
    liga_hdr(robot, 80)
    robot.retry(6)
    assert robot.service.backend.sdr["D2"] == 80 and robot.screens()[2] == 33


def test_escurecer_parado_com_o_hdr_ligando_no_meio(qapp):
    robot = Robot(DisplaySettings(**IDLE))
    robot.auto.on_state()
    robot.queries.idle = 61
    robot.auto._watch()
    robot.auto.on_state()
    liga_hdr(robot)
    wake(robot)
    robot.retry()
    assert robot.service.backend.sdr["D2"] == 30  # não recebe o 70, que é do monitor
    volta(robot)
    robot.retry()
    assert robot.screens() == {1: 40, 2: 70} and robot.auto.known["id-2"] == 70


# ---------- quem só tem o brilho SDR não perde nada ----------


def test_tela_so_com_sdr_recebe_o_ultimo_brilho_ao_abrir(qapp):
    settings = DisplaySettings(brightness_at_startup=True)
    made, auto = so_hdr(settings, known={"id-1": 40, "sdr:id-2": 25})
    assert made.backend.sdr["D2"] == 25
    auto.on_state()
    auto._try_restore()
    auto.on_state()
    assert not auto._restoring


def test_tela_so_com_sdr_recebe_o_brilho_quando_volta(qapp):
    made, auto = so_hdr(DisplaySettings(auto_apply=True))
    auto.on_state()
    assert auto.known["sdr:id-2"] == 60
    made.backend.gone.add(2)
    made.run(MenuAction("refresh_monitors"))
    auto.on_state()
    made.backend.gone.clear()
    made.backend.sdr["D2"] = 100
    made.run(MenuAction("refresh_monitors"))
    auto.on_state()
    auto._try_restore()
    auto.on_state()
    assert made.backend.sdr["D2"] == 60 and not auto._restoring


@pytest.mark.parametrize("some", [False, True])
def test_tela_so_com_sdr_segue_o_horario(qapp, some):
    agora = [datetime(2026, 12, 12, 12, 0, tzinfo=BRT)]
    made, auto = so_hdr(DisplaySettings(**DOIS_HORARIOS), clock=lambda: agora[0])
    auto.on_state()
    assert made.backend.sdr["D2"] == 80
    if some:
        made.backend.gone.add(2)
        made.run(MenuAction("refresh_monitors"))
        auto.on_state()
    agora[0] = agora[0].replace(hour=20)
    auto.check_schedule()
    auto.on_state()
    if some:
        assert made.backend.sdr["D2"] == 80
        made.backend.gone.clear()
    auto._try_restore()
    auto.on_state()
    assert made.backend.sdr["D2"] == 20 and auto.known["sdr:id-2"] == 20
    assert not auto._restoring and "id-2" not in auto.known


def test_horario_com_o_monitor_mudo_no_hdr_vale_quando_ele_responde(qapp):
    robot = Robot(DisplaySettings(**DOIS_HORARIOS))
    robot.auto.on_state()
    liga_hdr(robot)
    anoitece(robot)
    assert robot.service.backend.sdr["D2"] == 20  # é o único brilho à mão: vale na hora
    robot.service.backend.mute.clear()
    robot.retry()
    assert robot.screens() == {1: 20, 2: 20} and robot.auto.known["id-2"] == 20
    assert not robot.auto._restoring


def test_horario_nao_insiste_no_sdr_marcado(qapp):
    marcado = {"id-2": MonitorPrefs(skip_reapply=True)}
    settings = DisplaySettings(**DOIS_HORARIOS, monitors=marcado)
    _, auto = so_hdr(settings)
    assert not {"id-2", "sdr:id-2"} & auto._restoring.keys()
