import ctypes as ct
import os
from pathlib import Path


class Guid(ct.Structure):
    _fields_ = [
        ("Data1", ct.c_uint32),
        ("Data2", ct.c_uint16),
        ("Data3", ct.c_uint16),
        ("Data4", ct.c_uint8 * 8),
    ]


def get_app_data_dir() -> Path:
    root = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    return Path(root) / "desk-ctrl"


def format_win32_error(operation: str, code: int | None = None) -> OSError:
    if code is None:
        code = ct.get_last_error()
    return OSError(f"{operation}: Win32 {code}: {ct.FormatError(code).strip()}")


def bind(function, result, *arguments):
    function.restype = result
    function.argtypes = arguments
    return function
