"""Orquestra a simulação: gera frames -> alimenta o "ESP32-S3" -> roda HSV / ML / TinyML /
híbrido -> compara acurácia, latência estimada, FPS e memória.

Uso: python3 run_sim.py [n_teste]
"""
import sys, json, pickle, time
import numpy as np

from scene import render, make_dataset, CONDITIONS, rgb565_to_rgb888
from esp32s3 import Esp32S3, Premissas
from hsv_firmware import HsvCfg, detectar as hsv_detectar
from nn_int8 import (quantizar, forward_int8, forward_float, preprocessar, decodificar,
                     resumo_modelo)
from modelos import ML, TINY
from avaliar import metricas

N_TESTE = int(sys.argv[1]) if len(sys.argv) > 1 else 800
SEED_CALIB, SEED_VAL, SEED_TESTE = 777, 888, 999


# ------------------------------------------------------------------ calibração do HSV
def calibrar_hsv(frames):
    """Calibra limiares por descida de coordenadas, maximizando F1 (como na bancada)."""
    grade = {"h_min": [2, 4, 6, 8, 10, 12, 14], "h_max": [18, 22, 26, 30, 34, 38, 42],
             "s_min": [60, 90, 120, 150, 180, 200], "v_min": [30, 50, 70, 90, 120, 150]}
    cfg = HsvCfg()
    sim = Esp32S3()

    def f1(c):
        res = []
        for fr in frames:
            det, px, py = hsv_detectar(sim, fr["rgb565"], c)
            res.append(dict(fr, det=det, px=px, py=py))
        return metricas(res)["f1"]

    melhor = f1(cfg)
    for _ in range(2):
        for k, vals in grade.items():
            for v in vals:
                c = HsvCfg(**{**cfg.__dict__, k: v})
                s = f1(c)
                if s > melhor + 1e-9:
                    melhor, cfg = s, c
    return cfg, melhor


# ------------------------------------------------------------------ detectores
def det_hsv(cfg):
    return lambda sim, f: hsv_detectar(sim, f, cfg)


def det_nn(camadas, fator, nome, limiar):
    def f(sim, fr):
        x = preprocessar(fr, fator, sim)
        y, _ = forward_int8(camadas, x, sim, nome)
        det, cx, cy, _ = decodificar(y, limiar, sim=sim)
        return det, cx, cy
    return f


def det_hibrido(cfg_hsv, cam_tiny, limiar):
    """HSV (barato) propõe o candidato; TinyML confirma. Posição vem do HSV (mais precisa)."""
    def f(sim, fr):
        dh, hx, hy = hsv_detectar(sim, fr, cfg_hsv)
        x = preprocessar(fr, TINY["fator"], sim)
        y, _ = forward_int8(cam_tiny, x, sim, "TINY")
        dt, tx, ty, _ = decodificar(y, limiar, sim=sim)
        if dh and dt and np.hypot(hx - tx, hy - ty) <= 24:
            return True, hx, hy
        return False, -1.0, -1.0
    return f


def escolher_limiar(camadas, fator, frames):
    saidas = []
    for fr in frames:
        x = preprocessar(fr["rgb565"], fator)
        y, _ = forward_int8(camadas, x)
        saidas.append(y)
    melhor, lim = -1, 0.5
    for t in np.arange(0.05, 0.96, 0.05):
        res = []
        for fr, y in zip(frames, saidas):
            det, cx, cy, _ = decodificar(y, t)
            res.append(dict(fr, det=det, px=cx, py=cy))
        f = metricas(res)["f1"]
        if f > melhor:
            melhor, lim = f, float(t)
    return lim, melhor


# ------------------------------------------------------------------ avaliação
def executar(nome, fn, frames, nn_otimizado=True):
    sim = Esp32S3(nn_otimizado=nn_otimizado)
    res, ms, logs = [], [], []
    for fr in frames:
        sim.reset_frame()
        det, px, py = fn(sim, fr["rgb565"])
        ms.append(sim.tempo_ms())
        logs.append(dict(sim.log))
        res.append(dict(fr, det=det, px=px, py=py, ms=ms[-1]))
    m = metricas(res)
    por_cond = {c: metricas([r for r in res if r["cond"] == c])["f1"] for c in CONDITIONS}
    media_ms = float(np.mean(ms))
    p = Premissas()
    fps = 1.0 / max(media_ms / 1e3, 1.0 / p.cam_fps_max)
    etapas = {}
    for lg in logs:
        for k, v in lg.items():
            etapas[k.split(":")[0]] = etapas.get(k.split(":")[0], 0.0) + v
    etapas = {k: v / len(logs) / p.clock_hz * 1e3 for k, v in etapas.items()}
    return dict(nome=nome, metricas=m, f1_por_condicao=por_cond, ms_medio=media_ms,
                ms_p95=float(np.percentile(ms, 95)), ms_max=float(np.max(ms)), fps=fps,
                etapas_ms=etapas), res


def memoria(abordagem, p=Premissas(), resumo=None):
    """Orçamento de memória do firmware (SRAM interna / PSRAM / flash)."""
    sim = Esp32S3(p)
    sim.mem.alocar("frame DMA x2 (QVGA RGB565)", 2 * 320 * 240 * 2, "psram")
    flash = 0
    if abordagem.startswith("HSV") or abordagem == "Híbrido":
        sim.mem.alocar("máscara + pool de rotulação", 320 * 240 // 8 + 8 * 1024, "sram")
    if resumo:
        flash += resumo["flash_bytes"]
        sim.mem.alocar("tensor arena", resumo["arena_bytes"] + 4096,
                       sim.mem.melhor_regiao(resumo["arena_bytes"] + 4096))
        sim.mem.alocar("tensor de entrada + saída", 224 * 224 * 3 // 4 + 1024, "sram")
    return dict(sram_kb=sim.mem.uso["sram"] / 1024, psram_kb=sim.mem.uso["psram"] / 1024,
                flash_kb=flash / 1024)


def main():
    t0 = time.time()
    print("Gerando frames de calibração/validação/teste ...", flush=True)
    calib = make_dataset(200, SEED_CALIB)
    val = make_dataset(300, SEED_VAL)
    teste = make_dataset(N_TESTE, SEED_TESTE)

    print("Calibrando HSV ...", flush=True)
    cfg_hsv, f1c = calibrar_hsv(calib)
    print("  limiares:", cfg_hsv, "F1 calibração", round(f1c, 3), flush=True)
    cfg_hsv2 = HsvCfg(**{**cfg_hsv.__dict__, "decim": 2, "area_min": 2})

    print("Quantizando modelos (int8) ...", flush=True)
    amostras = np.load("calib_amostras.npz")
    modelos = {}
    for cfg, chave in ((ML, "ml"), (TINY, "tiny")):
        with open(f"pesos_{chave}.pkl", "rb") as f:
            cams = pickle.load(f)
        s = 112 if chave == "ml" else 56
        resumo = resumo_modelo(cams, (s, s))
        quantizar(cams, amostras[chave][:60])
        lim, f1v = escolher_limiar(cams, cfg["fator"], val)
        modelos[chave] = dict(cams=cams, resumo=resumo, limiar=lim)
        print(f"  {cfg['nome']}: {resumo['macs']/1e6:.2f} M MACs, {resumo['params']} params, "
              f"arena {resumo['arena_bytes']/1024:.1f} KB, limiar {lim:.2f} (F1 val {f1v:.3f})", flush=True)

    ml, ti = modelos["ml"], modelos["tiny"]
    abordagens = [
        ("HSV QVGA 320x240", det_hsv(cfg_hsv), True, None),
        ("HSV QQVGA 160x120", det_hsv(cfg_hsv2), True, None),
        ("TinyML int8 (ESP-NN)", det_nn(ti["cams"], TINY["fator"], "TINY", ti["limiar"]), True, ti["resumo"]),
        ("TinyML int8 (kernels ref.)", det_nn(ti["cams"], TINY["fator"], "TINY", ti["limiar"]), False, ti["resumo"]),
        ("ML int8 (ESP-NN)", det_nn(ml["cams"], ML["fator"], "ML", ml["limiar"]), True, ml["resumo"]),
        ("ML int8 (kernels ref.)", det_nn(ml["cams"], ML["fator"], "ML", ml["limiar"]), False, ml["resumo"]),
        ("Híbrido HSV QQVGA + TinyML", det_hibrido(cfg_hsv2, ti["cams"], ti["limiar"]), True, ti["resumo"]),
    ]
    saida, todos = [], {}
    for nome, fn, otim, resumo in abordagens:
        print(f"Executando {nome} em {len(teste)} frames ...", flush=True)
        r, res = executar(nome, fn, teste, otim)
        r["memoria"] = memoria(nome.split()[0] if not nome.startswith("Híbrido") else "Híbrido", resumo=resumo)
        saida.append(r); todos[nome] = res
        m = r["metricas"]
        print(f"  F1 {m['f1']:.3f}  P {m['precisao']:.3f}  R {m['recall']:.3f}  erro {m['erro_px_medio']:.2f}px  "
              f"{r['ms_medio']:.1f} ms  {r['fps']:.1f} fps", flush=True)

    # acurácia float vs int8 (verificação pós-quantização, como no cronograma do projeto)
    print("Verificando acurácia float vs int8 ...", flush=True)
    quant = {}
    for cfg, chave in ((ML, "ml"), (TINY, "tiny")):
        amostra = val[:120]
        res_f, res_q = [], []
        for fr in amostra:
            x = preprocessar(fr["rgb565"], cfg["fator"])
            yf = forward_float(modelos[chave]["cams"], x / 255.0)[-1]
            yq, _ = forward_int8(modelos[chave]["cams"], x)
            for y, dest in ((yf, res_f), (yq, res_q)):
                det, cx, cy, _ = decodificar(y, modelos[chave]["limiar"])
                dest.append(dict(fr, det=det, px=cx, py=cy))
        quant[cfg["nome"]] = dict(f1_float=metricas(res_f)["f1"], f1_int8=metricas(res_q)["f1"])
        print(" ", cfg["nome"], quant[cfg["nome"]], flush=True)

    with open("resultados/resumo.json", "w") as f:
        json.dump(dict(hsv_cfg=cfg_hsv.__dict__, modelos={k: dict(resumo=v["resumo"], limiar=v["limiar"])
                                                          for k, v in modelos.items()},
                       quantizacao=quant, abordagens=saida, n_teste=len(teste)), f, indent=1,
                  default=float)
    leve = {k: [{x: r[x] for x in ("det", "px", "py", "cond", "present", "cx", "cy")} for r in v]
            for k, v in todos.items()}
    pickle.dump(dict(todos=leve, cfg_hsv=cfg_hsv), open("cache_resultados.pkl", "wb"))
    print(f"Concluído em {time.time()-t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
