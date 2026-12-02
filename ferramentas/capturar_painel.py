"""Tira os prints do painel da prova para o relatório final (docs/figuras/painel/).

O painel precisa estar aberto (painel.bat). Cada print é uma página do painel aberta pelo
Edge (ou Chrome) em modo headless, com o papel (TX ou RX), a página e o ensaio pedidos no
endereço: o navegador não mexe nas preferências de quem está usando o painel.

Uso:
    python -m ferramentas.capturar_painel              as páginas fixas (início, arquivo,
                                                       provas, resultado, alcance)
    python -m ferramentas.capturar_painel --ao-vivo    durante uma transmissão ou gravação:
                                                       o cartão "No ar agora" (no PC do TX)
                                                       ou "Recebendo agora" (no PC do RX)
    python -m ferramentas.capturar_painel --porta 9000 --pasta dados/prova/20261203

Depois: python -m ferramentas.gerar_relatorio final
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from ferramentas.gerar_relatorio import NAVEGADORES, _esperar_arquivo
from sdrlink.registro import RAIZ

PASTA_PRINTS = RAIZ / "docs" / "figuras" / "painel"
LARGURA = 1440
TEMPO_DE_CARGA_MS = 9000  # tempo virtual para a página buscar os dados e desenhar
TEMPO_API_S = 10
TEMPO_POR_PRINT_S = 60


@dataclass(frozen=True)
class Print:
    """Uma página do painel: o arquivo, a página, o papel, a altura e o que mais pedir."""

    arquivo: str
    pagina: str
    papel: str
    altura: int
    extra: tuple[tuple[str, str], ...] = ()
    recorte: tuple[int, int] | None = None  # faixa vertical (em pixels) que vai ao relatório


def endereco(base: str, p: Print) -> str:
    """O endereço que abre o painel na página e no papel do print."""
    return f"{base}/?{urlencode((('papel', p.papel), *p.extra))}#{p.pagina}"


def melhor_ensaio(ensaios: list[dict[str, Any]], prova: str) -> str | None:
    """O ensaio de verdade (não simulado) que passou com o maior goodput, para o print."""
    bons = [
        e for e in ensaios
        if e["prova"] == prova and e["passou"] and not e["nome"].startswith(("simulado", "teste"))
    ]  # fmt: skip
    return max(bons, key=lambda e: e["goodput_kbps"])["relatorio"] if bons else None


def prints_fixos(ensaios: list[dict[str, Any]], pasta: str | None) -> list[Print]:
    """As páginas que entram no relatório sempre."""
    lista = [
        Print("painel_inicio.png", "inicio", "tx", 1000, recorte=(0, 760)),
        Print("painel_arquivo.png", "arquivo", "tx", 1500, recorte=(0, 1120)),
        Print("painel_prova_a_tx.png", "prova-a", "tx", 1700, recorte=(0, 1160)),
        Print("painel_prova_b_rx.png", "prova-b", "rx", 1900),
    ]
    melhor_a = melhor_ensaio(ensaios, "a")
    if melhor_a:
        lista.append(Print("painel_resultado_a.png", "resultados", "rx", 2300,
                           (("relatorio", melhor_a),), recorte=(190, 1580)))  # fmt: skip
    if pasta:
        lista.append(Print("painel_alcance.png", "alcance", "rx", 1300, (("pasta", pasta),)))
    return lista


def print_ao_vivo(tarefa: dict[str, Any] | None) -> Print:
    """O print do que está rodando agora: TX no ar ou RX decodificando.

    Raises:
        RuntimeError: nada rodando no painel.
    """
    if not tarefa or not tarefa.get("rodando"):
        raise RuntimeError("nada rodando no painel: rode durante a transmissão ou a gravação")
    pagina = "prova-b" if tarefa.get("perfil") == "prova-b" else "prova-a"
    if tarefa.get("tipo") == "tx":
        return Print("painel_tx_no_ar.png", pagina, "tx", 2000, recorte=(700, 1540))
    return Print("painel_rx_recebendo.png", pagina, "rx", 2000, recorte=(700, 1540))


def capturar(url: str, saida: Path, altura: int) -> None:
    """Abre o endereço no navegador headless e salva o print.

    Raises:
        RuntimeError: nenhum navegador ou o print não saiu.
    """
    navegador = next((n for n in NAVEGADORES if n.is_file()), None)
    if navegador is None:
        raise RuntimeError("Edge ou Chrome não encontrado para tirar o print")
    saida.parent.mkdir(parents=True, exist_ok=True)
    saida.unlink(missing_ok=True)
    # um perfil por print: um Edge travado não segura os prints seguintes (02/12)
    perfil = tempfile.mkdtemp(prefix="sdrlink_prints_")
    comando = [
        str(navegador), "--headless", "--disable-gpu", "--hide-scrollbars",
        f"--window-size={LARGURA},{altura}", f"--virtual-time-budget={TEMPO_DE_CARGA_MS}",
        f"--user-data-dir={perfil}", f"--screenshot={saida}", url,
    ]  # fmt: skip
    processo = subprocess.Popen(comando, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        processo.wait(timeout=TEMPO_POR_PRINT_S)
    except subprocess.TimeoutExpired:
        processo.kill()  # travou: o próximo print segue mesmo assim
        processo.wait()
    gerado = _esperar_arquivo(saida)
    shutil.rmtree(perfil, ignore_errors=True)
    if not gerado:
        raise RuntimeError(f"o navegador não gerou o print: {saida}")


def recortar(arquivo: Path, faixa: tuple[int, int]) -> None:
    """Deixa só a faixa vertical que interessa (o print inteiro fica alto demais no PDF)."""
    from PIL import Image  # noqa: PLC0415 (só quando recorta)

    with Image.open(arquivo) as imagem:
        topo, base = faixa
        parte = imagem.crop((0, topo, imagem.width, min(base, imagem.height)))
        parte.load()
    parte.save(arquivo)


def _api(base: str, rota: str) -> Any:
    with urllib.request.urlopen(base + rota, timeout=TEMPO_API_S) as r:  # noqa: S310 (painel local)
        return json.loads(r.read())


def main() -> int:
    """Tira os prints pedidos e diz onde ficaram."""
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--porta", type=int, default=8765)
    p.add_argument("--ao-vivo", action="store_true", help="só o print do que está rodando agora")
    p.add_argument("--pasta", help="pasta da prova B para o print do relatório de alcance")
    args = p.parse_args()
    base = f"http://127.0.0.1:{args.porta}"
    try:
        estado = _api(base, "/api/estado?desde=999999")
    except OSError:
        print(f"O painel não respondeu em {base}: abra o painel.bat e rode de novo.")
        return 1
    if args.ao_vivo:
        prints = [print_ao_vivo(estado.get("tarefa"))]
    else:
        prints = prints_fixos(_api(base, "/api/ensaios")["ensaios"], args.pasta)
    for item in prints:
        saida = PASTA_PRINTS / item.arquivo
        capturar(endereco(base, item), saida, item.altura)
        if item.recorte is not None:
            recortar(saida, item.recorte)
        print(f"Print: {saida.relative_to(RAIZ)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
