# BatteryHub

Monitor de bateria de dispositivos sem fio para Windows, em Python/PySide6. É uma reescrita do app
original (que fica em `_original/`, só como referência).

## O que faz

- Mostra a bateria de até 7 dispositivos na bandeja do sistema ou como widget na barra de tarefas
  (modo barra, o padrão). Clicar abre um painel com um cartão por dispositivo e uma aba de histórico
  (gráfico de 24 h ou 7 dias). No modo barra, o painel abre centrado sobre o widget (acima dele, ou
  abaixo se a barra estiver em cima); no modo bandeja, no canto da tela.
- Dispositivo que para de responder aparece apagado com a última leitura; some depois de 24 h assim.
- Alerta de bateria baixa (uma vez ao cruzar o limite).
- Grava o histórico em CSV (retenção de 30 dias).
- Configurações (modo barra ou bandeja, iniciar com o Windows, alertas, apelido e ícone de cada
  dispositivo: Automático, Mouse, Teclado, Fone de ouvido, Headset, Caixa de som, Controle, Celular
  ou Outro) na janela "Configurações", aberta pelo clique direito no ícone ou no widget.
  Também dá para esconder o Histórico do painel ("Mostrar o histórico no painel", ligado por padrão):
  desligado, o painel mostra só os dispositivos, sem as abas; a gravação do histórico continua.

## Visual: Moderno e Clássico

O app tem dois visuais. O **Moderno** (padrão) segue o Windows 11: cartões com contorno fino, barra de
bateria mais fina, abas em pastilha, Configurações em seções e cor só onde informa (vermelho para bateria
baixa, verde para carregando). O **Clássico** é o visual de antes.

Para trocar, sem reiniciar (vale na hora no painel, mesmo aberto, no widget e nas Configurações, e fica
gravado):

- clique direito no widget da barra ou no ícone da bandeja, **Visual**, e escolha (o atual vem marcado); ou
- **Configurações**, caixa **Visual**, e **Salvar**.

O arquivo guarda `"visual": "moderno"` ou `"visual": "classico"` em `config.json`; qualquer outro valor
vira Moderno.

Para ver cada visual sem abrir janelas (grava PNG de exemplo, sem tocar nos seus dados):

```
.venv\Scripts\python tools\captura_ui.py <pasta> --visual moderno
.venv\Scripts\python tools\captura_ui.py <pasta> --visual classico --tema escuro
```

### Seguir o TranslucentTB (só no Moderno)

Com o TranslucentTB instalado, o fundo do painel Moderno acompanha o efeito que ele põe na barra de
tarefas. O BatteryHub só **lê** o `settings.json` dele (a versão da Microsoft Store, em
`%LOCALAPPDATA%\Packages\28017CharlesMilette.TranslucentTB_*\RoamingState`, e as pastas da versão
comum); nunca grava nada ali. Comentários `//`, BOM e campos ausentes são aceitos. Sem o arquivo, com ele
inválido ou com a opção desligada, o fundo é o de sempre. "Inválido" é o que o TranslucentTB também recusa
(e então ele volta aos padrões): tipo errado em qualquer chave conhecida (`show_peek`, `hide_tray`,
`blur_radius`, `verbosity`, as aparências de Iniciar, Pesquisa e outras), `NaN` ou `Infinity` e comentário
`/*` que não fecha.

A cada abertura do painel (então sem reiniciar o BatteryHub), ele descobre o estado da tela no monitor do
painel, como o TranslucentTB: janela maximizada visível, depois janela visível, depois área de trabalho,
respeitando `enabled`, `ignored_windows` e as regras por classe, programa ou título. O material é **um
degrau acima** do efeito da barra naquele estado:

| Barra | Painel |
|---|---|
| `clear` | blur suave |
| `blur` | acrílico |
| `acrylic`, `mica`, `opaque` | o mesmo |
| `normal` | fundo de sempre (Mica) |

A cor do TranslucentTB tinge o vidro na proporção do alfa dela. O monitor vem de onde o painel vai
abrir, não de onde abriu da vez anterior.

**Vidro de verdade.** Com blur ou acrílico, o painel é vidro como os menus do Windows 11: a tinta
pintada por cima do efeito do Windows é baixa, e o fundo borrado aparece na margem do painel e entre os
cartões. Nenhum texto fica direto sobre o vidro: cartões, abas, avisos e o cartão do histórico têm uma
superfície própria, e é ela que garante a leitura (texto 4,5:1; texto fraco, dormindo, vermelho de
bateria baixa e verde de carregando, 3:1) sobre a pilha real: superfície + tinta + fundo borrado, sem
e com o brilho do topo. A superfície é a mais leve que passa nesses contrastes, em degraus de 5% (um
degrau a menos reprova; há teste disso). O aviso de erro e o estado vazio com erro têm uma superfície
um pouco mais firme: ali o vermelho de bateria baixa é texto normal de 13 px e pede 4,5:1. Só essa
caixa encorpa; os cartões continuam leves.

| Material | Tinta no escuro | Tinta no claro | No claro sobre fundo escuro e liso |
|---|---|---|---|
| blur suave | 30% | 40% | até 72% |
| acrílico | 40% | 50% | até 80% |

No tema claro sobre papel de parede escuro, a tinta clara encorpa aos poucos (pelo lado claro do fundo
medido), para o painel ficar claro como os menus claros do Windows e não um cinza médio apagado. No
escuro, o tom do vidro é um pouco mais claro que o tema, para o painel se destacar sobre fundo escuro. O
vidro ganha um brilho leve no topo e uma borda de 1 px (no Windows 11 a borda que se vê é a do próprio
Windows, no mesmo lugar). No tema claro a pastilha das abas fica um pouco mais escura que a aba
escolhida, para se ver qual está marcada. No Histórico a pastilha do seletor de período fica dentro do
cartão (que já é a superfície) e é só uma sombra: mais clara no escuro, mais escura no claro (uns 14 a 20
níveis de diferença do cartão; igual à superfície, ela sumia no cartão do escuro).

**Vidro medido.** A cada abertura o painel mede o fundo real atrás dele, uma captura da tela antes de
aparecer (a captura com o painel visível mediria o próprio painel), já borrado como o Windows borra
(blocos de 24 px lógicos com os vizinhos). Guardam-se o menor e o maior valor de cada canal (vermelho,
verde, azul) entre os blocos, com folga de 16 níveis para o lado ruim. Canal a canal, e não por um
cinza de mesma luminância: sobre vermelho ou azul vivo as cores de estado perderiam contraste. Sem
medição, vale o pior fundo previsto (preto e branco puros): cartões mais encorpados. Sobre fundo escuro
o cartão fica no mínimo da folga; sobre fundo com faixas claras ele encorpa (o vermelho de bateria
baixa é o que mais pede). Folga: a medição é uma só, antes de abrir, e o fundo pode clarear com o painel
aberto (vídeo, janela de trás que muda). Por isso a superfície também tem de ser legível sobre um cinza
médio (128, `SURFACE_RESERVE_BACKDROP`), mesmo com o fundo medido escuro: no escuro os cartões ficam com
58% a 62% de opacidade (sem a folga, o degrau zero só valia até um fundo de uns 50 de luminância; com
ela, até 130 a 136). No claro não muda nada (o cartão do tema já serve até sobre preto). A medição é descartada, e vale o pior caso, se a captura falhar, se mais de
25% (e menos de 100%) dos blocos forem preto exato (vídeo protegido sobre o conteúdo costuma sair
preto) ou se o painel cruzar dois monitores. Captura toda preta (papel de parede preto liso, ou um vídeo
protegido cobrindo tudo, que dá a mesma imagem) não é descartada: o preto medido vale para a tinta (no
tema claro o vidro encorpa e fica claro, como sobre papel de parede escuro) e a medida fica marcada como
incerta (`MeasuredBackdrop.uncertain`), então os cartões ficam no pior caso, como sem medição. A medição vale até o painel fechar; se o painel crescer além da área medida (aba Histórico,
mais cartões), ela é descartada até a próxima abertura. Clássico e opção desligada não medem nada. Com
material sem vidro (normal, Mica, opaco) a medição é ignorada.

A opção fica em **Configurações**, "Fundo do painel segue o TranslucentTB" (ligada por padrão), e grava
`"follow_translucenttb"` em `config.json`.

Para conferir o contraste sem abrir janelas, `captura_ui.py --visual moderno` gera também
`moderno-<tema>-vidro-<material>-<tela>.png`: o painel sobre um fundo colorido, com blur, acrílico,
acrílico com cor, opaco com cor, Mica e normal simulados em software. É uma simulação; o vidro real só
aparece na tela.

**Prova na tela real.** Os testes de `tests/test_prova_tela_widget.py` e `tests/test_prova_tela_vidro.py`
mostram janelas próprias por poucos segundos (sempre no topo, sem foco; sem clicar, sem mover o mouse e
sem tocar na barra de verdade) e medem os pixels da captura da tela. Só são pulados fora do Windows; com
a tela bloqueada ou coberta (ou captura nula), falham dizendo isso.

```
.venv\Scripts\python tools\prova_tela_widget.py <pasta>            # widget encaixado: muda a cada leitura?
.venv\Scripts\python tools\prova_tela_vidro.py <arquivo.png> --fundo listras --tema escuro
```

A do widget encaixa o widget real numa janela-pai de teste (escura; clara no passo do tema claro) e
compara a tela com o desenho esperado a cada mudança; `--sem-correcao` desliga o redesenho pedido ao
Windows e a medida acusa a tela presa no primeiro desenho. Limite: na janela de teste um só redesenho (o
do encaixe) já destrava os seguintes (`--so-primeiro-redesenho` mostra isso, e há teste que o
registra); que cada mudança peça o seu é conferido fora da tela, em `test_taskbar_widget_embutido.py`. A do vidro mostra o painel real sobre
listras coloridas, sobre o papel de parede escuro `#1f1a24` ou sobre preto puro (`--fundo preto`) e
mede as cores na margem e entre os cartões, o contraste do texto no pior ponto do fundo, o brilho do
topo e o quanto o vidro se destaca. Antes de medir, confere que a captura mostra o fundo de teste (nas
listras, pelo menos 4 das cores delas: uma captura toda preta não passa) e, se não mostra, captura de
novo, até 3 vezes.

## Dispositivos

- Dongle 2.4 GHz: AJAZZ AK820 MAX e Attack Shark X11. Dois X11 viram "Attack Shark X11" e
  "Attack Shark X11 (2)", cada um identificado pela porta USB do dongle.
- Bluetooth conectado, lido pelo Windows (por exemplo, o Alaxe).

## Como abrir

Duplo clique em `dist\BatteryHub\BatteryHub.exe`. Só uma instância roda por vez. Depois de mudar o
código, gere o `.exe` de novo (`tools\build_exe.py`, abaixo): ele não acompanha o `src/` sozinho.

Pela `.venv`, sem compilar:

```
.venv\Scripts\python -m src.main            # lista os dispositivos no terminal
.venv\Scripts\python -m src.main --tray     # abre a interface
```

## Testar

```
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m ruff check src tests tools
```

## Compilar

```
.venv\Scripts\python tools\build_exe.py
```

Gera a pasta `dist\BatteryHub\` com `BatteryHub.exe` (PyInstaller, cerca de 109 MB). O `.exe` leva o
ícone do app: `build_icon` (em `tools/build_exe.py`) grava `build\BatteryHub.ico` com vários tamanhos
(16 a 256 px) a partir de `src/app_icon.py`.

## Ícone do app

Um quadrado arredondado azul com uma bateria branca (só duas cores), desenhado por código em
`src/app_icon.py`, um desenho por tamanho (16, 20, 24, 32, 40, 48, 64 e 256 px). `src/tray.py` o aplica
a todas as janelas com `app.setWindowIcon(app_icon())` (por exemplo, Configurações) e o `.exe` o usa como
ícone do arquivo. A prancha com todos os tamanhos está em `tools/provas/icone.png`. O ícone da bandeja
do sistema é outro: continua sendo o quadrado com a %.

## Onde ficam os dados

Pelo `.exe`: `%APPDATA%\BatteryHub` (`config.json`, `historico.csv`, `cores.json`). Ao abrir, o `.exe`
copia para lá os que faltarem e existirem na pasta do Python da Microsoft Store, que virtualiza o
`%APPDATA%` (`%LOCALAPPDATA%\Packages\PythonSoftwareFoundation.Python.3.12_qbz5n2kfra8p0\LocalCache\Roaming\BatteryHub`),
onde a `.venv` grava. Arquivo que já existe no destino nunca é trocado.

## Limites conhecidos

- Trocar o dongle X11 de porta USB cria um ID novo (o X11 não tem serial; a identidade é a porta).
  O histórico do ID antigo fica como série própria até a poda de 30 dias. O apelido também fica no ID
  antigo: depois de trocar de porta, dê o apelido de novo.
- O ícone escolhido fica no `config.json` (`icons`, por ID, como o apelido) e vale no widget e no
  painel; não muda o histórico nem a detecção automática, e "Automático" é o ícone de sempre. Na
  bandeja do sistema o ícone continua sendo o quadrado com a %.
- O painel só se alinha ao widget na barra do monitor principal (horizontal); sem widget à vista, ou
  no modo bandeja, abre no canto como antes.
- O painel abre sem tirar o primeiro plano de ninguém (janela sempre no topo que não aceita foco), nos
  dois visuais. Com a barra em auto-ocultar, a própria barra vira o primeiro plano enquanto o painel
  está aberto, e por isso não desce; a configuração do Windows não é tocada. Fecha com clique fora do
  painel e do widget (botão esquerdo, direito ou do meio), com Esc, com novo clique no widget ou no
  ícone, e quando outra janela vem para o primeiro plano. Por Esc ou pelo widget, o primeiro plano
  volta à janela de antes (se ela ainda estiver visível e não minimizada) e a barra se esconde como
  sempre; como o Esc vai para a barra, a devolução liga por um instante a fila de entrada do painel à
  de quem está em primeiro plano (`AttachThreadInput`), senão o Windows a negaria. Teclado e mouse são
  consultados a cada 40 ms, contando também o aperto que começou e terminou entre duas consultas (toque
  do touchpad). Limites: o painel não tem navegação por teclado; Esc não é visto quando um programa
  elevado (administrador) está em primeiro plano (a troca de janela continua fechando); esse aperto
  entre consultas é melhor esforço (outro programa que consulte o mesmo botão pode consumi-lo), então
  um clique rápido que não muda o primeiro plano (sobre a janela ativa ou numa área vazia da barra)
  ainda pode passar despercebido; se o Windows negar o primeiro plano à barra, ela desce como antes.
- O apelido só vale na interface: `src.main` no terminal e o `historico.csv` usam o nome original.
- Mouse parado dorme e o dongle fica mudo. Se ele já respondeu desde que o app abriu, aparece apagado,
  com a última leitura; se ainda não respondeu, não aparece. O `src.main` não guarda leituras e não o
  lista. Depois de mexer no mouse, ele volta na leitura seguinte (até 5 minutos, no intervalo padrão).
- O estado "carregando" do X11 (`EE=3` no quadro de status) vem da desmontagem do app oficial e não foi
  visto ao vivo: com o cabo plugado o dongle fica mudo. O AK820 também fica mudo com cabo, então
  "carregando" só aparece onde o protocolo permite; o aparelho no cabo aparece como dormindo.
- Escala diferente de 100% e segundo monitor só têm teste unitário; o widget fica na barra do monitor
  principal e a barra vertical não é suportada.
- Sem commit: a pasta não é um repositório git.

Provas e capturas em `tools/provas/` (a imagem `configuracoes-apelidos.png` é a janela desenhada com
dados de exemplo); estado e decisões em `TRANSFERENCIA.md`.
