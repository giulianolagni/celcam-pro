"""Orquestra receptor + reprodutor para a UI (sem Qt): iniciar/parar, dispositivo, nível e status."""

from __future__ import annotations

import logging
from typing import Any

from ..rede.protocolo import PORTA_AUDIO, PacoteAudio
from .dispositivos import DispositivoSaida, dica_virtual, escolher_saida, existe_virtual, listar_saidas
from .receptor import ReceptorAudio
from .reprodutor import ReprodutorAudio

log = logging.getLogger(__name__)


class ControladorAudio:
    def __init__(self, sd: Any | None = None, reprodutor: ReprodutorAudio | None = None) -> None:
        self.reprodutor = reprodutor or ReprodutorAudio(sd)
        self._sd = sd
        self._receptor: ReceptorAudio | None = None
        self.saidas: list[DispositivoSaida] = []
        self.preferido: str | None = None
        self._conectado = False
        self.sem_saida_segura = False

    # ---------------------------------------------------------- dispositivos
    def atualizar_saidas(self) -> list[DispositivoSaida]:
        self.saidas = listar_saidas(self._sd) if self.reprodutor.disponivel else []
        return self.saidas

    @property
    def dica(self) -> str:
        """Dica de instalação do cabo virtual (vazia se já existe um dispositivo virtual)."""
        return "" if existe_virtual(self.saidas) else dica_virtual()

    def selecionar(self, nome: str | None) -> None:
        """Define a saída preferida; se já está tocando, reabre no novo dispositivo."""
        self.preferido = nome or None
        if self._receptor is not None:
            self._abrir_saida()

    # ----------------------------------------------------------------- ciclo
    @property
    def ativo(self) -> bool:
        return self._receptor is not None

    @property
    def nivel(self) -> float:
        return self.reprodutor.nivel if self._receptor is not None else 0.0

    @property
    def nivel_rms(self) -> float:
        return self.reprodutor.nivel_rms if self._receptor is not None else 0.0

    @property
    def ganho(self) -> float:
        return self.reprodutor.ganho

    @ganho.setter
    def ganho(self, valor: float) -> None:
        self.reprodutor.ganho = valor

    @property
    def atraso_ms(self) -> int:
        return self.reprodutor.atraso_ms

    @atraso_ms.setter
    def atraso_ms(self, valor: int) -> None:
        self.reprodutor.atraso_ms = valor

    @property
    def noise_gate(self) -> bool:
        return self.reprodutor.noise_gate

    @noise_gate.setter
    def noise_gate(self, ativo: bool) -> None:
        self.reprodutor.noise_gate = ativo

    @property
    def status(self) -> str:
        """Texto curto para a UI: ``desligado`` | ``sem sounddevice`` | ``conectando`` | ``recebendo`` | erro."""
        if self._receptor is None:
            return "desligado"
        if not self.reprodutor.disponivel:
            return "sem sounddevice (apenas nível)"
        if self.sem_saida_segura:
            return "sem dispositivo virtual: áudio não reproduzido (evita eco)"
        if not self.reprodutor.tocando:
            return f"sem saída de áudio: {self.reprodutor.erro}" if self.reprodutor.erro else "sem saída de áudio"
        return "recebendo" if self._conectado else "conectando"

    def iniciar(self, host: str, porta: int = PORTA_AUDIO) -> None:
        self.parar()
        if not self.saidas:
            self.atualizar_saidas()
        self._abrir_saida()
        self._conectado = False
        self._receptor = ReceptorAudio(host, self._ao_pacote, porta, self._ao_status)
        self._receptor.iniciar()

    def _abrir_saida(self) -> None:
        """Abre a saída escolhida; sem virtual nem preferido, não toca (evita eco), só mede o nível."""
        self.reprodutor.parar()
        self.sem_saida_segura = False
        if not self.reprodutor.disponivel:
            return
        saida = escolher_saida(self.saidas, self.preferido)
        if saida is None:
            self.sem_saida_segura = True
            return
        self.reprodutor.iniciar(saida)  # falha vira status, não exceção

    def parar(self) -> None:
        receptor, self._receptor = self._receptor, None
        if receptor is not None:
            receptor.parar()
        self.reprodutor.parar()
        self._conectado = False

    def _ao_pacote(self, pacote: PacoteAudio) -> None:
        self.reprodutor.escrever(pacote.pcm)

    def _ao_status(self, conectado: bool, _detalhe: str) -> None:
        self._conectado = conectado
        if conectado:
            self.reprodutor.reiniciar_filtros()  # o receptor reconecta sozinho, sem passar por parar()
        else:
            self.reprodutor.escrever(bytes(2))  # zera o nível exibido
