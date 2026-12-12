import json
import subprocess

import pytest

from desk_ctrl.battery import (
    POWERSHELL_SCRIPT,
    BatteryReadError,
    Device,
    kind_from_windows,
    parse_devices,
    read_all,
    read_devices,
    run_powershell,
)

ALAXE_DEV = "BTHENUM\\DEV_0200000000A4\\B&36CFB161&0&BLUETOOTHDEVICE_0200000000A4"

SAMPLE = json.dumps(
    {
        "devices": [
            {
                "name": "X11mouse2",
                "id": "BTHLE\\DEV_0200000000A1\\B&103260C3&0&0200000000A1",
                "level": 100,
            },
            {
                "name": "AK820 MAX-3",
                "id": "BTHLE\\DEV_0200000000A2\\B&103260C3&0&0200000000A2",
                "level": 48,
            },
            {
                "name": "Alaxe Hands-Free AG",
                "id": "BTHENUM\\{0000111E-0000-1000-8000-00805F9B34FB}_VID&000105D6_PID&000A"
                "\\B&36CFB161&0&0200000000A4_C00000000",
                "level": 100,
            },
        ],
        "connected": [ALAXE_DEV],
    }
)


def _payload(devices, connected=()):
    return json.dumps({"devices": devices, "connected": list(connected)})


def test_parse_devices_amostra_real():
    devices = parse_devices(SAMPLE)
    assert devices == [
        Device(id="0200000000A1", name="X11mouse2", level=100, connected=False),
        Device(id="0200000000A2", name="AK820 MAX-3", level=48, connected=False),
        Device(id="0200000000A4", name="Alaxe", level=100, connected=True),
    ]
    assert all(d.via == "Bluetooth" for d in devices)


def test_parse_devices_vazio():
    assert parse_devices("") == []
    assert parse_devices("  \n") == []
    assert parse_devices(_payload([])) == []
    assert parse_devices('{"devices": null, "connected": null}') == []


def test_parse_devices_formato_antigo_e_rejeitado():
    with pytest.raises(ValueError):
        parse_devices("[]")


def test_parse_devices_ignora_invalidos_e_duplicados():
    mac = "BTHLE\\DEV_0200000000A1\\B&1&0&0200000000A1"
    text = _payload(
        [
            {"name": "Primeiro", "id": mac, "level": 50},
            {"name": "Duplicado", "id": mac, "level": 60},
            {"name": "Nivel alto", "id": "BTHLE\\DEV_AAAAAAAAAAAA\\X&AAAAAAAAAAAA", "level": 101},
            {"name": "Sem MAC", "id": "BTH\\MS_BTHLE\\A&20FE67B&0&3", "level": 10},
            {"name": "Nivel texto", "id": "BTHLE\\DEV_BBBBBBBBBBBB\\X&BBBBBBBBBBBB", "level": "10"},
            "lixo",
        ],
        connected=[mac, "BTH\\MS_BTHPAN\\A&20FE67B&0&2"],
    )
    assert parse_devices(text) == [Device(id="0200000000A1", name="Primeiro", level=50)]


def test_parse_devices_json_invalido():
    with pytest.raises(ValueError):
        parse_devices("{nao e json")


def test_read_devices_usa_runner():
    assert read_devices(lambda: SAMPLE)[0].name == "X11mouse2"


def test_read_all_junta_dongles_e_bluetooth_conectado():
    dongle = Device(id="xenta:FA60", name="Attack Shark X11", level=35, via="2.4 GHz")
    devices = read_all(
        hid_reader=lambda: [dongle], bluetooth_reader=lambda: read_devices(lambda: SAMPLE)
    )
    assert [d.name for d in devices] == ["Attack Shark X11", "Alaxe"]


def _bluetooth_falha(exc):
    def reader():
        raise exc

    return reader


@pytest.mark.parametrize("exc", [BatteryReadError("timeout"), ValueError("json ruim")])
def test_read_all_bluetooth_falha_mas_dongle_sobrevive(exc):
    dongle = Device(id="xenta:FA60", name="Attack Shark X11", level=35, via="2.4 GHz")
    devices = read_all(hid_reader=lambda: [dongle], bluetooth_reader=_bluetooth_falha(exc))
    assert devices == [dongle]


def test_read_all_bluetooth_falha_sem_dongle_repassa_o_erro():
    with pytest.raises(BatteryReadError):
        read_all(hid_reader=lambda: [], bluetooth_reader=_bluetooth_falha(BatteryReadError("x")))


def test_run_powershell_erro_vira_battery_read_error(monkeypatch):
    def boom(*args, **kwargs):
        raise FileNotFoundError("powershell")

    monkeypatch.setattr("desk_ctrl.battery.subprocess.run", boom)
    with pytest.raises(BatteryReadError):
        run_powershell()


@pytest.mark.parametrize("saida", ["{nao e json", "[]", "AVISO: algo\n{}"])
def test_read_devices_saida_invalida_vira_battery_read_error(saida):
    with pytest.raises(BatteryReadError, match="resposta inesperada"):
        read_devices(lambda: saida)


@pytest.mark.parametrize("saida", ['{"devices": 5, "connected": []}', '{"connected": true}'])
def test_json_com_tipo_errado_vira_battery_read_error(saida):
    with pytest.raises(BatteryReadError):
        read_devices(lambda: saida)


# --- Tipo do dispositivo ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("categories", "cod", "kind"),
    [
        (["Communication.Headset.Bluetooth"], None, "headset"),
        (["Input.Mouse"], None, "mouse"),
        (["Input.Keyboard"], None, "keyboard"),
        (["Input.Gaming"], None, "controller"),
        (["Unknown"], None, ""),
        ([], None, ""),
        (["Unknown"], 2360324, "headset"),  # Alaxe: 0x240404, áudio/vídeo
        ([], 9480, "controller"),  # DualSense: 0x2508, periférico/gamepad
        ([], 5898764, "phone"),  # celular: 0x5A020C
        ([], 0x2540, "keyboard"),  # periférico, teclado
        ([], 0x2580, "mouse"),  # periférico, apontador
        ([], 0x1F00, ""),  # sem classe
    ],
)
def test_kind_from_windows(categories, cod, kind):
    assert kind_from_windows(categories, cod) == kind


def test_parse_devices_liga_o_tipo_pelo_mac():
    text = json.dumps(
        {
            "devices": json.loads(SAMPLE)["devices"],
            "connected": [ALAXE_DEV],
            "kinds": [
                {
                    "id": r"BTHLE\DEV_0200000000A1\B&103260C3&0&0200000000A1",
                    "category": "Input.Mouse",
                },
                {"id": r"BTHLE\DEV_0200000000A2\B&103260C3&0&0200000000A2", "category": "Unknown"},
                {"id": ALAXE_DEV, "category": "Communication.Headset.Bluetooth"},
                {"id": ALAXE_DEV, "cod": 2360324},
                "lixo",
                {"id": "sem mac", "category": "Input.Mouse"},
            ],
        }
    )
    kinds = {d.name: d.kind for d in parse_devices(text)}
    assert kinds == {"X11mouse2": "mouse", "AK820 MAX-3": "", "Alaxe": "headset"}


def test_parse_devices_sem_kinds_continua_funcionando():
    assert all(d.kind == "" for d in parse_devices(SAMPLE))


def test_script_do_powershell_pede_categoria_e_classe():
    assert "DEVPKEY_DeviceContainer_Category" in POWERSHELL_SCRIPT
    assert "DEVPKEY_Bluetooth_ClassOfDevice" in POWERSHELL_SCRIPT
    assert "kinds = $kinds" in POWERSHELL_SCRIPT


# --- Script no PowerShell de verdade, com as consultas do Windows trocadas por imitações ------

FONE = r"BTHENUM\DEV_0200000000A4\B&1&0&BLUETOOTHDEVICE_0200000000A4"
MOUSE = r"BTHLE\DEV_0200000000A1\B&1&0&0200000000A1"
DONGLE = Device(id="xenta:FA60", name="Attack Shark X11", level=35, via="2.4 GHz")

# Dois aparelhos presentes. O nome da função vence o do comando do Windows.
LISTA_OK = f"""
function Get-PnpDevice {{ [CmdletBinding()] param([switch]$PresentOnly)
    [pscustomobject]@{{ InstanceId = '{FONE}'; FriendlyName = 'Fone' }}
    [pscustomobject]@{{ InstanceId = '{MOUSE}'; FriendlyName = 'Mouse' }}
}}
"""
LISTA_VAZIA = "function Get-PnpDevice { [CmdletBinding()] param([switch]$PresentOnly) }\n"
LISTA_FALHA = """
function Get-PnpDevice { [CmdletBinding()] param([switch]$PresentOnly)
    Write-Error 'acesso negado ao serviço' }
"""


def _propriedades(corpo: str) -> str:
    """Imitação de Get-PnpDeviceProperty; `Prop id chave valor` devolve uma propriedade."""
    return f"""
function Prop($id, $key, $data) {{
    [pscustomobject]@{{ InstanceId = $id; KeyName = $key; Data = $data }}
}}
function Get-PnpDeviceProperty {{
    [CmdletBinding()] param([string[]]$InstanceId, [string[]]$KeyName, [int]$ThrottleLimit)
    $fone = '{FONE}'; $mouse = '{MOUSE}'
    {corpo}
}}
"""


PROPS_OK = _propriedades("""
    Prop $fone $batteryKey ([byte]55)
    Prop $fone $connectedKey $true
    Prop $fone $categoryKey @('Communication.Headset.Bluetooth')
    Prop $mouse $batteryKey ([byte]80)
    Prop $mouse $connectedKey $false
    Prop $mouse $codKey ([uint32]9600)
""")


def _usar_script(monkeypatch: pytest.MonkeyPatch, texto: str) -> None:
    monkeypatch.setattr("desk_ctrl.battery.POWERSHELL_SCRIPT", texto)


def test_script_com_imitacoes_le_aparelhos_conexao_e_tipo(monkeypatch):
    _usar_script(monkeypatch, LISTA_OK + PROPS_OK + POWERSHELL_SCRIPT)
    assert sorted(read_devices(), key=lambda d: d.name) == [
        Device(id="0200000000A4", name="Fone", level=55, connected=True, kind="headset"),
        Device(id="0200000000A1", name="Mouse", level=80, connected=False, kind="mouse"),
    ]


def test_script_consulta_as_propriedades_uma_por_vez():
    comando = POWERSHELL_SCRIPT.split("Get-PnpDeviceProperty", 1)[1].split("foreach", 1)[0]
    assert "-ThrottleLimit 1 " in comando  # em paralelo, aparelhos se perdem sem erro


def test_script_sem_bluetooth_nao_e_erro(monkeypatch):
    _usar_script(monkeypatch, LISTA_VAZIA + PROPS_OK + POWERSHELL_SCRIPT)
    assert read_devices() == []


@pytest.mark.parametrize(
    ("imitacoes", "motivo"),
    [
        (LISTA_FALHA + PROPS_OK, "acesso negado ao serviço"),
        (LISTA_OK + _propriedades("Write-Error 'WMI parado'"), "WMI parado"),
        (LISTA_OK + _propriedades("throw 'WMI parado'"), "WMI parado"),
        (LISTA_OK + _propriedades(""), "não devolveu nenhuma propriedade"),
    ],
)
def test_script_falha_da_consulta_vira_battery_read_error(monkeypatch, imitacoes, motivo):
    _usar_script(monkeypatch, imitacoes + POWERSHELL_SCRIPT)
    with pytest.raises(BatteryReadError, match=motivo):
        read_devices()


@pytest.mark.parametrize(
    ("imitacoes", "mensagem"),
    [
        (LISTA_FALHA + PROPS_OK, "acesso negado ao serviço"),
        (
            LISTA_OK + _propriedades(""),
            "o Windows não devolveu nenhuma propriedade dos aparelhos Bluetooth",
        ),
    ],
)
def test_script_erro_e_so_o_motivo_sem_trecho_do_script(monkeypatch, imitacoes, mensagem):
    _usar_script(monkeypatch, imitacoes + POWERSHELL_SCRIPT)
    with pytest.raises(BatteryReadError) as erro:
        read_devices()
    assert str(erro.value) == mensagem


def test_script_aparelho_que_some_entre_as_consultas_nao_derruba_a_leitura(monkeypatch):
    sumiu = _propriedades("""
        Write-Error 'Não foi encontrado nenhum objeto'
        Prop $fone $batteryKey ([byte]55)
        Prop $fone $connectedKey $true
    """)
    _usar_script(monkeypatch, LISTA_OK + sumiu + POWERSHELL_SCRIPT)
    assert [(d.name, d.level) for d in read_devices()] == [("Fone", 55)]


def test_script_valor_estranho_de_um_aparelho_nao_derruba_os_outros(monkeypatch):
    estranho = _propriedades("""
        Prop $mouse $batteryKey 'cheia'
        Prop $mouse $codKey 'sem numero'
        Prop $fone $batteryKey ([byte]55)
        Prop $fone $connectedKey $true
    """)
    _usar_script(monkeypatch, LISTA_OK + estranho + POWERSHELL_SCRIPT)
    assert [(d.name, d.level) for d in read_devices()] == [("Fone", 55)]


# --- Erros do processo do PowerShell ----------------------------------------------------------

# Bytes que não são UTF-8 (como o Windows em português escreve antes da linha do UTF-8).
BYTES_CP850 = "[Console]::Open{saida}().Write([byte[]](0x6E, 0xC6, 0x6F, 0x20, 0x82), 0, 5)\n"
ERRO_CP850 = BYTES_CP850.format(saida="StandardError") + "exit 1"


def test_erro_fora_do_utf8_vira_battery_read_error(monkeypatch):
    _usar_script(monkeypatch, ERRO_CP850)
    with pytest.raises(BatteryReadError, match="^n.o .$"):
        run_powershell()


def test_erro_fora_do_utf8_nao_apaga_o_dongle(monkeypatch):
    _usar_script(monkeypatch, ERRO_CP850)
    assert read_all(hid_reader=lambda: [DONGLE]) == [DONGLE]


def test_saida_fora_do_utf8_vira_battery_read_error(monkeypatch):
    _usar_script(monkeypatch, BYTES_CP850.format(saida="StandardOutput"))
    with pytest.raises(BatteryReadError, match="resposta inesperada"):
        read_devices()


def test_tempo_esgotado_vira_mensagem_curta_com_o_limite_usado(monkeypatch):
    limites: list[float] = []

    def demora(cmd: list[str], timeout: float, **_kwargs: object) -> None:
        limites.append(timeout)
        raise subprocess.TimeoutExpired(cmd, timeout)

    monkeypatch.setattr("desk_ctrl.battery.subprocess.run", demora)
    with pytest.raises(BatteryReadError) as erro:
        run_powershell()
    assert str(erro.value) == "o PowerShell não respondeu em 30 segundos"
    assert limites == [30]

    monkeypatch.setattr("desk_ctrl.battery.POWERSHELL_TIMEOUT_S", 45)
    with pytest.raises(BatteryReadError, match="não respondeu em 45 segundos"):
        run_powershell()
    assert limites == [30, 45]
