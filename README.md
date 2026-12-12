# TrayHub

> Nome provisório. Une o [desk-ctrl](https://github.com/patrickfgod/desk-ctrl) (painel, brilho e RGB) e o BatteryHub (um ícone por aparelho, widget na barra de tarefas, alertas e apelidos) em um app só.

Controle o brilho dos monitores, consulte a bateria dos periféricos e ajuste a iluminação do gabinete em um único painel na bandeja do Windows 11.

O TrayHub roda como usuário padrão, sem privilégios de administrador, instalação de drivers de kernel, WebView ou servidor web. A meta é **0% de CPU em repouso**, com o painel fechado e sem eventos de hardware.

## Instalação rápida

Com Python 3.12 instalado, abra o PowerShell na raiz do projeto. Execute os três comandos em ordem para criar o ambiente, instalar a dependência e iniciar o aplicativo.

```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
.\.venv\Scripts\pythonw.exe src\desk_ctrl\__main__.py
```

Depois da instalação, também dá para abrir com dois cliques em `TrayHub.pyw`.

Cada aparelho com bateria tem o próprio ícone na bandeja, com a porcentagem. Em **Configurações** dá para trocar os ícones por um widget na barra de tarefas, dar apelidos e escolher o limite do alerta de bateria baixa.

Clique em qualquer ícone (ou no widget) para abrir o painel. Ajuste o brilho com o controle deslizante ou a roda do mouse. Use o botão de vínculo para ajustar vários monitores juntos. Passe o cursor sobre o ícone para consultar um resumo.

## Capturas de tela

| Tema escuro | Tema claro |
| :---: | :---: |
| ![Tema escuro](assets/preview-dark.png) | ![Tema claro](assets/preview-light.png) |

## Compatibilidade de hardware

O suporte universal usa interfaces do Windows e independe da marca do PC. Cada função depende dos recursos que o dispositivo disponibiliza.

| Suporte | Dispositivo | Como funciona |
| --- | --- | --- |
| Universal | Monitores DDC/CI | Brilho via `dxva2.dll` e VCP `0x10`. Compatível com modelos que oferecem esse controle, incluindo LG, Samsung, Dell, AOC, BenQ e ASUS. Telas virtuais são filtradas. |
| Universal | Baterias Bluetooth | Leitura via SetupAPI quando o Windows expõe a carga por HFP AG ou BLE. |
| Específico validado | MCHOSE V9 PRO | Receptor 2,4 GHz `291D:385D`. |
| Específico validado | Attack Shark X11 | Receptor 2,4 GHz `1D57:FA60` com leitura passiva. |
| Específico validado | Aula F75 | Receptor `3554:FA09`, lote Compx `0x4A`. |
| Específico validado | Ajazz AK820 Max | Receptor 2,4 GHz `05AC:024F`. |
| Específico validado | Maxsun MS-ARGB | ENE `6K7750` via WinUSB `0CF2:7750`, interface `MI_00`. Cinco modos, cinco níveis de brilho e opção de desligar os LEDs. |

Os dispositivos específicos são opcionais e detectados automaticamente. Periféricos ausentes são ignorados. Sem o controlador RGB disponível na inicialização, a seção **Gabinete** fica oculta e o painel continua funcionando sem alerta de RGB.

Se um monitor não aparecer, verifique se o DDC/CI está habilitado no menu do próprio monitor. Em periféricos com suporte a standby, `zZ` indica o último percentual conhecido.

## Experiência Windows

- O painel acompanha o tema do Windows. Alterne entre claro e escuro no painel ou volte a **Tema automático** no menu da bandeja.
- Clique com o botão direito na bandeja e marque **Iniciar com o Windows**. A opção cria ou remove a entrada `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\TrayHub` apenas na sua conta.
- O aplicativo Qt mantém uma única instância. Abrir novamente ativa o painel existente.

Para criar ou atualizar o atalho opcional no Menu Iniciar com o ícone de `assets/desk-ctrl.ico`, execute o primeiro comando. Para remover o atalho, use o segundo.

```powershell
.\.venv\Scripts\python.exe scripts\install_shortcut.py
.\.venv\Scripts\python.exe scripts\install_shortcut.py --remove
```

## Diagnóstico por CLI e testes

Os três primeiros comandos consultam monitores, baterias e registradores MS-ARGB, respectivamente. Use a consulta RGB apenas com hardware compatível. O último executa os testes (precisa do `pytest`).

```powershell
.\.venv\Scripts\python.exe -B src\desk_ctrl\__main__.py --list-monitors
.\.venv\Scripts\python.exe -B src\desk_ctrl\__main__.py --probe-batteries
.\.venv\Scripts\python.exe -B src\desk_ctrl\__main__.py --probe-rgb
.\.venv\Scripts\python.exe -m pytest -q
```

## Arquitetura leve

A interface PySide6 recebe atualizações de um serviço que executa as operações de hardware em segundo plano. O painel consulta as baterias enquanto está aberto. O X11 também envia eventos passivos. Cada ajuste de RGB é enviado uma vez e o controlador mantém o efeito sem animação contínua no PC.

## Contribuições e licença

Issues e pull requests são bem-vindos, especialmente para novos protocolos HID de bateria em 2,4 GHz e controladores USB que mantêm o efeito após um único comando. Informe o modelo, o VID/PID e o comportamento observado.

Distribuído sob a licença [MIT](LICENSE).
