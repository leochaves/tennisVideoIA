"""Gera versão vertical (9:16) dos pontos, com a "câmera" seguindo o jogador da frente.

    python vertical.py jogo.mp4                    # usa <jogo>_pontos/pontos.json
    python vertical.py jogo.mp4 --pontos saida/sample4/pontos.json --nvenc
    python vertical.py jogo.mp4 --inicio 10 --fim 25   # só um trecho, sem pontos.json

Como funciona:
  1. Para cada ponto, lê o vídeo a 10 quadros/s em baixa resolução e detecta pessoas
     com YOLO; o jogador seguido é a maior pessoa na metade de baixo da imagem.
  2. A posição horizontal dele é interpolada nos buracos e suavizada olhando para
     frente e para trás (como é offline, a câmera "antecipa" o movimento sem atraso).
  3. Recorta uma janela 9:16 da altura inteira, que desliza na horizontal, e escala
     para 1080x1920. O áudio original é mantido.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from scipy import ndimage

FPS_TRACK = 10
LARG_TRACK, ALT_TRACK = 640, 360
MODELO = Path(r"C:\desenv\repos\tennisVideoIA\yolov8n.pt")


def info_video(video: Path) -> tuple[int, int, float]:
    saida = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height,r_frame_rate", "-of", "csv=p=0", str(video)],
        capture_output=True, text=True, check=True).stdout.strip().split(",")
    num, den = saida[2].split("/")
    return int(saida[0]), int(saida[1]), int(num) / int(den)


def ler_quadros(video: Path, inicio: float, duracao: float, filtro: str, larg: int, alt: int):
    """Gera quadros BGR (alt, larg, 3) do trecho, um por vez."""
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{inicio:.3f}", "-t", f"{duracao:.3f}", "-i", str(video),
           "-an", "-vf", filtro, "-pix_fmt", "bgr24", "-f", "rawvideo", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    tam = larg * alt * 3
    try:
        while True:
            buf = proc.stdout.read(tam)
            if len(buf) < tam:
                break
            yield np.frombuffer(buf, np.uint8).reshape(alt, larg, 3)
    finally:
        proc.stdout.close()
        proc.wait()


def rastrear(modelo, video: Path, inicio: float, duracao: float) -> np.ndarray:
    """Centro x (0–1) do jogador da frente a cada 1/FPS_TRACK s; NaN onde não achou."""
    filtro = f"fps={FPS_TRACK},scale={LARG_TRACK}:{ALT_TRACK}"
    quadros = list(ler_quadros(video, inicio, duracao, filtro, LARG_TRACK, ALT_TRACK))
    centros = np.full(len(quadros), np.nan)
    for k in range(0, len(quadros), 32):
        resultados = modelo.predict(quadros[k:k + 32], classes=[0], conf=0.3, imgsz=640,
                                    device=0, half=True, verbose=False)
        for j, r in enumerate(resultados):
            caixas = r.boxes.xyxy.cpu().numpy()
            # Só quem tem os pés na metade de baixo: ignora adversário e gente atrás da quadra.
            caixas = caixas[caixas[:, 3] > ALT_TRACK * 0.5]
            if len(caixas):
                area = (caixas[:, 2] - caixas[:, 0]) * (caixas[:, 3] - caixas[:, 1])
                x1, _, x2, _ = caixas[np.argmax(area)]
                centros[k + j] = (x1 + x2) / 2 / LARG_TRACK
    return centros


def trajetoria(centros: np.ndarray, n_quadros: int, fps: float, suavizar_s: float) -> np.ndarray:
    """Centros esparsos (com NaN) → centro x suavizado (0–1) para cada quadro de saída."""
    ok = np.isfinite(centros)
    if not ok.any():
        return np.full(n_quadros, 0.5)
    t_track = np.arange(len(centros)) / FPS_TRACK
    cheio = np.interp(t_track, t_track[ok], centros[ok])
    liso = ndimage.gaussian_filter1d(cheio, suavizar_s * FPS_TRACK, mode="nearest")
    return np.interp(np.arange(n_quadros) / fps, t_track, liso)


def renderizar(video: Path, inicio: float, duracao: float, cx: np.ndarray, info: tuple[int, int, float],
               saida: Path, nvenc: bool) -> None:
    larg, alt, fps = info
    janela = round(alt * 9 / 16) // 2 * 2
    xs = np.clip(np.round(cx * larg - janela / 2), 0, larg - janela).astype(int)
    if nvenc:
        codec_v = ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "21"]
    else:
        codec_v = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]
    cmd = ["ffmpeg", "-v", "error", "-y",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{janela}x{alt}", "-r", f"{fps}", "-i", "-",
           "-ss", f"{inicio:.3f}", "-t", f"{duracao:.3f}", "-i", str(video),
           "-map", "0:v", "-map", "1:a?", "-vf", "scale=1080:1920:flags=lanczos", *codec_v,
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2",
           "-video_track_timescale", "90000", "-shortest", str(saida)]
    enc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for i, q in enumerate(ler_quadros(video, inicio, duracao, "null", larg, alt)):
            x = xs[min(i, len(xs) - 1)]
            enc.stdin.write(np.ascontiguousarray(q[:, x:x + janela]).tobytes())
    finally:
        enc.stdin.close()
        if enc.wait() != 0:
            raise RuntimeError(f"ffmpeg falhou ao gerar {saida.name}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Versão vertical dos pontos seguindo o jogador.")
    ap.add_argument("video", type=Path)
    ap.add_argument("--pontos", type=Path, help="pontos.json (padrão: <video>_pontos/pontos.json)")
    ap.add_argument("--inicio", type=float, help="em vez de pontos.json, um trecho só")
    ap.add_argument("--fim", type=float)
    ap.add_argument("--suavizar", type=float, default=0.6, help="segundos; maior = câmera mais lenta")
    ap.add_argument("--saida", type=Path)
    ap.add_argument("--nvenc", action="store_true")
    a = ap.parse_args()

    if a.inicio is not None:
        trechos = [(a.inicio, a.fim)]
    else:
        arq = a.pontos or a.video.with_name(a.video.stem + "_pontos") / "pontos.json"
        if not arq.is_file():
            sys.exit(f"Não achei {arq}; rode pontos.py/detectar.py antes ou passe --inicio/--fim.")
        trechos = [(p["inicio"], p["fim"]) for p in json.loads(arq.read_text(encoding="utf-8"))["pontos"]]
    destino = a.saida or a.video.with_name(a.video.stem + "_vertical.mp4")

    from ultralytics import YOLO
    modelo = YOLO(str(MODELO))
    info = info_video(a.video)
    tmp = Path(tempfile.mkdtemp(prefix="vertical_"))
    try:
        arquivos = []
        for i, (ini, fim) in enumerate(trechos, 1):
            dur = fim - ini
            print(f"  ponto {i}/{len(trechos)}: {ini:.1f}s → {fim:.1f}s", flush=True)
            centros = rastrear(modelo, a.video, ini, dur)
            achou = np.isfinite(centros).mean()
            cx = trajetoria(centros, int(np.ceil(dur * info[2])) + 1, info[2], a.suavizar)
            print(f"    jogador encontrado em {achou:.0%} dos quadros", flush=True)
            arq = tmp / f"seg_{i:04}.mp4"
            renderizar(a.video, ini, dur, cx, info, arq, a.nvenc)
            arquivos.append(arq)

        lista = tmp / "lista.txt"
        lista.write_text("".join(f"file '{f.as_posix()}'\n" for f in arquivos), encoding="utf-8")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lista),
                        "-c", "copy", "-movflags", "+faststart", str(destino)], check=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"Vídeo gerado: {destino}")


if __name__ == "__main__":
    main()
