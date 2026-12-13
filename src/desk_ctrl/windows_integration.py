"""Paths, per-user startup settings and the application icon format."""

from pathlib import Path
import struct
import sys


RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE_NAME = "DeskCtrl"
SINGLE_INSTANCE_NAME = "desk_ctrl_single_instance"
ICO_SIZES = (16, 24, 32, 48, 256)
_ICON_HEADER = struct.Struct("<HHH")
_ICON_ENTRY = struct.Struct("<BBBBHHII")
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def find_icon_path(root: Path | None = None) -> Path:
    return (root or project_root()) / "assets" / "desk-ctrl.ico"


def find_pythonw(root: Path | None = None) -> Path:
    venv = (root or project_root()) / ".venv" / "Scripts" / "pythonw.exe"
    if venv.is_file():
        return venv
    executable = Path(sys.executable)
    sibling = executable.with_name("pythonw.exe")
    return sibling if sibling.is_file() else executable


def build_launch_command(root: Path | None = None) -> str:
    root = root or project_root()
    main_py = root / "src" / "desk_ctrl" / "__main__.py"
    return f'"{find_pythonw(root)}" "{main_py}"'


def _validate_png(frame: bytes, size: int) -> None:
    if len(frame) < 33 or not frame.startswith(_PNG_SIGNATURE + b"\0\0\0\rIHDR"):
        raise ValueError("Frame ICO sem cabeçalho PNG válido")
    if struct.unpack_from(">II", frame, 16) != (size, size):
        raise ValueError("Dimensões PNG incompatíveis com a entrada ICO")


def encode_ico(png_frames: dict[int, bytes]) -> bytes:
    if not png_frames or any(not 1 <= size <= 256 for size in png_frames):
        raise ValueError("ICO requer frames entre 1 e 256 px")
    entries = [_ICON_HEADER.pack(0, 1, len(png_frames))]
    payloads = []
    offset = _ICON_HEADER.size + _ICON_ENTRY.size * len(png_frames)
    for size, frame in sorted(png_frames.items()):
        _validate_png(frame, size)
        dimension = size % 256
        entries.append(_ICON_ENTRY.pack(dimension, dimension, 0, 0, 1, 32, len(frame), offset))
        payloads.append(frame)
        offset += len(frame)
    return b"".join(entries + payloads)


def parse_ico_sizes(data: bytes) -> tuple[int, ...]:
    if len(data) < _ICON_HEADER.size:
        raise ValueError("Cabeçalho ICO incompleto")
    reserved, image_type, count = _ICON_HEADER.unpack_from(data)
    entries_end = _ICON_HEADER.size + _ICON_ENTRY.size * count
    if reserved != 0 or image_type != 1 or not count or entries_end > len(data):
        raise ValueError("Diretório ICO inválido")
    sizes = []
    for entry in range(_ICON_HEADER.size, entries_end, _ICON_ENTRY.size):
        width, height, _, _, _, _, length, offset = _ICON_ENTRY.unpack_from(data, entry)
        if width != height or offset < entries_end or offset + length > len(data):
            raise ValueError("Entrada ICO inválida")
        size = width or 256
        _validate_png(data[offset:offset + length], size)
        sizes.append(size)
    return tuple(sizes)
