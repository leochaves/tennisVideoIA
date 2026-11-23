@echo off
rem Abre o painel do Tennis Video IA (sem janela de console).
cd /d "%~dp0"
start "" .venv\Scripts\pythonw.exe painel.py
