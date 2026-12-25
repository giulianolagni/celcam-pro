"""Infraestrutura de i18n: detecção de idioma, ``t()`` e fallback para PT-BR."""

from __future__ import annotations

import pytest

import ast
import re
from pathlib import Path

from celcam import i18n
from celcam.idiomas import en, es

RAIZ_CELCAM = Path(__file__).resolve().parents[1] / "celcam"
_PLACEHOLDER = re.compile(r"\{(\w+)")


@pytest.fixture(autouse=True)
def _restaurar_idioma():
    anterior = i18n.idioma_atual()
    try:
        yield
    finally:
        i18n.definir_idioma(anterior)


@pytest.mark.parametrize(
    "codigo, esperado",
    [
        ("pt_BR", "pt_BR"),
        ("pt-PT", "pt_BR"),
        ("en_US", "en"),
        ("en-GB.UTF-8", "en"),
        ("es_AR", "es"),
        ("C", "pt_BR"),
        ("POSIX", "pt_BR"),
        ("fr_FR", "pt_BR"),
        ("", "pt_BR"),
    ],
)
def test_detectar_idioma_sistema_por_codigo(codigo, esperado):
    assert i18n.detectar_idioma_sistema(codigo) == esperado


def test_detectar_idioma_sistema_sem_codigo_usa_locale(monkeypatch):
    monkeypatch.setattr(i18n.locale, "getlocale", lambda: ("es_ES", "UTF-8"))
    assert i18n.detectar_idioma_sistema() == "es"
    monkeypatch.setattr(i18n.locale, "getlocale", lambda: (None, None))
    monkeypatch.setenv("LC_ALL", "")
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    assert i18n.detectar_idioma_sistema() == "en"
    monkeypatch.setenv("LANG", "C.UTF-8")
    assert i18n.detectar_idioma_sistema() == "pt_BR"


def test_estado_inicial_e_definir_idioma():
    assert i18n.IDIOMAS == ("auto", "pt_BR", "en", "es")
    assert i18n.IDIOMAS_SUPORTADOS == ("pt_BR", "en", "es")
    assert i18n.definir_idioma("en") == "en"
    assert i18n.idioma_atual() == "en"
    assert i18n.definir_idioma("xx") == "pt_BR"  # inválido cai para PT-BR
    assert i18n.aplicar_idioma_inicial("es") == "es"
    assert i18n.idioma_atual() == "es"


def test_auto_resolve_pelo_sistema(monkeypatch):
    monkeypatch.setattr(i18n, "detectar_idioma_sistema", lambda codigo=None: "en")
    assert i18n.aplicar_idioma_inicial("auto") == "en"


def test_t_traduz_e_faz_fallback_para_pt():
    i18n.definir_idioma("pt_BR")
    assert i18n.t("Idioma") == "Idioma"
    i18n.definir_idioma("en")
    assert i18n.t("Idioma") == en.TRADUCOES["Idioma"] == "Language"
    assert i18n.t("Chave que não existe") == "Chave que não existe"


def test_t_formata_placeholders(monkeypatch):
    monkeypatch.setitem(en.TRADUCOES, "Oi {nome}, {n} itens", "Hi {nome}, {n} items")
    i18n.definir_idioma("en")
    assert i18n.t("Oi {nome}, {n} itens", nome="Ana", n=3) == "Hi Ana, 3 items"
    # sem kwargs o texto não é formatado (chaves literais preservadas)
    assert i18n.t("Use {chaves}") == "Use {chaves}"


def test_todos_os_catalogos_tem_textos_nao_vazios():
    for chave, valor in en.TRADUCOES.items():
        assert chave and valor.strip(), chave


def test_t_traduz_textos_com_placeholders_em_ingles():
    i18n.definir_idioma("en")
    try:
        assert i18n.t("FPS {valor}", valor="30.0") == "FPS 30.0"
        assert i18n.t("Gravando em {nome}", nome="a.mp4") == "Recording to a.mp4"
        assert i18n.t("Baixando a versão {versao}… {progresso:3d}%", versao="1.9", progresso=7) == (
            "Downloading version 1.9…   7%"
        )
    finally:
        i18n.definir_idioma("pt_BR")


def _placeholders(texto: str) -> set[str]:
    return set(_PLACEHOLDER.findall(texto))


def test_catalogo_es_tem_as_mesmas_chaves_que_en():
    assert set(en.TRADUCOES) == set(es.TRADUCOES)


def test_catalogo_es_sem_valores_vazios():
    for chave, valor in es.TRADUCOES.items():
        assert chave and valor.strip(), chave


def test_catalogos_preservam_placeholders_da_chave_pt():
    for chave in en.TRADUCOES:
        esperado = _placeholders(chave)
        assert _placeholders(en.TRADUCOES[chave]) == esperado, chave
        assert _placeholders(es.TRADUCOES[chave]) == esperado, chave


def _literais_de_t() -> set[str]:
    literais: set[str] = set()
    for arquivo in RAIZ_CELCAM.rglob("*.py"):
        arvore = ast.parse(arquivo.read_text(encoding="utf-8"), filename=str(arquivo))
        for no in ast.walk(arvore):
            if (
                isinstance(no, ast.Call)
                and isinstance(no.func, ast.Name)
                and no.func.id == "t"
                and no.args
                and isinstance(no.args[0], ast.Constant)
                and isinstance(no.args[0].value, str)
            ):
                literais.add(no.args[0].value)
    return literais


def test_todo_literal_de_t_existe_em_en_e_es():
    literais = _literais_de_t()
    assert literais, "nenhum t(...) encontrado em celcam/"
    assert not sorted(literais - set(en.TRADUCOES))
    assert not sorted(literais - set(es.TRADUCOES))
