# Desk-ctrl

Brilho dos monitores, bateria dos periféricos sem fio e luzes do gabinete num painel pequeno, ao lado do relógio do Windows 11.

| Escuro | Claro |
| :---: | :---: |
| ![Painel escuro](assets/preview-dark.png) | ![Painel claro](assets/preview-light.png) |

## Instalar

1. Baixe o `Desk-ctrl-Setup` na página de [Releases](https://github.com/Kiri-F33/desk-ctrl-V1/releases).
2. Abra e siga as telas. Não pede administrador e instala só para o seu usuário.

O instalador ainda não tem assinatura digital. Se o Windows mostrar "O Windows protegeu o computador", clique em **Mais informações** e em **Executar assim mesmo**.

O app aparece no Menu Iniciar e em **Configurações do Windows → Aplicativos → Aplicativos instalados**, onde também se desinstala. Suas configurações só são apagadas se você confirmar.

## O que faz

- **Baterias:** porcentagem de cada aparelho num widget na barra de tarefas, aviso de bateria baixa, apelidos e ícones.
- **Monitores:** brilho de cada um ou de todos juntos, contraste, volume e entrada de vídeo.
- **Brilho automático:** por horário, pelo sol ou com o PC parado. Nada muda sozinho até você configurar.
- **Gabinete:** cor, efeito e brilho das luzes.
- **Atalhos:** teclas globais e roda do mouse sobre o widget.

Clique no widget para abrir o painel e na engrenagem para abrir as Configurações.

![Configurações](assets/preview-settings.png)

## Compatibilidade

Precisa do Windows 10 (versão 2004) ou 11, de 64 bits. O visual foi feito para o Windows 11.

| Dispositivo | Como funciona |
| --- | --- |
| Monitores externos | DDC/CI, o controle pelo cabo de vídeo. Se o monitor não aparecer, ligue o DDC/CI no menu dele. |
| Brilho SDR | Com o HDR do Windows ligado, o painel ganha um controle a mais. |
| Tela de notebook (em teste) | Pelo Windows (WMI). Feito sem um notebook para testar: conte como foi. |
| Apple Studio Display (em teste) | Pelo cabo USB. Também falta testar num de verdade. |
| Aparelhos Bluetooth | Quando o Windows informa a bateria. |
| MCHOSE V9 PRO | Receptor 2,4 GHz `291D:385D` |
| Attack Shark X11 | Receptor 2,4 GHz `1D57:FA60` |
| Aula F75 | Receptor 2,4 GHz `3554:FA09` |
| Ajazz AK820 Max | Receptor 2,4 GHz `05AC:024F` |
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

[GNU GPL v3](LICENSE). O projeto parte do [desk-ctrl](https://github.com/patrickfgod/desk-ctrl), de Patrick, e traz ideias do [Twinkle Tray](https://github.com/xanderfrangos/twinkle-tray) e do BatteryHub. Os avisos completos estão em [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
