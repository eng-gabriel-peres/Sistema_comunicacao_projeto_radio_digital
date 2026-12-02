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


# ---------------------------------------------------------------------------
# Painel web (bloco 37): o que a página pede ao servidor
# ---------------------------------------------------------------------------

PONTOS_DO_ESPECTRO = 600
TRECHO_DO_ESPECTRO_S = 2.0
AMOSTRAS_POR_SEGMENTO = 4096
EXTENSOES_SERVIDAS = (".png", ".md", ".json", ".txt", ".bin", ".pdf")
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

    Raises:
        PermissionError: fora da raiz ou extensão não permitida.
        FileNotFoundError: não existe.
    """
    caminho = (raiz / pedido).resolve()
    if (
        not caminho.is_relative_to(raiz.resolve())
        or caminho.suffix.lower() not in EXTENSOES_SERVIDAS
    ):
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


def posicoes_detalhadas(pasta: Path, raiz: Path) -> dict[str, Any]:
    """As posições da prova B da pasta, com os números de cada uma e a maior distância validada.

    É o que a página da prova B mostra enquanto a equipe se afasta: cada posição gravada,
    se passou, e até onde o enlace já foi validado.
    """
    linhas = []
    for arquivo in sorted(pasta.glob("*_resumo.json"), key=lambda c: c.stat().st_mtime)[
        : prova.MAX_POSICOES
    ]:
        r = _ler_json(arquivo)
        if r.get("prova") != "b":
            continue
        passou, _, _ = _veredito(r, None)
        distancia = r.get("distancia_m")
        relatorio = arquivo.with_name(arquivo.name.removesuffix("_resumo.json") + "_relatorio.md")
        linhas.append({
            "nome": str(r.get("posicao") or arquivo.name.removesuffix("_resumo.json")),
            "passou": passou, "distancia_m": None if distancia is None else float(distancia),
            "goodput_kbps": round(float(r.get("goodput_bps") or 0.0) / 1e3, 2),
            "per": r.get("per"), "pacotes": r.get("pacotes_unicos"), "ebn0_db": r.get("ebn0_db"),
            "relatorio": relativo(relatorio, raiz),
        })  # fmt: skip
    validadas = [p["distancia_m"] for p in linhas if p["passou"] and p["distancia_m"] is not None]
    return {"posicoes": linhas, "maior_distancia_m": max(validadas, default=None)}


def proxima_posicao(nomes: list[str]) -> str:
    """O nome da próxima posição (P1, P2, P3...) depois das já gravadas."""
    numeros = [int(n[1:]) for n in nomes if len(n) > 1 and n[0] in "Pp" and n[1:].isdigit()]
    return f"P{max(numeros, default=0) + 1}"
