# celcam_mfvcam — câmera virtual nativa do Windows 11 (Media Foundation)

DLL C++ (x64) que registra a câmera **"CelCam Pro"** via `MFCreateVirtualCamera` (Windows 11, build 22000 ou superior) sem driver nem filtro DirectShow. O CelCam Pro Desktop escreve quadros NV12 numa memória compartilhada; o serviço **Windows Camera Frame Server** carrega esta DLL (Custom Media Source) e entrega os quadros a qualquer app (Teams, Zoom, Meet, app Câmera, OBS...).

## Build

```powershell
.\scripts\build_mfvcam.ps1          # Release x64 -> desktop/vendor/mfvcam/celcam_mfvcam.dll
.\scripts\build_mfvcam.ps1 -Limpar  # build do zero
```

Requisitos: VS 2022 ou Build Tools com MSVC x64 e Windows SDK 10.0.22000 ou superior (`mfvirtualcamera.h`). O script usa `vswhere.exe` para achar o VS e `vcvars64.bat` para carregar o ambiente, e compila com o CMake + Ninja empacotados no VS. O CRT é estático (`/MT`), então nem o usuário nem o Frame Server precisam do VC++ Redistributable.

- `build/` é ignorado pelo Git (`.gitignore` local).
- `desktop/vendor/mfvcam/` **não é versionado**. Segue o padrão do `desktop/vendor/unitycapture/`: é um cache local preenchido por script. O `scripts/build_release.ps1` precisa chamar `build_mfvcam.ps1` antes do PyInstaller.

## Componentes

| Arquivo | Papel |
|---|---|
| `src/dll.cpp` | `DllMain`, fábrica COM, `DllGetClassObject` / `DllCanUnloadNow` / `DllRegisterServer` / `DllUnregisterServer`, API C |
| `src/ativador.*` | `IMFActivate` devolvido pela fábrica; `ActivateObject` cria a fonte |
| `src/fonte_midia.*` | `IMFMediaSourceEx` + `IKsControl` (fonte ao vivo, 1 fluxo, perfil de sensor Legacy) |
| `src/fluxo_midia.*` | `IMFMediaStream2` + `IKsControl`; thread cadenciada a 30 fps atende `RequestSample` |
| `src/memoria_compartilhada.*` | Leitura com seqlock, redimensionamento por vizinho mais próximo e quadro preto sem sinal |
| `src/comum.h` | CLSID, constantes e `CabecalhoShm`, com offsets travados por `static_assert` |

- **CLSID:** `{32AF9141-1EA2-481B-A49D-CA652DE4290B}`.
- **Registro:** `HKLM\Software\Classes\CLSID\{...}\InprocServer32`, com `ThreadingModel=Both`.
- **Tipos de mídia:** NV12 `1280x720` (padrão) e `1920x1080`, ambos a 30/1 fps, PAR 1:1, progressivo, stride = largura.
- **IKsControl:** devolve `HRESULT_FROM_WIN32(ERROR_SET_NOT_FOUND)` para tudo.

## API C exportada

Convenção `__cdecl`, sem argumentos. No x64 é indiferente: use `ctypes.CDLL` ou `ctypes.WinDLL`. `HRESULT` é um `int32` com sinal.

```c
HRESULT celcam_vcam_iniciar(void); // S_OK = criada e iniciada; S_FALSE (1) = já estava ativa; <0 = erro HRESULT
HRESULT celcam_vcam_parar(void);   // S_OK = parada; S_FALSE (1) = nada a parar
int     celcam_vcam_ativa(void);   // 1 se a câmera criada por este processo está ativa, senão 0
```

O que `celcam_vcam_iniciar` faz:

1. Chama `MFStartup`.
2. Chama `MFCreateVirtualCamera` com `MFVirtualCameraType_SoftwareCameraSource`, `MFVirtualCameraLifetime_Session`, `MFVirtualCameraAccess_CurrentUser`, o nome `"CelCam Pro"` e o CLSID acima.
3. Chama `IMFVirtualCamera::Start`.

Com `Lifetime_Session`, a câmera some quando o processo encerra ou quando `celcam_vcam_parar` é chamado.

As chamadas rodam numa thread MTA interna, então é seguro chamá-las da thread do Qt (STA).

Exports COM, todos `PRIVATE` no `.def`: `DllGetClassObject`, `DllCanUnloadNow`, `DllRegisterServer`, `DllUnregisterServer`.

### Pré-requisito: registro COM (Tarefa 3)

`MFCreateVirtualCamera` só funciona se o CLSID estiver registrado em HKLM. Para isso, rode `regsvr32 /s celcam_mfvcam.dll` elevado (UAC).

O Frame Server roda como **LOCAL SERVICE** e não lê arquivos dentro de `C:\Users\<usuário>\...`. Por isso a DLL precisa ser registrada a partir de um local que LOCAL SERVICE consiga ler, como `C:\Program Files\CelCam Pro\` ou `C:\ProgramData\CelCamPro\`: copie a DLL para lá antes do `regsvr32`. Se a DLL ficar num caminho ilegível, o registro "funciona", mas a câmera não abre.

## Memória compartilhada (contrato com o backend Python)

- **Nome:** `Global\CelCamPro_MFVCam_Shm`.
- **Tamanho fixo do mapeamento:** **3.114.496 bytes** (`4096 + 1920*1080*3/2`).
- **DACL:** `D:(A;;GA;;;WD)`, ou seja, Everyone com GENERIC_ALL.

### Quem cria o mapeamento

Criar um objeto `Global\` exige `SeCreateGlobalPrivilege`. O Frame Server (LOCAL SERVICE) tem esse privilégio. Um processo de usuário não elevado normalmente **não** tem.

- **DLL (Frame Server):** cria-ou-abre o mapeamento com o DACL acima assim que o Frame Server ativa a fonte (`IMFActivate::ActivateObject`) e o mantém aberto até a fonte ser destruída, independentemente de start/stop do fluxo. O leitor do fluxo também tenta cria-ou-abre a cada ~1 s se ainda não houver mapeamento, e envia preto enquanto isso.
- **Python (escritor):**
  1. Tente `OpenFileMappingW(FILE_MAP_ALL_ACCESS, FALSE, nome)` com o tamanho fixo.
  2. Se o mapeamento não existir, tente `CreateFileMappingW` com o mesmo DACL e o mesmo tamanho. Isso funciona se o processo tiver o privilégio, por exemplo como admin.
  3. Se falhar com `ERROR_ACCESS_DENIED` ou `ERROR_FILE_NOT_FOUND`, tente de novo periodicamente (ex.: a cada 1 s). O mapeamento existe enquanto o Frame Server tiver a fonte ativada; a existência é **garantida** a partir do momento em que um app consumidor abre a câmera. **Não** presuma nenhum tempo após `celcam_vcam_iniciar()`.

  `mmap.mmap(-1, 3114496, tagname="Global\\CelCamPro_MFVCam_Shm")` também abre um mapeamento já existente.
- **Quem cria inicializa:** quem criar o mapeamento grava `magic`, `version`, `format`, `data_offset` e `data_capacity` e deixa `active=0`. O escritor deve, de qualquer forma, (re)gravar todos os campos do cabeçalho.

### Cabeçalho (64 bytes, little-endian, alinhamento natural)

| Offset | Tipo | Campo | Escrito por | Valor / significado |
|---:|---|---|---|---|
| 0 | `uint32` | `magic` | escritor | `0x4D564343` (bytes `"CCVM"`) |
| 4 | `uint32` | `version` | escritor | `1` |
| 8 | `uint32` | `width` | escritor | largura do quadro (px, **par**, >= 2) |
| 12 | `uint32` | `height` | escritor | altura do quadro (px, **par**, >= 2) |
| 16 | `uint32` | `stride` | escritor | bytes por linha, >= `width`; vale para o plano Y **e** para o plano UV |
| 20 | `uint32` | `format` | escritor | `0x3231564E` (FourCC `'NV12'`) |
| 24 | `uint64` | `frame_seq` | escritor | seqlock (ver abaixo) |
| 32 | `int64` | `timestamp_100ns` | escritor | FILETIME UTC do quadro: `time.time_ns()//100 + 116444736000000000` (informativo) |
| 40 | `uint32` | `active` | escritor | `1` = enviando; `0` = sem sinal (a DLL envia preto) |
| 44 | `uint32` | `data_offset` | ambos | `4096` (informativo; o offset é fixo) |
| 48 | `uint32` | `consumer_width` | **DLL** | largura negociada pelo app consumidor (0 = nenhum) |
| 52 | `uint32` | `consumer_height` | **DLL** | altura negociada pelo app consumidor |
| 56 | `uint32` | `data_capacity` | ambos | `3110400` (informativo) |
| 60 | `uint32` | `reserved` | — | `0` |

Formato `struct` do Python equivalente aos bytes 0–63: `"<6IQqI5I"` (ou monte campo a campo com `struct.pack_into`).

Os bytes 64 a 4095 são reservados (zero).

### Quadro NV12

- **Início:** offset **4096** (`data_offset`).
- **Plano Y:** `stride * height` bytes, em 4096 .. `4096 + stride*height - 1`.
- **Plano UV intercalado (U,V,U,V...):** começa em `4096 + stride*height` e ocupa `stride * height/2` bytes.
- **Restrição:** `stride * height * 3/2 <= 3110400`. O máximo é 1920x1080 com stride 1920.
- **Preto NV12:** Y=16, UV=128. Zeros puros aparecem verdes.

### Protocolo de escrita (seqlock em `frame_seq`)

Escritor, para cada quadro:

1. `frame_seq += 1`. O valor fica **ímpar**, o que significa escrita em andamento. Use uma escrita alinhada de 8 bytes, que é atômica no x64.
2. Grave `width`, `height`, `stride`, `format`, `timestamp_100ns`, `active=1` e os planos Y/UV.
3. `frame_seq += 1`. O valor fica **par**: quadro estável e publicado.

Ao parar, grave `active=0`.

Leitor (DLL), a cada amostra a 30 fps:

1. Lê `s1 = frame_seq`.
2. Se o cabeçalho for válido (`magic`, `version`, `format`, `active=1`, dimensões coerentes), `s1` for par e diferente do último quadro aceito, copia o quadro e relê `s2`.
3. O quadro só é aceito se `s1 == s2`. Caso contrário, mantém o último quadro bom.

Resolução e sinal:

- Se `width`/`height` diferirem da resolução negociada (`consumer_width/height`), a DLL redimensiona por vizinho mais próximo. O ideal é o escritor ler `consumer_width/height` e escrever direto nessa resolução.
- Sem quadro novo por mais de **1 s**, com `active=0` ou com cabeçalho inválido, a DLL envia **quadro preto**.
