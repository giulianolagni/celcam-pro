"""Card "Atualizações": versão atual, botão "Verificar atualizações", progresso e link da release."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QPushButton, QWidget, QVBoxLayout

from ..atualizacao import atualizador as upd
from ..i18n import t
from . import tema
from .painel_controles import criar_card, rotulo_numero, rotulo_secundario


class PainelAtualizacao(QWidget):
    verificar = Signal()

    def __init__(self, versao_atual: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        raiz = QVBoxLayout(self)
        raiz.setContentsMargins(0, 0, 0, 0)
        card, lay = criar_card(t("Atualizações"))
        linha = QHBoxLayout()
        self.lbl_versao = rotulo_numero(t("Versão {versao}", versao=versao_atual))
        self.btn_verificar = QPushButton(t("Verificar atualizações"))
        self.btn_verificar.clicked.connect(self.verificar)
        linha.addWidget(self.lbl_versao, 1)
        linha.addWidget(self.btn_verificar)
        lay.addLayout(linha)
        self.barra = QProgressBar()
        self.barra.setRange(0, 100)
        self.barra.setTextVisible(False)
        self.barra.setFixedHeight(tema.ESPACO_M)
        self.barra.hide()
        lay.addWidget(self.barra)
        self.lbl_status = rotulo_secundario("")
        self.lbl_status.hide()
        self.lbl_status.setOpenExternalLinks(True)
        paleta = self.lbl_status.palette()
        paleta.setColor(QPalette.ColorRole.Link, QColor(tema.ACENTO))
        self.lbl_status.setPalette(paleta)
        lay.addWidget(self.lbl_status)
        raiz.addWidget(card)

    def _mensagem(self, texto: str) -> None:
        self.lbl_status.setText(texto)
        self.lbl_status.setVisible(bool(texto))

    def aplicar_evento(self, ev: upd.EventoAtualizacao) -> None:
        """Reflete um ``EventoAtualizacao`` na UI (thread da UI)."""
        ocupado = ev.estado in (upd.VERIFICANDO, upd.DISPONIVEL, upd.BAIXANDO, upd.VALIDANDO, upd.REINICIANDO)
        self.btn_verificar.setEnabled(not ocupado)
        self.barra.setVisible(ev.estado in (upd.BAIXANDO, upd.VALIDANDO))
        if ev.estado == upd.VERIFICANDO:
            self._mensagem(t("Verificando atualizações…"))
        elif ev.estado == upd.ATUALIZADO:
            self._mensagem(t("Você já está na versão mais recente."))
        elif ev.estado == upd.DISPONIVEL:
            self._mensagem(t("Versão {versao} disponível. Baixando…", versao=ev.versao))
        elif ev.estado == upd.BAIXANDO:
            self.barra.setValue(ev.progresso)
            self._mensagem(t("Baixando a versão {versao}… {progresso:3d}%", versao=ev.versao, progresso=ev.progresso))
        elif ev.estado == upd.VALIDANDO:
            self.barra.setValue(100)
            self._mensagem(t("Validando o pacote (SHA-256)…"))
        elif ev.estado == upd.REINICIANDO:
            self._mensagem(ev.mensagem or t("Reiniciando para concluir a atualização…"))
        elif ev.estado == upd.SOMENTE_AVISO:
            self._mensagem(
                t('Versão {versao} disponível. <a href="{url}">Abrir página da release</a>', versao=ev.versao, url=ev.url)
            )
        elif ev.estado == upd.ERRO:
            self._mensagem(ev.mensagem or t("Não foi possível atualizar agora."))
