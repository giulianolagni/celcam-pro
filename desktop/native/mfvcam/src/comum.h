// Definições comuns da câmera virtual nativa do CelCam Pro (Media Foundation).
// Contrato de memória compartilhada documentado em ../README.md (fonte única de verdade:
// os static_assert abaixo travam os offsets e o README precisa acompanhar).
#pragma once

#ifndef NOMINMAX
#define NOMINMAX
#endif

#include <windows.h>
#include <unknwn.h>
#include <mfapi.h>
#include <mfidl.h>
#include <mferror.h>
#include <ks.h>
#include <ksproxy.h>  // IKsControl (definição de modo usuário)
#include <ksmedia.h>
#include <wrl/client.h>

#include <atomic>
#include <cstddef>
#include <cstdint>

using Microsoft::WRL::ComPtr;

// ---------------------------------------------------------------------------
// Identidade COM exclusiva do CelCam Pro
// ---------------------------------------------------------------------------
// {32AF9141-1EA2-481B-A49D-CA652DE4290B}
inline constexpr GUID CLSID_CelCamMFVCam = {
    0x32af9141, 0x1ea2, 0x481b, {0xa4, 0x9d, 0xca, 0x65, 0x2d, 0xe4, 0x29, 0x0b}};
inline constexpr wchar_t CLSID_CelCamMFVCam_Texto[] = L"{32AF9141-1EA2-481B-A49D-CA652DE4290B}";
inline constexpr wchar_t NOME_CAMERA_VIRTUAL[] = L"CelCam Pro";
inline constexpr wchar_t DESCRICAO_CLASSE_COM[] = L"CelCam Pro - Fonte de Câmera Virtual (Media Foundation)";

// ---------------------------------------------------------------------------
// Formato de vídeo servido
// ---------------------------------------------------------------------------
inline constexpr UINT32 QUADROS_POR_SEGUNDO = 30;
inline constexpr LONGLONG DURACAO_QUADRO_100NS = 10'000'000LL / QUADROS_POR_SEGUNDO;  // 333333

struct ResolucaoSuportada {
    UINT32 largura;
    UINT32 altura;
};
// A primeira é o tipo de mídia padrão do fluxo.
inline constexpr ResolucaoSuportada RESOLUCOES_SUPORTADAS[] = {{1280, 720}, {1920, 1080}};

// ---------------------------------------------------------------------------
// Memória compartilhada (contrato com o backend Python — ver README.md)
// ---------------------------------------------------------------------------
inline constexpr wchar_t NOME_MEMORIA_COMPARTILHADA[] = L"Global\\CelCamPro_MFVCam_Shm";
inline constexpr wchar_t SDDL_MEMORIA_COMPARTILHADA[] = L"D:(A;;GA;;;WD)";

inline constexpr uint32_t SHM_MAGIC = 0x4D564343u;    // bytes "CCVM" em little-endian
inline constexpr uint32_t SHM_VERSAO = 1u;
inline constexpr uint32_t SHM_FORMATO_NV12 = 0x3231564Eu;  // FourCC 'NV12'
inline constexpr uint32_t SHM_OFFSET_DADOS = 4096u;         // início do quadro NV12 (alinhado à página)
inline constexpr uint32_t SHM_CAPACIDADE_DADOS = 1920u * 1080u * 3u / 2u;  // 3.110.400 bytes
inline constexpr uint32_t SHM_TAMANHO_MAPA = SHM_OFFSET_DADOS + SHM_CAPACIDADE_DADOS;  // 3.114.496 bytes
inline constexpr ULONGLONG SHM_LIMITE_SEM_SINAL_MS = 1000;  // sem quadro novo além disso => preto

// Cabeçalho no início do mapeamento. Todos os campos são little-endian, alinhamento natural.
struct CabecalhoShm {
    uint32_t magic;            // 0  SHM_MAGIC
    uint32_t version;          // 4  SHM_VERSAO
    uint32_t width;            // 8  largura do quadro escrito (px, par)
    uint32_t height;           // 12 altura do quadro escrito (px, par)
    uint32_t stride;           // 16 bytes por linha (plano Y e plano UV)
    uint32_t format;           // 20 SHM_FORMATO_NV12
    uint64_t frame_seq;        // 24 seqlock: ímpar = escrita em andamento; par = quadro estável
    int64_t timestamp_100ns;   // 32 FILETIME UTC do quadro (informativo)
    uint32_t active;           // 40 1 = escritor enviando; 0 = sem sinal (DLL envia preto)
    uint32_t data_offset;      // 44 SHM_OFFSET_DADOS (informativo)
    uint32_t consumer_width;   // 48 escrito pela DLL: largura negociada pelo app consumidor
    uint32_t consumer_height;  // 52 escrito pela DLL: altura negociada pelo app consumidor
    uint32_t data_capacity;    // 56 SHM_CAPACIDADE_DADOS (informativo)
    uint32_t reserved;         // 60 zero
};
static_assert(sizeof(CabecalhoShm) == 64, "cabeçalho deve ter 64 bytes");
static_assert(offsetof(CabecalhoShm, magic) == 0);
static_assert(offsetof(CabecalhoShm, version) == 4);
static_assert(offsetof(CabecalhoShm, width) == 8);
static_assert(offsetof(CabecalhoShm, height) == 12);
static_assert(offsetof(CabecalhoShm, stride) == 16);
static_assert(offsetof(CabecalhoShm, format) == 20);
static_assert(offsetof(CabecalhoShm, frame_seq) == 24);
static_assert(offsetof(CabecalhoShm, timestamp_100ns) == 32);
static_assert(offsetof(CabecalhoShm, active) == 40);
static_assert(offsetof(CabecalhoShm, data_offset) == 44);
static_assert(offsetof(CabecalhoShm, consumer_width) == 48);
static_assert(offsetof(CabecalhoShm, consumer_height) == 52);
static_assert(offsetof(CabecalhoShm, data_capacity) == 56);
static_assert(SHM_TAMANHO_MAPA == 3114496u);

// ---------------------------------------------------------------------------
// Contagem global de objetos/locks para DllCanUnloadNow
// ---------------------------------------------------------------------------
extern HMODULE g_modulo;
extern std::atomic<long> g_contadorObjetos;

inline void ObjetoCriado() { g_contadorObjetos.fetch_add(1); }
inline void ObjetoDestruido() { g_contadorObjetos.fetch_sub(1); }

// Trava SRW com escopo.
class TravaEscopo {
public:
    explicit TravaEscopo(SRWLOCK& trava) : m_trava(trava) { AcquireSRWLockExclusive(&m_trava); }
    ~TravaEscopo() { ReleaseSRWLockExclusive(&m_trava); }
    TravaEscopo(const TravaEscopo&) = delete;
    TravaEscopo& operator=(const TravaEscopo&) = delete;

private:
    SRWLOCK& m_trava;
};

// Erro padrão do IKsControl para conjuntos de propriedades não suportados.
inline constexpr HRESULT HR_KS_NAO_SUPORTADO = HRESULT_FROM_WIN32(ERROR_SET_NOT_FOUND);
