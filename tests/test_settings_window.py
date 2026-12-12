import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import gc  # noqa: E402
from collections.abc import Iterator  # noqa: E402
from datetime import datetime  # noqa: E402

import pytest  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from desk_ctrl.battery import Device  # noqa: E402
from desk_ctrl.config import MODE_TASKBAR, MODE_TRAY, Config  # noqa: E402
from desk_ctrl.monitor import DeviceStatus  # noqa: E402
from desk_ctrl.settings_window import (  # noqa: E402
    ALIAS_AREA_MAX_HEIGHT,
    INTERVAL_PRESETS,
    SettingsOpener,
    SettingsWindow,
    interval_label,
)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _janelas_coletadas() -> Iterator[None]:
    """Janela descartada some aqui: coletada na thread de outro teste, o Qt trava ou cai."""
    yield
    gc.collect()


class Recorder:
    def __init__(self):
        self.autostart_calls: list[bool] = []
        self.saved: list[Config] = []
        self.autostart_error: OSError | None = None
        self.save_error: OSError | None = None

    def apply_autostart(self, enabled: bool) -> None:
        if self.autostart_error:
            raise self.autostart_error
        self.autostart_calls.append(enabled)

    def save(self, cfg: Config) -> None:
        if self.save_error:
            raise self.save_error
        self.saved.append(cfg)


def _window(cfg=None, autostart=False):
    rec = Recorder()
    window = SettingsWindow(cfg or Config(), autostart, rec.apply_autostart, rec.save)
    return window, rec


def test_campos_refletem_a_config(qapp):
    cfg = Config(interval_s=600, alert_threshold=35, show_asleep=False, mode=MODE_TRAY)
    window, _ = _window(cfg, autostart=True)
    assert window.start_check.isChecked()
    assert window.interval_combo.currentData() == 600
    assert window.interval_combo.currentText() == "10 minutos"
    assert window.threshold_spin.value() == 35
    assert not window.asleep_check.isChecked()
    assert window.mode_combo.currentData() == MODE_TRAY


def test_intervalo_fora_das_opcoes_aparece_como_opcao_extra(qapp):
    window, _ = _window(Config(interval_s=45))
    assert window.interval_combo.currentData() == 45
    assert window.interval_combo.currentText() == "45 segundos"
    assert window.interval_combo.count() == len(INTERVAL_PRESETS) + 1


def test_interval_label():
    assert interval_label(60) == "1 minuto"
    assert interval_label(3600) == "1 hora"
    assert interval_label(45) == "45 segundos"


def test_modo_barra_esta_habilitado_e_pode_ser_salvo(qapp):
    window, _ = _window()
    model = window.mode_combo.model()
    assert window.mode_combo.itemData(1) == MODE_TASKBAR
    assert model.item(1).isEnabled()
    window.mode_combo.setCurrentIndex(1)
    assert window.current_config().mode == MODE_TASKBAR


def test_config_com_modo_barra_abre_com_a_opcao_selecionada(qapp):
    window, _ = _window(Config(mode=MODE_TASKBAR))
    assert window.mode_combo.currentData() == MODE_TASKBAR


def test_current_config_le_os_campos_e_preserva_o_resto(qapp):
    window, _ = _window(Config(interval_s=300, mode=MODE_TRAY))
    window.start_check.setChecked(True)
    window.interval_combo.setCurrentIndex(window.interval_combo.findData(60))
    window.threshold_spin.setValue(10)
    window.asleep_check.setChecked(False)
    assert window.current_config() == Config(
        start_with_windows=True,
        interval_s=60,
        alert_threshold=10,
        mode=MODE_TRAY,
        show_asleep=False,
    )


def test_salvar_aplica_autostart_grava_emite_e_fecha(qapp):
    window, rec = _window()
    window.show()
    emitted = []
    window.saved.connect(emitted.append)
    window.start_check.setChecked(True)
    window.save_button.click()
    assert rec.autostart_calls == [True]
    assert rec.saved == [window.current_config()]
    assert emitted == rec.saved
    assert rec.saved[0].start_with_windows is True
    assert not window.isVisible()


def test_cancelar_fecha_sem_gravar(qapp):
    window, rec = _window()
    window.show()
    window.start_check.setChecked(True)
    window.cancel_button.click()
    assert not window.isVisible()
    assert rec.autostart_calls == [] and rec.saved == []


def test_erro_no_registro_nao_grava_e_mostra_mensagem(qapp):
    window, rec = _window()
    window.show()
    rec.autostart_error = PermissionError("negado")
    emitted = []
    window.saved.connect(emitted.append)
    window.save_button.click()
    assert rec.saved == [] and emitted == []
    assert window.isVisible()
    assert not window.error_label.isHidden()
    assert "negado" in window.error_label.text()


def test_erro_ao_gravar_config_mostra_mensagem(qapp):
    window, rec = _window()
    window.show()
    rec.save_error = OSError("disco cheio")
    emitted = []
    window.saved.connect(emitted.append)
    window.save_button.click()
    assert emitted == []
    assert window.isVisible()
    assert "disco cheio" in window.error_label.text()


def test_opener_reaproveita_janela_aberta_e_recria_depois_de_fechar(qapp):
    saved = []
    opener = SettingsOpener(lambda: Config(), saved.append, autostart_state=lambda: True)
    first = opener.open()
    assert first.isVisible()
    assert first.start_check.isChecked()  # estado do registro, não da config
    assert opener.open() is first

    first.close()
    second = opener.open()
    assert second is not first
    second.close()


def test_erro_ao_gravar_config_desfaz_o_inicio_com_o_windows(qapp):
    window, rec = _window(autostart=False)
    window.show()
    rec.save_error = OSError("disco cheio")
    window.start_check.setChecked(True)
    window.save_button.click()
    assert rec.autostart_calls == [True, False]  # ligou e, como a config falhou, desligou
    assert window.isVisible()


def test_erro_ao_gravar_config_sem_mudar_o_inicio_nao_mexe_de_novo(qapp):
    window, rec = _window(autostart=True)
    window.show()
    rec.save_error = OSError("disco cheio")
    window.save_button.click()
    assert rec.autostart_calls == [True]  # reaplicou o mesmo estado; nada a desfazer


def test_salvar_de_novo_depois_de_sucesso_parte_do_estado_novo(qapp):
    window, rec = _window(autostart=False)
    window.start_check.setChecked(True)
    window.save_button.click()
    rec.save_error = OSError("disco cheio")
    window.save_button.click()
    assert rec.autostart_calls == [True, True]  # registro já estava ligado: não desliga


def test_rollback_que_falha_avisa_que_o_inicio_ficou_alterado(qapp):
    window, rec = _window(autostart=False)
    window.show()
    rec.save_error = OSError("disco cheio")
    original = rec.apply_autostart
    calls = []

    def apply_then_fail(enabled):
        calls.append(enabled)
        if len(calls) > 1:
            raise PermissionError("registro negado")
        original(enabled)

    window._apply_autostart = apply_then_fail
    window.start_check.setChecked(True)
    window.save_button.click()
    text = window.error_label.text()
    assert "disco cheio" in text and "não foi possível desfazer" in text


# --- janela aberta: lista que cresce, teclado e erro longo ---


def _statuses(count: int) -> list[DeviceStatus]:
    now = datetime(2026, 12, 2, 14, 30)
    return [
        DeviceStatus(Device(f"id{i}", f"Dispositivo {i}", 50, via="Bluetooth"), now, False)
        for i in range(count)
    ]


def _open_window(count: int = 0) -> tuple[SettingsWindow, Recorder]:
    """Janela visível e ativa, com `count` dispositivos."""
    window, rec = _window()
    window.set_devices(_statuses(count))
    window.show()
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window)
    return window, rec


def _focus(widget: QWidget) -> None:
    widget.setFocus()
    QApplication.processEvents()
    assert QApplication.focusWidget() is widget


@pytest.mark.parametrize(("before", "after"), [(0, 1), (1, 2), (1, 3), (2, 3)])
def test_dispositivo_novo_com_a_janela_aberta_aparece_sem_rolar(qapp, before, after):
    window, _ = _open_window(before)
    window.set_devices(_statuses(after))
    QApplication.processEvents()
    area = window._alias_area
    assert area.verticalScrollBar().maximum() == 0
    assert area.height() >= window._alias_host.sizeHint().height()
    window.close()


def test_muitos_dispositivos_com_a_janela_aberta_crescem_ate_o_limite(qapp):
    window, _ = _open_window(2)
    window.set_devices(_statuses(7))
    QApplication.processEvents()
    assert window._alias_area.height() == ALIAS_AREA_MAX_HEIGHT
    assert window._alias_area.verticalScrollBar().maximum() > 0
    window.close()


def _tab_stops(
    window: SettingsWindow, start: QWidget, count: int, key: Qt.Key = Qt.Key.Key_Tab
) -> list[QWidget]:
    """Onde o foco para a cada Tab, a partir de `start`."""
    _focus(start)
    stops = []
    for _ in range(count):
        QTest.keyClick(QApplication.focusWidget(), key)
        stops.append(QApplication.focusWidget())
    return stops


@pytest.mark.parametrize(("before", "after"), [(0, 0), (2, 2), (0, 2), (1, 3)])
def test_tab_segue_a_ordem_da_tela(qapp, before, after):
    window, _ = _open_window(before)
    window.set_devices(_statuses(after))
    QApplication.processEvents()
    expected = [
        window.interval_combo,
        window.threshold_spin,
        window.mode_combo,
        window.visual_combo,
        window.asleep_check,
        window.follow_check,
        *(
            field
            for i in range(after)
            for field in (window.alias_rows[f"id{i}"].edit, window.alias_rows[f"id{i}"].icon_combo)
        ),
        window.save_button,
        window.cancel_button,
        window.start_check,
    ]
    assert _tab_stops(window, window.start_check, len(expected)) == expected
    back = [*reversed(expected[:-1]), window.start_check]
    assert _tab_stops(window, window.start_check, len(back), Qt.Key.Key_Backtab) == back
    window.close()


@pytest.mark.parametrize("from_top", [True, False])
def test_apelido_que_recebe_o_foco_fica_visivel_na_lista(qapp, from_top):
    window, _ = _open_window(7)
    bar = window._alias_area.verticalScrollBar()
    bar.setValue(bar.maximum() if from_top else 0)
    start = window.follow_check if from_top else window.save_button
    key = Qt.Key.Key_Tab if from_top else Qt.Key.Key_Backtab
    row = window.alias_rows["id0" if from_top else "id6"]
    edit = row.edit if from_top else row.icon_combo  # de trás para a frente: a caixa vem antes
    assert _tab_stops(window, start, 1, key) == [edit]
    viewport = window._alias_area.viewport()
    top = edit.mapTo(viewport, edit.rect().topLeft()).y()
    assert 0 <= top and top + edit.height() <= viewport.height()
    window.close()


@pytest.mark.parametrize("key", [Qt.Key.Key_Return, Qt.Key.Key_Enter])
def test_enter_no_apelido_salva_uma_vez_e_fecha(qapp, key):
    window, rec = _open_window(1)
    for _ in range(3):  # vale para quem apareceu agora, e cada leitura não soma um Enter
        window.set_devices(_statuses(2))
    edit = window.alias_rows["id1"].edit
    edit.setText("Sala")
    _focus(edit)
    QTest.keyClick(edit, key)
    assert [cfg.aliases for cfg in rec.saved] == [{"id1": "Sala"}]
    assert not window.isVisible()


def test_enter_fora_do_apelido_e_de_salvar_nao_grava(qapp):
    window, rec = _open_window(1)
    for widget in (
        window.cancel_button,
        window.start_check,
        window.interval_combo,
        window.threshold_spin,
        window.mode_combo,
        window.asleep_check,
    ):
        _focus(widget)
        QTest.keyClick(widget, Qt.Key.Key_Return)
        QTest.keyClick(widget, Qt.Key.Key_Enter)
        assert rec.saved == [] and rec.autostart_calls == []
    window.close()


def test_enter_em_salvar_continua_gravando_uma_vez(qapp):
    window, rec = _open_window(1)
    _focus(window.save_button)
    QTest.keyClick(window.save_button, Qt.Key.Key_Return)
    assert len(rec.saved) == 1 and not window.isVisible()


ESC_FIELDS = (
    "start_check",
    "interval_combo",
    "threshold_spin",
    "mode_combo",
    "asleep_check",
    "save_button",
    "cancel_button",
    "apelido",
)


@pytest.mark.parametrize("name", ESC_FIELDS)
def test_esc_fecha_sem_salvar(qapp, name):
    window, rec = _open_window(1)
    edit = window.alias_rows["id0"].edit
    edit.setText("Sala")
    widget = edit if name == "apelido" else getattr(window, name)
    _focus(widget)
    QTest.keyClick(widget, Qt.Key.Key_Escape)
    assert not window.isVisible()
    assert rec.saved == [] and rec.autostart_calls == []


def test_esc_com_a_lista_aberta_fecha_so_a_lista(qapp):
    window, rec = _open_window(1)
    for combo in (window.interval_combo, window.mode_combo):
        _focus(combo)
        combo.showPopup()
        view = combo.view()
        assert QTest.qWaitForWindowExposed(view.window()) and view.isVisible()
        QTest.keyClick(view, Qt.Key.Key_Escape)
        QApplication.processEvents()
        assert not view.isVisible()
        assert window.isVisible()
    QTest.keyClick(window.interval_combo, Qt.Key.Key_Escape)  # a seguinte fecha a janela
    assert not window.isVisible() and rec.saved == []


LONG_ERROR = "[WinError 5] Acesso negado: " + "pasta com nome comprido / " * 20


def _field_heights(window: SettingsWindow) -> list[int]:
    fields = (window.start_check, window.interval_combo, window.threshold_spin, window.mode_combo)
    return [field.height() for field in (*fields, window.asleep_check, window.save_button)]


def _fail_save(window: SettingsWindow, rec: Recorder, message: str) -> None:
    rec.save_error = OSError(message)
    window.save_button.click()
    QApplication.processEvents()


def _assert_error_fits(window: SettingsWindow, heights: list[int]) -> None:
    label = window.error_label
    assert all(now >= was for now, was in zip(_field_heights(window), heights, strict=True))
    assert label.height() >= label.heightForWidth(label.width())


@pytest.mark.parametrize("count", [0, 2, 7])
def test_erro_longo_nao_achata_os_campos(qapp, count):
    window, rec = _open_window(count)
    heights = _field_heights(window)
    _fail_save(window, rec, LONG_ERROR)
    _assert_error_fits(window, heights)
    window.close()


def test_erro_longo_nao_achata_os_campos_ao_estreitar_a_janela(qapp):
    window, rec = _open_window(2)
    heights = _field_heights(window)
    window.resize(1200, window.height())
    QApplication.processEvents()
    _fail_save(window, rec, LONG_ERROR)
    window.resize(window.minimumWidth(), window.minimumSizeHint().height())
    QApplication.processEvents()
    _assert_error_fits(window, heights)
    window.close()


def test_erro_curto_depois_de_um_longo_volta_ao_tamanho(qapp):
    window, rec = _open_window(2)
    _fail_save(window, rec, "curto")
    label, short = window.error_label, window.error_label.minimumHeight()
    short_height, window_height = label.height(), window.height()
    _fail_save(window, rec, LONG_ERROR)
    assert label.minimumHeight() > short and window.height() > window_height
    _fail_save(window, rec, "curto")
    assert label.minimumHeight() == short
    assert label.height() == short_height and window.height() == window_height
    window.close()


def test_janela_alargada_cresce_so_o_preciso_e_volta_no_erro_curto(qapp):
    window, rec = _open_window(2)
    window.resize(1200, window.height())
    QApplication.processEvents()
    heights = []
    for message in ("curto", LONG_ERROR, "curto"):
        _fail_save(window, rec, message)
        assert window.height() == window.minimumSizeHint().height()
        heights.append(window.height())
    short, long, short_again = heights
    assert long > short == short_again
    assert window.width() == 1200
    window.close()


@pytest.mark.parametrize("widths", [(1200,), (460, 1200)])
def test_janela_alargada_depois_do_erro_longo_volta_no_erro_curto(qapp, widths):
    window, rec = _open_window(2)
    _fail_save(window, rec, "curto")
    short = window.height()
    _fail_save(window, rec, LONG_ERROR)
    for width in widths:  # só a largura muda; a altura continua a que o programa pediu
        window.resize(width, window.height())
        QApplication.processEvents()
    assert window.height() > window.minimumSizeHint().height()
    _fail_save(window, rec, "curto")
    assert window.height() == window.minimumSizeHint().height() <= short
    assert window.width() == 1200
    window.close()


def test_altura_escolhida_depois_do_erro_longo_e_respeitada(qapp):
    window, rec = _open_window(2)
    _fail_save(window, rec, LONG_ERROR)
    window.resize(1200, window.height() + 50)
    QApplication.processEvents()
    chosen = window.height()
    _fail_save(window, rec, "curto")
    assert (window.width(), window.height()) == (1200, chosen)
    window.close()


def test_erro_curto_depois_de_um_longo_respeita_o_tamanho_escolhido(qapp):
    window, rec = _open_window(2)
    window.resize(700, 900)
    QApplication.processEvents()
    _fail_save(window, rec, LONG_ERROR)
    _fail_save(window, rec, "curto")
    assert (window.width(), window.height()) == (700, 900)
    window.close()
