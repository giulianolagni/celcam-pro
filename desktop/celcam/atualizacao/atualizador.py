"""Auto-update do CelCam Pro Desktop (Windows) a partir das releases do GitHub.

Somente biblioteca padrão (``urllib``, ``zipfile``, ``hashlib``...). Fluxo:

1. consulta ``releases/latest`` em thread de fundo (timeout ~8 s, **falha silenciosa** offline);
2. se houver versão mais nova: baixa ``CelCamPro-v*-windows-x64.zip`` em ``%TEMP%\\celcam-update``
   reportando progresso e **valida o SHA-256** contra o ``SHA256SUMS.txt`` da release;
3. empacotado (``sys.frozen``): extrai o ZIP e dispara um script PowerShell desanexado (sem janela)
   que espera o PID atual encerrar, substitui os arquivos da pasta do executável, reinicia o
   ``CelCamPro.exe`` e limpa a pasta temporária; o app então se encerra;
4. em modo dev (não-frozen) ou sem permissão de escrita na pasta: apenas notifica com o link da release.

Tudo que toca a rede/processos é injetável (``abrir_url``, ``lancar``) para testes sem rede.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

URL_API_RELEASE_LATEST = "https://api.github.com/repos/giulianolagni/celcam-pro-releases/releases/latest"
URL_PAGINA_RELEASES = "https://github.com/giulianolagni/celcam-pro-releases/releases/latest"
PADRAO_ZIP = "CelCamPro-v*-windows-x64.zip"
NOME_SHA256SUMS = "SHA256SUMS.txt"
NOME_EXECUTAVEL = "CelCamPro.exe"
NOME_PASTA_TEMP = "celcam-update"
TIMEOUT_S = 8.0

# Estados dos eventos emitidos para a UI.
VERIFICANDO = "verificando"
ATUALIZADO = "atualizado"        # já está na versão mais recente
DISPONIVEL = "disponivel"        # há versão nova (início do download ou apenas aviso)
BAIXANDO = "baixando"            # progresso 0..100
VALIDANDO = "validando"
REINICIANDO = "reiniciando"      # script lançado: a UI deve encerrar o app
SOMENTE_AVISO = "somente_aviso"  # modo dev/sem permissão: apenas link da release
ERRO = "erro"                    # só emitido em verificação manual ou falha após o início do download

_CREATE_NO_WINDOW = 0x08000000
_CREATE_NEW_PROCESS_GROUP = 0x00000200


# ------------------------------------------------------------------ versões
_RE_VERSAO = re.compile(r"^[vV]?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:-([0-9A-Za-z.\-]+))?(?:\+[0-9A-Za-z.\-]+)?$")


def analisar_versao(texto: str | None) -> tuple[int, int, int, str | None] | None:
    """Lê ``v1.2.3``, ``1.2``, ``1.2.3-beta+5``; ``None`` se inválida."""
    if not texto:
        return None
    m = _RE_VERSAO.match(texto.strip())
    if not m:
        return None
    maior, menor, correcao, pre = m.groups()
    return int(maior), int(menor or 0), int(correcao or 0), pre


def _chave(v: tuple[int, int, int, str | None]) -> tuple:
    # pré-lançamento (1.1.0-beta) vem antes da versão final (1.1.0)
    return (v[0], v[1], v[2], 1 if v[3] is None else 0, v[3] or "")


def eh_mais_nova(remota: str | None, atual: str | None) -> bool:
    """``True`` somente se as duas são válidas e ``remota`` é estritamente maior."""
    r, a = analisar_versao(remota), analisar_versao(atual)
    if r is None or a is None:
        return False
    return _chave(r) > _chave(a)


# ------------------------------------------------------------------ release
@dataclass(frozen=True)
class ReleaseInfo:
    tag: str
    versao: str
    notas: str
    nome_zip: str
    url_zip: str
    tamanho_zip: int
    url_sha256sums: str | None
    url_pagina: str = URL_PAGINA_RELEASES


def analisar_release(json_texto: str | bytes) -> ReleaseInfo | None:
    """Extrai ``tag_name``, ``body``, asset do ZIP do Windows e ``SHA256SUMS.txt``.

    ``None`` se o JSON for inválido, sem ``tag_name`` ou sem o asset ``CelCamPro-v*-windows-x64.zip``.
    """
    try:
        raiz = json.loads(json_texto)
    except (ValueError, TypeError):
        return None
    if not isinstance(raiz, dict):
        return None
    tag = str(raiz.get("tag_name") or "").strip()
    if not tag:
        return None
    assets = [a for a in (raiz.get("assets") or []) if isinstance(a, dict)]

    def url(a: dict) -> str:
        return str(a.get("browser_download_url") or "").strip()

    def nome(a: dict) -> str:
        return str(a.get("name") or "")

    zip_asset = next((a for a in assets if fnmatch.fnmatchcase(nome(a), PADRAO_ZIP) and url(a)), None)
    if zip_asset is None:
        return None
    sums = next((a for a in assets if nome(a).lower() == NOME_SHA256SUMS.lower() and url(a)), None)
    tamanho = zip_asset.get("size")
    return ReleaseInfo(
        tag=tag,
        versao=tag.lstrip("vV"),
        notas=str(raiz.get("body") or ""),
        nome_zip=nome(zip_asset),
        url_zip=url(zip_asset),
        tamanho_zip=tamanho if isinstance(tamanho, int) else 0,
        url_sha256sums=url(sums) if sums else None,
        url_pagina=str(raiz.get("html_url") or URL_PAGINA_RELEASES),
    )


# ------------------------------------------------------------------ SHA-256
_LINHA_SUMS = re.compile(r"([0-9a-fA-F]{64})\s+\*?(.+)")


def calcular_sha256(caminho: str | os.PathLike) -> str:
    h = hashlib.sha256()
    with open(caminho, "rb") as f:
        for bloco in iter(lambda: f.read(1024 * 1024), b""):
            h.update(bloco)
    return h.hexdigest()


def extrair_hash(sums: str, nome_arquivo: str) -> str | None:
    """Hash (minúsculo) de ``nome_arquivo`` no formato do ``sha256sum``; ``None`` se ausente."""
    for linha in sums.splitlines():
        m = _LINHA_SUMS.fullmatch(linha.strip())
        if m and m.group(2).strip().removeprefix("./") == nome_arquivo:
            return m.group(1).lower()
    return None


def validar_arquivo(caminho: str | os.PathLike, sums: str, nome_arquivo: str) -> bool:
    """``True`` somente se o SHA-256 do arquivo bate com o listado em ``SHA256SUMS.txt``."""
    esperado = extrair_hash(sums, nome_arquivo)
    if esperado is None:
        return False
    return calcular_sha256(caminho) == esperado


# ------------------------------------------------------------------ rede
def _requisicao(url: str) -> urllib.request.Request:
    return urllib.request.Request(
        url, headers={"Accept": "application/vnd.github+json", "User-Agent": "CelCamPro-Desktop-Updater"}
    )


def consultar_release(
    abrir_url: Callable = urllib.request.urlopen, timeout: float = TIMEOUT_S
) -> ReleaseInfo | None:
    """Consulta a última release. **Nunca levanta**: offline/erro/JSON inválido vira ``None``."""
    try:
        with abrir_url(_requisicao(URL_API_RELEASE_LATEST), timeout=timeout) as resp:
            return analisar_release(resp.read())
    except Exception as e:  # noqa: BLE001 - falha silenciosa (offline, rate limit, DNS...)
        log.debug("Verificação de atualização falhou: %s", e)
        return None


def baixar_arquivo(
    url: str,
    destino: Path,
    progresso: Callable[[int], None] | None = None,
    abrir_url: Callable = urllib.request.urlopen,
    timeout: float = TIMEOUT_S,
    tamanho_esperado: int = 0,
) -> Path:
    """Baixa ``url`` em ``destino`` (via ``.part``), chamando ``progresso(0..100)``. Levanta em erro."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    parcial = destino.with_name(destino.name + ".part")
    with abrir_url(_requisicao(url), timeout=timeout) as resp:
        declarado = int(getattr(resp, "headers", {}).get("Content-Length") or 0)
        total = declarado or tamanho_esperado
        lidos, ultimo = 0, -1
        with open(parcial, "wb") as f:
            while True:
                bloco = resp.read(64 * 1024)
                if not bloco:
                    break
                f.write(bloco)
                lidos += len(bloco)
                if progresso and total > 0:
                    pct = min(100, lidos * 100 // total)
                    if pct != ultimo:
                        ultimo = pct
                        progresso(pct)
    if declarado > 0 and lidos != declarado:
        parcial.unlink(missing_ok=True)
        raise OSError(f"Download incompleto ({lidos} de {declarado} bytes).")
    os.replace(parcial, destino)
    if progresso and ultimo != 100:
        progresso(100)
    return destino


# ------------------------------------------------------------------ arquivos
def pasta_temporaria() -> Path:
    return Path(tempfile.gettempdir()) / NOME_PASTA_TEMP


def limpar_residuos(pasta: Path | None = None) -> None:
    """Remove ``%TEMP%\\celcam-update`` (sobras de uma atualização anterior). Nunca levanta."""
    shutil.rmtree(pasta or pasta_temporaria(), ignore_errors=True)


def extrair_zip(zip_path: Path, destino: Path) -> Path:
    """Extrai o ZIP com proteção contra ``..`` (zip-slip) e devolve a pasta que contém ``CelCamPro.exe``."""
    destino.mkdir(parents=True, exist_ok=True)
    raiz_destino = destino.resolve()
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            alvo = (destino / info.filename).resolve()
            if alvo != raiz_destino and raiz_destino not in alvo.parents:
                raise ValueError(f"Entrada insegura no ZIP: {info.filename}")
        z.extractall(destino)
    for candidato in (destino, *sorted(p for p in destino.iterdir() if p.is_dir())):
        if (candidato / NOME_EXECUTAVEL).is_file():
            return candidato
    raise FileNotFoundError(f"{NOME_EXECUTAVEL} não encontrado no pacote de atualização.")


def pasta_gravavel(pasta: Path) -> bool:
    """``True`` se for possível criar arquivos em ``pasta`` (Program Files, por exemplo, não é)."""
    try:
        fd, nome = tempfile.mkstemp(prefix=".celcam-escrita-", dir=pasta)
        os.close(fd)
        os.unlink(nome)
        return True
    except OSError:
        return False


def _ps(texto: str | os.PathLike) -> str:
    """Literal PowerShell entre aspas simples (aspas simples dobradas)."""
    return "'" + str(texto).replace("'", "''") + "'"


def gerar_script_atualizacao(pid: int, origem: Path, destino: Path, pasta_temp: Path, executavel: str = NOME_EXECUTAVEL) -> str:
    """Conteúdo do ``.ps1`` que troca os arquivos *in-place* depois que o app encerrar."""
    return f"""# CelCam Pro - aplica a atualizacao (gerado automaticamente)
$ErrorActionPreference = 'SilentlyContinue'
$pidApp = {int(pid)}
$origem = {_ps(origem)}
$destino = {_ps(destino)}
$temp = {_ps(pasta_temp)}
$exe = Join-Path $destino {_ps(executavel)}

# 1. espera o CelCamPro.exe atual encerrar (ate 90 s)
Wait-Process -Id $pidApp -Timeout 90
Start-Sleep -Milliseconds 500

# 2. substitui os arquivos (algumas tentativas: antivirus/DLL ainda em uso)
for ($i = 0; $i -lt 10; $i++) {{
    robocopy $origem $destino /E /IS /IT /R:2 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -lt 8) {{ break }}
    Start-Sleep -Seconds 1
}}

# 3. reinicia o aplicativo atualizado
if (Test-Path $exe) {{ Start-Process -FilePath $exe -WorkingDirectory $destino }}

# 4. limpa a pasta temporaria (o proprio script pode ficar; o app limpa na proxima abertura)
Start-Sleep -Seconds 3
Remove-Item -LiteralPath $temp -Recurse -Force
"""


def lancar_script_desanexado(caminho_script: Path, lancar: Callable = subprocess.Popen) -> None:
    """Executa o ``.ps1`` oculto (sem janela preta) e desanexado do processo atual."""
    ambiente = {k: v for k, v in os.environ.items() if not k.startswith(("_PYI", "_MEI"))}
    lancar(
        [
            "powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-WindowStyle", "Hidden", "-File", str(caminho_script),
        ],
        # Não usar DETACHED_PROCESS: o powershell.exe encerra sem console. NO_WINDOW + novo grupo basta
        # para sobreviver ao encerramento do app (sem janela preta).
        creationflags=_CREATE_NO_WINDOW | _CREATE_NEW_PROCESS_GROUP,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        env=ambiente,
    )


# ------------------------------------------------------------------ orquestração
@dataclass(frozen=True)
class EventoAtualizacao:
    estado: str
    versao: str = ""
    url: str = ""
    progresso: int = 0
    mensagem: str = ""


class Atualizador:
    """Executa o ciclo verificar -> baixar -> validar -> aplicar em thread de fundo.

    ``ao_evento`` é chamado **da thread de fundo**; a UI deve convertê-lo em sinal Qt.
    """

    def __init__(
        self,
        versao_atual: str,
        ao_evento: Callable[[EventoAtualizacao], None],
        *,
        congelado: bool | None = None,
        abrir_url: Callable = urllib.request.urlopen,
        lancar: Callable = subprocess.Popen,
        pasta_temp: Path | None = None,
        pasta_instalacao: Path | None = None,
        pid: int | None = None,
        timeout: float = TIMEOUT_S,
    ) -> None:
        self.versao_atual = versao_atual
        self._ao_evento = ao_evento
        self._congelado = bool(getattr(sys, "frozen", False)) if congelado is None else congelado
        self._abrir_url = abrir_url
        self._lancar = lancar
        self._pasta_temp = pasta_temp or pasta_temporaria()
        self._pasta_instalacao = pasta_instalacao or Path(os.path.dirname(sys.executable))
        self._pid = pid if pid is not None else os.getpid()
        self._timeout = timeout
        self._thread: threading.Thread | None = None
        self._trava = threading.Lock()

    @property
    def ocupado(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def verificar(self, manual: bool = False) -> bool:
        """Dispara a verificação em thread daemon. ``False`` se já houver uma em andamento."""
        with self._trava:
            if self.ocupado:
                return False
            self._thread = threading.Thread(
                target=self.executar, args=(manual,), name="celcam-atualizacao", daemon=True
            )
            self._thread.start()
            return True

    def _emitir(self, estado: str, **kw) -> None:
        try:
            self._ao_evento(EventoAtualizacao(estado, **kw))
        except Exception:  # noqa: BLE001 - UI nunca pode quebrar a thread
            log.debug("Falha ao notificar a UI", exc_info=True)

    def executar(self, manual: bool = False) -> None:
        """Corpo síncrono (usado pela thread e pelos testes). Nunca levanta."""
        try:
            self._executar(manual)
        except Exception as e:  # noqa: BLE001 - falha silenciosa no automático
            log.warning("Atualização falhou: %s", e)
            if manual:
                self._emitir(ERRO, mensagem="Não foi possível atualizar agora. Tente novamente mais tarde.")

    def _executar(self, manual: bool) -> None:
        if manual:
            self._emitir(VERIFICANDO)
        release = consultar_release(self._abrir_url, self._timeout)
        if release is None:
            if manual:
                self._emitir(ERRO, mensagem="Não foi possível verificar atualizações (sem conexão?).")
            return
        if not eh_mais_nova(release.tag, self.versao_atual):
            limpar_residuos(self._pasta_temp)  # sobras de uma atualização já aplicada
            if manual:
                self._emitir(ATUALIZADO, versao=self.versao_atual)
            return

        if not self._congelado or not pasta_gravavel(self._pasta_instalacao):
            self._emitir(
                SOMENTE_AVISO,
                versao=release.versao,
                url=release.url_pagina,
                mensagem=f"Versão {release.versao} disponível.",
            )
            return

        self._emitir(DISPONIVEL, versao=release.versao, url=release.url_pagina)
        self._baixar_e_aplicar(release)

    def _baixar_e_aplicar(self, release: ReleaseInfo) -> None:
        if not release.url_sha256sums:
            raise ValueError("Release sem SHA256SUMS.txt: atualização recusada.")
        shutil.rmtree(self._pasta_temp, ignore_errors=True)
        self._pasta_temp.mkdir(parents=True, exist_ok=True)
        zip_path = self._pasta_temp / release.nome_zip
        try:
            baixar_arquivo(
                release.url_zip,
                zip_path,
                lambda pct: self._emitir(BAIXANDO, versao=release.versao, progresso=pct),
                self._abrir_url,
                self._timeout,
                release.tamanho_zip,
            )
            self._emitir(VALIDANDO, versao=release.versao)
            with self._abrir_url(_requisicao(release.url_sha256sums), timeout=self._timeout) as resp:
                sums = resp.read().decode("utf-8", errors="replace")
            if not validar_arquivo(zip_path, sums, release.nome_zip):
                raise ValueError("SHA-256 do pacote não confere: download descartado.")
            origem = extrair_zip(zip_path, self._pasta_temp / "pacote")
            script = self._pasta_temp / "aplicar_atualizacao.ps1"
            # UTF-8 com BOM: o PowerShell 5.1 lê caminhos acentuados corretamente.
            script.write_text(
                gerar_script_atualizacao(self._pid, origem, self._pasta_instalacao, self._pasta_temp),
                encoding="utf-8-sig",
            )
            lancar_script_desanexado(script, self._lancar)
        except Exception:
            shutil.rmtree(self._pasta_temp, ignore_errors=True)
            raise
        self._emitir(REINICIANDO, versao=release.versao, mensagem="Reiniciando para concluir a atualização…")
