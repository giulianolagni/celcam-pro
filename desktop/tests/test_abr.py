"""ControladorABR: histerese, cooldown, ordem de degradação/restauração e integração com o perfil."""

from __future__ import annotations

from celcam.perfil import RepositorioPerfis
from celcam.rede.abr import AlvoABR, ConfigABR, ControladorABR, alvo_de_estado

R1080, R720, R480 = (1920, 1080), (1280, 720), (854, 480)
ALVO = AlvoABR(8000, R1080, 60, (R1080, R720, R480), (24, 30, 60))
RUIM = (300.0, 20.0)  # latência alta, FPS baixo
BOM = (30.0, 60.0)


def _ctrl(**cfg) -> ControladorABR:
    c = ControladorABR(ConfigABR(**cfg))
    c.definir_alvo(ALVO)
    return c


def _rodar(c: ControladorABR, amostra, n: int, t0: float, passo: float = 1.0):
    cmds: list[dict] = []
    for i in range(n):
        cmds += c.atualizar(t0 + i * passo, *amostra)
    return cmds


def test_sem_alvo_nao_faz_nada():
    assert ControladorABR().atualizar(0.0, 500.0, 5.0) == []


def test_histerese_exige_amostras_consecutivas_ruins():
    c = _ctrl()
    assert _rodar(c, RUIM, 2, 0) == []  # 2 < 3
    assert c.atualizar(2.0, *BOM) == []  # amostra boa zera a sequência
    assert _rodar(c, RUIM, 2, 10) == []
    cmds = c.atualizar(12.0, *RUIM)
    assert cmds == [{"tipo": "config_bitrate", "bitrate_kbps": 5600}]
    assert c.degradado


def test_cooldown_entre_degradacoes():
    c = _ctrl(cooldown_degradar_s=5.0)
    assert len(_rodar(c, RUIM, 3, 0)) == 1  # degrada em t=2
    assert _rodar(c, RUIM, 3, 3) == []  # t=3..5: ainda em cooldown (5 s desde t=2)
    assert len(c.atualizar(7.0, *RUIM)) == 1


def test_degrada_bitrate_ate_o_piso_depois_resolucao_depois_fps():
    c = _ctrl(cooldown_degradar_s=0.0, amostras_para_degradar=1)
    tipos = []
    for i in range(40):
        for cmd in c.atualizar(float(i), *RUIM):
            tipos.append(cmd)
    bitrates = [m["bitrate_kbps"] for m in tipos if m["tipo"] == "config_bitrate"]
    assert bitrates == sorted(bitrates, reverse=True) and bitrates[-1] == 1000
    videos = [m for m in tipos if m["tipo"] == "config_video"]
    # bitrate sempre antes de qualquer config_video; resolução (1080->720->480) antes do FPS (60->30->24)
    primeiro_video = tipos.index(videos[0])
    assert all(m["tipo"] == "config_bitrate" for m in tipos[:primeiro_video])
    assert [(m.get("largura"), m.get("altura")) for m in videos[:2]] == [(1280, 720), (854, 480)]
    assert [m.get("fps") for m in videos[2:]] == [30, 24]
    assert c.atualizar(100.0, *RUIM) == []  # nada mais a degradar


def test_restauracao_gradual_e_nunca_passa_do_alvo():
    c = _ctrl(cooldown_degradar_s=0.0, cooldown_restaurar_s=0.0, amostras_para_degradar=1, amostras_para_restaurar=2)
    _rodar(c, RUIM, 40, 0)
    assert c.degradado
    cmds = _rodar(c, BOM, 400, 100)
    bitrates = [m["bitrate_kbps"] for m in cmds if m["tipo"] == "config_bitrate"]
    assert bitrates == sorted(bitrates) and max(bitrates) == ALVO.bitrate_kbps
    assert len(set(bitrates)) > 3  # subiu aos poucos, não de uma vez
    assert not c.degradado
    # resolução e FPS só voltam com bitrate já recuperado (>= 60% do alvo) e na ordem inversa da queda
    ordem = [m for m in cmds if m["tipo"] == "config_video"]
    assert [m.get("fps") for m in ordem[:2]] == [30, 60]
    assert [(m.get("largura"), m.get("altura")) for m in ordem[2:]] == [(1280, 720), (1920, 1080)]
    primeiro = cmds.index(ordem[0])
    ultimo_antes = [m for m in cmds[:primeiro] if m["tipo"] == "config_bitrate"][-1]
    assert ultimo_antes["bitrate_kbps"] >= 0.6 * ALVO.bitrate_kbps


def test_restaurar_e_mais_lento_que_degradar():
    c = _ctrl()
    assert c.config.amostras_para_restaurar > c.config.amostras_para_degradar
    assert c.config.cooldown_restaurar_s > c.config.cooldown_degradar_s


def test_amostra_neutra_quebra_a_sequencia():
    c = _ctrl()
    assert c.classificar(120.0, 60.0, 60) == "neutro"  # entre os limiares
    assert _rodar(c, RUIM, 2, 0) == []
    c.atualizar(2.0, 120.0, 60.0)
    assert c.atualizar(3.0, *RUIM) == []


def test_fps_zero_ou_sem_medicao_nao_e_ruim():
    c = _ctrl()
    assert c.classificar(None, 0.0, 60) != "ruim"
    assert c.classificar(None, None, 60) == "neutro"


def test_definir_alvo_ignorado_enquanto_degradado_e_reiniciar_limpa():
    c = _ctrl(amostras_para_degradar=1, cooldown_degradar_s=0.0)
    c.atualizar(0.0, *RUIM)
    assert c.degradado and c.descricao()
    c.definir_alvo(AlvoABR(2000, R720, 30))
    assert c.alvo == ALVO
    c.reiniciar()
    assert not c.degradado and c.descricao() == "" and c.atualizar(1.0, *RUIM) == []


def test_comandos_para_alvo_devolve_a_qualidade_escolhida():
    c = _ctrl(amostras_para_degradar=1, cooldown_degradar_s=0.0)
    _rodar(c, RUIM, 30, 0)
    cmds = c.comandos_para_alvo()
    assert {"tipo": "config_bitrate", "bitrate_kbps": 8000} in cmds
    video = next(m for m in cmds if m["tipo"] == "config_video")
    assert (video["largura"], video["altura"], video["fps"]) == (1920, 1080, 60)


def test_alvo_de_estado():
    estado = {
        "camera_ativa": "0",
        "cameras": [
            {"id": "0", "resolucoes": [{"largura": 1920, "altura": 1080}, {"largura": 1280, "altura": 720}], "fps": [30, 60]}
        ],
        "video": {"largura": 1920, "altura": 1080, "fps": 60, "bitrate_kbps": 5000},
    }
    alvo = alvo_de_estado(estado)
    assert alvo == AlvoABR(5000, R1080, 60, (R1080, R720), (30, 60))
    assert alvo_de_estado({}) is None


def test_toggle_abr_persiste_no_perfil_e_sobrevive_ao_salvar_estado(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    estado = {"dispositivo": {"modelo": "SM-S921B"}, "camera_ativa": "0", "video": {"largura": 1280, "altura": 720, "fps": 30}}
    assert repo.abr_ativo(estado) is False
    assert repo.definir_abr(estado, True)
    assert repo.salvar_estado(estado)
    assert repo.abr_ativo(estado) is True
    assert repo.carregar("SM-S921B")["largura"] == 1280
    assert repo.comandos_reaplicacao(estado) == []  # abr_ativo não gera comando de protocolo


def test_ui_toggle_abr_salva_no_perfil_e_indicador_so_quando_degradado(tmp_path):
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from celcam.ui.janela_principal import JanelaPrincipal

    app = QApplication.instance() or QApplication([])
    repo = RepositorioPerfis(tmp_path)
    janela = JanelaPrincipal(usar_webcam=False, iniciar_servicos=False, perfis=repo)
    try:
        estado = {
            "dispositivo": {"modelo": "SM-X"},
            "camera_ativa": "0",
            "cameras": [{"id": "0", "resolucoes": [{"largura": 1920, "altura": 1080}], "fps": [30]}],
            "video": {"largura": 1920, "altura": 1080, "fps": 30, "bitrate_kbps": 5000},
        }
        janela._estado = estado
        janela.abr.definir_alvo(alvo_de_estado(estado))
        janela.painel_controles.btn_abr.setChecked(True)
        assert repo.abr_ativo(estado) is True
        assert janela.lbl_abr.isHidden()
        janela.abr.config.amostras_para_degradar = 1
        janela.abr.atualizar(0.0, 400.0, 5.0)
        janela._atualizar_indicador_abr()
        assert not janela.lbl_abr.isHidden() and "ABR" in janela.lbl_abr.text()
        janela.painel_controles.btn_abr.setChecked(False)
        assert repo.abr_ativo(estado) is False and janela.lbl_abr.isHidden() and not janela.abr.degradado
        app.processEvents()
    finally:
        janela.close()
