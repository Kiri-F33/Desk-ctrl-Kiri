from datetime import datetime, timedelta

from desk_ctrl.battery import Device
from desk_ctrl.monitor import FORGET_AFTER, MAX_DEVICES, Monitor, last_seen_text

T1 = datetime(2026, 11, 29, 21, 0)
T2 = datetime(2026, 11, 29, 21, 5)
MOUSE = Device("xenta:FA60", "Attack Shark X11", 32, via="2.4 GHz")
TECLADO = Device("sonix:05AC:024F", "AJAZZ AK820 MAX", 21, via="2.4 GHz")


def test_novos_e_atualizacao():
    m = Monitor()
    m.update([MOUSE, TECLADO], T1)
    m.update([Device(MOUSE.id, MOUSE.name, 30, via="2.4 GHz"), TECLADO], T2)
    s = m.statuses()
    assert [x.device.name for x in s] == ["Attack Shark X11", "AJAZZ AK820 MAX"]
    assert s[0].device.level == 30 and s[0].last_seen == T2 and not s[0].asleep


def test_ausente_fica_dormindo_com_ultima_leitura():
    m = Monitor()
    m.update([MOUSE, TECLADO], T1)
    m.update([TECLADO], T2)
    mouse = m.statuses()[0]
    assert mouse.asleep and mouse.device.level == 32 and mouse.last_seen == T1
    m.update([MOUSE], T2)
    assert not m.statuses()[0].asleep


def test_ocultar_dormindo_e_esquecer():
    m = Monitor()
    m.update([MOUSE, TECLADO], T1)
    m.update([TECLADO], T2)
    assert [x.device.id for x in m.statuses(show_asleep=False)] == [TECLADO.id]
    m.forget(MOUSE.id)
    assert len(m.statuses()) == 1


def test_mark_all_asleep_mantem_ultima_leitura_e_diz_se_mudou():
    m = Monitor()
    m.update([MOUSE, TECLADO], T1)
    assert m.mark_all_asleep(T2) is True
    assert all(s.asleep and s.last_seen == T1 for s in m.statuses())
    assert [s.device.level for s in m.statuses()] == [32, 21]
    assert m.mark_all_asleep(T2) is False  # já estavam dormindo
    assert Monitor().mark_all_asleep(T2) is False  # nada conhecido


def test_dormindo_ha_menos_de_24h_continua_na_lista():
    m = Monitor()
    m.update([MOUSE, TECLADO], T1)
    m.update([TECLADO], T1 + timedelta(hours=23, minutes=59))
    mouse = m.statuses()[0]
    assert mouse.device.id == MOUSE.id and mouse.asleep


def test_dormindo_ha_24h_sai_da_lista_e_reaparece_no_fim():
    m = Monitor()
    m.update([MOUSE, TECLADO], T1)
    m.update([TECLADO], T2)  # o app nota que o mouse dormiu em T2
    m.update([TECLADO], T2 + FORGET_AFTER - timedelta(minutes=1))
    assert [s.device.id for s in m.statuses()] == [MOUSE.id, TECLADO.id]
    m.update([TECLADO], T2 + FORGET_AFTER)
    assert [s.device.id for s in m.statuses()] == [TECLADO.id]
    # Volta a responder: reaparece, agora no fim da ordem.
    m.update([MOUSE, TECLADO], T2 + FORGET_AFTER + timedelta(minutes=5))
    assert [s.device.id for s in m.statuses()] == [TECLADO.id, MOUSE.id]
    assert not any(s.asleep for s in m.statuses())


def test_hibernacao_longa_nao_apaga_a_lista_ao_acordar():
    m = Monitor()
    m.update([MOUSE, TECLADO], T1)
    acordou = T1 + timedelta(days=2)  # PC hibernou: nenhuma leitura nesse tempo
    m.update([TECLADO], acordou)
    mouse = m.statuses()[0]
    assert mouse.device.id == MOUSE.id and mouse.asleep and mouse.last_seen == T1
    m.update([TECLADO], acordou + FORGET_AFTER - timedelta(minutes=1))
    assert len(m.statuses()) == 2
    m.update([TECLADO], acordou + FORGET_AFTER)
    assert [s.device.id for s in m.statuses()] == [TECLADO.id]


def test_sem_vaga_quem_responde_tem_prioridade_sobre_dormindo():
    m = Monitor()
    for i in range(MAX_DEVICES):  # id0..id6, cada um visto um minuto depois do anterior
        m.update([Device(f"id{i}", f"D{i}", 50)], T1 + timedelta(minutes=i))
    novo = Device("novo", "Novo", 10)  # por exemplo, um que voltou depois de esquecido
    m.update([novo], T1 + timedelta(hours=1))
    ids = [s.device.id for s in m.statuses()]
    # Os 7 antigos dormem; sai o de leitura mais antiga (id0) e o novo entra no fim.
    assert ids == ["id1", "id2", "id3", "id4", "id5", "id6", "novo"]
    assert len(ids) == MAX_DEVICES


def test_dormir_de_novo_recomeca_a_contagem():
    m = Monitor(forget_after=timedelta(minutes=10))
    m.update([MOUSE, TECLADO], T1)
    m.update([TECLADO], T1 + timedelta(minutes=1))  # mouse dorme
    m.update([MOUSE, TECLADO], T1 + timedelta(minutes=2))  # volta
    m.update([TECLADO], T1 + timedelta(minutes=5))  # dorme de novo: conta a partir daqui
    m.update([TECLADO], T1 + timedelta(minutes=14))
    assert [s.device.id for s in m.statuses()] == [MOUSE.id, TECLADO.id]
    m.update([TECLADO], T1 + timedelta(minutes=15))
    assert [s.device.id for s in m.statuses()] == [TECLADO.id]


def test_tempo_de_esquecer_e_injetavel():
    m = Monitor(forget_after=timedelta(minutes=10))
    m.update([MOUSE, TECLADO], T1)
    m.update([TECLADO], T1 + timedelta(minutes=1))  # mouse dorme
    m.update([TECLADO], T1 + timedelta(minutes=11))
    assert [s.device.id for s in m.statuses()] == [TECLADO.id]


def test_mark_all_asleep_tambem_esquece_quem_passou_de_24h():
    m = Monitor()
    m.update([MOUSE, TECLADO], T1)
    m.update([TECLADO], T2)  # mouse dormindo desde T2
    assert m.mark_all_asleep(T2 + FORGET_AFTER) is True  # teclado dorme, mouse sai
    assert [s.device.id for s in m.statuses()] == [TECLADO.id]
    assert m.statuses()[0].asleep
    assert m.mark_all_asleep(T2 + FORGET_AFTER) is False
    # Erros seguidos: o teclado sai quando completa 24 h dormindo.
    assert m.mark_all_asleep(T2 + 2 * FORGET_AFTER) is True
    assert m.statuses() == []


def test_limite_de_dispositivos():
    m = Monitor()
    m.update([Device(f"id{i}", f"D{i}", 50) for i in range(10)], T1)
    assert len(m.statuses()) == MAX_DEVICES == 7


def test_last_seen_text_hoje_e_outro_dia():
    assert last_seen_text(datetime(2026, 11, 29, 8, 5), T1) == "08:05"
    assert last_seen_text(datetime(2026, 11, 28, 23, 59), T1) == "28/11 23:59"
