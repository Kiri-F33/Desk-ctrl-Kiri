"""Quem é ligado aparece e quem é desligado some, sem esperar a próxima leitura completa."""

import threading
from contextlib import contextmanager
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from desk_ctrl import battery_unified as bu
from desk_ctrl import battery_xenta as bx
from desk_ctrl.app import CHECK_CONNECTIONS, DeskCtrlService
from desk_ctrl.battery import Device
from desk_ctrl.battery_common import BatteryManager, BatteryReading
from desk_ctrl.battery_dualsense import (
    DualSenseBatteryReader,
    connected_by_bluetooth,
    decode_dualsense,
)
from desk_ctrl.monitor import Monitor
from desk_ctrl.tray import MenuAction

NOW = datetime(2026, 12, 13, 12, 0)
V9 = BatteryReading("mchose_v9", "MCHOSE V9 PRO", 80, "battery", True, "mchose")


# ---------- DualSense ----------


def report(kind, length, place, status):
    data = bytearray(length)
    data[0], data[place] = kind, status
    return bytes(data)


@pytest.mark.parametrize(
    "status, expected",
    [(0x00, (5, "battery")), (0x07, (75, "battery")), (0x0A, (100, "battery")),
     (0x14, (45, "charging")), (0x29, (100, "full")), (0xF3, (35, "battery"))],
)  # fmt: skip
def test_bateria_do_dualsense(status, expected):
    assert decode_dualsense(report(0x31, 78, 54, status), 78) == expected
    assert decode_dualsense(report(0x01, 64, 53, status), 64) == expected


def test_relatorio_curto_do_bluetooth_nao_tem_bateria():
    assert decode_dualsense(report(0x01, 78, 53, 7), 78) is None
    assert decode_dualsense(b"\x31\x00", 78) is None


def controller_reader(reports, pids=(0x0CE6,), connected=None):
    found = [
        SimpleNamespace(path=f"p{i}", pid=pid, usage_page=1, usage=5, input_len=78)
        for i, pid in enumerate(pids)
    ]

    @contextmanager
    def open_device(path, write):
        assert write is False  # só escuta
        yield SimpleNamespace(read=lambda *_: reports.pop(0) if reports else None)

    return DualSenseBatteryReader(
        lambda vid, pid: found, open_device,
        lambda: len(found) if connected is None else connected,
    ), found  # fmt: skip


def test_controle_aparece_mesmo_sem_a_porcentagem_e_guarda_a_ultima():
    reader, found = controller_reader([None, report(0x31, 78, 54, 6)])
    assert [(r.key, r.percent, r.state) for r in reader.list_connected()] == [
        ("dualsense", None, "waiting")
    ]
    assert reader.list_connected()[0].percent == 65
    assert reader.list_connected()[0].percent == 65  # sem relatório desta vez
    found.clear()
    assert reader.list_connected() == []


def test_desligado_mas_pareado_nao_aparece():
    assert controller_reader([], connected=0)[0].list_connected() == []
    reader, _ = controller_reader([None, report(0x31, 78, 54, 6)], (0x0CE6, 0x0CE6), connected=1)
    assert [(r.key, r.percent) for r in reader.list_connected()] == [("dualsense", 65)]


def test_conta_so_os_controles_conectados():
    nodes = [
        ("BTHENUM\\DEV_101849D2F2E2\\B&1&BLUETOOTHDEVICE_101849D2F2E2", 1),
        ("BTHENUM\\DEV_AAAAAAAAAAAA\\B&1&BLUETOOTHDEVICE_AAAAAAAAAAAA", 1),
        ("BTHENUM\\{00001124-0000-1000-8000-00805F9B34FB}_VID&0002054C_PID&0CE6"
         "\\B&1&0&101849D2F2E2_C00000000", 0),
    ]  # fmt: skip

    def count(*values):
        rows = [(node, lambda *_a, on=on: on) for (node, _), on in zip(nodes, values, strict=True)]
        return connected_by_bluetooth(lambda _enumerator: rows)

    assert count(1, 1, 0) == 1
    assert count(0, 1, 0) == 0


def test_dois_controles():
    reader, _ = controller_reader([], (0x0CE6, 0x0DF2))
    assert [(r.key, r.name) for r in reader.list_connected()] == [
        ("dualsense", "DualSense"), ("dualsense:2", "DualSense Edge 2"),
    ]  # fmt: skip


def test_controle_na_barra_tem_icone_de_controle():
    reading = BatteryReading("dualsense", "DualSense", 65, "battery", True, "controller")
    device = bu.reading_to_device(reading)
    assert (device.kind, device.via) == ("controller", "")


# ---------- barra: sumir x dormir ----------


def test_desconectado_some_e_dormindo_fica():
    fone, mouse = Device("bt:1", "Fone", 100), Device("xenta", "X11", 83)
    monitor = Monitor()
    monitor.update([fone, mouse], NOW, ["xenta", "bt:1"])
    assert [s.device.id for s in monitor.statuses()] == ["xenta", "bt:1"]  # a ordem do painel
    monitor.update([], NOW, ["xenta"])
    assert [(s.device.id, s.asleep) for s in monitor.statuses()] == [("xenta", True)]


# ---------- checagem rápida ----------


def manager(v9=None, present=False):
    mchose, aula = Mock(), Mock()
    mchose.read_battery.return_value, mchose.present.return_value = v9, present
    aula.read_battery.return_value, aula.present.return_value = None, False
    windows = Mock(**{"list_connected.return_value": []})
    xenta = Mock(**{"current_reading.return_value": None})
    return BatteryManager(mchose, xenta, aula, windows, Mock(**{"list_connected.return_value": []}))


def test_checagem_so_pede_a_bateria_de_quem_entrou_ou_saiu():
    made = manager(V9, present=True)
    assert made.check_connections() == (V9,)
    made.check_connections()
    assert made.mchose_reader.read_battery.call_count == 1
    made.mchose_reader.present.return_value = False
    made.mchose_reader.read_battery.return_value = None
    assert made.check_connections() == ()
    made.aula_reader.read_battery.assert_not_called()
    assert made.xenta_monitor.rescan.call_count == 3


def test_ak820_tirado_do_pc_some_e_volta():
    here = [True]
    source = bu.Ak820Source(
        lambda: [Device("sonix:1", "AK820", 60)] if here[0] else [], present=lambda: here[0]
    )
    source.read_now()
    assert source.current().percent == 60
    here[0] = False
    source.check_connection()
    assert source.current() is None
    source.read_now()
    assert source.current() is None
    here[0] = True
    source._wake.clear()
    source.check_connection()
    assert source._wake.is_set()


def test_ak820_desligado_com_o_receptor_no_pc_nao_e_chamado_sem_parar():
    source = bu.Ak820Source(lambda: [], present=lambda: True)
    source.read_now()
    source.check_connection()
    assert not source._wake.is_set()


def test_checagem_nao_descarta_a_leitura_da_bateria():
    """As duas caem no mesmo instante: a leitura periódica tem de sair assim mesmo."""
    service = DeskCtrlService(Mock(), Mock(), Mock(**{"current_readings.return_value": ()}))
    silent = MenuAction("refresh_batteries", "silent")
    for action in (CHECK_CONNECTIONS, CHECK_CONNECTIONS, silent, CHECK_CONNECTIONS):
        service.submit(action)
    queued = [service._queue.get_nowait() for _ in range(service._queue.qsize())]
    assert queued == [CHECK_CONNECTIONS, silent]
    for action in queued:
        service._execute(action)
    service.batteries.check_connections.assert_called_once_with()
    service.batteries.refresh_on_demand.assert_called_once_with()
    service.submit(CHECK_CONNECTIONS)
    assert service._queue.qsize() == 1


def test_aviso_no_painel_dura_o_bastante_para_ler():
    service = DeskCtrlService(Mock(), Mock(), Mock(**{"current_readings.return_value": ()}))
    service.on_state_changed = Mock()
    service._update(status_message="Monitor indisponível")

    def run(action):
        service._queue.put(action)
        service._queue.put(None)
        service._run()
        return service.state.status_message

    assert run(CHECK_CONNECTIONS) == "Monitor indisponível"
    service._message_at -= 10
    assert run(CHECK_CONNECTIONS) == ""


def test_x11_some_com_o_receptor_e_volta_sem_reiniciar():
    collection = SimpleNamespace(
        vid=bx.VID, pid=bx.PID, usage_page=bx.STATUS_USAGE_PAGE, input_len=5, path="p", product=""
    )
    here, unplug, changed = [collection], threading.Event(), threading.Event()

    class Receiver:
        def read(self, *_args, **_kw):
            unplug.wait(5)
            raise OSError("tirado do USB")

    @contextmanager
    def open_device(path, write):
        yield Receiver()

    monitor = bx.XentaPassiveMonitor(lambda *_: list(here), open_device)

    def wait_change():
        assert changed.wait(3)
        changed.clear()
        return monitor.current_reading()

    monitor.start(changed.set)
    try:
        assert wait_change().state == "waiting"
        here.clear()
        unplug.set()
        for _ in range(200):  # o app chama a cada poucos segundos
            monitor.rescan()
            if changed.wait(0.01):
                break
        assert wait_change() is None
        unplug.clear()
        here.append(collection)
        monitor.rescan()
        assert wait_change().state == "waiting"
    finally:
        unplug.set()
        monitor.stop()


def test_limite_de_bateria_baixa_do_painel_e_o_das_configuracoes():
    reading = BatteryReading("xenta", "X11", 25, "battery", True, "xenta")
    assert not bu.display_readings([reading], {}, {})[0].low_battery
    assert bu.display_readings([reading], {}, {}, 30)[0].low_battery


# ---------- AK820: carga deduzida pela subida ----------


def states(levels, step=60.0):
    guess = bu.ChargeGuess()
    return [guess.add(level, i * step) for i, level in enumerate(levels)]


def test_subida_e_carga_e_queda_e_cabo_fora():
    assert states([50, 51, 52, 53, 52, 54, 60, 59, 58]) == [
        False, False, False, True, True, True, True, True, False,
    ]  # fmt: skip


def test_oscilacao_parada_nao_e_carga():
    assert not any(states([63, 64, 64, 63, 62, 63, 64, 63, 62, 61, 62, 61]))


def test_bateria_cheia_deixa_de_carregar_sem_voltar_a_piscar():
    seen = states([97, 98, 100] + [100] * 40)
    assert seen[2] and not seen[-1]
    assert seen.index(False, 2) == 2 + 31


def test_ak820_mostra_carregando_e_esquece_quando_fica_mudo():
    levels = [50, 55, None, 56, None, None, None, 90]
    source = bu.Ak820Source(
        lambda: [Device("sonix:1", "AK820", levels[0])] if levels[0] else [], present=lambda: True
    )
    seen = []
    while levels:
        source.read_now()
        seen.append((source.current().percent, source.current().state))
        levels.pop(0)
    assert seen == [
        (50, "battery"), (55, "charging"), (55, "standby"), (56, "charging"),
        *[(56, "standby")] * 3, (90, "battery"),
    ]  # fmt: skip
