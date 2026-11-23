@echo off
rem Gera o video so com os pontos mais longos.
rem Uso: clique duplo (jogo padrao) ou arraste outro video .mp4 em cima deste arquivo.
cd /d "%~dp0"
set VIDEO=%~1
if "%VIDEO%"=="" set VIDEO=videos\20251212_091133.mp4
set JSON=%VIDEO:.mp4=_match.json%
set MIN=
set /p MIN=Duracao minima do ponto em segundos [20]:
if "%MIN%"=="" set MIN=20
set SAIDA=%VIDEO:.mp4=_longos.mp4%
.venv\Scripts\python.exe scripts\render_highlights.py "%VIDEO%" "%JSON%" --min-duracao %MIN% --out "%SAIDA%"
pause
