"""Tennis Video IA — app (painel + marcador numa janela só).

Abrir: clique duplo em app.bat (ou: .venv\\Scripts\\pythonw.exe app\\app.py)

A interface é HTML (app/web) numa janela pywebview; o Python faz o resto:
lê/grava os JSON, roda os geradores e serve o vídeo para o player da janela.
Vídeos HEVC (H.265) não tocam no player da janela: na primeira vez o app gera
uma cópia leve em H.264 (<pasta do vídeo>/_marcador) só para marcar; os vídeos finais
continuam saindo do original.
"""

import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

import webview

RAIZ = Path(__file__).resolve().parent.parent
WEB = Path(__file__).resolve().parent / "web"
# Instalado (pasta do instalador): python/ com o Python embutido, ia/ com a IA de pontos e ffmpeg/.
# No desenvolvimento: .venv do projeto e a IA em ia-pontos/.
INSTALADO = (RAIZ / "python" / "python.exe").exists()
PY_VENV = RAIZ / "python" / "python.exe" if INSTALADO else RAIZ / ".venv" / "Scripts" / "python.exe"
IA_DIR = RAIZ / "ia" if (RAIZ / "ia").exists() else RAIZ / "ia-pontos"
if INSTALADO:   # o Python embutido não pode pegar bibliotecas de outro Python que a pessoa tenha no PC
    for var in ("PYTHONPATH", "PYTHONHOME"):
        os.environ.pop(var, None)
    os.environ["PYTHONNOUSERSITE"] = "1"
if (RAIZ / "ffmpeg" / "ffmpeg.exe").exists():   # o ffmpeg que vem junto vale para o app e para tudo que ele chama
    os.environ["PATH"] = str(RAIZ / "ffmpeg") + os.pathsep + os.environ.get("PATH", "")


def python_ia():
    """Python que roda a IA de pontos: o embutido quando instalado; no desenvolvimento, o python do sistema."""
    return str(PY_VENV) if INSTALADO else (shutil.which("python") or sys.executable)


def tem_nvidia():
    return shutil.which("nvidia-smi") is not None


def tem_extra_vertical():
    """O vídeo vertical precisa do PyTorch + ultralytics (pacote extra, baixado sob demanda)."""
    r = subprocess.run([str(PY_VENV), "-c", "import torch, ultralytics"], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    return r.returncode == 0
CONFIG = RAIZ / "painel_config.json"   # o mesmo do painel antigo
SEM_JANELA = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
QUALIDADES = {"original": 16.0, "alta": 9.0, "media": 3.3, "leve": 1.9}   # Mbps aproximado
MARCAS_GERADOS = ("_highlights", "_melhores", "_longos", "_top", "_min", "_annotated", "_pose", "_yolo",
                  "_play", "_so_pontos", "_marco", "_falhas", "_proxy")


def pasta_videos():
    """Pasta dos jogos: a escolhida no app (_pasta_videos na config) ou videos/ do projeto."""
    try:
        escolhida = json.loads(CONFIG.read_text(encoding="utf-8")).get("_pasta_videos")
    except (OSError, json.JSONDecodeError):
        escolhida = None
    if escolhida:
        return Path(escolhida)
    return Path.home() / "Videos" if INSTALADO else RAIZ / "videos"


def caminho_proxy(video):
    """Cópia H.264 para o marcador: fica em _marcador ao lado do vídeo (vai junto se a pasta mudar)."""
    return Path(video).parent / "_marcador" / (Path(video).stem + "_proxy.mp4")


def pasta_gerados(video):
    """Onde ficam os vídeos gerados de um jogo: <pasta dos vídeos>/Gerados/<nome do jogo>."""
    return Path(video).parent / "Gerados" / Path(video).stem


def grupo_gerado(modo, tags):
    """Subpasta dentro de Gerados/<jogo>: o nome das tags, 'lances', 'melhores' ou 'pontos'."""
    if modo == "falhas":
        nomes = [re.sub(r'[<>:"/\|?*]+', "", t).strip() for t in tags or []]
        return ", ".join(n for n in nomes if n) or "lances"
    return "melhores" if modo == "destaques" else "pontos"


def games_jogados(placar):
    return sum(sum(s) for s in placar.get("sets", [])) + sum(placar.get("games", [0, 0]))


def placar_de_games(g1, g2, regras=None):
    """Snapshot do placar com esses games no 0-0 do game (para o começo do vídeo)."""
    ed = editor_de_placar({"sets": [], "games": [0, 0], "pt_raw": [0, 0]}, "proximo", regras)
    ed["games"] = [int(g1), int(g2)]
    return snapshot_do_editor(ed)


def jogos_da_pasta(pasta):
    """Vídeos de jogo da pasta, sem os gerados (que começam com o nome de outro jogo + '_')."""
    todos = sorted(pasta.glob("*.mp4"))
    nomes = {p.stem for p in todos}
    return [p for p in todos if not any(m in p.stem for m in MARCAS_GERADOS)
            and not any(p.stem.startswith(n + "_") for n in nomes if n != p.stem)]

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(RAIZ / "scripts"))
import enviar_canal  # noqa: E402
import filtros_cor  # noqa: E402
from sessao import Sessao, caminho_sugestoes  # noqa: E402
from match_marker import (TennisScore, editor_de_placar, normalizar_regras, pegar_trava, recalcular,  # noqa: E402
                          snapshot_do_editor, soltar_trava)

VIDEO_SERVIDO = {}   # token -> caminho do arquivo que o player pode pedir
API_HTTP = None      # modo --navegador: a Api atende por /api/<método> (para testar no navegador)


# ── servidor local: páginas da interface + vídeo com Range ────────────────────
class Servidor(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=str(WEB), **k)

    def log_message(self, *a):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self):
        caminho = urlparse(self.path).path
        if caminho.startswith("/video/"):
            return self._video(unquote(caminho[len("/video/"):]))
        return super().do_GET()

    def do_POST(self):
        """Só no modo --navegador: /api/<método> chama a Api (a janela usa o pywebview)."""
        caminho = urlparse(self.path).path
        if not (API_HTTP and caminho.startswith("/api/")):
            self.send_error(404)
            return
        nome = caminho[len("/api/"):]
        args = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"[]")
        metodo = getattr(API_HTTP, nome, None)
        if nome.startswith("_") or not callable(metodo):
            self.send_error(404)
            return
        corpo = json.dumps(metodo(*args), ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)

    def _video(self, token):
        arq = VIDEO_SERVIDO.get(token)
        if not arq or not os.path.exists(arq):
            self.send_error(404)
            return
        tam = os.path.getsize(arq)
        ini, fim = 0, tam - 1
        m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if m:
            if m.group(1):
                ini = int(m.group(1))
                fim = int(m.group(2)) if m.group(2) else tam - 1
            else:   # bytes=-N: os últimos N bytes
                ini = max(0, tam - int(m.group(2)))
            fim = min(fim, tam - 1)
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {ini}-{fim}/{tam}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(arq)[0] or "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(fim - ini + 1))
        self.end_headers()
        try:
            with open(arq, "rb") as f:
                f.seek(ini)
                falta = fim - ini + 1
                while falta > 0:
                    bloco = f.read(min(1 << 20, falta))
                    if not bloco:
                        break
                    self.wfile.write(bloco)
                    falta -= len(bloco)
        except (ConnectionError, OSError):
            pass   # o player cancela pedidos o tempo todo ao pular no vídeo


def sondar(video):
    """(codec, duração, fps) via ffprobe."""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                        "-show_entries", "stream=codec_name,r_frame_rate:format=duration",
                        "-of", "json", str(video)], capture_output=True, text=True,
                       creationflags=SEM_JANELA, timeout=30)
    d = json.loads(r.stdout or "{}")
    st = (d.get("streams") or [{}])[0]
    num, _, den = (st.get("r_frame_rate") or "30/1").partition("/")
    fps = float(num) / float(den or 1) if float(num or 0) else 30.0
    return st.get("codec_name", ""), float(d.get("format", {}).get("duration", 0) or 0), fps


# ── API chamada pela interface (window.pywebview.api.*) ───────────────────────
class Api:
    def __init__(self):
        self._janela = None
        self._extra_vertical = None
        self._sessao = None
        self._tarefa = None     # {'proc', 'linhas', 'lidas', 'progresso', 'fim', 'ok', 'saida', 'titulo'}
        self._proxy = None      # {'proc', 'video', 'pct', 'fim', 'ok'}
        self._sugerindo = None  # IA procurando pontos para o marcador: {'proc', 'video', 'frac', 'fim', 'ok', 'erro'}

    # config / jogos
    def _cfg(self):
        try:
            return json.loads(CONFIG.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def _gravar_cfg(self, cfg):
        CONFIG.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")

    @staticmethod
    def _json_de(video):
        return Path(video).with_name(Path(video).stem + "_match.json")

    def inicio(self):
        cfg = self._cfg()
        pasta = pasta_videos()
        base = {"tags": cfg.get("_tags", []), "atalhos": cfg.get("_atalhos", {}),
                "ultimo_golpe_s": float(cfg.get("_ultimo_golpe_s", 4.0)),
                "pulo_s": float(cfg.get("_pulo_s", 5.0)), "pasta": str(pasta),
                "filtros": filtros_cor.lista(), "filtro": cfg.get("_filtro_cor", "natural"),
                "canal": self.canal_status()}
        if not pasta.is_dir():
            return dict(base, videos=[], atual=None, sem_pasta=True)
        videos = [str(p) for p in jogos_da_pasta(pasta)]
        ultimo = cfg.get("_ultimo_video")
        if ultimo and not Path(ultimo).exists() and (pasta / Path(ultimo).name).exists():
            ultimo = str(pasta / Path(ultimo).name)   # a pasta mudou de lugar: o mesmo jogo na pasta nova
        if ultimo and Path(ultimo).exists() and ultimo not in videos:
            videos.append(ultimo)
        if not ultimo or ultimo not in videos:
            com_match = [v for v in videos if self._json_de(v).exists()]
            ultimo = max(com_match, key=lambda v: Path(v).stat().st_size) if com_match else (videos[0] if videos else None)
        return dict(base, videos=[{"caminho": v, "nome": Path(v).name} for v in videos], atual=ultimo)

    def carregar(self, video):
        cfg = self._cfg()
        if cfg.get("_ultimo_video") != video:
            cfg["_ultimo_video"] = video
            self._gravar_cfg(cfg)
        match = None
        js = self._json_de(video)
        if js.exists():
            try:
                match = json.loads(js.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as e:
                return {"erro": f"Erro lendo {js.name}: {e}"}
        conf = dict(cfg.get(Path(video).name, {}))
        if conf.get("saque_inicio") not in (1, 2) and conf.get("primeiro_saque") in (1, 2):
            conf["saque_inicio"] = self._primeiro_saque(video, {"saque_inicio": conf["primeiro_saque"]})   # mesma conta, ao contrário
        return {"match": match, "config": conf}

    def _placar_inicio_video(self, video):
        """Placar antes do 1º ponto marcado (ou o que vai valer para ele)."""
        try:
            segs = json.loads(self._json_de(video).read_text(encoding="utf-8")).get("segments") or []
        except (OSError, json.JSONDecodeError):
            segs = []
        if segs:
            return min(segs, key=lambda x: x["start"]).get("score_before", {})
        g = self._cfg().get(Path(video).name, {}).get("placar_inicial") or [0, 0]
        return {"sets": [], "games": list(g)}

    def _primeiro_saque(self, video, conf=None):
        """Quem sacou o 1º game da partida (o que o placar usa), a partir de quem saca no começo do vídeo."""
        conf = conf if conf is not None else self._cfg().get(Path(video).name, {})
        ini = conf.get("saque_inicio")
        if ini not in (1, 2):
            return conf.get("primeiro_saque") if conf.get("primeiro_saque") in (1, 2) else None
        return ini if games_jogados(self._placar_inicio_video(video)) % 2 == 0 else 3 - ini

    def placar_inicial(self, video, g1, g2):
        """Games que já estavam jogados quando começou a filmar. Vale para o 1º ponto e recalcula os seguintes."""
        g1, g2 = max(0, int(g1 or 0)), max(0, int(g2 or 0))
        nome = Path(video).name
        self.salvar_config_video(video, {"placar_inicial": [g1, g2]})
        regras = self._cfg().get(nome, {}).get("regras")
        js = self._json_de(video)
        match = None
        if js.exists():
            try:
                match = json.loads(js.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as e:
                return {"erro": f"Erro lendo {js.name}: {e}"}
            if match.get("segments"):
                st_tmp = {"segments": match["segments"]}
                primeiro = min(st_tmp["segments"], key=lambda x: x["start"])
                if g1 or g2:
                    primeiro["ajuste_placar"] = placar_de_games(g1, g2, regras or match.get("regras"))
                else:
                    primeiro.pop("ajuste_placar", None)
                recalcular(st_tmp, TennisScore(regras or match.get("regras")))
                # correções feitas antes com C que agora batem com a conta ficaram sobrando: saem
                sobrando = [sg for sg in st_tmp["segments"][1:] if sg.get("ajuste_placar") and sg.get("placar_calculado")
                            == f"{sg['ajuste_placar']['point_str']} (games {sg['ajuste_placar']['game_str']})"]
                for sg in sobrando:
                    sg.pop("ajuste_placar")
                if sobrando:
                    recalcular(st_tmp, TennisScore(regras or match.get("regras")))
                match["segments"] = st_tmp["segments"]
                js.write_text(json.dumps(match, indent=2, ensure_ascii=False), encoding="utf-8")
        return {"match": match, "placar_inicial": [g1, g2]}

    def escolher_video(self):
        r = self._janela.create_file_dialog(webview.OPEN_DIALOG, directory=str(pasta_videos()),
                                           file_types=("Vídeos (*.mp4;*.mov;*.mkv)", "Todos (*.*)"))
        return r[0] if r else None

    def abrir_pasta(self, video):
        alvo = Path(video).parent if video else pasta_videos()
        if not alvo.is_dir():
            return {"erro": f"A pasta {alvo} não existe mais. Use 'Trocar pasta…' para dizer onde estão os vídeos."}
        os.startfile(str(alvo))
        return {"ok": True}

    def abrir_gerados(self, video):
        """Abre Gerados/<jogo> (ou Gerados, se esse jogo ainda não tem nada gerado)."""
        if not video:
            return {"erro": "Escolha um jogo."}
        alvo = pasta_gerados(video)
        if not alvo.is_dir():
            alvo = alvo.parent
            if not alvo.is_dir():
                return {"erro": "Nenhum vídeo gerado ainda. Eles vão ficar em Gerados, dentro da pasta dos vídeos."}
        os.startfile(str(alvo))
        return {"ok": True}

    def escolher_pasta(self):
        """Pergunta onde estão os vídeos e guarda na config."""
        atual = pasta_videos()
        r = self._janela.create_file_dialog(webview.FOLDER_DIALOG, directory=str(atual if atual.is_dir() else RAIZ))
        if not r:
            return None
        cfg = self._cfg()
        cfg["_pasta_videos"] = str(Path(r[0] if isinstance(r, (list, tuple)) else r))
        self._gravar_cfg(cfg)
        return cfg["_pasta_videos"]

    def abrir_arquivo(self, caminho):
        if caminho and Path(caminho).exists():
            os.startfile(caminho)

    def salvar_atalhos(self, atalhos):
        """Teclas do marcador escolhidas pelo usuário ({ação: tecla}); só as diferentes do padrão."""
        cfg = self._cfg()
        cfg["_atalhos"] = dict(atalhos or {})
        self._gravar_cfg(cfg)
        return cfg["_atalhos"]

    def salvar_ultimo_golpe(self, seg):
        """Janela em segundos do último golpe (usada no marcador e na geração)."""
        val = max(1.0, min(20.0, float(seg or 4.0)))
        cfg = self._cfg()
        cfg["_ultimo_golpe_s"] = val
        self._gravar_cfg(cfg)
        if self._sessao:
            self._sessao.ultimo_golpe_s = val
        return val

    def salvar_filtro(self, nome):
        """Filtro de cor escolhido na tela Gerar (fica para os próximos vídeos)."""
        cfg = self._cfg()
        cfg["_filtro_cor"] = nome if nome in filtros_cor.FILTROS else "natural"
        self._gravar_cfg(cfg)
        return cfg["_filtro_cor"]

    def previa_filtros(self, video):
        """Um quadro do jogo com cada filtro aplicado (JPEG em base64), para escolher na tela Gerar."""
        import base64
        import cv2
        import numpy as np
        v = Path(video)
        if not v.exists():
            return {"erro": "vídeo não encontrado"}
        t = None
        try:   # o meio de um ponto marcado, perto do começo do jogo (luz parecida com a do vídeo)
            segs = json.loads(self._json_de(v).read_text(encoding="utf-8")).get("segments", [])
            if segs:
                s = segs[min(len(segs) - 1, len(segs) // 4)]
                t = (s["start"] + s["end"]) / 2
        except (OSError, json.JSONDecodeError, KeyError):
            pass
        if t is None:
            t = max(0.0, sondar(v)[1] * 0.25)
        r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", str(v), "-frames:v", "1",
                            "-vf", "scale=360:-2,format=bgr24", "-f", "image2pipe", "-vcodec", "png", "-"],
                           capture_output=True, creationflags=SEM_JANELA, timeout=60)
        img = cv2.imdecode(np.frombuffer(r.stdout, np.uint8), cv2.IMREAD_COLOR) if r.stdout else None
        if img is None:
            return {"erro": "não consegui tirar um quadro do vídeo"}
        cfg = self._cfg().get(v.name, {})
        graus = float(cfg.get("girar") or 0)
        if cfg.get("giros"):
            graus = float(cfg["giros"][0][1])
        if abs(graus) > 0.01:   # mesmo giro do vídeo final
            import math
            h, w = img.shape[:2]
            a = math.radians(abs(graus))
            zoom = max((w * math.cos(a) + h * math.sin(a)) / w, (w * math.sin(a) + h * math.cos(a)) / h)
            img = cv2.warpAffine(img, cv2.getRotationMatrix2D((w / 2, h / 2), graus, zoom), (w, h),
                                 borderMode=cv2.BORDER_REFLECT)
        imgs = {}
        for f in filtros_cor.FILTROS:
            ok, jpg = cv2.imencode(".jpg", filtros_cor.Filtro(f).aplicar(img.copy()), [cv2.IMWRITE_JPEG_QUALITY, 82])
            imgs[f] = "data:image/jpeg;base64," + base64.b64encode(jpg.tobytes()).decode()
        return {"imagens": imgs}

    def salvar_pulo(self, seg):
        """Passo em segundos ao avançar/voltar no marcador."""
        val = round(max(0.1, min(60.0, float(seg or 5.0))), 2)
        cfg = self._cfg()
        cfg["_pulo_s"] = val
        self._gravar_cfg(cfg)
        return val

    def salvar_tags(self, tags):
        cfg = self._cfg()
        cfg["_tags"] = [t for t in tags if t.strip()]
        self._gravar_cfg(cfg)
        return cfg["_tags"]

    def salvar_config_video(self, video, dados):
        cfg = self._cfg()
        nome = Path(video).name
        cfg[nome] = dict(cfg.get(nome, {}), **dados)
        self._gravar_cfg(cfg)
        return cfg[nome]

    def salvar_regras(self, video, regras):
        """Salva o formato do placar do jogo e recalcula o _match.json se já houver pontos."""
        r = normalizar_regras(regras)
        if video:
            self.salvar_config_video(video, {"regras": r})
        match = None
        js = self._json_de(video) if video else None
        if js and js.exists():
            try:
                match = json.loads(js.read_text(encoding="utf-8"))
                match["regras"] = r
                if match.get("segments"):
                    st_tmp = {"segments": match["segments"]}
                    ts = TennisScore(r)
                    recalcular(st_tmp, ts)
                    match["segments"] = st_tmp["segments"]
                js.write_text(json.dumps(match, indent=2, ensure_ascii=False), encoding="utf-8")
            except (OSError, json.JSONDecodeError) as e:
                return {"erro": f"Erro atualizando {js.name}: {e}"}
        return {"regras": r, "match": match}

    # marcador
    def marcador_preparar(self, video, tentar_de_novo=False):
        """Diz qual arquivo o player vai tocar; se o vídeo for HEVC, gera a cópia H.264."""
        codec, dur, fps = sondar(video)
        if codec in ("h264", "avc1"):
            return {"pronto": True, "arquivo": video, "duracao": dur, "fps": fps}
        proxy = caminho_proxy(video)
        if proxy.exists():
            return {"pronto": True, "arquivo": str(proxy), "duracao": dur, "fps": fps}
        p = self._proxy if self._proxy and self._proxy["video"] == video else None
        if p and p["fim"] and not p["ok"] and not tentar_de_novo:
            return {"pronto": False, "erro": p["erro"], "codec": codec}   # falhou: não fica recomeçando em 0%
        if not p or (p["fim"] and not p["ok"]):
            self._gerar_proxy(video, proxy, dur)
        return {"pronto": False, "pct": self._proxy["pct"], "etapa": self._proxy["etapa"], "codec": codec}

    def _gerar_proxy(self, video, proxy, dur):
        """Cópia H.264 8-bit em 720p. 1º pela placa de vídeo (NVENC); se ela não der conta, pelo processador."""
        proxy.parent.mkdir(exist_ok=True)
        parte = proxy.with_suffix(".part.mp4")
        comum_ini = ["ffmpeg", "-hide_banner", "-y"]
        # format=yuv420p: vídeos 10-bit (HDR do celular) não entram no encoder H.264 da placa
        comum_fim = ["-i", str(video), "-map", "0:v:0", "-map", "0:a:0?", "-vf", "scale=-2:720,format=yuv420p"]
        saida = ["-g", "30", "-bf", "0", "-c:a", "aac", "-b:a", "128k",
                 "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", str(parte)]
        tentativas = [
            ("placa de vídeo", comum_ini + ["-hwaccel", "cuda"] + comum_fim + ["-c:v", "h264_nvenc", "-preset", "p4", "-b:v", "2500k"] + saida),
            ("processador", comum_ini + comum_fim + ["-c:v", "libx264", "-preset", "veryfast", "-crf", "24"] + saida),
        ]
        self._proxy = {"proc": None, "video": video, "pct": 0.0, "fim": False, "ok": False, "erro": None,
                       "etapa": tentativas[0][0]}
        estado = self._proxy

        def rodar():
            erro = ""
            for etapa, cmd in tentativas:
                estado["etapa"], estado["pct"] = etapa, 0.0
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        creationflags=SEM_JANELA, text=True, errors="replace")
                estado["proc"] = proc
                linhas_erro = []
                leitor = threading.Thread(target=lambda: linhas_erro.extend(proc.stderr), daemon=True)
                leitor.start()
                for linha in proc.stdout:
                    m = re.match(r"out_time_us=(\d+)", linha)
                    if m and dur:
                        estado["pct"] = min(99.0, int(m.group(1)) / 1e6 / dur * 100)
                proc.wait()
                leitor.join(timeout=5)
                if proc.returncode == 0 and parte.exists() and parte.stat().st_size > 0:
                    parte.replace(proxy)
                    estado["ok"] = True
                    break
                if estado.get("cancelado"):
                    break
                erro = next((l.strip() for l in reversed(linhas_erro)
                             if l.strip() and not l.startswith(("frame=", "  ", "[aac", "Conversion failed"))), f"código {proc.returncode}")
            if not estado["ok"]:
                try:
                    parte.unlink()
                except OSError:
                    pass
                estado["erro"] = f"Não consegui preparar o vídeo ({erro})."
            estado["fim"] = True

        threading.Thread(target=rodar, daemon=True).start()

    def servir(self, video):
        """URL de um vídeo que o player toca (o original H.264 ou a cópia já pronta); None se não houver."""
        codec, _, _ = sondar(video)
        proxy = caminho_proxy(video)
        arquivo = video if codec in ("h264", "avc1") else str(proxy) if proxy.exists() else None
        if not arquivo:
            return None
        token = f"g{int(time.time() * 1000)}{Path(arquivo).suffix}"
        VIDEO_SERVIDO[token] = arquivo
        return f"/video/{token}"

    def marcador_abrir(self, video, arquivo, duracao, fps, p1, p2):
        token = f"{int(time.time() * 1000)}{Path(arquivo).suffix}"
        VIDEO_SERVIDO[token] = arquivo
        cfg = self._cfg()
        regras = cfg.get(Path(video).name, {}).get("regras")
        self._sessao = Sessao(video, str(self._json_de(video)), p1 or "Jogador 1", p2 or "Jogador 2", duracao, fps,
                              tags=cfg.get("_tags", []), ultimo_golpe_s=float(cfg.get("_ultimo_golpe_s", 4.0)),
                              regras=regras)
        st = self._sessao.state
        ini = cfg.get(Path(video).name, {}).get("placar_inicial") or [0, 0]
        if not st["segments"] and any(ini):   # começou a filmar com o jogo andando
            snap = placar_de_games(ini[0], ini[1], st.get("regras"))
            st["ajuste_pendente"] = snap
            self._sessao.score.restore(snap)
        if not st["segments"] and not st["bloopers"] and not Path(self._sessao.sug_path).exists():
            self.marcador_sugerir(video)   # vídeo novo: a IA já procura os pontos na primeira vez
        return {"url": f"/video/{token}", "pos": self._sessao.pos_inicial, "estado": self._sessao.estado()}

    def marcador_sugerir(self, video):
        """Roda o detector e grava <vídeo>_sugestoes.json; o _match.json não é tocado."""
        if not (IA_DIR / "modelo.joblib").exists():
            return {"erro": "Treine a IA primeiro (aba IA)."}
        if self._sugerindo and not self._sugerindo["fim"]:
            return {"ok": True}
        py = python_ia()
        destino = caminho_sugestoes(self._json_de(video))
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", TVI_PROGRESSO="1")
        proc = subprocess.Popen([py, "-u", "detectar.py", str(video), "--sugestoes", destino], cwd=IA_DIR, env=env,
                                creationflags=SEM_JANELA, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        s = {"proc": proc, "video": video, "frac": 0.0, "fim": False, "ok": False, "erro": None}
        self._sugerindo = s

        def ler():
            ultimas = []
            for bruto in iter(proc.stdout.readline, b""):
                linha = bruto.decode("utf-8", errors="replace").rstrip()
                if linha.startswith("@@ "):
                    s["frac"] = float(linha[3:] or 0)
                elif linha:
                    ultimas = (ultimas + [linha])[-5:]
            proc.wait()
            s["ok"] = proc.returncode == 0
            if s["ok"] and self._sessao and self._sessao.video_path == video:
                self._sessao.carregar_sugestoes()
            elif not s["ok"]:
                s["erro"] = ultimas[-1] if ultimas else "a IA parou sem dizer por quê"
            s["fim"] = True

        threading.Thread(target=ler, daemon=True).start()
        return {"ok": True}

    def marcador_sugestoes_status(self, video):
        s = self._sugerindo
        if not s or s["video"] != video:
            return None
        return {"rodando": not s["fim"], "frac": s["frac"], "ok": s["ok"], "erro": s["erro"],
                "estado": self._sessao.estado() if s["fim"] and self._sessao else None}

    def marcador_tecla(self, k, pos):
        return self._sessao.tecla(k, pos) if self._sessao else None

    def marcador_tag(self, tag, pos):
        if not self._sessao:
            return None
        self._sessao.alternar_tag(tag, pos)
        return self._sessao.estado()

    def marcador_nova_tag(self, nome, pos):
        """Cria a tag (vale para todos os jogos) e já marca no lance que está recebendo tags."""
        nome = (nome or "").strip()
        cfg = self._cfg()
        tags = cfg.get("_tags", [])
        if nome and not any(t.lower() == nome.lower() for t in tags):
            tags.append(nome)
            cfg["_tags"] = tags
            self._gravar_cfg(cfg)
        nome = next((t for t in tags if t.lower() == nome.lower()), nome)
        if self._sessao:
            self._sessao.tags = list(tags)
            st = self._sessao.state
            st["pos_s"] = float(pos)
            # só marca se tem lance esperando tags ou o cursor está num lance (não no "último lance" lá atrás)
            perto = st.get("blooper_pendente") is not None or any(
                b["start"] - 1.0 <= st["pos_s"] <= b["end"] + 1.0 for b in st["bloopers"])
            alvo = self._sessao.lance_alvo() if nome and perto else None
            if alvo is not None and nome not in alvo.get("tags", []):
                self._sessao.alternar_tag(nome, pos)
        return {"tags": tags, "estado": self._sessao.estado() if self._sessao else None}

    def marcador_pos(self, pos):
        """Posição do vídeo de tempos em tempos: se a janela fechar, salva onde parou."""
        if self._sessao:
            self._sessao.state['pos_s'] = max(0.0, min(self._sessao.duracao, float(pos)))

    def marcador_sair(self, pos):
        if self._sessao:
            self._sessao.sair(pos)
            self._sessao = None
        VIDEO_SERVIDO.clear()

    # tarefas (gerar vídeo, estatísticas, IA)
    def _rodar(self, cmd, cwd, titulo, saida=None, nome=""):
        """titulo: o que está sendo feito ('Gerando vídeo'); nome: do quê (arquivo ou jogo)."""
        if self._tarefa and not self._tarefa["fim"]:
            return {"erro": "Já tem uma tarefa rodando. Espere terminar ou clique em Parar."}
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", TVI_PROGRESSO="1")
        proc = subprocess.Popen(cmd, cwd=cwd, env=env, creationflags=SEM_JANELA,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        t = {"proc": proc, "linhas": [], "lidas": 0, "item": None, "rotulo": "", "frac": 0.0, "juntando": False,
             "fim": False, "ok": False, "parado": False, "saida": saida, "titulo": titulo, "nome": nome,
             "inicio": time.time(), "duracao": None, "etapa": None, "resumo": None}
        self._tarefa = t

        def ler():
            for bruto in iter(proc.stdout.readline, b""):
                linha = bruto.decode("utf-8", errors="replace").rstrip()
                if linha.startswith("@@saida "):   # o script avisou onde salvou de verdade
                    t["saida"] = linha[len("@@saida "):].strip()
                    continue
                if linha.startswith("@@etapa "):   # o que está fazendo agora (envio pro canal)
                    t["etapa"] = linha[len("@@etapa "):].strip()
                    continue
                if linha.startswith("@@resumo "):   # frase final para o quadro Tarefa
                    t["resumo"] = linha[len("@@resumo "):].strip()
                    t["linhas"].append(t["resumo"])
                    continue
                if linha.startswith("@@ "):   # progresso dentro do clipe (render_highlights)
                    t["frac"] = float(linha[3:] or 0)
                    continue
                if linha.startswith(("[mov,", "[aost", "[out#", "frame=", "[vost")):
                    continue
                m = re.search(r"\[\s*(\d+)/(\d+)\]\s*(\w+)?", linha)
                if m:
                    t["item"] = [int(m.group(1)), int(m.group(2))]
                    t["rotulo"] = "lance" if m.group(3) == "falha" else (m.group(3) or "")
                    t["frac"] = 0.0
                if linha.startswith("Concatenando"):
                    t["juntando"] = True
                t["linhas"].append(linha)
            proc.wait()
            t["ok"] = proc.returncode == 0
            t["duracao"] = time.time() - t["inicio"]
            t["fim"] = True

        threading.Thread(target=ler, daemon=True).start()
        return {"ok": True}

    def tarefa_status(self):
        t = self._tarefa
        if not t:
            return None
        novas = t["linhas"][t["lidas"]:]
        t["lidas"] += len(novas)
        fracao = None   # 0..1 do total, quando dá para saber
        if t["item"]:
            i, n = t["item"]
            fracao = 0.97 if t["juntando"] else min(0.96, (i - 1 + t["frac"]) / n * 0.96)
        if t["fim"] and t["ok"]:
            fracao = 1.0
        return {"titulo": t["titulo"], "nome": t["nome"], "novas": novas, "item": t["item"], "rotulo": t["rotulo"],
                "fracao": fracao, "etapa": t["etapa"], "resumo": t["resumo"], "juntando": t["juntando"], "fim": t["fim"], "ok": t["ok"], "parado": t["parado"],
                "decorrido": (t["duracao"] if t["fim"] else time.time() - t["inicio"]),
                "erro": next((l for l in reversed(t["linhas"]) if "ERRO" in l or "Error" in l), None) if t["fim"] and not t["ok"] else None,
                "saida": t["saida"] if t["saida"] and Path(t["saida"]).exists() else None}

    def parar(self):
        if self._tarefa and not self._tarefa["fim"]:
            self._tarefa["parado"] = True
            self._tarefa["proc"].terminate()

    def mostrar_na_pasta(self, caminho):
        if caminho and Path(caminho).exists():
            subprocess.Popen(["explorer", "/select,", str(Path(caminho))])

    def gerar(self, video, o):
        """o: opções da tela Gerar vídeo (mesmos parâmetros do painel antigo)."""
        v = Path(video)
        partes = []
        if o.get("vencedor"):
            partes.append(re.sub(r"\W+", "", o.get("nome_vencedor", "")) or f"jogador{o['vencedor']}")
        if o["modo"] == "destaques":
            partes.append("melhores")
        if o["modo"] == "falhas":
            partes.append("lances")
        partes += [re.sub(r"\W+", "", t) or "tag" for t in o.get("tags", [])]
        if o.get("min"):
            partes.append(f"min{o['min']}s")
        if o.get("top"):
            partes.append(f"top{o['top']}")
        if o.get("ultimo_golpe") and o["modo"] != "falhas":
            u = float(o["ultimo_golpe"])
            partes.append(f"ult{int(u) if u.is_integer() else str(u).replace('.', 'p')}s")
        if not partes:   # só formato/cor: o nome começa pelo conteúdo
            partes.append("highlights")
        if o.get("vertical"):
            partes.append("vertical_bola" if o.get("seguir_bola") else "vertical")
        if o.get("sem_placar"):
            partes.append("semplacar")
        if o.get("filtro") and o["filtro"] != "natural":
            partes.append(o["filtro"])
        nome = "_".join(partes) or "highlights"
        pasta = pasta_gerados(v) / grupo_gerado(o["modo"], o.get("tags"))
        pasta.mkdir(parents=True, exist_ok=True)
        if o.get("separados"):   # um vídeo por ponto, numa pasta com o nome que o vídeo teria
            saida = pasta / nome
            antigos = sorted(saida.glob("ponto_*.mp4")) + sorted(saida.glob("lance_*.mp4")) if saida.is_dir() else []
            if antigos and not o.get("substituir"):
                return {"existe": f"A pasta {saida.name}"}
            for arq in antigos:   # substituir: tira os clipes da geração anterior
                arq.unlink()
            destino = ["--no-concat", "--outdir", str(saida)]
        else:
            saida = pasta / (nome + ".mp4")
            if saida.exists() and not o.get("substituir"):
                return {"existe": saida.name}
            destino = ["--out", str(saida)]
        cmd = [str(PY_VENV), "-u", "scripts/render_highlights.py", str(v), str(self._json_de(v)),
               *destino, "--pre", str(o["pre"]), "--post", str(o["post"]),
               "--qualidade", o["qualidade"]]
        if o["modo"] == "destaques":
            cmd.append("--so-destaques")
        if o["modo"] == "falhas":
            cmd.append("--so-falhas")
        if o.get("tags"):
            cmd += ["--tags", *o["tags"]]
        if o.get("vencedor"):
            cmd += ["--vencedor", str(o["vencedor"])]
        cfg = self._cfg().get(v.name, {})
        if abs(float(cfg.get("girar") or 0)) > 0.01:
            cmd += ["--girar", f"{float(cfg['girar']):.2f}"]
        if cfg.get("giros"):
            cmd += ["--giros", ",".join(f"{int(d)}:{float(g):.2f}" for d, g in cfg["giros"])]
        saque = self._primeiro_saque(v)
        if saque:
            cmd += ["--primeiro-saque", str(saque)]
        if o.get("min"):
            cmd += ["--min-duracao", str(o["min"])]
        if o.get("top"):
            cmd += ["--top", str(o["top"])]
        if o.get("ultimo_golpe") and o["modo"] != "falhas":
            cmd += ["--ultimo-golpe", str(o["ultimo_golpe"])]
        if o.get("faltas") and not o.get("ultimo_golpe"):
            cmd.append("--com-faltas")
        if o.get("vertical"):
            cmd.append("--vertical")
            if o.get("seguir_bola"):
                cmd.append("--seguir-bola")
        if o.get("sem_placar"):
            cmd.append("--sem-placar")
        if o.get("filtro") and o["filtro"] != "natural":
            cmd += ["--filtro", o["filtro"]]
        return self._rodar(cmd, RAIZ, "Gerando vídeo", saida=str(saida), nome=saida.name)

    def estatisticas(self, video):
        v = Path(video)
        saida = pasta_gerados(v) / "estatisticas.html"
        saida.parent.mkdir(parents=True, exist_ok=True)
        cmd = [str(PY_VENV), "-u", "scripts/estatisticas.py", str(v), str(self._json_de(v)), "--out", str(saida)]
        saque = self._primeiro_saque(v)
        if saque:
            cmd += ["--primeiro-saque", str(saque)]
        return self._rodar(cmd, RAIZ, "Estatísticas", nome=v.name,
                           saida=str(saida.with_suffix(".png")))   # a imagem é o que vai para os amigos

    # canal: lances -> Creator, vídeo e marcação -> Google Drive (só com "_canal" no painel_config.json)
    def canal_status(self):
        """None quando o canal não está configurado (o botão nem aparece)."""
        c = self._cfg().get("_canal") or {}
        if not all(c.get(k) for k in ("url", "chave", "projeto", "pasta_drive")):
            return None
        s = enviar_canal.ler_sessao(c["url"])
        return {"email": s["email"] if s else None, "pasta": Path(c["pasta_drive"]).name}

    def canal_entrar(self, email, senha):
        c = self._cfg().get("_canal") or {}
        try:
            return {"email": enviar_canal.entrar(c["url"], c["chave"], email or "", senha or "")}
        except enviar_canal.Erro as e:
            return {"erro": str(e)}
        except (OSError, KeyError) as e:
            return {"erro": f"Não consegui guardar o login neste PC ({e})."}

    def canal_sair(self):
        enviar_canal.sair()

    def enviar_canal(self, video):
        v = Path(video)
        if not self._json_de(v).exists():
            return {"erro": "Marque este jogo antes de enviar."}
        return self._rodar([str(PY_VENV), "-u", "scripts/enviar_canal.py", str(v), str(self._json_de(v)), str(CONFIG)],
                           RAIZ, "Enviando pro canal", nome=v.name)

    def extra_vertical(self):
        """Se o pacote do vídeo vertical (PyTorch) já está instalado e quanto ele tem para baixar."""
        if self._extra_vertical is None:
            self._extra_vertical = tem_extra_vertical()
        nv = tem_nvidia()
        return {"instalado": self._extra_vertical, "nvidia": nv, "tamanho": "≈3 GB" if nv else "≈700 MB"}

    def instalar_extra_vertical(self):
        self._extra_vertical = None   # checa de novo depois de baixar
        cmd = [str(PY_VENV), "-u", "scripts/instalar_vertical.py"] + (["--nvidia"] if tem_nvidia() else [])
        return self._rodar(cmd, RAIZ, "Baixando o pacote do vídeo vertical", nome="PyTorch + YOLO")

    def treinar(self):
        if not (IA_DIR / "treinar.py").exists():
            return {"erro": f"Não encontrei {IA_DIR / 'treinar.py'}"}
        py = python_ia()
        return self._rodar([py, "-u", "treinar.py", str(pasta_videos())], IA_DIR, "Treinando a IA", nome="com todos os jogos marcados")

    def detectar(self, video, cortar):
        if not (IA_DIR / "modelo.joblib").exists():
            return {"erro": "Treine a IA primeiro."}
        py = python_ia()
        v = Path(video)
        cmd = [py, "-u", "detectar.py", str(v)] + ((["--cortar", "--nvenc"] if tem_nvidia() else ["--cortar"]) if cortar else [])
        return self._rodar(cmd, IA_DIR, "Detectando pontos", nome=v.name, saida=str(v.with_name(v.stem + "_pontos")))


def modo_navegador(porta):
    """Para testar a interface num navegador comum: a Api responde em /api/<método>."""
    global API_HTTP
    API_HTTP = Api()
    srv = ThreadingHTTPServer(("127.0.0.1", porta), Servidor)
    srv.daemon_threads = True
    print(f"Abra http://127.0.0.1:{porta}/index.html", flush=True)
    srv.serve_forever()


def main():
    if "--navegador" in sys.argv:
        return modo_navegador(int(sys.argv[sys.argv.index("--navegador") + 1]))
    trava = RAIZ / ".app.lock"
    if not pegar_trava(str(trava)):
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, "O Tennis Video IA já está aberto (veja na barra de tarefas).",
                                         "Tennis Video IA", 0x40 | 0x40000)
        return
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Servidor)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    api = Api()
    api._janela = webview.create_window("Tennis Video IA", f"http://127.0.0.1:{srv.server_address[1]}/index.html",
                                       js_api=api, width=1440, height=900, min_size=(1000, 680),
                                       background_color="#0D1015")

    def ao_fechar():
        if api._sessao:   # fechou a janela com o marcador aberto: salva onde parou
            api._sessao.salvar()
        if api._proxy and not api._proxy["fim"]:
            api._proxy["cancelado"] = True   # não tenta de novo pelo processador ao fechar
            if api._proxy["proc"]:
                api._proxy["proc"].terminate()

    api._janela.events.closing += ao_fechar
    try:
        webview.start(debug="--debug" in sys.argv)
    finally:
        soltar_trava(str(trava))


if __name__ == "__main__":
    main()
