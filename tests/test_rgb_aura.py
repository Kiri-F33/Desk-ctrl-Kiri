"""ASUS AURA: pacotes, zonas, última escolha e ligação com o serviço. Sem hardware."""

import time
from types import SimpleNamespace

import pytest

from desk_ctrl.app import DeskCtrlService
from desk_ctrl.rgb_aura import (
    AURA_MODES,
    AuraController,
    AuraStream,
    AutoRgb,
    ChoiceStore,
    RgbChoice,
    Zone,
    direct_packets,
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
        self.sent, self.queue, self.replies, self.closed = [], [], replies, False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return None

    def close(self):
        self.closed = True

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
    assert state.rgb_available and state.rgb_mode == ""
    assert state.rgb_modes[: len(AURA_MODES)] == AURA_MODES
    assert "ambilight" in dict(state.rgb_modes)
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


def test_quadro_ao_vivo_pinta_a_placa_e_as_tres_saidas_inteiras():
    packets = direct_packets(zones_from(CONFIG[4:]), (1, 2, 3))
    assert packets[0][:8] == bytes([0xEC, 0x40, 0x84, 0, 1, 1, 2, 3])
    for header in range(3):
        parts = packets[1 + 6 * header : 7 + 6 * header]
        assert [p[3] for p in parts] == [0, 20, 40, 60, 80, 100]
        # só o último pacote de cada saída manda acender
        assert [p[2] for p in parts] == [header] * 5 + [0x80 | header]
        assert all(p[4] == 20 and p[5:] == bytes([1, 2, 3] * 20) for p in parts)
    assert len(packets) == 19


def live(aura, color, brightness=0):
    stream = AuraStream(aura.rgb)
    stream.start()
    stream.show([(9, 9, 9)], color, brightness)
    end = time.monotonic() + 5
    while len(aura.device.writes(0x40)) < 19:
        assert time.monotonic() < end
        time.sleep(0.005)
    stream.close()


def test_gabinete_nos_modos_vivos_e_a_volta_a_ultima_escolha(aura):
    aura.rgb.set_mode("chase", (0, 230, 255), 0)
    before = len(aura.device.sent)
    live(aura, (200, 100, 50), 0x02)
    sent = aura.device.sent[before:]
    direct = [p[2] for p in sent if p[1] == 0x35][:4]
    assert [p[5] for p in sent if p[1] == 0x35][:4] == [0xFF] * 4 and direct == [0, 1, 2, 3]
    assert tuple(aura.device.writes(0x40)[0][5:8]) == (100, 50, 25)
    assert [p[5] for p in aura.device.writes(0x35)][-4:] == [7] * 4  # perseguição
    assert aura.store.load().mode == "chase" and aura.device.closed
    assert not aura.device.writes(0x3F)  # nada é gravado na placa


def test_sem_escolha_anterior_o_gabinete_volta_ao_arco_iris(aura):
    live(aura, (0, 0, 255))
    assert [p[5] for p in aura.device.writes(0x35)][-4:] == [5] * 4
    assert aura.store.load() is None  # quem não escolheu nada continua sem escolha
