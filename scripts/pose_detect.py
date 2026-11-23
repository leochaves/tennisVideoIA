"""Detecta pose dos jogadores usando YOLOv8-pose e salva keypoints por frame.

Outputs:
 - {out_prefix}_pose.csv   : um keypoint por linha
 - {out_prefix}_pose.mp4   : vídeo anotado com esqueleto

CSV columns:
  time, frame, person_id, kp_name,
  x, y, conf,
  bbox_x1, bbox_y1, bbox_x2, bbox_y2, bbox_conf

Keypoints COCO (índice → nome):
  0=nose  1=left_eye  2=right_eye  3=left_ear  4=right_ear
  5=left_shoulder   6=right_shoulder
  7=left_elbow      8=right_elbow
  9=left_wrist     10=right_wrist
 11=left_hip       12=right_hip
 13=left_knee      14=right_knee
 15=left_ankle     16=right_ankle
"""
import argparse
import csv
import os

import cv2
import numpy as np
from ultralytics import YOLO


def parse_poly(poly_str):
    """Converte 'x1,y1,x2,y2,...' para array numpy (N,1,2) int32."""
    nums = [int(v) for v in poly_str.split(',')]
    if len(nums) < 6 or len(nums) % 2 != 0:
        raise ValueError('--poly precisa de pelo menos 3 pares x,y')
    pts = [(nums[i], nums[i+1]) for i in range(0, len(nums), 2)]
    return np.array(pts, dtype=np.int32).reshape((-1, 1, 2))


def point_in_poly(poly, x, y):
    return cv2.pointPolygonTest(poly, (float(x), float(y)), False) >= 0

KP_NAMES = [
    'nose',
    'left_eye', 'right_eye',
    'left_ear', 'right_ear',
    'left_shoulder', 'right_shoulder',
    'left_elbow', 'right_elbow',
    'left_wrist', 'right_wrist',
    'left_hip', 'right_hip',
    'left_knee', 'right_knee',
    'left_ankle', 'right_ankle',
]

# Conexões do esqueleto para desenhar
SKELETON = [
    (5, 6), (5, 7), (7, 9), (6, 8), (8, 10),      # tronco + braços
    (5, 11), (6, 12), (11, 12),                     # quadril
    (11, 13), (13, 15), (12, 14), (14, 16),         # pernas
    (0, 1), (0, 2), (1, 3), (2, 4),                 # rosto
]


def run_pose(input_path, out_prefix, model_name='yolov8x-pose.pt',
             conf=0.25, device='cuda', imgsz=1280, skip=1, roi=None, poly=None):
    model = YOLO(model_name)

    cap = cv2.VideoCapture(input_path)
    if not cap.isOpened():
        raise RuntimeError('Não foi possível abrir o vídeo: ' + input_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0

    csv_path = out_prefix + '_pose.csv'
    vid_path = out_prefix + '_pose.mp4'

    csv_file = open(csv_path, 'w', newline='', encoding='utf-8')
    writer = csv.writer(csv_file)
    writer.writerow([
        'time', 'frame', 'person_id', 'kp_name',
        'x', 'y', 'kp_conf',
        'bbox_x1', 'bbox_y1', 'bbox_x2', 'bbox_y2', 'bbox_conf',
    ])

    out_writer = None
    frame_idx = 0

    stream = model(source=input_path, imgsz=imgsz, conf=conf,
                   device=device, stream=True)

    for res in stream:
        if frame_idx % skip != 0:
            frame_idx += 1
            continue

        # imagem base
        img_bgr = None
        try:
            if hasattr(res, 'orig_img') and res.orig_img is not None:
                orig = res.orig_img
                img_bgr = cv2.cvtColor(orig, cv2.COLOR_RGB2BGR) if orig.shape[2] == 3 else orig
        except Exception:
            pass
        if img_bgr is None:
            cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
            ret, img_bgr = cap.read()
            if not ret:
                frame_idx += 1
                continue

        h_img, w_img = img_bgr.shape[:2]
        if out_writer is None:
            fourcc = cv2.VideoWriter_fourcc(*'mp4v')
            out_writer = cv2.VideoWriter(vid_path, fourcc,
                                         fps / max(1, skip), (w_img, h_img))

        t = frame_idx / fps

        # keypoints
        kps_data = getattr(res, 'keypoints', None)
        boxes = getattr(res, 'boxes', None)

        n_persons = 0
        kp_xy = None
        kp_conf = None
        if kps_data is not None:
            try:
                kp_xy = kps_data.xy.cpu().numpy()    # (N, 17, 2)
                kp_conf = kps_data.conf.cpu().numpy() # (N, 17)
                n_persons = kp_xy.shape[0]
            except Exception:
                n_persons = 0

        for pid in range(n_persons):
            # bbox desta pessoa
            bx1 = by1 = bx2 = by2 = bconf = 0.0
            if boxes is not None and pid < len(boxes):
                try:
                    xyxy = boxes[pid].xyxy[0].cpu().numpy()
                    bx1, by1, bx2, by2 = xyxy
                    bconf = float(boxes[pid].conf.cpu().numpy())
                except Exception:
                    pass

            # filtro ROI: ignora pessoa cujo centro do bbox está fora da área
            if roi is not None:
                rx, ry, rw, rh = roi
                bcx = (bx1 + bx2) / 2.0
                bcy = (by1 + by2) / 2.0
                if not (rx <= bcx <= rx + rw and ry <= bcy <= ry + rh):
                    continue
            if poly is not None:
                bcx = (bx1 + bx2) / 2.0
                bcy = (by1 + by2) / 2.0
                if not point_in_poly(poly, bcx, bcy):
                    continue

            # salva cada keypoint
            for ki, kname in enumerate(KP_NAMES):
                kx, ky = kp_xy[pid][ki]
                kc = float(kp_conf[pid][ki])
                writer.writerow([
                    round(t, 4), frame_idx, pid, kname,
                    round(float(kx), 2), round(float(ky), 2), round(kc, 4),
                    round(float(bx1), 2), round(float(by1), 2),
                    round(float(bx2), 2), round(float(by2), 2),
                    round(bconf, 4),
                ])

            # desenha esqueleto
            pts = kp_xy[pid]
            confs = kp_conf[pid]
            for a, b in SKELETON:
                if confs[a] > 0.3 and confs[b] > 0.3:
                    pa = (int(pts[a][0]), int(pts[a][1]))
                    pb = (int(pts[b][0]), int(pts[b][1]))
                    cv2.line(img_bgr, pa, pb, (0, 255, 255), 2)
            for ki in range(len(KP_NAMES)):
                if confs[ki] > 0.3:
                    cx, cy = int(pts[ki][0]), int(pts[ki][1])
                    cv2.circle(img_bgr, (cx, cy), 4, (0, 140, 255), -1)

            # bbox
            cv2.rectangle(img_bgr,
                          (int(bx1), int(by1)), (int(bx2), int(by2)),
                          (0, 255, 0), 2)
            cv2.putText(img_bgr, f'P{pid} {bconf:.2f}',
                        (int(bx1), int(by1) - 6),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 1)

        # desenha ROI/polígono sobre o frame (fora do loop de pessoas)
        if roi is not None:
            rx, ry, rw, rh = roi
            cv2.rectangle(img_bgr, (rx, ry), (rx + rw, ry + rh), (255, 0, 0), 2)
        if poly is not None:
            cv2.polylines(img_bgr, [poly], isClosed=True, color=(255, 80, 0), thickness=2)

        out_writer.write(img_bgr)
        frame_idx += 1

    if out_writer:
        out_writer.release()
    csv_file.close()
    cap.release()
    return csv_path, vid_path


def main():
    p = argparse.ArgumentParser(description='YOLOv8-pose: detecta keypoints dos jogadores')
    p.add_argument('video', help='vídeo de entrada')
    p.add_argument('--out', default=None, help='prefixo de saída (default: mesmo nome do vídeo)')
    p.add_argument('--model', default='yolov8x-pose.pt', help='modelo pose (default yolov8x-pose.pt)')
    p.add_argument('--conf', type=float, default=0.25, help='confiança mínima')
    p.add_argument('--device', default='cuda', help='cpu ou cuda')
    p.add_argument('--imgsz', type=int, default=1280, help='tamanho da imagem de inferência')
    p.add_argument('--skip', type=int, default=1, help='processar 1 a cada N frames')
    p.add_argument('--roi', type=str, default=None, help='retângulo: x,y,w,h')
    p.add_argument('--poly', type=str, default=None, help='polígono: x1,y1,x2,y2,... (use roi_selector.py)')
    args = p.parse_args()

    out_prefix = args.out
    if out_prefix is None:
        base = os.path.splitext(os.path.basename(args.video))[0]
        out_prefix = os.path.join(os.path.dirname(args.video), base)

    roi = None
    if args.roi:
        parts = [int(p) for p in args.roi.split(',')]
        if len(parts) == 4:
            roi = tuple(parts)

    poly = None
    if args.poly:
        poly = parse_poly(args.poly)
        print(f'Polígono com {len(poly)} vértices ativo.')

    print(f'Modelo: {args.model}  device: {args.device}  imgsz: {args.imgsz}  skip: {args.skip}')
    if roi:
        print(f'ROI: x={roi[0]} y={roi[1]} w={roi[2]} h={roi[3]}')
    csv_path, vid_path = run_pose(args.video, out_prefix,
                                  model_name=args.model,
                                  conf=args.conf,
                                  device=args.device,
                                  imgsz=args.imgsz,
                                  skip=args.skip,
                                  roi=roi,
                                  poly=poly)
    print('CSV keypoints:', csv_path)
    print('Vídeo anotado:', vid_path)


if __name__ == '__main__':
    main()
