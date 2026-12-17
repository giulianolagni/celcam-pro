"""A roda do mouse não pode alterar combos nem sliders do painel de controles (o scroll rola o painel)."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QComboBox, QSlider

from celcam.ui.painel_controles import PainelControles


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _roda(delta_y: int) -> QWheelEvent:
    return QWheelEvent(
        QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, delta_y),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase, False,
    )


def test_roda_nao_altera_combos_nem_sliders(app):
    painel = PainelControles()
    combos = painel.findChildren(QComboBox)
    sliders = painel.findChildren(QSlider)
    assert combos and sliders
    for combo in combos:
        if combo.count() < 2:
            combo.addItem("extra", "extra")
        combo.setCurrentIndex(0)
    for slider in sliders:
        slider.setRange(0, 10)
        slider.setValue(5)
    for delta in (120, -120):
        for combo in combos:
            evento = _roda(delta)
            app.sendEvent(combo, evento)
            assert combo.currentIndex() == 0
        for slider in sliders:
            evento = _roda(delta)
            app.sendEvent(slider, evento)
            assert slider.value() == 5


# ----------------------------------------------------------------- exposição (EV)

def _estado_ev(ev=0, minimo=-12, maximo=12, passo=0.3333):
    return {"exposicao": {"ev": ev, "min_ev": minimo, "max_ev": maximo, "passo": passo}}


def test_painel_exposicao_reflete_estado_e_rotulo(app):
    painel = PainelControles()
    painel.aplicar_estado(_estado_ev(ev=3))
    assert painel.slider_ev.isEnabled() and painel.btn_ev_reset.isEnabled()
    assert (painel.slider_ev.slider.minimum(), painel.slider_ev.slider.maximum()) == (-12, 12)
    assert painel.slider_ev.slider.value() == 3
    assert painel.slider_ev.valor.text() == "+1.0 EV"


def test_painel_exposicao_desabilitado_sem_suporte_ou_ausente(app):
    painel = PainelControles()
    for estado in (_estado_ev(0, 0, 0, 0.0), {}):
        painel.aplicar_estado(estado)
        assert not painel.slider_ev.isEnabled() and not painel.btn_ev_reset.isEnabled()


def test_painel_exposicao_envia_comandos_sem_loop_de_feedback(app):
    painel = PainelControles()
    comandos = []
    painel.comando.connect(comandos.append)
    painel.aplicar_estado(_estado_ev(ev=2))
    assert comandos == []  # atualizar a partir do estado_sync não emite comando
    painel.slider_ev._timer.stop()
    painel.slider_ev.valor_confirmado.emit(5)
    assert comandos == [{"tipo": "config_exposicao", "ev": 5}]
    comandos.clear()
    painel.btn_ev_reset.click()
    assert comandos == [{"tipo": "config_exposicao", "ev": 0}]


# ----------------------------------------------------------------- zoom contínuo

def _estado_zoom(atual=1.0, minimo=1.0, maximo=4.0):
    return {"zoom": {"atual": atual, "min": minimo, "max": maximo}}


def test_painel_zoom_reflete_estado_e_rotulo(app):
    painel = PainelControles()
    painel.aplicar_estado(_estado_zoom(atual=2.5))
    assert painel.slider_zoom.isEnabled() and painel.btn_zoom_reset.isEnabled()
    assert (painel.slider_zoom.slider.minimum(), painel.slider_zoom.slider.maximum()) == (10, 40)
    assert painel.slider_zoom.slider.value() == 25
    assert painel.slider_zoom.valor.text() == "2.5x"
    assert painel.btn_zoom_reset.text() == "1.0x"
    painel.aplicar_estado(_estado_zoom(atual=1.0))
    assert not painel.btn_zoom_reset.isEnabled()


def test_painel_zoom_desabilitado_sem_suporte_ou_ausente(app):
    painel = PainelControles()
    for estado in (_estado_zoom(1.0, 1.0, 1.0), {}):
        painel.aplicar_estado(estado)
        assert not painel.slider_zoom.isEnabled() and not painel.btn_zoom_reset.isEnabled()


def test_painel_zoom_envia_comandos_sem_loop_de_feedback(app):
    painel = PainelControles()
    comandos = []
    painel.comando.connect(comandos.append)
    painel.aplicar_estado(_estado_zoom(atual=2.0))
    assert comandos == []  # atualizar a partir do estado_sync não emite comando
    painel.slider_zoom._timer.stop()
    painel.slider_zoom.valor_confirmado.emit(33)
    assert comandos == [{"tipo": "config_zoom", "zoom": 3.3}]
    comandos.clear()
    painel.btn_zoom_reset.click()
    assert comandos == [{"tipo": "config_zoom", "zoom": 1.0}]
