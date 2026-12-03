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
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from sdrlink import config, diagnostico, distancia, metricas, prova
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


_AVANCO = re.compile(r"^Decodificado ([\d.]+) de ([\d.]+) s: (\d+) pacotes certos")


def avanco_da_linha(linha: str) -> tuple[float, float, int] | None:
    """O avanço da decodificação numa linha do receber.py: segundos lidos, total e pacotes."""
    m = _AVANCO.match(linha.strip())
    return None if m is None else (float(m.group(1)), float(m.group(2)), int(m.group(3)))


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
    saida: Path | None = None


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
    saida = captura.with_name(captura.stem + "_saida.txt")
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
        saida=saida if saida.is_file() else None,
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


# ---------------------------------------------------------------------------
# Painel web (bloco 37): o que a página pede ao servidor
# ---------------------------------------------------------------------------

PONTOS_DO_ESPECTRO = 600
TRECHO_DO_ESPECTRO_S = 2.0
AMOSTRAS_POR_SEGMENTO = 4096
EXTENSOES_SERVIDAS = (".png", ".md", ".json", ".txt", ".bin", ".pdf")
MARCA_RECUPERADO = "_recuperado_"
PASTAS_DE_IMAGENS = (
    ("Provas e ensaios", "dados/prova"),
    ("Calibração", "dados/calibracao"),
    ("Figuras dos relatórios", "docs/figuras"),
)
MAX_IMAGENS_POR_GRUPO = 400
MAX_ENSAIOS = 500


def espectro_resumido(
    amostras: np.ndarray[Any, Any], taxa_sps: float, pontos: int = PONTOS_DO_ESPECTRO
) -> tuple[list[float], list[float]]:
    """Espectro (Welch) em dB, de −taxa/2 a +taxa/2, reduzido a `pontos` pelo máximo de cada faixa.

    O máximo (e não a média) preserva os picos estreitos, como os surtos de interferência.

    Raises:
        ValueError: amostras de menos ou taxa inválida.
    """
    from scipy import signal  # noqa: PLC0415 (só quem desenha espectro precisa)

    if taxa_sps <= 0 or len(amostras) < AMOSTRAS_POR_SEGMENTO // 4:
        raise ValueError("amostras de menos ou taxa inválida para o espectro")
    f, p = signal.welch(np.asarray(amostras), taxa_sps,
                        nperseg=min(AMOSTRAS_POR_SEGMENTO, len(amostras)),
                        return_onesided=False)  # fmt: skip
    f, p = np.fft.fftshift(f), np.fft.fftshift(p)
    grupos = max(1, len(f) // pontos)
    n = (len(f) // grupos) * grupos
    f_khz = f[:n].reshape(-1, grupos).mean(axis=1) / 1e3
    db = 10 * np.log10(p[:n].reshape(-1, grupos).max(axis=1) + 1e-20)
    return [round(float(v), 2) for v in f_khz], [round(float(v), 2) for v in db]


def espectro_da_captura(captura: Path, taxa_sps: float) -> tuple[list[float], list[float]]:
    """Espectro de um trecho do meio da gravação (onde o TX está no ar)."""
    x = np.load(captura, mmap_mode="r")
    meio = len(x) // 2
    trecho = np.asarray(
        x[max(0, meio - int(TRECHO_DO_ESPECTRO_S * taxa_sps) // 2) :][
            : int(TRECHO_DO_ESPECTRO_S * taxa_sps)
        ]
    )
    return espectro_resumido(trecho, taxa_sps)


def resultado_em_json(r: Resultado, raiz: Path) -> dict[str, Any]:
    """O Resultado no formato da página (caminhos relativos à raiz do repositório)."""
    previa = previa_do_arquivo(r.arquivo_recebido) if r.arquivo_recebido else None
    figura = None
    if r.captura is not None:
        candidata = r.captura.with_name(r.captura.stem + "_relatorio.png")
        figura = relativo(candidata, raiz) if candidata.is_file() else None
    return {
        "prova": r.prova,
        "perfil": r.perfil,
        "passou": r.passou,
        "veredito": r.veredito,
        "cartoes": r.cartoes,
        "por_segundo": r.por_segundo,
        "limites_banda_khz": r.limites_banda_khz,
        "recomendacao": r.recomendacao,
        "arquivo_recebido": relativo(r.arquivo_recebido, raiz) if r.arquivo_recebido else None,
        "figura": figura,
        "previa": None if previa is None else {
            "tamanho": previa.tamanho, "sha256": previa.sha256, "hexa": previa.hexa,
        },
    }  # fmt: skip


def relativo(caminho: Path, raiz: Path) -> str:
    """Caminho relativo à raiz com barras normais (o que a página usa nos links)."""
    return caminho.resolve().relative_to(raiz.resolve()).as_posix()


def caminho_seguro(raiz: Path, pedido: str) -> Path:
    """O arquivo pedido pela página, só se estiver dentro da raiz e tiver extensão permitida.

    O arquivo do professor recuperado no RX tem a extensão do original (qualquer uma) e
    também é servido, pelo nome: <captura>_recuperado_<nome do original>.

    Raises:
        PermissionError: fora da raiz ou extensão não permitida.
        FileNotFoundError: não existe.
    """
    caminho = (raiz / pedido).resolve()
    permitido = caminho.suffix.lower() in EXTENSOES_SERVIDAS or MARCA_RECUPERADO in caminho.name
    if not caminho.is_relative_to(raiz.resolve()) or not permitido:
        raise PermissionError(f"arquivo não permitido: {pedido}")
    if not caminho.is_file():
        raise FileNotFoundError(pedido)
    return caminho


def listar_ensaios(pasta_provas: Path, raiz: Path) -> list[dict[str, Any]]:
    """Todos os ensaios com resumo, do mais novo para o mais antigo, com o essencial de cada um."""
    resumos = sorted(pasta_provas.glob("*/*_resumo.json"), key=lambda c: c.stat().st_mtime,
                     reverse=True)[:MAX_ENSAIOS]  # fmt: skip
    ensaios = []
    for arquivo in resumos:
        r = _ler_json(arquivo)
        if r.get("prova") not in PERFIS_DA_PROVA or "perfil" not in r:
            continue
        passou, _, _ = _veredito(r, None) if _perfil_conhecido(r) else (False, "", "")
        relatorio = arquivo.with_name(arquivo.name.removesuffix("_resumo.json") + "_relatorio.md")
        ensaios.append({
            "relatorio": relativo(relatorio, raiz),
            "nome": arquivo.name.removesuffix("_resumo.json"),
            "pasta": arquivo.parent.name,
            "prova": r["prova"], "perfil": r["perfil"], "passou": passou,
            "goodput_kbps": round(float(r.get("goodput_bps") or 0.0) / 1e3, 1),
            "per": r.get("per"), "posicao": r.get("posicao"), "distancia_m": r.get("distancia_m"),
            "quando": arquivo.stat().st_mtime,
        })  # fmt: skip
    return ensaios


def _perfil_conhecido(resumo: dict[str, Any]) -> bool:
    try:
        config.perfil(str(resumo["perfil"]))
    except (KeyError, ValueError):
        return False
    return True


def listar_imagens(raiz: Path) -> list[dict[str, Any]]:
    """As figuras do projeto em grupos (provas, calibração, relatórios), as mais novas primeiro."""
    grupos = []
    for titulo, pasta in PASTAS_DE_IMAGENS:
        arquivos = sorted((raiz / pasta).rglob("*.png"), key=lambda c: c.stat().st_mtime,
                          reverse=True)[:MAX_IMAGENS_POR_GRUPO]  # fmt: skip
        grupos.append({
            "titulo": titulo,
            "imagens": [{"caminho": relativo(a, raiz), "nome": a.stem, "pasta": a.parent.name}
                        for a in arquivos],
        })  # fmt: skip
    return grupos


def correcao_da_linha(linha: str) -> int | None:
    """A correção que o calibrar_rtl.py achou, na linha "Correção total   : +88 ppm"."""
    texto = linha.strip()
    if not texto.startswith("Correção total"):
        return None
    numero = texto.split(":", 1)[1].strip().removesuffix("ppm").strip()
    return round(float(numero))


def aplicar_correcao_ppm(arquivo: Path, ppm: int, nota: str) -> None:
    """Troca o [calibracao].correcao_ppm do rtl.toml, guardando a correção anterior no histórico.

    Raises:
        ValueError: correção fora de ±200 ppm ou arquivo sem a chave.
    """
    if abs(ppm) > config.CORRECAO_MAXIMA_PPM:
        raise ValueError(f"correção de {ppm} ppm fora de ±{config.CORRECAO_MAXIMA_PPM}")
    linhas = arquivo.read_text(encoding="utf-8").splitlines()
    indice = next((i for i, linha in enumerate(linhas) if linha.startswith("correcao_ppm")), None)
    if indice is None:
        raise ValueError(f"{arquivo}: sem a linha correcao_ppm")
    anterior = linhas[indice]
    linhas[indice] = f"correcao_ppm = {ppm}  # {nota}"
    linhas.append(f"# Antes (trocada pelo painel): {anterior}")
    arquivo.write_text("\n".join(linhas) + "\n", encoding="utf-8", newline="\n")


def _c_n0_do_resumo(r: dict[str, Any]) -> float | None:
    """C/N0 em dB-Hz do resumo (Eb/N0 + 10 log10 da taxa de bits do perfil)."""
    ebn0 = r.get("ebn0_db")
    try:
        taxa = config.perfil(str(r.get("perfil"))).taxa_bits
    except (KeyError, ValueError):
        return None
    return None if ebn0 is None else float(ebn0) + 10 * float(np.log10(taxa))


def _resumos_da_pasta(pasta: Path) -> list[tuple[Path, dict[str, Any]]]:
    """Os resumos da pasta, do mais antigo para o mais novo."""
    arquivos = sorted(pasta.glob("*_resumo.json"), key=lambda c: c.stat().st_mtime)
    return [(c, _ler_json(c)) for c in arquivos[: prova.MAX_POSICOES]]


SEM_REGUA = (
    "falta a régua: informe a distância medida de outro ensaio desta pasta "
    "(outra posição da prova B ou a sala da prova A)"
)
SEM_SINAL = "o sinal ficou fraco demais para medir o Eb/N0"


def _estimativa(
    nome: str, c_n0: float | None, resumos: list[tuple[Path, dict[str, Any]]]
) -> tuple[dict[str, Any] | None, str | None]:
    """A distância estimada de um ensaio pela régua da mesma pasta, ou o motivo de não haver.

    A régua é outro ensaio com distância medida (nunca o próprio), do mesmo tipo: ensaio de
    verdade com ensaio de verdade, simulação com simulação.
    """
    if c_n0 is None:
        return None, SEM_SINAL
    simulado = nome.startswith("simulado")
    candidatos = [
        (c.name.removesuffix("_resumo.json"), _f(r.get("distancia_m")), _c_n0_do_resumo(r))
        for c, r in resumos
        if c.name.startswith("simulado") == simulado
    ]
    e = distancia.estimar(c_n0, distancia.escolher_referencia(candidatos, excluir=nome))
    return (None, SEM_REGUA) if e is None else (asdict(e), None)


def _f(valor: Any) -> float | None:
    return None if valor is None else float(valor)


def posicoes_detalhadas(pasta: Path, raiz: Path) -> dict[str, Any]:
    """As posições da prova B da pasta, com os números de cada uma e a maior distância validada.

    É o que a página da prova B mostra enquanto a equipe se afasta: cada posição gravada,
    se passou, e até onde o enlace já foi validado. Toda posição ganha a distância estimada
    pelo sinal (sdrlink/distancia.py), comparada com outro ensaio de distância medida; com a
    distância medida ao lado, dá para ver quanto a estimativa acerta (03/12, 142 m na trena).
    """
    resumos = _resumos_da_pasta(pasta)
    linhas: list[dict[str, Any]] = []
    for arquivo, r in resumos:
        if r.get("prova") != "b":
            continue
        passou, _, _ = _veredito(r, None)
        base = arquivo.name.removesuffix("_resumo.json")
        c_n0 = _c_n0_do_resumo(r)
        distancia_m = _f(r.get("distancia_m"))
        estimada, motivo = _estimativa(base, c_n0, resumos)
        linhas.append({
            "nome": str(r.get("posicao") or base),
            "passou": passou, "distancia_m": distancia_m,
            "goodput_kbps": round(float(r.get("goodput_bps") or 0.0) / 1e3, 2),
            "per": r.get("per"), "pacotes": r.get("pacotes_unicos"), "ebn0_db": r.get("ebn0_db"),
            "c_n0": None if c_n0 is None else round(c_n0, 1),
            "estimada": estimada, "motivo": motivo,
            "relatorio": relativo(arquivo.with_name(base + "_relatorio.md"), raiz),
        })  # fmt: skip
    validadas = [p["distancia_m"] for p in linhas if p["passou"] and p["distancia_m"] is not None]
    estimadas = [
        p["estimada"]["metros"]
        for p in linhas
        if p["passou"] and p["estimada"] and p["distancia_m"] is None
    ]
    return {
        "posicoes": linhas,
        "maior_distancia_m": max(validadas, default=None),
        "maior_estimada_m": max(estimadas, default=None),
    }


def distancia_do_ensaio(relatorio: Path) -> dict[str, Any] | None:
    """A distância medida (se informada), a estimada pelo sinal e o motivo de não haver estimada.

    None se o ensaio não tem resumo.
    """
    base = relatorio.name.removesuffix("_relatorio.md")
    resumos = _resumos_da_pasta(relatorio.parent)
    este = next((r for c, r in resumos if c.name == base + "_resumo.json"), None)
    if este is None:
        return None
    estimada, motivo = _estimativa(base, _c_n0_do_resumo(este), resumos)
    return {"medida": _f(este.get("distancia_m")), "estimada": estimada, "motivo": motivo}


def gravar_distancia(relatorio: Path, distancia_m: float | None) -> None:
    """Grava no resumo do ensaio a distância medida depois (trena, passos, mapa), ou apaga.

    Antes de 03/12 a distância digitada no relatório de alcance só ia para o gráfico e as
    estimativas nunca a viam.

    Raises:
        FileNotFoundError: o ensaio não tem resumo.
        ValueError: distância negativa.
    """
    if distancia_m is not None and distancia_m < 0:
        raise ValueError(f"distância negativa: {distancia_m}")
    arquivo = relatorio.with_name(relatorio.name.removesuffix("_relatorio.md") + "_resumo.json")
    if not arquivo.is_file():
        raise FileNotFoundError(f"resumo não encontrado: {arquivo}")
    resumo = _ler_json(arquivo)
    resumo["distancia_m"] = distancia_m
    quando = arquivo.stat()
    arquivo.write_text(json.dumps(resumo, ensure_ascii=False, indent=2), encoding="utf-8")
    # a hora do arquivo é a ordem das posições: gravar a distância não pode mudá-la
    os.utime(arquivo, ns=(quando.st_atime_ns, quando.st_mtime_ns))


def proxima_posicao(nomes: list[str]) -> str:
    """O nome da próxima posição (P1, P2, P3...) depois das já gravadas."""
    numeros = [int(n[1:]) for n in nomes if len(n) > 1 and n[0] in "Pp" and n[1:].isdigit()]
    return f"P{max(numeros, default=0) + 1}"


# ---------------------------------------------------------------------------
# Arquivo do professor (bloco 39): uma pasta só para ele, em qualquer formato
# ---------------------------------------------------------------------------

PASTA_DO_PROFESSOR = "arquivo_do_professor"
LEIA_ME = "LEIA-ME.md"
MAX_ARQUIVO_BYTES = 256 * 2**20  # bem acima de qualquer arquivo de prova
CARACTERES_DA_PREVIA = 2000
FRACAO_IMPRIMIVEL = 0.95
PERFIS_DOS_TEMPOS = ("prova-a-8psk", "prova-a", "prova-a-fec", "prova-b")
NOMES_DOS_PERFIS = {
    "prova-a-8psk": "8-PSK", "prova-a": "DQPSK", "prova-a-fec": "DQPSK + FEC",
    "prova-b": "DBPSK + FEC (prova B)",
}  # fmt: skip
_PROIBIDOS_NO_NOME = set('<>:"/\\|?*')


def nome_seguro(nome: str) -> str:
    """Um nome de arquivo que só pode cair dentro da pasta do professor.

    Tira pastas do caminho, caracteres que o Windows recusa e pontos ou espaços nas pontas.

    Raises:
        ValueError: não sobrou nome (ou é o LEIA-ME da pasta).
    """
    base = nome.replace("\\", "/").rsplit("/", 1)[-1]
    limpo = "".join(c for c in base if c not in _PROIBIDOS_NO_NOME and ord(c) >= 32).strip(" .")  # noqa: PLR2004
    if not limpo or limpo == LEIA_ME:
        raise ValueError(f"nome de arquivo inválido: {nome!r}")
    return limpo


def texto_legivel(dados: bytes) -> str | None:
    """O conteúdo como texto, se ele for texto (UTF-8 e quase tudo imprimível); senão None."""
    try:
        texto = dados.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not texto:
        return None
    imprimiveis = sum(1 for c in texto if c.isprintable() or c in "\n\r\t")
    return texto if imprimiveis / len(texto) >= FRACAO_IMPRIMIVEL else None


def tipo_do_conteudo(nome: str, dados: bytes) -> str:
    """Como o TX vai ler o arquivo: payloads do enunciado, texto ou binário."""
    if nome.lower().endswith(".txt") and prova.e_payloads_em_hexa(dados):
        return "payloads em hexadecimal (formato do enunciado)"
    return "texto" if texto_legivel(dados) is not None else "binário"


def tempos_por_perfil(pacotes: int) -> list[dict[str, Any]]:
    """Para cada perfil: quanto tempo o arquivo leva no ar e quanto dele cabe nos 60 s.

    Raises:
        ValueError: nenhum pacote.
    """
    if pacotes <= 0:
        raise ValueError("arquivo sem pacotes")
    linhas = []
    for perfil in PERFIS_DOS_TEMPOS:
        cabem = diagnostico.pacotes_na_janela(perfil, DURACAO_PROVA_S)
        bits = cabem * TAMANHO_PAYLOAD * BITS_POR_BYTE
        linhas.append({
            "perfil": perfil, "nome": NOMES_DOS_PERFIS[perfil],
            "goodput_kbps": round(bits / DURACAO_PROVA_S / 1e3, 1),
            "envio_s": round(pacotes / cabem * DURACAO_PROVA_S, 2),
            "voltas_em_60_s": round(cabem / pacotes, 1),
            "fracao_em_60_s": round(min(1.0, cabem / pacotes), 4),
        })  # fmt: skip
    return linhas


def descrever_arquivo(caminho: Path) -> dict[str, Any]:
    """Tudo o que a página mostra do arquivo do professor antes de transmitir.

    Raises:
        FileNotFoundError: o arquivo não existe.
        ValueError: arquivo vazio.
    """
    dados = caminho.read_bytes()
    payloads, aviso = prova.ler_arquivo(caminho)
    texto = texto_legivel(dados)
    return {
        "nome": caminho.name, "caminho": str(caminho), "tamanho": len(dados),
        "pacotes": len(payloads), "tipo": tipo_do_conteudo(caminho.name, dados),
        "aviso": aviso, "sha256": hashlib.sha256(dados).hexdigest(),
        "texto": None if texto is None else texto[:CARACTERES_DA_PREVIA],
        "hexa": previa_do_arquivo(caminho).hexa if texto is None else [],
        "tempos": tempos_por_perfil(len(payloads)),
    }  # fmt: skip


def listar_arquivos_do_professor(pasta: Path) -> list[dict[str, Any]]:
    """Os arquivos da pasta do professor, do mais novo para o mais velho (sem o LEIA-ME)."""
    if not pasta.is_dir():
        return []
    arquivos = [
        c for c in pasta.iterdir()
        if c.is_file() and c.name != LEIA_ME and not c.name.startswith(".")
    ]  # fmt: skip
    arquivos.sort(key=lambda c: c.stat().st_mtime, reverse=True)
    return [
        {"nome": c.name, "caminho": str(c), "tamanho": c.stat().st_size,
         "pacotes": -(-c.stat().st_size // TAMANHO_PAYLOAD), "modificado": c.stat().st_mtime}
        for c in arquivos
    ]  # fmt: skip


def guardar_arquivo_do_professor(pasta: Path, nome: str, dados: bytes) -> Path:
    """Grava o arquivo na pasta do professor (substitui um de mesmo nome).

    Raises:
        ValueError: nome inválido, arquivo vazio ou grande demais.
    """
    if not dados:
        raise ValueError("arquivo vazio")
    if len(dados) > MAX_ARQUIVO_BYTES:
        raise ValueError(f"arquivo grande demais: {len(dados)} bytes")
    pasta.mkdir(parents=True, exist_ok=True)
    destino = pasta / nome_seguro(nome)
    destino.write_bytes(dados)
    return destino


def conferir_recebido(saida_rx: Path, pasta_professor: Path) -> dict[str, Any] | None:
    """O arquivo do professor refeito com o que o RX recebeu, conferido com a cópia da pasta.

    O RX acha sozinho qual arquivo da pasta foi transmitido (o que mais bate com os
    pacotes), refaz o arquivo com o que veio pelo ar e grava ao lado da captura como
    <captura>_recuperado_<nome do original>. None se nenhum arquivo da pasta bate.
    """
    pacotes, _ = prova.so_os_da_prova(metricas.ler_pacotes(saida_rx))
    if not pacotes:
        return None
    melhor: tuple[int, Path, list[bytes]] | None = None
    for item in listar_arquivos_do_professor(pasta_professor):
        caminho = Path(item["caminho"])
        try:
            original, _ = prova.ler_arquivo(caminho)
        except (OSError, ValueError):
            continue
        pontos = prova.aderencia(pacotes, original)
        if pontos and (melhor is None or pontos > melhor[0]):
            melhor = (pontos, caminho, original)
    if melhor is None:
        return None
    _, caminho, original = melhor
    r = prova.recuperar(pacotes, original)
    dados_originais = caminho.read_bytes()
    if caminho.suffix.lower() == ".txt" and prova.e_payloads_em_hexa(dados_originais):
        refeito = "".join(p.hex() + "\n" for p in r.payloads).encode("ascii")
    else:
        refeito = b"".join(r.payloads)[: len(dados_originais)]
    stem = saida_rx.name.removesuffix("_saida.txt")
    destino = saida_rx.with_name(stem + MARCA_RECUPERADO + caminho.name)
    destino.write_bytes(refeito)
    texto = texto_legivel(refeito)
    return {
        "original": caminho.name, "pedacos": r.pedacos, "recebidos": r.recebidos,
        "iguais": r.iguais, "identico": r.identico,
        "percentual": round(100 * r.iguais / r.pedacos, 2),
        "sha256": hashlib.sha256(refeito).hexdigest(),
        "sha256_original": hashlib.sha256(dados_originais).hexdigest(),
        "arquivo": destino,
        "texto": None if texto is None else texto[:CARACTERES_DA_PREVIA],
    }  # fmt: skip


# ---------------------------------------------------------------------------
# Diagnóstico (bloco 40): por que passou ou não, e o que mudou desde o último que passou
# ---------------------------------------------------------------------------


def medidas_do_ensaio(relatorio: Path) -> diagnostico.Medidas:
    """Os números do ensaio para o diagnóstico (resumo e registro do RX).

    Raises:
        FileNotFoundError: o resumo do ensaio não existe.
    """
    base = relatorio.with_name(relatorio.name.removesuffix("_relatorio.md"))
    resumo_arquivo = base.with_name(base.name + "_resumo.json")
    if not resumo_arquivo.is_file():
        raise FileNotFoundError(f"resumo não encontrado: {resumo_arquivo}")
    resumo = _ler_json(resumo_arquivo)
    rx = _ler_json(base.with_name(base.name + "_rx.json"))
    return diagnostico.Medidas.do_ensaio(base.name, resumo, rx)


def ultimo_que_passou(
    relatorio: Path, pasta_provas: Path, raiz: Path
) -> tuple[str, diagnostico.Medidas] | None:
    """O ensaio anterior mais recente da mesma prova e do mesmo perfil que passou.

    Um ensaio de verdade só se compara com outro de verdade (não com uma simulação).
    """
    atual = relativo(relatorio, raiz)
    ensaios = listar_ensaios(pasta_provas, raiz)
    este = next((e for e in ensaios if e["relatorio"] == atual), None)
    if este is None:
        return None
    simulado = este["nome"].startswith("simulado")
    for e in ensaios:
        if (e["quando"] < este["quando"] and e["passou"] and e["prova"] == este["prova"]
                and e["perfil"] == este["perfil"]
                and e["nome"].startswith("simulado") == simulado):  # fmt: skip
            try:
                return e["nome"], medidas_do_ensaio(raiz / e["relatorio"])
            except (OSError, ValueError, KeyError):
                continue
    return None


def diagnostico_do_ensaio(relatorio: Path, pasta_provas: Path, raiz: Path) -> dict[str, Any]:
    """O diagnóstico completo de um ensaio, no formato da página."""
    medidas = medidas_do_ensaio(relatorio)
    resultado = ler_resultado(relatorio)
    anterior = ultimo_que_passou(relatorio, pasta_provas, raiz)
    saida = diagnostico.diagnosticar(
        medidas, None if anterior is None else anterior[1], resultado.passou
    )
    saida["comparado_com"] = None if anterior is None else anterior[0]
    return saida


# ---------------------------------------------------------------------------
# No ar agora (bloco 41): o trecho do arquivo que o TX está transmitindo
# ---------------------------------------------------------------------------

TRECHOS_ANTES = 2
TRECHOS_DEPOIS = 3
BYTES_PARA_O_TIPO = 4096
_PAYLOADS: dict[tuple[str, float], list[bytes]] = {}


def _payloads(caminho: Path) -> list[bytes]:
    """Os payloads do arquivo, lidos uma vez por versão (a página pede várias vezes por segundo)."""
    chave = (str(caminho), caminho.stat().st_mtime)
    if chave not in _PAYLOADS:
        _PAYLOADS.clear()
        _PAYLOADS[chave] = prova.ler_arquivo(caminho)[0]
    return _PAYLOADS[chave]


def trecho_no_ar(caminho: Path, enviados: int) -> dict[str, Any]:
    """Os pacotes em volta do que está no ar, depois de `enviados` pacotes.

    O TX numera do 0 e repete o arquivo em ciclo: o pacote `enviados` leva o pedaço
    `enviados mod N`, na volta `enviados // N + 1`. Para um texto, cada pedaço vem como
    texto (um caractere cortado na emenda de dois pedaços vira "?"); para o resto, em
    hexadecimal.

    Raises:
        FileNotFoundError: o arquivo não existe.
        ValueError: arquivo vazio ou `enviados` negativo.
    """
    if enviados < 0:
        raise ValueError(f"pacotes enviados negativos: {enviados}")
    payloads = _payloads(caminho)
    n = len(payloads)
    atual = enviados % n
    with caminho.open("rb") as arquivo:
        comeco = arquivo.read(BYTES_PARA_O_TIPO)
    # o corte pode cair no meio de um caractere de até 4 bytes: tenta sem as pontas
    e_texto = any(
        tipo_do_conteudo(caminho.name, comeco[: len(comeco) - k]) == "texto" for k in range(4)
    )
    trechos = []
    for indice in range(atual - TRECHOS_ANTES, atual + TRECHOS_DEPOIS + 1):
        if 0 <= indice < n:
            p = payloads[indice]
            trechos.append({
                "indice": indice,
                "texto": p.rstrip(b"\0").decode("utf-8", errors="replace") if e_texto else None,
                "hexa": [p[k : k + BYTES_POR_LINHA].hex(" ")
                         for k in range(0, len(p), BYTES_POR_LINHA)],
            })  # fmt: skip
    return {"pacotes": n, "atual": atual, "volta": enviados // n + 1, "texto": e_texto,
            "trechos": trechos}  # fmt: skip


# ---------------------------------------------------------------------------
# Espaço em disco (bloco 50): as gravações de ensaios já decodificados
# ---------------------------------------------------------------------------


def gravacoes_decodificadas(pasta_provas: Path) -> list[Path]:
    """As gravações (.npy) que já têm resultado: o <captura>_resumo.json existe ao lado.

    Cada gravação de 70 s ocupa cerca de 1,1 GB. Depois de decodificada, o resultado
    (resumo, registro, relatório com o espectro, saída e arquivo remontado) não depende
    mais dela; ela só serve para reprocessar com outro perfil.
    """
    return sorted(
        c for c in pasta_provas.glob("*/*.npy")
        if c.with_name(c.stem + "_resumo.json").is_file()
    )  # fmt: skip


def espaco_das_gravacoes(pasta_provas: Path, hoje: str) -> dict[str, Any]:
    """Quantas gravações decodificadas há e quanto ocupam, separando as da pasta de hoje."""
    gravacoes = gravacoes_decodificadas(pasta_provas)
    de_hoje = [c for c in gravacoes if c.parent.name == hoje]
    return {
        "gravacoes": len(gravacoes),
        "bytes": sum(c.stat().st_size for c in gravacoes),
        "de_hoje": len(de_hoje),
        "bytes_de_hoje": sum(c.stat().st_size for c in de_hoje),
    }


def liberar_espaco(pasta_provas: Path, hoje: str, incluir_hoje: bool) -> dict[str, int]:
    """Apaga as gravações decodificadas (as de hoje só com `incluir_hoje`).

    Os resultados ficam; o que se perde é poder reprocessar a gravação.
    """
    apagadas, liberados = 0, 0
    for c in gravacoes_decodificadas(pasta_provas):
        if c.parent.name == hoje and not incluir_hoje:
            continue
        liberados += c.stat().st_size
        c.unlink()
        apagadas += 1
    return {"apagadas": apagadas, "bytes": liberados}
