"""Baixa o pacote extra do vídeo vertical (PyTorch + ultralytics) para o Python do app.

    python scripts/instalar_vertical.py            # versão só processador (~700 MB)
    python scripts/instalar_vertical.py --nvidia   # versão com placa NVIDIA (~3 GB)
"""
import subprocess
import sys

TORCH_CUDA = "https://download.pytorch.org/whl/cu128"
TORCH_CPU = "https://download.pytorch.org/whl/cpu"


def pip(*args):
    print("$ pip " + " ".join(args), flush=True)
    r = subprocess.run([sys.executable, "-m", "pip", "install", "--no-warn-script-location",
                        "--progress-bar", "off", *args])
    if r.returncode:
        sys.exit(f"Falhou ({r.returncode}). Confira a internet e tente de novo.")


def main():
    nvidia = "--nvidia" in sys.argv
    print(f"[1/2] PyTorch ({'placa NVIDIA' if nvidia else 'processador'}) — é o maior, pode levar vários minutos", flush=True)
    pip("torch", "torchvision", "--index-url", TORCH_CUDA if nvidia else TORCH_CPU)
    print("[2/2] YOLO (ultralytics)", flush=True)
    pip("ultralytics")
    subprocess.run([sys.executable, "-c", "import torch, ultralytics; print('PyTorch', torch.__version__, "
                    "'· placa de vídeo:', 'sim' if torch.cuda.is_available() else 'não')"], check=True)
    print("Pronto: o vídeo vertical já pode ser gerado.", flush=True)


if __name__ == "__main__":
    main()
