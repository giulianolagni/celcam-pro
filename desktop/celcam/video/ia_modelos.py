"""Modelos de IA do Desktop: registro, download/cache, segmentação de pessoa e detecção de rosto.

O ``onnxruntime`` é opcional em runtime: só é importado quando usado, e a sua
ausência apenas desativa os efeitos que dependem de IA.
"""

from __future__ import annotations

import importlib
import os
import shutil
import sys
import threading
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import av
import numpy as np

from celcam.perfil import diretorio_dados

TAMANHO_MINIMO_MODELO = 50 * 1024
TEMPO_LIMITE_DOWNLOAD_S = 30
_PREFIXO_LFS = b"version https://git-lfs"


@dataclass(frozen=True)
class ModeloIA:
    arquivo: str
    url: str


MODELOS_IA: dict[str, ModeloIA] = {
    "segmentacao": ModeloIA(
        "human_segmentation_pphumanseg_2023mar.onnx",
        "https://github.com/opencv/opencv_zoo/raw/main/models/human_segmentation_pphumanseg/"
        "human_segmentation_pphumanseg_2023mar.onnx",
    ),
    "rosto": ModeloIA(
        "version-RFB-320.onnx",
        "https://github.com/Linzaer/Ultra-Light-Fast-Generic-Face-Detector-1MB/raw/master/models/onnx/"
        "version-RFB-320.onnx",
    ),
}


class ErroModeloIA(RuntimeError):
    """Modelo indisponível (falha de download ou arquivo inválido)."""


def onnx_disponivel() -> bool:
    try:
        importlib.import_module("onnxruntime")
    except Exception:  # DLL ausente/incompatível também conta como indisponível
        return False
    return True


def arquivo_modelo_valido(caminho: Path) -> bool:
    """Rejeita arquivo ausente, pequeno demais, ponteiro Git LFS ou página HTML."""
    try:
        if caminho.stat().st_size <= TAMANHO_MINIMO_MODELO:
            return False
        with caminho.open("rb") as f:
            inicio = f.read(64)
    except OSError:
        return False
    return not inicio.startswith(_PREFIXO_LFS) and not inicio.lstrip().startswith(b"<")


def _diretorios_embutidos() -> list[Path]:
    diretorios = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        diretorios.append(Path(meipass) / "modelos")
    diretorios.append(Path(__file__).resolve().parents[2] / "vendor" / "modelos")
    return diretorios


def _baixar_url(url: str, destino: Path) -> None:
    pedido = urllib.request.Request(url, headers={"User-Agent": "CelCamPro"})
    with urllib.request.urlopen(pedido, timeout=TEMPO_LIMITE_DOWNLOAD_S) as resposta, destino.open("wb") as f:
        shutil.copyfileobj(resposta, f)


class GerenciadorModelosIA:
    """Resolve modelos embutidos ou em cache e baixa sob demanda (chamar fora da thread da UI)."""

    def __init__(
        self,
        diretorios_embutidos: list[Path] | None = None,
        diretorio_cache: Path | None = None,
        baixar: Callable[[str, Path], None] = _baixar_url,
    ) -> None:
        self.diretorios_embutidos = (
            _diretorios_embutidos() if diretorios_embutidos is None else list(diretorios_embutidos)
        )
        self.diretorio_cache = diretorio_cache or diretorio_dados() / "modelos"
        self._baixar = baixar
        self._travas = {chave: threading.Lock() for chave in MODELOS_IA}

    def caminho_modelo(self, chave: str) -> Path:
        """Primeiro arquivo válido (embutido, depois cache); sem nenhum, o destino no cache."""
        arquivo = MODELOS_IA[chave].arquivo
        for diretorio in self.diretorios_embutidos:
            if arquivo_modelo_valido(diretorio / arquivo):
                return diretorio / arquivo
        return self.diretorio_cache / arquivo

    def modelo_disponivel(self, chave: str) -> bool:
        return arquivo_modelo_valido(self.caminho_modelo(chave))

    def garantir_modelo(self, chave: str) -> Path:
        """Retorna o caminho do modelo, baixando se preciso. Levanta ``ErroModeloIA``."""
        with self._travas[chave]:
            caminho = self.caminho_modelo(chave)
            if arquivo_modelo_valido(caminho):
                return caminho
            temporario = caminho.with_name(caminho.name + ".tmp")
            try:
                caminho.parent.mkdir(parents=True, exist_ok=True)
                self._baixar(MODELOS_IA[chave].url, temporario)
                if not arquivo_modelo_valido(temporario):
                    raise ErroModeloIA(f"download inválido do modelo '{chave}'")
                temporario.replace(caminho)
            except ErroModeloIA:
                raise
            except Exception as erro:
                raise ErroModeloIA(f"falha ao baixar o modelo '{chave}': {erro}") from erro
            finally:
                temporario.unlink(missing_ok=True)
            return caminho


class SegmentadorPessoa(Protocol):
    def segmentar(self, imagem_rgb: np.ndarray) -> np.ndarray:
        """Máscara ``float32`` ``HxW`` em ``[0, 1]`` (1 = pessoa)."""
        ...


def _redimensionar(imagem: np.ndarray, largura: int, altura: int, formato: str) -> np.ndarray:
    quadro = av.VideoFrame.from_ndarray(np.ascontiguousarray(imagem), format=formato)
    opcoes = {"width": largura, "height": altura, "format": formato, "interpolation": "BILINEAR"}
    try:
        # threads=0 (automático): em 1080p o swscale de uma thread só é várias vezes mais lento
        ampliado = quadro.reformat(threads=0, **opcoes)
    except TypeError:  # PyAV antigo, sem o parâmetro
        ampliado = quadro.reformat(**opcoes)
    return ampliado.to_ndarray()


def _probabilidade_pessoa(saida: np.ndarray) -> np.ndarray:
    """Converte a saída ``1xCxHxW`` (C = 1 ou 2) na probabilidade de pessoa ``HxW``."""
    mapa = np.asarray(saida, dtype=np.float32)[0]
    if mapa.shape[0] == 1:
        return 1.0 / (1.0 + np.exp(-np.clip(mapa[0], -50.0, 50.0)))
    fundo, pessoa = mapa[0], mapa[1]
    # Há exportações que já terminam em softmax: aplicar de novo achataria a máscara.
    if mapa.min() >= 0.0 and mapa.max() <= 1.0 and np.allclose(fundo + pessoa, 1.0, atol=1e-3):
        return pessoa
    return 1.0 / (1.0 + np.exp(np.clip(fundo - pessoa, -50.0, 50.0)))


def _criar_sessao(caminho: Path | None) -> Any:
    ort = importlib.import_module("onnxruntime")
    opcoes = ort.SessionOptions()
    opcoes.intra_op_num_threads = min(4, os.cpu_count() or 2)
    return ort.InferenceSession(str(caminho), sess_options=opcoes, providers=["CPUExecutionProvider"])


class SegmentadorONNX:
    LADO_ENTRADA = 192

    def __init__(self, caminho: Path | None = None, sessao: Any = None) -> None:
        if sessao is None:
            sessao = _criar_sessao(caminho)
        self._sessao = sessao
        self._entrada = sessao.get_inputs()[0].name

    def segmentar_bruto(self, imagem_rgb: np.ndarray) -> np.ndarray:
        """Probabilidade de pessoa ``float32`` na resolução do modelo (``192x192``), sem ampliar."""
        reduzida = _redimensionar(imagem_rgb, self.LADO_ENTRADA, self.LADO_ENTRADA, "rgb24")
        tensor = (reduzida.astype(np.float32) / 255.0 - 0.5) / 0.5
        saida = self._sessao.run(None, {self._entrada: tensor.transpose(2, 0, 1)[np.newaxis]})[0]
        return np.array(_probabilidade_pessoa(saida), dtype=np.float32)

    def segmentar(self, imagem_rgb: np.ndarray) -> np.ndarray:
        altura, largura = imagem_rgb.shape[:2]
        mascara = np.clip(self.segmentar_bruto(imagem_rgb) * 255.0 + 0.5, 0, 255).astype(np.uint8)
        return _redimensionar(mascara, largura, altura, "gray").astype(np.float32) / 255.0


@dataclass(frozen=True)
class CaixaRosto:
    """Caixa de um rosto em coordenadas normalizadas ``[0, 1]`` do frame."""

    x1: float
    y1: float
    x2: float
    y2: float
    confianca: float


class DetectorRosto(Protocol):
    def detectar(self, imagem_rgb: np.ndarray) -> list[CaixaRosto]:
        """Rostos encontrados, do mais ao menos confiável."""
        ...


def _nms(caixas: np.ndarray, confiancas: np.ndarray, limiar_iou: float) -> list[int]:
    """Índices mantidos (caixas ``Nx4`` em ``x1, y1, x2, y2``), por confiança decrescente."""
    ordem = np.argsort(-confiancas, kind="stable")
    areas = (caixas[:, 2] - caixas[:, 0]) * (caixas[:, 3] - caixas[:, 1])
    mantidos = []
    while ordem.size:
        atual, resto = ordem[0], ordem[1:]
        mantidos.append(int(atual))
        inicio = np.maximum(caixas[atual, :2], caixas[resto, :2])
        fim = np.minimum(caixas[atual, 2:], caixas[resto, 2:])
        intersecao = np.prod(np.clip(fim - inicio, 0.0, None), axis=1)
        iou = intersecao / (areas[atual] + areas[resto] - intersecao)
        ordem = resto[iou < limiar_iou]
    return mantidos


class DetectorRostoONNX:
    LARGURA_ENTRADA = 320
    ALTURA_ENTRADA = 240
    LIMIAR_IOU = 0.35

    def __init__(self, caminho: Path | None = None, sessao: Any = None, limiar_confianca: float = 0.7) -> None:
        if sessao is None:
            sessao = _criar_sessao(caminho)
        self._sessao = sessao
        self._entrada = sessao.get_inputs()[0].name
        self.limiar_confianca = limiar_confianca

    def detectar(self, imagem_rgb: np.ndarray) -> list[CaixaRosto]:
        # O frame é esticado para 320x240; como as caixas são normalizadas, valem no original.
        reduzida = _redimensionar(imagem_rgb, self.LARGURA_ENTRADA, self.ALTURA_ENTRADA, "rgb24")
        tensor = (reduzida.astype(np.float32) - 127.0) / 128.0
        saidas = self._sessao.run(None, {self._entrada: tensor.transpose(2, 0, 1)[np.newaxis]})
        # Identifica as saídas pela última dimensão (2 = scores, 4 = caixas), não pela ordem.
        por_dimensao = {s.shape[-1]: np.asarray(s, dtype=np.float32)[0] for s in saidas}
        confiancas = por_dimensao[2][:, 1]
        candidatas = confiancas >= self.limiar_confianca
        caixas = np.clip(por_dimensao[4][candidatas], 0.0, 1.0)
        confiancas = confiancas[candidatas]
        validas = (caixas[:, 2] > caixas[:, 0]) & (caixas[:, 3] > caixas[:, 1])
        caixas, confiancas = caixas[validas], confiancas[validas]
        return [
            CaixaRosto(*(float(v) for v in caixas[i]), float(confiancas[i]))
            for i in _nms(caixas, confiancas, self.LIMIAR_IOU)
        ]
