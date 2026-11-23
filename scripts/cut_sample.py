"""Recorta uma amostra do vídeo para testes.

Uso:
  python scripts/cut_sample.py input.mp4 output_sample.mp4 --start 30 --duration 10

Se `--start` não for fornecido, o script pega um trecho central de duração `--duration`.
"""
import argparse
try:
    from moviepy.editor import VideoFileClip
except Exception:
    from moviepy.video.io.VideoFileClip import VideoFileClip


def make_sample(input_path, output_path, start, duration):
    clip = VideoFileClip(input_path)
    total = clip.duration
    if duration <= 0:
        raise ValueError('duration must be > 0')

    if start is None:
        # trecho central
        start = max(0, (total - duration) / 2)
    end = min(total, start + duration)
    if start >= total:
        raise ValueError('start is beyond video duration')

    sub = clip.subclip(start, end)
    sub.write_videofile(output_path, codec='libx264')
    clip.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Corta amostra de vídeo para testes')
    parser.add_argument('input', help='Vídeo de entrada')
    parser.add_argument('output', help='Vídeo de saída (amostra)')
    parser.add_argument('--start', type=float, default=None, help='Tempo inicial em segundos (opcional)')
    parser.add_argument('--duration', type=float, default=10.0, help='Duração da amostra em segundos')
    args = parser.parse_args()
    make_sample(args.input, args.output, args.start, args.duration)
