from datetime import datetime

from desk_ctrl.alerts import Alert, AlertTracker
from desk_ctrl.battery import Device
from desk_ctrl.monitor import DeviceStatus

NOW = datetime(2026, 11, 29, 20, 30)


def st(id_: str, level: int, asleep: bool = False, charging: bool = False, name: str = "Mouse"):
    return DeviceStatus(Device(id_, name, level, charging=charging), NOW, asleep)


def test_nao_avisa_acima_do_limite():
    assert AlertTracker().check([st("A", 21)], 20) == []


def test_avisa_ao_chegar_no_limite_ou_abaixo():
    tracker = AlertTracker()
    assert [a.device.id for a in tracker.check([st("A", 20)], 20)] == ["A"]
    assert [a.device.id for a in AlertTracker().check([st("A", 5)], 20)] == ["A"]


def test_avisa_uma_vez_so_enquanto_continua_baixo():
    tracker = AlertTracker()
    assert len(tracker.check([st("A", 20)], 20)) == 1
    assert tracker.check([st("A", 19)], 20) == []
    assert tracker.check([st("A", 15)], 20) == []


def test_rearma_depois_de_passar_do_limite():
    tracker = AlertTracker()
    assert len(tracker.check([st("A", 20)], 20)) == 1
    assert tracker.check([st("A", 21)], 20) == []  # recarregou acima: rearmou
    assert len(tracker.check([st("A", 18)], 20)) == 1  # caiu de novo: avisa de novo


def test_nao_rearma_enquanto_ficar_no_limite():
    tracker = AlertTracker()
    tracker.check([st("A", 20)], 20)
    assert tracker.check([st("A", 20)], 20) == []


def test_dormindo_nao_avisa_nem_rearma():
    tracker = AlertTracker()
    assert tracker.check([st("A", 10, asleep=True)], 20) == []  # leitura velha
    assert len(tracker.check([st("A", 10)], 20)) == 1
    assert tracker.check([st("A", 90, asleep=True)], 20) == []  # velha: não rearma
    assert tracker.check([st("A", 10)], 20) == []


def test_carregando_nao_avisa_e_avisa_depois_se_continuar_baixo():
    tracker = AlertTracker()
    assert tracker.check([st("A", 10, charging=True)], 20) == []
    assert len(tracker.check([st("A", 12)], 20)) == 1


def test_dispositivos_sao_independentes():
    tracker = AlertTracker()
    alerts = tracker.check([st("A", 10, name="Mouse"), st("B", 80), st("C", 15, name="Fone")], 20)
    assert [a.device.name for a in alerts] == ["Mouse", "Fone"]
    assert tracker.check([st("A", 10), st("B", 5), st("C", 15)], 20)[0].device.id == "B"


def test_usa_o_limite_atual_a_cada_chamada():
    tracker = AlertTracker()
    assert tracker.check([st("A", 30)], 20) == []
    assert len(tracker.check([st("A", 30)], 35)) == 1  # o usuário subiu o limite


def test_texto_do_alerta():
    alert = Alert(Device("A", "AK820 MAX-3", 18), 20)
    assert alert.title == "Bateria baixa"
    assert alert.text == "AK820 MAX-3: 18% (limite 20%)"
