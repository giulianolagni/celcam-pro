"""Testes do auto-update do Desktop: semver, parser da GitHub API, SHA-256, download, script e fluxo."""

import hashlib
import io
import json
import threading
import zipfile
from pathlib import Path

import pytest

from celcam.atualizacao import atualizador as upd

ZIP_NOME = "CelCamPro-v1.1.0-windows-x64.zip"
URL_ZIP = "https://exemplo.test/CelCamPro-v1.1.0-windows-x64.zip"
URL_SUMS = "https://exemplo.test/SHA256SUMS.txt"


def release_json(tag="v1.1.0", com_zip=True, com_sums=True) -> bytes:
    assets = [{"name": "CelCamPro-v1.1.0-android.apk", "browser_download_url": "https://exemplo.test/a.apk", "size": 5}]
    if com_zip:
        assets.append({"name": ZIP_NOME, "browser_download_url": URL_ZIP, "size": 1234})
    if com_sums:
        assets.append({"name": "SHA256SUMS.txt", "browser_download_url": URL_SUMS, "size": 200})
    return json.dumps({"tag_name": tag, "body": "Novidades", "html_url": "https://github.com/x/y/releases/tag/" + tag,
                       "assets": assets}).encode()


def montar_zip(com_exe=True, prefixo="CelCamPro/", extra=None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        if com_exe:
            z.writestr(prefixo + "CelCamPro.exe", b"MZ-novo")
        z.writestr(prefixo + "_internal/lib.dll", b"dll")
        for nome, dados in (extra or {}).items():
            z.writestr(nome, dados)
    return buf.getvalue()


class RespostaFalsa:
    def __init__(self, dados: bytes, content_length=True):
        self._io = io.BytesIO(dados)
        self.headers = {"Content-Length": str(len(dados))} if content_length else {}

    def read(self, n=-1):
        return self._io.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class RedeFalsa:
    """``abrir_url`` injetável: mapeia URL -> bytes (ou exceção)."""

    def __init__(self, rotas: dict):
        self.rotas = rotas
        self.chamadas: list[str] = []

    def __call__(self, req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else req
        self.chamadas.append(url)
        assert timeout is not None and timeout <= 8.0
        valor = self.rotas[url]
        if isinstance(valor, Exception):
            raise valor
        return RespostaFalsa(valor)


def rede_completa(zip_bytes: bytes, hash_zip: str | None = None, tag="v1.1.0") -> RedeFalsa:
    hash_zip = hash_zip or hashlib.sha256(zip_bytes).hexdigest()
    return RedeFalsa({
        upd.URL_API_RELEASE_LATEST: release_json(tag),
        URL_ZIP: zip_bytes,
        URL_SUMS: f"{hash_zip}  {ZIP_NOME}\n{'0' * 64}  CelCamPro-v1.1.0-android.apk\n".encode(),
    })


# ------------------------------------------------------------------ semver
@pytest.mark.parametrize(
    "remota,atual,esperado",
    [
        ("v1.1.0", "1.0.1", True),
        ("1.0.2", "1.0.1", True),
        ("v1.0.1", "1.0.1", False),
        ("v1.0.0", "1.0.1", False),
        ("v1.10.0", "1.9.9", True),          # comparação numérica, não textual
        ("v2.0.0", "1.99.99", True),
        ("v1.1.0-beta", "1.1.0", False),     # pré-lançamento < final
        ("v1.1.0", "1.1.0-beta", True),
        ("v1.1.0+build7", "1.1.0", False),   # +build é ignorado
        ("lixo", "1.0.0", False),
        (None, "1.0.0", False),
        ("v1.1.0", "", False),
    ],
)
def test_eh_mais_nova(remota, atual, esperado):
    assert upd.eh_mais_nova(remota, atual) is esperado


def test_analisar_versao_aceita_formas_curtas():
    assert upd.analisar_versao("v1.2") == (1, 2, 0, None)
    assert upd.analisar_versao("3") == (3, 0, 0, None)
    assert upd.analisar_versao("1.2.3-rc.1+9") == (1, 2, 3, "rc.1")
    assert upd.analisar_versao("1.a.3") is None


# ------------------------------------------------------------------ parser
def test_parser_release_extrai_zip_windows_e_sums():
    r = upd.analisar_release(release_json())
    assert r is not None
    assert (r.tag, r.versao, r.notas) == ("v1.1.0", "1.1.0", "Novidades")
    assert r.nome_zip == ZIP_NOME and r.url_zip == URL_ZIP and r.tamanho_zip == 1234
    assert r.url_sha256sums == URL_SUMS
    assert r.url_pagina.endswith("/v1.1.0")


def test_parser_release_sem_zip_ou_json_invalido_devolve_none():
    assert upd.analisar_release(release_json(com_zip=False)) is None
    assert upd.analisar_release(b"{nao e json") is None
    assert upd.analisar_release(b"[]") is None
    assert upd.analisar_release(json.dumps({"assets": []})) is None  # sem tag_name


def test_parser_release_sem_sums_mantem_none():
    assert upd.analisar_release(release_json(com_sums=False)).url_sha256sums is None


# ------------------------------------------------------------------ SHA-256
def test_sha256_valido_e_corrompido(tmp_path):
    arq = tmp_path / ZIP_NOME
    arq.write_bytes(b"conteudo")
    h = hashlib.sha256(b"conteudo").hexdigest()
    sums = f"{h.upper()} *{ZIP_NOME}\n{'a' * 64}  outro.zip\n"
    assert upd.calcular_sha256(arq) == h
    assert upd.extrair_hash(sums, ZIP_NOME) == h
    assert upd.validar_arquivo(arq, sums, ZIP_NOME) is True
    arq.write_bytes(b"conteudo adulterado")
    assert upd.validar_arquivo(arq, sums, ZIP_NOME) is False
    assert upd.validar_arquivo(arq, sums, "inexistente.zip") is False  # sem linha no SHA256SUMS


# ------------------------------------------------------------------ consulta / download
def test_consultar_release_offline_falha_em_silencio():
    rede = RedeFalsa({upd.URL_API_RELEASE_LATEST: OSError("sem rede")})
    assert upd.consultar_release(rede, timeout=8.0) is None


def test_consultar_release_ok_envia_user_agent():
    visto = {}

    def abrir(req, timeout=None):
        visto["ua"] = req.get_header("User-agent")
        visto["timeout"] = timeout
        return RespostaFalsa(release_json())

    assert upd.consultar_release(abrir).tag == "v1.1.0"
    assert visto["ua"] and visto["timeout"] == 8.0


def test_baixar_arquivo_reporta_progresso_e_nao_deixa_parcial(tmp_path):
    dados = b"x" * (200 * 1024)
    pcts: list[int] = []
    rede = RedeFalsa({URL_ZIP: dados})
    destino = upd.baixar_arquivo(URL_ZIP, tmp_path / "pkg" / "a.zip", pcts.append, rede)
    assert destino.read_bytes() == dados
    assert pcts == sorted(pcts) and pcts[-1] == 100
    assert not list(tmp_path.rglob("*.part"))


def test_baixar_arquivo_incompleto_levanta(tmp_path):
    class Truncada(RespostaFalsa):
        def __init__(self):
            super().__init__(b"abc")
            self.headers = {"Content-Length": "999"}

    with pytest.raises(OSError):
        upd.baixar_arquivo(URL_ZIP, tmp_path / "a.zip", abrir_url=lambda req, timeout=None: Truncada())
    assert not (tmp_path / "a.zip").exists()


# ------------------------------------------------------------------ ZIP
def test_extrair_zip_acha_pasta_do_executavel(tmp_path):
    zp = tmp_path / "p.zip"
    zp.write_bytes(montar_zip())
    raiz = upd.extrair_zip(zp, tmp_path / "out")
    assert raiz == tmp_path / "out" / "CelCamPro"
    assert (raiz / "CelCamPro.exe").read_bytes() == b"MZ-novo"


def test_extrair_zip_sem_executavel_ou_com_zip_slip_falha(tmp_path):
    (tmp_path / "a.zip").write_bytes(montar_zip(com_exe=False))
    with pytest.raises(FileNotFoundError):
        upd.extrair_zip(tmp_path / "a.zip", tmp_path / "o1")
    (tmp_path / "b.zip").write_bytes(montar_zip(extra={"../fora.txt": b"x"}))
    with pytest.raises(ValueError):
        upd.extrair_zip(tmp_path / "b.zip", tmp_path / "o2")
    assert not (tmp_path / "fora.txt").exists()


# ------------------------------------------------------------------ script in-place
def test_script_aguarda_pid_substitui_reinicia_e_limpa():
    s = upd.gerar_script_atualizacao(
        4321, Path(r"C:\Temp\celcam-update\pacote\CelCamPro"), Path(r"C:\Users\Zé O'Neil\CelCamPro"), Path(r"C:\Temp\celcam-update")
    )
    assert "$pidApp = 4321" in s
    assert s.index("Wait-Process -Id $pidApp") < s.index("robocopy") < s.index("Start-Process") < s.index("Remove-Item")
    assert "'C:\\Users\\Zé O''Neil\\CelCamPro'" in s  # aspas simples escapadas
    assert "'CelCamPro.exe'" in s
    assert "/E /IS /IT" in s and "-Recurse -Force" in s


def test_lancar_script_desanexado_sem_janela(tmp_path):
    chamadas = []
    upd.lancar_script_desanexado(tmp_path / "x.ps1", lambda cmd, **kw: chamadas.append((cmd, kw)))
    cmd, kw = chamadas[0]
    assert cmd[0] == "powershell.exe" and "Hidden" in cmd and cmd[-1].endswith("x.ps1")
    flags = kw["creationflags"]
    assert flags & 0x08000000 and flags & 0x00000200  # CREATE_NO_WINDOW | NEW_PROCESS_GROUP
    assert not flags & 0x00000008  # DETACHED_PROCESS faz o powershell.exe morrer sem console


# ------------------------------------------------------------------ fluxo completo
class Coletor:
    def __init__(self):
        self.eventos: list[upd.EventoAtualizacao] = []

    def __call__(self, ev):
        self.eventos.append(ev)

    @property
    def estados(self):
        return [e.estado for e in self.eventos]


def criar(tmp_path, rede, versao="1.0.1", congelado=True, lancar=None):
    col = Coletor()
    inst = tmp_path / "instalado"
    inst.mkdir(exist_ok=True)
    lanc = []
    atu = upd.Atualizador(
        versao, col, congelado=congelado, abrir_url=rede, lancar=lancar or (lambda c, **k: lanc.append((c, k))),
        pasta_temp=tmp_path / "temp" / "celcam-update", pasta_instalacao=inst, pid=999,
    )
    return atu, col, lanc, inst


def test_fluxo_frozen_baixa_valida_gera_script_e_pede_reinicio(tmp_path):
    atu, col, lanc, inst = criar(tmp_path, rede_completa(montar_zip()))
    atu.executar(manual=False)
    assert col.estados[0] == upd.DISPONIVEL
    assert upd.BAIXANDO in col.estados and upd.VALIDANDO in col.estados
    assert col.estados[-1] == upd.REINICIANDO
    assert [e.progresso for e in col.eventos if e.estado == upd.BAIXANDO][-1] == 100
    script = tmp_path / "temp" / "celcam-update" / "aplicar_atualizacao.ps1"
    texto = script.read_text(encoding="utf-8-sig")
    assert "$pidApp = 999" in texto and str(inst) in texto
    assert len(lanc) == 1 and str(script) in lanc[0][0]


def test_fluxo_hash_adulterado_descarta_sem_lancar_script(tmp_path):
    atu, col, lanc, _ = criar(tmp_path, rede_completa(montar_zip(), hash_zip="f" * 64))
    atu.executar(manual=False)
    assert upd.REINICIANDO not in col.estados and lanc == []
    assert upd.ERRO not in col.estados            # automático: falha silenciosa
    assert not (tmp_path / "temp" / "celcam-update").exists()  # limpou o download recusado
    atu2, col2, lanc2, _ = criar(tmp_path, rede_completa(montar_zip(), hash_zip="f" * 64))
    atu2.executar(manual=True)
    assert col2.estados[-1] == upd.ERRO and lanc2 == []


def test_fluxo_release_sem_sha256sums_e_recusada(tmp_path):
    rede = RedeFalsa({upd.URL_API_RELEASE_LATEST: release_json(com_sums=False), URL_ZIP: montar_zip()})
    atu, col, lanc, _ = criar(tmp_path, rede)
    atu.executar(manual=True)
    assert lanc == [] and col.estados[-1] == upd.ERRO
    assert URL_ZIP not in rede.chamadas  # nem baixa sem como validar


def test_fluxo_modo_dev_apenas_notifica_com_link(tmp_path):
    rede = rede_completa(montar_zip())
    atu, col, lanc, _ = criar(tmp_path, rede, congelado=False)
    atu.executar(manual=False)
    assert col.estados == [upd.SOMENTE_AVISO]
    assert col.eventos[0].url.endswith("/v1.1.0") and col.eventos[0].versao == "1.1.0"
    assert lanc == [] and URL_ZIP not in rede.chamadas


def test_fluxo_sem_permissao_de_escrita_apenas_notifica(tmp_path, monkeypatch):
    monkeypatch.setattr(upd, "pasta_gravavel", lambda p: False)
    atu, col, lanc, _ = criar(tmp_path, rede_completa(montar_zip()))
    atu.executar()
    assert col.estados == [upd.SOMENTE_AVISO] and lanc == []


def test_fluxo_ja_atualizado_manual_avisa_e_automatico_fica_mudo(tmp_path):
    atu, col, _, _ = criar(tmp_path, rede_completa(montar_zip()), versao="1.1.0")
    atu.executar(manual=False)
    assert col.eventos == []
    atu.executar(manual=True)
    assert col.estados == [upd.VERIFICANDO, upd.ATUALIZADO]


def test_fluxo_offline_silencioso_no_automatico_e_erro_amigavel_no_manual(tmp_path):
    rede = RedeFalsa({upd.URL_API_RELEASE_LATEST: OSError("offline")})
    atu, col, _, _ = criar(tmp_path, rede)
    atu.executar(manual=False)
    assert col.eventos == []
    atu.executar(manual=True)
    assert col.estados == [upd.VERIFICANDO, upd.ERRO]


def test_verificar_em_thread_nao_bloqueia_e_evita_concorrencia(tmp_path):
    liberar, entrou = threading.Event(), threading.Event()

    def rede_lenta(req, timeout=None):
        entrou.set()
        liberar.wait(5)
        return RespostaFalsa(release_json(tag="v1.0.1"))

    atu, col, _, _ = criar(tmp_path, rede_lenta)
    assert atu.verificar(manual=True) is True
    assert entrou.wait(2)
    assert atu.verificar(manual=True) is False   # já em andamento
    liberar.set()
    atu._thread.join(5)
    assert col.estados == [upd.VERIFICANDO, upd.ATUALIZADO]


def test_limpar_residuos_remove_pasta_e_ignora_ausente(tmp_path):
    pasta = tmp_path / "celcam-update"
    (pasta / "pacote").mkdir(parents=True)
    (pasta / "pacote" / "a.txt").write_text("x")
    upd.limpar_residuos(pasta)
    assert not pasta.exists()
    upd.limpar_residuos(pasta)  # não levanta


# ------------------------------------------------------------------ UI (painel + janela)
def test_ui_botao_verificar_mostra_versao_atual_e_reflete_eventos():
    import time

    from PySide6.QtWidgets import QApplication

    from celcam import __version__
    from celcam.ui import tema
    from celcam.ui.janela_principal import JanelaPrincipal

    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(tema.FOLHA_ESTILO)
    pedidos = []

    class AtualizadorFalso:
        def verificar(self, manual=False):
            pedidos.append(manual)
            return True

    janela = JanelaPrincipal(usar_webcam=False, iniciar_servicos=False, atualizador=AtualizadorFalso())
    painel = janela.painel_atualizacao
    assert __version__ in painel.lbl_versao.text()
    assert painel.btn_verificar.text() == "Verificar atualizações"
    painel.btn_verificar.click()
    assert pedidos == [True]

    janela._atualizacao_evento.emit(upd.EventoAtualizacao(upd.BAIXANDO, versao="1.1.0", progresso=42))
    app.processEvents()
    assert painel.barra.isVisibleTo(janela)
    assert painel.barra.value() == 42 and "42%" in painel.lbl_status.text()
    assert not painel.btn_verificar.isEnabled()

    janela._atualizacao_evento.emit(upd.EventoAtualizacao(upd.SOMENTE_AVISO, versao="1.1.0", url="https://x/y"))
    app.processEvents()
    assert 'href="https://x/y"' in painel.lbl_status.text() and painel.btn_verificar.isEnabled()

    janela.show()
    app.processEvents()
    janela._atualizacao_evento.emit(upd.EventoAtualizacao(upd.REINICIANDO, versao="1.1.0"))
    limite = time.monotonic() + 3
    while janela.isVisible() and time.monotonic() < limite:
        app.processEvents()
        time.sleep(0.01)
    assert not janela.isVisible()  # encerra para o script trocar os arquivos
