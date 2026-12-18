"""Dispositivos de saída de áudio e detecção de dispositivos virtuais (lógica pura + ``sounddevice`` opcional).

O áudio do celular é tocado num dispositivo de saída; para virar "microfone" no PC, ele deve ir
para um cabo virtual (VB-Cable "CABLE Input" no Windows; sink nulo do PulseAudio/PipeWire no Linux).
A ausência de ``sounddevice``/dispositivos nunca causa crash: as funções devolvem listas vazias.
"""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)

# Trechos (minúsculos) que identificam saídas virtuais.
_MARCAS_WINDOWS = ("cable input", "vb-audio", "voicemeeter", "virtual cable")
_MARCAS_LINUX = ("null", "virtual", "celcam", "easyeffects", "loopback")

DICA_WINDOWS = "Para usar como microfone, instale o VB-Cable (vb-audio.com/Cable) e escolha \"CABLE Input\"."
DICA_LINUX = (
    "Para usar como microfone, crie um sink virtual: pactl load-module module-null-sink "
    "sink_name=celcam sink_properties=device.description=CelCam"
)
DICA_PADRAO = "Nenhum dispositivo de áudio virtual detectado: escolha uma saída para ouvir o áudio."


@dataclass(frozen=True)
class DispositivoSaida:
    nome: str
    indice: int | None = None  # índice do PortAudio (None = padrão do sistema)
    virtual: bool = False
    padrao: bool = False


def eh_virtual(nome: str, plataforma: str | None = None) -> bool:
    plataforma = plataforma or sys.platform
    marcas = _MARCAS_WINDOWS if plataforma.startswith("win") else _MARCAS_LINUX
    baixo = nome.lower()
    return any(m in baixo for m in marcas)


def dica_virtual(plataforma: str | None = None) -> str:
    plataforma = plataforma or sys.platform
    if plataforma.startswith("win"):
        return DICA_WINDOWS
    if plataforma.startswith("linux"):
        return DICA_LINUX
    return DICA_PADRAO


def importar_sounddevice() -> Any | None:
    """``sounddevice`` ou ``None`` (pacote ausente ou PortAudio indisponível)."""
    try:
        import sounddevice as sd  # noqa: PLC0415 - import opcional

        return sd
    except Exception:  # noqa: BLE001 - ImportError ou OSError do PortAudio
        log.info("sounddevice indisponível: áudio do celular desativado")
        return None


def interpretar_dispositivos(
    dispositivos: list[dict], apis: list[dict], saida_padrao: int | None, plataforma: str | None = None
) -> list[DispositivoSaida]:
    """Converte ``sd.query_devices()``/``query_hostapis()`` em saídas únicas (função pura).

    Mantém só a API do dispositivo padrão (evita MME/WASAPI/DirectSound duplicados no Windows)
    e remove nomes repetidos.
    """
    api_padrao: int | None = None
    if saida_padrao is not None and 0 <= saida_padrao < len(dispositivos):
        api_padrao = dispositivos[saida_padrao].get("hostapi")
    resultado: list[DispositivoSaida] = []
    vistos: set[str] = set()
    for i, d in enumerate(dispositivos):
        if int(d.get("max_output_channels", 0) or 0) <= 0:
            continue
        if api_padrao is not None and d.get("hostapi") != api_padrao:
            continue
        nome = str(d.get("name", "")).strip()
        if not nome or nome in vistos:
            continue
        vistos.add(nome)
        resultado.append(DispositivoSaida(nome, i, eh_virtual(nome, plataforma), i == saida_padrao))
    return resultado


def listar_saidas(sd: Any | None = None, plataforma: str | None = None) -> list[DispositivoSaida]:
    """Saídas disponíveis; lista vazia se não houver ``sounddevice`` ou se a consulta falhar."""
    sd = sd if sd is not None else importar_sounddevice()
    if sd is None:
        return []
    try:
        dispositivos = [dict(d) for d in sd.query_devices()]
        apis = [dict(a) for a in sd.query_hostapis()]
        padrao = sd.default.device[1] if sd.default.device else None
        padrao = padrao if isinstance(padrao, int) and padrao >= 0 else None
        return interpretar_dispositivos(dispositivos, apis, padrao, plataforma)
    except Exception:  # noqa: BLE001
        log.warning("Falha ao listar dispositivos de áudio", exc_info=True)
        return []


def existe_virtual(saidas: list[DispositivoSaida]) -> bool:
    return any(d.virtual for d in saidas)


def escolher_saida(saidas: list[DispositivoSaida], preferido: str | None = None) -> DispositivoSaida | None:
    """Prioridade: preferido salvo (se existir) > primeiro virtual > ``None``.

    No modo Automático nunca cai nas caixas de som: tocar o microfone do celular nelas pode causar
    eco/microfonia. Quem quiser ouvir escolhe a saída explicitamente.
    """
    if preferido:
        for d in saidas:
            if d.nome == preferido:
                return d
    for d in saidas:
        if d.virtual:
            return d
    return None
