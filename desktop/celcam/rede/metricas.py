"""Métricas do stream (FPS, bitrate, quadros descartados) e diagnóstico de rede. Lógica pura, sem Qt."""

from __future__ import annotations

import time
from typing import Callable

from ..i18n import t

_JANELA_MEDICAO_S = 1.0
_VALIDADE_MEDICAO_S = 2.5  # sem frames por mais que isso, FPS e bitrate reais são zero
_AMOSTRAS_DIAGNOSTICO = 3

# Limites do diagnóstico: (latência máxima em ms, fração mínima do FPS alvo)
_LIMITE_BOA = (60.0, 0.9)
_LIMITE_REGULAR = (150.0, 0.7)


class MetricasVideo:
    """Consolida as medições em janelas de 1 s. Escrita só pela thread do vídeo."""

    def __init__(self, relogio: Callable[[], float] = time.monotonic) -> None:
        self._relogio = relogio
        self.reiniciar()

    @property
    def fps_real(self) -> float:
        return 0.0 if self._parado() else self._fps

    @property
    def bitrate_real_kbps(self) -> float:
        return 0.0 if self._parado() else self._bitrate_kbps

    def _parado(self) -> bool:
        """Sem frames não há ``medir()``: a última medição não pode valer para sempre."""
        return self._relogio() - self._inicio > _VALIDADE_MEDICAO_S

    def reiniciar(self) -> None:
        self._fps = 0.0
        self._bitrate_kbps = 0.0
        self.quadros_descartados = 0
        self._quadros = 0
        self._bytes = 0
        self._inicio = self._relogio()

    def registrar_bytes(self, tamanho: int) -> None:
        self._bytes += tamanho

    def registrar_imagem(self) -> None:
        self._quadros += 1

    def registrar_descarte(self) -> None:
        """Quadro de vídeo (não CONFIG) que não gerou imagem: sem IDR, corrompido ou com falha."""
        self.quadros_descartados += 1

    def medir(self) -> None:
        agora = self._relogio()
        dt = agora - self._inicio
        if dt >= _JANELA_MEDICAO_S:
            self._fps = self._quadros / dt
            self._bitrate_kbps = self._bytes * 8 / dt / 1000
            self._quadros = 0
            self._bytes = 0
            self._inicio = agora


def classificar_rede(latencia_ms: float, fps_real: float, fps_alvo: float) -> str:
    """``boa``, ``regular`` ou ``ruim``."""
    for nivel, (latencia_max, fracao_min) in (("boa", _LIMITE_BOA), ("regular", _LIMITE_REGULAR)):
        if latencia_ms <= latencia_max and fps_real >= fps_alvo * fracao_min:
            return nivel
    return "ruim"


class DiagnosticoRede:
    """Diagnóstico rápido: média das primeiras amostras após conectar, emitido uma única vez."""

    def __init__(self) -> None:
        self.reiniciar()

    def reiniciar(self) -> None:
        self._amostras: list[tuple[float, float]] = []
        self._concluido = False

    def amostrar(self, latencia_ms: float | None, fps_real: float | None, fps_alvo: float) -> str | None:
        """Devolve o texto do diagnóstico quando houver amostras suficientes; senão ``None``."""
        if self._concluido or latencia_ms is None or not fps_real:
            return None
        self._amostras.append((latencia_ms, fps_real))
        if len(self._amostras) < _AMOSTRAS_DIAGNOSTICO:
            return None
        self._concluido = True
        latencia = sum(a[0] for a in self._amostras) / len(self._amostras)
        fps = sum(a[1] for a in self._amostras) / len(self._amostras)
        nivel = classificar_rede(latencia, fps, fps_alvo)
        dica = "" if nivel == "boa" else t(" Prefira USB ou Wi-Fi de 5 GHz.")
        return t(
            "Rede {nivel}: latência {latencia:.0f} ms, {fps:.0f} de {alvo:.0f} FPS.{dica}",
            nivel=t(nivel), latencia=latencia, fps=fps, alvo=fps_alvo, dica=dica,
        )


def rotulo_decoder(codec: str, aceleracao_hw: str | None) -> str:
    """Valor da linha ``Decoder`` do HUD: codec e aceleração (ex.: ``HEVC (d3d11va)``)."""
    nome = "HEVC" if codec == "hevc" else "H.264"
    return f"{nome} ({aceleracao_hw or 'CPU'})"


def linhas_hud(
    fps_real: float | None,
    bitrate_kbps: float | None,
    latencia_ms: float | None,
    descartados: int,
    decoder: str | None = None,
) -> list[str]:
    """Linhas do HUD sobre o preview, com largura fixa para os números não "dançarem"."""
    fps = f"{fps_real:6.1f}" if fps_real else "     —"
    bitrate = f"{bitrate_kbps:6.0f}" if bitrate_kbps else "     —"
    latencia = f"{latencia_ms:6.0f}" if latencia_ms is not None else "     —"
    # rótulos com largura fixa (12) e valores alinhados à direita, traduzidos conforme o idioma ativo
    linhas = [
        f"{t('FPS'):<12}{fps}",
        f"{t('Bitrate'):<12}{bitrate} {t('kbps')}",
        f"{t('Latência'):<12}{latencia} {t('ms')}",
        f"{t('Descartados'):<12}{descartados:6d}",
    ]
    if decoder is not None:
        linhas.append(f"{t('Decoder'):<12}{decoder}")
    return linhas
