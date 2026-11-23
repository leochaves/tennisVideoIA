"""Detect fast small blobs via frame-differencing and simple centroid tracking.

Outputs:
 - {out_prefix}_blobs.csv  (track_id,start_frame,end_frame,max_speed,peak_frame,peak_x,peak_y)
 - {out_prefix}_blobs.mp4  (annotated video)

Usage:
  python scripts/detect_fast_blobs.py videos/IMG_0060_sample.MOV --out-prefix videos/IMG_0060_sample_blobs --resize 640 --top 8
"""
import argparse
import cv2
import math
import csv
import os
from collections import deque, defaultdict


def run(input_path, out_prefix, resize=None, thresh=25, min_area=12, max_gap=3, top=8):
    cap = cv2.VideoCapture(input_path)
    if not cap.isOpened():
        raise RuntimeError('cannot open video')
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0

    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    if resize:
        scale = resize / max(w, h)
        ow = int(w * scale)
        oh = int(h * scale)
    else:
        ow, oh = w, h

    out_csv = out_prefix + '_blobs.csv'
    out_video = out_prefix + '_blobs.mp4'

    fourcc = cv2.VideoWriter_fourcc(*'mp4v')
    writer = cv2.VideoWriter(out_video, fourcc, fps, (ow, oh))

    prev_gray = None
    frame_idx = 0

    # simple tracks: dict track_id -> last_centroid, last_frame, frames, centroids, max_speed
    tracks = {}
    next_id = 1

    # allow short gaps
    active = {}

    while True:
        ret, frame = cap.read()
        if not ret:
            break
        if resize:
            frame = cv2.resize(frame, (ow, oh))
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        gray = cv2.GaussianBlur(gray, (5,5), 0)

        if prev_gray is None:
            prev_gray = gray
            frame_idx += 1
            writer.write(frame)
            continue

        diff = cv2.absdiff(gray, prev_gray)
        _, m = cv2.threshold(diff, thresh, 255, cv2.THRESH_BINARY)
        # morphology
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3,3)))
        contours, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        detections = []
        for c in contours:
            area = cv2.contourArea(c)
            if area < min_area:
                continue
            x,y,wc,hc = cv2.boundingRect(c)
            cx = x + wc/2
            cy = y + hc/2
            detections.append((cx, cy, area, (x,y,wc,hc)))

        # match detections to active tracks by nearest centroid
        used = set()
        for tid, info in list(active.items()):
            last_cx, last_cy = info['centroid']
            best_i = None
            best_d = None
            for i,det in enumerate(detections):
                if i in used: continue
                cx,cy,area,box = det
                d = math.hypot(cx-last_cx, cy-last_cy)
                if best_d is None or d < best_d:
                    best_d = d
                    best_i = i
            # threshold for association (pixels)
            if best_i is not None and best_d < 60:
                cx,cy,area,box = detections[best_i]
                used.add(best_i)
                # compute speed px/s
                dt = (frame_idx - info['last_frame'])/fps if frame_idx!=info['last_frame'] else 1.0/fps
                speed = math.hypot(cx-info['centroid'][0], cy-info['centroid'][1]) / dt
                info['centroid'] = (cx,cy)
                info['last_frame'] = frame_idx
                info['frames'].append(frame_idx)
                info['centroids'].append((cx,cy))
                info['speeds'].append(speed)
                tracks[tid] = info
            else:
                # increase gap
                if frame_idx - info['last_frame'] > max_gap:
                    del active[tid]

        # create new tracks for unmatched detections
        for i,det in enumerate(detections):
            if i in used: continue
            cx,cy,area,box = det
            tid = next_id
            next_id += 1
            info = {'centroid':(cx,cy), 'last_frame':frame_idx, 'frames':[frame_idx], 'centroids':[(cx,cy)], 'speeds':[], 'boxes':[box]}
            active[tid] = info
            tracks[tid] = info

        # draw
        vis = frame.copy()
        for tid, info in tracks.items():
            # skip very short tracks
            if not info['frames']: continue
            cx,cy = info['centroid']
            cf = info['last_frame']
            color = (0,255,255) if tid in active else (128,128,128)
            cv2.circle(vis, (int(cx),int(cy)), 6, color, -1)
            cv2.putText(vis, str(tid), (int(cx)+6,int(cy)-6), cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1)
        # overlay mask small
        maskc = cv2.cvtColor(m, cv2.COLOR_GRAY2BGR)
        overlay = cv2.addWeighted(vis, 0.8, maskc, 0.2, 0)
        writer.write(overlay)

        prev_gray = gray
        frame_idx += 1

    cap.release()
    writer.release()

    # score tracks by max speed
    scored = []
    for tid, info in tracks.items():
        max_speed = max(info['speeds']) if info['speeds'] else 0.0
        duration = len(set(info['frames']))
        scored.append((max_speed, tid, info))
    scored.sort(reverse=True, key=lambda x: x[0])

    out_txt = out_prefix + '_blobs_top.txt'
    with open(out_txt, 'w', encoding='utf-8') as f:
        for s,tid,info in scored[:top]:
            f.write(f"{tid}\n")

    out_csv = out_prefix + '_blobs.csv'
    with open(out_csv, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(['track','start_frame','end_frame','max_speed','peak_frame','peak_x','peak_y'])
        for max_speed, tid, info in scored:
            if not info['frames']:
                continue
            peak = 0.0
            peak_idx = None
            for i,speed in enumerate(info['speeds']):
                if speed > peak:
                    peak = speed
                    peak_idx = i
            peak_frame = info['frames'][peak_idx] if peak_idx is not None else info['frames'][0]
            peak_x, peak_y = info['centroids'][peak_idx] if peak_idx is not None else info['centroids'][0]
            writer.writerow([tid, info['frames'][0], info['frames'][-1], max_speed, peak_frame, peak_x, peak_y])

    return out_csv, out_video, out_txt


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('input')
    parser.add_argument('--out-prefix', default=None)
    parser.add_argument('--resize', type=int, default=640)
    parser.add_argument('--thresh', type=int, default=25)
    parser.add_argument('--min-area', type=int, default=12)
    parser.add_argument('--max-gap', type=int, default=3)
    parser.add_argument('--top', type=int, default=8)
    args = parser.parse_args()

    if args.out_prefix is None:
        base = os.path.splitext(os.path.basename(args.input))[0]
        args.out_prefix = os.path.join(os.path.dirname(args.input), base)

    print('Running fast-blob detector...')
    out_csv, out_video, out_txt = run(args.input, args.out_prefix, resize=args.resize, thresh=args.thresh, min_area=args.min_area, max_gap=args.max_gap, top=args.top)
    print('CSV:', out_csv)
    print('Video:', out_video)
    print('Top list:', out_txt)
