# Guia da defesa: como o enlace funciona e por que cada escolha

Material de estudo para a defesa oral (Gabriel e Heitor). Cada número aqui vem dos relatórios do projeto (`docs/`) e foi medido em simulação ou no ar. A ideia é conseguir explicar **o que o sistema faz, por que foi feito assim, com que contas, e o que deu errado no caminho**.

Os diagramas estão em Mermaid: aparecem desenhados no GitHub e no VS Code (com a extensão "Markdown Preview Mermaid Support").

---

## 1. O projeto em uma frase

Um **enlace de rádio digital de um sentido**: o **ADALM-Pluto** transmite, o **RTL-SDR** recebe, em computadores separados. Pacotes de 128 bytes vão com número de sequência e CRC. Toda a modulação e a demodulação foram **escritas por nós em Python**. Medimos goodput, PER, BER e banda a 99%, comparamos teoria, simulação e medição, e competimos em velocidade (prova A) e alcance (prova B).

**Resultados medidos no ar:**

| O quê | Resultado |
|---|---|
| Prova A, DQPSK, dois PCs | **1 209,6 kbit/s**, PER de 0,68% |
| Prova A, DQPSK, um PC | **1 217,7 kbit/s**, PER de 0,017%, banda de 748 kHz |
| Prova A, 8-PSK coerente | **1 777,6 kbit/s**, PER de 0,064% (+46% sobre a DQPSK) |
| Prova B, dois PCs | **693 de 694 pacotes**, 11,8 kbit/s, PER de 0,14% |
| OOK de referência do professor | 7,3 kbit/s |

**Melhoria sobre a referência:** de 7,3 para 1 217 kbit/s, **167 vezes**, na mesma banda de 1 MHz.

---

## 2. Organograma: como o sistema funciona

### 2.1 Visão geral (do arquivo do professor até o relatório)

```mermaid
flowchart TB
    A[Arquivo do professor<br/>qualquer tipo e tamanho] --> B[prova_tx.py<br/>fatia em payloads<br/>de 128 bytes]
    B --> C[transmitir.py<br/>quadro v3 + FEC opcional<br/>+ modulação + pulso RRC]
    C --> D[ADALM-Pluto<br/>919,5 MHz + deslocamento<br/>2,048 MS/s]
    D -. ar .-> E[RTL-SDR<br/>grava IQ 70 s<br/>gravar_iq.py]
    E --> F[receber.py<br/>acha todos os quadros<br/>demodula, confere CRC]
    F --> G[saída.txt<br/>sequência + payload]
    G --> H[prova_rx.py<br/>remonta o arquivo<br/>relatório + gráficos]
    C --> L[log do TX<br/>o que foi enviado]
    L --> I[avaliar.py<br/>PER e goodput exatos]
    G --> I
```

### 2.2 Cadeia do transmissor (o que acontece com cada pacote)

```mermaid
flowchart TB
    P[payload 128 bytes] --> Q[quadro v3:<br/>preâmbulo 16 + Barker-13 + comprimento 8<br/>+ sequência 24 + payload + CRC-16 + guarda 16]
    Q --> R{FEC?}
    R -- prova B e reserva A --> S[código convolucional<br/>K=7, taxa 1/2]
    R -- não --> T
    S --> T[bits para símbolos<br/>prefixo: 1 bit/símbolo<br/>corpo: 1, 2 ou 3 bits/símbolo]
    T --> U[pulso RRC β=0,25 ou 0,35<br/>3 a 80 amostras por símbolo]
    U --> V[desloca para +425 kHz<br/>prova A ou +375 kHz prova B]
    V --> W[gera os 60 s antes<br/>--pre-gerar]
    W --> X[Pluto: buffers via libiio<br/>TX no máximo, 0 dB]
```

### 2.3 Cadeia do receptor (o coração do projeto)

```mermaid
flowchart TB
    A[captura IQ<br/>2,048 MS/s, 8 bits] --> B[desloca o sinal<br/>para 0 Hz]
    B --> C[decima até 8 amostras<br/>por símbolo + filtro]
    C --> D[correlação com o prefixo<br/>conhecido de 29 bits<br/>numa grade de offsets ±10 kHz]
    D --> E[métrica normalizada de Pearson<br/>acima do limiar 0,5 ou 0,4?]
    E -- sim --> F[cada pico = um quadro<br/>supressão de não-máximos]
    F --> G[estima por quadro:<br/>offset fino, instante, fase]
    G --> H[demodula o corpo<br/>diferencial: DBPSK/DQPSK<br/>coerente com malha: 8-PSK]
    H --> I{FEC?}
    I -- sim --> J[Viterbi decisão suave<br/>em lote]
    I -- não --> K
    J --> K[lê comprimento + sequência<br/>confere CRC-16]
    K -- CRC certo e 128 bytes --> L[pacote aceito]
    K -- CRC errado --> M[descartado]
```

### 2.4 Organização do código

```mermaid
flowchart LR
    subgraph scripts [scripts: o que se roda]
      ptx[prova_tx.py] --> tx[transmitir.py]
      prx[prova_rx.py] --> grv[gravar_iq.py]
      prx --> rcb[receber.py]
      prx --> av[avaliar.py]
      alc[relatorio_alcance.py]
      can[escolher_canal.py]
      cal[calibrar_rtl.py]
    end
    subgraph sdrlink [sdrlink: a biblioteca]
      q[quadro.py<br/>formato + CRC]
      cod[codigo.py<br/>convolucional + Viterbi]
      mod[modem.py<br/>OOK, 2-FSK, DBPSK,<br/>DQPSK, 8-PSK]
      pul[pulsos.py<br/>RRC, gaussiano]
      trx[transmissor.py]
      rx[receptor.py]
      med[medicao.py<br/>banda e Eb/N0]
      met[metricas.py<br/>PER, goodput, BER]
      cfg[config.py + perfis.toml]
      hw[hw/pluto_tx.py<br/>hw/rtl_rx.py]
      pv[prova.py]
    end
    tx --> trx --> mod --> pul
    trx --> q --> cod
    tx --> hw
    grv --> hw
    rcb --> rx --> mod
    rx --> q
    rcb --> med
    av --> met
    prx --> pv
```

| Módulo | Função principal |
|---|---|
| `quadro.py` | monta e interpreta o quadro v3; CRC-16/CCITT |
| `codigo.py` | código convolucional K = 7 (geradores 171 e 133 octal) e Viterbi com decisão suave, em lote |
| `modem.py` | `modular()` e `demodular()` de OOK, BPSK, DBPSK, DQPSK, 8-PSK e 2-FSK |
| `pulsos.py` | `rrc()`, `gaussiano()`, `retangular()` |
| `transmissor.py` | numera os payloads, gera o fluxo de amostras e o log do TX |
| `receptor.py` | `receber()`: acha todos os quadros e devolve os pacotes válidos |
| `medicao.py` | banda a 99% e Eb/N0 estimado na captura |
| `metricas.py` | PER, goodput e BER pela regra do enunciado |
| `hw/pluto_tx.py`, `hw/rtl_rx.py` | conversa com os rádios (libiio e librtlsdr) |
| `config.py` + `configs/perfis.toml` | perfis com nome: os mesmos parâmetros no TX e no RX |
| `prova.py` | dia da prova: fatiar, remontar, critérios, recomendação do perfil |

---

## 3. O quadro (pacote) e por que ele é assim

```
| preâmbulo 16 | sync 13 (Barker) | comprimento 8 | sequência 24 | payload 128×8 | CRC 16 | guarda 16 |
|<------ prefixo de 29 bits conhecidos ------->|<-------- corpo, protegido pelo CRC -------->|
```

Total para 128 bytes: 16 + 13 + 8 + 24 + 1 024 + 16 + 16 = **1 117 bits**.

| Campo | Para quê | Por que esse tamanho |
|---|---|---|
| Preâmbulo `1010...` (16) | dá energia e transições para o receptor se ajustar | padrão clássico |
| Sync Barker-13 | marca o início com precisão: autocorrelação com lóbulos laterais de no máximo 1/13 | o melhor código curto conhecido para isso |
| Comprimento (8) | quantos bytes de payload | até 255 bytes |
| **Sequência (24)** | detectar perdas (PER) e duplicatas; remontar o arquivo na ordem | **com 16 bits ela dava a volta em 60 s**: a DQPSK manda 71 359 pacotes em 60 s, mais que 2^16 = 65 536 (defeito B5). 2^24 = 16,7 milhões |
| CRC-16/CCITT (0x1021) | detectar quadro com erro | CRC-8 deixa passar 1 em 256 quadros ruins; CRC-16 deixa passar 1 em 65 536 |
| Guarda (16) | separa quadros | evita que a cauda de um quadro atrapalhe o próximo |

**O CRC cobre comprimento, sequência e payload.** Na referência do professor só o payload era protegido, então um erro no cabeçalho passava sem ser detectado (achado A3/A9).

**O prefixo vai a 1 bit por símbolo em todas as modulações.** Assim o receptor acha o quadro do mesmo jeito em todas elas, e o prefixo é robusto mesmo quando o corpo usa 2 ou 3 bits por símbolo.

---

## 4. As modulações e as contas da escolha

### 4.1 O que o enunciado pedia e o que fizemos

Obrigatórias: **OOK, 2-FSK e BPSK**. Fizemos também DBPSK, DQPSK e 8-PSK coerente.

**Fórmulas da teoria** (BER em ruído branco, AWGN):

| Modulação | BER teórica | Observação |
|---|---|---|
| BPSK coerente | Q(√(2Eb/N0)) | a melhor binária, mas precisa da fase exata |
| DBPSK | ½·exp(−Eb/N0) | diferencial: não precisa da fase; cerca de 1 dB pior |
| 2-FSK não coerente | ½·exp(−Eb/2N0) | 3 dB pior que a DBPSK |
| OOK | a pior: metade dos símbolos sem energia | sensível ao limiar de decisão |
| DQPSK | fórmula com a função de Marcum | 2 bits por símbolo, diferencial |
| 8-PSK coerente | aproximação por Q() | 3 bits por símbolo, precisa da fase |

**A simulação bateu com a teoria a menos de 0,08 dB** (Etapa 3 e 4), e a DQPSK bateu com a fórmula exata a 0,5%.

### 4.2 Por que DBPSK e não BPSK coerente (Etapa 4)

**O problema:** o Pluto e o RTL têm osciladores diferentes. Depois da calibração ainda sobra um **offset residual de até 1,6 kHz que deriva até 35 Hz/s** (medido no ar em 04/11).

**A conta:** na BPSK coerente, um offset Δf gira a fase 2π·Δf·T a cada símbolo. Ao longo de um quadro inteiro, a fase acumulada passa de 90° com poucos Hz (a 100 kbit/s, a BPSK coerente só aguenta cerca de **7,7 Hz**), e os bits invertem.

**A DBPSK resolve:** a informação está na **diferença** de fase entre dois símbolos seguidos, e o offset muda essa diferença só um pouco (2π·Δf·T). Exemplo na prova A: 1,6 kHz / 682 700 símbolos/s = 0,0023 ciclo = **0,8° por símbolo**, nada.

**O preço:** cerca de 1 dB de sensibilidade em relação à BPSK coerente ideal. Vale a pena, porque a coerente simplesmente não funciona com esse offset.

### 4.3 Prova A: maior goodput em 60 s, banda de 99% até 1 MHz

**Passo 1, a taxa de símbolos.** O RTL grava a 2,048 MS/s. Com 3 amostras por símbolo:

> Rs = 2 048 000 / 3 = **682 667 símbolos/s**

**Passo 2, o pulso.** Com pulso retangular a BPSK espalha o espectro por cerca de 20 vezes a taxa, o que não cabe em 1 MHz. Com **RRC β = 0,25** a banda total é Rs·(1 + β) = 682,7 × 1,25 = 853 kHz. A banda que contém 99% da potência ficou em **748 kHz, medidos no RTL**: **25% de folga** sobre 1 MHz.

**Passo 3, os bits por símbolo:**

| Perfil | Bits por símbolo | Taxa no ar | Goodput (60 s) |
|---|---|---|---|
| DBPSK | 1 | 682,7 kbit/s | 625 kbit/s |
| **DQPSK** (`prova-a`) | 2 | **1 365,3 kbit/s** | **1 217,8 kbit/s** |
| 8-PSK (`prova-a-8psk`) | 3 | 2 048 kbit/s | 1 778 kbit/s |

**Por que o goodput é menor que a taxa no ar:** o goodput conta só os bits úteis do payload. Dos 1 117 bits do quadro, 1 024 são payload (92%). O prefixo de 29 bits vai a 1 bit por símbolo, e há a guarda. Na DQPSK, 1 217,8 / 1 365,3 = **89% de eficiência**.

**Por que a DQPSK e não a 8-PSK como padrão:**
- **A DQPSK é diferencial,** então é imune a fase e offset, como a DBPSK. Custa só cerca de 1,4 a 1,7 dB a mais que a DBPSK, e entrega o dobro.
- **A 8-PSK é coerente** (precisa rastrear a fase), pede **2,8 dB a mais de C/N0** e tolera **100 vezes menos ruído de fase** (10 a 30 Hz, contra 1 kHz da DQPSK). Por isso ela só é usada quando o sinal é forte. O teste rápido do dia mede o sinal e decide.

**Por que 919,5 MHz + 425 kHz:** a faixa autorizada é de 915 a 928 MHz (ISM). O sinal fica de +50 a +800 kHz do centro, longe do **pico de DC do RTL** (no centro da gravação tem um "pico" falso) e dentro da faixa onde o RTL é plano.

### 4.4 Prova B: maior alcance (goodput de 10 kbit/s, PER de até 1%, 500 pacotes)

**A ideia central:** a prova B não premia velocidade, só exige 10 kbit/s. Então **diminuímos a taxa ao mínimo que passa** e gastamos toda a sobra em sensibilidade.

**A conta que manda: C/N0** (potência recebida sobre densidade de ruído):

> C/N0 [dB-Hz] = Eb/N0 [dB] + 10·log10(Rb)

Para a mesma qualidade (mesmo Eb/N0), **dividir a taxa por 10 reduz em 10 dB a potência necessária**. No espaço livre a potência cai com o quadrado da distância: **cada 6 dB a menos dobra o alcance**.

| Configuração | C/N0 necessário (PER 1%) |
|---|---|
| DQPSK 1 365 kbit/s (prova A) | 73,4 dB-Hz |
| DBPSK 682,7 kbit/s | 68,7 dB-Hz |
| DBPSK 12,8 kbit/s sem código | 51,3 dB-Hz |
| **DBPSK 25,6 kbit/s com FEC (`prova-b`)** | **48,2 dB-Hz** |

**Diferença para a prova A:** 73,4 − 48,2 = **25,2 dB**. No espaço livre isso é 10^(25,2/20) = **cerca de 18 vezes a distância**.

**A escolha da taxa (`sps = 80`):** 2 048 000 / 80 = **25,6 kbit/s no ar**. Com o código de taxa 1/2 sobram 12,8 kbit/s de informação, e o goodput fica em **11,84 kbit/s**: **17,2% de folga** sobre os 10 kbit/s, mesmo com PER de 1%. Os 500 pacotes saem em **43 s**, dentro dos 60 s.

**Por que DBPSK e não a 2-FSK** (que também seria robusta): a DBPSK é 3 dB melhor que a 2-FSK não coerente e a 2-FSK ocupa mais banda.

### 4.5 FEC: código convolucional K = 7, taxa 1/2

- **O que faz:** cada bit vira 2 bits no ar. O decodificador de **Viterbi** escolhe a sequência mais provável, usando a "certeza" de cada bit (**decisão suave**).
- **A conta:**
  - a taxa no ar dobra, então a energia por bit no ar cai **3 dB**;
  - o código ganha **cerca de 5,9 dB**;
  - saldo de **2,9 dB a menos** de C/N0 no receptor completo, cerca de 40% a mais de alcance.
- **Geradores 171 e 133 em octal:** é o código padrão da NASA e do Wi-Fi, bem conhecido.
- **Viterbi em lote** (bloco 11): decodifica vários quadros de uma vez com NumPy, **8 vezes mais rápido**.

**Limiar de detecção 0,4 na prova B** (bloco 19): com FEC o prefixo, que não é codificado, fica 3 dB mais fraco que o corpo, e a **detecção vira o gargalo**. Baixar o limiar de 0,5 para 0,4 ganhou **de 0,4 a 1 dB**. Em 30 s só de ruído não houve nenhuma detecção falsa; se houvesse, o CRC rejeitaria.

### 4.6 Reservas da prova A

| Perfil | Goodput | Quando usar |
|---|---|---|
| `prova-a-8psk` | 1 778 kbit/s | sinal forte (C/N0 ≥ 84,1 dB-Hz) |
| `prova-a` (DQPSK) | 1 218 kbit/s | sinal médio (≥ 79,4 dB-Hz) |
| `prova-a-fec` (DQPSK com FEC) | 626 kbit/s | sinal fraco (≥ 71,4 dB-Hz): o mesmo goodput da DBPSK, com 3,3 dB a mais de margem |

O `prova_rx.py --teste` mede o C/N0 em 15 s e **diz qual perfil usar**. O C/N0 não depende da modulação testada, então um teste com a DQPSK já diz se a 8-PSK cabe.

---

## 5. O receptor, passo a passo (o que mais vão perguntar)

1. **Gravação sem perder amostras.** A referência lia o RTL de forma síncrona e **perdia de 2 a 5 mil amostras a cada 128 ms** (12 quadros com CRC errado em 107). Trocamos pela **leitura assíncrona** da librtlsdr, com vários buffers USB em fila: 698 de 698 quadros (Etapa 2, achado A17).
2. **Levar o sinal para 0 Hz e decimar.** Multiplica pela exponencial complexa −425 kHz e reduz a taxa até 8 amostras por símbolo, com filtro.
3. **Achar os quadros: correlação com o prefixo conhecido.**
   - O receptor compara a gravação inteira com os 29 bits conhecidos (preâmbulo + Barker).
   - Faz isso numa **grade de hipóteses de offset** (±10 kHz), porque um offset de frequência "apaga" a correlação.
   - Usa a **métrica normalizada (Pearson)**, de 0 a 1, que não depende da potência do sinal. Medido: quadros reais acima de 0,59 a partir de 8 dB; ruído 99,99% abaixo de 0,43. Daí o limiar de 0,5.
   - **Supressão de não-máximos:** cada pico é um quadro, e picos vizinhos do mesmo quadro são descartados.
4. **Estimar tudo por quadro:** offset fino (comparando a fase entre trechos do prefixo), instante exato (fracionário) e fase. Como cada quadro tem a sua estimativa, **a deriva de 35 Hz/s e o RTL esquentando não atrapalham**.
5. **Demodular:**
   - DBPSK e DQPSK: diferença de fase entre símbolos seguidos;
   - 8-PSK: fase absoluta, com uma **malha de fase guiada pelas decisões**;
   - OOK: limiar estimado pelo próprio preâmbulo;
   - 2-FSK: correlatores de tom.
6. **FEC** (se houver): Viterbi com decisão suave.
7. **CRC e tamanho:** só vira pacote o quadro com CRC certo e payload de 128 bytes. Quadros falsos que passam no CRC por acaso (1 em 65 536) quase sempre têm outro tamanho.
8. **Multiquadro:** a referência lia **um quadro por gravação**; o nosso receptor lê **todos**, cerca de 71 mil em 60 s.

### 5.1 A 8-PSK coerente (perguntas difíceis)

1. **Frequência:** elevar o sinal à **8ª potência** tira a modulação (8 fases × 8 = volta inteira). Sobra um tom em 8·Δf, que a FFT acha.
2. **Fase inicial:** vem do prefixo, que é conhecido.
3. **Malha de fase guiada pelas decisões** (ganho 0,1): a cada símbolo decidido, corrige a fase pelo erro entre o recebido e o decidido. Isso acompanha o ruído de fase dos osciladores.
4. **Mapa de Gray:** fases vizinhas diferem em 1 bit, então um erro de fase pequeno custa 1 bit, não 3.
   - **Defeito B17:** o mapa estava ao contrário e não era Gray. Um teste pegou, e o mapa foi corrigido.

---

## 6. Calibração e imperfeições do hardware

| Imperfeição | Quanto | O que fizemos |
|---|---|---|
| Erro de frequência do RTL | +77 a +88 ppm (cerca de 80 kHz em 920 MHz) | calibração com o tom do Pluto: FFT com resolução de 10 Hz (a referência tinha 500 Hz por bin); correção em `configs/rtl.toml` |
| Offset residual | até 2 kHz, andando enquanto o RTL esquenta | estimativa por quadro; busca de ±10 kHz (bloco 32) |
| Relógio de amostragem diferente | | aguenta ±50 ppm sem perda (bloco 16) |
| Ruído de fase | medido no tom: folga de 16 a 31 vezes na DQPSK | ok para todos os perfis com o RTL bom |
| ADC de 8 bits do RTL | | janela sem perda de −30 a −6 dBFS; alvo de −20 a −12; o programa avisa |
| Pico de DC e imagem IQ do RTL | | sinal deslocado +425 kHz do centro |
| RTL1 defeituoso | oscilador modulado em 1,7 kHz (raias de −8 dBc) | descoberto pelo ruído de fase; trocado pelo RTL2 |
| Interferência ISM em 919,75 MHz | surtos numa grade de 500 kHz | prova B em 919,875 MHz; `escolher_canal.py` |

**Por que ppm:** o erro do cristal é proporcional à frequência. 1 ppm em 920 MHz = 920 Hz.

---

## 7. As métricas e como medimos

| Métrica | Definição | Como o código calcula |
|---|---|---|
| **Goodput** | bits úteis de payload corretos ÷ duração total (60 s). Não conta cabeçalho, CRC, FEC nem duplicatas | `metricas.avaliar()`: compara a saída do RX com o log do TX |
| **PER** | 1 − (pacotes certos ÷ pacotes transmitidos) | idem; sem o log, pelos **buracos na sequência** |
| **BER** | bits errados ÷ bits, com uma sequência conhecida | `metricas.medir_ber()` (`--ber`) |
| **Banda a 99%** | a faixa com 99% da potência (de 0,5% a 99,5%) | DEP de Welch, menos o ruído; marca "não confiável" com SNR abaixo de −5 dB (defeito B8) |
| **Eb/N0 estimado** | potência do sinal ÷ ruído medido antes do primeiro quadro, por bit | `medicao.ebn0_estimado_db()` |
| **C/N0** | Eb/N0 + 10·log10(taxa de bits) | não depende da modulação: compara perfis diferentes |

---

## 8. Problemas que enfrentamos (e como resolvemos)

Os mais importantes, para contar como história:

1. **Na referência do professor** (auditoria das Etapas 1 e 2):
   - um quadro só por gravação;
   - CRC-8 fraco e sem sequência;
   - leitura do RTL que perdia amostras;
   - calibração com resolução de 500 Hz.

   Corrigimos tudo isso antes de começar.
2. **Sequência de 16 bits dando a volta** (B5). Na prova de 60 s simulada, a DQPSK mandou mais de 65 536 pacotes, e 4 839 apareciam como "conteúdo diferente": PER de 6,9%, que seria **desclassificação**. Solução: o quadro v3, com 24 bits.
3. **Banda medida errada com sinal fraco** (B8). Um sinal de 30 kHz aparecia com 266 kHz, e com outras sementes de ruído de 27 a 1 884 kHz. Solução: marcar a medida como "não confiável" abaixo de −5 dB de SNR.
4. **TX mais lento que o tempo real** (bancada, risco R1). O Python não conseguia gerar e enviar ao mesmo tempo: 60 s de sinal levavam 99 s, e a PER foi de 36,6%. Solução: **gerar tudo antes** (`--pre-gerar`), com uma contagem regressiva.
5. **Fim da transmissão cortado.** A libiio ainda tinha 4 buffers na fila quando o programa desligava o Pluto. Solução: esperar a fila esvaziar.
6. **RTL com defeito.** Ele tinha o oscilador modulado em 1,7 kHz, e a 8-PSK perdia 28% dos pacotes. Achamos medindo o ruído de fase e trocamos o RTL.
7. **Interferência de aparelhos ISM** em 919,75 MHz, em surtos. A prova B perdia pacotes. Solução: mudamos a prova B para 919,875 MHz e criamos o `escolher_canal.py`.
8. **RTL frio no ensaio externo.** O offset foi para 2,1 kHz e a busca de 3 kHz perdia quadros. Solução: busca de ±10 kHz.
9. **Antenas longe nos dois PCs.** O sinal chegou 11 dB mais fraco e nada passou. Solução: TX no máximo e o teste rápido que escolhe o perfil.

**Como pegamos os defeitos:** testes automáticos, **testes de mutante** (estragamos o código de propósito para ver se o teste percebe), ensaios que não batiam com a teoria e provas simuladas de ponta a ponta.

---

## 9. Programação: perguntas de código

| Pergunta | Resposta |
|---|---|
| Linguagem e bibliotecas? | Python 3.13; **NumPy** (vetores), **SciPy** (filtros, `resample_poly`, `fftconvolve`, Welch), Matplotlib (gráficos); **pyadi-iio/libiio** para o Pluto; **pyrtlsdr** para o RTL |
| O que fizemos nós e o que é biblioteca? | **Nós:** modulação, demodulação, pulsos, quadro, CRC, código convolucional e Viterbi, sincronismo, estimativa de offset, PER, goodput, BER e banda. **Bibliotecas:** só o acesso aos rádios e as operações básicas de vetor e filtro |
| Por que vetorizar com NumPy? | o Python puro processaria 140 milhões de amostras devagar demais; com NumPy, 60 s de gravação decodificam em 1,5 a 3 min (limite: 10 min) |
| Como os parâmetros ficam iguais no TX e no RX? | **perfis** em `configs/perfis.toml`, lidos por `config.py`; cada registro JSON guarda o perfil completo |
| Como vocês testam? | 318 testes automáticos (pytest), tipos verificados (mypy strict), estilo (ruff), regras NASA de código seguro e testes de mutante. Um "portão" roda tudo antes de cada commit |
| Controle de versão? | git, um ramo por bloco de trabalho, tag anotada por bloco (de `bloco-01` a `bloco-32`); cada resultado guarda a versão do código que o gerou |
| Como o receptor acha o quadro no código? | `receptor.receber()` → `receber_bloco()` → `metrica_de_correlacao()` (prefixo × grade de offsets) → `picos()` → `demodular_quadro()` → `quadro.interpretar()` (CRC) |

---

## 10. Perguntas prováveis do professor, com respostas curtas

**Gerais**
1. **Qual a principal melhoria sobre a referência?** De 7,3 para 1 217 kbit/s (167×) na mesma banda: RRC no lugar do pulso retangular, DQPSK, receptor multiquadro e leitura do RTL sem perda.
2. **Por que não usar a referência do professor como base?** Ela lia um quadro por gravação, perdia amostras, tinha CRC-8 sem sequência e calibração grosseira. Usamos como ponto de partida e medida de comparação.

**Modulação**

3. **Por que DBPSK e não BPSK?** Pelo offset residual de até 1,6 kHz que deriva: a coerente aguenta poucos Hz, e a diferencial aguenta kHz por cerca de 1 dB.
4. **Por que DQPSK na prova A?** O dobro de bits por símbolo, na mesma banda, ainda diferencial. Custa cerca de 1,5 dB e dá 1,93 vez o goodput.
5. **Por que não 16-QAM?** Precisa de fase coerente e de amplitude exata. O ADC de 8 bits do RTL e a não linearidade do Pluto atrapalham, e pede muito mais SNR. A 8-PSK já é o limite prático, com envoltória constante.
6. **E a 2-FSK e a OOK?** Implementadas e medidas, como o enunciado pede.
   - **No ar, no mesmo nível de TX (−38 dB):** a GFSK a 128 kbit/s não perdeu nenhum pacote, a DBPSK a 256 kbit/s perdeu 9% (com o dobro da taxa) e a OOK a 128 kbit/s perdeu 56%.
   - **Na mesma taxa, a OOK é bem pior que a GFSK,** porque metade dos símbolos da OOK não tem energia e o limiar de decisão depende da amplitude.
   - **Por bit, a DBPSK é a melhor das três na teoria** (3 dB melhor que a 2-FSK não coerente).

**Pulso e banda**

7. **Por que RRC?** Ele limita a banda a Rs(1 + β), e RRC no TX com RRC no RX dá cosseno levantado, **sem interferência entre símbolos**.
8. **Por que β = 0,25?** É o compromisso: menor β dá menos banda, mas um pulso mais longo e mais sensível a erro de instante. Com 0,25 a banda medida é de 748 kHz (25% de folga).
9. **O que é a banda a 99%?** A largura que contém 99% da potência (de 0,5% a 99,5% da potência acumulada). Medimos no próprio RTL.

**Prova B e alcance**

10. **Como o FEC ganha alcance se dobra a taxa?** Perde 3 dB por dobrar a taxa no ar, mas o código ganha cerca de 5,9 dB: saldo de 2,9 dB.
11. **Por que 25,6 kbit/s?** É a menor taxa que garante 10 kbit/s de goodput com folga (11,84) e 500 pacotes em 43 s. Menos taxa daria mais alcance, mas não passaria no mínimo.
12. **Quanto mais longe que a prova A?** 25,2 dB a menos de C/N0, cerca de 18 vezes a distância no espaço livre.

**Receptor**

13. **Como acha o começo do quadro?** Correlação com os 29 bits conhecidos do prefixo, numa grade de offsets, com métrica normalizada e limiar.
14. **Por que limiar de 0,5? E 0,4 na prova B?** Medido: quadros reais ficam acima de 0,59, e o ruído 99,99% abaixo de 0,43. Na prova B, com FEC, a detecção é o gargalo, e 0,4 ganha até 1 dB sem detecções falsas.
15. **E se os relógios forem diferentes?** Todos os perfis aguentam ±50 ppm de diferença de relógio de amostragem; depois da calibração sobram cerca de 2 ppm.
16. **E o ruído de fase?** Medido num tom real: não afeta a DQPSK (folga de 16 a 31 vezes). A 8-PSK é mais sensível, e por isso tem a malha de fase.

**Métricas**

17. **Como calculam a PER sem o log do TX?** Pelos buracos na sequência: se chegou a 5, 6, 8, faltou a 7.
18. **O que é o Eb/N0 medido?** A potência do sinal sobre o N0 medido num trecho só de ruído antes do primeiro quadro, por bit. No ar ele deu cerca de 3 a 4 dB otimista em relação à teoria; nossa hipótese é que o ruído do próprio TX não entra na conta.
19. **Por que o goodput é menor que a taxa?** O goodput conta só o payload: cabeçalho, CRC, preâmbulo e guarda ficam de fora. Na DQPSK, 89% de eficiência.

**Processo e falhas**

20. **Qual foi o pior problema?** A sequência de 16 bits dando a volta (seria desclassificação) e, no hardware, o TX mais lento que o tempo real. Os dois foram achados por ensaios de ponta a ponta.
21. **Como garantem que o código está certo?** Teoria × simulação a 0,08 dB, 318 testes, testes de mutante e provas simuladas e no ar com o arquivo remontado byte a byte.

---

## 11. Contas para ter na ponta da língua

| Conta | Valor |
|---|---|
| Taxa de símbolos da prova A | 2 048 000 / 3 = 682 667 símbolos/s |
| Taxa no ar da DQPSK | 682 667 × 2 = 1 365 333 bit/s |
| Banda do RRC | Rs(1 + β) = 682,7 × 1,25 = 853 kHz (99%: 748 kHz medidos) |
| Bits do quadro (128 bytes) | 16 + 13 + 8 + 24 + 1 024 + 16 + 16 = 1 117 |
| Pacotes da DQPSK em 60 s | 71 359 (maior que 2^16 = 65 536: daí a sequência de 24 bits) |
| Goodput da DQPSK | 71 359 × 1 024 bits / 60 s = 1 217,8 kbit/s |
| Taxa da prova B | 2 048 000 / 80 = 25,6 kbit/s no ar; 12,8 de informação |
| C/N0 | Eb/N0 + 10·log10(Rb) |
| Ganho da prova B sobre a A | 73,4 − 48,2 = 25,2 dB → 10^(25,2/20) ≈ 18 vezes a distância |
| Espaço livre | 6 dB a menos = o dobro da distância |
| Offset por símbolo na prova A | 1,6 kHz / 682,7 k = 0,0023 ciclo = 0,8° |
| 1 ppm em 920 MHz | 920 Hz |
| FEC | −3 dB (taxa dobra) + 5,9 dB (código) = 2,9 dB de ganho |

---

## 12. Onde está o detalhe de cada assunto

| Assunto | Documento |
|---|---|
| Quadro e CRC | `docs/etapa3_quadro.md` |
| Modulações e pulsos | `docs/etapa3_modulacoes.md` |
| Receptor | `docs/etapa3_receptor.md` |
| Canal, offset e a escolha da DBPSK | `docs/etapa4_canal.md` |
| Prova A, DQPSK, 8-PSK | `docs/etapa6_prova_a.md`, `docs/etapa6_dqpsk.md`, `docs/etapa6_8psk.md` |
| Prova B, FEC, limiar | `docs/etapa6_prova_b.md`, `docs/etapa6_fec.md`, `docs/etapa6_limiar.md` |
| Medições no ar e defeitos | `docs/bancada_20261125.md` |
| Tudo resumido | `docs/relatorio_final.md` |
