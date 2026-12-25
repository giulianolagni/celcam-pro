"""Painéis laterais: conexão (USB/Wi-Fi/IP) e controles da câmera.

Os painéis não conhecem a rede: emitem comandos do protocolo (``dict``) e refletem
**apenas** o que chega em ``estado_sync`` (o PC não assume estado otimista; botões
alternáveis voltam ao estado real e só mudam quando o celular confirma).
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QWheelEvent

from ..i18n import t
from ..rede import protocolo as proto
from ..rede.cliente import CONECTADO, CONECTANDO, DESCONECTADO, RECONECTANDO
from ..rede.descoberta import DispositivoWifi, EnderecoInvalido, interpretar_endereco_manual
from ..rede.ponte_adb import EstadoAdb
from ..rede.pareamento import PareamentoInvalido, interpretar_uri_pareamento
from ..video.cor import ConfigCor
from ..video.efeitos import ConfigEfeitosVisuais
from ..video.fundo_virtual import COR_CHROMA_AZUL, COR_CHROMA_VERDE
from ..video.overlays import MAX_SUBTITULO, MAX_TITULO, POSICOES_LOGO, POSICOES_TEXTO, ConfigOverlays
from . import tema

_ROTULOS_GRID = {"desligado": "Desligado", "tercos": "3x3", "mira_tercos": "Mira + Terços"}
_ROTULOS_ORIENTACAO = {"automatico": "Automático", "paisagem": "Paisagem", "retrato": "Retrato"}
_ROTULOS_ENQUADRAMENTO = {"fit": "Fit", "fill": "Fill"}
_ROTULOS_TEMPERATURA = {"quente": "Quente", "neutra": "Neutra", "fria": "Fria"}
_ROTULOS_CODEC = {"h264": "H.264", "hevc": "HEVC (H.265)"}
_TIMERS_DIM = {0: "Sem timer", 30: "30 s", 60: "60 s"}
_ATRASO_SLIDER_MS = 70
_PASSOS_ZOOM = 10  # o slider de zoom é inteiro, em décimos de x
_PASSO_ATRASO_MS = 10  # o atraso do áudio é um slider de 0 a 50 (passos de 10 ms)
_PASSOS_FOCO = 10  # o slider de foco manual é inteiro, em décimos de dioptria
_ROTULOS_ESTABILIZACAO = {"desligada": "Desligada", "ois": "Óptica (OIS)", "eis": "Eletrônica (EIS)"}
_ROTULOS_REDUCAO_RUIDO = {"desligada": "Desligada", "rapida": "Rápida", "alta": "Alta"}
_ROTULOS_FUNDO = {
    "desligado": "Desligado",
    "desfoque": "Desfoque (Bokeh)",
    "imagem": "Troca de fundo (imagem)",
    "cor": "Troca de fundo (cor)",
    "chroma": "Chroma Key",
}
_ROTULOS_VELOCIDADE = {"lenta": "Lenta", "normal": "Normal", "rapida": "Rápida"}
_PASSOS_ZOOM_FRAMING = 10  # slider inteiro, em décimos de x
_CHAVE_PERSONALIZADA = "personalizada"
_ROTULOS_POSICAO = {
    "superior_esquerdo": "Superior esquerdo",
    "superior_centro": "Superior centro",
    "superior_direito": "Superior direito",
    "inferior_esquerdo": "Inferior esquerdo",
    "inferior_centro": "Inferior centro",
    "inferior_direito": "Inferior direito",
}
_ROTULOS_MOLDURA = {"desligada": "Desligada", "solida": "Borda sólida", "imagem": "Imagem PNG"}
_ATRASO_TEXTO_MS = 300  # debounce da digitação no lower-third


# --------------------------------------------------------------------- helpers
def criar_card(titulo: str) -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setProperty("card", True)
    lay = QVBoxLayout(card)
    lay.setContentsMargins(tema.ESPACO_G, tema.ESPACO_M + tema.ESPACO_P, tema.ESPACO_G, tema.ESPACO_G)
    lay.setSpacing(tema.ESPACO_M)
    rotulo = QLabel(titulo.upper())
    rotulo.setProperty("titulo", True)
    lay.addWidget(rotulo)
    return card, lay


def rotulo_numero(texto: str = "—") -> QLabel:
    r = QLabel(texto)
    r.setProperty("numero", True)
    r.setFont(tema.fonte_tabular(10))
    return r


def rotulo_secundario(texto: str = "") -> QLabel:
    r = QLabel(texto)
    r.setProperty("secundario", True)
    r.setWordWrap(True)
    r.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return r


def botao_alternar(texto: str, ao_clicar: Callable[[bool], None], dica: str = "") -> QPushButton:
    """Botão que só reflete o estado real: ao clicar, envia o pedido e volta ao estado anterior."""
    b = QPushButton(texto)
    b.setCheckable(True)
    if dica:
        b.setToolTip(dica)

    def _clicou(marcado: bool) -> None:
        b.setChecked(not marcado)  # o estado real chega por estado_sync
        ao_clicar(marcado)

    b.clicked.connect(_clicou)
    return b


class ComboSemRolagem(QComboBox):
    """``QComboBox`` que ignora a roda do mouse (o scroll rola o painel, não troca a opção)."""

    def wheelEvent(self, evento: QWheelEvent) -> None:  # noqa: N802 (API do Qt)
        evento.ignore()


class SliderSemRolagem(QSlider):
    """``QSlider`` que ignora a roda do mouse (o scroll rola o painel, não muda o valor)."""

    def wheelEvent(self, evento: QWheelEvent) -> None:  # noqa: N802 (API do Qt)
        evento.ignore()


class SliderRotulado(QWidget):
    """Slider inteiro com valor tabular ao lado e envio (debounce) só por ação do usuário."""

    valor_confirmado = Signal(int)

    def __init__(self, minimo: int, maximo: int, sufixo: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._sufixo = sufixo
        self._maximo_texto = False
        self._sincronizando = False
        self._formatador: Callable[[int], str] | None = None
        self.slider = SliderSemRolagem(Qt.Orientation.Horizontal)
        self.slider.setRange(minimo, maximo)
        self.valor = rotulo_numero()
        self.valor.setMinimumWidth(56)
        self.valor.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.slider, 1)
        lay.addWidget(self.valor)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_ATRASO_SLIDER_MS)
        self._timer.timeout.connect(lambda: self.valor_confirmado.emit(self.slider.value()))
        self.slider.valueChanged.connect(self._mudou)
        self._atualizar_texto()

    def mostrar_maximo(self, ativo: bool) -> None:
        """Exibe ``valor/máximo`` (ex.: nível de flash ``3/5``)."""
        self._maximo_texto = ativo
        self._atualizar_texto()

    def definir_faixa(self, minimo: int, maximo: int) -> None:
        self._sincronizando = True
        self.slider.setRange(minimo, max(minimo, maximo))
        self._sincronizando = False
        self._atualizar_texto()

    def definir_valor(self, valor: int) -> None:
        """Aplica um valor vindo do celular (ignorado enquanto o usuário arrasta)."""
        if self.slider.isSliderDown() or self._timer.isActive():
            return
        self._sincronizando = True
        self.slider.setValue(valor)
        self._sincronizando = False
        self._atualizar_texto()

    def _mudou(self, _valor: int) -> None:
        self._atualizar_texto()
        if not self._sincronizando:
            self._timer.start()

    def definir_formatador(self, formatador: Callable[[int], str] | None) -> None:
        """Define como o valor é exibido (ex.: ``+0.5 EV``)."""
        self._formatador = formatador
        self._atualizar_texto()

    def _atualizar_texto(self) -> None:
        v = self.slider.value()
        if self._formatador is not None:
            self.valor.setText(self._formatador(v))
        elif self._maximo_texto:
            self.valor.setText(f"{v}/{self.slider.maximum()}")
        else:
            self.valor.setText(f"{v}{self._sufixo}")


def _combo(itens: list[tuple[str, object]] | None = None) -> QComboBox:
    c = ComboSemRolagem()
    for texto, dado in itens or []:
        c.addItem(texto, dado)
    return c


def _selecionar(combo: QComboBox, dado: object, texto: str | None = None) -> None:
    """Seleciona ``dado``; se ausente, acrescenta o item (o estado real do celular manda)."""
    i = combo.findData(dado)
    if i < 0:
        combo.addItem(texto if texto is not None else str(dado), dado)
        i = combo.count() - 1
    combo.setCurrentIndex(i)


def _definir_opcoes(combo: QComboBox, opcoes: list[tuple[str, object]]) -> None:
    """Troca os itens do combo só quando mudam (não fecha o menu aberto a cada ``estado_sync``)."""
    atuais = [(combo.itemText(i), combo.itemData(i)) for i in range(combo.count())]
    if atuais == opcoes:
        return
    combo.blockSignals(True)
    combo.clear()
    for texto, dado in opcoes:
        combo.addItem(texto, dado)
    combo.blockSignals(False)


def _grupo(destino: QVBoxLayout) -> tuple[QWidget, QVBoxLayout]:
    """Subcontroles contextuais (mostrados ou escondidos em bloco)."""
    caixa = QWidget()
    interno = QVBoxLayout(caixa)
    interno.setContentsMargins(0, 0, 0, 0)
    interno.setSpacing(tema.ESPACO_M)
    destino.addWidget(caixa)
    return caixa, interno


def _linha_combo(destino: QVBoxLayout, texto: str, combo: QComboBox) -> None:
    linha = QHBoxLayout()
    linha.addWidget(rotulo_secundario(texto), 1)
    linha.addWidget(combo, 2)
    destino.addLayout(linha)


def _slider(
    destino: QVBoxLayout,
    texto: str,
    minimo: int,
    maximo: int,
    sufixo: str,
    ao_mudar: Callable[[int], None],
) -> SliderRotulado:
    destino.addWidget(rotulo_secundario(texto))
    s = SliderRotulado(minimo, maximo, sufixo)
    s.valor_confirmado.connect(ao_mudar)
    destino.addWidget(s)
    return s


def _linha_arquivo(
    destino: QVBoxLayout, texto: str, escolher: Callable[[], None], limpar: Callable[[], None]
) -> tuple[QPushButton, QPushButton, QLabel]:
    """Botões "Escolher…"/"Limpar" e o rótulo com o nome do arquivo."""
    btn_escolher = QPushButton(texto)
    btn_escolher.clicked.connect(lambda _=False: escolher())
    btn_limpar = QPushButton(t("Limpar"))
    btn_limpar.clicked.connect(lambda _=False: limpar())
    linha = QHBoxLayout()
    linha.addWidget(btn_escolher, 1)
    linha.addWidget(btn_limpar)
    destino.addLayout(linha)
    rotulo = rotulo_secundario("")
    destino.addWidget(rotulo)
    return btn_escolher, btn_limpar, rotulo


def _refletir_arquivo(rotulo: QLabel, btn_limpar: QPushButton, caminho: str, vazio: str) -> None:
    rotulo.setText(Path(caminho).name if caminho else vazio)
    rotulo.setToolTip(caminho)
    btn_limpar.setEnabled(bool(caminho))


def _marcar(caixa: QCheckBox, marcado: bool) -> None:
    bloqueado = caixa.blockSignals(True)
    caixa.setChecked(marcado)
    caixa.blockSignals(bloqueado)


# ---------------------------------------------------------------- conexão
class PainelConexao(QWidget):
    conectar_usb = Signal()
    conectar_wifi = Signal(object)  # DispositivoWifi
    desconectar = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        raiz = QVBoxLayout(self)
        raiz.setContentsMargins(0, 0, 0, 0)
        raiz.setSpacing(tema.ESPACO_M + tema.ESPACO_P)

        card, lay = criar_card(t("Conexão"))
        self.btn_usb = QPushButton(t("Conectar via USB"))
        self.btn_usb.setProperty("principal", True)  # único CTA principal da tela
        self.btn_usb.clicked.connect(self.conectar_usb)
        self.btn_desconectar = QPushButton(t("Desconectar"))
        self.btn_desconectar.setEnabled(False)
        self.btn_desconectar.clicked.connect(self.desconectar)
        linha = QHBoxLayout()
        linha.addWidget(self.btn_usb, 1)
        linha.addWidget(self.btn_desconectar)
        lay.addLayout(linha)
        self.lbl_usb = rotulo_secundario(t("Procurando dispositivos USB…"))
        self.lbl_estado = rotulo_secundario(t("Desconectado"))
        lay.addWidget(self.lbl_usb)
        lay.addWidget(self.lbl_estado)
        raiz.addWidget(card)

        card_w, lay_w = criar_card(t("Wi-Fi"))
        self.lista_wifi = QListWidget()
        self.lista_wifi.setMaximumHeight(96)
        self.lista_wifi.setToolTip(t("Dê dois cliques em um celular para conectar"))
        self.lista_wifi.itemActivated.connect(self._ativou_item)
        self.lbl_wifi_vazio = rotulo_secundario(t("Nenhum celular encontrado na rede (mDNS)."))
        lay_w.addWidget(self.lista_wifi)
        lay_w.addWidget(self.lbl_wifi_vazio)
        linha_ip = QHBoxLayout()
        self.campo_ip = QLineEdit()
        self.campo_ip.setPlaceholderText(t("IP manual, ex.: 192.168.0.10"))
        self.campo_ip.returnPressed.connect(self._conectar_ip)
        self.btn_ip = QPushButton(t("Conectar"))
        self.btn_ip.clicked.connect(self._conectar_ip)
        linha_ip.addWidget(self.campo_ip, 1)
        linha_ip.addWidget(self.btn_ip)
        lay_w.addLayout(linha_ip)
        self.campo_pin = QLineEdit()
        self.campo_pin.setPlaceholderText(t("PIN do celular (se exigido)"))
        self.campo_pin.setMaxLength(8)
        self.campo_pin.setFont(tema.fonte_tabular(10))
        lay_w.addWidget(self.campo_pin)
        linha_uri = QHBoxLayout()
        self.campo_uri = QLineEdit()
        self.campo_uri.setPlaceholderText(t("Colar URI celcam://conectar?…"))
        self.campo_uri.returnPressed.connect(self._aplicar_uri)
        self.btn_uri = QPushButton(t("Usar URI"))
        self.btn_uri.clicked.connect(self._aplicar_uri)
        linha_uri.addWidget(self.campo_uri, 1)
        linha_uri.addWidget(self.btn_uri)
        lay_w.addLayout(linha_uri)
        self.lbl_ip_erro = rotulo_secundario("")
        self.lbl_ip_erro.hide()
        lay_w.addWidget(self.lbl_ip_erro)
        raiz.addWidget(card_w)

    # --- estado vindo dos serviços
    def atualizar_adb(self, estado: EstadoAdb) -> None:
        self.lbl_usb.setText(estado.mensagem or (t("Dispositivo USB pronto") if estado.encaminhado else ""))
        self.btn_usb.setToolTip(estado.mensagem)

    def adicionar_wifi(self, d: DispositivoWifi) -> None:
        for i in range(self.lista_wifi.count()):
            it = self.lista_wifi.item(i)
            if it.data(Qt.ItemDataRole.UserRole).nome == d.nome:
                it.setText(d.rotulo)
                it.setData(Qt.ItemDataRole.UserRole, d)
                return
        item = QListWidgetItem(d.rotulo)
        item.setData(Qt.ItemDataRole.UserRole, d)
        self.lista_wifi.addItem(item)
        self.lbl_wifi_vazio.hide()

    def remover_wifi(self, nome_servico: str) -> None:
        base = nome_servico.split(".")[0]
        for i in reversed(range(self.lista_wifi.count())):
            if self.lista_wifi.item(i).data(Qt.ItemDataRole.UserRole).nome == base:
                self.lista_wifi.takeItem(i)
        self.lbl_wifi_vazio.setVisible(self.lista_wifi.count() == 0)

    def definir_conexao(self, estado: str, detalhe: str = "") -> None:
        textos = {
            DESCONECTADO: t("Desconectado"),
            CONECTANDO: t("Conectando…"),
            CONECTADO: t("Conectado"),
            RECONECTANDO: t("Reconectando…"),
        }
        texto = textos.get(estado, estado)
        if detalhe and estado != CONECTADO:
            texto += f" ({detalhe})"
        self.lbl_estado.setText(texto)
        self.btn_desconectar.setEnabled(estado != DESCONECTADO)

    # --- ações
    def _ativou_item(self, item: QListWidgetItem) -> None:
        self.conectar_wifi.emit(item.data(Qt.ItemDataRole.UserRole))

    def pin(self) -> str:
        return self.campo_pin.text().strip()

    def _aplicar_uri(self) -> None:
        """Preenche IP, porta e PIN a partir de ``celcam://conectar?...`` e conecta."""
        try:
            par = interpretar_uri_pareamento(self.campo_uri.text())
        except PareamentoInvalido as e:
            self.lbl_ip_erro.setText(str(e))
            self.lbl_ip_erro.show()
            return
        self.campo_ip.setText(f"{par.host}:{par.porta}")
        self.campo_pin.setText(par.pin)
        self.campo_uri.clear()
        self._conectar_ip()

    def _conectar_ip(self) -> None:
        try:
            d = interpretar_endereco_manual(self.campo_ip.text())
        except EnderecoInvalido as e:
            self.lbl_ip_erro.setText(str(e))
            self.lbl_ip_erro.show()
            return
        self.lbl_ip_erro.hide()
        self.conectar_wifi.emit(d)


# ----------------------------------------------------------------- captura
class PainelCaptura(QWidget):
    """Gravação local e foto. Estado do próprio PC (não passa pelo ``estado_sync``)."""

    gravacao_alterada = Signal(bool)
    foto_solicitada = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        raiz = QVBoxLayout(self)
        raiz.setContentsMargins(0, 0, 0, 0)
        card, lay = criar_card(t("Captura"))
        linha = QHBoxLayout()
        self.btn_gravar = QPushButton(t("Gravar"))
        self.btn_gravar.setCheckable(True)
        self.btn_gravar.setToolTip(t("Grava em MP4 o mesmo vídeo enviado à webcam virtual (sem o grid)."))
        self.btn_gravar.toggled.connect(self.gravacao_alterada)
        self.btn_foto = QPushButton(t("Foto"))
        self.btn_foto.setToolTip(t("Salva o frame atual em PNG"))
        self.btn_foto.clicked.connect(lambda _=False: self.foto_solicitada.emit())
        self.lbl_tempo = rotulo_numero("00:00")
        linha.addWidget(self.btn_gravar, 1)
        linha.addWidget(self.btn_foto, 1)
        linha.addWidget(self.lbl_tempo)
        lay.addLayout(linha)
        self.lbl_status = rotulo_secundario("")
        self.lbl_status.hide()
        lay.addWidget(self.lbl_status)
        raiz.addWidget(card)
        self.definir_disponivel(False)

    def definir_disponivel(self, disponivel: bool) -> None:
        """Sem conexão não há frame novo; uma gravação em andamento ainda pode ser parada."""
        self.btn_gravar.setEnabled(disponivel or self.btn_gravar.isChecked())
        self.btn_foto.setEnabled(disponivel)

    def definir_gravando(self, ativo: bool) -> None:
        """Reflete o estado no botão sem emitir ``gravacao_alterada``."""
        bloqueado = self.btn_gravar.blockSignals(True)
        self.btn_gravar.setChecked(ativo)
        self.btn_gravar.blockSignals(bloqueado)
        self.btn_gravar.setText(t("Parar") if ativo else t("Gravar"))

    def definir_tempo(self, segundos: float) -> None:
        total = int(segundos)
        horas, resto = divmod(total, 3600)
        texto = f"{resto // 60:02d}:{resto % 60:02d}"
        self.lbl_tempo.setText(f"{horas}:{texto}" if horas else texto)

    def definir_status(self, texto: str, dica: str = "") -> None:
        self.lbl_status.setText(texto)
        self.lbl_status.setToolTip(dica or texto)
        self.lbl_status.setVisible(bool(texto))


# --------------------------------------------------------------- controles
class PainelControles(QWidget):
    """Controles da câmera. Emite comandos em ``comando`` e reflete ``estado_sync``."""

    comando = Signal(dict)
    restaurar_padrao = Signal()
    aplicar_cena = Signal(str)  # nome da cena selecionada
    salvar_cena = Signal(str)  # cena selecionada ("" = nenhuma): sugestão para o nome
    excluir_cena = Signal(str)
    abr_alterado = Signal(bool)  # toggle "Qualidade automática (ABR)" (estado local do PC, salvo no perfil)
    audio_dispositivo_alterado = Signal(str)  # nome da saída de áudio escolhida ("" = automático)
    audio_ganho_alterado = Signal(int)  # ganho do áudio no PC, em %
    audio_noise_gate_alterado = Signal(bool)  # redução de ruído no PC (salva no perfil)
    audio_atraso_alterado = Signal(int)  # atraso do áudio em ms (0 a 500, passos de 10)
    focus_peaking_alterado = Signal(bool)  # destaque de foco só no preview do PC
    efeitos_ia_alterados = Signal(dict)  # configuração completa dos efeitos de IA do PC
    baixar_modelos_ia = Signal()
    cor_alterada = Signal(dict)  # configuração completa de cor/LUT do PC
    overlays_alterados = Signal(dict)  # configuração completa dos overlays do PC

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._estado: dict = {}
        self._ids_cameras: list[str] = []
        raiz = QVBoxLayout(self)
        raiz.setContentsMargins(0, 0, 0, 0)
        raiz.setSpacing(tema.ESPACO_M + tema.ESPACO_P)
        for card in (
            self._card_cameras(),
            self._card_flash(),
            self._card_ring_light(),
            self._card_video(),
            self._card_audio(),
            self._card_imagem(),
            self._card_foco(),
            self._card_exposicao(),
            self._card_zoom(),
            self._card_balanco_branco(),
            self._card_exposicao_manual(),
            self._card_processamento(),
            self._card_efeitos_ia(),
            self._card_cor(),
            self._card_overlays(),
            self._card_cenas(),
            self._card_perfil(),
        ):
            raiz.addWidget(card)
        raiz.addStretch(1)
        self.setEnabled(False)

    # ------------------------------------------------------------- cards
    def _card_cameras(self) -> QFrame:
        card, lay = criar_card(t("Câmeras"))
        self.lista_cameras = QListWidget()
        self.lista_cameras.setMaximumHeight(140)
        self.lista_cameras.itemClicked.connect(self._escolheu_camera)
        lay.addWidget(self.lista_cameras)
        self.btn_inverter = QPushButton(t("Inverter câmera (C)"))
        self.btn_inverter.clicked.connect(self.inverter_camera)
        lay.addWidget(self.btn_inverter)
        return card

    def _card_flash(self) -> QFrame:
        card, lay = criar_card(t("Flash"))
        self.btn_flash = botao_alternar(
            t("Flash"), lambda on: self.comando.emit(proto.cmd_config_flash(ligado=on)), t("Liga/desliga o flash (torch)")
        )
        self.slider_flash = SliderRotulado(1, 5)
        self.slider_flash.mostrar_maximo(True)
        self.slider_flash.valor_confirmado.connect(lambda n: self.comando.emit(proto.cmd_config_flash(nivel=n)))
        self.lbl_flash = rotulo_secundario("")
        lay.addWidget(self.btn_flash)
        lay.addWidget(self.slider_flash)
        lay.addWidget(self.lbl_flash)
        return card

    def _card_ring_light(self) -> QFrame:
        card, lay = criar_card(t("Ring Light (frontal)"))
        self.btn_ring = botao_alternar(
            t("Ring Light"),
            lambda on: self.comando.emit(proto.cmd_config_ring_light(ligado=on)),
            t("Ligar desativa o Dim Screen automaticamente"),
        )
        lay.addWidget(self.btn_ring)
        lay.addWidget(rotulo_secundario(t("Brilho")))
        self.slider_ring_brilho = SliderRotulado(10, 100, "%")
        self.slider_ring_brilho.valor_confirmado.connect(
            lambda n: self.comando.emit(proto.cmd_config_ring_light(brilho=n))
        )
        lay.addWidget(self.slider_ring_brilho)
        lay.addWidget(rotulo_secundario(t("Espessura")))
        self.slider_ring_espessura = SliderRotulado(1, 100, "%")
        self.slider_ring_espessura.valor_confirmado.connect(
            lambda n: self.comando.emit(proto.cmd_config_ring_light(espessura=n))
        )
        lay.addWidget(self.slider_ring_espessura)
        linha = QHBoxLayout()
        self.botoes_temperatura: dict[str, QPushButton] = {}
        for chave, texto in _ROTULOS_TEMPERATURA.items():
            b = botao_alternar(
                t(texto), lambda _on, c=chave: self.comando.emit(proto.cmd_config_ring_light(temperatura=c))
            )
            self.botoes_temperatura[chave] = b
            linha.addWidget(b)
        lay.addLayout(linha)
        self.lbl_kelvin = rotulo_numero("—")
        lay.addWidget(self.lbl_kelvin)
        return card

    def _card_video(self) -> QFrame:
        card, lay = criar_card(t("Vídeo"))
        self.combo_resolucao = _combo()
        self.combo_fps = _combo()
        self.combo_bitrate = _combo([(f"{b // 1000} Mbps", b) for b in proto.BITRATES_VIDEO_KBPS])
        self.combo_codec = _combo([(_ROTULOS_CODEC["h264"], "h264")])
        self.combo_codec.setEnabled(False)  # habilitado quando o aparelho anuncia HEVC
        self.combo_orientacao = _combo([(t(r), k) for k, r in _ROTULOS_ORIENTACAO.items()])
        self.combo_enquadramento = _combo([(t(r), k) for k, r in _ROTULOS_ENQUADRAMENTO.items()])
        for combo in (self.combo_resolucao, self.combo_fps, self.combo_bitrate):
            combo.setFont(tema.fonte_tabular(10))
        linhas = (
            (t("Resolução"), self.combo_resolucao),
            (t("FPS"), self.combo_fps),
            (t("Bitrate"), self.combo_bitrate),
            (t("Codec"), self.combo_codec),
            (t("Orientação"), self.combo_orientacao),
            (t("Enquadramento"), self.combo_enquadramento),
        )
        for texto, combo in linhas:
            linha = QHBoxLayout()
            linha.addWidget(rotulo_secundario(texto), 1)
            linha.addWidget(combo, 2)
            lay.addLayout(linha)
        self.btn_protecao_termica = botao_alternar(
            t("Proteção térmica"),
            lambda marcado: self.comando.emit(proto.cmd_config_protecao_termica(marcado)),
            t("Reduz FPS e resolução do celular automaticamente em superaquecimento (>= 45 °C)."),
        )
        self.btn_protecao_termica.setChecked(True)
        lay.addWidget(self.btn_protecao_termica)
        self.btn_abr = QPushButton(t("Qualidade automática (ABR)"))
        self.btn_abr.setCheckable(True)
        self.btn_abr.setToolTip(t("Ajusta bitrate, resolução e FPS sozinho quando a rede ou o Wi-Fi ficam instáveis."))
        self.btn_abr.toggled.connect(self.abr_alterado)
        lay.addWidget(self.btn_abr)
        self.combo_resolucao.activated.connect(self._escolheu_resolucao)
        self.combo_fps.activated.connect(
            lambda i: self.comando.emit(proto.cmd_config_video(fps=self.combo_fps.itemData(i)))
        )
        self.combo_bitrate.activated.connect(
            lambda i: self.comando.emit(proto.cmd_config_video(bitrate_kbps=self.combo_bitrate.itemData(i)))
        )
        self.combo_codec.activated.connect(
            lambda i: self.comando.emit(proto.cmd_config_video(codec=self.combo_codec.itemData(i)))
        )
        self.combo_orientacao.activated.connect(
            lambda i: self.comando.emit(proto.cmd_config_orientacao(modo=self.combo_orientacao.itemData(i)))
        )
        self.combo_enquadramento.activated.connect(
            lambda i: self.comando.emit(proto.cmd_config_orientacao(enquadramento=self.combo_enquadramento.itemData(i)))
        )
        return card

    def _card_audio(self) -> QFrame:
        card, lay = criar_card(t("Áudio"))
        self.btn_audio_ativo = botao_alternar(
            t("Ativar áudio"),
            lambda on: self.comando.emit(proto.cmd_config_audio(ativo=on)),
            t("Envia o microfone do celular para o PC (48 kHz, mono)."),
        )
        self.btn_audio_mudo = botao_alternar(
            t("Mudo"),
            lambda on: self.comando.emit(proto.cmd_config_audio(mudo=on)),
            t("Silencia o áudio enviado pelo celular."),
        )
        linha_botoes = QHBoxLayout()
        linha_botoes.addWidget(self.btn_audio_ativo)
        linha_botoes.addWidget(self.btn_audio_mudo)
        lay.addLayout(linha_botoes)
        self.combo_audio_dispositivo = _combo([(t("Automático (virtual, se houver)"), "")])
        self.combo_audio_dispositivo.activated.connect(
            lambda i: self.audio_dispositivo_alterado.emit(self.combo_audio_dispositivo.itemData(i) or "")
        )
        linha = QHBoxLayout()
        linha.addWidget(rotulo_secundario(t("Saída")), 1)
        linha.addWidget(self.combo_audio_dispositivo, 2)
        lay.addLayout(linha)
        self.barra_audio = QProgressBar()
        self.barra_audio.setRange(0, 100)
        self.barra_audio.setTextVisible(False)
        self.barra_audio.setFixedHeight(tema.ESPACO_P + tema.ESPACO_P)
        self.lbl_audio_nivel = rotulo_numero("—")
        self.lbl_audio_nivel.setMinimumWidth(56)
        self.lbl_audio_nivel.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        linha_nivel = QHBoxLayout()
        linha_nivel.addWidget(self.barra_audio, 1)
        linha_nivel.addWidget(self.lbl_audio_nivel)
        lay.addLayout(linha_nivel)
        lay.addWidget(rotulo_secundario(t("Ganho")))
        self.slider_audio_ganho = SliderRotulado(0, 200, "%")
        self.slider_audio_ganho.definir_valor(100)
        self.slider_audio_ganho.valor_confirmado.connect(self.audio_ganho_alterado)
        lay.addWidget(self.slider_audio_ganho)
        self.chk_noise_gate = QCheckBox(t("Redução de ruído (Noise Gate)"))
        self.chk_noise_gate.setToolTip(t("Silencia o ruído de fundo quando ninguém está falando."))
        self.chk_noise_gate.toggled.connect(self.audio_noise_gate_alterado)
        lay.addWidget(self.chk_noise_gate)
        lay.addWidget(rotulo_secundario(t("Atraso (sincronia A/V)")))
        # Slider em passos de 10 ms (0 a 50 = 0 a 500 ms); o valor real é multiplicado por 10 ao emitir.
        self.slider_audio_atraso = SliderRotulado(0, 500 // _PASSO_ATRASO_MS)
        self.slider_audio_atraso.definir_formatador(lambda v: f"{v * _PASSO_ATRASO_MS} ms")
        self.slider_audio_atraso.valor_confirmado.connect(lambda n: self.audio_atraso_alterado.emit(n * _PASSO_ATRASO_MS))
        lay.addWidget(self.slider_audio_atraso)
        self.lbl_audio_status = rotulo_secundario("")
        self.lbl_audio_dica = rotulo_secundario("")
        self.lbl_audio_dica.hide()
        lay.addWidget(self.lbl_audio_status)
        lay.addWidget(self.lbl_audio_dica)
        return card

    def _card_imagem(self) -> QFrame:
        card, lay = criar_card(t("Imagem e tela"))
        linha = QHBoxLayout()
        self.btn_espelho_h = botao_alternar(
            t("Espelhar (M)"), lambda _on: self.alternar_espelho("horizontal"), t("Espelho horizontal")
        )
        self.btn_espelho_v = botao_alternar(
            t("Inverter vert."), lambda _on: self.alternar_espelho("vertical"), t("Espelho vertical")
        )
        linha.addWidget(self.btn_espelho_h)
        linha.addWidget(self.btn_espelho_v)
        lay.addLayout(linha)
        self.btn_grid = QPushButton(t("Grid (G): {modo}", modo=t("Desligado")))
        self.btn_grid.setToolTip(t("Cicla Desligado, 3x3 e Mira + Terços (apenas visual)"))
        self.btn_grid.clicked.connect(self.alternar_grid)
        lay.addWidget(self.btn_grid)
        linha_dim = QHBoxLayout()
        self.btn_dim = botao_alternar(t("Dim Screen (D)"), lambda on: self.definir_dim(on), t("Apaga a tela do celular"))
        self.combo_dim = _combo([(t(r), k) for k, r in _TIMERS_DIM.items()])
        self.combo_dim.activated.connect(
            lambda i: self.comando.emit(proto.cmd_config_dim(timer_s=self.combo_dim.itemData(i)))
        )
        linha_dim.addWidget(self.btn_dim, 1)
        linha_dim.addWidget(self.combo_dim)
        lay.addLayout(linha_dim)
        return card

    def _card_foco(self) -> QFrame:
        card, lay = criar_card(t("Foco"))
        lay.addWidget(rotulo_secundario(t("Clique no vídeo para focar; botão direito volta ao AF contínuo.")))
        linha = QHBoxLayout()
        self.btn_af = QPushButton(t("AF Contínuo"))
        self.btn_af.setCheckable(True)
        self.btn_af.clicked.connect(self._pediu_af)
        self.btn_travar = QPushButton(t("Travar foco"))
        self.btn_travar.setCheckable(True)
        self.btn_travar.clicked.connect(self._pediu_travar)
        linha.addWidget(self.btn_af)
        linha.addWidget(self.btn_travar)
        lay.addLayout(linha)
        self.lbl_foco = rotulo_secundario("")
        lay.addWidget(self.lbl_foco)
        self._foco = proto.FocoEstado()
        lay.addWidget(rotulo_secundario(t("Distância (foco manual)")))
        self.slider_foco_manual = SliderRotulado(0, 0)
        self.slider_foco_manual.valor.setMinimumWidth(64)
        self.slider_foco_manual.definir_formatador(lambda v: proto.formatar_distancia_foco(v / _PASSOS_FOCO))
        self.slider_foco_manual.valor_confirmado.connect(self._enviou_foco_manual)
        lay.addWidget(self.slider_foco_manual)
        self.chk_focus_peaking = QCheckBox(t("Focus peaking (preview)"))
        self.chk_focus_peaking.setToolTip(t("Destaca as bordas em foco só no preview (não vai para a webcam)."))
        self.chk_focus_peaking.toggled.connect(self.focus_peaking_alterado)
        lay.addWidget(self.chk_focus_peaking)
        return card

    def _card_processamento(self) -> QFrame:
        card, lay = criar_card(t("Processamento de imagem"))
        self.combo_estabilizacao = _combo()
        self.combo_reducao_ruido = _combo()
        self.combo_reducao_ruido.setToolTip(t("O modo Alta pode reduzir o FPS."))
        for texto, combo, campo in (
            (t("Estabilização"), self.combo_estabilizacao, "estabilizacao"),
            (t("Redução de ruído"), self.combo_reducao_ruido, "reducao_ruido"),
        ):
            combo.setEnabled(False)
            combo.activated.connect(lambda i, c=combo, n=campo: self._escolheu_processamento(c, n, i))
            linha = QHBoxLayout()
            linha.addWidget(rotulo_secundario(texto), 1)
            linha.addWidget(combo, 2)
            lay.addLayout(linha)
        self.btn_hdr = botao_alternar(
            t("HDR"),
            lambda on: self.comando.emit(proto.cmd_config_processamento(hdr=on)),
            t("Atua apenas com exposição e balanço de branco automáticos."),
        )
        self.btn_hdr.setEnabled(False)
        lay.addWidget(self.btn_hdr)
        return card

    def _card_efeitos_ia(self) -> QFrame:
        card, lay = criar_card(t("Efeitos de IA (PC)"))
        self._efeitos_ia = ConfigEfeitosVisuais().para_dict()

        def slider(destino: QVBoxLayout, texto: str, campo: str, minimo: int, maximo: int) -> SliderRotulado:
            return _slider(destino, t(texto), minimo, maximo, "%", lambda v: self._alterar_efeito_ia(campo, v))
        self.combo_ia_fundo = _combo([(t(r), k) for k, r in _ROTULOS_FUNDO.items()])
        self.combo_ia_fundo.activated.connect(
            lambda i: self._alterar_efeito_ia("fundo_modo", self.combo_ia_fundo.itemData(i))
        )
        _linha_combo(lay, t("Fundo"), self.combo_ia_fundo)

        self.grupo_ia_desfoque, interno = _grupo(lay)
        self.slider_ia_desfoque = slider(interno, "Intensidade", "desfoque_intensidade", 10, 100)

        self.grupo_ia_imagem, interno = _grupo(lay)
        self.btn_ia_imagem = QPushButton(t("Escolher imagem…"))
        self.btn_ia_imagem.clicked.connect(self._escolher_imagem_ia)
        self.btn_ia_limpar = QPushButton(t("Limpar"))
        self.btn_ia_limpar.clicked.connect(lambda _=False: self._alterar_efeito_ia("fundo_imagem", ""))
        linha = QHBoxLayout()
        linha.addWidget(self.btn_ia_imagem, 1)
        linha.addWidget(self.btn_ia_limpar)
        interno.addLayout(linha)
        self.lbl_ia_imagem = rotulo_secundario("")
        interno.addWidget(self.lbl_ia_imagem)

        self.grupo_ia_cor, interno = _grupo(lay)
        self.btn_ia_cor = QPushButton(t("Cor de fundo…"))
        self.btn_ia_cor.clicked.connect(self._escolher_cor_ia)
        interno.addWidget(self.btn_ia_cor)

        self.grupo_ia_chroma, interno = _grupo(lay)
        self.combo_ia_chroma = _combo(
            [(t("Verde"), COR_CHROMA_VERDE), (t("Azul"), COR_CHROMA_AZUL), (t("Personalizada…"), _CHAVE_PERSONALIZADA)]
        )
        self.combo_ia_chroma.activated.connect(self._escolheu_chroma_ia)
        _linha_combo(interno, t("Cor-chave"), self.combo_ia_chroma)
        self.slider_ia_tolerancia = slider(interno, "Tolerância", "chroma_tolerancia", 0, 100)
        self.slider_ia_suavizacao = slider(interno, "Suavização", "chroma_suavizacao", 0, 100)

        self.chk_auto_framing = QCheckBox(t("Auto-Framing (enquadramento facial)"))
        self.chk_auto_framing.toggled.connect(lambda on: self._alterar_efeito_ia("auto_framing", on))
        lay.addWidget(self.chk_auto_framing)

        self.grupo_ia_framing, interno = _grupo(lay)
        interno.addWidget(rotulo_secundario(t("Zoom máximo")))
        self.slider_ia_zoom = SliderRotulado(12, 25)
        self.slider_ia_zoom.definir_formatador(lambda v: f"{v / _PASSOS_ZOOM_FRAMING:.1f}x")
        self.slider_ia_zoom.valor_confirmado.connect(
            lambda v: self._alterar_efeito_ia("auto_framing_zoom_max", v / _PASSOS_ZOOM_FRAMING)
        )
        interno.addWidget(self.slider_ia_zoom)
        self.combo_ia_velocidade = _combo([(t(r), k) for k, r in _ROTULOS_VELOCIDADE.items()])
        self.combo_ia_velocidade.activated.connect(
            lambda i: self._alterar_efeito_ia("auto_framing_suavidade", self.combo_ia_velocidade.itemData(i))
        )
        _linha_combo(interno, t("Velocidade"), self.combo_ia_velocidade)

        self.lbl_ia_status = rotulo_secundario("")
        lay.addWidget(self.lbl_ia_status)
        self.btn_ia_baixar = QPushButton(t("Baixar modelos de IA"))
        self.btn_ia_baixar.clicked.connect(lambda _=False: self.baixar_modelos_ia.emit())
        lay.addWidget(self.btn_ia_baixar)
        self.definir_status_ia("")
        self._refletir_efeitos_ia()
        return card

    def definir_efeitos_ia(self, config: dict) -> None:
        """Reflete a configuração sem emitir ``efeitos_ia_alterados``."""
        self._efeitos_ia = ConfigEfeitosVisuais.de_dict(config).para_dict()
        for s in (
            self.slider_ia_desfoque,
            self.slider_ia_tolerancia,
            self.slider_ia_suavizacao,
            self.slider_ia_zoom,
        ):
            s._timer.stop()  # descarta um ajuste pendente do aparelho anterior
        self._refletir_efeitos_ia()

    def definir_status_ia(self, texto: str, mostrar_baixar: bool = False) -> None:
        self.lbl_ia_status.setText(texto)
        self.lbl_ia_status.setToolTip(texto)
        self.lbl_ia_status.setVisible(bool(texto))
        self.btn_ia_baixar.setVisible(mostrar_baixar)

    def _refletir_efeitos_ia(self) -> None:
        cfg = self._efeitos_ia
        modo = cfg["fundo_modo"]
        _selecionar(self.combo_ia_fundo, modo)
        self.slider_ia_desfoque.definir_valor(cfg["desfoque_intensidade"])
        imagem = cfg["fundo_imagem"]
        self.lbl_ia_imagem.setText(Path(imagem).name if imagem else t("Nenhuma imagem escolhida."))
        self.lbl_ia_imagem.setToolTip(imagem)
        self.btn_ia_limpar.setEnabled(bool(imagem))
        self.btn_ia_cor.setText(t("Cor de fundo… ({cor})", cor=cfg["fundo_cor"]))
        chroma = cfg["chroma_cor"]
        _selecionar(
            self.combo_ia_chroma,
            chroma if chroma in (COR_CHROMA_VERDE, COR_CHROMA_AZUL) else _CHAVE_PERSONALIZADA,
        )
        self.slider_ia_tolerancia.definir_valor(cfg["chroma_tolerancia"])
        self.slider_ia_suavizacao.definir_valor(cfg["chroma_suavizacao"])
        bloqueado = self.chk_auto_framing.blockSignals(True)
        self.chk_auto_framing.setChecked(cfg["auto_framing"])
        self.chk_auto_framing.blockSignals(bloqueado)
        self.slider_ia_zoom.definir_valor(round(cfg["auto_framing_zoom_max"] * _PASSOS_ZOOM_FRAMING))
        _selecionar(self.combo_ia_velocidade, cfg["auto_framing_suavidade"])

        self.grupo_ia_desfoque.setVisible(modo == "desfoque")
        self.grupo_ia_imagem.setVisible(modo in ("imagem", "chroma"))
        self.grupo_ia_cor.setVisible(modo in ("cor", "chroma"))
        self.grupo_ia_chroma.setVisible(modo == "chroma")
        self.grupo_ia_framing.setVisible(cfg["auto_framing"])

    def _alterar_efeito_ia(self, campo: str, valor: object) -> None:
        self._efeitos_ia = {**self._efeitos_ia, campo: valor}
        self._refletir_efeitos_ia()
        self.efeitos_ia_alterados.emit(dict(self._efeitos_ia))

    def _escolher_imagem_ia(self, _marcado: bool = False) -> None:
        caminho, _filtro = QFileDialog.getOpenFileName(
            self, t("Escolher imagem de fundo"), "", t("Imagens") + " (*.png *.jpg *.jpeg *.bmp *.webp)"
        )
        if caminho:
            self._alterar_efeito_ia("fundo_imagem", caminho)

    def _escolher_cor_ia(self, _marcado: bool = False) -> None:
        cor = QColorDialog.getColor(QColor(self._efeitos_ia["fundo_cor"]), self, t("Cor de fundo"))
        if cor.isValid():
            self._alterar_efeito_ia("fundo_cor", cor.name())

    def _escolheu_chroma_ia(self, indice: int) -> None:
        dado = self.combo_ia_chroma.itemData(indice)
        if dado == _CHAVE_PERSONALIZADA:
            cor = QColorDialog.getColor(QColor(self._efeitos_ia["chroma_cor"]), self, t("Cor-chave"))
            if not cor.isValid():
                self._refletir_efeitos_ia()  # cancelado: volta à cor atual
                return
            dado = cor.name()
        self._alterar_efeito_ia("chroma_cor", dado)

    # ---------------------------------------------------------- cor e LUT
    def _card_cor(self) -> QFrame:
        card, lay = criar_card(t("Cor e LUT (PC)"))
        self._cor = ConfigCor().para_dict()

        def slider(texto: str, campo: str, minimo: int, maximo: int, sufixo: str = "") -> SliderRotulado:
            return _slider(lay, t(texto), minimo, maximo, sufixo, lambda v: self._alterar_cor(campo, v))

        self.slider_brilho = slider("Brilho", "brilho", -100, 100)
        self.slider_contraste = slider("Contraste", "contraste", -100, 100)
        self.slider_saturacao = slider("Saturação", "saturacao", -100, 100)
        self.slider_nitidez = slider("Nitidez", "nitidez", 0, 100, "%")
        self.btn_lut, self.btn_lut_limpar, self.lbl_lut = _linha_arquivo(
            lay, t("Escolher LUT (.cube)…"), self._escolher_lut, lambda: self._alterar_cor("lut_caminho", "")
        )
        self.grupo_lut, interno = _grupo(lay)
        self.slider_lut = _slider(
            interno, t("Intensidade da LUT"), 0, 100, "%", lambda v: self._alterar_cor("lut_intensidade", v)
        )
        self.lbl_lut_erro = rotulo_secundario("")
        lay.addWidget(self.lbl_lut_erro)
        self.btn_resetar_cor = QPushButton(t("Resetar cor"))
        self.btn_resetar_cor.clicked.connect(self._resetar_cor)
        lay.addWidget(self.btn_resetar_cor)
        self.definir_erro_lut("")
        self._refletir_cor()
        return card

    def definir_cor(self, cfg: dict) -> None:
        """Reflete a configuração sem emitir ``cor_alterada``."""
        self._cor = ConfigCor.de_dict(cfg).para_dict()
        for s in (
            self.slider_brilho,
            self.slider_contraste,
            self.slider_saturacao,
            self.slider_nitidez,
            self.slider_lut,
        ):
            s._timer.stop()  # descarta um ajuste pendente
        self._refletir_cor()

    def definir_erro_lut(self, texto: str) -> None:
        self.lbl_lut_erro.setText(texto)
        self.lbl_lut_erro.setToolTip(texto)
        self.lbl_lut_erro.setVisible(bool(texto))

    def _refletir_cor(self) -> None:
        cfg = self._cor
        self.slider_brilho.definir_valor(cfg["brilho"])
        self.slider_contraste.definir_valor(cfg["contraste"])
        self.slider_saturacao.definir_valor(cfg["saturacao"])
        self.slider_nitidez.definir_valor(cfg["nitidez"])
        self.slider_lut.definir_valor(cfg["lut_intensidade"])
        _refletir_arquivo(self.lbl_lut, self.btn_lut_limpar, cfg["lut_caminho"], t("Nenhuma LUT escolhida."))
        self.grupo_lut.setVisible(bool(cfg["lut_caminho"]))

    def _alterar_cor(self, campo: str, valor: object) -> None:
        self._cor = {**self._cor, campo: valor}
        self._refletir_cor()
        self.cor_alterada.emit(dict(self._cor))

    def _resetar_cor(self, _marcado: bool = False) -> None:
        self.definir_cor({})
        self.cor_alterada.emit(dict(self._cor))

    def _escolher_lut(self) -> None:
        caminho, _filtro = QFileDialog.getOpenFileName(self, t("Escolher LUT"), "", "LUT (*.cube)")
        if caminho:
            self._alterar_cor("lut_caminho", caminho)

    # ----------------------------------------------------------- overlays
    def _card_overlays(self) -> QFrame:
        card, lay = criar_card(t("Overlays (PC)"))
        self._overlays = ConfigOverlays().para_dict()
        self._sliders_overlays: list[SliderRotulado] = []
        self._timer_texto = QTimer(self)
        self._timer_texto.setSingleShot(True)
        self._timer_texto.setInterval(_ATRASO_TEXTO_MS)
        self._timer_texto.timeout.connect(lambda: self.overlays_alterados.emit(dict(self._overlays)))

        def slider(destino: QVBoxLayout, texto: str, campo: str, minimo: int, maximo: int, sufixo: str = "%"):
            s = _slider(destino, texto, minimo, maximo, sufixo, lambda v: self._alterar_overlay(campo, v))
            self._sliders_overlays.append(s)
            return s

        def combo(destino: QVBoxLayout, texto: str, campo: str, itens: list[tuple[str, object]]) -> QComboBox:
            c = _combo(itens)
            c.activated.connect(lambda i: self._alterar_overlay(campo, c.itemData(i)))
            _linha_combo(destino, texto, c)
            return c

        def caixa(texto: str, campo: str) -> QCheckBox:
            chk = QCheckBox(texto)
            chk.toggled.connect(lambda on: self._alterar_overlay(campo, on))
            lay.addWidget(chk)
            return chk

        def botao_cor(destino: QVBoxLayout, campo: str, titulo: str) -> QPushButton:
            b = QPushButton()
            b.clicked.connect(lambda _=False: self._escolher_cor_overlay(campo, titulo))
            destino.addWidget(b)
            return b

        self.chk_logo = caixa(t("Exibir logo"), "logo_ativo")
        self.grupo_logo, interno = _grupo(lay)
        self.btn_logo, self.btn_logo_limpar, self.lbl_logo = _linha_arquivo(
            interno,
            t("Escolher logo…"),
            lambda: self._escolher_imagem_overlay("logo_caminho", t("Escolher logo")),
            lambda: self._alterar_overlay("logo_caminho", ""),
        )
        self.combo_logo_posicao = combo(
            interno, t("Posição"), "logo_posicao", [(t(_ROTULOS_POSICAO[p]), p) for p in POSICOES_LOGO]
        )
        self.slider_logo_escala = slider(interno, t("Tamanho"), "logo_escala_pct", 5, 40)
        self.slider_logo_opacidade = slider(interno, t("Opacidade"), "logo_opacidade", 10, 100)

        self.chk_texto = caixa(t("Exibir texto (Lower-Third)"), "texto_ativo")
        self.grupo_texto, interno = _grupo(lay)
        self.campo_titulo = QLineEdit()
        self.campo_titulo.setPlaceholderText(t("Título"))
        self.campo_titulo.setMaxLength(MAX_TITULO)
        self.campo_subtitulo = QLineEdit()
        self.campo_subtitulo.setPlaceholderText(t("Subtítulo"))
        self.campo_subtitulo.setMaxLength(MAX_SUBTITULO)
        for campo_texto, chave in ((self.campo_titulo, "texto_titulo"), (self.campo_subtitulo, "texto_subtitulo")):
            campo_texto.textEdited.connect(lambda texto, c=chave: self._digitou_overlay(c, texto))
            interno.addWidget(campo_texto)
        self.combo_texto_posicao = combo(
            interno, t("Posição"), "texto_posicao", [(t(_ROTULOS_POSICAO[p]), p) for p in POSICOES_TEXTO]
        )
        self.btn_cor_destaque = botao_cor(interno, "texto_cor_destaque", t("Cor destaque"))
        self.slider_texto_opacidade = slider(interno, t("Opacidade"), "texto_opacidade", 20, 100)

        self.combo_moldura = combo(
            lay, t("Moldura"), "moldura_modo", [(t(r), k) for k, r in _ROTULOS_MOLDURA.items()]
        )
        self.grupo_moldura_solida, interno = _grupo(lay)
        self.btn_cor_moldura = botao_cor(interno, "moldura_cor", t("Cor da moldura"))
        self.slider_moldura_espessura = slider(interno, t("Espessura"), "moldura_espessura", 2, 40, " px")
        self.slider_moldura_opacidade = slider(interno, t("Opacidade"), "moldura_opacidade", 10, 100)
        self.grupo_moldura_imagem, interno = _grupo(lay)
        self.btn_moldura, self.btn_moldura_limpar, self.lbl_moldura = _linha_arquivo(
            interno,
            t("Escolher imagem…"),
            lambda: self._escolher_imagem_overlay("moldura_imagem", t("Escolher moldura")),
            lambda: self._alterar_overlay("moldura_imagem", ""),
        )
        # mesma configuração da borda sólida, em um slider próprio do modo imagem
        self.slider_moldura_imagem_opacidade = slider(interno, t("Opacidade"), "moldura_opacidade", 10, 100)
        self._refletir_overlays()
        return card

    def definir_overlays(self, cfg: dict) -> None:
        """Reflete a configuração sem emitir ``overlays_alterados``."""
        self._overlays = ConfigOverlays.de_dict(cfg).para_dict()
        self._timer_texto.stop()
        for s in self._sliders_overlays:
            s._timer.stop()  # descarta um ajuste pendente
        self._refletir_overlays()

    def _refletir_overlays(self) -> None:
        cfg = self._overlays
        _marcar(self.chk_logo, cfg["logo_ativo"])
        _refletir_arquivo(self.lbl_logo, self.btn_logo_limpar, cfg["logo_caminho"], t("Nenhum logo escolhido."))
        _selecionar(self.combo_logo_posicao, cfg["logo_posicao"])
        self.slider_logo_escala.definir_valor(cfg["logo_escala_pct"])
        self.slider_logo_opacidade.definir_valor(cfg["logo_opacidade"])
        _marcar(self.chk_texto, cfg["texto_ativo"])
        for campo, chave in ((self.campo_titulo, "texto_titulo"), (self.campo_subtitulo, "texto_subtitulo")):
            if campo.text() != cfg[chave]:  # setText moveria o cursor para o fim durante a digitação
                campo.setText(cfg[chave])
        _selecionar(self.combo_texto_posicao, cfg["texto_posicao"])
        self.btn_cor_destaque.setText(t("Cor destaque… ({cor})", cor=cfg["texto_cor_destaque"]))
        self.slider_texto_opacidade.definir_valor(cfg["texto_opacidade"])
        modo = cfg["moldura_modo"]
        _selecionar(self.combo_moldura, modo)
        self.btn_cor_moldura.setText(t("Cor… ({cor})", cor=cfg["moldura_cor"]))
        self.slider_moldura_espessura.definir_valor(cfg["moldura_espessura"])
        self.slider_moldura_opacidade.definir_valor(cfg["moldura_opacidade"])
        self.slider_moldura_imagem_opacidade.definir_valor(cfg["moldura_opacidade"])
        _refletir_arquivo(
            self.lbl_moldura, self.btn_moldura_limpar, cfg["moldura_imagem"], t("Nenhuma imagem escolhida.")
        )
        self.grupo_logo.setVisible(cfg["logo_ativo"])
        self.grupo_texto.setVisible(cfg["texto_ativo"])
        self.grupo_moldura_solida.setVisible(modo == "solida")
        self.grupo_moldura_imagem.setVisible(modo == "imagem")

    def _alterar_overlay(self, campo: str, valor: object) -> None:
        self._overlays = {**self._overlays, campo: valor}
        self._refletir_overlays()
        self._timer_texto.stop()  # esta emissão já leva o texto pendente
        self.overlays_alterados.emit(dict(self._overlays))

    def _digitou_overlay(self, campo: str, texto: str) -> None:
        self._overlays = {**self._overlays, campo: texto}
        self._timer_texto.start()

    def _escolher_imagem_overlay(self, campo: str, titulo: str) -> None:
        caminho, _filtro = QFileDialog.getOpenFileName(self, titulo, "", t("Imagens") + " (*.png *.webp *.jpg *.jpeg)")
        if caminho:
            self._alterar_overlay(campo, caminho)

    def _escolher_cor_overlay(self, campo: str, titulo: str) -> None:
        cor = QColorDialog.getColor(QColor(self._overlays[campo]), self, titulo)
        if cor.isValid():
            self._alterar_overlay(campo, cor.name())

    def _card_exposicao(self) -> QFrame:
        card, lay = criar_card(t("Exposição (EV)"))
        self._exposicao = proto.Exposicao()
        self.slider_ev = SliderRotulado(0, 0)
        self.slider_ev.valor.setMinimumWidth(80)
        self.slider_ev.definir_formatador(lambda v: proto.formatar_ev(v, self._exposicao.passo))
        self.slider_ev.valor_confirmado.connect(lambda n: self.comando.emit(proto.cmd_config_exposicao(n)))
        self.btn_ev_reset = QPushButton("0 EV")
        self.btn_ev_reset.setToolTip(t("Zera a compensação de exposição"))
        self.btn_ev_reset.clicked.connect(self.resetar_exposicao)
        lay.addWidget(self.slider_ev)
        lay.addWidget(self.btn_ev_reset)
        self.lbl_ev = rotulo_secundario("")
        lay.addWidget(self.lbl_ev)
        return card

    def _card_zoom(self) -> QFrame:
        card, lay = criar_card(t("Zoom"))
        self._zoom = proto.ZoomEstado()
        # O SliderRotulado é inteiro: o zoom trabalha em décimos (10 = 1.0x).
        self.slider_zoom = SliderRotulado(10, 10)
        self.slider_zoom.valor.setMinimumWidth(64)
        self.slider_zoom.definir_formatador(lambda v: proto.formatar_zoom(v / _PASSOS_ZOOM))
        self.slider_zoom.valor_confirmado.connect(
            lambda n: self.comando.emit(proto.cmd_config_zoom(n / _PASSOS_ZOOM))
        )
        self.btn_zoom_reset = QPushButton("1.0x")
        self.btn_zoom_reset.setToolTip(t("Volta o zoom para 1.0x"))
        self.btn_zoom_reset.clicked.connect(self.resetar_zoom)
        lay.addWidget(self.slider_zoom)
        lay.addWidget(self.btn_zoom_reset)
        self.lbl_zoom = rotulo_secundario("")
        lay.addWidget(self.lbl_zoom)
        return card

    def _card_balanco_branco(self) -> QFrame:
        card, lay = criar_card(t("Balanço de branco"))
        self._balanco = proto.BalancoBranco()
        self.combo_balanco = _combo()
        self.combo_balanco.activated.connect(self._escolheu_balanco)
        self.slider_kelvin = SliderRotulado(0, 0)
        self.slider_kelvin.valor.setMinimumWidth(72)
        self.slider_kelvin.definir_formatador(proto.formatar_kelvin)
        self.slider_kelvin.valor_confirmado.connect(
            lambda k: self.comando.emit(proto.cmd_config_balanco_branco("manual", k))
        )
        linha = QHBoxLayout()
        linha.addWidget(rotulo_secundario(t("Modo")), 1)
        linha.addWidget(self.combo_balanco, 2)
        lay.addLayout(linha)
        lay.addWidget(rotulo_secundario(t("Temperatura (Kelvin)")))
        lay.addWidget(self.slider_kelvin)
        self.lbl_balanco = rotulo_secundario("")
        lay.addWidget(self.lbl_balanco)
        return card

    def _card_exposicao_manual(self) -> QFrame:
        card, lay = criar_card(t("Exposição manual"))
        self._exposicao_manual = proto.ExposicaoManual()
        self._passos_obturador: list[int] = []
        self.combo_exposicao_manual = _combo()
        self.combo_exposicao_manual.activated.connect(self._escolheu_exposicao_manual)
        self.slider_iso = SliderRotulado(0, 0)
        self.slider_iso.valor.setMinimumWidth(80)
        self.slider_iso.definir_formatador(proto.formatar_iso)
        self.slider_iso.valor_confirmado.connect(
            lambda n: self.comando.emit(proto.cmd_config_exposicao_manual(iso=n))
        )
        # O obturador é um índice nos passos padrão (1/8000 … 1/30 s) dentro da faixa do sensor.
        self.slider_obturador = SliderRotulado(0, 0)
        self.slider_obturador.valor.setMinimumWidth(80)
        self.slider_obturador.definir_formatador(
            lambda i: proto.formatar_obturador(self._passos_obturador[i]) if 0 <= i < len(self._passos_obturador) else "—"
        )
        self.slider_obturador.valor_confirmado.connect(self._enviou_obturador)
        linha = QHBoxLayout()
        linha.addWidget(rotulo_secundario(t("Modo")), 1)
        linha.addWidget(self.combo_exposicao_manual, 2)
        lay.addLayout(linha)
        lay.addWidget(rotulo_secundario("ISO"))
        lay.addWidget(self.slider_iso)
        lay.addWidget(rotulo_secundario(t("Obturador")))
        lay.addWidget(self.slider_obturador)
        self.lbl_exposicao_manual = rotulo_secundario("")
        lay.addWidget(self.lbl_exposicao_manual)
        return card

    def _card_cenas(self) -> QFrame:
        card, lay = criar_card(t("Cenas"))
        self.combo_cenas = _combo()
        self.btn_menu_cenas = QToolButton()
        self.btn_menu_cenas.setText("⋮")
        self.btn_menu_cenas.setToolTip(t("Mais ações da cena"))
        self.btn_menu_cenas.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.btn_menu_cenas)
        self.acao_excluir_cena = menu.addAction(t("Excluir cena"))
        self.acao_excluir_cena.triggered.connect(lambda _=False: self.excluir_cena.emit(self.cena_selecionada()))
        self.btn_menu_cenas.setMenu(menu)
        linha = QHBoxLayout()
        linha.addWidget(self.combo_cenas, 1)
        linha.addWidget(self.btn_menu_cenas)
        lay.addLayout(linha)
        self.btn_aplicar_cena = QPushButton(t("Aplicar"))
        self.btn_aplicar_cena.clicked.connect(lambda _=False: self.aplicar_cena.emit(self.cena_selecionada()))
        self.btn_salvar_cena = QPushButton(t("Salvar"))
        self.btn_salvar_cena.setToolTip(t("Salva os ajustes atuais como cena (o mesmo nome sobrescreve)"))
        self.btn_salvar_cena.clicked.connect(lambda _=False: self.salvar_cena.emit(self.cena_selecionada()))
        linha_acoes = QHBoxLayout()
        linha_acoes.addWidget(self.btn_aplicar_cena)
        linha_acoes.addWidget(self.btn_salvar_cena)
        lay.addLayout(linha_acoes)
        self.definir_cenas([])
        return card

    def cena_selecionada(self) -> str:
        return self.combo_cenas.currentData() or ""

    def definir_cenas(self, nomes: list[str], selecionada: str = "") -> None:
        """Repovoa o seletor de cenas; mantém a seleção se ``selecionada`` não for informada."""
        alvo = selecionada or self.cena_selecionada()
        _definir_opcoes(self.combo_cenas, [(n, n) for n in nomes])
        bloqueado = self.combo_cenas.blockSignals(True)
        self.combo_cenas.setCurrentIndex(max(self.combo_cenas.findData(alvo), 0 if nomes else -1))
        self.combo_cenas.blockSignals(bloqueado)
        self.btn_aplicar_cena.setEnabled(bool(nomes))
        self.btn_menu_cenas.setEnabled(bool(nomes))

    def _card_perfil(self) -> QFrame:
        card, lay = criar_card(t("Perfil"))
        lay.addWidget(rotulo_secundario(t("As preferências são salvas e reaplicadas ao reconectar este celular.")))
        self.btn_restaurar_padrao = QPushButton(t("Restaurar padrão"))
        self.btn_restaurar_padrao.setToolTip(t("Apaga o perfil salvo deste celular e volta aos valores padrão"))
        self.btn_restaurar_padrao.clicked.connect(self.restaurar_padrao)
        lay.addWidget(self.btn_restaurar_padrao)
        return card

    # ------------------------------------------------------------ ações
    def resetar_zoom(self) -> None:
        self.comando.emit(proto.cmd_config_zoom(1.0))

    def resetar_exposicao(self) -> None:
        self.comando.emit(proto.cmd_config_exposicao(0))

    def inverter_camera(self) -> None:
        self.comando.emit(proto.cmd_inverter_camera())

    def alternar_espelho(self, eixo: str = "horizontal") -> None:
        self.comando.emit(proto.cmd_alternar_espelho(eixo))

    def alternar_grid(self) -> None:
        self.comando.emit(proto.cmd_alternar_grid())

    def alternar_dim(self) -> None:
        self.definir_dim(not (self._estado.get("dim") or {}).get("ligado", False))

    def definir_dim(self, ligado: bool) -> None:
        self.comando.emit(proto.cmd_config_dim(ligado=ligado))

    def definir_abr(self, ativo: bool) -> None:
        """Reflete o ABR no toggle sem emitir ``abr_alterado``."""
        bloqueado = self.btn_abr.blockSignals(True)
        self.btn_abr.setChecked(bool(ativo))
        self.btn_abr.blockSignals(bloqueado)

    def definir_saidas_audio(self, saidas: list[tuple[str, bool]], selecionada: str | None, dica: str = "") -> None:
        """Lista as saídas (``(nome, virtual)``); ``dica`` aparece quando não há dispositivo virtual."""
        opcoes: list[tuple[str, object]] = [(t("Automático (virtual, se houver)"), "")]
        opcoes += [(t("{nome} (virtual)", nome=nome) if virtual else nome, nome) for nome, virtual in saidas]
        _definir_opcoes(self.combo_audio_dispositivo, opcoes)
        bloqueado = self.combo_audio_dispositivo.blockSignals(True)
        _selecionar(self.combo_audio_dispositivo, selecionada or "", selecionada)
        self.combo_audio_dispositivo.blockSignals(bloqueado)
        self.lbl_audio_dica.setText(dica)
        self.lbl_audio_dica.setVisible(bool(dica))

    def definir_ganho_audio(self, pct: int) -> None:
        """Reflete o ganho salvo sem emitir ``audio_ganho_alterado``."""
        self.slider_audio_ganho._timer.stop()  # descarta um ajuste pendente do aparelho anterior
        self.slider_audio_ganho.definir_valor(pct)

    def definir_atraso_audio(self, ms: int) -> None:
        """Reflete o atraso salvo sem emitir ``audio_atraso_alterado``."""
        self.slider_audio_atraso._timer.stop()  # descarta um ajuste pendente do aparelho anterior
        self.slider_audio_atraso.definir_valor(max(0, min(500, int(ms))) // _PASSO_ATRASO_MS)

    def definir_noise_gate_audio(self, ativo: bool) -> None:
        """Reflete a opção salva sem emitir ``audio_noise_gate_alterado``."""
        bloqueado = self.chk_noise_gate.blockSignals(True)
        self.chk_noise_gate.setChecked(bool(ativo))
        self.chk_noise_gate.blockSignals(bloqueado)

    def definir_nivel_audio(self, nivel: float, status: str = "", rms: float | None = None) -> None:
        """Pico (0 a 1) no texto, RMS na barra VU (sem ``rms``, usa o pico) e status do áudio."""
        nivel = min(1.0, max(0.0, nivel))
        barra = nivel if rms is None else min(1.0, max(0.0, rms))
        self.barra_audio.setValue(round(barra * 100))
        self.lbl_audio_nivel.setText(f"{round(nivel * 100)}%" if status == "recebendo" else "—")
        self.lbl_audio_status.setText(status)

    def definir_focus_peaking(self, ativo: bool) -> None:
        """Reflete a opção salva sem emitir ``focus_peaking_alterado``."""
        bloqueado = self.chk_focus_peaking.blockSignals(True)
        self.chk_focus_peaking.setChecked(bool(ativo))
        self.chk_focus_peaking.blockSignals(bloqueado)

    def _enviou_foco_manual(self, passos: int) -> None:
        # o arredondamento para décimos não pode passar do máximo da lente (ex.: 6.67 -> 6.7)
        distancia = min(passos / _PASSOS_FOCO, self._foco.max_dioptrias)
        self.comando.emit(proto.cmd_config_foco_manual(distancia))

    def _escolheu_processamento(self, combo: QComboBox, campo: str, indice: int) -> None:
        modo = combo.itemData(indice)
        self._refletir_processamento(self._estado)  # volta ao estado real; o celular confirma
        if modo:
            self.comando.emit(proto.cmd_config_processamento(**{campo: modo}))

    def voltar_af_continuo(self) -> None:
        self.comando.emit(proto.cmd_foco_auto())

    def _pediu_af(self, _marcado: bool) -> None:
        self._refletir_foco()  # volta ao estado real; o celular confirma
        self.voltar_af_continuo()

    def _pediu_travar(self, marcado: bool) -> None:
        self._refletir_foco()
        self.comando.emit(proto.cmd_foco_travar(marcado))

    def _escolheu_balanco(self, indice: int) -> None:
        modo = self.combo_balanco.itemData(indice)
        self._refletir_balanco_branco(self._estado)  # volta ao estado real; o celular confirma
        if modo == "manual":
            # o Kelvin do slider (último valor conhecido) entra junto, de forma atômica
            self.comando.emit(proto.cmd_config_balanco_branco("manual", self._balanco.kelvin))
        elif modo:
            self.comando.emit(proto.cmd_config_balanco_branco(modo))

    def _escolheu_exposicao_manual(self, indice: int) -> None:
        opcao = self.combo_exposicao_manual.itemData(indice)
        self._refletir_exposicao_manual(self._estado)
        if opcao == "manual":
            self.comando.emit(proto.cmd_config_exposicao_manual(modo="manual"))
        elif opcao == "travar_ae":
            self.comando.emit(proto.cmd_config_exposicao_manual(ae_travado=True, modo="auto"))
        elif opcao == "auto":
            self.comando.emit(proto.cmd_config_exposicao_manual(ae_travado=False, modo="auto"))

    def _enviou_obturador(self, indice: int) -> None:
        if 0 <= indice < len(self._passos_obturador):
            self.comando.emit(proto.cmd_config_exposicao_manual(obturador_ns=self._passos_obturador[indice]))

    def _escolheu_camera(self, item: QListWidgetItem) -> None:
        cam_id = item.data(Qt.ItemDataRole.UserRole)
        self._marcar_camera_ativa()  # mantém a seleção real até o celular confirmar
        if cam_id and cam_id != self._estado.get("camera_ativa"):
            self.comando.emit(proto.cmd_trocar_camera(cam_id))

    def _escolheu_resolucao(self, indice: int) -> None:
        dado = self.combo_resolucao.itemData(indice)
        if dado:
            largura, altura = (int(v) for v in str(dado).split("x"))
            self.comando.emit(proto.cmd_config_video(largura=largura, altura=altura))

    # ------------------------------------------------------ estado_sync
    def aplicar_estado(self, estado: dict) -> None:
        """Reflete um ``estado_sync`` completo em todos os controles."""
        self._estado = estado
        self.setEnabled(True)
        cameras = estado.get("cameras") or []
        self._atualizar_cameras(cameras)
        ativa = next((c for c in cameras if c.get("id") == estado.get("camera_ativa")), {})

        flash = estado.get("flash") or {}
        maximo = int(flash.get("maximo", 0))
        tem_flash = maximo > 0 and bool(ativa.get("tem_flash", True))
        self.btn_flash.setEnabled(tem_flash)
        self.btn_flash.setChecked(bool(flash.get("ligado", False)))
        self.slider_flash.setEnabled(tem_flash and maximo > 1)
        self.slider_flash.definir_faixa(1, max(1, maximo))
        self.slider_flash.definir_valor(int(flash.get("nivel", 1)))
        self.lbl_flash.setText("" if tem_flash else t("A câmera ativa não tem flash."))

        ring = estado.get("ring_light") or {}
        self.btn_ring.setChecked(bool(ring.get("ligado", False)))
        self.slider_ring_brilho.definir_valor(int(ring.get("brilho", 80)))
        self.slider_ring_espessura.definir_valor(int(ring.get("espessura", 40)))
        for chave, b in self.botoes_temperatura.items():
            b.setChecked(chave == ring.get("temperatura"))
        kelvin = ring.get("kelvin")
        self.lbl_kelvin.setText(f"{kelvin} K" if kelvin else "—")

        self._atualizar_video(estado, ativa)
        orient = estado.get("orientacao") or {}
        _selecionar(self.combo_orientacao, orient.get("modo", "automatico"), orient.get("modo"))
        _selecionar(self.combo_enquadramento, orient.get("enquadramento", "fit"), orient.get("enquadramento"))

        espelho = estado.get("espelho") or {}
        self.btn_espelho_h.setChecked(bool(espelho.get("horizontal", False)))
        self.btn_espelho_v.setChecked(bool(espelho.get("vertical", False)))
        grid = estado.get("grid", "desligado")
        self.btn_grid.setText(t("Grid (G): {modo}", modo=t(_ROTULOS_GRID.get(grid, grid))))
        dim = estado.get("dim") or {}
        self.btn_dim.setChecked(bool(dim.get("ligado", False)))
        _selecionar(self.combo_dim, int(dim.get("timer_s", 0)), f"{dim.get('timer_s', 0)} s")
        self._refletir_foco()
        self._refletir_exposicao(estado)
        self._refletir_zoom(estado)
        self._refletir_balanco_branco(estado)
        self._refletir_exposicao_manual(estado)
        self._refletir_processamento(estado)
        self.btn_protecao_termica.setChecked(proto.ler_protecao_termica(estado))
        self._refletir_audio(estado)

    def _refletir_audio(self, estado: dict) -> None:
        audio = proto.ler_audio(estado)
        self.btn_audio_ativo.setEnabled(audio.suportado)
        self.btn_audio_mudo.setEnabled(audio.suportado and audio.ativo)
        self.btn_audio_ativo.setChecked(audio.ativo)
        self.btn_audio_mudo.setChecked(audio.mudo)
        if not audio.suportado:
            self.definir_nivel_audio(0.0, t("Este celular não tem canal de áudio (atualize o app)."))

    def _refletir_exposicao(self, estado: dict) -> None:
        exp = proto.ler_exposicao(estado)
        self._exposicao = exp
        self.slider_ev.definir_faixa(exp.min_ev, exp.max_ev)
        self.slider_ev.definir_valor(exp.ev)
        self.slider_ev.setEnabled(exp.suportada)
        self.btn_ev_reset.setEnabled(exp.suportada and exp.ev != 0)
        self.lbl_ev.setText("" if exp.suportada else t("A câmera ativa não suporta compensação de exposição."))

    def _refletir_zoom(self, estado: dict) -> None:
        z = proto.ler_zoom(estado)
        self._zoom = z
        self.slider_zoom.definir_faixa(round(z.min * _PASSOS_ZOOM), round(z.max * _PASSOS_ZOOM))
        self.slider_zoom.definir_valor(round(z.atual * _PASSOS_ZOOM))
        self.slider_zoom.setEnabled(z.suportado)
        self.btn_zoom_reset.setEnabled(z.suportado and abs(z.atual - 1.0) > 1e-6)
        self.lbl_zoom.setText("" if z.suportado else t("A câmera ativa não suporta zoom contínuo."))

    def _refletir_balanco_branco(self, estado: dict) -> None:
        wb = proto.ler_balanco_branco(estado)
        self._balanco = wb
        opcoes: list[tuple[str, object]] = [(t("Auto"), "auto"), (t("Travado (AWB lock)"), "travado")]
        if wb.manual_disponivel:
            opcoes.append((t("Manual (Kelvin)"), "manual"))
        _definir_opcoes(self.combo_balanco, opcoes)
        _selecionar(self.combo_balanco, wb.modo)
        if wb.manual_disponivel:
            self.slider_kelvin.definir_faixa(wb.min_kelvin, wb.max_kelvin)
            self.slider_kelvin.definir_valor(wb.kelvin)
        self.slider_kelvin.setEnabled(wb.manual_disponivel and wb.modo == "manual")
        self.lbl_balanco.setText("" if wb.manual_disponivel else t("A câmera ativa não suporta balanço de branco manual."))

    def _refletir_exposicao_manual(self, estado: dict) -> None:
        exp = proto.ler_exposicao_manual(estado)
        self._exposicao_manual = exp
        opcoes: list[tuple[str, object]] = [(t("Auto"), "auto"), (t("Travar AE"), "travar_ae")]
        if exp.manual_disponivel:
            opcoes.append((t("Manual (ISO / obturador)"), "manual"))
        _definir_opcoes(self.combo_exposicao_manual, opcoes)
        _selecionar(self.combo_exposicao_manual, "manual" if exp.modo == "manual" else ("travar_ae" if exp.ae_travado else "auto"))
        manual = exp.manual_disponivel and exp.modo == "manual"
        if exp.manual_disponivel:
            self.slider_iso.definir_faixa(exp.min_iso, exp.max_iso)
            self.slider_iso.definir_valor(exp.iso)
            self._passos_obturador = proto.passos_obturador(exp.min_obturador_ns, exp.max_obturador_ns)
            self.slider_obturador.definir_faixa(0, max(0, len(self._passos_obturador) - 1))
            self.slider_obturador.definir_valor(proto.indice_obturador_mais_proximo(self._passos_obturador, exp.obturador_ns))
        self.slider_iso.setEnabled(manual)
        self.slider_obturador.setEnabled(manual and len(self._passos_obturador) > 1)
        self.lbl_exposicao_manual.setText(
            "" if exp.manual_disponivel else t("A câmera ativa não suporta ISO/obturador manuais (só o AE lock).")
        )

    def _refletir_processamento(self, estado: dict) -> None:
        proc = proto.ler_processamento(estado)
        for combo, atual, modos, rotulos in (
            (self.combo_estabilizacao, proc.estabilizacao, proc.estabilizacao_modos, _ROTULOS_ESTABILIZACAO),
            (self.combo_reducao_ruido, proc.reducao_ruido, proc.reducao_ruido_modos, _ROTULOS_REDUCAO_RUIDO),
        ):
            _definir_opcoes(combo, [(t(rotulos[m]), m) for m in modos])
            _selecionar(combo, atual, t(rotulos[atual]) if atual in rotulos else None)
            combo.setEnabled(len(modos) > 1)
        self.btn_hdr.setEnabled(proc.hdr_suportado)
        self.btn_hdr.setChecked(proc.hdr)

    def _atualizar_cameras(self, cameras: list[dict]) -> None:
        ids = [c.get("id", "") for c in cameras]
        if ids != self._ids_cameras:
            self._ids_cameras = ids
            self.lista_cameras.clear()
            for c in cameras:
                item = QListWidgetItem(c.get("rotulo") or c.get("id", ""))
                item.setData(Qt.ItemDataRole.UserRole, c.get("id"))
                self.lista_cameras.addItem(item)
            self.lista_cameras.setMaximumHeight(min(220, 26 * max(1, len(cameras)) + 12))
        self._marcar_camera_ativa()

    def _marcar_camera_ativa(self) -> None:
        for i in range(self.lista_cameras.count()):
            it = self.lista_cameras.item(i)
            if it.data(Qt.ItemDataRole.UserRole) == self._estado.get("camera_ativa"):
                self.lista_cameras.setCurrentItem(it)
                return

    def _atualizar_video(self, estado: dict, ativa: dict) -> None:
        video = estado.get("video") or {}
        self.combo_resolucao.clear()
        for r in ativa.get("resolucoes") or []:
            chave = f"{r['largura']}x{r['altura']}"
            self.combo_resolucao.addItem(chave, chave)
        if video.get("largura") is not None and video.get("altura") is not None:
            chave = f"{video['largura']}x{video['altura']}"
            _selecionar(self.combo_resolucao, chave)
        self.combo_fps.clear()
        for f in ativa.get("fps") or []:
            self.combo_fps.addItem(f"{f} fps", f)
        if video.get("fps") is not None:
            _selecionar(self.combo_fps, video["fps"], f"{video['fps']} fps")
        if video.get("bitrate_kbps") is not None:
            kbps = video["bitrate_kbps"]
            _selecionar(self.combo_bitrate, kbps, f"{kbps / 1000:g} Mbps")
        codec, suportados = proto.ler_codec_video(estado)
        _definir_opcoes(self.combo_codec, [(_ROTULOS_CODEC[c], c) for c in suportados])
        _selecionar(self.combo_codec, codec)
        self.combo_codec.setEnabled(len(suportados) > 1)

    def _refletir_foco(self) -> None:
        foco = proto.ler_foco(self._estado)
        self._foco = foco
        self.btn_af.setChecked(foco.modo == "continuo")
        self.btn_travar.setChecked(foco.modo == "travado")
        self.slider_foco_manual.definir_faixa(0, round(foco.max_dioptrias * _PASSOS_FOCO))
        self.slider_foco_manual.definir_valor(round(foco.distancia_dioptrias * _PASSOS_FOCO))
        self.slider_foco_manual.setEnabled(foco.suportado_manual)
        textos = {
            "continuo": t("AF contínuo"),
            "travado": t("Foco travado"),
            "ponto": t("Foco em ponto"),
            "manual": t("Manual ({distancia})", distancia=proto.formatar_distancia_foco(foco.distancia_dioptrias)),
        }
        self.lbl_foco.setText(textos[foco.modo])
