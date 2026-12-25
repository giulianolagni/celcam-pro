"""Internacionalização do Desktop: idioma ativo e tradução de textos (``t``).

Módulo puro (sem Qt). O texto-fonte é sempre o português do Brasil; ``t("texto")``
busca a tradução no catálogo do idioma ativo e cai para o próprio texto quando não
existe tradução. O idioma inicial é ``pt_BR`` para manter os testes determinísticos;
o aplicativo chama ``aplicar_idioma_inicial`` antes de criar a interface.
"""

from __future__ import annotations

import locale
import os

from .idiomas import en, es

IDIOMAS = ("auto", "pt_BR", "en", "es")
IDIOMAS_SUPORTADOS = ("pt_BR", "en", "es")

_CATALOGOS: dict[str, dict[str, str]] = {"en": en.TRADUCOES, "es": es.TRADUCOES}
_PREFIXOS = {"pt": "pt_BR", "en": "en", "es": "es"}

_idioma = "pt_BR"


def _normalizar(codigo: str) -> str:
    """``pt-PT`` / ``en_US.UTF-8`` → ``pt`` / ``en``; ``C`` e ``POSIX`` ficam como estão."""
    return codigo.strip().replace("-", "_").split(".")[0].split("_")[0].lower()


def detectar_idioma_sistema(codigo: str | None = None) -> str:
    """Idioma suportado mais próximo do ``codigo`` (ou do locale do sistema). Desconhecido → ``pt_BR``."""
    if codigo is None:
        try:
            codigo = locale.getlocale()[0]
        except (ValueError, TypeError):
            codigo = None
        if not codigo:
            codigo = os.environ.get("LC_ALL") or os.environ.get("LANG") or ""
    if not codigo:
        return "pt_BR"
    return _PREFIXOS.get(_normalizar(codigo), "pt_BR")


def definir_idioma(codigo: str) -> str:
    """Define o idioma ativo (``auto`` detecta o sistema; valor inválido vira ``pt_BR``) e o retorna."""
    global _idioma
    if codigo == "auto":
        _idioma = detectar_idioma_sistema()
    elif codigo in IDIOMAS_SUPORTADOS:
        _idioma = codigo
    else:
        _idioma = "pt_BR"
    return _idioma


def idioma_atual() -> str:
    return _idioma


def aplicar_idioma_inicial(preferencia: str = "auto") -> str:
    """Aplica a preferência salva (``auto``, ``pt_BR``, ``en`` ou ``es``) na inicialização."""
    return definir_idioma(preferencia)


def t(texto_pt: str, **kwargs: object) -> str:
    """Traduz ``texto_pt`` para o idioma ativo e formata os ``{placeholders}`` se houver ``kwargs``."""
    texto = _CATALOGOS.get(_idioma, {}).get(texto_pt, texto_pt)
    return texto.format(**kwargs) if kwargs else texto
