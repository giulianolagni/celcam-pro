"""Filtros de áudio em NumPy puro (lógica pura, sem Qt nem sounddevice)."""

from __future__ import annotations

import numpy as np

from ..rede.protocolo import CANAIS_AUDIO, TAXA_AUDIO_HZ

LIMIAR_DBFS = -45.0
ATAQUE_MS = 5
SUSTENTACAO_MS = 100  # mantém aberto entre os cruzamentos por zero e nas pausas curtas
LIBERACAO_MS = 150


class NoiseGate:
    """Noise gate suave sobre s16le intercalado; o estado persiste entre blocos.

    O ganho sobe (ataque) e desce (liberação) em rampa linear, amostra a amostra, sem cliques.
    O nível é contado em inteiros, então o resultado não depende de como o áudio é fatiado.
    Os canais de um mesmo quadro recebem o mesmo ganho.
    """

    def __init__(self, canais: int = CANAIS_AUDIO) -> None:
        self.canais = canais
        self._limiar = 32768.0 * 10 ** (LIMIAR_DBFS / 20)
        ataque = TAXA_AUDIO_HZ * ATAQUE_MS // 1000
        liberacao = TAXA_AUDIO_HZ * LIBERACAO_MS // 1000
        self._sustentacao = TAXA_AUDIO_HZ * SUSTENTACAO_MS // 1000
        self._topo = ataque * liberacao  # ganho 1.0
        self._passo_ataque = liberacao
        self._passo_liberacao = ataque
        self.reiniciar()

    def reiniciar(self) -> None:
        """Volta ao estado fechado."""
        self._nivel = 0
        self._desde_gatilho = self._sustentacao + 1

    def processar(self, amostras: np.ndarray) -> np.ndarray:
        quadros = amostras.size // self.canais
        if quadros == 0:
            return amostras
        x = amostras[: quadros * self.canais].reshape(quadros, self.canais).astype(np.float32)

        indices = np.arange(quadros)
        gatilhos = np.where(np.abs(x).max(axis=1) >= self._limiar, indices, -self._desde_gatilho)
        desde = indices - np.maximum.accumulate(gatilhos)
        aberto = desde <= self._sustentacao
        self._desde_gatilho = min(int(desde[-1]) + 1, self._sustentacao + 1)

        niveis = np.empty(quadros, dtype=np.int64)
        cortes = [0, *(np.flatnonzero(aberto[1:] != aberto[:-1]) + 1).tolist(), quadros]
        for inicio, fim in zip(cortes[:-1], cortes[1:]):  # um trecho por abertura/fechamento
            passo = self._passo_ataque if aberto[inicio] else -self._passo_liberacao
            rampa = self._nivel + passo * np.arange(1, fim - inicio + 1)
            niveis[inicio:fim] = np.clip(rampa, 0, self._topo)
            self._nivel = int(niveis[fim - 1])

        saida = x * (niveis / self._topo).astype(np.float32)[:, None]
        return np.clip(saida, -32768, 32767).astype("<i2").reshape(-1)
