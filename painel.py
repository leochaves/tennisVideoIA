"""Painel do Tennis Video IA — interface para marcar pontos, gerar vídeos e usar a IA.

Abrir: clique duplo em painel.bat (ou: .venv\\Scripts\\pythonw.exe painel.py)
"""

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

import cv2
from PIL import Image, ImageTk

RAIZ = Path(__file__).resolve().parent
PY_VENV = RAIZ / ".venv" / "Scripts" / "python.exe"
IA_DIR = Path(r"C:\Users\leoch\outros\tennis-pontos")
# qualidade do video gerado: nome no painel -> (opcao do gerador, Mbps aproximado)
QUALIDADES = {"Alta (1080p, ~70 MB/min)": ("alta", 9.0),
              "Média (1080p, ~25 MB/min)": ("media", 3.3),
              "Leve - WhatsApp (720p, ~14 MB/min)": ("leve", 1.9)}
QUALIDADES_NOMES = list(QUALIDADES)
CONFIG = RAIZ / "painel_config.json"   # por video: giro e quem sacou o 1o game
try:   # a mesma pasta de vídeos escolhida no app novo (Trocar pasta…)
    PASTA_VIDEOS = Path(json.loads(CONFIG.read_text(encoding="utf-8")).get("_pasta_videos") or RAIZ / "videos")
except (OSError, json.JSONDecodeError):
    PASTA_VIDEOS = RAIZ / "videos"
SEM_JANELA = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
# vídeos gerados por este projeto — não aparecem na lista de jogos
MARCAS_GERADOS = ("_highlights", "_melhores", "_longos", "_top", "_min", "_annotated", "_pose", "_yolo",
                  "_play", "_so_pontos", "_marco")


def saques(s):
    """Saques antes do rally (faltas e lets); aceita o formato antigo falta_1o_saque."""
    return (s.get("saques_anteriores") or ([dict(s["falta_1o_saque"], tipo="falta")] if s.get("falta_1o_saque") else []))


def _processo_vivo(pid):
    """True se o processo pid ainda está rodando (Windows)."""
    import ctypes
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, int(pid))   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    codigo = ctypes.c_ulong()
    vivo = k32.GetExitCodeProcess(h, ctypes.byref(codigo)) and codigo.value == 259   # STILL_ACTIVE
    k32.CloseHandle(h)
    return bool(vivo)


def pegar_trava(caminho):
    """Cria a trava com o PID atual. Retorna False se outra instância já estiver aberta."""
    try:
        pid = int(open(caminho, encoding='utf-8').read().strip() or 0)
        if pid and pid != os.getpid() and _processo_vivo(pid):
            return False
    except (OSError, ValueError):
        pass
    with open(caminho, 'w', encoding='utf-8') as f:
        f.write(str(os.getpid()))
    return True


def soltar_trava(caminho):
    try:
        if int(open(caminho, encoding='utf-8').read().strip() or 0) == os.getpid():
            os.unlink(caminho)
    except (OSError, ValueError):
        pass


def fmt_min(seg):
    m, s = divmod(int(round(seg)), 60)
    return f"{m}:{s:02d}"


class Painel(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Tennis Video IA")
        self.geometry("880x820")
        self.minsize(780, 720)
        self.fila = queue.Queue()
        self.tarefa = None          # processo de geração / IA em andamento
        self.marcador = None        # processo do marcador
        self.match = None           # JSON do vídeo selecionado

        estilo = ttk.Style(self)
        if "vista" in estilo.theme_names():
            estilo.theme_use("vista")
        estilo.configure("Titulo.TLabel", font=("Segoe UI", 11, "bold"))
        estilo.configure("Grande.TButton", font=("Segoe UI", 10, "bold"), padding=6)

        self._montar_topo()
        abas = ttk.Notebook(self)
        abas.pack(fill="x", padx=10, pady=(4, 0))
        abas.add(self._aba_marcar(abas), text="  Marcar pontos  ")
        abas.add(self._aba_gerar(abas), text="  Gerar vídeo  ")
        abas.add(self._aba_ia(abas), text="  IA  ")
        self._montar_log()

        self.atualizar_lista()
        self.after(150, self._ler_fila)
        self.after(1000, self._vigiar_marcador)

    # ── topo: escolha do vídeo + resumo ──────────────────────────────────────
    def _montar_topo(self):
        f = ttk.Frame(self, padding=(10, 10, 10, 4))
        f.pack(fill="x")
        ttk.Label(f, text="Jogo:", style="Titulo.TLabel").grid(row=0, column=0, sticky="w")
        self.var_video = tk.StringVar()
        self.cb_video = ttk.Combobox(f, textvariable=self.var_video, state="readonly", width=60)
        self.cb_video.grid(row=0, column=1, sticky="we", padx=6)
        self.cb_video.bind("<<ComboboxSelected>>", lambda e: self.carregar_match())
        ttk.Button(f, text="Outro vídeo...", command=self.escolher_video).grid(row=0, column=2)
        ttk.Button(f, text="Abrir pasta", command=lambda: os.startfile(self.pasta_atual())).grid(row=0, column=3, padx=(6, 0))
        ttk.Button(f, text="Estatísticas da partida", command=self.estatisticas).grid(row=0, column=4, padx=(6, 0))
        f.columnconfigure(1, weight=1)
        self.var_resumo = tk.StringVar(value="")
        ttk.Label(f, textvariable=self.var_resumo, foreground="#333").grid(row=1, column=0, columnspan=4, sticky="w", pady=(6, 0))

    def atualizar_lista(self, selecionar=None):
        videos = sorted(p for p in PASTA_VIDEOS.glob("*.mp4") if not any(m in p.stem for m in MARCAS_GERADOS))
        self.videos = {p.name: p for p in videos}
        if selecionar is not None:
            self.videos[selecionar.name] = selecionar
        nomes = list(self.videos)
        self.cb_video["values"] = nomes
        if selecionar is None and not self.var_video.get():
            ultimo = self.ler_config().get("_ultimo_video")
            if ultimo and Path(ultimo).exists():
                selecionar = Path(ultimo)
                self.videos[selecionar.name] = selecionar
                nomes = list(self.videos)
                self.cb_video["values"] = nomes
        alvo = selecionar.name if selecionar else (self.var_video.get() or "")
        if alvo not in nomes:
            com_match = [n for n in nomes if self.json_de(self.videos[n]).exists()]
            alvo = max(com_match, key=lambda n: self.videos[n].stat().st_size) if com_match else (nomes[0] if nomes else "")
        self.var_video.set(alvo)
        self.carregar_match()

    def escolher_video(self):
        arq = filedialog.askopenfilename(title="Escolha o vídeo do jogo", initialdir=PASTA_VIDEOS,
                                         filetypes=[("Vídeos", "*.mp4 *.mov *.mkv"), ("Todos", "*.*")])
        if arq:
            self.atualizar_lista(selecionar=Path(arq))

    def video_atual(self):
        return self.videos.get(self.var_video.get())

    def pasta_atual(self):
        v = self.video_atual()
        return str(v.parent if v else PASTA_VIDEOS)

    @staticmethod
    def json_de(video):
        return video.with_name(video.stem + "_match.json")

    def carregar_match(self):
        v = self.video_atual()
        if v:   # lembra o último jogo usado
            cfg = self.ler_config()
            if cfg.get("_ultimo_video") != str(v):
                cfg["_ultimo_video"] = str(v)
                CONFIG.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
        self.match = None
        if v and self.json_de(v).exists():
            try:
                self.match = json.loads(self.json_de(v).read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as e:
                self.var_resumo.set(f"Erro lendo {self.json_de(v).name}: {e}")
                return
        if not v:
            self.var_resumo.set("Nenhum vídeo na pasta videos.")
        elif not self.match:
            self.var_resumo.set("Ainda sem pontos marcados neste vídeo.")
        else:
            segs = self.match.get("segments", [])
            ult = segs[-1]["score_after"] if segs else None
            sets = f"sets {ult['sets_str']}, " if ult and ult.get("sets_str") else ""
            placar = f"  |  placar: {sets}games {ult['game_str']}, {ult['point_str']}" if ult else ""
            self.var_resumo.set(
                f"{len(segs)} pontos marcados  |  {sum(1 for s in segs for a in saques(s) if a['tipo'] == 'falta')} faltas"
                f"  |  {sum(1 for s in segs for a in saques(s) if a['tipo'] == 'let')} lets"
                f"  |  {sum(1 for s in segs if s.get('destaque'))} destaques"
                f"  |  {sum(1 for s in segs if s.get('tags'))} com tags"
                f"  |  {len(self.match.get('bloopers', []))} falhas"
                f"  |  marcado até {fmt_min(segs[-1]['end']) if segs else '0:00'}{placar}")
            jog = self.match.get("players", {})
            self.var_p1.set(jog.get("p1", self.var_p1.get()))
            self.var_p2.set(jog.get("p2", self.var_p2.get()))
        if hasattr(self, "cb_saque"):
            self.cb_saque["values"] = ["Não mostrar", self.var_p1.get(), self.var_p2.get()]
            cfg = self.ler_config().get(v.name, {}) if v else {}
            self.var_girar.set(cfg.get("girar", 0.0))
            saque = cfg.get("primeiro_saque")
            self.var_saque.set(self.var_p1.get() if saque == 1 else self.var_p2.get() if saque == 2 else "Não mostrar")
        if hasattr(self, "cb_jogador"):
            self.cb_jogador["values"] = ["Todos", self.var_p1.get(), self.var_p2.get()]
            if self.var_jogador.get() not in self.cb_jogador["values"]:
                self.var_jogador.set("Todos")
        self.atualizar_tags_gerar()
        self.atualizar_previa()

    # ── aba Marcar ───────────────────────────────────────────────────────────
    def _aba_marcar(self, pai):
        f = ttk.Frame(pai, padding=12)
        ttk.Label(f, text="Jogador 1:").grid(row=0, column=0, sticky="w")
        self.var_p1 = tk.StringVar(value="Leo")
        ttk.Entry(f, textvariable=self.var_p1, width=18).grid(row=0, column=1, sticky="w", padx=6)
        ttk.Label(f, text="Jogador 2:").grid(row=0, column=2, sticky="w", padx=(12, 0))
        self.var_p2 = tk.StringVar(value="Marcelo")
        ttk.Entry(f, textvariable=self.var_p2, width=18).grid(row=0, column=3, sticky="w", padx=6)
        self.bt_marcar = ttk.Button(f, text="▶  Abrir marcador (continua de onde parou)",
                                    style="Grande.TButton", command=self.abrir_marcador)
        self.bt_marcar.grid(row=1, column=0, columnspan=4, sticky="w", pady=10)
        atalhos = ("S ponto (início/fim)    F falta    L let    C corrigir placar    B falha (lance ruim)    H destaque    T tags    1/2 vencedor    Z desfaz    Q sair\n"
                   "Espaço tocar/pausar    A/D (ou ←/→) 5 s    - / + velocidade    N/P lances    E continuar marcando\n"
                   "Revisando um ponto:  [ ] início/fim    F/L falta/let esquecido    1/2 troca vencedor    X X apaga    H destaque    T tags    C placar\n"
                   "Clique na barra = ir para o momento    Clique no vídeo = tocar/pausar")
        ttk.Label(f, text=atalhos, foreground="#555", justify="left").grid(row=2, column=0, columnspan=4, sticky="w")

        tg = ttk.LabelFrame(f, text=" Minhas tags ", padding=8)
        tg.grid(row=3, column=0, columnspan=4, sticky="we", pady=(10, 0))
        self.lb_tags = tk.Listbox(tg, height=5, width=28, activestyle="none", exportselection=False)
        self.lb_tags.grid(row=0, column=0, rowspan=4, sticky="nsw")
        self.var_nova_tag = tk.StringVar()
        en = ttk.Entry(tg, textvariable=self.var_nova_tag, width=24)
        en.grid(row=0, column=1, sticky="w", padx=(10, 4))
        en.bind("<Return>", lambda e: self.adicionar_tag())
        ttk.Button(tg, text="Adicionar", command=self.adicionar_tag).grid(row=0, column=2, sticky="w")
        bts = ttk.Frame(tg)
        bts.grid(row=1, column=1, columnspan=2, sticky="w", padx=(10, 0), pady=(6, 0))
        ttk.Button(bts, text="Remover", command=self.remover_tag).pack(side="left")
        ttk.Button(bts, text="▲", width=3, command=lambda: self.mover_tag(-1)).pack(side="left", padx=(8, 2))
        ttk.Button(bts, text="▼", width=3, command=lambda: self.mover_tag(+1)).pack(side="left")
        ttk.Label(tg, text="No marcador, a tecla T abre essas tags; as 9 primeiras têm atalho 1-9.\n"
                           "Um ponto pode ter várias. Depois, filtre por elas na aba Gerar vídeo.",
                  foreground="#555", justify="left").grid(row=2, column=1, columnspan=2, sticky="w", padx=(10, 0), pady=(6, 0))
        self.mostrar_tags()
        return f

    # ── tags criadas pelo usuário (valem para todos os jogos) ────────────────
    def tags(self):
        return list(self.ler_config().get("_tags", []))

    def salvar_tags(self, tags):
        cfg = self.ler_config()
        cfg["_tags"] = tags
        CONFIG.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
        self.mostrar_tags()
        self.atualizar_tags_gerar()

    def mostrar_tags(self, selecionar=None):
        self.lb_tags.delete(0, "end")
        for i, t in enumerate(self.tags()):
            self.lb_tags.insert("end", f"{i + 1}  {t}" if i < 9 else f"    {t}")
        if selecionar is not None:
            self.lb_tags.selection_set(selecionar)
            self.lb_tags.see(selecionar)

    def adicionar_tag(self):
        nova = self.var_nova_tag.get().strip()
        tags = self.tags()
        if not nova:
            return
        if nova.lower() in (t.lower() for t in tags):
            messagebox.showinfo("Tags", f"A tag '{nova}' já existe.")
            return
        self.salvar_tags(tags + [nova])
        self.var_nova_tag.set("")

    def remover_tag(self):
        sel = self.lb_tags.curselection()
        if not sel:
            return
        tags = self.tags()
        tag = tags[sel[0]]
        if not messagebox.askyesno("Tags", f"Remover a tag '{tag}' da lista?\n"
                                           "Os pontos que já têm essa tag continuam com ela."):
            return
        del tags[sel[0]]
        self.salvar_tags(tags)

    def mover_tag(self, delta):
        sel = self.lb_tags.curselection()
        tags = self.tags()
        if not sel or not 0 <= sel[0] + delta < len(tags):
            return
        i = sel[0]
        tags[i], tags[i + delta] = tags[i + delta], tags[i]
        self.salvar_tags(tags)
        self.mostrar_tags(selecionar=i + delta)

    def abrir_marcador(self):
        v = self.video_atual()
        if not v:
            return
        if self.marcador and self.marcador.poll() is None:
            messagebox.showinfo("Marcador", "O marcador já está aberto.")
            return
        cmd = [str(PY_VENV), "scripts/match_marker.py", str(v), "--retomar",
               "--p1", self.var_p1.get() or "Jogador 1", "--p2", self.var_p2.get() or "Jogador 2"]
        if self.json_de(v).parent != v.parent:
            cmd += ["--out", str(self.json_de(v))]
        if self.tags():
            cmd += ["--tags", *self.tags()]
        self.log(f"Abrindo o marcador para {v.name}...\n")
        self.log_marcador = open(RAIZ / "marcador.log", "w", encoding="utf-8", errors="replace")
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        self.marcador = subprocess.Popen(cmd, cwd=RAIZ, creationflags=SEM_JANELA, env=env,
                                         stdout=self.log_marcador, stderr=subprocess.STDOUT)
        self.bt_marcar.state(["disabled"])

    def _vigiar_marcador(self):
        if self.marcador and self.marcador.poll() is not None:
            self.log_marcador.close()
            try:
                erro = (RAIZ / "marcador.log").read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                erro = ""
            if self.marcador.returncode != 0 and erro:
                self.log("Marcador fechou com erro:\n" + erro[-2000:] + "\n")
            else:
                self.log("Marcador fechado. Pontos atualizados.\n")
            self.marcador = None
            self.bt_marcar.state(["!disabled"])
            self.carregar_match()
        self.after(1000, self._vigiar_marcador)

    # ── aba Gerar vídeo ──────────────────────────────────────────────────────
    def _aba_gerar(self, pai):
        f = ttk.Frame(pai, padding=12)
        self.var_modo = tk.StringVar(value="todos")
        ttk.Radiobutton(f, text="Todos os pontos", value="todos", variable=self.var_modo,
                        command=self.atualizar_previa).grid(row=0, column=0, sticky="w")
        md = ttk.Frame(f)
        md.grid(row=0, column=1, columnspan=2, sticky="w")
        ttk.Radiobutton(md, text="Só destaques (H)", value="destaques", variable=self.var_modo,
                        command=self.atualizar_previa).pack(side="left")
        ttk.Radiobutton(md, text="Só falhas (B)", value="falhas", variable=self.var_modo,
                        command=self.atualizar_previa).pack(side="left", padx=(12, 0))
        jg = ttk.Frame(f)
        jg.grid(row=0, column=3, sticky="w", padx=(16, 0))
        ttk.Label(jg, text="Pontos ganhos por:").pack(side="left")
        self.var_jogador = tk.StringVar(value="Todos")
        self.cb_jogador = ttk.Combobox(jg, textvariable=self.var_jogador, state="readonly", width=14,
                                       values=["Todos"])
        self.cb_jogador.pack(side="left", padx=6)
        self.cb_jogador.bind("<<ComboboxSelected>>", lambda e: self.atualizar_previa())

        self.var_usar_min = tk.BooleanVar(value=False)
        self.var_min = tk.IntVar(value=20)
        ttk.Checkbutton(f, text="Duração mínima do ponto:", variable=self.var_usar_min,
                        command=self.atualizar_previa).grid(row=1, column=0, sticky="w", pady=(8, 0))
        sb = ttk.Spinbox(f, from_=1, to=120, width=5, textvariable=self.var_min, command=self.atualizar_previa)
        sb.grid(row=1, column=1, sticky="w", pady=(8, 0))
        ttk.Label(f, text="segundos  (entra todo ponto que durou pelo menos isso)", foreground="#555").grid(row=1, column=2, columnspan=2, sticky="w", pady=(8, 0))

        self.var_usar_top = tk.BooleanVar(value=False)
        self.var_top = tk.IntVar(value=10)
        ttk.Checkbutton(f, text="Ranking: só os", variable=self.var_usar_top,
                        command=self.atualizar_previa).grid(row=2, column=0, sticky="w", pady=(4, 0))
        sb2 = ttk.Spinbox(f, from_=1, to=500, width=5, textvariable=self.var_top, command=self.atualizar_previa)
        sb2.grid(row=2, column=1, sticky="w", pady=(4, 0))
        ttk.Label(f, text="pontos mais longos  (sempre essa quantidade, mantidos na ordem do jogo)", foreground="#555").grid(row=2, column=2, columnspan=2, sticky="w", pady=(4, 0))

        ttk.Label(f, text="Só pontos com as tags:").grid(row=6, column=0, sticky="nw", pady=(8, 0))
        self.lb_tags_gerar = tk.Listbox(f, height=4, width=30, selectmode="multiple", activestyle="none",
                                        exportselection=False)
        self.lb_tags_gerar.grid(row=6, column=1, columnspan=2, sticky="w", pady=(8, 0))
        self.lb_tags_gerar.bind("<<ListboxSelect>>", lambda e: self.atualizar_previa())
        ttk.Label(f, text="nenhuma selecionada = sem filtro\nvárias = entra o ponto que tiver qualquer uma",
                  foreground="#555", justify="left").grid(row=6, column=3, sticky="nw", pady=(8, 0))
        self.tags_gerar = []

        sq = ttk.Frame(f)
        sq.grid(row=5, column=0, columnspan=4, sticky="w", pady=(8, 0))
        ttk.Label(sq, text="Quem sacou o 1º game (bolinha de saque no placar):").pack(side="left")
        self.var_saque = tk.StringVar(value="Não mostrar")
        self.cb_saque = ttk.Combobox(sq, textvariable=self.var_saque, state="readonly", width=14,
                                     values=["Não mostrar"])
        self.cb_saque.pack(side="left", padx=6)
        self.cb_saque.bind("<<ComboboxSelected>>", lambda e: self.salvar_config())
        ttk.Label(sq, text="   Girar:").pack(side="left")
        self.var_girar = tk.DoubleVar(value=0.0)
        ttk.Spinbox(sq, from_=-15, to=15, increment=0.1, width=6, textvariable=self.var_girar,
                    command=self.salvar_config).pack(side="left", padx=4)
        ttk.Label(sq, text="graus").pack(side="left")
        ttk.Button(sq, text="Ajustar...", command=self.ajustar_giro).pack(side="left", padx=6)
        self.var_faltas = tk.BooleanVar(value=False)
        ttk.Checkbutton(f, text="Incluir os saques anteriores (faltas e lets) antes do ponto", variable=self.var_faltas,
                        command=self.atualizar_previa).grid(row=3, column=0, columnspan=3, sticky="w", pady=(8, 0))

        ttk.Label(f, text="Margem antes / depois (s):").grid(row=4, column=0, sticky="w", pady=(8, 0))
        self.var_pre = tk.DoubleVar(value=1.0)
        self.var_post = tk.DoubleVar(value=2.5)
        mg = ttk.Frame(f)
        mg.grid(row=4, column=1, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Spinbox(mg, from_=0, to=10, increment=0.5, width=5, textvariable=self.var_pre,
                    command=self.atualizar_previa).pack(side="left")
        ttk.Spinbox(mg, from_=0, to=10, increment=0.5, width=5, textvariable=self.var_post,
                    command=self.atualizar_previa).pack(side="left", padx=6)
        ttk.Label(mg, text="     Qualidade:").pack(side="left")
        self.var_qualidade = tk.StringVar(value=QUALIDADES_NOMES[1])
        cq = ttk.Combobox(mg, textvariable=self.var_qualidade, state="readonly", width=34, values=QUALIDADES_NOMES)
        cq.pack(side="left", padx=6)
        cq.bind("<<ComboboxSelected>>", lambda e: self.atualizar_previa())

        for w in (sb, sb2):
            w.bind("<KeyRelease>", lambda e: self.atualizar_previa())

        self.var_previa = tk.StringVar()
        ttk.Label(f, textvariable=self.var_previa, style="Titulo.TLabel", foreground="#0b5394").grid(
            row=7, column=0, columnspan=4, sticky="w", pady=(10, 4))

        lin = ttk.Frame(f)
        lin.grid(row=8, column=0, columnspan=4, sticky="we")
        self.bt_gerar = ttk.Button(lin, text="▶  Gerar vídeo", style="Grande.TButton", command=self.gerar)
        self.bt_gerar.pack(side="left")
        self.bt_abrir = ttk.Button(lin, text="Abrir vídeo gerado", command=self.abrir_gerado, state="disabled")
        self.bt_abrir.pack(side="left", padx=8)
        self.progresso = ttk.Progressbar(f, mode="determinate", length=400)
        self.progresso.grid(row=9, column=0, columnspan=4, sticky="we", pady=(8, 0))
        f.columnconfigure(3, weight=1)
        self.ultimo_gerado = None
        return f

    def atualizar_tags_gerar(self):
        """Lista do filtro: tags do painel + as que existem nos pontos deste jogo, com contagem."""
        if not hasattr(self, "lb_tags_gerar"):
            return
        antes = set(self.tags_escolhidas())
        segs = (self.match or {}).get("segments", [])
        nos_pontos = [t for s in segs for t in s.get("tags", [])]
        self.tags_gerar = self.tags() + sorted(set(nos_pontos) - set(self.tags()))
        self.lb_tags_gerar.delete(0, "end")
        for i, t in enumerate(self.tags_gerar):
            self.lb_tags_gerar.insert("end", f"{t}  ({nos_pontos.count(t)})")
            if t in antes:
                self.lb_tags_gerar.selection_set(i)

    def tags_escolhidas(self):
        if not hasattr(self, "lb_tags_gerar"):
            return []
        return [self.tags_gerar[i] for i in self.lb_tags_gerar.curselection() if i < len(self.tags_gerar)]

    def pontos_filtrados(self):
        if not self.match:
            return []
        segs = list(self.match.get("segments", []))
        if self.var_modo.get() == "falhas":
            segs = [dict(b, winner=b.get("jogador")) for b in self.match.get("bloopers", [])]
        if self.var_modo.get() == "destaques":
            segs = [s for s in segs if s.get("destaque")]
        if self.tags_escolhidas():
            segs = [s for s in segs if set(s.get("tags", [])) & set(self.tags_escolhidas())]
        if self.vencedor_escolhido():
            segs = [s for s in segs if s.get("winner") == self.vencedor_escolhido()]
        try:
            if self.var_usar_min.get():
                segs = [s for s in segs if s["end"] - s["start"] >= float(self.var_min.get())]
            if self.var_usar_top.get():
                segs = sorted(sorted(segs, key=lambda s: s["end"] - s["start"], reverse=True)[:int(self.var_top.get())],
                              key=lambda s: s["start"])
        except (tk.TclError, ValueError):
            pass
        return segs

    def vencedor_escolhido(self):
        j = self.var_jogador.get() if hasattr(self, "var_jogador") else "Todos"
        if j == "Todos":
            return None
        return 1 if j == self.var_p1.get() else 2 if j == self.var_p2.get() else None

    def atualizar_previa(self, *_):
        if not hasattr(self, "var_previa"):
            return
        segs = self.pontos_filtrados()
        if not self.match:
            self.var_previa.set("Marque os pontos antes de gerar o vídeo.")
            return
        try:
            pre, post = float(self.var_pre.get()), float(self.var_post.get())
        except (tk.TclError, ValueError):
            pre, post = 1.0, 2.5
        total = sum(s["end"] - s["start"] + pre + post for s in segs)
        if self.var_faltas.get():
            total += sum(a["end"] - a["start"] + pre + 0.5 for s in segs for a in saques(s))
        mbps = QUALIDADES.get(self.var_qualidade.get(), ("media", 3.3))[1] if hasattr(self, "var_qualidade") else 3.3
        mb = total * (mbps + 0.13) / 8
        self.var_previa.set(f"Vão entrar {len(segs)} {'falhas' if self.var_modo.get() == 'falhas' else 'pontos'}  →  vídeo de aproximadamente {fmt_min(total)}  (~{mb:.0f} MB)"
                            if segs else "Nenhum ponto passa por esse filtro.")

    def nome_saida(self):
        v = self.video_atual()
        partes = []
        if self.vencedor_escolhido():
            partes.append(re.sub(r"\W+", "", self.var_jogador.get()) or f"jogador{self.vencedor_escolhido()}")
        if self.var_modo.get() == "destaques":
            partes.append("melhores")
        if self.var_modo.get() == "falhas":
            partes.append("falhas")
        for t in self.tags_escolhidas():
            partes.append(re.sub(r"\W+", "", t) or "tag")
        if self.var_usar_min.get():
            partes.append(f"min{self.var_min.get()}s")
        if self.var_usar_top.get():
            partes.append(f"top{self.var_top.get()}")
        return v.with_name(f"{v.stem}_{'_'.join(partes) or 'highlights'}.mp4")

    def gerar(self):
        v = self.video_atual()
        if not v or not self.pontos_filtrados():
            messagebox.showwarning("Gerar vídeo", "Nenhum ponto para gerar com esse filtro.")
            return
        saida = self.nome_saida()
        if saida.exists() and not messagebox.askyesno("Gerar vídeo", f"{saida.name} já existe. Substituir?"):
            return
        cmd = [str(PY_VENV), "-u", "scripts/render_highlights.py", str(v), str(self.json_de(v)),
               "--out", str(saida), "--pre", str(self.var_pre.get()), "--post", str(self.var_post.get())]
        if self.var_modo.get() == "destaques":
            cmd.append("--so-destaques")
        if self.var_modo.get() == "falhas":
            cmd.append("--so-falhas")
        if self.tags_escolhidas():
            cmd += ["--tags", *self.tags_escolhidas()]
        if self.vencedor_escolhido():
            cmd += ["--vencedor", str(self.vencedor_escolhido())]
        cmd += ["--qualidade", QUALIDADES.get(self.var_qualidade.get(), ("media", 0))[0]]
        try:
            graus = float(self.var_girar.get())
        except (tk.TclError, ValueError):
            graus = 0.0
        if abs(graus) > 0.01:
            cmd += ["--girar", f"{graus:.2f}"]
        giros = self.ler_config().get(v.name, {}).get("giros", [])
        if giros:
            cmd += ["--giros", ",".join(f"{int(d)}:{float(g):.2f}" for d, g in giros)]
        if self.var_saque.get() == self.var_p1.get():
            cmd += ["--primeiro-saque", "1"]
        elif self.var_saque.get() == self.var_p2.get():
            cmd += ["--primeiro-saque", "2"]
        if self.var_usar_min.get():
            cmd += ["--min-duracao", str(self.var_min.get())]
        if self.var_usar_top.get():
            cmd += ["--top", str(self.var_top.get())]
        if self.var_faltas.get():
            cmd.append("--com-faltas")
        self.ultimo_gerado = saida
        self.progresso.configure(value=0, maximum=max(1, len(self.pontos_filtrados())))
        self.rodar(cmd, RAIZ, f"Gerando {saida.name}...", ao_terminar=self._fim_geracao)

    def _fim_geracao(self, ok):
        if ok and self.ultimo_gerado and self.ultimo_gerado.exists():
            self.bt_abrir.state(["!disabled"])
            self.progresso.configure(value=self.progresso["maximum"])
            self.log(f"Pronto: {self.ultimo_gerado}\n")

    def abrir_gerado(self):
        if self.ultimo_gerado and self.ultimo_gerado.exists():
            os.startfile(self.ultimo_gerado)

    def estatisticas(self):
        v = self.video_atual()
        if not v or not self.match:
            messagebox.showinfo("Estatísticas", "Marque os pontos deste jogo antes.")
            return
        cmd = [str(PY_VENV), "-u", "scripts/estatisticas.py", str(v), str(self.json_de(v))]
        saque = self.ler_config().get(v.name, {}).get("primeiro_saque")
        if saque in (1, 2):
            cmd += ["--primeiro-saque", str(saque)]
        html_saida = v.with_name(v.stem + "_estatisticas.html")
        self.rodar(cmd, RAIZ, f"Gerando estatísticas de {v.name}...",
                   ao_terminar=lambda ok: ok and html_saida.exists() and os.startfile(html_saida))

    # ── configuração por vídeo (giro, 1º saque) ─────────────────────────────
    def ler_config(self):
        try:
            return json.loads(CONFIG.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def salvar_config(self):
        v = self.video_atual()
        if not v:
            return
        cfg = self.ler_config()
        try:
            graus = round(float(self.var_girar.get()), 2)
        except (tk.TclError, ValueError):
            graus = 0.0
        saque = 1 if self.var_saque.get() == self.var_p1.get() else 2 if self.var_saque.get() == self.var_p2.get() else None
        cfg[v.name] = dict(cfg.get(v.name, {}), girar=graus, primeiro_saque=saque)
        CONFIG.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")

    def ajustar_giro(self):
        """Janela de prévia: navega pelos pontos e define o ângulo de cada trecho do jogo."""
        import math
        v = self.video_atual()
        if not v:
            return
        segs = sorted((self.match or {}).get("segments", []), key=lambda s: s["start"])
        if not segs:
            messagebox.showinfo("Girar", "Marque os pontos antes: a prévia navega por eles.")
            return
        cap = cv2.VideoCapture(str(v))
        giros = {int(a): float(b) for a, b in self.ler_config().get(v.name, {}).get("giros", [])}

        jan = tk.Toplevel(self)
        jan.title("Endireitar a câmera")
        jan.transient(self)
        rotulo = ttk.Label(jan)
        rotulo.pack(padx=8, pady=8)
        estado = {"i": 0, "base": None}
        var = tk.DoubleVar(value=0.0)
        texto = tk.StringVar()
        lista = tk.StringVar()

        def angulo_de(idx):
            g = float(self.var_girar.get() or 0.0)
            for desde in sorted(giros):
                if idx >= desde:
                    g = giros[desde]
            return g

        def carregar(i):
            estado["i"] = max(0, min(len(segs) - 1, i))
            sg = segs[estado["i"]]
            cap.set(cv2.CAP_PROP_POS_MSEC, (sg["start"] + 1.0) * 1000)
            ok, q = cap.read()
            if not ok:
                return
            h0, w0 = q.shape[:2]
            esc = min(1100 / w0, 600 / h0)
            estado["base"] = cv2.resize(q, (int(w0 * esc), int(h0 * esc)), interpolation=cv2.INTER_AREA)
            var.set(round(angulo_de(sg["index"]), 1))
            desenhar()

        def desenhar(*_):
            base = estado["base"]
            if base is None:
                return
            h, w = base.shape[:2]
            g = var.get()
            r = math.radians(abs(g))
            zoom = max((w * math.cos(r) + h * math.sin(r)) / w, (w * math.sin(r) + h * math.cos(r)) / h)
            img = cv2.warpAffine(base, cv2.getRotationMatrix2D((w / 2, h / 2), g, zoom), (w, h),
                                 flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
            for y in range(0, h, max(20, h // 12)):
                cv2.line(img, (0, y), (w, y), (0, 255, 255), 1, cv2.LINE_AA)
            for x in range(0, w, max(20, w // 16)):
                cv2.line(img, (x, 0), (x, h), (0, 200, 255), 1, cv2.LINE_AA)
            foto = ImageTk.PhotoImage(Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB)))
            rotulo.configure(image=foto)
            rotulo.image = foto
            sg = segs[estado["i"]]
            texto.set(f"Ponto {sg['index']} de {segs[-1]['index']}  ({fmt_min(sg['start'])})     {g:+.1f} graus")
            if giros:
                lista.set("Ângulos definidos:  " + "   |   ".join(
                    f"do ponto {d} em diante: {giros[d]:+.1f}°" for d in sorted(giros)))
            else:
                lista.set(f"Um ângulo só para o jogo todo: {float(self.var_girar.get() or 0.0):+.1f}°")

        nav = ttk.Frame(jan)
        nav.pack(fill="x", padx=8)
        ttk.Button(nav, text="◀◀ 10", width=7, command=lambda: carregar(estado["i"] - 10)).pack(side="left")
        ttk.Button(nav, text="◀ ponto", width=9, command=lambda: carregar(estado["i"] - 1)).pack(side="left", padx=4)
        ttk.Label(nav, textvariable=texto, font=("Segoe UI", 10, "bold")).pack(side="left", expand=True)
        ttk.Button(nav, text="10 ▶▶", width=7, command=lambda: carregar(estado["i"] + 10)).pack(side="right")
        ttk.Button(nav, text="ponto ▶", width=9, command=lambda: carregar(estado["i"] + 1)).pack(side="right", padx=4)
        ttk.Scale(jan, from_=-15, to=15, orient="horizontal", variable=var, length=1060,
                  command=lambda e: (var.set(round(var.get(), 1)), desenhar())).pack(padx=8, pady=(6, 0))
        ttk.Label(jan, text="Alinhe a rede ou a linha de fundo (no centro da imagem) com as guias amarelas. "
                            "Se a câmera mudou no meio do jogo, ajuste em cada trecho.",
                  foreground="#555").pack(pady=2)
        ttk.Label(jan, textvariable=lista, foreground="#0b5394").pack(pady=2)
        botoes = ttk.Frame(jan)
        botoes.pack(pady=(4, 8))

        def salvar():
            cfg = self.ler_config()
            item = cfg.get(v.name, {})
            item["giros"] = sorted([d, g] for d, g in giros.items())
            cfg[v.name] = item
            CONFIG.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")

        def a_partir_daqui():
            giros[segs[estado["i"]]["index"]] = round(var.get(), 1)
            salvar()
            desenhar()

        def jogo_todo():
            giros.clear()
            self.var_girar.set(round(var.get(), 1))
            self.salvar_config()
            salvar()
            desenhar()

        def tirar_daqui():
            giros.pop(segs[estado["i"]]["index"], None)
            salvar()
            var.set(round(angulo_de(segs[estado["i"]]["index"]), 1))
            desenhar()

        ttk.Button(botoes, text="Usar a partir deste ponto", style="Grande.TButton",
                   command=a_partir_daqui).pack(side="left", padx=4)
        ttk.Button(botoes, text="Usar no jogo todo", command=jogo_todo).pack(side="left", padx=4)
        ttk.Button(botoes, text="Tirar o ângulo deste ponto", command=tirar_daqui).pack(side="left", padx=4)
        ttk.Button(botoes, text="Fechar", command=lambda: (cap.release(), jan.destroy())).pack(side="left", padx=12)
        jan.protocol("WM_DELETE_WINDOW", lambda: (cap.release(), jan.destroy()))
        carregar(0)

    # ── aba IA ───────────────────────────────────────────────────────────────
    def _aba_ia(self, pai):
        f = ttk.Frame(pai, padding=12)
        ttk.Label(f, text="A IA aprende com os pontos que você marcou e depois encontra os pontos sozinha em vídeos novos.",
                  foreground="#555").grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Button(f, text="Treinar com os jogos marcados", style="Grande.TButton",
                   command=self.treinar).grid(row=1, column=0, sticky="w", pady=10)
        ttk.Button(f, text="Detectar pontos neste vídeo", style="Grande.TButton",
                   command=lambda: self.detectar(False)).grid(row=2, column=0, sticky="w")
        ttk.Button(f, text="Detectar e já cortar o vídeo", command=lambda: self.detectar(True)).grid(
            row=2, column=1, sticky="w", padx=8)
        ttk.Label(f, text="O resultado fica numa pasta <vídeo>_pontos, com um .srt para conferir no VLC.",
                  foreground="#555").grid(row=3, column=0, columnspan=3, sticky="w", pady=(8, 0))
        return f

    def python_ia(self):
        return shutil.which("python") or sys.executable

    def treinar(self):
        if not (IA_DIR / "treinar.py").exists():
            messagebox.showerror("IA", f"Não encontrei {IA_DIR / 'treinar.py'}")
            return
        self.rodar([self.python_ia(), "-u", "treinar.py", str(PASTA_VIDEOS)], IA_DIR, "Treinando a IA (pode levar alguns minutos)...")

    def detectar(self, cortar):
        v = self.video_atual()
        if not v:
            return
        if not (IA_DIR / "modelo.joblib").exists():
            messagebox.showwarning("IA", "Treine a IA primeiro.")
            return
        cmd = [self.python_ia(), "-u", "detectar.py", str(v)] + (["--cortar", "--nvenc"] if cortar else [])
        self.rodar(cmd, IA_DIR, f"Detectando pontos em {v.name}...",
                   ao_terminar=lambda ok: ok and os.startfile(v.with_name(v.stem + "_pontos")))

    # ── execução e log ───────────────────────────────────────────────────────
    def _montar_log(self):
        f = ttk.Frame(self, padding=(10, 6, 10, 10))
        f.pack(fill="both", expand=True)
        topo = ttk.Frame(f)
        topo.pack(fill="x")
        ttk.Label(topo, text="Andamento", style="Titulo.TLabel").pack(side="left")
        self.bt_parar = ttk.Button(topo, text="Parar", command=self.parar, state="disabled")
        self.bt_parar.pack(side="right")
        self.txt = ScrolledText(f, height=12, font=("Consolas", 9), wrap="word")
        self.txt.pack(fill="both", expand=True, pady=(4, 0))

    def log(self, texto):
        self.txt.insert("end", texto)
        self.txt.see("end")

    def rodar(self, cmd, cwd, titulo, ao_terminar=None):
        if self.tarefa and self.tarefa.poll() is None:
            messagebox.showinfo("Aguarde", "Já tem uma tarefa rodando. Espere terminar ou clique em Parar.")
            return
        self.log(f"\n=== {titulo}\n")
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        self.tarefa = subprocess.Popen(cmd, cwd=cwd, env=env, creationflags=SEM_JANELA,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.bt_gerar.state(["disabled"])
        self.bt_parar.state(["!disabled"])
        proc = self.tarefa

        def ler():
            for linha in iter(proc.stdout.readline, b""):
                self.fila.put(("linha", linha.decode("utf-8", errors="replace")))
            proc.wait()
            self.fila.put(("fim", (proc.returncode == 0, ao_terminar)))

        threading.Thread(target=ler, daemon=True).start()

    def parar(self):
        if self.tarefa and self.tarefa.poll() is None:
            self.tarefa.terminate()
            self.log("Interrompido.\n")

    def _ler_fila(self):
        try:
            while True:
                tipo, dado = self.fila.get_nowait()
                if tipo == "linha":
                    # mensagens do ffmpeg viram ruído; mostra o resto
                    if not dado.startswith(("[mov,", "[aost", "[out#", "frame=", "[vost")):
                        self.log(dado)
                    m = re.search(r"\[\s*(\d+)/(\d+)\]", dado)
                    if m:
                        self.progresso.configure(maximum=int(m.group(2)), value=int(m.group(1)) - 1)
                else:
                    ok, ao_terminar = dado
                    self.log("Concluído.\n" if ok else "Terminou com erro (veja acima).\n")
                    self.bt_gerar.state(["!disabled"])
                    self.bt_parar.state(["disabled"])
                    if ao_terminar:
                        ao_terminar(ok)
        except queue.Empty:
            pass
        self.after(150, self._ler_fila)


if __name__ == "__main__":
    TRAVA_PAINEL = RAIZ / ".painel.lock"
    if not pegar_trava(TRAVA_PAINEL):
        raiz = tk.Tk()
        raiz.withdraw()
        messagebox.showinfo("Tennis Video IA", "O painel já está aberto (veja na barra de tarefas).")
        sys.exit(0)
    try:
        Painel().mainloop()
    finally:
        soltar_trava(TRAVA_PAINEL)
