"""Seleciona visualmente um polígono de interesse em um vídeo.

Clique nos vértices da área desejada (ex: cantos da quadra).
Ao terminar, pressione ENTER para confirmar ou R para reiniciar.

Uso:
    python scripts/roi_selector.py videos/sample1.mp4
    python scripts/roi_selector.py videos/sample1.mp4 --frame 300
"""
import argparse
import json
import cv2
import numpy as np


points = []
frame_orig = None
WIN = 'Polígono ROI — clique vértices | ENTER=confirmar | R=reiniciar | Z=desfazer'


def redraw(img):
    vis = img.copy()
    for i, pt in enumerate(points):
        cv2.circle(vis, pt, 6, (0, 255, 255), -1)
        if i > 0:
            cv2.line(vis, points[i - 1], pt, (0, 255, 0), 2)
    if len(points) >= 3:
        # fecha o polígono com linha tracejada
        cv2.line(vis, points[-1], points[0], (0, 200, 0), 2, cv2.LINE_AA)
        overlay = vis.copy()
        poly = np.array(points, dtype=np.int32)
        cv2.fillPoly(overlay, [poly], (0, 255, 0))
        cv2.addWeighted(overlay, 0.15, vis, 0.85, 0, vis)
    cv2.imshow(WIN, vis)


def on_mouse(event, x, y, flags, param):
    if event == cv2.EVENT_LBUTTONDOWN:
        points.append((x, y))
        redraw(frame_orig)


def main():
    global points, frame_orig

    p = argparse.ArgumentParser()
    p.add_argument('video', help='vídeo de entrada')
    p.add_argument('--frame', type=int, default=0, help='índice do frame a exibir (default: 0)')
    args = p.parse_args()

    cap = cv2.VideoCapture(args.video)
    if not cap.isOpened():
        raise RuntimeError('Não foi possível abrir: ' + args.video)
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    frame_idx = min(args.frame, total - 1)
    cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
    ret, frame = cap.read()
    cap.release()
    if not ret:
        raise RuntimeError('Não foi possível ler o frame')

    frame_orig = frame.copy()

    print('Instruções:')
    print('  Clique esquerdo : adicionar vértice')
    print('  Z               : desfazer último vértice')
    print('  R               : reiniciar')
    print('  ENTER / ESPAÇO  : confirmar (mínimo 3 pontos)')
    print('  ESC             : sair sem salvar')
    print()

    cv2.namedWindow(WIN)
    cv2.setMouseCallback(WIN, on_mouse)
    redraw(frame_orig)

    while True:
        key = cv2.waitKey(20) & 0xFF
        if key in (13, 32):  # ENTER ou ESPAÇO
            if len(points) < 3:
                print('Selecione pelo menos 3 pontos.')
                continue
            break
        elif key == ord('r') or key == ord('R'):
            points = []
            redraw(frame_orig)
        elif key == ord('z') or key == ord('Z'):
            if points:
                points.pop()
            redraw(frame_orig)
        elif key == 27:  # ESC
            cv2.destroyAllWindows()
            print('Cancelado.')
            return

    cv2.destroyAllWindows()

    flat = ','.join(f'{x},{y}' for x, y in points)
    print(f'\nPolígono com {len(points)} vértices:')
    for i, pt in enumerate(points):
        print(f'  P{i}: {pt}')

    print(f'\nParâmetro para copiar:')
    print(f'  --poly {flat}')
    print()
    print('Exemplos de uso:')
    print(f'  .venv\\Scripts\\python.exe scripts\\yolo_detect.py <video> --out <out> --skip 2 --device cuda --model yolov8x.pt --imgsz 1280 --poly {flat}')
    print(f'  .venv\\Scripts\\python.exe scripts\\pose_detect.py <video> --skip 2 --device cuda --poly {flat}')


if __name__ == '__main__':
    main()
