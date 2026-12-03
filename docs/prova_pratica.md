# Prova prática: o que cada um roda

- **Gabriel:** notebook com o **Pluto**. É o **TX**, que transmite.
- **Heitor:** PC com o **RTL-SDR**. É o **RX**, que recebe.

## Jeito fácil: o painel (sem terminal)

Dois cliques em **`painel.bat`**, na pasta do repositório. Abre uma janela preta (é o servidor: **deixe aberta**; fechar encerra o painel) e o painel abre sozinho no navegador. Ele não precisa de internet.

Na página **Início**, clique em **TX · transmissão** (Gabriel) ou **RX · recepção** (Heitor). A mesma escolha fica no canto de baixo do menu. Cada página passa a mostrar só os botões daquele lado.

**O arquivo do professor (os dois):** página **Arquivo do professor**.
- Arraste o arquivo para a caixa tracejada (ou clique nela e escolha no computador). Qualquer formato serve: o criptografado, um `.txt`, um `.bin`. O painel copia o arquivo para a pasta `arquivo_do_professor` do repositório e já o deixa escolhido; nada fica solto na área de trabalho.
- A página mostra o tamanho, quantos pacotes de 128 bytes ele dá, como o TX vai ler (texto, binário ou payloads em hexadecimal do enunciado), o começo do arquivo e, para cada perfil, quanto tempo o arquivo inteiro leva no ar e quanto dele vai nos 60 s.
- **Gabriel (TX):** é esse arquivo que o TRANSMITIR manda. As páginas das provas mostram no topo qual arquivo está escolhido.
- **Heitor (RX):** coloque a **mesma cópia** no PC dele. Assim o resultado refaz o arquivo com o que chegou pelo ar e confere pedaço por pedaço ("IDÊNTICO AO ORIGINAL"), com o botão para baixar o arquivo recuperado.

**Antes de começar:** página **Configuração**.
- **Gabriel:** **Procurar Pluto** (acha o endereço e guarda). A potência do TX é sempre a **máxima**, como o professor pediu; não há o que ajustar.
- **Heitor:** **Rodar diagnóstico** confere se o RTL está ligado.

**Prova A (sala):** página **Prova A · velocidade**.
1. **Passo 1, Teste rápido:**
   - Gabriel clica **Transmitir teste**.
   - A faixa do topo mostra **GERANDO**, depois **PRONTO · AVISE O RX** (laranja, piscando).
   - No PRONTO, o Heitor clica **Gravar teste**.
2. **O resultado do teste abre sozinho em Resultados**, com a recomendação de perfil. Na Prova A, o perfil recomendado ganha a etiqueta "recomendado".
3. **Os dois escolhem o mesmo perfil** nos três cartões (8-PSK, DQPSK, DQPSK + FEC).
4. **Passo 2, o ensaio que vale:**
   - Gabriel clica **TRANSMITIR**.
   - No PRONTO, o Heitor clica **GRAVAR E DECODIFICAR**.

**Prova B (área externa):** página **Prova B · alcance**.
1. **Posição:** escolha **P1** (metade) ou **P2** (final). Distância, se souber.
2. **Escolher canal:** Heitor, com o Pluto parado, clica **Ouvir o canal**.
3. **Ensaio:**
   - Gabriel clica **TRANSMITIR** e avisa o PRONTO por telefone ou mensagem.
   - Heitor clica **GRAVAR E DECODIFICAR**.
4. **Alcance até agora:** a tabela da própria página mostra cada posição gravada (passou ou não, goodput, PER, Eb/N0) e, em destaque, a **maior distância validada**. Depois de cada gravação a posição avança sozinha (P1, P2, P3...): se passou, afastem e gravem a próxima, até uma falhar.
5. **Distância sem trena:** informe a distância de **uma** posição só (a primeira, medida com trena, por passos ou pelo "Medir distância" do Google Maps). As outras ganham a **distância estimada pelo sinal** (≈ 85 m, com a faixa provável ao passar o mouse): a cada 6 dB de sinal a menos, a distância dobra. A medida sempre vale mais que a estimada; a estimada serve para saber até onde o enlace foi quando ninguém mediu.
6. **No fim:** página **Relatório de alcance**. Digite a distância de cada posição (ou clique **Preencher com as estimadas**) e clique **Gerar relatório de alcance**.

**Resultados (o que mostrar ao professor):**
- **PASSA** ou **NÃO PASSA**;
- o **diagnóstico**: quando não passa, o painel diz o motivo provável e o que fazer (sinal fraco para o perfil, RTL saturado, offset no limite, gravação que começou atrasada, perfil ou deslocamento diferente nos dois PCs, sinal que caiu no meio). Embaixo, a lista de verificações (verde, laranja ou vermelho) e a comparação com o último ensaio que passou no mesmo perfil ("o sinal chegou 5 dB mais fraco", "o ganho mudou");
- os cartões com pacotes, bits úteis, goodput, PER, Eb/N0, C/N0, banda, offset, nível, posição, distância e perfil;
- os gráficos de espectro e de pacotes por segundo;
- o **arquivo do professor recuperado**: quanto dele chegou igual ao original (em %), se o SHA-256 confere, o texto recebido (se for texto) e o botão para baixar o arquivo refeito com o nome original;
- os **pacotes recebidos na ordem da sequência** (hexdump, tamanho e SHA-256);
- a figura do relatório;
- a lista de todos os ensaios, à esquerda.

**No ar agora (TX):** nas páginas das provas, enquanto o Gabriel transmite, o cartão mostra o pedaço do arquivo que está saindo (o texto, com o pacote atual destacado, ou os bytes em hexadecimal se o arquivo for criptografado), o pacote no ar, a volta do arquivo, os pacotes e bytes enviados e a taxa. As contas vêm do relógio do TX: a taxa no ar é fixa.

**Recebendo agora (RX):** o RTL grava a janela inteira e depois decodifica de 2 em 2 segundos. Enquanto decodifica, o cartão mostra os pacotes certos, o goodput até agora, quanto da gravação já foi lido e um gráfico da velocidade em cada trecho, que vai se formando na hora (um buraco no gráfico é o sinal que caiu naquele momento).

**Aviso sonoro:** no PC do TX, o painel toca três bipes no **PRONTO** (e repete depois de 1,5 s), um bipe longo no **NO AR**, uma melodia curta no fim e um som grave em caso de erro. No PRONTO, o título da aba também pisca "PRONTO: GRAVE NO RX". Ouviu os bipes, o Gabriel avisa o Heitor, e ele clica em GRAVAR. O botão "Som" no topo liga e desliga o aviso; ao ligar, ele toca o aviso para conferir o volume. O navegador só libera o som depois do primeiro clique na página (o próprio TRANSMITIR já libera).

**O que está acontecendo:** nas páginas das provas, o cartão com as últimas linhas do log, ao vivo e coloridas (verde é passo bom, laranja é aviso, vermelho é erro). Quando aparece um erro conhecido, o painel explica com o que fazer: "Pluto não encontrado: confira o cabo USB...", "RTL-SDR não abriu: feche o SDR#...". A faixa do topo mostra a mesma explicação. Sem Pluto, o TX avisa antes de dizer PRONTO, então o RX nunca grava à toa.

**Outras páginas:**
- **Espectro ao vivo:** o sinal chegando e o nível do RTL. Os botões de gravar desligam o espectro sozinhos.
- **Galeria:** todas as figuras do projeto; clique para ampliar.
- **Calibração:** tom no TX, calibrar no RX e **Aplicar no rtl.toml**.
- **Registro:** a saída completa dos scripts, se algo der errado.
- **Parar**, no topo: interrompe o que estiver rodando.
- **Sem rádio (simulação):** nas páginas das provas, o cartão tracejado "Sem rádio: simular" roda o ensaio inteiro num PC só. O TX gera o sinal de verdade, um canal soma ruído no Eb/N0 escolhido e o RX decodifica. Serve para treinar o painel e mostrar ao professor o que cada perfil aguenta (a prova B passa até cerca de 5 dB). Os arquivos ficam com o nome "simulado_" e **não valem como prova**.

**Prints para o relatório final** (com o painel aberto, num terminal na pasta do repositório):
- **Gabriel, durante a transmissão** (com a faixa em NO AR): `.venv\Scripts\python -m ferramentas.capturar_painel --ao-vivo` tira o print do "No ar agora".
- **Heitor, durante a decodificação:** o mesmo comando tira o print do "Recebendo agora".
- **Depois dos ensaios:** `.venv\Scripts\python -m ferramentas.capturar_painel --pasta dados\prova\<pasta do dia>` refaz os prints fixos (o resultado da prova A e o relatório de alcance com as posições do dia).
- Os prints ficam em `docs\figuras\painel\`. Para regerar o PDF: `.venv\Scripts\python -m ferramentas.gerar_relatorio final`.

Se o painel der problema, o jeito manual abaixo continua valendo.

## Jeito manual (terminal)

Todos os comandos rodam no **terminal do VS Code** (menu Terminal → New Terminal), um de cada vez. Copie a linha inteira, cole e aperte Enter. Espere terminar antes de rodar o próximo.

Duas regras valem para tudo:
1. **O Heitor só começa a gravar quando o terminal do Gabriel mostrar `Sinal pronto; no ar em 10 s`.** O Gabriel avisa em voz alta: "pronto!".
2. **O `--prova` e o `--perfil` têm de ser iguais nos dois PCs.** Antes de cada ensaio, confiram a primeira linha:
   - no Gabriel: `Prova A: prova-a...`
   - no Heitor: `Gravando ... com o perfil prova-a`

---

## Antes de sair de casa (uma vez, nos dois PCs)

**Gabriel:**
```powershell
cd C:\Users\User\Documents\IFSC\SISTEMA_COMUNICACAO\Trabalho_SiSCOM\Sistema_comunicacao_projeto_radio_digital
```
```powershell
git pull
```
```powershell
git describe
```
O último comando tem de mostrar `bloco-31` ou um número maior.

**Heitor:**
```powershell
cd C:\siscom\Sistema_comunicacao_projeto_radio_digital
```
```powershell
git fetch --tags; git checkout main; git pull
```
```powershell
git describe
```
O último comando tem de mostrar `bloco-31` ou um número maior.

---

## Na faculdade, antes de começar (nos dois PCs)

**Gabriel:**
1. Ligue o Pluto no USB, com a antena na porta **TX**.
2. Copie o arquivo do professor para a pasta `arquivo_do_professor` do repositório e anote o nome. Nos comandos abaixo ele aparece como `arquivo_do_professor\ARQUIVO_DO_PROFESSOR`; troque pelo nome real (com a extensão, por exemplo `.enc`).
3. Abra o terminal e entre na pasta:
```powershell
cd C:\Users\User\Documents\IFSC\SISTEMA_COMUNICACAO\Trabalho_SiSCOM\Sistema_comunicacao_projeto_radio_digital
```

**Heitor:**
1. Ligue o RTL-SDR no USB (**na mesma porta em que o Zadig foi feito**), com a antena.
2. Não precisa esperar o RTL esquentar: desde o `bloco-32` o receptor acompanha a frequência dele enquanto esquenta. Se der tempo, deixar uns minutos ligado não atrapalha.
3. Abra o terminal e entre na pasta:
```powershell
cd C:\siscom\Sistema_comunicacao_projeto_radio_digital
```

As duas antenas ficam **em pé**.

---

# PARTE 1: TESTE DENTRO DA SALA (prova A, velocidade)

O Gabriel fica na **mesa do professor** e o Heitor no **fundo da sala**.

## Passo 1: teste rápido (cerca de 2 min). Ele descobre qual perfil usar

**Gabriel:**
```powershell
.venv\Scripts\python scripts\prova_tx.py arquivo_do_professor\ARQUIVO_DO_PROFESSOR --prova a --teste
```
Espere cerca de 1 min. Quando aparecer `Sinal pronto; no ar em 10 s`, **grite "pronto!"**.

**Heitor** (só depois do "pronto!"):
```powershell
.venv\Scripts\python scripts\prova_rx.py --prova a --teste
```
Espere terminar, de 1 a 2 min. A última parte mostra:
```
Recomendação pelo sinal medido: C/N0 de XX dB-Hz: use --perfil NOME_DO_PERFIL
```
**Anote o NOME_DO_PERFIL** e fale para o Gabriel. Será um destes três:
- `prova-a-8psk`: o mais rápido, com sinal forte;
- `prova-a`: o do meio;
- `prova-a-fec`: o mais robusto, com sinal fraco.

O que fazer se aparecer:
- **`AVISO: ... amostras saturadas`:** o sinal está forte demais para o ganho do RTL. Repita o passo 1 com `--ganho-db 20` no fim do comando do Heitor.
- **"aproxime ou alinhe as antenas":** deixe as duas antenas em pé e sem nada entre elas, e repita o passo 1.

## Passo 2: o ensaio que vale (cerca de 4 min)

Troque `NOME_DO_PERFIL` pelo perfil anotado no passo 1, **o mesmo nos dois PCs**.

**Gabriel:**
```powershell
.venv\Scripts\python scripts\prova_tx.py arquivo_do_professor\ARQUIVO_DO_PROFESSOR --prova a --perfil NOME_DO_PERFIL --repetir
```
Quando aparecer `Sinal pronto; no ar em 10 s`, **grite "pronto!"**.

**Heitor** (só depois do "pronto!"):
```powershell
.venv\Scripts\python scripts\prova_rx.py --prova a --perfil NOME_DO_PERFIL
```
Se no passo 1 você usou `--ganho-db 20`, coloque também aqui. Espere de 2 a 3 min. O fim mostra:
```
RESULTADO: ... pacotes, goodput ... kbit/s, PER ...%
Prova A: PASSA (PER de até 1% e banda abaixo de 1 MHz)
```
- **Se der `PASSA`:** pronto, esse é o resultado da prova A.
- **Se der `NÃO PASSA`:** repita o passo 2 com o perfil seguinte, mais robusto: de `prova-a-8psk` para `prova-a`, e de `prova-a` para `prova-a-fec`.

**Heitor, entregue ao professor** os dois arquivos que ele pedir, na pasta `dados\prova\<data de hoje>\`:
- `prova_a_<carimbo>.npy` (a gravação);
- `prova_a_<carimbo>_saida.txt` (os pacotes recebidos).

---

# PARTE 2: TESTE NA ÁREA EXTERNA (prova B, alcance)

O Gabriel fica **parado no ponto de partida** com o Pluto. O Heitor vai até cada posição com o RTL. São duas posições: **P1, na metade do caminho**, e **P2, no final**. Em cada posição, faça os passos A, B e C.

## Posição P1 (metade do caminho)

**Passo A: escolher o canal (com o Gabriel parado, sem transmitir)**

**Gabriel:** não roda nada.

**Heitor:**
```powershell
.venv\Scripts\python scripts\escolher_canal.py --perfil prova-b
```
Ele grava 10 s e lista os canais mais limpos.
- **Se o `+375 kHz` estiver na lista dos mais limpos:** siga sem mudar nada.
- **Se não estiver:** anote o primeiro valor da lista (por exemplo `--deslocamento-hz 425000`) e avise o Gabriel. Esse trecho vai no fim do comando **dos dois** nos passos B e C.

**Passo B: transmitir**

**Gabriel:**
```powershell
.venv\Scripts\python scripts\prova_tx.py arquivo_do_professor\ARQUIVO_DO_PROFESSOR --prova b --repetir
```
Quando aparecer `Sinal pronto; no ar em 10 s`, **avise o Heitor** (por telefone ou mensagem, porque ele está longe).

**Passo C: gravar**

**Heitor** (só depois do aviso):
```powershell
.venv\Scripts\python scripts\prova_rx.py --prova b --posicao P1
```
Espere terminar, cerca de 2 min. O fim mostra:
- **`Prova B: PASSA: pode afastar para a próxima posição`:** vá para a P2.
- **`Prova B: NÃO PASSA`:** repita os passos B e C uma vez (pode ter sido interferência).

## Posição P2 (final)

Os mesmos passos da P1, trocando só o nome da posição.

**Passo A, Heitor** (Gabriel parado):
```powershell
.venv\Scripts\python scripts\escolher_canal.py --perfil prova-b
```

**Passo B, Gabriel:**
```powershell
.venv\Scripts\python scripts\prova_tx.py arquivo_do_professor\ARQUIVO_DO_PROFESSOR --prova b --repetir
```
Avise o Heitor no `Sinal pronto`.

**Passo C, Heitor:**
```powershell
.venv\Scripts\python scripts\prova_rx.py --prova b --posicao P2
```
- **Se der `NÃO PASSA`:** repita os passos B e C uma vez. Se falhar de novo, o resultado oficial é a P1.

## No fim: relatório de alcance (só o Heitor)

Pergunte ao professor a distância de cada posição, em metros. Troque `20261210` pela data de hoje e os números pelas distâncias:
```powershell
.venv\Scripts\python scripts\relatorio_alcance.py dados\prova\20261210 --distancias P1=40 P2=80
```
Ele mostra a **maior distância validada** e grava `alcance.md` e `alcance.png` (tabela e gráfico) na mesma pasta.

---

## Se algo der errado

| Mensagem | Quem | O que fazer |
|---|---|---|
| `Open unlocked: -16` | Gabriel | tem outro TX rodando: feche os outros terminais e rode de novo |
| `não foi possível abrir o RTL-SDR` ou `usb_open error -12` | Heitor | RTL desligado ou em outra porta USB: troque para a porta do Zadig |
| `arquivo não encontrado` | Gabriel | o nome do arquivo está errado: confira na pasta `arquivo_do_professor`, com a extensão |
| `amostras saturadas` | Heitor | sinal forte demais: acrescente `--ganho-db 20` no comando do Heitor |
| `0 pacotes` | os dois | confira se o `--prova` e o `--perfil` são iguais nos dois PCs e se o Heitor começou depois do "pronto!" |
| A gravação começou antes do "pronto!" | Heitor | rode o comando do Heitor de novo; o Gabriel transmite de novo também |
