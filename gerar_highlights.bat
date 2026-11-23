@echo off
rem Gera o video com todos os pontos marcados, com placar.
rem Uso: clique duplo (jogo padrao) ou arraste outro video .mp4 em cima deste arquivo.
cd /d "%~dp0"
set VIDEO=%~1
if "%VIDEO%"=="" set VIDEO=videos\20251212_091133.mp4
set JSON=%VIDEO:.mp4=_match.json%
.venv\Scripts\python.exe scripts\render_highlights.py "%VIDEO%" "%JSON%"
pause
