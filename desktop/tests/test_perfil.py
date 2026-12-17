"""Perfis salvos entre sessões: serialização, caminho, JSON corrompido e reaplicação."""

from __future__ import annotations

from pathlib import Path

from celcam import perfil
from celcam.perfil import RepositorioPerfis


def _estado(**extra) -> dict:
    e = {
        "dispositivo": {"modelo": "SM-S921B"},
        "camera_ativa": "0",
        "cameras": [{"id": "0"}, {"id": "1"}],
        "video": {"largura": 1920, "altura": 1080, "fps": 30},
        "exposicao": {"ev": 0, "min_ev": -4, "max_ev": 4, "passo": 0.5},
        "zoom": {"atual": 1.0, "min": 1.0, "max": 8.0},
        "flash": {"ligado": False, "nivel": 1, "maximo": 5},
        "ring_light": {"ligado": False, "brilho": 80, "espessura": 40, "temperatura": "neutra"},
        "espelho": {"horizontal": False, "vertical": False},
        "grid": "desligado",
        "orientacao": {"modo": "automatico", "enquadramento": "fit"},
    }
    e.update(extra)
    return e


def test_caminho_por_plataforma(tmp_path):
    home = tmp_path / "home"
    assert perfil.diretorio_dados("win32", {"APPDATA": "C:/Roam"}, home) == Path("C:/Roam") / "CelCamPro"
    assert perfil.diretorio_dados("win32", {}, home) == home / "AppData" / "Roaming" / "CelCamPro"
    assert perfil.diretorio_dados("linux", {}, home) == home / ".config" / "celcampro"
    assert perfil.diretorio_dados("linux", {"XDG_CONFIG_HOME": "/x"}, home) == Path("/x") / "celcampro"


def test_serializacao_ida_e_volta(tmp_path):
    repo = RepositorioPerfis(tmp_path / "dados")
    est = _estado(grid="tercos")
    assert repo.salvar_estado(est)
    assert (tmp_path / "dados" / "perfil.json").is_file()
    carregado = RepositorioPerfis(tmp_path / "dados").carregar("SM-S921B")
    assert carregado["grid"] == "tercos" and carregado["fps"] == 30 and carregado["camera_id"] == "0"


def test_perfis_por_aparelho_e_chave_padrao(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    repo.salvar_estado(_estado(grid="tercos"))
    outro = _estado(dispositivo={"modelo": "Pixel"}, grid="mira_tercos")
    repo.salvar_estado(outro)
    assert repo.carregar("SM-S921B")["grid"] == "tercos"
    assert repo.carregar("Pixel")["grid"] == "mira_tercos"
    assert perfil.chave_dispositivo({"dispositivo": {"bateria_pct": 5}}) == "padrao"


def test_arquivo_ausente_ou_corrompido_nao_quebra(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    assert repo.carregar("x") == {}
    assert repo.comandos_reaplicacao(_estado()) == []
    for lixo in ("{nao e json", "[]", '{"perfis": 3}', '{"perfis": {"SM-S921B": 7}}'):
        (tmp_path / "perfil.json").write_text(lixo, encoding="utf-8")
        assert repo.carregar("SM-S921B") == {}
        assert repo.salvar_estado(_estado())  # sobrescreve sem crash
        assert repo.carregar("SM-S921B")["fps"] == 30


def test_reaplicacao_gera_comandos_corretos(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    salvo = _estado(
        camera_ativa="1",
        video={"largura": 1280, "altura": 720, "fps": 60},
        exposicao={"ev": 2, "min_ev": -4, "max_ev": 4, "passo": 0.5},
        zoom={"atual": 2.5, "min": 1.0, "max": 8.0},
        flash={"ligado": True, "nivel": 3, "maximo": 5},
        espelho={"horizontal": True, "vertical": False},
        grid="mira_tercos",
        orientacao={"modo": "automatico", "enquadramento": "fill"},
    )
    repo.salvar_estado(salvo)
    cmds = repo.comandos_reaplicacao(_estado())
    assert {"tipo": "trocar_camera", "camera_id": "1"} in cmds
    assert {"tipo": "config_video", "largura": 1280, "altura": 720} in cmds
    assert {"tipo": "config_video", "fps": 60} in cmds
    assert {"tipo": "config_exposicao", "ev": 2} in cmds
    assert {"tipo": "config_zoom", "zoom": 2.5} in cmds
    assert {"tipo": "config_flash", "nivel": 3} in cmds
    assert {"tipo": "config_flash", "ligado": True} in cmds
    assert {"tipo": "alternar_espelho", "eixo": "horizontal"} in cmds
    assert {"tipo": "alternar_grid", "modo": "mira_tercos"} in cmds
    assert {"tipo": "config_orientacao", "enquadramento": "fill"} in cmds
    assert not any(c["tipo"] == "alternar_espelho" and c["eixo"] == "vertical" for c in cmds)


def test_reaplicacao_sem_diferenca_ou_camera_inexistente(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    repo.salvar_estado(_estado())
    assert repo.comandos_reaplicacao(_estado()) == []
    repo.salvar("SM-S921B", {"camera_id": "9"})
    assert repo.comandos_reaplicacao(_estado()) == []


def test_restaurar_padrao_remove_perfil_e_envia_padroes(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    atual = _estado(
        exposicao={"ev": 3, "min_ev": -4, "max_ev": 4, "passo": 0.5},
        zoom={"atual": 4.0, "min": 1.0, "max": 8.0},
        espelho={"horizontal": True, "vertical": False},
        grid="tercos",
        orientacao={"modo": "automatico", "enquadramento": "fill"},
    )
    repo.salvar_estado(atual)
    cmds = repo.comandos_restaurar_padrao(atual)
    assert repo.carregar("SM-S921B") == {}
    assert {"tipo": "config_exposicao", "ev": 0} in cmds
    assert {"tipo": "config_zoom", "zoom": 1.0} in cmds
    assert {"tipo": "alternar_espelho", "eixo": "horizontal"} in cmds
    assert {"tipo": "alternar_grid", "modo": "desligado"} in cmds
    assert {"tipo": "config_orientacao", "enquadramento": "fit"} in cmds
