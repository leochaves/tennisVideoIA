"""Gera vídeo anotado com tudo que o pipeline identificou:
  - Bola (círculo amarelo + trajetória)
  - Esqueleto do jogador (keypoints COCO)
  - Nome do golpe (serve/forehand/backhand/smash)
  - Barra de progresso do ponto
  - Indicador "PONTO EM ANDAMENTO"

Uso:
  python scripts/annotate_video.py videos/sample2.mp4 \\
      --ball   videos/sample2_yolo_filtered_v2.csv \\
      --pose   videos/sample2_pose.csv \\
      --shots  videos/sample2_shots.json \\
      --points videos/sample2_points.json \\
      --out    videos/sample2_annotated.mp4
"""
import argparse
import json
import os
from collections import defaultdict, deque

import cv2
import numpy as np
import pandas as pd


# ── cores ─────────────────────────────────────────────────────────────────────
C_BALL       = (0, 230, 255)      # amarelo
C_SKELETON   = (0, 255, 120)      # verde
C_JOINT      = (255, 255, 255)    # branco
C_POINT_BAR  = (0, 200, 80)       # verde barra
C_POINT_BG   = (30, 30, 30)       # fundo semi-transparente
C_SHOT = {
    'serve':    (0,   200, 255),
    'smash':    (0,   0,   255),
    'forehand': (50,  255, 100),
    'backhand': (255, 140, 0),
    'unknown':  (160, 160, 160),
}

# ── esqueleto COCO (pares de keypoints) ───────────────────────────────────────
KP_NAMES = [
    'nose', 'left_eye', 'right_eye', 'left_ear', 'right_ear',
    'left_shoulder', 'right_shoulder',
    'left_elbow', 'right_elbow',
    'left_wrist', 'right_wrist',
    'left_hip', 'right_hip',
    'left_knee', 'right_knee',
    'left_ankle', 'right_ankle',
]
SKELETON_PAIRS = [
    ('left_shoulder',  'right_shoulder'),
    ('left_shoulder',  'left_elbow'),
    ('left_elbow',     'left_wrist'),
    ('right_shoulder', 'right_elbow'),
    ('right_elbow',    'right_wrist'),
    ('left_shoulder',  'left_hip'),
    ('right_shoulder', 'right_hip'),
    ('left_hip',       'right_hip'),
    ('left_hip',       'left_knee'),
    ('left_knee',      'left_ankle'),
    ('right_hip',      'right_knee'),
    ('right_knee',     'right_ankle'),
    ('nose',           'left_shoulder'),
    ('nose',           'right_shoulder'),
]


# ── carregamentos ──────────────────────────────────────────────────────────────

def load_ball(csv_path, min_conf=0.20):
    if not csv_path or not os.path.exists(csv_path):
        return {}
    df = pd.read_csv(csv_path)
    df = df[df['class'].str.lower() == 'sports ball'].copy()
    df = df[df['conf'] >= min_conf]
    df = df.sort_values('conf', ascending=False).drop_duplicates('frame')
    result = {}
    for _, row in df.iterrows():
        result[int(row['frame'])] = (float(row['xc']), float(row['yc']),
                                     float(row['w']/2), float(row['conf']))
    return result


def load_pose(csv_path, min_kp_conf=0.25):
    if not csv_path or not os.path.exists(csv_path):
        return {}
    df = pd.read_csv(csv_path)
    pose = {}
    for _, row in df.iterrows():
        f   = int(row['frame'])
        pid = int(row['person_id'])
        kn  = row['kp_name']
        kc  = float(row['kp_conf'])
        pose.setdefault(f, {}).setdefault(pid, {'kps': {}, 'bbox': None})
        if kc >= min_kp_conf:
            existing = pose[f][pid]['kps'].get(kn)
            if existing is None or kc > existing[2]:
                pose[f][pid]['kps'][kn] = (float(row['x']), float(row['y']), kc)
        if pose[f][pid]['bbox'] is None and 'bbox_x1' in row:
            pose[f][pid]['bbox'] = (
                float(row['bbox_x1']), float(row['bbox_y1']),
                float(row['bbox_x2']), float(row['bbox_y2']),
            )
    return pose


def load_shots(json_path):
    """frame → shot_info"""
    if not json_path or not os.path.exists(json_path):
        return {}
    with open(json_path, encoding='utf-8') as f:
        data = json.load(f)
    result = {}
    for s in data.get('shots', []):
        result[int(s['frame'])] = s
    return result


def load_points(json_path):
    if not json_path or not os.path.exists(json_path):
        return []
    with open(json_path, encoding='utf-8') as f:
        data = json.load(f)
    return data.get('segments', [])


# ── desenho ───────────────────────────────────────────────────────────────────

def draw_skeleton(frame, kps):
    """Desenha esqueleto COCO no frame."""
    for a, b in SKELETON_PAIRS:
        if a in kps and b in kps:
            x1, y1, _ = kps[a]
            x2, y2, _ = kps[b]
            cv2.line(frame, (int(x1), int(y1)), (int(x2), int(y2)),
                     C_SKELETON, 2, cv2.LINE_AA)
    for kname, (x, y, _) in kps.items():
        cv2.circle(frame, (int(x), int(y)), 4, C_JOINT, -1, cv2.LINE_AA)
        cv2.circle(frame, (int(x), int(y)), 4, C_SKELETON, 1, cv2.LINE_AA)


def draw_ball_trail(frame, trail):
    """Desenha rastro da bola (posições anteriores)."""
    pts = list(trail)
    for i in range(1, len(pts)):
        alpha = i / len(pts)
        r = int(4 * alpha)
        color = tuple(int(c * alpha) for c in C_BALL)
        cv2.circle(frame, (int(pts[i][0]), int(pts[i][1])), max(1, r),
                   color, -1, cv2.LINE_AA)


def draw_ball(frame, xc, yc, radius, conf):
    r = max(8, int(radius))
    cv2.circle(frame, (int(xc), int(yc)), r, C_BALL, 2, cv2.LINE_AA)
    cv2.circle(frame, (int(xc), int(yc)), 3, C_BALL, -1, cv2.LINE_AA)


def draw_shot_label(frame, shot_type, frame_idx, shot_frame, fps, w, h):
    """Exibe o nome do golpe por ~1.5s após o impacto."""
    age = (frame_idx - shot_frame) / fps  # segundos desde o golpe
    if age < 0 or age > 1.5:
        return
    alpha = max(0.0, 1.0 - age / 1.5)
    color = C_SHOT.get(shot_type, C_SHOT['unknown'])

    label = shot_type.upper()
    font  = cv2.FONT_HERSHEY_DUPLEX
    scale = 2.2
    thick = 3
    (tw, th), _ = cv2.getTextSize(label, font, scale, thick)
    tx = (w - tw) // 2
    ty = int(h * 0.18)

    # sombra
    cv2.putText(frame, label, (tx + 3, ty + 3), font, scale, (0, 0, 0), thick + 3)
    # texto com alpha aproximado por blend
    overlay = frame.copy()
    cv2.putText(overlay, label, (tx, ty), font, scale, color, thick, cv2.LINE_AA)
    cv2.addWeighted(overlay, alpha, frame, 1 - alpha, 0, frame)


def draw_point_indicator(frame, in_point, point_idx, start_t, end_t, cur_t, w, h):
    """Barra lateral + texto 'PONTO X' quando dentro de um ponto."""
    if not in_point:
        return

    bar_h = 8
    bar_y = h - 20
    bar_x0, bar_x1 = 20, w - 20
    bar_w = bar_x1 - bar_x0

    duration = max(0.01, end_t - start_t)
    progress = min(1.0, max(0.0, (cur_t - start_t) / duration))

    # fundo escuro
    overlay = frame.copy()
    cv2.rectangle(overlay, (bar_x0, bar_y), (bar_x1, bar_y + bar_h),
                  (20, 20, 20), -1)
    # barra preenchida
    fill_x = bar_x0 + int(bar_w * progress)
    cv2.rectangle(overlay, (bar_x0, bar_y), (fill_x, bar_y + bar_h),
                  C_POINT_BAR, -1)
    cv2.addWeighted(overlay, 0.75, frame, 0.25, 0, frame)

    # texto "● PONTO N"
    label = f'PONTO {point_idx}'
    font  = cv2.FONT_HERSHEY_SIMPLEX
    scale = 0.65
    thick = 2
    (tw, th), _ = cv2.getTextSize(label, font, scale, thick)
    tx = bar_x0
    ty = bar_y - 8
    cv2.putText(frame, label, (tx + 1, ty + 1), font, scale, (0, 0, 0), thick + 2)
    cv2.putText(frame, label, (tx, ty), font, scale, C_POINT_BAR, thick, cv2.LINE_AA)


def draw_hud(frame, cur_t, fps, frame_idx, w, h):
    """Tempo atual no canto superior esquerdo."""
    label = f't={cur_t:.2f}s  f={frame_idx}'
    cv2.putText(frame, label, (12, 28),
                cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 3)
    cv2.putText(frame, label, (12, 28),
                cv2.FONT_HERSHEY_SIMPLEX, 0.55, (220, 220, 220), 1, cv2.LINE_AA)


# ── main ──────────────────────────────────────────────────────────────────────

def main():
    p = argparse.ArgumentParser(description='Vídeo anotado com detecções do pipeline')
    p.add_argument('video')
    p.add_argument('--ball',   default=None, help='*_yolo_filtered*.csv')
    p.add_argument('--pose',   default=None, help='*_pose.csv')
    p.add_argument('--shots',  default=None, help='*_shots.json')
    p.add_argument('--points', default=None, help='*_points.json')
    p.add_argument('--out',    default=None, help='caminho do vídeo de saída')
    p.add_argument('--trail',  type=int, default=15,
                   help='quantos frames de rastro da bola mostrar (default 15)')
    args = p.parse_args()

    # ── carrega dados ──
    print('Carregando dados...')
    ball_by_frame  = load_ball(args.ball)   if args.ball   else {}
    pose_by_frame  = load_pose(args.pose)   if args.pose   else {}
    shots_by_frame = load_shots(args.shots) if args.shots  else {}
    points         = load_points(args.points) if args.points else []

    print(f'  Bola: {len(ball_by_frame)} frames')
    print(f'  Pose: {len(pose_by_frame)} frames')
    print(f'  Golpes: {len(shots_by_frame)}')
    print(f'  Pontos: {len(points)}')

    # ── abre vídeo ──
    cap = cv2.VideoCapture(args.video)
    if not cap.isOpened():
        raise RuntimeError('Não abriu: ' + args.video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    W   = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    H   = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))

    out_path = args.out or os.path.splitext(args.video)[0] + '_annotated.mp4'
    fourcc = cv2.VideoWriter_fourcc(*'mp4v')
    vout   = cv2.VideoWriter(out_path, fourcc, fps, (W, H))

    # estado de golpe ativo (para persistir label)
    active_shot  = None   # (shot_type, frame_idx)
    ball_trail   = deque(maxlen=args.trail)

    print(f'Gerando {out_path} ...')
    fi = 0
    while True:
        ret, frame = cap.read()
        if not ret:
            break

        cur_t = fi / fps

        # ── rastro da bola ──
        if fi in ball_by_frame:
            xc, yc, r, conf = ball_by_frame[fi]
            ball_trail.append((xc, yc))
        draw_ball_trail(frame, ball_trail)

        # ── bola atual ──
        if fi in ball_by_frame:
            xc, yc, r, conf = ball_by_frame[fi]
            draw_ball(frame, xc, yc, r, conf)

        # ── esqueleto ──
        if fi in pose_by_frame:
            for pid, pdata in pose_by_frame[fi].items():
                draw_skeleton(frame, pdata['kps'])

        # ── golpe: atualiza ativo ──
        if fi in shots_by_frame:
            active_shot = (shots_by_frame[fi]['shot_type'], fi)

        # ── label do golpe ──
        if active_shot:
            draw_shot_label(frame, active_shot[0], fi, active_shot[1], fps, W, H)

        # ── indicador de ponto ──
        in_point   = False
        point_idx  = 0
        point_st   = 0.0
        point_et   = 0.0
        for idx, seg in enumerate(points, 1):
            if seg['start'] <= cur_t <= seg['end']:
                in_point  = True
                point_idx = idx
                point_st  = seg['start']
                point_et  = seg['end']
                break
        draw_point_indicator(frame, in_point, point_idx,
                             point_st, point_et, cur_t, W, H)

        # ── HUD ──
        draw_hud(frame, cur_t, fps, fi, W, H)

        vout.write(frame)
        fi += 1
        if fi % 300 == 0:
            pct = 100 * fi / max(1, total_frames)
            print(f'  {fi}/{total_frames} ({pct:.0f}%)')

    cap.release()
    vout.release()
    print(f'\nPronto: {out_path}')


if __name__ == '__main__':
    main()
