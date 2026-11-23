"""Seed + Lucas-Kanade tracker: read YOLO CSV seeds, run LK tracker forward to fill tracks,
compute per-frame velocities and emit "ball-in-play" segments based on velocity thresholds.
"""
import argparse
import json
from collections import defaultdict
import math

import cv2
import numpy as np
import pandas as pd


def load_frames(video_path):
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise RuntimeError(f"Cannot open video: {video_path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    frames_color = []
    frames_gray = []
    while True:
        ret, frm = cap.read()
        if not ret:
            break
        frames_color.append(frm)
        frames_gray.append(cv2.cvtColor(frm, cv2.COLOR_BGR2GRAY))
    cap.release()
    return frames_color, frames_gray, fps


def build_seeds(df, min_conf=0.15):
    dfb = df[df['class'] == 'sports ball']
    dfb = dfb[dfb['conf'] >= min_conf]
    seeds = defaultdict(list)
    for ix, r in dfb.iterrows():
        seeds[int(r['frame'])].append({'xc': float(r['xc']), 'yc': float(r['yc']), 'conf': float(r['conf']), 'w': float(r['w']), 'h': float(r['h']), 'idx': int(ix)})
    return seeds


def run_tracking(frames_gray, seeds, winSize=(21,21), maxLevel=2, skip_frames=1, max_track_frames=None, roi_size=128):
    """
    Run LK tracking from seeds with simple speedups:
    - `skip_frames`: process every N-th frame when advancing (frame subsampling)
    - `max_track_frames`: maximum length (in frames) to track from a seed
    - `roi_size`: crop a small window around the previous point to run LK (faster)
    """
    lk_params = dict(winSize=winSize, maxLevel=maxLevel,
                     criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 20, 0.03))
    n_frames = len(frames_gray)
    tracks = []
    half = max(8, roi_size // 2)
    for start_frame in sorted(seeds.keys()):
        for s in seeds[start_frame]:
            pt = np.array([[s['xc'], s['yc']]], dtype=np.float32)
            track = {'start': start_frame, 'points': [(start_frame, float(s['xc']), float(s['yc']))], 'seed_conf': s['conf']}
            prev_gray = frames_gray[start_frame]
            prev_pt = pt
            last_frame = start_frame
            f = start_frame + skip_frames
            while f < n_frames:
                # crop small ROI around prev point in both prev_gray and next_gray
                x = int(round(prev_pt[0][0]))
                y = int(round(prev_pt[0][1]))
                y0 = max(0, y - half)
                y1 = min(prev_gray.shape[0], y + half)
                x0 = max(0, x - half)
                x1 = min(prev_gray.shape[1], x + half)

                prev_crop = prev_gray[y0:y1, x0:x1]
                next_gray = frames_gray[f]
                # ensure same crop bounds in next frame (clamp)
                ny0 = max(0, y - half)
                ny1 = min(next_gray.shape[0], y + half)
                nx0 = max(0, x - half)
                nx1 = min(next_gray.shape[1], x + half)
                next_crop = next_gray[ny0:ny1, nx0:nx1]

                # localize point inside crop
                local_pt = np.array([[prev_pt[0][0] - x0, prev_pt[0][1] - y0]], dtype=np.float32)
                try:
                    next_pt_local, st, err = cv2.calcOpticalFlowPyrLK(prev_crop, next_crop, local_pt, None, **lk_params)
                except Exception:
                    break
                if next_pt_local is None or st is None or st[0][0] == 0:
                    break
                # convert back to global coords
                nx = float(next_pt_local[0][0] + nx0)
                ny = float(next_pt_local[0][1] + ny0)
                track['points'].append((f, nx, ny))
                prev_gray = next_gray
                prev_pt = np.array([[nx, ny]], dtype=np.float32)
                last_frame = f
                # stop if we reached maximum track length
                if max_track_frames is not None and (last_frame - start_frame) >= max_track_frames:
                    break
                f += skip_frames
            tracks.append(track)
    return tracks


def compute_velocities(tracks):
    # returns dict frame->max_speed among tracks at that frame
    speeds_by_frame = defaultdict(list)
    for t in tracks:
        pts = t['points']
        for i in range(1, len(pts)):
            f0, x0, y0 = pts[i - 1]
            f1, x1, y1 = pts[i]
            # speed in px/frame
            v = math.hypot(x1 - x0, y1 - y0)
            speeds_by_frame[f1].append(v)
    max_speed = {}
    for f, vs in speeds_by_frame.items():
        max_speed[f] = max(vs)
    return max_speed


def segments_from_speeds(max_speed, n_frames, fps, v_thresh=3.0, N_consec=3, M_consec=4, pre_sec=0.4, post_sec=0.4, min_seg_s=0.5):
    is_moving = [False] * n_frames
    for f in range(n_frames):
        is_moving[f] = max_speed.get(f, 0.0) >= v_thresh

    # require N_consec true to start, require M_consec false to end
    segments = []
    f = 0
    while f < n_frames:
        # look for start
        if is_moving[f]:
            # check run length
            run = 1
            while f + run < n_frames and is_moving[f + run]:
                run += 1
            if run >= N_consec:
                start = f
                # find end with M_consec false
                g = f + run
                while g < n_frames:
                    # if we see M_consec falses in a row, break
                    k = 0
                    while g + k < n_frames and not is_moving[g + k] and k < M_consec:
                        k += 1
                    if k >= M_consec:
                        end = g - 1
                        break
                    # otherwise advance one
                    g += 1
                else:
                    end = n_frames - 1
                segments.append((start, end))
                f = end + 1
                continue
            else:
                f += run
                continue
        f += 1

    # merge gaps < 0.3s
    merged = []
    gap_frames = int(0.3 * fps)
    for s, e in segments:
        if not merged:
            merged.append([s, e])
        else:
            if s - merged[-1][1] <= gap_frames:
                merged[-1][1] = e
            else:
                merged.append([s, e])

    # pad (pre/post) and drop short
    out = []
    pre_frames = int(pre_sec * fps)
    post_frames = int(post_sec * fps)
    min_seg_frames = int(min_seg_s * fps)
    for s, e in merged:
        s2 = max(0, s - pre_frames)
        e2 = min(n_frames - 1, e + post_frames)
        if e2 - s2 + 1 >= min_seg_frames:
            out.append((s2, e2))
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument('video')
    p.add_argument('yolo_csv')
    p.add_argument('--out', default=None)
    p.add_argument('--v_thresh', type=float, default=3.0)
    p.add_argument('--N_consec', type=int, default=3)
    p.add_argument('--M_consec', type=int, default=4)
    p.add_argument('--pre', type=float, default=0.4, help='seconds to prepend to each segment')
    p.add_argument('--post', type=float, default=0.4, help='seconds to append to each segment')
    p.add_argument('--min_conf', type=float, default=0.15)
    p.add_argument('--skip-frames', type=int, default=1, help='process every N-th frame during tracking (speedup)')
    p.add_argument('--max-track-sec', type=float, default=0.0, help='max seconds to track from a seed (0 = unlimited)')
    p.add_argument('--roi-size', type=int, default=128, help='size of ROI window (pixels) used for LK around point')
    # net-crossing options
    p.add_argument('--net-fraction', type=float, default=0.48, help='vertical fraction (0..1) of image height where the net is located')
    p.add_argument('--net-y', type=float, default=None, help='explicit pixel y-coordinate of the net (overrides net-fraction)')
    p.add_argument('--net-window', type=float, default=1.0, help='seconds before/after net event to mark as in-play')
    p.add_argument('--net-mode', choices=['cross', 'above'], default='cross', help='how to consider a net event: cross (crossing the line) or above (point goes above net)')
    args = p.parse_args()

    print('Loading frames...')
    frames_color, frames_gray, fps = load_frames(args.video)
    n_frames = len(frames_gray)
    print(f'Frames: {n_frames}, fps: {fps:.2f}')

    df = pd.read_csv(args.yolo_csv)
    seeds = build_seeds(df, min_conf=args.min_conf)
    print(f'Seed frames: {len(seeds)}')

    print('Running LK tracking from seeds...')
    max_track_frames = None
    if args.max_track_sec and args.max_track_sec > 0.0:
        max_track_frames = int(args.max_track_sec * fps)
    tracks = run_tracking(frames_gray, seeds, skip_frames=args.skip_frames, max_track_frames=max_track_frames, roi_size=args.roi_size)
    print(f'Built {len(tracks)} tracks')

    max_speed = compute_velocities(tracks)
    # optionally augment with net-crossing events: set frames near net events as "moving"
    max_speed2 = dict(max_speed)
    net_events = []
    if args.net_y is not None:
        net_y = float(args.net_y)
    else:
        # use image height from first frame
        if len(frames_gray) > 0:
            h = frames_gray[0].shape[0]
            net_y = args.net_fraction * h
        else:
            net_y = args.net_fraction * 480.0

    net_window_frames = int(args.net_window * fps)
    if args.net_window <= 0:
        net_window_frames = 0

    if args.net_window > 0:
        for t in tracks:
            pts = t.get('points', [])
            for i in range(1, len(pts)):
                f0, x0, y0 = pts[i - 1]
                f1, x1, y1 = pts[i]
                if args.net_mode == 'cross':
                    # crossing if signs differ
                    if (y0 - net_y) * (y1 - net_y) < 0:
                        net_events.append(f1)
                else:  # above
                    if y1 <= net_y:
                        net_events.append(f1)

    # mark frames near net events as moving by raising their speed to at least v_thresh
    for ev in net_events:
        for ff in range(max(0, ev - net_window_frames), min(n_frames, ev + net_window_frames + 1)):
            max_speed2[ff] = max(max_speed2.get(ff, 0.0), args.v_thresh)

    segs = segments_from_speeds(max_speed2, n_frames, fps, v_thresh=args.v_thresh, N_consec=args.N_consec, M_consec=args.M_consec, pre_sec=args.pre, post_sec=args.post)

    # format as times
    segments_out = []
    for s, e in segs:
        segments_out.append({'start_frame': int(s), 'end_frame': int(e), 'start_time': s / fps, 'end_time': e / fps})

    out_path = args.out or args.yolo_csv.replace('.csv', '_segments.json')
    with open(out_path, 'w', encoding='utf8') as f:
        json.dump({'video': args.video, 'fps': fps, 'segments': segments_out}, f, indent=2)

    print('Wrote segments:', out_path)


if __name__ == '__main__':
    main()
