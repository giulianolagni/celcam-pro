"""ABR (qualidade automática): controlador puro de bitrate/resolução/FPS.

Sem Qt nem I/O: recebe amostras (latência, FPS real) e devolve os comandos do protocolo
a enviar ao celular. Degrada primeiro o **bitrate** (``config_bitrate``, ajuste ao vivo no
encoder, sem reiniciar a sessão); só com o bitrate no piso reduz **resolução** e depois **FPS**
(``config_video``, que reinicia o encoder). Restaura de forma gradual e mais lenta que a
degradação (histerese + cooldown), sem nunca passar do alvo escolhido pelo usuário.

A proteção térmica do celular tem prioridade: enquanto ela pode estar agindo, o ABR só mexe no
bitrate e não adota o vídeo reduzido como alvo. A escada de resoluções mantém a proporção do alvo.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import protocolo as proto

BITRATE_MIN_KBPS = 1000
BITRATE_MAX_KBPS = 50000  # limite do protocolo (config_bitrate)
_PASSO_BITRATE_KBPS = 50


@dataclass
class ConfigABR:
    latencia_alta_ms: float = 150.0  # acima disso a amostra é "ruim"
    latencia_baixa_ms: float = 80.0  # abaixo disso (e FPS ok) a amostra é "boa"
    fps_ruim_ratio: float = 0.80  # FPS real < alvo * ratio => ruim
    fps_bom_ratio: float = 0.95
    amostras_para_degradar: int = 3
    amostras_para_restaurar: int = 10
    cooldown_degradar_s: float = 4.0
    cooldown_restaurar_s: float = 10.0
    fator_degradar: float = 0.70
    fator_restaurar: float = 1.15
    bitrate_min_kbps: int = BITRATE_MIN_KBPS
    fracao_bitrate_para_restaurar_qualidade: float = 0.6  # só sobe resolução/FPS com bitrate >= isso do alvo


@dataclass(frozen=True)
class AlvoABR:
    """Qualidade desejada pelo usuário (e as escadas de degradação permitidas)."""

    bitrate_kbps: int
    resolucao: tuple[int, int]
    fps: int
    resolucoes: tuple[tuple[int, int], ...] = ()  # opções da câmera ativa
    fps_disponiveis: tuple[int, ...] = ()


def alvo_de_estado(estado: dict[str, Any] | None) -> AlvoABR | None:
    """Extrai o alvo do ``estado_sync`` (``None`` se faltar vídeo)."""
    video = (estado or {}).get("video") or {}
    try:
        alvo_bitrate = int(video["bitrate_kbps"])
        res = (int(video["largura"]), int(video["altura"]))
        fps = int(video["fps"])
    except (KeyError, TypeError, ValueError):
        return None
    ativa = next((c for c in (estado or {}).get("cameras") or [] if c.get("id") == estado.get("camera_ativa")), {})
    resolucoes = tuple(
        (int(r["largura"]), int(r["altura"])) for r in ativa.get("resolucoes") or [] if "largura" in r and "altura" in r
    )
    fps_disp = tuple(int(f) for f in ativa.get("fps") or [])
    return AlvoABR(alvo_bitrate, res, fps, resolucoes, fps_disp)


@dataclass
class _Estado:
    bitrate: int
    resolucao: tuple[int, int]
    fps: int


@dataclass
class ControladorABR:
    config: ConfigABR = field(default_factory=ConfigABR)

    def __post_init__(self) -> None:
        self._alvo: AlvoABR | None = None
        self._atual: _Estado | None = None
        self._ruins = 0
        self._boas = 0
        self._ultima_acao = float("-inf")
        self._ultimo_foi_degradar = False
        self._calor = False  # proteção térmica agindo no celular
        self._fps_efetivo: int | None = None  # FPS que o celular diz estar enviando

    # ------------------------------------------------------------------ alvo
    @property
    def degradado(self) -> bool:
        a, t = self._atual, self._alvo
        return bool(a and t and (a.bitrate < t.bitrate_kbps or a.resolucao != t.resolucao or a.fps != t.fps))

    @property
    def alvo(self) -> AlvoABR | None:
        return self._alvo

    def definir_alvo(self, alvo: AlvoABR | None) -> None:
        """Define a qualidade desejada. Ignorado enquanto degradado (o estado real é o degradado)."""
        if alvo is None or self.degradado:
            return
        self._alvo = alvo
        self._atual = _Estado(alvo.bitrate_kbps, alvo.resolucao, alvo.fps)

    def observar_estado(self, estado: dict[str, Any] | None) -> None:
        """Consome um ``estado_sync``: calor, FPS efetivo e o alvo do usuário.

        Sob calor o alvo não é trocado, mas sem nenhum (conexão ou ajuste com o celular quente) adota o
        atual, para o ajuste de bitrate continuar valendo.
        """
        self._calor = proto.protecao_termica_agindo(estado)
        atual = alvo_de_estado(estado)
        self._fps_efetivo = atual.fps if atual is not None else None
        if not self._calor or self._alvo is None:
            self.definir_alvo(atual)

    def reiniciar(self) -> None:
        """Descarta alvo e contadores (mudança manual do usuário, reconexão ou ABR desligado)."""
        self._alvo = None
        self._atual = None
        self._ruins = self._boas = 0
        self._ultima_acao = float("-inf")

    def descricao(self) -> str:
        """Texto curto do estado degradado (vazio se na qualidade alvo)."""
        if not self.degradado or self._atual is None:
            return ""
        a = self._atual
        return f"{a.bitrate / 1000:.1f} Mbps · {a.resolucao[1]}p · {a.fps} fps"

    def comandos_para_alvo(self) -> list[dict[str, Any]]:
        """Comandos que devolvem o celular ao alvo (ao desligar o ABR enquanto degradado)."""
        a, t = self._atual, self._alvo
        if not (a and t) or not self.degradado:
            return []
        cmds: list[dict[str, Any]] = []
        if a.resolucao != t.resolucao or a.fps != t.fps:
            cmds.append(
                proto.cmd_config_video(
                    largura=t.resolucao[0] if a.resolucao != t.resolucao else None,
                    altura=t.resolucao[1] if a.resolucao != t.resolucao else None,
                    fps=t.fps if a.fps != t.fps else None,
                )
            )
        if a.bitrate != t.bitrate_kbps:
            cmds.append(proto.cmd_config_bitrate(t.bitrate_kbps))
        return cmds

    # ------------------------------------------------------------- classificação
    def classificar(self, latencia_ms: float | None, fps_real: float | None, fps_alvo: int) -> str:
        """``"ruim"``, ``"bom"`` ou ``"neutro"`` para uma amostra."""
        c = self.config
        ruim = (latencia_ms is not None and latencia_ms > c.latencia_alta_ms) or (
            fps_real is not None and fps_real > 0 and fps_real < fps_alvo * c.fps_ruim_ratio
        )
        if ruim:
            return "ruim"
        lat_ok = latencia_ms is None or latencia_ms < c.latencia_baixa_ms
        fps_ok = fps_real is None or fps_real >= fps_alvo * c.fps_bom_ratio
        return "bom" if lat_ok and fps_ok and (latencia_ms is not None or fps_real) else "neutro"

    # ----------------------------------------------------------------- laço
    def atualizar(self, agora: float, latencia_ms: float | None, fps_real: float | None) -> list[dict[str, Any]]:
        """Processa uma amostra (~1/s) e devolve os comandos a enviar (normalmente 0 ou 1)."""
        if self._alvo is None or self._atual is None:
            return []
        c = self.config
        # O celular pode enviar menos que o último comando (calor, limite do aparelho).
        fps_esperado = min(self._atual.fps, self._fps_efetivo or self._atual.fps)
        classe = self.classificar(latencia_ms, fps_real, fps_esperado)
        if classe == "ruim":
            self._ruins += 1
            self._boas = 0
        elif classe == "bom":
            self._boas += 1
            self._ruins = 0
        else:  # neutro quebra as sequências (histerese)
            self._ruins = self._boas = 0

        if self._ruins >= c.amostras_para_degradar and agora - self._ultima_acao >= c.cooldown_degradar_s:
            cmds = self._degradar()
            if cmds:
                self._registrar(agora, True)
            return cmds
        if self._boas >= c.amostras_para_restaurar and agora - self._ultima_acao >= c.cooldown_restaurar_s:
            cmds = self._restaurar()
            if cmds:
                self._registrar(agora, False)
            return cmds
        return []

    def _registrar(self, agora: float, degradou: bool) -> None:
        self._ultima_acao = agora
        self._ultimo_foi_degradar = degradou
        self._ruins = self._boas = 0

    # ------------------------------------------------------------- degradação
    def _degradar(self) -> list[dict[str, Any]]:
        a, c = self._atual, self.config
        assert a is not None
        if a.bitrate > c.bitrate_min_kbps:
            novo = max(c.bitrate_min_kbps, _arredondar(a.bitrate * c.fator_degradar))
            if novo < a.bitrate:
                a.bitrate = novo
                return [proto.cmd_config_bitrate(novo)]
        if self._calor:  # config_video reiniciaria o encoder por cima da proteção térmica
            return []
        menor = self._proxima_resolucao(a.resolucao, descendo=True)
        if menor is not None:
            a.resolucao = menor
            return [proto.cmd_config_video(largura=menor[0], altura=menor[1])]
        menor_fps = self._proximo_fps(a.fps, descendo=True)
        if menor_fps is not None:
            a.fps = menor_fps
            return [proto.cmd_config_video(fps=menor_fps)]
        return []

    # ------------------------------------------------------------- restauração
    def _restaurar(self) -> list[dict[str, Any]]:
        a, t, c = self._atual, self._alvo, self.config
        assert a is not None and t is not None
        pronto_p_qualidade = a.bitrate >= t.bitrate_kbps * c.fracao_bitrate_para_restaurar_qualidade
        if pronto_p_qualidade and not self._calor:
            if a.fps != t.fps:
                maior_fps = self._proximo_fps(a.fps, descendo=False)
                if maior_fps is not None:
                    a.fps = maior_fps
                    return [proto.cmd_config_video(fps=maior_fps)]
            if a.resolucao != t.resolucao:
                maior = self._proxima_resolucao(a.resolucao, descendo=False)
                if maior is not None:
                    a.resolucao = maior
                    return [proto.cmd_config_video(largura=maior[0], altura=maior[1])]
        if a.bitrate < t.bitrate_kbps:
            novo = min(t.bitrate_kbps, max(a.bitrate + _PASSO_BITRATE_KBPS, _arredondar(a.bitrate * c.fator_restaurar)))
            a.bitrate = novo
            return [proto.cmd_config_bitrate(novo)]
        return []

    # ------------------------------------------------------------------ escadas
    def _escada_resolucoes(self) -> list[tuple[int, int]]:
        t = self._alvo
        assert t is not None
        area_alvo = t.resolucao[0] * t.resolucao[1]
        proporcao = t.resolucao[0] / t.resolucao[1]
        candidatas = {
            r for r in t.resolucoes if r[0] * r[1] <= area_alvo and abs(r[0] / r[1] - proporcao) < 0.02
        } | {t.resolucao}
        return sorted(candidatas, key=lambda r: r[0] * r[1], reverse=True)

    def _proxima_resolucao(self, atual: tuple[int, int], descendo: bool) -> tuple[int, int] | None:
        escada = self._escada_resolucoes()
        if atual not in escada:
            return None
        i = escada.index(atual) + (1 if descendo else -1)
        return escada[i] if 0 <= i < len(escada) else None

    def _proximo_fps(self, atual: int, descendo: bool) -> int | None:
        t = self._alvo
        assert t is not None
        escada = sorted({f for f in t.fps_disponiveis if f <= t.fps} | {t.fps}, reverse=True)
        if atual not in escada:
            return None
        i = escada.index(atual) + (1 if descendo else -1)
        return escada[i] if 0 <= i < len(escada) else None


def _arredondar(kbps: float) -> int:
    return max(_PASSO_BITRATE_KBPS, int(round(kbps / _PASSO_BITRATE_KBPS)) * _PASSO_BITRATE_KBPS)
