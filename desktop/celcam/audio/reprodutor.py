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


class ReprodutorAudio:
    def __init__(self, sd: Any | None = None) -> None:
        self._sd = sd if sd is not None else importar_sounddevice()
        self._stream: Any | None = None
        self._buffer = bytearray()
        self._trava = threading.Lock()
        self._nivel = 0.0
        self.erro = ""

    @property
    def disponivel(self) -> bool:
        return self._sd is not None

    @property
    def tocando(self) -> bool:
        return self._stream is not None

    @property
    def nivel(self) -> float:
        return self._nivel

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
        self._nivel = 0.0

    def escrever(self, pcm: bytes) -> None:
        """Enfileira PCM para tocar (chamado pela thread de rede) e atualiza o nível."""
        self._nivel = nivel_pico(pcm)
        if self._stream is None:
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
