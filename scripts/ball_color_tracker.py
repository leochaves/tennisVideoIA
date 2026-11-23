"""Rastreia bola de tênis por COR (HSV) + forma circular.

Não usa YOLO — detecta a bola pelo amarelo-verde característico.
Muito mais confiável em regiões com bola próxima à rede/fundo complexo.

Saída:
  {prefix}_ball.csv  — frame, time, xc, yc, radius, conf
  {prefix}_ball.mp4  — vídeo com bola marcada

Uso:
  python scripts/ball_color_tracker.py videos/sample2.mp4
  python scripts/ball_color_tracker.py videos/sample2.mp4 --skip 2 --poly 1889,294,...
  python scripts/ball_color_tracker.py videos/sample2.mp4 --debug  # mostra janela ao vivo
"""
import argparse
import csv
import os

import cv2
import numpy as np


# ── faixa HSV da bola de tênis ────────────────────────────────────────────────
# Calibrado via calibrate_ball_hsv.py — bola é amarelo-laranja (H≈13-30)
# Núcleo da distribuição: H=12-34, S=100-255, V=140-255
# Use calibrate_ball_hsv.py para recalibrar em outros vídeos
HSV_LOW  = np.array([12, 100, 140], dtype=np.uint8)
HSV_HIGH = np.array([34, 255, 255], dtype=np.uint8)

# raio padrão da bola em pixels (pode ser sobreposto via args)
# Bola de tênis a distância de jogo: tipicamente 8-22px de raio
_RADIUS_MIN_DEFAULT = 8
_RADIUS_MAX_DEFAULT = 22


def parse_poly(poly_str):
    nums = [int(v) for v in poly_str.split(',')]
    pts = [(nums[i], nums[i+1]) for i in range(0, len(nums), 2)]
    return np.array(pts, dtype=np.int32)


def make_poly_mask(shape, poly):
    mask = np.zeros(shape[:2], dtype=np.uint8)
    cv2.fillPoly(mask, [poly], 255)
    return mask


def find_ball(frame_bgr, poly_mask=None, debug=False,
              radius_min=_RADIUS_MIN_DEFAULT, radius_max=_RADIUS_MAX_DEFAULT):
    """Detecta bola de tênis por cor. Retorna lista de (xc, yc, radius, score)."""
    # 1. aplica máscara de polígono se definida
    img = frame_bgr.copy()
    if poly_mask is not None:
        img = cv2.bitwise_and(img, img, mask=poly_mask)

    # 2. suaviza e converte para HSV
    blur = cv2.GaussianBlur(img, (7, 7), 2)
    hsv = cv2.cvtColor(blur, cv2.COLOR_BGR2HSV)

    # 3. máscara de cor
    mask = cv2.inRange(hsv, HSV_LOW, HSV_HIGH)

    # 4. remove ruído
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN,  kernel, iterations=1)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)

    detections = []

    # 5. Hough Circles na máscara
    circles = cv2.HoughCircles(
        mask,
        cv2.HOUGH_GRADIENT,
        dp=1.2,
        minDist=30,
        param1=40,
        param2=14,        # menos círculos falsos; ajustar se a bola não for encontrada
        minRadius=radius_min,
        maxRadius=radius_max,
    )
    if circles is not None:
        for x, y, r in circles[0]:
            # verifica preenchimento de cor no círculo
            roi_mask = np.zeros_like(mask)
            cv2.circle(roi_mask, (int(x), int(y)), int(r), 255, -1)
            fill = cv2.countNonZero(cv2.bitwise_and(mask, roi_mask))
            area = np.pi * r * r
            ratio = fill / area
            if ratio > 0.50:  # pelo menos 50% do círculo tem a cor da bola
                score = float(ratio)
                detections.append((float(x), float(y), float(r), score))

    # 6. fallback: contornos se Hough não encontrou nada
    if not detections:
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for cnt in contours:
            area = cv2.contourArea(cnt)
            if area < np.pi * radius_min**2 * 0.4:
                continue
            if area > np.pi * radius_max**2 * 1.5:
                continue
            (x, y), r = cv2.minEnclosingCircle(cnt)
            hull_area = cv2.contourArea(cv2.convexHull(cnt))
            if hull_area == 0:
                continue
            circularity = area / (np.pi * r * r)
            if circularity > 0.50:  # forma suficientemente circular
                detections.append((float(x), float(y), float(r), float(circularity) * 0.6))

    if debug:
        vis = frame_bgr.copy()
        color_vis = cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR)
        for x, y, r, s in detections:
            cv2.circle(vis, (int(x), int(y)), int(r), (0, 255, 255), 2)
            cv2.circle(vis, (int(x), int(y)), 3, (0, 140, 255), -1)
        cv2.imshow('original + detecções', vis)
        cv2.imshow('máscara cor', color_vis)
        cv2.waitKey(1)

    # Retorna apenas o melhor candidato (maior score) para evitar duplicatas
    if not detections:
        return []
    best = max(detections, key=lambda d: d[3])
    return [best]


def run(video_path, out_prefix, skip=1, poly_str=None, debug=False,
        radius_min=_RADIUS_MIN_DEFAULT, radius_max=_RADIUS_MAX_DEFAULT):
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise RuntimeError('Não abriu: ' + video_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    w   = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h   = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    poly = parse_poly(poly_str) if poly_str else None
    poly_mask = make_poly_mask((h, w), poly) if poly is not None else None

    csv_path = out_prefix + '_ball.csv'
    vid_path = out_prefix + '_ball.mp4'

    fourcc = cv2.VideoWriter_fourcc(*'mp4v')
    vout = cv2.VideoWriter(vid_path, fourcc, fps / max(1, skip), (w, h))

    with open(csv_path, 'w', newline='', encoding='utf-8') as cf:
        writer = csv.writer(cf)
        writer.writerow(['frame', 'time', 'xc', 'yc', 'radius', 'conf'])

        frame_idx = 0
        while True:
            ret, frame = cap.read()
            if not ret:
                break

            if frame_idx % skip == 0:
                t = frame_idx / fps
                dets = find_ball(frame, poly_mask=poly_mask, debug=debug,
                                 radius_min=radius_min, radius_max=radius_max)

                vis = frame.copy()

                # desenha polígono
                if poly is not None:
                    cv2.polylines(vis, [poly], isClosed=True,
                                  color=(255, 80, 0), thickness=2)

                for xc, yc, r, score in dets:
                    writer.writerow([frame_idx, round(t, 4),
                                     round(xc, 2), round(yc, 2),
                                     round(r, 2), round(score, 4)])
                    cv2.circle(vis, (int(xc), int(yc)), int(r), (0, 255, 255), 2)
                    cv2.circle(vis, (int(xc), int(yc)), 3, (0, 140, 255), -1)
                    cv2.putText(vis, f'ball {score:.2f}',
                                (int(xc) + int(r) + 3, int(yc)),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)

                vout.write(vis)

            frame_idx += 1

    vout.release()
    cap.release()
    if debug:
        cv2.destroyAllWindows()
    print('CSV:', csv_path)
    print('Vídeo:', vid_path)
    return csv_path, vid_path


def main():
    p = argparse.ArgumentParser(description='Rastreio de bola de tênis por cor HSV')
    p.add_argument('video')
    p.add_argument('--out', default=None, help='prefixo de saída')
    p.add_argument('--skip', type=int, default=1, help='1 a cada N frames')
    p.add_argument('--poly', type=str, default=None,
                   help='polígono ROI: x1,y1,x2,y2,... (use roi_selector.py)')
    p.add_argument('--debug', action='store_true',
                   help='mostra janelas OpenCV ao vivo (não use com --skip alto)')
    p.add_argument('--radius-min', type=int, default=8,
                   help='raio mínimo da bola em px (default 8)')
    p.add_argument('--radius-max', type=int, default=22,
                   help='raio máximo da bola em px (default 22 — bola a distância de jogo)')
    args = p.parse_args()

    out_prefix = args.out or os.path.splitext(args.video)[0]

    print(f'Rastreando bola por cor HSV  skip={args.skip}  '
          f'raio={args.radius_min}-{args.radius_max}px')
    if args.poly:
        print('ROI polígono ativo')

    run(args.video, out_prefix, skip=args.skip,
        poly_str=args.poly, debug=args.debug,
        radius_min=args.radius_min, radius_max=args.radius_max)


if __name__ == '__main__':
    main()
