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
 * Registro/remoção do serviço no NSD. Abstrai o `NsdManager` para o [AnunciadorMdns] poder ser
 * testado na JVM (inclusive a recusa por falta de permissão de rede local).
 */
interface RegistradorNsd {
    fun registrar(info: NsdServiceInfo, ouvinte: NsdManager.RegistrationListener)
    fun remover(ouvinte: NsdManager.RegistrationListener)
}

/** [RegistradorNsd] real, sobre o `NsdManager` do sistema. */
class RegistradorNsdSistema(contexto: Context) : RegistradorNsd {
    private val gerenciador = contexto.applicationContext.getSystemService(NsdManager::class.java)

    override fun registrar(info: NsdServiceInfo, ouvinte: NsdManager.RegistrationListener) =
        gerenciador.registerService(info, NsdManager.PROTOCOL_DNS_SD, ouvinte)

    override fun remover(ouvinte: NsdManager.RegistrationListener) = gerenciador.unregisterService(ouvinte)
}

/**
 * Anuncia o celular na LAN via mDNS/NSD para o PC descobrir sem digitar IP:
 * serviço `_celcam._tcp.` na porta de controle (5545) com TXT `video=5544` e `proto=1`.
 * Se o nome já existir na rede, o Android renomeia sozinho (o nome final fica em [nomeRegistrado]).
 *
 * O anúncio é opcional: qualquer recusa do sistema (ex.: `SecurityException` "Missing local
 * network permission" do Android 17, sem Wi-Fi, atributo inválido) só é registrada no log. A
 * câmera, o stream por USB (`adb forward`) e o IP manual continuam funcionando.
 */
class AnunciadorMdns(
    private val registrador: RegistradorNsd,
    private val nomeAparelho: String = Build.MODEL ?: "Android",
    private val portaControle: Int = ProtocoloCelCam.PORTA_CONTROLE,
    private val portaVideo: Int = ProtocoloCelCam.PORTA_VIDEO,
) {
    constructor(contexto: Context) : this(RegistradorNsdSistema(contexto))

    private var ouvinte: NsdManager.RegistrationListener? = null

    private val _nomeRegistrado = MutableStateFlow<String?>(null)

    /** Nome efetivamente registrado, ou `null` enquanto não registrado. */
    val nomeRegistrado: StateFlow<String?> = _nomeRegistrado.asStateFlow()

    /**
     * Pede o registro do serviço. Nunca lança exceção.
     * @return `true` se o pedido foi aceito pelo sistema (o resultado final chega pelo ouvinte).
     */
    @Synchronized
    fun iniciar(): Boolean {
        if (ouvinte != null) return true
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
        return try {
            val info = NsdServiceInfo().apply {
                serviceName = "CelCam Pro ($nomeAparelho)"
                serviceType = ProtocoloCelCam.TIPO_SERVICO_MDNS
                port = portaControle
                setAttribute("video", portaVideo.toString())
                setAttribute("proto", ProtocoloCelCam.VERSAO.toString())
            }
            registrador.registrar(info, novo)
            ouvinte = novo
            true
        } catch (e: SecurityException) {
            // Android 17+: sem a permissão de rede local o NSD recusa o registro.
            Log.w(TAG, "mDNS sem permissão de rede local; o USB e o IP manual continuam valendo", e)
            false
        } catch (e: RuntimeException) {
            // Sem rede Wi-Fi, atributo inválido, serviço NSD indisponível: nunca derruba a webcam.
            Log.w(TAG, "mDNS indisponível", e)
            false
        }
    }

    /** Remove o registro, se houver. Nunca lança exceção. */
    @Synchronized
    fun parar() {
        val atual = ouvinte ?: return
        ouvinte = null
        try {
            registrador.remover(atual)
        } catch (e: RuntimeException) {
            // Já removido, ou recusado pelo sistema (SecurityException): nada mais a fazer.
            Log.w(TAG, "Registro mDNS já removido ou recusado", e)
        }
        _nomeRegistrado.value = null
    }

    private companion object {
        const val TAG = "AnunciadorMdns"
    }
}
