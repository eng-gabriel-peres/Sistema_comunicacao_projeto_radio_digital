"""Lógica do painel gráfico da prova (scripts/painel.py), separada da tela para ser testada.

A ideia do Heitor (02/12): no dia da prova ninguém cola comando no terminal. O painel
monta os mesmos comandos do prova_tx.py e do prova_rx.py (os que foram ao ar em 25 e
26/11), acompanha a saída deles linha a linha e, no fim, transforma os registros JSON
num quadro de resultados: passou ou não, pacotes, bits, goodput, PER, Eb/N0, C/N0,
banda, offset, distância, perfil recomendado e a prévia da mensagem recebida.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from sdrlink import config, prova
from sdrlink.transmissor import TAMANHO_PAYLOAD

PERFIS_DA_PROVA = {
    "a": ("prova-a-8psk", "prova-a", "prova-a-fec"),
    "b": ("prova-b",),
}
PERFIL_PADRAO = {"a": "prova-a", "b": "prova-b"}
GANHO_RX_PADRAO_DB = {"a": 30.0, "b": 40.0}
GANHO_TX_MAXIMO_DB = 0.0
DURACAO_PROVA_S = 60.0
DURACAO_TESTE_S = 15.0
GRAVACAO_PROVA_S = 70.0
GRAVACAO_TESTE_S = 25.0
ATRASO_TX_S = 10.0
BYTES_DA_PREVIA = 256
BYTES_POR_LINHA = 16
BITS_POR_BYTE = 8


@dataclass(frozen=True)
class PedidoTx:
    """O que o operador do TX escolheu no painel."""

    arquivo: Path
    prova: str
    perfil: str
    ganho_db: float = GANHO_TX_MAXIMO_DB
    uri: str | None = None
    teste: bool = False
    deslocamento_hz: float | None = None

    def argumentos(self) -> list[str]:
        """Os argumentos do prova_tx.py (sem o python e o caminho do script).

        O arquivo é sempre repetido até encher a janela: o do professor pode ser menor que
        os 60 s.

        Raises:
            ValueError: prova ou perfil que não combinam.
        """
        _conferir(self.prova, self.perfil)
        argumentos = [str(self.arquivo), "--prova", self.prova, "--perfil", self.perfil]
        argumentos += ["--ganho-db", f"{self.ganho_db:g}"]
        argumentos += ["--teste"] if self.teste else ["--repetir"]
        if self.uri:
            argumentos += ["--uri", self.uri]
        if self.deslocamento_hz is not None:
            argumentos += ["--deslocamento-hz", f"{self.deslocamento_hz:g}"]
        return argumentos


@dataclass(frozen=True)
class PedidoRx:
    """O que o operador do RX escolheu no painel."""

    prova: str
    perfil: str
    ganho_db: float
    teste: bool = False
    posicao: str | None = None
    distancia_m: float | None = None
    deslocamento_hz: float | None = None
    captura: Path | None = None

    def argumentos(self) -> list[str]:
        """Os argumentos do prova_rx.py (sem o python e o caminho do script).

        Raises:
            ValueError: prova ou perfil que não combinam, ou distância negativa.
        """
        _conferir(self.prova, self.perfil)
        argumentos = ["--prova", self.prova, "--perfil", self.perfil]
        argumentos += ["--ganho-db", f"{self.ganho_db:g}"]
        if self.teste:
            argumentos.append("--teste")
        if self.posicao:
            argumentos += ["--posicao", self.posicao]
        if self.distancia_m is not None:
            if self.distancia_m < 0:
                raise ValueError(f"distância negativa: {self.distancia_m}")
            argumentos += ["--distancia-m", f"{self.distancia_m:g}"]
        if self.deslocamento_hz is not None:
            argumentos += ["--deslocamento-hz", f"{self.deslocamento_hz:g}"]
        if self.captura is not None:
            argumentos += ["--captura", str(self.captura)]
        return argumentos


def _conferir(prova_: str, perfil: str) -> None:
    if prova_ not in PERFIS_DA_PROVA:
        raise ValueError(f"prova desconhecida: {prova_!r} (use a ou b)")
    if perfil not in PERFIS_DA_PROVA[prova_]:
        raise ValueError(f"o perfil {perfil} não é da prova {prova_.upper()}")


def etapa_do_tx(linha: str) -> str | None:
    """Em que etapa o TX está, pela linha que ele acabou de escrever (None: nada muda)."""
    texto = linha.strip()
    etapas = (
        ("Gerando o sinal", "gerando"),
        ("Sinal pronto", "pronto"),
        ("No ar desde", "no_ar"),
        ("Log do TX:", "fim"),
        ("Traceback", "erro"),
        ("RuntimeError", "erro"),
    )
    for inicio, etapa in etapas:
        if texto.startswith(inicio):
            return etapa
    return None


def etapa_do_rx(linha: str) -> str | None:
    """Em que etapa o RX está, pela linha que o prova_rx.py acabou de escrever."""
    texto = linha.strip()
    etapas = (
        ("Gravando", "gravando"),
        ("Decodificando", "decodificando"),
        ("RESULTADO:", "resultado"),
        ("Relatório:", "relatorio"),
        ("Traceback", "erro"),
        ("SystemExit", "erro"),
    )
    for inicio, etapa in etapas:
        if texto.startswith(inicio):
            return etapa
    return None


def caminho_do_relatorio(linha: str) -> Path | None:
    """O <nome>_relatorio.md da linha "Relatório: ..." do prova_rx.py."""
    texto = linha.strip()
    if not texto.startswith("Relatório:"):
        return None
    return Path(texto.removeprefix("Relatório:").strip())


@dataclass(frozen=True)
class Previa:
    """O começo do arquivo recebido, para mostrar ao professor."""

    tamanho: int
    sha256: str
    hexa: list[str]


def previa_do_arquivo(caminho: Path, n_bytes: int = BYTES_DA_PREVIA) -> Previa:
    """Tamanho, SHA-256 e as primeiras linhas em hexadecimal e texto (como um hexdump).

    Raises:
        FileNotFoundError: o arquivo não existe.
    """
    dados = caminho.read_bytes()
    linhas = []
    for inicio in range(0, min(len(dados), n_bytes), BYTES_POR_LINHA):
        trecho = dados[inicio : inicio + BYTES_POR_LINHA]
        texto = "".join(chr(b) if 32 <= b < 127 else "." for b in trecho)  # noqa: PLR2004
        linhas.append(f"{inicio:06x}  {trecho.hex(' '):<47}  {texto}")
    return Previa(len(dados), hashlib.sha256(dados).hexdigest(), linhas)


@dataclass
class Resultado:
    """O que o painel do RX mostra depois de um ensaio."""

    prova: str
    perfil: str
    passou: bool
    veredito: str
    cartoes: dict[str, str]
    por_segundo: list[int] = field(default_factory=list)
    limites_banda_khz: list[float] = field(default_factory=list)
    recomendacao: str = ""
    arquivo_recebido: Path | None = None
    captura: Path | None = None


def _ler_json(caminho: Path) -> dict[str, Any]:
    if not caminho.is_file():
        return {}
    dados = json.loads(caminho.read_text(encoding="utf-8"))
    return dados if isinstance(dados, dict) else {}


def _veredito(resumo: dict[str, Any], c_n0: float | None) -> tuple[bool, str, str]:
    """Passou, a frase do veredito e a recomendação de perfil (só na prova A)."""
    per = resumo.get("per")
    if resumo.get("prova") == "a":
        frase = prova.criterio_prova_a(per, resumo.get("banda_99_khz"))
        taxa = config.perfil(str(resumo["perfil"])).taxa_bits
        _, recomendacao = prova.recomendar_perfil_a(resumo.get("ebn0_db"), taxa)
        return frase.startswith("PASSA"), frase, recomendacao
    pacotes = int(resumo.get("transmitidos") or resumo.get("pacotes_unicos") or 0)
    posicao = prova.Posicao(
        0.0,
        float(resumo.get("goodput_bps") or 0.0),
        1.0 if per is None else float(per),
        pacotes,
        None,
    )
    frase = "PASSA" if posicao.passou else "NÃO PASSA"
    criterio = f"{frase} (500 pacotes, 10 kbit/s, PER de até 1%)"
    if c_n0 is not None:
        criterio += f"; C/N0 de {c_n0:.1f} dB-Hz"
    return posicao.passou, criterio, ""


def _numero(valor: Any, formato: str, unidade: str = "") -> str:
    if valor is None:
        return "-"
    return f"{format(float(valor), formato)}{unidade}"


def ler_resultado(relatorio: Path) -> Resultado:
    """Junta o <nome>_resumo.json e o <captura>_rx.json de um ensaio num Resultado.

    Raises:
        FileNotFoundError: o resumo do ensaio não existe.
    """
    base = relatorio.with_name(relatorio.name.removesuffix("_relatorio.md"))
    resumo_arquivo = base.with_name(base.name + "_resumo.json")
    if not resumo_arquivo.is_file():
        raise FileNotFoundError(f"resumo não encontrado: {resumo_arquivo}")
    resumo = _ler_json(resumo_arquivo)
    captura = base.with_suffix(".npy")
    rx = _ler_json(base.with_name(base.name + "_rx.json"))
    medidas = rx.get("medidas_da_captura") or {}
    gravacao = (rx.get("gravacao") or {}).get("metadados") or {}
    perfil = config.perfil(str(resumo["perfil"]))
    ebn0 = resumo.get("ebn0_db")
    c_n0 = None if ebn0 is None else float(ebn0) + 10 * float(np.log10(perfil.taxa_bits))
    passou, veredito, recomendacao = _veredito(resumo, c_n0)
    pacotes = int(resumo.get("pacotes_unicos") or 0)
    distancia = resumo.get("distancia_m")
    cartoes = {
        "Pacotes recebidos": f"{pacotes:,}".replace(",", "."),
        "Bits úteis recebidos": f"{pacotes * TAMANHO_PAYLOAD * BITS_POR_BYTE:,}".replace(",", "."),
        "Goodput": _numero(float(resumo.get("goodput_bps") or 0.0) / 1e3, ".1f", " kbit/s"),
        "PER": "-" if resumo.get("per") is None else f"{100 * float(resumo['per']):.3f}%",
        "Eb/N0": _numero(ebn0, ".1f", " dB"),
        "C/N0": _numero(c_n0, ".1f", " dB-Hz"),
        "Banda a 99%": _numero(resumo.get("banda_99_khz"), ".1f", " kHz"),
        "Offset": _numero(resumo.get("offset_hz"), ".0f", " Hz"),
        "Nível no RTL": _numero(gravacao.get("nivel_eficaz_dbfs"), ".1f", " dBFS"),
        "Posição": str(resumo.get("posicao") or "-"),
        "Distância": "-" if distancia is None else f"{float(distancia):g} m",
        "Perfil": perfil.nome,
    }
    recebido = captura.with_name(captura.stem + "_arquivo.bin")
    por_segundo = (rx.get("sem_o_log_do_tx") or {}).get("pacotes_por_segundo") or []
    return Resultado(
        prova=str(resumo.get("prova")),
        perfil=perfil.nome,
        passou=passou,
        veredito=veredito,
        cartoes=cartoes,
        por_segundo=[int(v) for v in por_segundo],
        limites_banda_khz=[float(v) for v in medidas.get("banda_99_limites_khz") or []],
        recomendacao=recomendacao,
        arquivo_recebido=recebido if recebido.is_file() else None,
        captura=captura if captura.is_file() else None,
    )


def posicoes_da_pasta(pasta: Path) -> list[tuple[str, bool, float | None]]:
    """As posições da prova B gravadas na pasta: nome, se passou e a distância já dada."""
    linhas: list[tuple[str, bool, float | None]] = []
    for arquivo in sorted(pasta.glob("*_resumo.json"))[: prova.MAX_POSICOES]:
        r = _ler_json(arquivo)
        if r.get("prova") != "b":
            continue
        nome = str(r.get("posicao") or r.get("captura") or arquivo.stem)
        passou, _, _ = _veredito(r, None)
        distancia = r.get("distancia_m")
        linhas.append((nome, passou, None if distancia is None else float(distancia)))
    return linhas
