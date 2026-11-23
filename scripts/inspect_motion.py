"""Gera sinal de movimento a partir de um vídeo e salva CSV + gráfico.

Uso:
  python scripts/inspect_motion.py input.mp4 --resize 640 --blur 21 --thresh 25 --smooth 15 --out-prefix ./videos/IMG_0060_sample

Saída:
 - {out_prefix}_motion.csv  (colunas: time, motion)
 - {out_prefix}_motion.png  (gráfico do sinal)
"""
import argparse
import cv2
import numpy as np
import matplotlib.pyplot as plt
import os
from tqdm import tqdm


def compute_motion_signal(video_path, resize_width=None, blur_ksize=21, thresh_val=25):
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise RuntimeError(f"Não foi possível abrir o vídeo: {video_path}")

    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)

    prev_gray = None
    motion_scores = []

    for _ in tqdm(range(frame_count), desc="Analisando frames", unit="frame"):
        ret, frame = cap.read()
        if not ret:
            break
        if resize_width is not None:
            h, w = frame.shape[:2]
            scale = resize_width / float(w)
            frame = cv2.resize(frame, (resize_width, int(h * scale)))

        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        gray = cv2.GaussianBlur(gray, (blur_ksize, blur_ksize), 0)

        if prev_gray is None:
            prev_gray = gray
            motion_scores.append(0.0)
            continue

        diff = cv2.absdiff(gray, prev_gray)
        _, diff_th = cv2.threshold(diff, thresh_val, 255, cv2.THRESH_BINARY)
        motion_score = float(np.sum(diff_th))
        motion_scores.append(motion_score)
        prev_gray = gray

    cap.release()
    return np.array(motion_scores), fps


def smooth_signal(signal, window_size=15):
    if window_size <= 1:
        return signal
    kernel = np.ones(window_size) / window_size
    padded = np.pad(signal, (window_size//2, window_size-1-window_size//2), mode='edge')
    return np.convolve(padded, kernel, mode='valid')


def save_outputs(motion, fps, out_prefix, smooth_window=15, motion_threshold=None):
    times = np.arange(len(motion)) / float(fps)
    sm = smooth_signal(motion, window_size=smooth_window)

    csv_path = out_prefix + '_motion.csv'
    png_path = out_prefix + '_motion.png'

    data = np.vstack([times, motion, sm]).T
    np.savetxt(csv_path, data, delimiter=',', header='time,motion,smoothed', comments='')

    plt.figure(figsize=(12,4))
    plt.plot(times, motion, label='motion', alpha=0.4)
    plt.plot(times, sm, label='smoothed', color='orange')
    if motion_threshold is not None:
        plt.hlines(motion_threshold, times[0], times[-1], colors='r', linestyles='--', label='threshold')
    plt.xlabel('time (s)')
    plt.ylabel('motion (sum of diff pixels)')
    plt.legend()
    plt.tight_layout()
    plt.savefig(png_path)
    plt.close()

    return csv_path, png_path


def main():
    parser = argparse.ArgumentParser(description='Inspecionar sinal de movimento de um vídeo')
    parser.add_argument('input', help='Vídeo de entrada')
    parser.add_argument('--resize', type=int, default=640, help='Largura para redimensionar (acelera)')
    parser.add_argument('--blur', type=int, default=21, help='Kernel blur (impar)')
    parser.add_argument('--thresh', type=int, default=25, help='Threshold por pixel para diferença')
    parser.add_argument('--smooth', type=int, default=15, help='Janela de smoothing (frames)')
    parser.add_argument('--out-prefix', type=str, default=None, help='Prefixo para arquivos de saída (sem extensão)')
    parser.add_argument('--motion-threshold', type=float, default=None, help='Desenhar linha de threshold no gráfico')
    args = parser.parse_args()

    if args.out_prefix is None:
        base = os.path.splitext(os.path.basename(args.input))[0]
        out_prefix = os.path.join(os.path.dirname(args.input), base)
    else:
        out_prefix = args.out_prefix

    motion, fps = compute_motion_signal(args.input, resize_width=args.resize, blur_ksize=args.blur, thresh_val=args.thresh)
    csv_path, png_path = save_outputs(motion, fps, out_prefix, smooth_window=args.smooth, motion_threshold=args.motion_threshold)

    print('Saved:', csv_path)
    print('Saved:', png_path)
    print('Suggested command to shorten:')
    print(f"python -m src.shorten {args.input} {out_prefix}_short.mp4 --min-static 1.5 --motion-threshold 5000 --resize-width {args.resize} --blur {args.blur} --thresh-val {args.thresh} --smooth-window {args.smooth}")


if __name__ == '__main__':
    main()
