"""Generate rally segments directly from YOLO detections — no LK tracking needed.

Core idea:
  - The filtered YOLO CSV already has stationary balls removed.
  - Every remaining 'sports ball' detection = ball in motion.
  - Merge detection frames within --max-gap seconds → one rally segment.
  - Classify each segment as: serve / rally / idle.
  - Apply pre/post padding, drop short segments.

Labels:
  serve  — ball rises vertically (toss) then fast horizontal movement.
  rally  — ball crosses the net line at least once.
  idle   — no label conditions match (e.g. warm-up bounce, pick-up).

This runs in seconds (pure CSV math) and scales to hour-long videos.
"""
import argparse
import json
import cv2
import pandas as pd


def get_video_meta(video_path):
    cap = cv2.VideoCapture(video_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 0
    cap.release()
    return fps, total


def classify_segment(seg_balls, fps, net_y, net_band_px, serve_rise_px, serve_toss_sec):
    """Classify a segment as 'serve', 'rally', or 'idle'.

    Rules (checked in priority order):
      1. serve  — ball has a clear upward rise phase (yc decreasing by >= serve_rise_px)
                  within serve_toss_sec seconds, followed by movement away from that position.
      2. rally  — ball crosses the net line (above and below net_y ± net_band_px).
      3. idle   — neither condition met (e.g. the ball bouncing near a baseline, pick-up).
    """
    ycs = seg_balls['yc'].values
    frames = seg_balls['frame'].values

    if len(ycs) < 2:
        return 'idle'

    # ── serve check: look for a local minimum in yc (ball at top of toss) ─────
    # Strategy: find the frame where yc is minimum (highest in image = smallest y).
    # Check if the drop from start to that min >= serve_rise_px and duration <= toss_sec.
    min_idx = int(ycs.argmin())
    if min_idx > 0:  # must not be at the very start
        rise = ycs[0] - ycs[min_idx]          # positive = ball went up (yc decreased)
        rise_frames = frames[min_idx] - frames[0]
        rise_sec = rise_frames / fps
        if rise >= serve_rise_px and rise_sec <= serve_toss_sec:
            return 'serve'

    # ── rally check: ball crosses net ─────────────────────────────────────────
    above = any(y < (net_y - net_band_px) for y in ycs)
    below = any(y > (net_y + net_band_px) for y in ycs)
    if above and below:
        return 'rally'

    return 'idle'


def main():
    p = argparse.ArgumentParser(description='Build rally segments from moving-ball detections (no tracking needed).')
    p.add_argument('video', help='source video (used only to read fps / total frames)')
    p.add_argument('yolo_csv', help='filtered YOLO CSV (stationary balls already removed)')
    p.add_argument('--out', default=None)
    p.add_argument('--max-time', type=float, default=0.0,
                   help='only process detections up to this many seconds (0 = full video). Useful for quick tuning.')
    p.add_argument('--min-conf', type=float, default=0.30, help='min YOLO confidence to use (default 0.30)')
    p.add_argument('--max-gap', type=float, default=1.0,
                   help='max gap (s) between detections to stay in the same rally (default 1.0)')
    p.add_argument('--min-duration', type=float, default=1.0,
                   help='min rally duration (s) to keep (default 1.0)')
    p.add_argument('--min-disp', type=float, default=80.0,
                   help='min spatial displacement (px) required across detections in a segment '
                        'to consider the ball in play (default 80). Filters court balls that '
                        'YOLO re-detects non-consecutively at the same position.')
    p.add_argument('--pre', type=float, default=1.0, help='seconds to prepend to each segment (default 1.0)')
    p.add_argument('--post', type=float, default=1.0, help='seconds to append to each segment (default 1.0)')
    # Net / classification options
    p.add_argument('--require-net', action='store_true',
                   help='only keep segments where the ball crosses the net line at least once')
    p.add_argument('--net-fraction', type=float, default=0.48,
                   help='vertical fraction (0-1) of image height for net position (default 0.48)')
    p.add_argument('--net-y', type=float, default=None,
                   help='explicit pixel y of net (overrides --net-fraction)')
    p.add_argument('--net-band', type=float, default=0.10,
                   help='fraction of height as tolerance band around net line (default 0.10)')
    # Serve detection
    p.add_argument('--serve-rise-px', type=float, default=80.0,
                   help='min vertical rise (px, upward = yc decreasing) in a segment to flag as serve toss (default 80)')
    p.add_argument('--serve-toss-sec', type=float, default=1.5,
                   help='max duration (s) of the rising phase to still be a toss — not a lob (default 1.5)')
    args = p.parse_args()

    fps, total_frames = get_video_meta(args.video)
    print(f'Video: fps={fps:.2f}  total_frames={total_frames}')

    df = pd.read_csv(args.yolo_csv)
    balls = df[(df['class'] == 'sports ball') & (df['conf'] >= args.min_conf)].copy()
    if args.max_time > 0:
        balls = balls[balls['time'] <= args.max_time]
        total_frames = min(total_frames, int(args.max_time * fps))
        print(f'Limiting to first {args.max_time}s ({total_frames} frames)')
    if balls.empty:
        print('No moving ball detections found after confidence filter.')
        return

    active_frames = sorted(balls['frame'].astype(int).unique().tolist())
    print(f'Moving-ball frames: {len(active_frames)}')

    # ── merge into segments ────────────────────────────────────────────────
    max_gap_f = int(args.max_gap * fps)
    raw_segments = []
    s = active_frames[0]
    e = active_frames[0]
    for f in active_frames[1:]:
        if f - e <= max_gap_f:
            e = f
        else:
            raw_segments.append((s, e))
            s = f
            e = f
    raw_segments.append((s, e))
    print(f'Raw segments (before padding/filter): {len(raw_segments)}')

    # ── compute net_y (always — used for rally classification) ───────────────
    cap = cv2.VideoCapture(args.video)
    img_h = cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 480
    cap.release()
    if args.net_y is not None:
        net_y = args.net_y
    else:
        net_y = args.net_fraction * img_h
    net_band_px = args.net_band * img_h
    print(f'Net line at y={net_y:.1f}  band=±{net_band_px:.1f}px')

    # ── pad, filter duration, optional net-crossing ───────────────────────
    pre_f = int(args.pre * fps)
    post_f = int(args.post * fps)
    min_dur_f = int(args.min_duration * fps)

    out_segs = []
    for (s, e) in raw_segments:
        # ── displacement check: ball must span min_disp pixels in this window ──
        if args.min_disp > 0:
            seg_balls = balls[(balls['frame'] >= s) & (balls['frame'] <= e)]
            if not seg_balls.empty:
                xspan = seg_balls['xc'].max() - seg_balls['xc'].min()
                yspan = seg_balls['yc'].max() - seg_balls['yc'].min()
                if max(xspan, yspan) < args.min_disp:
                    continue  # detections clustered in one spot → ball on court, not in play

        seg_balls = balls[(balls['frame'] >= s) & (balls['frame'] <= e)].sort_values('frame')

        # check net-crossing filter (optional)
        if args.require_net:
            ycs = seg_balls['yc'].values
            if len(ycs) < 2:
                continue
            above = any(y < (net_y - net_band_px) for y in ycs)
            below = any(y > (net_y + net_band_px) for y in ycs)
            if not (above and below):
                continue

        # ── classify behaviour ────────────────────────────────────────────
        label = classify_segment(seg_balls, fps, net_y, net_band_px,
                                 args.serve_rise_px, args.serve_toss_sec)

        s2 = max(0, s - pre_f)
        e2 = min(total_frames - 1, e + post_f) if total_frames else e + post_f
        if (e2 - s2 + 1) >= min_dur_f:
            out_segs.append({
                'start_frame': int(s2),
                'end_frame': int(e2),
                'start_time': round(s2 / fps, 3),
                'end_time': round(e2 / fps, 3),
                'label': label,
            })

    # merge overlapping padded segments (keep more specific label)
    LABEL_PRIORITY = {'serve': 2, 'rally': 1, 'idle': 0}
    merged_segs = []
    for seg in out_segs:
        if merged_segs and seg['start_frame'] <= merged_segs[-1]['end_frame']:
            merged_segs[-1]['end_frame'] = max(merged_segs[-1]['end_frame'], seg['end_frame'])
            merged_segs[-1]['end_time'] = round(merged_segs[-1]['end_frame'] / fps, 3)
            # keep the higher-priority label
            if LABEL_PRIORITY.get(seg['label'], 0) > LABEL_PRIORITY.get(merged_segs[-1]['label'], 0):
                merged_segs[-1]['label'] = seg['label']
        else:
            merged_segs.append(seg)
    out_segs = merged_segs

    print(f'Final segments: {len(out_segs)}')
    total_play = sum(s['end_time'] - s['start_time'] for s in out_segs)
    print(f'Total play time: {total_play:.1f}s  ({total_play/60:.1f} min)')
    label_counts = {}
    for i, seg in enumerate(out_segs):
        dur = seg['end_time'] - seg['start_time']
        lbl = seg.get('label', '?')
        label_counts[lbl] = label_counts.get(lbl, 0) + 1
        print(f'  [{i+1:3d}] {seg["start_time"]:7.2f}s – {seg["end_time"]:7.2f}s  ({dur:.1f}s)  [{lbl}]')
    print('Label summary:', '  '.join(f'{k}={v}' for k, v in sorted(label_counts.items())))

    out_path = args.out or args.video.rsplit('.', 1)[0] + '_activity_segments.json'
    with open(out_path, 'w', encoding='utf8') as f:
        json.dump({'video': args.video, 'fps': fps, 'segments': out_segs}, f, indent=2)
    print('Wrote', out_path)


if __name__ == '__main__':
    main()
