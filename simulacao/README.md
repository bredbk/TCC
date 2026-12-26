# Simulação do módulo de visão no ESP32-S3 (HSV × ML × TinyML)

Simulação em Python do pipeline do TCC: **câmera → ESP32-S3 → detecção da bola**.
Compara segmentação HSV, uma CNN "MobileNet-lite" (ML) e uma rede minúscula (TinyML),
todas em aritmética inteira, mais um híbrido HSV + TinyML.

## Como reproduzir
```bash
pip install numpy pillow torch matplotlib
python3 treino.py 8000 30     # gera cenas, treina ML e TINY (~6 min em CPU) -> pesos_*.pkl
python3 run_sim.py 800        # roda as 7 configurações no "ESP32-S3" (~75 s) -> resultados/resumo.json
python3 relatorio.py          # tabelas, gráficos e exemplos -> resultados/
```

## Arquivos
| Arquivo | Papel |
|---|---|
| `scene.py` | Gera frames QVGA RGB565 com espelho convexo, luz variável, ruído e distratores; devolve o gabarito exato |
| `esp32s3.py` | Modelo do hardware: ciclos por operação, custo de leitura SRAM/PSRAM/flash, orçamento de memória, FPS |
| `hsv_firmware.py` | Firmware HSV em inteiros (saída antecipada, componentes conexos, filtro de forma, centroide) |
| `nn_int8.py` | Motor de inferência int8 estilo TFLite Micro (pesos por canal, acumulador int32, requantização) + quantização pós-treino |
| `modelos.py` | Arquiteturas ML (10,2 M MACs, 31 mil parâmetros) e TinyML (0,86 M MACs, 3,8 mil parâmetros) |
| `treino.py` | Treino em PyTorch, dobra do BatchNorm e exportação dos pesos |
| `run_sim.py` | Orquestra: calibra HSV, quantiza, escolhe limiares, executa e mede |
| `relatorio.py` | Gera `resultados/relatorio.md`, `comparativo.png`, `exemplos_deteccao.png` |

## O que é exato e o que é estimado
- **Exato:** o que cada algoritmo detecta (precisão, recall, F1, erro do centroide). O firmware HSV e a
  inferência int8 são executados de verdade sobre os frames.
- **Estimado:** latência e FPS. O `esp32s3.py` cobra ciclos por operação com **premissas** (classe `Premissas`),
  como ciclos por MAC com e sem ESP-NN, custo de leitura da PSRAM e custo da divisão. Elas precisam ser
  substituídas por medições no hardware real (por exemplo com `esp_timer_get_time()`).
- **Não simulado:** a câmera física (autoexposição, balanço de branco, ruído real), o espelho real e o
  consumo de energia.
- Não é um emulador de instruções (como o QEMU da Espressif). Serve para comparar abordagens, não para
  validar o firmware C.

## Cuidado com a validade dos resultados
As redes são treinadas e testadas com cenas do **mesmo gerador sintético**, então a acurácia delas tende a
ser otimista em relação a fotos reais. Já o HSV é calibrado como na bancada, em 200 frames. Os números
indicam a tendência da comparação e não substituem o experimento com a câmera real.
