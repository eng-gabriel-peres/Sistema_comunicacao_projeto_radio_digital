"""Testes dos prints do painel para o relatório (ferramentas.capturar_painel), sem navegador."""

from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from ferramentas import capturar_painel as cp


def _ensaio(nome: str, prova: str, passou: bool, goodput: float) -> dict[str, Any]:
    return {"nome": nome, "prova": prova, "passou": passou, "goodput_kbps": goodput,
            "relatorio": f"dados/prova/x/{nome}_relatorio.md"}  # fmt: skip


def test_endereco_pede_papel_pagina_e_ensaio() -> None:
    p = cp.Print("a.png", "resultados", "rx", 900, (("relatorio", "dados/prova/x/y.md"),))
    assert cp.endereco("http://127.0.0.1:8765", p) == (
        "http://127.0.0.1:8765/?papel=rx&relatorio=dados%2Fprova%2Fx%2Fy.md#resultados"
    )


def test_melhor_ensaio_de_verdade_que_passou() -> None:
    ensaios = [
        _ensaio("prova_a_1", "a", True, 1217.5),
        _ensaio("prova_a_8psk", "a", True, 1777.6),
        _ensaio("prova_a_ruim", "a", False, 1900.0),  # não passou
        _ensaio("simulado_a_sala", "a", True, 1778.8),  # simulação não vale
        _ensaio("teste_a_sala", "a", True, 1800.0),  # teste rápido não vale
        _ensaio("prova_b_P1", "b", True, 11.8),
    ]
    assert cp.melhor_ensaio(ensaios, "a") == "dados/prova/x/prova_a_8psk_relatorio.md"
    assert cp.melhor_ensaio(ensaios, "b") == "dados/prova/x/prova_b_P1_relatorio.md"
    assert cp.melhor_ensaio([], "a") is None


def test_prints_fixos() -> None:
    nomes = [p.arquivo for p in cp.prints_fixos([], None)]
    assert nomes == ["painel_inicio.png", "painel_arquivo.png", "painel_prova_a_tx.png",
                     "painel_prova_b_rx.png"]  # fmt: skip
    com_tudo = cp.prints_fixos([_ensaio("prova_a_1", "a", True, 1217.5)], "dados/prova/hoje")
    resultado = next(p for p in com_tudo if p.arquivo == "painel_resultado_a.png")
    assert resultado.pagina == "resultados" and resultado.papel == "rx"
    assert dict(resultado.extra)["relatorio"] == "dados/prova/x/prova_a_1_relatorio.md"
    alcance = com_tudo[-1]
    assert (
        alcance.arquivo == "painel_alcance.png"
        and dict(alcance.extra)["pasta"] == "dados/prova/hoje"
    )


def test_print_ao_vivo_pelo_que_esta_rodando() -> None:
    tx = cp.print_ao_vivo({"rodando": True, "tipo": "tx", "perfil": "prova-b"})
    assert (tx.arquivo, tx.pagina, tx.papel) == ("painel_tx_no_ar.png", "prova-b", "tx")
    rx = cp.print_ao_vivo({"rodando": True, "tipo": "rx", "perfil": "prova-a-8psk"})
    assert (rx.arquivo, rx.pagina, rx.papel) == ("painel_rx_recebendo.png", "prova-a", "rx")
    simulado = cp.print_ao_vivo({"rodando": True, "tipo": "simulado", "perfil": "prova-a"})
    assert simulado.arquivo == "painel_rx_recebendo.png"
    for parado in (None, {"rodando": False, "tipo": "tx"}):
        with pytest.raises(RuntimeError, match="nada rodando"):
            cp.print_ao_vivo(parado)


def test_recortar_fica_com_a_faixa(tmp_path: Path) -> None:
    arquivo = tmp_path / "p.png"
    Image.new("RGB", (40, 100), "black").save(arquivo)
    cp.recortar(arquivo, (10, 60))
    with Image.open(arquivo) as imagem:
        assert imagem.size == (40, 50)
    cp.recortar(arquivo, (0, 500))  # faixa além da imagem: fica até o fim
    with Image.open(arquivo) as imagem:
        assert imagem.size == (40, 50)
