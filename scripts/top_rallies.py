"""Gera um vídeo highlight com os N pontos mais longos (maior duração ou mais golpes).

Uso:
  python scripts/top_rallies.py videos/20251212_091133.mp4 videos/20251212_091133_points.json
  python scripts/top_rallies.py videos/foo.mp4 videos/foo_points.json --top 10 --sort shots
  python scripts/top_rallies.py videos/foo.mp4 videos/foo_points.json --top 5 --sort duration --out videos/foo_top5.mp4
  python scripts/top_rallies.py videos/foo.mp4 videos/foo_points.json --list-only
"""
import argparse
import json
import os
import subprocess
import tempfile


def cut_segment(video, start, end, out_path):
    duration = max(0.1, end - start)
    cmd = [
        'ffmpeg', '-y',
        '-ss', str(max(0, start)),
        '-i', video,
        '-t', str(duration),
        '-c:v', 'libx264', '-preset', 'fast', '-crf', '18',
        '-c:a', 'aac',
        '-avoid_negative_ts', 'make_zero',
        out_path,
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def concat_videos(clip_paths, out_path):
    with tempfile.NamedTemporaryFile('w', suffix='.txt', delete=False, encoding='utf-8') as f:
        for p in clip_paths:
            f.write(f"file '{os.path.abspath(p)}'\n")
        list_path = f.name
    cmd = [
        'ffmpeg', '-y',
        '-f', 'concat', '-safe', '0',
        '-i', list_path,
        '-c:v', 'libx264', '-preset', 'fast', '-crf', '18',
        '-c:a', 'aac',
        out_path,
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.unlink(list_path)


def main():
    p = argparse.ArgumentParser(description='Top-N rallies highlight video')
    p.add_argument('video',         help='Vídeo original ou anotado')
    p.add_argument('points_json',   help='_points.json gerado pelo pipeline')
    p.add_argument('--top',   type=int, default=10, help='Quantos pontos incluir (padrão: 10)')
    p.add_argument('--sort',  choices=['duration', 'shots'], default='duration',
                   help='Ordenar por duração (s) ou número de golpes (padrão: duration)')
    p.add_argument('--min-shots', type=int, default=3,
                   help='Mínimo de golpes para considerar o ponto (padrão: 3)')
    p.add_argument('--min-dur',   type=float, default=2.0,
                   help='Duração mínima em segundos (padrão: 2.0)')
    p.add_argument('--pre',  type=float, default=1.0, help='Segundos antes do ponto (padrão: 1.0)')
    p.add_argument('--post', type=float, default=1.5, help='Segundos após o ponto (padrão: 1.5)')
    p.add_argument('--out',  default=None, help='Arquivo de saída')
    p.add_argument('--list-only', action='store_true', help='Só lista os rallies, não corta vídeo')
    args = p.parse_args()

    with open(args.points_json, encoding='utf-8') as f:
        data = json.load(f)

    # suporta tanto {'points': [...]} quanto {'segments': [...]} (formato do pipeline)
    pts = data.get('points') or data.get('segments', [])
    # normaliza campos: n_shots → shot_count, duration → calcula end-start
    for p in pts:
        if 'shot_count' not in p:
            p['shot_count'] = p.get('n_shots', len(p.get('shots', [])))
        if 'end' not in p and 'duration' in p:
            p['end'] = p['start'] + p['duration']
    print(f'Total de pontos no JSON: {len(pts)}')

    # só considera segmentos tipo 'point' (ignora idle)
    pts = [p for p in pts if p.get('label', 'point') == 'point']
    print(f'Segmentos tipo "point": {len(pts)}')

    # filtra mínimos
    pts = [p for p in pts
           if p.get('shot_count', 0) >= args.min_shots
           and (p['end'] - p['start']) >= args.min_dur]
    print(f'Após filtro (min_shots={args.min_shots}, min_dur={args.min_dur}s): {len(pts)} pontos')

    # ordena
    if args.sort == 'shots':
        pts.sort(key=lambda p: p.get('shot_count', 0), reverse=True)
    else:
        pts.sort(key=lambda p: p['end'] - p['start'], reverse=True)

    top = pts[:args.top]

    print(f'\nTop {len(top)} pontos (ordenado por {args.sort}):')
    print(f'  {"#":>3}  {"shots":>5}  {"dur":>6}  {"inicio":>8}  {"fim":>8}')
    print(f'  {"-"*3}  {"-"*5}  {"-"*6}  {"-"*8}  {"-"*8}')
    for i, pt in enumerate(top):
        dur = pt['end'] - pt['start']
        print(f'  {i+1:>3}  {pt.get("shot_count",0):>5}  {dur:>5.1f}s  {pt["start"]:>7.1f}s  {pt["end"]:>7.1f}s')

    if args.list_only:
        return

    out_path = args.out
    if not out_path:
        base = os.path.splitext(args.video)[0]
        out_path = f'{base}_top{len(top)}_{args.sort}.mp4'

    print(f'\nCortando {len(top)} segmentos...')
    tmp_clips = []
    try:
        for i, pt in enumerate(top):
            t_start = max(0, pt['start'] - args.pre)
            t_end   = pt['end'] + args.post
            tmp = os.path.join(tempfile.gettempdir(), f'_rally_clip_{i:03d}.mp4')
            print(f'  [{i+1}/{len(top)}] {t_start:.1f}s → {t_end:.1f}s  ({t_end-t_start:.1f}s)', end='', flush=True)
            cut_segment(args.video, t_start, t_end, tmp)
            tmp_clips.append(tmp)
            print(' ✓')

        print(f'\nConcatenando → {out_path}')
        concat_videos(tmp_clips, out_path)
        size_mb = os.path.getsize(out_path) / 1024 / 1024
        print(f'Pronto: {out_path}  ({size_mb:.1f} MB)')

    finally:
        for tmp in tmp_clips:
            if os.path.exists(tmp):
                os.unlink(tmp)


if __name__ == '__main__':
    main()
