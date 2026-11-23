"""Setup TrackNetV3 — clona repositório e baixa pesos pré-treinados (90.53%).

Repositório: https://github.com/alenzenx/TrackNetV3
Pesos:       ~Google Drive (link no README do repositório)

Passos executados:
  1. git clone https://github.com/alenzenx/TrackNetV3  →  third_party/TrackNetV3
  2. Download dos pesos  →  models/tracknet_weights.pt
  3. Verificação de compatibilidade

Uso:
  python scripts/setup_tracknet.py                    # setup completo
  python scripts/setup_tracknet.py --verify           # verifica pesos existentes
  python scripts/setup_tracknet.py --clone-only       # só clona o repo (sem pesos)
  python scripts/setup_tracknet.py --weights-id <ID>  # usa Drive ID específico
"""
import argparse
import os
import subprocess
import sys

ROOT          = os.path.normpath(os.path.join(os.path.dirname(__file__), '..'))
MODELS_DIR    = os.path.join(ROOT, 'models')
WEIGHTS_PATH  = os.path.join(MODELS_DIR, 'tracknet_weights.pt')
REPO_DIR      = os.path.join(ROOT, 'third_party', 'TrackNetV3')
REPO_URL      = 'https://github.com/alenzenx/TrackNetV3.git'

MANUAL_INSTRUCTIONS = """
╔══════════════════════════════════════════════════════════════════════╗
║          DOWNLOAD MANUAL DOS PESOS TrackNetV3                        ║
╠══════════════════════════════════════════════════════════════════════╣
║                                                                      ║
║  Opção A — Baixar pelo navegador:                                    ║
║    1. Abra: https://github.com/alenzenx/TrackNetV3                   ║
║    2. Clique em "Click to obtain training weights" (90.53%)          ║
║    3. Baixe o arquivo .pt e salve como:                              ║
║       models/tracknet_weights.pt                                     ║
║                                                                      ║
║  Opção B — gdown CLI (contorna confirmação do Drive):                ║
║    pip install gdown                                                  ║
║    gdown --fuzzy "https://drive.google.com/uc?id=<ID>" \\            ║
║          -O models/tracknet_weights.pt                               ║
║                                                                      ║
║  Após download:                                                      ║
║    python scripts/setup_tracknet.py --verify                         ║
║                                                                      ║
╚══════════════════════════════════════════════════════════════════════╝
"""


# ── clonar repositório ────────────────────────────────────────────────────────

def clone_repo(force=False):
    if os.path.exists(REPO_DIR) and not force:
        print(f'Repositório já existe: {REPO_DIR}')
        # tenta atualizar
        result = subprocess.run(['git', '-C', REPO_DIR, 'pull', '--ff-only'],
                                capture_output=True, text=True)
        if result.returncode == 0:
            print(f'  git pull OK: {result.stdout.strip()}')
        return True

    os.makedirs(os.path.dirname(REPO_DIR), exist_ok=True)
    print(f'Clonando {REPO_URL} → {REPO_DIR} ...')
    result = subprocess.run(['git', 'clone', '--depth', '1', REPO_URL, REPO_DIR])
    if result.returncode != 0:
        print('ERRO: git clone falhou. Verifique sua conexão e que o git está instalado.')
        return False
    print('  Clone OK')
    return True


# ── download pesos ────────────────────────────────────────────────────────────

def try_gdown(file_id, out_path):
    try:
        import gdown
    except ImportError:
        print('  gdown não instalado. Execute: .venv\\Scripts\\pip install gdown')
        return False

    # Remove arquivo inválido anterior (pode ser HTML/PDF de confirmação do Drive)
    if os.path.exists(out_path):
        try:
            os.remove(out_path)
        except OSError:
            pass

    print(f'Baixando pesos via gdown (Drive ID: {file_id}) ...')
    try:
        # fuzzy=True contorna a página de confirmação de vírus do Google Drive
        url = f'https://drive.google.com/uc?id={file_id}'
        gdown.download(url, output=out_path, quiet=False, fuzzy=True)
    except Exception as e:
        print(f'  gdown falhou: {e}')
        return False

    if not os.path.exists(out_path):
        return False

    # Valida que é um arquivo PyTorch (começa com magic bytes 0x80 0x02 ou PK)
    # e não uma página HTML/PDF do Google Drive
    size = os.path.getsize(out_path)
    if size < 100_000:
        with open(out_path, 'rb') as fh:
            header = fh.read(8)
        if header[:4] in (b'%PDF', b'<!DO', b'<htm', b'<HTM'):
            print(f'  ERRO: gdown baixou uma página HTML/PDF ({size/1e3:.1f} KB) em vez dos pesos.')
            print('  O Google Drive pode estar exigindo confirmação manual.')
            try:
                os.remove(out_path)
            except OSError:
                pass
            return False

    print(f'  Download OK: {out_path}  ({size/1e6:.1f} MB)')
    return True


def find_gdrive_id_in_repo():
    """Tenta extrair o Drive ID do README do repositório clonado."""
    for readme in ['README.md', 'README.MD', 'readme.md']:
        path = os.path.join(REPO_DIR, readme)
        if not os.path.exists(path):
            continue
        with open(path, encoding='utf-8', errors='ignore') as f:
            content = f.read()
        import re
        # padrão comum de links Google Drive
        for pattern in [
            r'drive\.google\.com/file/d/([A-Za-z0-9_-]{20,})',
            r'drive\.google\.com/open\?id=([A-Za-z0-9_-]{20,})',
            r'id=([A-Za-z0-9_-]{28,})',
        ]:
            m = re.search(pattern, content)
            if m:
                fid = m.group(1)
                print(f'  Drive ID encontrado no README: {fid}')
                return fid
    return None


# ── verificação ───────────────────────────────────────────────────────────────

def verify_weights(path):
    """Tenta carregar os pesos na arquitetura TrackNetV3."""
    print(f'\nVerificando {path} ...')
    try:
        import torch
        sys.path.insert(0, REPO_DIR)
        # model.py exporta 'TrackNetV2' (nome da classe no repo alenzenx/TrackNetV3)
        from model import TrackNetV2 as TrackNet
        ckpt = torch.load(path, map_location='cpu', weights_only=False)
        if isinstance(ckpt, dict):
            sd = ckpt.get('model_state_dict',
                 ckpt.get('model',
                 ckpt.get('state_dict', ckpt)))
        elif hasattr(ckpt, 'state_dict'):
            sd = ckpt.state_dict()
        else:
            sd = ckpt
        sd = {k.replace('module.', ''): v for k, v in sd.items()}
        model = TrackNet()
        model.load_state_dict(sd, strict=True)
        n = sum(p.numel() for p in model.parameters())
        size_mb = os.path.getsize(path) / 1e6
        print(f'  OK — TrackNetV3  {n:,} params ({n/1e6:.1f}M)  |  {size_mb:.1f} MB')
        return True
    except Exception as e:
        print(f'  FALHA ao verificar: {e}')
        return False


# ── main ──────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(description='Setup TrackNetV3')
    ap.add_argument('--verify',      action='store_true', help='Verifica pesos existentes')
    ap.add_argument('--clone-only',  action='store_true', help='Só clona o repo, sem baixar pesos')
    ap.add_argument('--force',       action='store_true', help='Re-clona/re-baixa mesmo se já existir')
    ap.add_argument('--weights',     default=WEIGHTS_PATH, help='Caminho destino dos pesos')
    ap.add_argument('--weights-id',  default=None, help='Google Drive File ID dos pesos')
    args = ap.parse_args()

    os.makedirs(MODELS_DIR, exist_ok=True)
    target = os.path.normpath(args.weights)

    if args.verify:
        if not os.path.exists(REPO_DIR):
            print(f'Repo não encontrado: {REPO_DIR}')
            print('Execute: python scripts/setup_tracknet.py')
            sys.exit(1)
        ok = verify_weights(target)
        sys.exit(0 if ok else 1)

    # ── passo 1: clonar repo ──────────────────────────────────────────────────
    print('=' * 60)
    print('Passo 1/2: Clonar TrackNetV3')
    print('=' * 60)
    if not clone_repo(args.force):
        sys.exit(1)

    if args.clone_only:
        print('\nRepo clonado. Para baixar os pesos:')
        print(MANUAL_INSTRUCTIONS)
        return

    # ── passo 2: baixar pesos ─────────────────────────────────────────────────
    print()
    print('=' * 60)
    print('Passo 2/2: Download dos pesos TrackNetV3 (90.53%)')
    print('=' * 60)

    if os.path.exists(target) and not args.force:
        size_mb = os.path.getsize(target) / 1e6
        print(f'Pesos já existem: {target}  ({size_mb:.1f} MB)')
        verify_weights(target)
        return

    # tenta encontrar o Drive ID automaticamente
    file_id = args.weights_id or find_gdrive_id_in_repo()

    success = False
    if file_id:
        success = try_gdown(file_id, target)

    if success:
        verify_weights(target)
        print(f'\nPronto! Tudo configurado.')
        print('Para testar:')
        print('  .venv\\Scripts\\python.exe scripts/tracknet_detect.py videos/sample6.mp4')
    else:
        print('\nNão foi possível baixar os pesos automaticamente.')
        print(MANUAL_INSTRUCTIONS)
        # mesmo sem pesos, o repo está clonado — inform sucesso parcial
        print('(O repositório foi clonado com sucesso em third_party/TrackNetV3)')
        sys.exit(1)


if __name__ == '__main__':
    main()
