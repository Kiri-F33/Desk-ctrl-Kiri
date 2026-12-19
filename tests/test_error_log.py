"""Registro de erros: o que ninguém tratou tem de ficar no arquivo, sem encher o disco."""

from __future__ import annotations

import logging
import sys
import threading
from pathlib import Path

import pytest

from desk_ctrl import error_log


@pytest.fixture
def registro(tmp_path: Path):
    path = error_log.setup(tmp_path / "dados" / error_log.LOG_NAME)
    assert path is not None
    yield path
    error_log.shutdown()


def _texto(path: Path) -> str:
    for handler in logging.getLogger().handlers:
        handler.flush()
    return path.read_text(encoding="utf-8")


def test_setup_cria_a_pasta_e_anota_a_versao(registro: Path) -> None:
    from desk_ctrl.identity import APP_VERSION

    assert f"{APP_VERSION} iniciado" in _texto(registro)


def test_o_arquivo_padrao_fica_na_pasta_de_dados() -> None:
    from desk_ctrl.config import app_dir

    assert error_log.log_path() == app_dir() / "desk-ctrl.log"


def test_erro_nao_tratado_vai_para_o_arquivo_com_a_pilha(registro: Path) -> None:
    try:
        raise ValueError("brilho inválido")
    except ValueError:
        sys.excepthook(*sys.exc_info())
    text = _texto(registro)
    assert "CRITICAL" in text and "Erro não tratado" in text
    assert "ValueError: brilho inválido" in text and "Traceback" in text


def test_erro_de_outra_thread_vai_para_o_arquivo(registro: Path) -> None:
    def quebra() -> None:
        raise OSError("hid.dll caiu")

    thread = threading.Thread(target=quebra, name="leitora")
    thread.start()
    thread.join()
    text = _texto(registro)
    assert "thread leitora" in text and "OSError: hid.dll caiu" in text


def test_ctrl_c_nao_e_erro(registro: Path) -> None:
    sys.excepthook(KeyboardInterrupt, KeyboardInterrupt(), None)
    assert "Erro não tratado" not in _texto(registro)


def test_aviso_de_um_modulo_vai_para_o_arquivo(registro: Path) -> None:
    logging.getLogger("desk_ctrl.reader_loop").warning("Leitura das baterias falhou")
    assert "WARNING" in _texto(registro) and "Leitura das baterias falhou" in _texto(registro)


def test_aviso_do_qt_vai_para_o_arquivo(registro: Path) -> None:
    from PySide6.QtCore import qWarning

    qWarning("QWindowsWindow: geometria recusada")
    assert "qt: QWindowsWindow: geometria recusada" in _texto(registro)


def test_erro_repetido_entra_uma_vez_so(registro: Path) -> None:
    logger = logging.getLogger("desk_ctrl.battery_unified")
    for _ in range(50):
        try:
            raise OSError("sem resposta")
        except OSError:
            logger.warning("Leitura do AK820 falhou", exc_info=True)
    assert _texto(registro).count("Leitura do AK820 falhou") == 1


def test_erro_repetido_volta_depois_do_intervalo() -> None:
    relogio = [0.0]
    repeat = error_log.RepeatFilter(clock=lambda: relogio[0])
    record = logging.LogRecord("x", logging.WARNING, "f", 1, "falhou", None, None)
    assert repeat.filter(record) is True
    assert repeat.filter(record) is False
    relogio[0] += error_log.REPEAT_S
    assert repeat.filter(record) is True


def test_erros_diferentes_entram_todos() -> None:
    repeat = error_log.RepeatFilter(clock=lambda: 0.0)
    records = [
        logging.LogRecord("x", logging.WARNING, "f", 1, f"falha {n}", None, None)
        for n in range(error_log._REPEAT_KEYS * 2)
    ]
    assert all(repeat.filter(record) for record in records)
    assert len(repeat._seen) <= error_log._REPEAT_KEYS


def test_o_arquivo_roda_antes_de_crescer_demais(registro: Path) -> None:
    logger = logging.getLogger("desk_ctrl.teste")
    line = "x" * 1000
    for n in range(2 * error_log.MAX_BYTES // 1000):
        logger.warning("%s %s", n, line)
    files = sorted(p.name for p in registro.parent.glob(f"{error_log.LOG_NAME}*"))
    assert files == [error_log.LOG_NAME, f"{error_log.LOG_NAME}.1", f"{error_log.LOG_NAME}.2"]
    assert all(
        (registro.parent / name).stat().st_size <= error_log.MAX_BYTES + 2000 for name in files
    )


def test_pasta_que_nao_aceita_arquivos_nao_impede_o_app_de_abrir(tmp_path: Path) -> None:
    blocked = tmp_path / "arquivo"
    blocked.write_text("não é pasta", encoding="utf-8")
    hook = sys.excepthook
    assert error_log.setup(blocked / error_log.LOG_NAME) is None
    assert sys.excepthook is hook
    error_log.shutdown()  # sem setup, não faz nada


def test_shutdown_devolve_os_ganchos_e_solta_o_arquivo(tmp_path: Path) -> None:
    hooks = (sys.excepthook, threading.excepthook, sys.unraisablehook)
    handlers = list(logging.getLogger().handlers)
    path = error_log.setup(tmp_path / error_log.LOG_NAME)
    assert path is not None and sys.excepthook is not hooks[0]
    error_log.shutdown()
    assert (sys.excepthook, threading.excepthook, sys.unraisablehook) == hooks
    assert logging.getLogger().handlers == handlers
    path.unlink()  # no Windows, só apaga se ninguém estiver com o arquivo aberto
    path.with_name(error_log.CRASH_NAME).unlink()


def test_setup_duas_vezes_nao_duplica_as_linhas(registro: Path) -> None:
    assert error_log.setup(registro.with_name("outro.log")) == registro
    logging.getLogger("desk_ctrl.teste").warning("uma vez")
    assert _texto(registro).count("uma vez") == 1
