"""Descobre qual sequência de comandos muda as luzes do AURA desta placa, com você olhando.

Para o LightingService da ASUS enquanto roda (o Windows pede permissão uma vez) e o religa no fim.
Nada é gravado na memória da placa. `--simular` só mostra os pacotes.
"""

from __future__ import annotations

import ctypes
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from desk_ctrl.rgb_aura import find_aura_path, packet  # noqa: E402
from desk_ctrl.win32_hid import Win32HidDevice  # noqa: E402

RESULT = ROOT / "build" / "teste-luzes.json"
SERVICE = "LightingService"
HEADERS, HEADER_LEDS, PER_PACKET = 3, 120, 20
BOARD_DIRECT = 4
STATIC, RAINBOW, DIRECT = 1, 5, 0xFF


def frame(color, flag: int) -> list[bytes]:
    """Cor de cada LED, enviada na hora: a placa e as três saídas ARGB."""
    packets = [packet(0x40, 0x80 | BOARD_DIRECT, 0, 1, *color)]
    for header in range(HEADERS):
        for offset in range(0, HEADER_LEDS, PER_PACKET):
            last = 0x80 if offset + PER_PACKET >= HEADER_LEDS else 0
            packets.append(
                packet(0x40, last | header, offset, flag | PER_PACKET, *(color * PER_PACKET))
            )
    return packets


def effect(channels, number: int, color=(0, 0, 0)) -> list[bytes]:
    packets = []
    for slot, channel in enumerate(channels):
        packets.append(packet(0x35, channel, 0, 0, number))
        packets.append(packet(0x36, 0, 1 << slot, 0, *bytes(3 * slot), *color))
    return packets


ENABLE = [packet(0x38, 1, 1), packet(0x38, 0, 1)]
FIRST_GENERATION = [packet(0x52, 0x53, 0, 1)]
NEW, OLD = (0, 0x10, 0x11, 0x12), (0, 1, 2, 3)


def modes(channels) -> list[bytes]:
    return [packet(0x35, channel, 0, 0, DIRECT) for channel in channels]


TESTS = (
    ("VERDE", ENABLE + modes(NEW) + frame((0, 255, 0), 0x20)),
    ("AZUL", modes(OLD) + frame((0, 0, 255), 0)),
    ("VERMELHO", ENABLE + effect(NEW, STATIC, (255, 0, 0))),
    ("ROXO", effect(OLD, STATIC, (160, 0, 255))),
    ("ARCO-ÍRIS em movimento", ENABLE + effect(NEW, RAINBOW)),
    ("ARCO-ÍRIS em movimento (outro jeito)", effect(OLD, RAINBOW)),
    ("CIANO", FIRST_GENERATION + modes(OLD) + frame((0, 255, 255), 0)),
    ("LARANJA", FIRST_GENERATION + effect(OLD, STATIC, (255, 80, 0))),
)


def service_running() -> bool:
    query = subprocess.run(["sc", "query", SERVICE], capture_output=True, text=True)
    return "RUNNING" in query.stdout


def pause_service(done: Path) -> None:
    """Uma permissão só: o mesmo processo para o serviço e o religa no fim (ou em 10 minutos)."""
    script = (
        f"Stop-Service {SERVICE} -Force; "
        f"for($i=0; $i -lt 600 -and -not (Test-Path '{done}'); $i++) {{ Start-Sleep 1 }}; "
        f"Start-Service {SERVICE}"
    )
    ctypes.windll.shell32.ShellExecuteW(
        None, "runas", "powershell.exe", f'-NoProfile -Command "{script}"', None, 0
    )
    for _ in range(40):
        if not service_running():
            return
        time.sleep(0.5)


def main() -> int:
    if "--simular" in sys.argv:
        for name, packets in TESTS:
            print(name, len(packets), *(p[:12].hex(" ") for p in packets[:6]), sep="\n  ")
        return 0
    path = find_aura_path()
    if path is None:
        print("Controlador AURA não encontrado.")
        return 1
    print("Teste das luzes do gabinete. São 8 tentativas; olhe para o gabinete em cada uma.\n")
    print("O Windows vai pedir permissão para pausar o serviço de luzes da ASUS. Aceite.\n")
    # Fora do %TEMP%: o Python da Store o desvia, e o processo do serviço não veria o aviso.
    RESULT.parent.mkdir(exist_ok=True)
    done = RESULT.with_name("teste-luzes.fim")
    done.unlink(missing_ok=True)
    answers = []
    was_running = service_running()
    try:
        if was_running:
            pause_service(done)
        if service_running():
            print("O serviço continua ligado: ele pode trocar a cor de volta.\n")
        with Win32HidDevice.open(path) as device:
            for number, (name, packets) in enumerate(TESTS, 1):
                error = ""
                try:
                    for data in packets:
                        device.write(data)
                        time.sleep(0.004)
                except OSError as problem:
                    error = str(problem)
                print(f"{number} de {len(TESTS)}: deveria ficar {name}. {error}")
                answer = input("  Ficou? (s = sim, n = não, ou escreva o que mudou): ").strip()
                answers.append(
                    {"teste": name, "resposta": answer, "erro": error, "servico": service_running()}
                )
    finally:
        done.write_text("", encoding="utf-8")
        RESULT.write_text(json.dumps(answers, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\nPronto. O serviço da ASUS está sendo religado e as respostas foram salvas.")
    input("Aperte Enter para fechar.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
