"""Auto-segmentacao de pontos de tenis usando threshold aprendido.

Usa o threshold calculado pelo segment_learner.py a partir de anotacoes manuais.
Calcula o sinal de frame-diff dentro da ROI e aplica o threshold para detectar
quando ha atividade (rally em andamento).

Uso:
  # 1. Anotar 2-3 videos manualmente:
  python scripts/point_marker.py videos/sample3.mp4 --poly 1889,...

  # 2. Aprender o threshold:
  python scripts/segment_learner.py videos/sample3.mp4 videos/sample3_points_manual.json --poly 1889,...
  python scripts/segment_learner.py videos/sample6.mp4 videos/sample6_points_manual.json --poly 1889,...

  # 3. Auto-segmentar qualquer novo video:
  python scripts/auto_segments.py videos/novo_video.mp4 --poly 1889,...

  # 4. Cortar highlights:
  python scripts/cut_by_segments.py videos/novo_video.mp4 videos/novo_video_points.json --filter-label point
"""
import argparse
import json
import os
import sys

import cv2
import numpy as np

PARAMS_PATH = os.path.join(os.path.dirname(__file__), '..', 'models', 'segment_params.json')


def parse_polygon(poly_str):
    nums = [int(x) for x in poly_str.split(',')]
    return np.array(list(zip(nums[::2], nums[1::2])), dtype=np.int32)


def compute_frame_diff_signal(video_path, poly_pts, skip=2):
    cap = cv2.VideoCapture(video_path)
    fps      = cap.get(cv2.CAP_PROP_FPS) or 30.0
    n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    orig_w   = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    orig_h   = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    if poly_pts is not None:
        mask = np.zeros((orig_h, orig_w), dtype=np.uint8)
        cv2.fillPoly(mask, [poly_pts], 255)
        mask_bool = mask > 0
    else:
        mask_bool = None

    print(f'  Frame-diff: {n_frames} frames ...')
    signal = np.full(n_frames, -1.0, dtype=np.float32)
    prev_gray = None
    fi = 0

    try:
        from tqdm import tqdm
        pbar = tqdm(total=n_frames, unit='fr', ncols=70)
    except ImportError:
        pbar = None

    while True:
        ret, frame = cap.read()
        if not ret:
            break
        if fi % skip == 0:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            if prev_gray is not None:
                diff = cv2.absdiff(gray, prev_gray).astype(np.float32)
                if mask_bool is not None:
                    diff = diff[mask_bool]
                signal[fi] = float(diff.mean())
            prev_gray = gray
        fi += 1
        if pbar:
            pbar.update(1)
        elif fi % 500 == 0:
            print(f'    {fi}/{n_frames}', flush=True)

    if pbar:
        pbar.close()
    cap.release()

    # interpola frames com -1
    valid = signal >= 0
    if valid.sum() > 1:
        xp = np.where(valid)[0]
        fp = signal[xp]
        signal = np.interp(np.arange(n_frames), xp, fp).astype(np.float32)
    else:
        signal = np.abs(signal)

    return signal, fps, n_frames


def smooth_signal(signal, fps, window_s=0.5):
    """Suaviza o sinal com media movel."""
    w = max(1, int(window_s * fps))
    kernel = np.ones(w, dtype=np.float32) / w
    return np.convolve(signal, kernel, mode='same')


def signal_to_segments(signal, fps, threshold, fill_gap_s, min_dur_s, pre_s, post_s, total_s):
    """Converte sinal binario em segmentos de rally."""
    active = signal >= threshold

    # preenche buracos curtos
    fill_frames = int(fill_gap_s * fps)
    i = 0
    n = len(active)
    while i < n:
        if active[i]:
            j = i + 1
            while j < n and active[j]:
                j += 1
            # fim do bloco ativo em j-1; procura proximo bloco ativo
            k = j
            while k < n and not active[k]:
                k += 1
            if k < n and (k - j) <= fill_frames:
                active[j:k] = True
            i = k
        else:
            i += 1

    # extrai segmentos
    segments = []
    in_rally = False
    start_f  = 0
    for fi in range(len(active)):
        if active[fi] and not in_rally:
            in_rally = True
            start_f  = fi
        elif not active[fi] and in_rally:
            end_f = fi - 1
            dur   = (end_f - start_f) / fps
            if dur >= min_dur_s:
                t_start = max(0.0, start_f / fps - pre_s)
                t_end   = min(total_s, end_f / fps + post_s)
                segments.append({
                    'label':    'point',
                    'start':    round(t_start, 3),
                    'end':      round(t_end, 3),
                    'duration': round(t_end - t_start, 3),
                    'n_shots':  0,
                })
            in_rally = False

    if in_rally:
        end_f = len(active) - 1
        dur   = (end_f - start_f) / fps
        if dur >= min_dur_s:
            t_start = max(0.0, start_f / fps - pre_s)
            t_end   = min(total_s, end_f / fps + post_s)
            segments.append({
                'label':    'point',
                'start':    round(t_start, 3),
                'end':      round(t_end, 3),
                'duration': round(t_end - t_start, 3),
                'n_shots':  0,
            })

    return segments


def get_video_duration(video_path):
    import subprocess
    r = subprocess.run(
        ['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
         '-of', 'default=noprint_wrappers=1:nokey=1', video_path],
        capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None


def main():
    p = argparse.ArgumentParser(description='Auto-segmentacao de pontos usando threshold aprendido')
    p.add_argument('video',          help='Video a segmentar')
    p.add_argument('--out',          default=None,
                   help='JSON de saida (default: <video>_points.json)')
    p.add_argument('--poly',         default=None,
                   help='Poligono ROI (recomendado)')
    p.add_argument('--threshold',    type=float, default=None,
                   help='Threshold manual (sobrescreve o aprendido)')
    p.add_argument('--fill-gap',     type=float, default=1.5,
                   help='Preenche pausas de ate X segundos dentro de um rally (padrao: 1.5)')
    p.add_argument('--min-dur',      type=float, default=2.0,
                   help='Duracao minima do rally em segundos (padrao: 2.0)')
    p.add_argument('--pre',          type=float, default=1.5,
                   help='Margem antes do rally em segundos (padrao: 1.5)')
    p.add_argument('--post',         type=float, default=2.0,
                   help='Margem apos o rally em segundos (padrao: 2.0)')
    p.add_argument('--smooth',       type=float, default=0.4,
                   help='Janela de suavizacao do sinal em segundos (padrao: 0.4)')
    p.add_argument('--skip',         type=int, default=2,
                   help='Processar 1 em cada N frames para frame-diff (padrao: 2)')
    args = p.parse_args()

    # carrega parametros aprendidos
    threshold = args.threshold
    poly_str  = args.poly

    if threshold is None:
        if not os.path.exists(PARAMS_PATH):
            print('ERRO: nenhum modelo aprendido encontrado.')
            print('Execute primeiro:')
            print('  python scripts/point_marker.py <video>')
            print('  python scripts/segment_learner.py <video> <anotacoes.json>')
            sys.exit(1)
        with open(PARAMS_PATH, encoding='utf-8') as f:
            params = json.load(f)
        threshold = params['threshold']
        if poly_str is None:
            poly_str = params.get('poly')
        n_samples = len(params.get('samples', []))
        print(f'Threshold aprendido: {threshold:.2f}  (de {n_samples} video(s))')
    else:
        print(f'Threshold manual: {threshold:.2f}')

    poly_pts = parse_polygon(poly_str) if poly_str else None
    if poly_pts is None:
        print('AVISO: sem ROI definida, frame-diff usa o frame inteiro')

    total_s = get_video_duration(args.video)
    signal, fps, n_frames = compute_frame_diff_signal(args.video, poly_pts, skip=args.skip)

    if args.smooth > 0:
        signal = smooth_signal(signal, fps, window_s=args.smooth)

    # estatisticas do sinal para feedback
    p10, p50, p90 = np.percentile(signal, [10, 50, 90])
    print(f'  Sinal: p10={p10:.1f}  p50={p50:.1f}  p90={p90:.1f}  threshold={threshold:.1f}')
    pct_active = 100.0 * np.mean(signal >= threshold)
    print(f'  Frames acima do threshold: {pct_active:.0f}%')

    segments = signal_to_segments(
        signal, fps,
        threshold=threshold,
        fill_gap_s=args.fill_gap,
        min_dur_s=args.min_dur,
        pre_s=args.pre,
        post_s=args.post,
        total_s=total_s or (n_frames / fps),
    )

    print(f'\n  Rallies detectados: {len(segments)}')
    for i, s in enumerate(segments):
        m0, s0 = divmod(s['start'], 60)
        m1, s1 = divmod(s['end'],   60)
        print(f'    [{i+1:2d}] {int(m0):02d}:{s0:05.2f} - {int(m1):02d}:{s1:05.2f}  ({s["duration"]:.1f}s)')

    out_path = args.out or (os.path.splitext(args.video)[0] + '_points.json')
    out_data = {
        'video':    args.video,
        'source':   'auto',
        'segments': segments,
    }
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(out_data, f, indent=2, ensure_ascii=False)
    print(f'\nSalvo em: {out_path}')
    print()
    print('Para cortar os highlights:')
    print(f'  .venv\\Scripts\\python.exe scripts/cut_by_segments.py {args.video} {out_path} --filter-label point')


if __name__ == '__main__':
    main()
