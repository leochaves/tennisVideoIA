"""Script para remover trechos de baixa atividade (bola parada) de vídeos de tênis.

Algoritmo:
1. Percorre frames com OpenCV e calcula diferença absoluta entre frames consecutivos.
2. Obtém máscara de movimento por threshold e soma para formar um sinal de movimento por frame.
3. Suaviza o sinal e identifica segmentos contínuos de movimento baixo cuja duração >= min_static.
4. Recorta esses segmentos do vídeo usando MoviePy e produz um vídeo reduzido.

Uso: python -m src.shorten input.mp4 output.mp4 [--min-static 1.5] [--motion-threshold 5000]
"""

import argparse
import cv2
import numpy as np
from tqdm import tqdm
import tempfile
import subprocess
try:
    from moviepy.editor import VideoFileClip, concatenate_videoclips
except Exception:
    try:
        from moviepy.video.io.VideoFileClip import VideoFileClip
    except Exception:
        from moviepy.video.io.VideoFileClip import VideoFileClip

    # try to import concatenate from moviepy.video
    try:
        from moviepy.video.compositing.concatenate import concatenate_videoclips
    except Exception:
        try:
            from moviepy.video.compositing import concatenate_videoclips
        except Exception:
            # fallback: implement concatenation by writing subclips to temp files and
            # running ffmpeg concat (uses imageio_ffmpeg to find ffmpeg binary)
            try:
                import imageio_ffmpeg as _iioff
            except Exception:
                _iioff = None

            def concatenate_videoclips(clips):
                tmpdir = tempfile.mkdtemp(prefix='tvia_concat_')
                out_parts = []
                for i, c in enumerate(clips):
                    part_path = os.path.join(tmpdir, f'part_{i:03d}.mp4')
                    # write each clip to a tmp mp4
                    c.write_videofile(part_path, codec='libx264', audio_codec='aac')
                    out_parts.append(part_path)

                list_path = os.path.join(tmpdir, 'files.txt')
                with open(list_path, 'w', encoding='utf-8') as f:
                    for p in out_parts:
                        f.write(f"file '{p}'\n")

                if _iioff is None:
                    ffmpeg_exe = 'ffmpeg'
                else:
                    ffmpeg_exe = _iioff.get_ffmpeg_exe()

                out_path = os.path.join(tmpdir, 'concat_out.mp4')
                cmd = [ffmpeg_exe, '-f', 'concat', '-safe', '0', '-i', list_path, '-c', 'copy', out_path]
                subprocess.check_call(cmd)
                return VideoFileClip(out_path)
import os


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


def find_static_segments(motion_scores, fps, min_static_sec=1.5, motion_threshold=5000, smooth_window=15):
    if len(motion_scores) == 0:
        return []
    sm = smooth_signal(motion_scores, window_size=smooth_window)
    static_mask = sm < motion_threshold

    min_frames = int(round(min_static_sec * fps))

    segments = []
    start = None
    for i, is_static in enumerate(static_mask):
        if is_static and start is None:
            start = i
        if not is_static and start is not None:
            length = i - start
            if length >= min_frames:
                segments.append((start / fps, i / fps))
            start = None
    # tail
    if start is not None:
        length = len(static_mask) - start
        if length >= min_frames:
            segments.append((start / fps, len(static_mask) / fps))
    return segments


def invert_segments(segments, total_duration):
    """Given segments to remove, return keep segments as complementary intervals."""
    if not segments:
        return [(0.0, total_duration)]
    keep = []
    cur = 0.0
    for s, e in segments:
        if s > cur:
            keep.append((cur, s))
        cur = max(cur, e)
    if cur < total_duration:
        keep.append((cur, total_duration))
    # filter tiny segments
    keep = [(a, b) for a, b in keep if b - a > 0.01]
    return keep


def cut_video(input_path, output_path, remove_segments):
    clip = VideoFileClip(input_path)
    total_dur = clip.duration
    keep_segments = invert_segments(remove_segments, total_dur)

    if len(keep_segments) == 0:
        # nothing to keep; write a very short clip
        clip.subclip(0, min(1.0, clip.duration)).write_videofile(output_path, codec="libx264")
        clip.close()
        return

    def make_subclip(start, end):
        # prefer standard API
        if hasattr(clip, 'subclip'):
            return clip.subclip(start, end)
        if hasattr(clip, 'subclipped'):
            return clip.subclipped(start, end)
        # fallback: open a fresh clip for the interval
        try:
            return VideoFileClip(input_path).subclip(start, end)
        except Exception:
            raise RuntimeError('Cannot create subclip with available VideoFileClip API')

    subclips = [make_subclip(start, end) for (start, end) in keep_segments]
    if len(subclips) == 1:
        result = subclips[0]
    else:
        result = concatenate_videoclips(subclips)

    result.write_videofile(output_path, codec="libx264")
    clip.close()
    if result is not clip:
        result.close()


def main():
    parser = argparse.ArgumentParser(description="Remover trechos sem ação de vídeos de tênis")
    parser.add_argument('input', help='Caminho do vídeo de entrada')
    parser.add_argument('output', help='Caminho do vídeo de saída')
    parser.add_argument('--min-static', type=float, default=1.5, help='Duração mínima (s) de trecho estático para remover')
    parser.add_argument('--motion-threshold', type=float, default=5000.0, help='Limiar agregado de movimento')
    parser.add_argument('--resize-width', type=int, default=640, help='Redimensionar frames para acelerar análise (largura)')
    parser.add_argument('--blur', type=int, default=21, help='Tamanho do kernel de blur (impar)')
    parser.add_argument('--thresh-val', type=int, default=25, help='Threshold por pixel para diferença')
    parser.add_argument('--smooth-window', type=int, default=15, help='janela de smoothing (frames)')

    args = parser.parse_args()

    print('Computando sinal de movimento...')
    motion_scores, fps = compute_motion_signal(args.input, resize_width=args.resize_width, blur_ksize=args.blur, thresh_val=args.thresh_val)

    print('Detectando segmentos estáticos (a remover)...')
    remove_segments = find_static_segments(motion_scores, fps, min_static_sec=args.min_static, motion_threshold=args.motion_threshold, smooth_window=args.smooth_window)

    if not remove_segments:
        print('Nenhum segmento estático detectado com os parâmetros atuais. Copiando vídeo original...')
        # simplesmente copiar
        clip = VideoFileClip(args.input)
        clip.write_videofile(args.output, codec='libx264')
        clip.close()
        return

    print(f'Will remove {len(remove_segments)} segments totalling approx {sum(e-s for s,e in remove_segments):.2f} seconds')
    cut_video(args.input, args.output, remove_segments)
    print('Pronto: vídeo salvo em', args.output)


if __name__ == '__main__':
    main()
