"""Modos vivos de RGB (Ambilight, Música, temperatura, Corrida) ligados ao serviço do app."""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from desk_ctrl import app
from desk_ctrl.app import DeskCtrlService
from desk_ctrl.rgb_aura import AuraController, AutoRgb
from desk_ctrl.rgb_live import LIVE_RGB_MODES, RgbConfigStore, RgbLiveConfig
from desk_ctrl.rgb_ms_argb import RGB_MODES
from desk_ctrl.tray import MenuAction


class Luzes:
    """Controlador de mentira: anota o que o serviço pediu."""

    def __init__(self) -> None:
        self.feito: list = []

    def is_available(self) -> bool:
        return True

    def capture_snapshot_if_needed(self) -> None:
        pass

    def has_default_snapshot(self) -> bool:
        return True

    def can_restore_default(self) -> bool:
        return True

    def set_mode(self, mode, color, brightness) -> bool:
        self.feito.append(("modo", mode, color, brightness))
        return True

    def turn_off(self) -> None:
        self.feito.append(("desligar",))

    def restore_default(self, brightness=0) -> bool:
        self.feito.append(("padrao",))
        return True


class Motor:
    """Motor de mentira: nada de tela, som, sensor ou USB de verdade."""

    def __init__(self, tmp_path, gpu=True, cpu=False) -> None:
        self.config_store = RgbConfigStore(tmp_path / "rgb_config.json")
        self.sensors = gpu, cpu
        self.feito: list = []
        self.on_error = None

    def detect_temp_availability(self):
        return self.sensors

    def start(self, mode, brightness=0, on_error=None) -> None:
        self.on_error = on_error
        self.feito.append(("ligar", mode, brightness))

    def stop(self, timeout=2.0) -> None:
        self.feito.append(("parar",))

    def set_brightness(self, level) -> None:
        self.feito.append(("brilho", level))

    def set_ambilight_zone(self, zone) -> None:
        self.feito.append(("zona", zone))

    def ligados(self) -> list:
        return [step for step in self.feito if step != ("parar",)]


@pytest.fixture
def partes(tmp_path):
    luzes, motor = Luzes(), Motor(tmp_path)
    baterias = SimpleNamespace(stop=lambda: None)
    service = DeskCtrlService(SimpleNamespace(), luzes, baterias, rgb_live=motor)
    service._execute(MenuAction("capture_rgb_snapshot"))
    motor.feito.clear()
    return service, luzes, motor


def test_os_modos_vivos_entram_na_lista_sem_o_que_falta_sensor(partes) -> None:
    service, _, _ = partes
    vivos = tuple(m for m in LIVE_RGB_MODES if m[0] != "temp_cpu")  # só a GPU tem sensor
    assert service.state.rgb_modes == RGB_MODES + vivos
    assert service.state.gpu_temp_available and not service.state.cpu_temp_available


def test_sem_o_ms_argb_os_modos_vivos_nao_aparecem() -> None:
    # Controlador desconhecido e motor padrão: nada de sondar sensor nem oferecer modo vivo.
    service = DeskCtrlService(SimpleNamespace(), Luzes(), SimpleNamespace())
    service.rgb_live.detect_temp_availability = lambda: pytest.fail("não devia sondar")
    service._execute(MenuAction("capture_rgb_snapshot"))
    assert service.state.rgb_modes == RGB_MODES
    with pytest.raises(OSError, match="indisponível"):
        service._execute(MenuAction("rgb_mode", "ambilight"))


def test_com_o_aura_os_modos_vivos_aparecem(tmp_path) -> None:
    aura = AuraController.__new__(AuraController)
    rgb = AutoRgb((Luzes(), aura))
    rgb.active = aura
    service = DeskCtrlService(SimpleNamespace(), rgb, SimpleNamespace())
    assert service._live_capable()


def test_escolher_um_modo_vivo_liga_o_motor_com_o_brilho_atual(partes) -> None:
    service, luzes, motor = partes
    service._execute(MenuAction("rgb_brightness", 0x02))
    luzes.feito.clear()
    service._execute(MenuAction("rgb_mode", "ambilight"))
    assert motor.ligados() == [("ligar", "ambilight", 0x02)]
    assert luzes.feito == []  # quem escreve no USB agora é o motor
    state = service.state
    assert (state.rgb_mode, state.rgb_off) == ("ambilight", False)
    assert state.last_rgb_label == "Ambilight"


def test_modo_que_precisa_de_sensor_ausente_e_recusado(partes) -> None:
    service, _, motor = partes
    with pytest.raises(OSError, match="indisponível"):
        service._execute(MenuAction("rgb_mode", "temp_cpu"))
    assert motor.ligados() == []


def test_brilho_num_modo_vivo_vai_para_o_motor_sem_reiniciar(partes) -> None:
    service, luzes, motor = partes
    service._execute(MenuAction("rgb_mode", "music"))
    motor.feito.clear()
    service._execute(MenuAction("rgb_brightness", 0x03))
    assert motor.feito == [("brilho", 0x03)] and luzes.feito == []
    assert service.state.rgb_brightness == 0x03


def test_sair_do_modo_vivo_para_o_motor_antes_de_escrever(partes) -> None:
    service, luzes, motor = partes
    for action, esperado in (
        (MenuAction("rgb_mode", "static"), "modo"),
        (MenuAction("rgb_off"), "desligar"),
        (MenuAction("rgb_restore"), "padrao"),
    ):
        service._execute(MenuAction("rgb_mode", "ambilight"))
        motor.feito.clear()
        luzes.feito.clear()
        service._execute(action)
        assert motor.feito == [("parar",)], action.kind
        assert luzes.feito[0][0] == esperado


def test_religar_volta_ao_modo_vivo(partes) -> None:
    service, _, motor = partes
    service._execute(MenuAction("rgb_mode", "music"))
    service._execute(MenuAction("rgb_off"))
    motor.feito.clear()
    service._execute(MenuAction("rgb_on"))
    assert motor.ligados() == [("ligar", "music", 0)] and not service.state.rgb_off


def test_zona_do_ambilight_e_gravada_e_vale_na_hora(partes) -> None:
    service, _, motor = partes
    service._execute(MenuAction("rgb_ambilight_zone", "left"))
    assert motor.feito == [("zona", "left")]
    assert service.state.ambilight_zone == "left"
    assert motor.config_store.load().ambilight_zone == "left"
    with pytest.raises(ValueError):
        service._execute(MenuAction("rgb_ambilight_zone", "teto"))


def test_zona_gravada_aparece_ao_abrir(tmp_path) -> None:
    motor = Motor(tmp_path)
    motor.config_store.save(RgbLiveConfig(ambilight_zone="center"))
    service = DeskCtrlService(SimpleNamespace(), Luzes(), SimpleNamespace(), rgb_live=motor)
    assert service.state.ambilight_zone == "center"


def test_ajustes_novos_sao_gravados_e_reiniciam_o_modo_vivo(partes) -> None:
    service, _, motor = partes
    novo = RgbLiveConfig(active_channels=(1, 2), telemetry_port=5400, ambilight_zone="right")
    service._execute(MenuAction("rgb_apply_config", novo))
    assert motor.config_store.load() == novo  # parado: só grava (e avisa a zona ao motor)
    assert motor.ligados() == [("zona", "right")]
    assert service.state.ambilight_zone == "right"
    service._execute(MenuAction("rgb_mode", "telemetry"))
    motor.feito.clear()
    service._execute(MenuAction("rgb_apply_config", replace(novo, telemetry_port=5500)))
    # o motor só lê o arquivo ao ligar; a zona vai junto, senão a do painel venceria a gravada
    assert motor.ligados() == [("zona", "right"), ("ligar", "telemetry", 0)]
    with pytest.raises(ValueError):
        service._execute(MenuAction("rgb_apply_config", {"porta": 1}))


def test_falha_do_modo_vivo_vira_aviso_no_painel(partes) -> None:
    service, _, motor = partes
    avisos = []
    service.on_state_changed = lambda: avisos.append(service.state.status_message)
    service._execute(MenuAction("rgb_mode", "ambilight"))
    motor.on_error(OSError("Captura de tela indisponível"))
    assert avisos == ["Captura de tela indisponível"]
    # o painel deixa de mostrar o modo como ligado, e "Ligar" tenta de novo
    assert service.state.rgb_off and service.state.rgb_mode == "ambilight"
    motor.feito.clear()
    service._execute(MenuAction("rgb_on"))
    assert motor.ligados() == [("ligar", "ambilight", 0)] and not service.state.rgb_off


def test_zona_das_configuracoes_vence_a_escolhida_antes_no_painel(partes) -> None:
    service, _, motor = partes
    service._execute(MenuAction("rgb_ambilight_zone", "left"))
    service._execute(MenuAction("rgb_apply_config", RgbLiveConfig(ambilight_zone="right")))
    assert motor.feito[-1] == ("zona", "right")
    assert service.state.ambilight_zone == "right"


def test_cores_em_rajada_viram_um_envio_so_com_a_ultima(partes) -> None:
    service, luzes, _ = partes
    for red in (10, 20, 30):
        service.submit(MenuAction("rgb_color", (red, 0, 0)))
    assert service._queue.qsize() == 1 and service.state.applying_rgb_color
    service._execute(service._queue.get())
    assert luzes.feito == [("modo", "static", (30, 0, 0), 0)]
    assert not service.state.applying_rgb_color


def test_cor_pedida_antes_de_desligar_nao_religa_as_luzes(partes) -> None:
    service, luzes, _ = partes
    service.submit(MenuAction("rgb_color", (10, 0, 0)))
    service.submit(MenuAction("rgb_off"))
    while not service._queue.empty():
        service._execute(service._queue.get())
    assert luzes.feito == [("desligar",)] and service.state.rgb_off


def test_fechar_o_app_para_o_motor(partes) -> None:
    service, _, motor = partes
    service.stop()
    assert motor.feito == [("parar",)]


def test_motor_que_nao_para_a_tempo_nao_trava_o_fechamento(partes) -> None:
    service, _, motor = partes

    def preso(timeout=2.0):
        raise TimeoutError("Aguardando liberação do USB RGB")

    motor.stop = preso
    service.stop()  # não levanta


def reabrir(tmp_path, luzes=None, **sensores):
    """O app aberto de novo, com os mesmos arquivos da vez anterior."""
    luzes, motor = luzes or Luzes(), Motor(tmp_path, **sensores)
    service = DeskCtrlService(
        SimpleNamespace(), luzes, SimpleNamespace(stop=lambda: None), rgb_live=motor
    )
    service._execute(MenuAction("capture_rgb_snapshot"))
    return service, luzes, motor


def test_o_modo_vivo_volta_sozinho_ao_abrir_o_app(partes, tmp_path) -> None:
    antes, _, _ = partes
    antes._execute(MenuAction("rgb_mode", "ambilight"))
    antes._execute(MenuAction("rgb_brightness", 0x02))
    antes.stop()  # fechar o app não é desligar o modo
    service, luzes, motor = reabrir(tmp_path)
    assert motor.ligados() == [("ligar", "ambilight", 0x02)] and luzes.feito == []
    state = service.state
    assert (state.rgb_mode, state.rgb_off, state.rgb_brightness) == ("ambilight", False, 0x02)
    motor.feito.clear()
    service._execute(MenuAction("rgb_check", "sensors"))
    assert motor.ligados() == []  # só uma vez por abertura


@pytest.mark.parametrize(
    "acao",
    [
        MenuAction("rgb_off"),
        MenuAction("rgb_restore"),
        MenuAction("rgb_mode", "static"),
        MenuAction("rgb_color", (1, 2, 3)),
    ],
    ids=lambda acao: acao.kind,
)
def test_quem_saiu_do_modo_vivo_nao_o_ve_voltar(partes, tmp_path, acao) -> None:
    antes, _, _ = partes
    antes._execute(MenuAction("rgb_mode", "music"))
    antes._execute(acao)
    _, luzes, motor = reabrir(tmp_path)
    assert motor.ligados() == [] and luzes.feito == []


def test_o_modo_vivo_espera_o_que_falta_aparecer(partes, tmp_path) -> None:
    antes, _, _ = partes
    antes._execute(MenuAction("rgb_mode", "temp_gpu"))
    service, _, motor = reabrir(tmp_path, gpu=False)
    assert motor.ligados() == []
    motor.sensors = True, False  # o sensor apareceu depois
    service._execute(MenuAction("rgb_check", "sensors"))
    assert motor.ligados() == [("ligar", "temp_gpu", 0)]


def test_mexer_nas_luzes_antes_cancela_a_volta_do_modo_vivo(partes, tmp_path) -> None:
    antes, _, _ = partes
    antes._execute(MenuAction("rgb_mode", "temp_gpu"))
    service, _, motor = reabrir(tmp_path, gpu=False)
    service._execute(MenuAction("rgb_mode", "static"))
    motor.sensors = True, False
    service._execute(MenuAction("rgb_check", "sensors"))
    assert motor.ligados() == [] and service.state.rgb_mode == "static"


def test_falha_do_motor_nao_esquece_o_modo_vivo(partes, tmp_path) -> None:
    antes, _, antigo = partes
    antes._execute(MenuAction("rgb_mode", "ambilight"))
    antigo.on_error(OSError("Captura de tela indisponível"))
    _, _, motor = reabrir(tmp_path)
    assert motor.ligados() == [("ligar", "ambilight", 0)]


def test_falha_ao_voltar_vira_aviso_e_as_luzes_continuam_disponiveis(
    partes, tmp_path, monkeypatch
) -> None:
    partes[0]._execute(MenuAction("rgb_mode", "ambilight"))

    def ocupado(self, *args, **kwargs):
        raise OSError("USB ocupado")

    monkeypatch.setattr(Motor, "start", ocupado)
    service, _, _ = reabrir(tmp_path)
    assert service.state.rgb_available and service.state.status_message == "USB ocupado"


@pytest.mark.parametrize(
    "texto",
    [
        "",
        "[]",
        '{"mode": "static", "brightness": 0}',
        '{"mode": ["ambilight"], "brightness": 0}',
        '{"mode": "ambilight", "brightness": 99}',
        '{"mode": "ambilight", "brightness": true}',
    ],
)
def test_escolha_gravada_estragada_e_ignorada(tmp_path, texto) -> None:
    (tmp_path / "rgb_vivo.json").write_text(texto, encoding="utf-8")
    service, _, motor = reabrir(tmp_path)
    assert motor.ligados() == [] and service.state.rgb_available


def test_disco_cheio_nao_impede_o_modo_vivo(partes, caplog) -> None:
    service, _, motor = partes

    def cheio(*args):
        raise OSError("disco cheio")

    service._live_choice.save = cheio
    service._execute(MenuAction("rgb_mode", "ambilight"))
    assert motor.ligados() == [("ligar", "ambilight", 0)]
    assert service.state.rgb_mode == "ambilight" and "disco cheio" in caplog.text


@pytest.fixture
def arquivo(tmp_path, monkeypatch):
    path = tmp_path / "rgb_config.json"
    monkeypatch.setattr(app, "RgbConfigStore", lambda: RgbConfigStore(path))
    return path


@pytest.mark.parametrize(
    ("argv", "campo", "valor"),
    [
        (["--set-rgb-channels", "2,1"], "active_channels", [1, 2]),
        (["--set-rgb-leds", "1:30,2:12"], "channel_led_counts", {"1": 30, "2": 12}),
        (["--set-rgb-strip", "1:26"], "channel_physical_leds", {"1": 26}),
        (["--set-ambilight-reverse", "on"], "ambilight_reverse", True),
        (["--set-telemetry-reverse", "on"], "telemetry_reverse", True),
        (["--set-telemetry-port", "5400"], "telemetry_port", 5400),
    ],
)
def test_ajustes_pela_linha_de_comando_vao_para_o_arquivo(arquivo, capsys, argv, campo, valor):
    assert app.main(argv) == 0
    assert json.loads(arquivo.read_text(encoding="utf-8"))[campo] == valor
    assert capsys.readouterr().out.strip()


def test_inverter_a_fita_vale_para_os_dois_modos(arquivo, capsys) -> None:
    assert app.main(["--set-rgb-reverse", "on"]) == 0
    saved = RgbConfigStore(arquivo).load()
    assert saved.ambilight_reverse and saved.telemetry_reverse


@pytest.mark.parametrize(
    "argv",
    [
        ["--set-rgb-channels", "0"],
        ["--set-rgb-channels", "x"],
        ["--set-rgb-leds", "1:0"],
        ["--set-rgb-leds", "1:3,1:4"],
        ["--set-rgb-leds", "9:3"],
        ["--set-telemetry-port", "80"],
        ["--set-telemetry-port", "99999"],
    ],
)
def test_valor_invalido_na_linha_de_comando_nao_grava_nada(arquivo, capsys, argv) -> None:
    with pytest.raises(SystemExit):
        app.main(argv)
    assert not arquivo.exists()



def test_parar_o_motor_espera_o_fechamento_do_app(partes) -> None:
    service, _, motor = partes
    dentro = []
    motor.stop = lambda timeout=2.0: dentro.append(service._live_lock.locked())
    for acao in ("rgb_off", "rgb_restore", "capture_rgb_snapshot"):
        service._execute(MenuAction(acao))
    service._execute(MenuAction("rgb_mode", "static"))
    assert dentro == [True] * 4  # nunca ao mesmo tempo que o `stop()` do serviço


def test_atualizar_procura_de_novo_os_sensores_sem_parar_o_modo_vivo(partes) -> None:
    service, _, motor = partes
    service._execute(MenuAction("rgb_mode", "ambilight"))
    motor.feito.clear()
    assert "temp_cpu" not in dict(service.state.rgb_modes)
    motor.sensors = True, True  # o HWiNFO foi aberto depois do Desk-ctrl
    service._execute(MenuAction("rgb_check"))  # abrir o painel não custa uma leitura de sensor
    assert "temp_cpu" not in dict(service.state.rgb_modes)
    service._execute(MenuAction("rgb_check", "sensors"))
    assert "temp_cpu" in dict(service.state.rgb_modes) and service.state.cpu_temp_available
    assert motor.feito == []


def test_atualizar_tenta_de_novo_o_controlador_que_nao_respondia(partes, caplog) -> None:
    service, luzes, _ = partes
    luzes.is_available = lambda: (_ for _ in ()).throw(OSError("USB ocupado"))
    with caplog.at_level("INFO", logger="desk_ctrl.app"):
        service._execute(MenuAction("capture_rgb_snapshot"))
    assert not service.state.rgb_available and "USB ocupado" in caplog.text  # e fica no log
    luzes.is_available = lambda: True  # ligado depois
    service._execute(MenuAction("rgb_check", "sensors"))
    assert service.state.rgb_available
