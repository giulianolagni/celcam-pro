"""Reprodutor de PCM s16le 48 kHz mono via ``sounddevice`` (``RawOutputStream``).

Fila limitada (``LIMITE_BUFFER_MS``): se o PC consome mais devagar, descarta o mais antigo para
não acumular latência. Sem ``sounddevice``/dispositivo, ``iniciar()`` devolve ``False`` e o resto
continua funcionando (o nível do áudio ainda é calculado para a UI).
"""

from __future__ import annotations

import logging
import threading
from typing import Any

import numpy as np

from ..rede.protocolo import CANAIS_AUDIO, TAXA_AUDIO_HZ
from .dispositivos import DispositivoSaida, importar_sounddevice
from .filtros import NoiseGate

log = logging.getLogger(__name__)

LIMITE_BUFFER_MS = 200
_BYTES_POR_MS = TAXA_AUDIO_HZ * 2 * CANAIS_AUDIO // 1000


def nivel_pico(pcm: bytes) -> float:
    """Pico normalizado (0.0 a 1.0) de um bloco s16le."""
    n = len(pcm) // 2
    if n == 0:
        return 0.0
    amostras = np.frombuffer(pcm, dtype="<i2", count=n)
    return min(1.0, float(np.abs(amostras.astype(np.int32)).max()) / 32768.0)


GANHO_MAXIMO = 2.0
ATRASO_MAXIMO_MS = 500
PASSO_ATRASO_MS = 10


def _normalizar_atraso(ms: int) -> int:
    """Atraso em ms limitado a 0..500 e arredondado para passos de 10 ms."""
    ms = min(ATRASO_MAXIMO_MS, max(0, int(round(float(ms)))))
    return int(round(ms / PASSO_ATRASO_MS)) * PASSO_ATRASO_MS


def aplicar_ganho(amostras: np.ndarray, ganho: float) -> np.ndarray:
    """Ganho em float com saturação na faixa do s16le (sem estouro circular)."""
    ampliadas = amostras.astype(np.float32) * ganho
    return np.clip(ampliadas, -32768, 32767).astype("<i2")


def medir_niveis(amostras: np.ndarray) -> tuple[float, float]:
    """``(rms, pico)`` normalizados (0.0 a 1.0) de amostras s16."""
    if amostras.size == 0:
        return 0.0, 0.0
    x = amostras.astype(np.float64)
    rms = float(np.sqrt(np.mean(x * x))) / 32768.0
    pico = float(np.abs(x).max()) / 32768.0
    return min(1.0, rms), min(1.0, pico)


class ReprodutorAudio:
    def __init__(self, sd: Any | None = None) -> None:
        self._sd = sd if sd is not None else importar_sounddevice()
        self._stream: Any | None = None
        self._buffer = bytearray()
        self._trava = threading.Lock()
        self._nivel = 0.0
        self._nivel_rms = 0.0
        self._ganho = 1.0  # não é zerado em parar(): vale entre conexões
        self._gate: NoiseGate | None = None  # None = desligado; a opção vale entre conexões
        self._atraso_ms = 0  # compensação A/V; vale entre conexões
        self._fila_atraso = bytearray()  # PCM retido para atrasar o áudio (só thread de rede)
        self.erro = ""

    @property
    def noise_gate(self) -> bool:
        return self._gate is not None

    @noise_gate.setter
    def noise_gate(self, ativo: bool) -> None:
        if bool(ativo) != self.noise_gate:  # instância nova: estado zerado e troca atômica entre threads
            self._gate = NoiseGate() if ativo else None

    def reiniciar_filtros(self) -> None:
        if self._gate is not None:
            self._gate = NoiseGate()

    @property
    def atraso_ms(self) -> int:
        """Atraso do áudio para sincronia com o vídeo (0 a 500 ms, passos de 10 ms)."""
        return self._atraso_ms

    @atraso_ms.setter
    def atraso_ms(self, valor: int) -> None:
        self._atraso_ms = _normalizar_atraso(valor)

    @property
    def disponivel(self) -> bool:
        return self._sd is not None

    @property
    def tocando(self) -> bool:
        return self._stream is not None

    @property
    def nivel(self) -> float:
        return self._nivel

    @property
    def nivel_rms(self) -> float:
        return self._nivel_rms

    @property
    def ganho(self) -> float:
        """Fator de ganho (0.0 a 2.0; 1.0 = original)."""
        return self._ganho

    @ganho.setter
    def ganho(self, valor: float) -> None:
        self._ganho = min(GANHO_MAXIMO, max(0.0, float(valor)))

    def iniciar(self, dispositivo: DispositivoSaida | None = None) -> bool:
        """Abre a saída. ``False`` (sem exceção) se indisponível; o motivo fica em ``erro``."""
        self.parar()
        if self._sd is None:
            self.erro = "sounddevice não instalado"
            return False
        try:
            stream = self._sd.RawOutputStream(
                samplerate=TAXA_AUDIO_HZ,
                channels=CANAIS_AUDIO,
                dtype="int16",
                device=None if dispositivo is None else dispositivo.indice,
                callback=self._callback,
            )
            stream.start()
        except Exception as e:  # noqa: BLE001 - dispositivo ausente/ocupado nunca derruba o app
            self.erro = str(e) or e.__class__.__name__
            log.warning("Falha ao abrir a saída de áudio: %s", self.erro)
            return False
        self._stream = stream
        self.erro = ""
        return True

    def parar(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:  # noqa: BLE001
                log.debug("Falha ao fechar a saída de áudio", exc_info=True)
        with self._trava:
            self._buffer.clear()
        self._fila_atraso = bytearray()
        self._nivel = 0.0
        self._nivel_rms = 0.0
        self.reiniciar_filtros()

    def _aplicar_atraso(self, pcm: bytes) -> bytes:
        """Retém PCM até somar ``atraso_ms``; quando o atraso diminui, libera o excedente de imediato."""
        self._fila_atraso.extend(pcm)
        alvo = self._atraso_ms * _BYTES_POR_MS
        liberar = len(self._fila_atraso) - alvo
        if liberar <= 0:
            return b""
        liberar -= liberar % 2  # sempre em amostras inteiras (s16le)
        saida = bytes(self._fila_atraso[:liberar])
        del self._fila_atraso[:liberar]
        return saida

    def _processar(self, pcm: bytes) -> bytes:
        """Ponto único de processamento: bloco -> [noise gate] -> ganho -> níveis -> [atraso] -> saída."""
        amostras = np.frombuffer(pcm, dtype="<i2", count=len(pcm) // 2)
        gate = self._gate  # leitura única: a UI pode trocar a qualquer momento
        if gate is not None:
            amostras = gate.processar(amostras)
        amostras = aplicar_ganho(amostras, self._ganho)
        self._nivel_rms, self._nivel = medir_niveis(amostras)  # VU responde sem o atraso
        return self._aplicar_atraso(amostras.tobytes())

    def escrever(self, pcm: bytes) -> None:
        """Processa e enfileira PCM (chamado pela thread de rede); atualiza os níveis."""
        pcm = self._processar(pcm)
        if self._stream is None or not pcm:
            return
        with self._trava:
            self._buffer.extend(pcm)
            excesso = len(self._buffer) - LIMITE_BUFFER_MS * _BYTES_POR_MS
            if excesso > 0:
                del self._buffer[: excesso - excesso % 2]

    def _callback(self, saida: Any, quadros: int, _tempo: Any, _status: Any) -> None:
        n = quadros * 2 * CANAIS_AUDIO
        with self._trava:
            dados = bytes(self._buffer[:n])
            del self._buffer[:n]
        saida[: len(dados)] = dados
        if len(dados) < n:
            saida[len(dados) : n] = bytes(n - len(dados))  # subexecução: silêncio
