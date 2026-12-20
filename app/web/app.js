'use strict';
/* Tennis Video IA — interface (painel + marcador). Fala com o Python via window.pywebview.api. */

const $ = (s) => document.querySelector(s);
const api = () => window.pywebview.api;
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = (t) => { t = Math.max(0, t || 0); const m = Math.floor(t / 60); return `${m}:${(t - m * 60).toFixed(2).padStart(5, '0')}`; };
const fmtMin = (t) => { t = Math.round(Math.max(0, t || 0)); return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, '0')}`; };
const saques = (s) => s.saques_anteriores || (s.falta_1o_saque ? [{ ...s.falta_1o_saque, tipo: 'falta' }] : []);
const inicioPonto = (s) => Math.min(s.start, ...saques(s).map((a) => a.start));
const NOMES = ['0', '15', '30', '40'];
const QUALIDADES = [['original', 'Original · igual à câmera · ~120 MB/min', 16.0], ['alta', 'Alta · 1080p · ~70 MB/min', 9.0], ['media', 'Média · 1080p · ~25 MB/min', 3.3], ['leve', 'Leve (WhatsApp) · 720p · ~14 MB/min', 1.9]];
const ICONE_PLAY = '<svg width="20" height="20" viewBox="0 0 24 24" fill="#0D1015" aria-hidden="true"><path d="M7 4.5v15l12-7.5z"/></svg>';
const ICONE_PAUSA = '<svg width="20" height="20" viewBox="0 0 24 24" fill="#0D1015" aria-hidden="true"><rect x="6" y="5" width="4" height="14"/><rect x="14" y="5" width="4" height="14"/></svg>';

/** Placar para mostrar: {jog:[{nome, sets:[], games, pts}], sets_feitos}. */
function placarVisual(snap, p1, p2) {
  const pr = snap.pt_raw || [0, 0];
  let pts;
  if (snap.in_tiebreak) pts = [String(pr[0]), String(pr[1])];
  else if (pr[0] >= 3 && pr[1] >= 3) pts = pr[0] === pr[1] ? ['40', '40'] : pr[0] > pr[1] ? ['AD', '40'] : ['40', 'AD'];
  else pts = [NOMES[Math.min(pr[0], 3)], NOMES[Math.min(pr[1], 3)]];
  const sets = snap.sets || [];
  return [p1, p2].map((nome, i) => ({
    nome, pts: pts[i], games: (snap.games || [0, 0])[i],
    sets: sets.map((s) => ({ v: s[i], ganhou: s[i] > s[1 - i] })),
  }));
}

/* ═════════════════════════════ PAINEL ═════════════════════════════ */
const P = {
  videos: [], atual: null, tags: [], match: null, config: {}, vista: 'gerar', p1: 'Jogador 1', p2: 'Jogador 2', pulo: 5,
  preparo: null,
  g: { modo: 'todos', vencedor: 0, tags: [], usarMin: false, min: 20, usarTop: false, top: 10, usarUltGolpe: false, ultGolpe: 4, faltas: false, pre: 1, post: 2.5, qualidade: 'media', vertical: false, bola: false, semPlacar: false, separados: false },
};
const PULOS_PADRAO = [1, 2, 5, 10];
const fmtPulo = (s) => `${String(s).replace('.', ',')} s`;
const REGRAS_PADRAO = { games_set: 6, tb_em: 6, tb_pts: 7, super_tb: false, super_tb_pts: 10 };
const FORMATOS_PLACAR = [
  ['padrao', 'Sets de 6 (TB 7)', { games_set: 6, tb_em: 6, tb_pts: 7, super_tb: false, super_tb_pts: 10 }],
  ['super_tb', '2 sets + Super TB 10', { games_set: 6, tb_em: 6, tb_pts: 7, super_tb: true, super_tb_pts: 10 }],
  ['set8', 'Set de 8 (TB 8-8)', { games_set: 8, tb_em: 8, tb_pts: 7, super_tb: false, super_tb_pts: 10 }],
  ['custom', 'Personalizado', null],
];
const regrasAtuais = () => ({ ...REGRAS_PADRAO, ...(P.config?.regras || P.match?.regras || {}) });
function presetDasRegras(r) {
  for (const [id, , base] of FORMATOS_PLACAR) {
    if (base && Object.keys(base).every((k) => Boolean(r[k]) === Boolean(base[k]) && +r[k] === +base[k])) return id;
  }
  return 'custom';
}
async function salvarRegras(novas) {
  if (!P.atual) return;
  const r = await api().salvar_regras(P.atual, novas);
  if (r && r.erro) return alert(r.erro);
  P.config = { ...(P.config || {}), regras: r.regras };
  if (r.match) P.match = r.match;
  desenharTudo();
}

async function iniciar() {
  const r = await api().inicio();
  P.videos = r.videos; P.tags = r.tags; P.atalhos = { ...PADRAO_ATALHOS, ...(r.atalhos || {}) };
  P.g.ultGolpe = +(r.ultimo_golpe_s || 4);
  P.pulo = +(r.pulo_s || 5);
  P.filtros = r.filtros || []; P.g.filtro = r.filtro || 'natural';
  P.pasta = r.pasta; P.semPasta = !!r.sem_pasta;
  $('#trocar-pasta').title = `Pasta dos vídeos: ${r.pasta}`;
  $('#jogo').innerHTML = P.videos.map((v) => `<option value="${esc(v.caminho)}">${esc(v.nome)}</option>`).join('');
  document.querySelectorAll('nav button').forEach((b) => b.addEventListener('click', () => { P.vista = b.dataset.vista; desenharVista(); }));
  $('#jogo').addEventListener('change', () => carregar($('#jogo').value));
  $('#outro').addEventListener('click', async () => {
    const v = await api().escolher_video();
    if (!v) return;
    if (!P.videos.some((x) => x.caminho === v)) {
      P.videos.push({ caminho: v, nome: v.split(/[\\/]/).pop() });
      $('#jogo').insertAdjacentHTML('beforeend', `<option value="${esc(v)}">${esc(v.split(/[\\/]/).pop())}</option>`);
    }
    carregar(v);
  });
  $('#pasta').addEventListener('click', async () => {
    const r2 = await api().abrir_pasta(P.atual);
    if (r2 && r2.erro) alert(r2.erro);
  });
  $('#trocar-pasta').addEventListener('click', trocarPasta);
  $('#gerados').addEventListener('click', async () => {
    const r2 = await api().abrir_gerados(P.atual);
    if (r2 && r2.erro) alert(r2.erro);
  });
  $('#estat').addEventListener('click', async () => {
    if (!P.match) return alert('Marque os pontos deste jogo antes.');
    const r2 = await api().estatisticas(P.atual);
    if (r2 && r2.erro) alert(r2.erro); else P.abrirAoTerminar = true;
  });
  P.canal = r.canal;
  $('#canal').classList.toggle('oculto', !P.canal);
  $('#canal').addEventListener('click', abrirCanal);
  $('#tarefa-parar').addEventListener('click', () => api().parar());
  $('#tarefa-abrir').addEventListener('click', () => api().abrir_arquivo(P.saidaTarefa));
  $('#tarefa-pasta').addEventListener('click', () => api().mostrar_na_pasta(P.saidaTarefa));
  $('#tarefa-log').addEventListener('click', () => { const c = $('#log-caixa'); c.open = true; c.scrollIntoView({ behavior: 'smooth' }); });
  setInterval(vigiarTarefa, 600);
  if (r.atual) await carregar(r.atual); else desenharTudo();
}

/** Pergunta onde estão os vídeos; com a pasta nova, recarrega a lista de jogos. */
async function trocarPasta() {
  const nova = await api().escolher_pasta();
  if (nova) location.reload();
}

async function carregar(video) {
  P.atual = video;
  $('#jogo').value = video;
  const r = await api().carregar(video);
  P.match = r.match || null;
  P.config = r.config || {};
  P.formatoCustom = false;
  if (P.match && P.match.players) { P.p1 = P.match.players.p1 || P.p1; P.p2 = P.match.players.p2 || P.p2; }
  P.g.tags = P.g.tags.filter((t) => tagsDisponiveis().includes(t));
  desenharTudo();
}

function desenharTudo() { desenharResumo(); desenharVista(); }

function desenharResumo() {
  const el = $('#resumo');
  if (!P.atual) {
    el.innerHTML = `<span class="fraco">${P.semPasta ? `A pasta dos vídeos não foi encontrada: <span class="mono">${esc(P.pasta)}</span>`
      : `Nenhum vídeo em <span class="mono">${esc(P.pasta || '')}</span>.`}</span>
      <button class="bt primario" id="resumo-pasta">Escolher a pasta dos vídeos…</button>`;
    $('#resumo-pasta').onclick = trocarPasta;
    return;
  }
  if (!P.match || !(P.match.segments || []).length) { el.innerHTML = '<span class="fraco">Ainda sem pontos marcados neste vídeo. Abra o marcador para começar.</span>'; return; }
  const segs = P.match.segments;
  const ult = segs[segs.length - 1].score_after;
  const sets = (ult.sets || []).slice();
  if ((ult.games || [0, 0]).some((g) => g > 0)) sets.push(ult.games);
  const lin = (i, nome, cor) => `<span class="ponto-cor" style="background:${cor}"></span><span class="nome">${esc(nome)}</span>` +
    sets.map((s) => `<span class="s ${s[i] > s[1 - i] ? 'ganhou' : ''}">${s[i]}</span>`).join('') + '<span></span>';
  const faltas = segs.reduce((n, s) => n + saques(s).filter((a) => a.tipo === 'falta').length, 0);
  const lets = segs.reduce((n, s) => n + saques(s).filter((a) => a.tipo === 'let').length, 0);
  const nums = [[segs.length, 'pontos'], [faltas, 'faltas'], [lets, 'lets'], [segs.filter((s) => s.destaque).length, 'destaques'],
    [(P.match.bloopers || []).length, 'lances (B)'], [fmtMin(segs[segs.length - 1].end), 'marcado até']];
  el.innerHTML = `<div class="placar-grande" style="--sets:${sets.length}">${lin(0, P.p1, 'var(--p1)')}${lin(1, P.p2, 'var(--p2)')}</div>
    <div style="width:1px;align-self:stretch;background:#262D38"></div>
    <div class="numeros">${nums.map(([v, l]) => `<div><b>${v}</b><span>${l}</span></div>`).join('')}</div>`;
}

function desenharVista() {
  document.querySelectorAll('nav button').forEach((b) => b.classList.toggle('on', b.dataset.vista === P.vista));
  ({ gerar: vistaGerar, marcar: vistaMarcar, tags: vistaTags, ia: vistaIA })[P.vista]();
}

/* ── Gerar vídeo ─────────────────────────────────────────────────────── */
function tagsDisponiveis() {
  const nos = (P.match?.bloopers || []).flatMap((b) => b.tags || []);
  return [...P.tags, ...[...new Set(nos)].filter((t) => !P.tags.includes(t))];
}

function filtrados() {
  if (!P.match) return [];
  const g = P.g;
  let segs = g.modo === 'falhas' ? (P.match.bloopers || []).map((b, i) => ({ ...b, index: i + 1, winner: b.jogador, lance: true }))
    : (P.match.segments || []).slice();
  if (g.modo === 'destaques') segs = segs.filter((s) => s.destaque);
  if (g.modo === 'falhas' && g.tags.length) segs = segs.filter((s) => (s.tags || []).some((t) => g.tags.includes(t)));
  if (g.vencedor) segs = segs.filter((s) => s.winner === g.vencedor);
  if (g.usarMin) segs = segs.filter((s) => s.end - s.start >= +g.min);
  if (g.usarTop) segs = segs.slice().sort((a, b) => (b.end - b.start) - (a.end - a.start)).slice(0, +g.top).sort((a, b) => a.start - b.start);
  return segs;
}

function nomeSaida() {
  const g = P.g, partes = [];
  if (g.vencedor) partes.push((g.vencedor === 1 ? P.p1 : P.p2).replace(/\W+/g, '') || `jogador${g.vencedor}`);
  if (g.modo === 'destaques') partes.push('melhores');
  if (g.modo === 'falhas') { partes.push('lances'); g.tags.forEach((t) => partes.push(t.replace(/[^\p{L}\p{N}_]+/gu, '') || 'tag')); }
  if (g.usarMin) partes.push(`min${g.min}s`);
  if (g.usarTop) partes.push(`top${g.top}`);
  if (g.usarUltGolpe && g.modo !== 'falhas') partes.push(`ult${String(g.ultGolpe).replace('.', 'p')}s`);
  if (!partes.length) partes.push('highlights');
  if (g.vertical) partes.push(g.bola ? 'vertical_bola' : 'vertical');
  if (g.semPlacar) partes.push('semplacar');
  if (g.filtro && g.filtro !== 'natural') partes.push(g.filtro);
  const jogo = P.atual.split(/[\\/]/).pop().replace(/\.[^.]+$/, '');
  const grupo = g.modo === 'falhas' ? (g.tags.map((t) => t.replace(/[<>:"/\\|?*]+/g, '').trim()).filter(Boolean).join(', ') || 'lances')
    : g.modo === 'destaques' ? 'melhores' : 'pontos';
  return `Gerados › ${jogo} › ${grupo} › ${partes.join('_') || 'highlights'}${g.separados ? '' : '.mp4'}`;
}

function vistaGerar() {
  const g = P.g, segs = filtrados();
  const mbps = QUALIDADES.find((q) => q[0] === g.qualidade)[2];
  const lance = g.modo === 'falhas';
  const ultGolpe = g.usarUltGolpe && !lance;
  let total = segs.reduce((n, s) => {
    const dur = s.end - s.start;
    return n + (ultGolpe && dur > g.ultGolpe ? g.ultGolpe + g.post : dur + g.pre + g.post);
  }, 0);
  if (g.faltas && !lance && !ultGolpe) total += segs.reduce((n, s) => n + saques(s).reduce((m, a) => m + a.end - a.start + g.pre + 0.5, 0), 0);
  const tags = tagsDisponiveis();
  const contagem = (t) => (P.match?.bloopers || []).filter((b) => (b.tags || []).includes(t)).length;
  const giros = P.config.giros || [];
  const giroTxt = giros.length ? `${giros.length} ângulos por trecho` : `${(+(P.config.girar || 0)).toFixed(1).replace('.', ',')}°`;
  const seg = (lista, atual, campo) => `<div class="seg" role="group">${lista.map(([v, l]) =>
    `<button class="${atual === v ? 'on' : ''}" data-${campo}="${v}">${esc(l)}</button>`).join('')}</div>`;
  const itens = segs.slice(0, 60).map((s) => {
    const cor = s.winner === 1 ? 'var(--p1)' : s.winner === 2 ? 'var(--p2)' : 'var(--fraco)';
    const quem = s.winner === 1 ? P.p1 : s.winner === 2 ? P.p2 : 'sem jogador';
    const desc = lance ? `lance de ${quem}` : `${quem} · ${s.score_before?.point_str ?? ''} → ${s.score_after?.point_str ?? ''}`;
    const etqs = [...(s.destaque ? ['destaque'] : []), ...(s.tags || [])].map((t) => `<span class="etq">${esc(t)}</span>`).join(' ');
    return `<div class="item"><span class="mono fraco">#${s.index}</span><span class="mono">${fmtMin(ultGolpe ? Math.max(s.start, s.end - g.ultGolpe) : s.start)}</span>
      <div style="display:flex;flex-direction:column;gap:4px;min-width:0"><span style="display:flex;gap:8px;align-items:center"><span class="ponto-cor" style="background:${cor}"></span>${esc(desc)}</span>${etqs ? `<span>${etqs}</span>` : ''}</div>
      <span class="mono fraco">${(ultGolpe ? Math.min(s.end - s.start, g.ultGolpe) : s.end - s.start).toFixed(1)}s</span></div>`;
  }).join('');
  $('#vista').innerHTML = `<div class="colunas">
    <section class="cartao filtros">
      <h2>O que entra no vídeo</h2>
      <div class="grupo"><span class="rotulo">Conteúdo</span>${seg([['todos', 'Todos os pontos'], ['destaques', 'Só destaques (H)'], ['falhas', 'Só lances (B)']], g.modo, 'modo')}</div>
      ${lance ? `<div class="grupo"><span class="rotulo">Tags dos lances <span style="text-transform:none;letter-spacing:0">· ${g.tags.length ? 'entra o lance que tiver qualquer uma' : 'nenhuma marcada = todos os lances'}</span></span>
        <div class="chips">${tags.length ? tags.map((t) => `<button class="chip ${g.tags.includes(t) ? 'on' : ''}" data-tag="${esc(t)}">${esc(t)} <span class="n">${contagem(t)}</span></button>`).join('')
          : '<span class="fraco">Crie suas tags em Minhas tags e marque nos lances com T no marcador.</span>'}</div></div>` : ''}
      <div class="grupo"><span class="rotulo">${lance ? 'Lance de' : 'Pontos ganhos por'}</span>${seg([[0, 'Os dois'], [1, P.p1], [2, P.p2]], g.vencedor, 'venc')}</div>
      <div class="grupo"><span class="rotulo">Saída</span>${seg([['um', 'Um vídeo só'], ['varios', lance ? 'Um vídeo por lance' : 'Um vídeo por ponto']], g.separados ? 'varios' : 'um', 'saida')}</div>
      <div class="grupo"><span class="rotulo">Formato</span>${seg([['h', 'Horizontal (16:9)'], ['v', 'Vertical · segue o jogador'], ['b', 'Vertical · segue a bola (mais lento)']], !g.vertical ? 'h' : g.bola ? 'b' : 'v', 'fmt')}</div>
      <div class="grupo"><span class="rotulo">Cor</span><div class="filtros-cor" role="group" aria-label="Filtro de cor">
        ${(P.filtros || []).map((f) => `<button class="filtro-cor ${g.filtro === f.id ? 'on' : ''}" data-filtro="${f.id}" aria-pressed="${g.filtro === f.id}">
          <span class="amostra">${P.previaCor?.video === P.atual && P.previaCor.imagens?.[f.id] ? `<img src="${P.previaCor.imagens[f.id]}" alt="">` : ''}</span><span>${esc(f.nome)}</span></button>`).join('')}
      </div></div>
      <div class="duas">
        <div class="caixa"><input type="checkbox" id="g-umin" ${g.usarMin ? 'checked' : ''}><label for="g-umin">Duração mínima</label><input type="number" id="g-min" min="1" max="120" value="${g.min}" aria-label="Segundos"><span class="fraco">s</span></div>
        <div class="caixa"><input type="checkbox" id="g-utop" ${g.usarTop ? 'checked' : ''}><label for="g-utop">Só os mais longos</label><input type="number" id="g-top" min="1" max="500" value="${g.top}" aria-label="Quantidade"></div>
      </div>
      ${lance ? '' : `<div class="caixa"><input type="checkbox" id="g-uult" ${g.usarUltGolpe ? 'checked' : ''}><label for="g-uult">Só o último golpe (últimos</label><input type="number" id="g-ult" step="0.5" min="1" max="20" value="${g.ultGolpe}" aria-label="Segundos do último golpe"><span class="fraco">s de cada ponto)</span></div>`}
      <details ${P.ajustesAbertos ? 'open' : ''} id="g-ajustes"><summary>Ajustes do vídeo</summary>
        <div class="duas" style="margin-top:14px">
          <div class="campo"><label for="g-q">Qualidade</label><select id="g-q">${QUALIDADES.map(([v, l]) => `<option value="${v}" ${v === g.qualidade ? 'selected' : ''}>${l}</option>`).join('')}</select></div>
          <div class="campo"><label for="g-saque">Quem saca no começo do vídeo (bolinha no placar)</label><select id="g-saque">
            <option value="0">Não mostrar</option><option value="1" ${P.config.saque_inicio === 1 ? 'selected' : ''}>${esc(P.p1)}</option><option value="2" ${P.config.saque_inicio === 2 ? 'selected' : ''}>${esc(P.p2)}</option></select></div>
          <div class="campo"><span>Margem antes / depois (s)</span><div style="display:flex;gap:8px;align-items:center">
            <input type="number" id="g-pre" step="0.5" min="0" max="10" value="${g.pre}" style="width:72px" aria-label="Margem antes">
            <input type="number" id="g-post" step="0.5" min="0" max="10" value="${g.post}" style="width:72px" aria-label="Margem depois"></div></div>
          <div class="campo"><span>Câmera</span><div style="display:flex;gap:8px;align-items:center"><span class="mono">${giroTxt}</span><button class="bt" id="g-giro" style="min-height:40px">Endireitar…</button></div></div>
          <label style="display:flex;gap:10px;align-items:center;grid-column:span 2"><input type="checkbox" id="g-placar" ${g.semPlacar ? '' : 'checked'}>Mostrar o placar no vídeo</label>
          ${lance || ultGolpe ? '' : `<label style="display:flex;gap:10px;align-items:center;grid-column:span 2"><input type="checkbox" id="g-faltas" ${g.faltas ? 'checked' : ''}>Incluir os saques anteriores (faltas e lets) antes do ponto</label>`}
        </div></details>
    </section>
    <section class="previa">
      <div class="cartao" style="display:flex;flex-direction:column;gap:18px">
        <span class="rotulo">Prévia</span>
        <div class="num"><div><b class="acento">${segs.length}</b><span>${lance ? 'lances' : 'pontos'}</span></div>
          <div><b>${segs.length ? fmtMin(total) : '0:00'}</b><span>duração</span></div>
          <div><b>${segs.length ? '~' + Math.round(total * (mbps + 0.13) / 8) + ' MB' : '—'}</b><span>tamanho aprox.</span></div></div>
        ${P.atual ? `<div class="campo"><span>${g.separados ? `Pasta (um vídeo por ${lance ? 'lance' : 'ponto'})` : 'Arquivo'}</span><div class="arquivo">${esc(nomeSaida())}</div></div>` : ''}
        <button class="bt primario grande" id="g-gerar" ${segs.length ? '' : 'disabled'}>${ICONE_PLAY} Gerar vídeo</button>
      </div>
      <div class="cartao lista" style="padding:8px 0"><div class="cab"><b>${lance ? 'Lances' : 'Pontos'} que entram</b><span class="fraco" style="font-size:12px">${segs.length > 60 ? 'mostrando 60 de ' + segs.length : segs.length}</span></div>
        ${itens || `<div class="vazio">${P.match ? 'Nenhum passa por esse filtro.' : 'Marque os pontos antes de gerar o vídeo.'}</div>`}</div>
    </section></div>`;

  const V = $('#vista');
  V.querySelectorAll('[data-modo]').forEach((b) => b.onclick = () => { g.modo = b.dataset.modo; vistaGerar(); });
  V.querySelectorAll('[data-saida]').forEach((b) => b.onclick = () => { g.separados = b.dataset.saida === 'varios'; vistaGerar(); });
  V.querySelectorAll('[data-fmt]').forEach((b) => b.onclick = async () => {
    if (b.dataset.fmt !== 'h') {
      const x = P.extraVertical || (P.extraVertical = await api().extra_vertical());
      if (x && !x.instalado) {
        if (confirm(`O vídeo vertical usa uma IA que acha o jogador e a bola na imagem. Ela é um pacote extra de ${x.tamanho} `
          + `(${x.nvidia ? 'versão para a sua placa NVIDIA' : 'versão para o processador: funciona, mas é bem mais lenta'}).

`
          + 'Baixar agora? O andamento aparece no quadro Tarefa; depois é só escolher o vertical de novo.')) {
          const r = await api().instalar_extra_vertical();
          if (r && r.erro) alert(r.erro);
          P.extraVertical = null;
        }
        return;
      }
    }
    g.vertical = b.dataset.fmt !== 'h'; g.bola = b.dataset.fmt === 'b'; vistaGerar();
  });
  V.querySelectorAll('[data-filtro]').forEach((b) => b.onclick = () => { g.filtro = b.dataset.filtro; api().salvar_filtro(g.filtro); vistaGerar(); });
  carregarPreviaCor();
  V.querySelectorAll('[data-venc]').forEach((b) => b.onclick = () => { g.vencedor = +b.dataset.venc; vistaGerar(); });
  V.querySelectorAll('[data-tag]').forEach((b) => b.onclick = () => {
    const t = b.dataset.tag; g.tags = g.tags.includes(t) ? g.tags.filter((x) => x !== t) : [...g.tags, t]; vistaGerar();
  });
  const liga = (id, fn) => { const e = $(id); if (e) e.onchange = () => { fn(e); vistaGerar(); }; };
  liga('#g-umin', (e) => g.usarMin = e.checked); liga('#g-min', (e) => g.min = Math.max(1, +e.value || 20));
  liga('#g-utop', (e) => g.usarTop = e.checked); liga('#g-top', (e) => g.top = Math.max(1, +e.value || 10));
  liga('#g-uult', (e) => g.usarUltGolpe = e.checked);
  liga('#g-ult', (e) => { g.ultGolpe = Math.max(1, Math.min(20, +e.value || 4)); api().salvar_ultimo_golpe(g.ultGolpe); });
  liga('#g-q', (e) => g.qualidade = e.value); liga('#g-pre', (e) => g.pre = Math.max(0, +e.value || 0));
  liga('#g-post', (e) => g.post = Math.max(0, +e.value || 0)); liga('#g-faltas', (e) => g.faltas = e.checked);
  liga('#g-placar', (e) => g.semPlacar = !e.checked);
  liga('#g-saque', async (e) => { P.config = await api().salvar_config_video(P.atual, { saque_inicio: +e.value || null, primeiro_saque: null }); });
  $('#g-ajustes').ontoggle = (e) => { P.ajustesAbertos = e.target.open; };
  $('#g-giro').onclick = abrirGiro;
  $('#g-gerar').onclick = () => gerar(false);
}

async function carregarPreviaCor() {
  const video = P.atual;
  if (!video || P.previaCor?.video === video) return;
  P.previaCor = { video, imagens: null };
  const r = await api().previa_filtros(video);
  if (P.previaCor.video !== video) return;
  P.previaCor.imagens = r && r.imagens;
  if (P.vista === 'gerar' && P.previaCor.imagens) {
    document.querySelectorAll('[data-filtro] .amostra').forEach((m) => {
      const src = P.previaCor.imagens[m.parentElement.dataset.filtro];
      if (src) m.innerHTML = `<img src="${src}" alt="">`;
    });
  }
}

async function gerar(substituir) {
  const g = P.g;
  const o = { modo: g.modo, tags: g.modo === 'falhas' ? g.tags : [], vencedor: g.vencedor, nome_vencedor: g.vencedor === 1 ? P.p1 : P.p2,
    min: g.usarMin ? +g.min : 0, top: g.usarTop ? +g.top : 0, ultimo_golpe: g.usarUltGolpe && g.modo !== 'falhas' ? +g.ultGolpe : 0,
    faltas: g.faltas && g.modo !== 'falhas' && !g.usarUltGolpe, pre: g.pre, post: g.post,
    qualidade: g.qualidade, vertical: g.vertical, seguir_bola: g.vertical && g.bola, separados: g.separados, sem_placar: g.semPlacar, filtro: g.filtro, substituir };
  const r = await api().gerar(P.atual, o);
  if (r && r.existe) { if (confirm(`${r.existe} já existe. Substituir?`)) gerar(true); return; }
  if (r && r.erro) alert(r.erro);
}

async function vigiarTarefa() {
  const t = await api().tarefa_status();
  if (!t) return;
  if (t.novas.length) {
    const log = $('#log');
    log.textContent += t.novas.join('\n') + '\n';
    log.scrollTop = log.scrollHeight;
  }
  const estado = !t.fim ? 'rodando' : t.ok ? 'pronto' : t.parado ? 'parado' : 'erro';
  const pronto = { 'Gerando vídeo': 'Vídeo pronto', 'Estatísticas': 'Estatísticas prontas', 'Treinando a IA': 'IA treinada',
    'Detectando pontos': 'Detecção pronta', 'Enviando pro canal': 'Enviado pro canal' }[t.titulo] || 'Concluído';
  $('#tarefa').dataset.estado = estado;
  $('#tarefa-estado').textContent = { rodando: 'rodando', pronto: 'pronto', erro: 'erro', parado: 'parado' }[estado];
  $('#tarefa-titulo').textContent = { rodando: t.titulo, pronto, erro: 'Não deu certo', parado: 'Interrompido' }[estado];
  $('#tarefa-nome').textContent = t.nome || '';
  $('#tarefa-nome').title = t.nome || '';
  // barra: proporcional quando o gerador diz em que clipe está; senão, animação de "trabalhando"
  const f = t.fracao;
  $('#tarefa-barra-caixa').classList.toggle('indeterminada', estado === 'rodando' && f === null);
  $('#tarefa-barra').style.width = estado === 'pronto' ? '100%' : f !== null ? `${Math.max(2, f * 100)}%` : '0';
  $('#tarefa-pct').textContent = estado === 'rodando' && f !== null ? `${Math.round(f * 100)}%` : '';
  let sub;
  if (estado === 'rodando') {
    const [i, n] = t.item || [0, 0];
    const etapa = t.etapa ? `${t.etapa}…` : t.juntando ? 'Juntando os clipes…' : n ? `${t.rotulo ? t.rotulo[0].toUpperCase() + t.rotulo.slice(1) : 'Clipe'} ${i} de ${n}` : 'Trabalhando…';
    const resta = f !== null && f > 0.04 && !t.juntando && !t.etapa ? ` · faltam ~${fmtMin(t.decorrido * (1 - f) / f)}` : '';
    sub = etapa + resta;
  } else if (estado === 'pronto') sub = t.resumo || `em ${fmtMin(t.decorrido)}`;
  else if (estado === 'parado') sub = 'Você parou a tarefa.';
  else sub = t.erro || 'Veja o log para entender o erro.';
  $('#tarefa-sub').textContent = sub;
  P.saidaTarefa = t.saida;
  $('#tarefa-parar').classList.toggle('oculto', estado !== 'rodando');
  $('#tarefa-abrir').classList.toggle('oculto', !(estado === 'pronto' && t.saida));
  $('#tarefa-abrir').textContent = t.titulo === 'Gerando vídeo' ? 'Abrir vídeo' : 'Abrir';
  $('#tarefa-pasta').classList.toggle('oculto', !(estado === 'pronto' && t.saida));
  $('#tarefa-log').classList.toggle('oculto', estado !== 'erro');
  if (estado === 'pronto' && t.saida && P.abrirAoTerminar) { P.abrirAoTerminar = false; api().abrir_arquivo(t.saida); }
}

/* ── Enviar pro canal (Creator + Google Drive) ──────────────────────── */
async function abrirCanal() {
  if (!P.match) return alert('Marque este jogo antes de enviar.');
  P.canal = await api().canal_status();
  if (!P.canal) return;
  const n = (P.match.bloopers || []).length, logado = P.canal.email;
  const lances = n ? `<b>${n} ${n === 1 ? 'lance' : 'lances'}</b> (B) ${n === 1 ? 'vira cena' : 'viram cenas'} no Creator, com foto` : 'Nenhum lance (B) marcado: nenhuma cena nova no Creator';
  $('#modal').innerHTML = `<div class="fundo-modal"><form class="cartao modal canal" id="c-form">
    <h2>Enviar pro canal</h2>
    <span class="mono fraco">${esc(P.atual.split(/[\\/]/).pop())}</span>
    <ul><li>${lances}</li><li>O vídeo e a marcação vão para a pasta <b>${esc(P.canal.pasta)}</b> do Google Drive</li></ul>
    <span class="fraco">Se já enviou este jogo, só vai o que mudou. Nada é apagado do PC.</span>
    ${logado ? `<span class="fraco">Creator: ${esc(logado)} · <button type="button" class="link" id="c-trocar">trocar de conta</button></span>` : `
    <div class="campo"><label for="c-email">E-mail do Creator</label><input type="email" id="c-email" autocomplete="username" required></div>
    <div class="campo"><label for="c-senha">Senha</label><input type="password" id="c-senha" autocomplete="current-password" required></div>
    <span class="fraco">Só na primeira vez. A senha não fica guardada.</span>`}
    <span class="erro-form" id="c-erro" role="alert"></span>
    <div style="display:flex;gap:8px"><button class="bt primario" id="c-ok">${logado ? 'Enviar' : 'Entrar e enviar'}</button>
      <button type="button" class="bt" id="c-fechar">Cancelar</button></div>
  </form></div>`;
  const fechar = () => { $('#modal').innerHTML = ''; };
  $('#c-fechar').onclick = fechar;
  if (logado) { $('#c-ok').focus(); $('#c-trocar').onclick = async () => { await api().canal_sair(); abrirCanal(); }; } else $('#c-email').focus();
  $('#c-form').onsubmit = async (e) => {
    e.preventDefault();
    const erro = (m) => { $('#c-erro').textContent = m; $('#c-ok').disabled = false; };
    erro(''); $('#c-ok').disabled = true;
    if (!logado) {
      const r = await api().canal_entrar($('#c-email').value, $('#c-senha').value);
      if (r.erro) return erro(r.erro);
    }
    const r = await api().enviar_canal(P.atual);
    if (r && r.erro) return erro(r.erro);
    fechar();
  };
}

/* ── Endireitar a câmera ─────────────────────────────────────────────── */
async function abrirGiro() {
  const segs = (P.match?.segments || []).slice().sort((a, b) => a.start - b.start);
  if (!segs.length) return alert('Marque os pontos antes: a prévia navega por eles.');
  const url = await api().servir(P.atual);
  if (!url) return alert('Este vídeo ainda está sendo preparado. Abra o marcador uma vez e tente de novo.');
  const giros = Object.fromEntries((P.config.giros || []).map(([d, g]) => [+d, +g]));
  let i = 0, ang = 0;
  const angDe = (idx) => { let g = +(P.config.girar || 0); Object.keys(giros).map(Number).sort((a, b) => a - b).forEach((d) => { if (idx >= d) g = giros[d]; }); return g; };
  $('#modal').innerHTML = `<div class="fundo-modal"><div class="cartao modal">
    <h2>Endireitar a câmera</h2>
    <div class="giro-video"><video id="gv" src="${url}" muted preload="auto"></video><div class="grade"></div></div>
    <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
      <button class="bt" data-n="-10">◀◀ 10</button><button class="bt" data-n="-1">◀ ponto</button>
      <b id="gtxt" style="flex:1;text-align:center"></b>
      <button class="bt" data-n="1">ponto ▶</button><button class="bt" data-n="10">10 ▶▶</button></div>
    <input type="range" id="gr" min="-15" max="15" step="0.1" aria-label="Ângulo">
    <span class="fraco">Alinhe a rede ou a linha de fundo com as guias. Se a câmera mudou no meio do jogo, ajuste em cada trecho.</span>
    <span id="glista" style="color:#8FB8FF"></span>
    <div style="display:flex;gap:8px;flex-wrap:wrap">
      <button class="bt primario" id="g-daqui">Usar a partir deste ponto</button><button class="bt" id="g-todo">Usar no jogo todo</button>
      <button class="bt" id="g-tirar">Tirar o ângulo deste ponto</button><button class="bt" id="g-fechar" style="margin-left:auto">Fechar</button></div>
  </div></div>`;
  const gv = $('#gv'), gr = $('#gr');
  const desenhar = () => {
    const r = Math.abs(ang) * Math.PI / 180, w = 16, h = 9;
    const zoom = Math.max((w * Math.cos(r) + h * Math.sin(r)) / w, (w * Math.sin(r) + h * Math.cos(r)) / h);
    gv.style.transform = `rotate(${-ang}deg) scale(${zoom})`;
    $('#gtxt').textContent = `Ponto ${segs[i].index} de ${segs[segs.length - 1].index} (${fmtMin(segs[i].start)})   ${ang >= 0 ? '+' : ''}${ang.toFixed(1)}°`;
    const ks = Object.keys(giros).map(Number).sort((a, b) => a - b);
    $('#glista').textContent = ks.length ? 'Ângulos definidos: ' + ks.map((d) => `do ponto ${d} em diante: ${giros[d] >= 0 ? '+' : ''}${giros[d].toFixed(1)}°`).join('  |  ')
      : `Um ângulo só para o jogo todo: ${(+(P.config.girar || 0)).toFixed(1)}°`;
  };
  const ir = (k) => { i = Math.max(0, Math.min(segs.length - 1, k)); gv.currentTime = segs[i].start + 1; ang = Math.round(angDe(segs[i].index) * 10) / 10; gr.value = ang; desenhar(); };
  const salvar = async (extra) => { P.config = await api().salvar_config_video(P.atual, { giros: Object.keys(giros).map(Number).sort((a, b) => a - b).map((d) => [d, giros[d]]), ...extra }); desenhar(); };
  document.querySelectorAll('[data-n]').forEach((b) => b.onclick = () => ir(i + +b.dataset.n));
  gr.oninput = () => { ang = Math.round(+gr.value * 10) / 10; desenhar(); };
  $('#g-daqui').onclick = () => { giros[segs[i].index] = ang; salvar({}); };
  $('#g-todo').onclick = () => { Object.keys(giros).forEach((k) => delete giros[k]); salvar({ girar: ang }); };
  $('#g-tirar').onclick = () => { delete giros[segs[i].index]; salvar({}).then(() => ir(i)); };
  $('#g-fechar').onclick = () => { $('#modal').innerHTML = ''; vistaGerar(); };
  gv.addEventListener('loadedmetadata', () => ir(0), { once: true });
}

/* ── Marcar / Tags / IA ──────────────────────────────────────────────── */
/* Atalhos do marcador: [ação, descrição, tecla padrão]. A ação é o que o Python recebe
   (ou o que a tela faz sozinha: tocar, pular, velocidade...); a tecla o usuário pode trocar. */
const ACOES = [
  ['s', 'Começar / fechar o ponto', 's'], ['f', 'Falta no saque', 'f'], ['l', 'Let', 'l'], ['h', 'Destaque do ponto', 'h'],
  ['b', 'Lance: início / fim', 'b'], ['t', 'Tags do lance (+ número)', 't'], ['c', 'Corrigir placar', 'c'], ['z', 'Desfazer', 'z'],
  ['x', 'Apagar lance / ponto (2 vezes)', 'x'], ['g', 'Início do jogo', 'g'], ['e', 'Voltar a marcar', 'e'], ['ir', 'Ir para ponto / tempo / lance', 'i'],
  ['n', 'Próximo lance', 'n'], ['p', 'Lance anterior', 'p'],
  ['fim_prox', 'Último golpe (próximo ponto)', 'u'], ['fim_ant', 'Último golpe (ponto anterior)', 'y'],
  ['[', 'Início do ponto aqui (revisão)', '['], [']', 'Fim do ponto aqui (revisão)', ']'],
  ['play', 'Tocar / pausar', ' '], ['voltar', 'Voltar (pulo)', 'a'], ['avancar', 'Avançar (pulo)', 'd'], ['quadro-', 'Quadro anterior', ','],
  ['quadro+', 'Próximo quadro', '.'], ['vel-', 'Mais devagar', '-'], ['vel+', 'Mais rápido', '+'], ['sair', 'Salvar e voltar ao painel', 'q'],
  ['nova', 'Nova tag (ao fechar um lance)', 'n'],
];
const PADRAO_ATALHOS = Object.fromEntries(ACOES.map(([id, , k]) => [id, k]));
const TECLAS_FIXAS = ['enter', 'escape', 'tab', 'arrowleft', 'arrowright', 'arrowup', 'arrowdown', '0', '1', '2', '3', '4', '5', '6', '7', '8', '9'];
const normTecla = (k) => (k || '').toLowerCase();
const nomeTecla = (k) => ({ ' ': 'Espaço', backspace: '⌫', delete: 'Del', home: 'Home', end: 'End', pageup: 'PgUp', pagedown: 'PgDn' }[k]
  || (/^f\d+$/.test(k) ? k.toUpperCase() : k.length === 1 ? k.toUpperCase() : k));
/** Tecla (para mostrar) da ação. */
const K = (id) => nomeTecla((P.atalhos || PADRAO_ATALHOS)[id]);
/** Ação da tecla apertada ('nova' só vale na etapa das tags, então fica de fora). */
function acaoDaTecla(k) {
  k = normTecla(k);
  const a = P.atalhos || PADRAO_ATALHOS;
  const id = Object.keys(a).find((x) => x !== 'nova' && a[x] === k);
  if (id) return id;
  if (k === 'arrowleft') return 'voltar';
  if (k === 'arrowright') return 'avancar';
  if (k === '=' && a['vel+'] === '+') return 'vel+';
  if (k === '_' && a['vel-'] === '-') return 'vel-';
  return null;
}

/** Games antes do 1º ponto filmado: a correção do 1º ponto, ou o que foi guardado para quando ele for marcado. */
function placarInicial() {
  const segs = (P.match?.segments || []).slice().sort((a, b) => a.start - b.start);
  if (segs.length) return segs[0].ajuste_placar?.games || [0, 0];
  return P.config?.placar_inicial || [0, 0];
}

function vistaMarcar() {
  const pr = P.preparo;
  const reg = regrasAtuais();
  const preset = P.formatoCustom ? 'custom' : presetDasRegras(reg);
  const continuar = P.match?.segments?.length ? `Continua de onde parou: ponto ${P.match.segments.length + 1}.` : 'Começa do início do vídeo.';
  $('#vista').innerHTML = `<div class="colunas">
    <section class="cartao" style="flex:2 1 420px;min-width:0;display:flex;flex-direction:column;gap:20px">
      <h2>Marcar pontos</h2>
      <div class="duas">
        <div class="campo"><label for="p1" style="display:flex;gap:8px;align-items:center"><span class="ponto-cor" style="background:var(--p1)"></span>Jogador 1</label><input type="text" id="p1" value="${esc(P.p1)}"></div>
        <div class="campo"><label for="p2" style="display:flex;gap:8px;align-items:center"><span class="ponto-cor" style="background:var(--p2)"></span>Jogador 2</label><input type="text" id="p2" value="${esc(P.p2)}"></div>
      </div>
      <div class="campo"><span>Formato do placar (deste jogo)</span>
        <div class="seg" role="group">${FORMATOS_PLACAR.map(([id, rot]) => `<button class="${preset === id ? 'on' : ''}" data-formato="${id}">${esc(rot)}</button>`).join('')}</div>
        ${preset === 'custom' ? `<div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-top:8px">
          <label class="fraco" style="display:flex;gap:6px;align-items:center">Games/set <input type="number" id="r-gset" min="1" max="12" value="${reg.games_set}" style="width:58px;height:36px"></label>
          <label class="fraco" style="display:flex;gap:6px;align-items:center">TB em <input type="number" id="r-tbem" min="1" max="12" value="${reg.tb_em}" style="width:58px;height:36px"></label>
          <label class="fraco" style="display:flex;gap:6px;align-items:center">Pts TB <input type="number" id="r-tbpts" min="3" max="30" value="${reg.tb_pts}" style="width:58px;height:36px"></label>
          <label style="display:flex;gap:6px;align-items:center"><input type="checkbox" id="r-stb" ${reg.super_tb ? 'checked' : ''}>Super TB no 3º set</label>
          ${reg.super_tb ? `<label class="fraco" style="display:flex;gap:6px;align-items:center">Pts <input type="number" id="r-stbpts" min="5" max="30" value="${reg.super_tb_pts}" style="width:58px;height:36px"></label>` : ''}
        </div>` : ''}
      </div>
      <div class="campo"><span>Começo do vídeo (vale para o placar e as estatísticas de saque)</span>
        <div style="display:flex;gap:18px;align-items:center;flex-wrap:wrap">
          <div style="display:flex;gap:8px;align-items:center"><span class="fraco">Quem saca no 1º ponto do vídeo</span>
            <div class="seg" role="group" aria-label="Quem saca no começo do vídeo">${[[0, 'Não sei'], [1, P.p1], [2, P.p2]].map(([v, l]) =>
              `<button class="${(P.config?.saque_inicio || 0) === v ? 'on' : ''}" data-saque="${v}">${esc(l)}</button>`).join('')}</div></div>
          <div style="display:flex;gap:8px;align-items:center"><span class="fraco">Games quando começou a filmar</span>
            <span style="color:var(--p1)">${esc(P.p1)}</span><input type="number" id="ini-g1" min="0" max="12" value="${placarInicial()[0]}" style="width:58px;height:40px" aria-label="Games de ${esc(P.p1)}">
            <span class="fraco">×</span><input type="number" id="ini-g2" min="0" max="12" value="${placarInicial()[1]}" style="width:58px;height:40px" aria-label="Games de ${esc(P.p2)}"><span style="color:var(--p2)">${esc(P.p2)}</span></div>
        </div></div>
      <div class="campo"><span>Pulo ao voltar / avançar (${esc(K('voltar'))} / ${esc(K('avancar'))} ou setas · Shift = 1 s)</span>
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
          <div class="seg" role="group">${[0.5, 1, 2, 5, 10].map((v) => `<button class="${P.pulo === v ? 'on' : ''}" data-pulo="${v}">${String(v).replace('.', ',')}s</button>`).join('')}</div>
          <input type="number" id="m-pulo-cfg" step="0.5" min="0.1" max="60" value="${P.pulo}" style="width:76px;height:44px" aria-label="Pulo em segundos"><span class="fraco">s</span>
        </div></div>
      <button class="bt primario grande" id="abrir-marcador" ${pr && !pr.erro ? 'disabled' : ''}>${ICONE_PLAY} Abrir marcador</button>
      ${pr && pr.erro ? `<div style="display:flex;flex-direction:column;gap:8px;border:1px solid rgba(255,122,138,.4);border-radius:10px;padding:12px 14px">
        <b style="color:#FF7A8A">${esc(pr.erro)}</b>
        <span class="fraco">O app tentou pela placa de vídeo e pelo processador. Confira se o arquivo abre no VLC; se abrir, tente de novo.</span>
        <button class="bt" id="tentar-preparo" style="align-self:flex-start">Tentar de novo</button></div>`
      : pr ? `<div style="display:flex;flex-direction:column;gap:8px"><b>Preparando o vídeo para o marcador… ${pr.pct.toFixed(0)}%</b>
        <div style="height:6px;background:var(--campo);border-radius:3px;overflow:hidden"><div style="height:100%;width:${pr.pct}%;background:var(--acento)"></div></div>
        <span class="fraco">Este vídeo é HEVC (H.265), que o player não toca. O app faz uma cópia leve só para marcar, uma vez por jogo${pr.etapa === 'processador' ? ' (pelo processador: mais lento)' : ''}; os vídeos gerados continuam saindo do original.</span></div>`
        : `<span class="fraco">${continuar}</span>`}
    </section>
    <section class="cartao" style="flex:3 1 480px;min-width:0;display:flex;flex-direction:column;gap:16px">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap">
        <h2>Atalhos do marcador</h2>
        <button class="bt" id="at-padrao" style="min-height:36px">Voltar ao padrão</button></div>
      <span class="fraco">Clique numa tecla e aperte a nova. Esc, Enter, as setas e os números ficam fixos (1/2/0 = de quem foi, 1–9 = tags).</span>
      <div class="atalhos">${ACOES.map(([id, d]) => `<div><button class="tecla-edit ${P.capturando === id ? 'capturando' : ''}" data-at="${id}"
        aria-label="Trocar a tecla de: ${esc(d)}">${P.capturando === id ? 'aperte…' : esc(K(id))}</button><span>${esc(d)}</span></div>`).join('')}</div>
      <span class="fraco" id="at-aviso" style="min-height:18px"></span>
    </section></div>`;
  $('#p1').onchange = (e) => P.p1 = e.target.value.trim() || 'Jogador 1';
  $('#p2').onchange = (e) => P.p2 = e.target.value.trim() || 'Jogador 2';
  document.querySelectorAll('[data-formato]').forEach((b) => b.onclick = async () => {
    const id = b.dataset.formato;
    const item = FORMATOS_PLACAR.find((x) => x[0] === id);
    if (id === 'custom') { P.formatoCustom = true; vistaMarcar(); return; }
    P.formatoCustom = false;
    await salvarRegras(item[2]);
  });
  const lerCustom = () => ({
    games_set: +($('#r-gset')?.value || reg.games_set),
    tb_em: +($('#r-tbem')?.value || reg.tb_em),
    tb_pts: +($('#r-tbpts')?.value || reg.tb_pts),
    super_tb: !!$('#r-stb')?.checked,
    super_tb_pts: +($('#r-stbpts')?.value || reg.super_tb_pts),
  });
  ['#r-gset', '#r-tbem', '#r-tbpts', '#r-stb', '#r-stbpts'].forEach((sel) => {
    const el = $(sel); if (el) el.onchange = () => { P.formatoCustom = true; salvarRegras(lerCustom()); };
  });
  document.querySelectorAll('[data-saque]').forEach((b) => b.onclick = async () => {
    P.config = { ...P.config, ...(await api().salvar_config_video(P.atual, { saque_inicio: +b.dataset.saque || null, primeiro_saque: null })) };
    vistaMarcar();
  });
  const iniMudou = async () => {
    const r = await api().placar_inicial(P.atual, +$('#ini-g1').value || 0, +$('#ini-g2').value || 0);
    if (r && r.erro) return alert(r.erro);
    P.config = { ...P.config, placar_inicial: r.placar_inicial };
    if (r.match) P.match = r.match;
    desenharTudo();
  };
  $('#ini-g1').onchange = iniMudou; $('#ini-g2').onchange = iniMudou;
  document.querySelectorAll('[data-pulo]').forEach((b) => b.onclick = async () => { await definirPulo(+b.dataset.pulo); vistaMarcar(); });
  $('#m-pulo-cfg').onchange = async (e) => { await definirPulo(+e.target.value); vistaMarcar(); };
  $('#abrir-marcador').onclick = () => abrirMarcador(!!(P.preparo && P.preparo.erro));
  if ($('#tentar-preparo')) $('#tentar-preparo').onclick = () => abrirMarcador(true);
  document.querySelectorAll('[data-at]').forEach((b) => b.onclick = () => capturarTecla(b.dataset.at));
  $('#at-padrao').onclick = async () => {
    if (!confirm('Voltar todos os atalhos para o padrão?')) return;
    await api().salvar_atalhos({}); P.atalhos = { ...PADRAO_ATALHOS }; vistaMarcar();
  };
}

function capturarTecla(id) {
  P.capturando = id;
  vistaMarcar();
  const pega = async (ev) => {
    if (['Shift', 'Control', 'Alt', 'Meta', 'CapsLock'].includes(ev.key)) return;
    ev.preventDefault(); ev.stopPropagation();
    window.removeEventListener('keydown', pega, true);
    P.capturando = null;
    const k = normTecla(ev.key);
    const aviso = (t) => { vistaMarcar(); $('#at-aviso').textContent = t; };
    if (k === 'escape') return aviso('');
    if (TECLAS_FIXAS.includes(k) || ev.ctrlKey || ev.altKey || ev.metaKey) return aviso(`"${nomeTecla(k)}" é reservada. Escolha outra tecla.`);
    const novo = { ...P.atalhos };
    const outro = id === 'nova' ? null : Object.keys(novo).find((x) => x !== id && x !== 'nova' && novo[x] === k);
    if (outro) {
      const rot = ACOES.find((a) => a[0] === outro)[1];
      if (!confirm(`"${nomeTecla(k)}" já é usada em "${rot}". Trocar as duas de lugar?`)) return aviso('');
      novo[outro] = novo[id];
    }
    novo[id] = k;
    const diferentes = Object.fromEntries(Object.entries(novo).filter(([x, v]) => PADRAO_ATALHOS[x] !== v));
    await api().salvar_atalhos(diferentes);
    P.atalhos = novo;
    const rotulo = (x) => ACOES.find((a) => a[0] === x)[1];
    aviso(outro ? `Trocado: ${rotulo(id)} = ${nomeTecla(k)}, ${rotulo(outro)} = ${nomeTecla(novo[outro])}.` : `${rotulo(id)} = ${nomeTecla(k)}`);
  };
  window.addEventListener('keydown', pega, true);
}

function vistaTags() {
  $('#vista').innerHTML = `<section class="cartao" style="max-width:760px;display:flex;flex-direction:column;gap:20px">
    <div><h2>Minhas tags</h2><p class="fraco" style="margin:6px 0 0">Para os lances (tecla ${esc(K('b'))}): marque o trecho do golpe e escolha as tags — no marcador, ${esc(K('t'))} + número. As 9 primeiras têm atalho 1 a 9.</p></div>
    <div style="display:flex;gap:10px;flex-wrap:wrap">
      <label for="nova" class="oculto">Nova tag</label>
      <input type="text" id="nova" placeholder="Nova tag, ex.: backhand na rede" style="flex:1 1 260px;height:44px">
      <button class="bt primario" id="add">Adicionar</button></div>
    <div class="tags-lista">${P.tags.map((t, i) => `<div class="linha"><kbd style="color:var(--acento)">${i < 9 ? i + 1 : ''}</kbd><span style="font-weight:500">${esc(t)}</span>
      <span class="fraco" style="font-size:12px">${(P.match?.bloopers || []).filter((b) => (b.tags || []).includes(t)).length} lances neste jogo</span>
      <span style="display:flex;gap:4px">
        <button class="mini" data-sobe="${i}" aria-label="Subir ${esc(t)}"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" aria-hidden="true"><path d="M6 15l6-6 6 6"/></svg></button>
        <button class="mini" data-desce="${i}" aria-label="Descer ${esc(t)}"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg></button>
        <button class="mini" data-tira="${i}" aria-label="Remover ${esc(t)}"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button>
      </span></div>`).join('') || '<div class="linha fraco" style="display:block">Nenhuma tag ainda.</div>'}</div></section>`;
  const salvar = async (lista) => { P.tags = await api().salvar_tags(lista); vistaTags(); };
  const add = () => {
    const t = $('#nova').value.trim();
    if (!t) return;
    if (P.tags.some((x) => x.toLowerCase() === t.toLowerCase())) return alert(`A tag '${t}' já existe.`);
    salvar([...P.tags, t]);
  };
  $('#add').onclick = add;
  $('#nova').onkeydown = (e) => { if (e.key === 'Enter') add(); };
  document.querySelectorAll('[data-sobe],[data-desce]').forEach((b) => b.onclick = () => {
    const i = +(b.dataset.sobe ?? b.dataset.desce), j = i + (b.dataset.sobe !== undefined ? -1 : 1);
    if (j < 0 || j >= P.tags.length) return;
    const l = P.tags.slice(); [l[i], l[j]] = [l[j], l[i]]; salvar(l);
  });
  document.querySelectorAll('[data-tira]').forEach((b) => b.onclick = () => {
    const t = P.tags[+b.dataset.tira];
    if (confirm(`Remover a tag '${t}' da lista?\nOs lances que já têm essa tag continuam com ela.`)) salvar(P.tags.filter((x) => x !== t));
  });
}

function vistaIA() {
  $('#vista').innerHTML = `<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:20px">
    <section class="cartao" style="display:flex;flex-direction:column;gap:14px"><h2>Treinar a IA</h2>
      <span class="fraco">Aprende com os pontos que você já marcou em todos os jogos.</span>
      <button class="bt primario" id="ia-treinar" style="margin-top:auto">Treinar com os jogos marcados</button></section>
    <section class="cartao" style="display:flex;flex-direction:column;gap:14px"><h2>Detectar pontos</h2>
      <span class="fraco">Encontra os pontos sozinha neste vídeo. O resultado fica numa pasta &lt;vídeo&gt;_pontos, com um .srt para conferir no VLC.</span>
      <div style="margin-top:auto;display:flex;gap:10px;flex-wrap:wrap"><button class="bt primario" id="ia-det" style="flex:1">Detectar</button>
      <button class="bt" id="ia-cortar" style="flex:1">Detectar e cortar</button></div></section></div>`;
  const rodar = async (p) => { const r = await p; if (r && r.erro) alert(r.erro); };
  $('#ia-treinar').onclick = () => rodar(api().treinar());
  $('#ia-det').onclick = () => { P.abrirAoTerminar = true; rodar(api().detectar(P.atual, false)); };
  $('#ia-cortar').onclick = () => { P.abrirAoTerminar = true; rodar(api().detectar(P.atual, true)); };
}

/* ═════════════════════════════ MARCADOR ═════════════════════════════ */
const SPEEDS = [0.25, 0.5, 1, 2, 4];
const M = { aberto: false, estado: null, dur: 0, fps: 30, vel: 2, tagModo: 0, ultMsgT: 0, assinatura: '', arrastando: null };
const video = () => $('#m-video');

async function abrirMarcador(tentarDeNovo = false) {
  if (!P.atual) return;
  const prep = await api().marcador_preparar(P.atual, tentarDeNovo);
  if (!prep.pronto) {
    P.preparo = prep; P.vista = 'marcar'; desenharVista();
    if (!prep.erro) setTimeout(abrirMarcador, 1500);   // com erro, espera o "Tentar de novo"
    return;
  }
  P.preparo = null;
  const r = await api().marcador_abrir(P.atual, prep.arquivo, prep.duracao, prep.fps, P.p1, P.p2);
  M.dur = prep.duracao; M.fps = prep.fps || 30; M.estado = r.estado; M.aberto = true; M.vel = 2; M.ultMsgT = r.estado.msg_t;
  $('#painel').classList.add('oculto');
  $('#marcador').classList.remove('oculto');
  $('#m-arquivo').textContent = P.atual.split(/[\\/]/).pop();
  $('#m-duracao').textContent = '/ ' + fmt(M.dur);
  $('#m-leg1').textContent = 'ponto do ' + P.p1; $('#m-leg2').textContent = 'ponto do ' + P.p2;
  $('#m-carregando').classList.remove('oculto');
  const v = video();
  v.src = r.url;
  v.playbackRate = 1;
  v.addEventListener('loadedmetadata', () => { v.currentTime = r.pos; $('#m-carregando').classList.add('oculto'); }, { once: true });
  M.assinatura = ''; M.listaSig = '';
  $('#m-k-sair').textContent = K('sair'); $('#m-k-ir').textContent = K('ir'); $('#m-k-t').textContent = `${K('t')} + número`;
  desenharPulo();
  desenharVel();
  ladoMarcador();
  M.posTimer = setInterval(() => api().marcador_pos(v.currentTime), 3000);
  vigiarSugestoes();
  requestAnimationFrame(quadro);
}

/* ── sugestões da IA (pontos achados sozinha, ainda sem vencedor) ──── */
async function vigiarSugestoes() {
  clearTimeout(M.sugTimer);
  if (!M.aberto) return;
  const s = await api().marcador_sugestoes_status(P.atual);
  M.sug = s;
  if (s && s.rodando) { M.sugTimer = setTimeout(vigiarSugestoes, 1000); return; }
  if (s && s.estado) { M.estado = s.estado; M.assinatura = ''; }
  if (s && s.erro) avisar('A IA não conseguiu sugerir pontos: ' + s.erro);
}
async function sugerirDeNovo() {
  const e = M.estado;
  if (e.segments.length && !confirm('A IA vai procurar os pontos de novo.\n\nAs sugestões só aparecem onde ainda não tem ponto marcado: seus pontos e lances não mudam. As sugestões antigas são trocadas pelas novas.')) return;
  const r = await api().marcador_sugerir(P.atual);
  if (r && r.erro) return avisar(r.erro);
  vigiarSugestoes();
}
function textoIA() {
  const s = M.sug, n = (M.estado.sugestoes || []).length;
  if (s && s.rodando) return `IA procurando pontos… ${Math.round(s.frac * 100)}%`;
  return n ? `${n} ${n === 1 ? 'sugestão' : 'sugestões'} da IA · próxima: tecla ${K('n')}` : '';
}
/** Sugestão sob o cursor (mesma regra do Python: folga de 1,5 s, nunca em cima de um ponto). */
function sugestaoEm(t) {
  const e = M.estado, sug = e.sugestoes || [];
  if (e.mark_start !== null || e.anteriores.length || e.segments.some((s) => inicioPonto(s) <= t && t <= s.end)) return null;
  const dentro = sug.find((s) => s.start <= t && t <= s.end);
  if (dentro || e.segments.some((s) => inicioPonto(s) - 1 <= t && t <= s.end + 1)) return dentro || null;
  const perto = sug.filter((s) => s.start - 1.5 <= t && t <= s.end + 1.5);
  const dist = (s) => Math.min(Math.abs(t - s.start), Math.abs(t - s.end));
  return perto.sort((a, b) => dist(a) - dist(b))[0] || null;
}

async function sairMarcador() {
  if (!M.aberto) return;
  M.aberto = false;
  clearInterval(M.posTimer);
  clearTimeout(M.sugTimer);
  const v = video();
  v.pause();
  await api().marcador_sair(v.currentTime);
  v.removeAttribute('src'); v.load();
  $('#marcador').classList.add('oculto');
  $('#painel').classList.remove('oculto');
  await carregar(P.atual);
}

function desenharVel() {
  $('#m-vel').innerHTML = SPEEDS.map((s, i) => `<button class="${i === M.vel ? 'on' : ''}" data-v="${i}">${s === 0.25 ? '¼' : s === 0.5 ? '½' : s}×</button>`).join('');
  $('#m-vel').querySelectorAll('button').forEach((b) => b.onclick = () => mudarVel(+b.dataset.v));
}
function mudarVel(i) { M.vel = Math.max(0, Math.min(SPEEDS.length - 1, i)); video().playbackRate = SPEEDS[M.vel]; desenharVel(); }

async function definirPulo(seg) {
  const val = Math.round(Math.max(0.1, Math.min(60, +seg || 5)) * 100) / 100;
  P.pulo = val;
  await api().salvar_pulo(val);
  if (M.aberto) { desenharPulo(); M.assinatura = ''; }
}
function desenharPulo() {
  const opcoes = PULOS_PADRAO.includes(P.pulo) ? PULOS_PADRAO : [...PULOS_PADRAO, P.pulo].sort((a, b) => a - b);
  $('#m-pulo').innerHTML = opcoes.map((s) => `<button class="${s === P.pulo ? 'on' : ''}" data-p="${s}">${String(s).replace('.', ',')}s</button>`).join('');
  $('#m-pulo').querySelectorAll('button').forEach((b) => b.onclick = () => definirPulo(+b.dataset.p));
  const v = $('[data-acao="voltar"]'), a = $('[data-acao="avancar"]');
  if (v) v.title = `Voltar ${fmtPulo(P.pulo)} (${K('voltar')}) · Shift = ajuste fino`;
  if (a) a.title = `Avançar ${fmtPulo(P.pulo)} (${K('avancar')}) · Shift = ajuste fino`;
}

function pular(seg) { const v = video(); v.pause(); v.currentTime = Math.max(0, Math.min(M.dur, v.currentTime + seg)); }
function alternarPlay() { const v = video(); if (v.paused) v.play(); else v.pause(); }

async function enviar(k) {
  if (k === 'nova') return abrirNovaTag();
  if (k === 'play') return alternarPlay();
  if (k === 'ir') return focarIrPara();
  const v = video();
  const r = await api().marcador_tecla(k, v.currentTime);
  if (!r) return;
  if (r.pausar) v.pause();
  if (r.ir !== null && r.ir !== undefined) v.currentTime = r.ir;
  M.estado = r.estado;
  M.assinatura = '';
}

async function alternarTag(i) {
  const tag = P.tags[i];
  if (!tag) return;
  M.estado = await api().marcador_tag(tag, video().currentTime);
  M.assinatura = '';
}

/** Lance que recebe as tags (mesma regra do Python): o pendente, o que está sob o cursor
 *  ou o que acabou de fechar (até 5 s antes). Fora disso, nenhum: as tags não ficam "grudadas" no vídeo. */
function lanceAlvo(t) {
  const e = M.estado;
  if (e.blooper_pendente) return { b: e.blooper_pendente, nome: 'deste lance' };
  const bl = e.bloopers || [];
  const dentro = bl.find((b) => b.start - 1 <= t && t <= b.end + 1);
  if (dentro) return { b: dentro, nome: `do lance em ${fmtMin(dentro.start)}` };
  const recente = bl.filter((b) => b.end <= t && t - b.end <= 5).sort((a, b) => b.end - a.end)[0];
  return recente ? { b: recente, nome: `do lance que acabou (${fmtMin(recente.start)})` } : null;
}

/** Revisando = parado antes do fim do último ponto, sem ponto aberto (mesma regra do match_marker). */
function revisandoEm(t) {
  const e = M.estado, segs = e.segments;
  return segs.length > 0 && e.mark_start === null && !e.anteriores.length && t < segs[segs.length - 1].end - 0.5;
}

function placarNoMomento(t) {
  const e = M.estado, segs = e.segments;
  if (!segs.length || t >= segs[segs.length - 1].end - 0.5 || e.mark_start !== null) return e.placar;
  return segs.find((s) => t <= s.end).score_before;
}

function teclasAgora(t) {
  const e = M.estado;
  const tocar = [K('play'), video().paused ? 'Tocar' : 'Pausar', 'play'];
  const pulos = [`${K('voltar')} ${K('avancar')}`, `Voltar / avançar ${fmtPulo(P.pulo)}`, null];
  const nf = e.n_faltas;
  if (e.blooper_inicio !== null && e.fase === 'livre') return [[K('b'), 'Fechar o lance aqui', 'b'], tocar, pulos, [K('z'), 'Cancelar o lance', 'z']];
  switch (e.fase) {
    case 'vencedor': return [['1', `Ponto do ${P.p1}`, '1'], ['2', `Ponto do ${P.p2}`, '2'], [K('h'), e.destaque ? 'Tirar destaque' : 'Destaque', 'h'], ['Esc', 'Voltar ao ponto', 'esc']];
    case 'lance_tags': return [['Enter', 'Pronto — agora de quem foi', 'enter'], ['1–9', 'Marcar / desmarcar a tag', null],
      [K('nova'), 'Criar uma tag nova', 'nova'], ['Esc', 'Cancelar o lance', 'esc']];
    case 'lance': {
      const herdado = e.blooper_pendente && e.blooper_pendente.jogador;
      return [...(herdado ? [['Enter', `Manter: ${herdado === 1 ? P.p1 : P.p2}`, 'enter']] : []),
        ['1', `Lance do ${P.p1}`, '1'], ['2', `Lance do ${P.p2}`, '2'], ['0', 'Ninguém em especial', '0'],
        ['Esc', P.tags.length ? 'Voltar às tags' : 'Cancelar o lance', 'esc']];
    }
    case 'placar': return [['← →', 'Escolher o campo', null], ['↑ ↓', 'Mudar o valor', null], ['T', 'Normal / TB / Super TB', 'tb'], ['Enter', 'Confirmar', 'enter'], ['Esc', 'Cancelar', 'esc']]
      .concat(e.editor.pode_remover ? [[K('x'), 'Remover a correção', 'x']] : []);
    case 'ponto': return [[K('s'), 'Fechar o ponto', 's'], [K('f'), nf ? 'Dupla falta' : 'Falta no saque', 'f'], [K('l'), 'Let', 'l'],
      [K('h'), e.destaque ? 'Tirar destaque' : 'Destaque', 'h'], tocar, [K('b'), 'Lance (início)', 'b'], ['Esc', 'Cancelar o ponto', 'esc']];
    case 'entre_saques': return [[K('s'), nf ? 'Início do 2º saque' : 'Repetição do saque', 's'], tocar, [K('z'), 'Desfazer a última falta/let', 'z'], ['Esc', 'Cancelar', 'esc']];
    default:
      if (sugestaoEm(t) && !(e.bloopers || []).some((b) => b.start <= t && t <= b.end)) return [
        ['1', `Ponto do ${P.p1}`, '1'], ['2', `Ponto do ${P.p2}`, '2'], [K('x'), 'Não é ponto (descartar)', 'x'], tocar,
        [`${K('n')} ${K('p')}`, 'Próxima / anterior', null], pulos, [K('s'), 'Marcar à mão', 's']];
      if ((e.bloopers || []).some((b) => b.start <= t && t <= b.end)) return [   // cursor em cima de um lance
        [K('b'), `Remarcar este lance: ${K('b')} no início, ${K('b')} no fim`, 'b'], [`${K('t')} + nº`, 'Mudar as tags', null],
        [`${K('x')} ${K('x')}`, 'Apagar este lance', 'x'], tocar, pulos, [K('e'), 'Voltar a marcar', 'e']];
      if (revisandoEm(t)) return [[K('e'), 'Voltar a marcar', 'e'], [K('['), 'Início do ponto aqui', '['], [K(']'), 'Fim do ponto aqui', ']'],
        ['1 2', 'Trocar o vencedor', null], [`${K('f')} ${K('l')}`, 'Falta / let esquecido', null], [K('h'), 'Destaque', 'h'], [K('b'), 'Lance (início)', 'b'],
        [K('c'), 'Corrigir placar', 'c'], [`${K('x')} ${K('x')}`, 'Apagar o ponto', 'x'], [`${K('n')} ${K('p')}`, 'Próximo / anterior', null],
        [K('fim_prox'), 'Último golpe (próx)', 'fim_prox'], [K('fim_ant'), 'Último golpe (ant)', 'fim_ant'], [K('ir'), 'Ir para ponto / tempo', 'ir']];
      return [[K('s'), 'Começar ponto', 's'], tocar, [K('b'), 'Lance (início)', 'b'], [K('h'), 'Destaque no último ponto', 'h'],
        pulos, [`${K('n')} ${K('p')}`, 'Próximo / anterior lance', null],
        ...(e.segments.length ? [[K('fim_prox'), 'Último golpe (próx)', 'fim_prox'], [K('fim_ant'), 'Último golpe (ant)', 'fim_ant']] : []),
        [K('ir'), 'Ir para ponto / tempo', 'ir'], [K('c'), 'Corrigir placar', 'c'],
        ...(e.game_start === null ? [[K('g'), 'Início do jogo', 'g']] : []), [K('z'), 'Desfazer', 'z']];
  }
}

/* ── nova tag dentro do marcador ───────────────────────────────────── */
function botaoNovaTag(grande) {
  return M.criandoTag ? `<input type="text" class="chip-input" id="m-nova-tag" placeholder="nome da nova tag" autocomplete="off" aria-label="Nova tag">`
    : `<button class="chip nova" data-k="nova"${grande ? ' style="min-height:44px;font-size:15px"' : ''}>+ nova tag</button>`;
}
function abrirNovaTag() {
  video().pause();
  M.criandoTag = true;
  M.assinatura = '';
  ladoMarcador();
  const inp = $('#m-nova-tag');
  if (!inp) return;
  inp.focus();
  inp.onkeydown = async (ev) => {
    ev.stopPropagation();
    if (ev.key === 'Enter' && inp.value.trim()) {
      const r = await api().marcador_nova_tag(inp.value.trim(), video().currentTime);
      P.tags = r.tags;
      if (r.estado) M.estado = r.estado;
      fecharNovaTag();
    } else if (ev.key === 'Escape' || (ev.key === 'Enter' && !inp.value.trim())) fecharNovaTag();
  };
  inp.onblur = () => { if (!inp.value.trim()) fecharNovaTag(); };
}
function fecharNovaTag() { M.criandoTag = false; M.assinatura = ''; document.activeElement && document.activeElement.blur(); ladoMarcador(); }

/* ── ir para ponto / tempo / lance ────────────────────────────────── */
function focarIrPara() { video().pause(); const i = $('#m-ir'); i.focus(); i.select(); }
function avisar(txt) { const a = $('#m-aviso'); a.textContent = txt; M.avisoAte = Date.now() + 3000; }
function irPara(txt) {
  const e = M.estado, v = video();
  txt = txt.trim().toLowerCase().replace(/^#/, '');
  let alvo = null, desc = '';
  if (/^\d+$/.test(txt)) {
    const sg = e.segments.find((s) => s.index === +txt);
    if (!sg) return avisar(`Não existe o ponto ${txt} (são ${e.segments.length})`), false;
    alvo = inicioPonto(sg) - 1; desc = `Ponto ${sg.index}`;
  } else if (/^l\s*\d+$/.test(txt)) {
    const n = +txt.replace(/\D/g, ''), bl = (e.bloopers || []).slice().sort((a, b) => a.start - b.start)[n - 1];
    if (!bl) return avisar(`Não existe o lance ${n} (são ${(e.bloopers || []).length})`), false;
    alvo = bl.start - 1; desc = `Lance ${n}`;
  } else if (/^(\d+:)?\d{1,3}:\d{1,2}(\.\d+)?$/.test(txt)) {
    const p = txt.split(':').map(Number);
    alvo = p.length === 3 ? p[0] * 3600 + p[1] * 60 + p[2] : p[0] * 60 + p[1]; desc = fmt(alvo);
  } else return avisar('Use o número do ponto (42), um tempo (12:30) ou um lance (L3)'), false;
  v.pause();
  v.currentTime = Math.max(0, Math.min(M.dur, alvo));
  avisar(`Ir para: ${desc}`);
  return true;
}

function ladoMarcador() {
  if (document.activeElement && document.activeElement.id === 'm-nova-tag') return;   // não apaga o que está sendo digitado
  const e = M.estado, t = video().currentTime;
  listaIr(t);
  const alvo = lanceAlvo(t);
  const teclas = teclasAgora(t);
  const sig = JSON.stringify([e.fase, revisandoEm(t), e.destaque, e.n_faltas, e.editor, e.blooper_inicio, e.segments.length,
    alvo && [alvo.nome, alvo.b.tags], video().paused, P.tags, M.tagModo > Date.now(), e.ajuste_pendente && e.ajuste_pendente.point_str,
    e.game_start === null, cursorTexto(t), !!M.criandoTag, sugestaoEm(t), textoIA()]);
  if (sig === M.assinatura) return;
  M.assinatura = sig;
  $('#m-ia').textContent = textoIA();
  $('#m-sugerir').disabled = !!(M.sug && M.sug.rodando);

  const n = e.segments.length + 1;
  const ag = $('#m-agora');
  let corpo = '';
  const titulo = {
    livre: e.blooper_inicio !== null ? ['Gravando um lance', `Desde ${fmt(e.blooper_inicio)}. Aperte ${K('b')} no fim do golpe.`]
      : sugestaoEm(t) && !(e.bloopers || []).some((b) => b.start <= t && t <= b.end) ? ['Sugestão da IA', 'Veja o trecho: 1 ou 2 para quem ganhou o ponto (ele entra com este início e fim), X se não for ponto.']
      : (e.bloopers || []).some((b) => b.start <= t && t <= b.end) ? ['Em cima de um lance', `Para remarcar, aperte ${K('b')} no início certo e ${K('b')} no fim: o novo substitui este e já vem com as mesmas tags.`]
      : revisandoEm(t) ? ['Revisando pontos marcados', `Ajuste o ponto sob o cursor ou aperte ${K('e')} para voltar a marcar.`]
      : ['Esperando o próximo ponto', `Toque o vídeo e aperte ${K('s')} no início do saque.`],
    ponto: [`Ponto ${n} · ${e.n_faltas ? '2º saque' : '1º saque'}`, `Aperte ${K('s')} quando a bola morrer.`],
    entre_saques: [`Ponto ${n} · ${e.anteriores.map((a) => a.tipo).join(', ')}`, `Aperte ${K('s')} no início do ${e.n_faltas ? '2º saque' : 'saque repetido'}.`],
    vencedor: ['Quem ganhou o ponto?', e.pendente && e.pendente.dupla_falta ? 'Dupla falta.' : 'O placar é calculado sozinho.'],
    lance_tags: ['Que lance foi esse?', 'Aperte os números das tags (pode várias) e Enter.'],
    lance: ['De quem foi o lance?', ((e.blooper_pendente && e.blooper_pendente.tags) || []).join(' · ') || 'Sem tags.'],
    placar: [`Corrigir placar ${e.editor ? e.editor.titulo : ''}`, 'Coloque o placar que vocês jogaram.'],
  }[e.fase];
  ag.style.borderColor = e.fase === 'livre' && sugestaoEm(t) ? 'var(--sug)' : { ponto: 'var(--ok)', entre_saques: 'var(--falta)', vencedor: 'var(--acento)', lance: 'var(--lance)', lance_tags: 'var(--lance)', placar: 'var(--p2)' }[e.fase]
    || (e.blooper_inicio !== null ? 'var(--lance)' : 'var(--linha)');
  if (e.fase === 'vencedor') corpo = `<div class="vencedores"><button class="v1" data-k="1"><kbd style="background:var(--p1)">1</kbd>${esc(P.p1)}</button>
    <button class="v2" data-k="2"><kbd style="background:var(--p2)">2</kbd>${esc(P.p2)}</button></div>`;
  if (e.fase === 'lance_tags') {
    const marc = e.blooper_pendente.tags || [];
    corpo = `<div class="chips">${P.tags.map((tg, i) => `<button class="chip ${marc.includes(tg) ? 'on' : ''}" data-tagi="${i}" style="min-height:44px;font-size:15px">
      <span class="n">${i < 9 ? i + 1 : ''}</span>${esc(tg)}</button>`).join('')}${botaoNovaTag(true)}</div>
      <button class="bt primario" data-k="enter">Pronto <kbd style="background:transparent;border-color:rgba(13,16,21,.4);color:var(--fundo)">Enter</kbd></button>`;
  }
  if (e.fase === 'lance') corpo = `<div class="vencedores"><button class="v1" data-k="1"><kbd style="background:var(--p1)">1</kbd>${esc(P.p1)}</button>
    <button class="v2" data-k="2"><kbd style="background:var(--p2)">2</kbd>${esc(P.p2)}</button><button class="v0" data-k="0">0 · ninguém em especial</button></div>`;
  if (e.fase === 'placar' && e.editor) {
    const c = e.editor.campos, s = e.editor.sel;
    const tbTxt = e.editor.tb_modo === 'super' ? 'Super TB (10)' : e.editor.tb_modo === 'tb' ? 'Tiebreak' : 'Game normal';
    corpo = `<div class="editor"><span></span><span class="fraco" style="font-size:12px;text-align:center">GAMES</span><span class="fraco" style="font-size:12px;text-align:center">PONTOS</span>
      <b>${esc(P.p1)}</b><span class="cel ${s === 0 ? 'sel' : ''}">${c[0]}</span><span class="cel ${s === 2 ? 'sel' : ''}">${c[2]}</span>
      <b>${esc(P.p2)}</b><span class="cel ${s === 1 ? 'sel' : ''}">${c[1]}</span><span class="cel ${s === 3 ? 'sel' : ''}">${c[3]}</span></div>
      <div style="display:flex;gap:6px;flex-wrap:wrap"><button class="bt icone" data-k="left" aria-label="Campo anterior">←</button><button class="bt icone" data-k="right" aria-label="Próximo campo">→</button>
      <button class="bt icone" data-k="down" aria-label="Diminuir">−</button><button class="bt icone" data-k="up" aria-label="Aumentar">+</button>
      <button class="bt" data-k="tb" title="Alternar entre game normal, tiebreak e super tiebreak (tecla T)">${tbTxt}</button>
      <button class="bt primario" data-k="enter" style="flex:1">Confirmar</button></div>`;
  }
  const extras = [];
  if (e.ajuste_pendente) extras.push(`<span style="color:var(--p2)">Placar corrigido: games ${esc(e.ajuste_pendente.game_str)}, ${esc(e.ajuste_pendente.point_str)} — vale para o próximo ponto (Z cancela)</span>`);
  if (e.game_start === null && e.fase === 'livre') extras.push('<span class="fraco">G marca o início do jogo (fim do aquecimento).</span>');
  if (e.destaque && ['ponto', 'entre_saques', 'vencedor'].includes(e.fase)) extras.push('<span style="color:#fff;font-weight:600">★ Destaque neste ponto</span>');
  ag.innerHTML = `<span class="rotulo">Agora</span><span class="titulo">${esc(titulo[0])}</span><span class="fraco">${esc(titulo[1])}</span>${corpo}${extras.join('')}`;

  $('#m-teclas').innerHTML = teclas.map(([k, d, cod], i) => `<button class="${i === 0 ? 'prin' : ''}" ${cod !== null ? `data-k="${esc(cod)}"` : 'tabindex="-1"'}><kbd>${esc(k)}</kbd><span>${esc(d)}</span></button>`).join('');

  const caixa = $('#m-tags-caixa');
  caixa.classList.toggle('tagmodo', M.tagModo > Date.now());
  caixa.classList.toggle('oculto', e.fase === 'lance_tags');   // as tags já estão no cartão Agora
  $('#m-tags-titulo').textContent = alvo ? `Tags ${alvo.nome}` : 'Tags (fora de lance)';
  const marcadas = alvo ? alvo.b.tags || [] : [];
  $('#m-tags').innerHTML = (!alvo ? `<span class="fraco" style="width:100%">${(e.bloopers || []).length ? 'O vídeo não está num lance agora. As tags aparecem quando você passa por um lance (faixa rosa na linha do tempo) ou marca um com B.' : 'Marque um lance com B (início e fim do golpe) para colocar tags.'}</span>`
    : P.tags.map((t, i) => `<button class="chip ${marcadas.includes(t) ? 'on' : ''}" data-tagi="${i}"><span class="n">${i < 9 ? i + 1 : ''}</span>${esc(t)}</button>`).join(''))
    + botaoNovaTag(false);

  $('#m-cursor').innerHTML = cursorTexto(t);
  document.querySelectorAll('#marcador [data-k]').forEach((b) => b.onclick = () => enviar(b.dataset.k));
  document.querySelectorAll('#marcador [data-tagi]').forEach((b) => b.onclick = () => alternarTag(+b.dataset.tagi));
}

/* ── lista de pontos / lances para pular no vídeo ─────────────────── */
function listaIr(t) {
  const e = M.estado, aba = M.listaAba || 'pontos', bl = e.bloopers || [];
  const sig = JSON.stringify([aba, e.segments.map((s) => [s.index, s.start, s.end, s.winner, s.destaque, s.score_after && s.score_after.point_str]),
    bl.map((b) => [b.start, b.end, b.jogador, b.tags]), P.p1, P.p2]);
  const caixa = $('#m-lista');
  if (sig !== M.listaSig) {
    M.listaSig = sig; M.listaAtual = null;
    $('#m-lista-abas').innerHTML = [['pontos', `Pontos (${e.segments.length})`], ['lances', `Lances (${bl.length})`]]
      .map(([k, n]) => `<button class="${k === aba ? 'on' : ''}" data-aba="${k}" role="tab" aria-selected="${k === aba}">${n}</button>`).join('');
    $('#m-lista-abas').querySelectorAll('[data-aba]').forEach((b) => b.onclick = () => { M.listaAba = b.dataset.aba; M.listaSig = ''; listaIr(video().currentTime); });
    const nome = (w) => w === 1 ? P.p1 : w === 2 ? P.p2 : 'sem jogador';
    const cor = (w) => w === 1 ? 'var(--p1)' : w === 2 ? 'var(--p2)' : 'var(--fraco)';
    let html;
    if (aba === 'pontos') {
      html = e.segments.map((s) => `<button data-ir="${inicioPonto(s) - 1}" data-a="${inicioPonto(s)}" data-b="${s.end}" title="Ir para o ponto ${s.index}">
        <span class="mono fraco">#${s.index}</span>
        <span style="display:flex;flex-direction:column;gap:3px;min-width:0"><span style="display:flex;align-items:center;gap:8px"><span class="ponto-cor" style="background:${cor(s.winner)}"></span>${esc(nome(s.winner))} · ${esc(s.score_before.point_str)} → ${esc(s.score_after.point_str)}</span>
        <span class="fraco" style="font-size:12px">${['games ' + esc(s.score_before.game_str), s.destaque && '★ destaque', s.dupla_falta && 'dupla falta'].filter(Boolean).join(' · ')}</span></span>
        <span class="mono fraco">${fmtMin(inicioPonto(s))}</span></button>`).join('')
        || '<div class="fraco" style="padding:12px 14px">Nenhum ponto marcado ainda.</div>';
    } else {
      html = bl.map((b, i) => `<button data-ir="${b.start - 1}" data-a="${b.start}" data-b="${b.end}" title="Ir para o lance ${i + 1}">
        <span class="mono fraco">L${i + 1}</span>
        <span style="display:flex;flex-direction:column;gap:4px;min-width:0"><span style="display:flex;align-items:center;gap:8px"><span class="ponto-cor" style="background:${cor(b.jogador)}"></span>lance de ${esc(nome(b.jogador))}</span>
        ${(b.tags || []).length ? `<span>${b.tags.map((x) => `<span class="etq">${esc(x)}</span>`).join(' ')}</span>` : '<span class="fraco" style="font-size:12px">sem tags</span>'}</span>
        <span class="mono fraco">${fmtMin(b.start)}</span></button>`).join('')
        || '<div class="fraco" style="padding:12px 14px">Nenhum lance ainda. Marque com B no início e no fim do golpe.</div>';
    }
    caixa.innerHTML = html;
    caixa.querySelectorAll('[data-ir]').forEach((b) => b.onclick = () => { const v = video(); v.pause(); v.currentTime = Math.max(0, +b.dataset.ir); });
  }
  // destaca o item onde o vídeo está e mantém ele visível na lista
  const itens = [...caixa.querySelectorAll('[data-ir]')];
  let atual = itens.findIndex((b) => +b.dataset.a - 1 <= t && t <= +b.dataset.b + 1);
  if (atual < 0) atual = -1;
  if (atual === M.listaAtual) return;
  M.listaAtual = atual;
  itens.forEach((b, i) => b.classList.toggle('atual', i === atual));
  if (atual >= 0 && !caixa.matches(':hover')) {
    const it = itens[atual], topo = it.offsetTop;
    if (topo < caixa.scrollTop || topo + it.offsetHeight > caixa.scrollTop + caixa.clientHeight) caixa.scrollTop = topo - caixa.clientHeight / 3;
  }
}

function cursorTexto(t) {
  const e = M.estado;
  const linhas = [];
  const sg = e.mark_start === null ? e.segments.find((s) => inicioPonto(s) - 1 <= t && t <= s.end) : null;
  if (sg) {
    const fl = [sg.destaque && 'destaque', sg.dupla_falta && 'dupla falta', saques(sg).length && saques(sg).map((a) => a.tipo).join(' + ') + ' antes',
      sg.ajuste_placar && `placar corrigido (o app tinha ${sg.placar_calculado || '?'})`].filter(Boolean);
    linhas.push(`<span><b>Ponto ${sg.index}</b> · ${esc(sg.winner === 1 ? P.p1 : P.p2)} · ${esc(sg.score_before.point_str)} → ${esc(sg.score_after.point_str)}${fl.length ? ' · ' + esc(fl.join(' · ')) : ''}</span>`);
  }
  const sug = sugestaoEm(t);
  if (sug) linhas.push(`<span style="color:var(--sug)"><b>Sugestão da IA</b> ${fmtMin(sug.start)}–${fmtMin(sug.end)} · ${(sug.end - sug.start).toFixed(1)}s</span>`);
  const bl = (e.bloopers || []).find((b) => b.start <= t && t <= b.end);
  if (bl) linhas.push(`<span style="color:var(--lance)"><b>Lance</b> ${fmtMin(bl.start)}–${fmtMin(bl.end)} · ${esc(bl.jogador === 1 ? P.p1 : bl.jogador === 2 ? P.p2 : 'sem jogador')}${bl.tags && bl.tags.length ? ' · ' + esc(bl.tags.join(', ')) : ''}</span>`);
  return linhas.join('');
}

function quadro() {
  if (!M.aberto) return;
  const v = video(), e = M.estado, t = v.currentTime;
  $('#m-tempo').textContent = fmt(t);
  $('#m-play').innerHTML = v.paused ? ICONE_PLAY : ICONE_PAUSA;
  // placar estilo TV
  const pv = placarVisual(placarNoMomento(t), P.p1, P.p2);
  const cols = 2 + pv[0].sets.length + 1;
  const bug = $('#m-bug');
  bug.style.gridTemplateColumns = `auto ${'auto '.repeat(pv[0].sets.length)}auto auto`;
  bug.innerHTML = pv.map((j, i) => `<span class="nome ${i ? 'l2' : ''}"><span class="ponto-cor" style="background:${i ? 'var(--p2)' : 'var(--p1)'}"></span>${esc(j.nome)}</span>` +
    j.sets.map((s) => `<span class="set ${s.ganhou ? 'ganhou' : ''} ${i ? 'l2' : ''}">${s.v}</span>`).join('') +
    `<span class="${i ? 'l2' : ''}" style="font-weight:700">${j.games}</span><span class="pts ${i ? 'l2' : ''}">${j.pts}</span>`).join('');
  void cols;
  // selo
  const selo = $('#m-selo');
  let s = null;
  if (e.fase === 'vencedor') s = ['QUEM GANHOU?', 'var(--acento)', 'var(--fundo)'];
  else if (e.fase === 'lance_tags') s = ['LANCE — QUAIS TAGS?', 'var(--lance)', '#fff'];
  else if (e.fase === 'lance') s = ['LANCE — DE QUEM FOI?', 'var(--lance)', '#fff'];
  else if (e.fase === 'ponto') s = [`PONTO EM ANDAMENTO · ${e.n_faltas ? '2º' : '1º'} SAQUE${e.destaque ? ' · DESTAQUE' : ''}`, 'rgba(13,16,21,.9)', 'var(--ok)'];
  else if (e.fase === 'entre_saques') s = [`${e.anteriores[e.anteriores.length - 1].tipo.toUpperCase()} — ESPERANDO O SAQUE`, 'rgba(13,16,21,.9)', 'var(--falta)'];
  else if (e.blooper_inicio !== null) s = [`GRAVANDO LANCE · ${fmt(t - e.blooper_inicio)}`, 'rgba(13,16,21,.9)', 'var(--lance)'];
  else if (e.fase === 'livre' && sugestaoEm(t)) s = ['SUGESTÃO DA IA · 1 / 2 OU X', 'rgba(13,16,21,.9)', 'var(--sug)'];
  else if (revisandoEm(t)) s = ['REVISANDO', 'rgba(13,16,21,.9)', '#8FB8FF'];
  selo.classList.toggle('oculto', !s);
  if (s) { selo.textContent = s[0]; selo.style.background = s[1]; selo.style.color = s[2]; }
  // aviso
  const aviso = $('#m-aviso');
  if (e.msg && e.msg_t !== M.ultMsgT) { M.ultMsgT = e.msg_t; M.avisoAte = Date.now() + 3500; aviso.textContent = e.msg; }
  aviso.classList.toggle('oculto', !(M.avisoAte > Date.now()));
  linhaTempo(t);
  ladoMarcador();
  requestAnimationFrame(quadro);
}

/* ── linha do tempo ─────────────────────────────────────────────────── */
const ZOOM_S = 240;
function preparaCanvas(c) {
  const dpr = window.devicePixelRatio || 1, w = c.clientWidth, h = +c.getAttribute('height');
  if (c.width !== Math.round(w * dpr)) { c.width = Math.round(w * dpr); c.height = Math.round(h * dpr); c.style.height = h + 'px'; }
  const x = c.getContext('2d'); x.setTransform(dpr, 0, 0, dpr, 0, 0); return [x, w, h];
}
function janelaZoom(t) { const z0 = Math.max(0, Math.min(t - ZOOM_S / 2, Math.max(0, M.dur - ZOOM_S))); return [z0, Math.min(M.dur, z0 + ZOOM_S)]; }

function linhaTempo(t) {
  const e = M.estado, css = getComputedStyle(document.documentElement);
  const cor = (n) => css.getPropertyValue(n).trim();
  const [z0, z1] = janelaZoom(t);
  $('#m-z0').textContent = fmtMin(z0); $('#m-z1').textContent = fmtMin(z1);
  for (const [id, a, b, cheio] of [['#m-zoom', z0, z1, true], ['#m-todo', 0, Math.max(M.dur, 1), false]]) {
    const [x, w, h] = preparaCanvas($(id));
    const X = (s) => (s - a) / (b - a) * w;
    const vis = (s0, s1) => s1 >= a && s0 <= b;
    x.clearRect(0, 0, w, h);
    const y0 = cheio ? 12 : 0, hh = cheio ? 24 : h;
    x.fillStyle = '#0F1318'; x.fillRect(0, y0, w, hh);
    if (cheio) { x.fillStyle = '#3A4352'; for (let s = Math.ceil(a / 30) * 30; s < b; s += 30) x.fillRect(X(s), y0, 1, 4); }
    for (const sg of e.sugestoes || []) {   // sugestões da IA: faixa clara com contorno
      if (!vis(sg.start, sg.end)) continue;
      const larg = Math.max(2, X(sg.end) - X(sg.start));
      x.fillStyle = 'rgba(95,211,198,.25)'; x.fillRect(X(sg.start), y0, larg, hh);
      if (cheio) { x.strokeStyle = cor('--sug'); x.setLineDash([4, 3]); x.strokeRect(X(sg.start) + 0.5, y0 + 0.5, larg - 1, hh - 1); x.setLineDash([]); }
    }
    for (const sg of e.segments) {
      if (!vis(inicioPonto(sg), sg.end)) continue;
      const corVenc = sg.winner === 1 ? cor('--p1') : cor('--p2');
      const larg = Math.max(2, X(sg.end) - X(sg.start));
      if (sg.dupla_falta) {   // dupla falta: o 2º saque aparece como falta, com uma faixa de quem ganhou o ponto
        x.fillStyle = cor('--falta'); x.fillRect(X(sg.start), y0, larg, hh);
        x.fillStyle = corVenc; x.fillRect(X(sg.start), y0 + hh - (cheio ? 5 : 3), larg, cheio ? 5 : 3);
      } else {
        x.fillStyle = corVenc; x.fillRect(X(sg.start), y0, larg, hh);
      }
      for (const q of saques(sg)) { x.fillStyle = q.tipo === 'falta' ? cor('--falta') : cor('--let'); x.fillRect(X(q.start), y0, Math.max(2, X(q.end) - X(q.start)), hh); }
      if (cheio && sg.destaque) { x.fillStyle = '#fff'; x.fillRect(X(sg.start), y0 - 4, Math.max(2, X(sg.end) - X(sg.start)), 3); }
      if (cheio && sg.ajuste_placar) { x.fillStyle = cor('--p2'); x.fillRect(X(sg.start), y0 - 8, 3, hh + 10); }
      if (cheio && X(sg.end) - X(sg.start) > 22) { x.fillStyle = '#0D1015'; x.font = '600 11px Inter, Segoe UI'; x.fillText(sg.dupla_falta ? 'DF' : String(sg.index), X(sg.start) + 3, y0 + hh - 8); }
    }
    for (const q of e.anteriores) { x.fillStyle = q.tipo === 'falta' ? cor('--falta') : cor('--let'); x.fillRect(X(q.start), y0, Math.max(2, X(q.end) - X(q.start)), hh); }
    if (e.mark_start !== null && vis(e.mark_start, t)) { x.fillStyle = cor('--ok'); x.fillRect(X(e.mark_start), y0, Math.max(2, X(t) - X(e.mark_start)), hh); }
    if (cheio) {
      for (const bl of [...(e.bloopers || []), ...(e.blooper_pendente ? [e.blooper_pendente] : [])]) {
        if (!vis(bl.start, bl.end)) continue;
        x.fillStyle = cor('--lance'); x.fillRect(X(bl.start), 2, Math.max(3, X(bl.end) - X(bl.start)), 5);
        if (bl.tags && bl.tags.length) { x.fillStyle = cor('--acento'); x.beginPath(); x.arc((X(bl.start) + X(bl.end)) / 2, y0 + hh + 5, 3, 0, 7); x.fill(); }
      }
      if (e.blooper_inicio !== null && vis(e.blooper_inicio, t)) { x.fillStyle = cor('--lance'); x.fillRect(X(e.blooper_inicio), 2, Math.max(3, X(t) - X(e.blooper_inicio)), 5); }
      if (e.game_start !== null && vis(e.game_start, e.game_start)) { x.fillStyle = cor('--falta'); x.fillRect(X(e.game_start) - 1, y0 - 3, 2, hh + 6); }
      x.fillStyle = cor('--acento'); x.fillRect(X(t) - 1, 0, 2, h);
    } else {
      x.strokeStyle = '#fff'; x.lineWidth = 1; x.strokeRect(X(z0) + 0.5, 0.5, Math.max(2, X(z1) - X(z0)) - 1, h - 1);
      x.fillStyle = cor('--acento'); x.fillRect(X(t) - 1, 0, 2, h);
    }
  }
}

function ligarLinhaTempo() {
  const seek = (ev, quem) => {
    const c = ev.currentTarget || $(quem === 'zoom' ? '#m-zoom' : '#m-todo');
    const r = c.getBoundingClientRect(), f = Math.max(0, Math.min(1, (ev.clientX - r.left) / r.width));
    const v = video();
    v.pause();
    if (quem === 'zoom') { const [z0, z1] = M.zoomFixo || janelaZoom(v.currentTime); v.currentTime = z0 + f * (z1 - z0); }
    else v.currentTime = f * M.dur;
  };
  for (const [id, quem] of [['#m-zoom', 'zoom'], ['#m-todo', 'todo']]) {
    const c = $(id);
    c.addEventListener('mousedown', (ev) => { M.arrastando = quem; M.zoomFixo = quem === 'zoom' ? janelaZoom(video().currentTime) : null; seek(ev, quem); });
    c.addEventListener('mousemove', (ev) => { if (M.arrastando === quem && ev.buttons) seek(ev, quem); });
  }
  window.addEventListener('mouseup', () => { M.arrastando = null; M.zoomFixo = null; });
}

/* ── teclado ────────────────────────────────────────────────────────── */
function teclado(ev) {
  if (!M.aberto) return;
  if (ev.target.matches && ev.target.matches('input, select, textarea')) return;
  if (ev.ctrlKey || ev.altKey || ev.metaKey) return;
  const e = M.estado, k = ev.key, editor = e.fase === 'placar';
  const comando = (nome) => { ev.preventDefault(); if (!ev.repeat) enviar(nome); };
  // teclas fixas das etapas (respostas)
  if (e.fase === 'lance_tags' && /^[1-9]$/.test(k)) { comando(k); return; }
  if (e.fase === 'lance_tags' && normTecla(k) === (P.atalhos || PADRAO_ATALHOS).nova) { ev.preventDefault(); abrirNovaTag(); return; }
  if (M.tagModo > Date.now() && /^[1-9]$/.test(k)) { ev.preventDefault(); alternarTag(+k - 1); M.tagModo = Date.now() + 3000; return; }
  if (editor) {
    const mapa = { ArrowLeft: 'left', ArrowRight: 'right', ArrowUp: 'up', ArrowDown: 'down', '+': '+', '=': '+', '-': '-', _: '-', t: 'tb', T: 'tb', Enter: 'enter', Escape: 'esc' };
    if (mapa[k]) comando(mapa[k]);
    else if (acaoDaTecla(k) === 'x') comando('x');
    return;
  }
  if (k === 'Escape') { if (M.tagModo > Date.now()) { M.tagModo = 0; M.assinatura = ''; ev.preventDefault(); return; } comando('esc'); return; }
  if (k === 'Enter') { comando('enter'); return; }
  if (/^[0-2]$/.test(k)) { comando(k); return; }   // 1/2 = vencedor; 0 = lance sem jogador
  const acao = acaoDaTecla(k);
  if (!acao) return;
  ev.preventDefault();
  switch (acao) {
    case 'play': if (!ev.repeat) alternarPlay(); return;
    case 'voltar': pular(-(ev.shiftKey ? (P.pulo <= 1 ? 0.5 : 1) : P.pulo)); return;
    case 'avancar': pular(ev.shiftKey ? (P.pulo <= 1 ? 0.5 : 1) : P.pulo); return;
    case 'quadro-': pular(-1 / M.fps); return;
    case 'quadro+': pular(1 / M.fps); return;
    case 'vel-': mudarVel(M.vel - 1); return;
    case 'vel+': mudarVel(M.vel + 1); return;
    case 'sair': sairMarcador(); return;
    case 'ir': focarIrPara(); return;
    case 't': M.tagModo = M.tagModo > Date.now() ? 0 : Date.now() + 3000; M.assinatura = ''; return;
    default: comando(acao);
  }
}

function comecar() {
  document.addEventListener('click', (ev) => { const b = ev.target.closest && ev.target.closest('#marcador button'); if (b) b.blur(); });
  $('#m-sair').onclick = sairMarcador;
  $('#m-sugerir').onclick = sugerirDeNovo;
  $('#m-ir').onkeydown = (ev) => {
    if (ev.key === 'Enter') { ev.preventDefault(); if (irPara(ev.target.value)) { ev.target.value = ''; ev.target.blur(); } }
    else if (ev.key === 'Escape') { ev.target.value = ''; ev.target.blur(); }
  };
  $('#m-play').onclick = alternarPlay;
  document.querySelectorAll('[data-acao]').forEach((b) => b.onclick = () => pular(b.dataset.acao === 'voltar' ? -P.pulo : P.pulo));
  $('#m-video').addEventListener('click', alternarPlay);
  document.addEventListener('keydown', teclado);
  ligarLinhaTempo();
  iniciar();
}

if (window.pywebview && window.pywebview.api) comecar();
else if (location.search.includes('navegador')) {
  // modo de teste num navegador comum: a mesma Api, por HTTP (app.py --navegador)
  window.pywebview = { api: new Proxy({}, { get: (_, nome) => (...args) =>
    fetch('/api/' + nome, { method: 'POST', body: JSON.stringify(args) }).then((r) => r.json()) }) };
  window.addEventListener('DOMContentLoaded', comecar);
} else window.addEventListener('pywebviewready', comecar);
