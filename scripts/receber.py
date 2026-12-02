"""Processa uma captura IQ gravada: acha todos os quadros e grava o arquivo de saída da prova.

Saídas, ao lado da captura (ou na pasta --pasta):
    <nome>_saida.txt  uma linha por pacote aceito: "sequência<TAB>payload em hexadecimal"
    <nome>_rx.json    parâmetros, versão do código e números da recepção (seção 7 do enunciado)

O registro traz também a banda a 99% e o Eb/N0 medidos na captura, quando há pelo
menos 0,2 s de ruído antes do primeiro quadro (comece a gravar antes do TX), e,
com --ber, a BER com sequência conhecida (o TX precisa usar os payloads de
scripts/gerar_payloads.py --conhecidos).

Uso, com o mesmo perfil do TX (configs/perfis.toml) ou com os parâmetros soltos:
    python scripts/receber.py dados/capturas/<captura>.npy --perfil prova-a [--ber]
    python scripts/receber.py dados/capturas/<captura>.npy --modulacao dbpsk --pulso rrc \
        --taxa-bits 256e3 --deslocamento-hz 250e3 [--ber]

Requisitos: RX-01, RX-03 (arquivo de saída), MET-02 a MET-05; processa dentro dos 10 min.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np

from sdrlink import medicao, metricas, prova, quadro, receptor, transmissor
from sdrlink.config import Perfil, argumentos_de_enlace, perfil_dos_argumentos
from sdrlink.hw.rtl_rx import aviso_de_nivel
from sdrlink.receptor import ConfigReceptor
from sdrlink.registro import salvar_json, versao_do_codigo


def _argumentos() -> tuple[argparse.Namespace, Perfil]:
    """Lê os parâmetros da linha de comando."""
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("captura", type=Path, help="arquivo .npy (complex64) gravado pelo gravar_iq.py")
    argumentos_de_enlace(p)
    p.add_argument(
        "--limiar", type=float, default=None, help="padrão: o do perfil (0,5; 0,4 no prova-b)"
    )
    p.add_argument("--offset-max-hz", type=float, default=receptor.OFFSET_MAX_PADRAO_HZ)
    p.add_argument("--pasta", type=Path, default=None, help="padrão: a pasta da captura")
    p.add_argument(
        "--ber", action="store_true", help="mede a BER (payloads com sequência conhecida)"
    )
    p.add_argument(
        "--janela-s", type=float, default=60.0, help="janela da prova, para o goodput estimado"
    )
    args = p.parse_args()
    return args, perfil_dos_argumentos(p, args)


TOLERANCIA_FREQUENCIA_HZ = 1.0


def _gravacao(captura: Path, perfil: Perfil) -> dict[str, object]:
    """Metadados da gravação (o JSON que o gravar_iq.py deixa ao lado da captura).

    O enunciado (seção 7) pede o ganho do RX e os parâmetros no registro do ensaio:
    eles vêm daqui. Avisa se a captura foi gravada com outro centro ou outra taxa que
    não os do perfil, ou com amostras saturadas.
    """
    arquivo = captura.with_suffix(".json")
    if not arquivo.exists():
        return {"encontrada": False, "arquivo": arquivo.name}
    metadados = json.loads(arquivo.read_text(encoding="utf-8"))
    avisos = []
    centro, taxa = metadados.get("centro_hz"), metadados.get("taxa_sps")
    if isinstance(centro, int | float) and abs(centro - perfil.lo_hz) > TOLERANCIA_FREQUENCIA_HZ:
        avisos.append(
            f"gravada com centro em {centro / 1e6:.6f} MHz; "
            f"o perfil usa LO em {perfil.lo_hz / 1e6:.6f} MHz"
        )
    if isinstance(taxa, int | float) and abs(taxa - perfil.taxa_sps) > TOLERANCIA_FREQUENCIA_HZ:
        avisos.append(
            f"gravada a {taxa / 1e6:.4f} MS/s; o perfil usa {perfil.taxa_sps / 1e6:.4f} MS/s"
        )
    saturada = metadados.get("fracao_saturada")
    if isinstance(saturada, int | float) and saturada > 0:
        avisos.append(f"{100 * saturada:.3f}% das amostras saturadas: baixar o ganho do RX")
    nivel = metadados.get("nivel_eficaz_dbfs")
    aviso_nivel = aviso_de_nivel(float(nivel)) if isinstance(nivel, int | float) else None
    if aviso_nivel:
        avisos.append(aviso_nivel)
    for aviso in avisos:
        print(f"AVISO: {aviso}")
    return {"encontrada": True, "arquivo": arquivo.name, "metadados": metadados, "avisos": avisos}


def _resumo_sem_log(
    deteccoes: list[receptor.Deteccao], taxa_sps: float, janela_s: float
) -> dict[str, object] | None:
    """O que o RX sabe sem o log do TX: únicos, buracos de sequência e goodput estimado."""
    primeiros: dict[int, tuple[quadro.Pacote, float]] = {}
    for d in deteccoes:
        if d.pacote is not None:
            primeiros.setdefault(d.pacote.sequencia, (d.pacote, d.inicio / taxa_sps))
    if not primeiros:
        return None
    r = prova.resumo_da_recepcao(
        [p for p, _ in primeiros.values()], [t for _, t in primeiros.values()], janela_s
    )
    return {
        "pacotes_unicos": r.unicos,
        "sequencias": [r.primeira, r.ultima],
        "buracos_de_sequencia": r.buracos,
        "per_estimada": round(r.per_estimada, 5),
        "goodput_estimado_bps": round(r.goodput_bps, 1),
        "janela_s": janela_s,
        "pacotes_por_segundo": r.por_segundo,
    }


def _mostrar_medidas(medidas: dict[str, object]) -> None:
    """Banda e Eb/N0 medidos na captura, com aviso se a banda não for confiável."""
    if not medidas.get("medido"):
        return
    print(f"Banda a 99%: {medidas['banda_99_khz']} kHz; Eb/N0: {medidas['ebn0_estimado_db']} dB")
    if not medidas.get("banda_99_confiavel", True):
        snr = medidas["snr_na_captura_db"]
        print(
            f"AVISO: banda não confiável (SNR na captura de {snr} dB): "
            "medir a banda numa posição com mais sinal"
        )


def _avisar_avanco(taxa_sps: float) -> Callable[[int, int, int], None]:
    """Imprime o avanço a cada bloco decodificado (o painel lê e mostra ao vivo)."""

    def avancou(lidas: int, total: int, certos: int) -> None:
        print(
            f"Decodificado {lidas / taxa_sps:.1f} de {total / taxa_sps:.1f} s: "
            f"{certos} pacotes certos",
            flush=True,
        )

    return avancou


def main() -> int:
    """Lê a captura, recebe e grava a saída e o registro."""
    args, perfil = _argumentos()
    modem = perfil.modem()
    config = ConfigReceptor(
        modem,
        perfil.taxa_sps,
        perfil.deslocamento_hz,
        perfil.limiar if args.limiar is None else args.limiar,
        args.offset_max_hz,
        args.ber,
        perfil.fec,
    )
    amostras = np.load(args.captura, mmap_mode="r")  # 60 s a 2,048 MS/s = 1 GB: lê por blocos
    inicio = time.time()
    deteccoes = receptor.receber(amostras, config, ao_avancar=_avisar_avanco(perfil.taxa_sps))
    tempo = time.time() - inicio
    periodo = transmissor.amostras_por_quadro(
        modem, fec=perfil.fec, emendar_caudas=perfil.emendar_caudas
    )
    medidas: dict[str, object] = {"medido": False, "motivo": "nenhum quadro detectado"}
    if deteccoes:
        fim = deteccoes[-1].inicio + periodo
        try:
            medidas = medicao.medir_captura(
                amostras, deteccoes[0].inicio, fim, perfil.taxa_sps, perfil.taxa_bits
            )
        except ValueError as erro:  # a medida falhar não pode derrubar a recepção (25/11)
            medidas = {"medido": False, "motivo": str(erro)}
        ebn0 = medidas.get("ebn0_estimado_db")
        if perfil.fec and isinstance(ebn0, float):
            # o Eb/N0 medido é por bit no ar; por bit útil, soma a razão do código
            informacao = quadro.bits_apos_sync(transmissor.TAMANHO_PAYLOAD)
            no_ar = quadro.bits_no_ar_apos_sync(transmissor.TAMANHO_PAYLOAD, fec=True)
            medidas["ebn0_por_bit_util_db"] = round(ebn0 + 10 * np.log10(no_ar / informacao), 2)
    ber = metricas.medir_ber(deteccoes, periodo, 2 * modem.sps) if args.ber else None
    pasta = args.pasta or args.captura.parent
    nome = args.captura.stem
    saida = receptor.gravar_saida(receptor.pacotes_aceitos(deteccoes), pasta / f"{nome}_saida.txt")
    registro = {
        "captura": args.captura.name,
        "versao_do_codigo": versao_do_codigo(),
        "parametros": {k: str(v) for k, v in vars(args).items()},
        "perfil": dataclasses.asdict(perfil),
        "decimacao": config.decimacao,
        "tempo_de_processamento_s": round(tempo, 1),
        **receptor.resumo(deteccoes, len(amostras) / perfil.taxa_sps),
        "medidas_da_captura": medidas,
        "ber": ber,
        "gravacao": _gravacao(args.captura, perfil),
        "sem_o_log_do_tx": _resumo_sem_log(deteccoes, perfil.taxa_sps, args.janela_s),
    }
    caminho = salvar_json(pasta / f"{nome}_rx.json", registro)
    print(f"{registro['pacotes_aceitos']} pacotes aceitos em {tempo:.1f} s")
    _mostrar_medidas(medidas)
    if ber is not None:
        print(f"BER: {ber['bits_errados']}/{ber['bits_comparados']} = {ber['ber']:.2e}")
    print(f"Saída: {saida}\nRegistro: {caminho}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
