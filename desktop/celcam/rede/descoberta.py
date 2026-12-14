"""Descoberta de celulares na LAN via mDNS (``_celcam._tcp.``) e IP manual.

O serviço anunciado pelo app Android usa a porta de controle (5545) e o atributo
TXT ``video=<porta>`` (5544) e ``proto=1``. Falhas do ``zeroconf`` (sem rede,
firewall) nunca causam crash: a descoberta apenas fica indisponível e o IP
manual continua funcionando.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import threading
from dataclasses import dataclass
from typing import Callable

from .protocolo import PORTA_CONTROLE, PORTA_VIDEO, SERVICO_MDNS

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class DispositivoWifi:
    nome: str
    host: str
    porta_controle: int = PORTA_CONTROLE
    porta_video: int = PORTA_VIDEO

    @property
    def rotulo(self) -> str:
        return f"{self.nome} ({self.host})"


class EnderecoInvalido(ValueError):
    """IP/host manual digitado pelo usuário é inválido."""


_RE_HOST = re.compile(r"^(?=.{1,253}$)([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")


def interpretar_endereco_manual(texto: str) -> DispositivoWifi:
    """Converte ``"192.168.0.10"`` ou ``"192.168.0.10:5545"`` em ``DispositivoWifi``.

    A porta informada é a de controle; a de vídeo permanece 5544.
    """
    texto = (texto or "").strip()
    if not texto:
        raise EnderecoInvalido("endereço vazio")
    host, porta = texto, PORTA_CONTROLE
    if texto.startswith("["):  # IPv6 literal: [::1]:5545
        fim = texto.find("]")
        if fim < 0:
            raise EnderecoInvalido(f"endereço inválido: {texto}")
        host = texto[1:fim]
        resto = texto[fim + 1:]
        if resto:
            if not resto.startswith(":"):
                raise EnderecoInvalido(f"endereço inválido: {texto}")
            porta = _porta(resto[1:], texto)
    elif texto.count(":") == 1:
        host, p = texto.split(":")
        porta = _porta(p, texto)
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if not _RE_HOST.match(host):
            raise EnderecoInvalido(f"endereço inválido: {texto}") from None
    return DispositivoWifi(nome="Manual", host=host, porta_controle=porta)


def _porta(texto: str, original: str) -> int:
    if not texto.isdigit() or not 0 < int(texto) < 65536:
        raise EnderecoInvalido(f"porta inválida em: {original}")
    return int(texto)


def dispositivo_de_servico(
    nome_servico: str, enderecos: list[str], porta: int, propriedades: dict[bytes, bytes | None] | None
) -> DispositivoWifi | None:
    """Monta um ``DispositivoWifi`` a partir dos dados de um serviço mDNS resolvido (puro)."""
    if not enderecos:
        return None
    # Prefere IPv4 para evitar problemas de escopo em IPv6 link-local.
    ipv4 = [e for e in enderecos if ":" not in e]
    host = (ipv4 or enderecos)[0]
    porta_video = PORTA_VIDEO
    for k, v in (propriedades or {}).items():
        if k == b"video" and v and v.isdigit():
            porta_video = int(v)
    nome = nome_servico.split(".")[0] if nome_servico else host
    return DispositivoWifi(nome=nome, host=host, porta_controle=porta, porta_video=porta_video)


class DescobertaMdns:
    """Navegador mDNS que notifica celulares encontrados/removidos."""

    def __init__(
        self,
        ao_encontrar: Callable[[DispositivoWifi], None] | None = None,
        ao_remover: Callable[[str], None] | None = None,
    ) -> None:
        self._ao_encontrar = ao_encontrar
        self._ao_remover = ao_remover
        self._zc = None
        self._navegador = None
        self._dispositivos: dict[str, DispositivoWifi] = {}
        self._trava = threading.Lock()
        self.erro: str = ""

    @property
    def dispositivos(self) -> list[DispositivoWifi]:
        with self._trava:
            return list(self._dispositivos.values())

    @property
    def ativa(self) -> bool:
        return self._navegador is not None

    def iniciar(self) -> bool:
        """Inicia a descoberta. Retorna ``False`` (sem exceção) se o zeroconf falhar."""
        if self._navegador is not None:
            return True
        try:
            from zeroconf import ServiceBrowser, Zeroconf

            self._zc = Zeroconf()
            self._navegador = ServiceBrowser(self._zc, SERVICO_MDNS, handlers=[self._ao_mudar_servico])
            self.erro = ""
            return True
        except Exception as e:  # noqa: BLE001 - rede/firewall/zeroconf ausente
            self.erro = f"descoberta mDNS indisponível: {e}"
            log.warning(self.erro)
            self.parar()
            return False

    def parar(self) -> None:
        nav, zc = self._navegador, self._zc
        self._navegador = None
        self._zc = None
        try:
            if nav is not None:
                nav.cancel()
        except Exception:  # noqa: BLE001
            pass
        try:
            if zc is not None:
                zc.close()
        except Exception:  # noqa: BLE001
            pass
        with self._trava:
            self._dispositivos.clear()

    # ---------------------------------------------------------------- interno
    def _ao_mudar_servico(self, zeroconf, service_type, name, state_change) -> None:  # noqa: ANN001
        from zeroconf import ServiceStateChange

        if state_change is ServiceStateChange.Removed:
            with self._trava:
                removido = self._dispositivos.pop(name, None)
            if removido and self._ao_remover:
                self._chamar(self._ao_remover, name)
            return
        # Resolver em thread própria: get_service_info bloqueia (não pode rodar no laço do zeroconf).
        threading.Thread(target=self._resolver, args=(zeroconf, service_type, name), daemon=True).start()

    def _resolver(self, zeroconf, service_type: str, name: str) -> None:  # noqa: ANN001
        try:
            info = zeroconf.get_service_info(service_type, name, timeout=3000)
        except Exception:  # noqa: BLE001
            log.exception("Falha ao resolver serviço %s", name)
            return
        if info is None:
            return
        dispositivo = dispositivo_de_servico(name, info.parsed_addresses(), info.port, info.properties)
        if dispositivo is None:
            return
        with self._trava:
            self._dispositivos[name] = dispositivo
        if self._ao_encontrar:
            self._chamar(self._ao_encontrar, dispositivo)

    @staticmethod
    def _chamar(funcao: Callable, *args) -> None:  # noqa: ANN002
        try:
            funcao(*args)
        except Exception:  # noqa: BLE001
            log.exception("Erro em ouvinte da descoberta")
