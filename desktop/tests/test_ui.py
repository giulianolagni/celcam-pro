"""Testes da UI PySide6 (QApplication offscreen): painéis, atalhos, preview e integração com um celular falso."""

import socket
import threading
import time
from fractions import Fraction

import av
import numpy as np
import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QFont, QFontDatabase, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QStyle

from celcam.perfil import RepositorioPerfis
from celcam.rede import protocolo as p
from celcam.rede.cliente import CONECTADO
from celcam.ui import tema
from celcam.ui.janela_principal import JanelaPrincipal, formatar_telemetria
from celcam.ui.painel_controles import PainelCaptura, PainelConexao, PainelControles
from celcam.ui.preview_widget import PreviewWidget
from celcam.video.webcam_virtual import EstadoWebcam, StatusWebcam

ESTADO = {
    "tipo": "estado_sync", "versao_protocolo": 1, "seq": 1,
    "cameras": [
        {"id": "tras_ultra_wide", "rotulo": "Traseira Ultra-Wide 0.6x", "posicao": "traseira", "tipo_lente": "ultra_wide",
         "zoom": 0.6, "tem_flash": True, "nivel_maximo_flash": 5,
         "resolucoes": [{"largura": 1280, "altura": 720}, {"largura": 1920, "altura": 1080}], "fps": [24, 30, 60]},
        {"id": "tras_principal", "rotulo": "Traseira Principal 1x", "posicao": "traseira", "tipo_lente": "principal",
         "zoom": 1.0, "tem_flash": True, "nivel_maximo_flash": 5,
         "resolucoes": [{"largura": 1280, "altura": 720}, {"largura": 1920, "altura": 1080}], "fps": [24, 30, 60]},
        {"id": "tras_tele", "rotulo": "Traseira Telefoto 3x", "posicao": "traseira", "tipo_lente": "tele",
         "zoom": 3.0, "tem_flash": True, "nivel_maximo_flash": 5,
         "resolucoes": [{"largura": 1280, "altura": 720}], "fps": [24, 30]},
        {"id": "frontal_aberta", "rotulo": "Frontal Aberta (Wide)", "posicao": "frontal", "tipo_lente": "aberta",
         "zoom": 1.0, "tem_flash": False, "nivel_maximo_flash": 0,
         "resolucoes": [{"largura": 1280, "altura": 720}], "fps": [24, 30]},
        {"id": "frontal_fechada", "rotulo": "Frontal Fechada (Padrão)", "posicao": "frontal", "tipo_lente": "fechada",
         "zoom": 1.25, "tem_flash": False, "nivel_maximo_flash": 0,
         "resolucoes": [{"largura": 1280, "altura": 720}], "fps": [24, 30]},
    ],
    "camera_ativa": "tras_principal",
    "flash": {"ligado": False, "nivel": 2, "maximo": 5},
    "ring_light": {"ligado": False, "brilho": 80, "espessura": 40, "temperatura": "neutra", "kelvin": 5000},
    "espelho": {"horizontal": False, "vertical": False},
    "grid": "desligado",
    "video": {"largura": 1920, "altura": 1080, "fps": 30, "bitrate_kbps": 5000},
    "orientacao": {"modo": "automatico", "enquadramento": "fit", "rotacao_graus": 0},
    "dim": {"ligado": False, "timer_s": 0},
    "foco": {"modo": "continuo"},
    "dispositivo": {"bateria_pct": 87, "carregando": True, "temperatura_c": 33.5, "conexao": "usb"},
}


@pytest.fixture(scope="module")
def app():
    a = QApplication.instance() or QApplication([])
    a.setStyleSheet(tema.FOLHA_ESTILO)
    return a


def esperar_qt(app, condicao, tempo=8.0):
    limite = time.monotonic() + tempo
    while time.monotonic() < limite:
        app.processEvents()
        if condicao():
            return True
        time.sleep(0.01)
    app.processEvents()
    return condicao()


def comandos_de(painel):
    recebidos = []
    painel.comando.connect(recebidos.append)
    return recebidos


# ----------------------------------------------------------------- painel
def test_painel_reflete_estado_sync(app):
    painel = PainelControles()
    assert not painel.isEnabled()
    painel.aplicar_estado(ESTADO)
    assert painel.isEnabled()
    assert painel.lista_cameras.count() == 5
    assert painel.lista_cameras.currentItem().data(Qt.ItemDataRole.UserRole) == "tras_principal"
    assert painel.slider_flash.slider.maximum() == 5 and painel.slider_flash.slider.value() == 2
    assert painel.combo_resolucao.currentData() == "1920x1080"
    assert painel.combo_fps.currentData() == 30 and painel.combo_bitrate.currentData() == 5000
    assert painel.botoes_temperatura["neutra"].isChecked()
    assert painel.btn_af.isChecked() and not painel.btn_travar.isChecked()
    # câmera sem flash desabilita o controle
    painel.aplicar_estado({**ESTADO, "camera_ativa": "frontal_aberta", "flash": {"ligado": False, "nivel": 1, "maximo": 0},
                           "video": {"largura": 1280, "altura": 720, "fps": 30, "bitrate_kbps": 5000}})
    assert not painel.btn_flash.isEnabled()
    assert painel.combo_resolucao.count() == 1


def test_painel_envia_comandos_e_nao_assume_estado_otimista(app):
    painel = PainelControles()
    painel.aplicar_estado(ESTADO)
    cmds = comandos_de(painel)

    painel.btn_flash.click()
    assert cmds[-1] == {"tipo": "config_flash", "ligado": True}
    assert not painel.btn_flash.isChecked()  # só muda quando o estado_sync confirmar

    painel.btn_ring.click()
    assert cmds[-1] == {"tipo": "config_ring_light", "ligado": True}
    painel.botoes_temperatura["quente"].click()
    assert cmds[-1] == {"tipo": "config_ring_light", "temperatura": "quente"}
    assert painel.botoes_temperatura["neutra"].isChecked()

    painel.lista_cameras.itemClicked.emit(painel.lista_cameras.item(3))
    assert cmds[-1] == {"tipo": "trocar_camera", "camera_id": "frontal_aberta"}
    painel.lista_cameras.itemClicked.emit(painel.lista_cameras.item(1))  # já ativa: nada a enviar
    assert cmds[-1]["tipo"] == "trocar_camera" and cmds[-1]["camera_id"] == "frontal_aberta"

    painel.combo_resolucao.setCurrentIndex(0)
    painel.combo_resolucao.activated.emit(0)
    assert cmds[-1] == {"tipo": "config_video", "largura": 1280, "altura": 720}
    painel.combo_fps.activated.emit(2)
    assert cmds[-1] == {"tipo": "config_video", "fps": 60}
    painel.combo_bitrate.activated.emit(3)
    assert cmds[-1] == {"tipo": "config_video", "bitrate_kbps": 18000}
    painel.combo_orientacao.activated.emit(2)
    assert cmds[-1] == {"tipo": "config_orientacao", "modo": "retrato"}
    painel.combo_enquadramento.activated.emit(1)
    assert cmds[-1] == {"tipo": "config_orientacao", "enquadramento": "fill"}

    painel.btn_travar.click()
    assert cmds[-1] == {"tipo": "foco_travar", "travar": True}
    painel.btn_af.click()
    assert cmds[-1] == {"tipo": "foco_auto"}


def test_slider_flash_envia_so_por_acao_do_usuario_com_debounce(app):
    painel = PainelControles()
    painel.aplicar_estado(ESTADO)
    cmds = comandos_de(painel)
    painel.aplicar_estado({**ESTADO, "flash": {"ligado": True, "nivel": 4, "maximo": 5}})
    esperar_qt(app, lambda: False, 0.2)
    assert cmds == []  # sincronização não gera comando
    for v in (3, 4, 5):  # arrastar: rajada vira um único comando
        painel.slider_flash.slider.setValue(v)
    assert esperar_qt(app, lambda: len(cmds) >= 1)
    esperar_qt(app, lambda: False, 0.2)
    assert cmds == [{"tipo": "config_flash", "nivel": 5}]


def test_atalhos_de_acao_do_painel(app):
    painel = PainelControles()
    painel.aplicar_estado(ESTADO)
    cmds = comandos_de(painel)
    painel.inverter_camera()
    painel.alternar_espelho("horizontal")
    painel.alternar_grid()
    painel.alternar_dim()
    assert cmds == [
        {"tipo": "inverter_camera"},
        {"tipo": "alternar_espelho", "eixo": "horizontal"},
        {"tipo": "alternar_grid"},
        {"tipo": "config_dim", "ligado": True},
    ]


def test_status_captura_com_caminho_longo_nao_estoura_o_painel(app):
    painel = PainelCaptura()
    largura_base = painel.minimumSizeHint().width()
    caminho = r"C:\Users\giuli\Pictures\CelCamPro\CelCamPro_20261220_193918_com_nome_muito_longo.png"
    texto = f"Foto salva: {caminho.rsplit(chr(92), 1)[-1]}"
    painel.definir_status(texto, caminho)
    assert painel.minimumSizeHint().width() <= largura_base
    assert painel.lbl_status.toolTip() == caminho
    assert painel.lbl_status.text() == texto
    painel.definir_status(caminho)  # assinatura antiga: tooltip recebe o próprio texto
    assert painel.minimumSizeHint().width() <= largura_base
    assert painel.lbl_status.toolTip() == caminho


def _grupos_ia_visiveis(painel):
    nomes = ("desfoque", "imagem", "cor", "chroma", "framing")
    return {n for n in nomes if not getattr(painel, f"grupo_ia_{n}").isHidden()}


def _escolher_ia(combo, dado):
    """Simula a escolha do usuário (``activated``)."""
    indice = combo.findData(dado)
    combo.setCurrentIndex(indice)
    combo.activated.emit(indice)


def test_card_de_efeitos_ia_mostra_so_os_subcontroles_do_modo(app):
    painel = PainelControles()
    assert _grupos_ia_visiveis(painel) == set()
    assert painel.lbl_ia_status.isHidden() and painel.btn_ia_baixar.isHidden()
    emitidos = []
    painel.efeitos_ia_alterados.connect(emitidos.append)
    esperado = {
        "desfoque": {"desfoque"},
        "imagem": {"imagem"},
        "cor": {"cor"},
        "chroma": {"imagem", "cor", "chroma"},
        "desligado": set(),
    }
    for modo, grupos in esperado.items():
        _escolher_ia(painel.combo_ia_fundo, modo)
        assert emitidos[-1]["fundo_modo"] == modo
        assert _grupos_ia_visiveis(painel) == grupos

    painel.chk_auto_framing.setChecked(True)
    assert emitidos[-1]["auto_framing"] is True and _grupos_ia_visiveis(painel) == {"framing"}
    painel.slider_ia_zoom.slider.setValue(15)
    assert painel.slider_ia_zoom.valor.text() == "1.5x"
    assert esperar_qt(app, lambda: emitidos[-1]["auto_framing_zoom_max"] == 1.5)
    _escolher_ia(painel.combo_ia_velocidade, "lenta")
    assert emitidos[-1]["auto_framing_suavidade"] == "lenta"
    painel.chk_auto_framing.setChecked(False)
    assert _grupos_ia_visiveis(painel) == set()


def test_efeitos_ia_refletidos_sem_emitir_e_dialogos(app, monkeypatch):
    from PySide6.QtGui import QColor

    from celcam.ui import painel_controles as modulo

    painel = PainelControles()
    painel.setEnabled(True)  # desabilitado até o 1º estado_sync: click() não faria nada
    emitidos = []
    painel.efeitos_ia_alterados.connect(emitidos.append)
    painel.slider_ia_tolerancia.slider.setValue(90)  # ajuste pendente, descartado pelo perfil
    painel.definir_efeitos_ia(
        {"fundo_modo": "chroma", "chroma_cor": "#102030", "chroma_tolerancia": 40, "auto_framing": True,
         "auto_framing_zoom_max": 2.5, "fundo_imagem": "/a/b/sala.png"}
    )
    esperar_qt(app, lambda: False, 0.2)
    assert emitidos == []
    assert painel.slider_ia_tolerancia.slider.value() == 40 and painel.slider_ia_zoom.slider.value() == 25
    assert painel.combo_ia_chroma.currentData() == "personalizada"
    assert painel.lbl_ia_imagem.text() == "sala.png" and painel.lbl_ia_imagem.toolTip() == "/a/b/sala.png"

    monkeypatch.setattr(modulo.QFileDialog, "getOpenFileName", lambda *a: ("", ""))
    monkeypatch.setattr(modulo.QColorDialog, "getColor", lambda *a: QColor())  # inválida = cancelado
    painel.btn_ia_imagem.click()
    painel.btn_ia_cor.click()
    _escolher_ia(painel.combo_ia_chroma, "#0047bb")
    assert emitidos[-1]["chroma_cor"] == "#0047bb"
    emitidos.clear()
    _escolher_ia(painel.combo_ia_chroma, "personalizada")
    assert emitidos == [] and painel.combo_ia_chroma.currentData() == "#0047bb"

    monkeypatch.setattr(modulo.QFileDialog, "getOpenFileName", lambda *a: ("/c/praia.jpg", ""))
    monkeypatch.setattr(modulo.QColorDialog, "getColor", lambda *a: QColor("#aabbcc"))
    painel.btn_ia_imagem.click()
    assert emitidos[-1]["fundo_imagem"] == "/c/praia.jpg"
    painel.btn_ia_cor.click()
    assert emitidos[-1]["fundo_cor"] == "#aabbcc" and "#aabbcc" in painel.btn_ia_cor.text()
    painel.btn_ia_limpar.click()
    assert emitidos[-1]["fundo_imagem"] == "" and painel.lbl_ia_imagem.toolTip() == ""


def test_card_de_efeitos_ia_nao_estoura_o_painel(app):
    # a largura absoluta depende da fonte (a do offscreen é bem mais larga): compara texto curto x longo
    painel = PainelControles()
    config = {"fundo_modo": "chroma", "auto_framing": True, "fundo_imagem": "/x/a.png"}
    painel.definir_efeitos_ia(config)
    painel.definir_status_ia("Falha", True)
    largura_base = painel.minimumSizeHint().width()

    painel.definir_efeitos_ia({**config, "fundo_imagem": "/x/" + "nome_muito_longo_" * 12 + ".png"})
    painel.definir_status_ia("Falha ao carregar os modelos de IA: " + "x" * 200, True)
    assert not painel.btn_ia_baixar.isHidden()
    assert painel.minimumSizeHint().width() <= largura_base


@pytest.fixture
def fonte_windows(app):
    """Segoe UI, a fonte real do app no Windows (a padrão do offscreen é bem mais larga)."""
    ids = [QFontDatabase.addApplicationFont(f"C:/Windows/Fonts/{nome}.ttf") for nome in ("segoeui", "seguisb")]
    if -1 in ids:
        pytest.skip("Segoe UI indisponível")
    anterior = app.font()
    app.setFont(QFont("Segoe UI"))
    yield
    app.setFont(anterior)
    for i in ids:
        QFontDatabase.removeApplicationFont(i)


def test_card_de_efeitos_ia_cabe_no_painel_lateral(app, fonte_windows):
    painel = PainelControles()
    painel.definir_efeitos_ia(
        {"fundo_modo": "chroma", "auto_framing": True, "fundo_imagem": "/x/" + "nome_muito_longo_" * 12 + ".png"}
    )
    painel.definir_status_ia("Modelos de IA não baixados.", True)
    # 360 px do painel lateral menos a margem direita e a barra de rolagem
    barra = app.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent)
    card = painel.chk_auto_framing.parentWidget()
    assert card.minimumSizeHint().width() <= 360 - tema.ESPACO_M - barra, painel.chk_auto_framing.minimumSizeHint()


def test_painel_controles_em_ingles_cabe_no_painel_lateral(app, fonte_windows):
    from celcam import i18n

    i18n.definir_idioma("en")
    try:
        conexao, captura, controles = PainelConexao(), PainelCaptura(), PainelControles()
        assert conexao.btn_usb.text() == "Connect via USB"
        assert conexao.lbl_estado.text() == "Disconnected"
        assert captura.btn_gravar.text() == "Record"
        assert controles.btn_inverter.text() == "Switch camera (C)"
        assert controles.btn_grid.text() == "Grid (G): Off"
        assert controles.btn_protecao_termica.text() == "Thermal protection"
        # 360 px do painel lateral menos a margem direita e a barra de rolagem
        barra = app.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent)
        for painel in (conexao, captura, controles):
            assert painel.minimumSizeHint().width() <= 360 - tema.ESPACO_M - barra, type(painel).__name__
    finally:
        i18n.definir_idioma("pt_BR")
    assert PainelConexao().btn_usb.text() == "Conectar via USB"


def test_painel_controles_em_espanhol_cabe_no_painel_lateral(app, fonte_windows):
    from celcam import i18n

    i18n.definir_idioma("es")
    try:
        conexao, captura, controles = PainelConexao(), PainelCaptura(), PainelControles()
        assert conexao.btn_usb.text() == "Conectar por USB"
        assert conexao.lbl_estado.text() == "Desconectado"
        assert captura.btn_gravar.text() == "Grabar"
        assert controles.btn_inverter.text() == "Cambiar cámara (C)"
        assert controles.btn_grid.text() == "Cuadrícula (G): Apagado"
        assert controles.btn_protecao_termica.text() == "Protección térmica"
        # 360 px do painel lateral menos a margem direita e a barra de rolagem
        barra = app.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent)
        for painel in (conexao, captura, controles):
            assert painel.minimumSizeHint().width() <= 360 - tema.ESPACO_M - barra, type(painel).__name__
    finally:
        i18n.definir_idioma("pt_BR")


@pytest.mark.parametrize("idioma", ["pt_BR", "en", "es"])
def test_card_multicamera_cabe_no_painel_lateral(app, fonte_windows, idioma):
    from celcam import i18n
    from celcam.ui.painel_multicam import PainelMulticam
    from celcam.video.multicam import MODO_PIP, ConfigMulticam

    i18n.definir_idioma(idioma)
    try:
        painel = PainelMulticam()
        painel.definir_cameras([("cam1", "cam1 (principal)"), ("cam2", "cam2 · 192.168.100.100")], "cam2")
        painel.definir_config(ConfigMulticam(modo=MODO_PIP))  # todos os controles visíveis
        painel.definir_status("cam2: PIN ausente ou incorreto. Informe o PIN e adicione de novo.")
        barra = app.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent)
        largura = painel.minimumSizeHint().width()
        assert largura <= 360 - tema.ESPACO_M - barra, largura
    finally:
        i18n.definir_idioma("pt_BR")


def test_painel_conexao_ip_manual_valido_e_invalido(app):
    painel = PainelConexao()
    dispositivos = []
    painel.conectar_wifi.connect(dispositivos.append)
    painel.campo_ip.setText("192.168.0.10")
    painel.btn_ip.click()
    assert dispositivos[0].host == "192.168.0.10" and dispositivos[0].porta_controle == 5545
    painel.campo_ip.setText("ip inválido!")
    painel.btn_ip.click()
    assert len(dispositivos) == 1 and not painel.lbl_ip_erro.isHidden()


# ---------------------------------------------------------------- preview
def _qimage(largura=1920, altura=1080):
    img = QImage(largura, altura, QImage.Format.Format_RGB888)
    img.fill(0x303030)
    return img


def test_preview_clique_vira_foco_normalizado_e_direito_volta_ao_af(app):
    prev = PreviewWidget()
    prev.resize(1000, 1000)  # letterbox vertical (canvas 16:9)
    prev.definir_imagem(_qimage(), 1920, 1080)
    focos, autos = [], []
    prev.foco_solicitado.connect(lambda x, y: focos.append((x, y)))
    prev.foco_auto_solicitado.connect(lambda: autos.append(1))

    QTest.mouseClick(prev, Qt.MouseButton.LeftButton, pos=QPoint(500, 500))
    assert focos[-1] == pytest.approx((0.5, 0.5), abs=0.002)
    QTest.mouseClick(prev, Qt.MouseButton.LeftButton, pos=QPoint(100, 50))  # barra preta: ignorado
    assert len(focos) == 1
    QTest.mouseClick(prev, Qt.MouseButton.RightButton, pos=QPoint(500, 500))
    assert autos == [1]
    assert prev.mapear(250, 500 - 562.5 * 0.25) == pytest.approx((0.25, 0.25), abs=1e-6)


def test_preview_grid_e_anel_pintam_sem_erro(app):
    prev = PreviewWidget()
    prev.resize(640, 360)
    prev.definir_imagem(_qimage(), 1920, 1080)
    sem_grid = prev.grab().toImage()
    prev.definir_grid("mira_tercos")
    assert prev.grid == "mira_tercos"
    com_grid = prev.grab().toImage()
    assert sem_grid != com_grid  # o grid existe no preview
    prev.mostrar_anel(0.3, 0.6, "iniciado")
    prev.grab()
    prev.limpar_imagem("Sem sinal de vídeo")
    prev.grab()
    assert not prev.tem_imagem


# ---------------------------------------------------------------- telemetria
def test_textos_da_ui_em_ingles_e_preview_avaliado_na_pintura(app):
    from celcam import i18n
    from celcam.atualizacao import atualizador as upd
    from celcam.ui.painel_atualizacao import PainelAtualizacao

    i18n.definir_idioma("en")
    try:
        preview = PreviewWidget()
        assert preview._mensagem is None  # padrão só é traduzido na pintura
        painel = PainelAtualizacao("1.9.0")
        assert painel.btn_verificar.text() == "Check for updates"
        assert painel.lbl_versao.text() == "Version 1.9.0"
        painel.aplicar_evento(upd.EventoAtualizacao(upd.VERIFICANDO))
        assert painel.lbl_status.text() == "Checking for updates…"
        assert formatar_telemetria(30.0, 20.0, 4000.0, None)["fps"] == "FPS  30.0"
        assert formatar_telemetria(30.0, 20.0, 4000.0, None)["latencia"] == "Latency   20 ms"
    finally:
        i18n.definir_idioma("pt_BR")
    assert formatar_telemetria(30.0, 20.0, 4000.0, None)["latencia"] == "Latência   20 ms"


def test_janela_troca_idioma_pelo_submenu_e_persiste(app, tmp_path):
    from celcam import i18n

    perfis = RepositorioPerfis(tmp_path)
    try:
        janela = JanelaPrincipal(usar_webcam=False, iniciar_servicos=False, perfis=perfis)
        menu_opcoes = next(a.menu() for a in janela.menuBar().actions() if a.text() == "Opções")
        submenu = next(a.menu() for a in menu_opcoes.actions() if a.text() == "Idioma")
        acoes = {a.text(): a for a in submenu.actions()}
        assert set(acoes) == {"Automático", "Português (Brasil)", "English", "Español"}
        assert acoes["Automático"].isChecked()
        acoes["English"].trigger()
        assert perfis.idioma() == "en"
        assert i18n.idioma_atual() == "en"
        assert "Restart the app" in janela.statusBar().currentMessage()
        janela.close()
    finally:
        i18n.definir_idioma("pt_BR")
        perfis.definir_idioma("auto")


def test_formatar_telemetria():
    t = formatar_telemetria(29.8, 12.4, 4870.0, ESTADO)
    assert t["fps"].strip() == "FPS  29.8" and "12 ms" in t["latencia"] and "4.9 Mbps" in t["bitrate"]
    assert t["conexao"] == "USB" and "87%" in t["bateria"] and "carregando" in t["bateria"]
    assert "33.5 °C" in t["temperatura"] and t["resolucao"] == "1920x1080"
    vazio = formatar_telemetria(None, None, None, None)
    assert "—" in vazio["fps"] and vazio["conexao"] == "—"


# ------------------------------------------------- janela + celular falso
def _gerar_stream_h264(largura=320, altura=180, quadros=40):
    ctx = av.CodecContext.create("libx264", "w")
    ctx.width, ctx.height = largura, altura
    ctx.pix_fmt = "yuv420p"
    ctx.framerate = 30
    ctx.time_base = Fraction(1, 30)
    ctx.options = {"profile": "baseline", "preset": "ultrafast", "tune": "zerolatency", "g": "10", "bf": "0"}
    pacotes = []
    for i in range(quadros):
        img = np.full((altura, largura, 3), (40 + i, 100, 180), dtype=np.uint8)
        q = av.VideoFrame.from_ndarray(img, format="rgb24").reformat(format="yuv420p")
        q.pts = i
        pacotes += [bytes(x) for x in ctx.encode(q)]
    return pacotes


class CelularFalso:
    """Servidor com estado_sync e stream H.264 real; registra os comandos recebidos."""

    def __init__(self):
        self.srv_c, self.srv_v = self._escutar(), self._escutar()
        self.porta_controle = self.srv_c.getsockname()[1]
        self.porta_video = self.srv_v.getsockname()[1]
        self.recebido = []
        self._fim = threading.Event()
        self._pacotes = _gerar_stream_h264()
        for alvo in (self._controle, self._video):
            threading.Thread(target=alvo, daemon=True).start()

    @staticmethod
    def _escutar():
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        s.settimeout(0.2)
        return s

    def _controle(self):
        while not self._fim.is_set():
            try:
                c, _ = self.srv_c.accept()
            except (socket.timeout, OSError):
                continue
            c.sendall(p.codificar_mensagem(ESTADO))
            dec = p.DecodificadorLinhas()
            c.settimeout(0.2)
            while not self._fim.is_set():
                try:
                    dados = c.recv(4096)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not dados:
                    break
                for m in dec.alimentar(dados):
                    self.recebido.append(m)
                    if m["tipo"] == "ping":
                        c.sendall(p.codificar_mensagem({"tipo": "pong", "t": m.get("t")}))
                    if m["tipo"] == "foco_ponto":
                        c.sendall(p.codificar_mensagem(
                            {"tipo": "evento_foco", "x": m["x"], "y": m["y"], "origem": "pc", "resultado": "focado"}))

    def _video(self):
        while not self._fim.is_set():
            try:
                v, _ = self.srv_v.accept()
            except (socket.timeout, OSError):
                continue
            try:
                for i, pacote in enumerate(self._pacotes):
                    tipo = p.TipoFrame.IDR if i == 0 else p.TipoFrame.P
                    v.sendall(p.codificar_frame(p.FrameVideo(tipo, i * 33000, 90, pacote)))
                    time.sleep(0.02)
                v.settimeout(5)
                while not self._fim.is_set() and v.recv(1024):
                    pass
            except OSError:
                pass

    def fechar(self):
        self._fim.set()
        self.srv_c.close()
        self.srv_v.close()


class WebcamFalsa:
    def __init__(self):
        self.quadros = []
        self.status = StatusWebcam(EstadoWebcam.ATIVA, backend="falso", dispositivo="Webcam Falsa")

    def reconfigurar(self, largura, altura, fps):
        return self.status

    def parar(self):
        pass

    def enviar(self, imagem):
        self.quadros.append(imagem.copy())
        return True


def test_janela_sem_celular_abre_sem_crash_e_mostra_banner(app):
    janela = JanelaPrincipal(usar_webcam=False, iniciar_servicos=False)
    janela.show()
    app.processEvents()
    assert not janela.painel_controles.isEnabled()
    assert "continuam funcionando" in janela.lbl_banner.text()
    assert not janela.preview.tem_imagem
    assert janela.enviar_comando(p.cmd_ping()) is False
    janela.grab()
    janela.close()


def test_janela_com_webcam_indisponivel_nao_da_crash(app):
    janela = JanelaPrincipal(usar_webcam=True, iniciar_servicos=False)
    janela.webcam._backends = []  # força "nenhum driver", independente da máquina
    janela._iniciar_webcam(30)
    # banner técnico ("indisponível") ou amigável com botão de ativar (Windows com UnityCapture embutido)
    assert esperar_qt(app, lambda: "continuam funcionando" in janela.lbl_banner.text())
    janela.close()


def test_janela_integrada_ao_celular_falso(app):
    celular = CelularFalso()
    janela = JanelaPrincipal(largura_saida=640, altura_saida=360, usar_webcam=False, iniciar_servicos=False)
    webcam = WebcamFalsa()
    janela.webcam = webcam
    janela.resize(1100, 700)
    janela.show()
    try:
        janela.painel_conexao.campo_ip.setText(f"127.0.0.1:{celular.porta_controle}")
        janela._conectar("127.0.0.1", celular.porta_controle, celular.porta_video)
        assert esperar_qt(app, lambda: janela.painel_controles.isEnabled())
        assert janela.painel_controles.lista_cameras.count() == 5
        assert esperar_qt(app, lambda: janela.preview.tem_imagem)
        assert esperar_qt(app, lambda: len(webcam.quadros) >= 3)
        assert webcam.quadros[0].shape == (360, 640, 3)
        assert esperar_qt(app, lambda: "Webcam virtual ativa" in janela.lbl_banner.text())

        # grid só no preview: ligar o grid não altera o frame enviado à webcam virtual
        janela.preview.definir_grid("mira_tercos")
        n = len(webcam.quadros)
        assert esperar_qt(app, lambda: len(webcam.quadros) > n + 1)
        a, b = webcam.quadros[-1].astype(int), webcam.quadros[-2].astype(int)
        assert np.abs(a - b).max() < 40  # frames consecutivos do fundo liso, sem linhas de grid

        # clique no centro do preview: foco_ponto ~ (0.5, 0.5); frame vem rotacionado 90 (retrato)
        prev = janela.preview
        QTest.mouseClick(prev, Qt.MouseButton.LeftButton, pos=QPoint(prev.width() // 2, prev.height() // 2))
        assert esperar_qt(app, lambda: any(m["tipo"] == "foco_ponto" for m in celular.recebido))
        foco = next(m for m in celular.recebido if m["tipo"] == "foco_ponto")
        assert (foco["x"], foco["y"]) == pytest.approx((0.5, 0.5), abs=0.02)

        # atalhos de teclado (C/M/G/D) enviam os comandos do protocolo
        janela.activateWindow()
        janela.painel_controles.lista_cameras.clearFocus()
        for tecla in (Qt.Key.Key_C, Qt.Key.Key_M, Qt.Key.Key_G, Qt.Key.Key_D):
            QTest.keyClick(janela, tecla)
        tipos = lambda: [m["tipo"] for m in celular.recebido]  # noqa: E731
        assert esperar_qt(app, lambda: {"inverter_camera", "alternar_espelho", "alternar_grid", "config_dim"} <= set(tipos()))

        assert "USB" in janela._lbls["conexao"].text()
    finally:
        janela.close()
        celular.fechar()


def test_banner_termico_e_toggle_da_protecao(app):
    from celcam.ui.janela_principal import formatar_alerta_termico

    def estado(alerta, protecao=True):
        return {"dispositivo": {"temperatura_c": 46.0, "alerta_termico": alerta, "protecao_termica": protecao}}

    assert formatar_alerta_termico(None) == ("", "ok")
    assert formatar_alerta_termico(estado("normal"))[0] == ""
    texto, nivel = formatar_alerta_termico(estado("quente"))
    assert nivel == "aviso" and "46.0 °C" in texto
    texto, nivel = formatar_alerta_termico(estado("critico"))
    assert nivel == "critico" and "proteção térmica ativa" in texto
    assert "desligada" in formatar_alerta_termico(estado("critico", False))[0]

    painel = PainelControles()
    comandos = []
    painel.comando.connect(comandos.append)
    painel.aplicar_estado({**ESTADO, "dispositivo": {"alerta_termico": "normal", "protecao_termica": False}})
    assert not painel.btn_protecao_termica.isChecked()
    painel.btn_protecao_termica.click()
    assert comandos[-1] == {"tipo": "config_protecao_termica", "ativa": True}
    assert not painel.btn_protecao_termica.isChecked()  # só reflete o estado real


# ------------------------------------------------- processamento, foco manual, peaking e GPU
def _estado_pro(**extras):
    base = {
        **ESTADO,
        "foco": {"modo": "manual", "distancia_dioptrias": 4.0, "max_dioptrias": 10.0, "suportado_manual": True},
        "processamento": {
            "estabilizacao": "desligada", "estabilizacao_modos": ["desligada", "ois", "eis"],
            "reducao_ruido": "rapida", "reducao_ruido_modos": ["desligada", "rapida", "alta"],
            "hdr": False, "hdr_suportado": True,
        },
    }
    return {**base, **extras}


def test_slider_de_foco_manual_e_lente_fixa(app):
    painel = PainelControles()
    painel.aplicar_estado(_estado_pro())
    cmds = comandos_de(painel)
    slider = painel.slider_foco_manual
    assert slider.isEnabled() and slider.slider.maximum() == 100 and slider.slider.value() == 40
    assert slider.valor.text() == "25 cm" and painel.lbl_foco.text() == "Manual (25 cm)"
    assert not painel.btn_af.isChecked()
    slider.slider.setValue(0)
    assert esperar_qt(app, lambda: len(cmds) == 1)
    assert cmds == [{"tipo": "config_foco_manual", "distancia_dioptrias": 0.0}]

    # máximo fracionário: o arredondamento do slider não pode estourar a faixa da lente
    foco = {"modo": "continuo", "distancia_dioptrias": 0.0, "max_dioptrias": 6.67, "suportado_manual": True}
    painel.aplicar_estado(_estado_pro(foco=foco))
    assert slider.isEnabled()
    slider.slider.setValue(slider.slider.maximum())
    assert esperar_qt(app, lambda: len(cmds) == 2)
    assert cmds[-1]["distancia_dioptrias"] == 6.67

    painel.aplicar_estado(ESTADO)  # lente fixa / servidor antigo
    assert not slider.isEnabled() and painel.lbl_foco.text() == "AF contínuo"


def test_card_de_processamento_nao_e_otimista(app):
    painel = PainelControles()
    painel.aplicar_estado(_estado_pro())
    cmds = comandos_de(painel)
    estab, ruido = painel.combo_estabilizacao, painel.combo_reducao_ruido
    assert [estab.itemText(i) for i in range(estab.count())] == ["Desligada", "Óptica (OIS)", "Eletrônica (EIS)"]
    estab.setCurrentIndex(2)
    estab.activated.emit(2)
    assert cmds[-1] == {"tipo": "config_processamento", "estabilizacao": "eis"}
    assert estab.currentData() == "desligada"
    ruido.setCurrentIndex(2)
    ruido.activated.emit(2)
    assert cmds[-1] == {"tipo": "config_processamento", "reducao_ruido": "alta"}
    assert ruido.currentData() == "rapida"
    painel.btn_hdr.click()
    assert cmds[-1] == {"tipo": "config_processamento", "hdr": True}
    assert not painel.btn_hdr.isChecked()

    limitado = {
        "estabilizacao": "eis", "estabilizacao_modos": ["desligada", "eis"],
        "reducao_ruido": "desligada", "reducao_ruido_modos": ["desligada"], "hdr": False, "hdr_suportado": False,
    }
    painel.aplicar_estado(_estado_pro(processamento=limitado))
    assert estab.count() == 2 and estab.currentData() == "eis" and estab.isEnabled()
    assert not ruido.isEnabled() and not painel.btn_hdr.isEnabled()
    painel.aplicar_estado(ESTADO)  # sem o bloco: tudo desabilitado
    assert not (estab.isEnabled() or ruido.isEnabled() or painel.btn_hdr.isEnabled())


def test_combo_de_codec_e_bitrates_4k(app):
    painel = PainelControles()
    comandos = comandos_de(painel)
    assert [painel.combo_bitrate.itemData(i) for i in range(painel.combo_bitrate.count())][-2:] == [30000, 45000]
    painel.aplicar_estado(ESTADO)  # servidor antigo: só H.264
    assert painel.combo_codec.currentData() == "h264" and not painel.combo_codec.isEnabled()

    video = {**ESTADO["video"], "codec": "hevc", "codecs_suportados": ["h264", "hevc"]}
    painel.aplicar_estado({**ESTADO, "video": video})
    assert painel.combo_codec.currentData() == "hevc" and painel.combo_codec.isEnabled()
    assert painel.combo_codec.currentText() == "HEVC (H.265)" and comandos == []
    painel.combo_codec.activated.emit(0)
    assert comandos[-1] == {"tipo": "config_video", "codec": "h264"}


def test_janela_fallback_h264_envia_comando_e_avisa(app, tmp_path, monkeypatch):
    janela = JanelaPrincipal(usar_webcam=False, iniciar_servicos=False, perfis=RepositorioPerfis(tmp_path))
    try:
        enviados = []
        monkeypatch.setattr(janela, "enviar_comando", lambda c: enviados.append(c) or True)
        janela._conectar("127.0.0.1", 1, 2)
        janela._adaptador.pipeline.decodificador.ao_fallback_h264("falha simulada")
        app.processEvents()
        assert enviados == [{"tipo": "config_video", "codec": "h264"}]
        assert janela.statusBar().currentMessage() == "HEVC indisponível neste PC: alternando para H.264."
    finally:
        janela.close()


def test_janela_focus_peaking_gpu_e_decoder_no_hud(app, tmp_path):
    perfis = RepositorioPerfis(tmp_path / "perfis")
    janela = JanelaPrincipal(usar_webcam=False, iniciar_servicos=False, perfis=perfis)
    try:
        janela._estado = ESTADO
        janela.painel_controles.chk_focus_peaking.setChecked(True)
        assert perfis.focus_peaking(ESTADO)

        assert janela._acao_gpu.isChecked()
        janela._acao_gpu.setChecked(False)
        assert not perfis.decodificacao_gpu()

        janela._conectar("127.0.0.1", 1, 2)  # portas fechadas: só monta o pipeline
        adaptador = janela._adaptador
        assert adaptador.focus_peaking.is_set()
        assert adaptador.pipeline.decodificador._usar_gpu is False
        janela._acao_gpu.setChecked(True)
        assert adaptador.pipeline.decodificador._usar_gpu is True

        janela._conexao_texto = CONECTADO
        janela._acao_hud.setChecked(True)
        janela._atualizar_hud()
        assert any(linha.startswith("Decoder") and "CPU" in linha for linha in janela.preview.hud)
        adaptador.pipeline.decodificador._aceleracao_hw = "d3d11va"
        janela._atualizar_hud()
        assert any("H.264 (d3d11va)" in linha for linha in janela.preview.hud)

        janela.restaurar_padrao()
        assert not adaptador.focus_peaking.is_set()
        assert not janela.painel_controles.chk_focus_peaking.isChecked()
        assert not perfis.focus_peaking(ESTADO)

        perfis.definir_focus_peaking(ESTADO, True)  # primeiro sync reaplica a preferência salva
        janela._tratar_perfil(ESTADO)
        assert adaptador.focus_peaking.is_set() and janela.painel_controles.chk_focus_peaking.isChecked()
    finally:
        janela.close()


# ------------------------------------------------------- cor/LUT e overlays
def _grupos_overlay_visiveis(painel):
    nomes = ("logo", "texto", "moldura_solida", "moldura_imagem")
    return {n for n in nomes if not getattr(painel, f"grupo_{n}").isHidden()}


def test_cards_de_cor_e_overlays_contextuais_sem_eco(app, monkeypatch):
    from PySide6.QtGui import QColor

    from celcam.ui import painel_controles as modulo

    painel = PainelControles()
    painel.setEnabled(True)
    cores, overlays = [], []
    painel.cor_alterada.connect(cores.append)
    painel.overlays_alterados.connect(overlays.append)
    assert painel.grupo_lut.isHidden() and painel.lbl_lut_erro.isHidden()
    assert _grupos_overlay_visiveis(painel) == set()

    painel.slider_brilho.slider.setValue(50)  # pendente: o perfil descarta
    painel.campo_titulo.textEdited.emit("pendente")
    painel.definir_cor({"contraste": -20, "lut_caminho": "/a/b/filme.cube", "lut_intensidade": 70})
    painel.definir_overlays({"logo_ativo": True, "texto_ativo": True, "texto_titulo": "Olá", "moldura_modo": "solida"})
    esperar_qt(app, lambda: False, 0.5)
    assert cores == [] and overlays == []
    assert painel.slider_brilho.slider.value() == 0 and painel.slider_contraste.slider.value() == -20
    assert painel.lbl_lut.text() == "filme.cube" and painel.lbl_lut.toolTip() == "/a/b/filme.cube"
    assert not painel.grupo_lut.isHidden() and painel.slider_lut.slider.value() == 70
    assert painel.campo_titulo.text() == "Olá"
    assert _grupos_overlay_visiveis(painel) == {"logo", "texto", "moldura_solida"}

    _escolher_ia(painel.combo_moldura, "imagem")
    assert overlays[-1]["moldura_modo"] == "imagem"
    assert _grupos_overlay_visiveis(painel) == {"logo", "texto", "moldura_imagem"}

    n = len(overlays)
    for texto in ("S", "Sã", "São"):  # digitação vira uma única emissão
        painel.campo_titulo.setText(texto)
        painel.campo_titulo.textEdited.emit(texto)
    assert len(overlays) == n
    assert esperar_qt(app, lambda: len(overlays) > n)
    esperar_qt(app, lambda: False, 0.4)
    assert len(overlays) == n + 1 and overlays[-1]["texto_titulo"] == "São"

    monkeypatch.setattr(modulo.QFileDialog, "getOpenFileName", lambda *a: ("/c/logo.png", ""))
    monkeypatch.setattr(modulo.QColorDialog, "getColor", lambda *a: QColor("#aabbcc"))
    painel.btn_logo.click()
    assert overlays[-1]["logo_caminho"] == "/c/logo.png" and painel.lbl_logo.text() == "logo.png"
    painel.btn_cor_destaque.click()
    assert overlays[-1]["texto_cor_destaque"] == "#aabbcc"
    painel.btn_lut.click()
    assert cores[-1]["lut_caminho"] == "/c/logo.png"
    painel.btn_lut_limpar.click()
    assert cores[-1]["lut_caminho"] == "" and painel.grupo_lut.isHidden()
    painel.slider_saturacao.slider.setValue(30)
    painel.btn_resetar_cor.click()
    esperar_qt(app, lambda: False, 0.2)
    assert cores[-1]["saturacao"] == 0 and cores[-1]["contraste"] == 0 and painel.slider_saturacao.slider.value() == 0


def test_cards_de_cor_e_overlays_cabem_no_painel_lateral(app, fonte_windows):
    painel = PainelControles()
    longo = "/x/" + "nome_muito_longo_" * 12
    painel.definir_cor({"lut_caminho": longo + ".cube"})
    painel.definir_erro_lut("Não foi possível ler a LUT: " + longo)
    barra = app.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent)
    limite = 360 - tema.ESPACO_M - barra
    assert painel.btn_resetar_cor.parentWidget().minimumSizeHint().width() <= limite
    for modo in ("solida", "imagem"):
        painel.definir_overlays(
            {"logo_ativo": True, "texto_ativo": True, "moldura_modo": modo, "logo_caminho": longo + ".png",
             "moldura_imagem": longo + ".png", "texto_titulo": "t" * 80}
        )
        assert painel.chk_logo.parentWidget().minimumSizeHint().width() <= limite


def test_janela_integra_cor_e_overlays(app, tmp_path):
    perfis = RepositorioPerfis(tmp_path / "perfis")
    janela = JanelaPrincipal(largura_saida=640, altura_saida=360, usar_webcam=False, iniciar_servicos=False,
                             perfis=perfis)
    painel = janela.painel_controles
    try:
        janela._estado = ESTADO
        painel.setEnabled(True)
        painel.slider_brilho.slider.setValue(25)
        assert esperar_qt(app, lambda: janela.efeitos.config_cor.brilho == 25)
        assert perfis.cor_video(ESTADO)["brilho"] == 25

        lut = tmp_path / "ruim.cube"
        lut.write_text("lixo", encoding="utf-8")
        painel._alterar_cor("lut_caminho", str(lut))
        assert not painel.lbl_lut_erro.isHidden()
        painel.btn_lut_limpar.click()
        assert painel.lbl_lut_erro.isHidden()

        painel.chk_texto.setChecked(True)
        painel.campo_titulo.setText("São Paulo — Câmera 1")
        painel.campo_titulo.textEdited.emit("São Paulo — Câmera 1")
        assert esperar_qt(app, lambda: janela.efeitos.config_overlays.texto_visivel)
        camada = janela.efeitos.processador_overlays._camada_texto
        assert camada[0][:4] == ("São Paulo — Câmera 1", "", 640, 360) and camada[1].shape[2] == 4
        assert perfis.overlays(ESTADO)["texto_titulo"] == "São Paulo — Câmera 1"

        janela.restaurar_padrao()
        assert not janela.efeitos.config_cor.ativo and not janela.efeitos.config_overlays.ativo
        assert not painel.chk_texto.isChecked() and painel.slider_brilho.slider.value() == 0
        assert not {"cor_video", "overlays"} & set(perfis.carregar("padrao"))

        perfis.definir_cor_video(ESTADO, {"saturacao": -100})
        perfis.definir_overlays(ESTADO, {"moldura_modo": "solida"})
        janela._perfil_reaplicado = False
        janela._tratar_perfil(ESTADO)  # primeiro sync reaplica o perfil salvo
        assert janela.efeitos.config_cor.saturacao == -100
        assert janela.efeitos.config_overlays.moldura_modo == "solida"
        assert painel.combo_moldura.currentData() == "solida" and painel.slider_saturacao.slider.value() == -100
    finally:
        janela.close()
