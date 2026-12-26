"""Modelo comportamental/ciclo-aproximado do ESP32-S3 para a simulação do TCC.

IMPORTANTE: isto NÃO é um emulador de instruções (como o QEMU). É um modelo de
custo: cada etapa do firmware "cobra" ciclos de CPU, bytes lidos de cada memória
e alocações, usando as premissas em `Premissas`. Os resultados de LATÊNCIA são
estimativas; os de ACURÁCIA (o que o algoritmo detecta) são exatos, pois o
firmware é executado de fato (aritmética inteira) sobre os frames simulados.
Todas as premissas de custo devem ser substituídas por medições no hardware real.
"""
from dataclasses import dataclass, field


@dataclass
class Premissas:
    clock_hz: float = 240e6
    # --- memórias (ESP32-S3 com PSRAM octal, ex.: módulo N16R8)
    sram_total: int = 512 * 1024
    sram_reservado_sistema: int = 160 * 1024   # IDF, FreeRTOS, drivers, pilha (premissa)
    psram_total: int = 8 * 1024 * 1024
    # --- custo (ciclos) de operações escalares do núcleo Xtensa LX7 (premissas)
    c_alu: float = 1.0
    c_mul: float = 2.0
    c_div: float = 20.0
    c_branch: float = 1.5
    # --- custo de leitura de memória por byte (ciclos/byte), acesso sequencial
    c_byte_sram: float = 0.25
    c_byte_psram: float = 2.5     # PSRAM via cache, ~ 80-100 MB/s efetivos (premissa)
    c_byte_flash: float = 1.5     # pesos do modelo lidos da flash via cache (premissa)
    # --- inferência int8 (ciclos por MAC)
    #  'referencia': kernels C do TFLite Micro; 'esp_nn': kernels otimizados com SIMD do S3
    cpm_ref_conv: float = 9.0
    cpm_ref_dw: float = 12.0
    cpm_nn_conv: float = 0.45
    cpm_nn_dw: float = 1.5
    # --- câmera
    cam_fps_max: float = 30.0     # limite do sensor/XCLK na resolução usada (premissa)


class Memoria:
    def __init__(self, p: Premissas):
        self.p = p
        self.cap = {"sram": p.sram_total - p.sram_reservado_sistema, "psram": p.psram_total}
        self.uso = {"sram": 0, "psram": 0}
        self.itens = []

    def alocar(self, nome, n, regiao):
        if self.uso[regiao] + n > self.cap[regiao]:
            raise MemoryError(f"{nome}: {n} B não cabem em {regiao} "
                              f"(livre {self.cap[regiao]-self.uso[regiao]} B)")
        self.uso[regiao] += n
        self.itens.append((nome, n, regiao))

    def melhor_regiao(self, n):
        return "sram" if self.uso["sram"] + n <= self.cap["sram"] else "psram"


class Esp32S3:
    def __init__(self, p: Premissas = None, nn_otimizado=True):
        self.p = p or Premissas()
        self.mem = Memoria(self.p)
        self.nn_otimizado = nn_otimizado
        self.ciclos = 0.0
        self.log = {}

    # -- contabilidade ---------------------------------------------------
    def cobrar(self, etapa, ciclos):
        self.ciclos += ciclos
        self.log[etapa] = self.log.get(etapa, 0.0) + ciclos

    def ler_bytes(self, etapa, n, regiao):
        c = {"sram": self.p.c_byte_sram, "psram": self.p.c_byte_psram,
             "flash": self.p.c_byte_flash}[regiao]
        self.cobrar(etapa + ":mem", n * c)

    def ops(self, etapa, alu=0, mul=0, div=0, branch=0):
        p = self.p
        self.cobrar(etapa, alu * p.c_alu + mul * p.c_mul + div * p.c_div + branch * p.c_branch)

    def macs(self, etapa, n, dw=False):
        p = self.p
        if self.nn_otimizado:
            cpm = p.cpm_nn_dw if dw else p.cpm_nn_conv
        else:
            cpm = p.cpm_ref_dw if dw else p.cpm_ref_conv
        self.cobrar(etapa, n * cpm)

    # -- resultados ------------------------------------------------------
    def reset_frame(self):
        self.ciclos = 0.0
        self.log = {}

    def tempo_ms(self):
        return self.ciclos / self.p.clock_hz * 1e3

    def fps(self):
        """Pipeline com captura por DMA em paralelo: período = max(captura, processamento)."""
        t = max(self.tempo_ms() / 1e3, 1.0 / self.p.cam_fps_max)
        return 1.0 / t
