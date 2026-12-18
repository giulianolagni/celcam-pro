"""Perfis salvos entre sessões (por aparelho), em JSON no diretório de dados do usuário.

Lógica pura (sem Qt): captura as preferências de um ``estado_sync``, persiste com
tolerância a arquivo ausente/corrompido e gera os comandos do protocolo para
reaplicar o perfil quando o estado real do celular difere do salvo.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

from .rede import protocolo as proto

log = logging.getLogger(__name__)

VERSAO_PERFIL = 1
CHAVE_PADRAO = "padrao"
_GRIDS = ("desligado", "tercos", "mira_tercos")


def diretorio_dados(plataforma: str | None = None, ambiente: dict[str, str] | None = None, home: Path | None = None) -> Path:
    """``%APPDATA%/CelCamPro`` no Windows; ``~/.config/celcampro`` nos demais."""
    plataforma = plataforma or sys.platform
    env = os.environ if ambiente is None else ambiente
    home = home or Path.home()
    if plataforma.startswith("win"):
        base = env.get("APPDATA")
        return (Path(base) if base else home / "AppData" / "Roaming") / "CelCamPro"
    base = env.get("XDG_CONFIG_HOME")
    return (Path(base) if base else home / ".config") / "celcampro"


def chave_dispositivo(estado: dict | None) -> str:
    """Identificador do aparelho no ``estado_sync`` (``dispositivo.id``/``serial``/``modelo``), senão ``padrao``."""
    disp = (estado or {}).get("dispositivo")
    if isinstance(disp, dict):
        for campo in ("id", "serial", "modelo", "nome"):
            valor = disp.get(campo)
            if isinstance(valor, str) and valor.strip():
                return valor.strip()
    return CHAVE_PADRAO


def extrair_preferencias(estado: dict) -> dict[str, Any]:
    """Preferências de sessão presentes no ``estado_sync`` (campos ausentes ficam de fora)."""
    p: dict[str, Any] = {}
    if estado.get("camera_ativa"):
        p["camera_id"] = estado["camera_ativa"]
    video = estado.get("video") or {}
    if video.get("largura") is not None and video.get("altura") is not None:
        p["largura"], p["altura"] = int(video["largura"]), int(video["altura"])
    if video.get("fps") is not None:
        p["fps"] = int(video["fps"])
    exp = proto.ler_exposicao(estado)
    if exp.suportada:
        p["ev"] = exp.ev
    zoom = proto.ler_zoom(estado)
    if zoom.suportado:
        p["zoom"] = round(zoom.atual, 2)
    if isinstance(estado.get("flash"), dict):
        flash = estado["flash"]
        p["flash_ligado"] = bool(flash.get("ligado", False))
        if flash.get("nivel") is not None:
            p["flash_nivel"] = int(flash["nivel"])
    ring = estado.get("ring_light")
    if isinstance(ring, dict):
        p["ring_ligado"] = bool(ring.get("ligado", False))
        for campo in ("brilho", "espessura"):
            if ring.get(campo) is not None:
                p[f"ring_{campo}"] = int(ring[campo])
        if ring.get("temperatura"):
            p["ring_temperatura"] = ring["temperatura"]
    if isinstance(estado.get("espelho"), dict):
        p["espelho_h"] = bool(estado["espelho"].get("horizontal", False))
        p["espelho_v"] = bool(estado["espelho"].get("vertical", False))
    if estado.get("grid"):
        p["grid"] = estado["grid"]
    enq = (estado.get("orientacao") or {}).get("enquadramento")
    if enq:
        p["enquadramento"] = enq
    return p


def _comandos(alvo: dict[str, Any], estado: dict) -> list[dict[str, Any]]:
    """Comandos necessários para levar ``estado`` às preferências ``alvo`` (só o que difere)."""
    atual = extrair_preferencias(estado)
    cmds: list[dict[str, Any]] = []

    def difere(chave: str) -> bool:
        return chave in alvo and alvo[chave] != atual.get(chave)

    ids = [c.get("id") for c in estado.get("cameras") or []]
    if difere("camera_id") and alvo["camera_id"] in ids:
        cmds.append(proto.cmd_trocar_camera(alvo["camera_id"]))
    if (difere("largura") or difere("altura")) and "largura" in alvo and "altura" in alvo:
        cmds.append(proto.cmd_config_video(largura=alvo["largura"], altura=alvo["altura"]))
    if difere("fps"):
        cmds.append(proto.cmd_config_video(fps=alvo["fps"]))
    if difere("ev") and "ev" in atual:
        cmds.append(proto.cmd_config_exposicao(alvo["ev"]))
    if difere("zoom") and "zoom" in atual:
        cmds.append(proto.cmd_config_zoom(alvo["zoom"]))
    if difere("flash_nivel") and "flash_nivel" in atual:
        cmds.append(proto.cmd_config_flash(nivel=alvo["flash_nivel"]))
    if difere("flash_ligado") and "flash_ligado" in atual:
        cmds.append(proto.cmd_config_flash(ligado=alvo["flash_ligado"]))
    if "ring_ligado" in atual:
        for campo in ("brilho", "espessura", "temperatura"):
            if difere(f"ring_{campo}"):
                cmds.append(proto.cmd_config_ring_light(**{campo: alvo[f"ring_{campo}"]}))
        if difere("ring_ligado"):
            cmds.append(proto.cmd_config_ring_light(ligado=alvo["ring_ligado"]))
    for chave, eixo in (("espelho_h", "horizontal"), ("espelho_v", "vertical")):
        if difere(chave) and chave in atual:  # o espelho é alternância: só envia se difere
            cmds.append(proto.cmd_alternar_espelho(eixo))
    if difere("grid") and alvo["grid"] in _GRIDS:
        cmds.append(proto.cmd_alternar_grid(modo=alvo["grid"]))
    if difere("enquadramento") and alvo["enquadramento"] in ("fit", "fill"):
        cmds.append(proto.cmd_config_orientacao(enquadramento=alvo["enquadramento"]))
    return cmds


# Preferências do PC que não existem no estado_sync (preservadas por salvar_estado).
CHAVES_LOCAIS = ("abr_ativo",)

PREFERENCIAS_PADRAO: dict[str, Any] = {
    "ev": 0,
    "zoom": 1.0,
    "flash_ligado": False,
    "ring_ligado": False,
    "espelho_h": False,
    "espelho_v": False,
    "grid": "desligado",
    "enquadramento": "fit",
}


class RepositorioPerfis:
    """Persistência em ``perfil.json`` (``{"versao": 1, "perfis": {chave: {...}}}``)."""

    def __init__(self, diretorio: Path | None = None) -> None:
        self.diretorio = Path(diretorio) if diretorio is not None else diretorio_dados()
        self.arquivo = self.diretorio / "perfil.json"

    def _ler(self) -> dict[str, dict[str, Any]]:
        try:
            dados = json.loads(self.arquivo.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        perfis = dados.get("perfis") if isinstance(dados, dict) else None
        if not isinstance(perfis, dict):
            return {}
        return {k: v for k, v in perfis.items() if isinstance(k, str) and isinstance(v, dict)}

    def carregar(self, chave: str) -> dict[str, Any]:
        return dict(self._ler().get(chave, {}))

    def salvar(self, chave: str, preferencias: dict[str, Any]) -> bool:
        perfis = self._ler()
        if perfis.get(chave) == preferencias:
            return True
        perfis[chave] = preferencias
        return self._gravar(perfis)

    def remover(self, chave: str) -> bool:
        perfis = self._ler()
        if perfis.pop(chave, None) is None:
            return True
        return self._gravar(perfis)

    def _gravar(self, perfis: dict[str, dict[str, Any]]) -> bool:
        try:
            self.diretorio.mkdir(parents=True, exist_ok=True)
            tmp = self.arquivo.with_suffix(".json.tmp")
            tmp.write_text(json.dumps({"versao": VERSAO_PERFIL, "perfis": perfis}, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.arquivo)
            return True
        except OSError:
            log.warning("Não foi possível gravar %s", self.arquivo, exc_info=True)
            return False

    # --- API de alto nível usada pela janela
    def salvar_estado(self, estado: dict) -> bool:
        chave = chave_dispositivo(estado)
        prefs = extrair_preferencias(estado)
        for local in CHAVES_LOCAIS:  # preferências só do PC (não vêm do estado_sync): preserva
            valor = self.carregar(chave).get(local)
            if valor is not None:
                prefs[local] = valor
        return self.salvar(chave, prefs)

    def abr_ativo(self, estado: dict | None) -> bool:
        """Toggle "Qualidade automática (ABR)" salvo no perfil do aparelho (padrão: desligado)."""
        return bool(self.carregar(chave_dispositivo(estado)).get("abr_ativo", False))

    def definir_abr(self, estado: dict | None, ativo: bool) -> bool:
        chave = chave_dispositivo(estado)
        prefs = self.carregar(chave)
        prefs["abr_ativo"] = bool(ativo)
        return self.salvar(chave, prefs)

    def comandos_reaplicacao(self, estado: dict) -> list[dict[str, Any]]:
        perfil = self.carregar(chave_dispositivo(estado))
        return _comandos(perfil, estado) if perfil else []

    def comandos_restaurar_padrao(self, estado: dict) -> list[dict[str, Any]]:
        """Remove o perfil do aparelho e devolve os comandos que levam o celular ao padrão."""
        self.remover(chave_dispositivo(estado))
        return _comandos(PREFERENCIAS_PADRAO, estado)
