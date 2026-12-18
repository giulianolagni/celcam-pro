#include "fluxo_midia.h"

#include <new>

FluxoMidia::FluxoMidia() {
    ObjetoCriado();
    m_eventoParar = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    m_eventoPedido = CreateEventW(nullptr, FALSE, FALSE, nullptr);
}

FluxoMidia::~FluxoMidia() {
    PararTrabalhador();
    if (m_eventoParar) CloseHandle(m_eventoParar);
    if (m_eventoPedido) CloseHandle(m_eventoPedido);
    ObjetoDestruido();
}

HRESULT FluxoMidia::Criar(IMFMediaSource* fonte, DWORD identificador, FluxoMidia** saida) {
    if (!saida) return E_POINTER;
    *saida = nullptr;
    auto* fluxo = new (std::nothrow) FluxoMidia();
    if (!fluxo) return E_OUTOFMEMORY;
    HRESULT hr = fluxo->Inicializar(fonte, identificador);
    if (FAILED(hr)) {
        fluxo->Release();
        return hr;
    }
    *saida = fluxo;
    return S_OK;
}

static HRESULT CriarTipoNV12(UINT32 largura, UINT32 altura, IMFMediaType** saida) {
    ComPtr<IMFMediaType> tipo;
    HRESULT hr = MFCreateMediaType(&tipo);
    if (FAILED(hr)) return hr;
    const UINT32 tamanho = largura * altura * 3 / 2;
    if (FAILED(hr = tipo->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video))) return hr;
    if (FAILED(hr = tipo->SetGUID(MF_MT_SUBTYPE, MFVideoFormat_NV12))) return hr;
    if (FAILED(hr = MFSetAttributeSize(tipo.Get(), MF_MT_FRAME_SIZE, largura, altura))) return hr;
    if (FAILED(hr = MFSetAttributeRatio(tipo.Get(), MF_MT_FRAME_RATE, QUADROS_POR_SEGUNDO, 1))) return hr;
    if (FAILED(hr = MFSetAttributeRatio(tipo.Get(), MF_MT_PIXEL_ASPECT_RATIO, 1, 1))) return hr;
    if (FAILED(hr = tipo->SetUINT32(MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive))) return hr;
    if (FAILED(hr = tipo->SetUINT32(MF_MT_ALL_SAMPLES_INDEPENDENT, TRUE))) return hr;
    if (FAILED(hr = tipo->SetUINT32(MF_MT_FIXED_SIZE_SAMPLES, TRUE))) return hr;
    if (FAILED(hr = tipo->SetUINT32(MF_MT_DEFAULT_STRIDE, largura))) return hr;
    if (FAILED(hr = tipo->SetUINT32(MF_MT_SAMPLE_SIZE, tamanho))) return hr;
    if (FAILED(hr = tipo->SetUINT32(MF_MT_AVG_BITRATE, tamanho * 8 * QUADROS_POR_SEGUNDO))) return hr;
    *saida = tipo.Detach();
    return S_OK;
}

HRESULT FluxoMidia::Inicializar(IMFMediaSource* fonte, DWORD identificador) {
    m_fonte = fonte;
    if (!m_eventoParar || !m_eventoPedido) return HRESULT_FROM_WIN32(GetLastError());

    constexpr DWORD total = ARRAYSIZE(RESOLUCOES_SUPORTADAS);
    ComPtr<IMFMediaType> tipos[total];
    IMFMediaType* brutos[total] = {};
    HRESULT hr;
    for (DWORD i = 0; i < total; ++i) {
        hr = CriarTipoNV12(RESOLUCOES_SUPORTADAS[i].largura, RESOLUCOES_SUPORTADAS[i].altura, &tipos[i]);
        if (FAILED(hr)) return hr;
        brutos[i] = tipos[i].Get();
    }

    if (FAILED(hr = MFCreateStreamDescriptor(identificador, total, brutos, &m_descritor))) return hr;
    ComPtr<IMFMediaTypeHandler> manipulador;
    if (FAILED(hr = m_descritor->GetMediaTypeHandler(&manipulador))) return hr;
    if (FAILED(hr = manipulador->SetCurrentMediaType(brutos[0]))) return hr;

    // Atributos exigidos pelo Frame Server para um fluxo de captura de cor compartilhável.
    if (FAILED(hr = MFCreateAttributes(&m_atributos, 4))) return hr;
    if (FAILED(hr = m_atributos->SetGUID(MF_DEVICESTREAM_STREAM_CATEGORY, PINNAME_VIDEO_CAPTURE))) return hr;
    if (FAILED(hr = m_atributos->SetUINT32(MF_DEVICESTREAM_STREAM_ID, identificador))) return hr;
    if (FAILED(hr = m_atributos->SetUINT32(MF_DEVICESTREAM_FRAMESERVER_SHARED, 1))) return hr;
    if (FAILED(hr = m_atributos->SetUINT32(MF_DEVICESTREAM_ATTRIBUTE_FRAMESOURCE_TYPES,
                                           MFFrameSourceTypes_Color)))
        return hr;
    if (FAILED(hr = m_atributos->CopyAllItems(m_descritor.Get()))) return hr;

    return MFCreateEventQueue(&m_fila);
}

// ---------------------------------------------------------------------------
// IUnknown
// ---------------------------------------------------------------------------
STDMETHODIMP FluxoMidia::QueryInterface(REFIID riid, void** ppv) {
    if (!ppv) return E_POINTER;
    if (riid == __uuidof(IUnknown) || riid == __uuidof(IMFMediaEventGenerator) ||
        riid == __uuidof(IMFMediaStream) || riid == __uuidof(IMFMediaStream2)) {
        *ppv = static_cast<IMFMediaStream2*>(this);
    } else if (riid == __uuidof(IKsControl)) {
        *ppv = static_cast<IKsControl*>(this);
    } else {
        *ppv = nullptr;
        return E_NOINTERFACE;
    }
    AddRef();
    return S_OK;
}

STDMETHODIMP_(ULONG) FluxoMidia::AddRef() { return static_cast<ULONG>(++m_ref); }

STDMETHODIMP_(ULONG) FluxoMidia::Release() {
    const long restante = --m_ref;
    if (restante == 0) delete this;
    return static_cast<ULONG>(restante);
}

// ---------------------------------------------------------------------------
// IMFMediaEventGenerator (delegado à fila; sem segurar a trava em chamadas bloqueantes)
// ---------------------------------------------------------------------------
STDMETHODIMP FluxoMidia::GetEvent(DWORD flags, IMFMediaEvent** evento) {
    ComPtr<IMFMediaEventQueue> fila;
    {
        TravaEscopo t(m_trava);
        if (m_desligado) return MF_E_SHUTDOWN;
        fila = m_fila;
    }
    return fila->GetEvent(flags, evento);
}

STDMETHODIMP FluxoMidia::BeginGetEvent(IMFAsyncCallback* callback, IUnknown* estado) {
    TravaEscopo t(m_trava);
    if (m_desligado) return MF_E_SHUTDOWN;
    return m_fila->BeginGetEvent(callback, estado);
}

STDMETHODIMP FluxoMidia::EndGetEvent(IMFAsyncResult* resultado, IMFMediaEvent** evento) {
    TravaEscopo t(m_trava);
    if (m_desligado) return MF_E_SHUTDOWN;
    return m_fila->EndGetEvent(resultado, evento);
}

STDMETHODIMP FluxoMidia::QueueEvent(MediaEventType tipo, REFGUID estendido, HRESULT status,
                                    const PROPVARIANT* valor) {
    TravaEscopo t(m_trava);
    if (m_desligado) return MF_E_SHUTDOWN;
    return m_fila->QueueEventParamVar(tipo, estendido, status, valor);
}

// ---------------------------------------------------------------------------
// IMFMediaStream / IMFMediaStream2
// ---------------------------------------------------------------------------
STDMETHODIMP FluxoMidia::GetMediaSource(IMFMediaSource** fonte) {
    if (!fonte) return E_POINTER;
    *fonte = nullptr;
    TravaEscopo t(m_trava);
    if (m_desligado || !m_fonte) return MF_E_SHUTDOWN;
    *fonte = m_fonte;
    m_fonte->AddRef();
    return S_OK;
}

STDMETHODIMP FluxoMidia::GetStreamDescriptor(IMFStreamDescriptor** descritor) {
    if (!descritor) return E_POINTER;
    TravaEscopo t(m_trava);
    if (m_desligado) return MF_E_SHUTDOWN;
    return m_descritor.CopyTo(descritor);
}

STDMETHODIMP FluxoMidia::RequestSample(IUnknown* token) {
    {
        TravaEscopo t(m_trava);
        if (m_desligado) return MF_E_SHUTDOWN;
        if (m_estado != MF_STREAM_STATE_RUNNING) return MF_E_MEDIA_SOURCE_WRONGSTATE;
        m_tokens.emplace_back(token);
    }
    SetEvent(m_eventoPedido);
    return S_OK;
}

STDMETHODIMP FluxoMidia::SetStreamState(MF_STREAM_STATE estado) {
    MF_STREAM_STATE anterior;
    {
        TravaEscopo t(m_trava);
        if (m_desligado) return MF_E_SHUTDOWN;
        anterior = m_estado;
    }
    if (anterior == estado) return S_OK;
    switch (estado) {
        case MF_STREAM_STATE_RUNNING:
            return Iniciar(nullptr);
        case MF_STREAM_STATE_STOPPED:
            return Parar();
        case MF_STREAM_STATE_PAUSED: {
            TravaEscopo t(m_trava);
            m_estado = MF_STREAM_STATE_PAUSED;
            m_tokens.clear();
            return S_OK;
        }
        default:
            return E_INVALIDARG;
    }
}

STDMETHODIMP FluxoMidia::GetStreamState(MF_STREAM_STATE* estado) {
    if (!estado) return E_POINTER;
    TravaEscopo t(m_trava);
    if (m_desligado) return MF_E_SHUTDOWN;
    *estado = m_estado;
    return S_OK;
}

// ---------------------------------------------------------------------------
// IKsControl: nenhum conjunto de propriedades KS é suportado.
// ---------------------------------------------------------------------------
STDMETHODIMP FluxoMidia::KsProperty(PKSPROPERTY, ULONG, LPVOID, ULONG, ULONG* bytesRetornados) {
    if (bytesRetornados) *bytesRetornados = 0;
    return HR_KS_NAO_SUPORTADO;
}

STDMETHODIMP FluxoMidia::KsMethod(PKSMETHOD, ULONG, LPVOID, ULONG, ULONG* bytesRetornados) {
    if (bytesRetornados) *bytesRetornados = 0;
    return HR_KS_NAO_SUPORTADO;
}

STDMETHODIMP FluxoMidia::KsEvent(PKSEVENT, ULONG, LPVOID, ULONG, ULONG* bytesRetornados) {
    if (bytesRetornados) *bytesRetornados = 0;
    return HR_KS_NAO_SUPORTADO;
}

// ---------------------------------------------------------------------------
// Controle interno
// ---------------------------------------------------------------------------
HRESULT FluxoMidia::LerTipoAtual(UINT32* largura, UINT32* altura) {
    ComPtr<IMFMediaTypeHandler> manipulador;
    ComPtr<IMFMediaType> tipo;
    HRESULT hr = m_descritor->GetMediaTypeHandler(&manipulador);
    if (SUCCEEDED(hr)) hr = manipulador->GetCurrentMediaType(&tipo);
    if (SUCCEEDED(hr)) hr = MFGetAttributeSize(tipo.Get(), MF_MT_FRAME_SIZE, largura, altura);
    if (SUCCEEDED(hr) && ((*largura & 1) || (*altura & 1) || *largura == 0 || *altura == 0)) hr = MF_E_INVALIDMEDIATYPE;
    return hr;
}

HRESULT FluxoMidia::Iniciar(const PROPVARIANT* posicao) {
    UINT32 largura = 0, altura = 0;
    {
        TravaEscopo t(m_trava);
        if (m_desligado) return MF_E_SHUTDOWN;
        if (SUCCEEDED(LerTipoAtual(&largura, &altura))) {
            m_largura = largura;
            m_altura = altura;
        }
        m_estado = MF_STREAM_STATE_RUNNING;
    }
    IniciarTrabalhador();

    PROPVARIANT tempo;
    PropVariantInit(&tempo);
    if (posicao && posicao->vt != VT_EMPTY) {
        PropVariantCopy(&tempo, posicao);
    } else {
        tempo.vt = VT_I8;
        tempo.hVal.QuadPart = MFGetSystemTime();
    }
    HRESULT hr = m_fila->QueueEventParamVar(MEStreamStarted, GUID_NULL, S_OK, &tempo);
    PropVariantClear(&tempo);
    return hr;
}

HRESULT FluxoMidia::Parar() {
    PararTrabalhador();
    {
        TravaEscopo t(m_trava);
        if (m_desligado) return MF_E_SHUTDOWN;
        m_estado = MF_STREAM_STATE_STOPPED;
        m_tokens.clear();
    }
    return m_fila->QueueEventParamVar(MEStreamStopped, GUID_NULL, S_OK, nullptr);
}

void FluxoMidia::Desligar() {
    PararTrabalhador();
    ComPtr<IMFMediaEventQueue> fila;
    {
        TravaEscopo t(m_trava);
        if (m_desligado) return;
        m_desligado = true;
        m_estado = MF_STREAM_STATE_STOPPED;
        m_tokens.clear();
        m_fonte = nullptr;
        fila = m_fila;
    }
    if (fila) fila->Shutdown();
}

HRESULT FluxoMidia::ObterAtributos(IMFAttributes** atributos) {
    if (!atributos) return E_POINTER;
    TravaEscopo t(m_trava);
    if (m_desligado) return MF_E_SHUTDOWN;
    return m_atributos.CopyTo(atributos);
}

void FluxoMidia::IniciarTrabalhador() {
    if (m_trabalhador.joinable()) return;
    ResetEvent(m_eventoParar);
    m_trabalhador = std::thread([this] { LacoTrabalhador(); });
}

void FluxoMidia::PararTrabalhador() {
    if (!m_trabalhador.joinable()) return;
    if (m_trabalhador.get_id() == std::this_thread::get_id()) {
        m_trabalhador.detach();
        return;
    }
    SetEvent(m_eventoParar);
    m_trabalhador.join();
}

HRESULT FluxoMidia::GerarAmostra(UINT32 largura, UINT32 altura, IUnknown* token, IMFSample** amostra) {
    const DWORD tamanho = largura * altura * 3 / 2;
    ComPtr<IMFMediaBuffer> buffer;
    HRESULT hr = MFCreateMemoryBuffer(tamanho, &buffer);
    if (FAILED(hr)) return hr;

    BYTE* dados = nullptr;
    if (FAILED(hr = buffer->Lock(&dados, nullptr, nullptr))) return hr;
    m_leitor.ObterQuadro(dados, largura, altura);
    buffer->Unlock();
    if (FAILED(hr = buffer->SetCurrentLength(tamanho))) return hr;

    ComPtr<IMFSample> s;
    if (FAILED(hr = MFCreateSample(&s))) return hr;
    if (FAILED(hr = s->AddBuffer(buffer.Get()))) return hr;
    if (FAILED(hr = s->SetSampleTime(MFGetSystemTime()))) return hr;
    if (FAILED(hr = s->SetSampleDuration(DURACAO_QUADRO_100NS))) return hr;
    if (token && FAILED(hr = s->SetUnknown(MFSampleExtension_Token, token))) return hr;
    *amostra = s.Detach();
    return S_OK;
}

void FluxoMidia::LacoTrabalhador() {
    const HRESULT hrCom = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    HANDLE temporizador =
        CreateWaitableTimerExW(nullptr, nullptr, CREATE_WAITABLE_TIMER_HIGH_RESOLUTION, TIMER_ALL_ACCESS);
    if (!temporizador) temporizador = CreateWaitableTimerW(nullptr, FALSE, nullptr);

    LONGLONG proximo = MFGetSystemTime();
    const HANDLE esperaPedido[2] = {m_eventoParar, m_eventoPedido};
    bool sair = false;

    while (!sair) {
        if (WaitForMultipleObjects(2, esperaPedido, FALSE, INFINITE) != WAIT_OBJECT_0 + 1) break;

        // Atende todos os pedidos pendentes, cadenciando a 30 fps.
        for (;;) {
            ComPtr<IUnknown> token;
            UINT32 largura = 0, altura = 0;
            {
                TravaEscopo t(m_trava);
                if (m_desligado || m_estado != MF_STREAM_STATE_RUNNING || m_tokens.empty()) break;
                token = m_tokens.front();
                m_tokens.pop_front();
                largura = m_largura;
                altura = m_altura;
            }

            const LONGLONG agora = MFGetSystemTime();
            if (proximo > agora && temporizador) {
                LARGE_INTEGER atraso;
                atraso.QuadPart = -(proximo - agora);
                SetWaitableTimer(temporizador, &atraso, 0, nullptr, nullptr, FALSE);
                const HANDLE esperaTempo[2] = {m_eventoParar, temporizador};
                if (WaitForMultipleObjects(2, esperaTempo, FALSE, INFINITE) == WAIT_OBJECT_0) {
                    sair = true;
                    break;
                }
            } else if (agora - proximo > DURACAO_QUADRO_100NS) {
                proximo = agora;  // atrasou demais: realinha em vez de disparar rajada
            }
            proximo += DURACAO_QUADRO_100NS;

            ComPtr<IMFSample> amostra;
            if (SUCCEEDED(GerarAmostra(largura, altura, token.Get(), &amostra))) {
                m_fila->QueueEventParamUnk(MEMediaSample, GUID_NULL, S_OK, amostra.Get());
            }
        }
    }

    if (temporizador) CloseHandle(temporizador);
    m_leitor.Fechar();
    if (SUCCEEDED(hrCom)) CoUninitialize();
}
