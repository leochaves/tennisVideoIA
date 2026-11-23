"""TrackNetV3 - rastreamento de bola de tenis por deep learning (90.53% accuracy).

Usa o modelo oficial do repositorio alenzenx/TrackNetV3 (clonado em
third_party/TrackNetV3 pelo setup_tracknet.py).

Arquitetura: VGG-like encoder-decoder com Attention (CBAM), 9 canais de
             entrada (3 frames RGB), 3 heatmaps de saida (sigmoid), 512x288.

Uso:
  python scripts/setup_tracknet.py                     # instala repo + pesos
  python scripts/tracknet_detect.py videos/sample6.mp4
  python scripts/tracknet_detect.py videos/foo.mp4 --threshold 0.4 --out videos/foo_ball.csv
"""
import argparse
import csv
import math
import os
import sys
from collections import deque

import cv2
import numpy as np
import torch

ROOT       = os.path.normpath(os.path.join(os.path.dirname(__file__), '..'))
REPO_DIR   = os.path.join(ROOT, 'third_party', 'TrackNetV3')
WEIGHTS_DEFAULT = os.path.join(ROOT, 'models', 'tracknet_weights.pt')

# resolucao interna do TrackNet (V2 e V3)
IN_W, IN_H = 512, 288


# -- carregamento do modelo ---------------------------------------------------

def load_model(weights_path, device='cuda'):
    """Carrega TrackNetV3 do repo clonado + pesos pre-treinados."""
    if not os.path.exists(REPO_DIR):
        print(f'ERRO: repositorio TrackNetV3 nao encontrado em {REPO_DIR}')
        print('Execute: python scripts/setup_tracknet.py')
        sys.exit(1)
    if not os.path.exists(weights_path):
        print(f'ERRO: pesos nao encontrados em {weights_path}')
        print('Execute: python scripts/setup_tracknet.py')
        sys.exit(1)

    sys.path.insert(0, REPO_DIR)
    try:
        from model import TrackNetV2 as TrackNet
    except ImportError as e:
        print(f'ERRO ao importar model.py do TrackNetV3: {e}')
        print(f'Repo: {REPO_DIR}')
        sys.exit(1)

    model = TrackNet()

    ckpt = torch.load(weights_path, map_location='cpu', weights_only=False)
    if isinstance(ckpt, dict):
        sd = ckpt.get('model_state_dict',
             ckpt.get('model',
             ckpt.get('state_dict', ckpt)))
    elif hasattr(ckpt, 'state_dict'):
        sd = ckpt.state_dict()
    else:
        sd = ckpt
    sd = {k.replace('module.', ''): v for k, v in sd.items()}

    try:
        model.load_state_dict(sd, strict=True)
    except RuntimeError as e:
        print(f'ERRO ao carregar pesos: {e}')
        print('Verifique se os pesos sao do TrackNetV3 (alenzenx/TrackNetV3).')
        sys.exit(1)

    model.eval()
    model.to(device)
    n_params = sum(p.numel() for p in model.parameters())
    print(f'  TrackNetV3 carregado: {os.path.basename(weights_path)}'
          f'  ({n_params / 1e6:.1f}M params)  [{device}]')
    return model


# -- pre-processamento --------------------------------------------------------

def _preprocess_triplet(frames_bgr):
    """3 frames BGR -> tensor (1, 9, 288, 512) float32 normalizado [0,1]."""
    channels = []
    for frm in frames_bgr:
        resized = cv2.resize(frm, (IN_W, IN_H))
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        channels.append(rgb.transpose(2, 0, 1))       # (3, H, W)
    stacked = np.concatenate(channels, axis=0)         # (9, H, W)
    return torch.from_numpy(stacked).unsqueeze(0)      # (1, 9, H, W)


# -- pos-processamento do heatmap ---------------------------------------------

def _heatmap_to_detection(heatmap_np, threshold, orig_w, orig_h):
    """Posicao da bola a partir de um heatmap 288x512.

    Retorna (xc, yc, diam, conf) em coordenadas originais, ou None.
    """
    peak_val = float(heatmap_np.max())
    if peak_val < threshold:
        return None

    py, px = np.unravel_index(int(np.argmax(heatmap_np)), heatmap_np.shape)

    blob_mask = heatmap_np > (threshold * 0.5)
    blob_area = float(blob_mask.sum())
    radius_tn = max(3.0, float(np.sqrt(blob_area / np.pi)))

    sx = orig_w / IN_W
    sy = orig_h / IN_H
    xc   = round(px * sx, 2)
    yc   = round(py * sy, 2)
    diam = round(min(max(radius_tn * 2 * max(sx, sy), 10.0), 60.0), 2)

    return xc, yc, diam, round(peak_val, 4)


# -- inferencia principal -----------------------------------------------------

def detect_balls(video_path, model, device, threshold=0.5, batch_size=8):
    """Processa o video frame a frame e retorna lista de deteccoes.

    Cada item: {time, frame, class, conf, xc, yc, w, h, interpolated}
    """
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        print(f'ERRO: nao consigo abrir {video_path}')
        sys.exit(1)

    fps      = cap.get(cv2.CAP_PROP_FPS) or 30.0
    n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    orig_h   = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    orig_w   = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    print(f'  {n_frames} frames  {orig_w}x{orig_h}  {fps:.1f}fps'
          f'  threshold={threshold}  batch={batch_size}')

    try:
        from tqdm import tqdm
        pbar = tqdm(total=n_frames, unit='fr', desc='TrackNetV3', ncols=80)
    except ImportError:
        pbar = None

    buf       = deque(maxlen=3)
    batch_t   = []
    batch_idx = []
    results   = []

    def _flush():
        if not batch_t:
            return
        tensor = torch.cat(batch_t, dim=0).to(device)
        with torch.no_grad():
            out = model(tensor)
        # TrackNetV3 output shape: (B, 3, H, W) - usamos o heatmap do 3 frame
        if out.shape[1] >= 3:
            heatmaps = out[:, 2].cpu().numpy()
        else:
            heatmaps = out[:, -1].cpu().numpy()
        for hmap, fi in zip(heatmaps, batch_idx):
            det = _heatmap_to_detection(hmap, threshold, orig_w, orig_h)
            if det is not None:
                xc, yc, diam, conf = det
                results.append({
                    'time':         round(fi / fps, 4),
                    'frame':        fi,
                    'class':        'sports ball',
                    'conf':         conf,
                    'xc':           xc,
                    'yc':           yc,
                    'w':            diam,
                    'h':            diam,
                    'interpolated': 0,
                })
        batch_t.clear()
        batch_idx.clear()

    fi = -1
    while True:
        ret, frame = cap.read()
        if not ret:
            break
        fi += 1
        if pbar:
            pbar.update(1)
        elif fi % 500 == 0:
            print(f'  frame {fi}/{n_frames} ({100 * fi / max(n_frames, 1):.0f}%)',
                  flush=True)

        buf.append(frame)
        if len(buf) < 3:
            continue

        batch_t.append(_preprocess_triplet(list(buf)))
        batch_idx.append(fi)

        if len(batch_t) >= batch_size:
            _flush()

    _flush()
    cap.release()
    if pbar:
        pbar.close()

    return results


# -- filtros pos-inferencia --------------------------------------------------

def parse_polygon(poly_str):
    """Converte '1889,294,1290,302,...' em array numpy (N,2) int32."""
    nums = [int(x) for x in poly_str.split(',')]
    pts = np.array(list(zip(nums[::2], nums[1::2])), dtype=np.int32)
    return pts


def filter_roi(results, poly_pts):
    """Remove deteccoes fora do poligono da quadra."""
    kept = []
    removed = 0
    for r in results:
        pt = (float(r['xc']), float(r['yc']))
        inside = cv2.pointPolygonTest(poly_pts, pt, measureDist=False)
        if inside >= 0:
            kept.append(r)
        else:
            removed += 1
    print(f'  Filtro ROI: {removed} deteccoes fora da quadra removidas')
    return kept


def filter_temporal(results, window=5, max_dist=80.0, min_neighbors=1):
    """Remove deteccoes isoladas sem vizinhos proximos nos frames adjacentes.

    Uma deteccao no frame F e mantida se houver pelo menos `min_neighbors`
    outras deteccoes nos frames [F-window, F+window] a menos de `max_dist` px.
    Isso elimina falsos positivos esporadicos (pipelines de fundo, logotipos, etc).
    """
    if not results:
        return results

    by_frame = {}
    for r in results:
        by_frame.setdefault(int(r['frame']), []).append(r)

    frames_sorted = sorted(by_frame.keys())

    kept = []
    removed = 0
    for fi in frames_sorted:
        for r in by_frame[fi]:
            xc, yc = float(r['xc']), float(r['yc'])
            neighbors = 0
            for fj in frames_sorted:
                if fj == fi:
                    continue
                if abs(fj - fi) > window:
                    continue
                for rj in by_frame[fj]:
                    d = math.hypot(float(rj['xc']) - xc, float(rj['yc']) - yc)
                    if d <= max_dist:
                        neighbors += 1
                        break
                if neighbors >= min_neighbors:
                    break
            if neighbors >= min_neighbors:
                kept.append(r)
            else:
                removed += 1

    print(f'  Filtro temporal: {removed} deteccoes isoladas removidas')
    return kept


# -- saida CSV ----------------------------------------------------------------

def save_csv(results, out_path):
    fields = ['time', 'frame', 'class', 'conf', 'xc', 'yc', 'w', 'h', 'interpolated']
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in results:
            w.writerow(r)
    print(f'  {len(results)} deteccoes -> {out_path}')


# -- CLI ----------------------------------------------------------------------

def main():
    p = argparse.ArgumentParser(
        description='TrackNetV3 - rastreamento de bola de tenis (90.53% accuracy)',
    )
    p.add_argument('video',         help='Video de entrada')
    p.add_argument('--weights',     default=WEIGHTS_DEFAULT,
                   help='Pesos TrackNetV3 (default: models/tracknet_weights.pt)')
    p.add_argument('--out',         default=None,
                   help='CSV de saida (default: <video>_ball.csv)')
    p.add_argument('--threshold',   type=float, default=0.5,
                   help='Threshold do heatmap 0-1 (padrao: 0.5; menor=mais recall)')
    p.add_argument('--batch-size',  type=int, default=8,
                   help='Triplets por batch na GPU (padrao: 8)')
    p.add_argument('--device',      default='auto',
                   help='cuda / cpu / auto (padrao: auto)')
    p.add_argument('--poly',        default=None,
                   help='Poligono ROI da quadra: x1,y1,x2,y2,... (remove deteccoes fora)')
    p.add_argument('--temporal-window', type=int, default=5,
                   help='Janela de frames para filtro temporal (padrao: 5; 0=desativa)')
    p.add_argument('--temporal-dist',   type=float, default=80.0,
                   help='Distancia maxima px para considerar vizinho temporal (padrao: 80)')
    args = p.parse_args()

    device = args.device
    if device == 'auto':
        device = 'cuda' if torch.cuda.is_available() else 'cpu'
    print(f'Dispositivo: {device}')

    out_path = args.out or (os.path.splitext(args.video)[0] + '_ball.csv')

    model = load_model(args.weights, device)

    print(f'Processando: {args.video}')
    results = detect_balls(args.video, model, device, args.threshold, args.batch_size)

    cap_tmp = cv2.VideoCapture(args.video)
    n_total = int(cap_tmp.get(cv2.CAP_PROP_FRAME_COUNT))
    cap_tmp.release()

    n_raw = len(results)
    print(f'  Deteccoes brutas: {n_raw}/{n_total} ({100.0*n_raw/max(n_total-2,1):.1f}%)')

    # -- filtro ROI (poligono da quadra) --------------------------------------
    if args.poly:
        poly_pts = parse_polygon(args.poly)
        results = filter_roi(results, poly_pts)

    # -- filtro de consistencia temporal --------------------------------------
    if args.temporal_window > 0:
        results = filter_temporal(results,
                                  window=args.temporal_window,
                                  max_dist=args.temporal_dist)

    pct = 100.0 * len(results) / max(n_total - 2, 1)
    print(f'  Deteccoes finais:  {len(results)}/{n_total} ({pct:.1f}%)')
    if pct < 30:
        print(f'  DICA: taxa baixa - tente --threshold {max(0.2, args.threshold - 0.15):.2f}')

    save_csv(results, out_path)


if __name__ == '__main__':
    main()
