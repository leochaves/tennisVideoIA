"""Select tracks with highest peak optical-flow magnitude (fast-moving objects).

Outputs:
 - {out_prefix}_fast_tracks.txt  (one track id per line)
 - prints top-N tracks with scores

Usage:
  python scripts/select_fast_tracks.py videos/IMG_0060_sample_flow.csv --top 6 --out-prefix videos/IMG_0060_sample
"""
import argparse
import csv
import os
from collections import defaultdict


def analyze_flow(csv_path):
    tracks = defaultdict(lambda: {'frames':[], 'times':[], 'xs':[], 'ys':[], 'mags':[]})
    with open(csv_path, newline='', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for r in reader:
            tid = int(float(r['track_id']))
            frame = int(float(r['frame']))
            t = float(r['time'])
            x = float(r['x'])
            y = float(r['y'])
            mag = float(r['mag'])
            d = tracks[tid]
            d['frames'].append(frame)
            d['times'].append(t)
            d['xs'].append(x)
            d['ys'].append(y)
            d['mags'].append(mag)
    return tracks


def score_track(d):
    if not d['mags']:
        return 0.0
    max_mag = max(d['mags'])
    mean_mag = sum(d['mags'])/len(d['mags'])
    duration = len(set(d['frames']))
    spread_x = max(d['xs']) - min(d['xs']) if d['xs'] else 0.0
    spread_y = max(d['ys']) - min(d['ys']) if d['ys'] else 0.0
    spread_area = (spread_x * spread_y)
    # score: prioritize high peak magnitude, penalize long-lived tracks and wide spread
    score = max_mag * (1.0 + mean_mag) / (1.0 + duration/3.0) / (1.0 + spread_area/5000.0)
    return score


def select_top(tracks, top=6):
    scored = []
    for tid, d in tracks.items():
        sc = score_track(d)
        scored.append((sc, tid, d))
    scored.sort(reverse=True, key=lambda x: x[0])
    return scored[:top]


def write_track_list(tids, out_path):
    with open(out_path, 'w', encoding='utf-8') as f:
        for tid in tids:
            f.write(str(tid) + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('flow_csv', help='optical flow CSV')
    parser.add_argument('--top', type=int, default=6)
    parser.add_argument('--out-prefix', default=None)
    args = parser.parse_args()

    flow_csv = args.flow_csv
    if args.out_prefix is None:
        base = os.path.splitext(os.path.basename(flow_csv))[0]
        out_prefix = os.path.join(os.path.dirname(flow_csv), base)
    else:
        out_prefix = args.out_prefix

    tracks = analyze_flow(flow_csv)
    selected = select_top(tracks, top=args.top)
    out_txt = out_prefix + '_fast_tracks.txt'
    tids = [tid for (_s, tid, _d) in selected]
    write_track_list(tids, out_txt)
    print('Wrote fast-track ids:', out_txt)
    print('Top tracks:')
    for sc, tid, d in selected:
        print(f'track {tid}: score={sc:.4f} max={max(d["mags"]):.3f} mean={sum(d["mags"])/len(d["mags"]):.3f} dur={len(set(d["frames"]))} spread_x={max(d["xs"]) - min(d["xs"]):.1f} spread_y={max(d["ys"]) - min(d["ys"]):.1f}')
