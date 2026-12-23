"""Opções do Twinkle Tray: serviço de monitores, automações, Configurações e painel (tudo falso)."""

from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QSlider

from desk_ctrl import display_settings as ds
from desk_ctrl.automation import Automation, event_minutes, neighbours, sun_times
from desk_ctrl.config import Config
from desk_ctrl.display_service import (
    DisplayManager,
    DisplayService,
    FeatureReading,
    from_hardware,
    parse_capabilities,
    to_hardware,
)
from desk_ctrl.display_settings import (
    DisplaySettings,
    Hotkey,
    MonitorPrefs,
    ScheduleItem,
)
from desk_ctrl.hub_settings import HubSettingsOpener, HubSettingsWindow
from desk_ctrl.monitors_ddcci import MonitorInfo
from desk_ctrl.soft_dim import DARKEST, SoftDimmer  # noqa: E402
from desk_ctrl.tray import AppState, MenuAction
from desk_ctrl.ui_qt import DeskCtrlFlyout
from desk_ctrl.win_events import parse_keys

BRT = timezone(timedelta(hours=-3))


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


class Backend:
    """Dois monitores; `vcp[(tela, código)] = [valor, máximo]`."""

    def __init__(self):
        self.vcp = {}
        for screen, level in ((1, 40), (2, 70)):
            self.vcp[screen, 0x10] = [level, 100]
            self.vcp[screen, 0x12] = [50, 100]
            self.vcp[screen, 0xD6] = [1, 5]
        self.sdr = {}
        self.special = {}
        self.reads = 0
        self.off = 0
        self.writes = []
        self.gone = set()  # telas que o Windows nem lista (o LG, dormindo)
        self.mute = set()  # telas que o Windows lista, mas não respondem (o Dell, dormindo)

    def displays(self):
        if 1 not in self.gone:
            yield 1, "D1", True, "LG", "id-1"
        if 2 not in self.gone:
            yield 2, "D2", False, "Dell", "id-2"

    @contextmanager
    def physical(self, handle):
        yield [SimpleNamespace(hPhysicalMonitor=handle, szPhysicalMonitorDescription="")]

    def special_levels(self, paths):
        return {p: v for p, v in self.special.items() if p in paths}

    def write_special(self, kind, path, percent):
        self.writes.append((path, percent))
        self.special[path] = kind, percent

    def read(self, handle, code=0x10):
        self.reads += 1
        if (handle, code) not in self.vcp or handle in self.mute:
            raise OSError("sem suporte")
        return 0, self.vcp[handle, code][0], 100

    def write(self, handle, raw, code=0x10):
        if handle in self.mute:
            raise OSError("sem resposta")
        self.writes.append((handle, raw))
        self.vcp[handle, code][0] = raw

    def read_vcp(self, handle, code):
        if (handle, code) not in self.vcp:
            raise OSError("sem suporte")
        return tuple(self.vcp[handle, code])

    def write_vcp(self, handle, code, value):
        self.writes.append((handle, code, value))
        self.vcp[handle, code][0] = value

    def capabilities(self, handle):
        return "(prot(monitor)vcp(10 12 60(11 0F) D6(01 05)))"

    def read_sdr(self, device):
        return self.sdr.get(device)

    def write_sdr(self, device, percent):
        self.sdr[device] = percent

    def screens_off(self):
        self.off += 1


class Rgb:
    can_restore_default = has_default_snapshot = lambda self: False


class Service:
    """Serviço que executa na hora, na própria thread do teste."""

    def __init__(self, settings):
        self.backend = Backend()
        manager = DisplayManager(lambda: settings, self.backend, retry_delay=0)
        self.real = DisplayService(
            lambda: settings, manager, Rgb(), SimpleNamespace(), sleep=lambda s: None
        )
        self.actions = []
        self.errors = []
        self.locked = False
        self.on_level_request = lambda action: None

    @property
    def state(self):
        return self.real.state

    def submit(self, action):
        self.actions.append(action)
        self.run(action)

    def run(self, action):
        self.real.on_level_request = self.on_level_request
        self.real.submit(action)
        try:
            self.real._execute(self.real._queue.get_nowait())
        except OSError as error:  # como no app: vira aviso, e o serviço continua
            self.errors.append(str(error))

    def levels(self):
        return {m.monitor_id: m.brightness for m in self.state.monitors}


def service(settings=None):
    made = Service(settings or DisplaySettings())
    made.run(MenuAction("refresh_monitors"))
    return made


class Queries:
    idle, media, full, path = 0.0, False, False, ""

    def idle_seconds(self):
        return self.idle

    def media_playing(self):
        return self.media

    def fullscreen(self):
        return self.full


class Robot:
    def __init__(self, settings, known=None, now=None):
        self.settings = settings
        self.service = service(settings)
        self.queries = Queries()
        self.now = now or datetime(2026, 12, 12, 12, 0, tzinfo=BRT)
        self.saved = []
        self.auto = Automation(
            self.service,
            lambda: self.settings,
            queries=self.queries,
            clock=lambda: self.now,
            load_known=lambda: dict(known or {}),
            save_known=self.saved.append,
        )
        self.auto.start()
        self.auto.on_state()

    def levels(self):
        return self.service.levels()

    def screens(self):
        """O brilho de verdade em cada monitor, seja o que for que o app pense."""
        return {n: self.service.backend.vcp[n, 0x10][0] for n in (1, 2)}

    def retry(self, times=1):
        for _ in range(times):
            self.auto._try_restore()
            self.auto.on_state()


# ---------- gravação ----------


def test_opcoes_vao_e_voltam_do_arquivo():
    settings = DisplaySettings(
        theme="dark",
        monitors={"id-1": MonitorPrefs(name="Mesa", min=20, max=80, features=[0x12])},
        schedule=[ScheduleItem("22:30", "", 15, {"id-1": 5})],
        hotkeys=[Hotkey("Ctrl+Alt+Up", "cycle", values=[0, 50])],
    )
    ds.save_display_settings(settings)
    assert ds.load_display_settings() == settings


def test_arquivo_estranho_vira_padrao_sem_quebrar():
    assert ds.settings_from_dict([1, 2]) == DisplaySettings()
    got = ds.settings_from_dict({
        "theme": "rosa", "idle_seconds": True, "scroll_amount": 999, "overlay": "x",
        "latitude": "perto", "schedule": [{"time": "99:99", "brightness": 400}, 7],
        "monitors": {"a": {"min": 90, "max": 10}},
        "hotkeys": [{"keys": 3, "values": ["a", -1, 5]}],
    })  # fmt: skip
    assert (got.theme, got.idle_seconds, got.scroll_amount, got.overlay) == (
        "system", 300, 25, "safe",
    )  # fmt: skip
    assert got.schedule == [ScheduleItem("08:00", "", 100)]
    assert (got.monitors["a"].min, got.monitors["a"].max) == (0, 100)
    assert got.hotkeys == [Hotkey(values=[5])]


def test_nada_muda_o_brilho_sozinho_de_fabrica():
    s = DisplaySettings()
    assert not (s.brightness_at_startup or s.idle_enabled or s.auto_apply or s.schedule)


# ---------- monitores ----------


def test_nome_ordem_e_monitor_escondido():
    s = DisplaySettings(monitors={
        "id-1": MonitorPrefs(order=1), "id-2": MonitorPrefs(name="Direita", order=0)
    })  # fmt: skip
    made = service(s)
    assert [m.friendly_name for m in made.state.monitors] == ["Direita", "LG"]
    s.monitors["id-1"].hidden = True
    made.run(MenuAction("refresh_monitors"))
    assert [m.device_name for m in made.state.monitors] == ["D2"]
    assert len(made.real.manager.detected) == 2  # as Configurações ainda o mostram
    made.run(MenuAction("set_all_brightness", 10))
    assert {w[0] for w in made.backend.writes} == {2}


def test_faixa_real_do_brilho():
    prefs = MonitorPrefs(min=20, max=80)
    assert [to_hardware(p, prefs) for p in (0, 50, 100)] == [20, 50, 80]
    assert [from_hardware(p, prefs) for p in (0, 20, 50, 80, 100)] == [0, 0, 50, 100, 100]
    made = service(DisplaySettings(monitors={"id-1": prefs}))
    made.run(MenuAction("set_monitor_brightness", 100, "D1"))
    assert made.backend.vcp[1, 0x10][0] == 80
    assert made.levels()["id-1"] == 100


def test_calibracao_vai_e_volta():
    points = [ds.CalibrationPoint(50, 20), ds.CalibrationPoint(100, 80)]
    prefs = MonitorPrefs(calibration=points)
    assert [to_hardware(p, prefs) for p in (0, 25, 50, 75, 100)] == [0, 10, 20, 50, 80]
    assert [from_hardware(p, prefs) for p in (0, 10, 20, 50, 80, 95)] == [0, 25, 50, 75, 100, 100]


def test_recursos_escolhidos_sao_lidos_e_escritos():
    s = DisplaySettings(monitors={"id-1": MonitorPrefs(features=[0x87])})
    made = service(s)
    made.run(MenuAction("refresh_features"))
    read = {(f.device_name, f.code): f.value for f in made.state.features}
    assert read["D1", 0x12] == 50 and ("D1", 0x62) not in read  # 0x62 sem suporte
    made.run(MenuAction("set_feature", (0x12, 33), "D1"))
    made.run(MenuAction("step_feature", (0x12, -40), "D1"))
    assert made.backend.vcp[1, 0x12][0] == 0
    assert next(f for f in made.state.features if f.device_name == "D1").value == 0


def test_sdr_no_controle_principal_so_com_hdr_ligado():
    made = service(DisplaySettings(monitors={"id-1": MonitorPrefs(sdr_main=True)}))
    made.run(MenuAction("set_monitor_brightness", 30, "D1"))
    assert made.backend.vcp[1, 0x10][0] == 30
    made.backend.sdr["D1"] = 60
    made.run(MenuAction("set_monitor_brightness", 25, "D1"))
    assert made.backend.sdr["D1"] == 25 and made.backend.vcp[1, 0x10][0] == 30


def test_transicao_anda_em_passos_e_chega():
    made = service()
    made.run(MenuAction("set_levels", ({"D1": 52, "D9": 1}, "normal")))
    assert [raw for handle, raw in made.backend.writes if handle == 1] == [45, 50, 52]
    assert not made.state.applying_brightness


def test_transicao_para_quando_chega_outro_pedido():
    made = service()
    later = MenuAction("set_monitor_brightness", 10, "D1")
    made.real._sleep_s = lambda s: made.real.submit(later)  # chega no meio da transição
    made.real.submit(MenuAction("set_levels", ({"D1": 100}, "very_slow")))
    for _ in range(2):
        made.real._execute(made.real._queue.get_nowait())
    assert made.backend.writes == [(1, 41), (1, 42), (1, 10)]
    assert made.levels()["id-1"] == 10


def test_pedido_vencido_nao_vai_ao_monitor():
    made = service()
    reads = made.backend.reads
    for value in (10, 20, 30):
        made.real.submit(MenuAction("set_monitor_brightness", value, "D1"))
    made.real.submit(MenuAction("set_levels", ({"D2": 5}, "instant")))
    while not made.real._queue.empty():
        made.real._execute(made.real._queue.get_nowait())
    assert made.backend.writes == [(1, 30), (2, 5)]
    assert made.levels() == {"id-1": 30, "id-2": 5} and not made.state.applying_brightness
    assert made.backend.reads == reads  # gravar não relê


def test_sdr_no_painel_vai_junto_com_os_recursos():
    made = service()
    assert all(m.sdr is None for m in made.state.monitors)
    made.backend.sdr["D1"] = 60
    made.run(MenuAction("refresh_levels"))
    assert [m.sdr for m in made.state.monitors] == [60, None]
    made.run(MenuAction("refresh_features"))
    made.run(MenuAction("set_sdr", 25, "D1"))
    assert made.backend.sdr["D1"] == 25 and made.state.monitors[0].sdr == 25
    assert any(f.code == ds.SDR_LEVEL and f.value == 25 for f in made.state.features)
    made.run(MenuAction("set_feature", (ds.SDR_LEVEL, 70), "D1"))
    assert made.state.monitors[0].sdr == 70 and made.levels()["id-1"] == 40


def test_telas_sem_ddc():
    made = service()
    del made.backend.vcp[1, 0x10], made.backend.vcp[2, 0x10]
    made.backend.special["id-1"] = "wmi", 35  # notebook
    made.backend.sdr["D2"] = 80  # só HDR
    made.run(MenuAction("refresh_monitors"))
    assert [(m.kind, m.brightness, m.sdr) for m in made.state.monitors] == [
        ("wmi", 35, None), ("sdr", 80, None),
    ]  # fmt: skip
    made.run(MenuAction("set_all_brightness", 50))
    assert made.backend.special["id-1"] == ("wmi", 50) and made.backend.sdr["D2"] == 50
    assert made.levels() == {"id-1": 50, "id-2": 50}
    made.backend.sdr.clear()
    made.backend.special["id-1"] = "wmi", 65  # tecla de brilho do teclado
    made.run(MenuAction("refresh_levels"))
    assert made.levels() == {"id-1": 65, "id-2": 100}  # sem HDR, o outro escurece por software
    assert made.state.monitors[1].kind == "soft"


def test_monitor_mudo_continua_no_painel_e_escurece_por_software():
    made = service()
    saved = made.backend.vcp.pop((2, 0x10))
    made.run(MenuAction("refresh_monitors"))
    assert [m.kind for m in made.state.monitors] == ["ddc", "soft"]
    assert made.real.manager.soft_levels == {"D2": 100}  # entra sem escurecer nada
    made.run(MenuAction("set_monitor_brightness", 30, "D2"))
    assert made.levels() == {"id-1": 40, "id-2": 30}
    made.run(MenuAction("refresh_levels"))
    assert made.real.manager.soft_levels == {"D2": 30}
    made.backend.vcp[2, 0x10] = saved  # voltou a responder: vale o brilho de verdade
    made.run(MenuAction("refresh_levels"))
    assert made.levels() == {"id-1": 40, "id-2": 70}
    assert made.real.manager.soft_levels == {}


def test_demora_para_responder_nao_apaga_o_ultimo_brilho(qapp):
    robot = Robot(DisplaySettings())
    robot.auto.on_state()
    saved = robot.service.backend.vcp.pop((2, 0x10))
    robot.service.run(MenuAction("refresh_monitors"))
    robot.auto.on_state()
    assert robot.auto.known["id-2"] == 70 and robot.auto.known["soft:id-2"] == 100
    robot.service.backend.vcp[2, 0x10] = saved


def test_pelicula_cobre_so_a_tela_escurecida(qapp):
    areas = {"D1": (0, 0, 100, 80), "D2": (100, 0, 60, 40)}
    placed = []
    dimmer = SoftDimmer(lambda: areas, lambda hwnd, area: placed.append(area))
    assert not dimmer.sync({"D2": 100}) and not dimmer.films
    assert dimmer.sync({"D1": 100, "D2": 0})
    assert list(dimmer.films) == ["D2"] and placed == [areas["D2"]]
    assert abs(dimmer.films["D2"].windowOpacity() - DARKEST) < 0.01  # nunca preto total
    assert not dimmer.sync({"D2": 50}) and len(placed) == 1
    areas["D2"] = (0, 0, 60, 40)  # a resolução ou a posição mudou
    assert dimmer.sync({"D2": 50}) and placed[-1] == areas["D2"]
    del areas["D2"]  # desligaram a tela
    dimmer.sync({"D2": 50})
    assert dimmer.films == {}


def test_modelo_que_nao_aceita_reaplicar():
    path = r"\\?\DISPLAY#DEL41D9#5&1#{x}"
    assert DisplaySettings().prefs(path).skip_reapply
    assert not DisplaySettings(monitors={path: MonitorPrefs()}).prefs(path).skip_reapply


def test_codigo_de_brilho_escolhido():
    s = DisplaySettings(monitors={"id-1": MonitorPrefs(brightness_code=0x6B)})
    made = Service(s)
    made.backend.vcp[1, 0x6B] = [20, 100]
    made.run(MenuAction("refresh_monitors"))
    assert made.levels()["id-1"] == 20
    made.run(MenuAction("set_monitor_brightness", 90, "D1"))
    assert made.backend.vcp[1, 0x6B][0] == 90 and made.backend.vcp[1, 0x10][0] == 40


def test_codigo_de_brilho_que_o_monitor_nao_aceita_volta_ao_automatico():
    made = service(DisplaySettings(monitors={"id-1": MonitorPrefs(brightness_code=0x6B)}))
    assert made.levels() == {"id-1": 40, "id-2": 70}
    assert made.state.monitors[0].kind == "ddc"
    made.run(MenuAction("set_monitor_brightness", 90, "D1"))
    assert made.backend.vcp[1, 0x10][0] == 90


def test_desligar_telas():
    made = service(DisplaySettings(power_off_value=4))
    made.run(MenuAction("screens_off", "software"))
    assert made.backend.off == 1 and not made.backend.writes
    made.run(MenuAction("screens_off", "hardware"))
    assert made.backend.writes == [(1, 0xD6, 4), (2, 0xD6, 4)] and made.backend.off == 1


def test_lista_de_recursos_do_monitor():
    assert parse_capabilities("(vcp(10 12 60(11 0F) D6))x(1)") == {
        0x10: [], 0x12: [], 0x60: [0x11, 0x0F], 0xD6: [],
    }  # fmt: skip
    assert parse_capabilities("lixo") == {}
    made = service()
    made.run(MenuAction("detect_capabilities", None, "D1"))
    assert made.state.capabilities["D1"][0x60] == [0x11, 0x0F]


def test_bloqueado_nao_mexe_nos_monitores():
    made = service()
    made.real.locked = True
    made.real.submit(MenuAction("set_all_brightness", 5))
    assert made.real._queue.empty() and not made.state.applying_brightness


# ---------- horários ----------


def test_horarios_do_sol_em_sao_paulo():
    times = sun_times(datetime(2026, 12, 21, 12, tzinfo=BRT), -23.55, -46.63)
    minutes = {k: t.hour * 60 + t.minute for k, t in times.items()}
    assert abs(minutes["sunrise"] - (5 * 60 + 17)) <= 4
    assert abs(minutes["sunset"] - (18 * 60 + 52)) <= 4
    assert minutes["dawn"] < minutes["sunrise"] < minutes["noon"] < minutes["sunset"]
    assert "sunrise" not in sun_times(datetime(2026, 12, 21, 12, tzinfo=BRT), 80, 0)
    polar = DisplaySettings(latitude=80)
    assert (
        event_minutes(ScheduleItem(sun="sunrise"), datetime(2026, 12, 21, tzinfo=BRT), polar)
        is None
    )


def test_antes_do_primeiro_horario_vale_o_ultimo_de_ontem():
    s = DisplaySettings(schedule=[ScheduleItem("08:00", "", 80), ScheduleItem("20:00", "", 20)])
    now = datetime(2026, 12, 12, 2, 0, tzinfo=BRT)
    current, following, fraction, day = neighbours(s, now)
    assert (current.brightness, following.brightness, fraction) == (20, 80, 0.5)
    assert day == now.date() - timedelta(days=1)


def test_horario_dispara_uma_vez_e_de_novo_no_dia_seguinte(qapp):
    s = DisplaySettings(schedule=[ScheduleItem("08:00", "", 80)], schedule_speed="instant")
    robot = Robot(s)
    assert robot.levels() == {"id-1": 80, "id-2": 80}  # ajustou ao abrir
    robot.service.run(MenuAction("set_all_brightness", 30))
    robot.auto.check_schedule()
    assert robot.levels()["id-1"] == 30  # a escolha manual fica
    robot.now += timedelta(days=1)
    robot.auto.check_schedule()
    assert robot.levels()["id-1"] == 80


def test_horario_por_monitor_animado_e_pausado(qapp):
    s = DisplaySettings(
        schedule=[ScheduleItem("10:00", "", 0, {"id-2": 50}), ScheduleItem("14:00", "", 100)],
        schedule_individual=True,
        schedule_animate=True,
    )
    robot = Robot(s)
    assert robot.levels() == {"id-1": 50, "id-2": 75}  # meio do caminho
    robot.auto.set_schedule_paused(True)
    robot.now += timedelta(hours=1)
    robot.auto.check_schedule()
    assert robot.levels()["id-1"] == 50
    robot.auto.set_schedule_paused(False)
    assert robot.levels()["id-1"] == 75


DOIS_HORARIOS = {
    "schedule": [ScheduleItem("08:00", "", 80), ScheduleItem("20:00", "", 20)],
    "schedule_speed": "instant",
}


def anoitece(robot):
    robot.now = robot.now.replace(hour=20)
    robot.auto.check_schedule()
    robot.auto.on_state()


@pytest.mark.parametrize("asleep", ["gone", "mute"])
def test_horario_com_o_monitor_dormindo_vale_quando_ele_acorda(qapp, asleep):
    robot = Robot(DisplaySettings(**DOIS_HORARIOS))
    robot.auto.on_state()
    getattr(robot.service.backend, asleep).add(1)
    robot.service.run(MenuAction("refresh_monitors"))
    robot.auto.on_state()
    anoitece(robot)
    robot.retry(2)
    assert robot.screens() == {1: 80, 2: 20}
    # A imagem não é escurecida por cima: o brilho de verdade ainda vai chegar.
    assert set(robot.service.real.manager.soft_levels.values()) <= {100}
    getattr(robot.service.backend, asleep).clear()
    robot.retry()
    assert robot.screens() == {1: 20, 2: 20}
    assert robot.auto.known == {**robot.auto.known, "id-1": 20, "id-2": 20}
    assert not robot.auto._restoring and not robot.auto._restore_timer.isActive()


def test_horario_por_software_continua_valendo_na_hora(qapp):
    """Uma TV sem DDC/CI não está dormindo: a película é o brilho dela."""
    made = Service(DisplaySettings(**DOIS_HORARIOS))
    made.backend.mute.add(2)
    made.run(MenuAction("refresh_monitors"))
    auto = Automation(
        made, lambda: DisplaySettings(**DOIS_HORARIOS), queries=Queries(),
        clock=lambda: datetime(2026, 12, 12, 21, 0, tzinfo=BRT),
        load_known=dict, save_known=lambda levels: None,
    )  # fmt: skip
    auto.start()
    auto.on_state()
    assert made.real.manager.soft_levels == {"D2": 20}


@pytest.mark.parametrize("reaplica", [False, True])
def test_horario_com_a_pessoa_parada_nao_deixa_ninguem_escuro(qapp, reaplica):
    """O monitor que sumiu da lista enquanto escurecido também recebe o brilho do horário."""
    robot = dimmed(**{**DOIS_HORARIOS, "auto_apply": reaplica})
    robot.service.backend.gone.add(1)
    robot.service.run(MenuAction("refresh_monitors"))
    robot.auto.on_state()
    anoitece(robot)
    assert robot.screens() == {1: 0, 2: 0}
    robot.service.backend.gone.clear()
    wake(robot)
    robot.retry()
    assert robot.screens() == {1: 20, 2: 20}


def test_horario_com_a_pessoa_parada_vira_o_ultimo_brilho(qapp):
    robot = dimmed(**DOIS_HORARIOS)
    anoitece(robot)
    wake(robot)
    robot.retry()
    assert robot.screens() == {1: 20, 2: 20}
    robot.service.backend.vcp[1, 0x10][0] = 100  # hibernou e voltou no brilho de fábrica
    robot.auto.on_system_event()
    robot.auto._after_event()
    robot.auto.on_state()
    assert robot.screens()[1] == 20


def test_horario_nao_insiste_no_monitor_que_trava(qapp):
    marcado = {"id-1": MonitorPrefs(skip_reapply=True)}
    robot = Robot(DisplaySettings(**DOIS_HORARIOS, monitors=marcado))
    robot.auto.on_state()
    anoitece(robot)
    assert robot.screens() == {1: 20, 2: 20} and "id-1" not in robot.auto._restoring


def test_horario_do_sol_sem_posicao_nao_impede_o_ultimo_brilho(qapp):
    """Sem latitude e longitude o horário não existe; ao abrir, vale o último brilho."""
    settings = DisplaySettings(brightness_at_startup=True, schedule=[ScheduleItem(sun="sunset")])
    assert Robot(settings, known={"id-1": 12}).levels()["id-1"] == 12


# ---------- inatividade e inicialização ----------


def test_escurece_parado_e_volta_ao_mexer(qapp):
    robot = Robot(DisplaySettings(idle_enabled=True, idle_seconds=60, idle_brightness=5))
    robot.queries.idle = 61
    robot.queries.media = True
    robot.auto._watch()
    assert robot.levels()["id-1"] == 40  # vídeo tocando
    robot.queries.media = False
    robot.auto._watch()
    assert robot.levels() == {"id-1": 5, "id-2": 5}
    robot.auto.on_state()
    assert robot.auto.known.get("id-1") != 5  # o escuro nunca vira "último brilho"
    robot.queries.idle = 0
    robot.auto._watch()
    assert robot.levels() == {"id-1": 40, "id-2": 70}


def test_ultimo_brilho_ao_abrir_e_gravado_depois(qapp):
    robot = Robot(DisplaySettings(brightness_at_startup=True), known={"id-1": 12, "velho": 9})
    assert robot.levels() == {"id-1": 12, "id-2": 70}
    robot.auto.on_state()
    robot.auto.stop()
    assert robot.saved == [{"id-1": 12, "id-2": 70, "velho": 9}]
    assert Robot(DisplaySettings(), known={"id-1": 12}).levels()["id-1"] == 40


def test_reaplica_ao_acordar_menos_no_monitor_marcado(qapp):
    s = DisplaySettings(auto_apply=True, monitors={"id-2": MonitorPrefs(skip_reapply=True)})
    robot = Robot(s)
    robot.auto.on_state()
    for screen in (1, 2):  # o monitor acordou com outro brilho
        robot.service.backend.vcp[screen, 0x10][0] = 100
    robot.auto.on_system_event()
    robot.auto._after_event()
    assert robot.levels() == {"id-1": 40, "id-2": 100}


IDLE = {"idle_enabled": True, "idle_seconds": 60, "idle_brightness": 0, "auto_apply": True}


def dimmed(**settings):
    robot = Robot(DisplaySettings(**{**IDLE, **settings}))
    robot.auto.on_state()
    robot.queries.idle = 61
    robot.auto._watch()
    robot.auto.on_state()
    assert robot.screens() == {1: 0, 2: 0}
    return robot


def wake(robot):
    robot.queries.idle = 0
    robot.auto._watch()
    robot.auto.on_state()


@pytest.mark.parametrize("asleep", ["gone", "mute"])
def test_monitor_que_demora_a_acordar_recebe_o_brilho_depois(qapp, asleep):
    robot = dimmed()
    getattr(robot.service.backend, asleep).add(1)
    wake(robot)  # a tela 1 ainda está apagada: recusa o pedido
    assert robot.service.errors and robot.screens() == {1: 0, 2: 70}
    assert robot.auto.known["id-1"] == 40  # o escurecido não vira a escolha da pessoa
    robot.retry(2)
    assert robot.screens()[1] == 0 and robot.auto._restore_timer.isActive()
    getattr(robot.service.backend, asleep).clear()
    robot.retry()
    assert robot.screens() == {1: 40, 2: 70} and robot.auto.known["id-1"] == 40
    assert not robot.auto._restoring and not robot.auto._restore_timer.isActive()


def test_volta_o_brilho_mesmo_depois_de_acabarem_as_tentativas(qapp):
    robot = dimmed()
    robot.service.backend.gone.add(1)
    wake(robot)
    robot.retry(6)
    assert not robot.auto._restore_timer.isActive()  # não fica procurando para sempre
    robot.service.backend.gone.clear()
    robot.service.run(MenuAction("refresh_monitors"))  # abriram o painel, por exemplo
    robot.auto.on_state()
    assert robot.auto.known["id-1"] == 40 and robot.auto._restore_timer.isActive()
    robot.retry()
    assert robot.screens() == {1: 40, 2: 70}


def test_monitor_mudo_ao_acordar_nao_e_escurecido_por_software(qapp):
    robot = Robot(DisplaySettings(**IDLE))
    robot.auto.on_state()
    robot.queries.idle = 61
    robot.auto._watch()
    robot.service.backend.mute.add(2)
    robot.auto.on_system_event()  # a tela dormiu e o app releu os monitores
    robot.auto._after_event()
    robot.auto.on_state()
    wake(robot)
    robot.retry(2)
    assert robot.service.real.manager.soft_levels == {"D2": 100}
    robot.service.backend.mute.clear()
    robot.retry()
    assert robot.screens() == {1: 40, 2: 70} and robot.service.real.manager.soft_levels == {}


def test_hibernar_nao_troca_o_ultimo_brilho_pelo_do_monitor(qapp):
    robot = Robot(DisplaySettings(auto_apply=True))
    robot.auto.on_state()
    robot.service.backend.vcp[1, 0x10][0] = 100  # voltou no brilho de fábrica
    robot.service.backend.gone.add(2)
    robot.auto.on_system_event()
    robot.service.run(MenuAction("refresh_monitors"))  # outra leitura antes da hora
    robot.auto.on_state()
    assert robot.auto.known == {"id-1": 40, "id-2": 70}
    robot.auto._after_event()
    robot.auto.on_state()
    assert robot.screens()[1] == 40
    robot.service.backend.gone.clear()
    robot.service.backend.vcp[2, 0x10][0] = 100
    robot.retry()
    assert robot.screens() == {1: 40, 2: 70}


def test_ligar_o_pc_com_o_monitor_ainda_mudo(qapp):
    robot = Robot.__new__(Robot)
    known = {"id-1": 12, "id-2": 33, "soft:id-2": 35}
    settings = DisplaySettings(brightness_at_startup=True)
    made = Service(settings)
    made.backend.mute.add(2)
    made.run(MenuAction("refresh_monitors"))
    robot.service, robot.settings, robot.queries = made, settings, Queries()
    robot.auto = Automation(
        made, lambda: settings, queries=robot.queries,
        load_known=lambda: dict(known), save_known=lambda levels: None,
    )  # fmt: skip
    robot.auto.start()
    robot.auto.on_state()
    robot.auto.on_state()
    assert made.real.manager.soft_levels == {"D2": 100}
    made.backend.mute.clear()
    robot.retry()
    assert robot.screens() == {1: 12, 2: 33}


def test_quem_mexe_no_brilho_enquanto_o_app_insiste_manda(qapp):
    robot = dimmed()
    robot.service.backend.gone.add(1)
    wake(robot)
    robot.service.run(MenuAction("set_monitor_brightness", 55, "D2"))
    robot.auto.on_state()
    robot.service.backend.gone.clear()
    robot.retry()
    assert robot.screens() == {1: 40, 2: 55} and robot.auto.known["id-2"] == 55


def test_escurecer_de_novo_antes_de_confirmar_guarda_o_brilho_certo(qapp):
    robot = dimmed()
    robot.service.backend.mute.add(1)
    wake(robot)
    robot.queries.idle = 61
    robot.auto._watch()
    robot.service.backend.mute.clear()
    wake(robot)
    robot.retry()
    assert robot.screens() == {1: 40, 2: 70}


def test_monitor_que_arredonda_nao_vai_perdendo_brilho_a_cada_volta(qapp):
    robot = Robot(DisplaySettings(auto_apply=True))
    robot.auto.on_state()
    backend = robot.service.backend
    write = backend.write
    backend.write = lambda handle, raw, code=0x10: write(handle, max(0, raw - 1), code)
    for _ in range(3):
        backend.vcp[1, 0x10][0] = 100
        robot.auto.on_system_event()
        robot.auto._after_event()
        robot.auto.on_state()
    assert robot.screens()[1] == 39 and robot.auto.known["id-1"] == 40


def test_monitor_que_nao_obedece_para_de_ser_cobrado(qapp):
    robot = Robot(DisplaySettings(auto_apply=True))
    robot.auto.on_state()
    robot.service.backend.vcp[1, 0x10][0] = 100
    robot.service.backend.write = lambda *args: None
    robot.auto.on_system_event()
    robot.auto._after_event()
    robot.auto.on_state()
    robot.retry(6)
    assert not robot.auto._restoring and not robot.auto._restore_timer.isActive()


def test_leitura_que_falha_por_inteiro_nao_encerra_as_tentativas(qapp):
    robot = dimmed()
    wake(robot)
    backend, displays = robot.service.backend, robot.service.backend.displays
    backend.vcp[1, 0x10][0] = 0

    def fail():
        raise OSError("sem monitores")

    backend.displays = fail
    robot.retry()
    assert robot.auto._restore_timer.isActive()
    backend.displays = displays
    robot.retry()
    assert robot.screens() == {1: 40, 2: 70}


def test_bloqueado_espera_para_devolver_o_brilho(qapp):
    robot = dimmed()
    robot.service.backend.gone.add(1)
    wake(robot)
    robot.service.backend.gone.clear()
    robot.service.locked = True
    robot.retry()
    assert robot.screens()[1] == 0 and robot.auto._restore_timer.isActive()
    robot.service.locked = False
    robot.retry()
    assert robot.screens()[1] == 40


# ---------- atalhos e roda ----------


def test_atalhos_somam_percorrem_e_miram_um_monitor(qapp):
    robot = Robot(DisplaySettings(hotkeys=[
        Hotkey("Ctrl+Alt+Up", value=10, monitor="id-1"),
        Hotkey("Ctrl+Alt+C", "cycle", values=[0, 50]),
        Hotkey("Ctrl+Alt+Up", "set", target=0x12, value=20, monitor="id-2"),
        Hotkey("Ctrl+Alt+O", "off"),
    ]))  # fmt: skip
    broken = []
    robot.auto.link_broken.connect(lambda: broken.append(1))
    for _ in range(3):
        robot.auto.on_hotkey(0)
    robot.auto._flush()
    assert robot.levels() == {"id-1": 70, "id-2": 70} and broken
    # o primeiro sai na hora; os dois seguintes, juntos
    assert sum(a.kind == "set_levels" for a in robot.service.actions) == 2
    assert robot.service.backend.vcp[2, 0x12][0] == 20
    seen = []
    for _ in range(3):
        robot.auto.on_hotkey(1)
        robot.auto._flush()
        seen.append(robot.levels()["id-1"])
    assert seen == [0, 50, 0]
    robot.auto.on_hotkey(2)
    assert robot.service.backend.off == 1
    robot.auto.on_hotkey(99)


def test_roda_respeita_quantidade_direcao_e_limite(qapp):
    robot = Robot(DisplaySettings(scroll_amount=20, scroll_invert=True))
    robot.auto.scroll(-1)
    robot.auto.scroll(-1)
    robot.auto._flush()
    assert robot.levels() == {"id-1": 80, "id-2": 100}


def test_teclas_validas_e_recusadas(qapp):
    assert parse_keys("Ctrl+Alt+Up") == (3, 0x26)
    assert parse_keys("Ctrl+Shift+F5") == (6, 0x74)
    assert parse_keys("Meta+B") == (8, 0x42)
    assert parse_keys("F13") == (0, 0x7C)
    for bad in ("", "A", "Ctrl", "Ctrl+A, Ctrl+B"):
        assert parse_keys(bad) is None


# ---------- Configurações e painel ----------

MONITORS = (
    MonitorInfo("D1", "LG", True, 40, 0, 100, "id-1"),
    MonitorInfo("D2", "Dell", False, 70, 0, 100, "id-2"),
)


def window(settings=None, **options):
    made = SimpleNamespace(config=[], display=[], emitted=[])
    made.window = HubSettingsWindow(
        Config(),
        settings or DisplaySettings(),
        False,
        monitors=MONITORS,
        apply_autostart=lambda on: None,
        save=made.config.append,
        save_display=options.pop("save_display", made.display.append),
        **options,
    )
    made.window.saved.connect(lambda *a: made.emitted.append(a))
    return made


def test_salvar_sem_mexer_nao_perde_nada(qapp):
    settings = DisplaySettings(
        theme="light", idle_seconds=75, scroll_amount=7, latitude=-23.55, longitude=-46.63,
        monitors={
            "id-1": MonitorPrefs("Mesa", 0, True, 10, 90, [0x87], [15], True, True,
                                 [ds.CalibrationPoint(50, 40)]),
            "id-2": MonitorPrefs(order=1), "sumido": MonitorPrefs("Antigo"),
        },
        schedule=[ScheduleItem("22:00", "sunset", 30, {"id-1": 9})], schedule_individual=True,
        hotkeys=[Hotkey("Ctrl+Alt+Up", "offset", 0x12, "id-1", -5), Hotkey("F13", "off")],
    )  # fmt: skip
    made = window(settings)
    saved = made.window.current_settings()
    assert saved.schedule[0].levels == {"id-1": 9, "id-2": 30}
    saved.schedule[0].levels.pop("id-2")
    assert saved == settings


def test_cada_mudanca_grava_sozinha_e_so_o_que_mudou(qapp):
    made = window(
        DisplaySettings(monitors={"id-1": MonitorPrefs(order=0), "id-2": MonitorPrefs(order=1)})
    )
    made.window.start.click()  # vai para o Windows; o config.json acompanha
    made.window.apply_now()
    assert len(made.config) == 1 and not made.display
    made.window.panel_scroll.setValue(9)
    assert made.window._apply_timer.isActive()
    made.window.apply_now()
    assert made.display[0].scroll_panel_amount == 9 and len(made.config) == 1
    assert made.emitted[-1][0] is None
    made.window.apply_now()
    assert len(made.display) == 1  # nada novo, nada gravado


def test_fechar_logo_depois_de_mudar_grava(qapp):
    made = window()
    made.window.show()
    made.window.idle_enabled.click()
    made.window.close()
    assert made.display[0].idle_enabled


def test_linha_nova_tambem_grava(qapp):
    made = window()
    row = made.window.monitor_rows[0].calibration.add(ds.CalibrationPoint())
    made.window.apply_now()
    row.output.setValue(33)
    assert made.window._apply_timer.isActive()
    made.window.apply_now()
    assert made.display[-1].monitors["id-1"].calibration == [ds.CalibrationPoint(50, 33)]


def test_item_incompleto_avisa(qapp):
    made = window(DisplaySettings(hotkeys=[Hotkey()]))
    made.window.apply_now()
    assert "sem teclas" in made.window.error_label.text()
    made.window.hotkey_list.remove(made.window.hotkey_list.rows[0])
    made.window.schedule_list.add(ScheduleItem(sun="sunset"))
    made.window.apply_now()
    assert "latitude" in made.window.error_label.text()
    made.window.latitude.setValue(-23.5)
    made.window.apply_now()
    assert not made.window.error_label.text()


def test_falha_ao_gravar_aparece_na_janela(qapp):
    def fail(settings):
        raise OSError("disco cheio")

    made = window(save_display=fail)
    made.window.animate.click()
    made.window.apply_now()
    assert "disco cheio" in made.window.error_label.text()


def test_ordem_codigo_digitado_e_deteccao(qapp):
    asked, wanted = [], []
    made = window(detect=asked.append)
    made.window.features_wanted.connect(lambda: wanted.append(1))
    made.window.order.move(1, 0)
    assert made.window._apply_timer.isActive()
    box = made.window.feature_boxes[0]
    box.code.setText("0x87")
    box._add_typed()
    box.code.setText("zz")
    box._add_typed()
    assert "inválido" in box.extra_card.hint.text()
    box.detect_button.click()
    made.window.set_capabilities({"D1": {0x12: [], 0x60: [17, 15]}})
    assert asked == ["D1"] and len(wanted) == 2
    got = made.window.current_settings().monitors
    assert (got["id-1"].order, got["id-2"].order) == (1, 0)
    assert (got["id-1"].features, got["id-1"].inputs) == ([0x87], [17, 15])


def test_so_aparece_o_que_faz_diferenca(qapp):
    w = window().window
    assert w.idle_enabled.isChecked() is False
    assert w.idle_brightness.isVisibleTo(w.stack.widget(w.pages["Monitores"]).pages[1]) is False
    w.idle_enabled.click()
    page = w.stack.widget(w.pages["Monitores"]).pages[1]
    assert w.idle_brightness.isVisibleTo(page)
    assert not w.speed.isVisibleTo(page) and not w.latitude.isVisibleTo(page)
    row = w.schedule_list.add(ScheduleItem())
    assert w.speed.isVisibleTo(page) and not w.latitude.isVisibleTo(page)
    row.sun.setCurrentIndex(row.sun.findData("sunset"))
    assert w.latitude.isVisibleTo(page)
    w.animate.click()
    assert not w.speed.isVisibleTo(page)
    assert "Perfis" not in w.pages


def test_o_menu_tem_seis_itens_e_as_abas_ficam_no_topo(qapp):
    w = window().window
    assert list(w.pages) == [
        "Geral", "Monitores", "Luzes", "Baterias", "Atalhos e janelas", "Ajuda",
    ]  # fmt: skip
    abas = {
        nome: [b.text() for b in getattr(w.stack.widget(i), "buttons", ())]
        for nome, i in w.pages.items()
    }
    assert abas == {
        "Geral": ["App", "Aparência", "Animações"],
        "Monitores": ["Monitores", "Brilho automático", "Desligar e avançado"],
        "Luzes": ["Modos vivos", "Gabinete", "Teclado"],
        "Baterias": [],
        "Atalhos e janelas": ["Teclas e mouse", "Mover janelas"],
        "Ajuda": [],
    }
    w.show()
    w.nav.setCurrentRow(1)
    pagina = w.stack.currentWidget()
    QTest.mouseClick(pagina.buttons[1], Qt.MouseButton.LeftButton)
    assert w.place() == (1, 1) and w.schedule_enabled.isVisible()
    assert [b.isChecked() for b in pagina.buttons] == [False, True, False]
    w.nav.setCurrentRow(3)
    w.nav.setCurrentRow(1)
    assert w.place() == (1, 1)  # a aba fica onde estava
    w.close()


def test_mudar_a_ordem_nao_mexe_nos_cartoes_e_o_nome_acompanha(qapp):
    w = window().window
    before = list(w.monitor_rows)
    w.order.setCurrentRow(1)
    QTest.keyClick(w.order, Qt.Key.Key_Up, Qt.KeyboardModifier.AltModifier)
    assert w.order.ids() == ["id-2", "id-1"] and w.monitor_rows == before
    w.monitor_rows[0].name.setText("Mesa")
    assert w.order.item(1).text() == "Mesa" == w.monitor_rows[0].title.text()


def test_cartao_do_monitor_fica_sempre_aberto(qapp):
    w = window().window
    for row in w.monitor_rows:
        assert row.arrow is None and row.name.isVisibleTo(row)
    w.nav.setCurrentRow(w.pages["Monitores"])
    w.show()
    row = w.monitor_rows[0]
    QTest.mouseClick(row.header, Qt.MouseButton.LeftButton)
    assert row.name.isVisibleTo(row)
    w.close()


def test_recursos_do_monitor_enviam_na_hora_sem_gravar(qapp):
    sent = []
    made = window(send_feature=lambda m, code, value: sent.append((m.device_name, code, value)))
    readings = (FeatureReading("D1", 0x12, 50, 100), FeatureReading("D1", 0x60, 0, 18))
    made.window.set_features(readings)
    controls = made.window.feature_boxes[0].controls
    contrast, source = controls[0x12], controls[0x60]
    assert (contrast.slider.value(), source.currentText()) == (50, "Escolher")
    contrast.slider.setValue(60)
    contrast.slider.setValue(61)
    made.window.set_features(readings)  # leitura velha não puxa o controle de volta
    assert contrast.slider.value() == 61
    contrast._timer.timeout.emit()
    source.setCurrentIndex(source.findData(17))
    source.activated.emit(source.currentIndex())
    assert sent == [("D1", 0x12, 61), ("D1", 0x60, 17)]
    assert made.window.feature_boxes[0].controls[0x12] is contrast
    assert not made.window._apply_timer.isActive()


def test_relatorio_tem_monitores_e_opcoes(qapp):
    text = window().window.report_text()
    assert "LG | D1 | 40%" in text and '"idle_enabled": false' in text


def test_painel_pequeno_so_tem_a_engrenagem_a_mais(qapp):
    opened = []
    flyout = DeskCtrlFlyout(lambda action: None, on_settings=lambda: opened.append(1))
    flyout.settings_button.click()
    assert opened == [1]
    flyout.apply_state(AppState(monitors=MONITORS))
    before = len(flyout.findChildren(QSlider))
    flyout.apply_state(AppState(monitors=MONITORS, features=(FeatureReading("D1", 0x12, 50, 100),)))
    assert len(flyout.findChildren(QSlider)) == before


# ---------- bugs corrigidos ----------


class HotkeyWindow(QObject):
    hotkey, resumed, displays_changed = Signal(int), Signal(), Signal()
    lock_changed = Signal(bool)

    def __init__(self):
        super().__init__()
        self.calls = []

    def start(self): ...

    def stop(self): ...

    def set_hotkeys(self, keys):
        self.calls.append(list(keys))
        return [k for k in keys if k == "Ctrl+Alt+X"]


def test_atalho_recusado_avisa_uma_vez_e_suspende_ao_escolher_teclas(qapp):
    settings = DisplaySettings(hotkeys=[Hotkey("Ctrl+Alt+X", "off")])
    win, told = HotkeyWindow(), []
    auto = Automation(service(settings), lambda: settings, window=win, queries=Queries(),
                      load_known=dict, save_known=lambda levels: None)  # fmt: skip
    auto.hotkeys_refused.connect(told.append)
    auto.start()
    auto.settings_changed()
    assert told == [["Ctrl+Alt+X"]]
    auto.suspend_hotkeys(True)
    auto.settings_changed()
    assert win.calls[-1] == []
    auto.suspend_hotkeys(False)
    assert win.calls[-1] == ["Ctrl+Alt+X"] and len(told) == 1


def test_escurecido_volta_mesmo_se_bloqueou_ou_perdeu_o_monitor(qapp):
    robot = Robot(DisplaySettings(idle_enabled=True, idle_seconds=60, idle_brightness=5))
    robot.queries.idle = 61
    robot.auto._watch()
    robot.service.locked = True
    robot.queries.idle = 0
    robot.auto._watch()
    assert robot.auto.dimmed  # bloqueado: o pedido seria descartado
    robot.service.locked = False
    state = robot.service.state
    robot.service.real._state = replace(state, monitors=())
    robot.auto._watch()
    assert robot.auto.dimmed
    robot.service.real._state = state
    robot.auto._watch()
    assert robot.levels() == {"id-1": 40, "id-2": 70}


def test_monitor_que_recusa_desligar_nao_impede_os_outros():
    made = service()
    original = made.backend.write_vcp

    def write(handle, code, value):
        if handle == 1:
            raise OSError("recusado")
        original(handle, code, value)

    made.backend.write_vcp = write
    made.run(MenuAction("screens_off", "both"))
    assert made.backend.writes == [(2, 0xD6, 5)] and made.backend.off == 1


def test_monitor_ligado_com_a_janela_aberta_aparece(qapp):
    found = [MONITORS[0]]
    opener = HubSettingsOpener(
        Config, lambda *a: None, DisplaySettings, lambda: False, monitors=lambda: tuple(found),
        save=lambda c: None, save_display=lambda s: None, apply_autostart=lambda on: None,
    )  # fmt: skip
    first = opener.open()
    first.go_to(1, 2)
    found.append(MONITORS[1])
    opener.update_state(AppState(monitors=tuple(found)))
    assert opener.window is not first and len(opener.window.monitor_rows) == 2
    assert opener.window.place() == (1, 2)
    opener.window.close()


def test_seguir_o_translucenttb_e_salvo(qapp):
    made = window()
    assert made.window.follow_glass.isChecked()
    made.window.follow_glass.setChecked(False)
    made.window.apply_now()
    assert made.config[-1].follow_translucenttb is False


def test_intervalo_personalizado_mostra_os_segundos_e_o_aviso(qapp):
    made = window()
    picker = made.window.interval
    assert picker.value() == 300 and picker.seconds.isHidden()
    picker.choice.setCurrentIndex(picker.choice.findData(picker.CUSTOM))
    assert not picker.seconds.isHidden()
    picker.seconds.setValue(1)
    made.window.apply_now()
    assert made.config[-1].interval_s == 1


def test_intervalo_fora_da_lista_abre_como_personalizado(qapp):
    from desk_ctrl.settings_rows import IntervalPicker

    picker = IntervalPicker(600)
    assert picker.is_custom() and picker.value() == 600
