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
