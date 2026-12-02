"""Testes do painel gráfico da prova: comandos, etapas, resultado e a janela montada."""

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from sdrlink import config, painel


def test_pedido_do_tx_vai_no_maximo_e_repete_o_arquivo(tmp_path: Path) -> None:
    arquivo = tmp_path / "prof.enc"
    pedido = painel.PedidoTx(arquivo, "a", "prova-a-8psk", uri="ip:192.168.2.1")
    assert pedido.argumentos() == [
        str(arquivo), "--prova", "a", "--perfil", "prova-a-8psk", "--ganho-db", "0",
        "--repetir", "--uri", "ip:192.168.2.1",
    ]  # fmt: skip
    teste = painel.PedidoTx(arquivo, "b", "prova-b", -10.0, teste=True, deslocamento_hz=425e3)
    assert teste.argumentos()[-4:] == ["-10", "--teste", "--deslocamento-hz", "425000"]
    with pytest.raises(ValueError, match="não é da prova A"):
        painel.PedidoTx(arquivo, "a", "prova-b").argumentos()
    with pytest.raises(ValueError, match="prova desconhecida"):
        painel.PedidoTx(arquivo, "c", "prova-b").argumentos()


def test_pedido_do_rx(tmp_path: Path) -> None:
    pedido = painel.PedidoRx("b", "prova-b", 40.0, posicao="P2", distancia_m=85.5)
    assert pedido.argumentos() == [
        "--prova", "b", "--perfil", "prova-b", "--ganho-db", "40",
        "--posicao", "P2", "--distancia-m", "85.5",
    ]  # fmt: skip
    captura = tmp_path / "g.npy"
    assert painel.PedidoRx("a", "prova-a", 30.0, teste=True, captura=captura).argumentos()[-3:] == [
        "--teste", "--captura", str(captura),
    ]  # fmt: skip
    with pytest.raises(ValueError, match="negativa"):
        painel.PedidoRx("b", "prova-b", 40.0, distancia_m=-1.0).argumentos()


def test_etapas_pela_saida_dos_scripts() -> None:
    tx = ["Gerando o sinal (cerca de 1 min).", "AVISO: ...", "Sinal pronto; no ar em 10 s",
          "No ar desde 10:55:57", "Log do TX: x.txt",
          "Traceback (most recent call last):"]  # fmt: skip
    assert [painel.etapa_do_tx(linha) for linha in tx] == [
        "gerando", None, "pronto", "no_ar", "fim", "erro",
    ]  # fmt: skip
    rx = ["Gravando 70 s com o perfil prova-a...", "Decodificando...", "RESULTADO: 5 pacotes",
          "Relatório: C:\\a\\b_relatorio.md", "qualquer coisa"]  # fmt: skip
    assert [painel.etapa_do_rx(linha) for linha in rx] == [
        "gravando", "decodificando", "resultado", "relatorio", None,
    ]  # fmt: skip
    assert painel.caminho_do_relatorio("Relatório: C:\\a\\b_relatorio.md") == Path(
        "C:\\a\\b_relatorio.md"
    )
    assert painel.caminho_do_relatorio("RESULTADO: 1") is None


def test_previa_do_arquivo(tmp_path: Path) -> None:
    dados = b"Ola professor!\x00\x01" + bytes(range(256)) * 2
    arquivo = tmp_path / "recebido.bin"
    arquivo.write_bytes(dados)
    p = painel.previa_do_arquivo(arquivo)
    assert p.tamanho == len(dados) and p.sha256 == hashlib.sha256(dados).hexdigest()
    assert len(p.hexa) == painel.BYTES_DA_PREVIA // painel.BYTES_POR_LINHA
    assert p.hexa[0].startswith("000000  4f 6c 61") and p.hexa[0].endswith("Ola professor!..")


def _rodar(script: str, *argumentos: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 (só os scripts do projeto)
        [sys.executable, str(config.RAIZ / "scripts" / script), *argumentos],
        capture_output=True, text=True, encoding="utf-8", check=False, cwd=config.RAIZ,
        env={**os.environ, "PYTHONPATH": str(config.RAIZ), "PYTHONIOENCODING": "utf-8"},
    )  # fmt: skip


def test_resultado_de_um_ensaio_simulado(tmp_path: Path) -> None:
    arquivo = tmp_path / "prof.enc"
    arquivo.write_bytes(bytes(range(256)) * 30)
    sinal = tmp_path / "ensaio.npy"
    tx = _rodar("transmitir.py", str(arquivo), "--perfil", "prova-a", "--duracao-s", "0.05",
                "--simular", str(sinal), "--pasta", str(tmp_path))  # fmt: skip
    assert tx.returncode == 0, tx.stderr
    pedido = painel.PedidoRx("a", "prova-a", 30.0, captura=sinal, posicao="sala", distancia_m=9.0)
    rx = _rodar("prova_rx.py", *pedido.argumentos(), "--janela-s", "0.05", "--pasta", str(tmp_path))
    assert rx.returncode == 0, rx.stderr
    relatorio = next(
        c for c in (painel.caminho_do_relatorio(linha) for linha in rx.stdout.splitlines()) if c
    )
    r = painel.ler_resultado(relatorio)
    assert r.prova == "a" and r.perfil == "prova-a"
    assert r.cartoes["Posição"] == "sala" and r.cartoes["Distância"] == "9 m"
    pacotes = int(r.cartoes["Pacotes recebidos"].replace(".", ""))
    assert pacotes > 0
    assert r.cartoes["Bits úteis recebidos"].replace(".", "") == str(pacotes * 1024)
    assert r.arquivo_recebido is not None and r.captura == sinal
    assert r.arquivo_recebido.read_bytes()[: 256 * 30] == arquivo.read_bytes()
    with pytest.raises(FileNotFoundError):
        painel.ler_resultado(tmp_path / "nada_relatorio.md")


def test_posicoes_da_prova_b_na_pasta(tmp_path: Path) -> None:
    resumos = {
        "P1": {"prova": "b", "posicao": "P1", "distancia_m": 40, "goodput_bps": 11_800.0,
               "per": 0.0, "pacotes_unicos": 694},
        "P2": {"prova": "b", "posicao": "P2", "distancia_m": None, "goodput_bps": 9_000.0,
               "per": 0.2, "pacotes_unicos": 520},
        "A": {"prova": "a", "perfil": "prova-a"},
    }  # fmt: skip
    for nome, r in resumos.items():
        (tmp_path / f"x_{nome}_resumo.json").write_text(json.dumps(r), encoding="utf-8")
    assert painel.posicoes_da_pasta(tmp_path) == [("P1", True, 40.0), ("P2", False, None)]


def test_a_janela_monta_as_tres_abas(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    tk = pytest.importorskip("tkinter")
    caminho = config.RAIZ / "scripts" / "painel.py"
    spec = importlib.util.spec_from_file_location("script_painel", caminho)
    assert spec is not None and spec.loader is not None
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    monkeypatch.setattr(modulo, "PREFERENCIAS", tmp_path / "prefs.json")
    try:
        janela = tk.Tk()
    except tk.TclError:
        pytest.skip("sem tela para o Tk")
    janela.withdraw()
    try:
        tx, rx = modulo.AbaTx(janela), modulo.AbaRx(janela)
        alcance = modulo.AbaAlcance(janela)
        rx.prova.set("b")
        rx._trocar_prova()
        assert rx.perfil.get() == "prova-b" and float(rx.ganho.get()) == 40.0
        tx.prova.set("b")
        tx._trocar_prova()
        assert tx.perfil.get() == "prova-b" and float(tx.ganho.get()) == 0.0
        alcance.pasta.set(str(tmp_path))
        alcance._atualizar()
        janela.update()
    finally:
        janela.destroy()
    modulo.salvar_preferencias(uri="ip:192.168.2.1")
    assert modulo.ler_preferencias() == {"uri": "ip:192.168.2.1"}
