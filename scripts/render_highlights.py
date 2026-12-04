#!/usr/bin/env python3
"""
render_highlights.py — Gera destaques de tênis com placar sobreposto.

Lê o JSON gerado pelo match_marker.py e gera vídeos recortados com um banner
de placar permanente no topo de cada frame, mostrando:
  - Nome dos jogadores
  - Games no set atual
  - Pontuação do game (0 / 15 / 30 / 40 / Deuce / Adv)
  - Sets completos (se houver)
  - Badge de vencedor nos últimos segundos de cada clip

Por padrão, concatena todos os pontos em um único highlights.mp4.
Com --individual, salva também cada ponto separado.

Uso:
  python scripts/render_highlights.py videos/sample3.mp4 videos/sample3_match.json
  python scripts/render_highlights.py videos/sample3.mp4 videos/sample3_match.json --p1 "Joao" --p2 "Pedro"
  python scripts/render_highlights.py videos/sample3.mp4 videos/sample3_match.json --out videos/highlights.mp4
  python scripts/render_highlights.py videos/sample3.mp4 videos/sample3_match.json --individual
  python scripts/render_highlights.py videos/sample3.mp4 videos/sample3_match.json --pre 2.0 --post 3.0
  python scripts/render_highlights.py videos/sample3.mp4 videos/sample3_match.json --no-concat
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

import cv2
import numpy as np

import filtros_cor
import placar_tv

# o app (app/app.py) liga isto para desenhar a barra de progresso dentro de cada clipe
PROGRESSO = os.environ.get('TVI_PROGRESSO') == '1'

PRIMEIRO_SAQUE = None   # 1 ou 2: quem sacou o 1o game (mostra a bolinha de saque)
GIRAR = 0.0             # graus para endireitar a camera (positivo = anti-horario)
GIROS = []              # [(a partir do ponto N, graus), ...] quando a camera muda no jogo
# nivel de qualidade -> (crf, preset, altura maxima)
QUALIDADES = {'original': (17, 'slow', None), 'alta': (22, 'medium', None), 'media': (27, 'medium', None), 'leve': (26, 'medium', 720)}
QUALIDADE = 'media'
PLACAR = True           # desenha o placar no video
VERTICAL = False        # 9:16 seguindo o jogador perto da camera (seguir_jogador.py)
SEGUIR_BOLA = False     # no vertical, a camera vai ate a bola em movimento
FILTRO = None           # filtros_cor.Filtro escolhido (--filtro)


def _args_qualidade(altura):
    crf, preset, alt_max = QUALIDADES[QUALIDADE]
    args = ['-c:v', 'libx264', '-preset', preset, '-crf', str(crf)]
    if alt_max and VERTICAL:   # leve no vertical = 720x1280
        alt_max = alt_max * 16 // 9
    if alt_max and altura > alt_max:
        args += ['-vf', f'scale=-2:{alt_max}']
    return args


def angulo_do_ponto(seg):
    graus = GIRAR
    for desde, g in GIROS:
        if seg.get('index', 0) >= desde:
            graus = g
    return graus


def matriz_giro(largura, altura, graus):
    """Rotacao com o zoom minimo para nao aparecer borda preta."""
    import math
    r = math.radians(abs(graus))
    zoom = max((largura * math.cos(r) + altura * math.sin(r)) / largura,
               (largura * math.sin(r) + altura * math.cos(r)) / altura)
    return cv2.getRotationMatrix2D((largura / 2, altura / 2), graus, zoom)

FONT    = cv2.FONT_HERSHEY_SIMPLEX
C_P1    = (255, 165,  50)
C_P2    = (80,  220,  80)
C_SCORE = (50,  220, 255)
C_WHITE = (255, 255, 255)
C_GRAY  = (140, 140, 140)
C_BLACK = (0,   0,    0)

PANEL_H = 80   # altura do banner


# ── helpers ───────────────────────────────────────────────────────────────────
def put(img, text, pos, scale, color, thick=1):
    cv2.putText(img, text, pos, FONT, scale, color, thick, cv2.LINE_AA)


def draw_score_banner(frame, seg, p1_name, p2_name):
    """Placar compacto estilo TV — canto superior esquerdo."""
    sb     = seg.get('score_before', {})
    sets   = sb.get('sets',   [])      # [[p1g, p2g], ...]
    games  = sb.get('games',  [0, 0])  # games do set atual
    pt_str = sb.get('point_str', '0 - 0')
    n_prev = len(sets)

    ROW = 26
    PAD = 7
    NW  = 100
    SW  = 22
    GW  = 28
    PW  = 50

    box_w = PAD + NW + SW * n_prev + 2 + GW + 2 + PW + PAD
    box_h = PAD + ROW * 2 + PAD
    x0, y0 = 10, 10

    cv2.rectangle(frame, (x0, y0), (x0 + box_w, y0 + box_h), (15, 15, 15), -1)
    cv2.rectangle(frame, (x0, y0), (x0 + box_w, y0 + box_h), (70, 70, 70), 1)

    d1 = x0 + PAD + NW + SW * n_prev + 1
    d2 = d1 + GW + 2
    cv2.line(frame, (d1, y0 + 3), (d1, y0 + box_h - 3), (60, 60, 60), 1)
    cv2.line(frame, (d2, y0 + 3), (d2, y0 + box_h - 3), (60, 60, 60), 1)

    parts = pt_str.split(' - ')

    for r in range(2):
        col  = C_P1 if r == 0 else C_P2
        ty   = y0 + PAD + r * ROW + ROW - 6
        name = (p1_name if r == 0 else p2_name)[:9].upper()
        prev = [s[r] for s in sets]
        g    = games[r] if r < len(games) else 0

        put(frame, name, (x0 + PAD, ty), 0.48, col, 2)
        for i, sg in enumerate(prev):
            put(frame, str(sg), (x0 + PAD + NW + i * SW, ty), 0.46, C_GRAY, 1)
        put(frame, str(g), (d1 + 5, ty), 0.56, C_WHITE, 2)
        if len(parts) == 2:
            put(frame, parts[r], (d2 + 5, ty), 0.50, C_SCORE, 1)

    if len(parts) != 2:
        ty_m = y0 + PAD + ROW + ROW // 2 - 2
        put(frame, pt_str, (d2 + 5, ty_m), 0.40, C_SCORE, 1)


def _check_ffmpeg():
    try:
        subprocess.run(['ffmpeg', '-version'], capture_output=True, check=True)
        return True
    except (FileNotFoundError, subprocess.CalledProcessError):
        return False


def render_clip(video_path, seg, p1_name, p2_name, out_path, pre, post,
                total_dur, show_winner_last_s=2.0):
    """
    Renderiza um segmento com overlay de placar e salva em out_path.
    Etapa 1: pipe rawvideo → H.264 (vídeo com overlay, sem áudio).
    Etapa 2: mux do áudio original (mesmo intervalo de tempo).
    Retorna True se OK.
    """
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        print(f'  ERRO: nao consigo abrir {video_path}')
        return False

    fps    = cap.get(cv2.CAP_PROP_FPS) or 30.0
    orig_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    orig_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    start = max(0.0, seg['start'] - pre)
    end   = min(total_dur, seg['end'] + post)
    dur   = end - start

    cap.set(cv2.CAP_PROP_POS_MSEC, start * 1000.0)
    if VERTICAL:
        import seguir_jogador
        seguir = seguir_jogador.trajetoria(video_path, start, dur, bola=SEGUIR_BOLA,
                                           em_jogo=(seg['start'] - start, seg['end'] - start))
        out_w, out_h = 1080, 1920
    else:
        out_w, out_h = orig_w, orig_h
    # no vertical o placar segue a largura (1080), senao ocuparia a tela toda
    placar = placar_tv.montar(seg.get('score_before', {}), p1_name, p2_name, out_w, min(out_w, out_h),
                              PRIMEIRO_SAQUE, duvida=bool(seg.get('ajuste_placar')))
    graus = angulo_do_ponto(seg)
    giro = matriz_giro(orig_w, orig_h, graus) if abs(graus) > 0.01 else None

    # ── Etapa 1: vídeo com overlay → arquivo temporário (sem áudio) ──────────
    tmp_vid = out_path + '.novid.mp4'
    proc = subprocess.Popen(
        ['ffmpeg', '-y',
         '-f', 'rawvideo', '-vcodec', 'rawvideo',
         '-s', f'{out_w}x{out_h}', '-pix_fmt', 'bgr24',
         '-r', str(fps),
         '-i', 'pipe:0',
         *_args_qualidade(out_h),
         '-pix_fmt', 'yuv420p',
         '-an',
         tmp_vid],
        stdin=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )

    ultimo_aviso = 0.0
    try:
        while True:
            ret, frame = cap.read()
            if not ret:
                break
            pos_s = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000.0
            if pos_s > end + 0.1:
                break
            if giro is not None:
                frame = cv2.warpAffine(frame, giro, (orig_w, orig_h), flags=cv2.INTER_LINEAR,
                                       borderMode=cv2.BORDER_REFLECT)
            if VERTICAL:
                cx, largura = seguir(pos_s - start)
                frame = seguir_jogador.recortar(frame, cx, out_w, out_h, largura)
            if FILTRO:
                frame = FILTRO.aplicar(frame)
            if PLACAR:
                placar_tv.aplicar(frame, placar)
            proc.stdin.write(frame.tobytes())
            if PROGRESSO and time.time() - ultimo_aviso > 0.4:
                ultimo_aviso = time.time()
                print(f'@@ {min(1.0, max(0.0, (pos_s - start) / max(dur, 0.01))):.3f}', flush=True)
    except BrokenPipeError:
        pass
    finally:
        cap.release()
        try:
            proc.stdin.close()
        except Exception:
            pass

    proc.wait()
    if proc.returncode != 0:
        return False

    # ── Etapa 2: mux áudio do vídeo original ─────────────────────────────────
    mux = subprocess.run(
        ['ffmpeg', '-y',
         '-i', tmp_vid,
         '-ss', str(start), '-t', str(dur),
         '-i', video_path,
         '-map', '0:v:0',
         '-map', '1:a:0',
         '-c:v', 'copy',
         '-c:a', 'aac', '-b:a', '128k',
         '-shortest',
         out_path],
        capture_output=True,
    )

    try:
        os.remove(tmp_vid)
    except Exception:
        pass

    if mux.returncode != 0:
        # vídeo original sem faixa de áudio — reusa o arquivo de vídeo gerado
        if os.path.exists(tmp_vid):
            os.rename(tmp_vid, out_path)
        return os.path.exists(out_path)

    return True


# ── main ──────────────────────────────────────────────────────────────────────
def main():
    ap = argparse.ArgumentParser(
        description='Gera highlights de tenis com placar',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument('video',        help='Video original')
    ap.add_argument('match_json',   help='JSON gerado pelo match_marker.py')
    ap.add_argument('--out',        default=None,
                    help='Video de saida concatenado (default: <video>_highlights.mp4)')
    ap.add_argument('--outdir',     default=None,
                    help='Pasta para clips individuais (default: <video>_clips/)')
    ap.add_argument('--p1',         default=None,
                    help='Sobrescreve nome P1 do JSON')
    ap.add_argument('--p2',         default=None,
                    help='Sobrescreve nome P2 do JSON')
    ap.add_argument('--pre',        type=float, default=1.0,
                    help='Segundos antes do inicio do ponto (default: 1.0)')
    ap.add_argument('--post',       type=float, default=2.5,
                    help='Segundos depois do fim do ponto (default: 2.5)')
    ap.add_argument('--girar', type=float, default=0.0,
                    help='Gira o video N graus para endireitar a camera (ex.: -1.5)')
    ap.add_argument('--qualidade', choices=list(QUALIDADES), default='media',
                    help='original: visualmente igual ao original | alta: 1080p caprichado | media (padrao): 1080p | leve: 720p p/ WhatsApp')
    ap.add_argument('--sem-placar', action='store_true',
                    help='Nao desenha o placar no video')
    ap.add_argument('--filtro', default='natural', choices=list(filtros_cor.FILTROS),
                    help='Filtro de cor do video (natural, vivo, saibro, verao, tv, cinema, retro, pb)')
    ap.add_argument('--vertical', action='store_true',
                    help='Video 9:16 (Reels/Shorts) com a camera seguindo o jogador perto da camera')
    ap.add_argument('--seguir-bola', action='store_true',
                    help='Com --vertical: a camera vai ate a bola em movimento (TrackNetV3), mais lento')
    ap.add_argument('--giros', default='',
                    help='Angulo por trecho: "1:-4,30:0.5" = -4 graus do ponto 1 em diante, 0.5 do 30 em diante')
    ap.add_argument('--primeiro-saque', type=int, choices=[1, 2], default=None,
                    help='Quem sacou o 1o game (1 ou 2): mostra a bolinha de quem esta sacando')
    ap.add_argument('--vencedor', type=int, choices=[1, 2], default=None,
                    help='So os pontos ganhos pelo jogador 1 ou 2')
    ap.add_argument('--min-duracao', type=float, default=0.0,
                    help='So pontos com pelo menos N segundos (ex.: 20)')
    ap.add_argument('--top', type=int, default=0,
                    help='So os N pontos mais longos (mantem a ordem do jogo)')
    ap.add_argument('--ultimo-golpe', type=float, default=0.0,
                    help='Corta so os ultimos N segundos de cada ponto (ex.: 4.0 para o ultimo golpe)')
    ap.add_argument('--so-falhas', action='store_true',
                    help='Video de lances (tecla B no match_marker)')
    ap.add_argument('--so-destaques', action='store_true',
                    help='So os pontos marcados como destaque (tecla H no match_marker)')
    ap.add_argument('--tags', nargs='+', default=None,
                    help='So os pontos (ou, com --so-falhas, os lances) com pelo menos uma destas tags')
    ap.add_argument('--com-faltas', action='store_true',
                    help='Inclui os saques anteriores (faltas e lets) antes do ponto')
    ap.add_argument('--sem-faltas', action='store_true',
                    help='(padrao) Nao inclui faltas e lets; mantido por compatibilidade')
    ap.add_argument('--individual', action='store_true',
                    help='Salva clips individuais alem do concatenado')
    ap.add_argument('--no-concat',  action='store_true',
                    help='Nao concatena; apenas clips individuais')
    args = ap.parse_args()

    if not _check_ffmpeg():
        print('ERRO: ffmpeg nao encontrado no PATH.')
        sys.exit(1)

    with open(args.match_json, 'r', encoding='utf-8') as f:
        data = json.load(f)

    global PRIMEIRO_SAQUE, GIRAR, GIROS, QUALIDADE, VERTICAL, PLACAR, SEGUIR_BOLA, FILTRO
    SEGUIR_BOLA = args.seguir_bola
    FILTRO = filtros_cor.Filtro(args.filtro)
    PLACAR = not args.sem_placar
    QUALIDADE = args.qualidade
    VERTICAL = args.vertical
    GIRAR = args.girar
    GIROS = sorted((int(a), float(b)) for a, b in
                   (par.split(':') for par in args.giros.split(',') if ':' in par))
    PRIMEIRO_SAQUE = args.primeiro_saque or data.get('primeiro_saque')
    segments = data.get('segments', [])
    if args.so_falhas:
        pontos = sorted(segments, key=lambda sg: sg['start'])
        bloopers = []   # marcações sobrepostas do mesmo jogador viram um lance só
        for bl in sorted(data.get('bloopers', []), key=lambda x: x['start']):
            ant = bloopers[-1] if bloopers else None
            if ant and bl['start'] < ant['end'] and bl.get('jogador') == ant.get('jogador'):
                ant['end'] = max(ant['end'], bl['end'])
                ant['tags'] = ant.get('tags', []) + [t for t in bl.get('tags', []) if t not in ant.get('tags', [])]
            else:
                bloopers.append(dict(bl))
        falhas = []
        for i, bl in enumerate(bloopers, 1):
            antes = [sg for sg in pontos if sg['start'] <= bl['start']]
            if not antes:
                placar = {}
            elif bl['start'] <= antes[-1]['end']:
                placar = antes[-1].get('score_before', {})
            else:
                placar = antes[-1].get('score_after', {})
            falhas.append({'index': i, 'start': bl['start'], 'end': bl['end'],
                           'duration': round(bl['end'] - bl['start'], 3),
                           'winner': bl.get('jogador') or 1, 'jogador': bl.get('jogador'),
                           'score_before': placar, 'selo': 'FALHA', 'tags': bl.get('tags', [])})
        segments = falhas
        if args.vencedor:   # nas falhas, o filtro de jogador vale para quem errou
            segments = [sg for sg in segments if sg.get('jogador') == args.vencedor]
            args.vencedor = None
    if args.so_destaques:
        segments = [sg for sg in segments if sg.get('destaque')]
    if args.tags:
        segments = [sg for sg in segments if set(sg.get('tags', [])) & set(args.tags)]
    if args.vencedor:
        segments = [sg for sg in segments if sg.get('winner') == args.vencedor]
    if args.min_duracao > 0:
        segments = [sg for sg in segments if sg['end'] - sg['start'] >= args.min_duracao]
    if args.top > 0:
        mais_longos = sorted(segments, key=lambda sg: sg['end'] - sg['start'], reverse=True)[:args.top]
        segments = sorted(mais_longos, key=lambda sg: sg['start'])
    if args.min_duracao > 0 or args.top > 0:
        duracoes = [sg['end'] - sg['start'] for sg in segments]
        if duracoes:
            print(f'Filtro de duracao: {len(segments)} pontos, de {min(duracoes):.1f}s a {max(duracoes):.1f}s')
    if args.ultimo_golpe > 0 and not args.so_falhas:
        cortados = []
        for sg in segments:
            sg = dict(sg)
            novo_ini = round(sg['end'] - args.ultimo_golpe, 3)
            if novo_ini > sg['start']:
                sg['start'] = novo_ini
                sg['duration'] = round(sg['end'] - sg['start'], 3)
                sg['_ult_golpe'] = True
            cortados.append(sg)
        segments = cortados
        print(f'Ultimo golpe: recortando os ultimos {args.ultimo_golpe:g}s de cada ponto ({len(segments)} pontos)')
    p1_name  = args.p1 or data.get('players', {}).get('p1', 'Jogador 1')
    p2_name  = args.p2 or data.get('players', {}).get('p2', 'Jogador 2')

    if not segments:
        print('Nenhum segmento encontrado no JSON.')
        sys.exit(1)

    # duração total do vídeo
    probe = subprocess.run(
        ['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
         '-of', 'default=noprint_wrappers=1:nokey=1', args.video],
        capture_output=True, text=True,
    )
    total_dur = float(probe.stdout.strip()) if probe.returncode == 0 else 1e9

    base      = os.path.splitext(args.video)[0]
    out_dir   = args.outdir or (base + '_clips')
    out_final = args.out    or (base + '_highlights.mp4')

    if args.individual or args.no_concat:
        os.makedirs(out_dir, exist_ok=True)

    print(f'Jogo:  {p1_name}  vs  {p2_name}')
    print(f'Pontos encontrados: {len(segments)}')
    print(f'Pre={args.pre}s  Post={args.post}s')
    print()

    with tempfile.TemporaryDirectory() as tmpdir:
        clip_paths = []

        for ordem, seg in enumerate(segments, 1):
            idx       = seg.get('index', len(clip_paths) + 1)
            winner_n  = [p1_name, p2_name][seg.get('winner', 1) - 1]
            sb        = seg.get('score_before', {})
            sa        = seg.get('score_after',  {})
            m0, s0 = divmod(int(seg['start']), 60)
            m1, s1 = divmod(int(seg['end']), 60)
            if seg.get('selo'):   # falha (lance ruim)
                quem = {1: p1_name, 2: p2_name}.get(seg.get('jogador'), 'sem jogador')
                print(f'  [{ordem}/{len(segments)}] falha {idx}  {m0}:{s0:02d} - {m1}:{s1:02d}  '
                      f'({seg["duration"]:.1f}s)  de {quem}')
            else:
                print(f'  [{ordem}/{len(segments)}] ponto {idx}  {m0}:{s0:02d} - {m1}:{s1:02d}  '
                      f'({seg["duration"]:.1f}s)  '
                      f'Vencedor: {winner_n}  '
                      f'{sb.get("point_str","?")} -> {sa.get("point_str","?")} '
                      f'| Games {sa.get("game_str","?")}')

            anteriores = seg.get('saques_anteriores') or (
                [dict(seg['falta_1o_saque'], tipo='falta')] if seg.get('falta_1o_saque') else [])
            do_ponto = []   # clipes deste ponto: saques anteriores (se pedidos) e o ponto
            if args.com_faltas and not args.sem_faltas and not (args.ultimo_golpe > 0):
                # saques anteriores (faltas e lets) entram antes do ponto, na ordem
                for k, sq in enumerate(anteriores, 1):
                    sq_tmp = os.path.join(tmpdir, f'ponto_{idx:03d}_saque{k}.mp4')
                    if render_clip(args.video, dict(seg, start=sq['start'], end=sq['end']),
                                   p1_name, p2_name, sq_tmp, args.pre, 0.5, total_dur):
                        do_ponto.append(sq_tmp)

            clip_name = f"{'lance' if seg.get('selo') else 'ponto'}_{idx:03d}.mp4"
            clip_tmp  = os.path.join(tmpdir, clip_name)

            pre_clipe = 0.0 if seg.get('_ult_golpe') else args.pre
            ok = render_clip(args.video, seg, p1_name, p2_name,
                             clip_tmp, pre_clipe, args.post, total_dur)
            if ok:
                do_ponto.append(clip_tmp)
                clip_paths += do_ponto
                if args.individual or args.no_concat:
                    dest = os.path.join(out_dir, clip_name)
                    if len(do_ponto) > 1:   # junta os saques anteriores no vídeo do ponto
                        lista = os.path.join(tmpdir, f'lista_{idx:03d}.txt')
                        with open(lista, 'w') as lf:
                            lf.writelines(f"file '{cp}'\n" for cp in do_ponto)
                        subprocess.run(['ffmpeg', '-y', '-hide_banner', '-loglevel', 'error', '-f', 'concat',
                                        '-safe', '0', '-i', lista, '-c', 'copy', dest], check=True)
                    else:
                        shutil.copy2(clip_tmp, dest)
                    print(f'    -> {dest}')
            else:
                print(f'    ERRO ao renderizar ponto {idx}')

        if not args.no_concat and clip_paths:
            list_file = os.path.join(tmpdir, 'list.txt')
            with open(list_file, 'w') as lf:
                for cp in clip_paths:
                    lf.write(f"file '{cp}'\n")

            print(f'\nConcatenando {len(clip_paths)} clips -> {out_final}')
            subprocess.run(
                ['ffmpeg', '-y', '-hide_banner', '-loglevel', 'error', '-f', 'concat', '-safe', '0',
                 '-i', list_file, '-c', 'copy', out_final],
                check=True,
            )
            print(f'Highlights gerado: {out_final}')

    if args.individual or args.no_concat:
        print(f'Clips individuais: {out_dir}')


if __name__ == '__main__':
    main()
