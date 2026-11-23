"""Placar estilo transmissão de TV para os vídeos de highlights.

Desenha o placar uma vez por ponto (com Pillow, fontes suavizadas) e depois só
mistura essa imagem em cada quadro — rápido mesmo em vídeo 1080p/4K.
"""

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

FONTES = Path(r"C:\Windows\Fonts")
FONTE_NOME = ["Montserrat-ExtraBold.otf", "segoeuib.ttf", "arialbd.ttf"]
FONTE_NUM = ["Montserrat-Bold.otf", "segoeuib.ttf", "arialbd.ttf"]

FUNDO = (14, 20, 32, 232)        # azul quase preto
DESTAQUE = (46, 196, 166, 255)   # verde-água
TEXTO = (255, 255, 255, 255)
TEXTO_FRACO = (215, 220, 228, 255)
LINHA = (255, 255, 255, 38)


def _fonte(nomes, tamanho):
    for n in nomes:
        try:
            return ImageFont.truetype(str(FONTES / n), tamanho)
        except OSError:
            continue
    return ImageFont.load_default()


def sacador(placar, primeiro_saque):
    """0 = jogador 1, 1 = jogador 2, None = desconhecido."""
    if primeiro_saque not in (1, 2):
        return None
    jogados = sum(sum(s) for s in placar.get("sets", [])) + sum(placar.get("games", [0, 0]))
    quem = (primeiro_saque - 1 + jogados) % 2
    if placar.get("in_tiebreak"):
        n = sum(placar.get("pt_raw", [0, 0]))
        if ((n + 1) // 2) % 2 == 1:   # tie-break: troca depois do 1º ponto e a cada 2
            quem = 1 - quem
    return quem


def textos_pontos(placar):
    pr = placar.get("pt_raw")
    if pr is None:   # dados antigos sem pt_raw
        partes = placar.get("point_str", "0 - 0").split(" - ")
        return partes if len(partes) == 2 else ["", ""]
    if placar.get("in_tiebreak"):
        return [str(pr[0]), str(pr[1])]
    if pr[0] >= 3 and pr[1] >= 3:
        if pr[0] == pr[1]:
            return ["40", "40"]
        return ["AD", "40"] if pr[0] > pr[1] else ["40", "AD"]
    nomes = ["0", "15", "30", "40"]
    return [nomes[min(pr[0], 3)], nomes[min(pr[1], 3)]]


def montar(placar, p1, p2, largura, altura, primeiro_saque=None, duvida=False, selo=None):
    """Retorna (x, y, rgb_bgr float32, alfa float32) para misturar no quadro."""
    k = altura / 1080.0
    sets = placar.get("sets", [])
    games = placar.get("games", [0, 0])
    pontos = textos_pontos(placar)
    saca = sacador(placar, primeiro_saque)

    f_nome = _fonte(FONTE_NOME, max(10, round(27 * k)))
    f_num = _fonte(FONTE_NUM, max(10, round(28 * k)))
    linha_h = round(56 * k)
    pad = round(18 * k)
    bola_w = round(26 * k)
    col_set = round(44 * k)
    col_atual = round(50 * k)
    col_pts = round(72 * k)

    nomes = [p1.upper()[:16], p2.upper()[:16]]
    medidor = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    w_nome = max(medidor.textlength(n, font=f_nome) for n in nomes) + round(22 * k)

    largura_box = int(pad + bola_w + w_nome + col_set * len(sets) + col_atual + col_pts + pad * 0.4)
    altura_box = linha_h * 2
    selos = ([("????", (255, 166, 0, 245))] if duvida else []) + ([(selo, (230, 60, 60, 245))] if selo else [])
    gap = round(10 * k)
    larg_selos = [round(max(92 * k, medidor.textlength(t, font=f_num) + 30 * k)) for t, _ in selos]
    img = Image.new("RGBA", (largura_box + sum(gap + w for w in larg_selos), altura_box), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, largura_box - 1, altura_box - 1], radius=round(9 * k), fill=FUNDO)
    sx = largura_box
    for (texto_selo, cor), sw in zip(selos, larg_selos):   # ???? = placar corrigido; FALHA = lance ruim
        sx += gap
        sh = round(46 * k)
        sy = (altura_box - sh) // 2
        d.rounded_rectangle([sx, sy, sx + sw, sy + sh], radius=round(8 * k), fill=cor)
        d.text((sx + sw / 2, sy + sh / 2), texto_selo, font=f_num,
               fill=FUNDO[:3] + (255,) if cor[0] == 255 else (255, 255, 255, 255), anchor="mm")
        sx += sw

    x_sets = pad + bola_w + w_nome
    x_atual = x_sets + col_set * len(sets)
    d.line([(pad, linha_h), (x_atual - round(6 * k), linha_h)], fill=LINHA, width=max(1, round(1.5 * k)))
    d.line([(x_atual + col_atual, linha_h), (largura_box - pad * 0.4, linha_h)], fill=LINHA,
           width=max(1, round(1.5 * k)))

    for r in range(2):
        cy = r * linha_h + linha_h // 2
        if saca == r:
            raio = round(5.5 * k)
            cx = pad + round(5 * k)
            d.ellipse([cx - raio, cy - raio, cx + raio, cy + raio], fill=DESTAQUE)
        d.text((pad + bola_w, cy), nomes[r], font=f_nome, fill=TEXTO, anchor="lm")

        x = x_sets
        for s in sets:
            ganhou = s[r] > s[1 - r]
            d.text((x + col_set / 2, cy), str(s[r]), font=f_num, fill=DESTAQUE if ganhou else TEXTO_FRACO,
                   anchor="mm")
            x += col_set

        m = round(6 * k)
        d.rectangle([x + m // 2, r * linha_h + m, x + col_atual - m // 2, (r + 1) * linha_h - m], fill=DESTAQUE)
        d.text((x + col_atual / 2, cy), str(games[r] if r < len(games) else 0), font=f_num,
               fill=FUNDO[:3] + (255,), anchor="mm")
        x += col_atual
        d.text((x + col_pts / 2, cy), pontos[r], font=f_num, fill=TEXTO, anchor="mm")

    arr = np.asarray(img, dtype=np.float32)
    rgb = arr[:, :, 2::-1].copy()            # RGBA -> BGR
    alfa = arr[:, :, 3:4] / 255.0
    margem = round(40 * k)
    return margem, margem, rgb, alfa


def aplicar(quadro, sobreposicao):
    x, y, rgb, alfa = sobreposicao
    h = min(rgb.shape[0], quadro.shape[0] - y)
    w = min(rgb.shape[1], quadro.shape[1] - x)
    if h <= 0 or w <= 0:
        return
    roi = quadro[y:y + h, x:x + w].astype(np.float32)
    a = alfa[:h, :w]
    quadro[y:y + h, x:x + w] = (roi * (1.0 - a) + rgb[:h, :w] * a).astype(np.uint8)
