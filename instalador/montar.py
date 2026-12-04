"""Monta a pasta do app para o instalador (instalador/build/app) e chama o Inno Setup.

    .venv\\Scripts\\python.exe instalador\\montar.py            # monta e gera o instalador
    .venv\\Scripts\\python.exe instalador\\montar.py --so-pasta  # só monta a pasta (para testar)
    ... --reusar-modelo  # não retreina a IA de pontos (~15 min): usa o modelo do último build

O que vai junto: Python 3.11 embutido + bibliotecas leves, o app, os scripts, a IA de pontos
(ia-pontos), o ffmpeg, o YOLO nano e os pesos do TrackNet. O PyTorch NÃO vai: o app baixa
quando a pessoa escolhe o vídeo vertical (scripts/instalar_vertical.py).
"""
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
AQUI = Path(__file__).resolve().parent
BUILD = AQUI / "build"
APP = BUILD / "app"
CACHE = AQUI / "cache"
IA_ORIGEM = RAIZ / "ia-pontos"
FFMPEG = Path(r"C:\ProgramData\chocolatey\lib\ffmpeg\tools\ffmpeg\bin")
PY_VERSAO = "3.11.9"
PY_URL = f"https://www.python.org/ftp/python/{PY_VERSAO}/python-{PY_VERSAO}-embed-amd64.zip"
# versões fixas = as do .venv. O OpenCV antes do 4.13 erra a posição (POS_MSEC) em vídeos HEVC do celular,
# e ele pede numpy 2; por isso o modelo da IA de pontos é retreinado aqui com o scikit-learn novo.
PACOTES = ["pip", "setuptools", "wheel", "numpy==2.4.3", "opencv-python==4.13.0.92", "pillow==11.3.0",
           "scipy==1.17.1", "scikit-learn==1.9.1", "joblib==1.6.0", "pythonnet==3.2.1", "typing_extensions"]
VIDEOS_TREINO = Path("D:/videos/video-tenis")   # jogos marcados usados para treinar o modelo que vai junto
PACOTES_FONTE = ["pywebview==6.2.1"]   # depende do proxy_tools, que só existe como código-fonte
ISCC = [Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"), Path(r"C:\Program Files\Inno Setup 6\ISCC.exe")]


def copiar_py(origem, destino, recursivo=False):
    """Copia só os .py (sem os backups .antes_* / .bak)."""
    destino.mkdir(parents=True, exist_ok=True)
    for arq in (origem.rglob("*.py") if recursivo else origem.glob("*.py")):
        if "__pycache__" in arq.parts:
            continue
        alvo = destino / arq.relative_to(origem)
        alvo.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(arq, alvo)


def python_embutido():
    CACHE.mkdir(exist_ok=True)
    zipado = CACHE / Path(PY_URL).name
    if not zipado.exists():
        print("Baixando", PY_URL)
        urllib.request.urlretrieve(PY_URL, zipado)
    destino = APP / "python"
    with zipfile.ZipFile(zipado) as z:
        z.extractall(destino)
    # sem o ._pth o Python embutido funciona como um normal: pasta do script no sys.path e Lib\site-packages
    for pth in destino.glob("python*._pth"):
        pth.unlink()
    print("Instalando bibliotecas:", " ".join(PACOTES))
    subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-compile",
                    "--target", str(destino / "Lib" / "site-packages"), "--python-version", "3.11",
                    "--platform", "win_amd64", "--only-binary=:all:", *PACOTES], check=True)
    subprocess.run([str(destino / "python.exe"), "-E", "-s", "-m", "pip", "install", "--disable-pip-version-check",
                    "--no-warn-script-location", *PACOTES_FONTE], check=True)


def treinar_modelo():
    """Treina o modelo da IA de pontos com o Python do instalador (o .joblib depende da versão do scikit-learn).
    Usa o cache de características do ia-pontos para não reprocessar os vídeos, e não leva o cache junto."""
    ia = APP / "ia"
    salvo = CACHE / "modelo.joblib"
    if "--reusar-modelo" in sys.argv and salvo.exists():   # o mesmo do último build (treinar leva ~15 min)
        shutil.copy2(salvo, ia / "modelo.joblib")
        return
    shutil.copytree(IA_ORIGEM / "_cache", ia / "_cache")
    env = dict(os.environ, PYTHONNOUSERSITE="1", PYTHONIOENCODING="utf-8",
               PATH=str(FFMPEG) + os.pathsep + os.environ.get("PATH", ""))
    env.pop("PYTHONPATH", None)
    subprocess.run([str(APP / "python" / "python.exe"), "-s", "-u", "treinar.py", str(VIDEOS_TREINO)],
                   cwd=ia, env=env, check=True)
    shutil.copy2(ia / "modelo.joblib", salvo)
    shutil.rmtree(ia / "_cache")
    shutil.rmtree(ia / "__pycache__", ignore_errors=True)


def main():
    if BUILD.exists():
        shutil.rmtree(BUILD)
    APP.mkdir(parents=True)
    python_embutido()

    # app (interface + Python), scripts e a IA de pontos
    shutil.copytree(RAIZ / "app", APP / "app", ignore=shutil.ignore_patterns("__pycache__", "*.antes_*", "*.bak", "*.log"))
    copiar_py(RAIZ / "scripts", APP / "scripts")
    copiar_py(IA_ORIGEM, APP / "ia")
    treinar_modelo()
    # vídeo vertical: o código do TrackNet e os pesos vão junto (o PyTorch é baixado depois)
    copiar_py(RAIZ / "third_party" / "TrackNetV3", APP / "third_party" / "TrackNetV3", recursivo=True)
    (APP / "models").mkdir()
    shutil.copy2(RAIZ / "models" / "tracknet_weights.pt", APP / "models")
    shutil.copy2(RAIZ / "yolov8n.pt", APP)
    (APP / "ffmpeg").mkdir()
    for exe in ("ffmpeg.exe", "ffprobe.exe"):
        shutil.copy2(FFMPEG / exe, APP / "ffmpeg")
    shutil.copy2(AQUI / "tennis.ico", APP / "tennis.ico")
    for doc in ("LICENSE", "AVISOS-DE-TERCEIROS.md"):
        shutil.copy2(RAIZ / doc, APP / doc)

    tamanho = sum(f.stat().st_size for f in APP.rglob("*") if f.is_file()) / 2**20
    print(f"Pasta pronta: {APP} ({tamanho:.0f} MB)")
    if "--so-pasta" in sys.argv:
        return
    iscc = next((c for c in ISCC if c.exists()), None)
    if not iscc:
        sys.exit("Não achei o Inno Setup 6 (ISCC.exe). Instale: winget install JRSoftware.InnoSetup")
    subprocess.run([str(iscc), str(AQUI / "instalador.iss")], check=True)


if __name__ == "__main__":
    main()
