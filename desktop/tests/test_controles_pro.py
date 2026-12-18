"""Controles Pro: balanço de branco (AWB lock + Kelvin) e exposição manual (AE lock + ISO/obturador).

Cobre o codec do protocolo, o simulador (regras e cena), o perfil salvo, o painel Qt e o E2E
cliente Desktop <-> simulador (cada mensagem do celular é validada contra o schema JSON).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from PySide6.QtWidgets import QApplication, QComboBox, QSlider

import simulador_celular as sim
from celcam.perfil import PREFERENCIAS_PADRAO, RepositorioPerfis, extrair_preferencias
from celcam.rede import protocolo as p
from celcam.ui import tema
from celcam.ui.painel_controles import PainelControles

from test_e2e_simulador import Sessao

SCHEMA = json.loads((Path(__file__).resolve().parents[2] / "protocolo" / "comandos.schema.json").read_text("utf-8"))
VALIDADOR = Draft202012Validator(SCHEMA)


def _erros(extras):
    return [e["codigo"] for e in extras if e["tipo"] == "erro"]


def _wb(modo="auto", kelvin=5000, minimo=2500, maximo=10000, suportado=True):
    return {"modo": modo, "kelvin": kelvin, "min_kelvin": minimo, "max_kelvin": maximo, "suportado_manual": suportado}


def _exp(modo="auto", travado=False, iso=400, obturador=16_666_667, maximo_obt=33_333_333, suportado=True):
    return {
        "ae_travado": travado, "modo": modo, "iso": iso, "min_iso": 50, "max_iso": 3200,
        "obturador_ns": obturador, "min_obturador_ns": 62_500, "max_obturador_ns": maximo_obt,
        "suportado_manual": suportado,
    }


def _exp_sem_suporte(travado=False):
    """Como o app emite sem MANUAL_SENSOR: faixas e valores zerados."""
    return {
        "ae_travado": travado, "modo": "auto", "iso": 0, "min_iso": 0, "max_iso": 0,
        "obturador_ns": 0, "min_obturador_ns": 0, "max_obturador_ns": 0, "suportado_manual": False,
    }


# ------------------------------------------------------------------ protocolo

def test_comandos_so_levam_campos_dados_e_validam_modos():
    assert p.cmd_config_balanco_branco("manual", 4500) == {"tipo": "config_balanco_branco", "modo": "manual", "kelvin": 4500}
    assert p.cmd_config_balanco_branco("travado") == {"tipo": "config_balanco_branco", "modo": "travado"}
    assert p.cmd_config_exposicao_manual(ae_travado=True, modo="auto") == {
        "tipo": "config_exposicao_manual", "ae_travado": True, "modo": "auto",
    }
    assert p.cmd_config_exposicao_manual(modo="manual", iso=800, obturador_ns=8_333_333) == {
        "tipo": "config_exposicao_manual", "modo": "manual", "iso": 800, "obturador_ns": 8_333_333,
    }
    assert p.cmd_config_exposicao_manual(ae_travado=False) == {"tipo": "config_exposicao_manual", "ae_travado": False}
    with pytest.raises(ValueError):
        p.cmd_config_balanco_branco("quente")
    with pytest.raises(ValueError):
        p.cmd_config_exposicao_manual(modo="turbo")
    for cmd in (p.cmd_config_balanco_branco("manual", 4500), p.cmd_config_exposicao_manual(modo="manual", iso=100)):
        assert not list(VALIDADOR.iter_errors(cmd))


def test_ler_balanco_branco_tolera_ausente_e_malformado():
    assert p.ler_balanco_branco(None) == p.BalancoBranco()
    assert p.ler_balanco_branco({}) == p.BalancoBranco()
    assert p.ler_balanco_branco({"balanco_branco": "x"}) == p.BalancoBranco()
    wb = p.ler_balanco_branco({"balanco_branco": _wb("manual", 4500)})
    assert (wb.modo, wb.kelvin, wb.min_kelvin, wb.max_kelvin) == ("manual", 4500, 2500, 10000) and wb.manual_disponivel
    # Kelvin fora da faixa é limitado; modo desconhecido vira auto
    assert p.ler_balanco_branco({"balanco_branco": _wb("manual", 99999)}).kelvin == 10000
    assert p.ler_balanco_branco({"balanco_branco": _wb("neon")}).modo == "auto"
    # Sem suporte: só auto/travado, sem faixa (nunca "manual")
    sem = p.ler_balanco_branco({"balanco_branco": _wb("manual", 0, 0, 0, suportado=False)})
    assert sem == p.BalancoBranco(modo="auto") and not sem.manual_disponivel
    assert p.ler_balanco_branco({"balanco_branco": _wb("travado", 0, 0, 0, suportado=False)}).modo == "travado"
    assert p.ler_balanco_branco({"balanco_branco": _wb(suportado=True, minimo=5000, maximo=5000)}).manual_disponivel is False


def test_ler_exposicao_manual_tolera_ausente_e_malformado():
    assert p.ler_exposicao_manual({}) == p.ExposicaoManual()
    x = p.ler_exposicao_manual({"exposicao_manual": _exp("manual", iso=800)})
    assert x.manual_disponivel and x.modo == "manual" and x.iso == 800 and x.max_obturador_ns == 33_333_333
    assert p.ler_exposicao_manual({"exposicao_manual": _exp(iso=99999)}).iso == 3200
    # Sem suporte, o AE lock continua visível e o resto zera
    sem = p.ler_exposicao_manual({"exposicao_manual": _exp("manual", travado=True, suportado=False)})
    assert sem == p.ExposicaoManual(ae_travado=True) and not sem.manual_disponivel
    assert p.ler_exposicao_manual({"exposicao_manual": {"modo": "manual", "suportado_manual": True}}).manual_disponivel is False


def test_formatacao_e_passos_do_obturador():
    assert p.formatar_obturador(16_666_667) == "1/60s"
    assert p.formatar_obturador(16_666_666) == "1/60s"
    assert p.formatar_obturador(125_000) == "1/8000s"
    assert p.formatar_obturador(500_000_000) == "1/2s"
    assert p.formatar_obturador(1_000_000_000) == "1s"
    assert p.formatar_obturador(1_500_000_000) == "1.5s"
    assert p.formatar_obturador(0) == "—"
    assert p.formatar_iso(400) == "ISO 400" and p.formatar_kelvin(5000) == "5000 K"

    passos = p.passos_obturador(125_000, 250_000_000)
    assert passos[0] == 125_000 and passos[-1] == 250_000_000 and passos == sorted(set(passos))
    assert p.formatar_obturador(passos[p.indice_obturador_mais_proximo(passos, 16_666_667)]) == "1/60s"
    assert p.formatar_obturador(passos[p.indice_obturador_mais_proximo(passos, 22_222_222)]) == "1/50s"
    assert p.passos_obturador(30_000_000, 31_000_000) == [30_000_000, 31_000_000]
    assert p.passos_obturador(100, 50) == [] and p.indice_obturador_mais_proximo([], 5) == 0


# ------------------------------------------------------------------ simulador

def test_simulador_snapshot_traz_os_dois_blocos_no_schema():
    s = sim.EstadoCelular()
    snap = s.snapshot(1)
    assert snap["balanco_branco"] == _wb()
    assert snap["exposicao_manual"] == _exp()
    assert not list(VALIDADOR.iter_errors(snap))
    # 30 fps: teto do obturador = 1/30 s; a frontal Aberta simula um aparelho sem controles manuais
    s.aplicar({"tipo": "trocar_camera", "camera_id": "frontal_aberta"})
    snap = s.snapshot(2)
    assert snap["balanco_branco"] == _wb(kelvin=0, minimo=0, maximo=0, suportado=False)
    assert snap["exposicao_manual"] == _exp_sem_suporte()
    assert not list(VALIDADOR.iter_errors(snap))


def test_simulador_balanco_de_branco_regras_e_ordem_dos_erros():
    s = sim.EstadoCelular()
    extras, sync = s.aplicar({"tipo": "config_balanco_branco", "modo": "manual", "kelvin": 3200})
    assert not extras and sync and s.snapshot(1)["balanco_branco"]["modo"] == "manual" and s.kelvin == 3200
    extras, _ = s.aplicar({"tipo": "config_balanco_branco", "modo": "travado"})
    assert not extras and s.wb_modo == "travado" and s.kelvin == 3200

    # campo obrigatório ausente/desconhecido; kelvin fora da faixa/mal tipado mantém o kelvin e aplica o modo
    for msg, codigo in (
        ({"tipo": "config_balanco_branco"}, "comando_invalido"),
        ({"tipo": "config_balanco_branco", "modo": None}, "comando_invalido"),
        ({"tipo": "config_balanco_branco", "modo": "quente"}, "valor_fora_da_faixa"),
        ({"tipo": "config_balanco_branco", "modo": 3}, "valor_fora_da_faixa"),
    ):
        extras, _ = s.aplicar(msg)
        assert _erros(extras) == [codigo] and extras[0]["comando"] == "config_balanco_branco", msg
        assert s.wb_modo == "travado"
    for kelvin, codigo in ((2499, "valor_fora_da_faixa"), (10001, "valor_fora_da_faixa"), ("5000", "comando_invalido"), (4500.5, "comando_invalido")):
        extras, _ = s.aplicar({"tipo": "config_balanco_branco", "modo": "manual", "kelvin": kelvin})
        assert _erros(extras) == [codigo], kelvin
        assert s.kelvin == 3200 and s.wb_modo == "manual"
    assert not s.aplicar({"tipo": "config_balanco_branco", "modo": "auto", "kelvin": 10000.0})[0]
    assert s.kelvin == 10000


def test_simulador_sem_suporte_manual_da_nao_suportado_antes_da_faixa_e_lock_continua():
    s = sim.EstadoCelular()
    s.aplicar({"tipo": "trocar_camera", "camera_id": "frontal_aberta"})
    assert _erros(s.aplicar({"tipo": "config_balanco_branco", "modo": "manual"})[0]) == ["nao_suportado"]
    assert _erros(s.aplicar({"tipo": "config_balanco_branco", "modo": "auto", "kelvin": 99999})[0]) == ["nao_suportado"]
    assert not s.aplicar({"tipo": "config_balanco_branco", "modo": "travado"})[0] and s.wb_modo == "travado"
    for msg in (
        {"modo": "manual"}, {"iso": 100}, {"iso": 99999}, {"obturador_ns": 10**12}, {"modo": "manual", "ae_travado": True},
    ):
        extras, _ = s.aplicar({"tipo": "config_exposicao_manual", **msg})
        assert _erros(extras) == ["nao_suportado"], msg
    assert s.exp_modo == "auto" and not s.ae_travado  # nada foi aplicado
    assert not s.aplicar({"tipo": "config_exposicao_manual", "ae_travado": True})[0] and s.ae_travado


def test_simulador_exposicao_manual_regras_faixas_e_conflito_com_ae_lock():
    s = sim.EstadoCelular()
    extras, _ = s.aplicar({"tipo": "config_exposicao_manual", "modo": "manual", "iso": 800, "obturador_ns": 8_333_333})
    assert not extras and (s.exp_modo, s.iso, s.obturador_ns) == ("manual", 800, 8_333_333)
    # faixa: iso/obturador inválidos são ignorados e o resto do comando é aplicado
    for msg, codigo in (
        ({"iso": 49}, "valor_fora_da_faixa"), ({"iso": 3201}, "valor_fora_da_faixa"),
        ({"obturador_ns": 62_499}, "valor_fora_da_faixa"), ({"obturador_ns": 100_000_000}, "valor_fora_da_faixa"),
        ({"iso": 1.5}, "comando_invalido"), ({"obturador_ns": "rapido"}, "comando_invalido"),
        ({"ae_travado": "sim"}, "comando_invalido"), ({"modo": "turbo"}, "valor_fora_da_faixa"),
    ):
        extras, _ = s.aplicar({"tipo": "config_exposicao_manual", **msg})
        assert _erros(extras) == [codigo] and extras[0]["comando"] == "config_exposicao_manual", msg
        assert (s.iso, s.obturador_ns) == (800, 8_333_333)
    extras, _ = s.aplicar({"tipo": "config_exposicao_manual", "iso": 1600, "obturador_ns": 100_000_000})
    assert _erros(extras) == ["valor_fora_da_faixa"] and s.iso == 1600

    # AE lock e manual são excludentes
    assert _erros(s.aplicar({"tipo": "config_exposicao_manual", "ae_travado": True})[0]) == ["comando_invalido"]
    assert not s.ae_travado
    assert not s.aplicar({"tipo": "config_exposicao_manual", "ae_travado": True, "modo": "auto"})[0] and s.ae_travado
    assert not s.aplicar({"tipo": "config_exposicao_manual", "modo": "manual"})[0] and not s.ae_travado


def test_simulador_reseta_para_auto_ao_trocar_camera_e_limita_obturador_pelo_fps():
    s = sim.EstadoCelular()
    s.aplicar({"tipo": "config_balanco_branco", "modo": "manual", "kelvin": 3200})
    s.aplicar({"tipo": "config_exposicao_manual", "modo": "manual", "iso": 1200, "obturador_ns": 30_000_000})
    s.aplicar({"tipo": "trocar_camera", "camera_id": "tras_tele"})
    snap = s.snapshot(1)
    assert snap["balanco_branco"]["modo"] == "auto" and snap["balanco_branco"]["kelvin"] == 3200
    assert snap["exposicao_manual"]["modo"] == "auto" and snap["exposicao_manual"]["iso"] == 1200
    s.aplicar({"tipo": "config_exposicao_manual", "ae_travado": True})
    s.aplicar({"tipo": "inverter_camera"})
    assert not s.snapshot(2)["exposicao_manual"]["ae_travado"]

    # 60 fps reduz o teto para 1/60 s e leva o obturador escolhido para dentro dele
    s.aplicar({"tipo": "trocar_camera", "camera_id": "tras_principal"})
    s.aplicar({"tipo": "config_exposicao_manual", "modo": "manual", "obturador_ns": 30_000_000})
    s.aplicar({"tipo": "config_video", "fps": 60})
    x = s.snapshot(3)["exposicao_manual"]
    assert x["max_obturador_ns"] == 16_666_666 and x["obturador_ns"] == 16_666_666


def test_simulador_cena_reflete_kelvin_e_exposicao_manual():
    s = sim.EstadoCelular()

    def cena():
        return sim.renderizar_cena(s.snapshot_render(), 0.0, 320, 180).astype(int)

    base = cena()
    s.wb_modo, s.kelvin = "manual", 9000  # câmera "esquenta" a imagem: mais vermelho, menos azul
    quente = cena()
    assert quente[..., 0].mean() > base[..., 0].mean() and quente[..., 2].mean() < base[..., 2].mean()
    s.kelvin = 2500
    fria = cena()
    assert fria[..., 0].mean() < base[..., 0].mean() and fria[..., 2].mean() > base[..., 2].mean()
    s.wb_modo = "auto"

    s.exp_modo = "manual"
    s.iso, s.obturador_ns = 3200, 16_666_667
    clara = cena().mean()
    s.iso = 50
    escura = cena().mean()
    assert escura < base.mean() < clara
    s.iso = 400
    # ISO 400 e 1/60 s é a exposição de referência (a diferença restante é só a linha de texto "AE MANUAL")
    assert abs(cena().mean() - base.mean()) < 3.0


# --------------------------------------------------------------------- perfil

def _estado_perfil(wb=None, exp=None, camera="0"):
    return {
        "dispositivo": {"modelo": "SM-S921B"},
        "camera_ativa": camera,
        "cameras": [{"id": "0"}, {"id": "1"}],
        "video": {"largura": 1920, "altura": 1080, "fps": 30},
        "balanco_branco": wb or _wb(),
        "exposicao_manual": exp or _exp(),
    }


def test_perfil_persiste_e_reaplica_controles_pro_de_forma_atomica(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    repo.salvar_estado(_estado_perfil(_wb("manual", 4500), _exp("manual", iso=800, obturador=8_333_333)))
    salvo = repo.carregar("SM-S921B")
    assert (salvo["wb_modo"], salvo["wb_kelvin"], salvo["exp_modo"], salvo["iso"], salvo["obturador_ns"]) == (
        "manual", 4500, "manual", 800, 8_333_333,
    )
    cmds = repo.comandos_reaplicacao(_estado_perfil())
    assert {"tipo": "config_balanco_branco", "modo": "manual", "kelvin": 4500} in cmds
    assert {"tipo": "config_exposicao_manual", "modo": "manual", "iso": 800, "obturador_ns": 8_333_333} in cmds
    # já aplicado: nada a enviar
    assert repo.comandos_reaplicacao(_estado_perfil(_wb("manual", 4500), _exp("manual", iso=800, obturador=8_333_333))) == []


def test_perfil_reaplica_travas_e_limita_valores_a_faixa_atual(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    repo.salvar_estado(_estado_perfil(_wb("travado"), _exp(travado=True)))
    cmds = repo.comandos_reaplicacao(_estado_perfil())
    assert {"tipo": "config_balanco_branco", "modo": "travado"} in cmds
    assert {"tipo": "config_exposicao_manual", "ae_travado": True, "modo": "auto"} in cmds

    repo.salvar("SM-S921B", {"exp_modo": "manual", "iso": 9999, "obturador_ns": 900_000_000, "wb_modo": "manual", "wb_kelvin": 99999})
    cmds = repo.comandos_reaplicacao(_estado_perfil())
    assert {"tipo": "config_exposicao_manual", "modo": "manual", "iso": 3200, "obturador_ns": 33_333_333} in cmds
    assert {"tipo": "config_balanco_branco", "modo": "manual", "kelvin": 10000} in cmds


def test_perfil_apos_trocar_de_camera_reenvia_porque_o_celular_volta_ao_auto(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    repo.salvar_estado(_estado_perfil(_wb("manual", 4500), _exp("manual"), camera="1"))
    # o celular está na câmera 0 já em manual com os mesmos valores, mas a troca de câmera o zera
    atual = _estado_perfil(_wb("manual", 4500), _exp("manual"), camera="0")
    cmds = repo.comandos_reaplicacao(atual)
    assert cmds[0] == {"tipo": "trocar_camera", "camera_id": "1"}
    assert {"tipo": "config_balanco_branco", "modo": "manual", "kelvin": 4500} in cmds
    assert any(c["tipo"] == "config_exposicao_manual" and c.get("modo") == "manual" for c in cmds)


def test_perfil_sem_suporte_manual_nao_grava_valores_nem_envia_manual(tmp_path):
    sem_wb = _wb("auto", 0, 0, 0, suportado=False)
    sem_exp = _exp(iso=0, obturador=0, maximo_obt=0, suportado=False)
    p_ = extrair_preferencias(_estado_perfil(sem_wb, sem_exp))
    assert "wb_kelvin" not in p_ and "iso" not in p_ and "obturador_ns" not in p_
    assert (p_["wb_modo"], p_["exp_modo"], p_["ae_travado"]) == ("auto", "auto", False)
    repo = RepositorioPerfis(tmp_path)
    repo.salvar("SM-S921B", {"wb_modo": "manual", "wb_kelvin": 4500, "exp_modo": "manual", "iso": 800, "obturador_ns": 8_333_333})
    assert repo.comandos_reaplicacao(_estado_perfil(sem_wb, sem_exp)) == []


def test_restaurar_padrao_volta_ao_auto_sem_lock(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    assert PREFERENCIAS_PADRAO["wb_modo"] == "auto" and PREFERENCIAS_PADRAO["exp_modo"] == "auto"
    cmds = repo.comandos_restaurar_padrao(_estado_perfil(_wb("manual", 4500), _exp("manual", iso=800)))
    assert {"tipo": "config_balanco_branco", "modo": "auto"} in cmds
    assert {"tipo": "config_exposicao_manual", "ae_travado": False, "modo": "auto"} in cmds
    cmds = repo.comandos_restaurar_padrao(_estado_perfil(_wb("travado"), _exp(travado=True)))
    assert {"tipo": "config_balanco_branco", "modo": "auto"} in cmds
    assert {"tipo": "config_exposicao_manual", "ae_travado": False, "modo": "auto"} in cmds
    # já no padrão: nenhum comando de balanço de branco/exposição manual
    cmds = repo.comandos_restaurar_padrao(_estado_perfil())
    assert not [c for c in cmds if c["tipo"] in ("config_balanco_branco", "config_exposicao_manual")]


# --------------------------------------------------------------------- painel

@pytest.fixture(scope="module")
def app():
    a = QApplication.instance() or QApplication([])
    a.setStyleSheet(tema.FOLHA_ESTILO)
    return a


def _painel(app, wb=None, exp=None):
    painel = PainelControles()
    recebidos: list[dict] = []
    painel.comando.connect(recebidos.append)
    painel.aplicar_estado({"camera_ativa": "x", "cameras": [{"id": "x", "rotulo": "X"}], "balanco_branco": wb or _wb(),
                           "exposicao_manual": exp or _exp()})
    return painel, recebidos


def _textos(combo: QComboBox):
    return [combo.itemData(i) for i in range(combo.count())]


def test_painel_auto_oferece_modos_e_deixa_sliders_desligados(app):
    painel, _ = _painel(app)
    assert _textos(painel.combo_balanco) == ["auto", "travado", "manual"]
    assert painel.combo_balanco.currentData() == "auto"
    assert not painel.slider_kelvin.isEnabled()
    assert (painel.slider_kelvin.slider.minimum(), painel.slider_kelvin.slider.maximum()) == (2500, 10000)
    assert painel.slider_kelvin.slider.value() == 5000 and painel.slider_kelvin.valor.text() == "5000 K"
    assert _textos(painel.combo_exposicao_manual) == ["auto", "travar_ae", "manual"]
    assert not painel.slider_iso.isEnabled() and not painel.slider_obturador.isEnabled()
    assert painel.slider_iso.valor.text() == "ISO 400"
    assert painel.slider_obturador.valor.text() == "1/60s"
    # card sem botões soltos: só combos e sliders (regra de no máx. 2 ações por card)
    assert "A câmera ativa" not in painel.lbl_balanco.text() + painel.lbl_exposicao_manual.text()


def test_painel_manual_habilita_sliders_com_fracao_do_obturador(app):
    painel, _ = _painel(app, _wb("manual", 4200), _exp("manual", iso=800, obturador=8_333_333))
    assert painel.combo_balanco.currentData() == "manual" and painel.slider_kelvin.isEnabled()
    assert painel.slider_kelvin.slider.value() == 4200
    assert painel.combo_exposicao_manual.currentData() == "manual"
    assert painel.slider_iso.isEnabled() and painel.slider_iso.slider.value() == 800
    assert painel.slider_obturador.isEnabled()
    assert painel.slider_obturador.valor.text() == "1/125s"  # 1/120 s cai no passo padrão mais próximo


def test_painel_ae_travado_e_awb_travado_sao_refletidos(app):
    painel, _ = _painel(app, _wb("travado"), _exp(travado=True))
    assert painel.combo_balanco.currentData() == "travado" and not painel.slider_kelvin.isEnabled()
    assert painel.combo_exposicao_manual.currentData() == "travar_ae"


def test_painel_envia_comandos_sem_estado_otimista(app):
    painel, cmds = _painel(app)
    painel.combo_balanco.activated.emit(1)
    assert cmds[-1] == {"tipo": "config_balanco_branco", "modo": "travado"}
    assert painel.combo_balanco.currentData() == "auto"  # só muda quando o estado_sync confirmar
    painel.combo_balanco.activated.emit(2)
    assert cmds[-1] == {"tipo": "config_balanco_branco", "modo": "manual", "kelvin": 5000}
    painel.combo_balanco.activated.emit(0)
    assert cmds[-1] == {"tipo": "config_balanco_branco", "modo": "auto"}

    painel.combo_exposicao_manual.activated.emit(1)
    assert cmds[-1] == {"tipo": "config_exposicao_manual", "ae_travado": True, "modo": "auto"}
    painel.combo_exposicao_manual.activated.emit(2)
    assert cmds[-1] == {"tipo": "config_exposicao_manual", "modo": "manual"}
    painel.combo_exposicao_manual.activated.emit(0)
    assert cmds[-1] == {"tipo": "config_exposicao_manual", "ae_travado": False, "modo": "auto"}
    assert painel.combo_exposicao_manual.currentData() == "auto"


def test_painel_sliders_enviam_valores_do_protocolo(app):
    painel, cmds = _painel(app, _wb("manual", 4200), _exp("manual", iso=800, obturador=8_333_333))
    painel.slider_kelvin.valor_confirmado.emit(6500)
    assert cmds[-1] == {"tipo": "config_balanco_branco", "modo": "manual", "kelvin": 6500}
    painel.slider_iso.valor_confirmado.emit(1600)
    assert cmds[-1] == {"tipo": "config_exposicao_manual", "iso": 1600}
    indice = painel._passos_obturador.index(1_000_000_000 // 250)
    painel.slider_obturador.valor_confirmado.emit(indice)
    assert cmds[-1] == {"tipo": "config_exposicao_manual", "obturador_ns": 4_000_000}


def test_painel_sem_suporte_manual_esconde_a_opcao_e_avisa(app):
    painel, _ = _painel(
        app,
        _wb("travado", 0, 0, 0, suportado=False),
        _exp(travado=True, iso=0, obturador=0, maximo_obt=0, suportado=False),
    )
    assert _textos(painel.combo_balanco) == ["auto", "travado"]
    assert _textos(painel.combo_exposicao_manual) == ["auto", "travar_ae"]
    assert painel.combo_balanco.currentData() == "travado"
    assert painel.combo_exposicao_manual.currentData() == "travar_ae"
    assert not painel.slider_kelvin.isEnabled() and not painel.slider_iso.isEnabled() and not painel.slider_obturador.isEnabled()
    assert "não suporta" in painel.lbl_balanco.text() and "não suporta" in painel.lbl_exposicao_manual.text()


def test_painel_sem_os_blocos_no_estado_sync_antigo_nao_quebra(app):
    painel = PainelControles()
    painel.aplicar_estado({"camera_ativa": "x", "cameras": [{"id": "x"}]})
    assert _textos(painel.combo_balanco) == ["auto", "travado"]
    assert painel.combo_balanco.currentData() == "auto"


def test_painel_roda_do_mouse_nao_altera_os_novos_controles(app):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent

    painel, cmds = _painel(app, _wb("manual", 4200), _exp("manual"))
    n = len(cmds)
    evento = QWheelEvent(
        QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, 120), Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False,
    )
    for w in (painel.combo_balanco, painel.combo_exposicao_manual, painel.slider_kelvin.slider, painel.slider_iso.slider):
        app.sendEvent(w, evento)
    assert isinstance(painel.slider_kelvin.slider, QSlider)
    assert painel.slider_kelvin.slider.value() == 4200 and len(cmds) == n


# ------------------------------------------------------------------------ E2E

@pytest.fixture
def sessao_pro():
    with sim.SimuladorCelular("127.0.0.1", 0, 0, video=(1280, 720, 30, 5000)) as celular:
        s = Sessao(celular).conectar()
        yield s
        s.fechar()


def test_e2e_balanco_de_branco_lock_kelvin_erros_e_reset_na_troca(sessao_pro):
    s = sessao_pro
    assert s.estado["balanco_branco"] == _wb()
    base = s.ultimo[0].astype(int)
    s.comandar(p.cmd_config_balanco_branco("travado"), lambda e: e["balanco_branco"]["modo"] == "travado", "awb lock")
    s.comandar(
        p.cmd_config_balanco_branco("manual", 9500),
        lambda e: e["balanco_branco"]["modo"] == "manual" and e["balanco_branco"]["kelvin"] == 9500,
        "kelvin manual",
    )
    # Kelvin alto = mais vermelho, menos azul na imagem decodificada
    s.esperar(
        lambda: s.ultimo[0][..., 0].mean() > base[..., 0].mean() + 3 and s.ultimo[0][..., 2].mean() < base[..., 2].mean() - 3,
        "imagem mais quente",
    )
    s.enviar(p.cmd_config_balanco_branco("manual", 99999))
    s.esperar(lambda: any(e["codigo"] == "valor_fora_da_faixa" for e in s.erros), "erro de faixa")
    assert s.estado["balanco_branco"]["kelvin"] == 9500
    s.enviar({"tipo": "config_balanco_branco", "kelvin": 4000})
    s.esperar(lambda: any(e["codigo"] == "comando_invalido" for e in s.erros), "modo ausente")

    s.comandar(p.cmd_trocar_camera("tras_tele"), lambda e: e["camera_ativa"] == "tras_tele", "troca")
    assert s.estado["balanco_branco"]["modo"] == "auto" and s.estado["balanco_branco"]["kelvin"] == 9500


def test_e2e_exposicao_manual_iso_obturador_lock_e_nao_suportado(sessao_pro):
    s = sessao_pro
    assert s.estado["exposicao_manual"] == _exp()
    base = float(s.ultimo[0].mean())
    s.comandar(p.cmd_config_exposicao_manual(ae_travado=True), lambda e: e["exposicao_manual"]["ae_travado"], "ae lock")
    s.comandar(
        p.cmd_config_exposicao_manual(modo="manual", iso=3200, obturador_ns=33_333_333),
        lambda e: e["exposicao_manual"]["modo"] == "manual" and not e["exposicao_manual"]["ae_travado"],
        "modo manual",
    )
    assert s.estado["exposicao_manual"]["iso"] == 3200
    s.esperar(lambda: float(s.ultimo[0].mean()) > base + 5, "cena mais clara com ISO alto")
    s.comandar(p.cmd_config_exposicao_manual(iso=50), lambda e: e["exposicao_manual"]["iso"] == 50, "iso baixo")
    s.esperar(lambda: float(s.ultimo[0].mean()) < base - 5, "cena mais escura com ISO baixo")

    n = len(s.erros)
    s.enviar(p.cmd_config_exposicao_manual(iso=100_000))
    s.esperar(lambda: len(s.erros) > n and s.erros[-1]["codigo"] == "valor_fora_da_faixa", "iso fora da faixa")
    s.enviar(p.cmd_config_exposicao_manual(ae_travado=True))
    s.esperar(lambda: s.erros[-1]["codigo"] == "comando_invalido", "lock no manual")
    assert s.estado["exposicao_manual"]["iso"] == 50 and not s.estado["exposicao_manual"]["ae_travado"]

    # troca de câmera volta ao auto; a frontal Aberta não tem controles manuais (nao_suportado)
    s.comandar(p.cmd_trocar_camera("frontal_aberta"), lambda e: e["camera_ativa"] == "frontal_aberta", "frontal aberta")
    assert s.estado["exposicao_manual"]["modo"] == "auto" and not s.estado["exposicao_manual"]["suportado_manual"]
    assert s.estado["balanco_branco"]["suportado_manual"] is False
    s.enviar(p.cmd_config_exposicao_manual(modo="manual"))
    s.esperar(lambda: s.erros[-1]["codigo"] == "nao_suportado", "nao_suportado exposição")
    s.enviar(p.cmd_config_balanco_branco("manual", 5000))
    s.esperar(lambda: len(s.erros) >= 2 and s.erros[-1]["comando"] == "config_balanco_branco" and s.erros[-1]["codigo"] == "nao_suportado", "nao_suportado wb")
    s.comandar(p.cmd_config_balanco_branco("travado"), lambda e: e["balanco_branco"]["modo"] == "travado", "awb lock sem manual")


def test_e2e_obturador_acompanha_o_fps(sessao_pro):
    s = sessao_pro
    assert s.estado["exposicao_manual"]["max_obturador_ns"] == 33_333_333
    s.comandar(
        p.cmd_config_video(fps=60),
        lambda e: e["video"]["fps"] == 60 and e["exposicao_manual"]["max_obturador_ns"] == 16_666_666,
        "teto do obturador a 60 fps",
    )
