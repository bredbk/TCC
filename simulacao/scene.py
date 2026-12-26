"""Gerador de cenas sintéticas para a visão catadióptrica (espelho convexo).

Cada frame simula o que a câmera (OV2640/OV5640) entregaria ao ESP32-S3:
imagem QVGA 320x240 em RGB565, com a imagem do campo vista através de um espelho
convexo (distorção radial), iluminação variável, ruído e objetos de distração.

O gabarito (posição real da bola) é calculado a partir da máscara da bola
renderizada, então é exato por construção.
"""
import numpy as np

W, H = 320, 240
CX0, CY0 = 160.0, 120.0
R_DISC = 112.0       # raio do disco do espelho na imagem (px)
R_BODY = 14.0        # raio ocupado pelo corpo do robô / suporte do espelho (px)
D_MAX = 150.0        # alcance radial mapeado (cm)
GAMMA = 1.5          # compressão radial do espelho convexo: d = D_MAX * rn**GAMMA

FIELD_X, FIELD_Y = 243.0, 182.0   # campo (cm)
BALL_R = 3.7                      # raio da bola (cm), ~7,4 cm de diâmetro

CONDITIONS = ("nominal", "dim", "warm", "clutter")


def _hsv_to_rgb(h, s, v):
    """h em graus, s e v em [0,1] -> RGB 0..255 (float)."""
    c = v * s
    hp = (h % 360.0) / 60.0
    x = c * (1 - abs(hp % 2 - 1))
    seg = int(hp) % 6
    r, g, b = [(c, x, 0), (x, c, 0), (0, c, x), (0, x, c), (x, 0, c), (c, 0, x)][seg]
    m = v - c
    return np.array([r + m, g + m, b + m]) * 255.0


def render(rng, cond="nominal", ball_prob=0.85):
    ys, xs = np.mgrid[0:H, 0:W].astype(np.float32)

    cx = CX0 + rng.uniform(-3, 3)
    cy = CY0 + rng.uniform(-3, 3)
    dx, dy = xs - cx, ys - cy
    r = np.hypot(dx, dy)
    in_disc = (r <= R_DISC) & (r >= R_BODY)

    rn = np.clip((r - R_BODY) / (R_DISC - R_BODY), 0, 1)
    d = D_MAX * rn ** GAMMA
    yaw = rng.uniform(0, 2 * np.pi)
    phi = np.arctan2(dy, dx) + yaw

    rx = rng.uniform(25, FIELD_X - 25)
    ry = rng.uniform(25, FIELD_Y - 25)
    X = rx + d * np.cos(phi)
    Y = ry + d * np.sin(phi)

    img = np.zeros((H, W, 3), np.float32)

    # --- piso: fora do campo (cinza escuro) e parede preta além de 25 cm
    img[:] = (55, 55, 60)
    dist_out = np.maximum.reduce([-X, X - FIELD_X, -Y, Y - FIELD_Y, np.zeros_like(X)])
    img[dist_out > 25] = (12, 12, 14)

    # --- campo verde com textura
    field = (X >= 0) & (X <= FIELD_X) & (Y >= 0) & (Y <= FIELD_Y)
    green = np.array([28, 110, 48], np.float32) * (1 + 0.08 * rng.standard_normal())
    img[field] = green

    # --- linhas brancas (borda e linha central)
    edge = np.minimum.reduce([X, FIELD_X - X, Y, FIELD_Y - Y])
    line = field & ((edge < 2.0) | (np.abs(X - FIELD_X / 2) < 1.0))
    img[line] = (225, 225, 225)

    # --- gols: amarelo (esquerda) e azul (direita)
    gy = (Y > 61) & (Y < 121)
    img[(X > -12) & (X <= 0) & gy] = (215, 190, 20)
    img[(X >= FIELD_X) & (X < FIELD_X + 12) & gy] = (25, 55, 190)

    # --- objetos de distração (discos coloridos), cada um com seu matiz
    n_dist = {"clutter": rng.integers(1, 4)}.get(cond, rng.integers(0, 2))
    dist_info = []
    for i in range(int(n_dist)):
        if cond == "clutter" or rng.random() < 0.3:
            hue = rng.uniform(10, 38)                       # laranja/âmbar: confunde HSV
        else:
            hue = rng.choice([0, 55, 120, 210, 280]) + rng.uniform(-8, 8)
        col = _hsv_to_rgb(hue, rng.uniform(0.6, 1.0), rng.uniform(0.6, 1.0))
        dxp = rng.uniform(-30, FIELD_X + 30)
        dyp = rng.uniform(-30, FIELD_Y + 30)
        rad = rng.uniform(3, 9)
        m = np.hypot(X - dxp, Y - dyp) < rad
        img[m] = col
        dist_info.append((dxp, dyp, rad, hue))

    # --- bola
    ball_present = rng.random() < ball_prob
    ball_mask = np.zeros((H, W), bool)
    if ball_present:
        while True:
            bx = rng.uniform(8, FIELD_X - 8)
            by = rng.uniform(8, FIELD_Y - 8)
            if np.hypot(bx - rx, by - ry) < D_MAX - 5:
                break
        hue = 20 + rng.uniform(-5, 5)
        base = _hsv_to_rgb(hue, rng.uniform(0.82, 0.95), 0.98)
        sx, sy = (X - bx) / BALL_R, (Y - by) / BALL_R
        rr = sx ** 2 + sy ** 2
        ball_mask = rr < 1.0
        nz = np.sqrt(np.clip(1 - rr, 0, 1))
        la = rng.uniform(0, 2 * np.pi)
        lam = 0.62 + 0.38 * np.clip(0.5 * (sx * np.cos(la) + sy * np.sin(la)) + 0.6 * nz, 0, 1)
        spec = 130 * np.clip(0.5 * (sx * np.cos(la + 0.4) + sy * np.sin(la + 0.4)) + 0.5 * nz - 0.78, 0, 1) ** 2 * 6
        shade = base[None, None, :] * lam[..., None] + spec[..., None]
        img[ball_mask] = shade[ball_mask]
    ball_mask &= in_disc

    # --- corpo do robô e fora do disco
    img[~in_disc] = 0.0

    # --- iluminação, balanço de branco, vinheta
    if cond == "dim":
        gain = rng.uniform(0.32, 0.6)
        noise = rng.uniform(6, 12)
        tint = rng.uniform(-0.05, 0.1)
    elif cond == "warm":
        gain = rng.uniform(1.1, 1.45)
        noise = rng.uniform(2, 6)
        tint = rng.uniform(0.18, 0.35)
    else:
        gain = rng.uniform(0.8, 1.2)
        noise = rng.uniform(2, 6)
        tint = rng.uniform(-0.08, 0.12)
    vig = 1 - 0.30 * rn ** 2
    img *= (gain * vig)[..., None]
    img[..., 0] *= 1 + tint
    img[..., 2] *= 1 - tint
    img += rng.standard_normal(img.shape).astype(np.float32) * noise
    img = np.clip(img, 0, 255)

    # --- sensor RGB565 (o que chega ao ESP32-S3 via DMA)
    r8, g8, b8 = img[..., 0].astype(np.uint16), img[..., 1].astype(np.uint16), img[..., 2].astype(np.uint16)
    rgb565 = ((r8 >> 3) << 11) | ((g8 >> 2) << 5) | (b8 >> 3)

    area = int(ball_mask.sum())
    present = bool(ball_present and area >= 8)
    if present:
        yy, xx = np.nonzero(ball_mask)
        tcx, tcy = float(xx.mean()), float(yy.mean())
    else:
        tcx = tcy = -1.0
    return {"rgb565": rgb565, "present": present, "cx": tcx, "cy": tcy,
            "area": area, "cond": cond}


def rgb565_to_rgb888(f):
    """Expansão 565 -> 888 como feita no firmware (replica os bits altos)."""
    r5 = (f >> 11) & 0x1F
    g6 = (f >> 5) & 0x3F
    b5 = f & 0x1F
    r = (r5 << 3) | (r5 >> 2)
    g = (g6 << 2) | (g6 >> 4)
    b = (b5 << 3) | (b5 >> 2)
    return np.stack([r, g, b], axis=-1).astype(np.uint8)


def make_dataset(n, seed, conds=CONDITIONS, balanced=True):
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n):
        c = conds[i % len(conds)] if balanced else rng.choice(conds)
        out.append(render(rng, c))
    return out


if __name__ == "__main__":
    import sys, time
    from PIL import Image
    rng = np.random.default_rng(1)
    t = time.time()
    frames = [render(rng, c) for c in CONDITIONS for _ in range(2)]
    print(f"{(time.time()-t)/len(frames)*1000:.1f} ms/frame")
    tiles = [Image.fromarray(rgb565_to_rgb888(f["rgb565"])) for f in frames]
    sheet = Image.new("RGB", (W * 4, H * 2))
    for i, t_ in enumerate(tiles):
        sheet.paste(t_, ((i % 4) * W, (i // 4) * H))
    sheet.save(sys.argv[1] if len(sys.argv) > 1 else "amostras.png")
    for f in frames:
        print(f["cond"], f["present"], round(f["cx"], 1), round(f["cy"], 1), f["area"])
