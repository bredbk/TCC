"""Treina ML e TINY com cenas sintéticas (PyTorch) e exporta pesos já com BatchNorm dobrado.
Uso: python3 treino.py [n_treino] [epocas]
"""
import sys, pickle, time
import numpy as np
from multiprocessing import Pool
from scene import render, CONDITIONS
from nn_int8 import preprocessar, CROP_X0, CROP_Y0
from modelos import ML, TINY, construir_torch, exportar_camadas

GRID, CELL = 14, 16.0


def alvo(fr):
    t = np.zeros((GRID, GRID, 3), np.float32)
    if fr["present"]:
        ux = (fr["cx"] - CROP_X0) / CELL
        uy = (fr["cy"] - CROP_Y0) / CELL
        j, i = int(ux), int(uy)
        if 0 <= i < GRID and 0 <= j < GRID:
            t[i, j] = (1.0, ux - j, uy - i)
    return t


def _gerar(args):
    seed, n = args
    rng = np.random.default_rng(seed)
    X2, X4, T = [], [], []
    for i in range(n):
        fr = render(rng, CONDITIONS[i % len(CONDITIONS)])
        X2.append(preprocessar(fr["rgb565"], 2))
        X4.append(preprocessar(fr["rgb565"], 4))
        T.append(alvo(fr))
    return np.stack(X2), np.stack(X4), np.stack(T)


def gerar(n, seed0):
    k = 4
    with Pool(k) as p:
        partes = p.map(_gerar, [(seed0 + i, n // k) for i in range(k)])
    return [np.concatenate([p[j] for p in partes]) for j in range(3)]


def treinar(cfg, X, T, Xv, Tv, epocas, seed=0):
    import torch, torch.nn.functional as F
    torch.manual_seed(seed); torch.set_num_threads(4)
    m = construir_torch(cfg["spec"])
    opt = torch.optim.AdamW(m.parameters(), 3e-3, weight_decay=1e-4)
    bs = 64
    passos = epocas * (len(X) // bs)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, 6e-3, total_steps=passos)
    Xt = torch.from_numpy(X).permute(0, 3, 1, 2).contiguous()
    Tt = torch.from_numpy(T).permute(0, 3, 1, 2).contiguous()
    Xvt = torch.from_numpy(Xv).permute(0, 3, 1, 2).contiguous()
    Tvt = torch.from_numpy(Tv).permute(0, 3, 1, 2).contiguous()

    def perda(out, t):
        l_obj = F.binary_cross_entropy_with_logits(out[:, 0], t[:, 0], pos_weight=torch.tensor(12.0))
        pos = t[:, 0] > 0.5
        if pos.any():
            l_off = ((torch.sigmoid(out[:, 1:]) - t[:, 1:]) ** 2).sum(1)[pos].mean()
        else:
            l_off = torch.zeros(())
        return l_obj + 5 * l_off

    t0 = time.time()
    for ep in range(epocas):
        m.train()
        perm = torch.randperm(len(Xt))
        tot = 0.0
        for k in range(len(Xt) // bs):
            idx = perm[k * bs:(k + 1) * bs]
            x = Xt[idx].float() / 255.0
            t = Tt[idx].clone()
            if np.random.rand() < 0.5:                      # espelhamento horizontal
                x = x.flip(3); t = t.flip(3)
                pos = t[:, 0] > 0.5
                t[:, 1][pos] = 1 - t[:, 1][pos]
            if np.random.rand() < 0.5:                      # espelhamento vertical
                x = x.flip(2); t = t.flip(2)
                pos = t[:, 0] > 0.5
                t[:, 2][pos] = 1 - t[:, 2][pos]
            loss = perda(m(x), t)
            opt.zero_grad(); loss.backward(); opt.step(); sched.step()
            tot += loss.item()
        m.eval()
        with torch.no_grad():
            lv = np.mean([perda(m(Xvt[i:i + 100].float() / 255.0), Tvt[i:i + 100]).item()
                          for i in range(0, len(Xvt), 100)])
        print(f"[{cfg['nome']}] época {ep+1}/{epocas} treino {tot/(len(Xt)//bs):.4f} val {lv:.4f} "
              f"({time.time()-t0:.0f}s)", flush=True)
    m.eval()
    return m


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 6000
    ep = int(sys.argv[2]) if len(sys.argv) > 2 else 20
    t0 = time.time()
    X2, X4, T = gerar(n, 1000)
    V2, V4, VT = gerar(600, 5000)
    print(f"dados gerados em {time.time()-t0:.0f}s: {X2.shape} {X4.shape}", flush=True)
    for cfg, X, V in ((TINY, X4, V4), (ML, X2, V2)):
        m = treinar(cfg, X, T, V, VT, ep)
        camadas = exportar_camadas(m, cfg["spec"])
        with open(f"pesos_{cfg['nome'].lower()}.pkl", "wb") as f:
            pickle.dump(camadas, f)
        print("salvo", cfg["nome"], flush=True)
    np.savez_compressed("calib_amostras.npz", ml=X2[:120], tiny=X4[:120])
