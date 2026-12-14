# Relatório final: enlace digital ADALM-Pluto → RTL-SDR

SCM22108, Sistemas de Comunicação (IFSC). Equipe: Gabriel de Oliveira Peres (201920800001) e Heitor Sampaio Mendes (202310207570).

## 1. Resumo: o que construímos e o que alcançamos

Construímos um **enlace de rádio digital de um sentido**: o ADALM-Pluto transmite e o RTL-SDR recebe, em computadores separados, na faixa ISM de 915 a 928 MHz. Escrevemos em Python toda a cadeia de comunicação: quadro com sequência e CRC, código corretor de erros, modulação, pulso, sincronismo, demodulação e as métricas. Das bibliotecas, usamos só o acesso aos rádios e as operações básicas de vetor e filtro. Para o dia da prova, fizemos um **painel gráfico** em que cada PC faz o seu papel (TX ou RX) em botões, com os gráficos, o diagnóstico e os resultados na tela.

| O quê | Resultado medido no ar |
|---|---|
| **Dia da prova (10/12), prova A**, 8-PSK, dois PCs | **1 769,6 kbit/s**, PER de 0,52%, banda a 99% de 728 kHz, arquivo do professor recuperado **idêntico** |
| **Dia da prova (10/12), prova B**, DBPSK com FEC, P3 | **694 de 694 pacotes**, PER de 0, 11,8 kbit/s, arquivo **idêntico** |
| Prova B na área externa (03/12), 142 m medidos com trena | **691 de 694 pacotes**, PER de 0,43%, 11,8 kbit/s |
| Prova A (velocidade), DQPSK, dois PCs | **1 209,6 kbit/s**, PER de 0,68%, banda a 99% de 758 kHz |
| Prova A, DQPSK, um PC | **1 217,7 kbit/s**, PER de 0,017%, banda de 748 kHz |
| Prova A, 8-PSK coerente | **1 777,6 kbit/s**, PER de 0,064%, banda de 747 kHz |
| Prova B (alcance), DBPSK com FEC, dois PCs | **693 de 694 pacotes**, 11,8 kbit/s, PER de 0,14% |
| OOK de referência do professor | 7,3 kbit/s |

Na mesma banda de 1 MHz, saímos de **7,3 kbit/s** (a referência) para **1 777,6 kbit/s**: 240 vezes mais. Na prova B, o perfil escolhido precisa de **25 dB a menos de sinal** que o da prova A, o que dá cerca de 18 vezes a distância no espaço livre.

**Como trabalhamos.** O projeto foi feito em **blocos**, cada um num ramo do git, com tag anotada (de `bloco-00` a `bloco-52`). Nenhum commit entrou sem passar pelo **portão de qualidade**: formatação, lint, tipagem estrita, regras de código seguro da NASA e 392 testes automáticos. Cada decisão importante ganhou um **teste de mutante**: estragamos o código de propósito e conferimos que um teste percebe. Cada resultado guarda a versão do código que o gerou. Usamos IA (Claude) como ferramenta de desenvolvimento, bloco a bloco; o registro de como pedimos, o que saiu e como verificamos está no Anexo A.

## 2. Como o sistema funciona

### 2.1 Visão geral

```mermaid
flowchart TB
    A[Arquivo do professor<br/>qualquer tipo e tamanho] --> B[prova_tx.py<br/>fatia em payloads de 128 bytes]
    B --> C[transmitir.py<br/>quadro v3 + FEC opcional<br/>+ modulação + pulso RRC]
    C --> D[ADALM-Pluto<br/>919,5 MHz + deslocamento, 2,048 MS/s<br/>potência máxima]
    D -. ar .-> E[RTL-SDR<br/>grava 70 s de IQ sem perder amostras]
    E --> F[receber.py<br/>acha todos os quadros,<br/>demodula e confere o CRC]
    F --> G[prova_rx.py<br/>remonta o arquivo, PER, goodput,<br/>relatório e diagnóstico]
    C --> L[log do TX] --> I[avaliar.py<br/>PER e goodput exatos]
    F --> I
    P[painel.py<br/>interface de TX e RX] -.-> B
    P -.-> G
```

O TX numera cada pacote, monta o quadro, codifica (só nos perfis com FEC), mapeia os bits em símbolos, passa pelo pulso RRC e desloca o sinal para longe do centro, porque o RTL tem um pico de DC no centro da gravação. O sinal dos 60 s é gerado **antes** de ir ao ar e o Pluto só recebe blocos prontos. O RX grava a janela inteira e depois decodifica.

### 2.2 O quadro (pacote)

```
| preâmbulo 16 | sync 13 (Barker) | comprimento 8 | sequência 24 | payload 128×8 | CRC 16 | guarda 16 |
|<--------- prefixo de 29 bits conhecidos -------->|<--------- corpo, protegido pelo CRC --------->|
```

São 16 + 13 + 8 + 24 + 1 024 + 16 + 16 = **1 117 bits** para 128 bytes de carga, com 92% de eficiência.

| Campo | Por que é assim |
|---|---|
| Preâmbulo e Barker-13 | o receptor acha o início do quadro por correlação com estes 29 bits conhecidos; o Barker tem lóbulos laterais de no máximo 1/13 |
| Sequência de 24 bits | mede perdas (PER) e remonta o arquivo na ordem. Com 16 bits ela dava a volta: a DQPSK manda 71 359 pacotes em 60 s, mais que 2^16 = 65 536 |
| CRC-16/CCITT | cobre comprimento, sequência e payload. O CRC-8 da referência deixa passar 1 em 256 quadros ruins; o CRC-16, 1 em 65 536 |

O prefixo vai sempre a 1 bit por símbolo, em todas as modulações: o receptor acha o quadro do mesmo jeito e o prefixo é robusto mesmo quando o corpo leva 2 ou 3 bits por símbolo.

### 2.3 O receptor, passo a passo

1. **Gravação sem perda.** A leitura síncrona da referência perdia de 2 a 5 mil amostras a cada 128 ms. Trocamos pela leitura assíncrona da librtlsdr, com vários buffers em fila: 698 de 698 quadros da OOK de referência.
2. **Sinal para 0 Hz e decimação** até 8 amostras por símbolo.
3. **Detecção:** correlação com o prefixo conhecido numa grade de hipóteses de offset (±10 kHz), com a métrica normalizada de Pearson (de 0 a 1, não depende da potência). Limiar de 0,5 (0,4 na prova B). Cada pico é um quadro.
4. **Estimativas por quadro:** offset fino, instante fracionário e fase. Como cada quadro tem as suas, a deriva do oscilador do RTL não atrapalha.
5. **Demodulação:** diferencial na DBPSK e na DQPSK; coerente com malha de fase guiada pelas decisões na 8-PSK; Viterbi com decisão suave quando há FEC.
6. **CRC e tamanho:** só vira pacote o quadro com CRC certo e 128 bytes. Diferente da referência, que lia **um** quadro por gravação, o nosso receptor lê **todos** (71 mil em 60 s).

## 3. As escolhas e as contas

### 3.1 Por que modulação diferencial

O Pluto e o RTL têm osciladores diferentes. Mesmo depois da calibração (+88 ppm no RTL), sobra um **offset de até 2 kHz que anda** enquanto o RTL esquenta. Na BPSK coerente, um offset Δf gira a fase 2π·Δf·T a cada símbolo e, ao longo de um quadro, a fase acumulada passa de 90° com poucos hertz (a 100 kbit/s, ela aguenta cerca de 7,7 Hz). Na modulação diferencial a informação está na **diferença de fase entre dois símbolos seguidos**, que o offset quase não muda: na prova A, 1,6 kHz / 682 667 símbolos/s = 0,0023 ciclo = **0,8° por símbolo**. O preço é cerca de 1 dB de sensibilidade, e vale a pena, porque a coerente simplesmente não funciona com esse offset.

As três modulações obrigatórias (OOK, 2-FSK e BPSK) foram implementadas e comparadas com a teoria. Na simulação, a BER ficou **a menos de 0,08 dB das fórmulas** (Figura 1), e a DQPSK bateu com a fórmula exata (Marcum) a 0,5%.

![BER × Eb/N0 em AWGN: simulação contra teoria](figuras/etapa4_ber_awgn.png)
*Figura 1: BER simulada (pontos) e teórica (linhas) em ruído branco.*

### 3.2 Prova A: maior goodput com banda de até 1 MHz

| Passo | Conta | Resultado |
|---|---|---|
| Taxa de símbolos | 2 048 000 amostras/s ÷ 3 amostras por símbolo | **682 667 símbolos/s** |
| Banda | pulso RRC β = 0,25: Rs·(1 + β) = 682,7 × 1,25 | 853 kHz no total; **748 kHz a 99%**, medidos no RTL (25% de folga) |
| DQPSK (2 bits/símbolo) | 682 667 × 2 | **1 365,3 kbit/s no ar** |
| Goodput em 60 s | 71 359 pacotes × 1 024 bits ÷ 60 s | **1 217,8 kbit/s** (89% da taxa no ar) |
| 8-PSK (3 bits/símbolo) | 682 667 × 3 | 2 048 kbit/s no ar, **1 778 kbit/s** de goodput |

O pulso retangular da referência espalha a BPSK por cerca de 20 vezes a taxa e não cabe em 1 MHz; o RRC no TX com o RRC no RX formam o cosseno levantado, sem interferência entre símbolos. A taxa de 3 amostras por símbolo foi a maior que coube na banda com folga (Figura 2).

![Banda e goodput por taxa](figuras/etapa6_prova_a.png)
*Figura 2: banda a 99% e goodput de cada taxa possível com o RTL a 2,048 MS/s. A linha de 1 MHz é o limite da prova A.*

**DQPSK como padrão e 8-PSK quando o sinal é forte.** A DQPSK é diferencial como a DBPSK, custa só 1,4 a 1,7 dB a mais e entrega o dobro. A 8-PSK é coerente, pede **2,8 dB a mais de C/N0** e tolera 100 vezes menos ruído de fase. Por isso o painel mede o sinal num **teste rápido de 15 s** e escolhe o perfil:

| Perfil | Goodput | Usar quando o C/N0 medido for |
|---|---|---|
| `prova-a-8psk` (8-PSK) | 1 778 kbit/s | ≥ 84,1 dB-Hz |
| `prova-a` (DQPSK) | 1 218 kbit/s | ≥ 79,4 dB-Hz |
| `prova-a-fec` (DQPSK com FEC) | 626 kbit/s | ≥ 71,4 dB-Hz |

O C/N0 = Eb/N0 + 10·log10(Rb) não depende da modulação testada, então um teste com a DQPSK já diz se a 8-PSK cabe. Os limiares vieram das medições no ar de 25 e 26/11.

### 3.3 Prova B: maior alcance com 10 kbit/s

A prova B não premia velocidade, só exige 10 kbit/s de goodput, PER de até 1% e 500 pacotes. Então **baixamos a taxa ao mínimo que passa e gastamos toda a sobra em sensibilidade.** A conta que manda é a do C/N0: para o mesmo Eb/N0, dividir a taxa por 10 reduz em 10 dB o sinal necessário, e no espaço livre **cada 6 dB a menos dobram a distância**.

| Configuração | C/N0 necessário (PER 1%) |
|---|---|
| DQPSK 1 365 kbit/s (prova A) | 73,4 dB-Hz |
| DBPSK 12,8 kbit/s sem código | 51,3 dB-Hz |
| **DBPSK 25,6 kbit/s com FEC (`prova-b`)** | **48,2 dB-Hz** |

- **Taxa:** 2 048 000 / 80 amostras por símbolo = **25,6 kbit/s no ar**. Com o código de taxa 1/2 sobram 12,8 kbit/s de informação e o goodput fica em **11,84 kbit/s**: 17% de folga sobre os 10 kbit/s. Os 500 pacotes saem em 43 s, dentro dos 60 s.
- **FEC:** código convolucional K = 7, taxa 1/2 (geradores 171 e 133 em octal, o padrão da NASA e do Wi-Fi), com Viterbi de decisão suave. A taxa no ar dobra (−3 dB), mas o código ganha cerca de 5,9 dB: **saldo de 2,9 dB**, cerca de 40% a mais de alcance (Figura 3).
- **Limiar de detecção de 0,4:** com FEC o prefixo, que não é codificado, fica 3 dB mais fraco que o corpo e a detecção vira o gargalo. Baixar o limiar de 0,5 para 0,4 ganhou de 0,4 a 1 dB, sem nenhuma detecção falsa em 30 s só de ruído.
- **Ganho sobre a prova A:** 73,4 − 48,2 = **25,2 dB**, ou 10^(25,2/20) ≈ **18 vezes a distância** no espaço livre.

![PER com e sem FEC](figuras/etapa6_fec.png)
*Figura 3: PER × Eb/N0 da prova B com e sem o código convolucional, no receptor completo.*

## 4. O código: o que faz cada parte

O projeto separa a **biblioteca** (`sdrlink/`, a teoria em código, testada sem hardware) dos **scripts** (`scripts/`, o que se roda) e das **ferramentas** de processo (`ferramentas/`). Os parâmetros de cada modo ficam em **perfis com nome** (`configs/perfis.toml`), os mesmos no TX e no RX.

| Biblioteca (`sdrlink/`) | Função |
|---|---|
| `quadro.py` | monta e interpreta o quadro v3; CRC-16 |
| `codigo.py` | código convolucional e Viterbi em lote (8 vezes mais rápido que quadro a quadro) |
| `modem.py`, `pulsos.py` | modular e demodular OOK, 2-FSK, DBPSK, DQPSK e 8-PSK; pulsos RRC e gaussiano |
| `transmissor.py`, `receptor.py` | fluxo do TX com o log; receptor multiquadro |
| `medicao.py`, `metricas.py` | banda a 99% e Eb/N0 da captura; PER, goodput e BER pela regra do enunciado |
| `hw/pluto_tx.py`, `hw/rtl_rx.py` | conversa com os rádios (libiio e librtlsdr) |
| `prova.py` | o dia da prova: fatiar o arquivo, remontar, critérios, recomendação do perfil, recuperação do arquivo |
| `diagnostico.py` | por que um ensaio não passou (seção 8.2) |
| `distancia.py` | distância estimada pela queda do sinal (seção 7.3) |
| `painel.py` | a lógica do painel, separada da tela para ser testada |

| Scripts (`scripts/`) | Função |
|---|---|
| `prova_tx.py` / `transmitir.py` | transmite o arquivo do professor pelo perfil escolhido |
| `prova_rx.py` / `gravar_iq.py` / `receber.py` | grava, decodifica, remonta o arquivo e faz o relatório |
| `avaliar.py` | PER e goodput exatos, com o log do TX |
| `relatorio_alcance.py`, `escolher_canal.py` | alcance por posição; canal mais limpo da faixa |
| `calibrar_rtl.py`, `transmitir_tom.py` | calibração do erro de frequência do RTL |
| `ensaio_simulado.py` | o ensaio inteiro sem rádio, com um canal de ruído |
| `painel.py` + `painel_web/` | o painel gráfico (seção 8) |

**Bibliotecas externas:** NumPy (vetores), SciPy (filtros e FFT), Matplotlib (gráficos), pyadi-iio (Pluto) e pyrtlsdr (RTL). Com NumPy, 60 s de gravação (140 milhões de amostras) decodificam em 1,5 a 3 min.

## 5. Como testamos

O que garante que o código faz o que a teoria diz, em quatro camadas:

1. **Testes automáticos** (pytest, mais de 380): cada módulo com casos conhecidos, por exemplo um quadro montado e lido de volta, o CRC detectando um bit trocado, o mapa de Gray da 8-PSK e o receptor achando todos os quadros com offset, atraso e emendas.
2. **Testes de mutante:** em cada decisão importante, trocamos o código por uma versão errada (um sinal invertido, um limite mudado) e conferimos que algum teste falha. O mutante que sobrevive mostra um teste fraco, e o teste é reforçado.
3. **Teoria × simulação:** BER de cada modulação contra a fórmula (Figura 1) e um canal com os defeitos medidos do enlace real: offset de −1,4 kHz que anda, atraso fracionário, pico de DC e imagem IQ.
4. **Ensaios no ar:** bancada em 04/11 (calibração e OOK de referência), 25/11 (as três modulações da Etapa 5 e as duas provas) e 26/11 (dois computadores e corredor externo).

A Etapa 5 mediu no ar BER, PER, goodput e banda da DBPSK, da GFSK e da OOK, variando a atenuação do TX (Figura 4). **A ordem das modulações é a da teoria:** no mesmo nível de TX (−38 dB), a GFSK a 128 kbit/s não perdeu pacote, a DBPSK com o dobro da taxa perdeu 9% e a OOK perdeu 56%. No ar, os pontos mais confiáveis ficaram de 3 a 4 dB acima da curva teórica. Nossa hipótese é que o Eb/N0 estimado está otimista, porque o ruído é medido antes de o TX ligar.

![BER e PER × Eb/N0 medidos no ar](figuras/etapa5_bancada_20261125.png)
*Figura 4: Etapa 5 medida no ar em 25/11 (DBPSK a 256 kbit/s, GFSK e OOK a 128 kbit/s).*

## 6. Resultados de velocidade (prova A)

| Ensaio (25 e 26/11) | TX | Certos / transmitidos | PER | Goodput | Banda a 99% |
|---|---|---|---|---|---|
| Laboratório, sinal gerado durante a transmissão | −30 dB | 45 230 / 71 359 | 36,6% | 771,9 kbit/s | 754 kHz |
| Laboratório, sinal gerado antes | −30 dB | 70 939 / 71 359 | 0,59% | 1 210,7 kbit/s | 750 kHz |
| Laboratório, com a espera da fila do Pluto | −30 dB | 71 347 / 71 359 | **0,017%** | **1 217,7 kbit/s** | 748 kHz |
| 8-PSK, sinal forte | −20 dB | 104 157 / 104 224 | **0,064%** | **1 777,6 kbit/s** | 747 kHz |
| 8-PSK, 5 dB mais fraco | −25 dB | 99 020 / 104 224 | 5,0% | 1 689,9 kbit/s | 744 kHz |
| Dois PCs, DQPSK, antenas a cerca de 1 m | −10 dB | 70 873 (pela sequência) | 0,68% | **1 209,6 kbit/s** | 758 kHz |

**O que os números mostram:**
- **O enlace chegou ao teto do perfil.** O goodput da DQPSK no ar (1 217,7 kbit/s) é o da simulação (1 217,8), e a banda medida (748 kHz) bate com a simulada (748,6 kHz). A 8-PSK também chegou ao teto: 46% acima da DQPSK, na mesma banda.
- **As três primeiras linhas são a história de dois defeitos.** O Python não gerava o sinal em tempo real (60 s de sinal levavam 99 s) e o fim da transmissão era cortado. Corrigidos, a PER caiu de 36,6% para 0,017%.
- **A 8-PSK precisa de sinal forte:** 5 dB a menos levaram a PER a 5% e a prova não passaria. É por isso que o teste rápido escolhe o perfil.

A Figura 5 é o resultado da 8-PSK no painel, com o veredito, o diagnóstico, as métricas, o espectro (a banda entre as linhas laranjas) e os pacotes por segundo, constantes nos 60 s.

![Resultado da 8-PSK no painel](figuras/painel/painel_resultado_a.png)
*Figura 5: a 8-PSK no ar (25/11), aberta no painel: PASSA com 1 777,6 kbit/s e PER de 0,064%.*

### 6.1 Dois PCs na sala (03/12) e o dia da prova (10/12)

| Ensaio | Perfil | Certos / transmitidos | PER | Goodput | Banda a 99% |
|---|---|---|---|---|---|
| 03/12, sala, dois PCs | 8-PSK | 104 100 (pela sequência) | 0,12% | **1 776,6 kbit/s** | 748 kHz |
| 03/12, o mesmo | DQPSK | 71 356 (pela sequência) | 0,004% | 1 217,8 kbit/s | 735 kHz |
| 03/12, o mesmo | DQPSK com FEC | 36 703 (pela sequência) | 0 | 626,4 kbit/s | 736 kHz |
| **10/12, prova** | **8-PSK** | **103 686 / 104 224** | **0,52%** | **1 769,6 kbit/s** | **728 kHz** |

Na prova, o TX transmitiu o arquivo do professor (`sdr_file.enc`, 28 432 bytes, 223 pedaços de 128 bytes) em voltas durante os 60 s: 104 224 pacotes. A PER e o goodput da linha de 10/12 são a conta exata, com o log do TX contra a saída do RX (`avaliar.py`): **nenhum pacote com conteúdo errado, nenhum espúrio, nenhum duplicado**. Os 538 pacotes que faltaram incluem os 55 primeiros, que saíram antes de o RX começar a gravar. Com os pacotes que chegaram, o RX refez o arquivo do professor **idêntico ao original, byte a byte** (o mesmo SHA-256, `4fc55cb1…6985d7`).

O sinal chegou mais fraco que em 03/12 (C/N0 de 81,1 dB-Hz, 7 dB abaixo): o diagnóstico do painel avisou que a 8-PSK estava 3 dB abaixo da folga recomendada e sugeriu a DQPSK. Mesmo assim a 8-PSK passou, com PER de 0,52% contra o limite de 1%.

![Prova A no dia da prova](figuras/painel/prova_10dez_resultado_a.png)
*Figura 6: a prova A no dia da prova (10/12), aberta no painel do RX: PASSA com 103 686 pacotes e 1 769,6 kbit/s na 8-PSK, com as verificações do diagnóstico. A PER do painel (0,464%) é a estimada pelos buracos de sequência a partir do primeiro pacote gravado; a conta exata com o log do TX dá 0,52%.*

## 7. Resultados de alcance (prova B)

### 7.1 No ar

| Ensaio | TX | Certos / transmitidos | PER |
|---|---|---|---|
| Laboratório, 60 s | −30 dB | 694 / 694 | 0 |
| Casa, 60 s, canal de 919,875 MHz | −40, −50 e −53 dB | 694 / 694 em cada | 0 |
| Casa, o mesmo | −57 dB | 519 / 694 | 25,2% |
| Dois PCs, antenas a cerca de 1 m | −40 dB | 693 / 694 | 0,14% |
| Corredor externo (26/11), P2, RTL recém-ligado | 0 dB | 660 / 694 | 4,9% |
| **Área externa (03/12), P2 a 142 m (trena)** | 0 dB | **691 / 694** (pela sequência) | **0,43%** |

Os ensaios em casa simulam a distância pela atenuação do Pluto, com as antenas a cerca de 1 m: o enlace **não perdeu nenhum pacote até −53 dB** e perdeu 25% a −57 dB. Na prova o TX vai a 0 dB, então sobram cerca de 53 dB de margem sobre o enlace de 1 m. No espaço livre isso daria centenas de metros (10^(53/20) ≈ 450 vezes 1 m); é um limite otimista, porque perto do chão e com obstáculos o sinal cai mais rápido que no espaço livre.

![Prova B no ar](figuras/relatorio/prova_b_ar_25nov.png)
*Figura 7: prova B no ar (25/11, casa, TX a −40 dB): o sinal estreito em +375 kHz, com banda a 99% de 22,9 kHz, e de 11 a 12 pacotes por segundo nos 60 s.*

### 7.2 Dois problemas que só o ar mostrou

- **Interferência de aparelhos ISM** em surtos, numa grade de 500 kHz (919,25 e 919,75 MHz), no laboratório e em casa: a prova B perdia pacotes em rajadas. Movemos a prova B para **919,875 MHz** e criamos o `escolher_canal.py`, que mede os candidatos com o TX desligado.
- **RTL frio no corredor:** o offset foi a 2 080 Hz (cerca de 180 Hz com o RTL quente), e a busca de ±3 kHz perdia os quadros enquanto ele esquentava (P2 com 4,9% de PER **com sinal de sobra**, Eb/N0 de 23,8 dB). Ampliamos a busca para **±10 kHz**. Com gravações reais e um offset somado em rampa de 1 a 9 kHz, a busca de 3 kHz recebeu 61 de 205 quadros e a de 10 kHz recebeu **205 de 205**, sem nenhuma detecção falsa só com ruído.

### 7.3 O dia da prova (10/12)

| Posição | Certos / transmitidos | PER | Goodput | Arquivo do professor | O que o diagnóstico apontou |
|---|---|---|---|---|---|
| P2 (11:06) | 687 / 694 | 1,01% | 11,7 kbit/s | idêntico | sinal bom (Eb/N0 de 12,5 dB); faltaram 7 pacotes, 0,01% acima do limite |
| P2 (11:22) | 555 / 694 | 20,0% | 9,5 kbit/s | idêntico | o RX começou a gravar depois do TX e perdeu o começo |
| **P3** | **694 / 694** | **0** | **11,8 kbit/s** | **idêntico** | tudo dentro do esperado, C/N0 de 75,8 dB-Hz |
| P4 | 51 / 694 | 92,7% | 0,9 kbit/s | 22% | interferência forte em −202 kHz e o nosso sinal 13,4 dB abaixo do da P3 |
| P5 | 221 / 694 | 68,2% | 3,8 kbit/s | 70% | sinal perto do ruído, caindo entre 10 e 17 s: limite do alcance |

A PER e o goodput são a conta exata com o log do TX. Em nenhum ensaio passou um pacote com conteúdo errado: o CRC rejeitou todos os quadros corrompidos. Mesmo nas posições que não passaram, os pedaços que chegaram estão certos, e o arquivo se completa juntando as voltas, porque o TX repete o arquivo durante os 60 s. **As distâncias de P2 a P5 não foram anotadas no dia**, por isso esta tabela não tem metros; a distância medida com trena é a de 03/12 (142 m), na Figura 9.

![Prova B no dia da prova](figuras/painel/prova_10dez_resultado_b.png)
*Figura 8: a prova B no dia da prova (10/12), posição P3, aberta no painel do RX: PASSA com 694 de 694 pacotes, 11,8 kbit/s e PER de 0, sem nenhum alerta no diagnóstico.*

### 7.4 Distância sem trena

Na área externa não sabemos a distância exata de cada ponto. O rádio não mede metros, mas o sinal cai com a distância (Friis): **cada 6 dB a menos de C/N0 é o dobro da distância**. Basta informar a distância de uma posição (medida com trena, por passos ou pelo mapa); as outras ganham **d = d_ref × 10^((C/N0_ref − C/N0) / 20)**, com a faixa provável (expoente de 2 a 3 e ±3 dB de variação do sinal). Numa simulação com a P1 a 10 m, a P2 com 6 dB a menos deu **≈ 20 m (13 a 28 m)**. No ar, usando a sala a 1 m como régua, a P2 de 03/12 foi estimada em cerca de 34 m, contra 142 m na trena: perto das antenas o sinal varia muito com reflexões e com a posição, então a régua boa é uma posição longe. A medida sempre vale mais que a estimada; a estimada serve para saber até onde o enlace foi quando ninguém mediu. O alcance máximo é o da última posição que passou.

![Relatório de alcance no painel](figuras/painel/ensaio_03dez_alcance.png)
*Figura 9: relatório de alcance do painel com a área externa de 03/12: a P2, a 142 m medidos com trena, passou com 11,8 kbit/s e PER de 0,43% (acima do mínimo de 10 kbit/s e abaixo da PER máxima de 1%).*

## 8. O painel da prova

### 8.1 Por que um painel

No ensaio de 25 e 26/11, os erros vieram do jeito de rodar, não do enlace: gravar fora da janela do TX, perfil diferente nos dois PCs, uma gravação de 0 pacotes misturada às boas, o endereço do Pluto errado. A ideia do Heitor foi tirar o terminal da prova: o painel (`painel.bat`) abre no navegador, sem internet, e roda por baixo os mesmos scripts. Cada PC escolhe o seu papel (TX ou RX) e só vê os botões do seu lado.

![Início do painel](figuras/painel/painel_inicio.png)
*Figura 10: o início do painel, com a escolha do papel do PC e as regras da prova.*

![Arquivo do professor](figuras/painel/painel_arquivo.png)
*Figura 11: o arquivo do professor. Ele é arrastado para a página e fica numa pasta do projeto; o painel mostra o tamanho, os pacotes, como o TX lê o arquivo e quanto tempo ele leva no ar em cada perfil.*

![Prova A no lado do TX](figuras/painel/painel_prova_a_tx.png)
*Figura 12: a prova A no lado do TX: perfil recomendado pelo teste rápido, potência sempre máxima e o melhor resultado da sala.*

![RX recebendo](figuras/painel/painel_rx_recebendo.png)
*Figura 13: o RX decodificando: pacotes certos, goodput até agora e a velocidade em cada trecho de 2 s, subindo enquanto ele decodifica (ensaio simulado).*

![TX no ar](figuras/painel/painel_tx_no_ar.png) *Figura 14: o TX no ar, com o pedaço do arquivo que está saindo, o pacote, a volta do arquivo e a taxa.*

### 8.2 Diagnóstico: por que não passou

Cada resultado traz um **diagnóstico** com dez verificações sobre o que o RX mediu: sinal presente, sinal no lugar certo da faixa, gravação que pegou a transmissão inteira, critério da prova, saturação, correção do RTL, offset, força do sinal para o perfil, ritmo ao longo do tempo e quadros corrompidos. O painel também compara cada ensaio com o último que passou no mesmo perfil. Os limites vieram dos 40 ensaios no ar. Aplicado aos ensaios reais, ele aponta a causa certa: para a 8-PSK a −25 dB, "sinal fraco para este perfil, 4 dB abaixo; troque para DQPSK"; para a posição a −57 dB, "sinal perto do ruído, 25% dos pacotes perdidos".

Os erros dos scripts aparecem traduzidos no log ao vivo. Por exemplo, "Pluto não encontrado: confira o cabo USB, espere 30 s e clique em Procurar Pluto". O TX também procura o Pluto **antes** de anunciar PRONTO. Antes, sem Pluto, ele avisava PRONTO e o RX gravaria o vazio.

## 9. Problemas que enfrentamos e como resolvemos

| Problema | Como apareceu | Solução |
|---|---|---|
| A referência lia um quadro por gravação, perdia amostras, tinha CRC-8 sem sequência e calibração de 500 Hz por bin | auditoria das Etapas 1 e 2 | receptor multiquadro, leitura assíncrona, quadro com CRC-16 e sequência, calibração com 10 Hz por bin |
| BPSK coerente inviável com o offset real | ensaio do canal (Etapa 4) | modulação diferencial (seção 3.1) |
| Sequência de 16 bits dava a volta em 60 s: PER de 6,9%, seria desclassificação | prova de 60 s simulada | quadro v3, sequência de 24 bits |
| Banda medida errada com sinal fraco (30 kHz aparecia como 266 kHz) | ensaio geral da prova B | a medida marca "não confiável" com SNR abaixo de −5 dB |
| Mapa da 8-PSK não era Gray | teste do mapa | mapa corrigido; teoria refeita |
| TX mais lento que o tempo real (60 s levavam 99 s) | bancada: PER de 36,6% | sinal gerado antes, com contagem regressiva |
| Fim da transmissão cortado | bancada: últimos 0,35 s sumiam | espera da fila do Pluto antes de desligar |
| RTL1 com o oscilador modulado em 1,7 kHz | ruído de fase medido; 8-PSK com 28% de perda | RTL trocado |
| Interferência ISM em 919,75 MHz | perdas em rajadas na prova B | prova B em 919,875 MHz e `escolher_canal.py` |
| Quadros falsos com outro tamanho derrubavam a remontagem | primeiro ensaio com dois PCs | só pacotes de 128 bytes entram no arquivo |
| Antenas afastadas: 11 dB a menos e nada passou | ensaio com dois PCs | TX no máximo e teste rápido que escolhe o perfil |
| RTL frio: offset de 2 kHz no corredor | prova B externa | busca de offset de ±10 kHz |
| Pluto em outro endereço ("No device found") | primeiro uso do painel | o TX procura o Pluto ligado |
| No dia da prova, o RTL do PC do RX parou de responder pela USB (`i2c wr failed -6`): gravou 70 s sem o sinal | 0 pacotes na primeira tentativa da prova A | RTL reconectado e trocado; o diagnóstico separa esse caso ("sinal do TX não recebido") |
| RX começando a gravar depois do TX | P2 de 10/12 com 20% de PER e o sinal bom | o diagnóstico aponta "perdeu o começo"; a regra é gravar no PRONTO do TX |

Quase todos foram achados por um teste, um mutante sobrevivente, um ensaio que não bateu com a teoria ou uma prova simulada de ponta a ponta antes de virarem problema na prova.

## 10. Conclusão e o que melhorar

No dia da prova (10/12) o enlace passou nas duas: na prova A, 1 769,6 kbit/s com a 8-PSK e PER de 0,52%; na prova B, 694 de 694 pacotes; nos dois casos o arquivo do professor foi refeito idêntico ao original. O enlace funciona nas duas provas, em dois computadores, e os números no ar batem com a simulação: na prova A, 1 217,7 kbit/s com a DQPSK e 1 777,6 kbit/s com a 8-PSK, contra 7,3 kbit/s da referência; na prova B, 25 dB a menos de sinal necessário, sem perda até −53 dB de atenuação num enlace de mesa. O que mais pesou foi **medir antes de decidir**: cada escolha (pulso, taxa, modulação, FEC, limiar, busca de offset) veio de uma conta conferida num ensaio.

O que dá para melhorar:

| Melhoria | Ganho esperado |
|---|---|
| Taxa de 2,4 MS/s no RTL (perfil `prova-a-24` pronto) | +17% de goodput na prova A, em simulação; falta testar no ar |
| Prefixo mais longo nos quadros com FEC | cerca de 0,5 dB na prova B (a detecção é o gargalo) |
| Separar a causa dos 3 a 4 dB entre o Eb/N0 estimado e a teoria no ar | limiares de troca de perfil mais precisos |
| Correção de frequência do Pluto (cerca de −9,5 ppm) | offset menor e mais estável |
| Decodificar durante a gravação | resultado logo após o fim da janela |
