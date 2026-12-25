"""Cadeia de efeitos visuais do Desktop (Auto-Framing → Fundo → Cor/LUT → Overlays), sem Qt.

A UI troca a configuração (``definir_config``) e prepara os modelos (``preparar_modelos``,
fora da thread da UI); a thread de vídeo chama ``processar``.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from celcam.video.auto_framing import (
    SUAVIDADES_FRAMING,
    ZOOM_FRAMING_MAX,
    ZOOM_FRAMING_MIN,
    ProcessadorAutoFraming,
)
from celcam.video.cor import ConfigCor, ErroLut, ProcessadorCor, carregar_lut_cube
from celcam.video.fundo_virtual import (
    COR_CHROMA_VERDE,
    COR_FUNDO_PADRAO,
    MODOS_FUNDO,
    ProcessadorFundoVirtual,
    parsear_cor_hex,
)
from celcam.video.ia_modelos import (
    DetectorRostoONNX,
    GerenciadorModelosIA,
    SegmentadorONNX,
    onnx_disponivel,
)
from celcam.video.overlays import ConfigOverlays, ProcessadorOverlays

log = logging.getLogger(__name__)

_MODOS_SEGMENTACAO = ("desfoque", "imagem", "cor")
_INTERVALO_LOG_S = 10.0


def _inteiro(valor: Any, minimo: int, maximo: int, padrao: int) -> int:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not math.isfinite(valor):
        return padrao
    return int(round(min(maximo, max(minimo, valor))))


def _decimal(valor: Any, minimo: float, maximo: float, padrao: float) -> float:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not math.isfinite(valor):
        return padrao
    return float(min(maximo, max(minimo, valor)))


def _cor(valor: Any, padrao: str) -> str:
    """Normaliza para ``#rrggbb``; inválido vira ``padrao``."""
    return "#%02x%02x%02x" % parsear_cor_hex(valor, padrao)


@dataclass(frozen=True)
class ConfigEfeitosVisuais:
    fundo_modo: str = "desligado"
    desfoque_intensidade: int = 60
    fundo_imagem: str = ""
    fundo_cor: str = COR_FUNDO_PADRAO
    chroma_cor: str = COR_CHROMA_VERDE
    chroma_tolerancia: int = 35
    chroma_suavizacao: int = 20
    auto_framing: bool = False
    auto_framing_zoom_max: float = 2.0
    auto_framing_suavidade: str = "normal"

    @classmethod
    def de_dict(cls, d: Any) -> ConfigEfeitosVisuais:
        """Tolerante: campo ausente ou inválido usa o padrão; números são limitados à faixa."""
        d = d if isinstance(d, dict) else {}
        p = cls()
        modo, imagem, suavidade = d.get("fundo_modo"), d.get("fundo_imagem"), d.get("auto_framing_suavidade")
        return cls(
            fundo_modo=modo if modo in MODOS_FUNDO else p.fundo_modo,
            desfoque_intensidade=_inteiro(d.get("desfoque_intensidade"), 10, 100, p.desfoque_intensidade),
            fundo_imagem=imagem if isinstance(imagem, str) else p.fundo_imagem,
            fundo_cor=_cor(d.get("fundo_cor"), p.fundo_cor),
            chroma_cor=_cor(d.get("chroma_cor"), p.chroma_cor),
            chroma_tolerancia=_inteiro(d.get("chroma_tolerancia"), 0, 100, p.chroma_tolerancia),
            chroma_suavizacao=_inteiro(d.get("chroma_suavizacao"), 0, 100, p.chroma_suavizacao),
            auto_framing=d.get("auto_framing") is True,
            auto_framing_zoom_max=_decimal(
                d.get("auto_framing_zoom_max"), ZOOM_FRAMING_MIN, ZOOM_FRAMING_MAX, p.auto_framing_zoom_max
            ),
            auto_framing_suavidade=suavidade if suavidade in SUAVIDADES_FRAMING else p.auto_framing_suavidade,
        )

    def para_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def ativo(self) -> bool:
        return self.fundo_modo != "desligado" or self.auto_framing

    @property
    def precisa_segmentacao(self) -> bool:
        return self.fundo_modo in _MODOS_SEGMENTACAO

    @property
    def precisa_rosto(self) -> bool:
        return self.auto_framing


class EfeitosVisuais:
    def __init__(
        self,
        gerenciador: GerenciadorModelosIA | None = None,
        processador_fundo: ProcessadorFundoVirtual | None = None,
        processador_framing: ProcessadorAutoFraming | None = None,
        processador_cor: ProcessadorCor | None = None,
        processador_overlays: ProcessadorOverlays | None = None,
    ) -> None:
        self.gerenciador = gerenciador or GerenciadorModelosIA()
        self.processador_fundo = processador_fundo or ProcessadorFundoVirtual()
        self.processador_framing = processador_framing or ProcessadorAutoFraming()
        self._trava = threading.Lock()  # só para o snapshot: nunca segurar durante trabalho pesado
        self._trava_modelos = threading.Lock()
        self._config = ConfigEfeitosVisuais()
        # O estado temporal é da thread de vídeo: aqui só se marca o que ela deve zerar.
        self._reset_fundo = False
        self._reset_framing = False
        self._proximo_log = 0.0
        self.processador_cor = processador_cor or ProcessadorCor()
        self.processador_overlays = processador_overlays or ProcessadorOverlays()
        self._config_cor = ConfigCor()
        self._config_overlays = ConfigOverlays()
        self._erro_lut = ""
        # Caminho trocado: o processador precisa ver a troca mesmo se ficar inativo.
        self._sincronizar_cor = False
        self._sincronizar_overlays = False

    @property
    def config_cor(self) -> ConfigCor:
        with self._trava:
            return self._config_cor

    @property
    def config_overlays(self) -> ConfigOverlays:
        with self._trava:
            return self._config_overlays

    @property
    def erro_lut(self) -> str:
        with self._trava:
            return self._erro_lut

    def definir_cor(self, config: ConfigCor) -> None:
        """Valida a LUT nova aqui (fora da trava) para o erro aparecer sem esperar um frame."""
        anterior = self.config_cor
        trocou = anterior.lut_caminho != config.lut_caminho
        erro = self.erro_lut
        if trocou:
            erro = ""
            if config.lut_caminho:
                try:
                    carregar_lut_cube(Path(config.lut_caminho))
                except ErroLut as falha:
                    erro = str(falha)
        with self._trava:
            self._config_cor = config
            self._erro_lut = erro
            self._sincronizar_cor |= trocou

    def definir_overlays(
        self, config: ConfigOverlays, camada_texto: tuple[tuple, np.ndarray] | None = None
    ) -> None:
        with self._trava:
            anterior, self._config_overlays = self._config_overlays, config
            self._sincronizar_overlays |= (anterior.logo_caminho, anterior.moldura_imagem) != (
                config.logo_caminho,
                config.moldura_imagem,
            )
            # Desligar o texto mantém a camada: um frame em andamento com a config antiga
            # cairia no texto bitmap.
            if camada_texto is not None:
                self.processador_overlays.definir_camada_texto(*camada_texto)
            elif config.texto_visivel:  # sem camada Qt: usa o texto bitmap
                self.processador_overlays.definir_camada_texto((), None)

    @property
    def config(self) -> ConfigEfeitosVisuais:
        with self._trava:
            return self._config

    def definir_config(self, config: ConfigEfeitosVisuais) -> None:
        with self._trava:
            anterior, self._config = self._config, config
            # Religar um efeito não pode reaproveitar máscara ou enquadramento antigos.
            if anterior.fundo_modo != config.fundo_modo:
                self._reset_fundo = True
            if anterior.auto_framing != config.auto_framing:
                self._reset_framing = True

    def reiniciar(self) -> None:
        with self._trava:
            self._reset_fundo = self._reset_framing = True

    def preparar_modelos(
        self, forcar_download: bool = False, ao_status: Callable[[str], None] | None = None
    ) -> tuple[str, bool]:
        """Carrega os modelos que a config ativa pede. Devolve ``(mensagem, mostrar_botao_baixar)``.

        Sem ``forcar_download``, usa só o que já está embutido ou em cache. Bloqueia: chamar
        fora da thread da UI. Nunca levanta exceção.
        """
        try:
            with self._trava_modelos:
                return self._preparar(self.config, forcar_download, ao_status)
        except Exception as erro:  # noqa: BLE001
            log.warning("Falha ao preparar os modelos de IA", exc_info=True)
            return f"Falha ao carregar os modelos de IA: {erro}", True

    def _preparar(
        self, config: ConfigEfeitosVisuais, forcar_download: bool, ao_status: Callable[[str], None] | None
    ) -> tuple[str, bool]:
        pendentes = []
        if config.precisa_segmentacao and self.processador_fundo.segmentador is None:
            pendentes.append(("segmentacao", SegmentadorONNX, self.processador_fundo, "segmentador"))
        if config.precisa_rosto and self.processador_framing.detector is None:
            pendentes.append(("rosto", DetectorRostoONNX, self.processador_framing, "detector"))
        if not pendentes:
            return "", False
        if not onnx_disponivel():
            return "ONNX Runtime indisponível: efeitos de IA desativados.", False
        faltando = False
        falha = ""
        for chave, classe, processador, atributo in pendentes:
            try:
                if not forcar_download and not self.gerenciador.modelo_disponivel(chave):
                    faltando = True
                    continue
                if ao_status is not None:
                    ao_status("Baixando modelos de IA…" if forcar_download else "Carregando modelos de IA…")
                setattr(processador, atributo, self._carregar(chave, classe, forcar_download))
            except Exception as erro:  # noqa: BLE001 - um modelo com falha não impede o outro
                log.warning("Falha ao preparar o modelo '%s'", chave, exc_info=True)
                falha = f"Falha ao carregar os modelos de IA: {erro}"
        if falha:
            return falha, True
        if faltando:
            return "Modelos de IA não baixados.", True
        return "", False

    def _carregar(self, chave: str, classe: type, forcar_download: bool) -> Any:
        if not forcar_download:
            return classe(self.gerenciador.caminho_modelo(chave))
        caminho = self.gerenciador.garantir_modelo(chave)
        try:
            return classe(caminho)
        except Exception:
            # Arquivo corrompido no cache passaria na checagem para sempre: baixa de novo.
            if Path(caminho).parent != self.gerenciador.diretorio_cache:
                raise
            Path(caminho).unlink(missing_ok=True)
            return classe(self.gerenciador.garantir_modelo(chave))

    def processar(self, imagem: np.ndarray) -> np.ndarray:
        """Nunca levanta exceção: efeito com falha é pulado."""
        with self._trava:
            config = self._config
            reset_fundo, self._reset_fundo = self._reset_fundo, False
            reset_framing, self._reset_framing = self._reset_framing, False
            cor, overlays = self._config_cor, self._config_overlays
            sincronizar_cor, self._sincronizar_cor = self._sincronizar_cor, False
            sincronizar_overlays, self._sincronizar_overlays = self._sincronizar_overlays, False
        try:
            if reset_fundo:
                self.processador_fundo.reiniciar()
            if reset_framing:
                self.processador_framing.reiniciar()
        except Exception:  # noqa: BLE001
            self._registrar_falha("reiniciar os efeitos")
        aplicar_cor = cor.ativo or sincronizar_cor
        aplicar_overlays = overlays.ativo or sincronizar_overlays
        if not (config.ativo or aplicar_cor or aplicar_overlays):
            return imagem
        if config.auto_framing:
            try:
                controlador = self.processador_framing.controlador
                controlador.zoom_max = config.auto_framing_zoom_max
                controlador.suavidade = config.auto_framing_suavidade
                imagem = self.processador_framing.processar(imagem)
            except Exception:  # noqa: BLE001
                self._registrar_falha("Auto-Framing")
        if config.fundo_modo != "desligado":
            try:
                fundo = self.processador_fundo
                for campo in (
                    "fundo_modo",
                    "desfoque_intensidade",
                    "fundo_imagem",
                    "fundo_cor",
                    "chroma_cor",
                    "chroma_tolerancia",
                    "chroma_suavizacao",
                ):
                    setattr(fundo, campo, getattr(config, campo))
                imagem = fundo.processar(imagem)
            except Exception:  # noqa: BLE001
                self._registrar_falha("Fundo Virtual")
        if aplicar_cor:
            try:
                imagem = self.processador_cor.processar(imagem, cor)
            except Exception:  # noqa: BLE001
                self._registrar_falha("Cor/LUT")
        if aplicar_overlays:
            try:
                imagem = self.processador_overlays.processar(imagem, overlays)
            except Exception:  # noqa: BLE001
                self._registrar_falha("Overlays")
        return imagem

    def _registrar_falha(self, etapa: str) -> None:
        agora = time.monotonic()
        if agora >= self._proximo_log:  # uma falha por frame inundaria o log
            self._proximo_log = agora + _INTERVALO_LOG_S
            log.exception("Falha em %s", etapa)
