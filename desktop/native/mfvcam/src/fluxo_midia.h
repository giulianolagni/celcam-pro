// Fluxo de vídeo NV12 (IMFMediaStream2 + IKsControl) da fonte virtual do CelCam Pro.
#pragma once

#include "comum.h"
#include "memoria_compartilhada.h"

#include <deque>
#include <thread>

class FluxoMidia final : public IMFMediaStream2, public IKsControl {
public:
    static HRESULT Criar(IMFMediaSource* fonte, DWORD identificador, FluxoMidia** saida);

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

    // IMFMediaStream
    STDMETHODIMP GetMediaSource(IMFMediaSource** fonte) override;
    STDMETHODIMP GetStreamDescriptor(IMFStreamDescriptor** descritor) override;
    STDMETHODIMP RequestSample(IUnknown* token) override;

    // IMFMediaStream2
    STDMETHODIMP SetStreamState(MF_STREAM_STATE estado) override;
    STDMETHODIMP GetStreamState(MF_STREAM_STATE* estado) override;

    // IKsControl
    STDMETHODIMP KsProperty(PKSPROPERTY propriedade, ULONG tamPropriedade, LPVOID dados, ULONG tamDados,
                            ULONG* bytesRetornados) override;
    STDMETHODIMP KsMethod(PKSMETHOD metodo, ULONG tamMetodo, LPVOID dados, ULONG tamDados,
                          ULONG* bytesRetornados) override;
    STDMETHODIMP KsEvent(PKSEVENT evento, ULONG tamEvento, LPVOID dados, ULONG tamDados,
                         ULONG* bytesRetornados) override;

    // Uso interno pela fonte
    HRESULT Iniciar(const PROPVARIANT* posicao);
    HRESULT Parar();
    void Desligar();
    HRESULT ObterAtributos(IMFAttributes** atributos);
    IMFStreamDescriptor* Descritor() const { return m_descritor.Get(); }

private:
    FluxoMidia();
    ~FluxoMidia();
    HRESULT Inicializar(IMFMediaSource* fonte, DWORD identificador);
    HRESULT LerTipoAtual(UINT32* largura, UINT32* altura);
    HRESULT GerarAmostra(UINT32 largura, UINT32 altura, IUnknown* token, IMFSample** amostra);
    void IniciarTrabalhador();
    void PararTrabalhador();
    void LacoTrabalhador();

    std::atomic<long> m_ref{1};
    SRWLOCK m_trava = SRWLOCK_INIT;
    bool m_desligado = false;
    MF_STREAM_STATE m_estado = MF_STREAM_STATE_STOPPED;
    UINT32 m_largura = RESOLUCOES_SUPORTADAS[0].largura;
    UINT32 m_altura = RESOLUCOES_SUPORTADAS[0].altura;

    IMFMediaSource* m_fonte = nullptr;  // referência fraca (a fonte é dona do fluxo)
    ComPtr<IMFMediaEventQueue> m_fila;
    ComPtr<IMFStreamDescriptor> m_descritor;
    ComPtr<IMFAttributes> m_atributos;

    std::deque<ComPtr<IUnknown>> m_tokens;
    std::thread m_trabalhador;
    HANDLE m_eventoParar = nullptr;
    HANDLE m_eventoPedido = nullptr;
    LeitorMemoriaCompartilhada m_leitor;  // usado apenas pela thread trabalhadora
};
