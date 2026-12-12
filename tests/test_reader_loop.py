import threading
from datetime import datetime

import pytest

from desk_ctrl.battery import BatteryReadError, Device
from desk_ctrl.config import Config
from desk_ctrl.monitor import DeviceStatus
from desk_ctrl.reader_loop import ReadLoop

MOUSE = Device("A", "Mouse", 80)
TECLADO = Device("B", "Teclado", 50)


class Harness:
    """Roda o laço com leitor falso e deixa o teste esperar cada rodada.

    Uma rodada com erro pode avisar duas vezes (on_update e depois on_error); o fim da rodada
    só é sinalizado pelo último aviso dela, para o `wait_round` seguinte não voltar antes da hora.
    """

    def __init__(self, readings, cfg=None, clock=None):
        self.readings = list(readings)
        self.updates: list = []
        self.errors: list[str] = []
        self.events: list[str] = []  # ordem dos avisos: "update" / "error"
        self._reading_failed = False
        self.round_done = threading.Event()
        cfg = cfg or Config(interval_s=3600)
        self.loop = ReadLoop(
            lambda: cfg,
            on_update=self._on_update,
            on_error=self._on_error,
            reader=self._read,
            clock=clock or (lambda: datetime(2026, 11, 29, 12, 0)),
        )

    def _read(self):
        item = self.readings.pop(0)
        self._reading_failed = isinstance(item, Exception)
        if self._reading_failed:
            raise item
        return item

    def _on_update(self, statuses):
        self.updates.append(statuses)
        self.events.append("update")
        if not self._reading_failed:  # com erro, quem fecha a rodada é o on_error
            self.round_done.set()

    def _on_error(self, message):
        self.errors.append(message)
        self.events.append("error")
        self.round_done.set()

    def wait_round(self):
        assert self.round_done.wait(5), "o laço não terminou a rodada"
        self.round_done.clear()


def test_primeira_leitura_avisa_dispositivos():
    h = Harness([[MOUSE, TECLADO]])
    h.loop.start()
    try:
        h.wait_round()
    finally:
        h.loop.stop()
    assert [s.device.name for s in h.updates[0]] == ["Mouse", "Teclado"]
    assert not any(s.asleep for s in h.updates[0])


def test_refresh_now_marca_ausente_como_dormindo():
    h = Harness([[MOUSE, TECLADO], [MOUSE]])
    h.loop.start()
    try:
        h.wait_round()
        h.loop.refresh_now()
        h.wait_round()
    finally:
        h.loop.stop()
    by_name = {s.device.name: s for s in h.updates[1]}
    assert not by_name["Mouse"].asleep
    assert by_name["Teclado"].asleep


def test_mostrar_dormindo_desligado_esconde_ausentes():
    h = Harness([[MOUSE, TECLADO], [MOUSE]], Config(interval_s=3600, show_asleep=False))
    h.loop.start()
    try:
        h.wait_round()
        h.loop.refresh_now()
        h.wait_round()
    finally:
        h.loop.stop()
    assert [s.device.name for s in h.updates[1]] == ["Mouse"]


def test_erro_de_leitura_vai_para_on_error_e_o_laco_continua():
    h = Harness([BatteryReadError("falhou"), [MOUSE]])
    h.loop.start()
    try:
        h.wait_round()
        h.loop.refresh_now()
        h.wait_round()
    finally:
        h.loop.stop()
    assert h.errors == ["falhou"]
    assert [s.device.name for s in h.updates[0]] == ["Mouse"]


def test_erro_depois_de_leitura_boa_marca_tudo_como_dormindo():
    h = Harness([[MOUSE, TECLADO], BatteryReadError("falhou"), BatteryReadError("de novo")])
    h.loop.start()
    try:
        h.wait_round()
        h.loop.refresh_now()
        h.wait_round()
        h.loop.refresh_now()
        h.wait_round()
    finally:
        h.loop.stop()
    assert (
        len(h.updates) == 2
    )  # boa + uma só atualização por causa do erro (a segunda não muda nada)
    assert all(s.asleep for s in h.updates[1])
    assert [s.device.level for s in h.updates[1]] == [80, 50]
    assert h.errors == ["falhou", "de novo"]
    # on_update antes de on_error: o painel troca a mensagem ao receber a lista, e o erro
    # tem de ficar por cima.
    assert h.events == ["update", "update", "error", "error"]


def test_erro_com_mostrar_dormindo_desligado_esvazia_a_lista():
    h = Harness([[MOUSE], BatteryReadError("falhou")], Config(interval_s=3600, show_asleep=False))
    h.loop.start()
    try:
        h.wait_round()
        h.loop.refresh_now()
        h.wait_round()
    finally:
        h.loop.stop()
    assert h.updates[1] == []


def _clock(*times):
    """Relógio que devolve os horários em ordem e depois repete o último (nunca levanta)."""
    pending = list(times)
    return lambda: pending.pop(0) if len(pending) > 1 else pending[0]


def test_erro_ao_acordar_de_hibernacao_longa_mantem_dormindo():
    # Última leitura boa no dia 29; o PC hiberna e a primeira leitura do dia 1º falha.
    clock = _clock(datetime(2026, 11, 29, 12, 0), datetime(2026, 12, 1, 12, 0))
    h = Harness([[MOUSE, TECLADO], BatteryReadError("falhou")], clock=clock)
    h.loop.start()
    try:
        h.wait_round()
        h.loop.refresh_now()
        h.wait_round()
    finally:
        h.loop.stop()
    # As 24 h contam de quando o app notou que dormiram (agora), não da última leitura.
    assert [s.device.name for s in h.updates[1]] == ["Mouse", "Teclado"]
    assert all(s.asleep for s in h.updates[1])
    assert h.errors == ["falhou"]


def test_erros_por_24h_seguidas_esquecem_os_dispositivos():
    clock = _clock(
        datetime(2026, 11, 29, 12, 0), datetime(2026, 11, 29, 12, 5), datetime(2026, 11, 30, 12, 5)
    )
    h = Harness(
        [[MOUSE, TECLADO], BatteryReadError("falhou"), BatteryReadError("de novo")], clock=clock
    )
    h.loop.start()
    try:
        h.wait_round()
        h.loop.refresh_now()
        h.wait_round()
        h.loop.refresh_now()
        h.wait_round()
    finally:
        h.loop.stop()
    assert len(h.updates[1]) == 2  # 12:05: dormiram
    assert h.updates[2] == []  # 24 h dormindo: saíram da lista
    assert h.errors == ["falhou", "de novo"]


def test_stop_encerra_a_thread():
    h = Harness([[MOUSE]])
    h.loop.start()
    h.wait_round()
    h.loop.stop()
    assert h.loop._thread is not None and not h.loop._thread.is_alive()


# --- Parada pedida no meio de uma leitura ---


@pytest.mark.parametrize("second", [[MOUSE], BatteryReadError("falhou")])
def test_leitura_que_termina_depois_do_stop_nao_avisa_ninguem(second):
    first_done, reading, release = threading.Event(), threading.Event(), threading.Event()
    calls: list = []

    def reader() -> list[Device]:
        if not first_done.is_set():
            return [MOUSE]  # leitura boa: no erro seguinte há quem marcar como dormindo
        reading.set()
        release.wait(5)
        if isinstance(second, Exception):
            raise second
        return second

    def on_update(statuses: list[DeviceStatus]) -> None:
        calls.append(statuses)
        first_done.set()

    loop = ReadLoop(lambda: Config(interval_s=3600), on_update, calls.append, reader=reader)
    loop.start()
    assert first_done.wait(5)
    loop.refresh_now()
    assert reading.wait(5)
    loop.stop(timeout=0.05)
    assert loop._thread is not None and loop._thread.is_alive()  # a leitura ainda está presa
    release.set()
    loop._thread.join(5)
    assert not loop._thread.is_alive()
    assert len(calls) == 1  # só o aviso de antes do stop


def test_stop_entre_os_dois_avisos_do_erro_corta_o_segundo():
    calls: list = []

    def on_update(statuses: list[DeviceStatus]) -> None:
        calls.append(statuses)
        if len(calls) == 2:
            loop._stop.set()

    readings = [[MOUSE], BatteryReadError("falhou")]
    loop = ReadLoop(lambda: Config(), on_update, calls.append, reader=lambda: _next(readings))
    loop._read_once()
    loop._read_once()
    assert len(calls) == 2 and "falhou" not in calls


def _next(readings: list) -> list[Device]:
    item = readings.pop(0)
    if isinstance(item, Exception):
        raise item
    return item


@pytest.mark.parametrize("reading", [[MOUSE], BatteryReadError("falhou")])
def test_runtime_error_do_qt_depois_da_parada_nao_vaza_da_thread(reading, monkeypatch):
    leaked: list = []
    monkeypatch.setattr(threading, "excepthook", lambda args: leaked.append(args.exc_value))

    def qt_gone(_value: object) -> None:
        loop._stop.set()  # a parada chega entre a checagem e o aviso
        loop._wake.set()  # como o stop() faz; aqui não dá para chamá-lo (a thread se esperaria)
        raise RuntimeError("Signal source has been deleted")

    readings = [reading]
    loop = ReadLoop(lambda: Config(), qt_gone, qt_gone, reader=lambda: _next(readings))
    loop.start()
    loop._thread.join(5)
    assert not loop._thread.is_alive()
    assert leaked == []


@pytest.mark.parametrize("reading", [[MOUSE], BatteryReadError("falhou")])
def test_runtime_error_sem_parada_pedida_continua_aparecendo(reading):
    def broken(_value: object) -> None:
        raise RuntimeError("defeito de verdade")

    readings = [reading]
    loop = ReadLoop(lambda: Config(), broken, broken, reader=lambda: _next(readings))
    with pytest.raises(RuntimeError, match="defeito de verdade"):
        loop._read_once()


def test_outro_erro_depois_da_parada_nao_e_engolido():
    def broken(_value: object) -> None:
        loop._stop.set()
        raise ValueError("defeito de verdade")

    loop = ReadLoop(lambda: Config(), broken, broken, reader=lambda: [MOUSE])
    with pytest.raises(ValueError, match="defeito de verdade"):
        loop._read_once()


@pytest.mark.parametrize("fails", [False, True])
def test_marcar_mostrar_dormindo_no_meio_da_leitura_ja_vale(fails):
    cfg = Config(show_asleep=False)
    updates: list[list[DeviceStatus]] = []

    def reader() -> list[Device]:
        cfg.show_asleep = True  # o usuário salva com a leitura em andamento
        if fails:
            raise BatteryReadError("falhou")
        return [MOUSE]

    loop = ReadLoop(lambda: cfg, updates.append, lambda _m: None, lambda: [MOUSE, TECLADO])
    loop._read_once()
    loop._reader = reader
    loop._read_once()
    assert [(s.device.id, s.asleep) for s in updates[-1]] == [("A", fails), ("B", True)]
