#!/usr/bin/env python3
"""
match_marker.py — Anotação completa de partida de tênis com placar automático.

Fluxo de uso:
  1. [G]     Marque quando o JOGO COMEÇA (antes disso é aquecimento)
  2. [S]     Marque o INÍCIO do ponto  (1ª vez)
  3. [S]     Marque o FIM do ponto    (2ª vez) → escolha quem ganhou: [1] P1  [2] P2
  4. O placar tênis (15-30-40-Deuce-Adv) é calculado automaticamente.
  5. [Q]     Salva e sai.

Saída: JSON com todos os pontos + placar completo para gerar highlights.

Controles:
  G          — marca INÍCIO DO JOGO (fim do aquecimento)
  Space      — play / pause
  S          — INÍCIO / FIM do ponto (toggle)
  Mouse      — clicar/arrastar na barra de tempo = ir para aquele momento;
               clicar no video = play / pause
  N / P      — pula para o proximo / anterior lance marcado (falta conta como lance)
  Editar um ponto ja marcado (cursor dentro dele, ou perto):
    [ / ]    — move o INICIO / FIM do ponto para a posicao atual
    1 / 2    — troca o vencedor
    X X      — apaga o ponto (aperte X duas vezes)
    F / L    — falta / let esquecido: dentro do ponto, F (ou L) no fim do saque e depois
               [ no saque seguinte; antes do ponto, F (ou L) no inicio e de novo no fim;
               sobre um saque ja marcado: a outra tecla troca falta<->let, a mesma 2x remove
  O placar de todos os pontos e recalculado a cada mudanca; da para
  inserir um ponto esquecido no meio com S.
  E          — volta para onde parou de marcar
  C          — corrigir placar: o jogo seguiu de um placar diferente do calculado
               (ex.: era 40-15 e voces jogaram 40-40). Vale para o proximo ponto, ou
               para o ponto sob o cursor na revisao. Fica sinalizado com ????
  B          — FALHA (lance ruim): B no inicio e B no fim; pode ser so um trecho do ponto.
               Depois pergunta de quem foi (1 / 2 / 0). Dentro de uma falha: B B apaga
  H          — marca o ponto como DESTAQUE (lance legal); funciona durante o ponto,
               no dialogo do vencedor ou logo depois (vale para o ultimo ponto)
  T          — TAGS do ponto (as tags sao criadas no painel e chegam por --tags): abre um
               menu para marcar varias; vale para o ponto em andamento, o ponto sob o
               cursor na revisao ou o ultimo ponto
  F          — falta no saque: guarda o saque e espera o proximo (S);
               a 2a falta do ponto = dupla falta (fecha o ponto)
  L          — let: guarda o saque e espera a repeticao (S); pode repetir quantas vezes for
  Z          — cancela inicio, desfaz a falta ou desfaz a ultima mudanca (ponto ou edicao)
  A / D      — volta / avanca 5 segundos (as setas tambem)
  ,  /  .    — ±1 frame
  -  /  +    — velocidade mais lenta / mais rápida
  Q          — salva e sai (cada ponto ja e salvo automaticamente)
  Esc        — cancela o inicio de ponto marcado (nao fecha mais)

Uso:
  python scripts/match_marker.py videos/sample3.mp4
  python scripts/match_marker.py videos/sample3.mp4 --p1 "Joao" --p2 "Pedro"
  python scripts/match_marker.py videos/sample3.mp4 --out videos/sample3_match.json
"""

import argparse
import copy
import json
import os
import subprocess
import sys
import tempfile
import threading
import time

import cv2
import numpy as np

# ── constantes ────────────────────────────────────────────────────────────────
FONT   = cv2.FONT_HERSHEY_SIMPLEX
SEEK_S = 5.0
SPEEDS = [0.25, 0.5, 1.0, 2.0, 4.0]

C_WHITE  = (255, 255, 255)
C_P1     = (255, 165,  50)   # laranja P1
C_P2     = (80,  220,  80)   # verde P2
C_SCORE  = (50,  220, 255)   # ciano/amarelo para placar
C_ACTIVE = (0,   255,  80)   # verde claro ponto ativo
C_DONE   = (80,  200, 255)   # azul segmentos concluídos
C_GRAY   = (140, 140, 140)
C_YELLOW = (0,   220, 255)   # marcador início do jogo
C_ROI    = (0,   200,  80)
C_TAG    = (230, 160, 255)   # rosa-lilas das tags

PANEL_H = 80   # altura do painel de placar (top)


# ── placar tênis ──────────────────────────────────────────────────────────────
REGRAS_PADRAO = {
    'games_set': 6,
    'tb_em': 6,
    'tb_pts': 7,
    'super_tb': False,
    'super_tb_pts': 10,
}


def normalizar_regras(regras=None):
    r = dict(REGRAS_PADRAO)
    if isinstance(regras, dict):
        if 'games_set' in regras:
            r['games_set'] = max(1, min(12, int(regras['games_set'])))
        if 'tb_em' in regras:
            r['tb_em'] = max(1, min(12, int(regras['tb_em'])))
        else:
            r['tb_em'] = r['games_set']
        if 'tb_pts' in regras:
            r['tb_pts'] = max(3, min(30, int(regras['tb_pts'])))
        if 'super_tb' in regras:
            r['super_tb'] = bool(regras['super_tb'])
        if 'super_tb_pts' in regras:
            r['super_tb_pts'] = max(5, min(30, int(regras['super_tb_pts'])))
    return r


class TennisScore:
    NAMES = ['0', '15', '30', '40']

    def __init__(self, regras=None):
        self.regras         = normalizar_regras(regras)
        self.completed_sets = []   # lista de [p1_games, p2_games] (ou [p1_pts, p2_pts] no super TB)
        self.games          = [0, 0]
        self.pt_raw         = [0, 0]   # contagem bruta de pontos no game
        self.in_tiebreak    = False
        self.in_super_tb    = False

    def _game_won(self, w):
        lo = 1 - w
        if self.in_super_tb:
            alvo = self.regras['super_tb_pts']
            return self.pt_raw[w] >= alvo and (self.pt_raw[w] - self.pt_raw[lo]) >= 2
        if self.in_tiebreak:
            alvo = self.regras['tb_pts']
            return self.pt_raw[w] >= alvo and (self.pt_raw[w] - self.pt_raw[lo]) >= 2
        return self.pt_raw[w] >= 4 and (self.pt_raw[w] - self.pt_raw[lo]) >= 2

    def _checar_super_tb(self):
        if self.regras.get('super_tb') and len(self.completed_sets) == 2:
            s1 = sum(1 for s in self.completed_sets if s[0] > s[1])
            s2 = sum(1 for s in self.completed_sets if s[1] > s[0])
            if s1 == 1 and s2 == 1:
                self.in_tiebreak = True
                self.in_super_tb = True

    def point_str(self):
        if self.in_super_tb:
            return f'STB {self.pt_raw[0]} - {self.pt_raw[1]}'
        if self.in_tiebreak:
            return f'TB  {self.pt_raw[0]} - {self.pt_raw[1]}'
        p1, p2 = self.pt_raw
        if p1 >= 3 and p2 >= 3:
            if p1 == p2:
                return 'Deuce'
            return 'Adv P1' if p1 > p2 else 'Adv P2'
        return f'{self.NAMES[min(p1, 3)]} - {self.NAMES[min(p2, 3)]}'

    def add_point(self, winner):
        """Registra um ponto. Retorna (game_won: bool, set_won: bool)."""
        loser = 1 - winner
        self.pt_raw[winner] += 1

        if not self._game_won(winner):
            return False, False

        if self.in_super_tb:
            self.completed_sets.append(list(self.pt_raw))
            self.games       = [0, 0]
            self.pt_raw      = [0, 0]
            self.in_tiebreak = False
            self.in_super_tb = False
            return True, True

        was_tb = self.in_tiebreak
        # game ganho
        self.games[winner] += 1
        self.pt_raw       = [0, 0]
        self.in_tiebreak  = False

        gw, go = self.games[winner], self.games[loser]
        games_set = self.regras['games_set']
        tb_em     = self.regras['tb_em']
        set_won = was_tb or (gw >= games_set and (gw - go) >= 2)
        if set_won:
            self.completed_sets.append(list(self.games))
            self.games = [0, 0]
            self._checar_super_tb()
            return True, True

        if self.games[0] == tb_em and self.games[1] == tb_em:
            self.in_tiebreak = True

        return True, False

    def snapshot(self):
        return {
            'set_num':     len(self.completed_sets) + 1,
            'sets':        [list(s) for s in self.completed_sets],
            'games':       list(self.games),
            'pt_raw':      list(self.pt_raw),
            'point_str':   self.point_str(),
            'game_str':    f'{self.games[0]} - {self.games[1]}',
            'sets_str':    '  '.join(f'{s[0]}/{s[1]}' for s in self.completed_sets),
            'in_tiebreak': self.in_tiebreak,
            'in_super_tb': self.in_super_tb,
        }

    def restore(self, snap):
        self.completed_sets = [list(s) for s in snap['sets']]
        self.games          = list(snap['games'])
        self.pt_raw         = list(snap.get('pt_raw', [0, 0]))
        self.in_super_tb    = bool(snap.get('in_super_tb', False))
        self.in_tiebreak    = bool(snap.get('in_tiebreak', False)) or self.in_super_tb


# ── helpers de desenho ────────────────────────────────────────────────────────
def parse_polygon(poly_str):
    nums = [int(x) for x in poly_str.split(',')]
    return np.array(list(zip(nums[::2], nums[1::2])), np.int32)


def fmt_time(t):
    m = int(t) // 60
    s = t - m * 60
    return f'{m:02d}:{s:05.2f}'


def put(img, text, pos, scale, color, thick=1):
    cv2.putText(img, text, pos, FONT, scale, color, thick, cv2.LINE_AA)


def sem_acento(texto):
    """O cv2.putText nao desenha acentos: 'comemoração' -> 'comemoracao'."""
    import unicodedata
    return unicodedata.normalize('NFKD', texto).encode('ascii', 'ignore').decode('ascii')


def draw_score_panel(frame, score: TennisScore, p1_name: str, p2_name: str):
    """Placar compacto estilo TV — canto superior esquerdo."""
    snap   = score.snapshot()
    n_prev = len(snap['sets'])

    ROW = 26   # altura de cada linha
    PAD = 7    # padding interno
    NW  = 100  # largura coluna nome
    SW  = 22   # largura coluna de set anterior
    GW  = 28   # largura coluna games atual
    PW  = 50   # largura coluna pontos

    box_w = PAD + NW + SW * n_prev + 2 + GW + 2 + PW + PAD
    box_h = PAD + ROW * 2 + PAD
    x0, y0 = 10, 10

    cv2.rectangle(frame, (x0, y0), (x0 + box_w, y0 + box_h), (15, 15, 15), -1)
    cv2.rectangle(frame, (x0, y0), (x0 + box_w, y0 + box_h), (70, 70, 70), 1)

    d1 = x0 + PAD + NW + SW * n_prev + 1   # divisor games | pontos
    d2 = d1 + GW + 2
    cv2.line(frame, (d1, y0 + 3), (d1, y0 + box_h - 3), (60, 60, 60), 1)
    cv2.line(frame, (d2, y0 + 3), (d2, y0 + box_h - 3), (60, 60, 60), 1)

    pt_str = snap['point_str']
    parts  = pt_str.split(' - ')

    for r in range(2):
        col  = C_P1 if r == 0 else C_P2
        ty   = y0 + PAD + r * ROW + ROW - 6
        name = (p1_name if r == 0 else p2_name)[:9].upper()
        prev = [s[r] for s in snap['sets']]
        g    = snap['games'][r]

        put(frame, name, (x0 + PAD, ty), 0.48, col, 2)
        for i, sg in enumerate(prev):
            put(frame, str(sg), (x0 + PAD + NW + i * SW, ty), 0.46, C_GRAY, 1)
        put(frame, str(g), (d1 + 5, ty), 0.56, C_WHITE, 2)
        if len(parts) == 2:
            put(frame, parts[r], (d2 + 5, ty), 0.50, C_SCORE, 1)

    if len(parts) != 2:   # Deuce / Adv — texto único entre as duas linhas
        ty_m = y0 + PAD + ROW + ROW // 2 - 2
        put(frame, pt_str, (d2 + 5, ty_m), 0.40, C_SCORE, 1)


ZOOM_S = 240.0   # janela da barra de zoom (segundos)
C_LET  = (220,  90, 220)   # let na barra (magenta)
FOLGA_FIM = 0.5  # parado no fim do ultimo ponto (ou logo antes) ainda conta como 'marcando'


def desenhar_barra(frame, state, bx0, bx1, y, bh, t_ini, t_fim, marcas_s=None):
    """Barra de tempo de t_ini a t_fim: pontos marcados, falta, ponto aberto, cursor."""
    span = max(t_fim - t_ini, 1e-6)

    def x_de(t):
        return bx0 + int((bx1 - bx0) * (min(max(t, t_ini), t_fim) - t_ini) / span)

    def visivel(a, b):
        return b >= t_ini and a <= t_fim

    cv2.rectangle(frame, (bx0, y), (bx1, y + bh), (55, 55, 55), -1)
    if marcas_s:
        t = (int(t_ini // marcas_s) + 1) * marcas_s
        while t < t_fim:
            cv2.line(frame, (x_de(t), y), (x_de(t), y + 3), (120, 120, 120), 1)
            t += marcas_s
    for seg in state['segments']:
        if not visivel(seg['start'], seg['end']):
            continue
        x0, x1 = x_de(seg['start']), x_de(seg['end'])
        cv2.rectangle(frame, (x0, y), (max(x1, x0 + 2), y + bh), C_P1 if seg['winner'] == 1 else C_P2, -1)
        for a in saques_ant(seg):
            if visivel(a['start'], a['end']):
                cv2.rectangle(frame, (x_de(a['start']), y), (max(x_de(a['end']), x_de(a['start']) + 2), y + bh),
                              C_YELLOW if a['tipo'] == 'falta' else C_LET, -1)
        if seg.get('ajuste_placar'):
            cv2.rectangle(frame, (x0, y - 8), (x0 + 3, y + bh + 2), C_DUVIDA, -1)
        if seg.get('destaque'):
            cv2.rectangle(frame, (x0, y - 5), (max(x1, x0 + 2), y - 2), (255, 255, 255), -1)
        if marcas_s and x1 - x0 > 18:
            put(frame, str(seg['index']), (x0 + 3, y + bh - 3), 0.38, (0, 0, 0), 1)
    if state.get('saque_inicio') is not None and t_ini <= state['saque_inicio'][0] <= t_fim:
        xi = x_de(state['saque_inicio'][0])
        cv2.line(frame, (xi, y - 4), (xi, y + bh + 2), C_YELLOW if state['saque_inicio'][1] == 'falta' else C_LET, 3)
    for a in state['anteriores']:
        if visivel(a['start'], a['end']):
            cv2.rectangle(frame, (x_de(a['start']), y), (x_de(a['end']) + 2, y + bh),
                          C_YELLOW if a['tipo'] == 'falta' else C_LET, -1)
    if state['mark_start'] is not None and visivel(state['mark_start'], state['pos_s']):
        cv2.rectangle(frame, (x_de(state['mark_start']), y), (x_de(state['pos_s']) + 2, y + bh), C_ACTIVE, -1)
    for bl in state.get('bloopers', []):
        if visivel(bl['start'], bl['end']):
            cv2.rectangle(frame, (x_de(bl['start']), y - 11), (max(x_de(bl['end']), x_de(bl['start']) + 2), y - 7), (60, 60, 230), -1)
    if state.get('blooper_inicio') is not None and visivel(state['blooper_inicio'], state['pos_s']):
        cv2.rectangle(frame, (x_de(state['blooper_inicio']), y - 11), (x_de(state['pos_s']) + 2, y - 7), (60, 60, 230), -1)
    if state['game_start'] is not None and t_ini <= state['game_start'] <= t_fim:
        xg = x_de(state['game_start'])
        cv2.line(frame, (xg, y - 3), (xg, y + bh + 2), C_YELLOW, 2)
    if state['segments'] and t_ini <= state['segments'][-1]['end'] <= t_fim:
        xf = x_de(state['segments'][-1]['end'])
        cv2.line(frame, (xf, y - 4), (xf, y + bh + 2), (255, 255, 0), 2)   # onde parou de marcar
    if t_ini <= state['pos_s'] <= t_fim:
        xc = x_de(state['pos_s'])
        cv2.rectangle(frame, (xc - 1, y - 3), (xc + 1, y + bh + 2), (255, 255, 255), -1)
        if marcas_s:
            tri = np.array([[xc - 6, y - 10], [xc + 6, y - 10], [xc, y - 3]], np.int32)
            cv2.fillPoly(frame, [tri], (255, 255, 255))


def saques_ant(sg):
    """Saques antes do rally (faltas e lets). Aceita o formato antigo falta_1o_saque."""
    if sg.get('saques_anteriores'):
        return sg['saques_anteriores']
    if sg.get('falta_1o_saque'):
        return [dict(sg['falta_1o_saque'], tipo='falta')]
    return []


def migrar(sg):
    """Converte falta_1o_saque (formato antigo) para saques_anteriores."""
    if 'falta_1o_saque' in sg:
        sg['saques_anteriores'] = [dict(sg.pop('falta_1o_saque'), tipo='falta')]
    return sg.setdefault('saques_anteriores', [])


def limpar_vazio(sg):
    if not sg.get('saques_anteriores'):
        sg.pop('saques_anteriores', None)


def n_faltas(lista):
    return sum(1 for a in lista if a['tipo'] == 'falta')


def inicio_ponto(sg):
    return min([a['start'] for a in saques_ant(sg)] + [sg['start']])


def ajustar_borda(state, score, t, campo, duracao):
    """[ / ]: move o inicio ('start') ou o fim ('end') do ponto ou de um saque anterior
    (falta / let) para o instante t. Retorna (ok, mensagem)."""
    t = round(t, 3)
    sg = ponto_no_cursor(state, folga=0.0)
    if sg is None and campo == 'start':   # inicio: o proximo ponto depois do cursor
        sg = next((x for x in state['segments'] if inicio_ponto(x) > t), None)
    if sg is None and campo == 'end':     # fim: o ultimo ponto antes do cursor
        sg = next((x for x in reversed(state['segments']) if x['end'] < t), None)
    if sg is None:
        return False, 'Nenhum ponto para ajustar aqui'
    ants = migrar(sg)
    if t < sg['start'] and ants:
        if campo == 'start':
            alvo = next((a for a in ants if t <= a['end']), sg)
        else:
            alvo = next((a for a in reversed(ants) if a['start'] < t), sg)
    else:
        alvo = sg
    antigo = alvo[campo]
    alvo[campo] = t
    pecas = sorted(ants + [sg], key=lambda x: x['start'])
    ordem = sorted(state['segments'], key=lambda x: x['start'])
    i = next(k for k, x in enumerate(ordem) if x is sg)
    ini_min = ordem[i - 1]['end'] if i > 0 else 0.0
    fim_max = inicio_ponto(ordem[i + 1]) if i + 1 < len(ordem) else duracao
    ok = all(pc['start'] < pc['end'] for pc in pecas) and \
        all(pecas[k]['end'] <= pecas[k + 1]['start'] for k in range(len(pecas) - 1)) and \
        pecas[0]['start'] >= ini_min and sg['end'] <= fim_max and pecas[-1] is sg
    if not ok:
        alvo[campo] = antigo
        limpar_vazio(sg)
        return False, 'Posicao invalida (fora de ordem ou encostando em outro ponto)'
    limpar_vazio(sg)
    recalcular(state, score)
    oque = alvo.get('tipo', 'ponto') if alvo is not sg else 'ponto'
    artigo = 'da' if oque == 'falta' else 'do'
    return True, f'Ponto {sg["index"]}: {"inicio" if campo == "start" else "fim"} {artigo} {oque} em {fmt_time(t)}'


def placar_no_momento(state, score: TennisScore) -> TennisScore:
    """Placar no instante do video, a partir dos pontos ja marcados."""
    segs = state['segments']
    t    = state['pos_s']
    if not segs or t >= segs[-1]['end'] - FOLGA_FIM or state['mark_start'] is not None:
        return score   # na frente da marcacao: placar atual
    snap = next(sg['score_before'] for sg in segs if t <= sg['end'])
    ts = TennisScore()
    ts.restore(snap)
    return ts


PONTOS_NOMES = ['0', '15', '30', '40', 'AD']
C_DUVIDA = (0, 140, 255)   # laranja: placar corrigido


def editor_de_placar(base, alvo, regras=None):
    """Estado do editor (tecla C) a partir de um snapshot do placar."""
    r = normalizar_regras(regras)
    pr = list(base.get('pt_raw', [0, 0]))
    games = list(base.get('games', [0, 0]))
    if base.get('in_super_tb'):
        tb_modo = 'super'
        pts = pr
    elif base.get('in_tiebreak'):
        tb_modo = 'tb'
        pts = pr
    elif pr[0] >= 3 and pr[1] >= 3:
        tb_modo = None
        pts = [4, 3] if pr[0] > pr[1] else [3, 4] if pr[1] > pr[0] else [3, 3]
    else:
        tb_modo = None
        pts = [min(pr[0], 3), min(pr[1], 3)]
    return {'alvo': alvo, 'base': base, 'games': games, 'pts': pts, 'sel': 2, 'tb_modo': tb_modo, 'regras': r}


def _tb_do_editor(ed):
    r = ed.get('regras') or REGRAS_PADRAO
    if ed.get('tb_modo') in ('tb', 'super'):
        return ed['tb_modo']
    tb_em = r.get('tb_em', 6)
    return 'tb' if ed['games'] == [tb_em, tb_em] else None


def alternar_tb_editor(ed):
    """Alterna entre game normal, tiebreak e super tiebreak no editor de placar."""
    atual = _tb_do_editor(ed)
    prox = {'tb': 'super', 'super': None}.get(atual, 'tb')
    ed['tb_modo'] = prox
    if prox is None:
        ed['pts'] = [min(ed['pts'][0], 3), min(ed['pts'][1], 3)]


def snapshot_do_editor(ed):
    games = ed['games']
    modo = _tb_do_editor(ed)
    tb = modo is not None
    pts = list(ed['pts'])
    if not tb:
        if 4 in pts:
            pts = [4, 3] if pts[0] == 4 else [3, 4]
    ts = TennisScore(ed.get('regras'))
    ts.completed_sets = [list(x) for x in ed['base'].get('sets', [])]
    ts.games = list(games)
    ts.pt_raw = pts
    ts.in_tiebreak = tb
    ts.in_super_tb = modo == 'super'
    return ts.snapshot()


def texto_do_editor(ed, i):
    tb = _tb_do_editor(ed) is not None
    if i < 2:
        return str(ed['games'][i])
    v = ed['pts'][i - 2]
    return str(v) if tb else PONTOS_NOMES[min(v, 4)]


def mudar_editor(ed, delta):
    i = ed['sel']
    r = ed.get('regras') or REGRAS_PADRAO
    if i < 2:
        max_g = max(9, r.get('games_set', 6) + 1)
        ed['games'][i] = max(0, min(max_g, ed['games'][i] + delta))
    else:
        tb = _tb_do_editor(ed) is not None
        limite = 30 if tb else 4
        ed['pts'][i - 2] = max(0, min(limite, ed['pts'][i - 2] + delta))
        if not tb and ed['pts'][i - 2] == 4:      # AD so com o outro em 40
            ed['pts'][3 - i] = 3


def draw_editor_placar(frame, ed, p1_name, p2_name):
    h, w = frame.shape[:2]
    bw, bh = 720, 270
    x0, y0 = (w - bw) // 2, (h - bh) // 2
    cv2.rectangle(frame, (x0, y0), (x0 + bw, y0 + bh), (25, 25, 25), -1)
    cv2.rectangle(frame, (x0, y0), (x0 + bw, y0 + bh), C_DUVIDA, 2)
    alvo = ed['alvo']
    titulo = 'CORRIGIR PLACAR ' + ('antes do proximo ponto' if alvo == 'proximo' else f'antes do ponto {alvo["index"]}')
    put(frame, titulo, (x0 + 16, y0 + 34), 0.65, C_DUVIDA, 2)
    put(frame, 'Coloque o placar que voces jogaram (o que acharam que estava):', (x0 + 16, y0 + 62), 0.45, C_GRAY, 1)
    put(frame, 'GAMES', (x0 + 250, y0 + 95), 0.45, C_GRAY, 1)
    put(frame, 'PONTOS', (x0 + 390, y0 + 95), 0.45, C_GRAY, 1)
    for r, nome in enumerate([p1_name, p2_name]):
        y = y0 + 130 + r * 42
        put(frame, nome.upper()[:14], (x0 + 30, y), 0.65, (255, 255, 255), 2)
        for c, x in enumerate([x0 + 262, x0 + 402]):
            i = r if c == 0 else 2 + r
            sel = ed['sel'] == i
            cv2.rectangle(frame, (x - 14, y - 28), (x + 64, y + 10), C_DUVIDA if sel else (70, 70, 70), -1 if sel else 1)
            put(frame, texto_do_editor(ed, i), (x, y), 0.75, (0, 0, 0) if sel else (255, 255, 255), 2)
    put(frame, '<- -> campo    cima/baixo (ou - +) muda    Enter confirma    Esc cancela',
        (x0 + 16, y0 + bh - 36), 0.45, (200, 200, 200), 1)
    if alvo != 'proximo' and alvo.get('ajuste_placar'):
        put(frame, 'X remove a correcao e volta ao placar calculado', (x0 + 16, y0 + bh - 14), 0.45, C_DUVIDA, 1)


def recalcular(state, score: TennisScore):
    """Reordena, renumera e recalcula o placar de todos os pontos a partir do 0-0."""
    segs = sorted(state['segments'], key=lambda x: x['start'])
    ts = TennisScore(score.regras)
    for i, sg in enumerate(segs, 1):
        sg['index']        = i
        sg['duration']     = round(sg['end'] - sg['start'], 3)
        if sg.get('ajuste_placar'):
            calc = ts.snapshot()
            sg['placar_calculado'] = f"{calc['point_str']} (games {calc['game_str']})"
            ts.restore(sg['ajuste_placar'])
        else:
            sg.pop('placar_calculado', None)
        sg['score_before'] = ts.snapshot()
        ts.add_point(sg['winner'] - 1)
        sg['score_after']  = ts.snapshot()
    state['segments'] = segs
    score.restore(state['ajuste_pendente'] if state.get('ajuste_pendente') else ts.snapshot())


def ponto_no_cursor(state, folga=1.0):
    """Ponto marcado que contem a posicao atual (incluindo o trecho da falta)."""
    t = state['pos_s']
    return next((sg for sg in state['segments']
                 if inicio_ponto(sg) - folga <= t <= sg['end'] + folga), None)


def lances(state):
    """Eventos navegaveis (N/P): (inicio, fim, descricao), em ordem de tempo."""
    ev = []
    def descrever(nome, ants):
        out, nf = [], 0
        for a in ants:
            out.append((a['start'], a['end'], f'{nome} - {"2o" if nf else "1o"} saque: {a["tipo"]}'))
            nf += a['tipo'] == 'falta'
        return out, nf

    for sg in state['segments']:
        nome = f'Ponto {sg["index"]}'
        ants = saques_ant(sg)
        out, nf = descrever(nome, ants)
        ev += out
        ev.append((sg['start'], sg['end'], nome + (f' - {"2o" if nf else "1o"} saque' if ants else '')
                   + (' (dupla falta)' if sg.get('dupla_falta') else '')))
    ev += descrever('Ponto em andamento', state['anteriores'])[0]
    for i, bl in enumerate(sorted(state.get('bloopers', []), key=lambda x: x['start']), 1):
        ev.append((bl['start'], bl['end'], f'Falha {i}'))
    return sorted(ev)


def revisando(state) -> bool:
    segs = state['segments']
    return bool(segs) and state['mark_start'] is None and not state['anteriores'] and state['pos_s'] < segs[-1]['end'] - FOLGA_FIM


def draw_hud(frame, state, score: TennisScore, p1_name, p2_name):
    h, w = frame.shape[:2]
    dur  = state['duration']

    # 1) placar no topo (do momento do video)
    draw_score_panel(frame, placar_no_momento(state, score), p1_name, p2_name)
    if revisando(state):
        aviso = 'REVISANDO  -  [ ] inicio/fim  F falta  L let  C placar  1/2 vencedor  X X apaga  H destaque  T tags  -  E volta'
        (tw, th), _ = cv2.getTextSize(aviso, FONT, 0.65, 2)
        cv2.rectangle(frame, (w // 2 - tw // 2 - 10, 12), (w // 2 + tw // 2 + 10, 22 + th), (0, 90, 160), -1)
        put(frame, aviso, (w // 2 - tw // 2, 16 + th), 0.65, (255, 255, 255), 2)

    # 2) fundo sólido inferior — UMA VEZ, tudo desenhado depois por cima
    cv2.rectangle(frame, (0, h - 130), (w, h), (18, 18, 18), -1)

    # 3) dicas
    put(frame, 'G inicio-jogo  S ponto  F falta  L let  C placar  B falha  H destaque  T tags  Z desfaz  Q salvar',
        (8, h - 68), 0.42, (200, 200, 200), 1)
    put(frame, 'A/D (ou setas) +-5s  , . +-frame  - + velocidade  Space play  N/P lances  E continuar',
        (8, h - 52), 0.42, (200, 200, 200), 1)

    # 4) barras de tempo: zoom (4 min em volta do cursor) + video inteiro (fina, embaixo)
    bx0, bx1 = 8, w - 8
    z_ini = max(0.0, min(state['pos_s'] - ZOOM_S / 2, max(0.0, dur - ZOOM_S)))
    z_fim = min(dur, z_ini + ZOOM_S) if dur > 0 else ZOOM_S
    state['zoom'] = (z_ini, z_fim)   # usado pelo clique do mouse
    desenhar_barra(frame, state, bx0, bx1, h - 30, 16, z_ini, z_fim, marcas_s=30)
    put(frame, fmt_time(z_ini)[:-3], (bx0, h - 34), 0.38, C_GRAY, 1)
    lbl = fmt_time(z_fim)[:-3]
    (tw, _), _ = cv2.getTextSize(lbl, FONT, 0.38, 1)
    put(frame, lbl, (bx1 - tw, h - 34), 0.38, C_GRAY, 1)
    desenhar_barra(frame, state, bx0, bx1, h - 9, 6, 0.0, max(dur, 1.0), marcas_s=None)
    if dur > 0:   # janela do zoom indicada na barra inteira
        xa = bx0 + int((bx1 - bx0) * z_ini / dur)
        xb = bx0 + int((bx1 - bx0) * z_fim / dur)
        cv2.rectangle(frame, (xa, h - 11), (max(xb, xa + 2), h - 2), (255, 255, 255), 1)

    # 5) status jogo / ponto em andamento
    sy = h - 110
    if state['game_start'] is None:
        put(frame, 'G = inicio do jogo', (8, sy), 0.50, (200, 80, 60), 1)
    else:
        put(frame, f'Jogo: {fmt_time(state["game_start"])}', (8, sy), 0.50, C_YELLOW, 1)
    n_ponto = len(state['segments']) + 1
    ants = state['anteriores']
    nf   = n_faltas(ants)
    if state['mark_start'] is not None:
        saque = '2o SAQUE' if nf else '1o SAQUE'
        txt = (f'[ PONTO {n_ponto} - {saque} ]  {fmt_time(state["mark_start"])}'
               f'  >> S fecha  |  F {"dupla falta" if nf else "falta"}  |  L let')
        put(frame, txt, (8, sy - 20), 0.55, C_ACTIVE, 2)
    elif ants:
        lista = ', '.join(a['tipo'] for a in ants)
        txt = f'[ PONTO {n_ponto} ]  antes: {lista}  >> S no inicio do {"2o" if nf else "1o"} saque'
        put(frame, txt, (8, sy - 20), 0.55, C_YELLOW, 2)

    if state.get('blooper_inicio') is not None:
        put(frame, f"[ FALHA ] desde {fmt_time(state['blooper_inicio'])}  >> B no fim da falha  (Z cancela)",
            (8, sy - 130), 0.55, (60, 60, 230), 2)
    else:
        bl = next((x for x in state.get('bloopers', []) if x['start'] <= state['pos_s'] <= x['end']), None)
        if bl is not None:
            quem = {1: p1_name, 2: p2_name}.get(bl.get('jogador'), 'sem jogador')
            put(frame, f'FALHA ({quem})  -  B B apaga', (8, sy - 130), 0.55, (60, 60, 230), 2)
    if state.get('ajuste_pendente'):
        aj = state['ajuste_pendente']
        put(frame, f"???? PLACAR CORRIGIDO: games {aj['game_str']}, {aj['point_str']}  (vale para o proximo ponto, Z cancela)",
            (8, sy - 108), 0.55, C_DUVIDA, 2)
    if state['destaque'] and (state['mark_start'] is not None or ants
                              or state['awaiting_winner']):
        put(frame, '[ DESTAQUE ]', (8, sy - 64), 0.60, (255, 255, 255), 2)
    if state['tags'] and (state['mark_start'] is not None or ants or state['awaiting_winner']):
        put(frame, '[ ' + sem_acento(', '.join(state['tags'])) + ' ]', (180, sy - 64), 0.60, C_TAG, 2)

    t_atual = state['pos_s']
    atual = next((sg for sg in state['segments']
                  if inicio_ponto(sg) - 1.0 <= t_atual <= sg['end']), None)
    if atual is not None and state['mark_start'] is None:
        nome = [p1_name, p2_name][atual.get('winner', 1) - 1]
        ants_p = saques_ant(atual)
        fase, nf_p = '', 0
        for a in ants_p:
            if a['start'] - 1.0 <= t_atual <= a['end'] + 0.5 and t_atual < atual['start'] - 0.5:
                fase = f'  >> {"2o" if nf_p else "1o"} SAQUE: {a["tipo"].upper()}'
                break
            nf_p += a['tipo'] == 'falta'
        else:
            if ants_p:
                fase = f'  >> {"2o" if nf_p else "1o"} saque' + ('  DUPLA FALTA' if atual.get('dupla_falta') else '')
        extra = ('  DESTAQUE' if atual.get('destaque') else '') + \
                (f"  [{sem_acento(', '.join(atual['tags']))}]" if atual.get('tags') else '') + fase + \
                (f'  ???? placar corrigido (o app tinha {atual.get("placar_calculado", "?")})'
                 if atual.get('ajuste_placar') else '')
        txt = (f'Marcado: ponto {atual["index"]}  {nome}  '
               f'{atual["score_before"]["point_str"]} -> {atual["score_after"]["point_str"]}{extra}')
        put(frame, txt, (8, sy - 86), 0.50, (200, 255, 200), 1)

    # 6) mensagem instantânea
    if state.get('msg') and (time.time() - state.get('msg_t', 0) < 2.5):
        put(frame, state['msg'], (8, sy - 42), 0.50, (80, 255, 255), 1)

    # 7) TEMPO — ÚLTIMO (fica por cima de tudo)
    speed_str       = f'x{SPEEDS[state["speed_idx"]]:.2g}'
    icon            = '> ' if state['playing'] else '|| '
    time_txt        = f'{icon}{fmt_time(state["pos_s"])}'
    sub_txt         = f'/ {fmt_time(dur)}  {speed_str}  [{len(state["segments"])} pts]  {state.get("som", "")}'
    (tw_t, th_t), _ = cv2.getTextSize(time_txt, FONT, 1.4, 2)
    (tw_s, _),    _ = cv2.getTextSize(sub_txt,  FONT, 0.50, 1)
    tx = w // 2 - (tw_t + tw_s + 14) // 2
    ty = h - 88
    cv2.rectangle(frame, (tx - 8, ty - th_t - 4),
                  (tx + tw_t + tw_s + 22, ty + 8), (5, 5, 5), -1)
    put(frame, time_txt, (tx, ty), 1.4, C_YELLOW, 2)
    put(frame, sub_txt, (tx + tw_t + 10, ty - 8), 0.50, C_GRAY, 1)


def opcoes_menu_tags(menu, tags):
    """Tags do painel + as que o ponto ja tem e foram apagadas do painel."""
    marcadas = menu['marcadas']
    return tags + [t for t in marcadas if t not in tags]


def draw_menu_tags(frame, menu, tags):
    h, w = frame.shape[:2]
    opcoes = opcoes_menu_tags(menu, tags)
    bw, bh = 520, 110 + 32 * len(opcoes)
    x0, y0 = (w - bw) // 2, max(10, (h - bh) // 2)
    cv2.rectangle(frame, (x0, y0), (x0 + bw, y0 + bh), (25, 25, 25), -1)
    cv2.rectangle(frame, (x0, y0), (x0 + bw, y0 + bh), C_TAG, 2)
    alvo = menu['alvo']
    titulo = 'TAGS do ' + ('ponto em andamento' if alvo == 'proximo' else f'ponto {alvo["index"]}')
    put(frame, titulo, (x0 + 16, y0 + 32), 0.65, C_TAG, 2)
    for i, tag in enumerate(opcoes):
        y = y0 + 70 + i * 32
        if i == menu['sel']:
            cv2.rectangle(frame, (x0 + 8, y - 22), (x0 + bw - 8, y + 8), (70, 70, 70), -1)
        marcada = tag in menu['marcadas']
        cv2.rectangle(frame, (x0 + 50, y - 16), (x0 + 66, y), C_TAG, -1 if marcada else 1)
        put(frame, str(i + 1) if i < 9 else ' ', (x0 + 20, y), 0.55, C_GRAY, 1)
        put(frame, sem_acento(tag), (x0 + 80, y), 0.60, (255, 255, 255) if marcada else (190, 190, 190),
            2 if marcada else 1)
    put(frame, '1-9 ou Espaco marca/desmarca    cima/baixo escolhe    Enter/T/Esc fecha',
        (x0 + 16, y0 + bh - 16), 0.45, (200, 200, 200), 1)


def draw_dialogo_falha(frame, p1_name, p2_name):
    h, w = frame.shape[:2]
    x0, y0, x1, y1 = w // 4, h // 3, 3 * w // 4, 2 * h // 3
    cv2.rectangle(frame, (x0, y0), (x1, y1), (15, 15, 15), -1)
    cv2.rectangle(frame, (x0, y0), (x1, y1), (60, 60, 230), 2)
    my = (y0 + y1) // 2
    put(frame, 'FALHA: de quem foi?', (x0 + 20, my - 35), 0.70, (60, 60, 230), 2)
    put(frame, f'[1]  {p1_name}', (x0 + 20, my + 5), 0.65, C_P1, 2)
    put(frame, f'[2]  {p2_name}', (x0 + 20, my + 40), 0.65, C_P2, 2)
    put(frame, '[0] ou Enter  ninguem em especial      [Esc] cancelar', (x0 + 20, my + 72), 0.50, C_GRAY)


def draw_winner_dialog(frame, p1_name, p2_name):
    """Overlay modal: quem ganhou o ponto?"""
    h, w = frame.shape[:2]
    overlay = frame.copy()
    x0, y0 = w // 4,      h // 3
    x1, y1 = 3 * w // 4,  2 * h // 3
    cv2.rectangle(overlay, (x0, y0), (x1, y1), (10, 10, 10), -1)
    cv2.addWeighted(overlay, 0.85, frame, 0.15, 0, frame)
    cv2.rectangle(frame, (x0, y0), (x1, y1), (80, 80, 80), 2)

    mx, my = (x0 + x1) // 2, (y0 + y1) // 2
    title  = 'Quem ganhou o ponto?'
    tw     = cv2.getTextSize(title, FONT, 0.7, 2)[0][0]
    put(frame, title,              (mx - tw // 2, my - 35), 0.70, C_WHITE, 2)
    put(frame, f'[1]  {p1_name}', (x0 + 20,      my + 5),  0.65, C_P1,   2)
    put(frame, f'[2]  {p2_name}', (x0 + 20,      my + 40), 0.65, C_P2,   2)
    put(frame, '[Esc]  Cancelar',  (x0 + 20,      my + 72), 0.50, C_GRAY)


# ── confirmação e salvamento ──────────────────────────────────────────────────
def confirm_point(winner_idx, score: TennisScore, state, p1_name, p2_name, notify):
    """Registra o ponto com vencedor escolhido (0=P1, 1=P2)."""
    seg = state['pending_seg']
    game_won, set_won = score.add_point(winner_idx)
    seg['winner']      = winner_idx + 1           # 1-based no JSON
    seg['score_after'] = score.snapshot()
    state['segments'].append(seg)
    state['awaiting_winner'] = False
    state['pending_seg']     = None
    state['mark_start']      = None
    state['anteriores']      = []
    state['ajuste_pendente'] = None
    if state['destaque']:
        seg['destaque'] = True
    state['destaque']        = False
    if state['tags']:
        seg['tags'] = list(state['tags'])
    state['tags']            = []

    if set_won:
        winner_name = [p1_name, p2_name][winner_idx]
        notify(f'SET GANHO!  {winner_name}  ({seg["score_after"]["game_str"]})')
    elif game_won:
        winner_name = [p1_name, p2_name][winner_idx]
        notify(f'GAME  {winner_name}  ({seg["score_after"]["game_str"]})')


def save_json(state, out_path, p1_name, p2_name, video_path, quiet=False):
    if not state['segments'] and not state.get('bloopers'):
        if not quiet:
            print('Nenhum ponto marcado.')
        return

    state['segments'].sort(key=lambda x: x['start'])

    out_data = {
        'video':      video_path,
        'source':     'manual',
        'game_start': state['game_start'],
        'players':    {'p1': p1_name, 'p2': p2_name},
        'segments':   state['segments'],
        'ultima_posicao': round(state['pos_s'], 2),
        'bloopers':   sorted(state.get('bloopers', []), key=lambda x: x['start']),
    }
    if state.get('regras'):
        out_data['regras'] = normalizar_regras(state['regras'])
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(out_data, f, indent=2, ensure_ascii=False)
    if quiet:
        return

    print(f'\n{len(state["segments"])} pontos salvos em: {out_path}')
    for seg in state['segments']:
        winner = [p1_name, p2_name][seg['winner'] - 1]
        sb, sa = seg['score_before'], seg['score_after']
        print(f'  [{seg["index"]:2d}] {fmt_time(seg["start"])} - {fmt_time(seg["end"])}'
              f'  ({seg["duration"]:.1f}s)  {winner}'
              f'  {sb["point_str"]} -> {sa["point_str"]}'
              f'  Games: {sa["game_str"]}')
    print()
    print('Para gerar highlights com placar:')
    print(f'  .venv\\Scripts\\python.exe scripts/render_highlights.py {video_path} {out_path}')


# ── áudio ────────────────────────────────────────────────────────────────────
class AudioPlayer:
    """Toca o áudio do vídeo via pygame.mixer. Extração em background thread."""

    def __init__(self, video_path):
        self.ready      = False
        self.tmp_path   = None
        self._pg        = None
        self._want_play = False
        self._want_pos  = 0.0
        self.status     = 'carregando som...'
        self._inicio    = None   # posição (s) em que o play atual começou

        try:
            import pygame as _pg
            self._pg = _pg
        except ImportError:
            print('[áudio] pygame não instalado:  pip install pygame')
            self.status = 'sem som (pygame nao instalado)'
            return

        # mixer DEVE ser iniciado na main thread (Windows)
        try:
            _pg.mixer.pre_init(44100, -16, 2, 2048)
            _pg.mixer.init()
        except Exception as e:
            print(f'[áudio] erro ao iniciar mixer: {e}')
            self.status = 'sem som (erro no audio do Windows)'
            self._pg = None
            return

        threading.Thread(target=self._extract, args=(video_path,), daemon=True).start()

    def _extract(self, video_path):
        pasta_tmp = tempfile.gettempdir()
        for antigo in os.listdir(pasta_tmp):   # audios esquecidos de sessoes anteriores (> 6 h)
            if antigo.startswith('marcador_audio_') and antigo.endswith('.ogg'):
                caminho = os.path.join(pasta_tmp, antigo)
                try:
                    if time.time() - os.path.getmtime(caminho) > 6 * 3600:
                        os.unlink(caminho)
                except OSError:
                    pass
        # audio de cada jogo fica guardado: da 2a vez em diante o som fica pronto na hora
        pasta_cache = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '_cache_audio')
        base = os.path.splitext(os.path.basename(video_path))[0]
        cache = os.path.join(pasta_cache, f'{base}_{os.path.getsize(video_path)}.ogg')
        if os.path.exists(cache) and os.path.getsize(cache) > 1024:
            print('[áudio] usando audio guardado')
            self._carregar(cache)
            return
        fd, path = tempfile.mkstemp(prefix='marcador_audio_', suffix='.ogg')
        os.close(fd)
        self.tmp_path = path
        print('[áudio] extraindo...')
        r = subprocess.run(
            ['ffmpeg', '-y', '-i', video_path, '-vn', '-ac', '2', '-ar', '44100',
             '-c:a', 'libvorbis', '-q:a', '4', path],
            capture_output=True)

        if r.returncode != 0 or not os.path.exists(path) or os.path.getsize(path) < 1024:
            try:
                os.unlink(path)
            except Exception:
                pass
            self.tmp_path = None
            err = r.stderr.decode(errors='replace').strip().splitlines()
            print('[áudio] falha na extração:')
            self.status = 'sem som (falha ao extrair o audio)'
            for line in err[-5:]:
                print('  ', line)
            return

        try:
            os.makedirs(pasta_cache, exist_ok=True)
            os.replace(path, cache)
            self.tmp_path = None
            path = cache
        except OSError:
            pass   # sem cache: usa o temporario mesmo
        self._carregar(path)

    def _carregar(self, path):
        try:
            self._pg.mixer.music.load(path)
            self.ready = True
            print('[áudio] pronto — pressione Space para ouvir')
            self.status = 'som ok'
            if self._want_play:
                self._pg.mixer.music.play(0, max(0.0, self._want_pos))
                self._inicio = max(0.0, self._want_pos)
        except Exception as e:
            print(f'[áudio] erro ao carregar arquivo: {e}')
            self.status = 'sem som (erro ao carregar)'

    def play(self, pos_s: float):
        self._want_play = True
        self._want_pos  = pos_s
        if not self.ready:
            return
        self._pg.mixer.music.play(0, max(0.0, float(pos_s)))
        self._inicio = max(0.0, float(pos_s))

    def posicao(self):
        """Posição atual do áudio em segundos, ou None se não estiver tocando."""
        if not self.ready or self._inicio is None:
            return None
        ms = self._pg.mixer.music.get_pos()   # tempo desde o play, sem o offset inicial
        return None if ms < 0 else self._inicio + ms / 1000.0

    def pause(self):
        self._want_play = False
        self._inicio    = None
        if not self.ready:
            return
        self._pg.mixer.music.pause()

    def stop(self):
        self._want_play = False
        if self._pg is None:
            return
        try:
            if self._pg.mixer.get_init():
                self._pg.mixer.music.stop()
                self._pg.mixer.quit()
        except Exception:
            pass
        if self.tmp_path and os.path.exists(self.tmp_path):
            try:
                os.unlink(self.tmp_path)
            except Exception:
                pass


# ── loop principal ────────────────────────────────────────────────────────────
def run(video_path, out_path, p1_name, p2_name, poly_str, display_w, retomar=False, tags=None):
    tags = list(tags or [])
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        print(f'ERRO: nao consigo abrir {video_path}')
        sys.exit(1)

    fps    = cap.get(cv2.CAP_PROP_FPS) or 30.0
    orig_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    orig_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    # duração via ffprobe (mais precisa que n_frames/fps)
    try:
        probe = subprocess.run(
            ['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
             '-of', 'default=noprint_wrappers=1:nokey=1', video_path],
            capture_output=True, text=True, timeout=10)
        duration = float(probe.stdout.strip()) if probe.returncode == 0 else (
            int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) / fps)
    except Exception:
        duration = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) / fps

    scale  = display_w / orig_w if display_w else 1.0
    disp_w = int(orig_w * scale)
    disp_h = int(orig_h * scale)

    poly_pts = parse_polygon(poly_str) if poly_str else None
    score    = TennisScore()

    state = {
        'playing':         False,
        'pos_s':           0.0,
        'duration':        duration,
        'mark_start':      None,
        'editando_placar': None,    # editor da tecla C aberto
        'ajuste_pendente': None,    # placar corrigido que vale para o proximo ponto
        'bloopers':        [],      # falhas (lances ruins): {start, end, jogador}
        'blooper_inicio':  None,    # B apertado uma vez, esperando o fim
        'blooper_pendente': None,   # falha fechada, esperando 'de quem foi'
        'anteriores':      [],      # saques (falta/let) do ponto em andamento, antes do rally
        'destaque':        False,   # ponto em andamento marcado como lance legal
        'tags':            [],      # tags do ponto em andamento (vao para o ponto ao fechar)
        'menu_tags':       None,    # menu da tecla T aberto: {'alvo': ponto ou 'proximo', 'sel': i}
        'desfazer':        [],      # copias dos pontos antes de cada mudanca (Z)
        'apagar':          None,    # (indice, hora) do 1o X, aguardando confirmacao
        'segments':        [],
        'speed_idx':       2,       # SPEEDS[2] = 1.0
        'game_start':      None,
        'awaiting_winner': False,   # True quando dialog vencedor está aberto
        'pending_seg':     None,    # seg temporário aguardando vencedor
        'msg':             '',
        'msg_t':           0.0,
    }

    def notify(msg):
        state['msg']   = msg
        state['msg_t'] = time.time()
        print(msg)

    def abrir_menu_tags(alvo):
        marcadas = list(state['tags'] if alvo == 'proximo' else alvo.get('tags', []))
        if not tags and not marcadas:
            notify('Nenhuma tag criada - crie suas tags no painel (aba Marcar pontos)')
            return
        state['playing'] = False
        audio.pause()
        state['menu_tags'] = {'alvo': alvo, 'sel': 0, 'marcadas': marcadas}

    def seek(target_s):
        target_s = max(0.0, min(duration, target_s))
        cap.set(cv2.CAP_PROP_POS_MSEC, target_s * 1000.0)
        state['pos_s'] = target_s

    if retomar and os.path.exists(out_path):
        with open(out_path, encoding='utf-8') as f:
            anterior = json.load(f)
        segs = sorted(anterior.get('segments', []), key=lambda x: x['start'])
        for sg in segs:   # formato antigo -> saques_anteriores
            migrar(sg)
            limpar_vazio(sg)
        state['segments']   = segs
        state['game_start'] = anterior.get('game_start')
        state['bloopers']   = anterior.get('bloopers', [])
        if segs:
            score.restore(segs[-1]['score_after'])
        seek(max(segs[-1]['end'] + 1.0 if segs else 0.0,
                 anterior.get('ultima_posicao') or 0.0))
        print(f'Retomando: {len(segs)} pontos carregados de {out_path}, '
              f'video em {fmt_time(state["pos_s"])}')

    audio = AudioPlayer(video_path)

    win_name = 'Match Marker  —  Q=salvar  Esc=sair sem salvar'
    cv2.namedWindow(win_name, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(win_name, disp_w, disp_h)

    def ao_mouse(evento, x, y, flags, _param):
        if state['awaiting_winner'] or state['editando_placar'] is not None or state.get('blooper_pendente') \
                or state['menu_tags'] is not None:
            return   # nos dialogos o mouse nao faz nada
        if evento == cv2.EVENT_LBUTTONDOWN:
            if y >= disp_h - 13:
                state['arrastando'] = 'inteira'
            elif y >= disp_h - 42:
                state['arrastando'] = 'zoom'
            else:
                state['clique_play'] = True
        elif evento == cv2.EVENT_LBUTTONUP:
            state['arrastando'] = None
        if state.get('arrastando') and evento in (cv2.EVENT_LBUTTONDOWN, cv2.EVENT_MOUSEMOVE):
            frac = min(1.0, max(0.0, (x - 8) / max(1, disp_w - 16)))
            if state['arrastando'] == 'inteira':
                state['clique_t'] = frac * duration
            else:
                if evento == cv2.EVENT_LBUTTONDOWN or 'zoom_fixo' not in state:
                    state['zoom_fixo'] = state.get('zoom', (0.0, duration))   # janela fixa durante o arraste
                z0, z1 = state['zoom_fixo']
                state['clique_t'] = z0 + frac * (z1 - z0)

    cv2.setMouseCallback(win_name, ao_mouse)

    ret, frame     = cap.read()
    if not ret and state['pos_s'] > 0:
        # retomou no fim do video (sem quadro para ler): volta alguns segundos
        seek(max(0.0, duration - 5.0))
        ret, frame = cap.read()
    last_tick      = time.perf_counter()
    last_frame_fi  = 0   # indice do frame atual exibido

    while True:
        now = time.perf_counter()
        dt  = now - last_tick
        last_tick = now

        if state['playing'] and not state['awaiting_winner']:
            speed     = SPEEDS[state['speed_idx']]
            pos_audio = audio.posicao() if speed == 1.0 else None
            if pos_audio is not None:
                state['pos_s'] = min(pos_audio, duration)   # áudio é o relógio mestre
            else:
                state['pos_s'] = min(state['pos_s'] + dt * speed, duration)
            target_fi = int(state['pos_s'] * fps)
            atraso = target_fi - last_frame_fi
            if atraso > fps * 2:
                # muito atrasado: salta direto em vez de decodificar tudo
                cap.set(cv2.CAP_PROP_POS_FRAMES, target_fi)
            elif atraso > 1:
                for _ in range(atraso - 1):
                    cap.grab()   # pula quadros sem converter a imagem
            if target_fi > last_frame_fi:
                ret, new_frame = cap.read()
                if not ret:
                    state['playing'] = False
                    state['pos_s']   = duration
                    audio.pause()
                    # não sobrescreve frame — mantém o último válido exibido
                else:
                    frame = new_frame
                    last_frame_fi = target_fi

        if frame is None:
            break  # só fecha se não houve nenhum frame (erro de abertura)

        vis = cv2.resize(frame, (disp_w, disp_h)) if scale != 1.0 else frame.copy()

        if poly_pts is not None:
            sc_pts = (poly_pts * scale).astype(np.int32)
            cv2.polylines(vis, [sc_pts], True, C_ROI, 1)

        state['som'] = audio.status if SPEEDS[state['speed_idx']] == 1.0 \
            else f"mudo em x{SPEEDS[state['speed_idx']]:.2g}"
        draw_hud(vis, state, score, p1_name, p2_name)
        if state['awaiting_winner']:
            draw_winner_dialog(vis, p1_name, p2_name)
        if state.get('blooper_pendente') is not None:
            draw_dialogo_falha(vis, p1_name, p2_name)
        if state['editando_placar'] is not None:
            draw_editor_placar(vis, state['editando_placar'], p1_name, p2_name)
        if state['menu_tags'] is not None:
            draw_menu_tags(vis, state['menu_tags'], tags)

        cv2.imshow(win_name, vis)

        # wait_ms=1 durante play: o ritmo é controlado pelo dt; waitKeyEx>1 atrasaria frames
        wait_ms = 1 if state['playing'] else 30
        key = cv2.waitKeyEx(wait_ms)   # waitKeyEx captura setas no Windows
        kc  = key & 0xFF               # código do char para teclas normais

        # ── menu de tags (tecla T) ────────────────────────────────────────────
        if state['menu_tags'] is not None:
            menu   = state['menu_tags']
            opcoes = opcoes_menu_tags(menu, tags)
            escolha = None
            if ord('1') <= kc <= ord('9') and kc - ord('1') < len(opcoes):
                escolha = kc - ord('1')
                menu['sel'] = escolha
            elif kc == ord(' '):
                escolha = menu['sel']
            elif key in (2490368, 65362):                # cima
                menu['sel'] = (menu['sel'] - 1) % len(opcoes)
            elif key in (2621440, 65364):                # baixo
                menu['sel'] = (menu['sel'] + 1) % len(opcoes)
            elif kc in (13, 10, 27, ord('t'), ord('T')):
                state['menu_tags'] = None
            if escolha is not None:
                tag = opcoes[escolha]
                marcadas = [t for t in opcoes if (t in menu['marcadas']) != (t == tag)]
                menu['marcadas'] = marcadas
                if menu['alvo'] == 'proximo':
                    state['tags'] = marcadas
                else:
                    sg = menu['alvo']
                    state['desfazer'].append(copy.deepcopy(state['segments']))
                    if marcadas:
                        sg['tags'] = marcadas
                    else:
                        sg.pop('tags', None)
                    save_json(state, out_path, p1_name, p2_name, video_path, quiet=True)
                notify(f"Tag '{sem_acento(tag)}' " + ('marcada' if tag in marcadas else 'removida'))
            continue

        # ── editor de placar (tecla C) ────────────────────────────────────────
        if state['editando_placar'] is not None:
            ed = state['editando_placar']
            if key in (2424832, 65361):                  # <-
                ed['sel'] = (ed['sel'] - 1) % 4
            elif key in (2555904, 65363):                # ->
                ed['sel'] = (ed['sel'] + 1) % 4
            elif key in (2490368, 65362) or kc in (ord('+'), ord('=')):
                mudar_editor(ed, +1)
            elif key in (2621440, 65364) or kc in (ord('-'), ord('_')):
                mudar_editor(ed, -1)
            elif kc == 27:
                state['editando_placar'] = None
                notify('Correcao de placar cancelada')
            elif kc in (ord('x'), ord('X')) and ed['alvo'] != 'proximo' and ed['alvo'].get('ajuste_placar'):
                state['desfazer'].append(copy.deepcopy(state['segments']))
                del ed['alvo']['ajuste_placar']
                state['editando_placar'] = None
                recalcular(state, score)
                save_json(state, out_path, p1_name, p2_name, video_path, quiet=True)
                notify('Correcao removida - placar recalculado')
            elif kc in (13, 10):
                snap = snapshot_do_editor(ed)
                state['editando_placar'] = None
                if ed['alvo'] == 'proximo':
                    state['ajuste_pendente'] = snap
                    score.restore(snap)
                    notify(f"Placar corrigido para games {snap['game_str']}, {snap['point_str']} - vale para o proximo ponto")
                else:
                    state['desfazer'].append(copy.deepcopy(state['segments']))
                    ed['alvo']['ajuste_placar'] = snap
                    recalcular(state, score)
                    save_json(state, out_path, p1_name, p2_name, video_path, quiet=True)
                    notify(f"Ponto {ed['alvo']['index']}: placar corrigido para {snap['point_str']} - seguintes recalculados")
            continue

        # ── falha: de quem foi? ───────────────────────────────────────────────
        if state.get('blooper_pendente') is not None:
            if kc in (ord('1'), ord('2'), ord('0'), 13, 10):
                bl = dict(state['blooper_pendente'])
                if kc in (ord('1'), ord('2')):
                    bl['jogador'] = 1 if kc == ord('1') else 2
                state['bloopers'].append(bl)
                state['bloopers'].sort(key=lambda x: x['start'])
                state['blooper_pendente'] = None
                save_json(state, out_path, p1_name, p2_name, video_path, quiet=True)
                notify(f'Falha marcada ({fmt_time(bl["start"])} - {fmt_time(bl["end"])})')
            elif kc == 27:
                state['blooper_pendente'] = None
                notify('Falha cancelada')
            continue

        # ── dialog de vencedor ────────────────────────────────────────────────
        if state['awaiting_winner']:
            if kc in (ord('1'), ord('2')):
                state['desfazer'].append(copy.deepcopy(state['segments']))
                confirm_point(0 if kc == ord('1') else 1, score, state, p1_name, p2_name, notify)
                recalcular(state, score)
                save_json(state, out_path, p1_name, p2_name, video_path, quiet=True)   # autosave
            elif kc in (ord('h'), ord('H')):
                state['destaque'] = not state['destaque']
                notify('DESTAQUE marcado' if state['destaque'] else 'Destaque removido')
            elif kc in (ord('t'), ord('T')):
                abrir_menu_tags('proximo')
            elif kc == 27:
                state['awaiting_winner'] = False
                state['pending_seg']     = None
                notify('Ponto cancelado')
            continue

        # ── mouse ─────────────────────────────────────────────────────────────
        if state.get('clique_t') is not None:
            state['playing'] = False
            audio.pause()
            seek(state['clique_t'])
            state['clique_t'] = None
            ret, frame = cap.read()
            if ret:
                last_frame_fi = int(state['pos_s'] * fps)
        if state.get('clique_play'):
            state['clique_play'] = False
            kc = ord(' ')   # mesmo efeito do Espaco

        # ── controles normais ─────────────────────────────────────────────────
        if kc in (ord('q'), ord('Q')):
            audio.stop()
            break

        elif kc == 27:   # Esc não fecha mais (era fácil apertar sem querer)
            if state['mark_start'] is not None:
                state['mark_start'] = None
                if not state['anteriores']:
                    state['destaque'], state['tags'] = False, []
                notify('Inicio cancelado')
            elif state['anteriores']:
                ult = state['anteriores'].pop()
                if not state['anteriores']:
                    state['destaque'], state['tags'] = False, []
                notify(f'{ult["tipo"].capitalize()} cancelada')
            else:
                notify('Para sair use Q (salva). Os pontos ja sao salvos a cada marcacao.')

        elif kc == ord(' '):
            state['playing'] = not state['playing']
            if state['playing'] and SPEEDS[state['speed_idx']] == 1.0:
                audio.play(state['pos_s'])   # play() resincroniza posição
            else:
                audio.pause()

        elif kc in (ord('g'), ord('G')):
            state['game_start'] = state['pos_s']
            notify(f'Inicio do jogo marcado: {fmt_time(state["pos_s"])}')

        elif kc in (ord('s'), ord('S')) and state['mark_start'] is None and \
                ponto_no_cursor(state, folga=0.0) is not None:
            notify('Aqui ja tem um ponto marcado - use [ ] para ajustar, ou E para continuar')

        elif kc in (ord('s'), ord('S')) and state['mark_start'] is not None and any(
                sg['start'] < state['pos_s'] and sg['end'] > state['mark_start']
                for sg in state['segments']):
            notify('O ponto encostaria em outro ja marcado - ajuste o fim ou use Z')

        elif kc in (ord('s'), ord('S')):
            # toggle: 1ª vez = marca início, 2ª vez = fecha e pede vencedor
            if state['mark_start'] is None:
                state['mark_start'] = state['pos_s']
                qual = 'Saque seguinte do ponto' if state['anteriores'] else 'Inicio do ponto'
                notify(f'{qual} {len(state["segments"]) + 1}: {fmt_time(state["pos_s"])}')
            elif state['pos_s'] <= state['mark_start']:
                notify('Posicao atual antes do inicio — avance o video')
            else:
                state['playing']     = False
                audio.pause()
                state['pending_seg'] = {
                    'label':        'point',
                    'index':        len(state['segments']) + 1,
                    'start':        round(state['mark_start'], 3),
                    'end':          round(state['pos_s'], 3),
                    'duration':     round(state['pos_s'] - state['mark_start'], 3),
                    'score_before': score.snapshot(),
                }
                if state['anteriores']:
                    state['pending_seg']['saques_anteriores'] = list(state['anteriores'])
                if state.get('ajuste_pendente'):
                    state['pending_seg']['ajuste_placar'] = state['ajuste_pendente']
                state['awaiting_winner'] = True

        elif kc in (ord('['), ord(']')) and state['mark_start'] is None:
            antes = copy.deepcopy(state['segments'])
            ok, msg = ajustar_borda(state, score, state['pos_s'], 'start' if kc == ord('[') else 'end', duration)
            notify(msg)
            if ok:
                state['desfazer'].append(antes)
                save_json(state, out_path, p1_name, p2_name, video_path, quiet=True)

        elif kc in (ord('1'), ord('2')) and state['mark_start'] is None:
            sg = ponto_no_cursor(state)
            novo = 1 if kc == ord('1') else 2
            if sg is None:
                notify('Posicione o video dentro do ponto para trocar o vencedor')
            elif sg['winner'] == novo:
                notify(f'Ponto {sg["index"]} ja e de {[p1_name, p2_name][novo - 1]}')
            else:
                state['desfazer'].append(copy.deepcopy(state['segments']))
                sg['winner'] = novo
                recalcular(state, score)
                notify(f'Ponto {sg["index"]}: vencedor agora e {[p1_name, p2_name][novo - 1]} (placar recalculado)')
                save_json(state, out_path, p1_name, p2_name, video_path, quiet=True)

        elif kc in (ord('x'), ord('X')) and state['mark_start'] is None:
            sg = ponto_no_cursor(state)
            agora = time.time()
            if sg is None:
                notify('Posicione o video dentro do ponto que quer apagar')
            elif state['apagar'] and state['apagar'][0] == sg['index'] and agora - state['apagar'][1] < 3.0:
                state['desfazer'].append(copy.deepcopy(state['segments']))
                state['segments'] = [x for x in state['segments'] if x is not sg]
                state['apagar'] = None
                recalcular(state, score)
                notify('Ponto apagado (placar recalculado) - Z desfaz')
                save_json(state, out_path, p1_name, p2_name, video_path, quiet=True)
            else:
                state['apagar'] = (sg['index'], agora)
                notify(f'Aperte X de novo para APAGAR o ponto {sg["index"]}')

        elif kc in (ord('b'), ord('B')):
            t = round(state['pos_s'], 3)
            agora = time.time()
            if state.get('blooper_inicio') is None:
                dentro = next((x for x in state['bloopers'] if x['start'] <= t <= x['end']), None)
                if dentro is not None:
                    if state.get('apagar_blooper') and state['apagar_blooper'][0] is dentro and agora - state['apagar_blooper'][1] < 3.0:
                        state['bloopers'].remove(dentro)
                        state['apagar_blooper'] = None
                        save_json(state, out_path, p1_name, p2_name, video_path, quiet=True)
                        notify('Falha apagada')
                    else:
                        state['apagar_blooper'] = (dentro, agora)
                        notify('Aperte B de novo para APAGAR esta falha')
                else:
                    state['blooper_inicio'] = t
                    notify('Inicio da falha marcado - aperte B no fim')
            elif t <= state['blooper_inicio'] + 0.3:
                notify('Avance ate o fim da falha e aperte B')
            else:
                state['blooper_pendente'] = {'start': state['blooper_inicio'], 'end': t}
                state['blooper_inicio'] = None
                state['playing'] = False
                audio.pause()

        elif kc in (ord('c'), ord('C')):
            if state['mark_start'] is not None or state['anteriores']:
                notify('Feche o ponto antes de corrigir o placar (ou corrija antes de abrir o proximo)')
            else:
                sg = ponto_no_cursor(state, folga=0.0) if revisando(state) else None
                state['playing'] = False
                audio.pause()
                if sg is not None:
                    state['editando_placar'] = editor_de_placar(sg['score_before'], sg)
                else:
                    state['editando_placar'] = editor_de_placar(score.snapshot(), 'proximo')

        elif kc in (ord('h'), ord('H')):
            if state['mark_start'] is not None or state['anteriores']:
                state['destaque'] = not state['destaque']
                notify('DESTAQUE marcado' if state['destaque'] else 'Destaque removido')
            elif state['segments']:
                ultimo = (ponto_no_cursor(state) if revisando(state) else None) or state['segments'][-1]
                state['desfazer'].append(copy.deepcopy(state['segments']))
                ultimo['destaque'] = not ultimo.get('destaque', False)
                if not ultimo['destaque']:
                    del ultimo['destaque']
                notify(f'Ponto {ultimo["index"]}: ' +
                       ('DESTAQUE marcado' if ultimo.get('destaque') else 'destaque removido'))
                save_json(state, out_path, p1_name, p2_name, video_path, quiet=True)   # autosave
            else:
                notify('Nenhum ponto para marcar como destaque')

        elif kc in (ord('t'), ord('T')):
            if state['mark_start'] is not None or state['anteriores']:
                abrir_menu_tags('proximo')
            elif state['segments']:
                abrir_menu_tags((ponto_no_cursor(state) if revisando(state) else None) or state['segments'][-1])
            else:
                notify('Nenhum ponto para colocar tags')

        elif kc in (ord('f'), ord('F'), ord('l'), ord('L')) and state['mark_start'] is None \
                and not state['anteriores']:
            # falta / let em ponto ja marcado (revisao)
            tipo  = 'falta' if kc in (ord('f'), ord('F')) else 'let'
            tecla = 'F' if tipo == 'falta' else 'L'
            t = round(state['pos_s'], 3)
            agora = time.time()
            sg = ponto_no_cursor(state, folga=0.0)
            ants = migrar(sg) if sg is not None else []
            if sg is not None:
                limpar_vazio(sg)
            dentro = next((a for a in ants if a['start'] <= t <= a['end']), None)
            if dentro is not None:
                if dentro['tipo'] != tipo:
                    state['desfazer'].append(copy.deepcopy(state['segments']))
                    dentro['tipo'] = tipo
                    save_json(state, out_path, p1_name, p2_name, video_path, quiet=True)
                    notify(f'Saque trocado para {tipo} (ponto {sg["index"]})')
                elif state.get('tirar_saque') and state['tirar_saque'][0] is dentro and agora - state['tirar_saque'][1] < 3.0:
                    state['desfazer'].append(copy.deepcopy(state['segments']))
                    ants.remove(dentro)
                    limpar_vazio(sg)
                    state['tirar_saque'] = None
                    recalcular(state, score)
                    save_json(state, out_path, p1_name, p2_name, video_path, quiet=True)
                    notify(f'{tipo.capitalize()} removida do ponto {sg["index"]} - Z desfaz')
                else:
                    state['tirar_saque'] = (dentro, agora)
                    notify(f'Aperte {tecla} de novo para REMOVER este saque ({tipo})')
            elif sg is not None and sg['start'] + 0.3 < t < sg['end'] - 0.3:
                # o saque ficou dentro do ponto -> tecla no fim do saque
                state['desfazer'].append(copy.deepcopy(state['segments']))
                ants.append({'start': sg['start'], 'end': t, 'tipo': tipo})
                ants.sort(key=lambda a: a['start'])
                sg['saques_anteriores'] = ants
                sg['start'] = t
                recalcular(state, score)
                save_json(state, out_path, p1_name, p2_name, video_path, quiet=True)
                notify(f'{tipo.capitalize()} adicionada. Agora va ao inicio do saque seguinte e aperte [')
            elif state.get('saque_inicio') is None and not any(x['start'] >= t for x in state['segments']):
                notify('Marque o inicio do ponto com S antes da falta / let')
            elif state.get('saque_inicio') is None:
                # o saque ficou fora do ponto -> tecla no inicio e de novo no fim
                state['saque_inicio'] = (t, tipo)
                notify(f'Inicio do saque ({tipo}) marcado - aperte {tecla} de novo no FIM')
            else:
                a, tipo_a = state['saque_inicio']
                state['saque_inicio'] = None
                prox = next((x for x in state['segments'] if x['start'] >= t), None)
                antes_fim = max([x['end'] for x in state['segments'] if x['end'] <= a], default=0.0)
                ocupado = [(x['start'], x['end']) for x in state['segments']] + \
                          [(q['start'], q['end']) for x in state['segments'] for q in saques_ant(x)]
                if a >= t:
                    notify(f'O fim precisa ser depois do inicio - comece de novo com {tecla}')
                elif prox is None:
                    notify('Nao ha ponto depois deste saque para anexar')
                elif a < antes_fim or any(i0 < t and i1 > a for i0, i1 in ocupado):
                    notify(f'O saque encostaria em outro ja marcado - comece de novo com {tecla}')
                else:
                    state['desfazer'].append(copy.deepcopy(state['segments']))
                    lista = migrar(prox)
                    lista.append({'start': round(a, 3), 'end': t, 'tipo': tipo_a})
                    lista.sort(key=lambda q: q['start'])
                    recalcular(state, score)
                    save_json(state, out_path, p1_name, p2_name, video_path, quiet=True)
                    notify(f'{tipo_a.capitalize()} adicionada ao ponto {prox["index"]}')

        elif kc in (ord('f'), ord('F'), ord('l'), ord('L')):
            tipo = 'falta' if kc in (ord('f'), ord('F')) else 'let'
            if state['mark_start'] is None:
                notify('Saque anterior ja marcado: S no inicio do saque seguinte')
            elif state['pos_s'] <= state['mark_start']:
                notify('Posicao atual antes do inicio — avance o video')
            elif tipo == 'let' or n_faltas(state['anteriores']) == 0:
                state['anteriores'].append({'start': round(state['mark_start'], 3),
                                            'end':   round(state['pos_s'], 3), 'tipo': tipo})
                state['mark_start'] = None
                notify('Let - aperte S quando o saque for repetido' if tipo == 'let'
                       else 'Falta - aperte S quando comecar o 2o saque')
            else:
                # dupla falta: fecha o ponto (2o saque) e pergunta o vencedor
                state['playing']     = False
                audio.pause()
                state['pending_seg'] = {
                    'label':          'point',
                    'index':          len(state['segments']) + 1,
                    'start':          round(state['mark_start'], 3),
                    'end':            round(state['pos_s'], 3),
                    'duration':       round(state['pos_s'] - state['mark_start'], 3),
                    'score_before':   score.snapshot(),
                    'saques_anteriores': list(state['anteriores']),
                    'dupla_falta':    True,
                }
                state['awaiting_winner'] = True
                notify('Dupla falta — quem ganhou o ponto?')

        elif kc in (ord('z'), ord('Z')) and state.get('blooper_inicio') is not None:
            state['blooper_inicio'] = None
            notify('Inicio da falha cancelado')

        elif kc in (ord('z'), ord('Z')) and state.get('saque_inicio') is not None:
            state['saque_inicio'] = None
            notify('Inicio do saque cancelado')

        elif kc in (ord('z'), ord('Z')):
            if state['mark_start'] is not None:
                state['mark_start'] = None
                if not state['anteriores']:
                    state['destaque'], state['tags'] = False, []
                notify('Inicio cancelado')
            elif state['anteriores']:
                ult = state['anteriores'].pop()
                state['mark_start'] = ult['start']
                notify(f'{ult["tipo"].capitalize()} desfeita — saque aberto de novo')
            elif state.get('ajuste_pendente'):
                state['ajuste_pendente'] = None
                recalcular(state, score)
                notify('Correcao de placar cancelada')
            elif state['desfazer']:
                state['segments'] = state['desfazer'].pop()
                recalcular(state, score)
                notify('Ultima mudanca desfeita')
            elif state['segments']:
                removed = state['segments'].pop()
                recalcular(state, score)
                notify(f'Ponto {removed["index"]} desfeito')
                save_json(state, out_path, p1_name, p2_name, video_path, quiet=True)   # autosave

        # setas: Windows=2424832/2555904, Linux=65361/65363, fallback ,/.
        elif key in (2424832, 65361) or kc in (ord(','), ord('a'), ord('A')):
            state['playing'] = False
            audio.pause()
            delta = 1 / fps if kc == ord(',') else SEEK_S
            seek(state['pos_s'] - delta)
            ret, frame = cap.read()
            if ret:
                last_frame_fi = int(state['pos_s'] * fps)

        elif key in (2555904, 65363) or kc in (ord('.'), ord('d'), ord('D')):
            state['playing'] = False
            audio.pause()
            delta = 1 / fps if kc == ord('.') else SEEK_S
            seek(state['pos_s'] + delta)
            ret, frame = cap.read()
            if ret:
                last_frame_fi = int(state['pos_s'] * fps)

        elif kc in (ord('n'), ord('N'), ord('p'), ord('P'), ord('e'), ord('E')):
            alvo = None
            if kc in (ord('n'), ord('N')):
                prox = [ev for ev in lances(state) if ev[0] - 1.0 > state['pos_s'] + 0.2]
                if prox:
                    alvo = prox[0][0] - 1.0
                    notify(prox[0][2])
                else:
                    notify('Nao ha proximo lance marcado (E = continuar marcando)')
            elif kc in (ord('p'), ord('P')):
                ant = [ev for ev in lances(state) if ev[0] - 1.0 < state['pos_s'] - 1.5]
                if ant:
                    alvo = ant[-1][0] - 1.0
                    notify(ant[-1][2])
                else:
                    notify('Nao ha lance anterior')
            else:
                alvo = state['segments'][-1]['end'] + 1.0 if state['segments'] else (state['game_start'] or 0.0)
                notify('Continuando de onde parou')
            if alvo is not None:
                state['playing'] = False
                audio.pause()
                seek(alvo)
                ret, frame = cap.read()
                if ret:
                    last_frame_fi = int(state['pos_s'] * fps)

        elif kc in (ord('-'), ord('_')):
            state['speed_idx'] = max(0, state['speed_idx'] - 1)
            notify(f'Velocidade: x{SPEEDS[state["speed_idx"]]}')
            if state['playing']:
                if SPEEDS[state['speed_idx']] == 1.0:
                    audio.play(state['pos_s'])
                else:
                    audio.pause()

        elif kc in (ord('+'), ord('=')):
            state['speed_idx'] = min(len(SPEEDS) - 1, state['speed_idx'] + 1)
            notify(f'Velocidade: x{SPEEDS[state["speed_idx"]]}')
            if state['playing']:
                if SPEEDS[state['speed_idx']] == 1.0:
                    audio.play(state['pos_s'])
                else:
                    audio.pause()

    cap.release()
    cv2.destroyAllWindows()
    save_json(state, out_path, p1_name, p2_name, video_path)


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


# ── main ──────────────────────────────────────────────────────────────────────
def main():
    ap = argparse.ArgumentParser(
        description='Anotacao de partida de tenis com placar automatico',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument('video',            help='Video de entrada')
    ap.add_argument('--p1',  default='Jogador 1',
                    help='Nome do jogador 1 (default: "Jogador 1")')
    ap.add_argument('--p2',  default='Jogador 2',
                    help='Nome do jogador 2 (default: "Jogador 2")')
    ap.add_argument('--out', default=None,
                    help='JSON de saida (default: <video>_match.json)')
    ap.add_argument('--poly', default=None,
                    help='Poligono ROI para exibir, ex: 1889,294,1290,302,...')
    ap.add_argument('--retomar', action='store_true',
                    help='Carrega os pontos ja salvos em --out e continua de onde parou')
    ap.add_argument('--width', type=int, default=1280,
                    help='Largura da janela de display (default: 1280)')
    ap.add_argument('--tags', nargs='*', default=[],
                    help='Tags que a tecla T oferece (criadas no painel)')
    args = ap.parse_args()

    out_path = args.out or (os.path.splitext(args.video)[0] + '_match.json')
    trava = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '.marcador.lock')
    if not pegar_trava(trava):
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, 'O marcador ja esta aberto em outra janela.\n'
                                         'Feche aquele (tecla Q) antes de abrir outro.',
                                         'Marcador', 0x40 | 0x40000)
        sys.exit(1)
    try:
        run(args.video, out_path, args.p1, args.p2, args.poly, args.width, args.retomar, args.tags)
    finally:
        soltar_trava(trava)


if __name__ == '__main__':
    main()
