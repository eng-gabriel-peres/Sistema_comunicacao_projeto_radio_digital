"""Testes da distância estimada pelo sinal e do trecho do arquivo no ar."""

import json
import os
from pathlib import Path

import pytest

from sdrlink import distancia, painel
from sdrlink.distancia import Referencia


def test_estimar_pela_queda_do_sinal() -> None:
    ref = Referencia("P1", 10.0, 70.0)
    igual = distancia.estimar(70.0, ref)
    assert igual is not None and igual.metros == 10.0 and igual.referencia == "P1"
    dobro = distancia.estimar(70.0 - 6.0206, ref)  # 6 dB a menos: o dobro em espaço livre
    assert dobro is not None and dobro.metros == pytest.approx(20.0, abs=0.2)
    dez = distancia.estimar(50.0, ref)  # 20 dB a menos: 10 vezes
    assert dez is not None and dez.metros == 100.0
    # faixa: de n = 3 com 3 dB a menos de perda até n = 2 com 3 dB a mais
    assert dez.minimo == pytest.approx(10 * 10 ** (17 / 30), abs=0.1)
    assert dez.maximo == pytest.approx(10 * 10 ** (23 / 20), abs=0.1)
    assert dez.minimo < dez.metros < dez.maximo
    perto = distancia.estimar(76.0206, ref)  # sinal mais forte: mais perto que a régua
    assert perto is not None and perto.metros == pytest.approx(5.0, abs=0.05)
    assert distancia.estimar(None, ref) is None and distancia.estimar(60.0, None) is None
    with pytest.raises(ValueError, match="inválida"):
        distancia.estimar(60.0, Referencia("x", 0.0, 70.0))


def test_escolher_referencia() -> None:
    candidatos = [("P1", 10.0, 70.0), ("P2", None, 64.0), ("P3", 40.0, None), ("P4", 30.0, 60.0)]
    assert distancia.escolher_referencia(candidatos) == Referencia("P4", 30.0, 60.0)
    assert distancia.escolher_referencia(candidatos, excluir="P4") == Referencia("P1", 10.0, 70.0)
    assert distancia.escolher_referencia([("P1", 0.0, 70.0), ("P2", None, 60.0)]) is None
    assert distancia.escolher_referencia([]) is None


def _resumo(pasta: Path, nome: str, n: int, **campos: object) -> None:
    r = {"prova": "b", "perfil": "prova-b", "goodput_bps": 11_840.0, "per": 0.0,
         "pacotes_unicos": 694} | campos  # fmt: skip
    arquivo = pasta / f"{nome}_resumo.json"
    arquivo.write_text(json.dumps(r), encoding="utf-8")
    os.utime(arquivo, (1_000_000 + n, 1_000_000 + n))


def test_posicoes_ganham_a_distancia_estimada(tmp_path: Path) -> None:
    pasta = tmp_path / "dados" / "prova" / "hoje"
    pasta.mkdir(parents=True)
    _resumo(pasta, "prova_b_P0", -1, posicao="P0", distancia_m=5.0, ebn0_db=26.0)
    _resumo(pasta, "prova_b_P1", 0, posicao="P1", distancia_m=10.0, ebn0_db=20.0)
    _resumo(pasta, "prova_b_P2", 1, posicao="P2", ebn0_db=14.0206)  # 6 dB abaixo: 20 m
    _resumo(pasta, "prova_b_P3", 2, posicao="P3", ebn0_db=0.0206, per=0.3)  # não passou
    _resumo(pasta, "simulado_b_P9", 3, posicao="P9", ebn0_db=8.0)  # simulação: sem régua
    _resumo(pasta, "prova_a_sala", 4, prova="a", perfil="prova-a", ebn0_db=20.0)
    d = painel.posicoes_detalhadas(pasta, tmp_path)
    por_nome = {p["nome"]: p for p in d["posicoes"]}
    assert list(por_nome) == ["P0", "P1", "P2", "P3", "P9"]
    assert por_nome["P0"]["estimada"] is None  # medida vale mais que estimada
    assert por_nome["P1"]["estimada"] is None and por_nome["P1"]["c_n0"] == pytest.approx(64.1)
    assert por_nome["P2"]["estimada"]["metros"] == pytest.approx(20.0, abs=0.2)
    assert por_nome["P2"]["estimada"]["referencia"] == "prova_b_P1"
    assert por_nome["P3"]["estimada"]["metros"] == pytest.approx(100.0, abs=0.5)
    assert por_nome["P9"]["estimada"] is None
    assert d["maior_distancia_m"] == 10.0
    assert d["maior_estimada_m"] == pytest.approx(20.0, abs=0.2)  # P3 não passou: não conta
    estimada = painel.distancia_do_ensaio(pasta / "prova_b_P2_relatorio.md")
    assert estimada is not None and estimada["metros"] == pytest.approx(20.0, abs=0.2)
    # a sala (prova A) também ganha: o C/N0 não depende do perfil
    sala = painel.distancia_do_ensaio(pasta / "prova_a_sala_relatorio.md")
    assert sala is not None and sala["metros"] < 10.0  # sinal mais forte que o da régua
    assert painel.distancia_do_ensaio(pasta / "prova_b_P1_relatorio.md") is None  # já medida
    assert painel.distancia_do_ensaio(pasta / "nao_existe_relatorio.md") is None


def test_trecho_no_ar_de_um_texto(tmp_path: Path) -> None:
    texto = tmp_path / "mensagem.txt"
    conteudo = "".join(f"Linha {k:03d} da mensagem do professor.\n" for k in range(40))
    texto.write_bytes(conteudo.encode())  # 1 440 bytes: 12 pacotes
    r = painel.trecho_no_ar(texto, 0)
    assert r["pacotes"] == 12 and r["atual"] == 0 and r["volta"] == 1 and r["texto"]
    assert [p["indice"] for p in r["trechos"]] == [0, 1, 2, 3]
    assert "".join(p["texto"] for p in r["trechos"]) == conteudo[: 4 * 128]
    r = painel.trecho_no_ar(texto, 12 * 5 + 11)  # sexta volta, último pacote
    assert (r["atual"], r["volta"]) == (11, 6)
    assert painel.trecho_no_ar(texto, 13)["atual"] == 1  # a segunda volta recomeça do início
    assert [p["indice"] for p in r["trechos"]] == [9, 10, 11]
    assert r["trechos"][-1]["texto"] == conteudo[11 * 128 :]  # sem os zeros do enchimento
    assert len(r["trechos"][0]["hexa"]) == 8  # 128 bytes em linhas de 16
    with pytest.raises(ValueError, match="negativos"):
        painel.trecho_no_ar(texto, -1)


def test_trecho_no_ar_de_um_binario_e_do_texto_com_acento(tmp_path: Path) -> None:
    cifrado = tmp_path / "prova.enc"
    cifrado.write_bytes(bytes(range(256)) * 3)
    r = painel.trecho_no_ar(cifrado, 3)
    assert not r["texto"] and r["trechos"][2]["texto"] is None
    assert r["trechos"][2]["indice"] == 3 and r["trechos"][2]["hexa"][0].startswith("80 81 82")
    # um "ç" cortado no byte 4096: o começo continua sendo texto
    acentos = tmp_path / "acentos.txt"
    acentos.write_bytes(b"a" * 4095 + "ção".encode() * 10)
    assert painel.trecho_no_ar(acentos, 0)["texto"]
