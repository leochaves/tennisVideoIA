"""Extrai características de som e movimento em janelas de 0,5 s.

Cada janela vira uma linha com:
  - som: energia (acima do ruído de fundo) em 3 faixas e batidas candidatas;
  - movimento: diferença entre quadros numa grade 3x4 da imagem
    (linhas = longe / meio / perto da câmera);
  - contexto: médias e máximos dessas mesmas medidas nos segundos vizinhos.

O resultado fica em cache (.npz) na pasta _cache deste projeto.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
from scipy import ndimage

sys.path.insert(0, str(Path(__file__).parent))
import pontos as det  # noqa: E402

JANELA_S = 0.5
FPS_MOV = 10
LARG, ALT = 192, 108
GRADE = (3, 4)
FAIXAS = [(100.0, 800.0), (800.0, 3000.0), (3000.0, 9000.0)]
CANDIDATAS = det.Params(subida_db=7.0, acima_fundo_db=8.0, decaimento_db=4.0, separacao_min_s=0.2)


def _por_janela(valores: np.ndarray, tempos: np.ndarray, n: int, func: str) -> np.ndarray:
    idx = np.clip((tempos / JANELA_S).astype(int), 0, n - 1)
    if func == "media":
        soma = np.bincount(idx, weights=valores, minlength=n)
        cont = np.bincount(idx, minlength=n)
        return soma / np.maximum(cont, 1)
    saida = np.full(n, -np.inf)
    np.maximum.at(saida, idx, valores)
    return np.where(np.isfinite(saida), saida, 0.0)


def caracteristicas_som(audio: np.ndarray, n: int) -> dict[str, np.ndarray]:
    f: dict[str, np.ndarray] = {}
    for lo, hi in FAIXAS:
        db = det.energia_db(audio, det.Params(banda_hz=(lo, hi)))
        rel = db - det.ruido_de_fundo(db)
        t = (np.arange(len(db)) + 1) * det.HOP_S
        nome = f"som_{int(lo)}_{int(hi)}"
        f[nome + "_media"] = _por_janela(rel, t, n, "media")
        f[nome + "_max"] = _por_janela(rel, t, n, "max")

    db = det.energia_db(audio, CANDIDATAS)
    batidas = det.detectar_batidas(db, CANDIDATAS)
    tb = np.array([b.t for b in batidas])
    forca = np.array([b.forca_db for b in batidas])
    idx = np.clip((tb / JANELA_S).astype(int), 0, n - 1) if len(tb) else np.array([], int)
    f["batidas"] = np.bincount(idx, minlength=n).astype(float)
    f["batidas_fortes"] = np.bincount(idx[forca >= 18], minlength=n).astype(float) if len(tb) else np.zeros(n)
    f["batida_max_db"] = _por_janela(forca, tb, n, "max") if len(tb) else np.zeros(n)
    return f


def progresso(frac: float) -> None:
    """Fração (0–1) do vídeo atual, na linha '@@' que a barra do app lê."""
    if os.environ.get("TVI_PROGRESSO"):
        print(f"@@ {frac:.3f}", flush=True)


def _ler_quadros(cmd: list[str], duracao: float) -> tuple[bytes, int, bytes]:
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    total = max(1, int(duracao * FPS_MOV)) * LARG * ALT
    pedacos, lidos, avisado = [], 0, 0.0
    while buf := proc.stdout.read(LARG * ALT * FPS_MOV * 30):   # 30 s de vídeo por vez
        pedacos.append(buf)
        lidos += len(buf)
        frac = min(1.0, lidos / total)
        if frac - avisado >= 0.01:
            progresso(0.15 + 0.85 * frac)   # os primeiros 15% são do som
            avisado = frac
    erro = proc.stderr.read()
    return b"".join(pedacos), proc.wait(), erro


def extrair_movimento(video: Path, inicio: float, duracao: float) -> np.ndarray:
    """Quadros em cinza, 10 por segundo, 192x108. Retorna array (quadros, ALT, LARG)."""
    cmd = ["ffmpeg", "-v", "error", "-hwaccel", "cuda", "-ss", f"{inicio:.3f}", "-t", f"{duracao:.3f}",
           "-i", str(video), "-an", "-vf", f"fps={FPS_MOV},scale={LARG}:{ALT},format=gray",
           "-f", "rawvideo", "-"]
    dados, codigo, erro = _ler_quadros(cmd, duracao)
    if codigo != 0:  # sem CUDA: decodifica na CPU
        cmd.remove("-hwaccel"); cmd.remove("cuda")
        dados, codigo, erro = _ler_quadros(cmd, duracao)
        if codigo != 0:
            sys.exit(f"ffmpeg falhou ao ler o vídeo:\n{erro.decode(errors='replace')}")
    quadros = np.frombuffer(dados, dtype=np.uint8)
    return quadros[: quadros.size // (LARG * ALT) * (LARG * ALT)].reshape(-1, ALT, LARG)


def caracteristicas_movimento(quadros: np.ndarray, n: int) -> dict[str, np.ndarray]:
    dif = np.abs(np.diff(quadros.astype(np.int16), axis=0)).astype(np.float32)
    t = (np.arange(len(dif)) + 1) / FPS_MOV
    f: dict[str, np.ndarray] = {}
    linhas, colunas = GRADE
    nomes_linha = ["longe", "meio", "perto"]
    for i in range(linhas):
        for j in range(colunas):
            bloco = dif[:, i * ALT // linhas:(i + 1) * ALT // linhas, j * LARG // colunas:(j + 1) * LARG // colunas]
            f[f"mov_{nomes_linha[i]}_{j}"] = _por_janela(bloco.mean(axis=(1, 2)), t, n, "media")
    f["mov_total"] = _por_janela(dif.mean(axis=(1, 2)), t, n, "media")
    f["mov_forte"] = _por_janela((dif > 25).mean(axis=(1, 2)), t, n, "media")
    return f


def com_contexto(base: dict[str, np.ndarray]) -> tuple[np.ndarray, list[str]]:
    colunas, nomes = [], []
    for nome, v in base.items():
        colunas.append(v); nomes.append(nome)
        for tam in (5, 9, 17):  # ±1, ±2, ±4 s
            colunas.append(ndimage.uniform_filter1d(v, tam, mode="nearest")); nomes.append(f"{nome}_media{tam}")
        colunas.append(ndimage.maximum_filter1d(v, 9, mode="nearest")); nomes.append(f"{nome}_max9")
    return np.column_stack(colunas).astype(np.float32), nomes


def extrair(video: Path, inicio: float = 0.0, duracao: float | None = None) -> tuple[np.ndarray, list[str], np.ndarray]:
    """Retorna (X, nomes das colunas, tempo de início de cada janela em segundos do vídeo)."""
    if duracao is None:
        duracao = float(subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
            capture_output=True, text=True, check=True).stdout) - inicio
    chave = hashlib.md5(f"{video.resolve()}|{inicio:.2f}|{duracao:.2f}|v1".encode()).hexdigest()[:10]
    cache = Path(__file__).parent / "_cache" / f"{video.stem}_{chave}.npz"
    if cache.exists():
        d = np.load(cache, allow_pickle=False)
        return d["X"], list(d["nomes"]), d["t"]

    n = int(duracao / JANELA_S)
    print(f"  extraindo som de {video.name} ({duracao / 60:.1f} min)...")
    base = caracteristicas_som(det.extrair_audio(video, inicio, duracao), n)
    progresso(0.15)
    print("  extraindo movimento...", flush=True)
    base |= caracteristicas_movimento(extrair_movimento(video, inicio, duracao), n)
    X, nomes = com_contexto(base)
    t = inicio + np.arange(n) * JANELA_S
    cache.parent.mkdir(exist_ok=True)
    np.savez_compressed(cache, X=X, nomes=np.array(nomes), t=t)
    return X, nomes, t
