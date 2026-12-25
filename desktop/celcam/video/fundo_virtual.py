"""Fundo virtual (desfoque, imagem, cor) e Chroma Key em NumPy + PyAV, sem Qt.

Nenhuma função altera as imagens recebidas.
"""

from __future__ import annotations

import threading
from functools import lru_cache
from pathlib import Path

import av
import av.filter
import numpy as np

from celcam.video.ia_modelos import SegmentadorPessoa
from celcam.video.processador import FILL, ajustar

MODOS_FUNDO = ("desligado", "desfoque", "imagem", "cor", "chroma")
_MODOS_IA = ("desfoque", "imagem", "cor")
COR_FUNDO_PADRAO = "#1e2430"
COR_CHROMA_VERDE = "#00b140"
COR_CHROMA_AZUL = "#0047bb"

PESO_MASCARA_NOVA = 0.7
PESO_MASCARA_ANTERIOR = 0.3

# raio do box blur, em pixels da imagem original, na intensidade máxima
_RAIO_MAXIMO = 56
_PASSADAS_DESFOQUE = 2
_LINHAS_POR_FAIXA = 32
# alfa a esta distância de 0 ou 255 é ruído da máscara: vira opaco/transparente
_FOLGA_ALFA = 3
# evita que o ruído de pixels quase pretos seja amplificado pela divisão pela luma
_LUMA_MINIMA = 8.0


def parsear_cor_hex(texto: str, padrao: str = COR_FUNDO_PADRAO) -> tuple[int, int, int]:
    """``#rrggbb`` → ``(r, g, b)``; texto inválido usa ``padrao``."""
    for candidato in (texto, padrao):
        if isinstance(candidato, str):
            digitos = candidato.strip().removeprefix("#")
            if len(digitos) == 6 and all(c in "0123456789abcdefABCDEF" for c in digitos):
                return int(digitos[:2], 16), int(digitos[2:4], 16), int(digitos[4:], 16)
    raise ValueError(f"cor inválida: {padrao!r}")


def gerar_fundo_cor(cor_hex: str, largura: int, altura: int) -> np.ndarray:
    return np.full((altura, largura, 3), parsear_cor_hex(cor_hex), dtype=np.uint8)


@lru_cache(maxsize=2)
def _fundo_solido(cor_hex: str, largura: int, altura: int) -> np.ndarray:
    fundo = gerar_fundo_cor(cor_hex, largura, altura)
    fundo.flags.writeable = False  # compartilhado pelo cache
    return fundo


class _Grafo:
    """Grafo de filtros do FFmpeg configurado uma vez e reutilizado quadro a quadro.

    Reaproveitar o grafo evita recriar contextos e threads do swscale a cada frame.
    """

    def __init__(
        self, grafo: av.filter.Graph, entradas: list, saida, formatos: tuple[str, ...], formato_saida: str = "rgb24"
    ) -> None:
        grafo.configure()
        self._grafo, self._entradas, self._saida, self._formatos = grafo, entradas, saida, formatos
        self._formato_saida = formato_saida
        self._pts = 0

    def executar(self, *imagens: np.ndarray) -> np.ndarray:
        for entrada, imagem, formato in zip(self._entradas, imagens, self._formatos):
            quadro = av.VideoFrame.from_ndarray(np.ascontiguousarray(imagem), format=formato)
            quadro.pts = self._pts
            entrada.push(quadro)
        self._pts += 1
        return self._saida.pull().to_ndarray(format=self._formato_saida)


def _entrada(grafo: av.filter.Graph, largura: int, altura: int, formato: str, nome: str):
    return grafo.add("buffer", f"video_size={largura}x{altura}:pix_fmt={formato}:time_base=1/30", name=nome)


def _grafo_composicao(largura: int, altura: int) -> _Grafo:
    """``alphamerge`` + ``overlay``: frente, alfa e fundo."""
    grafo = av.filter.Graph()
    formatos = ("rgb24", "gray", "rgb24")
    entradas = [
        _entrada(grafo, largura, altura, formato, nome)
        for formato, nome in zip(formatos, ("frente", "alfa", "fundo"))
    ]
    juntar = grafo.add("alphamerge")
    sobrepor = grafo.add("overlay", "format=rgb")
    converter = grafo.add("format", "rgb24")
    saida = grafo.add("buffersink")
    entradas[0].link_to(juntar, 0, 0)
    entradas[1].link_to(juntar, 0, 1)
    entradas[2].link_to(sobrepor, 0, 0)
    juntar.link_to(sobrepor, 0, 1)
    sobrepor.link_to(converter)
    converter.link_to(saida)
    return _Grafo(grafo, entradas, saida, formatos)


def _grafo_desfoque(largura: int, altura: int, fator: int, raio: int) -> _Grafo:
    """Reduz, aplica duas passadas de box blur e amplia de volta."""
    reduzida = max(1, largura // fator), max(1, altura // fator)
    raio = max(1, min(raio, min(reduzida) // 2))
    grafo = av.filter.Graph()
    nos = [
        _entrada(grafo, largura, altura, "rgb24", "imagem"),
        grafo.add("scale", f"{reduzida[0]}:{reduzida[1]}:flags=area"),
        grafo.add("format", "gbrp"),
        *(grafo.add("avgblur", f"sizeX={raio}", name=f"desfoque{i}") for i in range(_PASSADAS_DESFOQUE)),
        grafo.add("scale", f"{largura}:{altura}:flags=bilinear"),
        grafo.add("format", "rgb24"),
        grafo.add("buffersink"),
    ]
    for origem, destino in zip(nos, nos[1:]):
        origem.link_to(destino)
    return _Grafo(grafo, nos[:1], nos[-1], ("rgb24",))


def _grafo_ampliacao(largura: int, altura: int, largura_final: int, altura_final: int) -> _Grafo:
    """Amplia (bilinear) uma máscara ``gray`` e encosta os extremos em 0 e 255.

    A limpeza vem depois da ampliação: o swscale em ``gray`` pode devolver 1 onde havia 0.
    """
    grafo = av.filter.Graph()
    extremos = f"if(lte(val,{_FOLGA_ALFA}),0,if(gte(val,{255 - _FOLGA_ALFA}),255,val))"
    nos = [
        _entrada(grafo, largura, altura, "gray", "mascara"),
        grafo.add("scale", f"{largura_final}:{altura_final}:flags=bilinear"),
        grafo.add("format", "gray"),
        grafo.add("lutyuv", f"y='{extremos}'"),
        grafo.add("format", "gray", name="saida_gray"),
        grafo.add("buffersink"),
    ]
    for origem, destino in zip(nos, nos[1:]):
        origem.link_to(destino)
    return _Grafo(grafo, nos[:1], nos[-1], ("gray",), "gray")


# grafos por thread: os do FFmpeg não são thread-safe
_grafos = threading.local()
_MAXIMO_GRAFOS = 4


def _filtrar(criar, parametros: tuple, *imagens: np.ndarray) -> np.ndarray:
    cache = _grafos.__dict__.setdefault("cache", {})
    chave = (criar, parametros)
    grafo = cache.pop(chave, None) or criar(*parametros)
    saida = grafo.executar(*imagens)
    if len(cache) >= _MAXIMO_GRAFOS:
        del cache[next(iter(cache))]
    cache[chave] = grafo  # só volta ao cache se não falhou
    return saida


def desfocar_imagem(imagem: np.ndarray, intensidade: int = 60) -> np.ndarray:
    """Desfoque em resolução reduzida (fator maior quanto maior o quadro) e ampliado de volta."""
    altura, largura = imagem.shape[:2]
    if intensidade <= 0:
        return imagem.copy()
    pixels = altura * largura
    fator = 8 if pixels >= 1920 * 1080 else 6 if pixels >= 1280 * 720 else 4
    raio = max(1, round(min(intensidade, 100) / 100 * _RAIO_MAXIMO / fator))
    return _filtrar(_grafo_desfoque, (largura, altura, fator, raio), imagem)


def _ycbcr(r, g, b):
    """BT.601 faixa completa, com Cb/Cr centrados em zero."""
    y = 0.299 * r + 0.587 * g + 0.114 * b
    return y, 0.564 * (b - y), 0.713 * (r - y)


def calcular_mascara_chroma(
    imagem_rgb: np.ndarray, cor_rgb: tuple[int, int, int], tolerancia: int = 35, suavizacao: int = 20
) -> np.ndarray:
    """``1.0`` = frente, ``0.0`` = fundo.

    A crominância é dividida pela luma, então a mesma tela na sombra continua
    sendo fundo. A distância é relativa à cor-chave (0 = igual, ~100 = neutro).
    Chave sem cor (preto/cinza/branco) usa a distância RGB.
    """
    pixels = imagem_rgb.astype(np.float32)
    r, g, b = pixels[..., 0], pixels[..., 1], pixels[..., 2]
    chave = tuple(float(c) for c in cor_rgb)
    yk, cbk, crk = _ycbcr(*chave)
    if np.hypot(cbk, crk) > 8.0:
        y, cb, cr = _ycbcr(r, g, b)
        y += _LUMA_MINIMA
        kb, kr = cbk / (yk + _LUMA_MINIMA), crk / (yk + _LUMA_MINIMA)
        cb /= y
        cr /= y
        cb -= kb
        cr -= kr
        distancia = np.sqrt(cb * cb + cr * cr)
        distancia *= np.float32(100.0 / np.hypot(kb, kr))
    else:
        distancia = np.sqrt((r - chave[0]) ** 2 + (g - chave[1]) ** 2 + (b - chave[2]) ** 2)
        distancia *= np.float32(100.0 / (255.0 * np.sqrt(3.0)))
    distancia -= np.float32(tolerancia)
    distancia /= np.float32(max(suavizacao, 0.5))
    return np.clip(distancia, 0.0, 1.0, out=distancia)


def _canal_dominante(cor_rgb: tuple[int, int, int]) -> int | None:
    canal = int(np.argmax(cor_rgb))
    return None if cor_rgb[canal] == sorted(cor_rgb)[1] else canal


def suprimir_vazamento_chroma(
    imagem_rgb: np.ndarray, mascara: np.ndarray, cor_rgb: tuple[int, int, int]
) -> np.ndarray:
    """Limita o canal dominante da chave ao maior dos outros dois nas bordas (máscara < 1)."""
    saida = imagem_rgb.copy()
    canal = _canal_dominante(cor_rgb)
    if canal is None:
        return saida
    borda = (mascara > 0.0) & (mascara < 1.0)
    pixels = imagem_rgb[borda].astype(np.float32)
    outros = [i for i in range(3) if i != canal]
    excesso = np.maximum(pixels[:, canal] - pixels[:, outros].max(axis=1), 0.0)
    pixels[:, canal] -= excesso * (1.0 - mascara[borda])
    saida[borda] = (pixels + 0.5).astype(np.uint8)
    return saida


def _para_u8(mascara: np.ndarray) -> np.ndarray:
    return (np.clip(mascara, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)


def _ampliar_mascara(mascara: np.ndarray, largura: int, altura: int) -> np.ndarray:
    return _filtrar(_grafo_ampliacao, (mascara.shape[1], mascara.shape[0], largura, altura), mascara)


def _suprimir_vazamento_u8(frente: np.ndarray, alfa: np.ndarray, canal: int) -> np.ndarray:
    """Versão inteira da supressão, só nos pixels de transição; sem borda, não copia."""
    # em uint8, alfa - 1 < 254 equivale a 0 < alfa < 255 (o zero dá a volta)
    borda = np.flatnonzero((alfa - np.uint8(1)) < 254)
    if borda.size == 0:
        return frente
    saida = frente.copy()
    planos = saida.reshape(-1, 3)
    pixels = planos.take(borda, axis=0).astype(np.int32)
    outros = [i for i in range(3) if i != canal]
    excesso = np.maximum(pixels[:, canal] - np.maximum(pixels[:, outros[0]], pixels[:, outros[1]]), 0)
    excesso *= 255 - alfa.reshape(-1).take(borda).astype(np.int32)
    planos[borda, canal] = pixels[:, canal] - (excesso + 127) // 255
    return saida


def _compor_u8(frente: np.ndarray, fundo: np.ndarray, alfa: np.ndarray) -> np.ndarray:
    """Composição alfa de 8 bits; devolve sempre um array novo."""
    altura, largura = alfa.shape
    return _filtrar(_grafo_composicao, (largura, altura), frente, alfa, fundo)


def compor_fundo(frente_rgb: np.ndarray, fundo_rgb: np.ndarray, mascara: np.ndarray) -> np.ndarray:
    """Composição alfa em inteiros. ``mascara``: ``float`` em ``[0, 1]`` ou ``uint8``."""
    alfa = mascara if mascara.dtype == np.uint8 else _para_u8(mascara)
    return _compor_u8(frente_rgb, fundo_rgb, alfa)


@lru_cache(maxsize=2)
def _decodificar_fundo(caminho: str, mtime_ns: int, largura: int, altura: int) -> np.ndarray:
    with av.open(caminho) as recipiente:
        quadro = next(recipiente.decode(video=0))
        imagem = quadro.to_ndarray(format="rgb24")
    saida = np.ascontiguousarray(ajustar(imagem, largura, altura, FILL))
    saida.flags.writeable = False  # compartilhada pelo cache
    return saida


def carregar_imagem_fundo(caminho: Path, largura: int, altura: int) -> np.ndarray:
    """Imagem recortada (Fill) no tamanho pedido. Levanta exceção se ausente ou inválida."""
    return _decodificar_fundo(str(caminho), Path(caminho).stat().st_mtime_ns, largura, altura)


class ProcessadorFundoVirtual:
    """Aplica o modo de fundo configurado. ``segmentador`` pode ser atribuído depois."""

    def __init__(self, segmentador: SegmentadorPessoa | None = None) -> None:
        self.segmentador = segmentador
        self.fundo_modo = "desligado"
        self.desfoque_intensidade = 60
        self.fundo_imagem = ""
        self.fundo_cor = COR_FUNDO_PADRAO
        self.chroma_cor = COR_CHROMA_VERDE
        self.chroma_tolerancia = 35
        self.chroma_suavizacao = 20
        self._mascara: np.ndarray | None = None
        self._tamanho_mascara = (0, 0)
        self._modo_mascara = ""
        self._imagem_com_falha: tuple | None = None

    def reiniciar(self) -> None:
        self._mascara = None
        self._imagem_com_falha = None

    def processar(self, imagem: np.ndarray) -> np.ndarray:
        modo = self.fundo_modo
        if modo != self._modo_mascara:
            self.reiniciar()
            self._modo_mascara = modo
        if modo == "chroma":
            chave = parsear_cor_hex(self.chroma_cor, COR_CHROMA_VERDE)
            alfa = self._mascara_chroma(imagem, chave)
            fundo = self._fundo_estatico(imagem, usar_imagem=True)
            canal = _canal_dominante(chave)
            frente = imagem if canal is None else _suprimir_vazamento_u8(imagem, alfa, canal)
            return _compor_u8(frente, fundo, alfa)
        if modo not in _MODOS_IA or self.segmentador is None:
            return imagem
        alfa = self._mascara_pessoa(imagem)
        if modo == "desfoque":
            fundo = desfocar_imagem(imagem, self.desfoque_intensidade)
        else:
            fundo = self._fundo_estatico(imagem, usar_imagem=modo == "imagem")
        return _compor_u8(imagem, fundo, alfa)

    def _mascara_pessoa(self, imagem: np.ndarray) -> np.ndarray:
        """Máscara ``uint8`` suavizada. Com ``segmentar_bruto``, a EMA roda na resolução do modelo."""
        altura, largura = imagem.shape[:2]
        if (largura, altura) != self._tamanho_mascara:
            self._mascara = None
            self._tamanho_mascara = (largura, altura)
        segmentar_bruto = getattr(self.segmentador, "segmentar_bruto", None)
        if segmentar_bruto is None:
            return _para_u8(self._suavizar(self.segmentador.segmentar(imagem)))
        reduzida = _para_u8(self._suavizar(segmentar_bruto(imagem)))
        return _ampliar_mascara(reduzida, largura, altura)

    def _mascara_chroma(self, imagem: np.ndarray, chave: tuple[int, int, int]) -> np.ndarray:
        """Máscara ``uint8`` calculada em meia resolução, em faixas que cabem no cache."""
        altura, largura = imagem.shape[:2]
        inicio = 1 if min(altura, largura) > 1 else 0
        amostra = imagem[inicio::2, inicio::2]
        reduzida = np.empty(amostra.shape[:2], np.uint8)
        for y in range(0, amostra.shape[0], _LINHAS_POR_FAIXA):
            faixa = slice(y, y + _LINHAS_POR_FAIXA)
            reduzida[faixa] = _para_u8(
                calcular_mascara_chroma(amostra[faixa], chave, self.chroma_tolerancia, self.chroma_suavizacao)
            )
        return _ampliar_mascara(reduzida, largura, altura)

    def _suavizar(self, nova: np.ndarray) -> np.ndarray:
        anterior = self._mascara
        if anterior is not None and anterior.shape == nova.shape:
            nova = PESO_MASCARA_NOVA * nova + PESO_MASCARA_ANTERIOR * anterior
        self._mascara = nova
        return nova

    def _fundo_estatico(self, imagem: np.ndarray, usar_imagem: bool) -> np.ndarray:
        """Imagem configurada, se válida; senão a cor de fundo."""
        altura, largura = imagem.shape[:2]
        if usar_imagem and self.fundo_imagem:
            pedido = (self.fundo_imagem, largura, altura)
            if pedido != self._imagem_com_falha:
                try:
                    return carregar_imagem_fundo(Path(self.fundo_imagem), largura, altura)
                except Exception:  # não tentar decodificar de novo a cada frame
                    self._imagem_com_falha = pedido
        return _fundo_solido(self.fundo_cor, largura, altura)
