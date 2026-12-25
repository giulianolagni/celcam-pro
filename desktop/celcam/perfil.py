"""Perfis salvos entre sessões (por aparelho), em JSON no diretório de dados do usuário.

Lógica pura (sem Qt): captura as preferências de um ``estado_sync``, persiste com
tolerância a arquivo ausente/corrompido e gera os comandos do protocolo para
reaplicar o perfil quando o estado real do celular difere do salvo.
"""

from __future__ import annotations

import json
import logging
import math
import os
import sys
from pathlib import Path
from typing import Any

from .i18n import IDIOMAS
from .rede import protocolo as proto

log = logging.getLogger(__name__)

VERSAO_PERFIL = 1
CHAVE_PADRAO = "padrao"
CHAVE_APP = "_app"  # preferências globais do PC (conexão automática, último destino)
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
    if video.get("codec") is not None:  # servidor antigo não informa codec: nada a salvar
        p["codec"] = proto.ler_codec_video(estado)[0]
    exp = proto.ler_exposicao(estado)
    if exp.suportada:
        p["ev"] = exp.ev
    zoom = proto.ler_zoom(estado)
    if zoom.suportado:
        p["zoom"] = round(zoom.atual, 2)
    _extrair_controles_pro(estado, p)
    if isinstance(estado.get("processamento"), dict):
        proc = proto.ler_processamento(estado)
        p["estabilizacao"] = proc.estabilizacao
        p["reducao_ruido"] = proc.reducao_ruido
        if proc.hdr_suportado:
            p["hdr"] = proc.hdr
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
    audio = proto.ler_audio(estado)
    if audio.suportado:  # servidor sem canal de áudio: nada a salvar
        p["audio_ativo"] = audio.ativo
        p["audio_mudo"] = audio.mudo
    return p


def _extrair_controles_pro(estado: dict, p: dict[str, Any]) -> None:
    """Balanço de branco e exposição manual: modo/AE lock sempre; Kelvin/ISO/obturador só se há suporte manual."""
    if isinstance(estado.get("balanco_branco"), dict):
        wb = proto.ler_balanco_branco(estado)
        p["wb_modo"] = wb.modo
        if wb.manual_disponivel:
            p["wb_kelvin"] = wb.kelvin
    if isinstance(estado.get("exposicao_manual"), dict):
        exp = proto.ler_exposicao_manual(estado)
        p["ae_travado"] = exp.ae_travado
        p["exp_modo"] = exp.modo
        if exp.manual_disponivel:
            p["iso"] = exp.iso
            p["obturador_ns"] = exp.obturador_ns


def _limitar(valor: Any, minimo: int, maximo: int) -> int:
    return min(maximo, max(minimo, int(valor)))


def _comandos_controles_pro(alvo: dict[str, Any], atual: dict[str, Any], estado: dict, trocou_camera: bool) -> list[dict[str, Any]]:
    """Comandos de balanço de branco e exposição manual (os modos voltam ao auto ao trocar de câmera)."""
    cmds: list[dict[str, Any]] = []
    if "wb_modo" in alvo and "wb_modo" in atual:
        modo_atual = "auto" if trocou_camera else atual["wb_modo"]
        kelvin_atual = atual.get("wb_kelvin")
        if alvo["wb_modo"] == "manual":
            wb = proto.ler_balanco_branco(estado)
            if wb.manual_disponivel and "wb_kelvin" in alvo:
                kelvin = _limitar(alvo["wb_kelvin"], wb.min_kelvin, wb.max_kelvin)
                if modo_atual != "manual" or kelvin != kelvin_atual:
                    cmds.append(proto.cmd_config_balanco_branco("manual", kelvin))
        elif alvo["wb_modo"] in proto.MODOS_BALANCO_BRANCO and modo_atual != alvo["wb_modo"]:
            cmds.append(proto.cmd_config_balanco_branco(alvo["wb_modo"]))
    if "exp_modo" in alvo and "exp_modo" in atual:
        modo_atual = "auto" if trocou_camera else atual["exp_modo"]
        travado_atual = False if trocou_camera else atual.get("ae_travado", False)
        if alvo["exp_modo"] == "manual":
            exp = proto.ler_exposicao_manual(estado)
            if exp.manual_disponivel and "iso" in alvo and "obturador_ns" in alvo:
                iso = _limitar(alvo["iso"], exp.min_iso, exp.max_iso)
                obturador = _limitar(alvo["obturador_ns"], exp.min_obturador_ns, exp.max_obturador_ns)
                if modo_atual != "manual" or iso != atual.get("iso") or obturador != atual.get("obturador_ns"):
                    cmds.append(proto.cmd_config_exposicao_manual(modo="manual", iso=iso, obturador_ns=obturador))
        elif alvo["exp_modo"] == "auto":
            travado = bool(alvo.get("ae_travado", False))
            if modo_atual != "auto" or travado != travado_atual:
                cmds.append(proto.cmd_config_exposicao_manual(ae_travado=travado, modo="auto"))
    return cmds


def _comandos_processamento(
    alvo: dict[str, Any], atual: dict[str, Any], estado: dict, trocou_camera: bool
) -> list[dict[str, Any]]:
    """Estabilização, redução de ruído e HDR: só modos suportados pela câmera ativa."""
    if not isinstance(estado.get("processamento"), dict):
        return []
    proc = proto.ler_processamento(estado)
    base = dict(atual)
    if trocou_camera:  # o celular normaliza o processamento ao trocar de câmera
        base["estabilizacao"] = "desligada"
        base["reducao_ruido"] = "rapida" if "rapida" in proc.reducao_ruido_modos else "desligada"
        base["hdr"] = False
    cmds: list[dict[str, Any]] = []
    for campo, modos in (("estabilizacao", proc.estabilizacao_modos), ("reducao_ruido", proc.reducao_ruido_modos)):
        valor = alvo.get(campo)
        if valor in modos and valor != base.get(campo):
            cmds.append(proto.cmd_config_processamento(**{campo: valor}))
    hdr = alvo.get("hdr")
    if isinstance(hdr, bool) and proc.hdr_suportado and hdr != base.get("hdr"):
        cmds.append(proto.cmd_config_processamento(hdr=hdr))
    return cmds


def _comandos(alvo: dict[str, Any], estado: dict) -> list[dict[str, Any]]:
    """Comandos necessários para levar ``estado`` às preferências ``alvo`` (só o que difere)."""
    atual = extrair_preferencias(estado)
    cmds: list[dict[str, Any]] = []

    def difere(chave: str) -> bool:
        return chave in alvo and alvo[chave] != atual.get(chave)

    ids = [c.get("id") for c in estado.get("cameras") or []]
    trocou_camera = bool(difere("camera_id") and alvo["camera_id"] in ids)
    if trocou_camera:
        cmds.append(proto.cmd_trocar_camera(alvo["camera_id"]))
    # antes de resolução/FPS: 4K60 salvo em HEVC não pode ser negociado ainda em H.264
    if difere("codec") and "codec" in atual and alvo["codec"] in proto.ler_codec_video(estado)[1]:
        cmds.append(proto.cmd_config_video(codec=alvo["codec"]))
    if (difere("largura") or difere("altura")) and "largura" in alvo and "altura" in alvo:
        cmds.append(proto.cmd_config_video(largura=alvo["largura"], altura=alvo["altura"]))
    if difere("fps"):
        cmds.append(proto.cmd_config_video(fps=alvo["fps"]))
    if difere("ev") and "ev" in atual:
        cmds.append(proto.cmd_config_exposicao(alvo["ev"]))
    if difere("zoom") and "zoom" in atual:
        cmds.append(proto.cmd_config_zoom(alvo["zoom"]))
    cmds.extend(_comandos_controles_pro(alvo, atual, estado, trocou_camera))
    cmds.extend(_comandos_processamento(alvo, atual, estado, trocou_camera))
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
    if "audio_ativo" in atual:
        ativo = alvo["audio_ativo"] if isinstance(alvo.get("audio_ativo"), bool) else None
        mudo = alvo["audio_mudo"] if isinstance(alvo.get("audio_mudo"), bool) else None
        if ativo == atual["audio_ativo"]:
            ativo = None
        if mudo == atual["audio_mudo"]:
            mudo = None
        if ativo is not None or mudo is not None:
            cmds.append(proto.cmd_config_audio(ativo=ativo, mudo=mudo))
    return cmds


# Preferências do PC que não existem no estado_sync (preservadas por salvar_estado).
CHAVES_LOCAIS = ("abr_ativo", "audio_dispositivo", "audio_ganho", "audio_noise_gate", "audio_atraso_ms", "focus_peaking", "efeitos_ia", "cor_video", "overlays")
GANHO_AUDIO_PADRAO = 100  # em %
GANHO_AUDIO_MAXIMO = 200
ATRASO_AUDIO_MAXIMO_MS = 500
ATRASO_AUDIO_PASSO_MS = 10

PREFERENCIAS_PADRAO: dict[str, Any] = {
    "codec": "h264",
    "ev": 0,
    "zoom": 1.0,
    "wb_modo": "auto",
    "ae_travado": False,
    "exp_modo": "auto",
    "estabilizacao": "desligada",
    "hdr": False,
    "flash_ligado": False,
    "ring_ligado": False,
    "espelho_h": False,
    "espelho_v": False,
    "grid": "desligado",
    "enquadramento": "fit",
    "audio_ativo": False,
    "audio_mudo": False,
    "audio_ganho": GANHO_AUDIO_PADRAO,
    "audio_noise_gate": False,
}


class RepositorioPerfis:
    """Persistência em ``perfil.json`` (``{"versao": 1, "perfis": {chave: {...}}, "cenas": {nome: {...}}}``).

    ``perfis`` guarda o perfil automático por aparelho; ``cenas``, os perfis nomeados pelo usuário
    (valem para qualquer aparelho). Arquivos antigos, sem ``cenas``, continuam válidos.
    """

    def __init__(self, diretorio: Path | None = None) -> None:
        self.diretorio = Path(diretorio) if diretorio is not None else diretorio_dados()
        self.arquivo = self.diretorio / "perfil.json"

    def _ler_secao(self, secao: str) -> dict[str, dict[str, Any]]:
        try:
            dados = json.loads(self.arquivo.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        itens = dados.get(secao) if isinstance(dados, dict) else None
        if not isinstance(itens, dict):
            return {}
        return {k: v for k, v in itens.items() if isinstance(k, str) and isinstance(v, dict)}

    def _ler(self) -> dict[str, dict[str, Any]]:
        return self._ler_secao("perfis")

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

    def _gravar(
        self, perfis: dict[str, dict[str, Any]], cenas: dict[str, dict[str, Any]] | None = None
    ) -> bool:
        """Grava o documento; sem ``cenas``, preserva as que já estão no disco."""
        if cenas is None:
            cenas = self._ler_secao("cenas")
        documento = {"versao": VERSAO_PERFIL, "perfis": perfis, "cenas": cenas}
        try:
            self.diretorio.mkdir(parents=True, exist_ok=True)
            tmp = self.arquivo.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(documento, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.arquivo)
            return True
        except OSError:
            log.warning("Não foi possível gravar %s", self.arquivo, exc_info=True)
            return False

    # --- API de alto nível usada pela janela
    def salvar_estado(self, estado: dict) -> bool:
        chave = chave_dispositivo(estado)
        prefs = extrair_preferencias(estado)
        anteriores = self.carregar(chave)
        for local in CHAVES_LOCAIS:  # preferências só do PC (não vêm do estado_sync): preserva
            valor = anteriores.get(local)
            if valor is not None:
                prefs[local] = valor
        if proto.protecao_termica_agindo(estado):  # redução pelo calor não é escolha do usuário
            for campo in ("largura", "altura", "fps"):
                if campo in anteriores:
                    prefs[campo] = anteriores[campo]
                else:
                    prefs.pop(campo, None)
        return self.salvar(chave, prefs)

    def abr_ativo(self, estado: dict | None) -> bool:
        """Toggle "Qualidade automática (ABR)" salvo no perfil do aparelho (padrão: desligado)."""
        return bool(self.carregar(chave_dispositivo(estado)).get("abr_ativo", False))

    def definir_abr(self, estado: dict | None, ativo: bool) -> bool:
        chave = chave_dispositivo(estado)
        prefs = self.carregar(chave)
        prefs["abr_ativo"] = bool(ativo)
        return self.salvar(chave, prefs)

    def focus_peaking(self, estado: dict | None) -> bool:
        """Toggle do Focus Peaking no preview (padrão: desligado)."""
        return self.carregar(chave_dispositivo(estado)).get("focus_peaking") is True

    def definir_focus_peaking(self, estado: dict | None, ativo: bool) -> bool:
        chave = chave_dispositivo(estado)
        prefs = self.carregar(chave)
        prefs["focus_peaking"] = bool(ativo)
        return self.salvar(chave, prefs)

    def efeitos_ia(self, estado: dict | None) -> dict[str, Any]:
        """Efeitos de IA do PC, sanitizados (padrão: todos desligados)."""
        from .video.efeitos import ConfigEfeitosVisuais  # tardio: efeitos -> ia_modelos -> perfil

        return ConfigEfeitosVisuais.de_dict(self.carregar(chave_dispositivo(estado)).get("efeitos_ia")).para_dict()

    def definir_efeitos_ia(self, estado: dict | None, dados: dict[str, Any]) -> bool:
        from .video.efeitos import ConfigEfeitosVisuais

        chave = chave_dispositivo(estado)
        prefs = self.carregar(chave)
        prefs["efeitos_ia"] = ConfigEfeitosVisuais.de_dict(dados).para_dict()
        return self.salvar(chave, prefs)

    def cor_video(self, estado: dict | None) -> dict[str, Any]:
        """Ajustes de cor e LUT do PC, sanitizados (padrão: neutros)."""
        from .video.cor import ConfigCor

        return ConfigCor.de_dict(self.carregar(chave_dispositivo(estado)).get("cor_video")).para_dict()

    def definir_cor_video(self, estado: dict | None, dados: dict[str, Any]) -> bool:
        from .video.cor import ConfigCor

        chave = chave_dispositivo(estado)
        prefs = self.carregar(chave)
        prefs["cor_video"] = ConfigCor.de_dict(dados).para_dict()
        return self.salvar(chave, prefs)

    def overlays(self, estado: dict | None) -> dict[str, Any]:
        """Logo, lower-third e moldura do PC, sanitizados (padrão: desligados)."""
        from .video.overlays import ConfigOverlays

        return ConfigOverlays.de_dict(self.carregar(chave_dispositivo(estado)).get("overlays")).para_dict()

    def definir_overlays(self, estado: dict | None, dados: dict[str, Any]) -> bool:
        from .video.overlays import ConfigOverlays

        chave = chave_dispositivo(estado)
        prefs = self.carregar(chave)
        prefs["overlays"] = ConfigOverlays.de_dict(dados).para_dict()
        return self.salvar(chave, prefs)

    def dispositivo_audio(self, estado: dict | None) -> str | None:
        """Nome da saída de áudio escolhida no PC para este aparelho (``None`` = automático)."""
        valor = self.carregar(chave_dispositivo(estado)).get("audio_dispositivo")
        return valor if isinstance(valor, str) and valor else None

    def definir_dispositivo_audio(self, estado: dict | None, nome: str | None) -> bool:
        chave = chave_dispositivo(estado)
        prefs = self.carregar(chave)
        if nome:
            prefs["audio_dispositivo"] = nome
        else:
            prefs.pop("audio_dispositivo", None)
        return self.salvar(chave, prefs)

    def ganho_audio(self, estado: dict | None) -> int:
        """Ganho do áudio no PC em % (0 a 200); ausente ou inválido vira 100."""
        valor = self.carregar(chave_dispositivo(estado)).get("audio_ganho")
        if isinstance(valor, bool) or not isinstance(valor, (int, float)):
            return GANHO_AUDIO_PADRAO
        if isinstance(valor, float) and not math.isfinite(valor):
            return GANHO_AUDIO_PADRAO
        return _limitar(valor, 0, GANHO_AUDIO_MAXIMO)

    def definir_ganho_audio(self, estado: dict | None, pct: int) -> bool:
        chave = chave_dispositivo(estado)
        prefs = self.carregar(chave)
        prefs["audio_ganho"] = _limitar(pct, 0, GANHO_AUDIO_MAXIMO)
        return self.salvar(chave, prefs)

    def noise_gate_audio(self, estado: dict | None) -> bool:
        """Toggle do Noise Gate no PC; ausente ou inválido vira desligado."""
        return self.carregar(chave_dispositivo(estado)).get("audio_noise_gate") is True

    def definir_noise_gate_audio(self, estado: dict | None, ativo: bool) -> bool:
        chave = chave_dispositivo(estado)
        prefs = self.carregar(chave)
        prefs["audio_noise_gate"] = bool(ativo)
        return self.salvar(chave, prefs)

    def atraso_audio(self, estado: dict | None) -> int:
        """Atraso do áudio no PC em ms (0 a 500, passos de 10); ausente ou inválido vira 0."""
        valor = self.carregar(chave_dispositivo(estado)).get("audio_atraso_ms")
        if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not math.isfinite(valor):
            return 0
        valor = min(ATRASO_AUDIO_MAXIMO_MS, max(0, int(round(valor))))
        return int(round(valor / ATRASO_AUDIO_PASSO_MS)) * ATRASO_AUDIO_PASSO_MS

    def definir_atraso_audio(self, estado: dict | None, ms: int) -> bool:
        chave = chave_dispositivo(estado)
        prefs = self.carregar(chave)
        prefs["audio_atraso_ms"] = min(ATRASO_AUDIO_MAXIMO_MS, max(0, int(ms)))
        return self.salvar(chave, prefs)

    def pin_host(self, host: str) -> str:
        """PIN salvo para o celular de IP ``host`` (vazio se não houver)."""
        valor = self.carregar(f"ip:{host}").get("pin")
        return valor if isinstance(valor, str) else ""

    def definir_pin_host(self, host: str, pin: str) -> bool:
        chave = f"ip:{host}"
        if not pin:
            return self.remover(chave)
        return self.salvar(chave, {"pin": pin})

    # --- cenas (perfis nomeados); não interferem no perfil automático
    def listar_cenas(self) -> list[str]:
        return sorted(self._ler_secao("cenas"), key=str.casefold)

    def salvar_cena(self, nome: str, estado: dict) -> bool:
        """Salva o estado atual como cena ``nome`` (sobrescreve); nome ou estado vazio é rejeitado."""
        nome = nome.strip()
        prefs = extrair_preferencias(estado)
        if not nome or not prefs:
            return False
        cenas = self._ler_secao("cenas")
        cenas[nome] = prefs
        return self._gravar(self._ler(), cenas)

    def excluir_cena(self, nome: str) -> bool:
        cenas = self._ler_secao("cenas")
        if cenas.pop(nome, None) is None:
            return False
        return self._gravar(self._ler(), cenas)

    def comandos_aplicar_cena(self, nome: str, estado: dict) -> list[dict[str, Any]]:
        """Mesmo gerador de comandos da reaplicação do perfil automático."""
        cena = self._ler_secao("cenas").get(nome)
        return _comandos(cena, estado) if cena else []

    # --- preferências globais do aplicativo (não são por aparelho)
    def conectar_automaticamente(self) -> bool:
        """Opção "Conectar automaticamente ao abrir" (padrão: desligada)."""
        return bool(self.carregar(CHAVE_APP).get("conectar_automatico", False))

    def definir_conectar_automaticamente(self, ativo: bool) -> bool:
        prefs = self.carregar(CHAVE_APP)
        prefs["conectar_automatico"] = bool(ativo)
        return self.salvar(CHAVE_APP, prefs)

    def atalhos_globais(self) -> bool:
        """Opção "Atalhos globais (Ctrl+Alt)" (padrão: ligada)."""
        return bool(self.carregar(CHAVE_APP).get("atalhos_globais", True))

    def definir_atalhos_globais(self, ativo: bool) -> bool:
        prefs = self.carregar(CHAVE_APP)
        prefs["atalhos_globais"] = bool(ativo)
        return self.salvar(CHAVE_APP, prefs)

    def mostrar_hud(self) -> bool:
        """Opção "Mostrar estatísticas sobre o preview" (padrão: desligada)."""
        return bool(self.carregar(CHAVE_APP).get("mostrar_hud", False))

    def definir_mostrar_hud(self, ativo: bool) -> bool:
        prefs = self.carregar(CHAVE_APP)
        prefs["mostrar_hud"] = bool(ativo)
        return self.salvar(CHAVE_APP, prefs)

    def decodificacao_gpu(self) -> bool:
        """Opção "Decodificação por GPU" (padrão: ligada)."""
        return bool(self.carregar(CHAVE_APP).get("decodificacao_gpu", True))

    def definir_decodificacao_gpu(self, ativo: bool) -> bool:
        prefs = self.carregar(CHAVE_APP)
        prefs["decodificacao_gpu"] = bool(ativo)
        return self.salvar(CHAVE_APP, prefs)

    def idioma(self) -> str:
        """Idioma da interface: ``auto`` (padrão), ``pt_BR``, ``en`` ou ``es``."""
        valor = self.carregar(CHAVE_APP).get("idioma")
        return valor if valor in IDIOMAS else "auto"

    def definir_idioma(self, codigo: str) -> bool:
        prefs = self.carregar(CHAVE_APP)
        prefs["idioma"] = codigo if codigo in IDIOMAS else "auto"
        return self.salvar(CHAVE_APP, prefs)

    def ultimo_destino(self) -> tuple[str, int] | None:
        """Último IP/host e porta de controle conectados com sucesso (``None`` se nunca conectou)."""
        prefs = self.carregar(CHAVE_APP)
        host, porta = prefs.get("ultimo_host"), prefs.get("ultima_porta")
        if not isinstance(host, str) or not host.strip() or not isinstance(porta, int):
            return None
        return host.strip(), porta

    def definir_ultimo_destino(self, host: str, porta: int) -> bool:
        if not host:
            return False
        prefs = self.carregar(CHAVE_APP)
        if prefs.get("ultimo_host") == host and prefs.get("ultima_porta") == porta:
            return True
        prefs["ultimo_host"], prefs["ultima_porta"] = host, int(porta)
        return self.salvar(CHAVE_APP, prefs)

    def comandos_reaplicacao(self, estado: dict) -> list[dict[str, Any]]:
        perfil = self.carregar(chave_dispositivo(estado))
        if proto.ler_protecao_termica(estado) and proto.ler_alerta_termico(estado) == "critico":
            # subir o vídeo agora anularia a proteção, que não reduz de novo até o celular esfriar
            perfil = {k: v for k, v in perfil.items() if k not in ("largura", "altura", "fps")}
        return _comandos(perfil, estado) if perfil else []

    def comandos_restaurar_padrao(self, estado: dict) -> list[dict[str, Any]]:
        """Remove o perfil do aparelho e devolve os comandos que levam o celular ao padrão."""
        self.remover(chave_dispositivo(estado))
        return _comandos(PREFERENCIAS_PADRAO, estado)
