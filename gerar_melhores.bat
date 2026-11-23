@echo off
rem Gera o video so com os pontos marcados como destaque (tecla H no marcador).
rem Uso: clique duplo (jogo padrao) ou arraste outro video .mp4 em cima deste arquivo.
cd /d "%~dp0"
set VIDEO=%~1
if "%VIDEO%"=="" set VIDEO=videos\20251212_091133.mp4
set JSON=%VIDEO:.mp4=_match.json%
set SAIDA=%VIDEO:.mp4=_melhores.mp4%
.venv\Scripts\python.exe scripts\render_highlights.py "%VIDEO%" "%JSON%" --so-destaques --out "%SAIDA%"
pause
