import sys

from desk_ctrl.battery import BatteryReadError, read_all


def list_devices() -> None:
    try:
        devices = read_all()
    except (BatteryReadError, ValueError) as exc:  # nunca traceback na linha de comando
        print(f"Erro ao ler a bateria: {exc}")
        return
    if not devices:
        print("Nenhum dispositivo com bateria encontrado.")
    for device in devices:
        print(f"{device.name}: {device.level}% ({device.via})")


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if "--tray" in args:
        # import tardio: o modo terminal não precisa do Qt
        from desk_ctrl.unified import run_unified

        return run_unified()
    if "--quit" in args:
        from desk_ctrl.unified import quit_running_instance

        return quit_running_instance()
    list_devices()
    return 0


if __name__ == "__main__":
    # Nomes com emoji quebram o console em cp1252.
    sys.stdout.reconfigure(errors="replace")
    sys.exit(main())
