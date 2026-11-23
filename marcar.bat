@echo off
rem Abre o marcador de pontos continuando de onde parou.
rem Uso: clique duplo (usa o jogo padrao) ou arraste outro video .mp4 em cima deste arquivo.
cd /d "%~dp0"
set VIDEO=%~1
if "%VIDEO%"=="" set VIDEO=videos\20251212_091133.mp4
.venv\Scripts\python.exe scripts\match_marker.py "%VIDEO%" --retomar --p1 Leo --p2 Marcelo
pause
