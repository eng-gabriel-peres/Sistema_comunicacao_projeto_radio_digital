"""Por que o ensaio não passou: verificações sobre os números do RX e a leitura dos logs.

O pedido do Gabriel (02/12): "a gente estava passando, por que não passou dessa vez? O
offset, a antena?". Cada ensaio já grava no <captura>_rx.json e no <nome>_resumo.json o
nível no RTL, as amostras saturadas, o Eb/N0, a banda e onde ela está, o offset, os
quadros com CRC certo e errado, os pacotes por segundo e as sequências. Aqui cada
verificação vira um item (ok, alerta ou erro) com a causa provável e o que fazer, e o
ensaio é comparado com o último que passou no mesmo perfil.

Os limites vêm dos 40 ensaios no ar de 25 e 26/11 (dados/prova e dados/logs):
- até 0,5% de amostras saturadas aparece em ensaios bons; acima de 1% é saturação;
- o offset residual ficou dentro de ±1,5 kHz com o RTL2 calibrado;
- na prova B, metade das detecções falha o CRC mesmo nos ensaios que passaram (ruído),
  então a regra dos quadros corrompidos só vale na prova A;
- a prova B passou com Eb/N0 estimado de 6,8 dB (P2) e, na simulação, até cerca de 5 dB.

explicar_linha() traduz as linhas de erro e aviso dos scripts (Pluto ou RTL que não abre,
memória, arquivo, saturação) numa frase com a ação, para o log ao vivo do painel.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from functools import cache
from typing import Any

import numpy as np

from sdrlink import config, prova
from sdrlink.transmissor import ConfigTransmissor, pacotes_que_cabem

OK, ALERTA, ERRO, INFO = "ok", "alerta", "erro", "info"
SATURACAO_ERRO = 0.01  # fração de amostras saturadas
NIVEL_ALTO_DBFS = -6.0
OFFSET_LIMITE = 0.7  # do offset máximo da busca
ESPALHAMENTO_OFFSET_HZ = 3000.0  # p95 - p5 do offset residual
EBN0_MIN_PROVA_B_DB = 6.0
FOLGA_PEQUENA_DB = 3.0
QUEDA_NO_TEMPO = 0.5  # um segundo com menos da metade dos pacotes típicos
JANELA_PERDIDA = 0.05  # fração da transmissão fora da gravação
JANELA_RUIM = 0.8
CRC_FALHO_MAX = 0.05  # prova A: quadros corrompidos com sinal bom
SINAL_AUSENTE_DB = 3.0
QUEDA_DE_SINAL_DB = 3.0  # Eb/N0: de um ensaio para outro varia 1 a 2 dB
MUDANCA_DE_NIVEL_DB = 6.0
SALTO_DE_OFFSET_HZ = 2000.0
DURACAO_TESTE_S = 15.0
DURACAO_PROVA_S = 60.0
SINAL_FORA_DO_LUGAR_KHZ = 20.0
NOMES_DOS_PERFIS = {"prova-a-8psk": "8-PSK", "prova-a": "DQPSK", "prova-a-fec": "DQPSK + FEC"}


@dataclass(frozen=True)
class Item:
    """Uma verificação: estado (ok, alerta, erro ou info), o que foi visto e o que fazer."""

    estado: str
    titulo: str
    detalhe: str
    acao: str = ""


@cache
def pacotes_na_janela(perfil: str, duracao_s: float) -> int:
    """Quantos pacotes o TX manda em `duracao_s` com o perfil (o fluxo contínuo)."""
    p = config.perfil(perfil)
    cfg = ConfigTransmissor(
        p.modem(), p.taxa_sps, p.deslocamento_hz, fec=p.fec, emendar_caudas=p.emendar_caudas
    )
    return pacotes_que_cabem(cfg, duracao_s)


def _f(valor: Any) -> float | None:
    return None if valor is None else float(valor)


@dataclass(frozen=True)
class Medidas:
    """Os números de um ensaio que o diagnóstico usa (do resumo e do registro do RX)."""

    nome: str
    prova: str
    perfil: str
    teste: bool
    pacotes: int
    per: float | None
    ebn0_db: float | None
    taxa_bits: float
    deslocamento_khz: float
    banda_limites_khz: list[float] = field(default_factory=list)
    banda_confiavel: bool = False
    nivel_dbfs: float | None = None
    saturadas: float | None = None
    ganho_db: float | None = None
    correcao_ppm: int | None = None
    offset_hz: float | None = None
    offset_p5_p95_hz: list[float] = field(default_factory=list)
    offset_max_hz: float | None = None
    deteccoes: int = 0
    crc_ok: int = 0
    crc_falho: int = 0
    por_segundo: list[int] = field(default_factory=list)
    sequencias: list[int] = field(default_factory=list)
    transmitidos: int | None = None

    @property
    def c_n0(self) -> float | None:
        """C/N0 estimado em dB-Hz (não depende da modulação)."""
        if self.ebn0_db is None:
            return None
        return self.ebn0_db + 10 * float(np.log10(self.taxa_bits))

    @classmethod
    def do_ensaio(cls, nome: str, resumo: dict[str, Any], rx: dict[str, Any]) -> Medidas:
        """Junta o <nome>_resumo.json e o <captura>_rx.json."""
        perfil = config.perfil(str(resumo["perfil"]))
        medidas = rx.get("medidas_da_captura") or {}
        gravacao = (rx.get("gravacao") or {}).get("metadados") or {}
        sem_log = rx.get("sem_o_log_do_tx") or {}
        transmitidos = resumo.get("transmitidos")
        return cls(
            nome=nome, prova=str(resumo.get("prova")), perfil=perfil.nome,
            teste=str(resumo.get("captura") or nome).startswith("teste_"),
            pacotes=int(resumo.get("pacotes_unicos") or 0), per=_f(resumo.get("per")),
            ebn0_db=_f(resumo.get("ebn0_db")), taxa_bits=perfil.taxa_bits,
            deslocamento_khz=perfil.deslocamento_hz / 1e3,
            banda_limites_khz=[float(v) for v in medidas.get("banda_99_limites_khz") or []],
            banda_confiavel=bool(medidas.get("banda_99_confiavel")),
            nivel_dbfs=_f(gravacao.get("nivel_eficaz_dbfs")),
            saturadas=_f(gravacao.get("fracao_saturada")), ganho_db=_f(gravacao.get("ganho_db")),
            correcao_ppm=gravacao.get("correcao_ppm"),
            offset_hz=_f(rx.get("offset_residual_mediano_hz")),
            offset_p5_p95_hz=[float(v) for v in rx.get("offset_residual_p5_p95_hz") or []],
            offset_max_hz=_f((rx.get("parametros") or {}).get("offset_max_hz")),
            deteccoes=int(rx.get("deteccoes") or 0), crc_ok=int(rx.get("crc_ok") or 0),
            crc_falho=int(rx.get("crc_falho") or 0),
            por_segundo=[int(v) for v in sem_log.get("pacotes_por_segundo") or []],
            sequencias=[int(v) for v in sem_log.get("sequencias") or []],
            transmitidos=None if transmitidos is None else int(transmitidos),
        )  # fmt: skip


def limiar_c_n0(perfil: str) -> float | None:
    """O C/N0 que o perfil pede no ar (prova A pelos ensaios de 25 e 26/11; prova B pelo Eb/N0)."""
    for nome, limiar, _ in prova.LIMIARES_C_N0_PROVA_A:
        if nome == perfil:
            return limiar
    if perfil == "prova-b":
        return EBN0_MIN_PROVA_B_DB + 10 * float(np.log10(config.perfil(perfil).taxa_bits))
    return None


# ---------------------------------------------------------------------------
# As verificações: cada uma olha uma coisa e devolve um item
# ---------------------------------------------------------------------------


def verificar_sinal(m: Medidas) -> Item:
    """Se o sinal do TX chegou e virou pacotes."""
    limiar = limiar_c_n0(m.perfil)
    forte = m.c_n0 is not None and limiar is not None and m.c_n0 >= limiar
    if m.pacotes == 0 and forte:
        return Item(
            ERRO,
            "Sinal forte e nenhum pacote",
            f"O Eb/N0 chegou a {m.ebn0_db:.1f} dB, mas nenhum quadro passou no CRC.",
            "O TX e o RX devem estar com perfis ou deslocamentos diferentes: "
            "escolham o mesmo perfil (e o mesmo deslocamento na prova B) nos dois PCs.",
        )
    if m.pacotes == 0:
        return Item(
            ERRO,
            "Nenhum sinal do TX na gravação",
            "Não chegou nenhum pacote e não há sinal acima do ruído.",
            "Confira: o TX estava NO AR enquanto o RX gravava (grave só no PRONTO)? "
            "As antenas estão rosqueadas (TX na porta TX do Pluto)? "
            "Os dois PCs estão com o mesmo perfil? Aproxime e tente de novo.",
        )
    return Item(
        OK, "Sinal do TX recebido", f"{m.pacotes:,} pacotes com CRC certo.".replace(",", ".")
    )


def verificar_lugar(m: Medidas) -> Item:
    """Se o sinal está na frequência que o perfil espera (perfil ou deslocamento trocado)."""
    if not m.banda_confiavel or len(m.banda_limites_khz) != 2:  # noqa: PLR2004 (início e fim)
        return Item(INFO, "Posição do sinal na faixa", "Sinal estreito ou fraco demais para medir.")
    baixo, alto = m.banda_limites_khz
    centro, largura = (baixo + alto) / 2, alto - baixo
    tolerancia = max(SINAL_FORA_DO_LUGAR_KHZ, largura / 4)
    if abs(centro - m.deslocamento_khz) > tolerancia:
        return Item(
            ERRO,
            "Sinal fora do lugar",
            f"O sinal está centrado em {centro:.0f} kHz; o perfil {m.perfil} espera "
            f"{m.deslocamento_khz:.0f} kHz.",
            "O TX está com outro perfil ou outro deslocamento: confiram os dois PCs.",
        )
    return Item(OK, "Sinal no lugar certo", f"Centrado em {centro:.0f} kHz, como o perfil espera.")


def verificar_janela(m: Medidas) -> Item:
    """Se a gravação pegou a transmissão inteira (RX atrasado ou TX que parou antes)."""
    if len(m.sequencias) != 2 or m.pacotes == 0:  # noqa: PLR2004 (primeira e última)
        return Item(INFO, "Janela gravada", "Sem pacotes para medir a janela.")
    duracao = DURACAO_TESTE_S if m.teste else DURACAO_PROVA_S
    esperado = m.transmitidos or pacotes_na_janela(m.perfil, duracao)
    primeira, ultima = m.sequencias
    inicio = primeira / esperado
    fim = max(0.0, (esperado - 1 - ultima) / esperado)
    if inicio <= JANELA_PERDIDA and fim <= JANELA_PERDIDA:
        return Item(
            OK,
            "Transmissão inteira na gravação",
            f"Da sequência {primeira} à {ultima}, de {esperado} esperadas.",
        )
    estado = ERRO if 1 - inicio - fim < JANELA_RUIM else ALERTA
    partes = []
    if inicio > JANELA_PERDIDA:
        partes.append(f"perdeu o começo ({100 * inicio:.0f}%): o RX começou a gravar depois do TX")
    if fim > JANELA_PERDIDA:
        partes.append(f"perdeu o fim ({100 * fim:.0f}%): o RX parou antes ou o TX parou no meio")
    return Item(
        estado,
        "A gravação não pegou a transmissão inteira",
        "; ".join(partes) + ".",
        "O RX clica em GRAVAR no PRONTO do TX (a faixa laranja), nem antes nem "
        "depois; o TX não pode ser parado no meio.",
    )


def verificar_criterio(m: Medidas) -> Item:
    """O critério da própria prova: 500 pacotes na B, banda a 99% de até 1 MHz na A.

    Em 02/12 uma posição simulada com 20 s recebeu 232 pacotes sem perder nenhum: tudo
    verde, e o diagnóstico dizia "nenhuma causa clara". A causa era a janela curta.
    """
    if m.prova == "b" and not m.teste and m.pacotes < prova.PACOTES_MIN_B:
        mandou = m.transmitidos
        if mandou is not None and mandou < prova.PACOTES_MIN_B:
            acao = (f"O TX mandou só {mandou} pacotes: transmita a janela inteira de 60 s "
                    "(694 pacotes), sem parar o TX no meio.")  # fmt: skip
        else:
            acao = "Os pacotes se perderam no caminho: veja a força do sinal e o ritmo abaixo."
        pede = f"a prova B pede pelo menos {prova.PACOTES_MIN_B}"
        return Item(ERRO, "Menos de 500 pacotes", f"Chegaram {m.pacotes} pacotes; {pede}.", acao)
    limites = m.banda_limites_khz
    largura = limites[-1] - limites[0] if limites else 0.0
    if m.prova == "a" and m.banda_confiavel and largura > prova.BANDA_MAX_KHZ:
        return Item(ERRO, "Banda acima de 1 MHz",
                    f"A banda a 99% medida foi de {largura:.0f} kHz; a prova A pede até 1 MHz.",
                    "Use um perfil da prova A (todos cabem em 0,75 MHz) nos dois PCs.")  # fmt: skip
    return Item(OK, "Critério da prova", "Pacotes e banda dentro do que a prova pede.")


def verificar_ganho(m: Medidas) -> Item:
    """Saturação ou nível alto demais no RTL."""
    if m.saturadas is None or m.nivel_dbfs is None:
        return Item(INFO, "Nível no RTL", "Ensaio sem gravação do RTL (simulado ou reprocessado).")
    ganho = "" if m.ganho_db is None else f" (ganho {m.ganho_db:g} dB)"
    if m.saturadas >= SATURACAO_ERRO or m.nivel_dbfs > NIVEL_ALTO_DBFS:
        sugestao = "" if m.ganho_db is None else f" para {max(0.0, m.ganho_db - 10):g} dB"
        return Item(
            ERRO,
            "RTL saturado",
            f"{100 * m.saturadas:.2f}% das amostras saturadas, nível de "
            f"{m.nivel_dbfs:.1f} dBFS{ganho}: o sinal forte demais distorce.",
            f"Baixe o ganho do RTL{sugestao} ou afaste um pouco as antenas.",
        )
    return Item(
        OK,
        "Ganho do RTL bom",
        f"Nível de {m.nivel_dbfs:.1f} dBFS, {100 * m.saturadas:.2f}% saturadas{ganho}.",
    )


def verificar_offset(m: Medidas) -> Item:
    """Offset de frequência perto do limite da busca, ou derivando (RTL frio)."""
    if m.offset_hz is None:
        return Item(INFO, "Offset de frequência", "Sem quadros para medir o offset.")
    if m.offset_max_hz and abs(m.offset_hz) > OFFSET_LIMITE * m.offset_max_hz:
        return Item(
            ERRO,
            "Offset de frequência no limite",
            f"Offset de {m.offset_hz:.0f} Hz, perto do máximo da busca ({m.offset_max_hz:.0f} Hz).",
            "Calibre o RTL (página Calibração) com ele ligado há 10 minutos.",
        )
    espalhado = len(m.offset_p5_p95_hz) == 2 and (  # noqa: PLR2004 (p5 e p95)
        m.offset_p5_p95_hz[1] - m.offset_p5_p95_hz[0] > ESPALHAMENTO_OFFSET_HZ
    )
    if espalhado:
        return Item(
            ALERTA,
            "Frequência derivando",
            f"O offset variou de {m.offset_p5_p95_hz[0]:.0f} a {m.offset_p5_p95_hz[1]:.0f} Hz "
            "durante a gravação.",
            "O RTL ainda está esquentando: deixe ligado uns 10 minutos antes do ensaio.",
        )
    return Item(OK, "Offset de frequência estável", f"Offset de {m.offset_hz:.0f} Hz.")


def verificar_calibracao(m: Medidas) -> Item:
    """Se o RTL gravou com a correção de frequência (ppm) do rtl.toml."""
    if m.correcao_ppm is None:
        return Item(INFO, "Correção do RTL", "Ensaio sem gravação do RTL.")
    if m.correcao_ppm == 0:
        return Item(
            ALERTA,
            "RTL sem correção de frequência",
            "A gravação foi feita com 0 ppm: o offset fica grande e muda com o RTL.",
            "Na página Calibração, confira se o rtl.toml tem a correção do RTL (+88 ppm).",
        )
    return Item(OK, "RTL calibrado", f"Gravado com a correção de {m.correcao_ppm:+d} ppm.")


def _forca_sem_medida(m: Medidas) -> Item:
    """Sem Eb/N0: com pacotes chegando, o sinal está tão perto do ruído que nem se mede."""
    if m.c_n0 is not None:
        return Item(
            INFO, "Força do sinal", f"Eb/N0 de {m.ebn0_db:.1f} dB; perfil sem limiar no ar."
        )
    if m.pacotes == 0:
        return Item(INFO, "Força do sinal", "Sem Eb/N0 medido para comparar com o perfil.")
    perdeu = m.per is not None and m.per > prova.PER_MAX
    return Item(
        ERRO if perdeu else ALERTA,
        "Sinal perto do ruído",
        "O sinal ficou tão fraco que o RX nem conseguiu medir o Eb/N0"
        + (f", e {100 * (m.per or 0):.1f}% dos pacotes se perderam." if perdeu else "."),
        "É o limite do alcance: volte para a posição anterior ou alinhe as antenas "
        "(as duas em pé, com visada direta).",
    )


def verificar_forca(m: Medidas) -> Item:
    """Se o sinal tem a força que o perfil pede (a folga em dB)."""
    limiar = limiar_c_n0(m.perfil)
    if m.c_n0 is None or limiar is None:
        return _forca_sem_medida(m)
    folga = m.c_n0 - limiar
    medido = f"C/N0 de {m.c_n0:.1f} dB-Hz (Eb/N0 de {m.ebn0_db:.1f} dB)"
    if folga < 0:
        if m.prova == "a":
            nome, _ = prova.recomendar_perfil_a(m.ebn0_db, m.taxa_bits)
            acao = (
                f"Troque para {NOMES_DOS_PERFIS.get(nome, nome)} nos dois PCs (é o que este sinal "
                "aguenta) ou aproxime as antenas."
                if nome
                else "Nem a DQPSK + FEC aguenta este sinal: aproxime e alinhe as antenas."
            )
        else:
            acao = "Esta posição está além do alcance: volte para a anterior ou alinhe as antenas."
        return Item(
            ERRO,
            "Sinal fraco para este perfil",
            f"{medido}, {-folga:.1f} dB abaixo do que o {m.perfil} pede.",
            acao,
        )
    if folga < FOLGA_PEQUENA_DB:
        return Item(
            ALERTA,
            "Sinal no limite",
            f"{medido}: só {folga:.1f} dB de folga para o {m.perfil}.",
            "Um pouco mais longe ou com a antena virada, falha. Mantenha as antenas "
            "em pé e com visada direta.",
        )
    return Item(OK, "Sinal com folga", f"{medido}: {folga:.1f} dB acima do que o perfil pede.")


def verificar_tempo(m: Medidas) -> Item:
    """Segundos em que os pacotes sumiram no meio (surto de interferência, alguém na frente)."""
    miolo = m.por_segundo[1:-1]
    tipico = float(np.median(m.por_segundo)) if m.por_segundo else 0.0
    if len(miolo) < 1 or tipico <= 0:
        return Item(INFO, "Pacotes ao longo do tempo", "Gravação curta demais para ver o ritmo.")
    quedas = [k + 1 for k, v in enumerate(miolo) if v < QUEDA_NO_TEMPO * tipico]
    if not quedas:
        return Item(
            OK, "Ritmo constante", f"Cerca de {tipico:.0f} pacotes por segundo do início ao fim."
        )
    segundos = ", ".join(f"{s} s" for s in quedas[:8]) + ("..." if len(quedas) > 8 else "")  # noqa: PLR2004
    return Item(
        ALERTA,
        "O sinal caiu no meio da gravação",
        f"Em {len(quedas)} segundo(s) chegaram menos da metade dos {tipico:.0f} pacotes "
        f"típicos: {segundos}.",
        "Surto de interferência na faixa ou alguém passou na frente das antenas. "
        "Na prova B, escolha o canal de novo (Ouvir o canal).",
    )


def verificar_quadros(m: Medidas) -> Item:
    """Prova A: muitos quadros corrompidos mesmo com sinal bom (interferência, reflexões)."""
    total = m.crc_ok + m.crc_falho
    limiar = limiar_c_n0(m.perfil)
    if m.prova != "a" or total == 0 or m.c_n0 is None or limiar is None:
        return Item(INFO, "Quadros corrompidos", "Não se aplica a este ensaio.")
    fracao = m.crc_falho / total
    if fracao > CRC_FALHO_MAX and m.c_n0 >= limiar + FOLGA_PEQUENA_DB:
        return Item(
            ALERTA,
            "Muitos quadros corrompidos com sinal bom",
            f"{100 * fracao:.1f}% dos quadros detectados falharam no CRC, com folga de sinal.",
            "Interferência, reflexões ou saturação: baixe o ganho do RTL, afaste as "
            "antenas de paredes e metal e repita.",
        )
    return Item(
        OK, "Quadros íntegros", f"{100 * fracao:.2f}% dos quadros detectados falharam no CRC."
    )


def comparar(m: Medidas, anterior: Medidas) -> Item:
    """O que mudou em relação ao último ensaio que passou no mesmo perfil."""
    mudancas, estado = [], OK
    if m.ebn0_db is not None and anterior.ebn0_db is not None:
        delta = m.ebn0_db - anterior.ebn0_db
        if delta <= -QUEDA_DE_SINAL_DB:
            estado = ALERTA
            mudancas.append(
                f"o sinal chegou {-delta:.1f} dB mais fraco (antena solta, virada ou mais longe)"
            )
    elif m.ebn0_db is None and anterior.ebn0_db is not None:
        estado = ALERTA
        mudancas.append(
            f"antes o Eb/N0 era de {anterior.ebn0_db:.1f} dB; agora o sinal ficou fraco demais "
            "até para medir"
        )
    if m.ganho_db is not None and anterior.ganho_db is not None and m.ganho_db != anterior.ganho_db:
        mudancas.append(f"o ganho do RTL mudou de {anterior.ganho_db:g} para {m.ganho_db:g} dB")
    if (
        m.offset_hz is not None
        and anterior.offset_hz is not None
        and abs(m.offset_hz - anterior.offset_hz) > SALTO_DE_OFFSET_HZ
    ):
        estado = ALERTA
        mudancas.append(
            f"o offset pulou de {anterior.offset_hz:.0f} para {m.offset_hz:.0f} Hz "
            "(RTL frio ou trocado)"
        )
    if (
        m.nivel_dbfs is not None
        and anterior.nivel_dbfs is not None
        and abs(m.nivel_dbfs - anterior.nivel_dbfs) > MUDANCA_DE_NIVEL_DB
    ):
        mudancas.append(
            f"o nível no RTL foi de {anterior.nivel_dbfs:.1f} para {m.nivel_dbfs:.1f} dBFS"
        )
    titulo = f"Comparado com {anterior.nome}, o último que passou"
    if not mudancas:
        return Item(OK, titulo, "Nada mudou de forma importante.")
    frase = "; ".join(mudancas)
    return Item(estado, titulo, frase[0].upper() + frase[1:] + ".")


VERIFICACOES = (verificar_sinal, verificar_lugar, verificar_janela, verificar_criterio,
                verificar_ganho,
                verificar_calibracao, verificar_offset, verificar_forca, verificar_tempo,
                verificar_quadros)  # fmt: skip


def diagnosticar(m: Medidas, anterior: Medidas | None, passou: bool) -> dict[str, Any]:
    """Todas as verificações, a causa provável e a comparação com o último que passou.

    A causa é o primeiro erro, na ordem das verificações (do mais básico para o mais
    fino); se não houver erro e o ensaio não passou, o primeiro alerta.
    """
    itens = [v(m) for v in VERIFICACOES]
    if anterior is not None:
        itens.append(comparar(m, anterior))
    erros = [i for i in itens if i.estado == ERRO]
    alertas = [i for i in itens if i.estado == ALERTA]
    causa = erros[0] if erros else (alertas[0] if alertas and not passou else None)
    return {
        "itens": [asdict(i) for i in itens],
        "causa": None if causa is None else asdict(causa),
        "erros": len(erros), "alertas": len(alertas),
    }  # fmt: skip


# ---------------------------------------------------------------------------
# A saída dos scripts: cada linha de erro ou aviso vira uma explicação
# ---------------------------------------------------------------------------

_EXPLICACOES: tuple[tuple[str, str, str, str], ...] = (
    (
        r"não foi possível abrir o Pluto|No device found|Unable to create context",
        ERRO,
        "Pluto não encontrado",
        "Confira o cabo USB do Pluto, espere uns 30 s depois de ligar e clique em Procurar "
        "Pluto, na Configuração.",
    ),
    (
        r"não respondeu em .*; usando o encontrado em",
        ALERTA,
        "Pluto em outro endereço",
        "O TX achou o Pluto sozinho. Clique em Procurar Pluto para guardar o endereço novo.",
    ),
    (
        r"o Pluto não aceitou o LO",
        ERRO,
        "Pluto recusou a frequência",
        "Desligue e ligue o Pluto (tire o USB) e transmita de novo.",
    ),
    (
        r"não foi possível abrir o RTL-SDR|usb_open error|No supported devices"
        r"|Failed to open rtlsdr",
        ERRO,
        "RTL-SDR não abriu",
        "Confira o USB do RTL. Feche SDR#, SDR++ e o Espectro ao vivo (só um programa usa o "
        "RTL por vez) e tente de novo.",
    ),
    (
        r"leitura incompleta do RTL-SDR|LIBUSB_ERROR",
        ERRO,
        "O RTL parou no meio da gravação",
        "Ligue o RTL direto numa porta USB do PC (sem hub ou extensão) e grave de novo.",
    ),
    (
        r"MemoryError|Unable to allocate",
        ERRO,
        "Faltou memória",
        "Feche programas pesados (navegador com muitas abas, vídeo) e tente de novo.",
    ),
    (
        r"arquivo não encontrado|arquivo vazio",
        ERRO,
        "Problema com o arquivo do professor",
        "Coloque o arquivo de novo na página Arquivo do professor.",
    ),
    (
        r"amostras saturadas",
        ALERTA,
        "RTL saturado",
        "O sinal está forte demais para o ganho: baixe o ganho do RTL em 10 dB.",
    ),
    (
        r"banda não confiável",
        ALERTA,
        "Sinal fraco para medir a banda",
        "Normal na prova B (sinal estreito). Na prova A, aproxime ou alinhe as antenas.",
    ),
    (
        r"quadros falsos",
        INFO,
        "Quadros falsos descartados",
        "Ruído que passou no CRC com tamanho errado; não entra no resultado.",
    ),
    (
        r"mas cabem .* o TX vai parar antes",
        ALERTA,
        "O arquivo acaba antes do fim da janela",
        "O goodput cai se o TX parar antes: transmita com a repetição ligada (o painel liga).",
    ),
    (
        r"NÃO PASSA",
        ERRO,
        "Não passou",
        "Veja o diagnóstico no resultado: ele diz o motivo provável.",
    ),
    (r"^Traceback", ERRO, "O script parou com erro", "Veja a última linha do log; ela diz o erro."),
)


TITULO_GENERICO = "O script parou com erro"


def explicar_linha(linha: str) -> dict[str, Any] | None:
    """A explicação de uma linha de log (erro ou aviso conhecido), ou None.

    "generico" marca o que só diz que houve erro (o Traceback, a última linha de uma
    exceção sem explicação própria): a página esconde esses quando há uma explicação
    específica, como "Pluto não encontrado".
    """
    for padrao, estado, titulo, acao in _EXPLICACOES:
        if re.search(padrao, linha):
            return {"estado": estado, "titulo": titulo, "acao": acao, "linha": linha.strip(),
                    "generico": titulo == TITULO_GENERICO}  # fmt: skip
    erro = re.match(r"^(\w+(?:Error|Exception)): (.+)", linha.strip())
    if erro:
        return {"estado": ERRO, "titulo": f"Erro: {erro.group(2)[:120]}",
                "acao": "Veja o log completo em Registro.", "linha": linha.strip(),
                "generico": True}  # fmt: skip
    return None


def tom_da_linha(linha: str) -> str:
    """Como a página pinta a linha do log: erro, alerta, sucesso ou normal."""
    texto = linha.strip()
    if (
        re.match(r"^(Traceback|\w+(Error|Exception):|ERRO|NÃO PASSA)", texto)
        or "NÃO PASSA" in texto
    ):
        return ERRO
    if texto.startswith(("AVISO", "Aviso", "RuntimeWarning", "UserWarning")):
        return ALERTA
    if re.search(r"PASSA|Sinal pronto|Pluto encontrado|RESULTADO|concluíd|Relatório:", texto):
        return OK
    return ""
