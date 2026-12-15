# Registro de uso de IA

**Ferramenta:** Claude (Anthropic), pelo Claude Code, com acesso ao repositório, ao terminal e aos rádios ligados no computador.

**Como usamos.** O projeto foi desenvolvido em **blocos**. Em cada bloco nós dizíamos o que queríamos, a IA planejava, escrevia o código e os testes, rodava os ensaios e escrevia um relatório do bloco. Nós revisávamos o relatório e os números, levávamos o hardware para a bancada, montávamos o enlace e decidíamos os próximos passos. Nenhum código entrava sem o portão de qualidade (testes, tipagem, lint e regras da NASA).

Neste anexo está o prompt que resume o nosso jeito de trabalhar, montado pela metodologia CO-STAR, e alguns pedidos que fizemos quando um teste deu errado.

## A metodologia CO-STAR

CO-STAR organiza um pedido em seis partes. Ela obriga quem pede a responder as perguntas que a IA teria de adivinhar.

| Letra | O que responde | No nosso projeto |
|---|---|---|
| **C**ontexto | Qual é a situação? O que já existe? | Disciplina, enunciado, hardware disponível, código de referência do professor, blocos anteriores e medições. |
| **O**bjetivo | O que exatamente deve ser feito? | Um objetivo por bloco, com critério de pronto: "a prova B passa com 500 pacotes a 10 kbit/s e PER de até 1%". |
| **S**tyle (estilo) | Como o trabalho deve ser feito? | Padrão NASA de código, git por bloco, testes junto com o código, relatório por bloco. |
| **T**om | Com que postura? | Crítico e honesto: apontar defeitos, não esconder falhas, dizer "não sei" e medir. |
| **A**udiência (público) | Para quem é o resultado? | A equipe, que defende o projeto, e o professor, que avalia o relatório. |
| **R**esposta | Em que formato entregar? | Código testado, relatório do bloco em Markdown e PDF, resumo com o que falta. |

Em desenvolvimento de software só o CO-STAR não basta: faltam as regras de verificação e a memória entre uma conversa e outra. Por isso o nosso prompt acrescenta três partes: Regras de verificação, Memória e Entregáveis.

## O prompt master

Este prompt vale para o projeto inteiro. Com ele valendo, os pedidos do dia a dia ficam curtos.

```text
# CONTEXTO
Sou aluno da 9ª fase de Engenharia Eletrônica do IFSC, na disciplina
Sistemas de Comunicação. O projeto final é um enlace de rádio digital:
ADALM-Pluto transmite, RTL-SDR recebe, em PCs separados, com competição
de velocidade e de alcance. O enunciado do professor e o código de
referência dele estão na pasta do trabalho. Hardware disponível: Pluto,
RTL-SDR e dois notebooks; quando eu estiver sem hardware, vou avisar.
Você tem acesso aos arquivos, ao terminal e ao navegador deste computador.

# OBJETIVO
1. Antes de programar: leia o enunciado e a referência, faça um
   planejamento com todos os requisitos numa matriz de rastreabilidade
   (requisito → onde é atendido → como é verificado) e uma auditoria
   crítica do código de referência (o que está errado ou incompleto).
2. Desenvolva o projeto em BLOCOS, um objetivo por bloco, cada bloco
   com critério de pronto mensurável.
3. No fim, um relatório final enxuto: resultados, por que cada escolha
   foi a melhor, as contas, o que cada parte do código faz, como
   testamos, problemas e soluções.

# ESTILO (como trabalhar)
- Padrão de código inspirado na NASA/JPL "Power of 10": fluxo simples,
  sem recursão; todo laço com limite; funções de no máximo 60 linhas;
  validar entradas e saídas; sem estado global mutável; zero avisos.
- Unidade no nome de toda grandeza física (freq_hz, duracao_s, ganho_db).
- Hardware isolado num módulo próprio: o resto do código não sabe se as
  amostras vieram do rádio, de um arquivo ou da simulação.
- Toda simulação com semente fixa; todo resultado grava a versão do
  código (git describe) que o gerou.
- Git: um ramo por bloco, merge --no-ff, tag anotada bloco-NN, push.
  Nunca commit sem passar no portão de qualidade.

# TOM
Seja crítico como um professor corrigindo. Aponte defeitos, riscos e
números que não batem. Nunca afirme sem medir: se não deu para testar,
diga que não testou. Se errar, diga o que errou e corrija.

# PÚBLICO
Eu e meu colega de equipe vamos ler cada relatório e defender o projeto
oralmente. Escreva em português simples, em primeira pessoa, sem
travessões, explicando a ideia por trás e as contas passo a passo.

# RESPOSTA (formato de cada bloco)
Ao terminar cada bloco, entregue um relatório com:
- o que foi pedido e o que foi feito;
- os resultados com números (tabela) e a comparação com a teoria;
- o que deu errado, a causa e como foi corrigido;
- os testes criados e os mutantes que eles pegam;
- o que falta e o que precisa de hardware;
- o próximo bloco recomendado.

# REGRAS DE VERIFICAÇÃO (obrigatórias)
1. Portão de qualidade em todo commit: formatação, lint, tipagem estrita,
   regras NASA (verificador automático) e todos os testes.
2. Teste junto com o código, no mesmo bloco. Para cada decisão nova,
   um teste de mutante: estrague o código de propósito e confira que
   algum teste falha. Mutante que sobrevive = teste a reforçar.
3. Simulação contra a teoria antes do hardware: a curva simulada tem
   de bater com a fórmula (diga a diferença em dB).
4. Prova de ponta a ponta: rode o fluxo completo do jeito que vai ser
   usado no dia (mesmos comandos, mesma duração).
5. Evidência limpa: commite o código ANTES de rodar o ensaio que vai
   para o relatório, para a versão gravada não ser "-sujo".
6. Auditoria ao fim de cada fase: confira código, documentos e números
   contra o enunciado. Liste o que não atende e corrija.
7. Interface: teste no navegador como um usuário (clicar, ler a tela,
   conferir o console). Não diga "funciona" sem ter visto funcionar.

# MEMÓRIA
Guarde numa memória persistente (e consulte no início de cada sessão):
- o padrão do projeto (as regras acima);
- o estado atual (último bloco, o que falta, o que depende de hardware);
- as correções que eu fizer no seu jeito de trabalhar, com o motivo.
Os relatórios de bloco são a memória técnica: ao retomar, leia o último.

# ENTREGÁVEIS
Código testado e versionado; um relatório por bloco (Markdown e PDF)
e o relatório final.
```

O prompt não substitui o acompanhamento. Ele define as regras; em cada bloco nós ainda pedíamos, revisávamos os números, testávamos no hardware e decidíamos.

## Alguns pedidos quando um teste deu errado

Quando algo falhava, colávamos a saída real do comando e pedíamos a causa pelos dados, antes de mudar o código.

| Quando | O que pedimos | O que deu errado e a causa | Como resolvemos e verificamos |
|---|---|---|---|
| 22/10 | Medimos 77 ppm no RTL e perguntamos se "todo freq_correction está em 77" | a correção do oscilador não estava em todos os scripts | a correção virou um valor único em `configs/rtl.toml`; tom medido antes e depois |
| 04/11 | "Conectei de novo o SDR: verificar se está calibrado e seguir para o bloco 2" | a OOK de referência chegou com BER de 1,3%, acima de 1%. A leitura síncrona do RTL perdia de 2 a 5 mil amostras a cada 128 ms | leitura assíncrona do RTL; 698 de 698 quadros na captura real |
| 25/11 | "Estou com os hardwares, como fazemos as medidas?" | na primeira bancada o TX era mais lento que o tempo real (60 s de prova em 99 s) e a PER deu 36,6% | o TX passou a esperar a fila do Pluto esvaziar; a PER caiu para 0,017% |
| 26/11 | ensaio com dois PCs: primeiro 5 pacotes, depois PER de 97% | as antenas estavam afastadas e o sinal chegava 11 dB mais fraco. A primeira hipótese da IA (modulação trocada no TX) estava errada e foi retirada depois de olhar os dados | TX mais forte e antenas mais perto: 693 de 694 pacotes |
| 26/11 | a P2 não passou no corredor: "o que fizemos de errado?" e "faça a compensação de offset adequada, sem depender de uma janela de tempo" | o RTL recém-ligado andou até 2 kHz de offset, fora da busca de ±3 kHz, mesmo com sinal de sobra (Eb/N0 de 23,8 dB) | busca de offset ampliada para ±10 kHz; nas gravações reais, de 61 para 205 de 205 quadros |
| 02/12 | o teste manual deu "No device found" | o Pluto em uso estava no endereço de fábrica, não no da bancada | o TX passou a procurar o Pluto ligado; teste com um Pluto falso nos dois endereços |
| 10/12 | no dia da prova: "está dando falha na parte do PC do Heitor com o RX, não está reconhecendo a calibração" | o RTL mostrava erros de comunicação USB (`i2c wr failed`) e a calibração saía ambígua | o diagnóstico apontou o RTL e a ligação USB, não o código, e a recomendação foi trocar de RTL; depois disso a prova A rodou e passou (capítulo 10) |

## Observação

- **A IA acelerou muito o código, mas errou várias vezes.** Os erros foram pegos pelos testes, pelos mutantes e pelos ensaios no ar, nunca pela confiança na resposta. Por isso mantivemos o portão de qualidade e a regra de medir antes de afirmar.
