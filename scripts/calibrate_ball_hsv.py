"""Calibra automaticamente o range HSV da bola de tênis
usando as detecções do YOLO como ground truth.

Uso:
  python scripts/calibrate_ball_hsv.py videos/sample2_yolo.csv videos/sample2.mp4
"""
import argparse
import sys

import cv2
import numpy as np
import pandas as pd


def main():
    p = argparse.ArgumentParser()
    p.add_argument('yolo_csv')
    p.add_argument('video')
    p.add_argument('--stationary-xc', type=float, default=None,
                   help='xc da bola estacionária a excluir')
    p.add_argument('--stationary-yc', type=float, default=None,
                   help='yc da bola estacionária a excluir')
    args = p.parse_args()

    df = pd.read_csv(args.yolo_csv)
    balls = df[df['class'] == 'sports ball'].copy()
    print(f'Total detecções bola: {len(balls)}')

    # Remove bola estacionária se informada
    if args.stationary_xc and args.stationary_yc:
        balls = balls[~(
            (balls['xc'].between(args.stationary_xc - 15, args.stationary_xc + 15)) &
            (balls['yc'].between(args.stationary_yc - 15, args.stationary_yc + 15))
        )]
    else:
        # Detecta automaticamente bola com xc constante (std < 5 px)
        xc_std = balls['xc'].std()
        if xc_std < 5:
            # provavelmente uma bola estacionária dominante — remove por clustering
            from sklearn.cluster import DBSCAN
            # fallback: remove pontos com xc dentro de 15px do mais frequente
            xc_mode = balls['xc'].round().mode()[0]
            initial_len = len(balls)
            balls_mv = balls[~balls['xc'].between(xc_mode - 15, xc_mode + 15)]
            if len(balls_mv) > 3:
                balls = balls_mv
                print(f'Removida bola estacionária em xc≈{xc_mode}: {initial_len - len(balls)} detecções')

    print(f'Detecções reais de bola: {len(balls)}')

    cap = cv2.VideoCapture(args.video)
    FW = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    FH = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    bright_pixels = []
    for _, row in balls.iterrows():
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(row['frame']))
        ret, frame = cap.read()
        if not ret:
            continue

        # Usa o centro da bola (raio = 25% do menor lado do bbox)
        r = max(4, int(min(row['w'], row['h']) * 0.3))
        cx, cy = int(row['xc']), int(row['yc'])
        x1 = max(0, cx - r);  y1 = max(0, cy - r)
        x2 = min(FW, cx + r); y2 = min(FH, cy + r)
        crop = frame[y1:y2, x1:x2]
        if crop.size == 0:
            continue

        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        # Seleciona apenas pixels bem saturados e brilhantes (núcleo da bola)
        mask = (hsv[:, :, 1] > 100) & (hsv[:, :, 2] > 140)
        if mask.sum() < 4:
            continue
        bright_pixels.append(hsv[mask])

    cap.release()

    if not bright_pixels:
        print('ERRO: nenhum pixel brilhante/saturado encontrado na bola')
        sys.exit(1)

    all_hsv = np.vstack(bright_pixels)
    h = all_hsv[:, 0]
    s = all_hsv[:, 1]
    v = all_hsv[:, 2]

    print(f'\nPixels capturados: {len(h)}')
    print(f'H: min={h.min()} p5={np.percentile(h,5):.0f} '
          f'p25={np.percentile(h,25):.0f} median={np.median(h):.0f} '
          f'p75={np.percentile(h,75):.0f} p95={np.percentile(h,95):.0f} max={h.max()}')
    print(f'S: p5={np.percentile(s,5):.0f} median={np.median(s):.0f} p95={np.percentile(s,95):.0f}')
    print(f'V: p5={np.percentile(v,5):.0f} median={np.median(v):.0f} p95={np.percentile(v,95):.0f}')

    # Histograma de H (faixas de 10°)
    print('\nHistograma H:')
    counts, edges = np.histogram(h, bins=18, range=(0, 180))
    max_c = max(counts) if max(counts) > 0 else 1
    for i, c in enumerate(counts):
        bar = '#' * int(c * 30 / max_c)
        print(f'  H {int(edges[i]):3d}-{int(edges[i+1]):3d}: {bar} ({c})')

    # Sugestão de range
    h_lo = max(0,  int(np.percentile(h, 5))  - 8)
    h_hi = min(179, int(np.percentile(h, 95)) + 8)
    s_lo = max(0,  int(np.percentile(s, 10)) - 30)
    v_lo = max(0,  int(np.percentile(v, 10)) - 40)

    print(f'\n=== Sugestão de range HSV ===')
    print(f'HSV_LOW  = np.array([{h_lo}, {s_lo}, {v_lo}], dtype=np.uint8)')
    print(f'HSV_HIGH = np.array([{h_hi}, 255, 255], dtype=np.uint8)')
    print(f'\nPara usar no ball_color_tracker.py:')
    print(f'  HSV_LOW  = np.array([{h_lo}, {s_lo}, {v_lo}], dtype=np.uint8)')
    print(f'  HSV_HIGH = np.array([{h_hi}, 255, 255], dtype=np.uint8)')


if __name__ == '__main__':
    main()
