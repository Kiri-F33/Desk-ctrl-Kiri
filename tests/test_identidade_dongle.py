from collections.abc import Callable

from desk_ctrl.hid_battery import choose_identities, hid_instance_id, usb_parent_identity

PATH = (
    r"\\?\hid#vid_1d57&pid_fa60&mi_02&col03#a&2dc2066e&0&0002"
    r"#{4d1e55b2-f16f-11cf-88cb-001111000030}"
)
INSTANCE = r"HID\VID_1D57&PID_FA60&MI_02&COL03\A&2DC2066E&0&0002"


def test_hid_instance_id_minusculo_com_guid() -> None:
    assert hid_instance_id(PATH) == INSTANCE


def test_hid_instance_id_com_sufixo_kbd() -> None:
    # O Windows entrega coleções de teclado com `\kbd` no fim do caminho (visto no X11 real).
    path = (
        r"\\?\hid#vid_1d57&pid_fa60&mi_00#a&21ae54f1&0&0000"
        r"#{4d1e55b2-f16f-11cf-88cb-001111000030}\kbd"
    )
    assert hid_instance_id(path) == r"HID\VID_1D57&PID_FA60&MI_00\A&21AE54F1&0&0000"


def test_hid_instance_id_maiusculo_tambem() -> None:
    assert hid_instance_id(PATH.upper()) == INSTANCE


def test_hid_instance_id_fora_do_formato() -> None:
    assert hid_instance_id("") == ""
    assert hid_instance_id("COM3") == ""
    assert hid_instance_id(r"\\?\usb#vid_1d57&pid_fa60#abc#{x}") == ""
    assert hid_instance_id(r"\\?\hid#so_um_trecho") == ""


def _parents(chain: dict[str, str | None]) -> Callable[[str], str | None]:
    return lambda instance: chain.get(instance)


def test_usb_parent_pula_filho_de_interface() -> None:
    chain = {
        INSTANCE: r"USB\VID_1D57&PID_FA60&MI_02\7&AAAA&0&0002",
        r"USB\VID_1D57&PID_FA60&MI_02\7&AAAA&0&0002": r"USB\VID_1D57&PID_FA60\8&1DC14B6F&0&10",
        r"USB\VID_1D57&PID_FA60\8&1DC14B6F&0&10": r"USB\ROOT_HUB30\4&1",
    }
    assert (
        usb_parent_identity(INSTANCE, _parents(chain)) == r"USB\VID_1D57&PID_FA60\8&1DC14B6F&0&10"
    )


def test_usb_parent_falha_no_meio_devolve_vazio() -> None:
    chain = {INSTANCE: r"USB\VID_1D57&PID_FA60&MI_02\7&AAAA&0&0002"}
    assert usb_parent_identity(INSTANCE, _parents(chain)) == ""


def test_usb_parent_laco_devolve_vazio() -> None:
    chain = {"A": "B", "B": "A"}
    assert usb_parent_identity("A", _parents(chain)) == ""


def test_usb_parent_limite_de_niveis() -> None:
    chain = {f"N{i}": f"N{i + 1}" for i in range(50)}
    chain["N49"] = r"USB\VID_1D57&PID_FA60\X"
    assert usb_parent_identity("N0", _parents(chain)) == ""


def test_usb_parent_sem_usb_devolve_vazio() -> None:
    chain = {INSTANCE: r"ROOT\X", r"ROOT\X": None}
    assert usb_parent_identity(INSTANCE, _parents(chain)) == ""


def test_choose_serial_unico_vale() -> None:
    ports = {"c1": "PORTA1", "c2": "PORTA1", "c3": "PORTA2"}
    serials = {"c1": "abc123", "c2": "abc123", "c3": "def456"}
    assert choose_identities(ports, serials) == {"PORTA1": "ABC123", "PORTA2": "DEF456"}


def test_choose_serial_igual_nos_dois_usa_porta() -> None:
    ports = {"c1": "porta1", "c3": "porta2"}
    serials = {"c1": "SAME", "c3": "same "}
    assert choose_identities(ports, serials) == {"PORTA1": "PORTA1", "PORTA2": "PORTA2"}


def test_choose_serial_vazio_usa_porta() -> None:
    ports = {"c1": "P1", "c3": "P2"}
    serials = {"c1": "   ", "c3": "XYZ"}
    assert choose_identities(ports, serials) == {"P1": "P1", "P2": "XYZ"}


def test_choose_um_dongle_com_serial() -> None:
    assert choose_identities({"c1": "P1"}, {"c1": "s1"}) == {"P1": "S1"}


def test_choose_sem_serial_nenhum() -> None:
    assert choose_identities({"c1": "P1"}, {}) == {"P1": "P1"}
