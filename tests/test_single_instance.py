import os

from desk_ctrl.single_instance import SingleInstance


def _name() -> str:
    return rf"Local\BatteryHubTest-{os.getpid()}"


def test_segunda_instancia_nao_consegue_e_a_primeira_libera():
    first = SingleInstance(_name())
    assert first.acquired
    second = SingleInstance(_name())
    assert not second.acquired
    first.release()
    third = SingleInstance(_name())
    assert third.acquired
    third.release()


def test_liberar_duas_vezes_nao_da_erro():
    instance = SingleInstance(_name())
    instance.release()
    instance.release()
