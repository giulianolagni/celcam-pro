"""Ponto de entrada do CelCam Pro Desktop (``python -m celcam``)."""

from __future__ import annotations

import argparse
import logging
import sys

from .rede.descoberta import EnderecoInvalido, interpretar_endereco_manual

PORTA_API = 5548  # a mesma de rede.api_local, que só é importada junto com o Qt


def _resolucao(texto: str) -> tuple[int, int]:
    try:
        larg, alt = (int(v) for v in texto.lower().split("x"))
        if larg <= 0 or alt <= 0:
            raise ValueError
    except ValueError:
        raise argparse.ArgumentTypeError("use o formato LARGURAxALTURA, ex.: 1920x1080") from None
    return larg, alt


def _porta(texto: str) -> int:
    if not texto.isdigit() or not 0 < int(texto) < 65536:
        raise argparse.ArgumentTypeError("a porta deve ser um número de 1 a 65535")
    return int(texto)


def _fps(texto: str) -> float:
    try:
        fps = float(texto)
    except ValueError:
        fps = 0.0
    if not 0 < fps <= 60:  # também recusa nan e inf
        raise argparse.ArgumentTypeError("o FPS deve ser um número maior que 0 e até 60")
    return fps


def criar_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="celcam", description="CelCam Pro: webcam profissional com celular Android")
    p.add_argument("--conectar", metavar="HOST[:PORTA]", help="conecta direto a este IP/host ao abrir (ex.: simulador)")
    p.add_argument("--saida", type=_resolucao, default=(1920, 1080), metavar="LxA", help="resolução da webcam virtual")
    p.add_argument("--sem-webcam", action="store_true", help="não abre a webcam virtual (apenas preview)")
    p.add_argument("--sem-atualizacao", action="store_true", help="não verifica atualizações ao abrir")
    p.add_argument("--sem-servicos", action="store_true", help="não inicia ADB nem descoberta mDNS")
    p.add_argument("--fechar-apos", type=float, metavar="S", help="fecha sozinho após S segundos (testes)")
    p.add_argument("--minimizado", action="store_true", help="abre escondido na bandeja (usado por Iniciar com o Windows)")
    p.add_argument("--porta-api", type=_porta, default=PORTA_API, metavar="P", help="porta da API local e do stream MJPEG")
    p.add_argument("--token-api", default="", metavar="TOKEN", help="exige o cabeçalho X-CelCam-Token na API local")
    p.add_argument("--sem-api", action="store_true", help="não abre a API local nem o stream MJPEG")
    p.add_argument("--fps-mjpeg", type=_fps, default=30.0, metavar="F", help="limite de FPS do stream MJPEG (até 60)")
    p.add_argument("--verboso", action="store_true", help="logs detalhados")
    return p


def main(argv: list[str] | None = None) -> int:
    args = criar_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verboso else logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    destino = None
    if args.conectar:
        try:
            destino = interpretar_endereco_manual(args.conectar)
        except EnderecoInvalido as e:
            print(f"celcam: {e}", file=sys.stderr)
            return 2

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from . import i18n
    from .perfil import RepositorioPerfis
    from .ui import tema
    from .ui.janela_principal import JanelaPrincipal

    i18n.aplicar_idioma_inicial(RepositorioPerfis().idioma())  # antes de criar a interface
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("CelCam Pro")
    app.setQuitOnLastWindowClosed(True)  # o X encerra de vez; a bandeja só recebe a janela minimizada
    app.setStyleSheet(tema.FOLHA_ESTILO)
    janela = JanelaPrincipal(
        largura_saida=args.saida[0],
        altura_saida=args.saida[1],
        usar_webcam=not args.sem_webcam,
        iniciar_servicos=not args.sem_servicos,
        verificar_atualizacao=not args.sem_atualizacao,
        porta_api=None if args.sem_api else args.porta_api,
        token_api=args.token_api,
        fps_mjpeg=args.fps_mjpeg,
    )
    if args.minimizado:
        janela.iniciar_minimizado()  # sem janela na frente: fica só na bandeja (se houver)
    else:
        janela.show()
    if destino is not None:
        janela.conectar_host(destino.host, destino.porta_controle)
    else:
        janela.reconectar_automatico()  # respeita a opção "Conectar automaticamente ao abrir"
    if args.fechar_apos is not None:
        QTimer.singleShot(int(args.fechar_apos * 1000), janela.close)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
