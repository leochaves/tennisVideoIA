"""Revisor interativo de golpes — feedback visual para melhorar o pipeline.

FLUXO DE USO:
  1. Assista o vídeo anotado e note os erros
  2. Rode este script para corrigir golpe a golpe
  3. As correções são salvas em _corrections.json
  4. Rode classify_shots.py com --corrections para aplicar
  5. Acumule correções de vários vídeos → rode build_classifier.py para treinar

MODOS:
  review    — cicla por cada golpe detectado com ±2s de contexto
  freeplay  — reproduz o vídeo completo, você adiciona / remove golpes

USO:
  # Revisar golpes detectados
  python scripts/shot_reviewer.py videos/sample6.mp4 --shots videos/sample6_shots.json

  # Adicionar golpes que foram perdidos (freeplay)
  python scripts/shot_reviewer.py videos/sample6.mp4 --shots videos/sample6_shots.json --mode freeplay

  # Usar o vídeo anotado (recomendado - já tem trilha da bola e labels)
  python scripts/shot_reviewer.py videos/sample6_annotated.mp4 --shots videos/sample6_shots.json

CONTROLES (review):
  Space      — play / pausar
  → / n      — próximo golpe
  ← / p      — golpe anterior
  f          — reclassificar como forehand
  b          — reclassificar como backhand
  s          — reclassificar como serve
  m          — reclassificar como smash
  d          — remover este golpe (falso positivo)
  q          — salvar e sair

CONTROLES (freeplay):
  Space      — play / pausar
  → / .      — avançar 30 frames
  ← / ,      — retroceder 30 frames
  Shift+→    — avançar 5 frames (fino)
  Shift+←    — retroceder 5 frames (fino)
  f/b/s/m    — adicionar golpe no frame atual
  d          — remover golpe mais próximo (±15 frames)
  q          — salvar e sair
"""
import argparse
import json
import os
import sys

import cv2
import numpy as np

# ── paleta de cores por tipo de golpe ────────────────────────────────────────
COLOR_MAP = {
    'forehand':  (0, 220, 0),
    'backhand':  (0, 140, 255),
    'serve':     (0, 0, 220),
    'smash':     (180, 0, 220),
    'unknown':   (130, 130, 130),
    'DELETED':   (60, 60, 60),
    'ADDED':     (0, 220, 220),
}

SHOT_KEYS = {
    ord('f'): 'forehand',
    ord('b'): 'backhand',
    ord('s'): 'serve',
    ord('m'): 'smash',
    ord('u'): 'unknown',
}

LEGEND_REVIEW = (
    "[f]forehand  [b]backhand  [s]serve  [m]smash  [d]remover  "
    "[n/->]proximo  [p/<-]anterior  [Space]pause  [q]sair+salvar"
)
LEGEND_FREE = (
    "[f/b/s/m]adicionar golpe  [d]remover  [,/<-]recuar30  [./>]avancar30  "
    "[Space]pause  [q]sair+salvar"
)


# ── helpers ───────────────────────────────────────────────────────────────────

def load_shots(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)['shots']


def save_corrections(path, corrections_list):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'corrections': corrections_list}, f, indent=2, ensure_ascii=False)


def draw_hud(frame, line1, line2, legend, color=(255, 255, 255)):
    h, w = frame.shape[:2]
    # fundo semi-transparente no topo
    overlay = frame.copy()
    cv2.rectangle(overlay, (0, 0), (w, 90), (0, 0, 0), -1)
    cv2.addWeighted(overlay, 0.6, frame, 0.4, 0, frame)
    # fundo na base
    cv2.rectangle(overlay, (0, h - 44), (w, h), (0, 0, 0), -1)
    cv2.addWeighted(overlay, 0.6, frame, 0.4, 0, frame)

    if line1:
        cv2.putText(frame, line1, (10, 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.75, color, 2, cv2.LINE_AA)
    if line2:
        cv2.putText(frame, line2, (10, 65),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 240, 240), 1, cv2.LINE_AA)
    cv2.putText(frame, legend, (8, h - 8),
                cv2.FONT_HERSHEY_SIMPLEX, 0.4, (190, 190, 190), 1, cv2.LINE_AA)


def draw_clip_timeline(frame, clip_pos, clip_len, center_clip_pos,
                       neighbors, neighbor_color_map):
    """Barra de progresso do clip com marcadores de golpes.

    center_clip_pos : posição dentro do clip do golpe-alvo
    neighbors       : lista de (clip_pos, shot_type) dos outros golpes no clip
    """
    h, w = frame.shape[:2]
    bar_y = h - 28          # linha do timeline (acima da legenda)
    bar_x0, bar_x1 = 8, w - 8
    bar_w = bar_x1 - bar_x0

    # linha de fundo
    cv2.line(frame, (bar_x0, bar_y), (bar_x1, bar_y), (80, 80, 80), 2)

    # marcadores dos golpes vizinhos (pequenos círculos dimmed)
    for npos, ntype in neighbors:
        nx = bar_x0 + int(npos / max(clip_len - 1, 1) * bar_w)
        col = neighbor_color_map.get(ntype, (130, 130, 130))
        col_dim = tuple(int(c * 0.55) for c in col)
        cv2.circle(frame, (nx, bar_y), 5, col_dim, -1)
        # label pequeno acima
        cv2.putText(frame, ntype[:3].upper(), (nx - 12, bar_y - 8),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.35, col_dim, 1, cv2.LINE_AA)

    # marcador do golpe alvo (triângulo / losango destacado)
    tx = bar_x0 + int(center_clip_pos / max(clip_len - 1, 1) * bar_w)
    pts = np.array([[tx, bar_y - 9], [tx - 6, bar_y + 4], [tx + 6, bar_y + 4]], np.int32)
    cv2.fillPoly(frame, [pts], (255, 255, 255))

    # cursor de posição atual
    cx = bar_x0 + int(clip_pos / max(clip_len - 1, 1) * bar_w)
    cv2.line(frame, (cx, bar_y - 14), (cx, bar_y + 6), (0, 220, 220), 2)


def draw_neighbor_label(frame, shot_type, color_map):
    """Overlay no canto superior direito indicando um golpe VIZINHO neste frame."""
    h, w = frame.shape[:2]
    label = f'outro: {shot_type.upper()}'
    col = color_map.get(shot_type, (130, 130, 130))
    col_dim = tuple(int(c * 0.65) for c in col)
    ts = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.65, 2)[0]
    tx = w - ts[0] - 14
    # fundo
    cv2.rectangle(frame, (tx - 6, 6), (w - 6, 34), (0, 0, 0), -1)
    cv2.rectangle(frame, (tx - 6, 6), (w - 6, 34), col_dim, 1)
    cv2.putText(frame, label, (tx, 26),
                cv2.FONT_HERSHEY_SIMPLEX, 0.65, col_dim, 2, cv2.LINE_AA)


def frame_border(frame, color, thickness=6):
    h, w = frame.shape[:2]
    cv2.rectangle(frame, (0, 0), (w - 1, h - 1), color, thickness)


# ── modo REVIEW ───────────────────────────────────────────────────────────────

def review_mode(video_path, shots, out_corrections):
    """Cicla por cada golpe detectado com ±60 frames de contexto."""
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        print(f'Erro: não consigo abrir {video_path}')
        sys.exit(1)

    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    CONTEXT = int(fps * 2)  # ±2 segundos

    corrections = {}  # frame → dict
    working = [dict(s) for s in shots]

    shot_idx = 0
    cv2.namedWindow('Shot Reviewer', cv2.WINDOW_NORMAL)
    cv2.resizeWindow('Shot Reviewer', 1280, 720)
    print(f'\n  {len(working)} golpes  |  use [n/p] para navegar  |  [q] para salvar e sair\n')

    while True:
        if shot_idx < 0:
            shot_idx = 0
        if shot_idx >= len(working):
            print('Fim dos golpes. Pressione [q] para salvar.')
            shot_idx = len(working) - 1

        shot = working[shot_idx]
        center = shot['frame']
        f_start = max(0, center - CONTEXT)
        f_end   = min(total_frames - 1, center + CONTEXT)

        # carrega clip
        cap.set(cv2.CAP_PROP_POS_FRAMES, f_start)
        clip = []
        for _ in range(f_end - f_start + 1):
            ret, frm = cap.read()
            if not ret:
                break
            clip.append(frm)

        if not clip:
            shot_idx += 1
            continue

        clip_pos = min(CONTEXT, len(clip) - 1)
        center_clip_pos = min(CONTEXT, len(clip) - 1)  # posição do alvo dentro do clip
        paused = False
        status = ''
        action_done = False  # para avançar automaticamente após correção

        # golpes vizinhos que caem dentro deste clip (exceto o próprio alvo)
        neighbors_in_clip = []
        for other in working:
            if other['frame'] == center:
                continue
            if f_start <= other['frame'] <= f_end:
                nclip_pos = other['frame'] - f_start
                neighbors_in_clip.append((nclip_pos, other.get('shot_type', 'unknown')))

        while True:
            disp = clip[clip_pos].copy()
            fi = f_start + clip_pos

            # borda colorida quando está no frame do impacto (±3 frames)
            stype = shot.get('shot_type', 'unknown')
            color = COLOR_MAP.get(stype, (200, 200, 200))
            if abs(fi - center) <= 3:
                frame_border(disp, color)

            # label de golpe vizinho se estiver perto de um deles
            for npos, ntype in neighbors_in_clip:
                nframe = f_start + npos
                if abs(fi - nframe) <= 3:
                    draw_neighbor_label(disp, ntype, COLOR_MAP)
                    break

            # indicador de distância para o frame alvo
            dist = fi - center
            if abs(dist) > 3:
                dist_str = f'{abs(dist)}f {"antes" if dist < 0 else "apos"} impacto'
            else:
                dist_str = '*** IMPACTO ***'

            line1 = (f"Golpe {shot_idx + 1}/{len(working)}:  {stype.upper()}"
                     f"  |  frame {shot['frame']}  t={shot['time']:.1f}s"
                     f"  |  {dist_str}")
            draw_hud(disp, line1, status, LEGEND_REVIEW, color)

            # mini-timeline do clip
            draw_clip_timeline(disp, clip_pos, len(clip), center_clip_pos,
                               neighbors_in_clip, COLOR_MAP)

            cv2.imshow('Shot Reviewer', disp)
            delay = max(1, int(1000 / fps)) if not paused else 50
            key = cv2.waitKey(delay) & 0xFF

            if key == ord('q'):
                cap.release()
                cv2.destroyAllWindows()
                _finish(out_corrections, corrections)
                return

            elif key == ord(' '):
                paused = not paused
                status = 'PAUSADO' if paused else ''

            elif key in (ord('n'), 110, 83, ord('>')):   # n → >
                shot_idx += 1
                break

            elif key in (ord('p'), 112, 81, ord('<')):   # p ← <
                shot_idx = max(shot_idx - 1, 0)
                break

            elif key in SHOT_KEYS:
                new_type = SHOT_KEYS[key]
                corrections[center] = {
                    'frame': center,
                    'time':  shot['time'],
                    'action': 'reclassify',
                    'shot_type': new_type,
                    'original': shot['shot_type'],
                }
                working[shot_idx]['shot_type'] = new_type
                shot['shot_type'] = new_type
                status = f'✔ reclassificado → {new_type.upper()}'
                print(f'  [{shot_idx+1}] frame {center}: {corrections[center]["original"]} → {new_type}')

            elif key == ord('d'):
                corrections[center] = {
                    'frame': center,
                    'time':  shot['time'],
                    'action': 'delete',
                    'original': shot['shot_type'],
                }
                working[shot_idx]['shot_type'] = 'DELETED'
                shot['shot_type'] = 'DELETED'
                status = '✖ golpe marcado como REMOVIDO'
                print(f'  [{shot_idx+1}] frame {center}: REMOVIDO ({corrections[center]["original"]})')

            # avança automaticamente ao chegar no fim do clip
            if not paused:
                clip_pos = (clip_pos + 1) % len(clip)

    cap.release()
    cv2.destroyAllWindows()
    _finish(out_corrections, corrections)


# ── modo FREEPLAY ─────────────────────────────────────────────────────────────

def freeplay_mode(video_path, shots, out_corrections):
    """Reproduz o vídeo completo; user adiciona / remove golpes ao vivo."""
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        print(f'Erro: não consigo abrir {video_path}')
        sys.exit(1)

    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))

    corrections = {}
    # mapa rápido frame→shot para highlight
    shot_map = {s['frame']: dict(s) for s in shots}

    frame_idx = 0
    paused = False
    status = ''
    status_ttl = 0  # frames restantes para mostrar status

    cv2.namedWindow('Shot Reviewer - FreePlay', cv2.WINDOW_NORMAL)
    cv2.resizeWindow('Shot Reviewer - FreePlay', 1280, 720)
    print(f'\n  Modo freeplay  |  [f/b/s/m] adicionar  |  [d] remover  |  [q] sair\n')

    while True:
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
        ret, frame = cap.read()
        if not ret:
            frame_idx = 0
            continue

        disp = frame.copy()
        h, w = disp.shape[:2]

        # procura golpe próximo (±8 frames) para mostrar highlight
        near_shot = None
        for sf in sorted(shot_map, key=lambda f: abs(f - frame_idx)):
            if abs(sf - frame_idx) <= 8:
                near_shot = shot_map[sf]
            break

        if near_shot:
            stype = near_shot.get('shot_type', 'unknown')
            color = COLOR_MAP.get(stype, (200, 200, 200))
            frame_border(disp, color, 5)
            # label no centro
            label = stype.upper()
            ts = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 2.0, 4)[0]
            tx = (w - ts[0]) // 2
            ty = h // 2
            cv2.putText(disp, label, (tx, ty),
                        cv2.FONT_HERSHEY_SIMPLEX, 2.0, color, 4, cv2.LINE_AA)

        t = frame_idx / fps
        line1 = f'frame {frame_idx}  t={t:.2f}s   {"[PAUSADO]" if paused else ""}'
        status_txt = status if status_ttl > 0 else ''
        draw_hud(disp, line1, status_txt, LEGEND_FREE)
        status_ttl = max(0, status_ttl - 1)

        # mini timeline de golpes na base
        if shots:
            bar_y = h - 35
            cv2.line(disp, (0, bar_y), (w, bar_y), (60, 60, 60), 1)
            # posição atual
            cx = int(frame_idx / total_frames * w)
            cv2.line(disp, (cx, bar_y - 6), (cx, bar_y + 6), (255, 255, 255), 2)
            for sf, sv in shot_map.items():
                sx = int(sf / total_frames * w)
                col = COLOR_MAP.get(sv.get('shot_type', ''), (150, 150, 150))
                cv2.circle(disp, (sx, bar_y), 4, col, -1)

        cv2.imshow('Shot Reviewer - FreePlay', disp)
        delay = max(1, int(1000 / fps)) if not paused else 50
        key = cv2.waitKey(delay) & 0xFF

        if key == ord('q'):
            break

        elif key == ord(' '):
            paused = not paused

        elif key in (83, ord('.'), ord('>')):   # → . >
            frame_idx = min(frame_idx + 30, total_frames - 1)

        elif key in (81, ord(','), ord('<')):   # ← , <
            frame_idx = max(frame_idx - 30, 0)

        elif key == ord(']'):   # avanço fino
            frame_idx = min(frame_idx + 5, total_frames - 1)

        elif key == ord('['):   # recuo fino
            frame_idx = max(frame_idx - 5, 0)

        elif key in SHOT_KEYS:
            stype = SHOT_KEYS[key]
            corrections[frame_idx] = {
                'frame': frame_idx,
                'time':  round(frame_idx / fps, 3),
                'action': 'add',
                'shot_type': stype,
            }
            shot_map[frame_idx] = {'frame': frame_idx, 'shot_type': stype}
            status = f'ADICIONADO: {stype.upper()} @ frame {frame_idx}'
            status_ttl = int(fps * 2)
            print(f'  + ADICIONADO {stype} @ frame {frame_idx}  t={frame_idx/fps:.2f}s')

        elif key == ord('d'):
            # remove o golpe mais próximo dentro de ±15 frames
            if shot_map:
                nearest = min(shot_map.keys(), key=lambda sf: abs(sf - frame_idx))
                if abs(nearest - frame_idx) <= 15:
                    orig = shot_map[nearest].get('shot_type', '?')
                    corrections[nearest] = {
                        'frame': nearest,
                        'time':  round(nearest / fps, 3),
                        'action': 'delete',
                        'original': orig,
                    }
                    del shot_map[nearest]
                    status = f'REMOVIDO golpe @ frame {nearest}'
                    status_ttl = int(fps * 2)
                    print(f'  - REMOVIDO {orig} @ frame {nearest}')
                else:
                    status = 'Nenhum golpe próximo (±15 frames)'
                    status_ttl = int(fps * 1.5)

        if not paused:
            frame_idx = min(frame_idx + 1, total_frames - 1)
            if frame_idx == total_frames - 1:
                paused = True
                status = 'Fim do vídeo — [q] para salvar'
                status_ttl = 9999

    cap.release()
    cv2.destroyAllWindows()
    _finish(out_corrections, corrections)


# ── salvar + summary ──────────────────────────────────────────────────────────

def _finish(out_path, corrections):
    items = list(corrections.values())
    save_corrections(out_path, items)
    adds    = sum(1 for c in items if c['action'] == 'add')
    deletes = sum(1 for c in items if c['action'] == 'delete')
    reclf   = sum(1 for c in items if c['action'] == 'reclassify')
    print(f'\n  Correções salvas: {out_path}')
    print(f'  Total: {len(items)}  (add={adds}  delete={deletes}  reclassify={reclf})')
    print(f'\n  Para aplicar:')
    shots_json = out_path.replace('_corrections.json', '_shots.json')
    print(f'  python scripts/classify_shots.py <ball.csv> <pose.csv>'
          f' --corrections {out_path} --out {shots_json}')


# ── main ──────────────────────────────────────────────────────────────────────

def main():
    p = argparse.ArgumentParser(
        description='Revisor interativo de golpes — feedback visual',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument('video',   help='Vídeo original ou anotado (recomendado: _annotated.mp4)')
    p.add_argument('--shots', required=True, help='JSON de golpes (_shots.json)')
    p.add_argument('--mode',  choices=['review', 'freeplay'], default='review',
                   help='review=cicla por golpes; freeplay=vídeo completo (padrão: review)')
    p.add_argument('--out',   default=None, help='JSON de correções de saída')
    args = p.parse_args()

    base = os.path.splitext(args.shots)[0].replace('_shots', '')
    out_corrections = args.out or (base + '_corrections.json')

    print(f'Vídeo:       {args.video}')
    print(f'Golpes:      {args.shots}')
    print(f'Correções → {out_corrections}')
    print(f'Modo:        {args.mode}')

    shots = load_shots(args.shots)
    print(f'{len(shots)} golpes carregados\n')

    if args.mode == 'review':
        review_mode(args.video, shots, out_corrections)
    else:
        freeplay_mode(args.video, shots, out_corrections)


if __name__ == '__main__':
    main()
