"""Aprende um threshold de atividade a partir de anotacoes manuais.

Dado um video e seu JSON de anotacoes manuais (gerado pelo point_marker.py),
calcula o sinal de frame-diff (diferenca de pixels entre frames consecutivos
dentro da ROI) e aprende o melhor threshold para separar rally de pausa.

O resultado e salvo em models/segment_params.json e pode ser acumulado
com multiplos videos para um modelo mais robusto.

Uso:
  python scripts/segment_learner.py videos/sample3.mp4 videos/sample3_points_manual.json
  python scripts/segment_learner.py videos/sample6.mp4 videos/sample6_points_manual.json
  # apos marcar 2-3 videos:
  python scripts/auto_segments.py videos/novo_video.mp4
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


def compute_frame_diff_signal(video_path, poly_pts, skip=1):
    """Calcula frame-diff medio dentro da ROI para cada frame.

    Retorna array (n_frames,) com valores [0, 255].
    skip=1: processa todos os frames. skip=2: processa 1 em cada 2 (mais rapido).
    """
    cap = cv2.VideoCapture(video_path)
    fps       = cap.get(cv2.CAP_PROP_FPS) or 30.0
    n_frames  = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    orig_w    = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    orig_h    = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    # mascara da ROI
    if poly_pts is not None:
        mask = np.zeros((orig_h, orig_w), dtype=np.uint8)
        cv2.fillPoly(mask, [poly_pts], 255)
        mask_bool = mask > 0
    else:
        mask_bool = None

    print(f'  Calculando frame-diff: {n_frames} frames, skip={skip} ...')
    signal = np.zeros(n_frames, dtype=np.float32)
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
        else:
            signal[fi] = -1  # nao calculado
        fi += 1
        if pbar:
            pbar.update(1)
        elif fi % 300 == 0:
            print(f'    {fi}/{n_frames}', flush=True)

    if pbar:
        pbar.close()
    cap.release()

    # interpola frames pulados
    if skip > 1:
        xs = np.where(signal >= 0)[0]
        ys = signal[xs]
        signal = np.interp(np.arange(n_frames), xs, ys).astype(np.float32)

    return signal, fps, n_frames


def labels_from_segments(segments, n_frames, fps):
    """Array booleano: True = dentro de um ponto anotado."""
    labels = np.zeros(n_frames, dtype=bool)
    for seg in segments:
        f0 = int(seg['start'] * fps)
        f1 = int(seg['end']   * fps)
        labels[f0:f1] = True
    return labels


def find_best_threshold(signal, labels):
    """Encontra threshold que maximiza o F1-score (precision x recall)."""
    candidates = np.percentile(signal, np.arange(5, 96, 1))
    best_f1 = -1
    best_thr = float(np.median(signal))

    for thr in candidates:
        pred = signal >= thr
        tp = float(np.sum(pred & labels))
        fp = float(np.sum(pred & ~labels))
        fn = float(np.sum(~pred & labels))
        prec = tp / max(tp + fp, 1)
        rec  = tp / max(tp + fn, 1)
        f1   = 2 * prec * rec / max(prec + rec, 1e-9)
        if f1 > best_f1:
            best_f1  = f1
            best_thr = thr

    return best_thr, best_f1


def load_params():
    if os.path.exists(PARAMS_PATH):
        with open(PARAMS_PATH, encoding='utf-8') as f:
            return json.load(f)
    return {'samples': [], 'threshold': None}


def save_params(params):
    os.makedirs(os.path.dirname(os.path.abspath(PARAMS_PATH)), exist_ok=True)
    with open(PARAMS_PATH, 'w', encoding='utf-8') as f:
        json.dump(params, f, indent=2)


def main():
    p = argparse.ArgumentParser(description='Aprende threshold de atividade a partir de anotacoes manuais')
    p.add_argument('video',       help='Video anotado')
    p.add_argument('annotations', help='JSON de anotacoes manuais (do point_marker.py)')
    p.add_argument('--poly',      default=None,
                   help='Poligono ROI (recomendado para focar na quadra)')
    p.add_argument('--skip',      type=int, default=2,
                   help='Processar 1 em cada N frames para frame-diff (padrao: 2)')
    p.add_argument('--reset',     action='store_true',
                   help='Descarta amostras anteriores e comeca do zero')
    args = p.parse_args()

    with open(args.annotations, encoding='utf-8') as f:
        ann = json.load(f)

    segments = ann.get('segments', ann.get('points', []))
    segments = [s for s in segments if s.get('label', 'point') == 'point']
    if not segments:
        print('ERRO: nenhum segmento com label="point" encontrado nas anotacoes.')
        sys.exit(1)

    # tenta pegar poly do arquivo de anotacoes se nao passado
    poly_str = args.poly or ann.get('poly')
    poly_pts = parse_polygon(poly_str) if poly_str else None
    if poly_pts is None:
        print('  AVISO: sem --poly, o frame-diff usa o frame inteiro (menos preciso)')

    signal, fps, n_frames = compute_frame_diff_signal(args.video, poly_pts, skip=args.skip)
    labels = labels_from_segments(segments, n_frames, fps)

    n_pos = int(labels.sum())
    n_neg = int((~labels).sum())
    print(f'  Frames anotados: {n_pos} em rally, {n_neg} em pausa')

    thr, f1 = find_best_threshold(signal, labels)
    print(f'  Melhor threshold: {thr:.2f}  (F1={f1:.3f})')

    # estatisticas do sinal
    sig_rally = signal[labels]
    sig_pause = signal[~labels]
    print(f'  Sinal em rally: media={sig_rally.mean():.1f}  desvio={sig_rally.std():.1f}')
    print(f'  Sinal em pausa: media={sig_pause.mean():.1f}  desvio={sig_pause.std():.1f}')

    # acumula amostras
    params = {} if args.reset else load_params()
    samples = params.get('samples', [])
    samples.append({
        'video':     args.video,
        'threshold': float(thr),
        'f1':        float(f1),
        'n_rally':   n_pos,
        'n_pause':   n_neg,
    })
    params['samples'] = samples

    # threshold global = media ponderada pelo numero de frames
    total_w = sum(s['n_rally'] + s['n_pause'] for s in samples)
    global_thr = sum(
        s['threshold'] * (s['n_rally'] + s['n_pause']) for s in samples
    ) / max(total_w, 1)
    params['threshold'] = round(float(global_thr), 4)
    params['poly']       = poly_str  # salva a ROI junto

    save_params(params)
    print(f'\n  Threshold global (media de {len(samples)} video(s)): {params["threshold"]:.2f}')
    print(f'  Parametros salvos em: {PARAMS_PATH}')
    print()
    print('Para auto-segmentar um novo video:')
    if poly_str:
        print(f'  .venv\\Scripts\\python.exe scripts/auto_segments.py <video> --poly {poly_str}')
    else:
        print(f'  .venv\\Scripts\\python.exe scripts/auto_segments.py <video>')


if __name__ == '__main__':
    main()
