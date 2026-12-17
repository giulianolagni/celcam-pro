package com.celcampro.dominio

import com.celcampro.camera.MapeadorFoco
import org.junit.Assert.assertEquals
import org.junit.Test

class ZoomCameraTest {

    @Test
    fun `maximo do usuario divide o alcance pela lente, arredonda para baixo em 0,1x e respeita o teto`() {
        assertEquals(3.3f, ZoomCamera.maximoUsuario(10f, 3f), 1e-4f)
        assertEquals(6.4f, ZoomCamera.maximoUsuario(8f, 1.25f), 1e-4f)
        assertEquals("teto de 8x", ZoomCamera.LIMITE_MAXIMO, ZoomCamera.maximoUsuario(10f, 0.6f), 1e-4f)
        assertEquals(4.0f, ZoomCamera.maximoUsuario(4f, 1f), 1e-4f)
    }

    @Test
    fun `sem alcance extra ou entrada invalida o zoom nao e suportado`() {
        assertEquals(1f, ZoomCamera.maximoUsuario(1f, 1f), 0f)
        assertEquals(1f, ZoomCamera.maximoUsuario(3f, 3f), 0f)
        assertEquals(1f, ZoomCamera.maximoUsuario(2f, 3f), 0f)
        assertEquals(1f, ZoomCamera.maximoUsuario(Float.NaN, 1f), 0f)
        assertEquals(1f, ZoomCamera.maximoUsuario(10f, 0f), 0f)
    }

    @Test
    fun `razao efetiva multiplica a lente pelo zoom do usuario e o rotulo usa ponto decimal`() {
        assertEquals(1.5f, ZoomCamera.razaoEfetiva(0.6f, 2.5f), 1e-4f)
        assertEquals("2.5x", ZoomCamera.formatar(2.5))
        assertEquals("1.0x", ZoomCamera.formatar(1.0))
    }

    @Test
    fun `recorte do zoom e central e coerente com o mapeamento do foco`() {
        // 2x em 4000x3000: recorte central de 2000x1500.
        val corte = MapeadorFoco.regiaoCorteParaZoom(4000, 3000, ZoomCamera.razaoEfetiva(1f, 2f))
        assertEquals(Retangulo(1000, 750, 3000, 2250), corte)
        // Lente 1.25x com zoom 2x do usuário = 2.5x no total.
        val total = MapeadorFoco.regiaoCorteParaZoom(4000, 3000, ZoomCamera.razaoEfetiva(1.25f, 2f))
        assertEquals(Retangulo(1200, 900, 2800, 2100), total)
    }

    @Test
    fun `estado zoom padrao e sem suporte e so com faixa vira suportado`() {
        assertEquals(false, EstadoZoom().suportado)
        assertEquals(true, EstadoZoom(1.0, 1.0, 4.0).suportado)
        assertEquals("2.5x", EstadoZoom(2.5, 1.0, 4.0).rotulo)
    }
}
