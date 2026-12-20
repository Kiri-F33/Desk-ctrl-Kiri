"""AltSnap: só instala o arquivo oficial, guarda as escolhas do usuário e não toca no de fora."""

from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path

import pytest

from desk_ctrl import altsnap
from desk_ctrl.config import app_dir

INI = "[General]\r\n; comentário que tem de ficar\r\nAero=1\r\n\r\n[Input]\r\nLMB=Move\r\n"


def _zip(extra: dict[str, bytes] | None = None, skip: str = "") -> bytes:
    files = {
        "AltSnap.exe": b"MZ exe",
        "hooks.dll": b"MZ dll",
        "AltSnap.ini": INI.encode("utf-16"),
        "License.txt": b"GPL",
        "Lang/pt_PR.ini": b"lang",
    }
    files.update(extra or {})
    files.pop(skip, None)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


class _Resposta:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def read(self, size: int) -> bytes:
        return self._data[:size]

    def __enter__(self) -> _Resposta:
        return self

    def __exit__(self, *_args) -> None:
        return None


def test_fica_na_pasta_de_dados_do_app() -> None:
    assert altsnap.install_dir() == app_dir() / "AltSnap"
    assert altsnap.installed() is False


def test_o_endereco_e_o_da_versao_oficial_por_https() -> None:
    assert altsnap.ZIP_URL == (
        "https://github.com/RamonUnch/AltSnap/releases/download/1.68/AltSnap1.68bin_x64.zip"
    )
    assert len(altsnap.ZIP_SHA256) == 64


def test_download_aceita_so_o_arquivo_com_o_sha_certo(monkeypatch) -> None:
    data = _zip()
    pedidos = []

    def opener(request, timeout):
        pedidos.append(request.full_url)
        return _Resposta(data)

    with pytest.raises(altsnap.AltSnapError, match="não é o AltSnap oficial"):
        altsnap.download(opener)
    monkeypatch.setattr(altsnap, "ZIP_SHA256", hashlib.sha256(data).hexdigest())
    assert altsnap.download(opener) == data
    assert pedidos == [altsnap.ZIP_URL] * 2


def test_download_grande_demais_e_recusado(monkeypatch) -> None:
    monkeypatch.setattr(altsnap, "ZIP_MAX_BYTES", 10)
    with pytest.raises(altsnap.AltSnapError):
        altsnap.download(lambda request, timeout: _Resposta(b"x" * 100))


def test_sem_internet_vira_erro_com_texto_para_a_tela() -> None:
    def opener(request, timeout):
        raise OSError("sem rede")

    with pytest.raises(altsnap.AltSnapError, match="Não foi possível baixar o AltSnap: sem rede"):
        altsnap.download(opener)


def test_instala_e_fica_pronto(tmp_path: Path) -> None:
    folder = altsnap.install(_zip(), tmp_path / "AltSnap")
    assert altsnap.installed(folder)
    assert (folder / "Lang" / "pt_PR.ini").read_bytes() == b"lang"
    assert [p.name for p in tmp_path.iterdir()] == ["AltSnap"]  # sem sobra da instalação


def test_reinstalar_mantem_as_escolhas_do_usuario(tmp_path: Path) -> None:
    folder = altsnap.install(_zip(), tmp_path / "AltSnap")
    altsnap.write_option("Input", "LMB", "Resize", altsnap.ini_path(folder))
    (folder / "velho.txt").write_text("de outra versão", encoding="utf-8")
    altsnap.install(_zip(), folder)
    assert altsnap.read_option("Input", "LMB", "", altsnap.ini_path(folder)) == "Resize"
    assert not (folder / "velho.txt").exists()


@pytest.mark.parametrize("name", ["../fora.exe", "/raiz.exe", "C:/disco.exe", "a/../../fora.exe"])
def test_zip_que_tenta_sair_da_pasta_e_recusado(tmp_path: Path, name: str) -> None:
    with pytest.raises(altsnap.AltSnapError):
        altsnap.install(_zip({name: b"x"}), tmp_path / "AltSnap")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("missing", ["AltSnap.exe", "hooks.dll", "AltSnap.ini", "License.txt"])
def test_zip_incompleto_nao_instala_nem_apaga_o_que_havia(tmp_path: Path, missing: str) -> None:
    folder = altsnap.install(_zip(), tmp_path / "AltSnap")
    with pytest.raises(altsnap.AltSnapError, match="incompleto"):
        altsnap.install(_zip(skip=missing), folder)
    assert altsnap.installed(folder)


def test_arquivo_que_nao_e_zip_vira_erro(tmp_path: Path) -> None:
    with pytest.raises(altsnap.AltSnapError):
        altsnap.install(b"isto nao e um zip", tmp_path / "AltSnap")


def test_zip_que_descompacta_demais_e_recusado(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(altsnap, "UNPACKED_MAX_BYTES", 100)
    with pytest.raises(altsnap.AltSnapError, match="maior"):
        altsnap.install(_zip({"grande.bin": b"0" * 1000}), tmp_path / "AltSnap")


def test_gravar_uma_opcao_mantem_comentarios_e_codificacao(tmp_path: Path) -> None:
    ini = tmp_path / "AltSnap.ini"
    ini.write_bytes(INI.encode("utf-16"))
    altsnap.write_option("General", "Aero", "0", ini)
    altsnap.write_option("Input", "Scroll", "Volume", ini)  # chave que não existia
    text = ini.read_bytes().decode("utf-16")
    assert "; comentário que tem de ficar" in text and "Aero=0" in text
    assert altsnap.read_option("Input", "Scroll", "", ini) == "Volume"
    assert altsnap.read_option("Input", "NaoExiste", "padrão", ini) == "padrão"


def test_gravar_em_pasta_que_nao_existe_levanta(tmp_path: Path) -> None:
    with pytest.raises(altsnap.AltSnapError):
        altsnap.write_option("General", "Aero", "0", tmp_path / "nada" / "AltSnap.ini")


def test_opcoes_tem_padrao_valido_e_nao_se_repetem() -> None:
    keys = [(o.section, o.key) for o in altsnap.OPTIONS]
    assert len(keys) == len(set(keys))
    for opt in altsnap.OPTIONS:
        assert opt.default in dict(opt.choices), opt.key
        assert opt.title


def test_valor_atual_cai_no_padrao_sem_arquivo(tmp_path: Path) -> None:
    opt = altsnap.option("LMB")
    assert altsnap.current(opt, tmp_path / "AltSnap.ini") == "Move"


# -- o programa aberto: tudo falso, nenhum teste abre o AltSnap de verdade --


@pytest.fixture
def falso(monkeypatch, tmp_path: Path):
    """Um AltSnap de mentira: `estado` diz quem está aberto e guarda os comandos dados."""
    estado = {"janela": None, "dono": None, "comandos": [], "mensagens": []}
    folder = altsnap.install(_zip(), tmp_path / "AltSnap")

    class User32:
        def PostMessageW(self, window, message, wparam, lparam):
            estado["mensagens"].append((message, wparam, lparam))
            if message == altsnap.WM_CLOSE:
                estado["janela"] = None
            return 1

    def run(*flags, folder=None):
        estado["comandos"].append(flags)
        if estado["janela"] is None:
            estado["janela"], estado["dono"] = 1, altsnap.exe_path(folder)

    monkeypatch.setattr(altsnap, "_window", lambda: estado["janela"])
    monkeypatch.setattr(altsnap, "_window_exe", lambda window: estado["dono"])
    monkeypatch.setattr(altsnap, "_user32", User32)
    monkeypatch.setattr(altsnap, "_run", run)
    estado["pasta"] = folder
    return estado


def test_abre_escondido_e_fecha(falso) -> None:
    folder = falso["pasta"]
    assert altsnap.start(folder) is True
    assert falso["comandos"] == [("-h",)]
    assert altsnap.running() and altsnap.managed(folder)
    assert altsnap.start(folder) is False  # já aberto: não abre outro
    assert altsnap.stop(folder) is True and not altsnap.running()
    assert altsnap.stop(folder) is False


def test_recarregar_so_com_o_daqui_aberto(falso) -> None:
    folder = falso["pasta"]
    altsnap.reload(folder)
    assert falso["comandos"] == []  # fechado: recarregar não abre
    altsnap.start(folder)
    altsnap.reload(folder)
    assert falso["comandos"] == [("-h",), ("-h", "-r")]


def test_altsnap_do_proprio_usuario_nao_e_tocado(falso) -> None:
    folder = falso["pasta"]
    falso["janela"], falso["dono"] = 7, Path("C:/Program Files/AltSnap/AltSnap.exe")
    assert altsnap.running() and not altsnap.managed(folder)
    assert altsnap.start(folder) is False
    altsnap.reload(folder)
    assert altsnap.stop(folder) is False
    assert falso["comandos"] == [] and falso["mensagens"] == []


def test_janela_de_opcoes_abre_mesmo_com_o_icone_escondido(falso) -> None:
    assert altsnap.open_own_settings() is False
    altsnap.start(falso["pasta"])
    assert altsnap.open_own_settings() is True
    assert falso["mensagens"] == [(altsnap.WM_OPENCONFIG, 0, 1)]


def test_gerente_abre_com_a_opcao_e_fecha_o_que_abriu(falso) -> None:
    manager = altsnap.Manager(falso["pasta"])
    manager.sync(False)
    assert not altsnap.running()
    manager.sync(True)
    manager.sync(True)
    assert altsnap.running() and falso["comandos"] == [("-h",)]
    manager.close()
    assert not altsnap.running()


def test_gerente_desligado_fecha_ate_o_que_sobrou_de_outra_abertura(falso) -> None:
    altsnap.start(falso["pasta"])  # aberto por uma sessão anterior do Desk-ctrl
    manager = altsnap.Manager(falso["pasta"])
    manager.close()
    assert altsnap.running()  # não foi este que abriu: sair não fecha
    manager.sync(False)
    assert not altsnap.running()


def test_gerente_sem_o_altsnap_instalado_nao_faz_nada(falso, tmp_path: Path) -> None:
    manager = altsnap.Manager(tmp_path / "vazio")
    manager.sync(True)
    assert falso["comandos"] == []
