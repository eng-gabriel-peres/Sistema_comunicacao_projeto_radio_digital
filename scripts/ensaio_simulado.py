"""Ensaio simulado, sem rádio: o TX de verdade gera o sinal, o canal soma ruído e o RX decodifica.

Uso (o painel chama este script no modo "sem rádio"):
    python scripts/ensaio_simulado.py <arquivo> --prova a --perfil prova-a-8psk --ebn0-db 22
    python scripts/ensaio_simulado.py <arquivo> --prova b --posicao P1 --distancia-m 40

Serve para conferir o painel e o fluxo inteiro sem o Pluto e o RTL, e para mostrar ao
professor o que acontece com cada perfil quando o sinal enfraquece. O sinal é o mesmo do
transmitir.py; o canal tem o offset de frequência medido no ar (1,4 kHz), 0,5 s só de
ruído antes e depois (o RX mede o ruído ali) e ruído branco no Eb/N0 pedido. Os arquivos
ficam na pasta da prova com o prefixo "simulado_", e o resultado sai pelo prova_rx.py.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

from sdrlink import canal, config, painel
from sdrlink.registro import carimbo_de_tempo

RAIZ = Path(__file__).resolve().parents[1]
OFFSET_HZ = 1400.0  # offset residual medido no ar em 04/11 (achado A18)
SILENCIO_S = 0.5
DURACAO_PADRAO_S = 10.0  # prova B: 50 s, para passar dos 500 pacotes
SEMENTE = 2026
BLOCO_DO_CANAL = 2**22  # amostras por vez: 60 s da prova inteira não cabem na memória de uma vez


def _argumentos() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("arquivo", type=Path)
    p.add_argument("--prova", choices=sorted(painel.PERFIS_DA_PROVA), required=True)
    p.add_argument("--perfil", default=None)
    p.add_argument("--ebn0-db", type=float, default=20.0, help="Eb/N0 no ar, por bit")
    p.add_argument("--duracao-s", type=float, default=DURACAO_PADRAO_S)
    p.add_argument("--posicao", default=None)
    p.add_argument("--distancia-m", type=float, default=None)
    p.add_argument("--pasta", type=Path, default=None)
    args = p.parse_args()
    args.perfil = args.perfil or painel.PERFIL_PADRAO[args.prova]
    if args.perfil not in painel.PERFIS_DA_PROVA[args.prova]:
        p.error(f"o perfil {args.perfil} não é da prova {args.prova.upper()}")
    if not args.arquivo.is_file():
        p.error(f"arquivo não encontrado: {args.arquivo}")
    return args


def _rodar(script: str, *argumentos: str) -> str:
    """Roda um script do projeto, repassa a saída e devolve o texto dela."""
    r = subprocess.run(  # noqa: S603 (só os scripts do projeto)
        [sys.executable, str(RAIZ / "scripts" / script), *argumentos],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )  # fmt: skip
    print(r.stdout.strip(), flush=True)
    if r.returncode != 0:
        raise SystemExit(f"{script} falhou:\n{r.stderr.strip()[-2000:]}")
    return r.stdout


def canal_do_ensaio(limpo: np.ndarray, perfil: config.Perfil, ebn0_db: float) -> np.ndarray:
    """Silêncio antes e depois, offset de frequência e ruído branco no Eb/N0 pedido.

    Feito em blocos: o ruído tem a mesma potência em todos (calculada uma vez, no sinal
    limpo) e a fase do offset continua de um bloco para o outro.
    """
    silencio = int(SILENCIO_S * perfil.taxa_sps)
    total = len(limpo) + 2 * silencio
    potencia = float(np.mean(np.abs(limpo[:: max(1, len(limpo) // 2**20)]) ** 2))
    amostras_por_bit = perfil.taxa_sps / perfil.taxa_bits
    desvio = np.sqrt(potencia * amostras_por_bit / 10 ** (ebn0_db / 10) / 2)
    rng = np.random.default_rng(SEMENTE)
    saida = np.empty(total, dtype=np.complex64)
    for inicio in range(0, total, BLOCO_DO_CANAL):
        fim = min(total, inicio + BLOCO_DO_CANAL)
        bloco = np.zeros(fim - inicio, dtype=np.complex128)
        a, b = max(inicio, silencio), min(fim, silencio + len(limpo))
        if a < b:
            bloco[a - inicio : b - inicio] = limpo[a - silencio : b - silencio]
        fase = 2 * np.pi * OFFSET_HZ * inicio / perfil.taxa_sps
        bloco = canal.girar(bloco, OFFSET_HZ, perfil.taxa_sps, fase_rad=fase)
        ruido = rng.standard_normal(len(bloco)) + 1j * rng.standard_normal(len(bloco))
        saida[inicio:fim] = bloco + desvio * ruido
    return saida


def main() -> int:
    """Gera, passa pelo canal e decodifica."""
    args = _argumentos()
    perfil = config.perfil(args.perfil)
    pasta = args.pasta or RAIZ / "dados" / "prova" / datetime.now().strftime("%Y%m%d")
    pasta.mkdir(parents=True, exist_ok=True)
    nome = f"simulado_{args.prova}" + (f"_{args.posicao}" if args.posicao else "")
    limpo = pasta / f"{nome}_limpo_{carimbo_de_tempo()}.npy"
    print(f"Simulando a prova {args.prova.upper()} com {perfil.nome}, Eb/N0 de "
          f"{args.ebn0_db:g} dB, {args.duracao_s:g} s (sem rádio)", flush=True)  # fmt: skip
    print("Gerando o sinal do TX...", flush=True)
    saida_tx = _rodar("transmitir.py", str(args.arquivo), "--perfil", perfil.nome,
                      "--duracao-s", f"{args.duracao_s:g}", "--repetir", "--simular", str(limpo),
                      "--pasta", str(pasta))  # fmt: skip
    log_tx = next(linha.split(":", 1)[1].strip() for linha in saida_tx.splitlines()
                  if linha.startswith("Log do TX:"))  # fmt: skip
    captura = pasta / f"{nome}_{carimbo_de_tempo()}.npy"
    np.save(captura, canal_do_ensaio(np.load(limpo), perfil, args.ebn0_db))
    limpo.unlink()
    extra = ["--posicao", args.posicao] if args.posicao else []
    extra += ["--distancia-m", f"{args.distancia_m:g}"] if args.distancia_m is not None else []
    _rodar(
        "prova_rx.py", "--prova", args.prova, "--perfil", perfil.nome, "--captura", str(captura),
        "--janela-s", f"{args.duracao_s:g}", "--log-tx", log_tx, "--pasta", str(pasta), *extra,
    )  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())
