"""Múltiplas fontes de vídeo (2+ celulares): troca de ângulo, PiP e lado a lado. Sem Qt.

Cada fonte (``cam1``, ``cam2``, …) entrega frames **já processados** (rotação, espelho e
Fit/Fill, na resolução de saída). Só a fonte que está "no ar" gera saída: ``compor``
devolve ``None`` para as demais, que apenas guardam o último frame. Com uma única
fonte (ou no modo ``unica``) o próprio array recebido é devolvido, sem cópia.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, replace

import numpy as np

from .processador import FILL, ajustar

MODO_UNICA = "unica"
MODO_PIP = "pip"
MODO_LADO_A_LADO = "lado_a_lado"
MODOS = (MODO_UNICA, MODO_PIP, MODO_LADO_A_LADO)

POSICOES_PIP = ("sup_esq", "sup_dir", "inf_esq", "inf_dir")
ESCALA_PIP_MIN = 0.1
ESCALA_PIP_MAX = 0.5
ESCALA_PIP_PADRAO = 0.25

ID_PRINCIPAL = "cam1"

_MARGEM_PIP = 0.02  # fração da largura de saída
_COR_BORDA = (230, 232, 235)


@dataclass(frozen=True)
class ConfigMulticam:
    modo: str = MODO_UNICA
    posicao: str = "inf_dir"
    escala: float = ESCALA_PIP_PADRAO
    borda: bool = True


def redimensionar_numpy(imagem: np.ndarray, largura: int, altura: int) -> np.ndarray:
    """Redimensiona ``imagem`` (HxWx3 uint8) em NumPy puro, com média de 2x2 amostras por pixel."""
    alt_src, larg_src = imagem.shape[:2]
    if (larg_src, alt_src) == (largura, altura):
        return imagem
    ys = np.arange(altura) * 4
    xs = np.arange(largura) * 4
    linhas_a = imagem.take(((ys + 1) * alt_src) // (altura * 4), axis=0)
    linhas_b = imagem.take(((ys + 3) * alt_src) // (altura * 4), axis=0)
    colunas_a = ((xs + 1) * larg_src) // (largura * 4)
    colunas_b = ((xs + 3) * larg_src) // (largura * 4)
    soma = linhas_a.take(colunas_a, axis=1).astype(np.uint16)
    soma += linhas_a.take(colunas_b, axis=1)
    soma += linhas_b.take(colunas_a, axis=1)
    soma += linhas_b.take(colunas_b, axis=1)
    soma += 2
    soma >>= 2
    return soma.astype(np.uint8)


def compor_pip(
    principal: np.ndarray,
    secundaria: np.ndarray,
    posicao: str = "inf_dir",
    escala: float = ESCALA_PIP_PADRAO,
    borda: bool = True,
) -> np.ndarray:
    """Cópia de ``principal`` com ``secundaria`` reduzida num dos cantos (as entradas não mudam)."""
    if posicao not in POSICOES_PIP:
        raise ValueError(f"posição de PiP inválida: {posicao}")
    alt, larg = principal.shape[:2]
    alt_sec, larg_sec = secundaria.shape[:2]
    escala = min(ESCALA_PIP_MAX, max(ESCALA_PIP_MIN, float(escala)))
    w = max(1, min(larg, round(larg * escala)))
    h = max(1, min(alt, round(w * alt_sec / larg_sec)))
    margem_x = min(round(larg * _MARGEM_PIP), (larg - w) // 2)
    margem_y = min(round(larg * _MARGEM_PIP), (alt - h) // 2)
    x0 = margem_x if posicao.endswith("esq") else larg - w - margem_x
    y0 = margem_y if posicao.startswith("sup") else alt - h - margem_y
    saida = principal.copy()
    if borda:
        e = max(2, larg // 480)
        saida[max(0, y0 - e) : y0 + h + e, max(0, x0 - e) : x0 + w + e] = _COR_BORDA
    saida[y0 : y0 + h, x0 : x0 + w] = redimensionar_numpy(secundaria, w, h)
    return saida


def compor_lado_a_lado(esquerda: np.ndarray, direita: np.ndarray) -> np.ndarray:
    """Duas câmeras lado a lado na resolução de ``esquerda`` (recorte central, sem distorcer)."""
    alt, larg = esquerda.shape[:2]
    meia = larg // 2
    saida = np.empty((alt, larg, 3), dtype=np.uint8)
    saida[:, :meia] = ajustar(esquerda, meia, alt, FILL)
    saida[:, meia:] = ajustar(direita, larg - meia, alt, FILL)
    return saida


class GerenciadorMulticam:
    """Registro thread-safe das fontes e composição da saída."""

    def __init__(self) -> None:
        self._trava = threading.Lock()
        self._quadros: dict[str, np.ndarray | None] = {}  # ordem de inclusão preservada
        self._ativa = ""
        self._config = ConfigMulticam()

    # ------------------------------------------------------------ fontes
    @property
    def ids(self) -> tuple[str, ...]:
        with self._trava:
            return tuple(self._quadros)

    @property
    def ativa(self) -> str:
        """Câmera escolhida pelo usuário ("" sem fontes)."""
        with self._trava:
            return self._ativa

    @property
    def config(self) -> ConfigMulticam:
        with self._trava:
            return self._config

    def adicionar(self, id_fonte: str) -> None:
        with self._trava:
            self._quadros.setdefault(id_fonte, None)
            self._ativa = self._ativa or id_fonte

    def remover(self, id_fonte: str) -> None:
        with self._trava:
            self._quadros.pop(id_fonte, None)
            if self._ativa == id_fonte:
                self._ativa = next(iter(self._quadros), "")

    def limpar_quadro(self, id_fonte: str) -> None:
        """Fonte sem sinal: some do PiP e, se estava no ar, outra com imagem assume."""
        with self._trava:
            if id_fonte in self._quadros:
                self._quadros[id_fonte] = None

    def selecionar(self, id_fonte: str) -> bool:
        with self._trava:
            if id_fonte not in self._quadros:
                return False
            self._ativa = id_fonte
            return True

    # ------------------------------------------------------------ configuração
    def definir_modo(self, modo: str) -> None:
        if modo not in MODOS:
            raise ValueError(f"modo multicâmera inválido: {modo}")
        with self._trava:
            self._config = replace(self._config, modo=modo)

    def configurar_pip(
        self, posicao: str | None = None, escala: float | None = None, borda: bool | None = None
    ) -> None:
        if posicao is not None and posicao not in POSICOES_PIP:
            raise ValueError(f"posição de PiP inválida: {posicao}")
        mudancas: dict = {}
        if posicao is not None:
            mudancas["posicao"] = posicao
        if escala is not None:
            mudancas["escala"] = min(ESCALA_PIP_MAX, max(ESCALA_PIP_MIN, float(escala)))
        if borda is not None:
            mudancas["borda"] = bool(borda)
        with self._trava:
            self._config = replace(self._config, **mudancas)

    # ------------------------------------------------------------ composição
    def _no_ar(self) -> str:
        """A ativa; se ela está sem imagem, a primeira que tiver (chamar com a trava)."""
        if self._quadros.get(self._ativa) is None:
            for id_fonte, quadro in self._quadros.items():
                if quadro is not None:
                    return id_fonte
        return self._ativa

    def _proxima_com_quadro(self, id_fonte: str) -> np.ndarray | None:
        """Frame da primeira outra fonte com imagem, em ciclo a partir de ``id_fonte`` (com a trava)."""
        ids = list(self._quadros)
        inicio = ids.index(id_fonte)
        for outro in ids[inicio + 1 :] + ids[:inicio]:
            if self._quadros[outro] is not None:
                return self._quadros[outro]
        return None

    def tem_imagem(self) -> bool:
        """Alguma fonte está com sinal."""
        with self._trava:
            return any(q is not None for q in self._quadros.values())

    def conduz(self, id_fonte: str) -> bool:
        """``True`` se os frames de ``id_fonte`` é que geram a saída agora."""
        with self._trava:
            return id_fonte in self._quadros and self._no_ar() == id_fonte

    def saida_direta(self, id_fonte: str) -> bool:
        """``True`` se ``id_fonte`` é a imagem de fundo inteira (cliques de foco valem para ela)."""
        with self._trava:
            if id_fonte not in self._quadros or self._no_ar() != id_fonte:
                return False
            if self._config.modo != MODO_LADO_A_LADO:
                return True
            return self._proxima_com_quadro(id_fonte) is None

    def guardar(self, id_fonte: str, imagem: np.ndarray) -> bool:
        """Guarda o frame de ``id_fonte`` sem compor; ``True`` se ela está no ar."""
        with self._trava:
            if id_fonte not in self._quadros:
                return False
            self._quadros[id_fonte] = imagem
            return self._no_ar() == id_fonte

    def compor(self, id_fonte: str, imagem: np.ndarray) -> np.ndarray | None:
        """Guarda o frame de ``id_fonte`` e devolve a saída, ou ``None`` se ela não está no ar.

        Fonte não registrada (ex.: frame atrasado de uma câmera removida) é ignorada.
        """
        with self._trava:
            if id_fonte not in self._quadros:
                return None
            self._quadros[id_fonte] = imagem
            if self._no_ar() != id_fonte:
                return None
            config = self._config
            outra = self._proxima_com_quadro(id_fonte)
        if outra is None or config.modo == MODO_UNICA:
            return imagem
        if config.modo == MODO_PIP:
            return compor_pip(imagem, outra, config.posicao, config.escala, config.borda)
        return compor_lado_a_lado(imagem, outra)
