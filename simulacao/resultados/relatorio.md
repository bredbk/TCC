# Relatório da simulação – HSV × ML × TinyML no ESP32-S3

Frames de teste: **800** (balanceados em 4 condições). Detecção correta = centroide a ≤ 12 px do real (QVGA). Latência/FPS são **estimativas** do modelo de custo do ESP32-S3 (ver `esp32s3.py`); acurácia vem da execução real dos algoritmos sobre os frames simulados.

## 1. Desempenho de detecção e custo

| Abordagem | F1 | Precisão | Recall | Erro médio (px) | Latência média (ms) | p95 (ms) | FPS |
|---|---|---|---|---|---|---|---|
| HSV QVGA 320x240 | 0.793 | 0.897 | 0.710 | 0.27 | 9.6 | 10.6 | 30 |
| HSV QQVGA 160x120 | 0.817 | 0.876 | 0.766 | 0.92 | 2.4 | 2.7 | 30 |
| TinyML int8 (ESP-NN) | 0.847 | 0.848 | 0.845 | 1.01 | 5.8 | 5.8 | 30 |
| TinyML int8 (kernels ref.) | 0.847 | 0.848 | 0.845 | 1.01 | 36.3 | 36.3 | 28 |
| ML int8 (ESP-NN) | 0.921 | 0.907 | 0.935 | 0.95 | 37.4 | 37.4 | 27 |
| ML int8 (kernels ref.) | 0.921 | 0.907 | 0.935 | 0.95 | 409.9 | 409.9 | 2 |
| Híbrido HSV QQVGA + TinyML | 0.791 | 0.961 | 0.672 | 0.93 | 8.2 | 8.5 | 30 |


## 2. F1 por condição

| Abordagem | Nominal | Pouca luz | Luz quente/forte | Distratores laranja |
|---|---|---|---|---|
| HSV QVGA 320x240 | 0.925 | 0.523 | 0.910 | 0.749 |
| HSV QQVGA 160x120 | 0.907 | 0.732 | 0.923 | 0.711 |
| TinyML int8 (ESP-NN) | 0.927 | 0.887 | 0.933 | 0.650 |
| TinyML int8 (kernels ref.) | 0.927 | 0.887 | 0.933 | 0.650 |
| ML int8 (ESP-NN) | 0.965 | 0.969 | 0.968 | 0.788 |
| ML int8 (kernels ref.) | 0.965 | 0.969 | 0.968 | 0.788 |
| Híbrido HSV QQVGA + TinyML | 0.890 | 0.710 | 0.895 | 0.645 |


## 3. Memória (orçamento do firmware)

| Abordagem | SRAM interna (KB) | PSRAM (KB) | Modelo na flash (KB) |
|---|---|---|---|
| HSV QVGA 320x240 | 17 | 300 | 0 |
| HSV QQVGA 160x120 | 17 | 300 | 0 |
| TinyML int8 (ESP-NN) | 57 | 300 | 4 |
| TinyML int8 (kernels ref.) | 57 | 300 | 4 |
| ML int8 (ESP-NN) | 152 | 300 | 30 |
| ML int8 (kernels ref.) | 152 | 300 | 30 |
| Híbrido HSV QQVGA + TinyML | 74 | 300 | 4 |


## 4. Modelos

| Modelo | MACs/inferência | Parâmetros | Arena (KB) | Limiar de decisão |
|---|---|---|---|---|
| ML | 10.25 M | 30963 | 110.2 | 0.35 |
| TINY | 0.86 M | 3763 | 15.3 | 0.65 |


## 5. Verificação pós-quantização (float32 × int8, 120 frames de validação)

| Modelo | F1 float32 | F1 int8 |
|---|---|---|
| ML | 0.893 | 0.893 |
| TINY | 0.857 | 0.857 |


## 6. Onde o tempo é gasto (ms/frame, média)

| Abordagem | HSV | Pré-proc. | ML | TinyML | Decodif. |
|---|---|---|---|---|---|
| HSV QVGA 320x240 | 9.58 | 0.00 | 0.00 | 0.00 | 0.00 |
| HSV QQVGA 160x120 | 2.39 | 0.00 | 0.00 | 0.00 | 0.00 |
| TinyML int8 (ESP-NN) | 0.00 | 3.73 | 0.00 | 2.05 | 0.02 |
| TinyML int8 (kernels ref.) | 0.00 | 3.73 | 0.00 | 32.55 | 0.02 |
| ML int8 (ESP-NN) | 0.00 | 4.09 | 33.25 | 0.00 | 0.02 |
| ML int8 (kernels ref.) | 0.00 | 4.09 | 405.81 | 0.00 | 0.02 |
| Híbrido HSV QQVGA + TinyML | 2.39 | 3.73 | 0.00 | 2.05 | 0.02 |


## 7. Limiares HSV calibrados

```
{
 "h_min": 10,
 "h_max": 18,
 "s_min": 200,
 "v_min": 30,
 "decim": 1,
 "area_min": 6,
 "forma": true
}
```


![comparativo](comparativo.png)

![exemplos](exemplos_deteccao.png)


*Legenda dos exemplos: círculo verde = posição real; cruz vermelha = HSV; amarela = TinyML; azul = ML.*
