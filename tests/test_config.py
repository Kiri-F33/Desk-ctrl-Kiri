import json
import os
import shutil
from pathlib import Path

import pytest

from desk_ctrl.config import (
    MODE_TASKBAR,
    MODE_TRAY,
    Config,
    from_dict,
    load_config,
    migrate_store_python_data,
    save_config,
)


def test_padrao_quando_arquivo_nao_existe(tmp_path):
    assert load_config(tmp_path / "nao.json") == Config()


def test_grava_e_le(tmp_path):
    path = tmp_path / "sub" / "config.json"
    cfg = Config(
        start_with_windows=True,
        interval_s=60,
        alert_threshold=15,
        mode=MODE_TASKBAR,
        show_asleep=False,
    )
    save_config(cfg, path)
    assert load_config(path) == cfg


def test_json_invalido_vira_padrao(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{quebrado", encoding="utf-8")
    assert load_config(path) == Config()


def test_tipos_errados_e_campos_desconhecidos(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({"interval_s": "60", "show_asleep": 1, "mode": "x", "extra": 1}),
        encoding="utf-8",
    )
    assert load_config(path) == Config()


def test_valores_fora_da_faixa_sao_corrigidos():
    cfg = from_dict({"interval_s": 0, "alert_threshold": 99, "mode": MODE_TRAY})
    assert (cfg.interval_s, cfg.alert_threshold) == (1, 50)
    assert from_dict({"interval_s": 999999}).interval_s == 3600
    assert from_dict([1, 2]) == Config()


def test_migra_dados_do_python_da_store_sem_sobrescrever(tmp_path):
    from desk_ctrl.config import migrate_store_python_data, store_python_dirs

    local = tmp_path / "Local"
    source = local / "Packages" / "PythonSoftwareFoundation.Python.3.12_abc" / "LocalCache"
    source = source / "Roaming" / "Desk-ctrl"
    source.mkdir(parents=True)
    (source / "config.json").write_text('{"interval_s": 60}', encoding="utf-8")
    (source / "historico.csv").write_text("antigo", encoding="utf-8")
    target = tmp_path / "Roaming" / "Desk-ctrl"
    target.mkdir(parents=True)
    (target / "historico.csv").write_text("já existe", encoding="utf-8")

    assert store_python_dirs(local) == [source]
    copied = migrate_store_python_data(target, store_python_dirs(local))
    assert copied == ["config.json"]  # historico.csv já existia: não sobrescreve
    assert (target / "config.json").read_text(encoding="utf-8") == '{"interval_s": 60}'
    assert (target / "historico.csv").read_text(encoding="utf-8") == "já existe"
    assert migrate_store_python_data(target, store_python_dirs(local)) == []  # segunda vez


def test_sem_pasta_da_store_nao_migra_nada(tmp_path):
    from desk_ctrl.config import migrate_store_python_data, store_python_dirs

    assert store_python_dirs(tmp_path) == []
    assert migrate_store_python_data(tmp_path / "destino", []) == []
    assert not (tmp_path / "destino").exists()


def _origem(tmp_path: Path) -> Path:
    """Pasta antiga com os quatro arquivos."""
    source = tmp_path / "origem"
    source.mkdir()
    for name in ("config.json", "historico.csv", "cores.json", "tsv-importado.txt"):
        (source / name).write_text(f"{name} " * 500, encoding="utf-8")
    return source


def _conteudo(folder: Path) -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in folder.iterdir()}


def test_migra_as_cores_sem_sobrescrever(tmp_path):
    source, target = _origem(tmp_path), tmp_path / "destino"
    assert "cores.json" in migrate_store_python_data(target, [source])
    assert _conteudo(target) == _conteudo(source)

    (target / "cores.json").write_text("novas", encoding="utf-8")
    assert migrate_store_python_data(target, [source]) == []
    assert (target / "cores.json").read_text(encoding="utf-8") == "novas"


@pytest.mark.parametrize("pedaco", [0, 1000])
def test_copia_que_falha_nao_deixa_pedaco_nem_impede_os_outros(tmp_path, monkeypatch, pedaco):
    source, target = _origem(tmp_path), tmp_path / "destino"
    before = _conteudo(source)
    real = shutil.copy2

    def copy_cut(origin: Path, destination: Path) -> None:
        if Path(origin).name != "historico.csv":
            real(origin, destination)
            return
        if pedaco:
            Path(destination).write_bytes(Path(origin).read_bytes()[:pedaco])
        raise OSError(28, "disco cheio")

    with monkeypatch.context() as m:
        m.setattr(shutil, "copy2", copy_cut)
        copied = migrate_store_python_data(target, [source])
    assert copied == ["config.json", "cores.json", "tsv-importado.txt"]
    assert sorted(_conteudo(target)) == copied  # nem pedaço nem temporário

    assert migrate_store_python_data(target, [source]) == ["historico.csv"]
    assert _conteudo(target) == _conteudo(source) == before


def test_destino_so_aparece_com_o_arquivo_inteiro(tmp_path, monkeypatch):
    source, target = _origem(tmp_path), tmp_path / "destino"
    real = shutil.copy2

    def copy_watching(origin: Path, destination: Path) -> None:
        real(origin, destination)
        assert not (target / Path(origin).name).exists()

    monkeypatch.setattr(shutil, "copy2", copy_watching)
    assert len(migrate_store_python_data(target, [source])) == 4


def test_troca_que_falha_limpa_o_temporario_mesmo_somente_leitura(tmp_path, monkeypatch):
    source, target = _origem(tmp_path), tmp_path / "destino"
    (source / "historico.csv").chmod(0o444)
    real = Path.replace

    def replace_denied(self: Path, destination: Path) -> Path:
        if Path(destination).name == "historico.csv":
            raise PermissionError("em uso")
        return real(self, destination)

    monkeypatch.setattr(Path, "replace", replace_denied)
    copied = migrate_store_python_data(target, [source])
    (source / "historico.csv").chmod(0o666)  # o pytest precisa poder apagar
    assert copied == sorted(_conteudo(target))
    assert "historico.csv" not in copied and len(copied) == 3


@pytest.mark.parametrize(("dono", "nome"), [(shutil, "copy2"), (Path, "replace")])
def test_migracao_insiste_quando_a_falha_e_passageira(tmp_path, monkeypatch, dono, nome):
    source, target = _origem(tmp_path), tmp_path / "destino"
    real = getattr(dono, nome)
    falhas = []

    def denied_once(origin: Path, destination: Path) -> object:
        if not falhas:
            falhas.append(destination)
            raise PermissionError("antivírus segurando o arquivo")
        return real(origin, destination)

    monkeypatch.setattr(dono, nome, denied_once)
    assert len(migrate_store_python_data(target, [source])) == 4
    assert falhas and _conteudo(target) == _conteudo(source)


def test_pasta_que_nega_criar_arquivo_falha_na_hora(tmp_path, monkeypatch):
    """O `tempfile` do Windows tentaria outro nome sem fim, e o app não abriria."""
    source, target = _origem(tmp_path), tmp_path / "destino"
    target.mkdir()
    calls = []

    def denied(*args: object, **kwargs: object) -> None:
        calls.append(args)
        if len(calls) > 100:
            raise RuntimeError("insistiu demais")  # falha em vez de travar o teste
        raise PermissionError("acesso negado")

    with monkeypatch.context() as m:
        m.setattr(os, "open", denied)
        m.setattr(shutil, "copy2", denied)
        copied = migrate_store_python_data(target, [source])
    assert copied == [] and calls
    assert _conteudo(target) == {}


@pytest.mark.parametrize("falha", [False, True])
def test_migracao_nao_toca_em_arquivo_alheio_parecido_com_o_temporario(
    tmp_path, monkeypatch, falha
):
    source, target = _origem(tmp_path), tmp_path / "destino"
    target.mkdir()
    alheios = {f"historico.csv{end}": "meu" for end in (".copiando", ".tmp", ".x.copiando")}
    for name, text in alheios.items():
        (target / name).write_text(text, encoding="utf-8")
    if falha:

        def copy_denied(origin: Path, destination: Path) -> None:
            raise PermissionError("em uso")

        monkeypatch.setattr(shutil, "copy2", copy_denied)
    copied = migrate_store_python_data(target, [source])
    assert len(copied) == (0 if falha else 4)
    expected = {} if falha else _conteudo(source)
    assert _conteudo(target) == expected | alheios


def test_aparelhos_fora_da_barra_ignoram_o_que_nao_e_id():
    assert from_dict({"off_bar": ["a", 3, "", "a", None, "b"]}).off_bar == ["a", "b"]
    assert from_dict({"off_bar": "a"}).off_bar == []
