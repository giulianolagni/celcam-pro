#include "ativador.h"

#include <new>

Ativador::Ativador() { ObjetoCriado(); }

Ativador::~Ativador() { ObjetoDestruido(); }

HRESULT Ativador::Criar(Ativador** saida) {
    if (!saida) return E_POINTER;
    *saida = nullptr;
    auto* ativador = new (std::nothrow) Ativador();
    if (!ativador) return E_OUTOFMEMORY;
    HRESULT hr = MFCreateAttributes(&ativador->m_attr, 4);
    if (FAILED(hr)) {
        ativador->Release();
        return hr;
    }
    *saida = ativador;
    return S_OK;
}

STDMETHODIMP Ativador::QueryInterface(REFIID riid, void** ppv) {
    if (!ppv) return E_POINTER;
    if (riid == __uuidof(IUnknown) || riid == __uuidof(IMFAttributes) || riid == __uuidof(IMFActivate)) {
        *ppv = static_cast<IMFActivate*>(this);
        AddRef();
        return S_OK;
    }
    *ppv = nullptr;
    return E_NOINTERFACE;
}

STDMETHODIMP_(ULONG) Ativador::AddRef() { return static_cast<ULONG>(++m_ref); }

STDMETHODIMP_(ULONG) Ativador::Release() {
    const long restante = --m_ref;
    if (restante == 0) delete this;
    return static_cast<ULONG>(restante);
}

STDMETHODIMP Ativador::ActivateObject(REFIID riid, void** ppv) {
    if (!ppv) return E_POINTER;
    *ppv = nullptr;
    TravaEscopo t(m_trava);
    if (!m_fonte) {
        HRESULT hr = FonteMidia::Criar(&m_fonte);
        if (FAILED(hr)) return hr;
    }
    return m_fonte->QueryInterface(riid, ppv);
}

STDMETHODIMP Ativador::ShutdownObject() {
    ComPtr<FonteMidia> fonte;
    {
        TravaEscopo t(m_trava);
        fonte.Swap(m_fonte);
    }
    if (fonte) fonte->Shutdown();
    return S_OK;
}

STDMETHODIMP Ativador::DetachObject() {
    TravaEscopo t(m_trava);
    m_fonte.Reset();
    return S_OK;
}
