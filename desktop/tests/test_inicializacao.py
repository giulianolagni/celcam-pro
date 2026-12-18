"""Iniciar com o Windows (registro Run, mockado), parsing de --minimizado e conexão automática no perfil."""

import sys
import types

import pytest

from celcam import inicializacao
from celcam.app import criar_parser
from celcam.perfil import RepositorioPerfis


class _RegistroFalso(types.ModuleType):
    """Imita o necessário de ``winreg`` sobre um dicionário em memória."""

    HKEY_CURRENT_USER = "HKCU"
    KEY_READ = 1
    KEY_SET_VALUE = 2
    REG_SZ = 1

    def __init__(self):
        super().__init__("winreg")
        self.valores: dict[tuple[str, str], str] = {}
        self.caminhos_abertos: list[str] = []

    def OpenKey(self, raiz, caminho, reservado, permissao):  # noqa: N802
        self.caminhos_abertos.append(caminho)

        class _Chave:
            def __enter__(self):
                return caminho

            def __exit__(self, *_):
                return False

        return _Chave()

    def QueryValueEx(self, chave, nome):  # noqa: N802
        if (chave, nome) not in self.valores:
            raise FileNotFoundError(nome)
        return self.valores[(chave, nome)], self.REG_SZ

    def SetValueEx(self, chave, nome, reservado, tipo, valor):  # noqa: N802
        self.valores[(chave, nome)] = valor

    def DeleteValue(self, chave, nome):  # noqa: N802
        if (chave, nome) not in self.valores:
            raise FileNotFoundError(nome)
        del self.valores[(chave, nome)]


def test_ligar_grava_comando_minimizado_na_chave_run_do_usuario():
    reg = _RegistroFalso()
    efetivo = inicializacao.definir_iniciar_com_windows(True, registro=reg, comando='"py" -m celcam --minimizado')
    assert efetivo is True
    assert reg.caminhos_abertos[0] == inicializacao.CHAVE_RUN
    assert reg.valores[(inicializacao.CHAVE_RUN, inicializacao.NOME_ENTRADA)] == '"py" -m celcam --minimizado'
    assert inicializacao.iniciar_com_windows_ativo(reg) is True


def test_desligar_remove_entrada_e_tolera_ausencia():
    reg = _RegistroFalso()
    inicializacao.definir_iniciar_com_windows(True, registro=reg, comando="x --minimizado")
    assert inicializacao.definir_iniciar_com_windows(False, registro=reg) is False
    assert inicializacao.iniciar_com_windows_ativo(reg) is False
    # desligar de novo (já ausente) não quebra
    assert inicializacao.definir_iniciar_com_windows(False, registro=reg) is False


def test_comando_inclui_minimizado_e_modo_congelado():
    assert inicializacao.comando_inicializacao("C:/py.exe", frozen=False).endswith("-m celcam --minimizado")
    assert inicializacao.comando_inicializacao("C:/CelCam.exe", frozen=True) == '"C:/CelCam.exe" --minimizado'


def test_congelado_usa_executavel_entre_aspas_com_espacos(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Program Files\CelCam Pro\CelCam Pro.exe")
    assert inicializacao.comando_inicializacao() == r'"C:\Program Files\CelCam Pro\CelCam Pro.exe" --minimizado'


def test_fonte_nao_congelada_usa_modulo_celcam(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Python311\python.exe")
    assert inicializacao.comando_inicializacao() == r'"C:\Python311\python.exe" -m celcam --minimizado'


def test_fora_do_windows_e_no_op_seguro(monkeypatch):
    monkeypatch.setattr(inicializacao, "_winreg", lambda: None)
    assert inicializacao.iniciar_com_windows_ativo() is False
    assert inicializacao.definir_iniciar_com_windows(True) is False


def test_parser_reconhece_minimizado():
    assert criar_parser().parse_args([]).minimizado is False
    assert criar_parser().parse_args(["--minimizado"]).minimizado is True


@pytest.fixture
def repo(tmp_path) -> RepositorioPerfis:
    return RepositorioPerfis(tmp_path)


def test_conexao_automatica_desligada_por_padrao(repo):
    assert repo.conectar_automaticamente() is False
    assert repo.ultimo_destino() is None


def test_conexao_automatica_persiste_e_guarda_ultimo_destino(repo, tmp_path):
    assert repo.definir_conectar_automaticamente(True)
    assert repo.definir_ultimo_destino("192.168.0.20", 5545)
    novo = RepositorioPerfis(tmp_path)  # nova sessão do app
    assert novo.conectar_automaticamente() is True
    assert novo.ultimo_destino() == ("192.168.0.20", 5545)


def test_ultimo_destino_invalido_nao_reconecta(repo):
    assert repo.definir_ultimo_destino("", 5545) is False
    repo.salvar(
        "_app", {"conectar_automatico": True, "ultimo_host": "  ", "ultima_porta": 5545}
    )
    assert repo.ultimo_destino() is None


def test_preferencias_globais_nao_afetam_perfis_de_aparelho(repo):
    repo.definir_conectar_automaticamente(True)
    assert repo.comandos_reaplicacao({"dispositivo": {"id": "S24"}}) == []
