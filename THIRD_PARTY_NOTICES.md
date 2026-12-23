# Avisos de terceiros

O Desk-ctrl é distribuído sob a [licença MIT](LICENSE). Ele inclui ou deriva do trabalho abaixo.

## desk-ctrl, de Patrick (patrickfgod)

Base do projeto: painel, brilho DDC/CI, leitura de baterias e RGB Maxsun. Também os
modos vivos de RGB (Ambilight, Música, Temperatura e Corrida), das versões 2.0 e 2.1.
<https://github.com/patrickfgod/desk-ctrl>

```
MIT License

Copyright (c) 2026 Patrick (patrickfgod)

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Twinkle Tray, de Xander Frangos

As opções de brilho (horários, inatividade, atalhos, calibração) seguem as do Twinkle Tray,
reescritas em Python. <https://github.com/xanderfrangos/twinkle-tray>

```
MIT License

Copyright (c) 2019 Xander Frangos

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## BatteryHub

O widget da barra de tarefas, os alertas e os apelidos vêm de uma reescrita em Python do BatteryHub,
do mesmo autor do Desk-ctrl (Kiri-F33), que o licencia aqui sob a [licença MIT](LICENSE).

## OpenRGB

O protocolo do ASUS AURA foi implementado a partir do que o projeto OpenRGB documentou. O mesmo vale
para a conversa com o servidor do OpenRGB (`src/desk_ctrl/openrgb.py`), escrita a partir da
documentação do protocolo. O OpenRGB é um programa à parte: não vem com o Desk-ctrl e nenhum código
dele foi copiado.
<https://gitlab.com/CalcProgrammer1/OpenRGB>

## Ajazz AK820 Max

As luzes do teclado (`src/desk_ctrl/ajazz_light.py`, `src/desk_ctrl/ajazz_wireless.py` e
`src/desk_ctrl/ajazz_effects.py`) foram escritas a partir do que estes projetos documentaram do
protocolo e conferidas num teclado de verdade. Nenhum código deles foi copiado.
<https://github.com/hcristosm/ak820-linux> (MIT), <https://github.com/Twyx22/ak820-center> (MIT),
<https://github.com/gha-projects/ak820-mac> (MIT) e
<https://gist.github.com/TheJenos/9d5116a1dd6896388b4fb6f5fbf66ce7>

## AltSnap

O AltSnap, de Raymond Gillibert (RamonUnch), é distribuído sob a GNU GPL v3 e é um programa à
parte. O Desk-ctrl traz o pacote oficial dele, sem alterações (`vendor/AltSnap1.68bin_x64.zip`, com
a licença em `License.txt`), confere o SHA-256 e o descompacta em `%APPDATA%\Desk-ctrl\AltSnap`. O
Desk-ctrl só abre o programa e grava no `AltSnap.ini`; não usa o código dele.

O texto completo da licença está em [`licenses/GPL-3.0.txt`](licenses/GPL-3.0.txt) e vai junto no
instalador, na pasta `licenses`.

Código-fonte da versão incluída (1.68, etiqueta `1.68`, commit
`20307468b832b40998e1e65e96ab6eb28293ee62`):
<https://github.com/RamonUnch/AltSnap/archive/refs/tags/1.68.zip>.
Projeto: <https://github.com/RamonUnch/AltSnap>

## No instalador

- **Qt 6 e PySide6** (The Qt Company): GNU LGPL v3. As bibliotecas ficam em arquivos separados, na
  pasta `_internal`, e podem ser trocadas. O texto completo está em
  [`licenses/LGPL-3.0.txt`](licenses/LGPL-3.0.txt), que complementa a
  [`licenses/GPL-3.0.txt`](licenses/GPL-3.0.txt); os dois vão na pasta `licenses` do programa
  instalado. Código-fonte: <https://download.qt.io/official_releases/>.
- **Python** (Python Software Foundation): PSF License. <https://docs.python.org/3/license.html>
- **PyInstaller**: GNU GPL v2, com exceção que permite distribuir o programa gerado.
