"""API HTTP local (stdlib) para Stream Deck e automações, com o stream MJPEG para o OBS. Sem Qt.

Endpoints:

- ``GET /api/status``: estado atual do app;
- ``GET /api/acoes``: catálogo de ações pronto para configurar botões;
- ``POST /api/acao`` (``{"acao": "gravar", ...}``) ou ``POST /api/<acao>``;
- ``GET /stream.mjpeg``: vídeo processado.

Os callbacks rodam na thread da requisição, um de cada vez: quem os registra é
responsável por só **agendar** o trabalho na thread da UI.

Segurança: por padrão só escuta em ``127.0.0.1``. Como um site aberto no navegador
também alcança o loopback, o cabeçalho ``Host`` precisa ser local (bloqueia DNS
rebinding) e, sem token configurado, um ``Origin`` de fora é recusado (bloqueia CSRF).
"""

from __future__ import annotations

import hmac
import json
import logging
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

from .. import __version__
from ..video.saida_mjpeg import FPS_PADRAO, ObterQuadro, SaidaMjpeg

log = logging.getLogger(__name__)

PORTA_API = 5548
HOST_PADRAO = "127.0.0.1"
CABECALHO_TOKEN = "X-CelCam-Token"
ROTA_STREAM = "/stream.mjpeg"
_HOSTS_LOCAIS = ("127.0.0.1", "localhost", "::1")
_CORPO_MAXIMO = 64 * 1024

Acao = Callable[[dict], None]


class AcaoIndisponivel(Exception):
    """A ação existe, mas não pode ser executada agora (ex.: gravar sem conexão) → HTTP 409."""


_ACOES_BASE: tuple[tuple[str, str, dict[str, Any], str], ...] = (
    ("gravar", "Iniciar/parar gravação", {}, 'Alterna. Com {"ativo": true|false}, define.'),
    ("foto", "Tirar foto", {}, "Salva o frame atual em PNG."),
    ("mudo", "Mudo do microfone", {}, 'Alterna. Com {"ativo": true|false}, define.'),
    ("multicam", "Próxima câmera", {"alternar": True}, "Troca o ângulo no ar."),
    ("multicam", "Câmera única", {"modo": "unica"}, "Mostra só a câmera ativa."),
    ("multicam", "Picture-in-Picture", {"modo": "pip"}, 'Aceita "posicao", "escala" (0.1 a 0.5) e "borda".'),
    ("multicam", "Lado a lado", {"modo": "lado_a_lado"}, "Duas câmeras lado a lado."),
)


def montar_catalogo(cenas: list[str] | None = None, cameras: list[str] | None = None) -> list[dict[str, Any]]:
    """Catálogo de ações (função pura): fixas, mais uma por cena salva e uma por câmera."""

    def _item(acao: str, nome: str, payload: dict[str, Any], descricao: str) -> dict[str, Any]:
        return {
            "acao": acao,
            "nome": nome,
            "metodo": "POST",
            "rota": f"/api/{acao}",
            "payload": dict(payload),
            "descricao": descricao,
        }

    itens = [_item(*base) for base in _ACOES_BASE]
    itens += [_item("cena", f"Cena: {c}", {"nome": c}, "Aplica a cena salva.") for c in cenas or []]
    itens += [_item("multicam", f"Câmera: {c}", {"camera": c}, "Coloca a câmera no ar.") for c in cameras or []]
    return itens


def _nome_do_host(valor: str) -> str:
    """``localhost:5548`` / ``[::1]:5548`` → nome sem porta."""
    try:
        return urlsplit(f"//{valor}").hostname or ""
    except ValueError:
        return ""


class _Servidor(ThreadingHTTPServer):
    daemon_threads = True
    # No Windows, SO_REUSEADDR deixaria duas instâncias dividirem a porta sem erro.
    allow_reuse_address = sys.platform != "win32"
    api: ServidorApiLocal

    def handle_error(self, request: Any, client_address: Any) -> None:
        log.debug("Conexão com a API encerrada com erro", exc_info=True)


class _Manipulador(BaseHTTPRequestHandler):
    server: _Servidor
    server_version = "CelCamPro"
    sys_version = ""
    timeout = 10  # cliente lento não prende a thread para sempre

    # O padrão escreve em sys.stderr, que é None no .exe sem console (e a URL pode ter o token).
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        pass

    def _responder(self, codigo: int, corpo: dict[str, Any]) -> None:
        dados = json.dumps(corpo, ensure_ascii=False).encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(dados)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(dados)

    def _erro(self, codigo: int, mensagem: str) -> None:
        self._responder(codigo, {"ok": False, "erro": mensagem})

    def _autorizado(self, token_na_url: str = "") -> bool:
        """Valida Host, Origin e token; em caso de recusa já responde."""
        api = self.server.api
        host = self.headers.get("Host")
        if api.host in _HOSTS_LOCAIS and host and _nome_do_host(host) not in _HOSTS_LOCAIS:
            self._erro(403, "host não permitido")
            return False
        if api.token:
            recebido = self.headers.get(CABECALHO_TOKEN) or token_na_url
            if not hmac.compare_digest(recebido.encode("utf-8"), api.token.encode("utf-8")):
                self._erro(401, "token inválido ou ausente")
                return False
            return True
        origem = self.headers.get("Origin")
        if origem is not None:
            try:
                nome = urlsplit(origem).hostname
            except ValueError:
                nome = None
            if nome not in _HOSTS_LOCAIS:
                self._erro(403, "origem não permitida")
                return False
        return True

    def do_GET(self) -> None:  # noqa: N802
        url = urlsplit(self.path)
        api = self.server.api
        # o OBS não envia cabeçalhos próprios: só o stream aceita o token na URL
        token_na_url = parse_qs(url.query).get("token", [""])[0] if url.path == ROTA_STREAM else ""
        if not self._autorizado(token_na_url):
            return
        if url.path == ROTA_STREAM:
            if not api.mjpeg.atender(self):
                self._erro(503, "sem vídeo disponível")
        elif url.path in ("/api/status", "/api/acoes"):
            try:
                corpo = api.status() if url.path == "/api/status" else {"acoes": api.catalogo()}
            except Exception:  # noqa: BLE001
                log.exception("Falha ao montar a resposta da API")
                self._erro(500, "erro interno")
                return
            self._responder(200, corpo)
        else:
            self._erro(404, "rota desconhecida")

    def do_POST(self) -> None:  # noqa: N802
        try:
            tamanho = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            tamanho = -1
        if not 0 <= tamanho <= _CORPO_MAXIMO:
            self._erro(413 if tamanho > _CORPO_MAXIMO else 400, "tamanho de corpo inválido")
            return
        # lê antes de qualquer recusa: fechar com dados pendentes derruba a conexão no Windows
        bruto = self.rfile.read(tamanho)
        if not self._autorizado():
            return
        caminho = urlsplit(self.path).path
        if not caminho.startswith("/api/"):
            self._erro(404, "rota desconhecida")
            return
        try:
            corpo = json.loads(bruto.decode("utf-8")) if bruto.strip() else {}
            if not isinstance(corpo, dict):
                raise ValueError
        except (ValueError, RecursionError):
            self._erro(400, "o corpo deve ser um objeto JSON")
            return
        nome = caminho.removeprefix("/api/")
        if nome == "acao":
            nome = corpo.pop("acao", "")
            if isinstance(corpo.get("payload"), dict):
                corpo = corpo["payload"]
            if not isinstance(nome, str) or not nome:
                self._erro(400, 'informe o campo "acao"')
                return
        codigo, resposta = self.server.api.executar(nome, corpo)
        self._responder(codigo, resposta)


class ServidorApiLocal:
    """Ciclo de vida do servidor. ``iniciar``/``parar`` são chamados pela mesma thread (a da UI)."""

    def __init__(
        self,
        porta: int = PORTA_API,
        host: str = HOST_PADRAO,
        token: str = "",
        obter_status: Callable[[], dict[str, Any]] | None = None,
        acoes: dict[str, Acao] | None = None,
        obter_quadro: ObterQuadro | None = None,
        obter_cenas: Callable[[], list[str]] | None = None,
        obter_cameras: Callable[[], list[str]] | None = None,
        fps_mjpeg: float = FPS_PADRAO,
    ) -> None:
        self.porta_pedida = porta
        self.host = host
        self.token = token or ""
        self._obter_status = obter_status
        self._acoes = dict(acoes or {})
        self._obter_cenas = obter_cenas
        self._obter_cameras = obter_cameras
        self.mjpeg = SaidaMjpeg(obter_quadro or (lambda: None), fps=fps_mjpeg)
        self._trava_acoes = threading.Lock()
        self._servidor: _Servidor | None = None
        self._thread: threading.Thread | None = None

    @property
    def ativo(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def porta(self) -> int:
        """Porta efetiva (útil quando foi pedida a porta 0)."""
        return self._servidor.server_address[1] if self._servidor else self.porta_pedida

    @property
    def url_base(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host}:{self.porta}"

    @property
    def url_stream(self) -> str:
        return self.url_base + ROTA_STREAM

    def iniciar(self) -> bool:
        """``False`` (só registra no log) se a porta não puder ser usada: o app segue sem a API."""
        if self._servidor is not None:
            return True
        try:
            servidor = _Servidor((self.host, self.porta_pedida), _Manipulador)
        except (OSError, OverflowError) as e:
            log.warning("API local indisponível em %s:%s: %s", self.host, self.porta_pedida, e)
            return False
        servidor.api = self
        self.mjpeg.reativar()
        self._servidor = servidor
        self._thread = threading.Thread(
            target=servidor.serve_forever, kwargs={"poll_interval": 0.1}, name="celcam-api", daemon=True
        )
        self._thread.start()
        log.info("API local em %s", self.url_base)
        return True

    def parar(self) -> None:
        servidor, thread = self._servidor, self._thread
        if servidor is None:
            return
        self.mjpeg.parar()
        servidor.shutdown()
        servidor.server_close()
        if thread is not None:
            thread.join(timeout=2.0)
        self._servidor = self._thread = None

    # ------------------------------------------------------------ conteúdo
    def status(self) -> dict[str, Any]:
        dados = dict(self._obter_status()) if self._obter_status else {}
        dados["versao"] = __version__
        dados["url_stream"] = self.url_stream
        return dados

    def catalogo(self) -> list[dict[str, Any]]:
        cenas = self._obter_cenas() if self._obter_cenas else []
        cameras = self._obter_cameras() if self._obter_cameras else []
        return montar_catalogo(cenas, cameras)

    def executar(self, nome: str, payload: dict) -> tuple[int, dict[str, Any]]:
        """Executa o callback de ``nome`` e devolve ``(status HTTP, corpo)``."""
        acao = self._acoes.get(nome)
        if acao is None:
            return 404, {"ok": False, "erro": f"ação desconhecida: {nome}"}
        try:
            with self._trava_acoes:
                acao(payload)
        except ValueError as e:
            return 400, {"ok": False, "erro": str(e)}
        except AcaoIndisponivel as e:
            return 409, {"ok": False, "erro": str(e)}
        except Exception:  # noqa: BLE001 - ação nunca derruba o servidor
            log.exception("Falha ao executar a ação %s", nome)
            return 500, {"ok": False, "erro": "erro interno"}
        return 202, {"ok": True, "acao": nome}
