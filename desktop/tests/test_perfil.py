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


def test_arquivo_antigo_sem_cenas_carrega_igual(tmp_path):
    antigo = '{"versao": 1, "perfis": {"SM-S921B": {"fps": 60, "grid": "tercos"}}}'
    (tmp_path / "perfil.json").write_text(antigo, encoding="utf-8")
    repo = RepositorioPerfis(tmp_path)
    assert repo.listar_cenas() == []
    assert repo.salvar_cena("Estúdio", _estado())
    assert repo.carregar("SM-S921B") == {"fps": 60, "grid": "tercos"}


def test_autosave_e_restaurar_padrao_preservam_cenas(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    assert repo.salvar_cena("  Aula  ", _estado(grid="tercos"))
    repo.salvar_estado(_estado())
    repo.salvar_estado(_estado(grid="mira_tercos"))
    repo.definir_abr(_estado(), True)
    repo.comandos_restaurar_padrao(_estado())
    assert RepositorioPerfis(tmp_path).listar_cenas() == ["Aula"]
    assert {"tipo": "alternar_grid", "modo": "tercos"} in repo.comandos_aplicar_cena("Aula", _estado())


def test_salvar_e_aplicar_cena_nao_alteram_o_perfil_automatico(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    repo.salvar_estado(_estado())
    antes = repo.carregar("SM-S921B")
    repo.salvar_cena("Zoom", _estado(zoom={"atual": 2.0, "min": 1.0, "max": 8.0}))
    assert repo.comandos_aplicar_cena("Zoom", _estado()) == [{"tipo": "config_zoom", "zoom": 2.0}]
    assert repo.comandos_aplicar_cena("inexistente", _estado()) == []
    assert repo.carregar("SM-S921B") == antes
    assert repo.comandos_reaplicacao(_estado()) == []


def test_cena_sobrescreve_e_exclui(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    repo.salvar_cena("A", _estado(grid="tercos"))
    repo.salvar_cena("A", _estado(grid="mira_tercos"))
    assert repo.listar_cenas() == ["A"]
    assert repo.comandos_aplicar_cena("A", _estado()) == [{"tipo": "alternar_grid", "modo": "mira_tercos"}]
    assert repo.excluir_cena("A")
    assert repo.listar_cenas() == []
    assert not repo.excluir_cena("A")


def test_cena_com_nome_invalido_ou_sem_estado_e_rejeitada(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    for nome in ("", "   "):
        assert not repo.salvar_cena(nome, _estado())
    assert not repo.salvar_cena("Vazia", {})
    assert repo.listar_cenas() == []


def test_cenas_em_arquivo_corrompido_nao_quebram(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    for lixo in ("{nao e json", "[]", '{"cenas": 3}', '{"cenas": {"x": 7}}'):
        (tmp_path / "perfil.json").write_text(lixo, encoding="utf-8")
        assert repo.listar_cenas() == []
        assert repo.comandos_aplicar_cena("x", _estado()) == []
        assert repo.salvar_cena("Nova", _estado())
        assert repo.listar_cenas() == ["Nova"]


def _proc(**extra) -> dict:
    bloco = {
        "estabilizacao": "desligada",
        "estabilizacao_modos": ["desligada", "ois", "eis"],
        "reducao_ruido": "rapida",
        "reducao_ruido_modos": ["desligada", "rapida", "alta"],
        "hdr": False,
        "hdr_suportado": True,
    }
    bloco.update(extra)
    return bloco


def _cmds_proc(cmds: list) -> list:
    return [c for c in cmds if c["tipo"] == "config_processamento"]


def test_processamento_persiste_e_reaplica(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    repo.salvar_estado(_estado(processamento=_proc(estabilizacao="ois", reducao_ruido="alta", hdr=True)))
    assert _cmds_proc(repo.comandos_reaplicacao(_estado(processamento=_proc()))) == [
        {"tipo": "config_processamento", "estabilizacao": "ois"},
        {"tipo": "config_processamento", "reducao_ruido": "alta"},
        {"tipo": "config_processamento", "hdr": True},
    ]
    limitado = _proc(
        estabilizacao_modos=["desligada", "eis"], reducao_ruido_modos=["desligada", "rapida"], hdr_suportado=False
    )
    assert _cmds_proc(repo.comandos_reaplicacao(_estado(processamento=limitado))) == []
    assert _cmds_proc(repo.comandos_reaplicacao(_estado())) == []  # servidor sem o bloco


def test_processamento_reenviado_ao_trocar_camera(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    ligado = _proc(estabilizacao="ois", hdr=True)
    repo.salvar_estado(_estado(camera_ativa="1", processamento=ligado))
    assert _cmds_proc(repo.comandos_reaplicacao(_estado(processamento=ligado))) == [
        {"tipo": "config_processamento", "estabilizacao": "ois"},
        {"tipo": "config_processamento", "hdr": True},
    ]


def test_restaurar_padrao_desliga_estabilizacao_e_hdr(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    cmds = repo.comandos_restaurar_padrao(_estado(processamento=_proc(estabilizacao="eis", hdr=True)))
    assert _cmds_proc(cmds) == [
        {"tipo": "config_processamento", "estabilizacao": "desligada"},
        {"tipo": "config_processamento", "hdr": False},
    ]


def test_preferencias_gpu_e_focus_peaking(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    assert repo.decodificacao_gpu() is True and repo.focus_peaking(_estado()) is False
    assert repo.definir_decodificacao_gpu(False) and repo.definir_focus_peaking(_estado(), True)
    repo.salvar_estado(_estado())
    outro = RepositorioPerfis(tmp_path)
    assert outro.decodificacao_gpu() is False and outro.focus_peaking(_estado()) is True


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


def test_efeitos_ia_persiste_por_aparelho_e_sobrevive_ao_autosave(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    outro = _estado(dispositivo={"modelo": "Pixel"})
    assert repo.efeitos_ia(_estado())["fundo_modo"] == "desligado"
    assert repo.definir_efeitos_ia(_estado(), {"fundo_modo": "desfoque", "auto_framing": True})
    repo.salvar_estado(_estado(grid="tercos"))
    salvo = RepositorioPerfis(tmp_path).efeitos_ia(_estado())
    assert salvo["fundo_modo"] == "desfoque" and salvo["auto_framing"] is True
    assert repo.efeitos_ia(outro)["fundo_modo"] == "desligado"


def test_efeitos_ia_sanitiza_valores_invalidos(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    repo.salvar("SM-S921B", {"efeitos_ia": "lixo"})
    padrao = repo.efeitos_ia(_estado())
    assert padrao["fundo_modo"] == "desligado" and padrao["auto_framing"] is False
    invalidos = {
        "fundo_modo": "xyz",
        "desfoque_intensidade": 500,
        "fundo_imagem": 3,
        "fundo_cor": "ABCDEF",
        "chroma_cor": "verde",
        "chroma_tolerancia": float("nan"),
        "chroma_suavizacao": True,
        "auto_framing": "sim",
        "auto_framing_zoom_max": 9,
        "auto_framing_suavidade": None,
    }
    repo.salvar("SM-S921B", {"efeitos_ia": invalidos})
    esperado = {**padrao, "desfoque_intensidade": 100, "fundo_cor": "#abcdef", "auto_framing_zoom_max": 2.5}
    assert repo.efeitos_ia(_estado()) == esperado


def test_restaurar_padrao_limpa_efeitos_ia(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    repo.definir_efeitos_ia(_estado(), {"fundo_modo": "chroma"})
    repo.comandos_restaurar_padrao(_estado())
    assert repo.efeitos_ia(_estado())["fundo_modo"] == "desligado"


def test_cor_e_overlays_persistem_sanitizam_e_limpam(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    assert repo.cor_video(_estado())["brilho"] == 0 and repo.overlays(_estado())["logo_ativo"] is False
    assert repo.definir_cor_video(_estado(), {"brilho": 500, "lut_caminho": 3})
    assert repo.definir_overlays(_estado(), {"moldura_modo": "solida", "moldura_espessura": 999, "logo_posicao": "x"})
    repo.salvar_estado(_estado(grid="tercos"))  # o autosave preserva as preferências do PC
    outro = RepositorioPerfis(tmp_path)
    cor, ov = outro.cor_video(_estado()), outro.overlays(_estado())
    assert cor["brilho"] == 100 and cor["lut_caminho"] == ""
    assert (ov["moldura_modo"], ov["moldura_espessura"], ov["logo_posicao"]) == ("solida", 40, "superior_direito")
    assert outro.cor_video(_estado(dispositivo={"modelo": "Pixel"}))["brilho"] == 0
    repo.comandos_restaurar_padrao(_estado())
    assert repo.cor_video(_estado())["brilho"] == 0
    assert repo.overlays(_estado())["moldura_modo"] == "desligada"


def _video_com_codec(codec: str, suportados=("h264", "hevc")) -> dict:
    return {"largura": 1920, "altura": 1080, "fps": 30, "codec": codec, "codecs_suportados": list(suportados)}


def test_codec_persistido_e_reaplicado_antes_da_resolucao(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    video = {**_video_com_codec("hevc"), "largura": 3840, "altura": 2160, "fps": 60}
    repo.salvar_estado(_estado(video=video))
    assert repo.carregar("SM-S921B")["codec"] == "hevc"

    cmds = repo.comandos_reaplicacao(_estado(video=_video_com_codec("h264")))
    assert cmds[0] == {"tipo": "config_video", "codec": "hevc"}
    assert cmds[1] == {"tipo": "config_video", "largura": 3840, "altura": 2160}


def test_codec_nao_e_reaplicado_sem_suporte_no_aparelho(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    repo.salvar_estado(_estado(video=_video_com_codec("hevc")))
    assert repo.comandos_reaplicacao(_estado(video=_video_com_codec("h264", ("h264",)))) == []
    assert repo.comandos_reaplicacao(_estado()) == []  # servidor antigo, sem codec


def test_restaurar_padrao_volta_para_h264(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    assert perfil.PREFERENCIAS_PADRAO["codec"] == "h264"
    cmds = repo.comandos_restaurar_padrao(_estado(video=_video_com_codec("hevc")))
    assert {"tipo": "config_video", "codec": "h264"} in cmds
    assert not any("codec" in c for c in repo.comandos_restaurar_padrao(_estado()))


def test_idioma_padrao_auto_persiste_e_sanitiza(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    assert repo.idioma() == "auto"
    assert repo.definir_idioma("en")
    assert RepositorioPerfis(tmp_path).idioma() == "en"
    assert repo.definir_idioma("fr")  # inválido vira "auto"
    assert RepositorioPerfis(tmp_path).idioma() == "auto"
