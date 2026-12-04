# Avisos de terceiros

O Tennis Video IA é distribuído sob a licença **GNU AGPL-3.0** (arquivo `LICENSE`).
O instalador para Windows leva junto, sem modificações, os programas e bibliotecas abaixo.
Cada um continua sob a sua própria licença.

| Componente | Para quê | Licença | Código-fonte |
|---|---|---|---|
| Python 3.11 (versão embutida) | roda o app | PSF License | https://www.python.org/downloads/source/ |
| FFmpeg 8 (build "essentials" de gyan.dev) | lê e grava os vídeos | GPL-3.0 | https://www.gyan.dev/ffmpeg/builds/ · https://ffmpeg.org/download.html |
| NumPy | cálculo | BSD-3-Clause | https://github.com/numpy/numpy |
| OpenCV (opencv-python) | imagem e vídeo | Apache-2.0 (bibliotecas internas: ver o pacote) | https://github.com/opencv/opencv-python |
| Pillow | placar no vídeo | MIT-CMU (HPND) | https://github.com/python-pillow/Pillow |
| SciPy | IA de pontos | BSD-3-Clause | https://github.com/scipy/scipy |
| scikit-learn | IA de pontos | BSD-3-Clause | https://github.com/scikit-learn/scikit-learn |
| joblib | IA de pontos | BSD-3-Clause | https://github.com/joblib/joblib |
| pywebview, pythonnet, bottle, proxy_tools | janela do app | BSD-3-Clause / MIT | https://github.com/r0x0r/pywebview |
| TrackNetV3 (código e pesos) | achar a bola (vídeo vertical) | MIT, © 2024 alenzenx | https://github.com/alenzenx/TrackNetV3 |
| YOLOv8n (pesos) | achar o jogador (vídeo vertical) | AGPL-3.0, © Ultralytics | https://github.com/ultralytics/ultralytics |

Baixados pelo próprio app **só se a pessoa escolher o vídeo vertical** (não vêm no instalador):

| Componente | Licença | Código-fonte |
|---|---|---|
| PyTorch, torchvision | BSD-3-Clause | https://github.com/pytorch/pytorch |
| Ultralytics (YOLO) | AGPL-3.0 | https://github.com/ultralytics/ultralytics |

O FFmpeg incluído é a compilação pronta da gyan.dev, sem alterações. O código-fonte exato
correspondente está disponível nos links acima; se precisar de uma cópia, abra uma issue no repositório.
