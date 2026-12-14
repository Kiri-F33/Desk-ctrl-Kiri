"""Leitura da bateria dos dispositivos (sem dependência de UI)."""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass

# Propriedade PnP que o Windows preenche com a bateria (%) de dispositivos Bluetooth.
# É a última leitura que o Windows conseguiu: com o dispositivo desconectado, fica velha.
BATTERY_PROPERTY_KEY = "{104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2"
# DEVPKEY_Device_IsConnected, preenchida no nó BTHENUM\DEV_<MAC> ou BTHLE\DEV_<MAC>.
CONNECTED_PROPERTY_KEY = "{83DA6326-97A6-4088-9453-A1923F573B29} 15"

# Tipo do dispositivo que o Windows informa no nó do aparelho (BTHENUM\DEV_ / BTHLE\DEV_).
CATEGORY_PROPERTY_KEY = "DEVPKEY_DeviceContainer_Category"  # ex.: Input.Mouse
CLASS_OF_DEVICE_PROPERTY_KEY = "DEVPKEY_Bluetooth_ClassOfDevice"  # só Bluetooth clássico

VIA_BLUETOOTH = "Bluetooth"

KIND_KEYBOARD = "keyboard"
KIND_MOUSE = "mouse"
KIND_HEADSET = "headset"
KIND_CONTROLLER = "controller"
KIND_PHONE = "phone"
# Só por escolha do usuário (o Windows e o dongle nunca informam estes).
KIND_HEADPHONES = "headphones"  # Fone de ouvido
KIND_HEADSET_MIC = "headset_mic"  # Headset (com microfone)
KIND_SPEAKER = "speaker"  # Caixa de som
KIND_OTHER = "generic"  # Outro
# Tipos que o usuário pode escolher nas Configurações; "headset" fica para o automático.
ICON_KINDS = (
    KIND_MOUSE,
    KIND_KEYBOARD,
    KIND_HEADPHONES,
    KIND_HEADSET_MIC,
    KIND_SPEAKER,
    KIND_CONTROLLER,
    KIND_PHONE,
    KIND_OTHER,
)

POWERSHELL_TIMEOUT_S = 30

POWERSHELL_SCRIPT = f"""
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'  # consulta que falha é erro, não "nenhum aparelho"
trap {{ [Console]::Error.WriteLine($_.Exception.Message); exit 1 }}  # só o motivo, sem o script
$batteryKey = '{BATTERY_PROPERTY_KEY}'
$connectedKey = '{CONNECTED_PROPERTY_KEY}'
$found = [System.Collections.Generic.List[object]]::new()
$connected = [System.Collections.Generic.List[string]]::new()
$kinds = [System.Collections.Generic.List[object]]::new()
$categoryKey = '{CATEGORY_PROPERTY_KEY}'
$codKey = '{CLASS_OF_DEVICE_PROPERTY_KEY}'
$names = @{{}}
foreach ($d in (Get-PnpDevice -PresentOnly | Where-Object InstanceId -like 'BTH*')) {{
    $names[$d.InstanceId] = $d.FriendlyName
}}
if ($names.Count -gt 0) {{
    # Uma chamada só para todos: por dispositivo leva ~20 s, em lote menos de 1 s.
    # ThrottleLimit 1: em paralelo, o cmdlet repete uns aparelhos e perde outros, sem erro.
    # SilentlyContinue: um aparelho que some entre as duas consultas não derruba a leitura.
    $props = @(Get-PnpDeviceProperty -InstanceId @($names.Keys) `
        -KeyName $batteryKey, $connectedKey, $categoryKey, $codKey `
        -ThrottleLimit 1 -ErrorAction SilentlyContinue -ErrorVariable propErrors)
    if ($props.Count -eq 0) {{
        $reason = @('o Windows não devolveu nenhuma propriedade dos aparelhos Bluetooth')
        $reason += @($propErrors | Select-Object -First 1)
        throw ($reason -join ': ')
    }}
    foreach ($p in $props) {{
        if ($null -eq $p.Data) {{ continue }}
        $isDeviceNode = $p.InstanceId -match '^BTH(ENUM|LE)\\\\DEV_'
        # `-as` devolve nulo se o valor não for número (parse_devices ignora); `[int]` daria erro.
        if ($p.KeyName -eq $batteryKey) {{
            $found.Add([pscustomobject]@{{ name = $names[$p.InstanceId];
                id = $p.InstanceId; level = ($p.Data -as [int]) }})
        }} elseif ($p.KeyName -eq $connectedKey) {{
            if ($isDeviceNode -and $p.Data -eq $true) {{ $connected.Add($p.InstanceId) }}
        }} elseif ($isDeviceNode -and $p.KeyName -eq $categoryKey) {{
            $kinds.Add([pscustomobject]@{{ id = $p.InstanceId; category = (@($p.Data) -join ';') }})
        }} elseif ($isDeviceNode -and $p.KeyName -eq $codKey) {{
            $kinds.Add([pscustomobject]@{{ id = $p.InstanceId; cod = ($p.Data -as [int64]) }})
        }}
    }}
}}
ConvertTo-Json -InputObject @{{ devices = $found; connected = $connected; kinds = $kinds }} `
    -Depth 3 -Compress
"""

_MAC_RE = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{12}(?![0-9A-Fa-f])")
_NAME_SUFFIX_RE = re.compile(r"\s+Hands-Free AG$", re.IGNORECASE)

Runner = Callable[[], str]
Reader = Callable[[], "list[Device]"]


class BatteryReadError(RuntimeError):
    """Falha ao consultar o Windows (PowerShell ausente, erro ou tempo esgotado)."""


@dataclass(frozen=True)
class Device:
    id: str  # estável entre leituras: MAC (Bluetooth) ou chave do dongle (2.4 GHz)
    name: str
    level: int | None  # 0-100; None só nas Configurações: ligado, mas ainda sem leitura
    charging: bool = False
    via: str = VIA_BLUETOOTH
    connected: bool = True  # False: `level` é a última leitura guardada, não a atual
    kind: str = ""  # KIND_*; vazio = o Windows não informou (a interface adivinha pelo nome)


def kind_from_windows(categories: list[str], class_of_device: int | None) -> str:
    """Tipo pelo que o Windows informa: a categoria do aparelho e, sem ela, o Class of Device.

    Categoria `Unknown` (comum em BLE) não decide nada. Devolve "" se nada servir.
    """
    for category in categories:
        lowered = category.lower()
        if any(w in lowered for w in ("headset", "headphone", "audio", "speaker")):
            return KIND_HEADSET
        if "input.mouse" in lowered or "touchpad" in lowered:
            return KIND_MOUSE
        if "input.keyboard" in lowered:
            return KIND_KEYBOARD
        if "input.gaming" in lowered or "gamepad" in lowered or "joystick" in lowered:
            return KIND_CONTROLLER
        if "phone" in lowered:
            return KIND_PHONE
    if class_of_device is None:
        return ""
    major = (class_of_device >> 8) & 0x1F
    if major == 0x04:  # áudio/vídeo
        return KIND_HEADSET
    if major == 0x02:  # telefone
        return KIND_PHONE
    if major == 0x05:  # periférico: bits 7-6 = teclado/apontador, bits 5-2 = subtipo
        if (class_of_device >> 2) & 0x0F in (0x01, 0x02):  # joystick, gamepad
            return KIND_CONTROLLER
        pointer_keyboard = (class_of_device >> 6) & 0x03
        if pointer_keyboard == 0x02:
            return KIND_MOUSE
        if pointer_keyboard in (0x01, 0x03):
            return KIND_KEYBOARD
    return ""


def _kinds_by_mac(entries: list) -> dict[str, str]:
    """Junta categoria e Class of Device de cada MAC e traduz para o tipo."""
    categories: dict[str, list[str]] = {}
    cods: dict[str, int] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        mac = _mac_from_instance_id(str(entry.get("id", "")))
        if mac is None:
            continue
        category = entry.get("category")
        if isinstance(category, str) and category:
            categories.setdefault(mac, []).extend(category.split(";"))
        cod = entry.get("cod")
        if isinstance(cod, int) and not isinstance(cod, bool):
            cods[mac] = cod
    kinds: dict[str, str] = {}
    for mac in categories.keys() | cods.keys():
        kind = kind_from_windows(categories.get(mac, []), cods.get(mac))
        if kind:
            kinds[mac] = kind
    return kinds


def _mac_from_instance_id(instance_id: str) -> str | None:
    macs = _MAC_RE.findall(instance_id)
    return macs[-1].upper() if macs else None


def _clean_name(name: str) -> str:
    return _NAME_SUFFIX_RE.sub("", name).strip()


def parse_devices(json_text: str) -> list[Device]:
    """Converte a saída JSON do PowerShell em dispositivos, sem duplicados por MAC."""
    text = json_text.strip()
    if not text:
        return []
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("esperado um objeto com 'devices' e 'connected'")
    items = data.get("devices") or []
    connected_ids = data.get("connected") or []
    kind_entries = data.get("kinds") or []
    if not all(isinstance(x, list) for x in (items, connected_ids, kind_entries)):
        raise ValueError("'devices', 'connected' e 'kinds' devem ser listas")
    kinds = _kinds_by_mac(kind_entries)
    connected_macs = {
        mac for cid in connected_ids if (mac := _mac_from_instance_id(str(cid))) is not None
    }
    devices: dict[str, Device] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        mac = _mac_from_instance_id(str(item.get("id", "")))
        level = item.get("level")
        if mac is None or isinstance(level, bool) or not isinstance(level, int):
            continue
        if not 0 <= level <= 100 or mac in devices:
            continue
        name = _clean_name(str(item.get("name") or "")) or mac
        devices[mac] = Device(
            id=mac,
            name=name,
            level=level,
            connected=mac in connected_macs,
            kind=kinds.get(mac, ""),
        )
    return list(devices.values())


def run_powershell() -> str:
    """Executa o script no PowerShell e devolve o stdout."""
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", POWERSHELL_SCRIPT],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",  # erro antes da linha do UTF-8 vem na codificação antiga do Windows
            timeout=POWERSHELL_TIMEOUT_S,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:  # o texto da exceção traz o script inteiro
        raise BatteryReadError(
            f"o PowerShell não respondeu em {POWERSHELL_TIMEOUT_S} segundos"
        ) from exc
    except OSError as exc:
        raise BatteryReadError(f"não foi possível executar o PowerShell: {exc}") from exc
    if result.returncode != 0:
        raise BatteryReadError(result.stderr.strip() or f"PowerShell saiu com {result.returncode}")
    return result.stdout


def read_devices(runner: Runner = run_powershell) -> list[Device]:
    """Lê os dispositivos Bluetooth com bateria, conectados ou não.

    `runner` permite trocar o PowerShell nos testes. Saída que não é o JSON esperado (aviso no
    stdout, saída cortada) vira `BatteryReadError`, como as outras falhas de leitura.
    """
    output = runner()
    try:
        return parse_devices(output)
    except ValueError as exc:
        raise BatteryReadError(f"resposta inesperada do PowerShell: {exc}") from exc


def _default_hid_reader() -> list[Device]:
    from desk_ctrl.hid_battery import read_hid_devices  # import tardio: hid_battery importa Device

    return read_hid_devices()


def read_all(
    hid_reader: Reader = _default_hid_reader, bluetooth_reader: Reader = read_devices
) -> list[Device]:
    """Dongles 2.4 GHz + Bluetooth conectado. Bluetooth desconectado tem valor velho e fica fora.

    Se só o Bluetooth falhar, devolve o que os dongles leram; sem nenhum dongle, repassa o erro.
    """
    devices = list(hid_reader())
    try:
        devices.extend(d for d in bluetooth_reader() if d.connected)
    except (BatteryReadError, ValueError):
        if not devices:
            raise
    return devices
