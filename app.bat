@echo off
rem Abre o Tennis Video IA (painel + marcador numa janela so, sem console).
cd /d "%~dp0"
start "" .venv\Scripts\pythonw.exe app\app.py
