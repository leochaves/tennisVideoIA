"""Detecta pontos de tênis pelo som das batidas na bola e corta o vídeo.

Uso:
    python pontos.py jogo.mp4                 # só analisa (gera JSON + legendas .srt)
    python pontos.py jogo.mp4 --cortar        # analisa e gera o vídeo só com os pontos
    python pontos.py jogo.mp4 --cortar --nvenc  # idem, codificando na placa NVIDIA

Como funciona:
  1. Extrai o áudio (mono, 22 kHz) com ffmpeg.
  2. Filtra a faixa 1.5–9 kHz, onde o "pop" da raquete se destaca de voz e ruído grave.
  3. Calcula a energia a cada 5 ms e procura subidas bruscas (ataque rápido) que
     também caem rápido (decaimento) e ficam bem acima do ruído de fundo.
  4. Agrupa batidas próximas em pontos; pausas longas encerram o ponto.
  5. Para conferir: abra o vídeo original no VLC com o .srt gerado — cada ponto e
     cada batida detectada aparecem como legenda.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
from scipy import ndimage, signal

SR = 22050
HOP = 110                 # amostras por quadro de energia (~5 ms)
HOP_S = HOP / SR


@dataclass
class Params:
    banda_hz: tuple[float, float] = (1500.0, 9000.0)
    subida_db: float = 12.0        # quanto a energia precisa subir em ~20 ms
    acima_fundo_db: float = 15.0   # quanto o pico precisa ficar acima do ruído de fundo
    decaimento_db: float = 6.0     # quanto precisa cair até 80 ms depois do pico
    separacao_min_s: float = 0.25  # duas batidas não acontecem mais perto que isso
    pausa_max_s: float = 4.0       # intervalo maior que isso encerra o ponto
    batidas_min: int = 2           # pontos com menos batidas são descartados
    antes_s: float = 1.5           # margem antes da primeira batida
    depois_s: float = 2.0          # margem depois da última batida
    juntar_s: float = 1.0          # cortes mais próximos que isso viram um só


@dataclass
class Batida:
    t: float
    forca_db: float


@dataclass
class Ponto:
    inicio: float
    fim: float
    batidas: int
    primeira: float
    ultima: float


def extrair_audio(video: Path, inicio: float = 0.0, duracao: float | None = None) -> np.ndarray:
    trecho = ["-ss", f"{inicio:.3f}"] + (["-t", f"{duracao:.3f}"] if duracao else [])
    cmd = ["ffmpeg", "-v", "error", *trecho, "-i", str(video), "-vn", "-ac", "1",
           "-ar", str(SR), "-f", "f32le", "-"]
    res = subprocess.run(cmd, capture_output=True)
    if res.returncode != 0:
        sys.exit(f"ffmpeg falhou ao ler o áudio:\n{res.stderr.decode(errors='replace')}")
    audio = np.frombuffer(res.stdout, dtype=np.float32)
    if audio.size == 0:
        sys.exit("O vídeo não tem trilha de áudio.")
    return audio


def energia_db(audio: np.ndarray, p: Params) -> np.ndarray:
    sos = signal.butter(4, p.banda_hz, btype="band", fs=SR, output="sos")
    filtrado = signal.sosfiltfilt(sos, audio).astype(np.float32)
    janela = HOP * 2
    acumulado = np.concatenate(([0.0], np.cumsum(filtrado.astype(np.float64) ** 2)))
    inicios = np.arange(0, len(filtrado) - janela, HOP)
    energia = (acumulado[inicios + janela] - acumulado[inicios]) / janela
    return 10 * np.log10(energia + 1e-12)


def ruido_de_fundo(db: np.ndarray) -> np.ndarray:
    # Percentil 30 numa janela de ~2 s, calculado em blocos de 50 ms (rápido em vídeo longo).
    passo = 10
    reduzido = db[: len(db) // passo * passo].reshape(-1, passo).mean(axis=1)
    fundo = ndimage.percentile_filter(reduzido, 30, size=41, mode="nearest")
    fundo = np.repeat(fundo, passo)
    return np.pad(fundo, (0, len(db) - len(fundo)), mode="edge")


def detectar_batidas(db: np.ndarray, p: Params) -> list[Batida]:
    fundo = ruido_de_fundo(db)
    n = len(db)
    # Subida = energia agora menos o mínimo dos ~20 ms anteriores.
    anterior = np.minimum.reduce([np.roll(db, k) for k in range(1, 5)])
    anterior[:4] = db[:4]
    subida = db - anterior
    candidatos = np.flatnonzero((subida >= p.subida_db) & (db - fundo >= p.acima_fundo_db))

    passos_decai = int(0.08 / HOP_S)
    passos_pico = int(0.02 / HOP_S)
    batidas: list[Batida] = []
    for i in candidatos:
        fim_pico = min(n, i + passos_pico + 1)
        pico_i = i + int(np.argmax(db[i:fim_pico]))
        depois = min(n - 1, pico_i + passos_decai)
        if db[pico_i] - db[depois] < p.decaimento_db:
            continue
        # +HOP: o quadro i cobre [i, i+2] passos; o tempo é o centro dele.
        batidas.append(Batida(t=(pico_i + 1) * HOP_S, forca_db=float(db[pico_i] - fundo[pico_i])))

    # Vários candidatos da mesma batida: fica o mais forte dentro da separação mínima.
    batidas.sort(key=lambda b: -b.forca_db)
    escolhidas: list[Batida] = []
    for b in batidas:
        if all(abs(b.t - e.t) >= p.separacao_min_s for e in escolhidas):
            escolhidas.append(b)
    return sorted(escolhidas, key=lambda b: b.t)


def agrupar_pontos(batidas: list[Batida], duracao: float, p: Params) -> list[Ponto]:
    grupos: list[list[Batida]] = []
    for b in batidas:
        if grupos and b.t - grupos[-1][-1].t <= p.pausa_max_s:
            grupos[-1].append(b)
        else:
            grupos.append([b])

    pontos: list[Ponto] = []
    for g in grupos:
        if len(g) < p.batidas_min:
            continue
        inicio = max(0.0, g[0].t - p.antes_s)
        fim = min(duracao, g[-1].t + p.depois_s)
        if pontos and inicio - pontos[-1].fim <= p.juntar_s:
            ultimo = pontos[-1]
            ultimo.fim = fim
            ultimo.batidas += len(g)
            ultimo.ultima = g[-1].t
        else:
            pontos.append(Ponto(inicio, fim, len(g), g[0].t, g[-1].t))
    return pontos


def _tempo_srt(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def escrever_srt(caminho: Path, pontos: list[Ponto], batidas: list[Batida]) -> None:
    entradas = []
    for i, pt in enumerate(pontos, 1):
        entradas.append((pt.inicio, pt.fim, f"Ponto {i} — {pt.batidas} batidas"))
    for b in batidas:
        entradas.append((b.t, b.t + 0.25, f"● batida ({b.forca_db:.0f} dB)"))
    entradas.sort()
    linhas = []
    for n, (ini, fim, texto) in enumerate(entradas, 1):
        linhas += [str(n), f"{_tempo_srt(ini)} --> {_tempo_srt(fim)}", texto, ""]
    caminho.write_text("\n".join(linhas), encoding="utf-8")


def cortar_video(video: Path, pontos: list[Ponto], saida: Path, nvenc: bool) -> None:
    if nvenc:
        codec_v = ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "21"]
    else:
        codec_v = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]
    comum = codec_v + ["-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
                       "-ar", "48000", "-ac", "2", "-video_track_timescale", "90000"]

    tmp = Path(tempfile.mkdtemp(prefix="pontos_"))
    try:
        def cortar(args: tuple[int, Ponto]) -> Path:
            i, pt = args
            arq = tmp / f"seg_{i:04}.mp4"
            cmd = ["ffmpeg", "-v", "error", "-y", "-ss", f"{pt.inicio:.3f}", "-i", str(video),
                   "-t", f"{pt.fim - pt.inicio:.3f}", *comum, str(arq)]
            res = subprocess.run(cmd, capture_output=True)
            if res.returncode != 0:
                raise RuntimeError(res.stderr.decode(errors="replace"))
            return arq

        with ThreadPoolExecutor(max_workers=2 if nvenc else 3) as pool:
            arquivos = list(pool.map(cortar, enumerate(pontos)))

        lista = tmp / "lista.txt"
        lista.write_text("".join(f"file '{a.as_posix()}'\n" for a in arquivos), encoding="utf-8")
        cmd = ["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lista),
               "-c", "copy", "-movflags", "+faststart", str(saida)]
        res = subprocess.run(cmd, capture_output=True)
        if res.returncode != 0:
            raise RuntimeError(res.stderr.decode(errors="replace"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    padrao = Params()
    ap = argparse.ArgumentParser(description="Detecta pontos de tênis pelo som e corta o vídeo.")
    ap.add_argument("video", type=Path)
    ap.add_argument("--saida", type=Path, help="pasta de saída (padrão: <video>_pontos ao lado do vídeo)")
    ap.add_argument("--cortar", action="store_true", help="gera o vídeo só com os pontos")
    ap.add_argument("--nvenc", action="store_true", help="codifica na placa NVIDIA (mais rápido)")
    ap.add_argument("--subida", type=float, default=padrao.subida_db, help="dB de ataque (menor = mais sensível)")
    ap.add_argument("--acima-fundo", type=float, default=padrao.acima_fundo_db, help="dB acima do ruído (menor = mais sensível)")
    ap.add_argument("--decaimento", type=float, default=padrao.decaimento_db)
    ap.add_argument("--pausa", type=float, default=padrao.pausa_max_s, help="segundos sem batida que encerram o ponto")
    ap.add_argument("--batidas-min", type=int, default=padrao.batidas_min)
    ap.add_argument("--antes", type=float, default=padrao.antes_s)
    ap.add_argument("--depois", type=float, default=padrao.depois_s)
    a = ap.parse_args()

    if not a.video.is_file():
        sys.exit(f"Arquivo não encontrado: {a.video}")
    p = Params(subida_db=a.subida, acima_fundo_db=a.acima_fundo, decaimento_db=a.decaimento,
               pausa_max_s=a.pausa, batidas_min=a.batidas_min, antes_s=a.antes, depois_s=a.depois)
    saida = a.saida or a.video.with_name(a.video.stem + "_pontos")
    saida.mkdir(parents=True, exist_ok=True)

    print(f"Lendo áudio de {a.video.name}...")
    audio = extrair_audio(a.video)
    duracao = len(audio) / SR
    db = energia_db(audio, p)
    batidas = detectar_batidas(db, p)
    pontos = agrupar_pontos(batidas, duracao, p)

    total_pontos = sum(pt.fim - pt.inicio for pt in pontos)
    (saida / "pontos.json").write_text(json.dumps({
        "video": str(a.video), "duracao_s": round(duracao, 2), "parametros": asdict(p),
        "batidas": [{"t": round(b.t, 3), "forca_db": round(b.forca_db, 1)} for b in batidas],
        "pontos": [asdict(pt) | {"inicio": round(pt.inicio, 3), "fim": round(pt.fim, 3)} for pt in pontos],
    }, indent=2, ensure_ascii=False), encoding="utf-8")
    srt = saida / f"{a.video.stem}.srt"
    escrever_srt(srt, pontos, batidas)

    print(f"Duração: {duracao / 60:.1f} min | batidas: {len(batidas)} | pontos: {len(pontos)}")
    print(f"Tempo em jogo: {total_pontos / 60:.1f} min ({100 * total_pontos / duracao:.0f}% do vídeo)")
    for i, pt in enumerate(pontos, 1):
        print(f"  Ponto {i:3}: {_tempo_srt(pt.inicio)[:-4]} → {_tempo_srt(pt.fim)[:-4]}  ({pt.batidas} batidas)")
    print(f"Resultados em {saida}")

    if a.cortar and pontos:
        destino = saida / f"{a.video.stem}_so_pontos.mp4"
        print(f"Cortando {len(pontos)} trechos...")
        cortar_video(a.video, pontos, destino, a.nvenc)
        print(f"Vídeo gerado: {destino}")


if __name__ == "__main__":
    main()
