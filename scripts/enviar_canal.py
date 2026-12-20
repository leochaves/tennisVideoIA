"""Envia um jogo marcado para o canal: lances -> cenas no Creator, vídeo e marcação -> Google Drive.

Usado pelo botão "Enviar pro canal" do app, que só aparece quando painel_config.json tem:
    "_canal": {"url": "https://xxx.supabase.co", "chave": "<chave pública>",
               "projeto": "<id do projeto no Creator>", "pasta_drive": "G:\\\\Meu Drive\\\\..."}

Pode clicar quantas vezes quiser: <vídeo>_canal.json guarda o que já foi, então só vai a diferença.
 - lance mudado no editor atualiza a cena; o que você editou no Creator e não mexeu aqui fica como está;
 - cena apagada no Creator não volta; lance apagado aqui não apaga a cena (só avisa);
 - vídeo que já está no Drive não sobe de novo. Nada é apagado no PC.
A senha nunca é gravada: fica só a sessão, cifrada pelo Windows (DPAPI) para este usuário.
"""

import argparse
import base64
import concurrent.futures as cf
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SEM_JANELA = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
FOLGA_DISCO = 8 * 10**9          # o Drive guarda uma cópia temporária no disco do sistema enquanto envia
PREFIXO = "Lance marcado no editor"
ESPERA_LINK_S = float(os.environ.get("TVI_ESPERA_LINK", 600))


class Erro(Exception):
    """Problema que a pessoa entende e resolve."""


class PrecisaEntrar(Erro):
    pass


# ── sessão do Creator ─────────────────────────────────────────────────────────
def _arquivo_sessao():
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "TennisVideoIA" / "creator.sessao"


def _dpapi(dados, cifrar):
    if os.name != "nt":
        return dados
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("n", wintypes.DWORD), ("p", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(dados, len(dados))
    entra, sai = Blob(len(dados), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), Blob()
    f = ctypes.windll.crypt32.CryptProtectData if cifrar else ctypes.windll.crypt32.CryptUnprotectData
    if not f(ctypes.byref(entra), None, None, None, None, 0, ctypes.byref(sai)):
        raise OSError("DPAPI falhou")
    try:
        return ctypes.string_at(sai.p, sai.n)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(sai.p, ctypes.c_void_p))


def ler_sessao(url):
    try:
        s = json.loads(_dpapi(base64.b64decode(_arquivo_sessao().read_bytes()), False))
        return s if s.get("url") == url else None
    except (OSError, ValueError):
        return None


def gravar_sessao(s):
    arq = _arquivo_sessao()
    arq.parent.mkdir(parents=True, exist_ok=True)
    parte = arq.with_suffix(".parte")
    parte.write_bytes(base64.b64encode(_dpapi(json.dumps(s).encode("utf-8"), True)))
    parte.replace(arq)


def sair():
    _arquivo_sessao().unlink(missing_ok=True)


def _http(metodo, url, cab, corpo=None, espera=60):
    if corpo is not None and not isinstance(corpo, bytes):
        corpo = json.dumps(corpo).encode("utf-8")
        cab = {"Content-Type": "application/json", **cab}
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=corpo, headers=cab, method=metodo), timeout=espera) as r:
            txt = r.read()
            return r.status, json.loads(txt) if txt else None
    except urllib.error.HTTPError as e:
        txt = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(txt)
        except ValueError:
            return e.code, {"message": txt[:200]}
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise Erro("Sem conexão com o Creator. Confira a internet e tente de novo.") from e


def entrar(url, chave, email, senha):
    """Login com e-mail e senha; guarda só a sessão. -> e-mail."""
    st, j = _http("POST", url + "/auth/v1/token?grant_type=password", {"apikey": chave}, {"email": email.strip(), "password": senha})
    if st == 400:
        raise Erro("E-mail ou senha não conferem.")
    if st != 200:
        raise Erro(f"O Creator não deixou entrar agora (erro {st}). Tente daqui a pouco.")
    gravar_sessao(_sessao_de(url, j))
    return j["user"].get("email") or email


def _sessao_de(url, j):
    return {"url": url, "tok": j["access_token"], "ref": j["refresh_token"], "uid": j["user"]["id"],
            "email": j["user"].get("email", ""), "ate": time.time() + j.get("expires_in", 3600) - 300}


class Creator:
    def __init__(self, url, chave):
        self.url, self.chave, self.trava = url, chave, threading.Lock()
        self.s = ler_sessao(url)
        if not self.s:
            raise PrecisaEntrar("Entre no Creator primeiro.")
        self.uid = self.s["uid"]

    def cab(self, **k):
        with self.trava:
            if time.time() > self.s["ate"]:
                st, j = _http("POST", self.url + "/auth/v1/token?grant_type=refresh_token", {"apikey": self.chave}, {"refresh_token": self.s["ref"]})
                if st in (400, 401, 403):
                    sair()
                    raise PrecisaEntrar("Seu login do Creator venceu. Clique no botão de novo para entrar.")
                if st != 200:
                    raise Erro(f"O Creator não respondeu (erro {st}).")
                self.s = _sessao_de(self.url, j)
                gravar_sessao(self.s)
            return {"apikey": self.chave, "Authorization": "Bearer " + self.s["tok"], **k}

    def rest(self, metodo, caminho, corpo=None, **params):
        q = "?" + urllib.parse.urlencode(params) if params else ""
        st, j = _http(metodo, f"{self.url}/rest/v1/{caminho}{q}", self.cab(Prefer="return=representation"), corpo)
        if st >= 300:
            raise Erro(f"O Creator recusou ({st}): {(j or {}).get('message', '')}"[:200])
        return j

    def enviar_imagem(self, arq, tipo):
        cam = f"{self.uid}/{Path(arq).name}"
        st, j = _http("POST", f"{self.url}/storage/v1/object/thumbnails/{cam}",
                      self.cab(**{"Content-Type": tipo, "x-upsert": "true", "cache-control": "3600"}), Path(arq).read_bytes(), 120)
        if st >= 300:
            raise Erro(f"foto recusada ({st})")
        return cam


# ── lances do editor x cenas do Creator ───────────────────────────────────────
def descricao(tags):
    return PREFIXO + (": " + ", ".join(tags) if tags else "")


def lances_do_match(match):
    nomes = match.get("players") or {}
    out = []
    for b in match.get("bloopers") or []:
        ini, fim = round(float(b["start"]), 1), round(float(b["end"]), 1)
        if fim <= ini:
            continue
        out.append({"ini": ini, "fim": fim, "tags": [t.strip() for t in b.get("tags") or [] if t.strip()],
                    "quem": nomes.get(f"p{b['jogador']}") if b.get("jogador") in (1, 2) else None})
    return out


def _semelhanca(a, b):
    inter = min(a["fim"], b["fim"]) - max(a["ini"], b["ini"])
    return inter / (max(a["fim"], b["fim"]) - min(a["ini"], b["ini"])) if inter > 0 else 0.0


def casar(lances, referencias):
    """{índice do lance: id da cena}, do par mais parecido para o menos; cada um entra uma vez."""
    pares = sorted(((_semelhanca(l, r), i, rid) for i, l in enumerate(lances) for rid, r in referencias.items()), key=lambda p: -p[0])
    par, usados = {}, set()
    for s, i, rid in pares:
        if s < 0.3:
            break
        if i not in par and rid not in usados:
            par[i] = rid
            usados.add(rid)
    return par


def minusculas(tags):
    return {t.lower() for t in tags}


def diferenca(lance, antes, cena):
    """O que mudar na cena. antes: o que foi enviado da última vez (None = cena sem registro de envio)."""
    campos, tags = {}, None
    base = antes or {"ini": float(cena["start_seconds"] or 0), "fim": float(cena["end_seconds"] or 0)}
    if abs(lance["ini"] - base["ini"]) > 0.05 or abs(lance["fim"] - base["fim"]) > 0.05:
        campos.update(start_seconds=lance["ini"], end_seconds=lance["fim"])
    atuais = {t["tags"]["name"] for t in cena.get("take_tags") or [] if t.get("tags")}
    novas = minusculas(lance["tags"])
    velhas = minusculas(antes["tags"]) if antes else novas & atuais
    if novas != velhas:
        tags = sorted((atuais - (velhas - novas)) | novas)
        if (cena.get("description") or "").startswith(PREFIXO):
            campos["description"] = descricao(lance["tags"])
    if antes and lance["quem"] != antes.get("quem"):
        campos["people"] = lance["quem"]
    return campos, tags


# ── foto e prévia em movimento ────────────────────────────────────────────────
def _ff(*a):
    r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *a], capture_output=True, text=True, errors="replace", creationflags=SEM_JANELA)
    if r.returncode:
        raise Erro((r.stderr.strip().splitlines() or ["ffmpeg falhou"])[-1][:160])


def fotos(video, cena_id, ini, fim, pasta):
    def esc(n):
        return f"scale='if(gt(iw,ih),{n},-2)':'if(gt(iw,ih),-2,{n})'"
    jpg, webp = Path(pasta) / f"{cena_id}.jpg", Path(pasta) / f"{cena_id}-previa.webp"
    dur = min(6.0, fim - ini)
    _ff("-ss", f"{ini + dur / 2:.2f}", "-i", str(video), "-frames:v", "1", "-vf", esc(560), "-q:v", "4", str(jpg))
    for q, fps, n in ((55, 12, 400), (40, 10, 360), (30, 8, 300)):   # o Creator aceita até 2 MB
        _ff("-ss", f"{ini:.2f}", "-t", f"{dur:.2f}", "-i", str(video), "-an", "-vf", f"fps={fps}," + esc(n),
            "-c:v", "libwebp_anim", "-quality", str(q), "-compression_level", "4", "-loop", "0", str(webp))
        if webp.stat().st_size < 1_300_000:
            break
    return jpg, webp


# ── Google Drive (pasta do Drive para computador) ─────────────────────────────
def id_no_drive(arq):
    """Id do arquivo na nuvem, que o Drive para computador expõe ao lado do arquivo; None enquanto não terminou de subir."""
    try:
        if os.name == "nt":
            with open(f"{arq}:user.drive.id", encoding="utf-8", errors="replace") as f:
                i = f.read().strip("\0 \r\n")
        else:
            i = os.getxattr(str(arq), "user.drive.id").decode()
    except OSError:
        return None
    return i if re.fullmatch(r"[A-Za-z0-9_-]{20,}", i) and not i.startswith("local") else None


def copiar_video(video, destino, andamento):
    tam, feito = video.stat().st_size, 0
    with open(video, "rb") as a, open(destino, "wb") as b:
        while bloco := a.read(8 << 20):
            b.write(bloco)
            feito += len(bloco)
            andamento(feito / tam)
    for _ in range(15):   # o Drive demora a mostrar o tamanho certo
        if destino.stat().st_size == tam:
            return
        time.sleep(2)
    raise Erro("A cópia do vídeo para o Drive não terminou. Clique de novo.")


# ── o envio ───────────────────────────────────────────────────────────────────
def diz(etapa, n, texto):
    print(f"[{n}/3] {texto}", flush=True)
    print(f"@@etapa {etapa}", flush=True)


def enviar(video, js, cfg):
    video, js = Path(video), Path(js)
    nome = video.stem
    registro = js.with_name(nome + "_canal.json")
    pasta_drive = Path(cfg["pasta_drive"])
    if not pasta_drive.is_dir():
        raise Erro("Não achei a pasta do Google Drive. Abra o Google Drive no PC e tente de novo.")
    match = json.loads(js.read_text(encoding="utf-8"))
    lances = lances_do_match(match)
    try:
        reg = json.loads(registro.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        reg = {}
    reg.setdefault("cenas", {})

    def salvar_reg():
        parte = registro.with_suffix(".parte")
        parte.write_text(json.dumps(reg, indent=2, ensure_ascii=False), encoding="utf-8")
        parte.replace(registro)

    cr = Creator(cfg["url"], cfg["chave"])
    proj = cfg["projeto"]
    if not cr.rest("GET", "projects", select="id", id=f"eq.{proj}"):
        raise Erro("Essa conta do Creator não tem o projeto do canal. Entre com a conta certa.")

    # 1. lances -> cenas
    diz("Mandando os lances pro Creator", 1, f"cenas ({len(lances)} lances)")
    todas = cr.rest("GET", "takes", select="id,source,start_seconds,end_seconds,description,media_url,thumbnail_path,preview_path,take_tags(tags(name))",
                    project_id=f"eq.{proj}", file_name=f"eq.{nome}", order="id", limit=1000)
    vivas = {c["id"]: c for c in todas if c["source"] == "editor_tenis"}
    refs = {i: {"ini": float(c["start_seconds"] or 0), "fim": float(c["end_seconds"] or 0)} for i, c in vivas.items()}
    refs.update(reg["cenas"])
    par = casar(lances, refs)
    novas = mudadas = apagadas = 0
    fila = []   # (id, ini, fim) que precisam de foto
    for i, l in enumerate(lances):
        cid = par.get(i)
        if cid and cid not in vivas:
            apagadas += 1
            continue
        if cid:
            campos, tags = diferenca(l, reg["cenas"].get(cid), vivas[cid])
            if campos:
                cr.rest("PATCH", "takes", campos, id=f"eq.{cid}")
            if tags is not None:
                cr.rest("POST", "rpc/set_take_tags", {"p_take_id": cid, "p_tags": tags})
            mudadas += bool(campos or tags is not None)
            refoto = "start_seconds" in campos
        else:
            cid = cr.rest("POST", "takes", {
                "project_id": proj, "file_name": nome, "kind": "jogo", "source": "editor_tenis", "start_seconds": l["ini"], "end_seconds": l["fim"],
                "people": l["quem"], "description": descricao(l["tags"]), "reusable": True, "reviewed": True})[0]["id"]
            cr.rest("POST", "rpc/set_take_tags", {"p_take_id": cid, "p_tags": sorted(minusculas(l["tags"]) | {"jogo"})})
            novas += 1
            refoto = True
        reg["cenas"][cid] = l
        salvar_reg()
        c = vivas.get(cid) or {}
        if refoto or not c.get("thumbnail_path") or not c.get("preview_path"):
            fila.append((cid, l["ini"], l["fim"]))
    sobrando = len(set(vivas) - set(par.values()))

    sem_foto = []
    if fila:
        print("@@etapa Tirando as fotos das cenas", flush=True)
        with tempfile.TemporaryDirectory() as tmp, cf.ThreadPoolExecutor(3) as ex:
            def uma(cid, ini, fim):
                jpg, webp = fotos(video, cid, ini, fim, tmp)
                cr.rest("PATCH", "takes", {"thumbnail_path": cr.enviar_imagem(jpg, "image/jpeg"),
                                           "preview_path": cr.enviar_imagem(webp, "image/webp")}, id=f"eq.{cid}")
            tarefas = [ex.submit(uma, *f) for f in fila]
            for k, t in enumerate(cf.as_completed(tarefas), 1):
                try:
                    t.result()
                except PrecisaEntrar:
                    raise
                except Erro as e:
                    sem_foto.append(str(e))
                print(f"@@ {k / len(fila):.3f}", flush=True)
        if sem_foto:
            print(f"{len(sem_foto)} foto(s) não saíram: {sem_foto[0]}", flush=True)

    # 2. marcação e vídeo -> Drive
    diz("Copiando o vídeo pro Drive", 2, "vídeo")
    destino = pasta_drive / video.name
    copia = pasta_drive / js.name
    dados = js.read_bytes()
    if not copia.exists() or copia.read_bytes() != dados:
        copia.write_bytes(dados)
    link = next((c["media_url"] for c in todas if c["media_url"]), None) or reg.get("link")
    tam = video.stat().st_size
    if link:
        print("O vídeo já estava no Drive.", flush=True)
    elif destino.exists() and destino.stat().st_size == tam:
        print("O vídeo já estava na pasta do Drive.", flush=True)
    else:
        if destino.exists() and not reg.get("copiando"):
            raise Erro(f"Já existe outro {video.name} na pasta do Drive, com tamanho diferente. Não mexi nele.")
        livre = shutil.disk_usage(os.environ.get("SystemDrive", "") + os.sep).free
        if livre < tam + FOLGA_DISCO:
            raise Erro(f"Falta espaço no disco do sistema: preciso de {(tam + FOLGA_DISCO) / 1e9:.0f} GB livres e tem {livre / 1e9:.0f}. As cenas já foram.")
        reg["copiando"] = True
        salvar_reg()
        ultimo = [0.0]

        def andamento(f):
            if f - ultimo[0] >= 0.005 or f >= 1:
                ultimo[0] = f
                print(f"@@ {f:.3f}", flush=True)
        copiar_video(video, destino, andamento)
    if reg.pop("copiando", None):
        salvar_reg()

    # 3. link do Drive nas cenas
    diz("Esperando o Drive terminar de subir", 3, "link")
    limite = time.time() + ESPERA_LINK_S
    while not link:
        i = id_no_drive(destino)
        if i:
            link = f"https://drive.google.com/file/d/{i}/view"
        elif time.time() > limite:
            break
        else:
            time.sleep(min(5, ESPERA_LINK_S / 4 + 0.1))
    if link:
        reg["link"] = link
        cr.rest("PATCH", "takes", {"media_url": link}, project_id=f"eq.{proj}", file_name=f"eq.{nome}", media_url="is.null")
    reg["enviado_em"] = time.strftime("%Y-%m-%d %H:%M")
    salvar_reg()

    def qtd(n, um, varios):
        return f"{n} {um if n == 1 else varios}"
    r = [qtd(novas, "cena nova", "cenas novas")] if novas else []
    r += [qtd(mudadas, "atualizada", "atualizadas")] if mudadas else []
    txt = ", ".join(r) or ("Nada novo: já estava tudo lá" if lances else "Nenhum lance marcado; guardei o vídeo e a marcação")
    avisos = []
    if not link:
        avisos.append("O vídeo ainda está subindo: clique de novo mais tarde para ligar o link")
    if sem_foto:
        avisos.append(f"{qtd(len(sem_foto), 'foto não saiu', 'fotos não saíram')}; clique de novo")
    if apagadas:
        avisos.append(f"{qtd(apagadas, 'lance', 'lances')} você já tinha apagado no Creator; não recriei")
    if sobrando:
        avisos.append(f"{qtd(sobrando, 'cena não tem', 'cenas não têm')} mais lance aqui; se quiser, apague no Creator")
    print("@@resumo " + ". ".join([txt] + avisos) + ".", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("video")
    ap.add_argument("match")
    ap.add_argument("config", help="painel_config.json")
    a = ap.parse_args()
    cfg = json.loads(Path(a.config).read_text(encoding="utf-8")).get("_canal") or {}
    try:
        if not all(cfg.get(k) for k in ("url", "chave", "projeto", "pasta_drive")):
            raise Erro("Falta configurar o canal.")
        enviar(a.video, a.match, cfg)
    except Erro as e:
        print(f"ERRO: {e}", flush=True)
        return 1
    except OSError as e:
        print(f"ERRO: {e.strerror or e} {e.filename or ''}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
