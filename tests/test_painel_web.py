"""Testes do painel web: a lógica nova de sdrlink/painel.py e o servidor de ponta a ponta."""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import quote

import numpy as np
import pytest

from sdrlink import config, metricas, painel, prova
from sdrlink.quadro import Pacote


def test_espectro_resumido_acha_o_tom() -> None:
    fs = 2.048e6
    t = np.arange(2**17) / fs
    rng = np.random.default_rng(3)
    x = np.exp(2j * np.pi * 425e3 * t) + 0.01 * (
        rng.standard_normal(len(t)) + 1j * rng.standard_normal(len(t))
    )
    f, db = painel.espectro_resumido(x, fs, pontos=400)
    assert 395 <= len(f) <= 410 and f == sorted(f)
    assert f[0] == pytest.approx(-1024, abs=6) and f[-1] == pytest.approx(1024, abs=6)
    assert f[int(np.argmax(db))] == pytest.approx(425, abs=6)  # o pico fica onde está o tom
    with pytest.raises(ValueError, match="amostras de menos"):
        painel.espectro_resumido(x[:10], fs)


def test_caminho_seguro_so_dentro_da_raiz(tmp_path: Path) -> None:
    (tmp_path / "dados").mkdir()
    (tmp_path / "dados" / "a.png").write_bytes(b"png")
    (tmp_path / "segredo.py").write_text("x", encoding="utf-8")
    assert (
        painel.caminho_seguro(tmp_path, "dados/a.png") == (tmp_path / "dados" / "a.png").resolve()
    )
    with pytest.raises(PermissionError):
        painel.caminho_seguro(tmp_path, "../fora.png")
    with pytest.raises(PermissionError):
        painel.caminho_seguro(tmp_path, "segredo.py")  # extensão que não se serve
    with pytest.raises(FileNotFoundError):
        painel.caminho_seguro(tmp_path, "dados/nao.png")


def test_listar_ensaios_e_imagens(tmp_path: Path) -> None:
    pasta = tmp_path / "dados" / "prova" / "20261210"
    pasta.mkdir(parents=True)
    bons = {"prova": "b", "perfil": "prova-b", "posicao": "P1", "goodput_bps": 11_840.0,
            "per": 0.0, "pacotes_unicos": 694}  # fmt: skip
    (pasta / "prova_b_P1_resumo.json").write_text(json.dumps(bons), encoding="utf-8")
    (pasta / "lixo_resumo.json").write_text(json.dumps({"prova": "z"}), encoding="utf-8")
    (pasta / "prova_b_P1_relatorio.png").write_bytes(b"png")
    ensaios = painel.listar_ensaios(tmp_path / "dados" / "prova", tmp_path)
    assert len(ensaios) == 1
    e = ensaios[0]
    assert e["relatorio"] == "dados/prova/20261210/prova_b_P1_relatorio.md"
    assert e["passou"] and e["goodput_kbps"] == 11.8 and e["posicao"] == "P1"
    grupos = painel.listar_imagens(tmp_path)
    assert [g["titulo"] for g in grupos] == [
        "Provas e ensaios",
        "Calibração",
        "Figuras dos relatórios",
    ]
    assert grupos[0]["imagens"][0]["caminho"] == "dados/prova/20261210/prova_b_P1_relatorio.png"


def test_calibracao_lida_e_aplicada(tmp_path: Path) -> None:
    assert painel.correcao_da_linha("Correção total   : +91 ppm") == 91
    assert painel.correcao_da_linha("Correção total   : -3 ppm") == -3
    assert painel.correcao_da_linha("Erro total : +90.6 ppm") is None
    arquivo = tmp_path / "rtl.toml"
    arquivo.write_text('[calibracao]\ncorrecao_ppm = 88  # antiga\ndata = "x"\n', encoding="utf-8")
    painel.aplicar_correcao_ppm(arquivo, 91, "medido pelo painel")
    assert config.ler_correcao_ppm(arquivo) == 91
    assert "# Antes (trocada pelo painel): correcao_ppm = 88  # antiga" in arquivo.read_text(
        encoding="utf-8"
    )
    with pytest.raises(ValueError, match="fora de"):
        painel.aplicar_correcao_ppm(arquivo, 500, "x")
    (tmp_path / "vazio.toml").write_text("[calibracao]\n", encoding="utf-8")
    with pytest.raises(ValueError, match="sem a linha"):
        painel.aplicar_correcao_ppm(tmp_path / "vazio.toml", 1, "x")


# ---------------------------------------------------------------------------
# O servidor de verdade, numa porta livre
# ---------------------------------------------------------------------------


def _modulo_do_servidor() -> ModuleType:
    caminho = config.RAIZ / "scripts" / "painel.py"
    spec = importlib.util.spec_from_file_location("script_painel_web", caminho)
    assert spec is not None and spec.loader is not None
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


@pytest.fixture
def servidor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    modulo = _modulo_do_servidor()
    monkeypatch.setattr(modulo, "PREFERENCIAS", tmp_path / "prefs.json")
    monkeypatch.setattr(modulo, "PASTA_DO_PROFESSOR", tmp_path / "professor")
    srv = modulo.criar_servidor(0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield modulo, f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def _get(base: str, rota: str) -> tuple[int, bytes]:
    try:
        with urllib.request.urlopen(base + rota, timeout=60) as r:  # noqa: S310 (servidor local do teste)
            return r.status, r.read()
    except urllib.error.HTTPError as erro:
        return erro.code, erro.read()


def _post(base: str, rota: str, corpo: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    pedido = urllib.request.Request(  # noqa: S310 (servidor local do teste)
        base + rota, data=json.dumps(corpo).encode(), headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(pedido, timeout=60) as r:  # noqa: S310
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as erro:
        return erro.code, json.loads(erro.read())


def test_servidor_pagina_estado_e_seguranca(servidor: Any) -> None:
    _, base = servidor
    status, pagina = _get(base, "/")
    assert status == 200 and b"Painel da prova" in pagina
    assert _get(base, "/app.js")[0] == 200 and _get(base, "/estilo.css")[0] == 200
    assert _get(base, "/../configs/rtl.toml")[0] == 404
    assert _get(base, "/arquivo?c=configs/rtl.toml")[0] == 404  # .toml não se serve
    status, corpo = _get(base, "/api/estado")
    estado = json.loads(corpo)
    assert status == 200 and estado["tarefa"] is None and estado["perfis"]["b"] == ["prova-b"]
    assert _post(base, "/api/preferencias", {"papel": "rx"}) == (200, {"papel": "rx"})
    status, erro = _post(base, "/api/tx", {"prova": "a", "perfil": "prova-a", "arquivo": "nao.enc"})
    assert status == 400 and "arquivo do professor" in erro["erro"]
    status, erro = _post(base, "/api/rx", {"prova": "a", "perfil": "prova-b"})
    assert status == 400 and "não é da prova A" in erro["erro"]
    assert _post(base, "/api/nada", {})[0] == 404


def test_servidor_reprocessa_e_mostra_o_resultado(servidor: Any) -> None:
    """O caminho completo: a página pede, o servidor roda o prova_rx, a página lê o resultado."""
    modulo, base = servidor
    pasta = config.RAIZ / "dados" / "prova" / f"_teste_painel_{time.time_ns()}"
    pasta.mkdir(parents=True)
    try:
        arquivo = pasta / "prof.enc"
        arquivo.write_bytes(bytes(range(256)) * 20)
        modulo.PASTA_DO_PROFESSOR.mkdir()
        shutil.copy(arquivo, modulo.PASTA_DO_PROFESSOR / "prof.enc")  # a cópia do RX
        sinal = pasta / "ensaio.npy"
        tx = _rodar_transmitir(modulo, arquivo, sinal, pasta)
        assert tx.returncode == 0, tx.stderr
        captura = painel.relativo(sinal, config.RAIZ)
        corpo = {"prova": "a", "perfil": "prova-a", "captura": captura, "posicao": "sala"}
        assert _post(base, "/api/rx", corpo) == (200, {"ok": True})
        tarefa = _esperar_fim(base)
        assert tarefa["etapa"] == "concluido" and tarefa["relatorio"], tarefa["linhas"][-5:]
        status, dados = _get(base, "/api/resultado?relatorio=" + tarefa["relatorio"])
        r = json.loads(dados)
        assert status == 200 and r["prova"] == "a" and r["cartoes"]["Posição"] == "sala"
        assert r["previa"]["tamanho"] >= 256 * 20 and len(r["espectro"]["f_khz"]) > 100
        assert any(
            e["relatorio"] == tarefa["relatorio"]
            for e in json.loads(_get(base, "/api/ensaios")[1])["ensaios"]
        )
        assert _get(base, "/arquivo?c=" + r["figura"])[0] == 200
        d = r["diagnostico"]
        assert d["itens"][0] == {"estado": "ok", "titulo": "Sinal do TX recebido",
                                 "detalhe": "40 pacotes com CRC certo.", "acao": ""}  # fmt: skip
        # o ensaio do teste fica em dados/prova: compara com o último real que passou, se houver
        assert len(d["itens"]) == 10 + (d["comparado_com"] is not None)
        c = r["conferencia"]
        assert c["original"] == "prof.enc" and c["pedacos"] == 40 and c["identico"]
        assert c["percentual"] == 100 and c["sha256"] == c["sha256_original"]
        assert c["arquivo"].endswith("_recuperado_prof.enc")
        status, recuperado = _get(base, "/arquivo?c=" + c["arquivo"])
        assert status == 200 and recuperado == arquivo.read_bytes()
    finally:
        shutil.rmtree(pasta, ignore_errors=True)


def _rodar_transmitir(modulo: ModuleType, arquivo: Path, sinal: Path, pasta: Path) -> Any:
    ambiente = {**os.environ, "PYTHONPATH": str(config.RAIZ), "PYTHONIOENCODING": "utf-8"}
    script = str(config.RAIZ / "scripts" / "transmitir.py")
    return subprocess.run(  # noqa: S603 (só o script do projeto)
        [sys.executable, script, str(arquivo), "--perfil", "prova-a", "--duracao-s", "0.05",
         "--simular", str(sinal), "--pasta", str(pasta)],
        capture_output=True, text=True, encoding="utf-8", check=False, cwd=config.RAIZ,
        env=ambiente,
    )  # fmt: skip


def _esperar_fim(base: str) -> dict[str, Any]:
    for _ in range(600):
        tarefa = json.loads(_get(base, "/api/estado")[1])["tarefa"]
        if tarefa and not tarefa["rodando"]:
            return dict(tarefa)
        time.sleep(0.2)
    raise AssertionError("a tarefa não terminou em 2 minutos")


def test_posicoes_detalhadas_e_proxima(tmp_path: Path) -> None:
    pasta = tmp_path / "dados" / "prova" / "hoje"
    pasta.mkdir(parents=True)
    posicoes = [
        ("P1", 40.0, 11_840.0, 0.0, 694),
        ("P2", 90.0, 7_560.0, 0.36, 369),
        ("P3", None, 11_800.0, 0.0, 690),
    ]
    for n, (nome, distancia, goodput, per, pacotes) in enumerate(posicoes):
        r = {"prova": "b", "perfil": "prova-b", "posicao": nome, "distancia_m": distancia,
             "goodput_bps": goodput, "per": per, "pacotes_unicos": pacotes,
             "ebn0_db": 10.0}  # fmt: skip
        arquivo = pasta / f"prova_b_{nome}_resumo.json"
        arquivo.write_text(json.dumps(r), encoding="utf-8")
        os.utime(arquivo, (1_000_000 + n, 1_000_000 + n))  # a ordem em que foram gravadas
    d = painel.posicoes_detalhadas(pasta, tmp_path)
    assert [p["nome"] for p in d["posicoes"]] == ["P1", "P2", "P3"]
    assert [p["passou"] for p in d["posicoes"]] == [True, False, True]
    assert d["maior_distancia_m"] == 40.0  # P3 passou, mas ainda não tem distância
    assert d["posicoes"][0]["relatorio"] == "dados/prova/hoje/prova_b_P1_relatorio.md"
    assert painel.proxima_posicao(["P1", "P2", "P3"]) == "P4"
    assert painel.proxima_posicao(["sala", "p7"]) == "P8"
    assert painel.proxima_posicao([]) == "P1"


def test_canal_simulado_tem_o_ebn0_pedido() -> None:
    caminho = config.RAIZ / "scripts" / "ensaio_simulado.py"
    spec = importlib.util.spec_from_file_location("script_ensaio_simulado", caminho)
    assert spec is not None and spec.loader is not None
    sim = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sim)
    perfil = config.perfil("prova-a")
    rng = np.random.default_rng(5)
    limpo = (rng.standard_normal(3 * sim.BLOCO_DO_CANAL // 2) + 1j * rng.standard_normal(
        3 * sim.BLOCO_DO_CANAL // 2)) / np.sqrt(2)  # fmt: skip
    saida = sim.canal_do_ensaio(limpo, perfil, 10.0)
    silencio = int(sim.SILENCIO_S * perfil.taxa_sps)
    assert len(saida) == len(limpo) + 2 * silencio and saida.dtype == np.complex64
    ruido = float(np.mean(np.abs(saida[: silencio - 10]) ** 2))
    n0_esperado = 1.0 * (perfil.taxa_sps / perfil.taxa_bits) / 10  # potência 1, Eb/N0 de 10 dB
    assert ruido == pytest.approx(n0_esperado, rel=0.02)
    # o offset continua de um bloco para o outro: a fase não pula na emenda dos blocos
    k = np.arange(sim.BLOCO_DO_CANAL - 2000, sim.BLOCO_DO_CANAL + 2000)
    giro = np.exp(2j * np.pi * sim.OFFSET_HZ * k / perfil.taxa_sps)
    residuo = saida[k] * np.conj(limpo[k - silencio] * giro)
    antes, depois = np.angle(residuo[:2000].mean()), np.angle(residuo[2000:].mean())
    assert antes == pytest.approx(0.0, abs=0.05) and depois == pytest.approx(0.0, abs=0.05)


def test_servidor_recusa_simulacao_sem_arquivo(servidor: Any) -> None:
    _, base = servidor
    status, erro = _post(base, "/api/simular", {"prova": "b", "arquivo": "nao_existe.enc"})
    assert status == 400 and "arquivo do professor" in erro["erro"]
    status, posicoes = _get(base, "/api/posicoes?pasta=dados/prova/nao_existe")
    corpo = json.loads(posicoes)
    assert status == 200 and corpo["posicoes"] == [] and corpo["proxima"] == "P1"


def test_nome_seguro_e_tipo_do_conteudo() -> None:
    assert painel.nome_seguro("C:\\Users\\x\\Desktop\\prova final.enc") == "prova final.enc"
    assert painel.nome_seguro("../../etc/passwd") == "passwd"
    assert painel.nome_seguro(' a<b>:c"d|e?f*.txt. ') == "abcdef.txt"
    for ruim in ("", "...", "pasta/", painel.LEIA_ME):
        with pytest.raises(ValueError, match="inválido"):
            painel.nome_seguro(ruim)
    assert painel.texto_legivel("Olá\tprofessor\r\n".encode()) == "Olá\tprofessor\r\n"
    assert painel.texto_legivel(bytes(range(256))) is None
    assert painel.texto_legivel(b"") is None
    assert painel.texto_legivel(b"texto" + b"\x01" * 5) is None  # metade não imprime
    assert painel.tipo_do_conteudo("a.txt", bytes(128).hex().encode()).startswith("payloads")
    assert painel.tipo_do_conteudo("a.bin", bytes(128).hex().encode()) == "texto"
    assert painel.tipo_do_conteudo("a.txt", b"oi") == "texto"
    assert painel.tipo_do_conteudo("a.enc", bytes(range(256))) == "binário"


def test_tempos_por_perfil() -> None:
    linhas = {t["perfil"]: t for t in painel.tempos_por_perfil(694)}
    b = linhas["prova-b"]  # 694 pacotes cabem nos 60 s da prova B
    assert b["envio_s"] == 60.0 and b["voltas_em_60_s"] == 1.0 and b["fracao_em_60_s"] == 1.0
    assert b["goodput_kbps"] == 11.8 and b["nome"].startswith("DBPSK")
    oito = linhas["prova-a-8psk"]
    assert oito["goodput_kbps"] == 1778.8
    assert oito["voltas_em_60_s"] == pytest.approx(150.2, abs=0.1)
    assert all(t["fracao_em_60_s"] == 1.0 for t in painel.tempos_por_perfil(1))  # cabe inteiro
    grande = {t["perfil"]: t for t in painel.tempos_por_perfil(6940)}["prova-b"]
    assert grande["fracao_em_60_s"] == 0.1 and grande["envio_s"] == 600.0
    with pytest.raises(ValueError, match="sem pacotes"):
        painel.tempos_por_perfil(0)


def test_pasta_do_professor(tmp_path: Path) -> None:
    pasta = tmp_path / "professor"
    assert painel.listar_arquivos_do_professor(pasta) == []
    velho = painel.guardar_arquivo_do_professor(pasta, "velho.txt", "Olá, turma!\n".encode())
    novo = painel.guardar_arquivo_do_professor(pasta, "C:/Desktop/prova.enc", bytes(range(256)) * 3)
    os.utime(velho, (1_000_000, 1_000_000))
    (pasta / painel.LEIA_ME).write_text("leia", encoding="utf-8")
    (pasta / ".oculto").write_text("x", encoding="utf-8")
    lista = painel.listar_arquivos_do_professor(pasta)
    assert [a["nome"] for a in lista] == ["prova.enc", "velho.txt"]  # o mais novo primeiro
    assert lista[0]["tamanho"] == 768 and lista[0]["pacotes"] == 6 and lista[1]["pacotes"] == 1
    assert novo == pasta / "prova.enc"
    with pytest.raises(ValueError, match="vazio"):
        painel.guardar_arquivo_do_professor(pasta, "x.bin", b"")
    texto = painel.descrever_arquivo(velho)
    assert texto["tipo"] == "texto" and texto["texto"] == "Olá, turma!\n" and texto["hexa"] == []
    assert texto["pacotes"] == 1 and texto["aviso"] and len(texto["tempos"]) == 4
    binario = painel.descrever_arquivo(novo)
    assert binario["tipo"] == "binário" and binario["texto"] is None
    assert binario["hexa"][0].startswith("000000  00 01 02")
    assert binario["aviso"] is None and len(binario["sha256"]) == 64


def _saida_do_rx(caminho: Path, pacotes: list[Pacote]) -> Path:
    caminho.write_text("".join(f"{p.sequencia}\t{p.payload.hex()}\n" for p in pacotes), "utf-8")
    assert metricas.ler_pacotes(caminho) == pacotes
    return caminho


def test_conferir_recebido_acha_o_original_e_refaz(tmp_path: Path) -> None:
    pasta = tmp_path / "professor"
    texto = ("Mensagem secreta da prova de SisCom. " * 10).encode()  # 370 bytes: 3 pedaços
    painel.guardar_arquivo_do_professor(pasta, "mensagem.txt", texto)
    painel.guardar_arquivo_do_professor(pasta, "outro.bin", bytes(range(256)) * 4)
    pedacos, _ = prova.ler_arquivo(pasta / "mensagem.txt")
    # duas voltas do arquivo repetido; da primeira volta o pedaço 2 não chegou
    recebidos = [Pacote(0, pedacos[0]), Pacote(1, pedacos[1]), Pacote(4, pedacos[1]),
                 Pacote(5, pedacos[2]), Pacote(9, b"x" * 80)]  # fmt: skip
    saida = _saida_do_rx(tmp_path / "prova_a_sala_saida.txt", recebidos)
    c = painel.conferir_recebido(saida, pasta)
    assert c is not None and c["original"] == "mensagem.txt" and c["identico"]
    assert (c["pedacos"], c["recebidos"], c["iguais"], c["percentual"]) == (3, 3, 3, 100.0)
    assert c["arquivo"] == tmp_path / "prova_a_sala_recuperado_mensagem.txt"
    assert c["arquivo"].read_bytes() == texto  # sem os zeros do enchimento
    assert c["texto"] == texto.decode() and c["sha256"] == c["sha256_original"]
    faltando = _saida_do_rx(tmp_path / "b_saida.txt", recebidos[:2])
    c = painel.conferir_recebido(faltando, pasta)
    assert c is not None and not c["identico"] and c["percentual"] == pytest.approx(66.67)
    assert c["sha256"] != c["sha256_original"]
    estranho = _saida_do_rx(tmp_path / "c_saida.txt", [Pacote(0, b"z" * 128)])
    assert painel.conferir_recebido(estranho, pasta) is None  # nada da pasta bate
    assert painel.conferir_recebido(_saida_do_rx(tmp_path / "d_saida.txt", []), pasta) is None


def test_conferir_recebido_no_formato_do_enunciado(tmp_path: Path) -> None:
    pasta = tmp_path / "professor"
    linhas = [bytes([k]) * 128 for k in range(3)]
    conteudo = "".join(p.hex() + "\n" for p in linhas).encode()
    painel.guardar_arquivo_do_professor(pasta, "payloads.txt", conteudo)
    saida = _saida_do_rx(tmp_path / "e_saida.txt", [Pacote(k, p) for k, p in enumerate(linhas)])
    c = painel.conferir_recebido(saida, pasta)
    assert c is not None and c["identico"] and c["sha256"] == c["sha256_original"]
    assert c["arquivo"].read_text(encoding="ascii").splitlines() == [p.hex() for p in linhas]


def test_caminho_seguro_serve_o_recuperado(tmp_path: Path) -> None:
    (tmp_path / "dados").mkdir()
    (tmp_path / "dados" / "x_recuperado_prova.enc").write_bytes(b"c")
    (tmp_path / "dados" / "prova.enc").write_bytes(b"c")
    assert painel.caminho_seguro(tmp_path, "dados/x_recuperado_prova.enc").name.endswith(".enc")
    with pytest.raises(PermissionError):
        painel.caminho_seguro(tmp_path, "dados/prova.enc")


def _enviar_arquivo(base: str, nome: str, dados: bytes) -> tuple[int, dict[str, Any]]:
    pedido = urllib.request.Request(  # noqa: S310 (servidor local do teste)
        base + "/api/receber_arquivo", data=dados, headers={"X-Nome": quote(nome)}
    )
    try:
        with urllib.request.urlopen(pedido, timeout=60) as r:  # noqa: S310
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as erro:
        return erro.code, json.loads(erro.read())


def test_servidor_pasta_do_professor(servidor: Any) -> None:
    modulo, base = servidor
    vazio = json.loads(_get(base, "/api/arquivos")[1])
    assert vazio["arquivos"] == [] and vazio["escolhido"] is None
    assert _get(base, "/api/trecho?enviados=0")[0] == 400  # sem arquivo, nada no ar
    status, erro = _post(base, "/api/simular", {"prova": "a"})
    assert status == 400 and "arquivo do professor" in erro["erro"]
    status, r = _enviar_arquivo(base, "Prova Final ção.enc", bytes(range(256)) * 2)
    assert status == 200 and r["arquivo"] == str(modulo.PASTA_DO_PROFESSOR / "Prova Final ção.enc")
    assert _enviar_arquivo(base, "nada.bin", b"")[0] == 400
    assert _enviar_arquivo(base, "../", b"x")[0] == 400
    _enviar_arquivo(base, "texto.txt", "Olá".encode())
    d = json.loads(_get(base, "/api/arquivos")[1])
    assert {a["nome"] for a in d["arquivos"]} == {"Prova Final ção.enc", "texto.txt"}
    assert d["escolhido"]["nome"] == "texto.txt" and d["escolhido"]["tipo"] == "texto"
    enc = str(modulo.PASTA_DO_PROFESSOR / "Prova Final ção.enc")
    assert _post(base, "/api/usar_arquivo", {"caminho": enc}) == (200, {"arquivo": enc})
    d = json.loads(_get(base, "/api/arquivos")[1])
    assert d["escolhido"]["pacotes"] == 4 and d["escolhido"]["tipo"] == "binário"
    assert _post(base, "/api/usar_arquivo", {"caminho": "nao.enc"})[0] == 400
    # o escolhido sumiu: o painel passa a usar o mais novo da pasta
    Path(enc).unlink()
    assert json.loads(_get(base, "/api/arquivos")[1])["escolhido"]["nome"] == "texto.txt"
    assert modulo.arquivo_escolhido() == modulo.PASTA_DO_PROFESSOR / "texto.txt"
    trecho = json.loads(_get(base, "/api/trecho?enviados=5")[1])  # 1 pacote: sexta volta
    assert (trecho["pacotes"], trecho["atual"], trecho["volta"]) == (1, 0, 6)
    assert trecho["texto"] and trecho["trechos"][0]["texto"] == "Olá"


def test_servidor_explica_o_erro_da_tarefa(servidor: Any) -> None:
    """Uma tarefa que falha: a página recebe o problema explicado e as linhas com o tom."""
    modulo, base = servidor
    modulo.ESTADO.iniciar("tx", "prova_tx.py", ["nao_existe.enc", "--prova", "a"], 0.0)
    tarefa = _esperar_fim(base)
    assert tarefa["etapa"] == "erro" and isinstance(tarefa["id"], float)
    assert tarefa["arquivo"] == "nao_existe.enc" and tarefa["perfil"] is None
    assert modulo._valor_de(["x.enc", "--perfil", "prova-b", "--teste"], "--perfil") == "prova-b"
    assert modulo._valor_de(["x.enc", "--perfil"], "--perfil") is None
    problema = tarefa["problemas"][0]
    assert (
        problema["estado"] == "erro" and problema["titulo"] == "Problema com o arquivo do professor"
    )
    assert len(tarefa["tons"]) == len(tarefa["linhas"]) and "erro" not in tarefa["tons"][:1]
    parcial = json.loads(_get(base, "/api/estado?desde=1")[1])["tarefa"]
    assert len(parcial["tons"]) == len(parcial["linhas"]) == tarefa["total_linhas"] - 1


def test_diagnostico_compara_com_o_ultimo_real_que_passou(tmp_path: Path) -> None:
    pasta = tmp_path / "dados" / "prova" / "hoje"
    pasta.mkdir(parents=True)
    ensaios = [  # nome, PER, Eb/N0 (na ordem em que foram gravados)
        ("prova_a_sala_1", 0.0, 21.0),
        ("prova_a_sala_2", 0.5, 12.0),  # não passou: não serve de referência
        ("simulado_a_sala_3", 0.0, 22.0),  # simulação: não serve para um ensaio de verdade
        ("prova_a_sala_4", 0.3, 15.0),
    ]
    for n, (nome, per, ebn0) in enumerate(ensaios):
        resumo = {"prova": "a", "perfil": "prova-a", "captura": f"{nome}.npy", "per": per,
                  "pacotes_unicos": 70000, "ebn0_db": ebn0, "banda_99_khz": 750.0,
                  "goodput_bps": 1.2e6}  # fmt: skip
        arquivo = pasta / f"{nome}_resumo.json"
        arquivo.write_text(json.dumps(resumo), encoding="utf-8")
        (pasta / f"{nome}_rx.json").write_text("{}", encoding="utf-8")
        os.utime(arquivo, (1_000_000 + n, 1_000_000 + n))
    provas = tmp_path / "dados" / "prova"
    d = painel.diagnostico_do_ensaio(pasta / "prova_a_sala_4_relatorio.md", provas, tmp_path)
    assert d["comparado_com"] == "prova_a_sala_1"
    assert "O sinal chegou 6.0 dB mais fraco" in d["itens"][-1]["detalhe"]
    assert d["causa"]["titulo"] == "Sinal fraco para este perfil"
    sim = painel.ultimo_que_passou(pasta / "simulado_a_sala_3_relatorio.md", provas, tmp_path)
    assert sim is None  # nenhuma simulação passou antes dela
    assert painel.ultimo_que_passou(pasta / "nao_existe_relatorio.md", provas, tmp_path) is None


def test_avanco_da_decodificacao() -> None:
    assert painel.avanco_da_linha("Decodificado 12.3 de 70.0 s: 14210 pacotes certos") == (
        12.3, 70.0, 14210,
    )  # fmt: skip
    assert painel.avanco_da_linha("  Decodificado 2.0 de 2.0 s: 0 pacotes certos\n") == (
        2.0, 2.0, 0,
    )  # fmt: skip
    assert painel.avanco_da_linha("Decodificando...") is None
    assert painel.avanco_da_linha("RESULTADO: 694 pacotes") is None


def test_servidor_grava_a_distancia_medida(servidor: Any) -> None:
    _, base = servidor
    pasta = config.RAIZ / "dados" / "prova" / f"_teste_distancia_{time.time_ns()}"
    pasta.mkdir(parents=True)
    try:
        for n, (nome, ebn0) in enumerate((("prova_b_P1", 12.81), ("prova_b_P2", 6.81))):
            resumo = {"prova": "b", "perfil": "prova-b", "posicao": nome[-2:], "ebn0_db": ebn0,
                      "pacotes_unicos": 694, "per": 0.0, "goodput_bps": 11_840.0}  # fmt: skip
            arquivo = pasta / f"{nome}_resumo.json"
            arquivo.write_text(json.dumps(resumo), encoding="utf-8")
            os.utime(arquivo, (1_000_000 + n, 1_000_000 + n))
            (pasta / f"{nome}_relatorio.md").write_text("# relatório", encoding="utf-8")
        p1 = painel.relativo(pasta / "prova_b_P1_relatorio.md", config.RAIZ)
        status, r = _post(base, "/api/distancia", {"relatorio": p1, "distancia_m": "71"})
        assert status == 200 and r["distancia"]["medida"] == 71.0, r
        p2 = painel.relativo(pasta / "prova_b_P2_relatorio.md", config.RAIZ)
        _, r = _post(base, "/api/distancia", {"relatorio": p2, "distancia_m": ""})
        assert r["distancia"]["medida"] is None  # 6 dB abaixo da P1 a 71 m: cerca de 142 m
        assert r["distancia"]["estimada"]["metros"] == pytest.approx(141.7, abs=0.5)
        assert _post(base, "/api/distancia", {"relatorio": p1, "distancia_m": -3})[0] == 400
        assert (
            _post(base, "/api/distancia", {"relatorio": "../fora.md", "distancia_m": 1})[0] == 400
        )
    finally:
        shutil.rmtree(pasta, ignore_errors=True)


def test_liberar_espaco_apaga_so_gravacoes_decodificadas(tmp_path: Path) -> None:
    provas = tmp_path / "dados" / "prova"
    for pasta, nome, decodificada in (
        ("20261126", "prova_a_1", True),
        ("20261126", "prova_b_P1_2", False),  # sem resumo: não foi decodificada, fica
        ("20261203", "prova_a_3", True),  # de hoje
    ):
        (provas / pasta).mkdir(parents=True, exist_ok=True)
        (provas / pasta / f"{nome}.npy").write_bytes(b"x" * 1000)
        if decodificada:
            (provas / pasta / f"{nome}_resumo.json").write_text("{}", encoding="utf-8")
            (provas / pasta / f"{nome}_relatorio.png").write_bytes(b"png")
    assert [c.name for c in painel.gravacoes_decodificadas(provas)] == [
        "prova_a_1.npy",
        "prova_a_3.npy",
    ]
    assert painel.espaco_das_gravacoes(provas, "20261203") == {
        "gravacoes": 2, "bytes": 2000, "de_hoje": 1, "bytes_de_hoje": 1000,
    }  # fmt: skip
    assert painel.liberar_espaco(provas, "20261203", incluir_hoje=False) == {
        "apagadas": 1,
        "bytes": 1000,
    }
    assert not (provas / "20261126" / "prova_a_1.npy").exists()
    assert (provas / "20261126" / "prova_a_1_resumo.json").exists()  # o resultado fica
    assert (provas / "20261126" / "prova_a_1_relatorio.png").exists()
    assert (provas / "20261126" / "prova_b_P1_2.npy").exists()  # sem resultado: fica
    assert (provas / "20261203" / "prova_a_3.npy").exists()  # hoje: fica
    assert painel.liberar_espaco(provas, "20261203", incluir_hoje=True) == {
        "apagadas": 1,
        "bytes": 1000,
    }
    assert not (provas / "20261203" / "prova_a_3.npy").exists()
    assert painel.espaco_das_gravacoes(provas, "20261203")["gravacoes"] == 0


def test_servidor_mostra_o_espaco(servidor: Any) -> None:
    _, base = servidor
    status, corpo = _get(base, "/api/espaco")
    r = json.loads(corpo)
    assert status == 200 and set(r) == {"gravacoes", "bytes", "de_hoje", "bytes_de_hoje"}
