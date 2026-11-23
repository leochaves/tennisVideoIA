import argparse
import math
import pandas as pd


def euclid(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def build_tracks(dets_by_frame, max_move, max_frame_gap=1):
    tracks = []
    # Each track: list of (frame, idx, xc, yc)
    for frame in sorted(dets_by_frame.keys()):
        dets = dets_by_frame[frame]
        for det in dets:
            assigned = False
            # try to find a track whose last frame is within max_frame_gap and close enough
            candidates = []
            for t in tracks:
                last_frame, last_idx, last_xc, last_yc = t[-1]
                if 0 < frame - last_frame <= max_frame_gap:
                    dist = euclid((last_xc, last_yc), (det['xc'], det['yc']))
                    if dist <= max_move:
                        candidates.append((dist, t))
            if candidates:
                # attach to nearest candidate
                candidates.sort(key=lambda x: x[0])
                candidates[0][1].append((frame, det['index'], det['xc'], det['yc']))
                assigned = True
            if not assigned:
                # start new track
                tracks.append([(frame, det['index'], det['xc'], det['yc'])])
    return tracks


def detect_stationary_tracks(tracks, max_total_move, min_frames):
    stationary_indices = set()
    for t in tracks:
        if len(t) < min_frames:
            continue
        # Use bounding-box span of the track (max displacement in x or y).
        # This avoids falsely removing a ball that went and came back (first→last ≈ 0).
        xs = [p[2] for p in t]
        ys = [p[3] for p in t]
        span = max(max(xs) - min(xs), max(ys) - min(ys))
        if span <= max_total_move:
            for entry in t:
                stationary_indices.add(entry[1])
    return stationary_indices


def main():
    p = argparse.ArgumentParser()
    p.add_argument("input_csv", help="YOLO CSV (time,frame,class,conf,xc,yc,w,h)")
    p.add_argument("--out", default=None, help="output filtered CSV path")
    p.add_argument("--max-move", type=float, default=8.0, help="max pixels per-frame to consider same object")
    p.add_argument("--max-total-move", type=float, default=8.0, help="max total displacement to call stationary")
    p.add_argument("--min-frames", type=int, default=5, help="minimum track length (frames) to consider stationary")
    p.add_argument("--frame-step", type=int, default=0,
                   help="frame stride used during YOLO detection (0 = auto-detect from CSV)")
    args = p.parse_args()

    df = pd.read_csv(args.input_csv)
    if 'class' not in df.columns:
        print('CSV does not contain "class" column')
        return

    # keep other classes untouched; only analyze sports ball rows
    mask_ball = df['class'] == 'sports ball'
    balls = df[mask_ball].copy()
    if balls.empty:
        print('No sports ball rows found')
        out = args.out or args.input_csv.replace('.csv', '_filtered.csv')
        df.to_csv(out, index=False)
        print('Wrote', out)
        return

    # prepare detections grouped by frame
    dets_by_frame = {}
    for ix, row in balls.iterrows():
        frame = int(row['frame'])
        entry = {'index': ix, 'xc': float(row['xc']), 'yc': float(row['yc']), 'conf': float(row['conf'])}
        dets_by_frame.setdefault(frame, []).append(entry)

    # auto-detect frame step from CSV if not provided
    frame_step = args.frame_step
    if frame_step <= 0:
        sorted_frames = sorted(dets_by_frame.keys())
        if len(sorted_frames) >= 2:
            gaps = [sorted_frames[i+1] - sorted_frames[i] for i in range(min(20, len(sorted_frames)-1))]
            frame_step = max(1, int(sorted(gaps)[len(gaps)//2]))  # median gap
        else:
            frame_step = 1
        print(f'Auto-detected frame step: {frame_step}')

    tracks = build_tracks(dets_by_frame, args.max_move, max_frame_gap=frame_step)
    stationary_idx = detect_stationary_tracks(tracks, args.max_total_move, args.min_frames)

    print(f"Total sports-ball detections: {len(balls)}")
    print(f"Detected stationary detections (to remove): {len(stationary_idx)}")
    # drop stationary rows
    if stationary_idx:
        filtered = df.drop(index=list(stationary_idx))
    else:
        filtered = df

    out = args.out or args.input_csv.replace('.csv', '_filtered.csv')
    filtered.to_csv(out, index=False)
    print('Wrote', out)


if __name__ == '__main__':
    main()
