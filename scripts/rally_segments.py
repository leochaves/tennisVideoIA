"""Detecta rallies pelo movimento dos jogadores (pose CSV), sem precisar de bola.

Logica:
  - Calcula o deslocamento do centro do bbox de cada jogador entre frames
  - Frame "ativo" = pelo menos um jogador se moveu acima de --min-speed px/s
  - Sequencias de frames ativos formam um rally
  - Adiciona margem --pre e --post

Vantagem: nao depende de rastreamento de bola, funciona com pose_detect.py

Uso:
  python scripts/rally_segments.py videos/sample3_pose.csv \\
      --video videos/sample3.mp4 \\
      --out   videos/sample3_points.json

  # cortar highlights:
  python scripts/cut_by_segments.py videos/sample3.mp4 \\
      videos/sample3_points.json --filter-label point
"""
import argparse
import json
import os
import subprocess
from collections import defaultdict


def get_video_duration(video_path):
    result = subprocess.run(
        ['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
         '-of', 'default=noprint_wrappers=1:nokey=1', video_path],
        capture_output=True, text=True
    )
    if result.returncode == 0:
        try:
            return float(result.stdout.strip())
        except ValueError:
            pass
    return None


def load_pose_csv(path):
    """Retorna dict: frame -> {person_id -> (cx, cy, time)}"""
    import csv
    by_frame = defaultdict(dict)
    with open(path, newline='', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            frame = int(float(row['frame']))
            person = int(float(row.get('person_id', 0)))
            t = float(row['time'])
            # usa centro do bbox se disponivel, caso contrario usa keypoint
            if row.get('bbox_x1') and row['bbox_x1'] not in ('', 'None'):
                cx = (float(row['bbox_x1']) + float(row['bbox_x2'])) / 2
                cy = (float(row['bbox_y1']) + float(row['bbox_y2'])) / 2
            else:
                cx = float(row['x'])
                cy = float(row['y'])
            # so registra uma vez por (frame, person) - usa o primeiro keypoint
            if person not in by_frame[frame]:
                by_frame[frame][person] = (cx, cy, t)
    return by_frame


def compute_speeds(by_frame, fps):
    """Retorna lista de (frame, pid, speed_px_s) para todos os frames."""
    frames_sorted = sorted(by_frame.keys())
    last_pos = {}
    speeds = []
    for fi in frames_sorted:
        for pid, (cx, cy, t) in by_frame[fi].items():
            if pid in last_pos:
                prev_fi, prev_cx, prev_cy = last_pos[pid]
                dt = (fi - prev_fi) / max(fps, 1.0)
                if dt > 0:
                    dist = ((cx - prev_cx) ** 2 + (cy - prev_cy) ** 2) ** 0.5
                    speeds.append((fi, pid, dist / dt))
            last_pos[pid] = (fi, cx, cy)
    return speeds


def print_speed_stats(speeds):
    """Mostra distribuicao de velocidades para ajudar a calibrar --min-speed."""
    if not speeds:
        print('  Sem dados de velocidade.')
        return
    vals = sorted(s[2] for s in speeds)
    n = len(vals)
    def pct(p):
        return vals[int(p / 100 * n)]
    print(f'  Velocidade dos jogadores (px/s):')
    print(f'    min={vals[0]:.0f}  p10={pct(10):.0f}  p25={pct(25):.0f}  '
          f'p50={pct(50):.0f}  p75={pct(75):.0f}  p90={pct(90):.0f}  max={vals[-1]:.0f}')
    print(f'  Sugestao de --min-speed: entre p50={pct(50):.0f} e p75={pct(75):.0f}')


def compute_activity(by_frame, fps, min_speed_px_s):
    """Retorna dict: frame -> bool (ativo se algum jogador se moveu)."""
    frames_sorted = sorted(by_frame.keys())
    activity = {}
    last_pos = {}

    for fi in frames_sorted:
        persons = by_frame[fi]
        frame_active = False
        for pid, (cx, cy, t) in persons.items():
            if pid in last_pos:
                prev_fi, prev_cx, prev_cy = last_pos[pid]
                dt = (fi - prev_fi) / max(fps, 1.0)
                if dt > 0:
                    dist = ((cx - prev_cx) ** 2 + (cy - prev_cy) ** 2) ** 0.5
                    speed = dist / dt
                    if speed >= min_speed_px_s:
                        frame_active = True
            last_pos[pid] = (fi, cx, cy)
        activity[fi] = frame_active

    return activity


def smooth_activity(activity, fps, fill_gap_s=1.5, min_active_s=0.5):
    """Preenche buracos curtos e remove segmentos ativos muito curtos."""
    if not activity:
        return activity

    frames = sorted(activity.keys())
    fill_gap_frames  = int(fill_gap_s * fps)
    min_active_frames = int(min_active_s * fps)

    # passa 1: preenche buracos curtos entre dois periodos ativos
    active = {f: activity[f] for f in frames}
    last_active = None
    for fi in frames:
        if active[fi]:
            if last_active is not None:
                gap = fi - last_active
                if gap <= fill_gap_frames:
                    for fj in range(last_active + 1, fi):
                        active[fj] = True
            last_active = fi

    # passa 2: remove periodos ativos muito curtos (ruido)
    result = dict(active)
    i = 0
    while i < len(frames):
        fi = frames[i]
        if result.get(fi, False):
            # encontra fim do bloco ativo
            j = i
            while j < len(frames) and result.get(frames[j], False):
                j += 1
            length = j - i
            if length < min_active_frames:
                for k in range(i, j):
                    result[frames[k]] = False
            i = j
        else:
            i += 1

    return result


def extract_segments(activity, by_frame, fps, pre, post, total_duration, min_dur):
    """Converte mapa de atividade em segmentos de rally."""
    frames = sorted(activity.keys())
    if not frames:
        return []

    segments = []
    in_rally = False
    rally_start_frame = None
    rally_end_frame = None

    for fi in frames:
        is_active = activity.get(fi, False)
        if is_active and not in_rally:
            in_rally = True
            rally_start_frame = fi
            rally_end_frame = fi
        elif is_active and in_rally:
            rally_end_frame = fi
        elif not is_active and in_rally:
            # fecha rally
            t_start = rally_start_frame / fps
            t_end   = rally_end_frame / fps
            dur = t_end - t_start
            if dur >= min_dur:
                start = max(0.0, t_start - pre)
                end   = min(t_end + post, total_duration or (t_end + post))
                segments.append({
                    'label':    'point',
                    'start':    round(start, 3),
                    'end':      round(end, 3),
                    'duration': round(end - start, 3),
                    'n_shots':  0,
                })
            in_rally = False

    # fecha ultimo rally
    if in_rally and rally_end_frame is not None:
        t_start = rally_start_frame / fps
        t_end   = rally_end_frame / fps
        dur = t_end - t_start
        if dur >= min_dur:
            start = max(0.0, t_start - pre)
            end   = min(t_end + post, total_duration or (t_end + post))
            segments.append({
                'label':    'point',
                'start':    round(start, 3),
                'end':      round(end, 3),
                'duration': round(end - start, 3),
                'n_shots':  0,
            })

    return segments


def main():
    p = argparse.ArgumentParser(
        description='Detecta rallies pelo movimento dos jogadores (sem bola)',
    )
    p.add_argument('pose_csv',       help='CSV de pose (_pose.csv)')
    p.add_argument('--video',        required=True, help='Video original (para duracao e fps)')
    p.add_argument('--out',          default=None,  help='JSON de saida (default: <pose_csv base>_points.json)')
    p.add_argument('--min-speed',    type=float, default=30.0,
                   help='Velocidade minima do jogador em px/s para considerar ativo (padrao: 30)')
    p.add_argument('--fill-gap',     type=float, default=1.5,
                   help='Preenche pausas ate X segundos dentro de um rally (padrao: 1.5)')
    p.add_argument('--min-active',   type=float, default=0.3,
                   help='Duracao minima de atividade para nao ser descartada como ruido (padrao: 0.3s)')
    p.add_argument('--min-dur',      type=float, default=2.0,
                   help='Duracao minima do rally para incluir no output (padrao: 2.0s)')
    p.add_argument('--pre',          type=float, default=1.5,
                   help='Segundos antes do inicio do rally (padrao: 1.5)')
    p.add_argument('--post',         type=float, default=2.0,
                   help='Segundos apos o fim do rally (padrao: 2.0)')
    p.add_argument('--stats',        action='store_true',
                   help='Mostra distribuicao de velocidades e sai (para calibrar --min-speed)')
    args = p.parse_args()

    import cv2
    cap = cv2.VideoCapture(args.video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    cap.release()

    total_duration = get_video_duration(args.video)
    print(f'Video: {args.video}  fps={fps:.1f}  dur={total_duration:.1f}s')

    print(f'Carregando pose: {args.pose_csv}')
    by_frame = load_pose_csv(args.pose_csv)
    print(f'  {len(by_frame)} frames com deteccao de pessoa')

    speeds = compute_speeds(by_frame, fps)
    print_speed_stats(speeds)

    if args.stats:
        return

    activity = compute_activity(by_frame, fps, args.min_speed)
    n_active_raw = sum(1 for v in activity.values() if v)
    print(f'  Frames ativos (bruto): {n_active_raw}/{len(activity)} ({100*n_active_raw/max(len(activity),1):.0f}%)')

    activity = smooth_activity(activity, fps,
                               fill_gap_s=args.fill_gap,
                               min_active_s=args.min_active)
    n_active = sum(1 for v in activity.values() if v)
    print(f'  Frames ativos (apos suavizacao): {n_active}/{len(activity)} ({100*n_active/max(len(activity),1):.0f}%)')

    segments = extract_segments(activity, by_frame, fps,
                                pre=args.pre,
                                post=args.post,
                                total_duration=total_duration,
                                min_dur=args.min_dur)

    print(f'  Rallies detectados: {len(segments)}')
    for i, s in enumerate(segments):
        print(f'    [{i+1:2d}] {s["start"]:7.1f}s - {s["end"]:7.1f}s  ({s["duration"]:.1f}s)')

    # formato compativel com cut_by_segments.py
    out_data = {
        'video':    args.video,
        'segments': segments,
    }

    base = os.path.splitext(args.pose_csv)[0]
    # remove sufixo _pose se presente
    if base.endswith('_pose'):
        base = base[:-5]
    out_path = args.out or (base + '_points.json')

    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(out_data, f, indent=2, ensure_ascii=False)
    print(f'Segmentos salvos em: {out_path}')
    print()
    print('Para cortar os highlights:')
    print(f'  .venv\\Scripts\\python.exe scripts/cut_by_segments.py {args.video} {out_path} --filter-label point')


if __name__ == '__main__':
    main()
