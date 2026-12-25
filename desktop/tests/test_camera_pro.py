"""Processamento de imagem (EIS/OIS, NR, HDR) e foco manual: codec e simulador."""

import json
import time
from pathlib import Path

import jsonschema
import pytest
from PySide6.QtWidgets import QApplication

import simulador_celular as sim
from celcam.perfil import RepositorioPerfis
from celcam.rede import protocolo as p
from celcam.ui.janela_principal import JanelaPrincipal

ESQUEMA = json.loads(
    (Path(__file__).resolve().parents[2] / "protocolo" / "comandos.schema.json").read_text(encoding="utf-8")
)


def _validar(msg):
    jsonschema.validate(msg, ESQUEMA)


def _erros(extras):
    for e in extras:
        _validar(e)
    return [e["codigo"] for e in extras if e["tipo"] == "erro"]


def _simulador(camera="tras_principal"):
    s = sim.EstadoCelular()
    s.aplicar(p.cmd_trocar_camera(camera))
    return s


# ---------------------------------------------------------------- codec

@pytest.mark.parametrize(
    ("dioptrias", "texto"),
    [(0.0, "∞"), (0.01, "∞"), (0.5, "2.0 m"), (1.0, "1.0 m"), (4.0, "25 cm"), (10.0, "10 cm")],
)
def test_formatar_distancia_foco(dioptrias, texto):
    assert p.formatar_distancia_foco(dioptrias) == texto


def test_construtores_parciais_e_validados():
    assert p.cmd_config_processamento() == {"tipo": "config_processamento"}
    assert p.cmd_config_processamento(hdr=False) == {"tipo": "config_processamento", "hdr": False}
    assert p.cmd_config_foco_manual(2) == {"tipo": "config_foco_manual", "distancia_dioptrias": 2.0}
    for chamada in (
        lambda: p.cmd_config_processamento(estabilizacao="gimbal"),
        lambda: p.cmd_config_processamento(reducao_ruido="maxima"),
        lambda: p.cmd_config_foco_manual(float("nan")),
    ):
        with pytest.raises(ValueError):
            chamada()


def test_leitores_toleram_servidor_antigo_e_blocos_malformados():
    for estado in (None, {}, {"processamento": None}, {"processamento": "x"}):
        assert p.ler_processamento(estado) == p.ProcessamentoImagem()
    for estado in (None, {}, {"foco": "x"}):
        assert p.ler_foco(estado) == p.FocoEstado()
    assert p.ler_foco({"foco": {"modo": "ponto"}}) == p.FocoEstado(modo="ponto")
    assert p.ler_foco({"foco": {"modo": "manual", "max_dioptrias": 0.0, "suportado_manual": True}}) == p.FocoEstado()
    lido = p.ler_foco({"foco": {"modo": "manual", "distancia_dioptrias": 99, "max_dioptrias": 10,
                                "suportado_manual": True}})
    assert lido == p.FocoEstado("manual", 10.0, 10.0, True)
    proc = p.ler_processamento({"processamento": {
        "estabilizacao": "gimbal", "estabilizacao_modos": ["desligada", "gimbal", "eis"],
        "reducao_ruido": "alta", "hdr": True, "hdr_suportado": False}})
    assert proc.estabilizacao == "desligada" and proc.estabilizacao_modos == ("desligada", "eis")
    assert proc.reducao_ruido == "desligada" and not proc.hdr


# ---------------------------------------------------------------- simulador

@pytest.mark.parametrize("camera", [c["id"] for c in sim.catalogo_s24()])
def test_snapshot_de_cada_camera_valida_no_schema(camera):
    s = _simulador(camera)
    snap = s.snapshot(1)
    _validar(snap)
    limitada = camera == "frontal_aberta"
    proc = p.ler_processamento(snap)
    foco = p.ler_foco(snap)
    assert proc.estabilizacao_modos == (("desligada", "eis") if limitada else p.MODOS_ESTABILIZACAO)
    assert proc.reducao_ruido_modos == (("desligada", "rapida") if limitada else p.MODOS_REDUCAO_RUIDO)
    assert (proc.estabilizacao, proc.reducao_ruido, proc.hdr) == ("desligada", "rapida", False)
    assert proc.hdr_suportado is not limitada
    assert (foco.suportado_manual, foco.max_dioptrias) == ((False, 0.0) if limitada else (True, 10.0))


def test_processamento_e_foco_manual_aplicados():
    s = _simulador()
    assert _erros(s.aplicar(p.cmd_config_processamento("eis", "alta", True))[0]) == []
    assert _erros(s.aplicar(p.cmd_config_foco_manual(4.0))[0]) == []
    snap = s.snapshot(1)
    _validar(snap)
    proc = p.ler_processamento(snap)
    assert (proc.estabilizacao, proc.reducao_ruido, proc.hdr) == ("eis", "alta", True)
    assert p.ler_foco(snap) == p.FocoEstado("manual", 4.0, 10.0, True)
    assert sim.renderizar_cena(s.snapshot_render(), 0.0, 320, 180).shape == (180, 320, 3)


@pytest.mark.parametrize(
    ("campos", "codigo"),
    [
        ({"estabilizacao": "gimbal"}, "valor_fora_da_faixa"),
        ({"reducao_ruido": 1}, "valor_fora_da_faixa"),
        ({"hdr": "sim"}, "comando_invalido"),
    ],
)
def test_comando_parcial_aplica_os_campos_validos(campos, codigo):
    s = _simulador()
    valido = {"reducao_ruido": "alta"} if "estabilizacao" in campos else {"estabilizacao": "ois"}
    extras, sync = s.aplicar({"tipo": "config_processamento", **campos, **valido})
    assert _erros(extras) == [codigo] and sync
    for campo, valor in valido.items():
        assert getattr(s, campo) == valor
    assert not s.hdr


def test_modo_nao_suportado_mantem_o_valor_e_tem_precedencia():
    s = _simulador("frontal_aberta")
    extras, _ = s.aplicar({"tipo": "config_processamento", "estabilizacao": "ois",
                           "reducao_ruido": "x", "hdr": True})
    assert _erros(extras) == ["nao_suportado"]
    assert (s.estabilizacao, s.reducao_ruido, s.hdr) == ("desligada", "rapida", False)
    assert _erros(s.aplicar(p.cmd_config_processamento(hdr=False))[0]) == []
    # nao_suportado é checado antes da faixa
    assert _erros(s.aplicar(p.cmd_config_foco_manual(99.0))[0]) == ["nao_suportado"]


@pytest.mark.parametrize(
    ("campos", "codigo"),
    [
        ({}, "comando_invalido"),
        ({"distancia_dioptrias": "perto"}, "comando_invalido"),
        ({"distancia_dioptrias": True}, "comando_invalido"),
        ({"distancia_dioptrias": float("nan")}, "comando_invalido"),
        ({"distancia_dioptrias": float("inf")}, "comando_invalido"),
        ({"distancia_dioptrias": -0.1}, "valor_fora_da_faixa"),
        ({"distancia_dioptrias": 10.5}, "valor_fora_da_faixa"),
    ],
)
def test_foco_manual_invalido_mantem_o_estado(campos, codigo):
    s = _simulador()
    extras, sync = s.aplicar({"tipo": "config_foco_manual", **campos})
    assert _erros(extras) == [codigo] and sync
    assert (s.foco_modo, s.foco_distancia) == ("continuo", 0.0)


def test_comandos_de_autofoco_preservam_a_faixa_da_lente():
    s = _simulador()
    s.aplicar(p.cmd_config_foco_manual(3.0))
    for comando, modo in ((p.cmd_foco_auto(), "continuo"), (p.cmd_foco_ponto(0.5, 0.5), "ponto"),
                          (p.cmd_foco_travar(True), "travado")):
        s.aplicar(comando)
        assert p.ler_foco(s.snapshot(1)) == p.FocoEstado(modo, 3.0, 10.0, True)


@pytest.mark.parametrize("comando", [p.cmd_trocar_camera("frontal_aberta"), p.cmd_inverter_camera(),
                                     p.cmd_trocar_camera("tras_tele")])
def test_trocar_camera_reseta_foco_e_processamento(comando):
    s = _simulador()
    s.aplicar(p.cmd_config_processamento("ois", "alta", True))
    s.aplicar(p.cmd_config_foco_manual(5.0))
    s.aplicar(comando)
    snap = s.snapshot(1)
    _validar(snap)
    proc = p.ler_processamento(snap)
    assert (proc.estabilizacao, proc.reducao_ruido, proc.hdr) == ("desligada", "rapida", False)
    assert (snap["foco"]["modo"], snap["foco"]["distancia_dioptrias"]) == ("continuo", 0.0)


def test_estado_sync_antigo_continua_valido_no_schema():
    snap = _simulador().snapshot(1)
    del snap["processamento"]
    snap["foco"] = {"modo": "continuo"}
    _validar(snap)


# ---------------------------------------------------------------- UI e simulador
def test_e2e_painel_controla_o_simulador(tmp_path):
    app = QApplication.instance() or QApplication([])

    def esperar(condicao, tempo=8.0):
        limite = time.monotonic() + tempo
        while time.monotonic() < limite:
            app.processEvents()
            if condicao():
                return True
            time.sleep(0.01)
        return False

    with sim.SimuladorCelular("127.0.0.1", 0, 0, video=(640, 480, 24, 2000)) as celular:
        janela = JanelaPrincipal(
            usar_webcam=False, iniciar_servicos=False, perfis=RepositorioPerfis(tmp_path / "perfis")
        )
        painel = janela.painel_controles
        try:
            janela._conectar("127.0.0.1", celular.porta_controle, celular.porta_video)
            recebidos, enviados = [], []
            janela._adaptador.estado_sync.connect(recebidos.append)
            painel.comando.connect(enviados.append)
            assert esperar(lambda: painel.isEnabled() and painel.slider_foco_manual.isEnabled())

            painel.slider_foco_manual.slider.setValue(40)
            assert esperar(lambda: painel.lbl_foco.text() == "Manual (25 cm)")
            painel.combo_estabilizacao.activated.emit(painel.combo_estabilizacao.findData("eis"))
            assert esperar(lambda: painel.combo_estabilizacao.currentData() == "eis")
            painel.combo_reducao_ruido.activated.emit(painel.combo_reducao_ruido.findData("alta"))
            assert esperar(lambda: painel.combo_reducao_ruido.currentData() == "alta")
            painel.btn_hdr.click()
            assert esperar(painel.btn_hdr.isChecked)

            painel.comando.emit(p.cmd_trocar_camera("frontal_aberta"))
            assert esperar(lambda: not painel.slider_foco_manual.isEnabled())
            assert not painel.btn_hdr.isEnabled()
            assert painel.combo_estabilizacao.findData("ois") < 0

            assert recebidos and len(enviados) == 5
            for mensagem in enviados + recebidos:
                _validar(mensagem)
        finally:
            janela.close()
