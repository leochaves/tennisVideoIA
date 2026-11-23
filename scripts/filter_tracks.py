"""Filtra tracks do CSV de optical flow e gera vídeo com apenas essas tracks.

Uso:
  python scripts/filter_tracks.py --video videos/IMG_0060_sample.MOV --flow-csv videos/IMG_0060_sample_flow.csv --tracks 12,13,21,29,30,33 --out-prefix videos/IMG_0060_sample_tracks --resize 640

Saídas:
 - {out_prefix}_filtered.csv  (linhas do CSV original apenas com tracks escolhidas)
 - {out_prefix}_tracks.mp4    (vídeo com apenas essas tracks desenhadas)
 - {out_prefix}_tracks_summary.txt (resumo de presença por track)

Observação: passe o mesmo `--resize` usado ao gerar o CSV (ex.: 640) para alinhar coordenadas.
"""
import argparse
import csv
import os
import cv2
from collections import defaultdict, deque


def read_flow_csv(flow_csv_path):
    rows = []
    with open(flow_csv_path, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for r in reader:
            rows.append(r)
    return rows


def write_filtered_csv(out_path, fieldnames, rows):
    with open(out_path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in rows:
            writer.writerow(r)


def build_index(rows):
    frames = defaultdict(list)
    tracks = defaultdict(list)
    for r in rows:
        try:
            frame = int(float(r['frame']))
        except Exception:
            continue
        tid = r.get('track_id')
        if tid is None or tid == '':
            continue
        try:
            tid_i = int(tid)
        except Exception:
            continue
        x = float(r['x']) if r.get('x') not in (None, '', 'None') else None
        y = float(r['y']) if r.get('y') not in (None, '', 'None') else None
        mag = float(r['mag']) if r.get('mag') not in (None, '', 'None') else 0.0
        frames[frame].append((tid_i, x, y, mag))
        tracks[tid_i].append((frame, x, y, mag))
    return frames, tracks


def color_for_id(tid):
    # deterministic color per id
    r = (tid * 37) % 255
    g = (tid * 79) % 255
    b = (tid * 97) % 255
    return (int(b), int(g), int(r))


def render_video(video_path, out_video_path, frames_index, selected_ids, resize=None, traj_len=30):
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise RuntimeError('Cannot open video: ' + video_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)

    ret, frame = cap.read()
    if not ret:
        cap.release()
        raise RuntimeError('Empty video')

    h0, w0 = frame.shape[:2]
    if resize is not None:
        scale = resize / float(w0)
        w = int(w0 * scale)
        h = int(h0 * scale)
    else:
        w, h = w0, h0
        scale = 1.0

    fourcc = cv2.VideoWriter_fourcc(*'mp4v')
    writer = cv2.VideoWriter(out_video_path, fourcc, fps, (w, h))

    # trajectories store last points per track
    trajs = {tid: deque(maxlen=traj_len) for tid in selected_ids}

    # rewind
    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
    for fi in range(frame_count):
        ret, frame = cap.read()
        if not ret:
            break
        if scale != 1.0:
            vis = cv2.resize(frame, (w, h))
        else:
            vis = frame.copy()
        # draw detections for this frame
        if fi in frames_index:
            for tid, x, y, mag in frames_index[fi]:
                if tid in selected_ids and x is not None and y is not None:
                    cx = int(x * scale)
                    cy = int(y * scale)
                    trajs[tid].append((cx, cy))
        # draw trajectories and last points
        for tid in selected_ids:
            color = color_for_id(tid)
            pts = list(trajs.get(tid, []))
            if len(pts) >= 2:
                for a in range(1, len(pts)):
                    cv2.line(vis, pts[a-1], pts[a], color, 2)
            if len(pts) > 0:
                cv2.circle(vis, pts[-1], 6, color, 2)
                cv2.putText(vis, str(tid), (pts[-1][0]+6, pts[-1][1]-6), cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)
        writer.write(vis)

    writer.release()
    cap.release()


def summarize_tracks(tracks_index, selected_ids, fps):
    summary = []
    for tid in selected_ids:
        pts = tracks_index.get(tid, [])
        if not pts:
            summary.append((tid, 0, 0.0))
            continue
        first_frame = min(p[0] for p in pts)
        last_frame = max(p[0] for p in pts)
        duration = (last_frame - first_frame) / float(fps)
        summary.append((tid, len(pts), duration))
    return summary


def main():
    parser = argparse.ArgumentParser(description='Filtrar tracks e renderizar vídeo das tracks selecionadas')
    parser.add_argument('--video', required=True, help='Vídeo original (usado para visualização)')
    parser.add_argument('--flow-csv', required=True, help='CSV gerado pelo optical-flow (ex: _flow.csv)')
    parser.add_argument('--tracks', required=True, help='Lista de track ids separados por vírgula, ex: 12,13,21')
    parser.add_argument('--out-prefix', required=True, help='Prefixo para arquivos de saída (sem extensão)')
    parser.add_argument('--resize', type=int, default=None, help='Largura usada ao gerar o CSV (ex: 640). Passe para alinhar coordenadas')
    args = parser.parse_args()

    rows = read_flow_csv(args.flow_csv)
    if not rows:
        print('CSV vazio ou não encontrado')
        return
    fieldnames = rows[0].keys()

    ids = [int(x.strip()) for x in args.tracks.split(',') if x.strip()]
    selected = set(ids)

    # filter rows
    filtered = [r for r in rows if r.get('track_id') and r['track_id'].strip() and int(r['track_id']) in selected]
    filtered_csv = args.out_prefix + '_filtered.csv'
    write_filtered_csv(filtered_csv, fieldnames, filtered)

    # build index and render only selected
    frames_index, tracks_index = build_index(rows)
    out_vid = args.out_prefix + '_tracks.mp4'
    render_video(args.video, out_vid, frames_index, selected, resize=args.resize)

    # summary
    cap = cv2.VideoCapture(args.video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    cap.release()
    summary = summarize_tracks(tracks_index, selected, fps)
    sum_path = args.out_prefix + '_tracks_summary.txt'
    with open(sum_path, 'w', encoding='utf-8') as f:
        for tid, count, dur in summary:
            f.write(f"track {tid}: detections={count}, approx_duration_s={dur:.2f}\n")

    print('Wrote filtered CSV:', filtered_csv)
    print('Wrote visualization video:', out_vid)
    print('Wrote summary:', sum_path)

if __name__ == '__main__':
    main()
