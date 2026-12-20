# Desk-ctrl

Um painel pequeno, ao lado do relógio do Windows 11, para o brilho dos monitores, a bateria dos aparelhos sem fio e as luzes do gabinete.

| Escuro | Claro | Com o TranslucentTB |
| :---: | :---: | :---: |
| ![Painel escuro](assets/preview-dark.png) | ![Painel claro](assets/preview-light.png) | ![Painel de vidro](assets/preview-glass.png) |

## Instalar

1. Baixe o `Desk-ctrl-Setup` na página de [Releases](https://github.com/Kiri-F33/Desk-ctrl-Kiri/releases).
2. Abra e siga as telas. Não pede administrador e instala só para o seu usuário.

O instalador já traz tudo o que o programa usa: não é preciso ter Python nem baixar mais nada.

O instalador ainda não tem assinatura digital. Se o Windows mostrar "O Windows protegeu o computador", clique em **Mais informações** e em **Executar assim mesmo**.

Para remover, use **Configurações do Windows → Aplicativos → Aplicativos instalados**. Suas configurações só são apagadas se você confirmar.

## Como usar

- **Clique no widget** da barra de tarefas para abrir o painel.
- **Gire a roda do mouse** sobre o widget para mudar o brilho de todos os monitores, ou sobre um controle do painel para mudar só aquele.
- **Clique na corrente**, ao lado de "Monitores", para ter um controle só para todos.
- **Clique na engrenagem** para abrir as Configurações.

## O que faz

**Monitores**
- Brilho de cada um ou de todos juntos, e o brilho SDR quando o HDR do Windows está ligado.
- Contraste, volume e entrada de vídeo, nos monitores que aceitam.
- Brilho automático por horário, pelo sol ou com o PC parado. Nada muda sozinho até você configurar.
- Atalhos de teclado que funcionam em qualquer programa.

**Baterias**
- Porcentagem de cada aparelho na barra de tarefas e aviso de bateria baixa.
- Apelidos e ícones à sua escolha.
- Clique num aparelho do painel para tirar ele da barra de tarefas (o ícone fica riscado); clique de novo para voltar.

**Gabinete**
- Cor, efeito e brilho das luzes.

**Aparência**
- Tema claro, escuro ou igual ao do Windows. A janela de Configurações é sempre escura.
- Com o [TranslucentTB](https://github.com/TranslucentTB/TranslucentTB) instalado, o painel fica de vidro e acompanha o efeito da barra de tarefas. Para desligar: **Configurações → Geral → Painel segue o TranslucentTB**.
- Animações à sua escolha para cada parte do app, com amostra de cada uma, em **Configurações → Animações**. O **Modo lite** tira todas.

**Janelas**
- Mova e redimensione qualquer janela segurando Alt e arrastando, sem mirar na borda, e encaixe nas bordas da tela. Quem faz isso é o [AltSnap](https://github.com/RamonUnch/AltSnap), um programa à parte: em **Configurações → Janelas**, o Desk-ctrl baixa a versão oficial, confere o arquivo, abre junto com ele e deixa escolher a tecla e o que cada botão do mouse faz.

**Versão nova**
- O app consulta o GitHub uma vez por dia e avisa quando sai uma versão nova; nada é baixado sozinho. Para desligar: **Configurações → Geral → Avisar quando sair uma versão nova**.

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
| Luzes Maxsun MS-ARGB | USB `0CF2:7750` |
| Luzes ASUS AURA (em teste) | USB `0B05:19AF`, testado numa TUF GAMING B650M-E WIFI |

### Luzes da ASUS

O serviço de luzes do Armoury Crate reenvia as cores dele por cima das do Desk-ctrl. Quando ele está ligado, o painel mostra o botão **Assumir**, que pausa esse serviço (o Windows pede permissão). Para desfazer: **Configurações → Avançado → Devolver as luzes à ASUS**.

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

## Contribuir

Para pedir suporte a um aparelho, abra uma issue com o modelo, o VID/PID (aparece no Gerenciador de Dispositivos) e o que acontece hoje. Cada marca usa comandos próprios, então é preciso alguém com o aparelho para testar.

## Licença e créditos

[MIT](LICENSE). O projeto parte do [desk-ctrl](https://github.com/patrickfgod/desk-ctrl), de Patrick, e traz ideias do [Twinkle Tray](https://github.com/xanderfrangos/twinkle-tray) e do BatteryHub. O [TranslucentTB](https://github.com/TranslucentTB/TranslucentTB) é um programa à parte: o Desk-ctrl só lê a configuração dele. O [AltSnap](https://github.com/RamonUnch/AltSnap) também: ele não vem no instalador, é baixado da página oficial quando você pede. Os avisos completos estão em [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
