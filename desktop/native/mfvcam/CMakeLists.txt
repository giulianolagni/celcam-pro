# Câmera virtual nativa do CelCam Pro (Windows 11, Media Foundation).
# Build recomendado: scripts/build_mfvcam.ps1 (Release x64, MSVC).
cmake_minimum_required(VERSION 3.20)
project(celcam_mfvcam LANGUAGES CXX)

if(NOT WIN32)
    message(FATAL_ERROR "celcam_mfvcam só compila no Windows (Media Foundation).")
endif()

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
# CRT estático: nem o Frame Server nem o usuário final precisam do VC++ Redistributable.
set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")

add_library(celcam_mfvcam SHARED
    src/comum.h
    src/memoria_compartilhada.h
    src/memoria_compartilhada.cpp
    src/fluxo_midia.h
    src/fluxo_midia.cpp
    src/fonte_midia.h
    src/fonte_midia.cpp
    src/ativador.h
    src/ativador.cpp
    src/dll.cpp
    src/celcam_mfvcam.def
)

target_compile_definitions(celcam_mfvcam PRIVATE
    UNICODE _UNICODE NOMINMAX
    WINVER=0x0A00 _WIN32_WINNT=0x0A00 NTDDI_VERSION=0x0A00000C
)
target_compile_options(celcam_mfvcam PRIVATE /W4 /permissive- /EHsc /utf-8)

target_link_libraries(celcam_mfvcam PRIVATE
    mfplat mfuuid mfsensorgroup ole32 advapi32
)
