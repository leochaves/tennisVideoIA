"""Orquestrador do pipeline Tennis Video IA.

Executa todos os passos em sequência para um vídeo:
  1. yolo_detect         — detecta bola + jogadores
  2. filter_stationary   — remove bolas estacionárias
  3. pose_detect         — keypoints do jogador
  4. classify_shots      — classifica golpes
  5. point_segments      — agrupa golpes em pontos
  6. annotate_video      — gera vídeo anotado (opcional)
  7. cut_by_segments     — corta vídeo pelos pontos (opcional)

Uso básico:
  python run_pipeline.py videos/sample3.mp4 --poly 1889,294,...

Pular etapas já feitas:
  python run_pipeline.py videos/sample3.mp4 --poly ... --start-step pose

Só anotar (sem cortar):
  python run_pipeline.py videos/sample3.mp4 --poly ... --no-cut

Só cortar (sem anotar):
  python run_pipeline.py videos/sample3.mp4 --poly ... --no-annotate

Ver o que seria executado sem rodar:
  python run_pipeline.py videos/sample3.mp4 --poly ... --dry-run

Melhorar detecção de bola:
  python run_pipeline.py videos/sample6.mp4 --poly ... --track   # ByteTrack no YOLO (requer re-run)
  python run_pipeline.py videos/sample6.mp4 --poly ... --start-step interpolate  # interpolar gaps curtos
"""

import argparse
import os
import subprocess
import sys
import time

# ── paleta de cores para o terminal ──────────────────────────────────────────
GREEN  = '\033[92m'
YELLOW = '\033[93m'
RED    = '\033[91m'
CYAN   = '\033[96m'
BOLD   = '\033[1m'
RESET  = '\033[0m'

PYTHON = sys.executable
SCRIPTS = os.path.join(os.path.dirname(__file__), 'scripts')

STEPS = ['yolo', 'filter', 'interpolate', 'tracknet', 'pose', 'classify', 'segments', 'annotate', 'cut']


def log(step, msg, color=CYAN):
    print(f'{color}{BOLD}[{step}]{RESET} {msg}')


def run(cmd, step, dry_run=False):
    cmd_str = ' '.join(str(c) for c in cmd)
    log(step, cmd_str, YELLOW)
    if dry_run:
        return
    t0 = time.time()
    result = subprocess.run(cmd)
    elapsed = time.time() - t0
    if result.returncode != 0:
        log(step, f'FALHOU (código {result.returncode})', RED)
        sys.exit(result.returncode)
    log(step, f'OK  ({elapsed:.1f}s)', GREEN)


def script(name):
    return os.path.join(SCRIPTS, name)


def main():
    p = argparse.ArgumentParser(
        description='Orquestrador do pipeline Tennis Video IA',
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    # ── entrada ──
    p.add_argument('video', help='Caminho para o vídeo de entrada (ex: videos/sample3.mp4)')
    p.add_argument('--poly', default=None,
                   help='Polígono ROI "x1,y1,x2,y2,..." (use roi_selector.py para obter)')

    # ── controle de fluxo ──
    p.add_argument('--start-step', choices=STEPS, default='yolo',
                   help='Passo a partir do qual começar (pula os anteriores)')
    p.add_argument('--only-step', choices=STEPS, default=None,
                   help='Executar apenas este passo')
    p.add_argument('--no-annotate', action='store_true',
                   help='Pular geração de vídeo anotado')
    p.add_argument('--no-cut', action='store_true', default=True,
                   help='Pular corte do vídeo pelos pontos (padrão: True, use --cut para ativar)')
    p.add_argument('--cut', dest='no_cut', action='store_false',
                   help='Ativar corte do vídeo pelos pontos')
    p.add_argument('--dry-run', action='store_true',
                   help='Mostrar comandos sem executar')

    # ── ball model ──
    p.add_argument('--ball-model', choices=['yolo', 'tracknet'], default='yolo',
                   help='Modelo de rastreamento de bola: yolo (padrão) ou tracknet (mais preciso)')
    p.add_argument('--tracknet-weights', default=None,
                   help='Caminho dos pesos TrackNetV2 (default: models/tracknet_weights.pt)')
    p.add_argument('--tracknet-threshold', type=float, default=0.5,
                   help='Threshold do heatmap TrackNet 0-1 (padrão: 0.5)')
    p.add_argument('--tracknet-batch', type=int, default=8,
                   help='Batch size TrackNet (padrão: 8)')

    # ── YOLO ──
    p.add_argument('--model', default='yolov8x.pt')
    p.add_argument('--imgsz', type=int, default=1280)
    p.add_argument('--conf', type=float, default=0.15)
    p.add_argument('--device', default='cuda')
    p.add_argument('--track', action='store_true', default=False,
                   help='Usar ByteTrack no YOLO (melhor para bolas com oclusões)')

    # ── interpolate ──
    p.add_argument('--interp-max-gap', type=int, default=10,
                   help='Gap máximo (frames) para interpolar bola (padrão: 10)')
    p.add_argument('--interp-min-speed', type=float, default=3.0,
                   help='Velocidade mínima implícita (px/frame) para interpolar (padrão: 3.0)')

    # ── pose ──
    p.add_argument('--pose-model', default='yolov8x-pose.pt')
    p.add_argument('--pose-skip', type=int, default=2,
                   help='Processar 1 a cada N frames na detecção de pose')

    # ── classify ──
    p.add_argument('--gap-reappear', type=int, default=40)
    p.add_argument('--gap-reappear-max', type=int, default=120)
    p.add_argument('--gap-serve', type=int, default=25)
    p.add_argument('--overhead-margin', type=float, default=40.0)
    p.add_argument('--serve-prep-window', type=float, default=12.0)
    p.add_argument('--serve-prep-min', type=int, default=3)
    p.add_argument('--min-player-speed', type=float, default=8.0)
    p.add_argument('--min-ball-activity', type=float, default=5.0,
                   help='vel. media da bola (px/frame) em janela +-5s para confirmar jogo ativo (padrao: 5)')

    # ── point_segments ──
    p.add_argument('--point-gap', type=float, default=5.0,
                   help='Silêncio (s) entre golpes para separar pontos')
    p.add_argument('--pre', type=float, default=2.0,
                   help='Segundos antes do primeiro golpe a incluir no ponto')
    p.add_argument('--post', type=float, default=2.0,
                   help='Segundos após o último golpe a incluir no ponto')

    args = p.parse_args()

    # ── derivar prefixo e nomes de arquivo ───────────────────────────────────
    video = args.video
    base_no_ext = os.path.splitext(video)[0]  # ex: videos/sample3

    yolo_csv      = base_no_ext + '_yolo.csv'
    filtered_csv  = base_no_ext + '_yolo_filtered.csv'
    ball_csv      = base_no_ext + '_ball.csv' if args.ball_model == 'tracknet' else filtered_csv
    pose_csv      = base_no_ext + '_pose.csv'
    interp_csv    = filtered_csv  # a etapa interpolate escreve sobre o filtered_csv
    shots_json    = base_no_ext + '_shots.json'
    points_json   = base_no_ext + '_points.json'
    annotated_mp4 = base_no_ext + '_annotated.mp4'
    play_mp4      = base_no_ext + '_play.mp4'

    if not os.path.exists(video) and not args.dry_run:
        print(f'{RED}Vídeo não encontrado: {video}{RESET}')
        sys.exit(1)

    # ── determinar quais passos rodar ─────────────────────────────────────────
    if args.only_step:
        active = {args.only_step}
    else:
        idx_start = STEPS.index(args.start_step)
        active = set(STEPS[idx_start:])
        if args.no_annotate:
            active.discard('annotate')
        if args.no_cut:
            active.discard('cut')

    # exclui passos incompatíveis com o modelo de bola escolhido
    if args.ball_model == 'tracknet':
        for _s in ('yolo', 'filter', 'interpolate'):
            active.discard(_s)
        # garante tracknet ativo se ainda não passamos dele
        if STEPS.index(args.start_step) <= STEPS.index('tracknet'):
            active.add('tracknet')
    else:
        active.discard('tracknet')  # tracknet nunca roda no modo yolo

    def should(step):
        return step in active

    print()
    log('pipeline', f'Vídeo: {video}', BOLD)
    log('pipeline', f'Prefixo: {base_no_ext}', BOLD)
    log('pipeline', f'Passos ativos: {[s for s in STEPS if should(s)]}', BOLD)
    if args.dry_run:
        log('pipeline', 'MODO DRY-RUN — nenhum comando será executado', YELLOW)
    print()

    # ─────────────────────────────────────────────────────────────────────────
    # 1. YOLO detect
    # ─────────────────────────────────────────────────────────────────────────
    if should('yolo'):
        cmd = [
            PYTHON, script('yolo_detect.py'),
            video,
            '--model', args.model,
            '--imgsz', str(args.imgsz),
            '--conf',  str(args.conf),
            '--device', args.device,
            '--out-prefix', base_no_ext,
        ]
        if args.poly:
            cmd += ['--poly', args.poly]
        if args.track:
            cmd += ['--track']
        run(cmd, 'yolo', args.dry_run)

    # ─────────────────────────────────────────────────────────────────────────
    # 2. Filter stationary ball
    # ─────────────────────────────────────────────────────────────────────────
    if should('filter'):
        if not args.dry_run and not os.path.exists(yolo_csv):
            log('filter', f'Arquivo não encontrado: {yolo_csv} — execute o passo yolo primeiro', RED)
            sys.exit(1)
        cmd = [
            PYTHON, script('filter_stationary_ball.py'),
            yolo_csv,
            '--out', filtered_csv,
        ]
        run(cmd, 'filter', args.dry_run)

    # ─────────────────────────────────────────────────────────────────────────
    # 2b. Interpolate ball (entre filter e pose)
    # ─────────────────────────────────────────────────────────────────────────
    if should('interpolate'):  # só no modo yolo
        if not args.dry_run and not os.path.exists(filtered_csv):
            log('interpolate', f'Arquivo não encontrado: {filtered_csv} — execute o passo filter primeiro', RED)
            sys.exit(1)
        cmd = [
            PYTHON, script('ball_interpolate.py'),
            filtered_csv,           # lê e sobrescreve o mesmo arquivo
            '--max-gap',   str(args.interp_max_gap),
            '--min-speed', str(args.interp_min_speed),
        ]
        run(cmd, 'interpolate', args.dry_run)

    # ─────────────────────────────────────────────────────────────────────────
    # 2c. TrackNet ball detection (alternativa ao yolo+filter+interpolate)
    # ─────────────────────────────────────────────────────────────────────────
    if should('tracknet'):
        weights = args.tracknet_weights or os.path.join(
            os.path.dirname(__file__), 'models', 'tracknet_weights.pt')
        if not args.dry_run and not os.path.exists(weights):
            log('tracknet', f'Pesos não encontrados: {weights}', RED)
            log('tracknet', 'Execute: python scripts/setup_tracknet.py', YELLOW)
            sys.exit(1)
        cmd = [
            PYTHON, script('tracknet_detect.py'),
            video,
            '--weights',    weights,
            '--threshold',  str(args.tracknet_threshold),
            '--batch-size', str(args.tracknet_batch),
            '--device',     args.device,
            '--out',        ball_csv,
        ]
        if args.poly:
            cmd += ['--poly', args.poly]
        run(cmd, 'tracknet', args.dry_run)

    # ─────────────────────────────────────────────────────────────────────────
    # 3. Pose detect
    # ─────────────────────────────────────────────────────────────────────────
    if should('pose'):
        cmd = [
            PYTHON, script('pose_detect.py'),
            video,
            '--model', args.pose_model,
            '--skip',  str(args.pose_skip),
            '--device', args.device,
            '--out', base_no_ext + '_pose',  # pose_detect appends _pose.csv
        ]
        if args.poly:
            cmd += ['--poly', args.poly]
        run(cmd, 'pose', args.dry_run)

        # pose_detect appende "_pose.csv" ao --out, então o arquivo gerado é
        # base_no_ext + "_pose_pose.csv" se não tomarmos cuidado.
        # Verificamos e renomeamos se necessário.
        wrong_csv = base_no_ext + '_pose_pose.csv'
        wrong_mp4 = base_no_ext + '_pose_pose.mp4'
        if not args.dry_run:
            if os.path.exists(wrong_csv) and not os.path.exists(pose_csv):
                os.rename(wrong_csv, pose_csv)
                log('pose', f'Renomeado {wrong_csv} → {pose_csv}', CYAN)
            if os.path.exists(wrong_mp4):
                dest_mp4 = base_no_ext + '_pose.mp4'
                if not os.path.exists(dest_mp4):
                    os.rename(wrong_mp4, dest_mp4)

    # ─────────────────────────────────────────────────────────────────────────
    # 4. Classify shots
    # ─────────────────────────────────────────────────────────────────────────
    if should('classify'):
        ball_step = 'tracknet' if args.ball_model == 'tracknet' else 'filter'
        for dep, name in [(ball_csv, ball_step), (pose_csv, 'pose')]:
            if not args.dry_run and not os.path.exists(dep):
                log('classify', f'Arquivo não encontrado: {dep} — execute o passo {name} primeiro', RED)
                sys.exit(1)
        cmd = [
            PYTHON, script('classify_shots.py'),
            ball_csv,
            pose_csv,
            '--out', shots_json,
            '--gap-reappear',      str(args.gap_reappear),
            '--gap-reappear-max',  str(args.gap_reappear_max),
            '--gap-serve',         str(args.gap_serve),
            '--overhead-margin',   str(args.overhead_margin),
            '--serve-prep-window', str(args.serve_prep_window),
            '--serve-prep-min',    str(args.serve_prep_min),
            '--min-player-speed',  str(args.min_player_speed),
            '--min-ball-activity', str(args.min_ball_activity),
        ]
        run(cmd, 'classify', args.dry_run)

    # ─────────────────────────────────────────────────────────────────────────
    # 5. Point segments
    # ─────────────────────────────────────────────────────────────────────────
    if should('segments'):
        if not args.dry_run and not os.path.exists(shots_json):
            log('segments', f'Arquivo não encontrado: {shots_json} — execute o passo classify primeiro', RED)
            sys.exit(1)
        cmd = [
            PYTHON, script('point_segments.py'),
            shots_json,
            '--video', video,
            '--point-gap', str(args.point_gap),
            '--pre',       str(args.pre),
            '--post',      str(args.post),
            '--out', points_json,
        ]
        run(cmd, 'segments', args.dry_run)

    # ─────────────────────────────────────────────────────────────────────────
    # 6. Annotate video
    # ─────────────────────────────────────────────────────────────────────────
    if should('annotate'):
        for dep, name in [(ball_csv, 'ball'), (pose_csv, 'pose'),
                          (shots_json, 'classify'), (points_json, 'segments')]:
            if not args.dry_run and not os.path.exists(dep):
                log('annotate', f'Arquivo não encontrado: {dep}', RED)
                sys.exit(1)
        cmd = [
            PYTHON, script('annotate_video.py'),
            video,
            '--ball',   ball_csv,
            '--pose',   pose_csv,
            '--shots',  shots_json,
            '--points', points_json,
            '--out',    annotated_mp4,
        ]
        run(cmd, 'annotate', args.dry_run)

    # ─────────────────────────────────────────────────────────────────────────
    # 7. Cut by segments
    # ─────────────────────────────────────────────────────────────────────────
    if should('cut'):
        if not args.dry_run and not os.path.exists(points_json):
            log('cut', f'Arquivo não encontrado: {points_json}', RED)
            sys.exit(1)
        cmd = [
            PYTHON, script('cut_by_segments.py'),
            video,
            points_json,
            '--filter-label', 'point',
            '--out', play_mp4,
        ]
        run(cmd, 'cut', args.dry_run)

    # ─────────────────────────────────────────────────────────────────────────
    print()
    log('pipeline', '─' * 50, BOLD)
    log('pipeline', 'CONCLUÍDO', GREEN)
    if not args.dry_run:
        outputs = []
        ball_label = 'Bola (TrackNet)' if args.ball_model == 'tracknet' else 'Bola filtrada'
        for label, path in [
            ('YOLO CSV',        yolo_csv),
            (ball_label,        ball_csv),
            ('Pose CSV',        pose_csv),
            ('Golpes JSON',     shots_json),
            ('Pontos JSON',     points_json),
            ('Vídeo anotado',   annotated_mp4),
            ('Vídeo cortado',   play_mp4),
        ]:
            if os.path.exists(path):
                size_mb = os.path.getsize(path) / 1_048_576
                outputs.append(f'  {label:<18} {path}  ({size_mb:.1f} MB)')
        if outputs:
            print('\nArquivos gerados:')
            print('\n'.join(outputs))
    print()


if __name__ == '__main__':
    main()
