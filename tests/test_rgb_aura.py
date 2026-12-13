"""ASUS AURA: pacotes, zonas, última escolha e ligação com o serviço. Sem hardware."""

from types import SimpleNamespace

import pytest

from desk_ctrl.app import DeskCtrlService
from desk_ctrl.rgb_aura import (
    AURA_MODES,
    AuraController,
    AutoRgb,
    ChoiceStore,
    RgbChoice,
    Zone,
    effect_packets,
    zones_from,
)
from desk_ctrl.tray import MenuAction

# Resposta real de uma TUF GAMING B650M-E WIFI (firmware AULA3-AR32-0309).
CONFIG = bytes.fromhex(
    "ec 30 00 00 1e 9f 03 01 00 00 78 3c 00 01 02 00 78 3c 00 01 02 00 78 3c"
    "00 00 00 00 00 00 00 01 04 02 01 f4"
).ljust(65, b"\0")
# Conferido olhando o gabinete: a placa é o canal 0 e as saídas ARGB são 1, 2 e 3.
ZONES = (Zone(0, 0, 1), Zone(1, 1, 1), Zone(2, 2, 1), Zone(3, 3, 1))


class Device:
    def __init__(self, replies=True):
        self.sent, self.queue, self.replies = [], [], replies

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return None

    def flush(self):
        self.queue.clear()

    def write(self, data):
        assert len(data) == 65 and data[0] == 0xEC
        self.sent.append(data)
        if self.replies and data[1] == 0x82:
            self.queue.append(b"\xec\x02AULA3-AR32-0309".ljust(65, b"\0"))
        elif self.replies and data[1] == 0xB0:
            self.queue.append(bytes([0xEC, 0x77]).ljust(65, b"\0"))  # resposta a outro programa
            self.queue.append(CONFIG)
        return len(data)

    def read(self, length, timeout_ms):
        return self.queue.pop(0) if self.queue else None

    def writes(self, command):
        return [d for d in self.sent if d[1] == command]


@pytest.fixture
def aura(tmp_path):
    device = Device()
    rival = SimpleNamespace(on=False, is_running=lambda: rival.on)
    rival.pause = lambda: setattr(rival, "on", False)
    controller = AuraController(
        lambda: "caminho", lambda path: device, ChoiceStore(tmp_path / "rgb.json"), rival
    )
    return SimpleNamespace(device=device, rgb=controller, store=controller.store, rival=rival)


def test_zonas_da_placa():
    assert zones_from(CONFIG[4:]) == ZONES
    with pytest.raises(OSError):
        zones_from(b"\xff" * 60)  # leitura sem sentido: não escreve nada


def test_pacotes_de_cor_acertam_canal_mascara_e_posicao():
    packets = effect_packets(ZONES, 1, (10, 20, 30))
    assert packets[0][:5] == bytes([0xEC, 0x52, 0x53, 0, 1])
    effects, colors = packets[1::2], packets[2::2]
    assert [p[:6] for p in effects] == [bytes([0xEC, 0x35, c, 0, 0, 1]) for c in (0, 1, 2, 3)]
    for slot, data in enumerate(colors):
        assert data[:5] == bytes([0xEC, 0x36, 0, 1 << slot, 0])
        assert data[5 + 3 * slot : 8 + 3 * slot] == bytes([10, 20, 30])
        assert sum(data[5:]) == 60  # nenhuma outra posição recebe cor


def test_brilho_escurece_a_cor_e_nada_e_gravado_na_placa(aura):
    aura.rgb.set_mode("static", (200, 100, 0), 0x02)  # 50%
    first = aura.device.writes(0x36)[0]
    assert tuple(first[5:8]) == (100, 50, 0)
    assert aura.device.writes(0x3F) == []  # 0x3F grava na memória da placa


def test_modo_sem_cor_desligar_e_modo_invalido(aura):
    aura.rgb.set_mode("cycle", (200, 100, 0), 0)
    assert {d[5] for d in aura.device.writes(0x35)} == {4}
    assert all(not any(d[5:]) for d in aura.device.writes(0x36))
    aura.device.sent.clear()
    aura.rgb.turn_off()
    assert {d[5] for d in aura.device.writes(0x35)} == {0}
    assert aura.store.load() == RgbChoice("cycle", (200, 100, 0), 0, off=True)
    with pytest.raises(ValueError):
        aura.rgb.set_mode("staggered")


def test_sem_resposta_nao_manda_cor(aura):
    aura.device.replies = False
    with pytest.raises(OSError):
        aura.rgb.set_mode("static", (1, 2, 3), 0)
    assert not aura.device.writes(0x35) and not aura.device.writes(0x36)
    assert aura.store.load() is None


@pytest.mark.parametrize(
    "text",
    ["", "[]", '{"mode": "x", "color": [1, 2, 3], "brightness": 0, "off": false}',
     '{"mode": "static", "color": [1, 2, 300], "brightness": 0, "off": false}',
     '{"mode": "static", "color": [1, 2, 3], "brightness": [], "off": false}'],
)  # fmt: skip
def test_arquivo_estragado_e_ignorado(aura, text):
    aura.store.path.write_text(text, encoding="utf-8")
    assert aura.store.load() is None


def service_with(aura, maxsun=False):
    other = SimpleNamespace(
        is_available=lambda: maxsun,
        can_restore_default=lambda: True,
        has_default_snapshot=lambda: False,
    )
    rgb = AutoRgb((other, aura.rgb))
    return DeskCtrlService(SimpleNamespace(), rgb, SimpleNamespace())


def test_primeira_abertura_mostra_o_gabinete_sem_mudar_a_luz(aura):
    service = service_with(aura)
    service._execute(MenuAction("capture_rgb_snapshot"))
    state = service.state
    assert state.rgb_available and state.rgb_modes == AURA_MODES and state.rgb_mode == ""
    assert aura.device.sent == []
    service._execute(MenuAction("rgb_brightness", 0x02))
    assert aura.device.sent == []  # ainda sem cor escolhida: só guarda o brilho
    service._execute(MenuAction("rgb_color", (0xFF, 0x10, 0x10)))
    assert service.state.rgb_mode == "static" and aura.device.writes(0x36)


def test_ultima_escolha_volta_ao_abrir(aura):
    aura.store.save(RgbChoice("breathing", (0x00, 0xCC, 0x33), 0x01))
    service = service_with(aura)
    service._execute(MenuAction("capture_rgb_snapshot"))
    state = service.state
    assert (state.rgb_mode, state.rgb_color, state.rgb_brightness) == (
        "breathing",
        (0x00, 0xCC, 0x33),
        0x01,
    )
    assert {d[5] for d in aura.device.writes(0x35)} == {2}


def test_servico_da_asus_aparece_e_assumir_reaplica_a_escolha(aura):
    aura.store.save(RgbChoice("static", (255, 0, 0), 0x00))
    aura.rival.on = True
    service = service_with(aura)
    service._execute(MenuAction("capture_rgb_snapshot"))
    assert service.state.rgb_blocked
    aura.device.sent.clear()
    service._execute(MenuAction("rgb_take_over"))
    assert not service.state.rgb_blocked and aura.device.writes(0x36)
    aura.device.sent.clear()
    service._execute(MenuAction("rgb_check"))
    assert aura.device.sent == []


def test_placa_ar32_e_habilitada_antes_da_cor(aura):
    aura.rgb.set_mode("static", (1, 2, 3), 0)
    sent = [d[1] for d in aura.device.sent]
    assert sent[:5] == [0x82, 0xB0, 0x38, 0x38, 0x52]


def test_sem_controlador_a_secao_some(aura):
    aura.rgb._find = lambda: None
    service = service_with(aura)
    service._execute(MenuAction("capture_rgb_snapshot"))
    assert not service.state.rgb_available
