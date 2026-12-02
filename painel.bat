@echo off
rem Painel da prova: dois cliques aqui. Abre no navegador; feche esta janela para encerrar.
title SisCom - painel da prova
cd /d "%~dp0"
set PYTHONPATH=%~dp0
".venv\Scripts\python.exe" scripts\painel.py %*
