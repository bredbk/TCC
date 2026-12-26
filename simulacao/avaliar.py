"""Métricas comuns: classifica cada frame em TP/FP/FN/TN e mede o erro do centroide."""
import numpy as np

TOL_PX = 12.0   # detecção correta se o centroide estiver a <= 12 px do real (QVGA)


def metricas(resultados):
    """resultados: lista de dicts {present, cx, cy, det, px, py, cond, ms}"""
    tp = fp = fn = tn = 0
    erros = []
    for r in resultados:
        if r["present"]:
            if r["det"]:
                e = np.hypot(r["px"] - r["cx"], r["py"] - r["cy"])
                if e <= TOL_PX:
                    tp += 1; erros.append(e)
                else:
                    fp += 1; fn += 1       # achou algo no lugar errado: erro de dois tipos
            else:
                fn += 1
        else:
            if r["det"]:
                fp += 1
            else:
                tn += 1
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "precisao": prec, "recall": rec,
            "f1": f1, "erro_px_medio": float(np.mean(erros)) if erros else float("nan"),
            "erro_px_p95": float(np.percentile(erros, 95)) if erros else float("nan")}
