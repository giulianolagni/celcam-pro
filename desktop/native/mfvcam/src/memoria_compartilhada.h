// Leitor do quadro NV12 publicado pelo CelCam Pro Desktop em Global\CelCamPro_MFVCam_Shm.
#pragma once

#include "comum.h"

#include <vector>

// Cria-ou-abre Global\CelCamPro_MFVCam_Shm (DACL D:(A;;GA;;;WD), tamanho SHM_TAMANHO_MAPA) e mapeia
// a visão inteira. Se criou, inicializa os campos estáticos do cabeçalho. Retorna false se indisponível.
bool CriarOuAbrirMapeamento(HANDLE* mapaSaida, uint8_t** baseSaida);

class LeitorMemoriaCompartilhada {
public:
    LeitorMemoriaCompartilhada() = default;
    ~LeitorMemoriaCompartilhada();
    LeitorMemoriaCompartilhada(const LeitorMemoriaCompartilhada&) = delete;
    LeitorMemoriaCompartilhada& operator=(const LeitorMemoriaCompartilhada&) = delete;

    // Preenche `destino` (NV12 contíguo, stride = largura) com o quadro mais recente,
    // redimensionado por vizinho mais próximo se necessário. Sem sinal => preto (Y=16, UV=128).
    void ObterQuadro(uint8_t* destino, uint32_t largura, uint32_t altura);

    void Fechar();

    static void PreencherPreto(uint8_t* destino, uint32_t largura, uint32_t altura);

private:
    bool Abrir();
    uint64_t LerSequencia() const;
    bool CopiarQuadro(const CabecalhoShm& cab, std::vector<uint8_t>& saida, uint32_t largura,
                      uint32_t altura);

    HANDLE m_mapa = nullptr;
    uint8_t* m_base = nullptr;
    ULONGLONG m_ultimaTentativaMs = 0;
    bool m_jaTentou = false;

    std::vector<uint8_t> m_cache;    // último quadro válido na resolução do consumidor
    std::vector<uint8_t> m_rascunho; // cópia em andamento (validada pelo seqlock)
    uint32_t m_cacheLargura = 0;
    uint32_t m_cacheAltura = 0;
    bool m_cacheValido = false;
    uint64_t m_ultimaSequencia = UINT64_MAX;
    ULONGLONG m_tickUltimaMudancaMs = 0;

    std::vector<uint32_t> m_mapaX;   // colunas de origem (plano Y) para o redimensionamento
    std::vector<uint32_t> m_mapaXuv; // colunas de origem (pares UV)
};
