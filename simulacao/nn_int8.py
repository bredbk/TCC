"""Motor de inferência int8 (estilo TFLite Micro) + quantização pós-treino.

Executa de verdade a aritmética inteira: pesos int8 por canal, ativações int8
(escala por tensor), acumulador int32 (aqui em float64, exato para estes tamanhos),
reescala por canal e saturação. Contabiliza MACs, bytes e arena para o modelo de hardware.
"""
from dataclasses import dataclass, field
import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

CROP_X0, CROP_Y0, CROP = 48, 8, 224     # recorte central 224x224 do QVGA (cobre o disco do espelho)


# ---------------------------------------------------------------- pré-processamento
def preprocessar(frame565, fator, sim=None):
    """Recorta 224x224, expande 565->888 e reduz por média inteira (fator x fator). -> uint8 (S,S,3)"""
    f = frame565[CROP_Y0:CROP_Y0 + CROP, CROP_X0:CROP_X0 + CROP]
    r5 = (f >> 11) & 0x1F; g6 = (f >> 5) & 0x3F; b5 = f & 0x1F
    rgb = np.stack([(r5 << 3) | (r5 >> 2), (g6 << 2) | (g6 >> 4), (b5 << 3) | (b5 >> 2)], -1).astype(np.int32)
    s = CROP // fator
    acc = rgb.reshape(s, fator, s, fator, 3).sum(axis=(1, 3))
    out = (acc // (fator * fator)).astype(np.uint8)
    if sim is not None:
        n = CROP * CROP
        sim.ler_bytes("pre:leitura", n * 2, "psram")
        sim.ops("pre:unpack+soma", alu=n * 12, branch=n * 0.2)
        sim.ops("pre:media", alu=s * s * 3 * 3)
    return out


# ---------------------------------------------------------------- operadores
def _janelas(x, k, stride):
    p = k // 2
    xp = np.pad(x, ((p, p), (p, p), (0, 0)))
    win = sliding_window_view(xp, (k, k), axis=(0, 1))     # (H',W',C,k,k)
    return win[::stride, ::stride]


def _conv(x, w, stride):
    k = w.shape[0]
    win = _janelas(x, k, stride)
    ho, wo, c = win.shape[:3]
    m = win.transpose(0, 1, 3, 4, 2).reshape(ho * wo, -1)
    return (m @ w.reshape(-1, w.shape[-1])).reshape(ho, wo, -1)


def _dw(x, w, stride):
    win = _janelas(x, w.shape[0], stride)
    return np.einsum("hwckl,klc->hwc", win, w, optimize=True)


@dataclass
class Camada:
    tipo: str                 # 'conv' | 'dw'
    w: np.ndarray             # float (k,k,cin,cout) ou (k,k,c)
    b: np.ndarray
    stride: int
    relu6: bool
    # preenchidos na quantização
    wq: np.ndarray = None
    bq: np.ndarray = None
    mult: np.ndarray = None
    zx: int = 0
    zy: int = 0
    sy: float = 1.0
    qmax: int = 127
    qmin: int = -128

    def macs(self, in_hw):
        ho, wo = -(-in_hw[0] // self.stride), -(-in_hw[1] // self.stride)
        k = self.w.shape[0]
        if self.tipo == "conv":
            return ho * wo * k * k * self.w.shape[2] * self.w.shape[3]
        return ho * wo * k * k * self.w.shape[2]


def forward_float(camadas, x01):
    """x01: float (H,W,3) em [0,1]. Retorna lista de ativações por camada (para calibrar)."""
    acts = []
    x = x01.astype(np.float64)
    for c in camadas:
        y = (_conv(x, c.w, c.stride) if c.tipo == "conv" else _dw(x, c.w, c.stride)) + c.b
        if c.relu6:
            y = np.clip(y, 0, 6)
        acts.append(y)
        x = y
    return acts


def quantizar(camadas, amostras_u8):
    """Quantização pós-treino estática com calibração (percentil 99,99 das ativações)."""
    maximos = np.zeros(len(camadas))
    for a in amostras_u8:
        for i, y in enumerate(forward_float(camadas, a / 255.0)):
            maximos[i] = max(maximos[i], np.percentile(np.abs(y), 99.99))
    sx, zx = 1 / 255.0, -128                      # entrada uint8 -> int8
    for i, c in enumerate(camadas):
        eixo = (0, 1, 2) if c.tipo == "conv" else (0, 1)
        sw = np.maximum(np.abs(c.w).max(axis=eixo), 1e-8) / 127.0      # por canal de saída
        c.wq = np.clip(np.round(c.w / sw), -127, 127).astype(np.int8)
        c.bq = np.round(c.b / (sx * sw)).astype(np.int64)
        c.zx = zx
        if c.relu6:
            top = min(6.0, max(maximos[i], 1e-3))
            c.sy, c.zy = top / 255.0, -128
        else:
            c.sy, c.zy = max(maximos[i], 1e-3) / 127.0, 0
        c.mult = (sx * sw) / c.sy
        sx, zx = c.sy, c.zy
    return camadas


def forward_int8(camadas, x_u8, sim=None, nome="nn"):
    """Inferência int8. Retorna saída em float (dequantizada) e estatísticas."""
    x = x_u8.astype(np.int64) - 128                # zero-point -128
    hw = x.shape[:2]
    stats = []
    for i, c in enumerate(camadas):
        xi = (x - c.zx).astype(np.float64)         # preenchimento com zero real = zero-point
        acc = (_conv(xi, c.wq.astype(np.float64), c.stride) if c.tipo == "conv"
               else _dw(xi, c.wq.astype(np.float64), c.stride)) + c.bq
        y = np.round(acc * c.mult) + c.zy
        y = np.clip(y, -128 if c.relu6 else -128, 127)
        if c.relu6:
            y = np.maximum(y, c.zy)
        x_prev_bytes = x.size
        x = y.astype(np.int64)
        m = c.macs(hw)
        stats.append(dict(camada=i, tipo=c.tipo, macs=m, pesos=c.wq.size, in_b=x_prev_bytes,
                          out_b=x.size, out_elems=x.size))
        hw = x.shape[:2]
        if sim is not None:
            sim.macs(f"{nome}:{c.tipo}", m, dw=(c.tipo == "dw"))
            sim.ler_bytes(f"{nome}:pesos", c.wq.size + 4 * c.bq.size, "flash")
            reg = "sram" if (x_prev_bytes + x.size) <= sim.mem.cap["sram"] else "psram"
            sim.ler_bytes(f"{nome}:ativ", x_prev_bytes + x.size, reg)
            sim.ops(f"{nome}:requant", alu=x.size * 5, mul=x.size)
    saida = (x - camadas[-1].zy) * camadas[-1].sy
    return saida, stats


def resumo_modelo(camadas, in_hw):
    """MACs, parâmetros e arena de tensores (pico entrada+saída, modelo linear)."""
    hw = in_hw; macs = params = 0; pico = 0
    cin = 3
    for c in camadas:
        ho, wo = -(-hw[0] // c.stride), -(-hw[1] // c.stride)
        cout = c.w.shape[3] if c.tipo == "conv" else c.w.shape[2]
        macs += c.macs(hw)
        params += c.w.size + c.b.size
        pico = max(pico, hw[0] * hw[1] * cin + ho * wo * cout)
        hw, cin = (ho, wo), cout
    return dict(macs=macs, params=params, arena_bytes=pico, flash_bytes=params + 0, grade=hw)


def decodificar(saida, limiar, passo_px=16.0, sim=None):
    """FOMO-like: saída (G,G,3)=[obj, dx, dy]. Escolhe a melhor célula; centroide = célula + offset.
    Devolve (detectou, cx, cy) em pixels do QVGA original."""
    g = saida.shape[0]
    obj = 1 / (1 + np.exp(-saida[..., 0]))
    i = np.unravel_index(np.argmax(obj), obj.shape)
    if sim is not None:
        sim.ops("dec:varredura", alu=g * g * 25, branch=g * g * 3)   # float/sigmoide aproximados
    if obj[i] < limiar:
        return False, -1.0, -1.0, float(obj[i])
    ox = 1 / (1 + np.exp(-saida[i[0], i[1], 1]))
    oy = 1 / (1 + np.exp(-saida[i[0], i[1], 2]))
    cx = CROP_X0 + (i[1] + ox) * passo_px
    cy = CROP_Y0 + (i[0] + oy) * passo_px
    return True, float(cx), float(cy), float(obj[i])
