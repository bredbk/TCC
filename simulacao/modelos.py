"""Arquiteturas (definidas em PyTorch para treino) e exportação para o motor int8.

  ML   : "MobileNet-lite" (convolução separável), entrada 112x112x3, grade 14x14
  TINY : rede minúscula (3 convoluções), entrada 56x56x3, grade 14x14
Ambas produzem, por célula (16x16 px do QVGA): [objetividade, dx, dy] (estilo FOMO).
"""
import numpy as np
from nn_int8 import Camada

# (tipo, cin, cout, k, stride, relu6)
ML = dict(nome="ML", fator=2, spec=[
    ("conv", 3, 24, 3, 2, True),
    ("dw", 24, 24, 3, 2, True), ("conv", 24, 48, 1, 1, True),
    ("dw", 48, 48, 3, 1, True), ("conv", 48, 48, 1, 1, True),
    ("dw", 48, 48, 3, 2, True), ("conv", 48, 96, 1, 1, True),
    ("dw", 96, 96, 3, 1, True), ("conv", 96, 96, 1, 1, True),
    ("dw", 96, 96, 3, 1, True), ("conv", 96, 96, 1, 1, True),
    ("conv", 96, 3, 1, 1, False),
])
TINY = dict(nome="TINY", fator=4, spec=[
    ("conv", 3, 8, 3, 2, True),
    ("conv", 8, 16, 3, 2, True),
    ("conv", 16, 16, 3, 1, True),
    ("conv", 16, 3, 1, 1, False),
])


def construir_torch(spec):
    import torch.nn as nn
    layers = []
    for tipo, cin, cout, k, s, act in spec:
        conv = nn.Conv2d(cin, cout, k, s, k // 2, groups=(cin if tipo == "dw" else 1), bias=False)
        mods = [conv]
        if act:
            mods += [nn.BatchNorm2d(cout), nn.ReLU6(inplace=True)]
        else:
            mods += [nn.BatchNorm2d(cout, affine=False, track_running_stats=False)] if False else []
        layers.append(nn.Sequential(*mods))
    # a camada de saída tem bias (sem BN)
    last = spec[-1]
    layers[-1] = nn.Conv2d(last[1], last[2], 1, 1, 0, bias=True)
    return nn.Sequential(*layers)


def exportar_camadas(modelo_torch, spec):
    """Dobra BatchNorm nos pesos e devolve a lista de `Camada` para o motor int8."""
    import torch
    camadas = []
    for (tipo, cin, cout, k, s, act), blk in zip(spec, modelo_torch):
        if act:
            conv, bn = blk[0], blk[1]
            w = conv.weight.detach().double().numpy()
            g = bn.weight.detach().double().numpy(); be = bn.bias.detach().double().numpy()
            mu = bn.running_mean.detach().double().numpy(); var = bn.running_var.detach().double().numpy()
            f = g / np.sqrt(var + bn.eps)
            w = w * f[:, None, None, None]
            b = be - mu * f
        else:
            w = blk.weight.detach().double().numpy()
            b = blk.bias.detach().double().numpy()
        if tipo == "conv":
            w = w.transpose(2, 3, 1, 0)           # (k,k,cin,cout)
        else:
            w = w[:, 0].transpose(1, 2, 0)        # (k,k,c)
        camadas.append(Camada(tipo, np.ascontiguousarray(w), b, s, act))
    return camadas
