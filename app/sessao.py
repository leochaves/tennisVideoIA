"""Sessão de marcação do app: a mesma lógica de teclas do scripts/match_marker.py,
sem a janela do OpenCV. O vídeo toca na interface web; cada tecla chega aqui com a
posição atual do vídeo e volta com o estado novo (e, se for o caso, pausar / ir para).

O JSON gravado é o mesmo do match_marker (save_json), então os dois continuam
abrindo os mesmos jogos.
"""

import copy
import json
import os
import sys
import time

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(RAIZ, 'scripts'))

from match_marker import (  # noqa: E402
    TennisScore, ajustar_borda, alternar_tb_editor, editor_de_placar, fmt_time, inicio_ponto, lances, limpar_vazio,
    migrar, mudar_editor, n_faltas, normalizar_regras, ponto_no_cursor, recalcular, revisando, saques_ant,
    save_json, snapshot_do_editor, texto_do_editor,
)


def caminho_sugestoes(match_path):
    """<vídeo>_sugestoes.json, ao lado do <vídeo>_match.json."""
    base = str(match_path)
    return (base[:-len('_match.json')] if base.endswith('_match.json') else os.path.splitext(base)[0]) + '_sugestoes.json'


class Sessao:
    def __init__(self, video_path, out_path, p1, p2, duracao, fps, tags=None, ultimo_golpe_s=4.0, regras=None):
        self.video_path, self.out_path = video_path, out_path
        self.p1, self.p2 = p1, p2
        self.tags = list(tags or [])   # do painel: ao fechar um lance, 1-9 marcam essas tags
        self.ultimo_golpe_s = max(0.5, float(ultimo_golpe_s or 4.0))
        self.duracao, self.fps = duracao, fps
        regras_efetivas = normalizar_regras(regras)
        self.score = TennisScore(regras_efetivas)
        self.state = {
            'pos_s': 0.0, 'duration': duracao, 'mark_start': None,
            'editando_placar': None, 'ajuste_pendente': None,
            'bloopers': [], 'blooper_inicio': None, 'blooper_pendente': None,
            'anteriores': [], 'destaque': False, 'desfazer': [], 'apagar': None,
            'segments': [], 'game_start': None, 'awaiting_winner': False, 'pending_seg': None,
            'regras': regras_efetivas,
        }
        self.msg, self.msg_t = '', 0.0
        self.pos_inicial = 0.0
        if os.path.exists(out_path):
            with open(out_path, encoding='utf-8') as f:
                anterior = json.load(f)
            if anterior.get('regras') and regras is None:
                regras_efetivas = normalizar_regras(anterior['regras'])
                self.score = TennisScore(regras_efetivas)
                self.state['regras'] = regras_efetivas
            segs = sorted(anterior.get('segments', []), key=lambda x: x['start'])
            for sg in segs:
                migrar(sg)
                limpar_vazio(sg)
            self.state['segments'] = segs
            self.state['game_start'] = anterior.get('game_start')
            self.state['bloopers'] = anterior.get('bloopers', [])
            if segs:
                self.score.restore(segs[-1]['score_after'])
            alvo = max(segs[-1]['end'] + 1.0 if segs else 0.0, anterior.get('ultima_posicao') or 0.0)
            self.pos_inicial = max(0.0, min(alvo, duracao - 5.0))   # nunca retoma colado no fim
        self.state['pos_s'] = self.pos_inicial
        self.sug_path = caminho_sugestoes(out_path)
        self.carregar_sugestoes()

    # ── sugestões da IA (arquivo à parte; o _match.json só ganha o ponto que você aceitar) ──
    def carregar_sugestoes(self):
        try:
            with open(self.sug_path, encoding='utf-8') as f:
                self.sugestoes = json.load(f).get('sugestoes', [])
        except (OSError, ValueError):
            self.sugestoes = []

    def _gravar_sugestoes(self):
        with open(self.sug_path, 'w', encoding='utf-8') as f:
            json.dump({'video': self.video_path, 'sugestoes': self.sugestoes}, f, indent=2, ensure_ascii=False)

    def sugestoes_livres(self):
        """Só as que não encostam em nenhum ponto marcado (nem no trecho das faltas)."""
        ocupado = [(inicio_ponto(sg), sg['end']) for sg in self.state['segments']]
        return [s for s in self.sugestoes if not any(a < s['end'] and b > s['start'] for a, b in ocupado)]

    def _sugestao_no_cursor(self, folga=1.5):
        """Sugestão sob o cursor; com folga, porque N para 1 s antes e a gente aperta 1/2 logo depois do fim."""
        t = self.state['pos_s']
        if ponto_no_cursor(self.state, folga=0.0) is not None:
            return None
        livres = self.sugestoes_livres()
        dentro = next((s for s in livres if s['start'] <= t <= s['end']), None)
        if dentro is not None or ponto_no_cursor(self.state) is not None:
            return dentro
        perto = [s for s in livres if s['start'] - folga <= t <= s['end'] + folga]
        return min(perto, key=lambda s: min(abs(t - s['start']), abs(t - s['end'])), default=None)

    # ── utilidades ───────────────────────────────────────────────────────────
    def notify(self, msg):
        self.msg, self.msg_t = msg, time.time()

    def salvar(self):
        save_json(self.state, self.out_path, self.p1, self.p2, self.video_path, quiet=True)

    def _ponto_pendente(self, fim, extra=None):
        st = self.state
        seg = {
            'label': 'point', 'index': len(st['segments']) + 1,
            'start': round(st['mark_start'], 3), 'end': round(fim, 3),
            'duration': round(fim - st['mark_start'], 3), 'score_before': self.score.snapshot(),
        }
        if st['anteriores']:
            seg['saques_anteriores'] = list(st['anteriores'])
        if st.get('ajuste_pendente'):
            seg['ajuste_placar'] = st['ajuste_pendente']
        seg.update(extra or {})
        st['pending_seg'] = seg
        st['awaiting_winner'] = True

    def _confirmar(self, vencedor):
        """vencedor: 1 ou 2 (mesma regra do confirm_point do match_marker)."""
        st = self.state
        seg = st['pending_seg']
        game, set_ = self.score.add_point(vencedor - 1)
        seg['winner'] = vencedor
        seg['score_after'] = self.score.snapshot()
        if st['destaque']:
            seg['destaque'] = True
        st['segments'].append(seg)
        st.update(awaiting_winner=False, pending_seg=None, mark_start=None, anteriores=[],
                  ajuste_pendente=None, destaque=False)
        nome = [self.p1, self.p2][vencedor - 1]
        if set_:
            self.notify(f'SET de {nome}  ({seg["score_after"]["game_str"]})')
        elif game:
            self.notify(f'GAME de {nome}  ({seg["score_after"]["game_str"]})')
        else:
            self.notify(f'Ponto {seg["index"]}: {nome}')

    # ── estado para a interface ──────────────────────────────────────────────
    def estado(self):
        st = self.state
        ed = st['editando_placar']
        editor = None
        if ed is not None:
            alvo = ed['alvo']
            tb_em = self.score.regras.get('tb_em', 6)
            tb_modo = ed.get('tb_modo') or ('tb' if ed['games'] == [tb_em, tb_em] else None)
            editor = {
                'titulo': 'antes do próximo ponto' if alvo == 'proximo' else f'antes do ponto {alvo["index"]}',
                'campos': [texto_do_editor(ed, i) for i in range(4)], 'sel': ed['sel'],
                'tb_modo': tb_modo,
                'pode_remover': alvo != 'proximo' and bool(alvo.get('ajuste_placar')),
            }
        if st['awaiting_winner']:
            fase = 'vencedor'
        elif st.get('blooper_pendente'):
            fase = 'lance_tags' if st.get('lance_etapa') == 'tags' else 'lance'
        elif editor:
            fase = 'placar'
        elif st['mark_start'] is not None:
            fase = 'ponto'
        elif st['anteriores']:
            fase = 'entre_saques'
        else:
            fase = 'livre'
        return {
            'fase': fase, 'revisando': revisando(st),
            'segments': st['segments'], 'bloopers': st['bloopers'], 'sugestoes': self.sugestoes_livres(),
            'game_start': st['game_start'], 'mark_start': st['mark_start'],
            'anteriores': st['anteriores'], 'destaque': st['destaque'],
            'pendente': st['pending_seg'], 'blooper_inicio': st['blooper_inicio'],
            'blooper_pendente': st['blooper_pendente'], 'saque_inicio': st.get('saque_inicio'),
            'ajuste_pendente': st['ajuste_pendente'], 'editor': editor,
            'placar': self.score.snapshot(), 'n_faltas': n_faltas(st['anteriores']),
            'msg': self.msg if time.time() - self.msg_t < 4 else '', 'msg_t': self.msg_t,
            'p1': self.p1, 'p2': self.p2,
        }

    # ── tags dos lances (tecla B) ────────────────────────────────────────────
    def lance_alvo(self):
        """Lance que recebe as tags: o pendente (de quem foi?), o sob o cursor ou o último."""
        st = self.state
        if st.get('blooper_pendente') is not None:
            return st['blooper_pendente']
        t = st['pos_s']
        dentro = next((b for b in st['bloopers'] if b['start'] - 1.0 <= t <= b['end'] + 1.0), None)
        if dentro is not None:
            return dentro
        recentes = [b for b in st['bloopers'] if b['end'] <= t and t - b['end'] <= 5.0]   # acabou de fechar
        return max(recentes, key=lambda b: b['end']) if recentes else None

    def alternar_tag(self, tag, pos):
        self.state['pos_s'] = pos
        bl = self.lance_alvo()
        if bl is None:
            self.notify('O vídeo não está num lance: vá até um lance (ou marque um com B) para colocar tags')
            return
        tags = bl.setdefault('tags', [])
        if tag in tags:
            tags.remove(tag)
        else:
            tags.append(tag)
        if not tags:
            bl.pop('tags')
        if bl is not self.state.get('blooper_pendente'):
            self.salvar()
        self.notify(f"Tag '{tag}' " + ('marcada' if tag in bl.get('tags', []) else 'removida'))

    # ── teclas ───────────────────────────────────────────────────────────────
    def tecla(self, k, pos):
        """k: nome da tecla ('s', 'f', '1', 'esc', 'enter', 'up', '[', ...).
        Retorna {'pausar': bool, 'ir': segundos ou None}."""
        st, score = self.state, self.score
        st['pos_s'] = max(0.0, min(self.duracao, float(pos)))
        self._pausar, self._ir = False, None
        salvar = self.salvar

        # editor de placar (C)
        if st['editando_placar'] is not None:
            ed = st['editando_placar']
            if k == 'left':
                ed['sel'] = (ed['sel'] - 1) % 4
            elif k == 'right':
                ed['sel'] = (ed['sel'] + 1) % 4
            elif k in ('up', '+'):
                mudar_editor(ed, +1)
            elif k in ('down', '-'):
                mudar_editor(ed, -1)
            elif k in ('tb', 't'):
                alternar_tb_editor(ed)
            elif k == 'esc':
                st['editando_placar'] = None
                self.notify('Correção de placar cancelada')
            elif k == 'x' and ed['alvo'] != 'proximo' and ed['alvo'].get('ajuste_placar'):
                st['desfazer'].append(copy.deepcopy(st['segments']))
                del ed['alvo']['ajuste_placar']
                st['editando_placar'] = None
                recalcular(st, score)
                salvar()
                self.notify('Correção removida - placar recalculado')
            elif k == 'enter':
                snap = snapshot_do_editor(ed)
                st['editando_placar'] = None
                if ed['alvo'] == 'proximo':
                    st['ajuste_pendente'] = snap
                    score.restore(snap)
                    self.notify(f"Placar corrigido para games {snap['game_str']}, {snap['point_str']} - vale para o próximo ponto")
                else:
                    st['desfazer'].append(copy.deepcopy(st['segments']))
                    ed['alvo']['ajuste_placar'] = snap
                    recalcular(st, score)
                    salvar()
                    self.notify(f"Ponto {ed['alvo']['index']}: placar corrigido - seguintes recalculados")
            return self._resultado()

        # lance fechado: 1o as tags (numeros), Enter; depois de quem foi
        if st.get('blooper_pendente') is not None and st.get('lance_etapa') == 'tags':
            if k.isdigit() and 1 <= int(k) <= min(9, len(self.tags)):
                self.alternar_tag(self.tags[int(k) - 1], st['pos_s'])
            elif k == 'enter':
                st['lance_etapa'] = 'jogador'
            elif k == 'esc':
                st['blooper_pendente'] = None
                st.pop('lance_substitui', None)
                self.notify('Lance cancelado')
            return self._resultado()

        if st.get('blooper_pendente') is not None:
            if k in ('1', '2', '0', 'enter'):
                bl = dict(st['blooper_pendente'])
                if k in ('1', '2'):
                    bl['jogador'] = int(k)
                elif k == '0':
                    bl.pop('jogador', None)
                # Enter: mantém o jogador herdado do lance remarcado (ou nenhum)
                velhos = st.pop('lance_substitui', None) or []
                st['bloopers'] = [x for x in st['bloopers'] if not any(x is v for v in velhos)]
                st['bloopers'].append(bl)
                st['bloopers'].sort(key=lambda x: x['start'])
                st['blooper_pendente'] = None
                salvar()
                self.notify(('Lance remarcado' if velhos else 'Lance marcado') +
                            f' ({fmt_time(bl["start"])} - {fmt_time(bl["end"])})')
            elif k == 'esc' and self.tags:
                st['lance_etapa'] = 'tags'   # volta para as tags
            elif k == 'esc':
                st['blooper_pendente'] = None
                st.pop('lance_substitui', None)
                self.notify('Lance cancelado')
            return self._resultado()

        # quem ganhou o ponto?
        if st['awaiting_winner']:
            if k in ('1', '2'):
                st['desfazer'].append(copy.deepcopy(st['segments']))
                self._confirmar(int(k))
                recalcular(st, score)
                salvar()
            elif k == 'h':
                st['destaque'] = not st['destaque']
                self.notify('DESTAQUE marcado' if st['destaque'] else 'Destaque removido')
            elif k == 'esc':
                st['awaiting_winner'] = False
                st['pending_seg'] = None
                self.notify('Ponto cancelado')
            return self._resultado()

        if k == 'esc':
            if st['mark_start'] is not None:
                st['mark_start'] = None
                if not st['anteriores']:
                    st['destaque'] = False
                self.notify('Início cancelado')
            elif st['anteriores']:
                ult = st['anteriores'].pop()
                if not st['anteriores']:
                    st['destaque'] = False
                self.notify(f'{ult["tipo"].capitalize()} cancelada')

        elif k == 'g':
            st['game_start'] = st['pos_s']
            self.notify(f'Início do jogo marcado: {fmt_time(st["pos_s"])}')

        elif k == 's' and st['mark_start'] is None and ponto_no_cursor(st, folga=0.0) is not None:
            self.notify('Aqui já tem um ponto marcado - use [ ] para ajustar, ou E para continuar')

        elif k == 's' and st['mark_start'] is not None and any(
                sg['start'] < st['pos_s'] and sg['end'] > st['mark_start'] for sg in st['segments']):
            self.notify('O ponto encostaria em outro já marcado - ajuste o fim ou use Z')

        elif k == 's':
            if st['mark_start'] is None:
                st['mark_start'] = st['pos_s']
                qual = 'Saque seguinte do ponto' if st['anteriores'] else 'Início do ponto'
                self.notify(f'{qual} {len(st["segments"]) + 1}: {fmt_time(st["pos_s"])}')
            elif st['pos_s'] <= st['mark_start']:
                self.notify('Posição atual antes do início — avance o vídeo')
            else:
                self._pausar = True
                self._ponto_pendente(st['pos_s'])

        elif k in ('[', ']') and st['mark_start'] is None:
            antes = copy.deepcopy(st['segments'])
            ok, msg = ajustar_borda(st, score, st['pos_s'], 'start' if k == '[' else 'end', self.duracao)
            self.notify(msg)
            if ok:
                st['desfazer'].append(antes)
                salvar()

        elif k in ('1', '2') and st['mark_start'] is None and not st['anteriores'] and self._sugestao_no_cursor():
            sug = self._sugestao_no_cursor()   # aceitar a sugestão: vira ponto com as bordas que a IA achou
            st['desfazer'].append(copy.deepcopy(st['segments']))
            st['mark_start'] = sug['start']
            self._ponto_pendente(sug['end'])
            seg = st['pending_seg']
            self._confirmar(int(k))
            recalcular(st, score)
            self.sugestoes.remove(sug)
            self._gravar_sugestoes()
            salvar()
            self.notify(f'Ponto {seg["index"]}: {[self.p1, self.p2][int(k) - 1]} - se precisar, [ ] ajustam início/fim')

        elif k in ('1', '2') and st['mark_start'] is None:
            sg = ponto_no_cursor(st)
            novo = int(k)
            if sg is None:
                self.notify('Posicione o vídeo dentro do ponto para trocar o vencedor')
            elif sg['winner'] == novo:
                self.notify(f'Ponto {sg["index"]} já é de {[self.p1, self.p2][novo - 1]}')
            else:
                st['desfazer'].append(copy.deepcopy(st['segments']))
                sg['winner'] = novo
                recalcular(st, score)
                self.notify(f'Ponto {sg["index"]}: vencedor agora é {[self.p1, self.p2][novo - 1]} (placar recalculado)')
                salvar()

        elif k == 'x' and st['mark_start'] is None and st.get('blooper_inicio') is None and any(
                b['start'] <= st['pos_s'] <= b['end'] for b in st['bloopers']):
            # cursor num lance: X X apaga o lance (para apagar o ponto, saia de cima do lance)
            bl = next(b for b in st['bloopers'] if b['start'] <= st['pos_s'] <= b['end'])
            agora = time.time()
            if st.get('apagar_blooper') and st['apagar_blooper'][0] is bl and agora - st['apagar_blooper'][1] < 3.0:
                st['bloopers'].remove(bl)
                st['apagar_blooper'] = None
                salvar()
                self.notify('Lance apagado')
            else:
                st['apagar_blooper'] = (bl, agora)
                self.notify('Aperte X de novo para APAGAR este lance')

        elif k == 'x' and st['mark_start'] is None and self._sugestao_no_cursor():
            self.sugestoes.remove(self._sugestao_no_cursor())
            self._gravar_sugestoes()
            self.notify('Sugestão descartada')

        elif k == 'x' and st['mark_start'] is None:
            sg = ponto_no_cursor(st)
            agora = time.time()
            if sg is None:
                self.notify('Posicione o vídeo dentro do ponto que quer apagar')
            elif st['apagar'] and st['apagar'][0] == sg['index'] and agora - st['apagar'][1] < 3.0:
                st['desfazer'].append(copy.deepcopy(st['segments']))
                st['segments'] = [x for x in st['segments'] if x is not sg]
                st['apagar'] = None
                recalcular(st, score)
                self.notify('Ponto apagado (placar recalculado) - Z desfaz')
                salvar()
            else:
                st['apagar'] = (sg['index'], agora)
                self.notify(f'Aperte X de novo para APAGAR o ponto {sg["index"]}')

        elif k == 'b':
            t = round(st['pos_s'], 3)
            if st.get('blooper_inicio') is None:
                st['blooper_inicio'] = t
                sobre = any(x['start'] <= t <= x['end'] for x in st['bloopers'])
                self.notify('Início do lance marcado - aperte B no fim' +
                            (' (o lance antigo daqui será substituído)' if sobre else ''))
            elif t <= st['blooper_inicio'] + 0.3:
                self.notify('Avance até o fim do lance e aperte B')
            else:
                ini = st['blooper_inicio']
                # remarcar: os lances que o novo encosta saem; o novo herda as tags e o jogador deles
                velhos = [x for x in st['bloopers'] if x['start'] < t and x['end'] > ini]
                pend = {'start': ini, 'end': t}
                tags = [tg for x in velhos for tg in x.get('tags', [])]
                if tags:
                    pend['tags'] = list(dict.fromkeys(tags))
                jog = next((x['jogador'] for x in velhos if x.get('jogador')), None)
                if jog:
                    pend['jogador'] = jog
                st['blooper_pendente'] = pend
                st['lance_substitui'] = velhos
                st['lance_etapa'] = 'tags' if self.tags else 'jogador'
                st['blooper_inicio'] = None
                self._pausar = True

        elif k == 'c':
            if st['mark_start'] is not None or st['anteriores']:
                self.notify('Feche o ponto antes de corrigir o placar (ou corrija antes de abrir o próximo)')
            else:
                sg = ponto_no_cursor(st, folga=0.0) if revisando(st) else None
                self._pausar = True
                st['editando_placar'] = editor_de_placar(sg['score_before'], sg, score.regras) if sg is not None \
                    else editor_de_placar(score.snapshot(), 'proximo', score.regras)

        elif k == 'h':
            if st['mark_start'] is not None or st['anteriores']:
                st['destaque'] = not st['destaque']
                self.notify('DESTAQUE marcado' if st['destaque'] else 'Destaque removido')
            elif st['segments']:
                ultimo = (ponto_no_cursor(st) if revisando(st) else None) or st['segments'][-1]
                st['desfazer'].append(copy.deepcopy(st['segments']))
                ultimo['destaque'] = not ultimo.get('destaque', False)
                if not ultimo['destaque']:
                    del ultimo['destaque']
                self.notify(f'Ponto {ultimo["index"]}: ' + ('DESTAQUE marcado' if ultimo.get('destaque') else 'destaque removido'))
                salvar()
            else:
                self.notify('Nenhum ponto para marcar como destaque')

        elif k in ('f', 'l') and st['mark_start'] is None and not st['anteriores']:
            self._saque_na_revisao('falta' if k == 'f' else 'let')

        elif k in ('f', 'l'):
            tipo = 'falta' if k == 'f' else 'let'
            if st['mark_start'] is None:
                self.notify('Saque anterior já marcado: S no início do saque seguinte')
            elif st['pos_s'] <= st['mark_start']:
                self.notify('Posição atual antes do início — avance o vídeo')
            elif tipo == 'let' or n_faltas(st['anteriores']) == 0:
                st['anteriores'].append({'start': round(st['mark_start'], 3), 'end': round(st['pos_s'], 3), 'tipo': tipo})
                st['mark_start'] = None
                self.notify('Let - aperte S quando o saque for repetido' if tipo == 'let'
                            else 'Falta - aperte S quando começar o 2º saque')
            else:
                self._pausar = True
                self._ponto_pendente(st['pos_s'], {'saques_anteriores': list(st['anteriores']), 'dupla_falta': True})
                self.notify('Dupla falta — quem ganhou o ponto?')

        elif k == 'z' and st.get('blooper_inicio') is not None:
            st['blooper_inicio'] = None
            self.notify('Início do lance cancelado')

        elif k == 'z' and st.get('saque_inicio') is not None:
            st['saque_inicio'] = None
            self.notify('Início do saque cancelado')

        elif k == 'z':
            if st['mark_start'] is not None:
                st['mark_start'] = None
                if not st['anteriores']:
                    st['destaque'] = False
                self.notify('Início cancelado')
            elif st['anteriores']:
                ult = st['anteriores'].pop()
                st['mark_start'] = ult['start']
                self.notify(f'{ult["tipo"].capitalize()} desfeita — saque aberto de novo')
            elif st.get('ajuste_pendente'):
                st['ajuste_pendente'] = None
                recalcular(st, score)
                self.notify('Correção de placar cancelada')
            elif st['desfazer']:
                st['segments'] = st['desfazer'].pop()
                recalcular(st, score)
                salvar()
                self.notify('Última mudança desfeita')
            elif st['segments']:
                removido = st['segments'].pop()
                recalcular(st, score)
                salvar()
                self.notify(f'Ponto {removido["index"]} desfeito')

        elif k in ('n', 'p', 'e'):
            alvo = None
            eventos = sorted(lances(st) + [(s['start'], s['end'], 'Sugestão da IA') for s in self.sugestoes_livres()])
            if k == 'n':
                prox = [ev for ev in eventos if ev[0] - 1.0 > st['pos_s'] + 0.2]
                if prox:
                    alvo = prox[0][0] - 1.0
                    self.notify(prox[0][2].replace('Falha', 'Lance'))
                else:
                    self.notify('Não há próximo lance marcado (E = continuar marcando)')
            elif k == 'p':
                ant = [ev for ev in eventos if ev[0] - 1.0 < st['pos_s'] - 1.5]
                if ant:
                    alvo = ant[-1][0] - 1.0
                    self.notify(ant[-1][2].replace('Falha', 'Lance'))
                else:
                    self.notify('Não há lance anterior')
            else:
                alvo = st['segments'][-1]['end'] + 1.0 if st['segments'] else (st['game_start'] or 0.0)
                self.notify('Continuando de onde parou')
            if alvo is not None:
                self._pausar = True
                self._ir = max(0.0, min(self.duracao, alvo))

        elif k in ('fim_prox', 'fim_ant'):
            segs = sorted(st['segments'], key=lambda x: x['start'])
            janela = self.ultimo_golpe_s
            fins = [(max(sg['start'], sg['end'] - janela), sg) for sg in segs]
            alvo = None
            if k == 'fim_prox':
                prox = [(t_alvo, sg) for t_alvo, sg in fins if t_alvo > st['pos_s'] + 0.3]
                if prox:
                    alvo, sg = prox[0]
                    quem = [self.p1, self.p2][sg['winner'] - 1]
                    self.notify(f'Último golpe · Ponto {sg["index"]} (ponto de {quem})')
                else:
                    self.notify('Não há próximo ponto marcado')
            else:
                ant = [(t_alvo, sg) for t_alvo, sg in fins if t_alvo < st['pos_s'] - 1.5]
                if ant:
                    alvo, sg = ant[-1]
                    quem = [self.p1, self.p2][sg['winner'] - 1]
                    self.notify(f'Último golpe · Ponto {sg["index"]} (ponto de {quem})')
                else:
                    self.notify('Não há ponto anterior')
            if alvo is not None:
                self._pausar = True
                self._ir = max(0.0, min(self.duracao, alvo))

        return self._resultado()

    def _saque_na_revisao(self, tipo):
        """F / L num ponto já marcado (mesma regra do match_marker)."""
        st, score = self.state, self.score
        tecla = 'F' if tipo == 'falta' else 'L'
        t = round(st['pos_s'], 3)
        agora = time.time()
        sg = ponto_no_cursor(st, folga=0.0)
        ants = migrar(sg) if sg is not None else []
        if sg is not None:
            limpar_vazio(sg)
        dentro = next((a for a in ants if a['start'] <= t <= a['end']), None)
        if dentro is not None:
            if dentro['tipo'] != tipo:
                st['desfazer'].append(copy.deepcopy(st['segments']))
                dentro['tipo'] = tipo
                self.salvar()
                self.notify(f'Saque trocado para {tipo} (ponto {sg["index"]})')
            elif st.get('tirar_saque') and st['tirar_saque'][0] is dentro and agora - st['tirar_saque'][1] < 3.0:
                st['desfazer'].append(copy.deepcopy(st['segments']))
                ants.remove(dentro)
                limpar_vazio(sg)
                st['tirar_saque'] = None
                recalcular(st, score)
                self.salvar()
                self.notify(f'{tipo.capitalize()} removida do ponto {sg["index"]} - Z desfaz')
            else:
                st['tirar_saque'] = (dentro, agora)
                self.notify(f'Aperte {tecla} de novo para REMOVER este saque ({tipo})')
        elif sg is not None and tipo == 'falta' and n_faltas(ants) >= 1 and not sg.get('dupla_falta') \
                and sg['start'] + 0.3 < t < sg['end'] - 0.3:
            # já tinha uma falta: esta é a 2a -> dupla falta (igual à marcação ao vivo: o
            # 2o saque vira o corpo do ponto e o ponto acaba aqui)
            st['desfazer'].append(copy.deepcopy(st['segments']))
            sg['end'] = t
            sg['dupla_falta'] = True
            recalcular(st, score)
            self.salvar()
            quem = [self.p1, self.p2][sg['winner'] - 1]
            self.notify(f'Ponto {sg["index"]} virou DUPLA FALTA (ponto de {quem}; se for do outro, aperte 1 ou 2) - Z desfaz')
        elif sg is not None and tipo == 'falta' and sg.get('dupla_falta') and sg['start'] <= t <= sg['end']:
            self.notify(f'Ponto {sg["index"]} já é dupla falta (Z desfaz a última mudança)')
        elif sg is not None and sg['start'] + 0.3 < t < sg['end'] - 0.3:
            st['desfazer'].append(copy.deepcopy(st['segments']))
            ants.append({'start': sg['start'], 'end': t, 'tipo': tipo})
            ants.sort(key=lambda a: a['start'])
            sg['saques_anteriores'] = ants
            sg['start'] = t
            recalcular(st, score)
            self.salvar()
            self.notify(f'{tipo.capitalize()} adicionada. Agora vá ao início do saque seguinte e aperte [')
        elif st.get('saque_inicio') is None and not any(x['start'] >= t for x in st['segments']):
            self.notify('Marque o início do ponto com S antes da falta / let')
        elif st.get('saque_inicio') is None:
            st['saque_inicio'] = (t, tipo)
            self.notify(f'Início do saque ({tipo}) marcado - aperte {tecla} de novo no FIM')
        else:
            a, tipo_a = st['saque_inicio']
            st['saque_inicio'] = None
            prox = next((x for x in st['segments'] if x['start'] >= t), None)
            antes_fim = max([x['end'] for x in st['segments'] if x['end'] <= a], default=0.0)
            ocupado = [(x['start'], x['end']) for x in st['segments']] + \
                      [(q['start'], q['end']) for x in st['segments'] for q in saques_ant(x)]
            if a >= t:
                self.notify(f'O fim precisa ser depois do início - comece de novo com {tecla}')
            elif prox is None:
                self.notify('Não há ponto depois deste saque para anexar')
            elif a < antes_fim or any(i0 < t and i1 > a for i0, i1 in ocupado):
                self.notify(f'O saque encostaria em outro já marcado - comece de novo com {tecla}')
            else:
                st['desfazer'].append(copy.deepcopy(st['segments']))
                lista = migrar(prox)
                lista.append({'start': round(a, 3), 'end': t, 'tipo': tipo_a})
                lista.sort(key=lambda q: q['start'])
                recalcular(st, score)
                self.salvar()
                self.notify(f'{tipo_a.capitalize()} adicionada ao ponto {prox["index"]}')

    def _resultado(self):
        return {'estado': self.estado(), 'pausar': self._pausar, 'ir': self._ir}

    def sair(self, pos):
        self.state['pos_s'] = max(0.0, min(self.duracao, float(pos)))
        self.salvar()
