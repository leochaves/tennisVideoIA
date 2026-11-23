"""
seguir_jogador.py — Câmera virtual 9:16 que segue o jogador perto da câmera.

Usado pelo render_highlights.py --vertical:
  1. Lê o trecho a 10 quadros/s em baixa resolução e detecta pessoas com YOLO;
     o jogador seguido é a maior pessoa com os pés na metade de baixo da imagem
     (ignora o adversário, que fica pequeno no fundo).
  2. Com bola=True, segue a bola em movimento (TrackNetV3), suave; quando o TrackNet
     perde a bola, a câmera vai de onde ela sumiu até onde reaparece.
  3. Interpola onde não achou e suaviza olhando para frente e para trás — como é
     offline, a câmera antecipa o movimento sem atraso.
"""

import os
import subprocess

import cv2
import numpy as np
from scipy import ndimage

FPS_TRACK = 10
LARG, ALT = 640, 360
MODELO = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'yolov8n.pt')
SUAVIZAR_S = 0.6   # maior = câmera mais lenta
SALTO_MAX = 0.06   # quanto o jogador anda (fração da largura) entre dois quadros de rastreio
FPS_BOLA = 30      # TrackNet precisa de quadros seguidos
JANELA = (9 / 16) / (16 / 9)   # largura da janela 9:16 num vídeo 16:9, em fração da largura
# câmera seguindo a bola
BOLA_SUAVIZAR_S = 0.5   # maior = câmera mais lenta e suave (olha para frente e para trás)
BOLA_BURACO_MAX_S = 2.5 # bola sumida até isso: a câmera vai direto de onde sumiu até onde reaparece
BOLA_SEGURA_S = 1.0     # bola sumida por mais tempo: fica onde sumiu isso e volta para o jogador
# trajetória de bola válida: detecções encadeadas, com tamanho e movimento mínimos
ELO_QUADROS = 4         # buraco máximo (quadros) entre duas detecções da mesma trajetória
ELO_DIST = 0.06         # quanto a bola anda (fração da imagem) por quadro, no máximo
TRAJ_MIN_DET = 5
TRAJ_MIN_DESLOC = 0.04  # menos que isso é bola parada (na mão, no chão)
_modelo = None
_modelo_bola = None


def _yolo():
    global _modelo
    if _modelo is None:
        import torch
        from ultralytics import YOLO
        _modelo = (YOLO(MODELO), 0 if torch.cuda.is_available() else 'cpu')
    return _modelo


def _quadros(video, inicio, duracao):
    cmd = ['ffmpeg', '-v', 'error', '-ss', f'{inicio:.3f}', '-t', f'{duracao:.3f}', '-i', video,
           '-an', '-vf', f'fps={FPS_TRACK},scale={LARG}:{ALT}', '-pix_fmt', 'bgr24', '-f', 'rawvideo', '-']
    dados = subprocess.run(cmd, capture_output=True).stdout
    n = len(dados) // (LARG * ALT * 3)
    return np.frombuffer(dados[:n * LARG * ALT * 3], np.uint8).reshape(n, ALT, LARG, 3)


def _escolher(caixas):
    """Centro x (0–1) do jogador em cada quadro; NaN onde não achou.

    Começa no quadro em que a maior pessoa na metade de baixo é maior (o jogador
    perto da câmera, com certeza) e segue para frente e para trás pegando sempre a
    pessoa mais próxima da posição anterior. Assim ele continua sendo seguido quando
    sobe à rede, e o adversário ou quem está fora da quadra não roubam a câmera.
    """
    n = len(caixas)
    centros = np.full(n, np.nan)
    cands = []
    for c in caixas:
        c = c[(c[:, 3] > ALT * 0.35) & (c[:, 3] - c[:, 1] > ALT * 0.08)]   # tira gente minúscula no fundo
        cands.append(c)
    areas = [((c[:, 2] - c[:, 0]) * (c[:, 3] - c[:, 1]) * (c[:, 3] > ALT * 0.5)).max(initial=0) for c in cands]
    if max(areas, default=0) == 0:
        return centros
    ancora = int(np.argmax(areas))
    c = cands[ancora]
    i = int(np.argmax((c[:, 2] - c[:, 0]) * (c[:, 3] - c[:, 1])))
    centros[ancora] = (c[i, 0] + c[i, 2]) / 2 / LARG

    for passo in (1, -1):
        ultimo, perdido = centros[ancora], 0
        for q in range(ancora + passo, n if passo > 0 else -1, passo):
            c = cands[q]
            if len(c):
                cx = (c[:, 0] + c[:, 2]) / 2 / LARG
                area = (c[:, 2] - c[:, 0]) * (c[:, 3] - c[:, 1])
                i = int(np.argmin(np.abs(cx - ultimo)))
                if abs(cx[i] - ultimo) > min(SALTO_MAX * (perdido + 1), 0.25):
                    i = None
                # alguém bem maior que o seguido (ou ele sumiu): é o jogador voltando ao quadro
                maior = int(np.argmax(area * (c[:, 3] > ALT * 0.5)))
                if c[maior, 3] > ALT * 0.5 and (i is None or area[maior] > 2 * area[i]):
                    i = maior
                if i is not None:
                    centros[q] = ultimo = cx[i]
                    perdido = 0
                    continue
            perdido += 1
    return centros


def _tracknet():
    global _modelo_bola
    if _modelo_bola is None:
        import torch
        import tracknet_detect
        dispositivo = 'cuda' if torch.cuda.is_available() else 'cpu'
        _modelo_bola = (tracknet_detect.load_model(tracknet_detect.WEIGHTS_DEFAULT, dispositivo), dispositivo)
    return _modelo_bola


def _bola(video, inicio, duracao):
    """Detecções da bola com TrackNetV3: array (quadro, x, y), x/y 0–1."""
    import torch
    import tracknet_detect as tn
    modelo, dispositivo = _tracknet()
    cmd = ['ffmpeg', '-v', 'error', '-ss', f'{inicio:.3f}', '-t', f'{duracao:.3f}', '-i', video, '-an',
           '-vf', f'fps={FPS_BOLA},scale={tn.IN_W}:{tn.IN_H}', '-pix_fmt', 'bgr24', '-f', 'rawvideo', '-']
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    tam = tn.IN_W * tn.IN_H * 3
    trio, lote, idx, dets = [], [], [], []

    def rodar():
        with torch.no_grad(), torch.autocast('cuda', dtype=torch.float16, enabled=dispositivo == 'cuda'):
            saida = modelo(torch.cat(lote).to(dispositivo))
        for hmap, q in zip(saida[:, 2].float().cpu().numpy(), idx):
            d = tn._heatmap_to_detection(hmap, 0.5, 1.0, 1.0)   # 1x1 = coordenadas 0–1
            if d is not None:
                dets.append((q, d[0], d[1]))
        lote.clear(); idx.clear()

    q = -1
    while len(buf := proc.stdout.read(tam)) == tam:
        q += 1
        trio = (trio + [np.frombuffer(buf, np.uint8).reshape(tn.IN_H, tn.IN_W, 3)])[-3:]
        if len(trio) == 3:
            lote.append(tn._preprocess_triplet(trio)); idx.append(q)
            if len(lote) == 8:   # 16 estoura os 8 GB da placa e fica 7x mais lento
                rodar()
    if lote:
        rodar()
    proc.wait()

    return np.array(dets).reshape(-1, 3)


def _em_movimento(dets):
    """Encadeia detecções (quadro, x, y) em trajetórias e fica só com a bola em jogo.

    Detecção solta (pisca-pisca, falso positivo) não forma trajetória; bola na mão
    ou no chão forma, mas quase não sai do lugar. Retorna lista de arrays (n, 3).
    """
    trajs = []
    for q, x, y in dets:
        melhor, dist_melhor = None, None
        for tr in trajs:
            q0, x0, y0 = tr[-1]
            if not 0 < q - q0 <= ELO_QUADROS:
                continue
            dist = np.hypot(x - x0, y - y0)
            if dist <= ELO_DIST * (q - q0) and (melhor is None or dist < dist_melhor):
                melhor, dist_melhor = tr, dist
        if melhor is None:
            trajs.append([(q, x, y)])
        else:
            melhor.append((q, x, y))
    validas = []
    for tr in map(np.array, trajs):
        desloc = max(np.ptp(tr[:, 1]), np.ptp(tr[:, 2]))
        if len(tr) >= TRAJ_MIN_DET and desloc >= TRAJ_MIN_DESLOC:
            validas.append(tr)
    return validas


def _camera_na_bola(jogador, t_track, trajs):
    """Câmera na bola em movimento, suave. Enquanto o TrackNet perde a bola entre duas
    trajetórias, a câmera vai direto de onde ela sumiu até onde reaparece (como é
    offline, sabemos onde); sem bola por muito tempo, volta para o jogador."""
    alvo = jogador.copy()
    trajs = sorted(trajs, key=lambda tr: tr[0, 0])
    for k, tr in enumerate(trajs):
        t = tr[:, 0] / FPS_BOLA
        dentro = (t_track >= t[0]) & (t_track <= t[-1])
        alvo[dentro] = np.interp(t_track[dentro], t, tr[:, 1])
        prox = trajs[k + 1] if k + 1 < len(trajs) else None
        if prox is not None and prox[0, 0] / FPS_BOLA - t[-1] <= BOLA_BURACO_MAX_S:
            t1 = prox[0, 0] / FPS_BOLA
            buraco = (t_track > t[-1]) & (t_track < t1)
            alvo[buraco] = np.interp(t_track[buraco], [t[-1], t1], [tr[-1, 1], prox[0, 1]])
        else:
            alvo[(t_track > t[-1]) & (t_track <= t[-1] + BOLA_SEGURA_S)] = tr[-1, 1]
    return ndimage.gaussian_filter1d(alvo, BOLA_SUAVIZAR_S * FPS_TRACK, mode='nearest')


def trajetoria(video, inicio, duracao, bola=False, em_jogo=None):
    """Retorna função t (segundos desde inicio) -> centro x da câmera (0–1).

    bola=False segue o jogador; bola=True segue a bola em movimento (TrackNetV3).
    em_jogo=(t0, t1), em segundos desde inicio: só vale bola nesse trecho (o ponto
    marcado); antes e depois a bola é morta e a câmera segue o jogador.
    """
    modelo, dispositivo = _yolo()
    quadros = _quadros(video, inicio, duracao)
    caixas = []   # por quadro: array (n, 4) x1 y1 x2 y2
    for k in range(0, len(quadros), 32):
        lote = list(quadros[k:k + 32])
        for r in modelo.predict(lote, classes=[0], conf=0.3, imgsz=640, device=dispositivo,
                                half=dispositivo != 'cpu', verbose=False):
            caixas.append(r.boxes.xyxy.cpu().numpy())
    centros = _escolher(caixas)

    ok = np.isfinite(centros)
    if not ok.any():
        return lambda t: (0.5, JANELA)
    t_track = np.arange(len(centros)) / FPS_TRACK
    alvo = np.interp(t_track, t_track[ok], centros[ok])
    if bola:
        dets = _bola(video, inicio, duracao)
        if em_jogo is not None:
            t_det = dets[:, 0] / FPS_BOLA
            dets = dets[(t_det >= em_jogo[0]) & (t_det <= em_jogo[1])]
        liso = _camera_na_bola(alvo, t_track, _em_movimento(dets))
        return lambda t: (float(np.interp(t, t_track, liso)), JANELA)
    liso = ndimage.gaussian_filter1d(alvo, SUAVIZAR_S * FPS_TRACK, mode='nearest')
    return lambda t: (float(np.interp(t, t_track, liso)), JANELA)


def recortar(quadro, cx, saida_w, saida_h, largura=JANELA):
    """Janela 9:16 da altura inteira centrada em cx (0–1), escalada para saida_w x saida_h.
    `largura` existe para quem chama poder passar o que trajetoria() devolve."""
    alt, larg = quadro.shape[:2]
    janela = round(alt * 9 / 16)
    x = int(np.clip(round(cx * larg - janela / 2), 0, larg - janela))
    return cv2.resize(quadro[:, x:x + janela], (saida_w, saida_h), interpolation=cv2.INTER_CUBIC)
