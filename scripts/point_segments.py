"""Agrupa golpes detectados em pontos (rallies) de tênis.

Lógica:
  - Ponto começa no primeiro golpe após silêncio > --point-gap segundos
  - Ponto termina quando não há novos golpes por > --point-gap segundos
  - Adiciona margem --pre antes do primeiro golpe e --post após o último

Saída:
  JSON com "segments" compatível com cut_by_segments.py
  Cada segmento tem: start, end, label (point), shots, duration

Uso:
  python scripts/point_segments.py videos/sample2_shots.json \\
      --video videos/sample2.mp4 \\
      --out videos/sample2_points.json

  # cortar os pontos do vídeo:
  python scripts/cut_by_segments.py videos/sample2.mp4 \\
      videos/sample2_points.json --filter-label point
"""
import argparse
import json
import os
import subprocess


def get_video_duration(video_path):
    result = subprocess.run(
        ['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
         '-of', 'default=noprint_wrappers=1:nokey=1', video_path],
        capture_output=True, text=True
    )
    if result.returncode == 0:
        return float(result.stdout.strip())
    return None


def group_shots_into_points(shots, point_gap, pre, post, total_duration):
    """Agrupa lista de shots em pontos.

    Args:
        shots:          lista de dicts com 'time', 'frame', 'shot_type', ...
        point_gap:      segundos de silêncio entre pontos
        pre:            segundos antes do primeiro golpe do ponto
        post:           segundos após o último golpe do ponto
        total_duration: duração total do vídeo (para clampar o end)

    Returns:
        lista de segmentos com keys: start, end, label, shots, duration
    """
    if not shots:
        return []

    shots = sorted(shots, key=lambda s: s['time'])
    segments = []
    current = [shots[0]]

    for shot in shots[1:]:
        gap = shot['time'] - current[-1]['time']
        if gap <= point_gap:
            current.append(shot)
        else:
            # fecha ponto atual
            segments.append(_make_segment(current, pre, post, total_duration))
            current = [shot]

    # fecha último ponto
    segments.append(_make_segment(current, pre, post, total_duration))
    return segments


def _make_segment(shots, pre, post, total_duration):
    t_first = shots[0]['time']
    t_last  = shots[-1]['time']

    start = max(0.0, t_first - pre)
    end   = t_last + post
    if total_duration:
        end = min(end, total_duration)

    shot_types = [s['shot_type'] for s in shots]
    from collections import Counter
    dominant = Counter(shot_types).most_common(1)[0][0]

    return {
        'start':    round(start, 3),
        'end':      round(end,   3),
        'duration': round(end - start, 3),
        'label':    'point',
        'n_shots':  len(shots),
        'shots':    [
            {k: v for k, v in s.items()}
            for s in shots
        ],
        # label por tipo dominante (útil para --filter-label serve_point etc.)
        'dominant_shot': dominant,
    }


def main():
    p = argparse.ArgumentParser(
        description='Agrupa golpes em pontos e gera JSON para cut_by_segments.py')
    p.add_argument('shots_json',
                   help='JSON gerado pelo classify_shots.py (*_shots.json)')
    p.add_argument('--video',  default=None,
                   help='vídeo original (para obter duração e clampar end)')
    p.add_argument('--out',    default=None,
                   help='caminho do JSON de saída (default: *_points.json)')
    p.add_argument('--point-gap', type=float, default=5.0,
                   help='segundos de silêncio entre golpes para separar pontos '
                        '(default: 5.0s)')
    p.add_argument('--pre',  type=float, default=2.0,
                   help='segundos antes do 1º golpe do ponto (default: 2.0)')
    p.add_argument('--post', type=float, default=2.0,
                   help='segundos após o último golpe do ponto (default: 2.0)')
    p.add_argument('--min-shots', type=int, default=1,
                   help='mínimo de golpes para incluir o ponto (default: 1)')
    args = p.parse_args()

    with open(args.shots_json, encoding='utf-8') as f:
        data = json.load(f)
    shots = data.get('shots', [])
    print(f'Golpes carregados: {len(shots)}')

    total_duration = None
    if args.video:
        total_duration = get_video_duration(args.video)
        if total_duration:
            print(f'Duração do vídeo: {total_duration:.2f}s')

    segments = group_shots_into_points(
        shots,
        point_gap=args.point_gap,
        pre=args.pre,
        post=args.post,
        total_duration=total_duration,
    )

    # filtra por min-shots
    before = len(segments)
    segments = [s for s in segments if s['n_shots'] >= args.min_shots]
    if len(segments) < before:
        print(f'Removidos {before - len(segments)} pontos com menos de '
              f'{args.min_shots} golpe(s)')

    print(f'\n{len(segments)} ponto(s) detectado(s):\n')
    total_play = 0.0
    for i, seg in enumerate(segments, 1):
        shot_list = ', '.join(
            f"{s['shot_type']}@{s['time']:.1f}s" for s in seg['shots']
        )
        print(f'  Ponto {i:2d}: {seg["start"]:6.2f}s → {seg["end"]:6.2f}s  '
              f'({seg["duration"]:.1f}s)  {seg["n_shots"]} golpes  [{shot_list}]')
        total_play += seg['duration']

    print(f'\nTempo total de jogo: {total_play:.1f}s')
    if total_duration:
        print(f'({100*total_play/total_duration:.1f}% do vídeo original)')

    # saída
    out_path = args.out or args.shots_json.replace('_shots.json', '_points.json')
    out_data = {
        'source':    args.shots_json,
        'point_gap': args.point_gap,
        'pre':       args.pre,
        'post':      args.post,
        'segments':  segments,
    }
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(out_data, f, indent=2, ensure_ascii=False)
    print(f'\nEscrito: {out_path}')
    print(f'\nPara cortar os pontos do vídeo:')
    print(f'  python scripts/cut_by_segments.py <video.mp4> {out_path} '
          f'--filter-label point')


if __name__ == '__main__':
    main()
