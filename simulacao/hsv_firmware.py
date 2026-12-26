"""Firmware HSV simulado: executa em aritmética inteira (como no ESP32-S3) sobre o
frame RGB565 e cobra os ciclos de cada etapa no modelo de hardware.

Etapas: (1) leitura do frame (PSRAM), (2) RGB565 -> RGB888 -> HSV inteiro com saída
antecipada, (3) limiarização, (4) componentes conexos 8-vizinhança, (5) filtro de forma
(área, razão de aspecto e preenchimento) e (6) centroide.
"""
from dataclasses import dataclass
import numpy as np


@dataclass
class HsvCfg:
    h_min: int = 8
    h_max: int = 30      # H em escala 0..255 (6 setores de 43)
    s_min: int = 110
    v_min: int = 90
    decim: int = 1       # 1 = QVGA completo; 2 = QQVGA por subamostragem
    area_min: int = 6
    forma: bool = True   # aplica filtro de forma (aspecto e preenchimento)


def hsv_int(r, g, b):
    """RGB888 -> (H 0..255, S 0..255, V 0..255) com inteiros. Vetorizado."""
    r = r.astype(np.int32); g = g.astype(np.int32); b = b.astype(np.int32)
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    dl = mx - mn
    safe = np.where(dl == 0, 1, dl)
    smx = np.where(mx == 0, 1, mx)
    s = (dl * 255) // smx
    h = np.where(mx == r, (43 * (g - b)) // safe,
        np.where(mx == g, 85 + (43 * (b - r)) // safe,
                 171 + (43 * (r - g)) // safe))
    h = np.where(dl == 0, 0, h) & 0xFF
    return h, s, mx


def _componentes(mask):
    """Rotulação 8-conexa simples (union-find) apenas sobre pixels do mask (esparso)."""
    ys, xs = np.nonzero(mask)
    n = len(ys)
    if n == 0:
        return []
    idx = {(int(y), int(x)): i for i, (y, x) in enumerate(zip(ys, xs))}
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for (y, x), i in idx.items():
        for dy, dx in ((-1, -1), (-1, 0), (-1, 1), (0, -1)):
            j = idx.get((y + dy, x + dx))
            if j is not None:
                a, b = find(i), find(j)
                if a != b:
                    parent[a] = b
    grupos = {}
    for (y, x), i in idx.items():
        grupos.setdefault(find(i), []).append((y, x))
    return [np.array(g) for g in grupos.values()]


def detectar(sim, frame565, cfg: HsvCfg):
    """Retorna (detectou, cx, cy) nas coordenadas do frame original (QVGA)."""
    d = cfg.decim
    f = frame565[::d, ::d]
    h_, w_ = f.shape
    n = h_ * w_

    # 1) leitura do frame (buffer da câmera em PSRAM)
    sim.ler_bytes("hsv:leitura", n * 2, "psram")

    # 2) conversão + limiares com saída antecipada (custo depende dos dados)
    r5 = (f >> 11) & 0x1F; g6 = (f >> 5) & 0x3F; b5 = f & 0x1F
    r = (r5 << 3) | (r5 >> 2); g = (g6 << 2) | (g6 >> 4); b = (b5 << 3) | (b5 >> 2)
    h, s, v = hsv_int(r, g, b)

    sim.ops("hsv:unpack+maxmin", alu=n * 14, branch=n * 1)         # unpack e max/min, teste de V
    pass_v = v >= cfg.v_min
    nv = int(pass_v.sum())
    sim.ops("hsv:delta+S", alu=nv * 4, mul=nv * 2, branch=nv * 1)  # S testado por multiplicação
    dl = np.maximum(np.maximum(r, g), b).astype(np.int32) - np.minimum(np.minimum(r, g), b)
    pass_s = pass_v & (dl * 255 >= cfg.s_min * v)
    ns = int(pass_s.sum())
    sim.ops("hsv:matiz", alu=ns * 6, mul=ns * 1, div=ns * 1, branch=ns * 2)
    mask = pass_s & (h >= cfg.h_min) & (h <= cfg.h_max)
    npx = int(mask.sum())

    # 3-5) componentes conexos e filtro de forma
    sim.ops("hsv:varredura-mascara", alu=n * 1, branch=n * 0.5)
    comps = _componentes(mask)
    sim.ops("hsv:rotulacao", alu=npx * 30, branch=npx * 8)
    melhor, melhor_area = None, 0
    for c in comps:
        area = len(c)
        if area < cfg.area_min:
            continue
        y0, x0 = c.min(0); y1, x1 = c.max(0)
        bw, bh = x1 - x0 + 1, y1 - y0 + 1
        if cfg.forma:
            asp = bw / bh
            fill = area / (bw * bh)
            if not (0.5 <= asp <= 2.0 and fill >= 0.5):
                continue
        if area > melhor_area:
            melhor, melhor_area = c, area
    sim.ops("hsv:forma+centroide", alu=len(comps) * 20 + npx * 4, div=2 * max(len(comps), 1))
    if melhor is None:
        return False, -1.0, -1.0
    cy, cx = melhor.mean(0)
    return True, float(cx * d + (d - 1) / 2), float(cy * d + (d - 1) / 2)
