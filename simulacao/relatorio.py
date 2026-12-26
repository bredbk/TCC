"""Gera resultados/relatorio.md, gráficos e imagens de exemplo a partir de resumo.json."""
import json, pickle
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from PIL import Image, ImageDraw

from scene import make_dataset, rgb565_to_rgb888, CONDITIONS

R = json.load(open("resultados/resumo.json"))
AB = R["abordagens"]
NOMES_COND = {"nominal": "Nominal", "dim": "Pouca luz", "warm": "Luz quente/forte", "clutter": "Distratores laranja"}


def tabela(linhas, cab):
    s = "| " + " | ".join(cab) + " |\n|" + "|".join(["---"] * len(cab)) + "|\n"
    for l in linhas:
        s += "| " + " | ".join(str(c) for c in l) + " |\n"
    return s


def grafico_barras():
    nomes = [a["nome"] for a in AB]
    fig, ax = plt.subplots(1, 3, figsize=(15, 4.6))
    f1 = [a["metricas"]["f1"] for a in AB]
    ms = [a["ms_medio"] for a in AB]
    cores = ["#c0392b" if n.startswith("HSV") else "#2980b9" if "Tiny" in n and "Híbrido" not in n
             else "#27ae60" if n.startswith("ML") else "#8e44ad" for n in nomes]
    ax[0].barh(nomes, f1, color=cores); ax[0].set_xlim(0, 1); ax[0].set_title("F1-score (teste)")
    ax[0].invert_yaxis()
    ax[1].barh(nomes, ms, color=cores); ax[1].set_xscale("log"); ax[1].set_title("Latência estimada (ms, escala log)")
    ax[1].axvline(1000 / 30, ls="--", c="gray"); ax[1].text(1000 / 30, 0, " 30 fps", va="bottom", fontsize=8)
    ax[1].invert_yaxis(); ax[1].set_yticklabels([])
    for i, v in enumerate(ms):
        ax[1].text(v, i, f" {v:.1f}", va="center", fontsize=8)
    for i, v in enumerate(f1):
        ax[0].text(v, i, f" {v:.2f}", va="center", fontsize=8)
    x = np.arange(len(CONDITIONS)); w = 0.8 / len(AB)
    for i, a in enumerate(AB):
        ax[2].bar(x + i * w, [a["f1_por_condicao"][c] for c in CONDITIONS], w, color=cores[i],
                  alpha=0.35 + 0.65 * ((i * 7) % 5) / 4, label=a["nome"])
    ax[2].set_xticks(x + 0.4); ax[2].set_xticklabels([NOMES_COND[c] for c in CONDITIONS], fontsize=8)
    ax[2].set_title("F1 por condição"); ax[2].set_ylim(0, 1)
    plt.tight_layout(); plt.savefig("resultados/comparativo.png", dpi=130); plt.close()


def exemplos():
    cache = pickle.load(open("cache_resultados.pkl", "rb"))["todos"]
    teste = make_dataset(R["n_teste"], 999)
    escolher = []
    for c in CONDITIONS:
        idx = [i for i, f in enumerate(teste) if f["cond"] == c and f["present"]][:3]
        escolher += idx
    cores = {"HSV QVGA 320x240": (255, 60, 60), "TinyML int8 (ESP-NN)": (255, 220, 0),
             "ML int8 (ESP-NN)": (60, 160, 255)}
    esc = 2
    W = 320 * esc
    folha = Image.new("RGB", (W * 4, 240 * esc * 3))
    for k, i in enumerate(escolher):
        fr = teste[i]
        im = Image.fromarray(rgb565_to_rgb888(fr["rgb565"])).resize((W, 240 * esc), Image.NEAREST)
        d = ImageDraw.Draw(im)
        d.ellipse([fr["cx"] * esc - 14, fr["cy"] * esc - 14, fr["cx"] * esc + 14, fr["cy"] * esc + 14],
                  outline=(60, 255, 60), width=2)
        for nome, cor in cores.items():
            r = cache[nome][i]
            if r["det"]:
                x, y = r["px"] * esc, r["py"] * esc
                d.line([x - 9, y, x + 9, y], fill=cor, width=2); d.line([x, y - 9, x, y + 9], fill=cor, width=2)
        d.text((6, 6), NOMES_COND[fr["cond"]], fill=(255, 255, 255))
        folha.paste(im, ((k % 4) * W, (k // 4) * 240 * esc))
    folha.save("resultados/exemplos_deteccao.png")


def relatorio():
    L = []
    L.append("# Relatório da simulação – HSV × ML × TinyML no ESP32-S3\n")
    L.append(f"Frames de teste: **{R['n_teste']}** (balanceados em 4 condições). "
             "Detecção correta = centroide a ≤ 12 px do real (QVGA). "
             "Latência/FPS são **estimativas** do modelo de custo do ESP32-S3 (ver `esp32s3.py`); "
             "acurácia vem da execução real dos algoritmos sobre os frames simulados.\n")
    L.append("## 1. Desempenho de detecção e custo\n")
    linhas = []
    for a in AB:
        m = a["metricas"]
        linhas.append([a["nome"], f"{m['f1']:.3f}", f"{m['precisao']:.3f}", f"{m['recall']:.3f}",
                       f"{m['erro_px_medio']:.2f}", f"{a['ms_medio']:.1f}", f"{a['ms_p95']:.1f}",
                       f"{a['fps']:.0f}"])
    L.append(tabela(linhas, ["Abordagem", "F1", "Precisão", "Recall", "Erro médio (px)",
                             "Latência média (ms)", "p95 (ms)", "FPS"]))
    L.append("\n## 2. F1 por condição\n")
    L.append(tabela([[a["nome"]] + [f"{a['f1_por_condicao'][c]:.3f}" for c in CONDITIONS] for a in AB],
                    ["Abordagem"] + [NOMES_COND[c] for c in CONDITIONS]))
    L.append("\n## 3. Memória (orçamento do firmware)\n")
    L.append(tabela([[a["nome"], f"{a['memoria']['sram_kb']:.0f}", f"{a['memoria']['psram_kb']:.0f}",
                      f"{a['memoria']['flash_kb']:.0f}"] for a in AB],
                    ["Abordagem", "SRAM interna (KB)", "PSRAM (KB)", "Modelo na flash (KB)"]))
    L.append("\n## 4. Modelos\n")
    L.append(tabela([[k.upper(), f"{v['resumo']['macs']/1e6:.2f} M", v["resumo"]["params"],
                      f"{v['resumo']['arena_bytes']/1024:.1f}", f"{v['limiar']:.2f}"]
                     for k, v in R["modelos"].items()],
                    ["Modelo", "MACs/inferência", "Parâmetros", "Arena (KB)", "Limiar de decisão"]))
    L.append("\n## 5. Verificação pós-quantização (float32 × int8, 120 frames de validação)\n")
    L.append(tabela([[k, f"{v['f1_float']:.3f}", f"{v['f1_int8']:.3f}"] for k, v in R["quantizacao"].items()],
                    ["Modelo", "F1 float32", "F1 int8"]))
    L.append("\n## 6. Onde o tempo é gasto (ms/frame, média)\n")
    L.append(tabela([[a["nome"]] + [f"{v:.2f}" for v in [a["etapas_ms"].get(k, 0) for k in
                                                         ("hsv", "pre", "ML", "TINY", "dec")]]
                     for a in AB], ["Abordagem", "HSV", "Pré-proc.", "ML", "TinyML", "Decodif."]))
    L.append("\n## 7. Limiares HSV calibrados\n")
    L.append("```\n" + json.dumps(R["hsv_cfg"], indent=1) + "\n```\n")
    L.append("\n![comparativo](comparativo.png)\n\n![exemplos](exemplos_deteccao.png)\n")
    L.append("\n*Legenda dos exemplos: círculo verde = posição real; cruz vermelha = HSV; "
             "amarela = TinyML; azul = ML.*\n")
    open("resultados/relatorio.md", "w").write("\n".join(L))


if __name__ == "__main__":
    grafico_barras(); exemplos(); relatorio()
    print("ok")
