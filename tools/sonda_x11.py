"""Sonda de identidade dos dongles X11 (Attack Shark X11): SÓ LEITURA.

Uso (da pasta do projeto):

    .venv\\Scripts\\python -m tools.sonda_x11
    .venv\\Scripts\\python -m tools.sonda_x11 --rotulo "dois dongles" --saida CAMINHO.md

Para cada dongle X11 presente mostra a identidade de porta USB, as strings HID (serial, produto,
fabricante) e o feature report (leitura) de cada coleção, até 5 frames do canal Xenta, a identidade
escolhida e o ID final. Não escreve nada no aparelho: nada de `write`, `HidD_SetFeature` ou
`HidD_SetOutputReport`.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol

from desk_ctrl.hid_battery import (
    KNOWN_DONGLES,
    XENTA,
    XENTA_READ_TIMEOUT_MS,
    HidBackend,
    HidCollection,
    KnownDongle,
    WinHidBackend,
    _is_xenta_channel,
    dongle_device_id,
)

PROVAS_DIR = Path(__file__).resolve().parent / "provas"
STRINGS = ("serial", "product", "manufacturer")
MAX_FRAMES = 5
X11 = next(d for d in KNOWN_DONGLES if d.protocol == XENTA)


class SondaBackend(HidBackend, Protocol):
    """HidBackend com as leituras extras da sonda (todas só leitura)."""

    def port_identity(self, path: str) -> str: ...
    def read_string(self, path: str, which: str) -> str: ...
    def feature_length(self, path: str) -> int: ...
    def read_feature(self, path: str, length: int) -> bytes | None: ...


@dataclass
class ColecaoInfo:
    col: HidCollection
    strings: dict[str, str]
    feature_len: int
    feature: bytes | None
    frames: list[bytes] = field(default_factory=list)


@dataclass
class DongleInfo:
    porta: str
    identidade: str
    device_id: str
    colecoes: list[ColecaoInfo]


def formatar_hex(frame: bytes) -> str:
    return " ".join(f"{b:02x}" for b in frame)


def _ler_frames(backend: HidBackend, col: HidCollection, amostras: int) -> list[bytes]:
    handle = backend.open(col.path)
    if handle is None:
        return []
    frames: list[bytes] = []
    try:
        for _ in range(amostras):
            data = handle.read(col.input_len, XENTA_READ_TIMEOUT_MS)
            if data is None:
                break
            frames.append(data)
    finally:
        handle.close()
    return frames


def _info_colecao(backend: SondaBackend, col: HidCollection, amostras: int) -> ColecaoInfo:
    strings = {which: backend.read_string(col.path, which) for which in STRINGS}
    tamanho = backend.feature_length(col.path)
    feature = backend.read_feature(col.path, tamanho) if tamanho > 0 else None
    frames = _ler_frames(backend, col, amostras) if _is_xenta_channel(col) else []
    return ColecaoInfo(col, strings, tamanho, feature, frames)


def coletar(
    backend: SondaBackend, dongle: KnownDongle = X11, amostras: int = MAX_FRAMES
) -> list[DongleInfo]:
    """Um DongleInfo por porta USB com o dongle presente (ordem da enumeração)."""
    try:
        collections = backend.collections()
    except OSError:
        return []
    por_porta: dict[str, list[HidCollection]] = {}
    for col in collections:
        if col.vid == dongle.vid and col.pid == dongle.pid:
            por_porta.setdefault(backend.port_identity(col.path), []).append(col)
    resultado: list[DongleInfo] = []
    for porta, cols in por_porta.items():
        identidade = next((c.instance for c in cols if c.instance), "")
        infos = [_info_colecao(backend, c, min(amostras, MAX_FRAMES)) for c in cols]
        resultado.append(DongleInfo(porta, identidade, dongle_device_id(dongle, identidade), infos))
    return resultado


def formatar(dongles: list[DongleInfo], rotulo: str) -> str:
    agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    linhas = [f"## {rotulo} ({agora})", "", f"Dongles X11 presentes: {len(dongles)}", ""]
    for n, d in enumerate(dongles, 1):
        linhas += [
            f"### Dongle {n}",
            f"- Identidade de porta: `{d.porta or '(não encontrada)'}`",
            f"- Identidade escolhida (instance): `{d.identidade or '(vazia: grupo legado)'}`",
            f"- ID final: `{d.device_id}`",
            "",
        ]
        for c in d.colecoes:
            col = c.col
            linhas.append(
                f"#### Coleção `{col.path}`\n"
                f"- usage_page=0x{col.usage_page:04X} usage=0x{col.usage:04X} "
                f"input_len={col.input_len} output_len={col.output_len}"
            )
            for which in STRINGS:
                linhas.append(f"- {which}: `{c.strings.get(which, '')}`")
            if c.feature_len <= 0:
                linhas.append("- feature report: sem feature report")
            elif c.feature is None:
                linhas.append(f"- feature report ({c.feature_len} bytes): leitura falhou")
            else:
                linhas.append(
                    f"- feature report ({c.feature_len} bytes): `{formatar_hex(c.feature)}`"
                )
            if _is_xenta_channel(col):
                if not c.frames:
                    linhas.append("- frames: nenhum (mudo ou ocupado)")
                for i, frame in enumerate(c.frames, 1):
                    linhas.append(f"- frame {i}: `{formatar_hex(frame)}` ({len(frame)} bytes)")
            linhas.append("")
    return "\n".join(linhas) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.sonda_x11",
        description="Sonda de identidade dos dongles X11. Só leitura.",
    )
    parser.add_argument("--rotulo", default="Captura", help="título da seção")
    parser.add_argument(
        "--saida", help="arquivo markdown onde ACRESCENTAR a seção (além do stdout)"
    )
    args = parser.parse_args(argv)

    texto = formatar(coletar(WinHidBackend()), args.rotulo)
    print(texto)
    if args.saida:
        caminho = Path(args.saida)
        caminho.parent.mkdir(parents=True, exist_ok=True)
        with caminho.open("a", encoding="utf-8") as f:
            f.write(texto)
    return 0


if __name__ == "__main__":
    sys.exit(main())
