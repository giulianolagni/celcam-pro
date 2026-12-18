// Servidor COM in-process + API C de controle da câmera virtual (MFCreateVirtualCamera).
#include "ativador.h"
#include "comum.h"

#include <mfvirtualcamera.h>

#include <mutex>
#include <new>
#include <thread>

HMODULE g_modulo = nullptr;
std::atomic<long> g_contadorObjetos{0};

namespace {

std::atomic<long> g_travasServidor{0};

// ---------------------------------------------------------------------------
// Fábrica de classe: entrega o IMFActivate da fonte virtual
// ---------------------------------------------------------------------------
class FabricaClasse final : public IClassFactory {
public:
    STDMETHODIMP QueryInterface(REFIID riid, void** ppv) override {
        if (!ppv) return E_POINTER;
        if (riid == __uuidof(IUnknown) || riid == __uuidof(IClassFactory)) {
            *ppv = static_cast<IClassFactory*>(this);
            AddRef();
            return S_OK;
        }
        *ppv = nullptr;
        return E_NOINTERFACE;
    }
    // Objeto estático: contagem de referência simbólica.
    STDMETHODIMP_(ULONG) AddRef() override { return 2; }
    STDMETHODIMP_(ULONG) Release() override { return 1; }

    STDMETHODIMP CreateInstance(IUnknown* externo, REFIID riid, void** ppv) override {
        if (!ppv) return E_POINTER;
        *ppv = nullptr;
        if (externo) return CLASS_E_NOAGGREGATION;
        Ativador* ativador = nullptr;
        HRESULT hr = Ativador::Criar(&ativador);
        if (FAILED(hr)) return hr;
        hr = ativador->QueryInterface(riid, ppv);
        ativador->Release();
        return hr;
    }
    STDMETHODIMP LockServer(BOOL travar) override {
        if (travar)
            ++g_travasServidor;
        else
            --g_travasServidor;
        return S_OK;
    }
};

FabricaClasse g_fabrica;

// ---------------------------------------------------------------------------
// Registro (HKLM, pois o Frame Server roda como LOCAL SERVICE)
// ---------------------------------------------------------------------------
constexpr wchar_t CHAVE_BASE[] = L"Software\\Classes\\CLSID\\";

HRESULT DefinirValor(HKEY chave, const wchar_t* nome, const wchar_t* valor) {
    const DWORD bytes = static_cast<DWORD>((wcslen(valor) + 1) * sizeof(wchar_t));
    return HRESULT_FROM_WIN32(
        RegSetValueExW(chave, nome, 0, REG_SZ, reinterpret_cast<const BYTE*>(valor), bytes));
}

// ---------------------------------------------------------------------------
// Estado da câmera virtual criada por celcam_vcam_iniciar
// ---------------------------------------------------------------------------
std::mutex g_travaCamera;
IMFVirtualCamera* g_camera = nullptr;
bool g_mfIniciado = false;
CO_MTA_USAGE_COOKIE g_cookieMta = nullptr;

// Executa `funcao` numa thread MTA dedicada (o chamador pode ser STA, ex.: thread do Qt).
template <class F>
HRESULT ExecutarEmMta(F&& funcao) {
    HRESULT resultado = E_FAIL;
    std::thread trabalhador([&] {
        const HRESULT hrCom = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
        resultado = funcao();
        if (SUCCEEDED(hrCom)) CoUninitialize();
    });
    trabalhador.join();
    return resultado;
}

}  // namespace

// ---------------------------------------------------------------------------
// DllMain e exports COM
// ---------------------------------------------------------------------------
BOOL APIENTRY DllMain(HMODULE modulo, DWORD motivo, LPVOID) {
    if (motivo == DLL_PROCESS_ATTACH) {
        g_modulo = modulo;
        DisableThreadLibraryCalls(modulo);
    }
    return TRUE;
}

STDAPI DllGetClassObject(REFCLSID clsid, REFIID riid, LPVOID* ppv) {
    if (!ppv) return E_POINTER;
    *ppv = nullptr;
    if (clsid != CLSID_CelCamMFVCam) return CLASS_E_CLASSNOTAVAILABLE;
    return g_fabrica.QueryInterface(riid, ppv);
}

STDAPI DllCanUnloadNow() {
    return (g_contadorObjetos.load() == 0 && g_travasServidor.load() == 0) ? S_OK : S_FALSE;
}

STDAPI DllRegisterServer() {
    wchar_t caminho[MAX_PATH];
    const DWORD n = GetModuleFileNameW(g_modulo, caminho, MAX_PATH);
    if (n == 0 || n >= MAX_PATH) return HRESULT_FROM_WIN32(GetLastError());

    wchar_t chaveClsid[128];
    swprintf_s(chaveClsid, L"%s%s", CHAVE_BASE, CLSID_CelCamMFVCam_Texto);

    HKEY chave = nullptr;
    LSTATUS st = RegCreateKeyExW(HKEY_LOCAL_MACHINE, chaveClsid, 0, nullptr, 0, KEY_WRITE, nullptr, &chave, nullptr);
    if (st != ERROR_SUCCESS) return HRESULT_FROM_WIN32(st);
    HRESULT hr = DefinirValor(chave, nullptr, DESCRICAO_CLASSE_COM);

    HKEY inproc = nullptr;
    if (SUCCEEDED(hr)) {
        st = RegCreateKeyExW(chave, L"InprocServer32", 0, nullptr, 0, KEY_WRITE, nullptr, &inproc, nullptr);
        hr = HRESULT_FROM_WIN32(st);
    }
    if (SUCCEEDED(hr)) hr = DefinirValor(inproc, nullptr, caminho);
    if (SUCCEEDED(hr)) hr = DefinirValor(inproc, L"ThreadingModel", L"Both");
    if (inproc) RegCloseKey(inproc);
    RegCloseKey(chave);
    return hr;
}

STDAPI DllUnregisterServer() {
    wchar_t chaveClsid[128];
    swprintf_s(chaveClsid, L"%s%s", CHAVE_BASE, CLSID_CelCamMFVCam_Texto);
    const LSTATUS st = RegDeleteTreeW(HKEY_LOCAL_MACHINE, chaveClsid);
    if (st == ERROR_SUCCESS || st == ERROR_FILE_NOT_FOUND) return S_OK;
    return HRESULT_FROM_WIN32(st);
}

// ---------------------------------------------------------------------------
// API C exportada para o CelCam Pro Desktop (ctypes)
// ---------------------------------------------------------------------------
extern "C" __declspec(dllexport) HRESULT __cdecl celcam_vcam_iniciar(void) {
    std::lock_guard<std::mutex> trava(g_travaCamera);
    if (g_camera) return S_FALSE;  // já ativa

    if (!g_cookieMta) CoIncrementMTAUsage(&g_cookieMta);  // mantém o MTA vivo entre chamadas

    return ExecutarEmMta([]() -> HRESULT {
        HRESULT hr = S_OK;
        if (!g_mfIniciado) {
            hr = MFStartup(MF_VERSION, MFSTARTUP_FULL);
            if (FAILED(hr)) return hr;
            g_mfIniciado = true;
        }
        IMFVirtualCamera* camera = nullptr;
        hr = MFCreateVirtualCamera(MFVirtualCameraType_SoftwareCameraSource, MFVirtualCameraLifetime_Session,
                                   MFVirtualCameraAccess_CurrentUser, NOME_CAMERA_VIRTUAL,
                                   CLSID_CelCamMFVCam_Texto, nullptr, 0, &camera);
        if (FAILED(hr)) return hr;
        hr = camera->Start(nullptr);
        if (FAILED(hr)) {
            camera->Shutdown();
            camera->Release();
            return hr;
        }
        g_camera = camera;
        return S_OK;
    });
}

extern "C" __declspec(dllexport) HRESULT __cdecl celcam_vcam_parar(void) {
    std::lock_guard<std::mutex> trava(g_travaCamera);
    if (!g_camera && !g_mfIniciado) return S_FALSE;

    const HRESULT hr = ExecutarEmMta([]() -> HRESULT {
        HRESULT r = S_OK;
        if (g_camera) {
            g_camera->Stop();
            r = g_camera->Shutdown();
            g_camera->Release();
            g_camera = nullptr;
        }
        if (g_mfIniciado) {
            MFShutdown();
            g_mfIniciado = false;
        }
        return r;
    });
    if (g_cookieMta) {
        CoDecrementMTAUsage(g_cookieMta);
        g_cookieMta = nullptr;
    }
    return hr;
}

extern "C" __declspec(dllexport) int __cdecl celcam_vcam_ativa(void) {
    std::lock_guard<std::mutex> trava(g_travaCamera);
    return g_camera ? 1 : 0;
}
