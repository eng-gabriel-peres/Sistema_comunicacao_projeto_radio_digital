"""Registro de ensaios: versão do código e gravação de resultados em JSON.

Requisitos: PRC-03 (logs e registro de calibração auditáveis), CMP-C (versão
do código identificada em cada resultado).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


COMANDOS_GIT = {
    "versao": ("git", "describe", "--always"),
    "pendencias": ("git", "status", "--porcelain"),
}


def _git(nome: str) -> str | None:
    """Roda um dos comandos fixos de COMANDOS_GIT; devolve a saída ou None se falhar."""
    if nome not in COMANDOS_GIT:
        raise ValueError(f"comando git desconhecido: {nome}")
    try:
        resultado = subprocess.run(  # noqa: S603 (só comandos fixos de COMANDOS_GIT)
            list(COMANDOS_GIT[nome]),
            cwd=RAIZ,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return resultado.stdout.strip() if resultado.returncode == 0 else None


def versao_do_codigo(ignorar: tuple[str, ...] = ()) -> str:
    """Descrição do commit atual, com sufixo '-sujo' se houver qualquer pendência.

    "Pendência" inclui arquivo novo ainda fora do git: o `git describe --dirty`
    sozinho não percebe isso, e um registro poderia apontar para um commit que
    não contém o código que realmente rodou.
    Devolve 'desconhecida' se o git não estiver disponível.

    Args:
        ignorar: pastas (relativas à raiz, terminadas em "/") cujas pendências
            não contam; o gerador de relatório ignora a própria saída, entregas/.
    """
    versao = _git("versao")
    pendencias = _git("pendencias")
    if not versao or pendencias is None:
        return "desconhecida"
    # cada linha é "XY caminho" (ou "R  antigo -> novo"); a saída de _git perde o espaço
    # inicial da primeira linha, por isso a separação é pelo primeiro espaço, não pela coluna
    caminhos = [
        linha.split(maxsplit=1)[-1].split(" -> ")[-1].strip('"')
        for linha in pendencias.splitlines()
        if linha.strip()
    ]
    restantes = [c for c in caminhos if not c.startswith(ignorar)]
    return f"{versao}-sujo" if restantes else versao


def carimbo_de_tempo() -> str:
    """Data e hora locais no formato AAAAMMDD_HHMMSS, para nomes de arquivo."""
    return datetime.now().astimezone().strftime("%Y%m%d_%H%M%S")


def salvar_json(caminho: Path, dados: dict[str, object]) -> Path:
    """Grava um dicionário em JSON legível (UTF-8), criando a pasta se preciso.

    Raises:
        ValueError: se o caminho não terminar em .json ou o dicionário estiver vazio.
    """
    if caminho.suffix != ".json":
        raise ValueError(f"o arquivo de registro deve ser .json: {caminho}")
    if not dados:
        raise ValueError("nada para registrar")
    caminho.parent.mkdir(parents=True, exist_ok=True)
    texto = json.dumps(dados, indent=2, ensure_ascii=False) + "\n"
    caminho.write_text(texto, encoding="utf-8", newline="\n")  # LF, padrão do repositório
    return caminho


MAX_LINHAS_DO_ERRO = 30


def rodar_script(script: str, *argumentos: str) -> str:
    """Roda um script do projeto repassando a saída linha a linha; devolve o texto dela.

    Antes a saída do filho só aparecia quando ele terminava: o painel ficava minutos em
    "Decodificando" sem nenhuma notícia (02/12). Agora cada linha sai na hora, inclusive
    os avisos (a saída de erro vem junto).

    Raises:
        SystemExit: o script terminou com erro (com as últimas linhas da saída).
    """
    comando = [sys.executable, str(RAIZ / "scripts" / script), *argumentos]
    # o filho escreve em UTF-8 mesmo num PowerShell comum (bancada de 25/11)
    ambiente = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
    linhas: list[str] = []
    with subprocess.Popen(  # noqa: S603 (só os scripts do projeto)
        comando, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        encoding="utf-8", errors="replace", env=ambiente,
    ) as processo:  # fmt: skip
        if processo.stdout is not None:
            for linha in processo.stdout:
                linhas.append(linha.rstrip("\n"))
                sys.stdout.write(linhas[-1] + "\n")  # repassa ao pai na hora
                sys.stdout.flush()
        codigo = processo.wait()
    if codigo != 0:
        raise SystemExit(f"{script} falhou:\n" + "\n".join(linhas[-MAX_LINHAS_DO_ERRO:]))
    return "\n".join(linhas)
