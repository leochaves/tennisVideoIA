"""Mede o detector contra um gabarito manual (*_match.json do tennisVideoIA).

    python avaliar.py jogo.mp4 jogo_match.json

Só avalia a janela coberta pelo gabarito (do primeiro ao último ponto marcado, com folga).
"""

import argparse
import itertools
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import pontos as det  # noqa: E402


def sobreposicao(a0, a1, b0, b1):
    return max(0.0, min(a1, b1) - max(a0, b0))


def medir(verdade, achados, janela):
    tempo_real = sum(f - i for i, f in verdade)
    tempo_achado = sum(f - i for i, f in achados)
    coberto = sum(sobreposicao(i, f, a, b) for i, f in verdade for a, b in achados)
    pegos = sum(any(sobreposicao(i, f, a, b) >= 0.5 * (f - i) for a, b in achados) for i, f in verdade)
    return {
        "pontos_pegos": f"{pegos}/{len(verdade)}",
        "cobertura": coberto / tempo_real,               # quanto do jogo real ficou no corte
        "sobra": (tempo_achado - coberto) / max(tempo_achado, 1e-9),  # quanto do corte é tempo morto
        "reducao": 1 - tempo_achado / janela,            # quanto o vídeo encolheu
        "trechos": len(achados),
    }


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("video", type=Path)
    ap.add_argument("gabarito", type=Path)
    a = ap.parse_args()

    g = json.loads(a.gabarito.read_text(encoding="utf-8"))
    pts = [(s["start"], s["end"]) for s in g["segments"] if s["label"] == "point"]
    ini = max(0.0, min(i for i, _ in pts) - 20)
    fim = max(f for _, f in pts) + 20
    verdade = [(i - ini, f - ini) for i, f in pts]
    janela = fim - ini
    print(f"Janela {ini:.0f}s–{fim:.0f}s ({janela / 60:.1f} min), {len(pts)} pontos no gabarito, "
          f"{sum(f - i for i, f in pts) / 60:.1f} min de jogo")

    audio = det.extrair_audio(a.video, ini, janela)
    grade = {
        "banda_hz": [(1500.0, 9000.0), (800.0, 5000.0)],
        "acima_fundo_db": [8.0, 11.0, 15.0],
        "subida_db": [7.0, 10.0, 12.0],
        "pausa_max_s": [4.0, 6.0],
        "batidas_min": [2, 3],
    }
    cache_db = {}
    resultados = []
    for combo in itertools.product(*grade.values()):
        kw = dict(zip(grade.keys(), combo))
        p = det.Params(**kw, decaimento_db=4.0)
        if p.banda_hz not in cache_db:
            cache_db[p.banda_hz] = det.energia_db(audio, p)
        batidas = det.detectar_batidas(cache_db[p.banda_hz], p)
        achados = [(pt.inicio, pt.fim) for pt in det.agrupar_pontos(batidas, janela, p)]
        m = medir(verdade, achados, janela)
        resultados.append((m["cobertura"] - m["sobra"], kw, m))

    resultados.sort(key=lambda r: -r[0])
    print("\nMelhores combinações (nota = cobertura − sobra):")
    for nota, kw, m in resultados[:8]:
        print(f"  {nota:+.2f}  pegos {m['pontos_pegos']}  cobertura {m['cobertura']:.0%}  "
              f"sobra {m['sobra']:.0%}  redução {m['reducao']:.0%}  trechos {m['trechos']}  {kw}")
    padrao = det.Params()
    bp = det.agrupar_pontos(det.detectar_batidas(det.energia_db(audio, padrao), padrao), janela, padrao)
    m = medir(verdade, [(x.inicio, x.fim) for x in bp], janela)
    print(f"\nParâmetros padrão: pegos {m['pontos_pegos']}  cobertura {m['cobertura']:.0%}  "
          f"sobra {m['sobra']:.0%}  redução {m['reducao']:.0%}  trechos {m['trechos']}")


if __name__ == "__main__":
    main()
