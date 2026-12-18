#include "memoria_compartilhada.h"

#include <sddl.h>

#include <cstring>

LeitorMemoriaCompartilhada::~LeitorMemoriaCompartilhada() { Fechar(); }

void LeitorMemoriaCompartilhada::Fechar() {
    if (m_base) {
        UnmapViewOfFile(m_base);
        m_base = nullptr;
    }
    if (m_mapa) {
        CloseHandle(m_mapa);
        m_mapa = nullptr;
    }
}

bool LeitorMemoriaCompartilhada::Abrir() { return CriarOuAbrirMapeamento(&m_mapa, &m_base); }

bool CriarOuAbrirMapeamento(HANDLE* mapaSaida, uint8_t** baseSaida) {
    *mapaSaida = nullptr;
    *baseSaida = nullptr;
    // Cria-ou-abre. Dentro do Frame Server (LOCAL SERVICE, com SeCreateGlobalPrivilege) a criação
    // funciona; em processos sem o privilégio, cai no OpenFileMappingW de um mapeamento já existente.
    PSECURITY_DESCRIPTOR descritor = nullptr;
    SECURITY_ATTRIBUTES atributos{sizeof(atributos), nullptr, FALSE};
    if (ConvertStringSecurityDescriptorToSecurityDescriptorW(SDDL_MEMORIA_COMPARTILHADA, SDDL_REVISION_1,
                                                             &descritor, nullptr)) {
        atributos.lpSecurityDescriptor = descritor;
    }

    HANDLE mapa = CreateFileMappingW(INVALID_HANDLE_VALUE, &atributos, PAGE_READWRITE, 0, SHM_TAMANHO_MAPA,
                                     NOME_MEMORIA_COMPARTILHADA);
    bool jaExistia = (mapa != nullptr) && (GetLastError() == ERROR_ALREADY_EXISTS);
    if (descritor) LocalFree(descritor);

    if (!mapa) {
        mapa = OpenFileMappingW(FILE_MAP_READ | FILE_MAP_WRITE, FALSE, NOME_MEMORIA_COMPARTILHADA);
        jaExistia = true;
    }
    if (!mapa) return false;

    void* base = MapViewOfFile(mapa, FILE_MAP_READ | FILE_MAP_WRITE, 0, 0, SHM_TAMANHO_MAPA);
    if (!base) {
        CloseHandle(mapa);
        return false;
    }
    *mapaSaida = mapa;
    *baseSaida = static_cast<uint8_t*>(base);

    if (!jaExistia) {
        // Quem cria inicializa os campos estáticos; active=0 até o escritor publicar.
        auto* cab = reinterpret_cast<volatile CabecalhoShm*>(*baseSaida);
        cab->version = SHM_VERSAO;
        cab->format = SHM_FORMATO_NV12;
        cab->data_offset = SHM_OFFSET_DADOS;
        cab->data_capacity = SHM_CAPACIDADE_DADOS;
        cab->active = 0;
        MemoryBarrier();
        cab->magic = SHM_MAGIC;
    }
    return true;
}

uint64_t LeitorMemoriaCompartilhada::LerSequencia() const {
    auto* seq = reinterpret_cast<volatile LONG64*>(m_base + offsetof(CabecalhoShm, frame_seq));
    // Leitura atômica com barreira completa.
    return static_cast<uint64_t>(InterlockedCompareExchange64(seq, 0, 0));
}

void LeitorMemoriaCompartilhada::PreencherPreto(uint8_t* destino, uint32_t largura, uint32_t altura) {
    const size_t tamanhoY = static_cast<size_t>(largura) * altura;
    std::memset(destino, 16, tamanhoY);
    std::memset(destino + tamanhoY, 128, tamanhoY / 2);
}

bool LeitorMemoriaCompartilhada::CopiarQuadro(const CabecalhoShm& cab, std::vector<uint8_t>& saida,
                                              uint32_t largura, uint32_t altura) {
    const uint32_t lo = cab.width, ao = cab.height, so = cab.stride;
    if (lo < 2 || ao < 2 || (lo & 1) || (ao & 1) || so < lo) return false;
    if (static_cast<uint64_t>(so) * ao * 3 / 2 > SHM_CAPACIDADE_DADOS) return false;

    const uint8_t* origemY = m_base + SHM_OFFSET_DADOS;
    const uint8_t* origemUV = origemY + static_cast<size_t>(so) * ao;
    uint8_t* destinoY = saida.data();
    uint8_t* destinoUV = destinoY + static_cast<size_t>(largura) * altura;

    if (lo == largura && ao == altura) {
        for (uint32_t y = 0; y < altura; ++y)
            std::memcpy(destinoY + static_cast<size_t>(y) * largura, origemY + static_cast<size_t>(y) * so, largura);
        for (uint32_t y = 0; y < altura / 2; ++y)
            std::memcpy(destinoUV + static_cast<size_t>(y) * largura, origemUV + static_cast<size_t>(y) * so, largura);
        return true;
    }

    // Redimensionamento por vizinho mais próximo (resolução escrita != resolução negociada).
    m_mapaX.resize(largura);
    for (uint32_t x = 0; x < largura; ++x) m_mapaX[x] = static_cast<uint32_t>(static_cast<uint64_t>(x) * lo / largura);
    const uint32_t larguraUV = largura / 2, loUV = lo / 2;
    m_mapaXuv.resize(larguraUV);
    for (uint32_t x = 0; x < larguraUV; ++x)
        m_mapaXuv[x] = static_cast<uint32_t>(static_cast<uint64_t>(x) * loUV / larguraUV) * 2;

    for (uint32_t y = 0; y < altura; ++y) {
        const uint8_t* linha = origemY + static_cast<size_t>(static_cast<uint64_t>(y) * ao / altura) * so;
        uint8_t* d = destinoY + static_cast<size_t>(y) * largura;
        for (uint32_t x = 0; x < largura; ++x) d[x] = linha[m_mapaX[x]];
    }
    const uint32_t alturaUV = altura / 2, aoUV = ao / 2;
    for (uint32_t y = 0; y < alturaUV; ++y) {
        const uint8_t* linha = origemUV + static_cast<size_t>(static_cast<uint64_t>(y) * aoUV / alturaUV) * so;
        uint8_t* d = destinoUV + static_cast<size_t>(y) * largura;
        for (uint32_t x = 0; x < larguraUV; ++x) {
            d[2 * x] = linha[m_mapaXuv[x]];
            d[2 * x + 1] = linha[m_mapaXuv[x] + 1];
        }
    }
    return true;
}

void LeitorMemoriaCompartilhada::ObterQuadro(uint8_t* destino, uint32_t largura, uint32_t altura) {
    const size_t tamanho = static_cast<size_t>(largura) * altura * 3 / 2;
    const ULONGLONG agora = GetTickCount64();

    // Mapeamento ainda inexistente: tenta de novo a cada ~1 s sem travar o fluxo.
    if (!m_base && (!m_jaTentou || agora - m_ultimaTentativaMs >= 1000)) {
        m_jaTentou = true;
        m_ultimaTentativaMs = agora;
        Abrir();
    }

    if (m_cacheLargura != largura || m_cacheAltura != altura || m_cache.size() != tamanho) {
        m_cache.assign(tamanho, 0);
        m_rascunho.assign(tamanho, 0);
        PreencherPreto(m_cache.data(), largura, altura);
        m_cacheLargura = largura;
        m_cacheAltura = altura;
        m_cacheValido = false;
        m_ultimaSequencia = UINT64_MAX;
    }

    bool temSinal = false;
    if (m_base) {
        auto* cabVolatil = reinterpret_cast<volatile CabecalhoShm*>(m_base);
        // Informa ao escritor a resolução negociada pelo app consumidor.
        cabVolatil->consumer_width = largura;
        cabVolatil->consumer_height = altura;

        const uint64_t s1 = LerSequencia();
        CabecalhoShm cab{};
        cab.magic = cabVolatil->magic;
        cab.version = cabVolatil->version;
        cab.width = cabVolatil->width;
        cab.height = cabVolatil->height;
        cab.stride = cabVolatil->stride;
        cab.format = cabVolatil->format;
        cab.active = cabVolatil->active;

        const bool cabecalhoOk = cab.magic == SHM_MAGIC && cab.version == SHM_VERSAO &&
                                 cab.format == SHM_FORMATO_NV12 && cab.active != 0;
        if (cabecalhoOk) {
            if ((s1 & 1) == 0 && s1 != m_ultimaSequencia) {
                if (CopiarQuadro(cab, m_rascunho, largura, altura)) {
                    MemoryBarrier();
                    const uint64_t s2 = LerSequencia();
                    if (s1 == s2) {  // quadro não foi sobrescrito durante a cópia
                        m_cache.swap(m_rascunho);
                        m_cacheValido = true;
                        m_ultimaSequencia = s1;
                        m_tickUltimaMudancaMs = agora;
                    }
                }
            }
            temSinal = m_cacheValido && (agora - m_tickUltimaMudancaMs) <= SHM_LIMITE_SEM_SINAL_MS;
        }
    }

    if (temSinal)
        std::memcpy(destino, m_cache.data(), tamanho);
    else
        PreencherPreto(destino, largura, altura);
}
