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

import numpy as np
import pytest

from sdrlink import config, painel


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
