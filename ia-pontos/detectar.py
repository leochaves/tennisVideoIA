"""Aplica o modelo treinado (modelo.joblib) num vídeo e corta só os pontos.

    python detectar.py jogo.mp4              # gera pontos.json + .srt para conferir no VLC
    python detectar.py jogo.mp4 --cortar --nvenc
    python detectar.py jogo.mp4 --sugestoes jogo_sugestoes.json   # para o marcador do app
"""

import argparse
import json
import sys
from pathlib import Path

import joblib

sys.path.insert(0, str(Path(__file__).parent))
import caracteristicas as car  # noqa: E402
import pontos as det  # noqa: E402
from treinar import prob_para_trechos  # noqa: E402


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("video", type=Path)
    ap.add_argument("--saida", type=Path)
    ap.add_argument("--limiar", type=float, help="0–1; maior = corta mais (padrão do modelo: 0.5)")
    ap.add_argument("--cortar", action="store_true")
    ap.add_argument("--nvenc", action="store_true")
    ap.add_argument("--sugestoes", type=Path, help="só grava os trechos achados neste .json (sugestões do marcador)")
    a = ap.parse_args()

    pacote = joblib.load(Path(__file__).parent / "modelo.joblib")
    pos = dict(pacote["pos"]) | ({"limiar": a.limiar} if a.limiar is not None else {})
    print(f"[1/1] video {a.video.name}", flush=True)   # a barra do app anda com o @@ da leitura
    X, nomes, t = car.extrair(a.video)
    if nomes != pacote["nomes"]:
        sys.exit("As características mudaram desde o treino; rode treinar.py de novo.")
    prob = pacote["modelo"].predict_proba(X)[:, 1]
    duracao = t[-1] + car.JANELA_S
    trechos = [(i, min(f, duracao)) for i, f in prob_para_trechos(prob, float(t[0]), pos)]
    pontos = [det.Ponto(i, f, 0, i, f) for i, f in trechos]

    if a.sugestoes:
        a.sugestoes.write_text(json.dumps(
            {"video": str(a.video), "sugestoes": [{"start": round(i, 2), "end": round(f, 2)} for i, f in trechos]},
            indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"{len(trechos)} pontos sugeridos em {a.sugestoes}")
        return

    saida = a.saida or a.video.with_name(a.video.stem + "_pontos")
    saida.mkdir(parents=True, exist_ok=True)
    (saida / "pontos.json").write_text(json.dumps(
        {"video": str(a.video), "pontos": [{"inicio": round(i, 2), "fim": round(f, 2)} for i, f in trechos]},
        indent=2, ensure_ascii=False), encoding="utf-8")
    det.escrever_srt(saida / f"{a.video.stem}.srt", pontos, [])

    em_jogo = sum(f - i for i, f in trechos)
    print(f"{len(trechos)} pontos, {em_jogo / 60:.1f} min de {duracao / 60:.1f} min ({em_jogo / duracao:.0%})")
    print(f"Resultados em {saida}")
    if a.cortar and pontos:
        destino = saida / f"{a.video.stem}_so_pontos.mp4"
        det.cortar_video(a.video, pontos, destino, a.nvenc)
        print(f"Vídeo gerado: {destino}")


if __name__ == "__main__":
    main()
