// Custom Media Source (IMFMediaSourceEx + IKsControl) da câmera virtual do CelCam Pro.
#pragma once

#include "comum.h"
#include "fluxo_midia.h"

class FonteMidia final : public IMFMediaSourceEx, public IKsControl {
public:
    static HRESULT Criar(FonteMidia** saida);

    // IUnknown
    STDMETHODIMP QueryInterface(REFIID riid, void** ppv) override;
    STDMETHODIMP_(ULONG) AddRef() override;
    STDMETHODIMP_(ULONG) Release() override;

    // IMFMediaEventGenerator
    STDMETHODIMP GetEvent(DWORD flags, IMFMediaEvent** evento) override;
    STDMETHODIMP BeginGetEvent(IMFAsyncCallback* callback, IUnknown* estado) override;
    STDMETHODIMP EndGetEvent(IMFAsyncResult* resultado, IMFMediaEvent** evento) override;
    STDMETHODIMP QueueEvent(MediaEventType tipo, REFGUID estendido, HRESULT status,
                            const PROPVARIANT* valor) override;

    // IMFMediaSource
    STDMETHODIMP GetCharacteristics(DWORD* caracteristicas) override;
    STDMETHODIMP CreatePresentationDescriptor(IMFPresentationDescriptor** descritor) override;
    STDMETHODIMP Start(IMFPresentationDescriptor* descritor, const GUID* formatoTempo,
                       const PROPVARIANT* posicaoInicial) override;
    STDMETHODIMP Stop() override;
    STDMETHODIMP Pause() override;
    STDMETHODIMP Shutdown() override;

    // IMFMediaSourceEx
    STDMETHODIMP GetSourceAttributes(IMFAttributes** atributos) override;
    STDMETHODIMP GetStreamAttributes(DWORD identificador, IMFAttributes** atributos) override;
    STDMETHODIMP SetD3DManager(IUnknown* gerenciador) override;

    // IKsControl
    STDMETHODIMP KsProperty(PKSPROPERTY propriedade, ULONG tamPropriedade, LPVOID dados, ULONG tamDados,
                            ULONG* bytesRetornados) override;
    STDMETHODIMP KsMethod(PKSMETHOD metodo, ULONG tamMetodo, LPVOID dados, ULONG tamDados,
                          ULONG* bytesRetornados) override;
    STDMETHODIMP KsEvent(PKSEVENT evento, ULONG tamEvento, LPVOID dados, ULONG tamDados,
                         ULONG* bytesRetornados) override;

private:
    FonteMidia();
    ~FonteMidia();
    HRESULT Inicializar();

    static constexpr DWORD ID_FLUXO = 0;

    std::atomic<long> m_ref{1};
    SRWLOCK m_trava = SRWLOCK_INIT;
    bool m_desligado = false;
    bool m_fluxoSelecionado = false;

    ComPtr<IMFMediaEventQueue> m_fila;
    ComPtr<IMFPresentationDescriptor> m_descritor;
    ComPtr<IMFAttributes> m_atributos;
    ComPtr<FluxoMidia> m_fluxo;

    // Mantém Global\CelCamPro_MFVCam_Shm vivo enquanto o Frame Server tiver a fonte ativada
    // (independente de start/stop do fluxo), para o escritor Python conseguir abri-lo.
    HANDLE m_mapaShm = nullptr;
    uint8_t* m_baseShm = nullptr;
};
