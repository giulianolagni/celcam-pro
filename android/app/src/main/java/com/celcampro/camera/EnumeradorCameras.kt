package com.celcampro.camera

import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CaptureRequest
import android.media.MediaCodec
import android.os.Build
import android.util.Log
import com.celcampro.dominio.FaixaFps
import com.celcampro.dominio.PerfilCamera
import com.celcampro.dominio.PosicaoCamera
import com.celcampro.dominio.Resolucao

/**
 * Enumera TODAS as câmeras acessíveis via Camera2 (`cameraIdList` + `physicalCameraIds` +
 * `CONTROL_ZOOM_RATIO_RANGE`) e devolve a lista unificada de [PerfilCamera].
 *
 * Esta classe só lê o `CameraManager` e converte para [DadosLente]; as regras de montagem
 * (deduplicação, ultra-wide/principal/tele, frontal Aberta/Fechada) ficam em [MontadorPerfis],
 * que é puro e testado na JVM.
 */
class EnumeradorCameras(private val gerenciador: CameraManager) {

    fun enumerar(): List<PerfilCamera> {
        val abertas = gerenciador.cameraIdList.mapNotNull { id -> lerComSeguranca(id) }
        val fisicas = mutableMapOf<String, DadosLente>()
        abertas.flatMap { it.idsFisicos }.distinct().forEach { id ->
            lerComSeguranca(id)?.let { fisicas[id] = it }
        }
        val perfis = MontadorPerfis.montar(abertas, fisicas)
        Log.i(TAG, "Câmeras: ${abertas.map { it.id }}, físicas: ${fisicas.keys}, perfis: ${perfis.map { it.id }}")
        return perfis
    }

    private fun lerComSeguranca(id: String): DadosLente? = try {
        ler(id, gerenciador.getCameraCharacteristics(id))
    } catch (e: Exception) {
        // Câmera ocupada por outra política, ID físico não consultável etc.: segue sem ela.
        Log.w(TAG, "Não foi possível ler a câmera $id", e)
        null
    }

    private fun ler(id: String, c: CameraCharacteristics): DadosLente {
        val posicao = when (c.get(CameraCharacteristics.LENS_FACING)) {
            CameraCharacteristics.LENS_FACING_BACK -> PosicaoCamera.TRASEIRA
            CameraCharacteristics.LENS_FACING_FRONT -> PosicaoCamera.FRONTAL
            else -> null
        }
        val tamanhoSensor = c.get(CameraCharacteristics.SENSOR_INFO_PHYSICAL_SIZE)
        val faixaZoom = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) c.get(CameraCharacteristics.CONTROL_ZOOM_RATIO_RANGE) else null
        val idsFisicos = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) c.physicalCameraIds.toList() else emptyList()
        val temFlash = c.get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true
        val mapa = c.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP)
        val tamanhos = mapa?.getOutputSizes(MediaCodec::class.java).orEmpty()
        val faixasFps = c.get(CameraCharacteristics.CONTROL_AE_AVAILABLE_TARGET_FPS_RANGES).orEmpty()
        val faixaEv = c.get(CameraCharacteristics.CONTROL_AE_COMPENSATION_RANGE)
        val passoEv = c.get(CameraCharacteristics.CONTROL_AE_COMPENSATION_STEP)?.toDouble() ?: 0.0
        // Sem faixa ou sem passo válido: compensação indisponível (min == max == 0).
        val evValido = faixaEv != null && faixaEv.upper > faixaEv.lower && passoEv > 0.0
        val capacidades = c.get(CameraCharacteristics.REQUEST_AVAILABLE_CAPABILITIES)?.toList().orEmpty()
        val faixaIso = c.get(CameraCharacteristics.SENSOR_INFO_SENSITIVITY_RANGE)
        val faixaObturador = c.get(CameraCharacteristics.SENSOR_INFO_EXPOSURE_TIME_RANGE)
        val balancoManual = MontadorPerfis.balancoManualSuportado(
            manualPosProcessamento = CameraCharacteristics.REQUEST_AVAILABLE_CAPABILITIES_MANUAL_POST_PROCESSING in capacidades,
            awbOffDisponivel = c.get(CameraCharacteristics.CONTROL_AWB_AVAILABLE_MODES)
                ?.contains(CaptureRequest.CONTROL_AWB_MODE_OFF) == true,
        )
        val exposicaoManual = MontadorPerfis.exposicaoManualSuportada(
            manualSensor = CameraCharacteristics.REQUEST_AVAILABLE_CAPABILITIES_MANUAL_SENSOR in capacidades,
            isoMin = faixaIso?.lower,
            isoMax = faixaIso?.upper,
            obturadorMinNs = faixaObturador?.lower,
            obturadorMaxNs = faixaObturador?.upper,
        )

        val modosRuido = c.get(CameraCharacteristics.NOISE_REDUCTION_AVAILABLE_NOISE_REDUCTION_MODES)
        val maxDioptrias = MontadorPerfis.maxDioptriasFocoManual(
            distanciaMinima = c.get(CameraCharacteristics.LENS_INFO_MINIMUM_FOCUS_DISTANCE),
            afOffDisponivel = c.get(CameraCharacteristics.CONTROL_AF_AVAILABLE_MODES)
                ?.contains(CaptureRequest.CONTROL_AF_MODE_OFF) == true,
        )

        return DadosLente(
            id = id,
            posicao = posicao,
            focais = c.get(CameraCharacteristics.LENS_INFO_AVAILABLE_FOCAL_LENGTHS)?.toList().orEmpty(),
            larguraSensorMm = tamanhoSensor?.width ?: 0f,
            alturaSensorMm = tamanhoSensor?.height ?: 0f,
            zoomMinimo = faixaZoom?.lower,
            zoomMaximo = faixaZoom?.upper,
            zoomDigitalMaximo = c.get(CameraCharacteristics.SCALER_AVAILABLE_MAX_DIGITAL_ZOOM) ?: 1f,
            idsFisicos = idsFisicos,
            temFlash = temFlash,
            nivelMaximoFlash = MontadorPerfis.nivelMaximoFlashEfetivo(
                sdk = Build.VERSION.SDK_INT,
                temFlash = temFlash,
                maximoTorchApi35 = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.VANILLA_ICE_CREAM) {
                    c.get(CameraCharacteristics.FLASH_TORCH_STRENGTH_MAX_LEVEL)
                } else {
                    null
                },
                maximoInfoApi33 = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    c.get(CameraCharacteristics.FLASH_INFO_STRENGTH_MAXIMUM_LEVEL)
                } else {
                    null
                },
            ),
            resolucoes = tamanhos.map { Resolucao(it.width, it.height) },
            faixasFps = faixasFps.map { FaixaFps(it.lower, it.upper) },
            orientacaoSensor = c.get(CameraCharacteristics.SENSOR_ORIENTATION) ?: 90,
            minEv = if (evValido) faixaEv.lower else 0,
            maxEv = if (evValido) faixaEv.upper else 0,
            passoEv = if (evValido) passoEv else 0.0,
            suportaBalancoManual = balancoManual,
            suportaExposicaoManual = exposicaoManual,
            minIso = if (exposicaoManual) faixaIso!!.lower else 0,
            maxIso = if (exposicaoManual) faixaIso!!.upper else 0,
            minObturadorNs = if (exposicaoManual) faixaObturador!!.lower else 0L,
            maxObturadorNs = if (exposicaoManual) faixaObturador!!.upper else 0L,
            modosEstabilizacao = MontadorPerfis.modosEstabilizacao(
                oisDisponivel = c.get(CameraCharacteristics.LENS_INFO_AVAILABLE_OPTICAL_STABILIZATION)
                    ?.contains(CaptureRequest.LENS_OPTICAL_STABILIZATION_MODE_ON) == true,
                eisDisponivel = c.get(CameraCharacteristics.CONTROL_AVAILABLE_VIDEO_STABILIZATION_MODES)
                    ?.contains(CaptureRequest.CONTROL_VIDEO_STABILIZATION_MODE_ON) == true,
            ),
            modosReducaoRuido = MontadorPerfis.modosReducaoRuido(
                desligada = modosRuido?.contains(CaptureRequest.NOISE_REDUCTION_MODE_OFF) == true,
                rapida = modosRuido?.contains(CaptureRequest.NOISE_REDUCTION_MODE_FAST) == true,
                alta = modosRuido?.contains(CaptureRequest.NOISE_REDUCTION_MODE_HIGH_QUALITY) == true,
            ),
            suportaHdr = c.get(CameraCharacteristics.CONTROL_AVAILABLE_SCENE_MODES)
                ?.contains(CaptureRequest.CONTROL_SCENE_MODE_HDR) == true,
            suportaFocoManual = maxDioptrias > 0.0,
            maxDioptriasFoco = maxDioptrias,
            fpsMaximoPorResolucao = tamanhos.mapNotNull { t ->
                val duracao = mapa?.getOutputMinFrameDuration(MediaCodec::class.java, t) ?: 0L
                MontadorPerfis.fpsMaximo(duracao)?.let { Resolucao(t.width, t.height) to it }
            }.toMap(),
        )
    }

    private companion object {
        const val TAG = "EnumeradorCameras"
    }
}
