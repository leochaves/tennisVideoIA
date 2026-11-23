"""Summarize YOLO detections CSV and produce ball-detection segments.

Outputs:
 - {out_prefix}_yolo_segments.csv  (start_time,end_time,frames,count,peak_conf)

Usage:
  python scripts/analyze_yolo.py videos/IMG_0060_sample_yolo.csv --conf 0.4 --max-gap 3
"""
import argparse
import csv
import os


def load_detections(csv_path, class_filter='sports ball'):
    dets = []
    with open(csv_path, newline='', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for r in reader:
            cls = r['class'].strip().lower()
            if class_filter is None or class_filter in cls:
                dets.append({
                    'time': float(r['time']),
                    'frame': int(float(r['frame'])),
                    'conf': float(r['conf']),
                })
    return dets


def cluster_detections(dets, conf_thr=0.4, max_gap=3):
    if not dets:
        return []
    # sort by frame
    dets = sorted(dets, key=lambda x: x['frame'])
    segments = []
    cur = None
    for d in dets:
        if d['conf'] < conf_thr:
            continue
        if cur is None:
            cur = {
                'start_frame': d['frame'],
                'end_frame': d['frame'],
                'start_time': d['time'],
                'end_time': d['time'],
                'count': 1,
                'peak_conf': d['conf']
            }
            last_frame = d['frame']
            continue
        if d['frame'] - last_frame <= max_gap:
            # extend
            cur['end_frame'] = d['frame']
            cur['end_time'] = d['time']
            cur['count'] += 1
            if d['conf'] > cur['peak_conf']:
                cur['peak_conf'] = d['conf']
            last_frame = d['frame']
        else:
            segments.append(cur)
            cur = {
                'start_frame': d['frame'],
                'end_frame': d['frame'],
                'start_time': d['time'],
                'end_time': d['time'],
                'count': 1,
                'peak_conf': d['conf']
            }
            last_frame = d['frame']
    if cur is not None:
        segments.append(cur)
    return segments


def write_segments(segments, out_path):
    with open(out_path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(['start_time','end_time','start_frame','end_frame','count','peak_conf'])
        for s in segments:
            writer.writerow([s['start_time'], s['end_time'], s['start_frame'], s['end_frame'], s['count'], s['peak_conf']])


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('csv', help='YOLO detections CSV')
    parser.add_argument('--conf', type=float, default=0.4, help='confidence threshold')
    parser.add_argument('--max-gap', type=int, default=3, help='max frame gap to join detections')
    parser.add_argument('--out-prefix', default=None)
    args = parser.parse_args()

    csv_path = args.csv
    if args.out_prefix is None:
        base = os.path.splitext(os.path.basename(csv_path))[0]
        out_prefix = os.path.join(os.path.dirname(csv_path), base)
    else:
        out_prefix = args.out_prefix
    out_path = out_prefix + '_yolo_segments.csv'

    dets = load_detections(csv_path, class_filter='sports ball')
    segments = cluster_detections(dets, conf_thr=args.conf, max_gap=args.max_gap)
    write_segments(segments, out_path)
    print('Wrote segments:', out_path)
    print('Segments found:', len(segments))
    for s in segments:
        print(f"{s['start_time']:.3f}-{s['end_time']:.3f}s frames {s['start_frame']}->{s['end_frame']} count={s['count']} peak={s['peak_conf']:.3f}")
