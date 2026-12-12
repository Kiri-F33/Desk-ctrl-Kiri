"""Sonda de frames HID crus dos dongles, para descobrir como a carga (cabo) aparece.

Uso (da pasta do projeto):

    .venv\\Scripts\\python -m tools.sonda_carga --rotulo "sem cabo"
    .venv\\Scripts\\python -m tools.sonda_carga --rotulo "com cabo"

Cada execução acrescenta uma seção rotulada em `tools/provas/carga-ak820.md` e
`tools/provas/carga-x11.md`. Só lê: no AK820 envia o mesmo pedido `20 01` que o app já envia;
no X11 apenas lê os frames de status que o dongle manda sozinho.

Lê todos os dongles X11 plugados, com uma subseção por ID (o mesmo do app). Sem identidade (porta
ou serial), não há como separá-los: lê só um, sem subseção. Se algum tiver identidade, os canais
sem identidade ficam de fora, como no app.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from desk_ctrl.hid_battery import (
    KNOWN_DONGLES,
    SONIX,
    SONIX_READ_ATTEMPTS,
    SONIX_READ_TIMEOUT_MS,
    XENTA_BATTERY_EVENT,
    XENTA_FRAME_LEN,
    XENTA_READ_TIMEOUT_MS,
    XENTA_STATE_CHARGING,
    HidBackend,
    HidCollection,
    HidHandle,
    KnownDongle,
    WinHidBackend,
    _find_collection,
    _is_sonix_channel,
    _xenta_groups,
    build_sonix_query,
    device_key,
    dongle_device_id,
    parse_sonix_reply,
    parse_xenta_status,
)

PROVAS_DIR = Path(__file__).resolve().parent / "provas"
ARQUIVOS = {"AJAZZ AK820 MAX": "carga-ak820.md", "Attack Shark X11": "carga-x11.md"}


def formatar_hex(frame: bytes) -> str:
    """Bytes em hex minúsculo separados por espaço, ex.: `00 20 01 00 16`."""
    return " ".join(f"{b:02x}" for b in frame)


def _capturar_sonix(handle: HidHandle, col: HidCollection, amostras: int) -> list[bytes]:
    frames: list[bytes] = []
    for _ in range(amostras):
        if not handle.write(build_sonix_query(col.output_len)):
            break
        for _ in range(SONIX_READ_ATTEMPTS):
            data = handle.read(col.input_len, SONIX_READ_TIMEOUT_MS)
            if data is None:
                break
            frames.append(data)
            if parse_sonix_reply(data) is not None:
                break
    return frames


def _capturar_xenta(handle: HidHandle, col: HidCollection, amostras: int) -> list[bytes]:
    frames: list[bytes] = []
    for _ in range(amostras):
        data = handle.read(col.input_len, XENTA_READ_TIMEOUT_MS)
        if data is None:
            break
        frames.append(data)
    return frames


def _canais(collections: list[HidCollection], dongle: KnownDongle) -> dict[str, HidCollection]:
    """Canais do aparelho. Chave: o ID do dongle X11 com identidade; nos demais, o nome."""
    if dongle.protocol == SONIX:
        col = _find_collection(collections, dongle, _is_sonix_channel)
        return {} if col is None else {dongle.name: col}
    return {
        dongle_device_id(dongle, instance) if instance else dongle.name: col
        for instance, col in _xenta_groups(collections, dongle)
    }


def _ids_do_aparelho(dongle: KnownDongle, chaves: Iterable[str]) -> list[str]:
    """Das chaves, só os IDs de dongle (com identidade) deste aparelho, em ordem."""
    return sorted(c for c in set(chaves) if c.startswith(f"{device_key(dongle)}@"))


def _capturar_canal(
    backend: HidBackend, col: HidCollection, dongle: KnownDongle, amostras: int
) -> list[bytes]:
    """Frames de um canal; `[]` se ele estiver ocupado ou falhar."""
    leitor = _capturar_sonix if dongle.protocol == SONIX else _capturar_xenta
    try:
        handle = backend.open(col.path)
        if handle is None:
            return []
        try:
            return leitor(handle, col, amostras)
        finally:
            handle.close()
    except OSError:
        return []


def capturar(backend: HidBackend, amostras: int = 5) -> dict[str, list[bytes]]:
    """Frames crus por aparelho. A chave é o nome ou, no X11 com identidade, o ID de cada dongle.

    Dongle ausente, ocupado ou mudo fica com `[]`; `enumerados` separa o mudo do ausente.
    """
    try:
        collections = backend.collections()
    except OSError:
        collections = []
    resultado: dict[str, list[bytes]] = {}
    for dongle in KNOWN_DONGLES:
        canais = _canais(collections, dongle)
        if not canais:
            resultado[dongle.name] = []
        for chave, col in canais.items():
            resultado[chave] = _capturar_canal(backend, col, dongle, amostras)
    return resultado


def enumerados(backend: HidBackend) -> set[str]:
    """Chaves (as de `capturar`) dos canais HID enumerados, mesmo que fiquem mudos."""
    try:
        collections = backend.collections()
    except OSError:
        return set()
    return {chave for dongle in KNOWN_DONGLES for chave in _canais(collections, dongle)}


def _rotular(dongle: KnownDongle | None, frame: bytes) -> str:
    if dongle is None:
        return ""
    carregando = False
    if dongle.protocol == SONIX:
        nivel = parse_sonix_reply(frame)
    else:
        nivel, carregando = parse_xenta_status(frame) or (None, _eh_quadro_de_carga(frame))
    if nivel is not None:
        return f"bateria={nivel}" + (", carregando" if carregando else "")
    if carregando:
        return "carregando, nível descartado"
    return "não reconhecido (fora do parse do app)"


def _eh_quadro_de_carga(frame: bytes) -> bool:
    """Quadro `03 55 40 03 NN` inteiro, seja qual for o nível."""
    inicio = bytes([0x03, 0x55, XENTA_BATTERY_EVENT, XENTA_STATE_CHARGING])
    return len(frame) >= XENTA_FRAME_LEN and frame[:4] == inicio


def _linhas_frames(dongle: KnownDongle, lista: list[bytes], presente: bool) -> list[str]:
    """Um item por frame; sem frames, uma linha de "mudo" ou "ausente". Termina em branco."""
    linhas: list[str] = []
    if not lista and presente:
        linhas.append("mudo: dongle enumerado, mas nenhum frame respondeu.")
    elif not lista:
        linhas.append("ausente: nenhum frame capturado (canal HID não enumerado).")
    for i, frame in enumerate(lista, 1):
        linhas.append(
            f"{i}. `{formatar_hex(frame)}` ({len(frame)} bytes) {_rotular(dongle, frame)}"
        )
    return [*linhas, ""]


def formatar_secao(
    rotulo: str,
    frames: dict[str, list[bytes]],
    so: str | None = None,
    presentes: set[str] | None = None,
) -> str:
    """Texto markdown da seção. `so` limita a um aparelho (nome); None junta todos.

    `presentes` são as chaves enumeradas: sem frames, elas saem como "mudo", as demais como
    "ausente". Cada dongle X11 com identidade ganha uma subseção com o seu ID.
    """
    presentes = presentes or set()
    agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    linhas = [f"## {rotulo} ({agora})", ""]
    for dongle in KNOWN_DONGLES:
        if so is not None and dongle.name != so:
            continue
        lista = frames.get(dongle.name, [])
        ids = _ids_do_aparelho(dongle, [*frames, *presentes])
        linhas.append(f"### {dongle.name}")
        if lista or not ids:
            linhas += _linhas_frames(dongle, lista, dongle.name in presentes)
        for device_id in ids:
            linhas.append(f"#### {device_id}")
            linhas += _linhas_frames(dongle, frames.get(device_id, []), device_id in presentes)
    return "\n".join(linhas) + "\n"


def _cabecalho(dongle: KnownDongle) -> str:
    return (
        f"# Carga: frames crus do {dongle.name}\n\n"
        "Capturas feitas por `tools/sonda_carga.py` "
        f"(VID {dongle.vid:04X}, PID {dongle.pid:04X}).\n\n"
        "Conclusão: pendente (preencher depois da captura com cabo).\n\n"
    )


def _criar_backend() -> HidBackend:
    return WinHidBackend()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.sonda_carga",
        description=(
            "Captura frames HID crus dos dongles (AK820 e X11) e acrescenta uma seção rotulada "
            "em tools/provas/carga-ak820.md e tools/provas/carga-x11.md. Só lê; no AK820 envia "
            "o mesmo pedido 20 01 que o app já envia. Lê todos os dongles X11 plugados, com uma "
            "subseção por ID; sem identidade (porta ou serial), lê só um."
        ),
    )
    parser.add_argument(
        "--rotulo", required=True, help='situação capturada, ex.: "sem cabo" ou "com cabo"'
    )
    parser.add_argument("--amostras", type=int, default=5, help="amostras por dongle (padrão 5)")
    args = parser.parse_args(argv)

    backend = _criar_backend()
    frames = capturar(backend, args.amostras)
    presentes = enumerados(backend)
    PROVAS_DIR.mkdir(parents=True, exist_ok=True)
    for dongle in KNOWN_DONGLES:
        caminho = PROVAS_DIR / ARQUIVOS[dongle.name]
        texto = formatar_secao(args.rotulo, frames, so=dongle.name, presentes=presentes)
        if not caminho.exists():
            texto = _cabecalho(dongle) + texto
        with caminho.open("a", encoding="utf-8") as f:
            f.write(texto)
        for chave in _ids_do_aparelho(dongle, frames) or [dongle.name]:
            nome = dongle.name if chave == dongle.name else f"{dongle.name} {chave}"
            print(f"{nome}: {len(frames[chave])} frames -> {caminho}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
