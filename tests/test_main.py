from desk_ctrl import main as main_module
from desk_ctrl.battery import BatteryReadError, Device


def test_main_lista_dispositivos(monkeypatch, capsys):
    monkeypatch.setattr(
        main_module,
        "read_all",
        lambda: [Device("sonix:05AC:024F", "AJAZZ AK820 MAX", 22, via="2.4 GHz")],
    )
    main_module.main()
    assert "AJAZZ AK820 MAX: 22% (2.4 GHz)" in capsys.readouterr().out


def test_main_sem_dispositivos(monkeypatch, capsys):
    monkeypatch.setattr(main_module, "read_all", lambda: [])
    main_module.main()
    assert "Nenhum dispositivo" in capsys.readouterr().out


def test_main_tray_abre_a_bandeja(monkeypatch):
    monkeypatch.setattr("desk_ctrl.unified.run_unified", lambda: 7)
    assert main_module.main(["--tray"]) == 7


def test_main_erro_de_leitura(monkeypatch, capsys):
    def fail():
        raise BatteryReadError("falhou")

    monkeypatch.setattr(main_module, "read_all", fail)
    main_module.main()
    assert "Erro ao ler a bateria: falhou" in capsys.readouterr().out


def test_main_resposta_invalida_mostra_mensagem_sem_traceback(monkeypatch, capsys):
    def fail():
        raise ValueError("json ruim")

    monkeypatch.setattr(main_module, "read_all", fail)
    main_module.main()
    assert "Erro ao ler a bateria: json ruim" in capsys.readouterr().out
