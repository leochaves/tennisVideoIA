"""Interpola posição da bola em gaps curtos para melhorar detecção de golpes.

Para cada gap ≤ --max-gap frames consecutivos sem detecção de bola,
gera posições intermediárias por interpolação linear (x, y, w, h).

Frames interpolados recebem conf=0.0 e uma coluna 'interpolated=1'.
O classify_shots.py respeita essa coluna — frames interpolados passam
pelo filtro de confiança mínima independentemente do valor de conf.

Isso melhora o detect_impacts() fornecendo trajetória mais contínua para
detectar mudanças de direção (método 1).

Uso:
  python ball_interpolate.py videos/sample6_yolo_filtered.csv
  python ball_interpolate.py videos/sample6_yolo_filtered.csv --max-gap 8
  python ball_interpolate.py videos/sample6_yolo_filtered.csv --out outro.csv
"""
import argparse
import os
import pandas as pd
import numpy as np


def interpolate_ball(df, max_gap=10, min_speed=3.0):
    """Interpola posição de bola em gaps ≤ max_gap frames.

    Só interpola se a velocidade implícita (px/frame) ≥ min_speed,
    evitando preencher gaps onde a bola estava parada / é ruído.

    Retorna (DataFrame com interpolados, n_interp).
    """
    ball  = df[df['class'].str.lower() == 'sports ball'].copy()
    other = df[df['class'].str.lower() != 'sports ball'].copy()

    ball  = ball.sort_values('frame').drop_duplicates('frame').reset_index(drop=True)

    # Garante coluna 'interpolated' nas partes existentes
    if 'interpolated' not in ball.columns:
        ball['interpolated'] = 0
    if 'interpolated' not in other.columns:
        other['interpolated'] = 0

    interp_rows = []
    for i in range(1, len(ball)):
        gap = int(ball.loc[i, 'frame']) - int(ball.loc[i - 1, 'frame'])
        if gap <= 1 or gap > max_gap:
            continue

        f0 = int(ball.loc[i - 1, 'frame'])
        f1 = int(ball.loc[i,     'frame'])
        x0, y0 = float(ball.loc[i - 1, 'xc']), float(ball.loc[i - 1, 'yc'])
        x1, y1 = float(ball.loc[i,     'xc']), float(ball.loc[i,     'yc'])
        w0, h0 = float(ball.loc[i - 1, 'w']),  float(ball.loc[i - 1, 'h'])
        w1, h1 = float(ball.loc[i,     'w']),  float(ball.loc[i,     'h'])
        t0     = float(ball.loc[i - 1, 'time'])
        t1     = float(ball.loc[i,     'time'])

        # velocidade implícita média — não interpola gaps estáticos
        speed = np.hypot(x1 - x0, y1 - y0) / gap
        if speed < min_speed:
            continue

        for f in range(f0 + 1, f1):
            alpha = (f - f0) / (f1 - f0)
            interp_rows.append({
                'time':         round(t0 + alpha * (t1 - t0), 4),
                'frame':        f,
                'class':        'sports ball',
                'conf':         0.0,
                'xc':           round(x0 + alpha * (x1 - x0), 2),
                'yc':           round(y0 + alpha * (y1 - y0), 2),
                'w':            round(w0 + alpha * (w1 - w0), 2),
                'h':            round(h0 + alpha * (h1 - h0), 2),
                'interpolated': 1,
            })

    if interp_rows:
        interp_df = pd.DataFrame(interp_rows)
        ball = pd.concat([ball, interp_df], ignore_index=True)

    result = (pd.concat([ball, other], ignore_index=True)
                .sort_values(['frame', 'interpolated'])  # reais primeiro se mesmo frame
                .reset_index(drop=True))
    return result, len(interp_rows)


def main():
    p = argparse.ArgumentParser(
        description='Interpola bola em gaps curtos para melhorar detecção de golpes'
    )
    p.add_argument('input_csv', help='CSV filtrado (_yolo_filtered.csv)')
    p.add_argument('--out',       default=None,
                   help='CSV de saída (padrão: sobrescreve o input)')
    p.add_argument('--max-gap',   type=int,   default=10,
                   help='Gap máximo em frames para interpolar (padrão: 10)')
    p.add_argument('--min-speed', type=float, default=3.0,
                   help='Velocidade mínima implicita (px/frame) para interpolar (padrão: 3.0)')
    args = p.parse_args()

    out_path = args.out or args.input_csv

    df = pd.read_csv(args.input_csv)
    print(f'Lendo {args.input_csv}: {len(df)} detecções')

    ball_before = len(df[df['class'].str.lower() == 'sports ball'])
    result, n_interp = interpolate_ball(df, max_gap=args.max_gap, min_speed=args.min_speed)
    ball_after = len(result[result['class'].str.lower() == 'sports ball'])

    result.to_csv(out_path, index=False)

    print(f'  Bola antes:      {ball_before} frames')
    print(f'  Interpolados:   +{n_interp} frames  (gap ≤ {args.max_gap}, speed ≥ {args.min_speed} px/frame)')
    print(f'  Bola depois:     {ball_after} frames  (+{100*n_interp/max(ball_before,1):.1f}%)')
    print(f'Escrito: {out_path}')


if __name__ == '__main__':
    main()
