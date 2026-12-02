"""Painel gráfico da prova: TX, RX e alcance com botões, sem colar comando no terminal.

Uso (ou dois cliques no painel.bat da raiz do repositório):
    python scripts/painel.py          abre na aba TX
    python scripts/painel.py --rx     abre na aba RX

Por baixo o painel roda os mesmos prova_tx.py e prova_rx.py que foram ao ar em 25 e
26/11 e lê os registros que eles deixam; a lógica que dá para testar sem tela está em
sdrlink/painel.py.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

import matplotlib
import matplotlib.image
import numpy as np
from scipy import signal

matplotlib.use("TkAgg")
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

from sdrlink import config, painel
from sdrlink.transmissor import TAMANHO_PAYLOAD

RAIZ = Path(__file__).resolve().parents[1]
TASKKILL = str(Path(os.environ.get("SYSTEMROOT", "C:/Windows")) / "System32" / "taskkill.exe")
AVISO_MAX = 70  # caracteres que cabem na faixa de aviso
PREFERENCIAS = Path.home() / ".sdrlink_painel.json"
INTERVALO_MS = 100
LINHAS_POR_CICLO = 200
CORES = {"cinza": "#6b7280", "azul": "#1d4ed8", "verde": "#15803d", "vermelho": "#b91c1c",
         "laranja": "#c2410c"}  # fmt: skip
ESPECTRO_AO_VIVO_MAX = 100_000  # quadros do espectro ao vivo (o laço sempre termina)
TRECHO_ESPECTRO_S = 2.0
ESPERA_RTL_MS = 1500  # o espectro ao vivo termina a captura e solta o RTL
FONTE_GRANDE = ("Segoe UI", 20, "bold")
FONTE_MEDIA = ("Segoe UI", 11)
FONTE_CARTAO = ("Segoe UI", 13, "bold")


def nova_tela(figura: Figure, pai: tk.Misc) -> Any:
    """A área de desenho do Matplotlib dentro da janela (o Matplotlib não tem tipos para ela)."""
    tela = FigureCanvasTkAgg(figura, master=pai)  # type: ignore[no-untyped-call]
    tela.get_tk_widget().pack(fill="both", expand=True)  # type: ignore[no-untyped-call]
    return tela


def pasta_de_hoje() -> Path:
    """dados/prova/<AAAAMMDD>, onde o prova_tx e o prova_rx gravam."""
    return RAIZ / "dados" / "prova" / datetime.now().strftime("%Y%m%d")


def ler_preferencias() -> dict[str, Any]:
    """O endereço do Pluto, o último arquivo e os ganhos da última vez."""
    try:
        dados = json.loads(PREFERENCIAS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return dados if isinstance(dados, dict) else {}


def salvar_preferencias(**valores: Any) -> None:
    """Guarda as escolhas para a próxima vez (não é crítico se falhar)."""
    dados = ler_preferencias() | valores
    try:
        PREFERENCIAS.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        return


class Execucao:
    """Roda um script do projeto em segundo plano e entrega a saída linha a linha."""

    def __init__(self) -> None:
        """Nada rodando."""
        self.processo: subprocess.Popen[str] | None = None
        self.linhas: queue.Queue[str | None] = queue.Queue()

    @property
    def rodando(self) -> bool:
        """True enquanto o script não terminou."""
        return self.processo is not None and self.processo.poll() is None

    def iniciar(self, script: str, argumentos: list[str]) -> None:
        """Começa o script; a saída vai para a fila (None no fim)."""
        ambiente = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1",
                    "PYTHONPATH": str(RAIZ)}  # fmt: skip
        comando = [sys.executable, str(RAIZ / "scripts" / script), *argumentos]
        self.linhas.put(f"$ {script} {' '.join(argumentos)}")
        self.processo = subprocess.Popen(  # noqa: S603 (só os scripts do projeto)
            comando, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace", cwd=RAIZ, env=ambiente,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )  # fmt: skip
        threading.Thread(target=self._ler, daemon=True).start()

    def _ler(self) -> None:
        processo = self.processo
        if processo is None or processo.stdout is None:
            return
        for linha in processo.stdout:
            self.linhas.put(linha.rstrip("\n"))
        processo.wait()
        self.linhas.put(None)

    def parar(self) -> None:
        """Mata o script e os filhos dele (o transmitir.py segura o Pluto)."""
        if not self.rodando or self.processo is None:
            return
        subprocess.run(  # noqa: S603 (ferramenta do Windows)
            [TASKKILL, "/T", "/F", "/PID", str(self.processo.pid)],
            capture_output=True, check=False,
        )  # fmt: skip

    def novas_linhas(self) -> list[str | None]:
        """O que chegou desde a última chamada (no máximo LINHAS_POR_CICLO)."""
        saida: list[str | None] = []
        for _ in range(LINHAS_POR_CICLO):
            try:
                saida.append(self.linhas.get_nowait())
            except queue.Empty:
                break
        return saida


class Aviso(tk.Label):
    """A faixa grande de estado (GERANDO, PRONTO, NO AR...) com cor."""

    def __init__(self, pai: tk.Misc) -> None:
        """Começa em espera."""
        super().__init__(pai, font=FONTE_GRANDE, fg="white", bg=CORES["cinza"], pady=10)
        self.mostrar("Pronto para começar", "cinza")

    def mostrar(self, texto: str, cor: str) -> None:
        """Troca o texto e a cor."""
        self.configure(text=texto, bg=CORES[cor])


def caixa_de_registro(pai: tk.Misc, altura: int = 8) -> tk.Text:
    """A área de texto com a saída do script, para o caso de erro."""
    return tk.Text(pai, height=altura, font=("Consolas", 9), wrap="word", state="disabled")


def escrever(caixa: tk.Text, linha: str) -> None:
    """Acrescenta uma linha no fim da caixa de registro."""
    caixa.configure(state="normal")
    caixa.insert("end", linha + "\n")
    caixa.see("end")
    caixa.configure(state="disabled")


def numero_ou_none(texto: str) -> float | None:
    """O número do campo, ou None se estiver vazio."""
    texto = texto.strip().replace(",", ".")
    return float(texto) if texto else None


class AbaTx(ttk.Frame):
    """O PC do Pluto: arquivo, Pluto, prova, ganho e os botões de transmitir."""

    def __init__(self, pai: tk.Misc) -> None:
        """Monta a aba com as escolhas da última vez."""
        super().__init__(pai, padding=12)
        prefs = ler_preferencias()
        self.execucao = Execucao()
        self.arquivo = tk.StringVar(value=prefs.get("arquivo", ""))
        self.uri = tk.StringVar(value=prefs.get("uri", ""))
        self.prova = tk.StringVar(value="a")
        self.perfil = tk.StringVar(value=painel.PERFIL_PADRAO["a"])
        self.ganho = tk.DoubleVar(value=painel.GANHO_TX_MAXIMO_DB)
        self.deslocamento = tk.StringVar(value="")
        self.info_arquivo = tk.StringVar(value="")
        self.relogio = tk.StringVar(value="")
        self.fim_previsto: float | None = None
        self.duracao = painel.DURACAO_PROVA_S
        self._montar()
        self._atualizar_arquivo()

    def _montar(self) -> None:
        escolhas = ttk.LabelFrame(self, text="1. Configuração", padding=10)
        escolhas.pack(fill="x")
        self._linha_arquivo(escolhas)
        self._linha_pluto(escolhas)
        self._linha_prova(escolhas)
        self._linha_ganho(escolhas)
        botoes = ttk.LabelFrame(self, text="2. Transmitir", padding=10)
        botoes.pack(fill="x", pady=8)
        ttk.Button(botoes, text="Teste rápido (15 s)", command=lambda: self._transmitir(True)).pack(
            side="left", padx=4, ipady=6
        )
        ttk.Button(botoes, text="TRANSMITIR (60 s)", command=lambda: self._transmitir(False)).pack(
            side="left", padx=4, ipady=6
        )
        ttk.Button(botoes, text="Parar", command=self._parar).pack(side="left", padx=4, ipady=6)
        self.aviso = Aviso(self)
        self.aviso.pack(fill="x", pady=(4, 0))
        ttk.Label(self, textvariable=self.relogio, font=FONTE_MEDIA).pack(pady=4)
        self.registro = caixa_de_registro(self, 12)
        self.registro.pack(fill="both", expand=True)

    def _linha_arquivo(self, pai: ttk.LabelFrame) -> None:
        ttk.Label(pai, text="Arquivo do professor:").grid(row=0, column=0, sticky="w")
        ttk.Entry(pai, textvariable=self.arquivo, width=60).grid(row=0, column=1, sticky="we")
        ttk.Button(pai, text="Escolher...", command=self._escolher_arquivo).grid(row=0, column=2)
        ttk.Label(pai, textvariable=self.info_arquivo, foreground=CORES["azul"]).grid(
            row=1, column=1, sticky="w"
        )

    def _linha_pluto(self, pai: ttk.LabelFrame) -> None:
        ttk.Label(pai, text="Endereço do Pluto:").grid(row=2, column=0, sticky="w", pady=4)
        self.lista_uri = ttk.Combobox(pai, textvariable=self.uri, width=57)
        self.lista_uri.grid(row=2, column=1, sticky="we")
        ttk.Button(pai, text="Procurar Pluto", command=self._procurar_pluto).grid(row=2, column=2)

    def _linha_prova(self, pai: ttk.LabelFrame) -> None:
        ttk.Label(pai, text="Prova:").grid(row=3, column=0, sticky="w", pady=4)
        quadro = ttk.Frame(pai)
        quadro.grid(row=3, column=1, sticky="w")
        for valor, texto in (("a", "A (sala, velocidade)"), ("b", "B (externa, alcance)")):
            ttk.Radiobutton(quadro, text=texto, value=valor, variable=self.prova,
                            command=self._trocar_prova).pack(side="left", padx=6)  # fmt: skip
        ttk.Label(pai, text="Perfil:").grid(row=4, column=0, sticky="w")
        self.lista_perfil = ttk.Combobox(pai, textvariable=self.perfil, state="readonly", width=20,
                                         values=painel.PERFIS_DA_PROVA["a"])  # fmt: skip
        self.lista_perfil.grid(row=4, column=1, sticky="w")
        ttk.Label(pai, text="Deslocamento (Hz, opcional):").grid(row=5, column=0, sticky="w")
        ttk.Entry(pai, textvariable=self.deslocamento, width=12).grid(row=5, column=1, sticky="w")

    def _linha_ganho(self, pai: ttk.LabelFrame) -> None:
        ttk.Label(pai, text="Ganho do TX (dB):").grid(row=6, column=0, sticky="w", pady=4)
        quadro = ttk.Frame(pai)
        quadro.grid(row=6, column=1, sticky="w")
        ttk.Spinbox(quadro, from_=-89, to=0, increment=1, textvariable=self.ganho, width=6).pack(
            side="left"
        )
        ttk.Label(quadro, text="0 = máximo (padrão da prova, sem limite de potência)").pack(
            side="left", padx=6
        )

    def _escolher_arquivo(self) -> None:
        caminho = filedialog.askopenfilename(title="Arquivo do professor")
        if caminho:
            self.arquivo.set(caminho)
            self._atualizar_arquivo()

    def _atualizar_arquivo(self) -> None:
        caminho = Path(self.arquivo.get()) if self.arquivo.get() else None
        if caminho is None or not caminho.is_file():
            self.info_arquivo.set("escolha o arquivo que o professor entregou")
            return
        tamanho = caminho.stat().st_size
        pacotes = -(-tamanho // TAMANHO_PAYLOAD)
        self.info_arquivo.set(
            f"{tamanho:,} bytes = {pacotes:,} pacotes de 128 bytes".replace(",", ".")
        )

    def _trocar_prova(self) -> None:
        perfis = painel.PERFIS_DA_PROVA[self.prova.get()]
        self.lista_perfil.configure(values=perfis)
        self.perfil.set(painel.PERFIL_PADRAO[self.prova.get()])

    def _procurar_pluto(self) -> None:
        self.aviso.mostrar("Procurando o Pluto...", "azul")
        threading.Thread(target=self._procurar_em_segundo_plano, daemon=True).start()

    def _procurar_em_segundo_plano(self) -> None:
        from sdrlink.hw import pluto_tx  # noqa: PLC0415 (libiio só quando precisa)

        candidatos = [pluto_tx.URI_PADRAO, *pluto_tx.plutos_encontrados()]
        respondem = [u for u in dict.fromkeys(candidatos) if pluto_tx.pluto_responde(u)]
        self.after(0, lambda: self._mostrar_plutos(respondem))

    def _mostrar_plutos(self, uris: list[str]) -> None:
        self.lista_uri.configure(values=uris)
        if not uris:
            self.aviso.mostrar("Nenhum Pluto respondeu: confira o cabo USB", "vermelho")
            return
        self.uri.set(uris[0])
        salvar_preferencias(uri=uris[0])
        self.aviso.mostrar(f"Pluto encontrado: {uris[0]}", "verde")

    def _transmitir(self, teste: bool) -> None:
        if self.execucao.rodando:
            messagebox.showwarning("TX", "Já está transmitindo. Use Parar antes.")
            return
        try:
            argumentos = painel.PedidoTx(
                arquivo=Path(self.arquivo.get()), prova=self.prova.get(), perfil=self.perfil.get(),
                ganho_db=float(self.ganho.get()), uri=self.uri.get().strip() or None, teste=teste,
                deslocamento_hz=numero_ou_none(self.deslocamento.get()),
            ).argumentos()  # fmt: skip
        except (ValueError, tk.TclError) as erro:
            messagebox.showerror("TX", str(erro))
            return
        if not Path(self.arquivo.get()).is_file():
            messagebox.showerror("TX", "Escolha o arquivo do professor primeiro.")
            return
        salvar_preferencias(arquivo=self.arquivo.get(), uri=self.uri.get())
        self.duracao = painel.DURACAO_TESTE_S if teste else painel.DURACAO_PROVA_S
        self.aviso.mostrar("GERANDO O SINAL (cerca de 1 min)...", "azul")
        self.execucao.iniciar("prova_tx.py", argumentos)
        self.after(INTERVALO_MS, self._acompanhar)

    def _parar(self) -> None:
        self.execucao.parar()
        self.fim_previsto = None
        self.relogio.set("")
        self.aviso.mostrar("Parado", "cinza")

    def _acompanhar(self) -> None:
        for linha in self.execucao.novas_linhas():
            if linha is None:
                self._terminou()
                return
            escrever(self.registro, linha)
            self._etapa(painel.etapa_do_tx(linha))
        self._contar()
        self.after(INTERVALO_MS, self._acompanhar)

    def _etapa(self, etapa: str | None) -> None:
        agora = datetime.now().timestamp()
        if etapa == "pronto":
            self.aviso.mostrar("PRONTO: AVISE O RX PARA GRAVAR AGORA", "laranja")
            self.fim_previsto = agora + painel.ATRASO_TX_S + self.duracao
        elif etapa == "no_ar":
            self.aviso.mostrar("NO AR", "vermelho")
            self.fim_previsto = agora + self.duracao
        elif etapa == "erro":
            self.aviso.mostrar("ERRO: veja o registro abaixo", "vermelho")

    def _contar(self) -> None:
        if self.fim_previsto is None:
            return
        falta = self.fim_previsto - datetime.now().timestamp()
        self.relogio.set(f"faltam {max(falta, 0):.0f} s" if falta > 0 else "terminando...")

    def _terminou(self) -> None:
        self.fim_previsto = None
        self.relogio.set("")
        codigo = self.execucao.processo.returncode if self.execucao.processo else None
        if codigo == 0:
            self.aviso.mostrar("TRANSMISSÃO CONCLUÍDA", "verde")
        else:
            self.aviso.mostrar("TERMINOU COM ERRO: veja o registro", "vermelho")


class AbaRx(ttk.Frame):
    """O PC do RTL: espectro ao vivo, gravar e decodificar, e o quadro de resultados."""

    def __init__(self, pai: tk.Misc) -> None:
        """Monta a aba com as escolhas da última vez."""
        super().__init__(pai, padding=8)
        prefs = ler_preferencias()
        self.execucao = Execucao()
        self.prova = tk.StringVar(value="a")
        self.perfil = tk.StringVar(value=painel.PERFIL_PADRAO["a"])
        self.ganho = tk.DoubleVar(value=prefs.get("ganho_rx_a", painel.GANHO_RX_PADRAO_DB["a"]))
        self.posicao = tk.StringVar(value="P1")
        self.distancia = tk.StringVar(value="")
        self.deslocamento = tk.StringVar(value="")
        self.relogio = tk.StringVar(value="")
        self.fim_previsto: float | None = None
        self.ao_vivo = threading.Event()
        self.relatorio: Path | None = None
        self.pasta_saida: Path | None = None
        self.cartoes: dict[str, tk.StringVar] = {}
        self.ao_vivo_ligado = False
        self._montar()

    def _montar(self) -> None:
        esquerda = ttk.Frame(self)
        esquerda.pack(side="left", fill="y")
        direita = ttk.Frame(self)
        direita.pack(side="left", fill="both", expand=True, padx=(10, 0))
        self._escolhas(esquerda)
        self._botoes(esquerda)
        self.registro = caixa_de_registro(esquerda, 10)
        self.registro.pack(fill="both", expand=True, pady=(6, 0))
        self.aviso = Aviso(direita)
        self.aviso.pack(fill="x")
        ttk.Label(direita, textvariable=self.relogio, font=FONTE_MEDIA).pack()
        self._quadro_de_cartoes(direita)
        self._graficos(direita)
        self._mensagem(direita)

    def _escolhas(self, pai: ttk.Frame) -> None:
        caixa = ttk.LabelFrame(pai, text="1. Configuração", padding=8)
        caixa.pack(fill="x")
        for valor, texto in (("a", "Prova A (sala)"), ("b", "Prova B (externa)")):
            ttk.Radiobutton(caixa, text=texto, value=valor, variable=self.prova,
                            command=self._trocar_prova).pack(anchor="w")  # fmt: skip
        campos: list[tuple[str, tk.Variable]] = [
            ("Ganho do RTL (dB)", self.ganho), ("Posição", self.posicao),
            ("Distância (m, opcional)", self.distancia),
            ("Deslocamento (Hz, opcional)", self.deslocamento),
        ]  # fmt: skip
        ttk.Label(caixa, text="Perfil (o mesmo do TX)").pack(anchor="w", pady=(6, 0))
        self.lista_perfil = ttk.Combobox(caixa, textvariable=self.perfil, state="readonly",
                                         values=painel.PERFIS_DA_PROVA["a"], width=18)  # fmt: skip
        self.lista_perfil.pack(anchor="w")
        for rotulo, variavel in campos:
            ttk.Label(caixa, text=rotulo).pack(anchor="w", pady=(6, 0))
            ttk.Entry(caixa, textvariable=variavel, width=20).pack(anchor="w")

    def _botoes(self, pai: ttk.Frame) -> None:
        caixa = ttk.LabelFrame(pai, text="2. Receber", padding=8)
        caixa.pack(fill="x", pady=6)
        botoes: list[tuple[str, Callable[[], None]]] = [
            ("Espectro ao vivo (liga/desliga)", self._alternar_ao_vivo),
            ("Escolher canal (prova B, TX parado)", self._escolher_canal),
            ("Teste rápido (no PRONTO do TX)", lambda: self._receber(teste=True)),
            ("GRAVAR E DECODIFICAR (no PRONTO)", lambda: self._receber(teste=False)),
            ("Reprocessar uma gravação...", self._reprocessar),
            ("Parar", self._parar),
            ("Abrir a pasta dos resultados", self._abrir_pasta),
        ]
        for texto, acao in botoes:
            ttk.Button(caixa, text=texto, command=acao).pack(fill="x", pady=2, ipady=3)

    def _quadro_de_cartoes(self, pai: ttk.Frame) -> None:
        quadro = ttk.Frame(pai)
        quadro.pack(fill="x", pady=4)
        rotulos = ("Pacotes recebidos", "Bits úteis recebidos", "Goodput", "PER", "Eb/N0", "C/N0",
                   "Banda a 99%", "Offset", "Nível no RTL", "Posição", "Distância",
                   "Perfil")  # fmt: skip
        for n, rotulo in enumerate(rotulos):
            caixa = ttk.LabelFrame(quadro, text=rotulo, padding=4)
            caixa.grid(row=n // 6, column=n % 6, sticky="nsew", padx=2, pady=2)
            variavel = tk.StringVar(value="-")
            ttk.Label(caixa, textvariable=variavel, font=FONTE_CARTAO).pack()
            self.cartoes[rotulo] = variavel
        for coluna in range(6):
            quadro.columnconfigure(coluna, weight=1)
        self.recomendacao = tk.StringVar(value="")
        ttk.Label(pai, textvariable=self.recomendacao, font=FONTE_MEDIA,
                  foreground=CORES["azul"], wraplength=680).pack(anchor="w")  # fmt: skip

    def _graficos(self, pai: ttk.Frame) -> None:
        self.figura = Figure(figsize=(9, 3.2), dpi=90)
        self.eixo_espectro = self.figura.add_subplot(1, 2, 1)
        self.eixo_pacotes = self.figura.add_subplot(1, 2, 2)
        self.tela = nova_tela(self.figura, pai)
        self._eixos_vazios()

    def _eixos_vazios(self) -> None:
        self.eixo_espectro.clear()
        self.eixo_espectro.set_title("Espectro")
        self.eixo_espectro.set_xlabel("kHz em relação ao centro")
        self.eixo_pacotes.clear()
        self.eixo_pacotes.set_title("Pacotes aceitos por segundo")
        self.eixo_pacotes.set_xlabel("s")
        self.figura.tight_layout()
        self.tela.draw_idle()

    def _mensagem(self, pai: ttk.Frame) -> None:
        caixa = ttk.LabelFrame(pai, text="Mensagem recebida (arquivo remontado)", padding=4)
        caixa.pack(fill="x")
        self.texto_mensagem = tk.Text(caixa, height=7, font=("Consolas", 9), state="disabled")
        self.texto_mensagem.pack(fill="x")

    def _trocar_prova(self) -> None:
        prova_ = self.prova.get()
        self.lista_perfil.configure(values=painel.PERFIS_DA_PROVA[prova_])
        self.perfil.set(painel.PERFIL_PADRAO[prova_])
        self.ganho.set(painel.GANHO_RX_PADRAO_DB[prova_])

    def _argumentos(self, teste: bool, captura: Path | None = None) -> list[str] | None:
        try:
            return painel.PedidoRx(
                prova=self.prova.get(), perfil=self.perfil.get(), ganho_db=float(self.ganho.get()),
                teste=teste, posicao=self.posicao.get().strip() or None,
                distancia_m=numero_ou_none(self.distancia.get()),
                deslocamento_hz=numero_ou_none(self.deslocamento.get()), captura=captura,
            ).argumentos()  # fmt: skip
        except (ValueError, tk.TclError) as erro:
            messagebox.showerror("RX", str(erro))
            return None

    def _receber(self, teste: bool) -> None:
        argumentos = self._argumentos(teste)
        if argumentos is None or not self._pode_comecar():
            return
        segundos = painel.GRAVACAO_TESTE_S if teste else painel.GRAVACAO_PROVA_S
        self.pasta_saida = pasta_de_hoje()
        self._rodar("prova_rx.py", argumentos, f"GRAVANDO {segundos:g} s", segundos)

    def _reprocessar(self) -> None:
        caminho = filedialog.askopenfilename(title="Gravação (.npy)", initialdir=pasta_de_hoje(),
                                             filetypes=[("Gravação IQ", "*.npy")])  # fmt: skip
        if not caminho or not self._pode_comecar():
            return
        captura = Path(caminho)
        argumentos = self._argumentos(False, captura)
        if argumentos is None:
            return
        self.pasta_saida = captura.parent
        self._rodar(
            "prova_rx.py", [*argumentos, "--pasta", str(captura.parent)], "DECODIFICANDO", None
        )

    def _escolher_canal(self) -> None:
        if self._pode_comecar():
            self.pasta_saida = None
            self._rodar(
                "escolher_canal.py", ["--perfil", "prova-b"], "OUVINDO O CANAL (10 s)", 10.0
            )

    def _pode_comecar(self) -> bool:
        if self.execucao.rodando:
            messagebox.showwarning("RX", "Já tem uma gravação em andamento. Use Parar antes.")
            return False
        self.ao_vivo_ligado = self.ao_vivo.is_set()
        return True

    def _rodar(
        self, script: str, argumentos: list[str], aviso: str, segundos: float | None
    ) -> None:
        salvar_preferencias(**{f"ganho_rx_{self.prova.get()}": float(self.ganho.get())})
        self.relatorio = None
        self.aviso.mostrar(aviso, "vermelho")
        self.fim_previsto = None if segundos is None else datetime.now().timestamp() + segundos
        espera = ESPERA_RTL_MS if self.ao_vivo_ligado else 0
        self.ao_vivo.clear()  # o RTL só atende um programa por vez
        self.after(espera, lambda: self.execucao.iniciar(script, argumentos))
        self.after(espera + INTERVALO_MS, self._acompanhar)

    def _parar(self) -> None:
        self.ao_vivo.clear()
        self.execucao.parar()
        self.fim_previsto = None
        self.relogio.set("")
        self.aviso.mostrar("Parado", "cinza")

    def _abrir_pasta(self) -> None:
        pasta = self.pasta_saida or pasta_de_hoje()
        pasta.mkdir(parents=True, exist_ok=True)
        os.startfile(pasta)  # noqa: S606 (pasta do projeto)

    def _acompanhar(self) -> None:
        for linha in self.execucao.novas_linhas():
            if linha is None:
                self._terminou()
                return
            escrever(self.registro, linha)
            self._etapa(linha)
        if self.fim_previsto is not None:
            falta = self.fim_previsto - datetime.now().timestamp()
            self.relogio.set(f"faltam {falta:.0f} s" if falta > 0 else "")
        self.after(INTERVALO_MS, self._acompanhar)

    def _etapa(self, linha: str) -> None:
        etapa = painel.etapa_do_rx(linha)
        if etapa == "decodificando":
            self.fim_previsto = None
            self.relogio.set("")
            self.aviso.mostrar("DECODIFICANDO (1 a 3 min)...", "azul")
        elif etapa == "relatorio":
            self.relatorio = painel.caminho_do_relatorio(linha)
        elif etapa == "erro":
            self.aviso.mostrar("ERRO: veja o registro ao lado", "vermelho")

    def _terminou(self) -> None:
        self.fim_previsto = None
        self.relogio.set("")
        if self.relatorio is None:
            ok = self.execucao.processo is not None and self.execucao.processo.returncode == 0
            self.aviso.mostrar("Concluído: veja o registro" if ok else "TERMINOU COM ERRO",
                               "verde" if ok else "vermelho")  # fmt: skip
            return
        try:
            resultado = painel.ler_resultado(self.relatorio)
        except (OSError, ValueError, KeyError) as erro:
            self.aviso.mostrar(f"Não consegui ler o resultado: {erro}", "vermelho")
            return
        self._mostrar(resultado)

    def _mostrar(self, r: painel.Resultado) -> None:
        veredito = (
            r.veredito if len(r.veredito) < AVISO_MAX else r.veredito[: AVISO_MAX - 3] + "..."
        )
        self.aviso.mostrar(veredito, "verde" if r.passou else "vermelho")
        for rotulo, valor in r.cartoes.items():
            if rotulo in self.cartoes:
                self.cartoes[rotulo].set(valor)
        self.recomendacao.set(
            f"Recomendação pelo sinal medido: {r.recomendacao}" if r.recomendacao else ""
        )
        self._grafico_de_pacotes(r.por_segundo)
        self._mostrar_mensagem(r.arquivo_recebido)
        if r.captura is not None:
            threading.Thread(target=self._espectro_da_captura, args=(r,), daemon=True).start()

    def _grafico_de_pacotes(self, por_segundo: list[int]) -> None:
        self.eixo_pacotes.clear()
        self.eixo_pacotes.bar(range(len(por_segundo)), por_segundo, width=1.0, color=CORES["azul"])
        self.eixo_pacotes.set_title("Pacotes aceitos por segundo")
        self.eixo_pacotes.set_xlabel("segundos desde o primeiro pacote")
        self.eixo_pacotes.grid(alpha=0.3)
        self.figura.tight_layout()
        self.tela.draw_idle()

    def _mostrar_mensagem(self, arquivo: Path | None) -> None:
        self.texto_mensagem.configure(state="normal")
        self.texto_mensagem.delete("1.0", "end")
        if arquivo is None:
            self.texto_mensagem.insert("end", "nenhum pacote recebido")
        else:
            p = painel.previa_do_arquivo(arquivo)
            cabecalho = f"{arquivo.name}: {p.tamanho:,} bytes".replace(",", ".")
            texto = f"{cabecalho}\nSHA-256 {p.sha256}\n" + "\n".join(p.hexa)
            self.texto_mensagem.insert("end", texto)
        self.texto_mensagem.configure(state="disabled")

    def _espectro_da_captura(self, r: painel.Resultado) -> None:
        perfil = config.perfil(r.perfil)
        x = np.load(r.captura, mmap_mode="r") if r.captura else np.zeros(1)
        meio = len(x) // 2
        trecho = np.asarray(x[meio : meio + int(TRECHO_ESPECTRO_S * perfil.taxa_sps)])
        f, p = signal.welch(trecho, perfil.taxa_sps, nperseg=4096, return_onesided=False)
        self.after(0, lambda: self._desenhar_espectro(f, p, r.limites_banda_khz, "do ensaio"))

    def _desenhar_espectro(self, f: Any, p: Any, limites: list[float], origem: str) -> None:
        f, p = np.fft.fftshift(f), np.fft.fftshift(p)
        self.eixo_espectro.clear()
        self.eixo_espectro.plot(f / 1e3, 10 * np.log10(p + 1e-20), lw=0.7, color=CORES["azul"])
        for v in limites:
            self.eixo_espectro.axvline(v, color=CORES["laranja"], ls="--", lw=1)
        self.eixo_espectro.set_title(f"Espectro {origem}")
        self.eixo_espectro.set_xlabel("kHz em relação ao centro")
        self.eixo_espectro.grid(alpha=0.3)
        self.figura.tight_layout()
        self.tela.draw_idle()

    def _alternar_ao_vivo(self) -> None:
        if self.ao_vivo.is_set():
            self.ao_vivo.clear()
            self.aviso.mostrar("Espectro ao vivo desligado", "cinza")
            return
        if self.execucao.rodando:
            messagebox.showwarning("RX", "O RTL está gravando agora.")
            return
        self.ao_vivo.set()
        self.aviso.mostrar("ESPECTRO AO VIVO (desligue antes de gravar)", "azul")
        threading.Thread(
            target=self._laco_ao_vivo, args=(float(self.ganho.get()),), daemon=True
        ).start()

    def _laco_ao_vivo(self, ganho_db: float) -> None:
        from sdrlink.hw import rtl_rx  # noqa: PLC0415 (librtlsdr só quando precisa)

        perfil = config.perfil(self.perfil.get())
        cfg = rtl_rx.ConfigRtl(perfil.lo_hz, perfil.taxa_sps, ganho_db)
        for _ in range(ESPECTRO_AO_VIVO_MAX):
            if not self.ao_vivo.is_set():
                return
            try:
                captura = rtl_rx.capturar(cfg, 2 * rtl_rx.AMOSTRAS_POR_LEITURA)
            except RuntimeError as erro:
                self.after(0, self._erro_ao_vivo, str(erro))
                self.ao_vivo.clear()
                return
            f, p = signal.welch(
                captura.amostras, perfil.taxa_sps, nperseg=2048, return_onesided=False
            )
            nivel = rtl_rx.nivel_eficaz_dbfs(captura.amostras)
            self.after(0, self._quadro_ao_vivo, f, p, nivel)

    def _erro_ao_vivo(self, erro: str) -> None:
        self.aviso.mostrar(f"RTL: {erro}"[:AVISO_MAX], "vermelho")

    def _quadro_ao_vivo(self, f: Any, p: Any, nivel: float) -> None:
        if not self.ao_vivo.is_set():
            return
        self._desenhar_espectro(f, p, [], f"ao vivo (nível {nivel:.1f} dBFS; alvo -20 a -12)")


class AbaAlcance(ttk.Frame):
    """Prova B: as posições gravadas, as distâncias e o relatório de alcance."""

    def __init__(self, pai: tk.Misc) -> None:
        """Monta a aba vazia; Atualizar lê as posições da pasta de hoje."""
        super().__init__(pai, padding=10)
        self.execucao = Execucao()
        self.pasta = tk.StringVar(value=str(pasta_de_hoje()))
        self.distancias: dict[str, tk.StringVar] = {}
        self.resumo = tk.StringVar(value="")
        topo = ttk.Frame(self)
        topo.pack(fill="x")
        ttk.Label(topo, text="Pasta da prova:").pack(side="left")
        ttk.Entry(topo, textvariable=self.pasta, width=70).pack(side="left", padx=4)
        ttk.Button(topo, text="Atualizar posições", command=self._atualizar).pack(side="left")
        self.tabela = ttk.Frame(self, padding=(0, 8))
        self.tabela.pack(fill="x")
        ttk.Button(self, text="GERAR RELATÓRIO DE ALCANCE", command=self._gerar).pack(ipady=6)
        ttk.Label(self, textvariable=self.resumo, font=FONTE_GRANDE).pack(pady=6)
        self.figura = Figure(figsize=(9, 3.6), dpi=90)
        self.tela = nova_tela(self.figura, self)

    def _atualizar(self) -> None:
        for filho in self.tabela.winfo_children():
            filho.destroy()
        self.distancias = {}
        posicoes = painel.posicoes_da_pasta(Path(self.pasta.get()))
        for coluna, titulo in enumerate(("Posição", "Resultado", "Distância (m)")):
            ttk.Label(self.tabela, text=titulo, font=("Segoe UI", 10, "bold")).grid(
                row=0, column=coluna, padx=8
            )
        for n, (nome, passou, distancia) in enumerate(posicoes, 1):
            ttk.Label(self.tabela, text=nome).grid(row=n, column=0, padx=8)
            cor = CORES["verde" if passou else "vermelho"]
            texto = "PASSOU" if passou else "não passou"
            ttk.Label(self.tabela, text=texto, foreground=cor).grid(row=n, column=1)
            variavel = tk.StringVar(value="" if distancia is None else f"{distancia:g}")
            ttk.Entry(self.tabela, textvariable=variavel, width=10).grid(row=n, column=2)
            self.distancias[nome] = variavel
        if not posicoes:
            ttk.Label(self.tabela, text="nenhuma posição da prova B nesta pasta").grid(
                row=1, column=0
            )

    def _gerar(self) -> None:
        pares = [
            f"{nome}={v.get().strip()}" for nome, v in self.distancias.items() if v.get().strip()
        ]
        argumentos = [self.pasta.get(), "--distancias", *pares] if pares else [self.pasta.get()]
        self.execucao.iniciar("relatorio_alcance.py", argumentos)
        self.after(INTERVALO_MS, self._acompanhar)

    def _acompanhar(self) -> None:
        for linha in self.execucao.novas_linhas():
            if linha is None:
                self._mostrar()
                return
            if linha.startswith("Maior distância validada"):
                self.resumo.set(linha.replace("*", ""))
        self.after(INTERVALO_MS, self._acompanhar)

    def _mostrar(self) -> None:
        imagem = Path(self.pasta.get()) / "alcance.png"
        self.figura.clear()
        if imagem.is_file():
            eixo = self.figura.add_subplot(1, 1, 1)
            eixo.imshow(matplotlib.image.imread(imagem))
            eixo.axis("off")
        self.tela.draw_idle()


def main() -> int:
    """Abre a janela na aba TX (ou na RX com --rx)."""
    janela = tk.Tk()
    janela.title("SisCom: painel da prova (Pluto → RTL-SDR)")
    janela.geometry("1300x860")
    abas = ttk.Notebook(janela)
    abas.pack(fill="both", expand=True)
    tx, rx, alcance = AbaTx(abas), AbaRx(abas), AbaAlcance(abas)
    abas.add(tx, text="  TX (Pluto)  ")
    abas.add(rx, text="  RX (RTL-SDR)  ")
    abas.add(alcance, text="  Alcance (prova B)  ")
    if "--rx" in sys.argv:
        abas.select(rx)  # type: ignore[no-untyped-call]

    def fechar() -> None:
        tx.execucao.parar()
        rx._parar()
        janela.destroy()

    janela.protocol("WM_DELETE_WINDOW", fechar)
    janela.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
