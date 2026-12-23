"""Notebook (WMI), Apple Studio Display e roda do mouse: o que dá para provar sem o aparelho."""

import pytest

from desk_ctrl.studio_display import HIGH, LOW, from_report, is_apple, to_report
from desk_ctrl.wheel import WheelSteps
from desk_ctrl.wmi_brightness import VT_R4, VT_R8, InternalPanels, Wmi, instance_key

PATH = r"\\?\DISPLAY#LGD0555#4&abc&0&UID1#{e6f07b5f}"
NAME = r"DISPLAY\LGD0555\4&abc&0&UID1_0"


class FakeWmi:
    def __init__(self, level=40):
        self.level, self.broken, self.closed = level, False, False

    def query(self, text, names):
        if self.broken:
            raise OSError("serviço reiniciou")
        return [(NAME, self.level if "CurrentBrightness" in names else "caminho")]

    def run(self, kind, path, method, values):
        assert (path, method) == ("caminho", "WmiSetBrightness")
        self.level = values["Brightness"]

    def close(self):
        self.closed = True


def test_nome_do_wmi_casa_com_o_caminho_da_tela():
    assert instance_key(PATH) == instance_key(NAME) != ""
    assert instance_key("") == "" == instance_key("id-1")


def test_tela_do_notebook_le_grava_e_reconecta():
    made = []
    panels = InternalPanels(lambda: made.append(FakeWmi()) or made[-1])
    assert panels.levels() == {instance_key(PATH): 40}
    panels.write(PATH, 75)
    assert made[0].level == 75
    made[0].broken = True
    assert panels.levels() == {instance_key(PATH): 40} and made[0].closed and len(made) == 2
    with pytest.raises(OSError, match="indisponível"):
        panels.write(PATH.replace("LGD", "XXX"), 10)


def test_wmi_de_verdade_consulta_e_executa_metodo():
    """Só leitura: a mesma chamada que muda o brilho, num método que não muda nada."""
    wmi = Wmi(r"root\default")
    try:
        ask = {"sSubKeyName": "Software", "uRequired": 1}
        assert wmi.run("StdRegProv", "StdRegProv", "CheckAccess", ask, "bGranted") is True
        ask["sSubKeyName"] = "NaoExiste-DeskCtrl"
        assert wmi.run("StdRegProv", "StdRegProv", "CheckAccess", ask, "bGranted") is False
        with pytest.raises(OSError):
            wmi.query("SELECT * FROM NaoExiste", ("Nome",))
    finally:
        wmi.close()


def test_wmi_de_verdade_le_as_linhas_de_uma_consulta():
    """Sem a autorização da conexão, o Windows responde "acesso negado" (0x80041003)."""
    wmi = Wmi(r"root\cimv2")
    try:
        assert wmi.query("SELECT Name FROM Win32_Processor", ("Name",))[0][0]
    finally:
        wmi.close()


@pytest.mark.parametrize("tipo, campo", [(VT_R4, "single"), (VT_R8, "double")])
def test_wmi_le_numero_quebrado(tipo, campo):
    """A temperatura do LibreHardwareMonitor vem assim."""

    class Linha:
        def call(self, _index, _what, _name, _flags, value, *_rest):
            value._obj.vt = tipo
            setattr(value._obj.value, campo, 61.5)

    wmi = Wmi(r"root\default")
    try:
        assert wmi._get(Linha(), "Value") == 61.5
    finally:
        wmi.close()


def test_studio_display_vai_e_volta():
    assert to_report(0) == bytes([1]) + LOW.to_bytes(4, "little") + b"\0\0"
    assert to_report(100) == bytes([1]) + HIGH.to_bytes(4, "little") + b"\0\0"
    assert [from_report(to_report(p)) for p in range(101)] == list(range(101))
    assert is_apple(r"\\?\DISPLAY#APPAE3A#5&1#{x}") and not is_apple(PATH)


def test_roda_soma_movimentos_pequenos():
    wheel = WheelSteps()
    assert [wheel.add(d) for d in (120, 240, -120)] == [1, 2, -1]
    assert [wheel.add(40) for _ in range(4)] == [0, 0, 1, 0]
    assert wheel.add(-120) == -1  # mudar de sentido não fica devendo
