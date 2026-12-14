package com.celcampro.rede

import android.content.Context
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.os.Build
import android.util.Log
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * Anuncia o celular na LAN via mDNS/NSD para o PC descobrir sem digitar IP:
 * serviço `_celcam._tcp.` na porta de controle (5545) com TXT `video=5544` e `proto=1`.
 * Se o nome já existir na rede, o Android renomeia sozinho (o nome final fica em [nomeRegistrado]).
 */
class AnunciadorMdns(
    contexto: Context,
    private val portaControle: Int = ProtocoloCelCam.PORTA_CONTROLE,
    private val portaVideo: Int = ProtocoloCelCam.PORTA_VIDEO,
) {
    private val gerenciador = contexto.applicationContext.getSystemService(NsdManager::class.java)
    private var ouvinte: NsdManager.RegistrationListener? = null

    private val _nomeRegistrado = MutableStateFlow<String?>(null)

    /** Nome efetivamente registrado, ou `null` enquanto não registrado. */
    val nomeRegistrado: StateFlow<String?> = _nomeRegistrado.asStateFlow()

    @Synchronized
    fun iniciar() {
        if (ouvinte != null) return
        val info = NsdServiceInfo().apply {
            serviceName = "CelCam Pro (${Build.MODEL})"
            serviceType = ProtocoloCelCam.TIPO_SERVICO_MDNS
            port = portaControle
            setAttribute("video", portaVideo.toString())
            setAttribute("proto", ProtocoloCelCam.VERSAO.toString())
        }
        val novo = object : NsdManager.RegistrationListener {
            override fun onServiceRegistered(servico: NsdServiceInfo) {
                Log.i(TAG, "mDNS registrado como ${servico.serviceName}")
                _nomeRegistrado.value = servico.serviceName
            }

            override fun onRegistrationFailed(servico: NsdServiceInfo, codigoErro: Int) {
                Log.w(TAG, "Falha ao registrar mDNS (erro $codigoErro); o IP manual e o USB continuam valendo")
                _nomeRegistrado.value = null
            }

            override fun onServiceUnregistered(servico: NsdServiceInfo) {
                _nomeRegistrado.value = null
            }

            override fun onUnregistrationFailed(servico: NsdServiceInfo, codigoErro: Int) {
                Log.w(TAG, "Falha ao remover o registro mDNS (erro $codigoErro)")
            }
        }
        try {
            gerenciador.registerService(info, NsdManager.PROTOCOL_DNS_SD, novo)
            ouvinte = novo
        } catch (e: IllegalArgumentException) {
            // Sem rede Wi-Fi/atributo inválido: nunca derruba o serviço.
            Log.w(TAG, "mDNS indisponível", e)
        }
    }

    @Synchronized
    fun parar() {
        val atual = ouvinte ?: return
        ouvinte = null
        try {
            gerenciador.unregisterService(atual)
        } catch (e: IllegalArgumentException) {
            Log.w(TAG, "Registro mDNS já removido", e)
        }
        _nomeRegistrado.value = null
    }

    private companion object {
        const val TAG = "AnunciadorMdns"
    }
}
