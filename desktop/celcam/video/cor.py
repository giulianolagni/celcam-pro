"""Ajustes de cor (brilho, contraste, saturação, nitidez) e LUT `.cube`.

NumPy e filtros do FFmpeg (PyAV), sem Qt. As imagens são RGB ``uint8``
``HxWx3`` e nenhuma função altera a entrada.
"""

from __future__ import annotations

import atexit
import logging
import math
import os
import shutil
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Callable, Literal

import av
import av.filter
import numpy as np

_log = logging.getLogger(__name__)

_LINHAS_POR_FAIXA = 64
_TRABALHADORES = max(1, min(4, os.cpu_count() or 1))
_executor: ThreadPoolExecutor | None = None


def _inteiro(valor: object, padrao: int, minimo: int, maximo: int) -> int:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return padrao
    if isinstance(valor, float):
        if not math.isfinite(valor):
            return padrao
        valor = round(valor)
    return max(minimo, min(maximo, valor))


@dataclass(frozen=True)
class ConfigCor:
    """Configuração dos ajustes de cor. Os defaults são neutros."""

    brilho: int = 0
    contraste: int = 0
    saturacao: int = 0
    nitidez: int = 0
    lut_caminho: str = ""
    lut_intensidade: int = 100

    @classmethod
    def de_dict(cls, d: object) -> "ConfigCor":
        if not isinstance(d, dict):
            return cls()
        caminho = d.get("lut_caminho")
        return cls(
            brilho=_inteiro(d.get("brilho"), 0, -100, 100),
            contraste=_inteiro(d.get("contraste"), 0, -100, 100),
            saturacao=_inteiro(d.get("saturacao"), 0, -100, 100),
            nitidez=_inteiro(d.get("nitidez"), 0, 0, 100),
            lut_caminho=caminho if isinstance(caminho, str) else "",
            lut_intensidade=_inteiro(d.get("lut_intensidade"), 100, 0, 100),
        )

    def para_dict(self) -> dict:
        return asdict(self)

    @property
    def ativo(self) -> bool:
        ajustes = (self.brilho, self.contraste, self.saturacao, self.nitidez)
        return any(ajustes) or bool(self.lut_caminho and self.lut_intensidade > 0)


def _por_faixas(imagem: np.ndarray, funcao: Callable[[int, int, np.ndarray], None]) -> np.ndarray:
    """Monta a saída chamando ``funcao(y0, y1, destino)`` por faixas de linhas."""
    global _executor
    saida = np.empty_like(imagem)
    altura = imagem.shape[0]
    inicios = range(0, altura, _LINHAS_POR_FAIXA)

    def rodar(y0: int) -> None:
        y1 = min(y0 + _LINHAS_POR_FAIXA, altura)
        funcao(y0, y1, saida[y0:y1])

    if _TRABALHADORES == 1 or len(inicios) < 2:
        for y0 in inicios:
            rodar(y0)
    else:
        if _executor is None:
            _executor = ThreadPoolExecutor(_TRABALHADORES, thread_name_prefix="cor")
        list(_executor.map(rodar, inicios))
    return saida


# --- Ajustes de imagem -----------------------------------------------------


@lru_cache(maxsize=64)
def _tabela_brilho_contraste(brilho: int, contraste: int) -> bytes:
    x = np.arange(256, dtype=np.float64)
    y = (x - 127.5) * (1.0 + contraste / 100.0) + 127.5 + brilho * 2.55
    return np.clip(np.rint(y), 0, 255).astype(np.uint8).tobytes()


def ajustar_brilho_contraste(imagem_rgb: np.ndarray, brilho: int, contraste: int) -> np.ndarray:
    # bytearray.translate é várias vezes mais rápido que indexar lut[imagem].
    dados = bytearray(np.ascontiguousarray(imagem_rgb))
    saida = dados.translate(_tabela_brilho_contraste(brilho, contraste))
    return np.frombuffer(saida, dtype=np.uint8).reshape(imagem_rgb.shape)


def ajustar_saturacao(imagem_rgb: np.ndarray, saturacao: int) -> np.ndarray:
    fator = round((1.0 + saturacao / 100.0) * 64)  # Q6: cabe em int16

    def faixa(y0: int, y1: int, destino: np.ndarray) -> None:
        bloco = imagem_rgb[y0:y1]
        # Pesos BT.709 em Q8 (somam 256, preservando os cinzas).
        luma = bloco[..., 0] * np.uint16(54)
        luma += bloco[..., 1] * np.uint16(183)
        luma += bloco[..., 2] * np.uint16(19)
        luma += 128
        luma >>= 8
        cinza = luma.astype(np.int16)[..., None]
        cor = bloco.astype(np.int16)
        cor -= cinza
        cor *= fator
        cor += 32
        cor >>= 6
        cor += cinza
        np.clip(cor, 0, 255, out=cor)
        destino[:] = cor

    return _por_faixas(imagem_rgb, faixa)


def ajustar_nitidez(imagem_rgb: np.ndarray, nitidez: int) -> np.ndarray:
    """Unsharp mask com kernel gaussiano 3x3 (1-2-1 separável)."""
    if round(nitidez * 64 / 100) == 0:
        return imagem_rgb.copy()
    saida = _filtrar(imagem_rgb, nitidez=nitidez)
    return _nitidez_numpy(imagem_rgb, nitidez) if saida is None else saida


def _nitidez_numpy(imagem_rgb: np.ndarray, nitidez: int) -> np.ndarray:
    ganho = round(nitidez * 64 / 100)
    altura = imagem_rgb.shape[0]

    def faixa(y0: int, y1: int, destino: np.ndarray) -> None:
        # Uma linha vizinha da entrada de cada lado evita emendas entre faixas.
        linhas = np.clip(np.arange(y0 - 1, y1 + 1), 0, altura - 1)
        bloco = imagem_rgb[linhas].astype(np.int16)
        vertical = bloco[1:-1] * 2
        vertical += bloco[:-2]
        vertical += bloco[2:]
        borrado = vertical * 2
        borrado[:, 1:] += vertical[:, :-1]
        borrado[:, :1] += vertical[:, :1]
        borrado[:, :-1] += vertical[:, 1:]
        borrado[:, -1:] += vertical[:, -1:]
        borrado += 8
        borrado >>= 4
        centro = bloco[1:-1]
        detalhe = centro - borrado
        detalhe *= ganho
        detalhe += 32
        detalhe >>= 6
        detalhe += centro
        np.clip(detalhe, 0, 255, out=detalhe)
        destino[:] = detalhe

    return _por_faixas(imagem_rgb, faixa)


# --- LUT .cube --------------------------------------------------------------


class ErroLut(ValueError):
    """Arquivo `.cube` ausente ou inválido."""


@dataclass(frozen=True, eq=False)
class LutCube:
    dimensao: Literal[1, 3]
    tamanho: int
    tabela: np.ndarray  # float32: (N, 3) em 1D; (N, N, N, 3) indexada [b, g, r] em 3D
    dominio_min: tuple[float, float, float] = (0.0, 0.0, 0.0)
    dominio_max: tuple[float, float, float] = (1.0, 1.0, 1.0)
    titulo: str = ""

    def _posicoes(self, canal: int) -> np.ndarray:
        """Posição na tabela (0..N-1) de cada um dos 256 níveis de um canal."""
        minimo, maximo = self.dominio_min[canal], self.dominio_max[canal]
        x = (np.arange(256) / 255.0 - minimo) / (maximo - minimo)
        return np.clip(x, 0.0, 1.0) * (self.tamanho - 1)

    def _indices(self, canal: int) -> tuple[np.ndarray, np.ndarray]:
        posicoes = self._posicoes(canal)
        base = np.minimum(posicoes.astype(np.intp), self.tamanho - 2)
        return base, (posicoes - base).astype(np.float32)

    @cached_property
    def _preparo_3d(self) -> tuple:
        """Expande o eixo R para 256 níveis: restam 4 leituras por pixel em vez de 8."""
        n = self.tamanho
        base_r, frac_r = self._indices(0)
        peso = frac_r[:, None]
        expandida = self.tabela[:, :, base_r] * (1.0 - peso) + self.tabela[:, :, base_r + 1] * peso
        plana = (expandida * 255.0).astype(np.float32).reshape(-1, 3)
        base_g, frac_g = self._indices(1)
        base_b, frac_b = self._indices(2)
        return plana, base_g * 256, base_b * (n * 256), frac_g, frac_b

    def _tabelas_1d(self, intensidade: int) -> list[bytes]:
        original = np.arange(256, dtype=np.float64)
        niveis = np.arange(self.tamanho)
        tabelas = []
        for canal in range(3):
            saida = np.interp(self._posicoes(canal), niveis, self.tabela[:, canal]) * 255.0
            saida = original + (saida - original) * (intensidade / 100.0)
            tabelas.append(np.clip(np.rint(saida), 0, 255).astype(np.uint8).tobytes())
        return tabelas


def _floats(partes: list[str], numero: int) -> list[float]:
    try:
        valores = [float(p) for p in partes]
    except ValueError as erro:
        raise ErroLut(f"Linha {numero}: valor não numérico") from erro
    if len(valores) != 3 or not all(math.isfinite(v) for v in valores):
        raise ErroLut(f"Linha {numero}: esperados 3 números finitos")
    return valores


def _interpretar_cube(texto: str) -> LutCube:
    dimensao = 0
    tamanho = 0
    titulo = ""
    minimo, maximo = [0.0] * 3, [1.0] * 3
    dados: list[list[float]] = []
    for numero, linha in enumerate(texto.splitlines(), 1):
        linha = linha.strip()
        if not linha or linha.startswith("#"):
            continue
        partes = linha.split()
        chave = partes[0].upper()
        if chave == "TITLE":
            titulo = linha[len("TITLE"):].strip().strip('"')
        elif chave in ("LUT_1D_SIZE", "LUT_3D_SIZE"):
            if dimensao:
                raise ErroLut(f"Linha {numero}: tamanho da LUT declarado mais de uma vez")
            dimensao = 1 if chave == "LUT_1D_SIZE" else 3
            limite = 4096 if dimensao == 1 else 65
            if len(partes) != 2 or not partes[1].isdecimal() or not 2 <= int(partes[1]) <= limite:
                raise ErroLut(f"Linha {numero}: {chave} deve estar entre 2 e {limite}")
            tamanho = int(partes[1])
        elif chave == "DOMAIN_MIN":
            minimo = _floats(partes[1:], numero)
        elif chave == "DOMAIN_MAX":
            maximo = _floats(partes[1:], numero)
        elif chave[0].isalpha() and chave not in ("NAN", "INF", "INFINITY"):
            continue  # palavra-chave de extensão: ignorada
        else:
            dados.append(_floats(partes, numero))

    if not dimensao:
        raise ErroLut("Arquivo sem LUT_1D_SIZE ou LUT_3D_SIZE")
    esperado = tamanho if dimensao == 1 else tamanho**3
    if len(dados) != esperado:
        raise ErroLut(f"LUT com {len(dados)} linhas de dados; esperadas {esperado}")
    if any(b <= a for a, b in zip(minimo, maximo)):
        raise ErroLut("DOMAIN_MAX deve ser maior que DOMAIN_MIN")

    tabela = np.asarray(dados, dtype=np.float32)
    if dimensao == 3:
        tabela = tabela.reshape(tamanho, tamanho, tamanho, 3)
    tabela.flags.writeable = False
    return LutCube(dimensao, tamanho, tabela, tuple(minimo), tuple(maximo), titulo)


@lru_cache(maxsize=4)
def _carregar_cache(caminho: str, mtime_ns: int) -> LutCube:
    return _interpretar_cube(Path(caminho).read_text(encoding="utf-8-sig", errors="replace"))


def carregar_lut_cube(caminho: Path) -> LutCube:
    """Lê um arquivo `.cube`, com cache por ``(caminho, mtime_ns)``."""
    try:
        return _carregar_cache(str(caminho), Path(caminho).stat().st_mtime_ns)
    except ErroLut:
        raise
    except (OSError, ValueError) as erro:
        raise ErroLut(f"Não foi possível ler a LUT: {erro}") from erro


def aplicar_lut(imagem_rgb: np.ndarray, lut: LutCube, intensidade: int = 100) -> np.ndarray:
    intensidade = max(0, min(100, int(intensidade)))
    if intensidade == 0:
        return imagem_rgb.copy()

    if lut.dimensao == 1:
        return _aplicar_tabelas(imagem_rgb, lut._tabelas_1d(intensidade))
    if _dominio_unitario(lut):
        saida = _filtrar(imagem_rgb, cubo=(lut, intensidade))
        if saida is not None:
            return saida
    return _lut_3d_numpy(imagem_rgb, lut, intensidade)


def _aplicar_tabelas(imagem_rgb: np.ndarray, tabelas: list[bytes]) -> np.ndarray:
    """Aplica uma tabela de 256 bytes por canal em uma única passada."""

    def faixa(y0: int, y1: int, destino: np.ndarray) -> None:
        for canal, tabela in enumerate(tabelas):
            plano = bytearray(np.ascontiguousarray(imagem_rgb[y0:y1, :, canal]))
            saida = np.frombuffer(plano.translate(tabela), dtype=np.uint8)
            destino[..., canal] = saida.reshape(destino.shape[:2])

    return _por_faixas(imagem_rgb, faixa)


def _lut_3d_numpy(imagem_rgb: np.ndarray, lut: LutCube, intensidade: int) -> np.ndarray:
    plana, indice_g, indice_b, frac_g, frac_b = lut._preparo_3d
    passo_b = lut.tamanho * 256
    alfa = np.float32(intensidade / 100.0)

    def faixa_3d(y0: int, y1: int, destino: np.ndarray) -> None:
        pixels = imagem_rgb[y0:y1].reshape(-1, 3)
        r, g, b = pixels[:, 0], pixels[:, 1], pixels[:, 2]
        indice = indice_b.take(b)
        indice += indice_g.take(g)
        indice += r
        peso_g = frac_g.take(g)[:, None]

        def interpolar_g() -> np.ndarray:
            inferior = plana.take(indice, axis=0)
            superior = plana.take(indice + 256, axis=0)
            superior -= inferior
            superior *= peso_g
            inferior += superior
            return inferior

        cor = interpolar_g()
        indice += passo_b
        outra = interpolar_g()
        outra -= cor
        outra *= frac_b.take(b)[:, None]
        cor += outra
        np.clip(cor, 0.0, 255.0, out=cor)
        if intensidade < 100:
            cor -= pixels
            cor *= alfa
            cor += pixels
        cor += 0.5
        destino[:] = cor.reshape(destino.shape)

    return _por_faixas(imagem_rgb, faixa_3d)


# --- Grafos do FFmpeg -------------------------------------------------------

_MAXIMO_GRAFOS = 4
_MAXIMO_CUBOS = 4

_grafos = threading.local()  # os grafos do FFmpeg não são thread-safe
_cubos: dict[tuple[LutCube, int], Path] = {}
_trava_cubos = threading.Lock()
_pasta_cubos: Path | None = None
_falhas: set[tuple] = set()


def _dominio_unitario(lut: LutCube) -> bool:
    return lut.dominio_min == (0.0, 0.0, 0.0) and lut.dominio_max == (1.0, 1.0, 1.0)


def _arquivo_cubo(lut: LutCube, intensidade: int) -> Path:
    """`.cube` temporário, já com a intensidade aplicada, para o filtro ``lut3d``."""
    global _pasta_cubos
    chave = (lut, intensidade)
    with _trava_cubos:
        caminho = _cubos.get(chave)
        if caminho is not None and caminho.exists():
            return caminho
        if _pasta_cubos is None:
            _pasta_cubos = Path(tempfile.mkdtemp(prefix="celcam-lut-"))
            atexit.register(shutil.rmtree, _pasta_cubos, ignore_errors=True)
        nos = lut.tabela.reshape(-1, 3).astype(np.float64)
        if intensidade < 100:
            eixo = np.linspace(0.0, 1.0, lut.tamanho)
            b, g, r = np.meshgrid(eixo, eixo, eixo, indexing="ij")
            identidade = np.stack((r, g, b), axis=-1).reshape(-1, 3)
            nos = identidade + (np.clip(nos, 0.0, 1.0) - identidade) * (intensidade / 100.0)
        # O lut3d trunca ao voltar para 8 bits: o meio nível faz arredondar.
        nos = nos + 0.5 / 255.0
        descritor, nome = tempfile.mkstemp(suffix=".cube", dir=_pasta_cubos)
        with os.fdopen(descritor, "w", encoding="ascii") as arquivo:
            arquivo.write(f"LUT_3D_SIZE {lut.tamanho}\n")
            arquivo.writelines(f"{r:.9f} {g:.9f} {b:.9f}\n" for r, g, b in nos.tolist())
        if len(_cubos) >= _MAXIMO_CUBOS:
            _cubos.pop(next(iter(_cubos))).unlink(missing_ok=True)
        _cubos[chave] = Path(nome)
        return _cubos[chave]


class _Grafo:
    """Grafo linear persistente ``rgb24 → filtros em gbrp → rgb24``."""

    def __init__(self, largura: int, altura: int, saturacao: int, cubo: tuple | None, nitidez: int) -> None:
        grafo = av.filter.Graph()
        nos = [
            grafo.add("buffer", f"video_size={largura}x{altura}:pix_fmt=rgb24:time_base=1/30"),
            grafo.add("format", "gbrp", name="entrada_gbrp"),
        ]
        if saturacao:
            # Mesmos pesos BT.709 (Q8) e fator (Q6) da versão NumPy.
            fator = round((1.0 + saturacao / 100.0) * 64) / 64
            matriz = {
                f"{saida}{origem}": f"{(1.0 - fator) * peso / 256 + (fator if saida == origem else 0.0):.6f}"
                for saida in "rgb"
                for origem, peso in zip("rgb", (54, 183, 19))
            }
            # Em 16 bits: em 8, o arredondamento de cada termo acumula até 1,5 nível.
            nos.append(grafo.add("format", "gbrp16le", name="entrada_16"))
            nos.append(grafo.add("colorchannelmixer", **matriz))
            nos.append(grafo.add("format", "gbrp", name="saida_8"))
        if cubo is not None:
            nos.append(grafo.add("lut3d", file=str(_arquivo_cubo(*cubo)), interp="trilinear"))
        ganho = round(nitidez * 64 / 100)
        if ganho:
            canto, lado, centro = -ganho, -2 * ganho, 1024 + 12 * ganho
            matriz = f"{canto} {lado} {canto} {lado} {centro} {lado} {canto} {lado} {canto}"
            opcoes = {f"{plano}m": matriz for plano in range(3)}
            opcoes.update({f"{plano}rdiv": "0.0009765625" for plano in range(3)})
            nos.append(grafo.add("convolution", **opcoes))
        nos.append(grafo.add("format", "rgb24", name="saida_rgb24"))
        nos.append(grafo.add("buffersink"))
        for origem, destino in zip(nos, nos[1:]):
            origem.link_to(destino)
        grafo.configure()
        self._grafo, self._entrada, self._saida = grafo, nos[0], nos[-1]
        self._pts = 0

    def executar(self, imagem_rgb: np.ndarray) -> np.ndarray:
        quadro = av.VideoFrame.from_ndarray(np.ascontiguousarray(imagem_rgb), format="rgb24")
        quadro.pts = self._pts
        self._pts += 1
        self._entrada.push(quadro)
        return self._saida.pull().to_ndarray(format="rgb24")


def _filtrar(
    imagem_rgb: np.ndarray, saturacao: int = 0, cubo: tuple | None = None, nitidez: int = 0
) -> np.ndarray | None:
    """Roda os filtros pedidos num grafo em cache; ``None`` manda usar o NumPy."""
    altura, largura = imagem_rgb.shape[:2]
    chave = (largura, altura, saturacao, cubo, nitidez)
    if chave in _falhas or min(altura, largura) < 3:
        return None
    cache = _grafos.__dict__.setdefault("cache", {})
    try:
        grafo = cache.pop(chave, None) or _Grafo(*chave)
        saida = grafo.executar(imagem_rgb)
    except Exception:  # filtro ausente ou recusado pelo FFmpeg
        _log.warning("Filtro do FFmpeg indisponível; usando NumPy", exc_info=True)
        _falhas.add(chave)
        return None
    if len(cache) >= _MAXIMO_GRAFOS:
        del cache[next(iter(cache))]
    cache[chave] = grafo  # só volta ao cache se não falhou
    return saida


# --- Orquestrador -----------------------------------------------------------


class ProcessadorCor:
    """Aplica Brilho/Contraste → Saturação → LUT `.cube` → Nitidez."""

    def __init__(self) -> None:
        self.erro_lut = ""
        self._caminho = ""
        self._lut: LutCube | None = None

    def _obter_lut(self, caminho: str) -> LutCube | None:
        # Com erro registrado, não volta ao disco até o caminho mudar.
        if self._lut is None and not self.erro_lut:
            try:
                self._lut = carregar_lut_cube(Path(caminho))
            except ErroLut as erro:
                self.erro_lut = str(erro)
                _log.warning("LUT ignorada (%s): %s", caminho, erro)
        return self._lut

    def processar(self, imagem_rgb: np.ndarray, config: ConfigCor) -> np.ndarray:
        if config.lut_caminho != self._caminho:
            self._caminho = config.lut_caminho
            self._lut = None
            self.erro_lut = ""
        if not config.ativo:
            return imagem_rgb

        lut = None
        intensidade = max(0, min(100, config.lut_intensidade))
        if config.lut_caminho and intensidade:
            lut = self._obter_lut(config.lut_caminho)
        brilho, contraste = config.brilho, config.contraste
        saturacao, nitidez = config.saturacao, config.nitidez

        imagem = imagem_rgb
        if lut is not None and lut.dimensao == 1 and not saturacao:
            # Brilho/contraste + LUT 1D viram uma só tabela por canal.
            tabelas = lut._tabelas_1d(intensidade)
            if brilho or contraste:
                base = _tabela_brilho_contraste(brilho, contraste)
                tabelas = [base.translate(tabela) for tabela in tabelas]
            imagem = _aplicar_tabelas(imagem, tabelas)
            lut = None
        elif brilho or contraste:
            # Fica fora da LUT 3D: o corte em 0/255 não sobrevive à interpolação.
            imagem = ajustar_brilho_contraste(imagem, brilho, contraste)

        cubo = None
        if lut is not None and lut.dimensao == 3 and _dominio_unitario(lut):
            cubo, lut = (lut, intensidade), None
        if lut is not None:  # LUT fora do grafo único: etapas na ordem
            if saturacao:
                imagem = self._filtros(imagem, saturacao, None, 0)
                saturacao = 0
            imagem = aplicar_lut(imagem, lut, intensidade)
        if saturacao or cubo or nitidez:
            imagem = self._filtros(imagem, saturacao, cubo, nitidez)
        return imagem

    @staticmethod
    def _filtros(imagem: np.ndarray, saturacao: int, cubo: tuple | None, nitidez: int) -> np.ndarray:
        saida = _filtrar(imagem, saturacao, cubo, nitidez)
        if saida is not None:
            return saida
        if saturacao:
            imagem = ajustar_saturacao(imagem, saturacao)
        if cubo is not None:
            imagem = aplicar_lut(imagem, *cubo)
        if nitidez:
            imagem = ajustar_nitidez(imagem, nitidez)
        return imagem
