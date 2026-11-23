"""Detecta possíveis trajetórias usando Optical Flow e gera CSV + vídeo de visualização.

Saídas:
 - {out_prefix}_flow.csv  (frame_time, frame_idx, track_id, x, y, mag)
 - {out_prefix}_flow.mp4  (vídeo com detecções e trajetórias sobrepostas)
 - {out_prefix}_no_ball_segments.csv (intervalos sem detecções longos)

Uso:
  python scripts/ball_flow.py input.mp4 --out-prefix ./videos/IMG_0060_sample --resize 640 --flow-thresh 2.0 --min-area 3 --max-area 400 --max-link-dist 50
"""
import argparse
import cv2
import numpy as np
import os
import csv
from tqdm import tqdm


def run_flow(input_path, out_prefix=None, resize_width=None, flow_thresh=2.0, min_area=3, max_area=400, max_link_dist=50, max_inactive=10):
    cap = cv2.VideoCapture(input_path)
    if not cap.isOpened():
        raise RuntimeError('Cannot open video: ' + input_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)

    if out_prefix is None:
        base = os.path.splitext(os.path.basename(input_path))[0]
        out_prefix = os.path.join(os.path.dirname(input_path), base)

    csv_path = out_prefix + '_flow.csv'
    vid_path = out_prefix + '_flow.mp4'

    ret, frame = cap.read()
    if not ret:
        raise RuntimeError('Empty video')

    h0, w0 = frame.shape[:2]
    if resize_width is not None:
        scale = resize_width / float(w0)
        w = int(w0 * scale)
        h = int(h0 * scale)
    else:
        w, h = w0, h0
        scale = 1.0

    fourcc = cv2.VideoWriter_fourcc(*'mp4v')
    writer = cv2.VideoWriter(vid_path, fourcc, fps, (w, h))

    prev_gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    if scale != 1.0:
        prev_gray = cv2.resize(prev_gray, (w, h))

    # tracks: dict id -> {'last_pos':(x,y), 'last_frame':i, 'positions':[(frame,x,y)], 'inactive':0}
    tracks = {}
    next_track_id = 1

    csv_file = open(csv_path, 'w', newline='')
    writer_csv = csv.writer(csv_file)
    writer_csv.writerow(['time','frame','track_id','x','y','mag'])

    traj_color = (0,255,0)
    detect_color = (0,0,255)

    for i in tqdm(range(1, frame_count), desc='Optical flow', unit='frame'):
        ret, frame = cap.read()
        if not ret:
            break
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        if scale != 1.0:
            gray = cv2.resize(gray, (w, h))
            vis_frame = cv2.resize(frame, (w, h))
        else:
            vis_frame = frame.copy()

        flow = cv2.calcOpticalFlowFarneback(prev_gray, gray, None,
                                            pyr_scale=0.5, levels=3, winsize=15,
                                            iterations=3, poly_n=5, poly_sigma=1.2, flags=0)
        mag, ang = cv2.cartToPolar(flow[...,0], flow[...,1])

        # threshold magnitude
        mask = (mag > flow_thresh).astype('uint8') * 255
        # morphology to clean
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3,3))
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        detections = []  # (x,y,area,mag_mean)
        for cnt in contours:
            area = cv2.contourArea(cnt)
            if area < min_area or area > max_area:
                continue
            M = cv2.moments(cnt)
            if M['m00'] == 0:
                continue
            cx = int(M['m10']/M['m00'])
            cy = int(M['m01']/M['m00'])
            # mean mag in contour
            mask_cnt = np.zeros_like(mask)
            cv2.drawContours(mask_cnt, [cnt], -1, 255, -1)
            mean_mag = float(np.sum(mag * (mask_cnt>0)) / (np.sum(mask_cnt>0)+1e-6))
            detections.append((cx, cy, area, mean_mag))

        # simple greedy association
        assigned = set()
        for (cx,cy,area,mean_mag) in detections:
            best_id = None
            best_dist = None
            for tid, tr in tracks.items():
                if tr.get('inactive',0) > max_inactive:
                    continue
                lx, ly = tr['last_pos']
                dist = np.hypot(lx - cx, ly - cy)
                if dist <= max_link_dist and (best_dist is None or dist < best_dist):
                    best_dist = dist
                    best_id = tid
            if best_id is not None:
                tr = tracks[best_id]
                tr['positions'].append((i, cx, cy))
                tr['last_pos'] = (cx, cy)
                tr['last_frame'] = i
                tr['inactive'] = 0
                assigned.add(best_id)
                writer_csv.writerow([i/fps, i, best_id, cx, cy, mean_mag])
            else:
                tid = next_track_id
                next_track_id += 1
                tracks[tid] = {'last_pos':(cx,cy), 'last_frame':i, 'positions':[(i,cx,cy)], 'inactive':0}
                assigned.add(tid)
                writer_csv.writerow([i/fps, i, tid, cx, cy, mean_mag])

        # increase inactivity for unassigned
        for tid, tr in list(tracks.items()):
            if tid not in assigned:
                tr['inactive'] = tr.get('inactive',0) + 1

        # draw detections and trajectories
        for tid, tr in tracks.items():
            pts = tr['positions'][-30:]
            if len(pts) >= 2:
                for a in range(1, len(pts)):
                    f0,x0,y0 = pts[a-1]
                    f1,x1,y1 = pts[a]
                    cv2.line(vis_frame, (int(x0),int(y0)), (int(x1),int(y1)), traj_color, 2)
            # draw last pos
            lx, ly = tr['last_pos']
            if tr.get('inactive',0) <= max_inactive:
                cv2.circle(vis_frame, (int(lx),int(ly)), 6, detect_color, 2)
                cv2.putText(vis_frame, str(tid), (int(lx)+6,int(ly)-6), cv2.FONT_HERSHEY_SIMPLEX, 0.5, detect_color, 1)

        writer.write(vis_frame)
        prev_gray = gray

    csv_file.close()
    writer.release()
    cap.release()
    return csv_path, vid_path


def main():
    parser = argparse.ArgumentParser(description='Detectar trajeto de bola por Optical Flow')
    parser.add_argument('input', help='Vídeo de entrada')
    parser.add_argument('--out-prefix', default=None, help='Prefixo de saída (sem extensão)')
    parser.add_argument('--resize', dest='resize', type=int, default=640, help='Redimensionar largura para análise (opcional)')
    parser.add_argument('--flow-thresh', type=float, default=2.0, help='Limiar de magnitude para considerar movimento')
    parser.add_argument('--min-area', type=float, default=3.0, help='Área mínima de contorno')
    parser.add_argument('--max-area', type=float, default=400.0, help='Área máxima de contorno')
    parser.add_argument('--max-link-dist', type=float, default=50.0, help='Distância máxima para linkar detecções em tracks')
    args = parser.parse_args()

    out_csv, out_vid = run_flow(args.input, out_prefix=args.out_prefix, resize_width=args.resize, flow_thresh=args.flow_thresh, min_area=args.min_area, max_area=args.max_area, max_link_dist=args.max_link_dist)
    print('CSV:', out_csv)
    print('Video:', out_vid)


if __name__ == '__main__':
    main()
