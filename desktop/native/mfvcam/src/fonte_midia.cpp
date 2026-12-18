#include "fonte_midia.h"

#include <new>

FonteMidia::FonteMidia() { ObjetoCriado(); }

FonteMidia::~FonteMidia() {
    if (m_fluxo) m_fluxo->Desligar();
    if (m_baseShm) UnmapViewOfFile(m_baseShm);
    if (m_mapaShm) CloseHandle(m_mapaShm);
    ObjetoDestruido();
}

HRESULT FonteMidia::Criar(FonteMidia** saida) {
    if (!saida) return E_POINTER;
    *saida = nullptr;
    auto* fonte = new (std::nothrow) FonteMidia();
    if (!fonte) return E_OUTOFMEMORY;
    HRESULT hr = fonte->Inicializar();
    if (FAILED(hr)) {
        fonte->Shutdown();
        fonte->Release();
        return hr;
    }
    *saida = fonte;
    return S_OK;
}

HRESULT FonteMidia::Inicializar() {
    HRESULT hr = MFCreateAttributes(&m_atributos, 2);
    if (FAILED(hr)) return hr;

    // Falha não é fatal: o leitor do fluxo tenta de novo a cada ~1 s.
    CriarOuAbrirMapeamento(&m_mapaShm, &m_baseShm);

    // Perfis de sensor (Windows Studio / apps modernos consultam esta coleção). Falha não é fatal.
    ComPtr<IMFSensorProfileCollection> colecao;
    if (SUCCEEDED(MFCreateSensorProfileCollection(&colecao))) {
        ComPtr<IMFSensorProfile> perfil;
        if (SUCCEEDED(MFCreateSensorProfile(KSCAMERAPROFILE_Legacy, 0, nullptr, &perfil)) &&
            SUCCEEDED(perfil->AddProfileFilter(ID_FLUXO, L"((RES==;FRT<=30,1;SUT==))"))) {
            colecao->AddProfile(perfil.Get());
        }
        m_atributos->SetUnknown(MF_DEVICEMFT_SENSORPROFILE_COLLECTION, colecao.Get());
    }

    if (FAILED(hr = FluxoMidia::Criar(this, ID_FLUXO, &m_fluxo))) return hr;

    IMFStreamDescriptor* descritores[] = {m_fluxo->Descritor()};
    if (FAILED(hr = MFCreatePresentationDescriptor(1, descritores, &m_descritor))) return hr;
    if (FAILED(hr = m_descritor->SelectStream(0))) return hr;

    return MFCreateEventQueue(&m_fila);
}

// ---------------------------------------------------------------------------
// IUnknown
// ---------------------------------------------------------------------------
STDMETHODIMP FonteMidia::QueryInterface(REFIID riid, void** ppv) {
    if (!ppv) return E_POINTER;
    if (riid == __uuidof(IUnknown) || riid == __uuidof(IMFMediaEventGenerator) ||
        riid == __uuidof(IMFMediaSource) || riid == __uuidof(IMFMediaSourceEx)) {
        *ppv = static_cast<IMFMediaSourceEx*>(this);
    } else if (riid == __uuidof(IKsControl)) {
        *ppv = static_cast<IKsControl*>(this);
    } else {
        *ppv = nullptr;
        return E_NOINTERFACE;
    }
    AddRef();
    return S_OK;
}

STDMETHODIMP_(ULONG) FonteMidia::AddRef() { return static_cast<ULONG>(++m_ref); }

STDMETHODIMP_(ULONG) FonteMidia::Release() {
    const long restante = --m_ref;
    if (restante == 0) delete this;
    return static_cast<ULONG>(restante);
}

// ---------------------------------------------------------------------------
// IMFMediaEventGenerator
// ---------------------------------------------------------------------------
STDMETHODIMP FonteMidia::GetEvent(DWORD flags, IMFMediaEvent** evento) {
    ComPtr<IMFMediaEventQueue> fila;
    {
        TravaEscopo t(m_trava);
        if (m_desligado) return MF_E_SHUTDOWN;
        fila = m_fila;
    }
    return fila->GetEvent(flags, evento);
}

STDMETHODIMP FonteMidia::BeginGetEvent(IMFAsyncCallback* callback, IUnknown* estado) {
    TravaEscopo t(m_trava);
    if (m_desligado) return MF_E_SHUTDOWN;
    return m_fila->BeginGetEvent(callback, estado);
}

STDMETHODIMP FonteMidia::EndGetEvent(IMFAsyncResult* resultado, IMFMediaEvent** evento) {
    TravaEscopo t(m_trava);
    if (m_desligado) return MF_E_SHUTDOWN;
    return m_fila->EndGetEvent(resultado, evento);
}

STDMETHODIMP FonteMidia::QueueEvent(MediaEventType tipo, REFGUID estendido, HRESULT status,
                                    const PROPVARIANT* valor) {
    TravaEscopo t(m_trava);
    if (m_desligado) return MF_E_SHUTDOWN;
    return m_fila->QueueEventParamVar(tipo, estendido, status, valor);
}

// ---------------------------------------------------------------------------
// IMFMediaSource
// ---------------------------------------------------------------------------
STDMETHODIMP FonteMidia::GetCharacteristics(DWORD* caracteristicas) {
    if (!caracteristicas) return E_POINTER;
    TravaEscopo t(m_trava);
    if (m_desligado) return MF_E_SHUTDOWN;
    *caracteristicas = MFMEDIASOURCE_IS_LIVE;
    return S_OK;
}

STDMETHODIMP FonteMidia::CreatePresentationDescriptor(IMFPresentationDescriptor** descritor) {
    if (!descritor) return E_POINTER;
    TravaEscopo t(m_trava);
    if (m_desligado) return MF_E_SHUTDOWN;
    return m_descritor->Clone(descritor);
}

STDMETHODIMP FonteMidia::Start(IMFPresentationDescriptor* descritor, const GUID* formatoTempo,
                               const PROPVARIANT* posicaoInicial) {
    if (!descritor) return E_INVALIDARG;
    if (formatoTempo && *formatoTempo != GUID_NULL) return MF_E_UNSUPPORTED_TIME_FORMAT;

    ComPtr<FluxoMidia> fluxo;
    ComPtr<IMFMediaEventQueue> fila;
    bool estavaSelecionado = false;
    bool selecionar = false;
    {
        TravaEscopo t(m_trava);
        if (m_desligado) return MF_E_SHUTDOWN;
        fluxo = m_fluxo;
        fila = m_fila;

        DWORD total = 0;
        HRESULT hr = descritor->GetStreamDescriptorCount(&total);
        if (FAILED(hr)) return hr;
        for (DWORD i = 0; i < total; ++i) {
            BOOL selecionado = FALSE;
            ComPtr<IMFStreamDescriptor> sd;
            if (FAILED(hr = descritor->GetStreamDescriptorByIndex(i, &selecionado, &sd))) return hr;
            DWORD id = 0;
            if (FAILED(hr = sd->GetStreamIdentifier(&id))) return hr;
            if (id != ID_FLUXO) return MF_E_INVALIDSTREAMNUMBER;

            // Se o tipo atual foi definido no descritor recebido, propaga ao nosso.
            ComPtr<IMFMediaTypeHandler> origem, destino;
            ComPtr<IMFMediaType> tipo;
            if (selecionado && SUCCEEDED(sd->GetMediaTypeHandler(&origem)) &&
                SUCCEEDED(origem->GetCurrentMediaType(&tipo)) &&
                SUCCEEDED(m_fluxo->Descritor()->GetMediaTypeHandler(&destino))) {
                destino->SetCurrentMediaType(tipo.Get());
            }
            selecionar = selecionado != FALSE;
        }
        estavaSelecionado = m_fluxoSelecionado;
        m_fluxoSelecionado = selecionar;
        if (selecionar)
            m_descritor->SelectStream(0);
        else
            m_descritor->DeselectStream(0);
    }

    HRESULT hr = S_OK;
    if (selecionar) {
        IUnknown* unk = static_cast<IMFMediaStream2*>(fluxo.Get());
        hr = fila->QueueEventParamUnk(estavaSelecionado ? MEUpdatedStream : MENewStream, GUID_NULL, S_OK, unk);
        if (FAILED(hr)) return hr;
        if (FAILED(hr = fluxo->Iniciar(posicaoInicial))) return hr;
    } else if (estavaSelecionado) {
        fluxo->Parar();
    }

    PROPVARIANT tempo;
    PropVariantInit(&tempo);
    if (posicaoInicial && posicaoInicial->vt != VT_EMPTY) {
        PropVariantCopy(&tempo, posicaoInicial);
    } else {
        tempo.vt = VT_I8;
        tempo.hVal.QuadPart = MFGetSystemTime();
    }
    hr = fila->QueueEventParamVar(MESourceStarted, GUID_NULL, S_OK, &tempo);
    PropVariantClear(&tempo);
    return hr;
}

STDMETHODIMP FonteMidia::Stop() {
    ComPtr<FluxoMidia> fluxo;
    ComPtr<IMFMediaEventQueue> fila;
    bool selecionado;
    {
        TravaEscopo t(m_trava);
        if (m_desligado) return MF_E_SHUTDOWN;
        fluxo = m_fluxo;
        fila = m_fila;
        selecionado = m_fluxoSelecionado;
    }
    if (selecionado) fluxo->Parar();
    return fila->QueueEventParamVar(MESourceStopped, GUID_NULL, S_OK, nullptr);
}

STDMETHODIMP FonteMidia::Pause() {
    TravaEscopo t(m_trava);
    if (m_desligado) return MF_E_SHUTDOWN;
    return MF_E_INVALID_STATE_TRANSITION;  // fonte ao vivo não pausa
}

STDMETHODIMP FonteMidia::Shutdown() {
    ComPtr<FluxoMidia> fluxo;
    ComPtr<IMFMediaEventQueue> fila;
    {
        TravaEscopo t(m_trava);
        if (m_desligado) return MF_E_SHUTDOWN;
        m_desligado = true;
        fluxo.Swap(m_fluxo);
        fila.Swap(m_fila);
    }
    if (fluxo) fluxo->Desligar();
    if (fila) fila->Shutdown();
    return S_OK;
}

// ---------------------------------------------------------------------------
// IMFMediaSourceEx
// ---------------------------------------------------------------------------
STDMETHODIMP FonteMidia::GetSourceAttributes(IMFAttributes** atributos) {
    if (!atributos) return E_POINTER;
    TravaEscopo t(m_trava);
    if (m_desligado) return MF_E_SHUTDOWN;
    return m_atributos.CopyTo(atributos);
}

STDMETHODIMP FonteMidia::GetStreamAttributes(DWORD identificador, IMFAttributes** atributos) {
    if (!atributos) return E_POINTER;
    ComPtr<FluxoMidia> fluxo;
    {
        TravaEscopo t(m_trava);
        if (m_desligado) return MF_E_SHUTDOWN;
        if (identificador != ID_FLUXO) return MF_E_INVALIDSTREAMNUMBER;
        fluxo = m_fluxo;
    }
    return fluxo->ObterAtributos(atributos);
}

STDMETHODIMP FonteMidia::SetD3DManager(IUnknown*) {
    // Amostras em memória de sistema; o gerenciador D3D é ignorado.
    TravaEscopo t(m_trava);
    if (m_desligado) return MF_E_SHUTDOWN;
    return S_OK;
}

// ---------------------------------------------------------------------------
// IKsControl: nenhum conjunto de propriedades KS é suportado.
// ---------------------------------------------------------------------------
STDMETHODIMP FonteMidia::KsProperty(PKSPROPERTY, ULONG, LPVOID, ULONG, ULONG* bytesRetornados) {
    if (bytesRetornados) *bytesRetornados = 0;
    return HR_KS_NAO_SUPORTADO;
}

STDMETHODIMP FonteMidia::KsMethod(PKSMETHOD, ULONG, LPVOID, ULONG, ULONG* bytesRetornados) {
    if (bytesRetornados) *bytesRetornados = 0;
    return HR_KS_NAO_SUPORTADO;
}

STDMETHODIMP FonteMidia::KsEvent(PKSEVENT, ULONG, LPVOID, ULONG, ULONG* bytesRetornados) {
    if (bytesRetornados) *bytesRetornados = 0;
    return HR_KS_NAO_SUPORTADO;
}
