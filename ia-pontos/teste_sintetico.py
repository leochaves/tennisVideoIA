"""Gera um vídeo sintético com batidas em tempos conhecidos e mede o detector.

    python teste_sintetico.py          # gera teste.mp4, roda a detecção e mostra acertos
"""

import subprocess
import sys
from pathlib import Path

import numpy as np
from scipy import signal

sys.path.insert(0, str(Path(__file__).parent))
import pontos as det  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")
SR = 44100
DUR = 200.0
rng = np.random.default_rng(7)
aqui = Path(__file__).parent


def ruido_rosa(n):
    branco = rng.standard_normal(n)
    b, a = [0.049922, -0.095993, 0.050612, -0.004409], [1, -2.494956, 2.017265, -0.522189]
    return signal.lfilter(b, a, branco)


def faixa(x, lo, hi):
    return signal.sosfilt(signal.butter(4, [lo, hi], btype="band", fs=SR, output="sos"), x)


def batida(amp):
    n = int(0.12 * SR)
    t = np.arange(n) / SR
    corpo = faixa(rng.standard_normal(n), 800, 9000) * np.exp(-t / 0.012)
    tom = np.sin(2 * np.pi * 1100 * t) * np.exp(-t / 0.03) * 0.3
    return amp * (corpo + tom)


def quicada(amp):
    n = int(0.08 * SR)
    t = np.arange(n) / SR
    return amp * faixa(rng.standard_normal(n), 300, 2500) * np.exp(-t / 0.01)


def voz(dur, amp):
    n = int(dur * SR)
    t = np.arange(n) / SR
    silabas = 0.5 + 0.5 * np.sin(2 * np.pi * 4.5 * t + rng.uniform(0, 6)) ** 2
    ataque = np.minimum(1, t / 0.05) * np.minimum(1, (dur - t) / 0.1)
    return amp * faixa(rng.standard_normal(n), 150, 3500) * silabas * ataque


def guincho(amp):
    n = int(0.25 * SR)
    t = np.arange(n) / SR
    f = 2500 + 800 * t / 0.25
    env = np.minimum(1, t / 0.004) * np.exp(-t / 0.15)
    return amp * np.sin(2 * np.pi * np.cumsum(f) / SR) * env


audio = ruido_rosa(int(DUR * SR))
audio = audio / np.abs(audio).max() * 0.02


def soma(t0, clip):
    i = int(t0 * SR)
    j = min(len(audio), i + len(clip))
    audio[i:j] += clip[: j - i]


# Pontos verdadeiros: (início, número de batidas). Batidas a cada 1.0–1.8 s.
verdade_pontos, verdade_batidas = [], []
t = 4.0
for n_batidas in [5, 2, 9, 1, 3, 12, 4, 6, 2, 7]:
    inicio = t
    for k in range(n_batidas):
        soma(t, batida(rng.uniform(0.25, 0.6)))
        verdade_batidas.append(t)
        if k < n_batidas - 1:
            soma(t + rng.uniform(0.4, 0.7), quicada(rng.uniform(0.03, 0.06)))
            t += rng.uniform(1.0, 1.8)
    verdade_pontos.append((inicio, t, n_batidas))
    t += rng.uniform(8, 16)  # buscar bola, conversa
assert t < DUR - 5, t

# Distrações entre os pontos: vozes, gritos e guinchos de tênis.
for _ in range(25):
    soma(rng.uniform(0, DUR - 3), voz(rng.uniform(0.6, 2.5), rng.uniform(0.05, 0.15)))
for _ in range(15):
    soma(rng.uniform(0, DUR - 1), guincho(rng.uniform(0.05, 0.15)))

audio = np.clip(audio, -1, 1).astype(np.float32)
wav, mp4 = aqui / "teste.wav", aqui / "teste.mp4"
from scipy.io import wavfile  # noqa: E402
wavfile.write(wav, SR, audio)
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size=640x360:rate=30:duration={DUR}",
                "-i", str(wav), "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(mp4)], check=True)
wav.unlink()

# Detecção com os parâmetros padrão.
p = det.Params()
a = det.extrair_audio(mp4)
db = det.energia_db(a, p)
achadas = det.detectar_batidas(db, p)
pontos = det.agrupar_pontos(achadas, len(a) / det.SR, p)

tol = 0.04
tempos = np.array([b.t for b in achadas])
acertos = sum(np.any(np.abs(tempos - v) <= tol) for v in verdade_batidas)
falsas = [b for b in achadas if not np.any(np.abs(np.array(verdade_batidas) - b.t) <= tol)]
print(f"Batidas: {acertos}/{len(verdade_batidas)} encontradas, {len(falsas)} falsas")
for b in falsas:
    print(f"   falsa em {b.t:.2f}s ({b.forca_db:.0f} dB)")

esperados = [vp for vp in verdade_pontos if vp[2] >= p.batidas_min]
cobertos = sum(any(pt.inicio <= ini and pt.fim >= fim for pt in pontos) for ini, fim, _ in esperados)
print(f"Pontos: {cobertos}/{len(esperados)} cobertos por inteiro, {len(pontos)} trechos gerados")
for pt in pontos:
    print(f"   {pt.inicio:6.1f}s → {pt.fim:6.1f}s  {pt.batidas} batidas")
