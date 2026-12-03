"""Painel da prova: um app web local (tema escuro) para TX, RX, resultados, alcance e calibração.

Uso (ou dois cliques no painel.bat da raiz do repositório):
    python scripts/painel.py              abre o navegador em http://127.0.0.1:8765
    python scripts/painel.py --porta 9000 --sem-navegador

O servidor só atende este computador (127.0.0.1) e não precisa de internet. Por baixo ele
roda os mesmos prova_tx.py, prova_rx.py, escolher_canal.py, relatorio_alcance.py,
calibrar_rtl.py e transmitir_tom.py que foram ao ar em 25 e 26/11; a página (pasta
scripts/painel_web/) só mostra e pede. A lógica testável fica em sdrlink/painel.py.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import mimetypes
import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from collections.abc import Callable
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import numpy as np

from sdrlink import config, diagnostico, painel
from sdrlink.registro import versao_do_codigo

RAIZ = Path(__file__).resolve().parents[1]
WEB = Path(__file__).resolve().parent / "painel_web"
PASTA_DO_PROFESSOR = RAIZ / painel.PASTA_DO_PROFESSOR
PREFERENCIAS = Path.home() / ".sdrlink_painel.json"
PORTA_PADRAO = 8765
MAX_LINHAS = 4000
MAX_PROBLEMAS = 20
MAX_AVANCOS = 500
ESPERA_RTL_S = 1.5  # o espectro ao vivo termina a captura e solta o RTL
QUADROS_AO_VIVO_MAX = 1_000_000  # o laço do espectro ao vivo sempre termina
TOM_PADRAO_HZ = 919.75e6
TASKKILL = str(Path(os.environ.get("SYSTEMROOT", "C:/Windows")) / "System32" / "taskkill.exe")
Rota = Callable[["Manipulador", dict[str, Any]], Any]


def pasta_de_hoje() -> Path:
    """dados/prova/<AAAAMMDD>, onde o prova_tx e o prova_rx gravam."""
    return RAIZ / "dados" / "prova" / datetime.now().strftime("%Y%m%d")


def ler_preferencias() -> dict[str, Any]:
    """Papel do PC, endereço do Pluto, arquivo e ganhos da última vez."""
    try:
        dados = json.loads(PREFERENCIAS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return dados if isinstance(dados, dict) else {}


def salvar_preferencias(valores: dict[str, Any]) -> dict[str, Any]:
    """Junta as escolhas novas às antigas e guarda (não é crítico se falhar)."""
    dados = ler_preferencias() | valores
    with contextlib.suppress(OSError):
        PREFERENCIAS.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
    return dados


class Tarefa:
    """Um script do projeto rodando em segundo plano, com a saída e a etapa em que está."""

    def __init__(self, tipo: str, script: str, argumentos: list[str], duracao_s: float) -> None:
        """Começa o script já (a saída é lida numa thread)."""
        self.tipo, self.script, self.duracao_s = tipo, script, duracao_s
        self.perfil = _valor_de(argumentos, "--perfil")
        self.arquivo = Path(argumentos[0]) if tipo == "tx" and argumentos else None
        self.linhas: list[str] = [f"$ {script} {' '.join(argumentos)}"]
        self.etapa = "iniciando"
        self.inicio = time.time()
        self.fim_previsto: float | None = None
        self.relatorio: Path | None = None
        self.correcao_ppm: int | None = None
        self.codigo: int | None = None
        self.problemas: list[dict[str, Any]] = []
        self.avanco: list[tuple[float, float, int]] = []
        ambiente = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1",
                    "PYTHONPATH": str(RAIZ)}  # fmt: skip
        self.processo = subprocess.Popen(  # noqa: S603 (só os scripts do projeto)
            [sys.executable, str(RAIZ / "scripts" / script), *argumentos],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
            errors="replace", cwd=RAIZ, env=ambiente,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )  # fmt: skip
        threading.Thread(target=self._ler, daemon=True).start()

    @property
    def rodando(self) -> bool:
        """True enquanto o script não terminou."""
        return self.codigo is None

    def _ler(self) -> None:
        saida = self.processo.stdout
        if saida is not None:
            with saida:
                for linha in saida:
                    self._linha(linha.rstrip("\n"))
        codigo = self.processo.wait()
        if self.etapa not in ("erro", "parado"):
            self.etapa = "concluido" if codigo == 0 else "erro"
        self.fim_previsto = None
        self.codigo = codigo  # por último: quem vê "terminou" já vê a etapa final

    def _linha(self, linha: str) -> None:
        self.linhas.append(linha)
        del self.linhas[:-MAX_LINHAS]
        explicacao = diagnostico.explicar_linha(linha)
        vistos = {p["titulo"] for p in self.problemas}
        if explicacao is not None and explicacao["titulo"] not in vistos:
            self.problemas = [*self.problemas, explicacao][-MAX_PROBLEMAS:]
        agora = time.time()
        etapa = painel.etapa_do_tx(linha) if self.tipo == "tx" else painel.etapa_do_rx(linha)
        if etapa == "pronto":
            self.fim_previsto = agora + painel.ATRASO_TX_S + self.duracao_s
        elif etapa in ("no_ar", "gravando"):
            self.fim_previsto = agora + self.duracao_s
        elif etapa == "decodificando":
            self.fim_previsto = None
        elif etapa == "relatorio":
            self.relatorio = painel.caminho_do_relatorio(linha)
        if etapa is not None and etapa != "relatorio":
            self.etapa = etapa
        avanco = painel.avanco_da_linha(linha)
        if avanco is not None:
            self.avanco = [*self.avanco, avanco][-MAX_AVANCOS:]
        correcao = painel.correcao_da_linha(linha)
        if correcao is not None:
            self.correcao_ppm = correcao

    def parar(self) -> None:
        """Mata o script e os filhos dele (o transmitir.py segura o Pluto)."""
        if self.rodando:
            subprocess.run(  # noqa: S603 (ferramenta do Windows)
                [TASKKILL, "/T", "/F", "/PID", str(self.processo.pid)],
                capture_output=True, check=False,
            )  # fmt: skip
            self.etapa = "parado"

    def em_json(self, desde: int) -> dict[str, Any]:
        """O estado para a página: só as linhas a partir de `desde`."""
        falta = None if self.fim_previsto is None else max(0.0, self.fim_previsto - time.time())
        return {
            "id": self.inicio, "tipo": self.tipo, "script": self.script, "etapa": self.etapa,
            "perfil": self.perfil, "arquivo": None if self.arquivo is None else self.arquivo.name,
            "rodando": self.rodando, "codigo": self.codigo, "falta_s": falta,
            "duracao_s": self.duracao_s, "decorrido_s": time.time() - self.inicio,
            "linhas": self.linhas[desde:], "total_linhas": len(self.linhas),
            "tons": [diagnostico.tom_da_linha(linha) for linha in self.linhas[desde:]],
            "problemas": self.problemas, "avanco": self.avanco,
            "relatorio": None if self.relatorio is None else painel.relativo(self.relatorio, RAIZ),
            "correcao_ppm": self.correcao_ppm,
        }  # fmt: skip


class AoVivo:
    """Espectro ao vivo do RTL, numa thread, até mandarem parar."""

    def __init__(self) -> None:
        """Desligado."""
        self.ligado = threading.Event()
        self.quadro: dict[str, Any] | None = None
        self.erro: str | None = None

    def ligar(self, perfil_nome: str, ganho_db: float) -> None:
        """Começa a capturar (se já não estiver)."""
        if self.ligado.is_set():
            return
        self.erro, self.quadro = None, None
        self.ligado.set()
        threading.Thread(target=self._laco, args=(perfil_nome, ganho_db), daemon=True).start()

    def desligar(self) -> bool:
        """Para; devolve True se estava ligado (quem vai gravar espera o RTL soltar)."""
        estava = self.ligado.is_set()
        self.ligado.clear()
        return estava

    def _laco(self, perfil_nome: str, ganho_db: float) -> None:
        from sdrlink.hw import rtl_rx  # noqa: PLC0415 (librtlsdr só quando precisa)

        perfil = config.perfil(perfil_nome)
        cfg = rtl_rx.ConfigRtl(perfil.lo_hz, perfil.taxa_sps, ganho_db)
        for _ in range(QUADROS_AO_VIVO_MAX):
            if not self.ligado.is_set():
                return
            try:
                captura = rtl_rx.capturar(cfg, 2 * rtl_rx.AMOSTRAS_POR_LEITURA)
            except RuntimeError as erro:
                self.erro = str(erro)
                self.ligado.clear()
                return
            f, db = painel.espectro_resumido(captura.amostras, perfil.taxa_sps)
            self.quadro = {
                "f_khz": f, "db": db, "hora": time.time(), "perfil": perfil.nome,
                "nivel_dbfs": round(rtl_rx.nivel_eficaz_dbfs(captura.amostras), 1),
                "saturadas": round(100 * rtl_rx.fracao_saturada(captura.amostras), 3),
                "sinal_khz": _faixa_do_sinal(perfil),
            }  # fmt: skip


def _faixa_do_sinal(perfil: config.Perfil) -> list[float]:
    """Onde o sinal do perfil deve aparecer, em kHz do centro (deslocamento ± meia banda)."""
    meia = perfil.taxa_sps / perfil.sps * (1 + perfil.beta) / 2
    return [
        round((perfil.deslocamento_hz - meia) / 1e3, 1),
        round((perfil.deslocamento_hz + meia) / 1e3, 1),
    ]


class Estado:
    """O que o servidor guarda entre um pedido e outro."""

    def __init__(self) -> None:
        """Sem tarefa e com o espectro desligado."""
        self.tarefa: Tarefa | None = None
        self.ao_vivo = AoVivo()
        self.trava = threading.Lock()

    def iniciar(
        self, tipo: str, script: str, argumentos: list[str], duracao_s: float = 0.0
    ) -> None:
        """Começa uma tarefa, se nenhuma outra estiver rodando.

        Raises:
            RuntimeError: já tem uma tarefa rodando.
        """
        with self.trava:
            if self.tarefa is not None and self.tarefa.rodando:
                raise RuntimeError(f"já está rodando: {self.tarefa.script}. Use Parar antes.")
            if tipo in ("rx", "canal", "calibracao") and self.ao_vivo.desligar():
                time.sleep(ESPERA_RTL_S)  # o RTL só atende um programa por vez
            self.tarefa = Tarefa(tipo, script, argumentos, duracao_s)


ESTADO = Estado()


def arquivo_escolhido() -> Path | None:
    """O arquivo do professor em uso.

    É o guardado nas preferências; se ele sumiu, o mais novo da pasta do professor (que
    passa a ser o guardado).
    """
    guardado = str(ler_preferencias().get("arquivo") or "")
    if guardado and Path(guardado).is_file():
        return Path(guardado)
    arquivos = painel.listar_arquivos_do_professor(PASTA_DO_PROFESSOR)
    if not arquivos:
        return None
    salvar_preferencias({"arquivo": arquivos[0]["caminho"]})
    return Path(arquivos[0]["caminho"])


def abrir_pasta(pasta: Path) -> None:
    """Abre a pasta no Explorador de Arquivos (no Windows); nos outros sistemas, no padrão."""
    pasta.mkdir(parents=True, exist_ok=True)
    if hasattr(os, "startfile"):
        os.startfile(pasta)  # noqa: S606 (pasta fixa do projeto)
    else:
        abridor = shutil.which("xdg-open") or shutil.which("open")
        if abridor:
            subprocess.Popen([abridor, str(pasta)])  # noqa: S603


def _valor_de(argumentos: list[str], opcao: str) -> str | None:
    """O valor de uma opção na lista de argumentos ("--perfil", "prova-a" dá "prova-a")."""
    if opcao in argumentos[:-1]:
        return argumentos[argumentos.index(opcao) + 1]
    return None


def rota_trecho(_: Manipulador, q: dict[str, Any]) -> dict[str, Any]:
    """O trecho do arquivo no ar: o do TX rodando ou, sem TX, o arquivo escolhido."""
    tarefa = ESTADO.tarefa
    arquivo = tarefa.arquivo if tarefa is not None and tarefa.arquivo is not None else None
    arquivo = arquivo or arquivo_escolhido()
    if arquivo is None:
        raise ValueError(SEM_ARQUIVO)
    return painel.trecho_no_ar(arquivo, int(q.get("enviados", 0) or 0))


SEM_ARQUIVO = "coloque o arquivo do professor na página Arquivo do professor"


def _arquivo_do_pedido(d: dict[str, Any]) -> Path:
    if _texto(d, "arquivo"):
        return Path(str(d["arquivo"]))
    return arquivo_escolhido() or Path()


def _texto(dados: dict[str, Any], chave: str) -> str | None:
    valor = dados.get(chave)
    return None if valor in (None, "") else str(valor)


def _numero(dados: dict[str, Any], chave: str) -> float | None:
    valor = dados.get(chave)
    return None if valor in (None, "") else float(str(valor).replace(",", "."))


# ---------------------------------------------------------------------------
# Rotas: cada uma recebe o pedido (JSON ou parâmetros da URL) e devolve JSON
# ---------------------------------------------------------------------------


def rota_estado(_: Manipulador, q: dict[str, Any]) -> dict[str, Any]:
    """Tudo o que a página mostra no topo e nas faixas de estado."""
    tarefa = ESTADO.tarefa
    try:
        ppm: int | None = config.correcao_rtl_ppm_padrao()
    except (OSError, ValueError):
        ppm = None
    return {
        "preferencias": ler_preferencias(),
        "versao": versao_do_codigo(),
        "pasta_hoje": painel.relativo(pasta_de_hoje(), RAIZ) if pasta_de_hoje().exists()
        else f"dados/prova/{datetime.now():%Y%m%d}",
        "correcao_ppm": ppm,
        "tarefa": None if tarefa is None else tarefa.em_json(int(q.get("desde", 0) or 0)),
        "ao_vivo": ESTADO.ao_vivo.ligado.is_set(),
        "ao_vivo_erro": ESTADO.ao_vivo.erro,
        "perfis": painel.PERFIS_DA_PROVA,
        "ganho_rx_padrao": painel.GANHO_RX_PADRAO_DB,
    }  # fmt: skip


def rota_preferencias(_: Manipulador, dados: dict[str, Any]) -> dict[str, Any]:
    """Guarda papel, Pluto, arquivo e ganhos."""
    return salvar_preferencias(dados)


def rota_plutos(_: Manipulador, __: dict[str, Any]) -> dict[str, Any]:
    """Os endereços em que um Pluto respondeu agora."""
    from sdrlink.hw import pluto_tx  # noqa: PLC0415 (libiio só quando precisa)

    candidatos = [pluto_tx.URI_PADRAO, *pluto_tx.plutos_encontrados()]
    respondem = [u for u in dict.fromkeys(candidatos) if pluto_tx.pluto_responde(u)]
    if respondem:
        salvar_preferencias({"uri": respondem[0]})
    return {"respondem": respondem}


def rota_receber_arquivo(_: Manipulador, d: dict[str, Any]) -> dict[str, Any]:
    """O arquivo arrastado para a página: vai para a pasta do professor e passa a ser o usado."""
    destino = painel.guardar_arquivo_do_professor(PASTA_DO_PROFESSOR, str(d["nome"]), d["dados"])
    salvar_preferencias({"arquivo": str(destino)})
    return {"arquivo": str(destino)}


def rota_arquivos(_: Manipulador, __: dict[str, Any]) -> dict[str, Any]:
    """A pasta do professor: os arquivos dela e o escolhido, descrito para a página."""
    escolhido = arquivo_escolhido()
    info = None
    if escolhido is not None:
        try:
            info = painel.descrever_arquivo(escolhido)
        except ValueError as erro:
            info = {"nome": escolhido.name, "caminho": str(escolhido), "erro": str(erro)}
    return {
        "pasta": str(PASTA_DO_PROFESSOR),
        "arquivos": painel.listar_arquivos_do_professor(PASTA_DO_PROFESSOR),
        "escolhido": info,
    }


def rota_usar_arquivo(_: Manipulador, d: dict[str, Any]) -> dict[str, Any]:
    """Passa a usar um arquivo (da pasta do professor ou um caminho digitado)."""
    caminho = Path(str(d.get("caminho", "")))
    if not caminho.is_file():
        raise ValueError(f"arquivo não encontrado: {caminho}")
    salvar_preferencias({"arquivo": str(caminho)})
    return {"arquivo": str(caminho)}


def rota_abrir_pasta(_: Manipulador, __: dict[str, Any]) -> dict[str, Any]:
    """Abre a pasta do professor no Explorador, para colar o arquivo lá."""
    abrir_pasta(PASTA_DO_PROFESSOR)
    return {"pasta": str(PASTA_DO_PROFESSOR)}


def rota_tx(_: Manipulador, d: dict[str, Any]) -> dict[str, Any]:
    """Começa o prova_tx.py (teste rápido de 15 s ou a transmissão de 60 s)."""
    teste = bool(d.get("teste"))
    pedido = painel.PedidoTx(
        arquivo=_arquivo_do_pedido(d), prova=str(d["prova"]), perfil=str(d["perfil"]),
        ganho_db=_numero(d, "ganho_db") or painel.GANHO_TX_MAXIMO_DB, uri=_texto(d, "uri"),
        teste=teste, deslocamento_hz=_numero(d, "deslocamento_hz"),
    )  # fmt: skip
    if not pedido.arquivo.is_file():
        raise ValueError(SEM_ARQUIVO)
    duracao = painel.DURACAO_TESTE_S if teste else painel.DURACAO_PROVA_S
    ESTADO.iniciar("tx", "prova_tx.py", pedido.argumentos(), duracao)
    return {"ok": True}


def rota_rx(_: Manipulador, d: dict[str, Any]) -> dict[str, Any]:
    """Começa o prova_rx.py: grava e decodifica (ou reprocessa uma gravação)."""
    teste = bool(d.get("teste"))
    captura = _texto(d, "captura")
    pedido = painel.PedidoRx(
        prova=str(d["prova"]), perfil=str(d["perfil"]),
        ganho_db=_numero(d, "ganho_db") or painel.GANHO_RX_PADRAO_DB[str(d["prova"])],
        teste=teste, posicao=_texto(d, "posicao"), distancia_m=_numero(d, "distancia_m"),
        deslocamento_hz=_numero(d, "deslocamento_hz"),
        captura=None if captura is None else RAIZ / captura,
    )  # fmt: skip
    argumentos = pedido.argumentos()
    if pedido.captura is not None:
        argumentos += ["--pasta", str(pedido.captura.parent)]
    duracao = painel.GRAVACAO_TESTE_S if teste else painel.GRAVACAO_PROVA_S
    ESTADO.iniciar("rx", "prova_rx.py", argumentos, 0.0 if captura else duracao)
    return {"ok": True}


def rota_canal(_: Manipulador, __: dict[str, Any]) -> dict[str, Any]:
    """Começa o escolher_canal.py (prova B, com o Pluto parado)."""
    ESTADO.iniciar("canal", "escolher_canal.py", ["--perfil", "prova-b"], 10.0)
    return {"ok": True}


def rota_tom(_: Manipulador, d: dict[str, Any]) -> dict[str, Any]:
    """Começa o tom de calibração no Pluto."""
    duracao = _numero(d, "duracao_s") or 120.0
    argumentos = ["--freq-tom-hz", f"{_numero(d, 'freq_tom_hz') or TOM_PADRAO_HZ:.0f}",
                  "--duracao-s", f"{duracao:g}"]  # fmt: skip
    if _texto(d, "uri"):
        argumentos += ["--uri", str(d["uri"])]
    ESTADO.iniciar("tom", "transmitir_tom.py", argumentos, duracao)
    return {"ok": True}


def rota_calibrar(_: Manipulador, d: dict[str, Any]) -> dict[str, Any]:
    """Começa o calibrar_rtl.py (com o tom do outro PC no ar)."""
    argumentos = ["--freq-tom-hz", f"{_numero(d, 'freq_tom_hz') or TOM_PADRAO_HZ:.0f}",
                  "--minutos-ligado", f"{_numero(d, 'minutos_ligado') or 10:g}"]  # fmt: skip
    ESTADO.iniciar("calibracao", "calibrar_rtl.py", argumentos, 0.0)
    return {"ok": True}


def rota_aplicar_calibracao(_: Manipulador, d: dict[str, Any]) -> dict[str, Any]:
    """Grava a correção medida no configs/rtl.toml."""
    ppm = int(_numero(d, "ppm") or 0)
    nota = f"medido pelo painel em {datetime.now():%d/%m/%Y %H:%M}"
    painel.aplicar_correcao_ppm(RAIZ / "configs" / "rtl.toml", ppm, nota)
    return {"ok": True, "correcao_ppm": config.correcao_rtl_ppm_padrao()}


def rota_ambiente(_: Manipulador, __: dict[str, Any]) -> dict[str, Any]:
    """Começa o diagnóstico do ambiente (Python, bibliotecas, rádios)."""
    ESTADO.iniciar("ambiente", "verificar_ambiente.py", [], 0.0)
    return {"ok": True}


def rota_parar(_: Manipulador, __: dict[str, Any]) -> dict[str, Any]:
    """Para a tarefa e o espectro ao vivo."""
    ESTADO.ao_vivo.desligar()
    if ESTADO.tarefa is not None:
        ESTADO.tarefa.parar()
    return {"ok": True}


def rota_ao_vivo(_: Manipulador, d: dict[str, Any]) -> dict[str, Any]:
    """Liga ou desliga o espectro ao vivo."""
    if not d.get("ligar"):
        ESTADO.ao_vivo.desligar()
        return {"ligado": False}
    if ESTADO.tarefa is not None and ESTADO.tarefa.rodando and ESTADO.tarefa.tipo != "tx":
        raise RuntimeError("o RTL está ocupado com uma gravação")
    ESTADO.ao_vivo.ligar(str(d.get("perfil", "prova-a")), _numero(d, "ganho_db") or 30.0)
    return {"ligado": True}


def rota_quadro_ao_vivo(_: Manipulador, __: dict[str, Any]) -> dict[str, Any]:
    """O último espectro capturado ao vivo."""
    return {"quadro": ESTADO.ao_vivo.quadro, "ligado": ESTADO.ao_vivo.ligado.is_set(),
            "erro": ESTADO.ao_vivo.erro}  # fmt: skip


def rota_ensaios(_: Manipulador, __: dict[str, Any]) -> dict[str, Any]:
    """Todos os ensaios gravados, os mais novos primeiro."""
    return {"ensaios": painel.listar_ensaios(RAIZ / "dados" / "prova", RAIZ)}


def rota_resultado(_: Manipulador, q: dict[str, Any]) -> dict[str, Any]:
    """Um ensaio completo: cartões, veredito, gráficos e a mensagem recebida."""
    relatorio = painel.caminho_seguro(RAIZ, str(q["relatorio"]))
    resultado = painel.ler_resultado(relatorio)
    saida = painel.resultado_em_json(resultado, RAIZ)
    if resultado.captura is not None:
        perfil = config.perfil(resultado.perfil)
        f, db = painel.espectro_da_captura(resultado.captura, perfil.taxa_sps)
        saida["espectro"] = {"f_khz": f, "db": db}
    saida["relatorio"] = painel.relativo(relatorio, RAIZ)
    saida["diagnostico"] = painel.diagnostico_do_ensaio(relatorio, RAIZ / "dados" / "prova", RAIZ)
    saida["distancia"] = painel.distancia_do_ensaio(relatorio)
    saida["conferencia"] = None
    if resultado.saida is not None:
        conferencia = painel.conferir_recebido(resultado.saida, PASTA_DO_PROFESSOR)
        if conferencia is not None:
            conferencia["arquivo"] = painel.relativo(conferencia["arquivo"], RAIZ)
        saida["conferencia"] = conferencia
    return saida


def rota_posicoes(_: Manipulador, q: dict[str, Any]) -> dict[str, Any]:
    """As posições da prova B de uma pasta: números de cada uma, a maior distância e a próxima."""
    pasta = RAIZ / str(q.get("pasta") or painel.relativo(pasta_de_hoje(), RAIZ))
    dados = painel.posicoes_detalhadas(pasta, RAIZ) if pasta.is_dir() else {
        "posicoes": [], "maior_distancia_m": None,
    }  # fmt: skip
    alcance = pasta / "alcance.png"
    return {
        **dados,
        "pasta": painel.relativo(pasta, RAIZ),
        "proxima": painel.proxima_posicao([p["nome"] for p in dados["posicoes"]]),
        "figura": painel.relativo(alcance, RAIZ) if alcance.is_file() else None,
    }


def rota_distancia(_: Manipulador, d: dict[str, Any]) -> dict[str, Any]:
    """Grava a distância medida de um ensaio (vazio apaga) e devolve as distâncias dele."""
    relatorio = painel.caminho_seguro(RAIZ, str(d["relatorio"]))
    painel.gravar_distancia(relatorio, _numero(d, "distancia_m"))
    return {"distancia": painel.distancia_do_ensaio(relatorio)}


def rota_espaco(_: Manipulador, __: dict[str, Any]) -> dict[str, Any]:
    """Quanto as gravações já decodificadas ocupam."""
    return painel.espaco_das_gravacoes(RAIZ / "dados" / "prova", pasta_de_hoje().name)


def rota_liberar(_: Manipulador, d: dict[str, Any]) -> dict[str, Any]:
    """Apaga as gravações decodificadas (as de hoje só se pedido); os resultados ficam."""
    if ESTADO.tarefa is not None and ESTADO.tarefa.rodando:
        raise RuntimeError("espere a tarefa que está rodando terminar")
    provas = RAIZ / "dados" / "prova"
    feito = painel.liberar_espaco(provas, pasta_de_hoje().name, bool(d.get("incluir_hoje")))
    return {**feito, **painel.espaco_das_gravacoes(provas, pasta_de_hoje().name)}


def rota_simular(_: Manipulador, d: dict[str, Any]) -> dict[str, Any]:
    """Começa um ensaio simulado (sem rádio): o TX gera, o canal soma ruído, o RX decodifica."""
    arquivo = _arquivo_do_pedido(d)
    if not arquivo.is_file():
        raise ValueError(SEM_ARQUIVO)
    prova_ = str(d["prova"])
    perfil = str(d.get("perfil") or painel.PERFIL_PADRAO[prova_])
    painel.PedidoRx(prova_, perfil, 0.0).argumentos()  # confere prova e perfil
    duracao = _numero(d, "duracao_s") or (50.0 if prova_ == "b" else 10.0)
    ebn0 = _numero(d, "ebn0_db") or 20.0
    argumentos = [str(arquivo), "--prova", prova_, "--perfil", perfil, "--ebn0-db", f"{ebn0:g}"]
    argumentos += ["--duracao-s", f"{duracao:g}"]
    if _texto(d, "posicao"):
        argumentos += ["--posicao", str(d["posicao"])]
    if _numero(d, "distancia_m") is not None:
        argumentos += ["--distancia-m", f"{_numero(d, 'distancia_m'):g}"]
    ESTADO.iniciar("simulado", "ensaio_simulado.py", argumentos, 0.0)
    return {"ok": True}


def rota_alcance(_: Manipulador, d: dict[str, Any]) -> dict[str, Any]:
    """Começa o relatorio_alcance.py com as distâncias digitadas."""
    pasta = RAIZ / str(d["pasta"])
    pares = [f"{nome}={valor}" for nome, valor in dict(d.get("distancias") or {}).items()
             if str(valor).strip()]  # fmt: skip
    argumentos = [str(pasta), "--distancias", *pares] if pares else [str(pasta)]
    ESTADO.iniciar("alcance", "relatorio_alcance.py", argumentos, 0.0)
    return {"ok": True}


def rota_imagens(_: Manipulador, __: dict[str, Any]) -> dict[str, Any]:
    """As figuras do projeto, em grupos."""
    return {"grupos": painel.listar_imagens(RAIZ)}


ROTAS_GET: dict[str, Rota] = {
    "/api/estado": rota_estado, "/api/quadro_ao_vivo": rota_quadro_ao_vivo,
    "/api/ensaios": rota_ensaios, "/api/resultado": rota_resultado,
    "/api/posicoes": rota_posicoes, "/api/imagens": rota_imagens,
    "/api/arquivos": rota_arquivos, "/api/trecho": rota_trecho, "/api/espaco": rota_espaco,
}  # fmt: skip
ROTAS_POST: dict[str, Rota] = {
    "/api/preferencias": rota_preferencias, "/api/plutos": rota_plutos,
    "/api/tx": rota_tx, "/api/rx": rota_rx,
    "/api/canal": rota_canal, "/api/tom": rota_tom, "/api/calibrar": rota_calibrar,
    "/api/aplicar_calibracao": rota_aplicar_calibracao, "/api/ambiente": rota_ambiente,
    "/api/parar": rota_parar, "/api/ao_vivo": rota_ao_vivo, "/api/alcance": rota_alcance,
    "/api/simular": rota_simular, "/api/usar_arquivo": rota_usar_arquivo,
    "/api/abrir_pasta": rota_abrir_pasta, "/api/distancia": rota_distancia,
    "/api/liberar": rota_liberar,
}  # fmt: skip


class Manipulador(BaseHTTPRequestHandler):
    """Atende a página: arquivos estáticos, arquivos do projeto e a API em JSON."""

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 (assinatura da base)
        """Silencioso: a página pergunta o estado duas vezes por segundo."""

    def do_GET(self) -> None:
        """Página, arquivos estáticos, arquivos do projeto ou API."""
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path in ROTAS_GET:
            self._api(ROTAS_GET[url.path], q)
        elif url.path == "/arquivo":
            self._arquivo_do_projeto(str(q.get("c", "")))
        else:
            self._estatico(url.path)

    def do_POST(self) -> None:
        """API que muda alguma coisa (começa tarefa, guarda preferência...)."""
        url = urlparse(self.path)
        tamanho = int(self.headers.get("Content-Length") or 0)
        if tamanho > painel.MAX_ARQUIVO_BYTES:
            self._responder(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"erro": "arquivo grande demais"})
            return
        corpo = self.rfile.read(tamanho)
        if url.path == "/api/receber_arquivo":
            nome = unquote(self.headers.get("X-Nome") or "")
            self._api(rota_receber_arquivo, {"nome": nome, "dados": corpo})
            return
        try:
            dados = json.loads(corpo or b"{}")
        except ValueError:
            dados = {}
        rota = ROTAS_POST.get(url.path)
        if rota is None:
            self._responder(HTTPStatus.NOT_FOUND, {"erro": "rota desconhecida"})
            return
        self._api(rota, dados if isinstance(dados, dict) else {})

    def _api(self, rota: Rota, dados: dict[str, Any]) -> None:
        try:
            self._responder(HTTPStatus.OK, rota(self, dados))
        except (ValueError, KeyError, RuntimeError, OSError) as erro:
            self._responder(HTTPStatus.BAD_REQUEST, {"erro": str(erro)})

    def _responder(self, status: HTTPStatus, corpo: Any) -> None:
        dados = json.dumps(corpo, ensure_ascii=False, default=_para_json).encode("utf-8")
        self._enviar(status, dados, "application/json; charset=utf-8")

    def _enviar(self, status: HTTPStatus, dados: bytes, tipo: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(dados)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(dados)

    def _estatico(self, caminho: str) -> None:
        nome = "index.html" if caminho in ("", "/") else caminho.lstrip("/")
        arquivo = (WEB / nome).resolve()
        if not arquivo.is_relative_to(WEB.resolve()) or not arquivo.is_file():
            self._enviar(HTTPStatus.NOT_FOUND, b"nao encontrado", "text/plain")
            return
        tipo = mimetypes.guess_type(arquivo.name)[0] or "application/octet-stream"
        texto = tipo.startswith("text") or tipo.endswith("javascript")
        self._enviar(
            HTTPStatus.OK, arquivo.read_bytes(), f"{tipo}; charset=utf-8" if texto else tipo
        )

    def _arquivo_do_projeto(self, pedido: str) -> None:
        try:
            arquivo = painel.caminho_seguro(RAIZ, pedido)
        except (PermissionError, FileNotFoundError) as erro:
            self._enviar(HTTPStatus.NOT_FOUND, str(erro).encode("utf-8"), "text/plain")
            return
        tipo = mimetypes.guess_type(arquivo.name)[0] or "application/octet-stream"
        self._enviar(HTTPStatus.OK, arquivo.read_bytes(), tipo)


def _para_json(valor: Any) -> Any:
    if isinstance(valor, Path):
        return str(valor)
    if isinstance(valor, np.generic):
        return valor.item()
    raise TypeError(f"não serializável: {type(valor)}")


def criar_servidor(porta: int = PORTA_PADRAO) -> ThreadingHTTPServer:
    """O servidor do painel, só neste computador."""
    return ThreadingHTTPServer(("127.0.0.1", porta), Manipulador)


def main() -> int:
    """Sobe o servidor e abre o navegador."""
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--porta", type=int, default=PORTA_PADRAO)
    p.add_argument("--sem-navegador", action="store_true")
    args = p.parse_args()
    servidor = criar_servidor(args.porta)
    endereco = f"http://127.0.0.1:{args.porta}"
    print(f"Painel da prova em {endereco}  (feche esta janela para encerrar)", flush=True)
    if not args.sem_navegador:
        threading.Timer(0.8, webbrowser.open, args=(endereco,)).start()
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        rota_parar(None, {})  # type: ignore[arg-type]
        servidor.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
