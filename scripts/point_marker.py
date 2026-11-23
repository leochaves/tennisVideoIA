"""Ferramenta de marcacao manual de pontos de tenis.

Use para anotar inicio/fim de cada ponto (rally) em um video.
As anotacoes sao salvas em JSON compativel com cut_by_segments.py
e podem ser usadas para treinar o auto_segments.py.

Controles:
  Space      — play / pause
  S          — marca INICIO do ponto (no tempo atual)
  E          — marca FIM do ponto (no tempo atual)
  Z          — desfaz o ultimo segmento
  Left/Right — retrocede/avanca 3 segundos
  ,  /  .    — retrocede/avanca 1 frame
  [ / ]      — velocidade 0.5x / 2x
  Q          — salva e sai
  Esc        — sai SEM salvar

Uso:
  python scripts/point_marker.py videos/sample3.mp4
  python scripts/point_marker.py videos/sample3.mp4 --out videos/sample3_points_manual.json
  python scripts/point_marker.py videos/sample3.mp4 --poly 1889,294,...  # mostra ROI
"""
import argparse
import json
import os
import sys
import time

import cv2
import numpy as np

# cores
COL_HUD     = (255, 255, 255)
COL_ACTIVE  = (0, 255, 80)
COL_DONE    = (80, 200, 255)
COL_PENDING = (0, 180, 255)
COL_ROI     = (0, 220, 100)
COL_BG      = (0, 0, 0)

SEEK_S    = 3.0    # segundos para Left/Right
FONT      = cv2.FONT_HERSHEY_SIMPLEX
SPEEDS    = [0.25, 0.5, 1.0, 2.0, 4.0]


def parse_polygon(poly_str):
    nums = [int(x) for x in poly_str.split(',')]
    return np.array(list(zip(nums[::2], nums[1::2])), dtype=np.int32)


def fmt_time(t):
    m = int(t) // 60
    s = t - m * 60
    return f'{m:02d}:{s:05.2f}'


def draw_hud(frame, state):
    h, w = frame.shape[:2]
    overlay = frame.copy()

    # barra de progresso
    bar_y = h - 28
    bar_h = 8
    bar_x0, bar_x1 = 10, w - 10
    cv2.rectangle(overlay, (bar_x0, bar_y), (bar_x1, bar_y + bar_h), (60, 60, 60), -1)
    dur = state['duration']
    if dur > 0:
        prog = int((bar_x1 - bar_x0) * state['pos_s'] / dur)
        cv2.rectangle(overlay, (bar_x0, bar_y), (bar_x0 + prog, bar_y + bar_h), (180, 180, 180), -1)

    # segmentos marcados na barra
    for seg in state['segments']:
        x0 = bar_x0 + int((bar_x1 - bar_x0) * seg['start'] / max(dur, 1))
        x1 = bar_x0 + int((bar_x1 - bar_x0) * seg['end']   / max(dur, 1))
        cv2.rectangle(overlay, (x0, bar_y), (max(x1, x0 + 2), bar_y + bar_h), COL_DONE, -1)

    # segmento em andamento
    if state['mark_start'] is not None:
        x0 = bar_x0 + int((bar_x1 - bar_x0) * state['mark_start'] / max(dur, 1))
        x1 = bar_x0 + int((bar_x1 - bar_x0) * state['pos_s']       / max(dur, 1))
        cv2.rectangle(overlay, (x0, bar_y), (max(x1, x0 + 2), bar_y + bar_h), COL_ACTIVE, -1)

    cv2.addWeighted(overlay, 0.85, frame, 0.15, 0, frame)

    # texto principal
    speed_str = f'x{SPEEDS[state["speed_idx"]]:.2g}'
    play_str  = 'PLAY' if state['playing'] else 'PAUSE'
    status    = f'{play_str} {speed_str}  {fmt_time(state["pos_s"])} / {fmt_time(dur)}'
    cv2.putText(frame, status, (12, 22), FONT, 0.6, COL_HUD, 1, cv2.LINE_AA)

    # segmentos marcados
    n = len(state['segments'])
    cv2.putText(frame, f'Segmentos: {n}', (12, 44), FONT, 0.55, COL_DONE, 1, cv2.LINE_AA)

    # marca inicio ativa
    if state['mark_start'] is not None:
        txt = f'INICIO marcado em {fmt_time(state["mark_start"])}  —  pressione E para fechar'
        cv2.putText(frame, txt, (12, 66), FONT, 0.55, COL_ACTIVE, 1, cv2.LINE_AA)

    # ultimo aviso
    if state.get('msg') and (time.time() - state.get('msg_t', 0) < 2.0):
        cv2.putText(frame, state['msg'], (12, h - 42), FONT, 0.55, (80, 255, 255), 1, cv2.LINE_AA)

    # atalhos (canto inferior direito)
    hints = ['S=inicio  E=fim  Z=desfaz  Space=play/pause',
             'Left/Right=+-3s  ,/.=frame  [/]=velocidade  Q=salvar  Esc=sair']
    for i, hint in enumerate(reversed(hints)):
        cv2.putText(frame, hint, (12, bar_y - 10 - i * 18), FONT, 0.42, (160, 160, 160), 1, cv2.LINE_AA)


def run(video_path, out_path, poly_str, display_w):
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        print(f'ERRO: nao consigo abrir {video_path}')
        sys.exit(1)

    fps      = cap.get(cv2.CAP_PROP_FPS) or 30.0
    n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    duration = n_frames / fps
    orig_w   = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    orig_h   = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    scale = display_w / orig_w if display_w else 1.0
    disp_w = int(orig_w * scale)
    disp_h = int(orig_h * scale)

    poly_pts = parse_polygon(poly_str) if poly_str else None

    state = {
        'playing':    False,
        'pos_s':      0.0,
        'duration':   duration,
        'mark_start': None,
        'segments':   [],
        'speed_idx':  2,   # SPEEDS[2] = 1.0
        'msg':        '',
        'msg_t':      0.0,
    }

    def notify(msg):
        state['msg']   = msg
        state['msg_t'] = time.time()
        print(msg)

    def current_frame():
        return int(state['pos_s'] * fps)

    def seek(target_s):
        target_s = max(0.0, min(duration, target_s))
        state['pos_s'] = target_s
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(target_s * fps))

    win = 'Point Marker  —  Q=salvar  Esc=sair'
    cv2.namedWindow(win, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(win, disp_w, disp_h)

    ret, frame = cap.read()
    last_tick  = time.time()
    last_frame_read = 0

    while True:
        now = time.time()
        dt  = now - last_tick
        last_tick = now

        if state['playing']:
            speed = SPEEDS[state['speed_idx']]
            state['pos_s'] = min(state['pos_s'] + dt * speed, duration)
            target_fi = int(state['pos_s'] * fps)
            if target_fi > last_frame_read:
                ret, frame = cap.read()
                if not ret:
                    state['playing'] = False
                    state['pos_s']   = duration
                else:
                    last_frame_read = target_fi

        if frame is None:
            break

        vis = cv2.resize(frame, (disp_w, disp_h)) if scale != 1.0 else frame.copy()

        # desenha ROI
        if poly_pts is not None:
            scaled = (poly_pts * scale).astype(np.int32)
            cv2.polylines(vis, [scaled], isClosed=True, color=COL_ROI, thickness=1)

        draw_hud(vis, state)
        cv2.imshow(win, vis)

        wait_ms = max(1, int(1000 / (fps * SPEEDS[state['speed_idx']])) if state['playing'] else 30)
        key = cv2.waitKey(wait_ms) & 0xFF

        if key == ord('q') or key == ord('Q'):
            break

        elif key == 27:  # Esc
            print('Saindo sem salvar.')
            cap.release()
            cv2.destroyAllWindows()
            return

        elif key == ord(' '):
            state['playing'] = not state['playing']

        elif key == ord('s') or key == ord('S'):
            state['mark_start'] = state['pos_s']
            notify(f'INICIO marcado: {fmt_time(state["pos_s"])}')

        elif key == ord('e') or key == ord('E'):
            if state['mark_start'] is None:
                notify('Pressione S primeiro para marcar o inicio')
            elif state['pos_s'] <= state['mark_start']:
                notify('FIM deve ser depois do INICIO')
            else:
                seg = {
                    'label':    'point',
                    'start':    round(state['mark_start'], 3),
                    'end':      round(state['pos_s'], 3),
                    'duration': round(state['pos_s'] - state['mark_start'], 3),
                    'n_shots':  0,
                }
                state['segments'].append(seg)
                state['mark_start'] = None
                notify(f'Segmento {len(state["segments"])} salvo: '
                       f'{fmt_time(seg["start"])} - {fmt_time(seg["end"])}')

        elif key == ord('z') or key == ord('Z'):
            if state['mark_start'] is not None:
                state['mark_start'] = None
                notify('Inicio cancelado')
            elif state['segments']:
                removed = state['segments'].pop()
                notify(f'Segmento removido: {fmt_time(removed["start"])} - {fmt_time(removed["end"])}')

        elif key == 81 or key == ord(','):   # Left ou ,
            state['playing'] = False
            delta = (1 / fps) if (key == ord(',')) else SEEK_S
            seek(state['pos_s'] - delta)
            ret, frame = cap.read()
            if ret:
                last_frame_read = current_frame()

        elif key == 83 or key == ord('.'):   # Right ou .
            state['playing'] = False
            delta = (1 / fps) if (key == ord('.')) else SEEK_S
            seek(state['pos_s'] + delta)
            ret, frame = cap.read()
            if ret:
                last_frame_read = current_frame()

        elif key == ord('['):
            state['speed_idx'] = max(0, state['speed_idx'] - 1)
            notify(f'Velocidade: x{SPEEDS[state["speed_idx"]]}')

        elif key == ord(']'):
            state['speed_idx'] = min(len(SPEEDS) - 1, state['speed_idx'] + 1)
            notify(f'Velocidade: x{SPEEDS[state["speed_idx"]]}')

    cap.release()
    cv2.destroyAllWindows()

    if not state['segments']:
        print('Nenhum segmento marcado.')
        return

    # ordena por inicio
    state['segments'].sort(key=lambda x: x['start'])

    out_data = {
        'video':    video_path,
        'source':   'manual',
        'segments': state['segments'],
    }
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(out_data, f, indent=2, ensure_ascii=False)

    print(f'\n{len(state["segments"])} segmentos salvos em: {out_path}')
    for i, s in enumerate(state['segments']):
        print(f'  [{i+1:2d}] {fmt_time(s["start"])} - {fmt_time(s["end"])}  ({s["duration"]:.1f}s)')
    print()
    print('Para treinar o auto-detector:')
    print(f'  .venv\\Scripts\\python.exe scripts/segment_learner.py {video_path} {out_path}')
    print()
    print('Para cortar os highlights:')
    print(f'  .venv\\Scripts\\python.exe scripts/cut_by_segments.py {video_path} {out_path} --filter-label point')


def main():
    p = argparse.ArgumentParser(description='Marcacao manual de pontos de tenis')
    p.add_argument('video',    help='Video de entrada')
    p.add_argument('--out',    default=None,
                   help='JSON de saida (default: <video>_points_manual.json)')
    p.add_argument('--poly',   default=None,
                   help='Poligono ROI para desenhar (opcional)')
    p.add_argument('--width',  type=int, default=1280,
                   help='Largura da janela de display (padrao: 1280)')
    args = p.parse_args()

    out_path = args.out or (os.path.splitext(args.video)[0] + '_points_manual.json')
    run(args.video, out_path, args.poly, args.width)


if __name__ == '__main__':
    main()
