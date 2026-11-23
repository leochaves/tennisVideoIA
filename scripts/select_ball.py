"""Seleciona automaticamente a(s) track(s) mais prováveis de serem a bola com base em heurísticas.

Saída:
 - prints ranking de tracks com escores
 - escreve `{out_prefix}_best_tracks.txt` com ids selecionados
 - escreve `{out_prefix}_best_filtered.csv` com apenas as linhas dessas tracks (opcional)

Heurísticas usadas (configuráveis):
 - mean magnitude (`mag`) alta
 - mean speed alta (deslocamento entre frames)
 - compactness: low spread (ball moves in continuous trajectory)
 - persistence: appears in >= min_frames

Uso:
 python scripts/select_ball.py --flow-csv videos/IMG_0060_sample_flow.csv --out-prefix videos/IMG_0060_sample --top 3

Depois de rodar, use `scripts/filter_tracks.py` com os ids selecionados para gerar visualização ou integrar ao pipeline.
"""
import argparse
import csv
import math
from collections import defaultdict


def read_rows(csv_path):
    rows = []
    with open(csv_path, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for r in reader:
            rows.append(r)
    return rows


def analyze_tracks(rows):
    tracks = defaultdict(list)
    for r in rows:
        tid = r.get('track_id')
        if not tid:
            continue
        try:
            tid_i = int(tid)
        except Exception:
            continue
        frame = int(float(r.get('frame',0)))
        x = None if r.get('x') in (None,'','None') else float(r['x'])
        y = None if r.get('y') in (None,'','None') else float(r['y'])
        mag = 0.0
        try:
            mag = float(r.get('mag',0.0))
        except Exception:
            mag = 0.0
        tracks[tid_i].append((frame, x, y, mag))

    stats = {}
    for tid, pts in tracks.items():
        pts_sorted = sorted(pts, key=lambda p: p[0])
        count = len(pts_sorted)
        mags = [p[3] for p in pts_sorted]
        mean_mag = sum(mags)/len(mags) if mags else 0.0
        # compute mean speed (pixels/frame)
        speeds = []
        xs = [p[1] for p in pts_sorted]
        ys = [p[2] for p in pts_sorted]
        prev = None
        for p in pts_sorted:
            if prev is not None and p[1] is not None and prev[1] is not None:
                dx = p[1]-prev[1]
                dy = p[2]-prev[2]
                dt = p[0]-prev[0]
                if dt > 0:
                    speeds.append(math.hypot(dx,dy)/dt)
            prev = p
        mean_speed = sum(speeds)/len(speeds) if speeds else 0.0
        # spread (std dev of positions)
        valid_positions = [(x,y) for x,y in zip(xs,ys) if x is not None]
        if valid_positions:
            mean_x = sum(p[0] for p in valid_positions)/len(valid_positions)
            mean_y = sum(p[1] for p in valid_positions)/len(valid_positions)
            var = sum((p[0]-mean_x)**2 + (p[1]-mean_y)**2 for p in valid_positions)/len(valid_positions)
            spread = math.sqrt(var)
        else:
            spread = 0.0

        stats[tid] = {
            'count': count,
            'mean_mag': mean_mag,
            'mean_speed': mean_speed,
            'spread': spread,
        }
    return stats


def score_tracks(stats, weights=None):
    # normalize each metric across tracks
    tids = list(stats.keys())
    if not tids:
        return []
    counts = [stats[t]['count'] for t in tids]
    mags = [stats[t]['mean_mag'] for t in tids]
    speeds = [stats[t]['mean_speed'] for t in tids]
    spreads = [stats[t]['spread'] for t in tids]

    def norm(arr):
        mn = min(arr)
        mx = max(arr)
        if mx - mn < 1e-6:
            return [0.0 for _ in arr]
        return [(v-mn)/(mx-mn) for v in arr]

    nc = norm(counts)
    nm = norm(mags)
    ns = norm(speeds)
    nd = norm(spreads)

    w = weights or {'mag':0.35, 'speed':0.45, 'count':0.15, 'spread':-0.05}

    scored = []
    for i, tid in enumerate(tids):
        score = w['mag']*nm[i] + w['speed']*ns[i] + w['count']*nc[i] + w['spread']*nd[i]
        scored.append((tid, score, stats[tid]))
    scored.sort(key=lambda x: x[1], reverse=True)
    return scored


def write_best(out_prefix, best_ids):
    path = out_prefix + '_best_tracks.txt'
    with open(path, 'w', encoding='utf-8') as f:
        f.write(','.join(str(x) for x in best_ids))
    return path


def filter_csv_by_ids(rows, ids, out_csv):
    if not rows:
        return None
    fieldnames = rows[0].keys()
    with open(out_csv, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in rows:
            if r.get('track_id') and r['track_id'].strip() and int(r['track_id']) in ids:
                writer.writerow(r)
    return out_csv


def main():
    parser = argparse.ArgumentParser(description='Seleciona automaticamente a(s) track(s) mais prováveis de serem a bola')
    parser.add_argument('--flow-csv', required=True, help='CSV gerado pelo optical flow')
    parser.add_argument('--out-prefix', required=True, help='Prefixo de saída')
    parser.add_argument('--top', type=int, default=1, help='Quantas tracks retornar como candidatas')
    parser.add_argument('--min-count', type=int, default=3, help='Número mínimo de detecções para considerar uma track')
    args = parser.parse_args()

    rows = read_rows(args.flow_csv)
    stats = analyze_tracks(rows)
    # filter by min-count
    stats = {tid:st for tid,st in stats.items() if st['count'] >= args.min_count}
    scored = score_tracks(stats)

    print('Top tracks:')
    for tid, score, st in scored[:args.top]:
        print(f"track {tid}: score={score:.4f}, count={st['count']}, mean_mag={st['mean_mag']:.2f}, mean_speed={st['mean_speed']:.2f}, spread={st['spread']:.1f}")

    best_ids = [tid for tid,_,_ in scored[:args.top]]
    best_path = write_best(args.out_prefix, best_ids)
    print('Wrote best track ids to', best_path)

    out_filtered = args.out_prefix + '_best_filtered.csv'
    filtered_csv = filter_csv_by_ids(rows, set(best_ids), out_filtered)
    if filtered_csv:
        print('Wrote filtered CSV:', filtered_csv)

    print('Done')

if __name__ == '__main__':
    main()
