"""Classifica golpes de tênis combinando trajetória da bola e pose dos jogadores.

Metodologia:
  1. Filtra CSV de bola (sports ball), suaviza trajetória
  2. Detecta impactos: frames onde a velocidade da bola muda de direção
  3. Para cada impacto, encontra o jogador mais próximo
  4. Classifica: serve / smash / forehand / backhand / unknown

Saída:
  {prefix}_shots.json  — lista de golpes com frame, time, shot_type, confidence
  (opcional) vídeo anotado com --video

Uso:
  python scripts/classify_shots.py \\
      videos/sample2_yolo.csv videos/sample2_pose.csv \\
      --out videos/sample2_shots.json

  # com vídeo anotado:
  python scripts/classify_shots.py \\
      videos/sample2_yolo.csv videos/sample2_pose.csv \\
      --out videos/sample2_shots.json --video videos/sample2.mp4
"""
import argparse
import json
import os

import cv2
import numpy as np
import pandas as pd


# ── keypoints COCO ────────────────────────────────────────────────────────────
KP_NAMES = [
    'nose', 'left_eye', 'right_eye', 'left_ear', 'right_ear',
    'left_shoulder', 'right_shoulder',
    'left_elbow', 'right_elbow',
    'left_wrist', 'right_wrist',
    'left_hip', 'right_hip',
    'left_knee', 'right_knee',
    'left_ankle', 'right_ankle',
]

SHOT_COLORS = {
    'serve':     (0, 200, 255),   # amarelo
    'smash':     (0, 0, 255),     # vermelho
    'forehand':  (0, 255, 100),   # verde
    'backhand':  (255, 100, 0),   # azul
    'unknown':   (180, 180, 180), # cinza
}


# ── carregamento de dados ─────────────────────────────────────────────────────

def load_ball(csv_path, min_conf=0.25):
    df = pd.read_csv(csv_path)
    df = df[df['class'].str.lower() == 'sports ball'].copy()
    # Frames interpolados (conf=0.0, interpolated=1) são sempre incluídos;
    # demais frames passam pelo filtro de confiança mínima.
    interp_mask = df.get('interpolated', pd.Series(0, index=df.index)).fillna(0).astype(int) == 1
    df = df[interp_mask | (df['conf'] >= min_conf)].copy()
    # se houver múltiplas bolas no frame, real > interpolada; depois maior conf
    df['_interp'] = df.get('interpolated', pd.Series(0, index=df.index)).fillna(0).astype(int)
    df = df.sort_values(['conf', '_interp'], ascending=[False, True]).drop_duplicates('frame')
    df = df.drop(columns=['_interp']).sort_values('frame').reset_index(drop=True)
    return df


def load_pose(csv_path, min_kp_conf=0.25):
    """Retorna dict: frame → person_id → kp_name → (x, y, conf)
    Também armazena bbox como 'bbox'."""
    df = pd.read_csv(csv_path)
    pose = {}
    for _, row in df.iterrows():
        f = int(row['frame'])
        pid = int(row['person_id'])
        kname = row['kp_name']
        kc = float(row['kp_conf'])
        pose.setdefault(f, {}).setdefault(pid, {})
        if kc >= min_kp_conf:
            existing = pose[f][pid].get(kname)
            if existing is None or kc > existing[2]:
                pose[f][pid][kname] = (float(row['x']), float(row['y']), kc)
        # bbox (salva sempre)
        if 'bbox' not in pose[f][pid]:
            pose[f][pid]['bbox'] = (
                float(row['bbox_x1']), float(row['bbox_y1']),
                float(row['bbox_x2']), float(row['bbox_y2']),
            )
    return pose


# ── trajetória da bola ────────────────────────────────────────────────────────

def smooth_ball(ball_df, window=3):
    df = ball_df.copy()
    df['xs'] = df['xc'].rolling(window, center=True, min_periods=1).median()
    df['ys'] = df['yc'].rolling(window, center=True, min_periods=1).median()
    return df


def detect_impacts(ball_df, min_speed_px=10, min_angle_deg=20, max_gap=20,
                   gap_reappear=40, gap_reappear_max=120):
    """Detecta frames de impacto pela trajetória da bola.

    Dois mecanismos:
    1. Mudança de direção (ângulo ≥ min_angle_deg, velocidade ≥ min_speed_px)
    2. Reapareção após gap médio (gap_reappear < gap ≤ gap_reappear_max frames):
       a bola sumiu e voltou em posição diferente → provável golpe no meio do gap.
       Gaps maiores que gap_reappear_max são inter-ponto (recolha de bolas) e
       NÃO disparam este método — apenas o método de pose detecta saques neles.
    """
    if len(ball_df) < 2:
        return []

    frames = ball_df['frame'].values
    xs = ball_df['xs'].values
    ys = ball_df['ys'].values

    # Monta conjunto de "zonas de blackout": primeiros suppress_interpoint frames
    # após cada gap inter-ponto (gap > gap_reappear_max). Nessas zonas a bola
    # acabou de reaparecer após o inter-ponto (recolha) e qualquer direção-mudar
    # detectada ali é provavelmente artefato de quique ou toque casual.
    suppress_interpoint = 60  # frames a ignorar após início de nova sequência pós-inter-ponto
    blackout_frames: set = set()
    for i in range(1, len(frames)):
        gap = int(frames[i]) - int(frames[i-1])
        if gap > gap_reappear_max:
            start = int(frames[i])
            for bf in range(start, start + suppress_interpoint):
                blackout_frames.add(bf)

    impacts = []

    # ── Método 1: mudança de direção ──
    for i in range(1, len(frames) - 1):
        if int(frames[i]) in blackout_frames:
            continue
        if frames[i] - frames[i-1] > max_gap or frames[i+1] - frames[i] > max_gap:
            continue

        dx1, dy1 = xs[i] - xs[i-1], ys[i] - ys[i-1]
        dx2, dy2 = xs[i+1] - xs[i], ys[i+1] - ys[i]

        s1 = np.hypot(dx1, dy1)
        s2 = np.hypot(dx2, dy2)
        if s1 < 3 or s2 < 3:
            continue

        cos_a = np.clip((dx1*dx2 + dy1*dy2) / (s1 * s2), -1.0, 1.0)
        angle = np.degrees(np.arccos(cos_a))

        if angle >= min_angle_deg and max(s1, s2) >= min_speed_px:
            impacts.append(int(frames[i]))

    # ── Método 2: reapareção após gap médio ──
    # Quando a bola some por gap_reappear < gap ≤ gap_reappear_max frames
    # e reaparece movendo-se com velocidade ≥ min_speed_px, o impacto foi
    # durante o gap. Gaps > gap_reappear_max = inter-ponto; ignorados aqui.
    for i in range(1, len(frames)):
        gap = int(frames[i]) - int(frames[i-1])
        if gap <= gap_reappear or gap > gap_reappear_max:
            continue
        # calcula velocidade nos frames seguintes ao reaparecimento
        speed_after = 0.0
        if i + 1 < len(frames) and frames[i+1] - frames[i] <= max_gap:
            speed_after = np.hypot(xs[i+1] - xs[i], ys[i+1] - ys[i])
        elif i + 1 < len(frames):
            speed_after = min_speed_px  # assume mínima se gap grande
        if speed_after >= min_speed_px * 0.6:
            impacts.append(int(frames[i]))

    if not impacts:
        return []

    # mescla impactos dentro de 10 frames
    impacts = sorted(set(impacts))
    merged = [impacts[0]]
    for imp in impacts[1:]:
        if imp - merged[-1] > 10:
            merged.append(imp)
    return merged


def detect_serve_from_pose(ball_df, pose, gap_min=30, overhead_margin=40):
    """Detecta saques pela pose durante gaps na detecção de bola.

    Para cada gap > gap_min frames sem bola, busca o frame em que o pulso
    do jogador está mais alto (acima do ombro por >= overhead_margin px).
    Esse frame corresponde ao momento de contato do saque.

    IMPORTANTE: só considera o gap se a bola estava subindo (toss) antes de
    desaparecer. Se a bola estava se movendo horizontalmente ou descendo, é
    um gap de rally (bola saiu do campo de visão), não um toss de saque.
    Retorna lista de frames candidatos a saque.
    """
    if len(ball_df) < 2 or not pose:
        return []

    frames = ball_df['frame'].values
    xs_arr = ball_df['xs'].values
    ys_arr = ball_df['ys'].values
    serve_frames = []

    for i in range(1, len(frames)):
        gap = int(frames[i]) - int(frames[i-1])
        if gap < gap_min:
            continue

        f_start = int(frames[i-1])
        f_end   = int(frames[i])

        # ── Verificar se a bola estava subindo antes do gap (toss de saque) ──
        # Num toss de saque a bola sobe (vy < 0) nos frames antes de sumir.
        # Num gap de rally a bola move-se principalmente na horizontal.
        # Analisa os últimos frames antes do gap (janela de 5 frames back).
        ball_rising = False
        look_back_limit = min(5, i)
        for lb in range(1, look_back_limit + 1):
            idx_a = i - lb      # frame anterior
            idx_b = i - lb - 1  # frame ainda antes
            if idx_b < 0:
                break
            frame_gap_local = int(frames[idx_a]) - int(frames[idx_b])
            if frame_gap_local > 5:
                break  # sequência interrompida
            dy = ys_arr[idx_a] - ys_arr[idx_b]   # negativo = bola subindo
            dx = xs_arr[idx_a] - xs_arr[idx_b]
            speed = np.hypot(dx, dy) + 1e-6
            vert_fraction = abs(dy) / speed
            # toss: componente vertical dominante e bola subindo
            if dy < -4 and vert_fraction > 0.35:
                ball_rising = True
            break  # avalia só o par de frames mais próximo do gap

        if not ball_rising:
            continue  # bola não estava subindo → não é toss de saque

        best_frame, best_overhead = None, 0
        for f in range(f_start, f_end + 1):
            if f not in pose:
                continue
            for pid, kps in pose[f].items():
                lw = kps.get('left_wrist')
                rw = kps.get('right_wrist')
                ls = kps.get('left_shoulder')
                rs = kps.get('right_shoulder')

                if not (lw or rw) or not (ls or rs):
                    continue

                # pulso mais alto (menor Y na imagem = mais alto na tela)
                if lw and rw:
                    aw = lw if lw[1] < rw[1] else rw
                else:
                    aw = lw or rw

                sh_y = ((ls[1] + rs[1]) / 2 if (ls and rs)
                        else (ls[1] if ls else rs[1]))

                overhead_dist = sh_y - aw[1]   # positivo = pulso acima do ombro
                if overhead_dist > overhead_margin and overhead_dist > best_overhead:
                    best_overhead = overhead_dist
                    best_frame = f

        if best_frame is not None:
            serve_frames.append(best_frame)

    return serve_frames


def ball_pos_at(ball_df, frame, window=4):
    """Posição média da bola em torno do frame."""
    sub = ball_df[(ball_df['frame'] >= frame - window) &
                  (ball_df['frame'] <= frame + window)]
    if sub.empty:
        return None
    best = sub.loc[sub['conf'].idxmax()]
    return (float(best['xc']), float(best['yc']))


def player_speed_at(pose, frame, window=30, max_frame_gap=4):
    """Velocidade mediana do centroide do jogador (quadris) em uma janela de frames.

    Retorna 0.0 se não houver dados suficientes. Usado para distinguir
    caminhada (~0-8 px/frame) de movição ativa (~>10 px/frame).
    """
    speeds = []
    prev_f, prev_cx, prev_cy = None, None, None
    for f in range(frame - window, frame + window + 1):
        if f not in pose:
            continue
        # centroide dos quadris do primeiro jogador disponível
        for pid, kps in pose[f].items():
            lh = kps.get('left_hip')
            rh = kps.get('right_hip')
            if lh and rh:
                cx, cy = (lh[0]+rh[0])/2, (lh[1]+rh[1])/2
            elif lh:
                cx, cy = lh[0], lh[1]
            elif rh:
                cx, cy = rh[0], rh[1]
            else:
                continue
            if (prev_f is not None
                    and prev_cx is not None
                    and (f - prev_f) <= max_frame_gap):
                spd = np.hypot(cx - prev_cx, cy - prev_cy) / (f - prev_f)
                speeds.append(spd)
            prev_f, prev_cx, prev_cy = f, cx, cy
            break   # só o primeiro jogador
    if not speeds:
        return 0.0
    return float(np.median(speeds))


def _save_training_data(corrections_path, shots, ball_df, pose, fps):
    """Salva features dos golpes corrigidos num CSV para treinamento futuro.

    Cada linha representa um golpe com: features de bola, pose e label.
    Acumula em _training_dataset.csv na mesma pasta do corrections_path.
    """
    import csv as _csv

    dataset_path = corrections_path.replace('_corrections.json', '_training_dataset.csv')
    fieldnames = [
        'video', 'frame', 'time', 'label',
        'ball_x', 'ball_y',
        'bvx_before', 'bvy_before', 'bvx_after', 'bvy_after',
        'active_wrist_x', 'active_wrist_y',
        'shoulder_y', 'overhead', 'ball_side', 'wrist_side',
        'corrected',
    ]
    write_header = not os.path.exists(dataset_path)
    video_name = os.path.basename(corrections_path).replace('_corrections.json', '')

    with open(dataset_path, 'a', newline='', encoding='utf-8') as f:
        w = _csv.DictWriter(f, fieldnames=fieldnames)
        if write_header:
            w.writeheader()
        for s in shots:
            frame = s['frame']
            ball_at     = ball_pos_at(ball_df, frame, window=4)
            ball_before = ball_pos_at(ball_df, frame - 8, window=3)
            ball_after  = ball_pos_at(ball_df, frame + 8, window=3)
            pid = s.get('player_id')
            kps = get_merged_kps(pose, frame, pid) if pid is not None else {}

            bx = ball_at[0] if ball_at else -1
            by = ball_at[1] if ball_at else -1
            bvx_b = (bx - ball_before[0]) if ball_before else 0
            bvy_b = (by - ball_before[1]) if ball_before else 0
            bvx_a = (ball_after[0] - bx)  if ball_after  else 0
            bvy_a = (ball_after[1] - by)   if ball_after  else 0

            lw = kps.get('left_wrist')
            rw = kps.get('right_wrist')
            ls = kps.get('left_shoulder')
            rs = kps.get('right_shoulder')
            lh = kps.get('left_hip')
            rh = kps.get('right_hip')

            if lw and rw:
                dl = np.hypot(lw[0]-bx, lw[1]-by)
                dr = np.hypot(rw[0]-bx, rw[1]-by)
                aw = lw if dl < dr else rw
                aw_side = 'left' if dl < dr else 'right'
            else:
                aw = lw or rw
                aw_side = 'left' if lw else 'right'

            sh_y = ((ls[1]+rs[1])/2 if (ls and rs) else (ls[1] if ls else (rs[1] if rs else -1)))
            overhead = int(aw is not None and sh_y > 0 and aw[1] < sh_y - 40)

            body_cx = ((lh[0]+rh[0])/2 if (lh and rh) else
                       (ls[0]+rs[0])/2 if (ls and rs) else -1)
            ball_side  = ('right' if bx > body_cx else 'left') if body_cx > 0 else '?'

            w.writerow({
                'video': video_name,
                'frame': frame,
                'time':  s['time'],
                'label': s['shot_type'],
                'ball_x': round(bx, 1),
                'ball_y': round(by, 1),
                'bvx_before': round(bvx_b, 1),
                'bvy_before': round(bvy_b, 1),
                'bvx_after':  round(bvx_a, 1),
                'bvy_after':  round(bvy_a, 1),
                'active_wrist_x': round(aw[0], 1) if aw else -1,
                'active_wrist_y': round(aw[1], 1) if aw else -1,
                'shoulder_y':     round(sh_y, 1),
                'overhead':       overhead,
                'ball_side':      ball_side,
                'wrist_side':     aw_side,
                'corrected':      int(s.get('corrected', False)),
            })
    print(f'  Dataset de treinamento: {dataset_path}  (acumulado)')


def ball_activity_score(ball_df, frame, window=150, max_gap=4):
    """Velocidade média da bola em uma janela de frames ao redor do impacto.

    Durante jogo ativo a bola se move rápido e consistentemente;
    durante recolhimento/caminhada a bola quase não se move.
    Retorna avg_speed (px/frame) nas detecções consecutivas dentro da janela.
    """
    sub = ball_df[(ball_df['frame'] >= frame - window) &
                  (ball_df['frame'] <= frame + window)].copy()
    if sub.empty:
        return 0.0
    sub = sub.sort_values('frame').reset_index(drop=True)
    speeds = []
    for i in range(1, len(sub)):
        gap = sub.loc[i,'frame'] - sub.loc[i-1,'frame']
        if gap <= max_gap:
            spd = np.hypot(sub.loc[i,'xc'] - sub.loc[i-1,'xc'],
                           sub.loc[i,'yc'] - sub.loc[i-1,'yc'])
            speeds.append(spd)
    return float(np.mean(speeds)) if speeds else 0.0


# ── classificação ─────────────────────────────────────────────────────────────

def find_nearest_player(pose, frame, ball_x, ball_y, window=4):
    """Retorna (person_id, dist) do jogador mais próximo da bola."""
    best_pid, best_dist = None, float('inf')
    for f in range(frame - window, frame + window + 1):
        if f not in pose:
            continue
        for pid, kps in pose[f].items():
            for kname in ('left_wrist', 'right_wrist', 'left_shoulder', 'right_shoulder'):
                if kname in kps:
                    kx, ky, _ = kps[kname]
                    d = np.hypot(kx - ball_x, ky - ball_y)
                    if d < best_dist:
                        best_dist, best_pid = d, pid
            if 'bbox' in kps:
                bx1, by1, bx2, by2 = kps['bbox']
                cx, cy = (bx1+bx2)/2, (by1+by2)/2
                d = np.hypot(cx - ball_x, cy - ball_y)
                if d < best_dist:
                    best_dist, best_pid = d, pid
    return best_pid, best_dist


def get_merged_kps(pose, frame, pid, window=4):
    """Coleta keypoints de um jogador em uma janela de frames (pega o de maior conf)."""
    kps = {}
    for f in range(frame - window, frame + window + 1):
        if f not in pose or pid not in pose[f]:
            continue
        for kname, val in pose[f][pid].items():
            if kname == 'bbox':
                continue
            if kname not in kps or val[2] > kps[kname][2]:
                kps[kname] = val
    return kps


def classify_shot(kps, ball_before, ball_at, ball_after):
    """Classifica o golpe. Retorna (shot_type, confidence 0-1)."""
    if not kps or ball_at is None:
        return 'unknown', 0.0

    bx, by = ball_at

    # ── Detectar ápice de toss: bola subia antes, desce depois, quase vertical ──
    # Durante o saque, a bola é arremessada para cima (vy < 0) e no ápice
    # muda para descer (vy > 0). Esse "impacto" é falso — não é um golpe real.
    if ball_before and ball_after:
        vx_b = bx - ball_before[0]
        vy_b = by - ball_before[1]          # negativo = bola subindo
        vx_a = ball_after[0] - bx
        vy_a = ball_after[1] - by           # positivo = bola descendo
        spd_b = np.hypot(vx_b, vy_b) + 1e-6
        spd_a = np.hypot(vx_a, vy_a) + 1e-6
        # toss: reverteu vertical (subindo → descendo) com pouca componente horizontal
        if (vy_b < -4 and vy_a > 4
                and abs(vx_b) / spd_b < 0.55
                and abs(vx_a) / spd_a < 0.55):
            return 'unknown', 0.05   # ápice de toss — não é golpe real

    def get(name):
        return kps.get(name, None)

    lw, rw = get('left_wrist'), get('right_wrist')
    ls, rs = get('left_shoulder'), get('right_shoulder')
    lh, rh = get('left_hip'), get('right_hip')
    nose    = get('nose')

    if lw is None and rw is None:
        return 'unknown', 0.2

    # ── pulso ativo: o mais próximo da bola ──
    if lw and rw:
        dl = np.hypot(lw[0]-bx, lw[1]-by)
        dr = np.hypot(rw[0]-bx, rw[1]-by)
        active_wrist = lw if dl < dr else rw
        active_side  = 'left' if dl < dr else 'right'
    else:
        active_wrist = lw or rw
        active_side  = 'left' if lw else 'right'

    # ── altura de referência ──
    shoulder_y = None
    if ls and rs:
        shoulder_y = (ls[1] + rs[1]) / 2
    elif ls:    shoulder_y = ls[1]
    elif rs:    shoulder_y = rs[1]

    nose_y = nose[1] if nose else None

    # ── SERVE / SMASH: pulso bem acima do ombro ──
    overhead = False
    if active_wrist and shoulder_y:
        # y menor = mais alto na imagem
        if active_wrist[1] < shoulder_y - 40:
            overhead = True

    if overhead:
        if ball_before is not None:
            dy_before = by - ball_before[1]
            # bola subindo antes do impacto (toss) → serve
            if dy_before < -8:
                return 'serve', 0.80
            # bola caindo rápido de cima → smash
            if dy_before > 8:
                return 'smash', 0.75
        # overhead sem trajetória clara de toss:
        # NÃO classifica como serve — pode ser smash, forehand alto ou backhand.
        # Cai para a lógica de forehand/backhand por posição da bola vs corpo.
        # (Retornar 'serve' aqui causa remove_serve_prep agressivo demais.)

    # ── FOREHAND / BACKHAND ──
    body_cx = None
    if lh and rh:
        body_cx = (lh[0] + rh[0]) / 2
    elif ls and rs:
        body_cx = (ls[0] + rs[0]) / 2

    if body_cx is None:
        return 'unknown', 0.25

    ball_side  = 'right' if bx > body_cx else 'left'
    wrist_side = 'right' if active_wrist[0] > body_cx else 'left'

    # forehand: pulso ativo no mesmo lado da bola
    # backhand: pulso ativo no lado oposto (cruzou o corpo)
    if ball_side == wrist_side:
        return 'forehand', 0.68
    else:
        return 'backhand', 0.68


# ── pós-processamento: limpar prep de saque ─────────────────────────────────

def remove_serve_prep(shots, window=12.0, min_shots=3):
    """Remove forehand/backhand que são artefatos do toss de saque.

    Durante a preparação para o saque o jogador arremessa a bola várias vezes
    (o toss) criando múltiplas detecções falsas classificadas como forehand.
    Critério: se >= min_shots golpes do mesmo jogador ocorrem dentro de
    'window' segundos ANTES de um saque real, são removidos como falsos
    positivos de toss.
    """
    if not shots:
        return shots
    to_remove = set()
    for i, shot in enumerate(shots):
        if shot['shot_type'] != 'serve':
            continue
        t_s  = shot['time']
        pid_s = shot['player_id']
        before = [
            j for j, s in enumerate(shots)
            if j != i
            and s['shot_type'] in ('forehand', 'backhand', 'unknown')
            and s['player_id'] == pid_s
            and 0 < (t_s - s['time']) <= window
        ]
        if len(before) >= min_shots:
            to_remove.update(before)
    filtered = [s for j, s in enumerate(shots) if j not in to_remove]
    removed = len(shots) - len(filtered)
    if removed:
        print(f'  {removed} golpe(s) removido(s) como prep de saque')
    return filtered


# ── anotação de vídeo ─────────────────────────────────────────────────────────

def annotate_video(video_path, shots, out_path):
    cap = cv2.VideoCapture(video_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fourcc = cv2.VideoWriter_fourcc(*'mp4v')
    out = cv2.VideoWriter(out_path, fourcc, fps, (w, h))

    # índice frame → shot para exibição persistente
    shot_display = {}  # frame → (label, color)
    for s in shots:
        color = SHOT_COLORS.get(s['shot_type'], SHOT_COLORS['unknown'])
        for f in range(s['frame'] - 15, s['frame'] + 30):
            shot_display[f] = (s['shot_type'].upper(), color)

    fi = 0
    while True:
        ret, frame = cap.read()
        if not ret:
            break
        if fi in shot_display:
            label, color = shot_display[fi]
            cv2.putText(frame, label, (40, 80),
                        cv2.FONT_HERSHEY_DUPLEX, 2.5, (0, 0, 0), 6)
            cv2.putText(frame, label, (40, 80),
                        cv2.FONT_HERSHEY_DUPLEX, 2.5, color, 3)
        out.write(frame)
        fi += 1

    cap.release()
    out.release()
    print('Vídeo anotado:', out_path)


# ── carregamento opcional do modelo treinado ──────────────────────────────────
_TRAINED_MODEL = None

def _load_trained_model():
    """Carrega models/shot_classifier.pkl se existir."""
    global _TRAINED_MODEL
    if _TRAINED_MODEL is not None:
        return _TRAINED_MODEL
    model_path = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                              'models', 'shot_classifier.pkl')
    if not os.path.exists(model_path):
        return None
    try:
        import joblib
        _TRAINED_MODEL = joblib.load(model_path)
        print(f'  Modelo treinado carregado: {model_path}')
        return _TRAINED_MODEL
    except Exception as e:
        print(f'  AVISO: não consegui carregar modelo treinado: {e}')
        return None


def _predict_with_model(model_data, kps, ball_before, ball_at, ball_after):
    """Usa o modelo treinado para classificar, retornando (shot_type, conf)."""
    bx, by = ball_at
    lw = kps.get('left_wrist')
    rw = kps.get('right_wrist')
    ls = kps.get('left_shoulder')
    rs = kps.get('right_shoulder')
    lh = kps.get('left_hip')
    rh = kps.get('right_hip')

    if lw and rw:
        dl = np.hypot(lw[0]-bx, lw[1]-by)
        dr = np.hypot(rw[0]-bx, rw[1]-by)
        aw = lw if dl < dr else rw
        aw_side = 'right' if (rw and dr < dl) else 'left'
    else:
        aw = lw or rw
        aw_side = 'left' if lw else 'right'

    sh_y = ((ls[1]+rs[1])/2 if (ls and rs) else ls[1] if ls else rs[1] if rs else 0)
    overhead = int(aw is not None and sh_y > 0 and aw[1] < sh_y - 40)

    body_cx = ((lh[0]+rh[0])/2 if (lh and rh) else
               (ls[0]+rs[0])/2 if (ls and rs) else bx)
    ball_side_r  = int(bx > body_cx)
    wrist_side_r = int(aw_side == 'right')

    bvx_b = (bx - ball_before[0]) if ball_before else 0
    bvy_b = (by - ball_before[1]) if ball_before else 0
    bvx_a = (ball_after[0] - bx)  if ball_after  else 0
    bvy_a = (ball_after[1] - by)   if ball_after  else 0

    X = np.array([[
        bvx_b, bvy_b, bvx_a, bvy_a,
        aw[0] if aw else 0, aw[1] if aw else 0,
        sh_y, overhead,
        ball_side_r, wrist_side_r,
    ]])

    clf = model_data['model']
    pred = clf.predict(X)[0]
    proba = clf.predict_proba(X)[0]
    conf = float(proba.max())
    return pred, conf

def main():
    p = argparse.ArgumentParser(description='Classifica golpes de tênis')
    p.add_argument('ball_csv',  help='CSV de detecções de bola (_yolo.csv)')
    p.add_argument('pose_csv',  help='CSV de keypoints de pose (_pose.csv)')
    p.add_argument('--out',     default=None, help='caminho do JSON de saída')
    p.add_argument('--video',   default=None, help='vídeo original para gerar anotado')
    p.add_argument('--min-ball-conf',  type=float, default=0.25)
    p.add_argument('--min-kp-conf',    type=float, default=0.25)
    p.add_argument('--min-speed-px',   type=float, default=10,
                   help='velocidade mínima da bola para considerar impacto (px/frame)')
    p.add_argument('--min-angle-deg',  type=float, default=20,
                   help='mudança mínima de ângulo da bola para considerar impacto (graus)')
    p.add_argument('--max-gap',        type=int,   default=20,
                   help='gap máximo de frames entre detecções consecutivas da bola')
    p.add_argument('--gap-reappear',   type=int,   default=40,
                   help='gap mínimo (frames) para método 2 de detecção por reaparição')
    p.add_argument('--gap-reappear-max', type=int, default=120,
                   help='gap máximo (frames) para método 2; acima disso = inter-ponto, ignorado')
    p.add_argument('--serve-prep-window', type=float, default=12.0,
                   help='janela (s) antes de serve para remover falsos forehands de toss')
    p.add_argument('--serve-prep-min',   type=int,   default=3,
                   help='mínimo de golpes suspeitos para ativar limpeza de prep de saque')
    p.add_argument('--min-player-speed', type=float, default=8.0,
                   help='(legado, não usado) velocidade mínima do jogador')
    p.add_argument('--min-ball-activity', type=float, default=5.0,
                   help='velocidade média da bola (px/frame) na janela +-150 frames ao redor '
                        'do impacto para confirmar jogo ativo (padrão: 5.0)')
    p.add_argument('--overhead-margin',  type=float, default=40.0,
                   help='margem mínima (px) de pulso acima do ombro para detectar saque por pose')
    p.add_argument('--gap-serve',        type=int,   default=25,
                   help='gap mínimo (frames) sem bola para varredura de saque por pose (< gap-reappear)')
    p.add_argument('--corrections', default=None,
                   help='JSON de correções manuais (_corrections.json) gerado pelo shot_reviewer.py')
    args = p.parse_args()

    # saída padrão: mesmo nome do ball_csv
    if args.out is None:
        base = os.path.splitext(args.ball_csv)[0]
        # remove sufixo _yolo se existir
        base = base.replace('_yolo', '')
        args.out = base + '_shots.json'

    print('Carregando bola...')
    ball_df = load_ball(args.ball_csv, min_conf=args.min_ball_conf)
    print(f'  {len(ball_df)} detecções de bola em {ball_df["frame"].nunique()} frames')

    print('Carregando pose...')
    pose = load_pose(args.pose_csv, min_kp_conf=args.min_kp_conf)
    print(f'  {len(pose)} frames com pose')

    print('Suavizando trajetória...')
    ball_df = smooth_ball(ball_df)

    print('Detectando impactos...')
    impacts = detect_impacts(ball_df,
                             min_speed_px=args.min_speed_px,
                             min_angle_deg=args.min_angle_deg,
                             max_gap=args.max_gap,
                             gap_reappear=args.gap_reappear,
                             gap_reappear_max=args.gap_reappear_max)
    print(f'  {len(impacts)} impactos detectados')

    fps_est = None
    if len(ball_df) > 1:
        # estima fps pelo CSV (frame / time)
        row = ball_df.iloc[-1]
        fps_est = row['frame'] / row['time'] if row['time'] > 0 else 30.0

    # carrega modelo treinado se disponível
    trained_model = _load_trained_model()

    # Detecta saques por pose durante ausências de bola (toss sem detecção)
    print('Detectando saques por pose...')
    pose_serve_frames = set(detect_serve_from_pose(
        ball_df, pose,
        gap_min=args.gap_serve,
        overhead_margin=args.overhead_margin,
    ))
    new_serves = 0
    for f in sorted(pose_serve_frames):
        if all(abs(f - imp) > 15 for imp in impacts):
            impacts.append(f)
            new_serves += 1
            t_ps = f / fps_est if fps_est else 0.0
            print(f'  -> saque por pose: frame {f:5d}  t={t_ps:.2f}s')
    if new_serves:
        print(f'  {new_serves} saque(s) extra(s) detectado(s) por pose')
    else:
        print('  nenhum saque adicional por pose')
    impacts = sorted(impacts)

    shots = []
    for frame in impacts:
        ball_at     = ball_pos_at(ball_df, frame, window=4)
        ball_before = ball_pos_at(ball_df, frame - 8, window=3)
        ball_after  = ball_pos_at(ball_df, frame + 8, window=3)

        if frame in pose_serve_frames:
            # saque detectado por pose: classificar como serve mesmo sem bola no frame
            if ball_at is None:
                ball_at = ball_pos_at(ball_df, frame, window=25)
            pid, dist = find_nearest_player(
                pose, frame,
                ball_at[0] if ball_at else 960,
                ball_at[1] if ball_at else 200,
            )
            shot_type, conf = 'serve', 0.72
        else:
            if ball_at is None:
                continue

            # --- filtro de atividade da bola (janela +-150 frames ~5s) ---
            # Durante jogo ativo, ball_activity_score >= ~6 px/frame.
            # Durante recolhimento/caminhada, score < 5 px/frame.
            activity = ball_activity_score(ball_df, frame)
            if activity < args.min_ball_activity:
                t_skip = frame / fps_est if fps_est else 0.0
                print('  frame %5d  t=%7.2fs  IGNORADO (ball_activity=%.1f < %.1f)' % (
                    frame, t_skip, activity, args.min_ball_activity))
                continue

            pid, dist = find_nearest_player(pose, frame, ball_at[0], ball_at[1])
            if pid is None:
                shot_type, conf = 'unknown', 0.0
            else:
                kps = get_merged_kps(pose, frame, pid)
                # usa modelo treinado se disponível, senão regras manuais
                if trained_model is not None:
                    shot_type, conf = _predict_with_model(
                        trained_model, kps, ball_before, ball_at, ball_after)
                else:
                    shot_type, conf = classify_shot(kps, ball_before, ball_at, ball_after)

        t = frame / fps_est if fps_est else 0.0
        shots.append({
            'frame':     frame,
            'time':      round(t, 3),
            'shot_type': shot_type,
            'confidence': round(conf, 3),
            'player_id': pid,
            'ball_x':    round(ball_at[0], 1) if ball_at else -1.0,
            'ball_y':    round(ball_at[1], 1) if ball_at else -1.0,
        })
        print(f'  frame {frame:5d}  t={t:7.2f}s  {shot_type:<10s}  conf={conf:.2f}  player={pid}')

    # pós-processamento: remove artefatos de toss de saque
    shots = remove_serve_prep(shots,
                              window=args.serve_prep_window,
                              min_shots=args.serve_prep_min)

    # ── aplica correções manuais (ground truth do revisor) ──────────────────
    if args.corrections and os.path.exists(args.corrections):
        with open(args.corrections, encoding='utf-8') as f:
            corr_data = json.load(f)
        corrections = {c['frame']: c for c in corr_data.get('corrections', [])}
        print(f'\nAplicando {len(corrections)} correção(ões) de {args.corrections}:')

        # 1. reclassify + delete sobre shots existentes (±5 frames de tolerância)
        kept = []
        for s in shots:
            match = None
            for cf, c in corrections.items():
                if abs(s['frame'] - cf) <= 5:
                    match = c
                    break
            if match is None:
                kept.append(s)
                continue
            if match['action'] == 'delete':
                print(f'  DELETE  frame {s["frame"]:5d}  {s["shot_type"]}')
            elif match['action'] == 'reclassify':
                print(f'  RECLASSIFY  frame {s["frame"]:5d}  {s["shot_type"]} → {match["shot_type"]}')
                s['shot_type'] = match['shot_type']
                s['confidence'] = 1.0
                s['corrected'] = True
                kept.append(s)
            else:
                kept.append(s)
        shots = kept

        # 2. adicionar golpes novos (que não existiam)
        existing_frames = {s['frame'] for s in shots}
        for cf, c in sorted(corrections.items()):
            if c['action'] != 'add':
                continue
            if any(abs(cf - ef) <= 5 for ef in existing_frames):
                continue  # já existe um golpe próximo
            t_add = cf / fps_est if fps_est else 0.0
            ball_at_add = ball_pos_at(ball_df, cf, window=20)
            pid_add, _ = find_nearest_player(
                pose, cf,
                ball_at_add[0] if ball_at_add else 960,
                ball_at_add[1] if ball_at_add else 500,
            )
            shots.append({
                'frame':      cf,
                'time':       round(t_add, 3),
                'shot_type':  c['shot_type'],
                'confidence': 1.0,
                'player_id':  pid_add,
                'ball_x':     round(ball_at_add[0], 1) if ball_at_add else -1.0,
                'ball_y':     round(ball_at_add[1], 1) if ball_at_add else -1.0,
                'corrected':  True,
            })
            print(f'  ADD     frame {cf:5d}  t={t_add:.2f}s  {c["shot_type"]}')
            existing_frames.add(cf)

        shots = sorted(shots, key=lambda s: s['frame'])

        # 3. salva dataset de treinamento (features para aprendizado futuro)
        _save_training_data(args.corrections, shots, ball_df, pose, fps_est)

    # resumo
    from collections import Counter
    counts = Counter(s['shot_type'] for s in shots)
    print('\nResumo:', '  '.join(f'{k}={v}' for k, v in sorted(counts.items())))

    with open(args.out, 'w', encoding='utf-8') as f:
        json.dump({'shots': shots}, f, indent=2)
    print('Escrito:', args.out)

    if args.video:
        vid_out = args.out.replace('.json', '.mp4')
        annotate_video(args.video, shots, vid_out)


if __name__ == '__main__':
    main()
