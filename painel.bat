@echo off
rem Painel da prova: dois cliques aqui (ou: painel.bat --rx para abrir na aba RX)
cd /d "%~dp0"
set PYTHONPATH=%~dp0
start "" ".venv\Scripts\pythonw.exe" scripts\painel.py %*
