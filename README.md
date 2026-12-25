# Desk-ctrl

Um painel pequeno, ao lado do relógio do Windows 11, para o brilho dos monitores, a bateria dos aparelhos sem fio e as luzes do gabinete.

| Baterias | Luzes do teclado | Monitores, no tema claro |
| :---: | :---: | :---: |
| ![Baterias](assets/preview-dark.png) | ![Luzes do teclado](assets/preview-keyboard.png) | ![Monitores no tema claro](assets/preview-light.png) |

## Instalar

1. Baixe o `Desk-ctrl-Setup` na página de [Releases](https://github.com/Kiri-F33/Desk-ctrl-Kiri/releases).
2. Abra e siga as telas. Não pede administrador e instala só para o seu usuário.

O instalador já traz tudo o que o programa usa: não é preciso ter Python nem baixar mais nada.

O instalador ainda não tem assinatura digital. Se o Windows mostrar "O Windows protegeu o computador", clique em **Mais informações** e em **Executar assim mesmo**.

Para remover, há três caminhos: **Desinstalar o Desk-ctrl** no menu Iniciar, **Configurações do Windows → Aplicativos → Aplicativos instalados** ou, no próprio app, **Configurações → Ajuda → Desinstalar**. Suas configurações só são apagadas se você confirmar.

## Como usar

- **Clique no widget** da barra de tarefas para abrir o painel. Ele tem três abas: **Baterias**, **Monitores** e **Luzes**.
- **Gire a roda do mouse** sobre o widget para mudar o brilho de todos os monitores, ou sobre um controle do painel para mudar só aquele.
- **Clique na corrente**, ao lado de "Monitores", para ter um controle só para todos.
- **Clique na engrenagem** para abrir as Configurações.

## O que faz

**Monitores**
- Brilho de cada um ou de todos juntos, e o brilho SDR quando o HDR do Windows está ligado.
- Ligar e desligar o HDR do Windows no próprio painel, em cada monitor que aceita.
- Contraste, volume e entrada de vídeo, nos monitores que aceitam.
- Brilho automático por horário, pelo sol ou com o PC parado. Nada muda sozinho até você configurar.
- Atalhos de teclado que funcionam em qualquer programa.

**Baterias**
- Porcentagem de cada aparelho na barra de tarefas e aviso de bateria baixa.
- Apelidos e ícones à sua escolha.
- Clique num aparelho do painel para tirar ele da barra de tarefas (o ícone fica riscado); clique de novo para voltar.

**Luzes**
- Gabinete: cor, efeito e brilho.
- Teclado Ajazz AK820 Max (em teste): os 19 efeitos que ele já traz, com cor, arco-íris, brilho, velocidade e direção, pelo cabo ou sem fio, e um desenho do teclado aceso no painel. Ele pode acompanhar os modos vivos do gabinete ou ter um modo só dele.
- Modos vivos (em teste), no gabinete (Maxsun MS-ARGB ou ASUS AURA), no teclado Ajazz AK820 Max (pelo cabo ou sem fio) e em teclados, mouses, fitas e outros aparelhos que o [OpenRGB](https://openrgb.org) controla: **Ambilight** (as luzes seguem a cor da tela), **Música** (segue o som do PC ou o aparelho que você escolher), **Temperatura** da placa de vídeo ou do processador e **Corrida** (rotação e freio do Forza Horizon). Escolha no botão de modo do painel; os ajustes ficam em **Configurações → Luzes**. No Ambilight, você escolhe ali o monitor, com prévia da tela, e regula intensidade, saturação e suavidade. O modo em uso volta sozinho quando o app abre. Com o modo desligado, nada fica rodando.

**Aparência**
- Tema claro, escuro ou igual ao do Windows. A janela de Configurações é sempre escura.
- Prefere o painel antigo, com tudo de uma vez e sem abas? Escolha **Clássico** em **Configurações → Geral → Aparência → Painel**. Ele não tem os controles do teclado.
- Com o [TranslucentTB](https://github.com/TranslucentTB/TranslucentTB) instalado, o painel fica de vidro e acompanha o efeito da barra de tarefas. Para desligar: **Configurações → Geral → Aparência → Painel segue o TranslucentTB**.
- Animações à sua escolha para cada parte do app, com amostra de cada uma, em **Configurações → Geral → Animações**. O **Modo lite** tira todas.

**Janelas**
- Mova e redimensione qualquer janela segurando Alt e arrastando, sem mirar na borda, e encaixe nas bordas da tela. Quem faz isso é o [AltSnap](https://github.com/RamonUnch/AltSnap), que já vem com o Desk-ctrl: ligue em **Configurações → Atalhos e janelas → Mover janelas** e escolha a tecla e o que cada botão do mouse faz.

**Versão nova**
- O app consulta o GitHub uma vez por dia e avisa quando sai uma versão nova; nada é baixado sozinho. Para atualizar, clique em **Atualizar** no menu do widget ou em **Configurações → Ajuda**: ele baixa o instalador, confere com o publicado, atualiza e abre de novo. O Windows pode pedir a mesma confirmação da primeira instalação. Para desligar: **Configurações → Geral → Avisar quando sair uma versão nova**.

![Configurações](assets/preview-settings.png)

## Compatibilidade

Precisa do Windows 10 (versão 2004) ou 11, de 64 bits. O visual foi feito para o Windows 11.

| Dispositivo | Como funciona |
| --- | --- |
| Monitores externos | DDC/CI, o controle pelo cabo de vídeo. Se o brilho real não mudar, ligue o DDC/CI no menu dele. |
| Telas sem comando de brilho | TV, projetor, adaptador USB, dock ou DDC/CI desligado: o app escurece a imagem, sem mexer na luz da tela. |
| Brilho SDR | Com o HDR do Windows ligado, o painel ganha um controle a mais. |
| Tela de notebook (em teste) | Pelo Windows (WMI). Feito sem um notebook para testar: conte como foi. |
| Apple Studio Display (em teste) | Pelo cabo USB. Também falta testar num de verdade. |
| Aparelhos Bluetooth | Quando o Windows informa a bateria. |
| MCHOSE V9 PRO | Receptor 2,4 GHz `291D:385D` |
| Controle DualSense (PS5) | Bluetooth ou cabo, em faixas de 10%. Por Bluetooth, ligue **Configurações → Baterias → Ler a bateria do DualSense sem fio**. |
| Attack Shark X11 | Receptor 2,4 GHz `1D57:FA60`. Aceita mais de um ao mesmo tempo; o app separa pela porta USB. |
| Aula F75 | Receptor 2,4 GHz `3554:FA09` |
| Ajazz AK820 Max | Receptor 2,4 GHz `05AC:024F`. O teclado não avisa que está carregando: o app deduz pela subida da bateria, em alguns minutos. |
| Luzes Maxsun MS-ARGB | USB `0CF2:7750`. Os modos vivos vieram do projeto original e ainda não foram testados neste fork. |
| Luzes do Ajazz AK820 Max (em teste) | Pelo cabo (USB `0C45:8009`) ou pelo receptor 2,4 GHz (`05AC:024F`). Efeitos do teclado: completos nos dois. Modos vivos: uma cor por tecla no cabo; sem fio, uma por coluna, das sete do teclado. Não precisa do OpenRGB nem do programa da Ajazz. |
| Luzes de outras marcas (em teste) | Pelo [OpenRGB](https://openrgb.org), nos aparelhos em que ele oferece o modo *Direct*. Veja [Teclado, mouse e outros aparelhos](#teclado-mouse-e-outros-aparelhos). Testado com o OpenRGB 1.1 e a luz de uma placa TUF GAMING B650M-E WIFI; ainda não com teclado, mouse ou fita. |
| Luzes ASUS AURA (em teste) | USB `0B05:19AF`, testado numa TUF GAMING B650M-E WIFI. Nos modos vivos, a luz da placa e as saídas ARGB ficam todas da cor geral da tela. |

### Modos vivos das luzes

- **Temperatura da placa de vídeo**: só placas AMD, pelo driver. **Do processador**: precisa do [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) ou do HWiNFO64 aberto. Sem sensor, o modo não aparece na lista.
- **Corrida**: no Forza Horizon 4, 5 ou 6, ligue o *Data Out* com o IP `127.0.0.1` e a porta de **Configurações → Luzes** (5300 de fábrica). O app só escuta no próprio PC.
- **Canais e LEDs**: em **Configurações → Luzes → Gabinete**, diga quais canais usar e quantos LEDs cada um tem. Para descobrir quais canais estão ligados, veja `--probe-rgb-channels` em *Rodar pelo código*.

### Teclado, mouse e outros aparelhos

**Ajazz AK820 Max:** ligue o teclado pelo cabo USB ou deixe o receptor 2,4 GHz no PC; em alguns segundos ele aparece no painel, em **Luzes → Teclado**. **Junto do gabinete**, o padrão, faz o teclado acompanhar os modos vivos do gabinete; fora deles, fica o último efeito do teclado. Os efeitos do próprio teclado ficam gravados na memória dele e continuam sem o app; por isso o app espera você parar de mexer antes de mandar. Se o teclado estiver dormindo, a escolha chega quando você apertar uma tecla. Nos modos vivos, pelo cabo, o app manda as cores direto para ele, umas 20 vezes por segundo, com o mesmo comando do modo de música do programa da Ajazz. Isso não grava nada no teclado: ao sair do modo, ele volta sozinho ao efeito de antes em alguns segundos. **No modo Música, o teclado mostra barras do grave ao agudo, iguais com e sem o cabo.** Nos outros modos vivos, sem fio, o único comando que não grava na memória do teclado pinta colunas inteiras com sete cores prontas (vermelho, laranja, amarelo, verde, azul, branco e apagado), então o app escolhe a mais parecida para cada coluna, sem ajuste de brilho. Cor livre sem fio existe, mas regrava a memória do teclado a cada quadro e a gastaria, por isso o app não usa. O som do modo Música vem da saída do Windows; para escolher outra saída, o microfone ou uma entrada AUX: **Configurações → Luzes → Som que move as luzes**. Ao trocar um modo vivo por um efeito do teclado, sem fio, a troca leva uns 5 segundos. O teclado continua dormindo no tempo dele, e as cores voltam quando você aperta uma tecla. Com o cabo e o receptor ligados, vale o cabo. Para não usar: **Configurações → Luzes → Teclado → Usar o teclado Ajazz AK820 Max**.

**Outras marcas:** o Desk-ctrl não conhece o protocolo de cada uma. Ele fala com o OpenRGB, que já conhece centenas de aparelhos.

1. Instale o [OpenRGB](https://openrgb.org) e abra. Confira se o seu aparelho aparece lá e tem o modo *Direct*.
2. Na aba **SDK Server**, clique em **Start Server**. O OpenRGB precisa ficar aberto.
3. No painel do Desk-ctrl, clique em **Atualizar**. Os modos vivos aparecem no botão de modo, em **Luzes**.

No Ambilight, cada tecla segue a parte da tela em frente a ela; aparelhos de uma luz só seguem a cor geral. Ao sair do modo, cada aparelho volta a como estava. A conversa é só dentro do próprio PC (`127.0.0.1:6742`). Para não usar: **Configurações → Luzes → Usar os aparelhos do OpenRGB**.

O OpenRGB 1.1 não conhece o Attack Shark X11. O Ajazz AK820 Max pelo receptor aparece nele como "Keychron Gaming Keyboard 1", porque os dois usam o mesmo código USB, mas não funciona: o receptor não aceita os comandos do Keychron. Para ele, use o Desk-ctrl, como explicado acima.

Só entram aparelhos com o modo *Direct*, porque os outros modos podem gravar cada cor na memória do aparelho, que se desgasta.

### Luzes da ASUS

O serviço de luzes do Armoury Crate reenvia as cores dele por cima das do Desk-ctrl. Quando ele está ligado, o painel mostra o botão **Assumir**, que pausa esse serviço (o Windows pede permissão). Para desfazer: **Configurações → Luzes → Gabinete → Devolver as luzes à ASUS**.

## Rodar pelo código

Com Python 3.12, no PowerShell, na pasta do projeto:

```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
.\.venv\Scripts\pythonw.exe Desk-ctrl.pyw
```

Testes e verificação:

```powershell
.\.venv\Scripts\pip.exe install pytest ruff
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
```

Gerar o programa e o instalador (o instalador precisa do [Inno Setup 6](https://jrsoftware.org/isinfo.php)):

```powershell
.\.venv\Scripts\pip.exe install pyinstaller==6.22.3
.\.venv\Scripts\python.exe tools\build_exe.py
```

Diagnóstico, só de leitura:

```powershell
.\.venv\Scripts\python.exe src\desk_ctrl\__main__.py --list-monitors
.\.venv\Scripts\python.exe src\desk_ctrl\__main__.py --probe-batteries
```

Luzes Maxsun MS-ARGB. O primeiro comando acende cada canal por 2 segundos, para ver quais estão ligados; os outros gravam os mesmos ajustes de **Configurações → Luzes**:

```powershell
.\.venv\Scripts\python.exe src\desk_ctrl\__main__.py --probe-rgb-channels
.\.venv\Scripts\python.exe src\desk_ctrl\__main__.py --set-rgb-channels 1,2
.\.venv\Scripts\python.exe src\desk_ctrl\__main__.py --set-rgb-leds 1:64,2:128
.\.venv\Scripts\python.exe src\desk_ctrl\__main__.py --set-rgb-strip 1:26
.\.venv\Scripts\python.exe src\desk_ctrl\__main__.py --set-ambilight-reverse on
.\.venv\Scripts\python.exe src\desk_ctrl\__main__.py --set-telemetry-reverse off
.\.venv\Scripts\python.exe src\desk_ctrl\__main__.py --set-telemetry-port 5300
```

## Contribuir

O que os aparelhos já mapeados aceitam, e o que se espera de um aparelho novo, está em [docs/perifericos.md](docs/perifericos.md). Os próximos passos do projeto original estão no [ROADMAP.md](ROADMAP.md).

Para pedir suporte a um aparelho, abra uma issue com o modelo, o VID/PID (aparece no Gerenciador de Dispositivos) e o que acontece hoje. Cada marca usa comandos próprios, então é preciso alguém com o aparelho para testar.

## Licença e créditos

[MIT](LICENSE). O projeto parte do [desk-ctrl](https://github.com/patrickfgod/desk-ctrl), de Patrick, e traz ideias do [Twinkle Tray](https://github.com/xanderfrangos/twinkle-tray) e do BatteryHub. O [TranslucentTB](https://github.com/TranslucentTB/TranslucentTB) é um programa à parte: o Desk-ctrl só lê a configuração dele. O [AltSnap](https://github.com/RamonUnch/AltSnap) também é um programa à parte, de outro autor e sob a GNU GPL v3: o pacote oficial vem junto, sem alterações. Os avisos completos estão em [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
