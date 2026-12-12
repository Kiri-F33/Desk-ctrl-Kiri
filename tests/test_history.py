import csv
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from desk_ctrl.battery import Device
from desk_ctrl.history import (
    HEADER,
    LEGACY_TSV,
    HistoryRecorder,
    HistoryStore,
    Sample,
    import_legacy_once,
    import_tsv,
    start_history,
)
from desk_ctrl.monitor import DeviceStatus

NOW = datetime(2026, 11, 29, 20, 0, 0)


@pytest.fixture
def store(tmp_path):
    return HistoryStore(tmp_path / "historico.csv")


def sample(minutes_ago=0, id_="A", name="Mouse", level=80, charging=False):
    return Sample(NOW - timedelta(minutes=minutes_ago), id_, name, level, charging)


def status(level=80, id_="A", name="Mouse", minutes_ago=0, asleep=False):
    return DeviceStatus(Device(id_, name, level), NOW - timedelta(minutes=minutes_ago), asleep)


# --- CSV ----------------------------------------------------------------------------------


def test_csv_ida_e_volta_com_virgula_e_emoji_no_nome(store):
    rows = [sample(5, name='Fone, "grande" 🎸', level=42, charging=True), sample(0, level=41)]
    store.append(rows)
    assert store.read() == rows


def test_csv_tem_cabecalho_legivel_e_bom_so_na_criacao(store):
    store.append([sample(10)])
    store.append([sample(5)])
    raw = store.path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")  # BOM: o Excel abre em UTF-8
    assert raw.count(b"\xef\xbb\xbf") == 1  # e não se repete no append
    with store.path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows[0] == HEADER
    assert len(rows) == 3


def test_read_sem_arquivo_devolve_vazio(store):
    assert store.read() == []
    assert store.last_samples() == {}


def test_read_ignora_linhas_ruins_e_ordena_por_tempo(store):
    store.append([sample(0), sample(30)])
    with store.path.open("a", encoding="utf-8", newline="") as handle:
        handle.write("lixo\n")
        handle.write("2026-11-29T19:00:00,A,Mouse,150,0\n")  # nível fora de 0-100
        handle.write("data-ruim,A,Mouse,50,0\n")
        handle.write("2026-11-29T19:10:00,A,Mouse,abc,0\n")
    assert [s.time for s in store.read()] == [NOW - timedelta(minutes=30), NOW]


def test_read_since_filtra(store):
    store.append([sample(120), sample(30), sample(0)])
    assert len(store.read(since=NOW - timedelta(minutes=60))) == 2


def test_last_samples_guarda_a_mais_recente_de_cada_dispositivo(store):
    store.append([sample(10, "A", level=70), sample(5, "B", level=50), sample(0, "A", level=65)])
    last = store.last_samples()
    assert last["A"].level == 65
    assert last["B"].level == 50


def test_prune_remove_so_o_antigo(store):
    store.append([sample(60 * 24 * 40), sample(60 * 24 * 5), sample(0)])
    assert store.prune(NOW, days=30) == 1
    assert len(store.read()) == 2
    assert store.prune(NOW, days=30) == 0
    assert not store.path.with_suffix(".tmp").exists()


@pytest.mark.parametrize(
    "tail",
    [
        b"2026-11-29T19:10:00,A,Mouse,7",  # gravação cortada
        b'2026-11-29T19:10:00,A,"Fone, gr',  # cortada dentro das aspas
        "2026-11-29T19:10:00,A,Fone aç".encode()[:-1],  # cortada no meio de um acento
        b"\x00\x00\x00\x00",
    ],
)
def test_append_depois_de_linha_cortada_nao_perde_a_amostra_nova(store, tail):
    store.append([sample(90, level=80)])
    with store.path.open("ab") as handle:
        handle.write(tail)
    store.append([sample(30, name='Fone, "grande"', level=78)])
    assert [s.level for s in store.read()] == [80, 78]


def test_append_depois_de_csv_sem_quebra_final_guarda_a_linha_antiga_inteira(store):
    old, new = sample(90, level=80, charging=True), sample(30, level=78)
    store.append([old])
    store.path.write_bytes(store.path.read_bytes().rstrip(b"\r\n"))
    store.append([new])
    assert store.read() == [old, new]


@pytest.mark.parametrize("ending", [b"\r\n", b"\n", b"\r"])
def test_append_em_arquivo_bem_terminado_nao_cria_linha_vazia(store, ending):
    store.append([sample(90)])
    store.path.write_bytes(store.path.read_bytes().rstrip(b"\r\n") + ending)
    before = store.path.read_bytes()
    store.append([sample(30)])
    assert store.path.read_bytes() == before + b"2026-11-29T19:30:00,A,Mouse,80,0\r\n"


# --- Gravador -----------------------------------------------------------------------------


def test_grava_a_primeira_leitura(store):
    recorder = HistoryRecorder(store)
    assert recorder.record([status(80)]) == 1
    assert store.read()[0].level == 80


def test_nao_grava_igual_antes_de_15_min_mas_grava_se_mudar(store):
    recorder = HistoryRecorder(store)
    recorder.record([status(80, minutes_ago=20)])
    assert recorder.record([status(80, minutes_ago=10)]) == 0  # igual, só 10 min
    assert recorder.record([status(79, minutes_ago=9)]) == 1  # mudou
    assert recorder.record([status(79, minutes_ago=0)]) == 0  # 9 min desde a última
    assert len(store.read()) == 2


def test_grava_igual_depois_de_15_min(store):
    recorder = HistoryRecorder(store)
    recorder.record([status(80, minutes_ago=30)])
    assert recorder.record([status(80, minutes_ago=10)]) == 1  # 20 min desde a última


def test_grava_quando_so_a_carga_muda(store):
    def reading(minutes_ago: int, charging: bool) -> list[DeviceStatus]:
        device = Device("A", "Mouse", 80, charging=charging)
        return [DeviceStatus(device, NOW - timedelta(minutes=minutes_ago))]

    recorder = HistoryRecorder(store)
    recorder.record(reading(5, False))
    assert recorder.record(reading(4, True)) == 1  # ligou o cabo
    assert recorder.record(reading(3, True)) == 0
    assert recorder.record(reading(2, False)) == 1  # tirou o cabo
    assert [s.charging for s in store.read()] == [False, True, False]


def test_dormindo_nao_grava(store):
    recorder = HistoryRecorder(store)
    assert recorder.record([status(50, asleep=True)]) == 0
    assert store.read() == []


def test_retoma_do_ultimo_dado_gravado_ao_reiniciar(store):
    HistoryRecorder(store).record([status(80, minutes_ago=5)])
    again = HistoryRecorder(store)  # app reiniciado
    assert again.record([status(80, minutes_ago=0)]) == 0
    assert again.record([status(70, minutes_ago=0)]) == 1


def test_erro_de_disco_nao_levanta(store, monkeypatch):
    def boom(_rows):
        raise PermissionError("negado")

    recorder = HistoryRecorder(store)
    monkeypatch.setattr(store, "append", boom)
    assert recorder.record([status(80)]) == 0
    monkeypatch.undo()
    assert recorder.record([status(80)]) == 1  # não marcou como gravado


def _in_days(days: float, level: int = 80, asleep: bool = False) -> list[DeviceStatus]:
    return [DeviceStatus(Device("A", "Mouse", level), NOW + timedelta(days=days), asleep)]


def _spy_prune(store: HistoryStore, monkeypatch: pytest.MonkeyPatch) -> list[datetime]:
    """Registra o `now` de cada poda, sem deixar de podar."""
    calls = []
    real = store.prune
    monkeypatch.setattr(store, "prune", lambda now: (calls.append(now), real(now))[1])
    return calls


def test_app_aberto_por_semanas_poda_o_historico(tmp_path, store):
    _store, recorder = start_history(store, NOW, tmp_path / "nao-existe.tsv")
    for day in range(46):
        assert recorder.record(_in_days(day)) == 1
    times = [s.time for s in store.read()]
    assert times[0] == NOW + timedelta(days=15)  # 45 - 30
    assert times[-1] == NOW + timedelta(days=45)


def test_poda_so_uma_vez_por_dia(store, monkeypatch):
    recorder = HistoryRecorder(store)
    calls = _spy_prune(store, monkeypatch)
    recorder.record(_in_days(0))
    recorder.record(_in_days(0.05))
    assert calls == []  # a partida já podou neste dia
    recorder.record(_in_days(1))
    recorder.record(_in_days(1.05))
    assert calls == [NOW + timedelta(days=1)]


def test_poda_usa_a_leitura_mais_nova_da_rodada(store, monkeypatch):
    recorder = HistoryRecorder(store)
    calls = _spy_prune(store, monkeypatch)
    recorder.record(_in_days(0))
    recorder.record(_in_days(1) + _in_days(0.1))
    assert calls == [NOW + timedelta(days=1)]


def test_relogio_para_tras_nao_poda_e_a_poda_volta_no_dia_seguinte(store, monkeypatch):
    recorder = HistoryRecorder(store)
    calls = _spy_prune(store, monkeypatch)
    recorder.record(_in_days(10))
    recorder.record(_in_days(3))  # o relógio foi acertado para trás
    assert calls == []
    recorder.record(_in_days(4))
    assert calls == [NOW + timedelta(days=4)]


def test_dormindo_e_lista_vazia_nao_podam(store, monkeypatch):
    recorder = HistoryRecorder(store)
    calls = _spy_prune(store, monkeypatch)
    recorder.record([])
    recorder.record(_in_days(0))
    recorder.record(_in_days(9, asleep=True))  # leitura velha não diz que dia é hoje
    assert calls == []


def test_poda_que_nao_consegue_trocar_o_arquivo_nao_deixa_temporario(store, monkeypatch):
    def locked(_self: Path, _target: Path) -> None:
        raise PermissionError("arquivo aberto no Excel")

    store.append([sample(60 * 24 * 40), sample(0)])
    before = store.path.read_bytes()
    monkeypatch.setattr(Path, "replace", locked)
    with pytest.raises(PermissionError):
        store.prune(NOW)
    assert store.path.read_bytes() == before
    assert list(store.path.parent.iterdir()) == [store.path]


def test_erro_na_poda_nao_impede_gravar(store, monkeypatch):
    def boom(_now: datetime) -> int:
        failures.append(1)
        raise PermissionError("arquivo aberto no Excel")

    failures = []
    recorder = HistoryRecorder(store)
    monkeypatch.setattr(store, "prune", boom)
    assert recorder.record(_in_days(0)) == 1
    assert recorder.record(_in_days(1)) == 1
    assert failures == [1]
    assert len(store.read()) == 2


# --- Importação do TSV antigo -------------------------------------------------------------


def _hex(text):
    return text.encode("utf-32-be").hex().upper()


def _tsv_line(when, device_id, level, charging=0):
    return f"{int(when.timestamp())}\t{_hex(device_id)}\t{level}\t{charging}\n"


def test_import_tsv_decodifica_o_formato_antigo(tmp_path, store):
    tsv = tmp_path / "battery_history.tsv"
    tsv.write_text(
        _tsv_line(NOW - timedelta(hours=1), "sonix:05AC:024F", 68)
        + _tsv_line(NOW - timedelta(hours=1), "xenta:FA60", 100, 1)
        + "linha quebrada\n"
        + _tsv_line(NOW - timedelta(days=90), "xenta:FA60", 90),  # fora da retenção
        encoding="utf-8",
    )
    assert import_tsv(tsv, store, now=NOW) == 2
    rows = store.read()
    assert [(r.device_id, r.level, r.charging) for r in rows] == [
        ("sonix:05AC:024F", 68, False),
        ("xenta:FA60", 100, True),
    ]
    assert rows[0].time == NOW - timedelta(hours=1)


def test_import_legacy_once_importa_uma_vez_so(tmp_path, store):
    tsv = tmp_path / "battery_history.tsv"
    tsv.write_text(_tsv_line(NOW - timedelta(hours=1), "xenta:FA60", 100), encoding="utf-8")
    assert import_legacy_once(tsv, store, NOW) == 1
    assert import_legacy_once(tsv, store, NOW) is None
    assert len(store.read()) == 1


def test_import_legacy_once_sem_tsv_nao_marca_como_importado(tmp_path, store):
    missing = tmp_path / "nao-existe.tsv"
    assert import_legacy_once(missing, store, NOW) is None
    missing.write_text(_tsv_line(NOW - timedelta(hours=1), "xenta:FA60", 100), encoding="utf-8")
    assert import_legacy_once(missing, store, NOW) == 1  # apareceu depois: ainda importa


def test_import_da_amostra_real_do_app_antigo(tmp_path):
    if not LEGACY_TSV.exists():
        pytest.skip("amostra do app antigo não está nesta máquina")
    store = HistoryStore(tmp_path / "historico.csv")
    count = import_tsv(LEGACY_TSV, store, now=datetime(2026, 11, 29))
    ids = {s.device_id for s in store.read()}
    assert count == 2  # a linha `bt:{GUID}` fica de fora: o app novo usa o MAC
    assert ids == {"sonix:05AC:024F", "xenta:FA60"}


def test_import_tsv_ignora_id_bluetooth_antigo(tmp_path, store):
    tsv = tmp_path / "battery_history.tsv"
    tsv.write_text(
        _tsv_line(NOW - timedelta(hours=1), "bt:{42E32F55-EA06-5332-915E-3ACB01732574}", 50)
        + _tsv_line(NOW - timedelta(hours=1), "xenta:FA60", 60),
        encoding="utf-8",
    )
    assert import_tsv(tsv, store, now=NOW) == 1
    assert [s.device_id for s in store.read()] == ["xenta:FA60"]


def test_import_tsv_com_bytes_invalidos_ignora_so_a_linha_ruim(tmp_path, store):
    tsv = tmp_path / "battery_history.tsv"
    when = NOW - timedelta(hours=1)
    good = _tsv_line(when, "xenta:FA60", 60)
    epoch = str(int(when.timestamp())).encode("ascii")
    tsv.write_bytes(
        b"\xff\xfe\x00lixo binario\n"
        + epoch
        + b"\t00000078\xe9\t50\t0\n"  # recente, mas o hex do id tem byte que não é UTF-8
        + good.encode("utf-8")
    )
    assert import_tsv(tsv, store, now=NOW) == 1
    assert [s.device_id for s in store.read()] == ["xenta:FA60"]


def test_start_history_com_tsv_corrompido_nao_derruba_a_partida(tmp_path):
    store = HistoryStore(tmp_path / "historico.csv")
    tsv = tmp_path / "antigo.tsv"
    tsv.write_bytes(b"\x80\x81\x82\n" + _tsv_line(NOW, "xenta:FA60", 70).encode("utf-8"))
    _store, recorder = start_history(store, NOW, tsv)
    assert [s.level for s in store.read()] == [70]
    assert recorder is not None


def test_csv_salvo_em_ansi_pelo_excel_nao_derruba(tmp_path, store):
    store.path.write_bytes(
        ",".join(HEADER).encode("utf-8")
        + b"\r\n"
        + "2026-11-29T19:00:00,A,Fone ação,55,0\r\n".encode("cp1252")
    )
    rows = store.read()
    assert [(r.device_id, r.level) for r in rows] == [("A", 55)]
    assert rows[0].name.startswith("Fone a")
    _store, recorder = start_history(store, NOW, tmp_path / "nao-existe.tsv")
    # O gravador retomou da linha em ANSI: mesmo nível 10 min depois não grava de novo.
    assert recorder.record([status(55, id_="A", minutes_ago=50)]) == 0


def test_csv_com_aspa_sem_fechar_e_campo_gigante_perde_so_as_linhas_ruins(tmp_path, store):
    store.append([sample(60 * 24 * 40, level=10), sample(0, level=80)])  # o de 40 dias é podado
    with store.path.open("a", encoding="utf-8", newline="") as handle:
        handle.write('2026-11-29T19:30:00,A,"Fone sem fechar,50,0\n')
        handle.write("x" * 140_000 + "\n")  # passa do limite de campo do módulo csv
        handle.write("2026-11-29T19:45:00,A,Mouse,79,0\n")  # depois do estrago: não se perde
    assert [s.level for s in store.read()] == [10, 79, 80]
    _store, recorder = start_history(store, NOW, tmp_path / "nao-existe.tsv")
    # A poda regravou o arquivo já consertado: sem a linha antiga e sem as estragadas.
    assert [s.level for s in store.read()] == [79, 80]
    assert b"x" * 100 not in store.path.read_bytes()
    assert recorder is not None


def test_import_tsv_repetido_nao_duplica(tmp_path, store):
    tsv = tmp_path / "battery_history.tsv"
    tsv.write_text(
        _tsv_line(NOW - timedelta(hours=2), "xenta:FA60", 61)
        + _tsv_line(NOW - timedelta(hours=1), "xenta:FA60", 60),
        encoding="utf-8",
    )
    assert import_tsv(tsv, store, now=NOW) == 2
    assert import_tsv(tsv, store, now=NOW) == 0
    assert len(store.read()) == 2


def test_marcador_que_falhou_nao_duplica_na_proxima_partida(tmp_path, store, monkeypatch):
    tsv = tmp_path / "battery_history.tsv"
    tsv.write_text(_tsv_line(NOW - timedelta(hours=1), "xenta:FA60", 100), encoding="utf-8")
    real_write_text = Path.write_text

    def marker_fails(self, *args, **kwargs):
        if self.name == "tsv-importado.txt":
            raise PermissionError("negado")
        return real_write_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", marker_fails)
    assert import_legacy_once(tsv, store, NOW) is None  # linhas gravadas, marcador não
    monkeypatch.undo()
    assert import_legacy_once(tsv, store, NOW) == 0  # tenta de novo e não duplica
    assert len(store.read()) == 1
    assert import_legacy_once(tsv, store, NOW) is None  # agora o marcador existe


def test_start_history_poda_importa_e_devolve_gravador(tmp_path):
    store = HistoryStore(tmp_path / "historico.csv")
    store.append([sample(60 * 24 * 40, level=10)])
    tsv = tmp_path / "antigo.tsv"
    tsv.write_text(_tsv_line(NOW - timedelta(hours=2), "xenta:FA60", 77), encoding="utf-8")
    result_store, recorder = start_history(store, NOW, tsv)
    assert result_store is store
    assert [s.level for s in store.read()] == [77]  # o de 40 dias saiu, o do TSV entrou
    assert recorder.record([status(60, id_="xenta:FA60")]) == 1


def test_csv_pequeno_com_aspa_sem_fechar_nao_engole_as_linhas_seguintes(tmp_path, store):
    store.append([sample(30, level=80)])
    with store.path.open("a", encoding="utf-8", newline="") as handle:
        handle.write('2026-11-29T19:40:00,A,"Fone sem fechar,50,0\n')
        handle.write("2026-11-29T19:50:00,A,Mouse,49,0\n")  # seria engolida pela aspa
    assert [s.level for s in store.read()] == [80, 49]


def test_csv_gravado_pelo_app_com_aspas_e_quebra_de_linha_no_nome_continua_legivel(store):
    # O caminho estrito (sem fallback) aceita tudo o que o próprio csv.writer grava.
    rows = [sample(5, name='Fone "pro", edição\nespecial', level=42), sample(0, level=41)]
    store.append(rows)
    assert store.read() == rows
