"""Run YOLOv8 zero-shot detection (sports ball) on a video sample (streaming).

Features to improve CPU speed:
 - `--skip N` : process only every N-th frame
 - `--roi x,y,w,h` : crop to a region of interest
 - use smaller model (`yolov8n.pt` or `yolov8m.pt`) on CPU; larger models need GPU.

Outputs:
 - {out_prefix}_yolo.csv    (frame_time, frame_idx, class, conf, x_center, y_center, w, h)
 - {out_prefix}_yolo.mp4    (annotated video)
"""
import argparse
import os
import csv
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
    """Retorna True se o ponto (x,y) está dentro do polígono."""
    return cv2.pointPolygonTest(poly, (float(x), float(y)), False) >= 0


def run_yolo(input_path, out_prefix, model_name='yolov8n.pt', conf=0.25, device='cpu', imgsz=640, skip=1, roi=None, poly=None, track=False):
    model = YOLO(model_name)

    cap = cv2.VideoCapture(input_path)
    if not cap.isOpened():
        raise RuntimeError('Cannot open video: ' + input_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0

    csv_path = out_prefix + '_yolo.csv'
    vid_path = out_prefix + '_yolo.mp4'

    # prepare CSV
    csv_file = open(csv_path, 'w', newline='', encoding='utf-8')
    csv_writer = csv.writer(csv_file)
    csv_writer.writerow(['time', 'frame', 'class', 'conf', 'xc', 'yc', 'w', 'h'])

    out_writer = None

    # names mapping
    names = model.names if hasattr(model, 'names') else {}

    frame_idx = 0
    out_frame_idx = 0

    # stream inference (generator) - low RAM
    # --track usa ByteTrack/BoTSORT para manter IDs e preencher oclusões curtas
    if track:
        print('Modo tracking ativo (ByteTrack) — melhor para bolas com oclusões')
        stream = model.track(source=input_path, imgsz=imgsz, conf=conf, device=device,
                             stream=True, tracker='bytetrack.yaml', persist=True)
    else:
        stream = model(source=input_path, imgsz=imgsz, conf=conf, device=device, stream=True)
    for res in stream:
        # only consider every `skip`-th frame
        if frame_idx % skip != 0:
            frame_idx += 1
            continue

        # get image for annotation: prefer original image from result, else read frame
        img_rgb = None
        try:
            if hasattr(res, 'orig_img') and res.orig_img is not None:
                img_rgb = res.orig_img
        except Exception:
            img_rgb = None

        if img_rgb is None:
            cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
            ret, f = cap.read()
            if not ret:
                frame_idx += 1
                continue
            img_bgr = f
        else:
            img_bgr = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2BGR)

        # desenha ROI no vídeo anotado
        if roi is not None:
            rx, ry, rw, rh = roi
            cv2.rectangle(img_bgr, (rx, ry), (rx + rw, ry + rh), (255, 0, 0), 2)
        if poly is not None:
            cv2.polylines(img_bgr, [poly], isClosed=True, color=(255, 80, 0), thickness=2)

        h_img, w_img = img_bgr.shape[:2]
        if out_writer is None:
            fourcc = cv2.VideoWriter_fourcc(*'mp4v')
            out_writer = cv2.VideoWriter(vid_path, fourcc, fps / max(1, skip), (w_img, h_img))

        # process boxes and draw annotations
        boxes = getattr(res, 'boxes', None)
        if boxes is not None and len(boxes) > 0:
            for box in boxes:
                # class id
                try:
                    cls_id = int(box.cls.cpu().numpy()) if hasattr(box, 'cls') else int(box.data[5])
                except Exception:
                    cls_id = int(getattr(box, 'cls', 0))
                cls_name = names.get(cls_id, str(cls_id)) if isinstance(names, dict) else names[cls_id]

                # skip excluded classes
                if cls_name.lower() in run_yolo.exclude_classes:
                    continue

                # confidence
                try:
                    conf_v = float(box.conf.cpu().numpy()) if hasattr(box, 'conf') else float(box.data[4])
                except Exception:
                    conf_v = float(getattr(box, 'conf', 0.0))

                # box coords
                try:
                    xyxy = box.xyxy[0].cpu().numpy() if hasattr(box, 'xyxy') else box.xyxy
                    x1, y1, x2, y2 = xyxy
                except Exception:
                    data = getattr(box, 'data', None)
                    if data is not None:
                        arr = data.cpu().numpy()[0] if hasattr(data, 'cpu') else data[0]
                        x1, y1, x2, y2 = arr[0], arr[1], arr[2], arr[3]
                    else:
                        continue

                # write CSV
                xc = (x1 + x2) / 2.0
                yc = (y1 + y2) / 2.0
                bw = x2 - x1
                bh = y2 - y1

                # filtro ROI: ignora detecções cujo centro está fora da área
                if roi is not None:
                    rx, ry, rw, rh = roi
                    if not (rx <= xc <= rx + rw and ry <= yc <= ry + rh):
                        continue
                if poly is not None:
                    if not point_in_poly(poly, xc, yc):
                        continue

                csv_writer.writerow([frame_idx / fps, frame_idx, cls_name, conf_v, xc, yc, bw, bh])

                # draw rectangle and label (contour-like visual)
                pt1 = (int(round(x1)), int(round(y1)))
                pt2 = (int(round(x2)), int(round(y2)))
                cv2.rectangle(img_bgr, pt1, pt2, (0, 255, 0), 2)
                label = f"{cls_name} {conf_v:.2f}"
                t_size = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.5, 1)[0]
                cv2.rectangle(img_bgr, (pt1[0], pt1[1] - t_size[1] - 4), (pt1[0] + t_size[0], pt1[1]), (0, 255, 0), -1)
                cv2.putText(img_bgr, label, (pt1[0], pt1[1] - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 1)

        out_writer.write(img_bgr)

        frame_idx += 1
        out_frame_idx += 1

    if out_writer is not None:
        out_writer.release()
    csv_file.close()
    cap.release()
    return csv_path, vid_path


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Run YOLOv8 (zero-shot) and filter ball detections')
    parser.add_argument('input', help='input video')
    parser.add_argument('--out-prefix', default=None, help='output prefix')
    parser.add_argument('--model', default='yolov8n.pt', help='YOLO model (default yolov8n.pt)')
    parser.add_argument('--conf', type=float, default=0.25, help='confidence threshold')
    parser.add_argument('--device', default='cpu', help='device: cpu or cuda')
    parser.add_argument('--imgsz', type=int, default=640, help='inference image size')
    parser.add_argument('--skip', type=int, default=1, help='process every N-th frame (speedup)')
    parser.add_argument('--roi', type=str, default=None, help='retângulo de interesse: x,y,w,h')
    parser.add_argument('--poly', type=str, default=None, help='polígono de interesse: x1,y1,x2,y2,... (use roi_selector.py para obter)')
    parser.add_argument('--exclude-classes', type=str, default='', help='Comma-separated class names to exclude from output (case-insensitive)')
    parser.add_argument('--track', action='store_true', default=False,
                        help='Usar ByteTrack para manter trajetória da bola em oclusões (mais preciso, mesmo tempo)')
    args = parser.parse_args()

    if args.out_prefix is None:
        base = os.path.splitext(os.path.basename(args.input))[0]
        args.out_prefix = os.path.join(os.path.dirname(args.input), base)

    roi = None
    if args.roi:
        parts = [int(p) for p in args.roi.split(',')]
        if len(parts) == 4:
            roi = tuple(parts)

    poly = None
    if args.poly:
        poly = parse_poly(args.poly)
        print(f'Polígono com {len(poly)} vértices ativo.')

    # build exclude set (lowercased)
    exclude_set = set()
    if args.exclude_classes:
        for s in args.exclude_classes.split(','):
            s = s.strip().lower()
            if s:
                exclude_set.add(s)

    # attach to function for access inside
    run_yolo.exclude_classes = exclude_set

    print('Running YOLO...')
    csv_path, vid_path = run_yolo(args.input, args.out_prefix, model_name=args.model, conf=args.conf, device=args.device, imgsz=args.imgsz, skip=args.skip, roi=roi, poly=poly, track=args.track)
    print('CSV:', csv_path)
    print('Annotated video:', vid_path)
