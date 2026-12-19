"""Fonte única de bateria do app unificado: adaptação, AK820 isolado e sem duplicar o X11."""

import threading
import time
from dataclasses import replace

import pytest

from desk_ctrl import battery_unified as bu
from desk_ctrl import hid_battery
from desk_ctrl.battery import Device
from desk_ctrl.battery_common import BatteryReading
from desk_ctrl.hid_battery import HidCollection

V9 = BatteryReading("mchose_v9", "MCHOSE V9 PRO", 80, "battery", True, "mchose")
X11 = BatteryReading("xenta", "Attack Shark X11", 55, "charging", True, "xenta")
F75 = BatteryReading("aula_f75", "Aula F75", None, "standby", False, "aula")
GM2 = BatteryReading("bt:aabbccddeeff", "thinkplus-GM2 pro", 90, "battery", True, "bluetooth")


def espera(condicao, limite=3.0):
    fim = time.monotonic() + limite
    while time.monotonic() < fim:
        if condicao():
            return True
        time.sleep(0.01)
    return condicao()


# ---------- BatteryReading -> Device ----------


def test_leitura_vira_device_com_id_igual_a_chave():
    d = bu.reading_to_device(V9)
    assert d == Device("mchose_v9", "MCHOSE V9 PRO", 80, False, "2.4 GHz", True, "headset")
    assert bu.reading_to_device(X11).charging is True
    bt = bu.reading_to_device(GM2)
    assert (bt.id, bt.via, bt.kind) == ("bt:aabbccddeeff", "Bluetooth", "")


def test_so_vira_device_quem_responde_com_percentual():
    assert bu.reading_to_device(F75) is None  # standby sem percentual
    standby = replace(F75, percent=40)
    assert bu.reading_to_device(standby) is None  # dormindo: o Monitor marca como dormindo
    for state in ("waiting", "disconnected"):
        assert bu.reading_to_device(replace(V9, state=state)) is None
    assert bu.reading_to_device(replace(V9, percent=None)) is None
    assert bu.reading_to_device(replace(V9, connected=False)) is None
    assert [d.id for d in bu.readings_to_devices([V9, F75, X11])] == ["mchose_v9", "xenta"]


def test_cheio_conta_como_ligado():
    assert bu.reading_to_device(replace(V9, percent=100, state="full")).level == 100


# ---------- chave do Bluetooth: MAC, não nome ----------


def _bt_leitura(nome):
    from unittest.mock import Mock

    from desk_ctrl import battery_bt as bt

    parent = r"BTHENUM\DEV_112233445566\8&0123456&0&BLUETOOTHDEVICE_112233445566"
    headset = (
        r"BTHENUM\{0000111E-0000-1000-8000-00805F9B34FB}_LOCALMFG&0046"
        r"\B&0123456&0&112233445566_C00000000"
    )

    def props(percent):
        values = {
            bt.DEVPKEY_Device_IsConnected.pid: 255,
            bt.DEVPKEY_Device_FriendlyName.pid: nome,
            bt.DEVPKEY_NAME.pid: None,
        }

        def read(key, expected_type):
            if key is bt.DEVPKEY_Device_ContainerId:
                return "11111111-2222-3333-4444-555555555555"
            if key is bt.DEVPKEY_Bluetooth_Battery:
                return percent
            return values[key.pid]

        return Mock(side_effect=read)

    nodes = {"BTHENUM": [(parent, props(None)), (headset, props(70))]}
    reader = bt.BluetoothBatteryReader(enumerate_devices=lambda name: nodes.get(name, []))
    return reader.list_connected()


def test_chave_do_bluetooth_usa_o_mac_e_nao_o_nome():
    antes = _bt_leitura("Fone A")
    depois = _bt_leitura("Outro nome")  # o usuário renomeou o aparelho no Windows
    assert [r.name for r in antes] == ["Fone A"]
    assert [r.key for r in antes] == ["bt:112233445566"]
    assert [r.key for r in depois] == ["bt:112233445566"]  # o id não muda com o nome


# ---------- apelido e ícone no painel ----------


def test_exibicao_aplica_apelido_e_icone_sem_mexer_na_chave():
    shown = bu.display_readings(
        (V9, GM2, X11), {"mchose_v9": "Mouse da mesa"}, {"bt:aabbccddeeff": "speaker"}
    )
    assert [r.key for r in shown] == ["mchose_v9", "bt:aabbccddeeff", "xenta"]
    assert shown[0].name == "Mouse da mesa" and shown[0].source == "mchose"
    assert shown[1].name == "thinkplus-GM2 pro" and shown[1].source == "speaker"
    assert shown[2] == X11
    assert V9.name == "MCHOSE V9 PRO"  # a leitura original não muda


# ---------- AK820: só o Sonix, nunca o X11 ----------


class FakeHandle:
    def __init__(self, reply):
        self.reply = reply

    def write(self, data):
        return True

    def read(self, size, timeout_ms):
        return self.reply

    def close(self):
        pass


class FakeBackend:
    """Backend com o receptor 1D57:FA60 (X11) e o teclado 05AC:024F (AK820)."""

    def __init__(self):
        self.opened = []

    def collections(self):
        return [
            HidCollection("x11", 0x1D57, 0xFA60, 0x000A, 0, 5, 0, "inst"),
            HidCollection("ak", 0x05AC, 0x024F, 0xFF60, 0x61, 33, 33, ""),
        ]

    def open(self, path):
        self.opened.append(path)
        if path == "x11":
            return FakeHandle(bytes([0x03, 0x55, 0x40, 0x01, 33]))
        return FakeHandle(bytes([0x00, 0x20, 0x01, 0x00, 61]) + bytes(28))


def test_hid_so_com_sonix_nao_abre_o_receptor_do_x11():
    backend = FakeBackend()
    hid_battery.read_hid_devices(backend, protocols={hid_battery.SONIX})
    assert "x11" not in backend.opened
    assert backend.opened == ["ak"]


def test_read_ak820_usa_so_o_protocolo_sonix(monkeypatch):
    seen = {}

    def fake(backend=None, protocols=None):
        seen["protocols"] = protocols
        return [Device("sonix:05AC:024F", "AJAZZ AK820 MAX", 61, via="2.4 GHz", kind="keyboard")]

    monkeypatch.setattr(bu, "read_hid_devices", fake)
    assert [d.id for d in bu.read_ak820()] == ["sonix:05AC:024F"]
    assert seen["protocols"] == {hid_battery.SONIX}


class FakeBase:
    """Faz as vezes do BatteryManager: o leitor do desk-ctrl, dono do X11."""

    def __init__(self, readings=(V9, X11)):
        self.readings = tuple(readings)
        self.started = self.stopped = 0
        self.refreshes = 0

    def start(self, callback):
        self.started += 1
        self.callback = callback

    def stop(self):
        self.stopped += 1

    def refresh_on_demand(self):
        self.refreshes += 1
        return self.readings

    def current_readings(self):
        return self.readings


def ak_device(level=61):
    return Device("sonix:05AC:024F", "AJAZZ AK820 MAX", level, via="2.4 GHz", kind="keyboard")


def test_x11_aparece_uma_vez_so_vindo_do_leitor_do_desk_ctrl(monkeypatch):
    # O leitor do HID do BatteryHub, se fosse chamado inteiro, devolveria o X11 de novo.
    monkeypatch.setattr(bu, "read_hid_devices", lambda backend=None, protocols=None: [ak_device()])
    ak = bu.Ak820Source(bu.read_ak820, min_gap_s=0)
    batteries = bu.UnifiedBatteries(FakeBase(), ak)
    ak.read_now()
    keys = [r.key for r in batteries.current_readings()]
    assert keys == ["mchose_v9", "xenta", "sonix:05AC:024F"]
    assert sum(k.startswith("xenta") for k in keys) == 1


def test_nenhum_caminho_usa_o_read_all_do_battery_hub(monkeypatch):
    import desk_ctrl.battery as battery

    def proibido(*a, **k):
        raise AssertionError("read_all lê o mesmo hardware que o BatteryManager")

    monkeypatch.setattr(battery, "read_all", proibido)
    monkeypatch.setattr(bu, "read_hid_devices", lambda backend=None, protocols=None: [ak_device()])
    batteries = bu.UnifiedBatteries(FakeBase(), bu.Ak820Source(bu.read_ak820, min_gap_s=0))
    batteries.ak820.read_now()
    batteries.refresh_on_demand()
    assert len(batteries.current_readings()) == 3


def test_leitura_do_ak820_vira_bateria_do_painel():
    ak = bu.Ak820Source(lambda: [ak_device(61)], min_gap_s=0)
    ak.read_now()
    r = ak.current()
    assert (r.key, r.name, r.percent, r.state, r.connected, r.source) == (
        "sonix:05AC:024F",
        "AJAZZ AK820 MAX",
        61,
        "battery",
        True,
        "ak820",
    )


def test_ak820_que_some_fica_como_standby_com_o_ultimo_valor():
    saidas = [[ak_device(61)], []]
    relogio = [100.0]
    # `present` fixo: sem ele o teste consulta o USB de verdade e só passa com o receptor ligado.
    ak = bu.Ak820Source(
        lambda: saidas.pop(0), min_gap_s=0, clock=lambda: relogio[0], present=lambda: True
    )
    ak.read_now()
    relogio[0] += 30
    ak.read_now()
    r = ak.current()
    assert (r.percent, r.state, r.connected) == (61, "standby", False)
    assert bu.reading_to_device(r) is None


# ---------- falha ou lentidão do AK820 não afeta os outros ----------


def test_falha_do_ak820_nao_derruba_os_outros():
    def quebra():
        raise OSError("hid.dll caiu")

    ak = bu.Ak820Source(quebra, min_gap_s=0)
    batteries = bu.UnifiedBatteries(FakeBase(), ak)
    ak.read_now()  # não levanta
    assert batteries.refresh_on_demand() == (V9, X11)
    assert [r.key for r in batteries.current_readings()] == ["mchose_v9", "xenta"]


def test_ak820_lento_nao_atrasa_atualizar_baterias():
    solta = threading.Event()
    entrou = threading.Event()

    def lento():
        entrou.set()
        solta.wait(5)
        return [ak_device()]

    ak = bu.Ak820Source(lento, min_gap_s=0, interval_s=lambda: 3600)
    base = FakeBase()
    batteries = bu.UnifiedBatteries(base, ak)
    avisos = []
    batteries.start(lambda: avisos.append(1))
    try:
        assert entrou.wait(2)
        inicio = time.monotonic()
        resultado = batteries.refresh_on_demand()
        assert time.monotonic() - inicio < 0.5
        assert resultado == (V9, X11)
        assert avisos == []  # o AK820 ainda não terminou; ninguém foi avisado à toa
        solta.set()
        assert espera(lambda: avisos)  # terminou: avisa uma vez que há dado novo
        assert [r.key for r in batteries.current_readings()][-1] == "sonix:05AC:024F"
    finally:
        solta.set()
        batteries.stop()


def test_ak820_nao_le_mais_que_uma_vez_por_intervalo_minimo():
    chamadas = []
    relogio = [100.0]

    def le():
        chamadas.append(1)
        return [ak_device()]

    ak = bu.Ak820Source(le, min_gap_s=10, clock=lambda: relogio[0])
    ak.read_now()
    assert ak.due() is False
    relogio[0] += 9
    assert ak.due() is False
    relogio[0] += 2
    assert ak.due() is True
    assert len(chamadas) == 1


def test_intervalo_curto_vale_para_o_ak820_so_enquanto_ele_responde():
    relogio, respostas = [100.0], [[ak_device()], []]
    ak = bu.Ak820Source(
        lambda: respostas.pop(0), interval_s=lambda: 1, clock=lambda: relogio[0]
    )
    ak.read_now()
    relogio[0] += 1
    assert ak.due() is True
    relogio[0] += 20
    ak.read_now()  # dormiu: volta a esperar os 10 segundos
    relogio[0] += 5
    assert ak.due() is False
    relogio[0] += 5
    assert ak.due() is True


def test_leitura_de_fundo_nao_insiste_com_quem_dorme():
    from types import SimpleNamespace

    from desk_ctrl.battery_common import BatteryManager, BatteryReading

    pedidos = []

    def aparelho(nome, acordado):
        def le():
            pedidos.append(nome)
            estado = "battery" if acordado else "standby"
            return BatteryReading(nome, nome, 50, estado, acordado, nome)

        return SimpleNamespace(read_battery=le, present=lambda: True)

    vazio = SimpleNamespace(list_connected=lambda: ())
    mouse = SimpleNamespace(current_readings=lambda: ())
    base = BatteryManager(aparelho("v9", True), mouse, aparelho("f75", False), vazio, vazio)
    base.refresh_on_demand()
    base.poll()
    assert pedidos == ["v9", "f75", "v9"]
    base.refresh_on_demand()  # pedido do usuário chama todos
    assert pedidos[3:] == ["v9", "f75"]


def test_stop_encerra_a_thread_do_ak820_e_a_base():
    base = FakeBase()
    ak = bu.Ak820Source(lambda: [ak_device()], min_gap_s=0, interval_s=lambda: 3600)
    batteries = bu.UnifiedBatteries(base, ak)
    batteries.start(lambda: None)
    assert espera(lambda: ak.thread is not None and ak.thread.is_alive())
    thread = ak.thread
    batteries.stop()
    assert not thread.is_alive()
    assert base.started == 1 and base.stopped == 1


def test_primeira_leitura_libera_quem_espera_mesmo_se_a_base_falhar():
    class Quebrada(FakeBase):
        def refresh_on_demand(self):
            raise OSError("sem hardware")

    batteries = bu.UnifiedBatteries(Quebrada(), bu.Ak820Source(lambda: [], min_gap_s=0))
    with pytest.raises(OSError):
        batteries.refresh_on_demand()
    assert batteries.first_refresh.is_set()
