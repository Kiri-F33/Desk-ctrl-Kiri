# Roadmap do desk-ctrl

> Este é o roadmap do [projeto original](https://github.com/patrickfgod/desk-ctrl), de Patrick, copiado como está na versão 3.0-A. O Desk-ctrl deste repositório parte dele e acompanha suas versões. Vários itens da v3.0 abaixo já existem aqui, feitos de outro jeito: brilho por horário, pelo sol e por inatividade, atalhos globais, contraste e troca de entrada, brilho SDR e de notebook, aviso de bateria baixa, vidro, janela de Configurações com apelidos, baterias na barra de tarefas e instalador.

A base v1.1, a v2.0 e a v2.1 estão entregues. As próximas versões indicam prioridades e dependem de validação em hardware compatível.

## Princípios fixos

- **0% de CPU em repouso.** Com o card fechado e nenhum modo vivo ativo, não há loops nem consultas periódicas. Cada modo vivo exige ativação explícita e encerra toda a captura e o processamento ao ser desligado.
- **Sem Administrador e sem driver de kernel.** Sem WinRing0, PawnIO, servidor web ou WebView embarcado.
- **Card limpo.** O painel de 280 px na bandeja concentra ações rápidas. As configurações avançadas carregam sob demanda.
- **Hardware modular e resiliente.** A base usa APIs universais do Windows. Módulos específicos aparecem apenas quando o dispositivo é detectado e ficam ocultos sem erro quando ausente.

## v1.1 — Base atual entregue

- Brilho de monitores via DDC/CI, com vínculo e nova tentativa após falha.
- Baterias via receptor de 2,4 GHz e Bluetooth sob demanda, eventos passivos do X11, indicador de espera `zZ` e estado de carregamento.
- RGB `0CF2:7750` com cinco modos e cinco níveis de brilho. Cada ajuste é enviado uma vez e o controlador mantém o efeito.
- Ícone dinâmico na bandeja, opção nativa “Iniciar com o Windows”, instância única e atalho opcional no Menu Iniciar.

## v2.0 — Modos vivos RGB (entregue)

- [x] **Ambilight** via DXGI (com fallback GDI), extração de cor dominante saturada, suavização temporal, pausa automática em tela bloqueada e seleção de zona (`Tela inteira`, `Esquerda`, `Centro`, `Direita`).
- [x] **Música** via loopback WASAPI (sem microfone), envelope suave, curva gamma e cadência estável com timer de alta resolução sob demanda (`timeBeginPeriod(1)` / `timeEndPeriod(1)`).
- [x] **Temperatura de GPU (AMD ADL) e CPU (opcional sem Admin via LibreHardwareMonitor WMI ou HWiNFO64)** com gradiente térmico em 1 Hz.
- [x] **Calibração por canal e por LED** (`--probe-rgb-channels`, `--set-rgb-channels` e `--set-rgb-leds`) mantendo 0% de CPU e timer padrão do Windows ao encerrar o modo vivo.

## v2.1 — Ambilight avançado e telemetria de jogos (entregue)

- [x] **Ambilight multi-zona real** no Canal 1 (com separação entre LEDs físicos e pacote USB, suavização espacial leve, inversão independente `--set-ambilight-reverse`), média/suavização em **RGB linear**, detecção de barras pretas (*letterbox*/*pillarbox*) e filtro anti-HUD com proteção de tela parada.
- [x] **Telemetria de Jogo / Corrida (UDP)** genérica, sem captura de tela e com ~0% de GPU, compatível com o formato *Data Out* de 324 bytes do Forza Horizon 4/5/6 (barra de RPM / *shift-light*, freio em vermelho puro, poça, Boost, inversão independente `--set-telemetry-reverse` e porta configurável).
- [x] **Micro-melhorias MIT:** enumeração HID filtrada via `cfgmgr32.dll` (`winmode=0x800`) e chave estável `bt:<mac>` no Bluetooth.

## v3.0 — Twinkle Tray+, experiência Windows 11 e distribuição

- Calibrar e normalizar o brilho entre monitores diferentes.
- Agendar ajustes por horário ou pelo sol e reduzir o brilho por inatividade, sempre sob demanda.
- Oferecer atalhos globais de teclado.
- Ampliar comandos VCP para contraste, troca de entrada, espera e desligamento da tela.
- Controlar o brilho SDR em telas HDR e o brilho via WMI em notebooks.
- Aplicar **Perfis de Mesa** com um clique para combinar brilho, vínculo e iluminação.
- Exibir notificações nativas de bateria baixa ou carga completa.
- **Efeito de vidro nativo do Windows 11** (Acrylic/Mica) via `DwmSetWindowAttribute`.
- **Janela enxuta de Configurações** sob demanda, incluindo apelidos e renomeação de dispositivos.
- **Ícone opcional nativo de bateria** na bandeja.
- **Empacotamento `.exe` e instalador sem Admin** para as Releases no GitHub.

## v4.0 — Base modular de periféricos, áudio e automação local

- Base modular de periféricos (`registry.py` e `capabilities.py`), descrita em [docs/perifericos.md](docs/perifericos.md).
- **Attack Shark X11** completo: DPI, polling rate, LOD, debounce, LED e sleep sob demanda.
- **Aula F75:** efeitos de hardware, RGB *per-key* e Ambilight na borda inferior.
- **MCHOSE V9 Pro:** modos de som de hardware (`Game 1`, `Game 2`, `Music`).
- Painel rápido de **áudio via Windows Core Audio**: volume e mudo de saída e de microfone, incluindo microfones USB como o Fifine AM8.
- Suporte comunitário a novos periféricos, seguindo o contrato de segurança do guia.
- Ponte local opcional via CLI ou IPC, desligada por padrão. Avaliar HTTP local por adaptador externo opcional, mantendo o aplicativo sem servidor embarcado.

## Comunidade

- Planejar `desk-ctrl diagnose` para gerar um relatório sanitizado de DDC/CI, HID e Bluetooth sem dados pessoais.
- Publicar modelos de issue para relatos de bugs e pedidos de suporte a novos periféricos ou controladores.
- Distribuir releases versionadas no GitHub.
