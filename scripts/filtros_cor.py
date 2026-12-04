"""Filtros de cor predefinidos para os vídeos gerados.

Cada filtro vira uma tabela por canal (cv2.LUT) + um ajuste de saturação,
o que é rápido o bastante para rodar quadro a quadro no render.
O placar é desenhado depois, então ele não pega a cor do filtro.
"""

import cv2
import numpy as np

# id -> (nome na tela, parâmetros)
#   sat: saturação (1 = igual)       contraste: curva em S (1 = igual)
#   brilho: soma no tom (-1..1)      gama: <1 clareia os meios-tons
#   preto: escurece o preto (tira a névoa)   desbotar: levanta o preto        quente: + vermelho / - azul (negativo = frio)
#   sombra / luz: (b, g, r) somados nas sombras / nas luzes (cinema)
FILTROS = {
    "natural": ("Natural", {}),
    "vivo": ("Vivo", {"sat": 1.40, "contraste": 1.12, "preto": 0.04}),
    "saibro": ("Saibro quente", {"sat": 1.25, "contraste": 1.15, "quente": 0.04, "preto": 0.03}),
    "verao": ("Verão", {"sat": 1.35, "brilho": 0.03, "gama": 0.85, "quente": 0.06, "preto": 0.02}),
    "tv": ("Transmissão", {"sat": 1.15, "contraste": 1.30, "quente": -0.02, "preto": 0.07}),
    "cinema": ("Cinema", {"sat": 1.10, "contraste": 1.20, "sombra": (0.07, 0.03, -0.03), "luz": (-0.05, 0.0, 0.04)}),
    "retro": ("Retrô", {"sat": 0.80, "contraste": 0.92, "desbotar": 0.08, "quente": 0.05}),
    "pb": ("Preto e branco", {"sat": 0.0, "contraste": 1.25}),
}


def lista():
    return [{"id": k, "nome": v[0]} for k, v in FILTROS.items()]


def _curvas(p):
    """Tabela 256x1x3 (BGR) com tom, contraste e cor por canal."""
    x = np.linspace(0.0, 1.0, 256)
    preto = p.get("preto", 0.0)
    x = np.clip((x - preto) / (1.0 - preto), 0.0, 1.0)
    y = x ** p.get("gama", 1.0) + p.get("brilho", 0.0)
    k = p.get("contraste", 1.0)
    if k > 1.0:    # curva em S suave: mais contraste no meio, sem estourar as pontas
        sig = lambda v: 1.0 / (1.0 + np.exp(-(v - 0.5) * 8.0))
        s = (sig(np.clip(y, 0, 1)) - sig(0.0)) / (sig(1.0) - sig(0.0))
        y = y + (s - y) * min(1.0, (k - 1.0) * 2.5)
    elif k < 1.0:  # menos contraste: aproxima do cinza médio
        y = 0.5 + (y - 0.5) * k
    lift = p.get("desbotar", 0.0)
    y = lift + y * (1.0 - lift)
    q = p.get("quente", 0.0)
    canais = []
    for i, ajuste in enumerate((-q, q * 0.25, q)):   # B, G, R
        c = y + ajuste * (1 - np.abs(y - 0.5))
        if "sombra" in p:
            c = c + p["sombra"][i] * (1 - y) ** 2
        if "luz" in p:
            c = c + p["luz"][i] * y ** 2
        canais.append(c)
    lut = np.clip(np.stack(canais, axis=-1) * 255.0 + 0.5, 0, 255).astype(np.uint8)
    return lut.reshape(256, 1, 3)


class Filtro:
    def __init__(self, nome):
        self.p = FILTROS.get(nome or "natural", FILTROS["natural"])[1]
        self.lut = _curvas(self.p) if self.p else None
        self.sat = self.p.get("sat", 1.0)
        # saturação = mistura com o cinza (luma BT.601), numa matriz 3x3 só
        w = np.array([0.114, 0.587, 0.299])   # pesos B, G, R
        self.matriz = (self.sat * np.eye(3) + (1.0 - self.sat) * np.tile(w, (3, 1))).astype(np.float32)

    def __bool__(self):
        return bool(self.p)

    def aplicar(self, frame):
        """Recebe e devolve um quadro BGR uint8."""
        if not self.p:
            return frame
        if abs(self.sat - 1.0) > 1e-3:
            frame = cv2.transform(frame, self.matriz)
        return cv2.LUT(frame, self.lut)
