"""Brilho da tela de notebook, que não fala DDC/CI: quem muda é o Windows, por WMI.

WMI é o serviço do Windows que informa e controla partes do PC. Aqui ele é chamado direto por
COM, porque abrir um PowerShell a cada passo da roda do mouse seria lento demais.
"""

from __future__ import annotations

import ctypes as ct
import uuid
from contextlib import contextmanager, suppress
from ctypes import wintypes as w

from desk_ctrl.win32_common import Guid, bind

HRESULT = ct.c_int32
CLSCTX_INPROC_SERVER = 1
FORWARD_ONLY = 0x30  # WBEM_FLAG_RETURN_IMMEDIATELY | WBEM_FLAG_FORWARD_ONLY
TIMEOUT_MS = 4000
VT_I4, VT_R4, VT_R8, VT_BSTR, VT_BOOL, VT_UI1 = 3, 4, 5, 8, 11, 17
# Posição de cada método nas tabelas das interfaces COM do WMI
RELEASE, CONNECT_SERVER, EXEC_QUERY, GET_OBJECT, EXEC_METHOD = 2, 3, 20, 6, 24
NEXT, GET, PUT, SPAWN_INSTANCE, GET_METHOD = 4, 4, 5, 15, 19


class _Value(ct.Union):
    _fields_ = [("number", ct.c_int32), ("byte", ct.c_uint8), ("text", ct.c_void_p),
                ("single", ct.c_float), ("double", ct.c_double),
                ("room", ct.c_void_p * 2)]  # fmt: skip


class Variant(ct.Structure):
    _fields_ = [("vt", ct.c_uint16), ("reserved", ct.c_uint16 * 3), ("value", _Value)]


def _guid(text: str) -> Guid:
    return Guid.from_buffer_copy(uuid.UUID(text).bytes_le)


def _check(code: int, what: str) -> None:
    if code < 0:
        raise OSError(f"WMI: {what} falhou (0x{code & 0xFFFFFFFF:08X})")


class _Com:
    """Um ponteiro de interface COM, chamado pela posição do método."""

    def __init__(self, pointer) -> None:
        self.pointer = pointer

    def call(self, index: int, what: str, *args) -> int:
        table = ct.cast(self.pointer, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
        types = [type(a) if isinstance(a, ct._SimpleCData) else ct.c_void_p for a in args]
        method = ct.WINFUNCTYPE(HRESULT, ct.c_void_p, *types)(table[index])
        code = method(self.pointer, *args)
        _check(code, what)
        return code

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        table = ct.cast(self.pointer, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
        ct.WINFUNCTYPE(ct.c_ulong, ct.c_void_p)(table[RELEASE])(self.pointer)


class Wmi:
    """Uma conexão com um espaço de nomes do WMI. Usar sempre na mesma thread."""

    def __init__(self, namespace: str) -> None:
        ole, aut = ct.WinDLL("ole32", winmode=0x800), ct.WinDLL("oleaut32", winmode=0x800)
        self._new = bind(aut.SysAllocString, ct.c_void_p, w.LPCWSTR)
        self._free = bind(aut.SysFreeString, None, ct.c_void_p)
        self._clear = bind(aut.VariantClear, HRESULT, ct.POINTER(Variant))
        ole.CoInitializeEx(None, 0)  # já iniciado nesta thread também serve
        create = bind(ole.CoCreateInstance, HRESULT, ct.POINTER(Guid), ct.c_void_p, w.DWORD,
                      ct.POINTER(Guid), ct.POINTER(ct.c_void_p))  # fmt: skip
        blanket = bind(ole.CoSetProxyBlanket, HRESULT, ct.c_void_p, w.DWORD, w.DWORD, ct.c_void_p,
                       w.DWORD, w.DWORD, ct.c_void_p, w.DWORD)  # fmt: skip
        pointer = ct.c_void_p()
        _check(
            create(
                _guid("4590f811-1d3a-11d0-891f-00aa004b2e24"), None, CLSCTX_INPROC_SERVER,
                _guid("dc12a687-737f-11cf-884d-00aa004b2e24"), pointer,
            ),
            "abrir",
        )  # fmt: skip
        service = ct.c_void_p()
        with _Com(pointer) as locator, self._text(namespace) as name:
            locator.call(
                CONNECT_SERVER, "conectar", name, None, None, None, ct.c_long(0x80), None, None,
                ct.byref(service),
            )  # fmt: skip
        self._service = _Com(service)
        _check(blanket(service, 10, 0, None, 3, 3, None, 0), "autorizar")

    def close(self) -> None:
        self._service.__exit__()

    @contextmanager
    def _text(self, text: str):
        value = self._new(text)
        try:
            yield ct.c_void_p(value)
        finally:
            self._free(value)

    def _get(self, item: _Com, name: str):
        value = Variant()
        with self._text(name) as key:
            item.call(GET, f"ler {name}", key, ct.c_long(0), ct.byref(value), None, None)
        try:
            if value.vt == VT_BSTR:
                return ct.wstring_at(value.value.text)
            if value.vt == VT_UI1:
                return value.value.byte
            if value.vt == VT_BOOL:
                return bool(value.value.number & 0xFFFF)
            if value.vt == VT_R4:
                return value.value.single
            if value.vt == VT_R8:
                return value.value.double
            return value.value.number if value.vt == VT_I4 else None
        finally:
            self._clear(value)

    def _put(self, item: _Com, name: str, content) -> None:
        value = Variant()
        if isinstance(content, str):
            value.vt, value.value.text = VT_BSTR, self._new(content)
        else:
            value.vt, value.value.number = VT_I4, content
        try:
            with self._text(name) as key:
                item.call(
                    PUT, f"preencher {name}", key, ct.c_long(0), ct.byref(value), ct.c_long(0)
                )  # fmt: skip
        finally:
            self._clear(value)

    def query(
        self, text: str, names: tuple[str, ...], timeout_ms: int = TIMEOUT_MS
    ) -> list[tuple]:
        """As colunas `names` de cada linha que a consulta devolve."""
        rows, pointer = [], ct.c_void_p()
        with self._text("WQL") as language, self._text(text) as wql:
            self._service.call(
                EXEC_QUERY, "consultar", language, wql, ct.c_long(FORWARD_ONLY), None,
                ct.byref(pointer),
            )  # fmt: skip
        with _Com(pointer) as found:
            while True:
                item, count = ct.c_void_p(), ct.c_ulong()
                found.call(
                    NEXT, "ler", ct.c_long(timeout_ms), ct.c_ulong(1), ct.byref(item),
                    ct.byref(count),
                )  # fmt: skip
                if not count.value:
                    return rows
                with _Com(item) as row:
                    rows.append(tuple(self._get(row, name) for name in names))

    def run(self, kind: str, path: str, method: str, values: dict, answer: str = ""):
        """Executa `method` em `path`, um objeto da classe `kind`."""
        owner, signature, filled, result = (ct.c_void_p() for _ in range(4))
        with self._text(kind) as name:
            self._service.call(
                GET_OBJECT, f"abrir {kind}", name, ct.c_long(0), None, ct.byref(owner), None
            )
        with _Com(owner) as item:
            item.call(
                GET_METHOD, f"abrir {method}", ct.c_wchar_p(method), ct.c_long(0),
                ct.byref(signature), None,
            )  # fmt: skip
        with _Com(signature) as item:
            item.call(SPAWN_INSTANCE, "preparar", ct.c_long(0), ct.byref(filled))
        with _Com(filled) as inputs:
            for name, value in values.items():
                self._put(inputs, name, value)
            with self._text(path) as where, self._text(method) as what:
                self._service.call(
                    EXEC_METHOD, method, where, what, ct.c_long(0), None, inputs.pointer,
                    ct.byref(result), None,
                )  # fmt: skip
        if result:
            with _Com(result) as output:
                return self._get(output, answer) if answer else None
        return None


def instance_key(name: str) -> str:
    r"""A mesma chave para o nome do WMI e para o caminho que o Windows dá à tela.

    `DISPLAY\LGD0555\4&abc&0&UID1_0` e `\\?\DISPLAY#LGD0555#4&abc&0&UID1#{…}`.
    """
    parts = name.removeprefix("\\\\?\\").replace("#", "\\").split("\\")[:3]
    return "\\".join(parts).rsplit("_", 1)[0].casefold() if len(parts) == 3 else ""


class InternalPanels:
    """As telas que o próprio Windows controla: a do notebook e a de alguns tudo-em-um."""

    def __init__(self, connect=lambda: Wmi(r"root\wmi")) -> None:
        self._connect = connect
        self._wmi = None

    def _ask(self, operation):
        """Repete uma vez com conexão nova: o serviço WMI pode ter reiniciado."""
        for last in (False, True):
            try:
                if self._wmi is None:
                    self._wmi = self._connect()
                return operation(self._wmi)
            except OSError:
                if self._wmi is not None:
                    with suppress(OSError):
                        self._wmi.close()
                    self._wmi = None
                if last:
                    raise
        return None

    def levels(self) -> dict[str, int]:
        """Brilho de cada tela interna; vazio em PC de mesa, onde o Windows responde com erro."""
        text = "SELECT InstanceName, CurrentBrightness FROM WmiMonitorBrightness WHERE Active=TRUE"
        try:
            found = self._ask(lambda wmi: wmi.query(text, ("InstanceName", "CurrentBrightness")))
        except OSError:
            return {}
        return {instance_key(name): level for name, level in found if level is not None}

    def write(self, device_path: str, percent: int) -> None:
        wanted = instance_key(device_path)
        kind = "WmiMonitorBrightnessMethods"

        def change(wmi) -> None:
            for name, path in wmi.query(f"SELECT * FROM {kind}", ("InstanceName", "__RELPATH")):
                if instance_key(name) == wanted:
                    values = {"Timeout": 1, "Brightness": percent}
                    wmi.run(kind, path, "WmiSetBrightness", values)
                    return
            raise OSError("Tela do notebook indisponível")

        self._ask(change)
