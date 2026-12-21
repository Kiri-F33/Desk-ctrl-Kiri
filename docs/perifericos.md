# Base de periféricos do desk-ctrl

> Documento do [projeto original](https://github.com/patrickfgod/desk-ctrl), de Patrick, copiado como está na versão 3.0-A. Os aparelhos que este repositório aceita a mais (DualSense, Ajazz AK820 Max, ASUS AURA e outros) estão na tabela de compatibilidade do [README](../README.md).

Este documento consolida a pesquisa técnica dos periféricos validados em hardware real. Serve como referência de compatibilidade e como guia para quem deseja contribuir com suporte a novos dispositivos. O plano de versões está no [ROADMAP](../ROADMAP.md).

## 1. Introdução e princípios de compatibilidade

O `desk-ctrl` mantém um contrato fixo para qualquer periférico:

- Python 3.12 com Win32 via `ctypes` e biblioteca padrão.
- Sem Administrador e sem drivers de kernel (WinRing0, PawnIO, ViGEmBus, HidHide).
- 0% de CPU em repouso: nada de loops ou consultas periódicas com o card fechado e nenhum modo vivo ativo.
- Licença **MIT** (ver a seção 3).

Existem dois níveis de compatibilidade:

- **Interfaces universais do Windows** funcionam com qualquer fabricante: DDC/CI (brilho de monitores), Bluetooth HFP/BLE (bateria) e Core Audio (volume e mudo).
- **Protocolos USB/HID específicos** dependem do par `VID:PID` e de relatos de protocolo próprios do firmware. Cada um precisa de validação em hardware real e só é carregado quando o dispositivo está presente.

## 2. Matriz consolidada de hardware mapeado

| Dispositivo | `VID:PID` | Conexão | Situação |
| --- | --- | --- | --- |
| Maxsun MS-ARGB | `0CF2:7750` | USB (chip ENE `6K7750`) | Suportado (v1.1 e v2.0) |
| Headset MCHOSE V9 Pro | `291D:385D` | Dongle 2.4G | Bateria suportada; modos de som planejados (v4.0) |
| Mouse Attack Shark X11 | `1D57:FA60` | Dongle 2.4G | Bateria suportada; configuração planejada (v4.0) |
| Teclado Aula F75 | `3554:FA09` | Dongle 2.4G | Bateria suportada; RGB planejado (v4.0) |
| Controle Machenike G5 Pro | `2345:E02F` | Dongle 2.4G | Bateria via Bluetooth; canal 2.4G sem protocolo público |
| Microfone Fifine AM8 | `3142:A010` | USB | Apenas volume e mudo (v4.0); RGB inviável |

### Maxsun MS-ARGB (`0CF2:7750`, chip ENE `6K7750`)

- **Interfaces:** WinUSB `MI_00` (`6987B675-8CBC-4BD3-A557-C627CEA223DC`) e HID `MI_01` (`0xFF72:0x00A1`).
- **Viável sem Admin e com 0% de CPU em repouso:**
  - 5 efeitos nativos, 5 níveis de brilho (`0x00..0x04`), `Off` (`0x08`) e restauração do padrão em 1 pacote.
  - Modos vivos sob demanda: Ambilight com zonas, Música (WASAPI), temperatura de GPU (AMD ADL) e temperatura de CPU (opcional). Usam RAM volátil (`0xE0xF = 0x01`) e calibração por canal e por LED (`--set-rgb-channels`, `--set-rgb-leds`).
- **Limitações / NO-GO:**
  - Os efeitos de firmware `0x03`, `0x04`, `0x07`, `0x08` e `0x1A` foram descartados pela qualidade visual.
  - A atualização física fica limitada a cerca de 26–30 FPS em 2 canais (`1:64,2:128`).

### Headset MCHOSE V9 Pro (`291D:385D`, dongle 2.4G)

- **Interfaces:**
  - Áudio USB `MI_01` (`usbaudio.sys` padrão).
  - HID `MI_00`: `COL05` (`UP=0xFF90 U=0x0001`, 64 B), `COL06` (`0xFF82`, 64 B), `COL01` (`0xFF21`), `COL02` (`0xFF22`), Consumer (`0x000C`) e Telephony (`0x000B`).
- **Viável sem Admin e com 0% de CPU em repouso:**
  - Leitura de bateria sob demanda via `0xFF90` (já implementada).
  - Troca dos modos de som por hardware (`Game 1`, `Game 2`, `Music`) via HID `0xFF90`, sem driver proprietário.
  - Volume e mudo via Windows Core Audio.
- **NO-GO / exige Admin:**
  - EQ de 10 bandas, 7.1, Vocal Clarity, AI Noise Suppression e Intelligent Volume dependem do driver proprietário C-Media CM2025 APO. Gravar `HKLM\...\MMDevices\Audio\Render\{...}\FxProperties` ou usar `IPolicyConfig` exige privilégio de Administrador.
  - O botão físico de mudo do microfone não gera tráfego USB.

### Mouse Attack Shark X11 (`1D57:FA60`, dongle 2.4G)

- **Interfaces:**
  - `MI_02&COL03` (`UP=0x000A`, `in=5`): eventos passivos de bateria e heartbeat (já implementado).
  - `MI_02&COL04` (`UP=0x000B`, `feat=134`): canal de Feature Reports de configuração.
- **Viável sem Admin e com 0% de CPU em repouso:**
  - Leitura passiva de bateria e carga (já implementada).
  - Configuração sob demanda via Feature Reports (`HidD_GetFeature` / `HidD_SetFeature`, handshake `0xA0` e *read-modify-write*):
    - Polling Rate (`0x06`): 125, 250, 500 ou 1000 Hz.
    - DPI, estágios, LOD, Motion Sync, Angle Snap e Ripple (`0x04`).
    - LED, debounce e timer de deep-sleep (`0x05`).
    - Perfis (`0x0C`) e botões (`0x08`).
- **Cuidados / NO-GO:**
  - Cada leitura leva cerca de 250 ms por report. Use apenas sob demanda na janela de configurações, nunca em loop.
  - Não há comando documentado para forçar a hibernação imediata.

### Teclado Aula F75 (`3554:FA09`, dongle 2.4G)

- **Interfaces:**
  - `MI_01&COL01` (`UP=0xFF02 U=0x0002`, `in/out=20`, Report `0x13`).
  - `MI_01&COL06` (`UP=0xFF04 U=0x0002`, `feat=8`).
  - Nota: no modo USB cabeado o teclado usa outro identificador (`258A:010C`) e um protocolo distinto.
- **Viável sem Admin e com 0% de CPU em repouso:**
  - Bateria e carregamento (`0x4A`, já implementado).
  - 16 efeitos por hardware, cor fixa, brilho (0–9), velocidade (0–4) e timer de sleep (`SET_LED`).
  - RGB *per-key* (80 teclas) e streaming sob demanda (`SET_COLORS`), compatível com Ambilight e Música.
- **Cuidados / NO-GO:**
  - Pausar as escritas enquanto houver tecla pressionada, para não perder eventos de soltura (*key release*).
  - Não rodar junto com o software oficial (`OemDrv.exe`).
  - Nunca enviar comandos de atualização de firmware.
  - Não há hibernação forçada via HID.

### Controle Machenike G5 Pro (`2345:E02F`, dongle 2.4G)

- **Interfaces:**
  - `MI_00` / `IG_00`: XInput (Xbox 360).
  - `MI_01`: Mouse, Teclado e Consumer.
  - `MI_02` (`UP=0xFFA0 U=0x0001`, `in/out=32`): canal vendor.
- **Viável sem Admin e com 0% de CPU em repouso:**
  - Bateria padrão quando pareado por Bluetooth (via `battery_bt.py`).
  - Possível leitura de bateria e RGB pelo canal BLE GATT KeyLinker paralelo (`d7f010e0-...`) em modelos compatíveis. Pendente de validação entre os firmwares V1 e V2.
- **NO-GO / limitações:**
  - O canal vendor 2.4G (`2345:E02F&MI_02`, 32 B) não tem protocolo público documentado. Suportá-lo exigiria engenharia reversa por captura USB.
  - Remapear os botões traseiros como teclas de PC exige drivers de kernel (`ViGEmBus` / `HidHide`), fora do escopo do `desk-ctrl`.

### Microfone Fifine AM8 (`3142:A010`, USB)

- **Interfaces:**
  - Áudio USB `MI_00` (`usbaudio.sys`).
  - `MI_03` (`UP=0x000C U=0x0001`, Consumer Control, `in/out=5`).
  - Nenhuma interface HID vendor fica exposta sob `HIDClass` no Windows.
- **Viável sem Admin e com 0% de CPU em repouso:** volume e mudo de entrada via Windows Core Audio (`IAudioEndpointVolume`), planejados para a v4.0.
- **NO-GO definitivo:**
  - **O RGB não pode ser controlado por USB neste firmware.** Ele responde apenas ao botão touch físico.
  - O canal vendor MVsilicon ACP, exposto apenas fora do `hidusb.sys` padrão, não controla o RGB. Ele compartilha comandos capazes de corromper a flash SPI (`0x11`, `0xFE`, Feature Report de 8 B) e foi descartado por segurança.

## 3. Política de licenciamento e referências técnicas

O `desk-ctrl` é distribuído sob a licença **MIT**. A regra é estrita:

- **Permitido:**
  - Estudar especificações e protocolos públicos de hardware e reimplementá-los do zero (*clean-room*) em Python com `ctypes`.
  - Referenciar ou adaptar código sob licenças permissivas compatíveis (MIT, Apache-2.0, BSD), preservando os avisos de copyright.
- **Proibido:** copiar código-fonte de repositórios sob **GNU GPL v2/v3** ou **sem licença explícita** (todos os direitos reservados) para dentro do `desk-ctrl`.

### Referências consultadas

**Attack Shark X11 (`1D57:FA60`)**

- <https://github.com/grivia0/ATKsoft> (MIT)
- <https://github.com/Alan-sastre/attack-shark-x11-linux> (MIT)
- <https://github.com/kababyte/attackshark-x11prov2> (MIT)

**Aula F75 (`3554:FA09`)**

- <https://github.com/whiskey00/lumen75> (MIT)
- <https://github.com/bakiakyol/aula-f75-hub> (MIT)
- <https://github.com/SibteProf/keylux> (Apache-2.0)
- <https://github.com/cloudglides/aula-f75-linux> (MIT)
- <https://github.com/dellabeneta/Battray> (MIT)

**MCHOSE V9 Pro (`291D:385D`)**

- <https://github.com/Sapd/HeadsetControl/pull/624> (GPL-3.0): apenas referência de protocolo; não copiar código.
- <https://github.com/JoaoKSS/MCHOSE_v9_PRO_Controller> (sem licença): não copiar código.
- <https://github.com/omeranha/v9pro-control> (sem licença): apenas evidência da arquitetura C-Media APO e da exigência de Admin; não copiar código.

**Machenike G5 Pro (`2345:E02F`)**

- <https://github.com/Kozato01/Machenike-G2-Pro-V2-PC> (sem licença): apenas referência de documentação do protocolo BLE KeyLinker; não copiar código.

**Fifine AM8 (`3142:A010`)**

- <https://github.com/Austrum-lab/fifine-am8> (MIT): comprova que o RGB é apenas físico e documenta os riscos do canal ACP.

## 4. Arquitetura planejada: base modular de periféricos (v4.0)

Guia para contribuidores. A estrutura alvo fica em `src/desk_ctrl/devices/`:

- `registry.py`: descoberta leve por `(VID, PID)` a partir da enumeração de caminhos HID (`CM_Get_Device_Interface_ListW`), filtrando antes de abrir qualquer handle de dispositivo irrelevante. Periféricos ausentes nunca são instanciados nem geram erro.
- `capabilities.py`: protocolos e interfaces enxutas (`BatteryCap`, `RgbCap`, `LiveSinkCap`, `MouseCap`, `AudioModeCap`) que desacoplam o hardware da interface Qt.
- **Separação da interface:** o card principal de 280 px fica restrito a status e ações rápidas. As configurações avançadas de cada periférico abrem sob demanda e não deixam timers residuais ao fechar.

### Contrato de segurança para PRs da comunidade

1. Escrita estritamente *read-modify-write*, com validação de faixa e confirmação por leitura (*read-back*) sempre que o firmware permitir.
2. Bloqueio explícito de comandos destrutivos (OTA, gravação de flash, reset de fábrica).
3. Testes 100% offline com dispositivo HID simulado (*mock*) e frames reais documentados.
4. Aderência total à licença **MIT** e aos 4 princípios fixos do projeto (ver o [ROADMAP](../ROADMAP.md)).
