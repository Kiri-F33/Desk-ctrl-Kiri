"""AltSnap: só instala o arquivo oficial, guarda as escolhas do usuário e não toca no de fora."""

from __future__ import annotations

import functools
import hashlib
import io
import zipfile
from pathlib import Path

import pytest

from desk_ctrl import altsnap
from desk_ctrl import altsnap_options as ao
from desk_ctrl.config import app_dir

INI = "[General]\r\n; comentário que tem de ficar\r\nAero=1\r\n\r\n[Input]\r\nLMB=Move\r\n"


@functools.cache
def _oficiais() -> dict[str, bytes]:
    """O executável e a DLL de verdade: o app só aceita instalar e abrir esses."""
    with zipfile.ZipFile(altsnap.bundled_zip()) as archive:
        return {name: archive.read(name) for name in altsnap.BINARY_SHA256}


def _zip(extra: dict[str, bytes] | None = None, skip: str = "") -> bytes:
    files = {
        **_oficiais(),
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


def test_fica_na_pasta_de_dados_do_app() -> None:
    assert altsnap.install_dir() == app_dir() / "AltSnap"
    assert altsnap.installed() is False


def test_o_pacote_que_vem_com_o_app_e_o_oficial() -> None:
    assert altsnap.bundled_zip().name == "AltSnap1.68bin_x64.zip"
    data = altsnap.read_bundle()
    assert hashlib.sha256(data).hexdigest() == altsnap.ZIP_SHA256
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        dentro = {
            name: hashlib.sha256(archive.read(name)).hexdigest() for name in altsnap.BINARY_SHA256
        }
    assert dentro == altsnap.BINARY_SHA256
    assert set(dentro) == {"AltSnap.exe", "hooks.dll"}


def test_pacote_trocado_ou_ausente_nao_e_instalado(tmp_path: Path) -> None:
    fake = tmp_path / "AltSnap.zip"
    fake.write_bytes(_zip())
    with pytest.raises(altsnap.AltSnapError, match="não é o oficial"):
        altsnap.read_bundle(fake)
    with pytest.raises(altsnap.AltSnapError, match="não está com o app"):
        altsnap.read_bundle(tmp_path / "sumiu.zip")


def test_prepara_na_primeira_vez_e_nao_refaz_depois(tmp_path: Path, monkeypatch) -> None:
    folder = tmp_path / "AltSnap"
    monkeypatch.setattr(altsnap, "_window", lambda: None)  # nenhum AltSnap aberto
    assert not altsnap.up_to_date(folder)
    altsnap.ensure_installed(folder)
    assert altsnap.up_to_date(folder) and altsnap.exe_path(folder).stat().st_size > 50_000
    altsnap.write_option("Input", "LMB", "Resize", altsnap.ini_path(folder))
    monkeypatch.setattr(altsnap, "read_bundle", lambda path=None: pytest.fail("refez"))
    altsnap.ensure_installed(folder)
    assert altsnap.read_option("Input", "LMB", "", altsnap.ini_path(folder)) == "Resize"


def test_versao_nova_do_pacote_troca_os_arquivos_e_mantem_as_escolhas(
    tmp_path: Path, monkeypatch
) -> None:
    folder = tmp_path / "AltSnap"
    monkeypatch.setattr(altsnap, "_window", lambda: None)
    altsnap.install(_zip(), folder)
    altsnap.write_option("Input", "LMB", "Resize", altsnap.ini_path(folder))
    (folder / altsnap.MARKER_NAME).write_text("1.00", encoding="utf-8")
    assert not altsnap.up_to_date(folder)
    altsnap.ensure_installed(folder)
    assert altsnap.up_to_date(folder) and altsnap.exe_path(folder).stat().st_size > 50_000
    assert altsnap.read_option("Input", "LMB", "", altsnap.ini_path(folder)) == "Resize"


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


def _official_ini() -> dict[tuple[str, str], str]:
    """Todas as chaves do `AltSnap.ini` que vem no pacote oficial, com o valor de fábrica."""
    with zipfile.ZipFile(altsnap.bundled_zip()) as archive:
        text = archive.read("AltSnap.ini").decode("utf-16")
    found, section = {}, ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
        elif line and not line.startswith(";") and "=" in line:
            key, value = line.split("=", 1)
            found[(section, key.strip())] = value.strip()
    return found


def test_todas_as_opcoes_do_altsnap_estao_no_app() -> None:
    official = _official_ini()
    ours = {(o.section, o.key): o for o in altsnap.OPTIONS}
    assert len(official) > 150
    assert sorted(set(official) - set(ours)) == []  # nenhuma ficou de fora
    assert sorted(set(ours) - set(official)) == []  # nenhuma inventada
    assert len(ours) == len(altsnap.OPTIONS)  # nenhuma repetida


def test_o_padrao_de_cada_opcao_e_o_de_fabrica() -> None:
    official = _official_ini()
    for opt in altsnap.OPTIONS:
        assert opt.default == official[(opt.section, opt.key)], opt.id


def test_cada_opcao_tem_titulo_e_um_padrao_que_cabe_no_controle() -> None:
    for name, options in ("principais", altsnap.MAIN), *((t, o) for t, _, o in altsnap.GROUPS):
        assert len({o.title for o in options}) == len(options), name  # sem títulos iguais
    for opt in altsnap.OPTIONS:
        assert opt.title, opt.id
        if opt.kind == ao.CHOICE:
            assert opt.default in dict(opt.choices), opt.id
        elif opt.kind == ao.NUMBER:
            assert opt.low <= int(opt.default) <= opt.high, opt.id
        elif opt.kind == ao.SWITCH:
            assert opt.default in ("0", "1"), opt.id


def test_valor_atual_cai_no_padrao_sem_arquivo(tmp_path: Path) -> None:
    opt = altsnap.option("Input", "LMB")
    assert altsnap.current(opt, tmp_path / "AltSnap.ini") == "Move"


def test_le_listas_longas_inteiras(tmp_path: Path) -> None:
    ini = tmp_path / "AltSnap.ini"
    zones = "0,0,960,540," * 400  # bem mais que o limite antigo de leitura
    ini.write_bytes(f"[Zones]\r\nZone0={zones}\r\n".encode("utf-16"))
    assert altsnap.read_option("Zones", "Zone0", "", ini) == zones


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


def test_gerente_prepara_o_altsnap_antes_de_abrir(falso, tmp_path: Path) -> None:
    folder = tmp_path / "novo"
    manager = altsnap.Manager(folder)
    manager.sync(True)
    assert altsnap.up_to_date(folder) and falso["comandos"] == [("-h",)]



def test_troca_que_falha_devolve_a_pasta_antiga_com_as_escolhas(
    tmp_path: Path, monkeypatch
) -> None:
    folder = tmp_path / "AltSnap"
    altsnap.install(_zip(), folder)
    altsnap.write_option("Input", "LMB", "Resize", altsnap.ini_path(folder))
    real, feitas = Path.replace, []

    def troca(self, target):
        feitas.append(self.name)
        if len(feitas) == 2:  # a pasta nova não entra no lugar
            raise PermissionError("em uso")
        return real(self, target)

    monkeypatch.setattr(Path, "replace", troca)
    with pytest.raises(altsnap.AltSnapError, match="em uso"):
        altsnap.install(_zip(), folder)
    monkeypatch.undo()
    assert altsnap.installed(folder)
    assert altsnap.read_option("Input", "LMB", "", altsnap.ini_path(folder)) == "Resize"
    assert [p.name for p in tmp_path.iterdir()] == ["AltSnap"]  # nada de sobra


def test_altsnap_que_nao_fecha_nao_e_atualizado(tmp_path: Path, monkeypatch) -> None:
    folder = tmp_path / "AltSnap"
    altsnap.install(_zip(), folder)
    altsnap.write_option("Input", "LMB", "Resize", altsnap.ini_path(folder))
    (folder / altsnap.MARKER_NAME).write_text("1.00", encoding="utf-8")
    relogio = iter(range(0, 1000, 2))
    monkeypatch.setattr(altsnap, "stop", lambda folder=None: True)
    monkeypatch.setattr(altsnap, "running", lambda: True)  # aberto como administrador, por exemplo
    monkeypatch.setattr(altsnap.time, "monotonic", lambda: next(relogio))
    monkeypatch.setattr(altsnap, "install", lambda *a, **k: pytest.fail("trocou com ele aberto"))
    with pytest.raises(altsnap.AltSnapError, match="não fechou"):
        altsnap.ensure_installed(folder)
    assert altsnap.read_option("Input", "LMB", "", altsnap.ini_path(folder)) == "Resize"


def test_erro_ao_gravar_diz_o_motivo_de_verdade(tmp_path: Path) -> None:
    with pytest.raises(altsnap.AltSnapError) as erro:
        altsnap.write_option("Input", "LMB", "Move", tmp_path / "nao-existe" / "AltSnap.ini")
    sucesso = altsnap.ctypes.FormatError(0).strip()  # "A operação foi concluída com êxito"
    assert sucesso not in str(erro.value)


def test_executavel_trocado_e_instalado_de_novo_a_partir_do_zip(
    tmp_path: Path, monkeypatch
) -> None:
    folder = altsnap.install(_zip(), tmp_path / "AltSnap")
    altsnap.write_option("General", "Aero", "7", altsnap.ini_path(folder))
    monkeypatch.setattr(altsnap, "read_bundle", lambda path=None: _zip())
    monkeypatch.setattr(altsnap, "stop", lambda folder=None: False)
    (folder / "hooks.dll").write_bytes(b"MZ outra coisa")
    assert not altsnap.intact(folder) and not altsnap.up_to_date(folder)

    altsnap.ensure_installed(folder)

    assert altsnap.intact(folder)
    assert (folder / "hooks.dll").read_bytes() == _oficiais()["hooks.dll"]
    ini = altsnap.ini_path(folder)
    assert altsnap.read_option("General", "Aero", "", ini) == "7"  # as escolhas ficam


def test_executavel_trocado_nao_e_aberto(tmp_path: Path, monkeypatch) -> None:
    folder = altsnap.install(_zip(), tmp_path / "AltSnap")
    abertos = []
    monkeypatch.setattr(altsnap.subprocess, "Popen", lambda *a, **k: abertos.append(a))
    altsnap._run("-h", folder=folder)
    assert len(abertos) == 1

    (folder / "AltSnap.exe").write_bytes(b"MZ outra coisa")
    with pytest.raises(altsnap.AltSnapError, match="foi alterado"):
        altsnap._run("-h", folder=folder)
    assert len(abertos) == 1


def test_zip_com_executavel_diferente_nao_e_instalado(tmp_path: Path) -> None:
    with pytest.raises(altsnap.AltSnapError, match="não é o oficial"):
        altsnap.install(_zip({"AltSnap.exe": b"MZ outra coisa"}), tmp_path / "AltSnap")
    assert not (tmp_path / "AltSnap").exists()
