"""Treina o modelo "ponto em jogo?" a partir dos gabaritos do match_marker.py.

    python treinar.py C:\\desenv\\repos\\tennisVideoIA\\videos

Procura todo <nome>_match.json com o <nome>.mp4 ao lado. Usa só o trecho marcado de
cada vídeo (do início do jogo até o último ponto marcado). Avalia com validação
cruzada por blocos de 1 minuto — o modelo é sempre testado num trecho que não viu —
e compara com o detector só de som. No fim treina com tudo e salva modelo.joblib.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import joblib
import numpy as np
from scipy import ndimage
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.model_selection import GroupKFold

sys.path.insert(0, str(Path(__file__).parent))
import caracteristicas as car  # noqa: E402
import pontos as det  # noqa: E402
from avaliar import medir  # noqa: E402

AQUI = Path(__file__).parent
POS = {"suavizar": 5, "limiar": 0.5, "min_s": 2.0, "juntar_s": 3.0, "folga_s": 0.5}


def novo_modelo() -> HistGradientBoostingClassifier:
    return HistGradientBoostingClassifier(max_iter=300, learning_rate=0.05, max_leaf_nodes=15,
                                          l2_regularization=1.0, random_state=0)


def prob_para_trechos(prob: np.ndarray, t0: float, pos: dict = POS) -> list[tuple[float, float]]:
    """Probabilidade por janela → trechos (início, fim) em segundos."""
    liso = ndimage.median_filter(prob, size=pos["suavizar"], mode="nearest")
    ativo = np.concatenate(([False], liso >= pos["limiar"], [False]))
    bordas = np.flatnonzero(np.diff(ativo.astype(int)))
    trechos = []
    for a, b in zip(bordas[::2], bordas[1::2]):
        ini, fim = t0 + a * car.JANELA_S, t0 + b * car.JANELA_S
        if trechos and ini - trechos[-1][1] <= pos["juntar_s"]:
            trechos[-1] = (trechos[-1][0], fim)
        else:
            trechos.append((ini, fim))
    return [(max(0.0, i - pos["folga_s"]), f + pos["folga_s"]) for i, f in trechos if f - i >= pos["min_s"]]


def carregar(pasta: Path):
    dados = []
    pares = [(gab, gab.with_name(gab.name.replace("_match.json", ".mp4"))) for gab in sorted(pasta.glob("*_match.json"))]
    pares = [(gab, video) for gab, video in pares if video.exists()]
    for k, (gab, video) in enumerate(pares, 1):
        print(f"[{k}/{len(pares)}] jogo {video.name}", flush=True)   # a barra do app mostra "Jogo k de n"
        g = json.loads(gab.read_text(encoding="utf-8"))
        pts = []
        for s in g["segments"]:
            if s["label"] != "point":
                continue
            for a in (s.get("saques_anteriores") or ([dict(s["falta_1o_saque"], tipo="falta")] if s.get("falta_1o_saque") else [])):  # faltas e lets também são bola em jogo
                pts.append((a["start"], a["end"]))
            pts.append((s["start"], s["end"]))
        pts.sort()
        if not pts:
            continue
        ini = g.get("game_start") or max(0.0, pts[0][0] - 20)
        fim = pts[-1][1] + 15
        print(f"{video.name}: {len(pts)} trechos em jogo marcados, trecho {ini:.0f}s–{fim:.0f}s")
        X, nomes, t = car.extrair(video, ini, fim - ini)
        centro = t + car.JANELA_S / 2
        y = np.zeros(len(t), dtype=int)
        for a, b in pts:
            y[(centro >= a) & (centro < b)] = 1
        dados.append({"video": video, "X": X, "y": y, "t": t, "pts": pts, "ini": ini, "fim": fim})
    if not dados:
        sys.exit(f"Nenhum par vídeo + _match.json em {pasta}")
    return dados, nomes


def resumo(rotulo: str, ms: list[dict]) -> None:
    tot = lambda k: np.mean([m[k] for m in ms])  # noqa: E731
    pegos = sum(int(m["pontos_pegos"].split("/")[0]) for m in ms)
    total = sum(int(m["pontos_pegos"].split("/")[1]) for m in ms)
    print(f"  {rotulo:<22} pegos {pegos}/{total}  cobertura {tot('cobertura'):.0%}  sobra {tot('sobra'):.0%}  "
          f"redução {tot('reducao'):.0%}  trechos {sum(m['trechos'] for m in ms)}")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("pasta", type=Path)
    a = ap.parse_args()

    dados, nomes = carregar(a.pasta)
    X = np.vstack([d["X"] for d in dados])
    y = np.concatenate([d["y"] for d in dados])
    blocos = np.concatenate([i * 10_000 + (d["t"] - d["ini"]) // 60 for i, d in enumerate(dados)]).astype(int)
    n_blocos = len(np.unique(blocos))
    print(f"\n{len(y)} janelas ({y.mean():.0%} em jogo), {n_blocos} blocos de 1 min")

    print("Testando o modelo em trechos que ele não viu...", flush=True)
    prob = np.zeros(len(y))
    for treino, teste in GroupKFold(n_splits=min(5, n_blocos)).split(X, y, blocos):
        m = novo_modelo().fit(X[treino], y[treino])
        prob[teste] = m.predict_proba(X[teste])[:, 1]

    print("\nResultado em trechos não vistos no treino:")
    ms_modelo, ms_som = [], []
    inicio = 0
    for d in dados:
        n = len(d["y"])
        p = prob[inicio:inicio + n]; inicio += n
        janela = d["fim"] - d["ini"]
        verdade = [(i - d["ini"], f - d["ini"]) for i, f in d["pts"]]
        achados = [(i - d["ini"], f - d["ini"]) for i, f in prob_para_trechos(p, d["ini"])]
        ms_modelo.append(medir(verdade, achados, janela))

        audio = det.extrair_audio(d["video"], d["ini"], janela)
        ps = det.Params(acima_fundo_db=15.0, subida_db=7.0, pausa_max_s=6.0, batidas_min=2, decaimento_db=4.0)
        bs = det.agrupar_pontos(det.detectar_batidas(det.energia_db(audio, ps), ps), janela, ps)
        ms_som.append(medir(verdade, [(b.inicio, b.fim) for b in bs], janela))
        print(f"  {d['video'].name}:"); resumo("modelo", ms_modelo[-1:]); resumo("só som", ms_som[-1:])
    print("  Todos (média por vídeo):")
    resumo("Modelo (som+movimento)", ms_modelo)
    resumo("Só som (melhor ajuste)", ms_som)

    print("\nTreinando o modelo final com tudo...", flush=True)
    final = novo_modelo().fit(X, y)
    joblib.dump({"modelo": final, "nomes": nomes, "pos": POS}, AQUI / "modelo.joblib")

    # Importância aproximada: queda de acerto ao embaralhar cada grupo de características.
    rng = np.random.default_rng(0)
    base = (final.predict(X) == y).mean()
    grupos = {"som": [i for i, n in enumerate(nomes) if n.startswith(("som_", "batida"))],
              "movimento": [i for i, n in enumerate(nomes) if n.startswith("mov_")]}
    print("\nPeso de cada sinal (queda de acerto ao embaralhar, nos dados de treino):")
    for g, cols in grupos.items():
        Xp = X.copy()
        Xp[:, cols] = Xp[rng.permutation(len(Xp))][:, cols]
        print(f"  {g:<10} {base - (final.predict(Xp) == y).mean():+.1%}")
    print(f"\nModelo salvo em {AQUI / 'modelo.joblib'}")


if __name__ == "__main__":
    main()
