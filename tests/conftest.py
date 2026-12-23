import os
from pathlib import Path

import pytest

# Nenhum teste abre janela na tela do usuário, nem rodando um arquivo sozinho.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(autouse=True)
def _appdata_isolado(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nenhum teste lê nem grava no %APPDATA% ou no %LOCALAPPDATA% reais."""
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    # os módulos de RGB guardam o rgb_config.json e o snapshot aqui
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    src_dir = str(Path(__file__).resolve().parent.parent / "src")
    existing = os.environ.get("PYTHONPATH", "")
    parts = [
        src_dir,
        *(p for p in existing.split(os.pathsep) if p and p != src_dir),
    ]
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(parts))


@pytest.fixture(autouse=True)
def _sem_openrgb(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nenhum teste fala com o OpenRGB aberto neste PC: mudaria as luzes de verdade."""
    from desk_ctrl import openrgb

    def recusar():
        raise ConnectionRefusedError("sem OpenRGB nos testes")

    monkeypatch.setattr(openrgb, "open_socket", recusar)


@pytest.fixture(autouse=True)
def _sem_ajazz(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nem com o teclado ligado neste PC."""
    from desk_ctrl import ajazz_light, ajazz_wireless

    monkeypatch.setattr(ajazz_light, "find", lambda: None)
    monkeypatch.setattr(ajazz_wireless, "find", lambda: None)


@pytest.fixture(autouse=True)
def _sem_aparelhos_de_som(monkeypatch: pytest.MonkeyPatch) -> None:
    """A lista da página Luzes não depende do que está ligado neste PC."""
    from desk_ctrl import settings_lights

    monkeypatch.setattr(settings_lights, "sound_sources", lambda: ())


@pytest.fixture(autouse=True)
def _sem_animacoes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Os testes cobram o resultado na hora; os de animação ligam de volta."""
    from desk_ctrl import motion

    monkeypatch.setattr(motion, "allowed", False)
    motion.configure(False, {})
