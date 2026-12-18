"""Parse puro da URI de pareamento exibida em QR Code pelo celular.

Formato: ``celcam://conectar?ip=<IP>&porta=5545&pin=<PIN>``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

from .protocolo import PORTA_CONTROLE

_PIN_RE = re.compile(r"^\d{4,8}$")


class PareamentoInvalido(ValueError):
    """URI de pareamento mal formada."""


@dataclass(frozen=True)
class Pareamento:
    host: str
    porta: int
    pin: str


def pin_valido(pin: str) -> bool:
    return bool(_PIN_RE.match(pin or ""))


def interpretar_uri_pareamento(texto: str) -> Pareamento:
    """Extrai IP, porta e PIN de ``celcam://conectar?...``; levanta ``PareamentoInvalido``."""
    partes = urlsplit((texto or "").strip())
    if partes.scheme.lower() != "celcam" or partes.netloc.lower() != "conectar":
        raise PareamentoInvalido("Use uma URI no formato celcam://conectar?ip=...&porta=...&pin=...")
    q = parse_qs(partes.query)
    host = (q.get("ip") or [""])[0].strip()
    if not host:
        raise PareamentoInvalido("A URI não contém o IP do celular.")
    bruta = (q.get("porta") or [str(PORTA_CONTROLE)])[0]
    try:
        porta = int(bruta)
    except ValueError:
        raise PareamentoInvalido(f"Porta inválida: {bruta!r}") from None
    if not 1 <= porta <= 65535:
        raise PareamentoInvalido(f"Porta fora do intervalo: {porta}")
    pin = (q.get("pin") or [""])[0].strip()
    if pin and not pin_valido(pin):
        raise PareamentoInvalido("PIN inválido (use de 4 a 8 dígitos).")
    return Pareamento(host, porta, pin)
