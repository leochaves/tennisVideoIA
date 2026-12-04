"""Gera um relatório HTML com as estatísticas da partida a partir do <video>_match.json.

Uso:
  python scripts/estatisticas.py videos/jogo.mp4 videos/jogo_match.json [--primeiro-saque 1|2] [--abrir]

Sem --primeiro-saque (quem sacou o 1º game), as estatísticas de saque ficam de fora.
"""

import argparse
import html
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from placar_tv import sacador  # noqa: E402


def saques(sg):
    if sg.get('saques_anteriores'):
        return sg['saques_anteriores']
    if sg.get('falta_1o_saque'):
        return [dict(sg['falta_1o_saque'], tipo='falta')]
    return []


def fmt_t(seg):
    seg = int(round(seg))
    h, r = divmod(seg, 3600)
    m, s = divmod(r, 60)
    return f'{h}:{m:02d}:{s:02d}' if h else f'{m}:{s:02d}'


def pct(a, b):
    return f'{100 * a / b:.0f}%' if b else '—'


def calcular(data, primeiro):
    segs = sorted(data.get('segments', []), key=lambda s: s['start'])
    bloopers = data.get('bloopers', [])
    e = {k: [0, 0] for k in (
        'pontos', 'pontos_saque_jogados', 'pontos_saque_ganhos', 'primeiro_jogados', 'primeiro_ganhos',
        'segundo_jogados', 'segundo_ganhos', 'faltas_1', 'duplas', 'bp_enfrentados', 'bp_salvos',
        'bp_tidos', 'bp_convertidos', 'games_saque', 'games_saque_ganhos', 'destaques', 'falhas',
        'pontos_devolucao_ganhos', 'pontos_devolucao_jogados')}
    lets = sum(1 for s in segs for a in saques(s) if a['tipo'] == 'let')
    correcoes = sum(1 for s in segs[1:] if s.get('ajuste_placar'))   # no 1º ponto é o placar de quando começou a filmar
    momento = [0]
    seq_atual, seq_quem, maior_seq = 0, None, [0, 0]
    game = []
    games_deuce = 0

    for s in segs:
        v = s['winner'] - 1
        e['pontos'][v] += 1
        if s.get('destaque'):
            e['destaques'][v] += 1
        momento.append(momento[-1] + (1 if v == 0 else -1))
        seq_atual = seq_atual + 1 if seq_quem == v else 1
        seq_quem = v
        maior_seq[v] = max(maior_seq[v], seq_atual)

        sb = s.get('score_before', {})
        sv = sacador(sb, primeiro)
        if sv is not None:
            r = 1 - sv
            faltas = sum(1 for a in saques(s) if a['tipo'] == 'falta')
            e['pontos_saque_jogados'][sv] += 1
            e['pontos_devolucao_jogados'][r] += 1
            if v == sv:
                e['pontos_saque_ganhos'][sv] += 1
            else:
                e['pontos_devolucao_ganhos'][r] += 1
            if s.get('dupla_falta'):
                e['duplas'][sv] += 1
                e['faltas_1'][sv] += 1
                e['segundo_jogados'][sv] += 1
            elif faltas >= 1:
                e['faltas_1'][sv] += 1
                e['segundo_jogados'][sv] += 1
                e['segundo_ganhos'][sv] += v == sv
            else:
                e['primeiro_jogados'][sv] += 1
                e['primeiro_ganhos'][sv] += v == sv
            pr = sb.get('pt_raw', [0, 0])
            if not sb.get('in_tiebreak') and pr[r] >= 3 and pr[r] - pr[sv] >= 1:   # break point
                e['bp_enfrentados'][sv] += 1
                e['bp_tidos'][r] += 1
                if v == sv:
                    e['bp_salvos'][sv] += 1
                else:
                    e['bp_convertidos'][r] += 1

        game.append(s)
        sa = s.get('score_after', {})
        fim_game = sa.get('games') != sb.get('games') or len(sa.get('sets', [])) != len(sb.get('sets', []))
        if fim_game:
            if any(g.get('score_before', {}).get('pt_raw') == [3, 3] for g in game):
                games_deuce += 1
            sv0 = sacador(game[0].get('score_before', {}), primeiro)
            if sv0 is not None and not game[0].get('score_before', {}).get('in_tiebreak'):
                e['games_saque'][sv0] += 1
                e['games_saque_ganhos'][sv0] += game[-1]['winner'] - 1 == sv0
            game = []

    for b in bloopers:
        if b.get('jogador') in (1, 2):
            e['falhas'][b['jogador'] - 1] += 1

    dur = [s['end'] - s['start'] for s in segs]
    mais_longo = max(segs, key=lambda s: s['end'] - s['start']) if segs else None
    final = segs[-1].get('score_after', {}) if segs else {}
    return {
        'e': e, 'segs': segs, 'momento': momento, 'maior_seq': maior_seq, 'lets': lets,
        'correcoes': correcoes, 'games_deuce': games_deuce, 'dur': dur, 'mais_longo': mais_longo,
        'final': final, 'falhas_sem_jogador': sum(1 for b in bloopers if b.get('jogador') not in (1, 2)),
        'tempo_jogo': sum(dur), 'duracao_partida': (segs[-1]['end'] - (data.get('game_start') or segs[0]['start'])) if segs else 0,
    }


def svg_momento(momento, p1, p2, segs=None):
    """Linha da diferença de pontos, com os games marcados e mini explicações."""
    if len(momento) < 2:
        return ''
    segs = segs or []
    w, h, pad, topo, base = 900, 340, 36, 40, 46
    lim = max(3, max(abs(x) for x in momento))
    n = len(momento) - 1
    meio = topo + (h - topo - base) / 2
    alt = (h - topo - base) / 2 - 10
    x = lambda i: pad + (w - 2 * pad) * i / n  # noqa: E731
    y = lambda val: meio - alt * val / lim  # noqa: E731
    esc = html.escape
    nomes, cores = [p1, p2], ['var(--p1)', 'var(--p2)']
    partes = []

    # games: linha fina no fim de cada game, placar de games em cima; set: linha mais forte
    for i, sg in enumerate(segs, 1):
        sb, sa = sg.get('score_before', {}), sg.get('score_after', {})
        fim_set = len(sa.get('sets', [])) != len(sb.get('sets', []))
        if not fim_set and sa.get('games') == sb.get('games'):
            continue
        g = sa['sets'][-1] if fim_set else sa.get('games', [0, 0])
        xi = x(i)
        tracejado = '' if fim_set else ' stroke-dasharray="2 3"'
        partes.append(f'<line x1="{xi:.1f}" y1="{topo - 6}" x2="{xi:.1f}" y2="{h - base + 10}" stroke="var(--linha)" '
                      f'stroke-width="{2 if fim_set else 1}"{tracejado}/>')
        rot = f'set {g[0]}-{g[1]}' if fim_set else f'{g[0]}-{g[1]}'
        partes.append(f'<text x="{xi:.1f}" y="{topo - 10}" class="game{" set" if fim_set else ""}" text-anchor="middle">{rot}</text>')

    pts = ' '.join(f'{x(i):.1f},{y(val):.1f}' for i, val in enumerate(momento))
    area_cima = f'{x(0):.1f},{meio} ' + ' '.join(f'{x(i):.1f},{min(y(v), meio):.1f}' for i, v in enumerate(momento)) + f' {x(n):.1f},{meio}'
    area_baixo = f'{x(0):.1f},{meio} ' + ' '.join(f'{x(i):.1f},{max(y(v), meio):.1f}' for i, v in enumerate(momento)) + f' {x(n):.1f},{meio}'

    def nota(i, val, texto, cor, em_cima):
        xi, yi = x(i), y(val)
        anc = 'start' if xi < w * 0.6 else 'end'
        dx = 6 if anc == 'start' else -6
        ty = yi - 10 if em_cima else yi + 18
        return (f'<circle cx="{xi:.1f}" cy="{yi:.1f}" r="4" fill="{cor}"/>'
                f'<text x="{xi + dx:.1f}" y="{ty:.1f}" class="nota" fill="{cor}" text-anchor="{anc}">{esc(texto)}</text>')

    notas = []
    # maior sequência de cada um: trecho grosso na cor do jogador
    for j in (0, 1):
        melhor, ini_m, atual, ini_a = 0, 0, 0, 0
        for i, sg in enumerate(segs):
            if sg['winner'] - 1 == j:
                if atual == 0:
                    ini_a = i
                atual += 1
                if atual > melhor:
                    melhor, ini_m = atual, ini_a
            else:
                atual = 0
        if melhor >= 3:
            trecho = ' '.join(f'{x(i):.1f},{y(momento[i]):.1f}' for i in range(ini_m, ini_m + melhor + 1))
            notas.append(f'<polyline points="{trecho}" fill="none" stroke="{cores[j]}" stroke-width="5" stroke-linecap="round" opacity=".55"/>')
            k = ini_m + melhor // 2
            xi, yi = x(k), y(momento[k])
            # ao lado de fora da linha: quem sobe, à direita (embaixo); quem desce, à esquerda (em cima)
            anc = 'start' if j == 0 else 'end'
            notas.append(f'<text x="{xi + (12 if j == 0 else -12):.1f}" y="{yi + (14 if j == 0 else -4):.1f}" class="nota" '
                         f'fill="{cores[j]}" text-anchor="{anc}">{melhor} pontos seguidos de {esc(nomes[j])}</text>')
    # maior vantagem de cada um
    i_max = max(range(len(momento)), key=lambda i: momento[i])
    i_min = min(range(len(momento)), key=lambda i: momento[i])
    if momento[i_max] >= 2:
        notas.append(nota(i_max, momento[i_max], f'maior vantagem de {nomes[0]}: +{momento[i_max]}', cores[0], True))
    if momento[i_min] <= -2:
        notas.append(nota(i_min, momento[i_min], f'maior vantagem de {nomes[1]}: +{-momento[i_min]}', cores[1], False))

    fim_v = momento[-1]
    final = (f'no fim, {nomes[0]} com {fim_v} ponto{"s" if fim_v > 1 else ""} a mais' if fim_v > 0 else
             f'no fim, {nomes[1]} com {-fim_v} ponto{"s" if fim_v < -1 else ""} a mais' if fim_v < 0 else 'no fim, empatados em pontos')

    return f'''<p class="explica">Cada ponto de <b style="color:var(--p1)">{esc(p1)}</b> sobe a linha um degrau, cada ponto de
<b style="color:var(--p2)">{esc(p2)}</b> desce um. Acima do meio, {esc(p1)} tinha ganhado mais pontos até ali; abaixo, {esc(p2)}.
As linhas pontilhadas são os fins de game, com o placar de games em cima.</p>
<svg viewBox="0 0 {w} {h}" class="grafico" role="img" aria-label="Momento da partida">
  {"".join(partes)}
  <polygon points="{area_cima}" fill="var(--p1)" opacity=".16"/>
  <polygon points="{area_baixo}" fill="var(--p2)" opacity=".16"/>
  <line x1="{pad}" y1="{meio}" x2="{w - pad}" y2="{meio}" stroke="var(--fraco)" stroke-width="1" opacity=".6"/>
  <text x="{pad - 4}" y="{meio + 4}" class="rot" text-anchor="end">=</text>
  <polyline points="{pts}" fill="none" stroke="var(--texto)" stroke-width="2" stroke-linejoin="round"/>
  {"".join(notas)}
  <text x="{pad}" y="{h - 8}" class="rot">ponto 1</text>
  <text x="{w / 2}" y="{h - 8}" class="rot fim" text-anchor="middle">{esc(final)}</text>
  <text x="{w - pad}" y="{h - 8}" class="rot" text-anchor="end">ponto {n}</text>
</svg>'''


def gerar_html(data, r, p1, p2, primeiro, video):
    e = r['e']

    def linha(nome, a, b, fmt=str, maior_melhor=True, barra=True):
        va, vb = (a if isinstance(a, (int, float)) else 0), (b if isinstance(b, (int, float)) else 0)
        tot = va + vb
        la = fmt(a) if not isinstance(a, str) else a
        lb = fmt(b) if not isinstance(b, str) else b
        ga = 'ganha' if tot and ((va > vb) == maior_melhor) and va != vb else ''
        gb = 'ganha' if tot and ((vb > va) == maior_melhor) and va != vb else ''
        b_html = (f'<div class="barra"><span class="b1" style="width:{50 * va / tot if tot else 0:.1f}%"></span>'
                  f'<span class="b2" style="width:{50 * vb / tot if tot else 0:.1f}%"></span></div>') if barra else ''
        return f'<tr><td class="v {ga}">{la}</td><td class="n">{nome}{b_html}</td><td class="v {gb}">{lb}</td></tr>'

    def razao(gan, jog, i):
        return f'{gan[i]}/{jog[i]} ({pct(gan[i], jog[i])})'

    fin = r['final']
    sets = fin.get('sets', [])
    placar = '  '.join(f'{a}-{b}' for a, b in sets)
    if fin.get('games') and fin['games'] != [0, 0]:
        placar += ('  ' if placar else '') + f"{fin['games'][0]}-{fin['games'][1]} (em andamento)"
    tot = sum(e['pontos'])

    linhas = [
        '<tr class="secao"><td colspan="3">Pontos</td></tr>',
        linha('Pontos ganhos', e['pontos'][0], e['pontos'][1]),
        linha('% dos pontos', 100 * e['pontos'][0] / tot if tot else 0, 100 * e['pontos'][1] / tot if tot else 0,
              fmt=lambda x: f'{x:.0f}%'),
        linha('Maior sequência de pontos seguidos', r['maior_seq'][0], r['maior_seq'][1]),
    ]
    if primeiro in (1, 2):
        linhas += [
            '<tr class="secao"><td colspan="3">Saque</td></tr>',
            linha('Faltas no 1º saque', e['faltas_1'][0], e['faltas_1'][1], maior_melhor=False),
            linha('Duplas faltas', e['duplas'][0], e['duplas'][1], maior_melhor=False),
            linha('1º saque em jogo', razao(e['primeiro_jogados'], e['pontos_saque_jogados'], 0),
                  razao(e['primeiro_jogados'], e['pontos_saque_jogados'], 1), barra=False),
            linha('Pontos ganhos com o 1º saque', razao(e['primeiro_ganhos'], e['primeiro_jogados'], 0),
                  razao(e['primeiro_ganhos'], e['primeiro_jogados'], 1), barra=False),
            linha('Pontos ganhos com o 2º saque', razao(e['segundo_ganhos'], e['segundo_jogados'], 0),
                  razao(e['segundo_ganhos'], e['segundo_jogados'], 1), barra=False),
            linha('Pontos ganhos no saque', razao(e['pontos_saque_ganhos'], e['pontos_saque_jogados'], 0),
                  razao(e['pontos_saque_ganhos'], e['pontos_saque_jogados'], 1), barra=False),
            linha('Pontos ganhos na devolução', razao(e['pontos_devolucao_ganhos'], e['pontos_devolucao_jogados'], 0),
                  razao(e['pontos_devolucao_ganhos'], e['pontos_devolucao_jogados'], 1), barra=False),
            linha('Games de saque confirmados', razao(e['games_saque_ganhos'], e['games_saque'], 0),
                  razao(e['games_saque_ganhos'], e['games_saque'], 1), barra=False),
            '<tr class="secao"><td colspan="3">Break points</td></tr>',
            linha('Break points convertidos', razao(e['bp_convertidos'], e['bp_tidos'], 0),
                  razao(e['bp_convertidos'], e['bp_tidos'], 1), barra=False),
            linha('Break points salvos', razao(e['bp_salvos'], e['bp_enfrentados'], 0),
                  razao(e['bp_salvos'], e['bp_enfrentados'], 1), barra=False),
        ]
    linhas += [
        '<tr class="secao"><td colspan="3">Outros</td></tr>',
        linha('Destaques (lances legais)', e['destaques'][0], e['destaques'][1]),
        linha('Falhas (lances ruins)', e['falhas'][0], e['falhas'][1], maior_melhor=False),
    ]

    dur = r['dur']
    ml = r['mais_longo']
    curtos = sum(1 for d in dur if d < 8)
    longos = sum(1 for d in dur if d >= 20)
    cartoes = [
        ('Pontos jogados', str(tot)),
        ('Tempo de bola em jogo', f"{fmt_t(r['tempo_jogo'])} de {fmt_t(r['duracao_partida'])}"),
        ('Duração média do ponto', f'{sum(dur) / len(dur):.1f} s' if dur else '—'),
        ('Ponto mais longo', f"{ml['end'] - ml['start']:.0f} s (ponto {ml['index']}, {fmt_t(ml['start'])})" if ml else '—'),
        ('Pontos curtos (< 8 s)', f'{curtos} ({pct(curtos, len(dur))})'),
        ('Rallies longos (≥ 20 s)', f'{longos} ({pct(longos, len(dur))})'),
        ('Games com deuce', str(r['games_deuce'])),
        ('Lets', str(r['lets'])),
    ]
    if r['correcoes']:
        cartoes.append(('Correções de placar (tecla C)', str(r['correcoes'])))

    aviso = '' if primeiro in (1, 2) else (
        '<p class="aviso">As estatísticas de saque e break point aparecem quando você informa quem saca no começo do vídeo '
        '(app → Marcar pontos → "Começo do vídeo").</p>')

    return f'''<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Estatísticas da partida</title>
<style>
:root {{ --fundo:#f5f6f8; --cartao:#fff; --texto:#1b2230; --fraco:#6b7385; --linha:#dfe3ea; --p1:#2563eb; --p2:#16a34a; --destaque:#0f766e; }}
@media (prefers-color-scheme: dark) {{ :root {{ --fundo:#0f141c; --cartao:#171e29; --texto:#e8ecf3; --fraco:#97a0b3; --linha:#2a3342; --p1:#60a5fa; --p2:#4ade80; --destaque:#2dd4bf; }} }}
* {{ box-sizing:border-box }}
body {{ margin:0; font-family:"Segoe UI",system-ui,sans-serif; background:var(--fundo); color:var(--texto); }}
main {{ max-width:980px; margin:0 auto; padding:24px 16px 48px; }}
h1 {{ font-size:1.5rem; margin:0 0 4px }}
.sub {{ color:var(--fraco); margin:0 0 20px }}
.placar {{ display:flex; gap:24px; align-items:center; background:var(--cartao); border:1px solid var(--linha); border-radius:12px; padding:16px 20px; margin-bottom:16px; flex-wrap:wrap }}
.placar .j {{ font-weight:700; font-size:1.2rem }} .j1 {{ color:var(--p1) }} .j2 {{ color:var(--p2) }}
.placar .r {{ font-size:1.6rem; font-weight:800; letter-spacing:.04em }}
.cartoes {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(210px,1fr)); gap:10px; margin-bottom:16px }}
.cartao {{ background:var(--cartao); border:1px solid var(--linha); border-radius:10px; padding:12px 14px }}
.cartao .t {{ color:var(--fraco); font-size:.8rem }} .cartao .val {{ font-size:1.05rem; font-weight:700; margin-top:4px }}
.bloco {{ background:var(--cartao); border:1px solid var(--linha); border-radius:12px; padding:14px 16px; margin-bottom:16px; overflow-x:auto }}
h2 {{ font-size:1rem; margin:0 0 10px }}
table {{ width:100%; border-collapse:collapse }}
th {{ font-size:.95rem; padding:6px 8px }} th.j1 {{ text-align:right }} th.j2 {{ text-align:left }}
td {{ padding:7px 8px; border-top:1px solid var(--linha); vertical-align:middle }}
td.v {{ width:22%; font-variant-numeric:tabular-nums; white-space:nowrap }} td.v:first-child {{ text-align:right }}
td.n {{ text-align:center; color:var(--fraco); font-size:.9rem }}
td.ganha {{ font-weight:800; color:var(--destaque) }}
tr.secao td {{ border-top:none; padding-top:16px; font-weight:700; color:var(--texto); font-size:.85rem; text-transform:uppercase; letter-spacing:.06em }}
.barra {{ display:flex; justify-content:center; height:5px; margin-top:5px }}
.barra span {{ display:block; height:100% }} .b1 {{ background:var(--p1); border-radius:3px 0 0 3px }} .b2 {{ background:var(--p2); border-radius:0 3px 3px 0 }}
.grafico {{ width:100%; height:auto; display:block }} .rot {{ font-size:12px; fill:var(--fraco) }}
  .grafico .fim {{ font-size:13px; font-weight:700; fill:var(--texto) }}
.grafico .game {{ font-size:10px; fill:var(--fraco) }} .grafico .game.set {{ font-weight:700; fill:var(--texto) }}
.grafico .nota {{ font-size:12px; font-weight:700; paint-order:stroke; stroke:var(--cartao); stroke-width:4px; stroke-linejoin:round }}
.explica {{ color:var(--fraco); font-size:.85rem; margin:-4px 0 8px; line-height:1.45 }}
.aviso {{ background:var(--cartao); border:1px dashed var(--linha); border-radius:10px; padding:10px 14px; color:var(--fraco) }}
</style></head>
<body><main>
<h1>Estatísticas da partida</h1>
<p class="sub">{html.escape(Path(video).name)} · gerado a partir das marcações</p>
<div class="placar"><span class="j j1">{html.escape(p1)}</span><span class="r">{html.escape(placar or "—")}</span><span class="j j2">{html.escape(p2)}</span></div>
{aviso}
<div class="cartoes">{"".join(f'<div class="cartao"><div class="t">{t}</div><div class="val">{html.escape(v)}</div></div>' for t, v in cartoes)}</div>
<div class="bloco"><h2>Momento da partida</h2>{svg_momento(r["momento"], p1, p2, r["segs"])}</div>
<div class="bloco"><table>
<tr><th class="j1" style="color:var(--p1)">{html.escape(p1)}</th><th></th><th class="j2" style="color:var(--p2)">{html.escape(p2)}</th></tr>
{"".join(linhas)}
</table></div>
</main></body></html>'''


def gerar_png(html, png):
    """Foto da página (para mandar no WhatsApp), pelo Edge que já vem no Windows. Retorna True se deu."""
    import shutil
    import subprocess
    import tempfile
    edge = next((c for c in (shutil.which('msedge'),
                             r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
                             r'C:\Program Files\Microsoft\Edge\Application\msedge.exe') if c and os.path.exists(c)), None)
    if not edge:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        bruto = os.path.join(tmp, 'pagina.png')
        subprocess.run([edge, '--headless=new', '--disable-gpu', '--hide-scrollbars', '--force-device-scale-factor=2',
                        f'--user-data-dir={tmp}', '--window-size=720,3200', f'--screenshot={bruto}',
                        Path(html).resolve().as_uri()], capture_output=True, timeout=60,
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if not os.path.exists(bruto):
            return None
        import cv2
        import numpy as np
        img = cv2.imread(bruto)
        fundo = img[-1].astype(int)   # corta o fundo vazio que sobra embaixo
        linhas = np.where(np.abs(img.astype(int) - fundo).max(axis=(1, 2)) > 6)[0]
        if len(linhas):
            img = img[:min(img.shape[0], linhas[-1] + 48)]
        ok, buf = cv2.imencode('.png', img)
        if not ok:
            return None
        destino, n = Path(png), 1
        while True:   # se a imagem anterior estiver aberta em outro programa, salva com outro nome
            try:
                destino.write_bytes(buf.tobytes())
                return destino
            except OSError:
                n += 1
                if n > 20:
                    return None
                destino = Path(png).with_name(f'{Path(png).stem} ({n}).png')


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    ap = argparse.ArgumentParser(description='Estatísticas da partida em HTML')
    ap.add_argument('video')
    ap.add_argument('match_json')
    ap.add_argument('--primeiro-saque', type=int, choices=[1, 2], default=None)
    ap.add_argument('--out', default=None)
    ap.add_argument('--abrir', action='store_true')
    a = ap.parse_args()

    data = json.loads(Path(a.match_json).read_text(encoding='utf-8'))
    p1 = data.get('players', {}).get('p1', 'Jogador 1')
    p2 = data.get('players', {}).get('p2', 'Jogador 2')
    primeiro = a.primeiro_saque or data.get('primeiro_saque')
    r = calcular(data, primeiro)
    saida = Path(a.out or os.path.splitext(a.video)[0] + '_estatisticas.html')
    saida.write_text(gerar_html(data, r, p1, p2, primeiro, a.video), encoding='utf-8')
    e = r['e']
    print(f'{p1} {e["pontos"][0]} x {e["pontos"][1]} {p2} pontos | {len(r["segs"])} pontos marcados')
    print(f'Relatório: {saida}')
    png = gerar_png(saida, saida.with_suffix('.png'))
    if png:
        print(f'Imagem para compartilhar: {png}')
        print(f'@@saida {png}')
    if a.abrir:
        os.startfile(png or saida)


if __name__ == '__main__':
    main()
