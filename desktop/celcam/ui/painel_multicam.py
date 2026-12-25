"""Card "Multicâmera": adicionar celulares, trocar o ângulo no ar e configurar PiP/lado a lado.

É um painel à parte porque é estado do PC: continua ativo mesmo quando os controles da
câmera principal estão desabilitados.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLineEdit, QPushButton, QVBoxLayout, QWidget

from ..i18n import t
from ..video.multicam import ESCALA_PIP_MAX, ESCALA_PIP_MIN, MODO_LADO_A_LADO, MODO_PIP, MODO_UNICA, ConfigMulticam
from . import tema
from .painel_controles import ComboSemRolagem, SliderRotulado, criar_card, rotulo_secundario


class PainelMulticam(QWidget):
    adicionar = Signal(str, str)  # endereço ("" = o celular selecionado na lista Wi-Fi), PIN
    remover = Signal()
    camera_escolhida = Signal(str)  # id
    modo_escolhido = Signal(str)
    pip_alterado = Signal(str, int, bool)  # posição, escala em %, borda

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        raiz = QVBoxLayout(self)
        raiz.setContentsMargins(0, 0, 0, 0)
        card, lay = criar_card(t("Multicâmera"))

        self.campo_ip = QLineEdit()
        self.campo_ip.setPlaceholderText(t("IP do outro celular"))
        self.campo_ip.setToolTip(t("Vazio: usa o celular selecionado na lista Wi-Fi. Outras câmeras conectam pela rede."))
        self.campo_ip.returnPressed.connect(self._pedir_adicao)
        self.campo_pin = QLineEdit()
        self.campo_pin.setPlaceholderText(t("PIN do celular (se exigido)"))
        self.campo_pin.setMaxLength(8)
        self.campo_pin.setFont(tema.fonte_tabular(10))
        lay.addWidget(self.campo_ip)
        lay.addWidget(self.campo_pin)

        linha = QHBoxLayout()
        self.btn_adicionar = QPushButton(t("Adicionar câmera"))
        self.btn_adicionar.clicked.connect(lambda _=False: self._pedir_adicao())
        self.btn_remover = QPushButton(t("Remover câmera"))
        self.btn_remover.setToolTip(t("Remove a câmera extra que está no ar (ou a última adicionada)."))
        self.btn_remover.clicked.connect(lambda _=False: self.remover.emit())
        linha.addWidget(self.btn_adicionar, 1)
        linha.addWidget(self.btn_remover, 1)
        lay.addLayout(linha)

        self.lbl_status = rotulo_secundario("")
        self.lbl_status.hide()
        lay.addWidget(self.lbl_status)

        self.grupo = QWidget()
        interno = QVBoxLayout(self.grupo)
        interno.setContentsMargins(0, 0, 0, 0)
        interno.setSpacing(tema.ESPACO_M)
        self.combo_camera = ComboSemRolagem()
        self.combo_camera.activated.connect(lambda _i: self.camera_escolhida.emit(self.combo_camera.currentData()))
        self.combo_modo = ComboSemRolagem()
        for rotulo, modo in (
            (t("Câmera única"), MODO_UNICA),
            (t("Picture-in-Picture"), MODO_PIP),
            (t("Lado a lado"), MODO_LADO_A_LADO),
        ):
            self.combo_modo.addItem(rotulo, modo)
        self.combo_modo.activated.connect(self._escolheu_modo)
        self._linha(interno, t("Câmera no ar"), self.combo_camera)
        self._linha(interno, t("Modo"), self.combo_modo)

        self.grupo_pip = QWidget()
        lay_pip = QVBoxLayout(self.grupo_pip)
        lay_pip.setContentsMargins(0, 0, 0, 0)
        lay_pip.setSpacing(tema.ESPACO_M)
        self.combo_posicao = ComboSemRolagem()
        for rotulo, posicao in (
            (t("Superior esquerdo"), "sup_esq"),
            (t("Superior direito"), "sup_dir"),
            (t("Inferior esquerdo"), "inf_esq"),
            (t("Inferior direito"), "inf_dir"),
        ):
            self.combo_posicao.addItem(rotulo, posicao)
        self.combo_posicao.activated.connect(lambda _i: self._emitir_pip())
        self._linha(lay_pip, t("Posição"), self.combo_posicao)
        lay_pip.addWidget(rotulo_secundario(t("Tamanho")))
        self.slider_escala = SliderRotulado(round(ESCALA_PIP_MIN * 100), round(ESCALA_PIP_MAX * 100), "%")
        self.slider_escala.valor_confirmado.connect(lambda _v: self._emitir_pip())
        lay_pip.addWidget(self.slider_escala)
        self.check_borda = QCheckBox(t("Borda"))
        self.check_borda.clicked.connect(lambda _=False: self._emitir_pip())
        lay_pip.addWidget(self.check_borda, 0, Qt.AlignmentFlag.AlignLeft)
        interno.addWidget(self.grupo_pip)
        lay.addWidget(self.grupo)
        raiz.addWidget(card)

        self.definir_config(ConfigMulticam())
        self.definir_cameras([], "")

    @staticmethod
    def _linha(destino: QVBoxLayout, texto: str, combo: ComboSemRolagem) -> None:
        linha = QHBoxLayout()
        linha.addWidget(rotulo_secundario(texto), 1)
        linha.addWidget(combo, 2)
        destino.addLayout(linha)

    # --- estado vindo da janela (nada aqui emite sinais)
    def definir_cameras(self, cameras: list[tuple[str, str]], ativa: str) -> None:
        """``cameras``: ``(id, rótulo)``; os controles de composição só aparecem com 2 ou mais."""
        self.combo_camera.clear()
        for id_fonte, rotulo in cameras:
            self.combo_camera.addItem(rotulo, id_fonte)
        self.combo_camera.setCurrentIndex(self.combo_camera.findData(ativa))
        varias = len(cameras) > 1
        self.grupo.setVisible(varias)
        self.btn_remover.setEnabled(varias)

    def definir_config(self, config: ConfigMulticam) -> None:
        self.combo_modo.setCurrentIndex(self.combo_modo.findData(config.modo))
        self.combo_posicao.setCurrentIndex(self.combo_posicao.findData(config.posicao))
        self.slider_escala.definir_valor(round(config.escala * 100))
        self.check_borda.setChecked(config.borda)
        self.grupo_pip.setVisible(config.modo == MODO_PIP)

    def definir_status(self, texto: str) -> None:
        self.lbl_status.setText(texto)
        self.lbl_status.setVisible(bool(texto))

    def limpar_campos(self) -> None:
        self.campo_ip.clear()
        self.campo_pin.clear()

    # --- ações do usuário
    def _pedir_adicao(self) -> None:
        self.adicionar.emit(self.campo_ip.text().strip(), self.campo_pin.text().strip())

    def _escolheu_modo(self, _indice: int) -> None:
        modo = self.combo_modo.currentData()
        self.grupo_pip.setVisible(modo == MODO_PIP)
        self.modo_escolhido.emit(modo)

    def _emitir_pip(self) -> None:
        self.pip_alterado.emit(
            self.combo_posicao.currentData(), self.slider_escala.slider.value(), self.check_borda.isChecked()
        )
