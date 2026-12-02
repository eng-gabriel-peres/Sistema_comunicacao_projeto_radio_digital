"""Distância estimada pelo sinal: quanto o C/N0 caiu desde uma posição de distância conhecida.

O pedido do Gabriel (02/12): "se eu estou num ponto A e o professor num ponto X, eu não
sei a distância; quero saber quantos metros a transmissão alcançou". O rádio não mede
distância, mas o sinal cai com ela. Em espaço livre a potência recebida cai com o
quadrado da distância (Friis): cada 6 dB a menos é o dobro da distância. Com o TX sempre
na potência máxima e o mesmo par de antenas, o C/N0 (Eb/N0 + 10 log10 da taxa de bits)
não depende do perfil, então qualquer ensaio com distância informada serve de régua:

    d = d_ref * 10 ** ((C/N0_ref - C/N0) / (10 * n))

com n = 2 (espaço livre). Perto do chão e com obstáculos, n fica entre 2 e 3, e o C/N0
de um mesmo ponto varia uns 3 dB (antena virada, reflexões): por isso a estimativa vem
com uma faixa. A distância informada (trena, passos, Google Maps) sempre vale mais que a
estimada; a estimada serve para saber até onde o enlace foi sem ter medido.
"""

from __future__ import annotations

from dataclasses import dataclass

EXPOENTE_ESPACO_LIVRE = 2.0
EXPOENTE_COM_OBSTACULOS = 3.0
INCERTEZA_DB = 3.0


@dataclass(frozen=True)
class Referencia:
    """Um ensaio de distância conhecida e o C/N0 medido nele."""

    nome: str
    distancia_m: float
    c_n0: float


@dataclass(frozen=True)
class Estimativa:
    """A distância estimada e a faixa provável (de n = 3 com +3 dB a n = 2 com −3 dB)."""

    metros: float
    minimo: float
    maximo: float
    referencia: str


def estimar(c_n0: float | None, ref: Referencia | None) -> Estimativa | None:
    """A distância pelo C/N0 e pela referência; None sem medida ou sem referência.

    Raises:
        ValueError: referência com distância não positiva.
    """
    if c_n0 is None or ref is None:
        return None
    if ref.distancia_m <= 0:
        raise ValueError(f"distância de referência inválida: {ref.distancia_m}")
    perda = ref.c_n0 - c_n0  # dB a mais de perda que na referência

    def distancia(perda_db: float, expoente: float) -> float:
        return ref.distancia_m * 10 ** (perda_db / (10 * expoente))

    estimada = distancia(perda, EXPOENTE_ESPACO_LIVRE)
    extremos = [
        distancia(perda + sinal * INCERTEZA_DB, expoente)
        for sinal in (-1, 1)
        for expoente in (EXPOENTE_ESPACO_LIVRE, EXPOENTE_COM_OBSTACULOS)
    ]
    return Estimativa(
        round(estimada, 1), round(min(extremos), 1), round(max(extremos), 1), ref.nome
    )


def escolher_referencia(
    candidatos: list[tuple[str, float | None, float | None]], excluir: str | None = None
) -> Referencia | None:
    """A referência: o último ensaio (na ordem dada) com distância informada e C/N0 medido.

    `candidatos` são (nome, distância informada, C/N0), do mais antigo para o mais novo.
    O próprio ensaio (`excluir`) não serve de referência para si mesmo.
    """
    for nome, distancia_m, c_n0 in reversed(candidatos):
        if nome != excluir and distancia_m is not None and distancia_m > 0 and c_n0 is not None:
            return Referencia(nome, distancia_m, c_n0)
    return None
