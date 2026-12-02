"""Testes do diagnóstico: cada verificação, a causa provável, a comparação e a leitura dos logs."""

from dataclasses import replace
from typing import Any

import pytest

from sdrlink import diagnostico as dg


def _resumo(**mudar: Any) -> dict[str, Any]:
    r = {"prova": "a", "perfil": "prova-a", "captura": "prova_a_sala_1.npy",
         "pacotes_unicos": 71335, "per": 0.0003, "ebn0_db": 21.2,
         "transmitidos": 71359}  # fmt: skip
    return r | mudar


def _rx(**mudar: Any) -> dict[str, Any]:
    """O registro do RX de um ensaio bom da prova A (números de 25/11, prova_a_154603)."""
    r = {
        "parametros": {"offset_max_hz": 10000.0},
        "deteccoes": 71361, "crc_ok": 71335, "crc_falho": 26,
        "offset_residual_mediano_hz": -695.2, "offset_residual_p5_p95_hz": [-1063.5, -317.1],
        "medidas_da_captura": {"banda_99_limites_khz": [51.1, 798.5], "banda_99_confiavel": True},
        "gravacao": {"metadados": {"nivel_eficaz_dbfs": -13.4, "fracao_saturada": 0.00068,
                                   "ganho_db": 19.7, "correcao_ppm": 88}},
        "sem_o_log_do_tx": {"pacotes_por_segundo": [1190] * 60, "sequencias": [0, 71358]},
    }  # fmt: skip
    return r | mudar


def _bom() -> dg.Medidas:
    return dg.Medidas.do_ensaio("prova_a_sala_1", _resumo(), _rx())


def test_medidas_do_ensaio() -> None:
    m = _bom()
    assert (m.prova, m.perfil, m.teste, m.pacotes) == ("a", "prova-a", False, 71335)
    assert m.deslocamento_khz == 425.0 and m.taxa_bits == pytest.approx(1365333.3, rel=1e-4)
    assert m.c_n0 == pytest.approx(21.2 + 61.35, abs=0.01)
    assert (m.nivel_dbfs, m.ganho_db, m.correcao_ppm, m.offset_max_hz) == (-13.4, 19.7, 88, 1e4)
    assert m.sequencias == [0, 71358] and m.transmitidos == 71359 and len(m.por_segundo) == 60
    vazio = dg.Medidas.do_ensaio("teste_a_1", _resumo(ebn0_db=None, captura=None), {})
    assert vazio.teste and vazio.c_n0 is None and vazio.nivel_dbfs is None and vazio.deteccoes == 0
    assert dg.limiar_c_n0("prova-a-8psk") == 84.1 and dg.limiar_c_n0("dbpsk-256k") is None
    assert dg.limiar_c_n0("prova-b") == pytest.approx(6.0 + 44.08, abs=0.01)
    assert dg.pacotes_na_janela("prova-b", 60.0) == 694


def test_ensaio_bom_passa_em_tudo() -> None:
    d = dg.diagnosticar(_bom(), None, passou=True)
    estados = {i["titulo"]: i["estado"] for i in d["itens"]}
    assert d["causa"] is None and d["erros"] == 0 and d["alertas"] == 0
    assert set(estados.values()) == {"ok"} and len(estados) == len(dg.VERIFICACOES)


def test_sinal_ausente_ou_perfil_trocado() -> None:
    nada = replace(_bom(), pacotes=0, ebn0_db=None)
    assert dg.verificar_sinal(nada).titulo == "Nenhum sinal do TX na gravação"
    forte = replace(_bom(), pacotes=0)
    item = dg.verificar_sinal(forte)
    assert item.estado == "erro" and "perfis ou deslocamentos diferentes" in item.acao
    fraco = replace(_bom(), pacotes=0, ebn0_db=5.0)  # sinal abaixo do limiar: não é perfil trocado
    assert dg.verificar_sinal(fraco).titulo == "Nenhum sinal do TX na gravação"
    assert dg.verificar_sinal(_bom()).detalhe == "71.335 pacotes com CRC certo."


def test_sinal_fora_do_lugar() -> None:
    assert dg.verificar_lugar(_bom()).estado == "ok"
    deslocado = replace(_bom(), banda_limites_khz=[-325.0, 425.0])  # centro em 50 kHz
    item = dg.verificar_lugar(deslocado)
    assert item.estado == "erro" and "centrado em 50 kHz" in item.detalhe
    assert dg.verificar_lugar(replace(_bom(), banda_confiavel=False)).estado == "info"
    # prova B: sinal estreito, a tolerância mínima é de 20 kHz
    b = dg.Medidas.do_ensaio("b", _resumo(prova="b", perfil="prova-b"), _rx())
    assert dg.verificar_lugar(replace(b, banda_limites_khz=[363.8, 386.7])).estado == "ok"
    assert dg.verificar_lugar(replace(b, banda_limites_khz=[400.0, 410.0])).estado == "erro"
    # 7 kHz fora do centro com 20 kHz de banda: ainda é o lugar certo (o RTL anda alguns kHz)
    assert dg.verificar_lugar(replace(b, banda_limites_khz=[372.0, 392.0])).estado == "ok"


def test_janela_gravada() -> None:
    assert dg.verificar_janela(_bom()).estado == "ok"
    atrasado = dg.verificar_janela(replace(_bom(), sequencias=[7136, 71358]))  # perdeu 10%
    assert atrasado.estado == "alerta" and "perdeu o começo (10%)" in atrasado.detalhe
    curto = dg.verificar_janela(replace(_bom(), sequencias=[1, 11193]))  # 25/11: perdeu 84%
    assert curto.estado == "erro" and "perdeu o fim (84%)" in curto.detalhe
    # sem o log do TX, o esperado vem do perfil e da duração (o teste tem 15 s)
    teste = replace(_bom(), transmitidos=None, teste=True, sequencias=[0, 17800])
    assert dg.verificar_janela(teste).estado == "ok"
    assert dg.verificar_janela(replace(_bom(), sequencias=[])).estado == "info"


def test_ganho_e_saturacao() -> None:
    assert dg.verificar_ganho(_bom()).estado == "ok"
    saturado = dg.verificar_ganho(replace(_bom(), saturadas=0.012))
    assert saturado.estado == "erro" and "para 9.7 dB" in saturado.acao
    assert dg.verificar_ganho(replace(_bom(), nivel_dbfs=-5.0)).estado == "erro"
    assert dg.verificar_ganho(replace(_bom(), nivel_dbfs=-6.0)).estado == "ok"
    assert dg.verificar_ganho(replace(_bom(), saturadas=None)).estado == "info"


def test_calibracao_e_offset() -> None:
    assert dg.verificar_calibracao(_bom()).detalhe == "Gravado com a correção de +88 ppm."
    assert dg.verificar_calibracao(replace(_bom(), correcao_ppm=0)).estado == "alerta"
    assert dg.verificar_calibracao(replace(_bom(), correcao_ppm=None)).estado == "info"
    assert dg.verificar_offset(_bom()).estado == "ok"
    limite = dg.verificar_offset(replace(_bom(), offset_hz=-7100.0))
    assert limite.estado == "erro" and "Calibre o RTL" in limite.acao
    assert dg.verificar_offset(replace(_bom(), offset_hz=-6900.0)).estado == "ok"
    deriva = dg.verificar_offset(replace(_bom(), offset_p5_p95_hz=[-2500.0, 600.0]))
    assert deriva.estado == "alerta" and "esquentando" in deriva.acao
    assert dg.verificar_offset(replace(_bom(), offset_hz=None)).estado == "info"


def test_forca_do_sinal() -> None:
    assert dg.verificar_forca(_bom()).titulo == "Sinal com folga"
    no_limite = dg.verificar_forca(replace(_bom(), ebn0_db=19.0))  # 80,4 dB-Hz: 1 dB de folga
    assert no_limite.estado == "alerta" and "1.0 dB de folga" in no_limite.detalhe
    oito = replace(_bom(), perfil="prova-a-8psk", taxa_bits=2048e3, ebn0_db=16.97)  # 25/11, g25
    item = dg.verificar_forca(oito)
    assert (
        item.estado == "erro"
        and "4.0 dB abaixo" in item.detalhe
        and "Troque para DQPSK" in item.acao
    )
    longe = dg.verificar_forca(replace(_bom(), ebn0_db=8.0))  # nem a FEC aguenta
    assert longe.estado == "erro" and longe.acao.startswith("Nem a DQPSK + FEC")
    b = dg.Medidas.do_ensaio("b", _resumo(prova="b", perfil="prova-b", ebn0_db=4.0), _rx())
    assert "além do alcance" in dg.verificar_forca(b).acao
    perdido = replace(b, ebn0_db=None, per=0.25)  # 25/11, P4: nem deu para medir
    assert dg.verificar_forca(perdido).estado == "erro"
    assert "25.0% dos pacotes" in dg.verificar_forca(perdido).detalhe
    assert dg.verificar_forca(replace(perdido, per=0.0)).estado == "alerta"
    assert dg.verificar_forca(replace(perdido, pacotes=0)).estado == "info"
    outro = replace(_bom(), perfil="dbpsk-256k")  # perfil sem limiar no ar
    assert dg.verificar_forca(outro).estado == "info"


def test_ritmo_e_quadros() -> None:
    assert dg.verificar_tempo(_bom()).estado == "ok"
    queda = dg.verificar_tempo(replace(_bom(), por_segundo=[1190] * 10 + [300, 0] + [1190] * 10))
    assert queda.estado == "alerta" and "10 s, 11 s" in queda.detalhe
    fim_curto = replace(_bom(), por_segundo=[1190] * 10 + [280])  # o último segundo é parcial
    assert dg.verificar_tempo(fim_curto).estado == "ok"
    assert dg.verificar_tempo(replace(_bom(), por_segundo=[5])).estado == "info"
    assert dg.verificar_quadros(_bom()).estado == "ok"
    sujo = replace(_bom(), crc_ok=900, crc_falho=100)
    assert dg.verificar_quadros(sujo).estado == "alerta"
    assert dg.verificar_quadros(replace(sujo, ebn0_db=19.0)).estado == "ok"  # é o sinal fraco
    assert dg.verificar_quadros(replace(sujo, prova="b")).estado == "info"


def test_comparar_com_o_ultimo_que_passou() -> None:
    antes = _bom()
    assert dg.comparar(antes, antes).detalhe == "Nada mudou de forma importante."
    pior = replace(antes, ebn0_db=17.0, ganho_db=30.0, offset_hz=1800.0, nivel_dbfs=-21.0)
    item = dg.comparar(pior, replace(antes, nome="prova_a_sala_0"))
    assert item.estado == "alerta" and item.titulo.startswith("Comparado com prova_a_sala_0")
    for trecho in ("O sinal chegou 4.2 dB mais fraco", "de 19.7 para 30 dB",
                   "pulou de -695 para 1800 Hz", "de -13.4 para -21.0 dBFS"):  # fmt: skip
        assert trecho in item.detalhe
    sumiu = dg.comparar(replace(antes, ebn0_db=None), antes)
    assert sumiu.estado == "alerta" and "fraco demais até para medir" in sumiu.detalhe
    so_ganho = dg.comparar(replace(antes, ganho_db=30.0), antes)
    assert so_ganho.estado == "ok" and so_ganho.detalhe.startswith("O ganho")


def test_causa_provavel_na_ordem() -> None:
    ruim = replace(_bom(), saturadas=0.02, ebn0_db=17.0, sequencias=[1, 11193])
    d = dg.diagnosticar(ruim, _bom(), passou=False)
    assert d["erros"] == 3 and d["causa"]["titulo"] == "A gravação não pegou a transmissão inteira"
    assert d["itens"][-1]["titulo"].startswith("Comparado com")
    so_alerta = replace(_bom(), offset_p5_p95_hz=[-2500.0, 600.0])
    assert (
        dg.diagnosticar(so_alerta, None, passou=False)["causa"]["titulo"] == "Frequência derivando"
    )
    assert dg.diagnosticar(so_alerta, None, passou=True)["causa"] is None  # passou: só alerta


@pytest.mark.parametrize(
    ("linha", "estado", "titulo"),
    [
        ("RuntimeError: não foi possível abrir o Pluto (tentei ip:192.168.2.1): x", "erro",
         "Pluto não encontrado"),
        ("RuntimeWarning: o Pluto não respondeu em ip:192.168.2.22; usando o encontrado em "
         "ip:192.168.2.1", "alerta", "Pluto em outro endereço"),
        ("RuntimeError: não foi possível abrir o RTL-SDR: ele está desconectado", "erro",
         "RTL-SDR não abriu"),
        ("usb_claim_interface error -6 Failed to open rtlsdr device #0.", "erro",
         "RTL-SDR não abriu"),
        ("RuntimeError: leitura incompleta do RTL-SDR: 1024 bytes", "erro",
         "O RTL parou no meio da gravação"),
        ("numpy._core._exceptions._ArrayMemoryError: Unable to allocate 1.2 GiB", "erro",
         "Faltou memória"),
        ("prova_tx.py: error: arquivo não encontrado: nao.enc", "erro",
         "Problema com o arquivo do professor"),
        ("AVISO: 1.2% das amostras saturadas: baixar o ganho do RX", "alerta", "RTL saturado"),
        ("Prova A: NÃO PASSA (PER de 5%)", "erro", "Não passou"),
        ("Traceback (most recent call last):", "erro", "O script parou com erro"),
        ("ValueError: perfil desconhecido: x", "erro", "Erro: perfil desconhecido: x"),
    ],
)  # fmt: skip
def test_explicar_linha(linha: str, estado: str, titulo: str) -> None:
    e = dg.explicar_linha(linha)
    assert e is not None and (e["estado"], e["titulo"]) == (estado, titulo)
    assert e["acao"] and e["linha"] == linha


def test_linhas_comuns_e_tons() -> None:
    for linha in ("Gerando o sinal...", "Sinal pronto; no ar em 10 s", "Decodificando..."):
        assert dg.explicar_linha(linha) is None
    assert dg.tom_da_linha("Sinal pronto; no ar em 10 s") == "ok"
    assert dg.tom_da_linha("Pluto encontrado em ip:192.168.2.1") == "ok"
    assert dg.tom_da_linha("Prova A: PASSA (PER de 0,03%)") == "ok"
    assert dg.tom_da_linha("Prova A: NÃO PASSA") == "erro"
    assert dg.tom_da_linha("KeyError: 'x'") == "erro"
    assert dg.tom_da_linha("AVISO: banda não confiável") == "alerta"
    assert dg.tom_da_linha("Gravando 70 s...") == ""


def test_erros_genericos_marcados() -> None:
    """A página esconde os genéricos quando há uma explicação específica (02/12, sem Pluto)."""
    for linha in ("Traceback (most recent call last):", "OSError: [Errno 0] No error"):
        e = dg.explicar_linha(linha)
        assert e is not None and e["generico"] is True
    pluto = dg.explicar_linha("RuntimeError: não foi possível abrir o Pluto (tentei ip:x): y")
    assert pluto is not None and pluto["generico"] is False


def test_criterio_da_prova() -> None:
    assert dg.verificar_criterio(_bom()).estado == "ok"
    b = dg.Medidas.do_ensaio("b", _resumo(prova="b", perfil="prova-b"), _rx())
    curta = replace(b, pacotes=232, transmitidos=232)  # 02/12: simulação de 20 s
    item = dg.verificar_criterio(curta)
    assert item.estado == "erro" and "só 232 pacotes" in item.acao
    perdas = dg.verificar_criterio(replace(b, pacotes=400, transmitidos=694))
    assert perdas.estado == "erro" and "se perderam" in perdas.acao
    assert dg.verificar_criterio(replace(b, pacotes=694)).estado == "ok"
    assert dg.verificar_criterio(replace(b, pacotes=232, teste=True)).estado == "ok"  # teste
    larga = replace(_bom(), banda_limites_khz=[-100.0, 950.0])
    assert dg.verificar_criterio(larga).titulo == "Banda acima de 1 MHz"
    assert dg.verificar_criterio(replace(larga, banda_confiavel=False)).estado == "ok"
    d = dg.diagnosticar(curta, None, passou=False)
    assert d["causa"]["titulo"] == "Menos de 500 pacotes"
