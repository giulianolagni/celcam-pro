# CelCam Pro — Contexto Geral

Versão atual: desktop 1.6.2; Android 1.6.0 (versionCode 9). Branch principal: `main`.

## Áudio e telemetria (v1.6.2, só Desktop)

- Card Áudio: medidor VU, ganho 0–200%, Noise Gate (`audio/filtros.py`) e atraso A/V de 0–500 ms, salvos por aparelho.
- `rede/metricas.py`: FPS, bitrate, quadros descartados e diagnóstico rápido da rede (mostrado uma vez na barra de status). A latência é o RTT do canal de controle.
- HUD sobre o preview (nunca vai para a webcam virtual), em "Opções", desligado por padrão (`mostrar_hud`).
- Testes: desktop 439 passando. Pendente validação física no S24 + Windows 11.

## Captura, cenas e atalhos (v1.6.1, só Desktop)

- Modo privacidade "Volto já": pausa o vídeo (o áudio continua), pela janela ou bandeja.
- `video/gravador.py`: gravação MP4 e foto em `~/Videos/CelCamPro` e `~/Pictures/CelCamPro`.
- Cenas nomeadas na chave `cenas` do `perfil.json` (`perfil.py`).
- `ui/atalhos_globais.py`: Ctrl+Alt+C/M/P/U no Windows, com toggle em "Opções" (ligado por padrão).

## Segurança e conexão (v1.6.0)
- Autenticação por PIN de 6 dígitos (`autenticar` em 5545, timeout 5 s) para conexões Wi-Fi; loopback (`127.0.0.1` / `adb forward`) é isento.
- Pareamento por URI `celcam://conectar?ip=<IP>&porta=5545&pin=<PIN>` (QR Code no Android, colar no Desktop).
- Desktop: opção "Iniciar com o Windows" (HKCU `Run`, `--minimizado`) e "Conectar automaticamente ao abrir" (`desktop/celcam/inicializacao.py`, preferências em `perfil.py`).

## Visão geral
Webcam por celular Android + app Desktop. Fonte única de verdade do estado: o **celular** (emite `estado_sync`). O PC envia comandos e reflete o estado recebido. Contrato em `protocolo/PROTOCOLO.md`.

## Ambiente (diagnóstico da Tarefa 1)

| Item | Resultado |
|---|---|
| SO | Windows 11 Pro (Git Bash e PowerShell) |
| Git | 2.56.1.windows.1 |
| Java | OpenJDK Temurin 17.0.21.1 (JDK 17, OK) |
| Python | 3.12.10 (`C:\Users\giuli\AppData\Local\Programs\Python\Python312`), pip 25.0.1 |
| ANDROID_HOME | `C:\Users\giuli\AppData\Local\Android\Sdk` |
| SDK platforms | apenas `android-37.0` |
| build-tools | 36.0.0 |
| cmdline-tools | `latest` (no PATH) |
| NDK | não instalado |
| adb | 1.0.41 (37.0.3-16887417) em `...\Sdk\platform-tools\adb.exe` (no PATH) |
| Dispositivos adb | nenhum conectado no diagnóstico |
| Gradle global | não instalado (usar Gradle Wrapper gerado em `android/`; Tarefa 2) |

### Decisões de build
- **compileSdk / targetSdk: 37** (platform `android-37.0` instalada; é >= 35, então `FLASH_STRENGTH_LEVEL` (API 35+) está disponível; manter fallback seguro para API < 35 em runtime, pois `minSdk` = 26). Como a pasta se chama `android-37.0`, o AGP 9 pode exigir a sintaxe `compileSdk { version = release(37) }` em vez de inteiro; validar na Tarefa 2.
- `minSdk` 26, JDK 17 (`JAVA_HOME`/toolchain 17).
- `local.properties` (com `sdk.dir`) é local e ignorado pelo Git.
- Desktop: Python 3.12 atende ao requisito 3.11+; ambiente virtual em `desktop/.venv`.

## Portas e protocolo (resumo)
- 5544: vídeo H.264 (cabeçalho de 15 bytes + payload).
- 5545: controle NDJSON bidirecional.
- 5546: áudio PCM s16le 48 kHz mono (cabeçalho de 16 bytes `CCAU` + payload).
- mDNS: `_celcam._tcp.`

## Mapa de módulos (v1.0.0)

### Android (`android/app/src/main/java/com/celcampro/`)
| Pacote | Arquivos | Papel |
|---|---|---|
| `dominio/` | `ModelosCamera`, `MaquinaEstadoWebcam`, `ComandoWebcam`, `CalculadoraRotacao` | Núcleo puro/JVM: modelos, máquina de estados (troca traseira↔frontal, Ring Light × Dim Screen), rotação do stream |
| `camera/` | `EnumeradorCameras`, `MontadorPerfis`, `MapeadorFoco`, `MotorCamera2`, `CodificadorVideo`, `GeometriaPreview` | Camera2 direto, enumeração completa de lentes, flash com força variável, foco por ponto, encoder H.264 `MediaCodec` |
| `rede/` | `CodecProtocolo`, `ServidorStream`, `AnunciadorMdns` | Protocolo (5544/5545), servidor TCP, anúncio `_celcam._tcp.` |
| `servico/` | `WebcamService` | `ForegroundService`, `WakeLock`, bateria/temperatura |
| `ui/` | `PrincipalActivity`, `PrincipalViewModel`, `ControlesBottomSheet`, `GerenciadorPreview`, `GradeOverlayView`, `AnelFocoView`, `RingLightView`, `TelaEscuraOverlayView` | Views + View Binding + Canvas (sem Compose) |

### Desktop (`desktop/celcam/`)
| Pacote | Arquivos | Papel |
|---|---|---|
| `rede/` | `protocolo`, `cliente`, `ponte_adb`, `descoberta` | Codec puro do protocolo, cliente threaded com reconexão, `adb forward` automático, mDNS + IP manual |
| `video/` | `decodificador`, `processador`, `pipeline`, `webcam_virtual` | Decoder H.264 (PyAV), rotação/espelho/Fit-Fill, pipeline, webcam virtual com fallback gracioso |
| `ui/` | `janela_principal`, `painel_controles`, `preview_widget`, `geometria`, `ponte_qt`, `tema` | PySide6: preview com foco por clique, controles, telemetria |
| `app.py`, `__main__.py` | | Ponto de entrada (`python -m celcam` / `celcam`) |

### Scripts e protocolo
- `scripts/simulador_celular.py`: simulador Galaxy S24 (servidor real 5544/5545, H.264 via PyAV, 3 traseiras + 2 frontais, flash 5 níveis; desenha relógio, câmera, flash, ring light e ponto de foco).
- `scripts/instalar_webcam_win.ps1`, `scripts/instalar_webcam_linux.sh`: instalação do driver de webcam virtual.
- `protocolo/PROTOCOLO.md` e `protocolo/comandos.schema.json`: contrato único.

## Testes (contagem real em 2026-12-14)
- **Android (JVM, JUnit 4):** 106 testes, 0 falhas (`./gradlew test assembleDebug` em `android/`).
- **Desktop (pytest):** 158 testes, 0 falhas (`.venv/Scripts/python.exe -m pytest -v` em `desktop/`), dos quais 29 em `test_simulador.py` (regras do celular simulado, cena, encoder) e 26 em `test_e2e_simulador.py` (cliente Desktop real <-> simulador, com validação de toda mensagem de controle contra o JSON Schema).

## Decisões da Tarefa 7
- O simulador aceita porta `0` (efêmera) para os testes E2E não conflitarem com 5544/5545.
- O `DecodificadorH264` não alimenta mais SPS/PPS avulsos ao libavcodec (que os rejeita como pacote isolado): guarda-os e os prefixa ao próximo IDR.
- Os payloads do simulador usam sempre start code de 4 bytes (`00 00 00 01`), como exige o protocolo.

## Empacotamento e release (v1.0.1)
- **Script único:** `scripts/build_release.ps1` (parâmetros `-PularAndroid` / `-PularDesktop`) gera em `dist/v<versao>/` (atual v1.0.1): `CelCamPro-v1.0.1-android.apk` (release assinado), `CelCamPro-v1.0.1-windows-x64.zip` (PyInstaller) e `SHA256SUMS.txt`.
- **Desktop:** `desktop/celcam.spec` + `desktop/celcam_entrada.py` (PyInstaller, modo pasta `CelCamPro/` com `CelCamPro.exe`, `instalar_webcam_win.ps1` e `LEIA-ME.txt`).
- **Assinatura Android:** `signingConfig` release lê `android/keystore.properties` (opcional); o keystore fica em `android/keystore/celcam-release.jks`. Ambos são **locais e fora do Git** (`.gitignore`): fazer backup seguro, pois sem eles não é possível atualizar o APK por cima de versões já instaladas. O APK release tem assinatura diferente do debug (instalar por cima de um debug exige desinstalar).
- **`dist/` é ignorado pelo Git:** nunca commitar APK, ZIP, keystore ou `keystore.properties`.
- **Publicação:** os binários vão para o repositório separado `giulianolagni/celcam-pro-releases` (README em português + GitHub Release `v1.0.1` com os 3 assets; v1.0.0 permanece publicada), criada com `gh release create`.
- **Atalhos reais do Desktop:** `C` inverter câmera, `M` espelho horizontal, `G` grade, `D` Dim Screen; clique esquerdo foca, clique direito volta ao AF contínuo.

## Correções da v1.0.1 (validação real no Galaxy S24+)
- **Android — montagem do serviço:** o `SecurityException` do `NsdManager.registerService` (falta de permissão de rede local no Android 17) abortava `WebcamService.montar()` após abrir o servidor e antes de câmera/encoder/telemetria (preview preto, sem vídeo, flash inerte, temperatura 0.0). Agora o mDNS é a **última** etapa e tolerante a falha, `abortar()` encerra o serviço em falha fatal e a `PrincipalActivity` pede `ACCESS_LOCAL_NETWORK` em API 37+. `targetSdk` permanece 35 (apenas isso não bastou).
- **Flash no S24+:** `torchStrengthMaxLevel = 1` em sessão (limite de hardware; o slider fica com um único nível).
- **Android — UI:** estilo `BotaoAtalho` sem padding vertical que cortava ícones, botão Encerrar como `OutlinedButton` de largura total e alça de arrasto no `ControlesBottomSheet`.
- **Desktop — `[WinError 10038]`:** `ClienteCelCam` (`desktop/celcam/rede/cliente.py`) só chama `recv()` enquanto o socket é o **vigente** (`_socket_vigente`), engole o erro causado pelo próprio fechamento, registra sockets com `_registrar_socket` (fecha se `desconectar()` correu junto) e não emite evento de erro espúrio ao desconectar. Testes em `desktop/tests/test_rede.py` (fechamento/reconexão concorrente).

## v1.1.0 (auto-update direto, webcam virtual 1 clique, preview)
- **Preview Android:** correção de orientação com o aparelho na horizontal (commit 21d577f); validada por testes JVM, em retrato validada no S24+.
- **Auto-update Android (2296e77):** `atualizacao/` consulta a API de releases de `giulianolagni/celcam-pro-releases`, baixa o `.apk`, valida SHA-256 via `SHA256SUMS.txt`, mostra banner e ação manual.
- **Auto-update Windows + UnityCapture (1de9db8):** `desktop/celcam/atualizador.py` baixa `CelCamPro-v*-windows-x64.zip`, valida SHA-256 e aplica; DLLs do UnityCapture embutidas (`_internal/unitycapture/`) para registro em 1 clique (UAC).
- **Contrato dos assets da release:** `*.apk`, `CelCamPro-v<versao>-windows-x64.zip`, `SHA256SUMS.txt` (nomes esperados pelos atualizadores).
- **Release:** https://github.com/giulianolagni/celcam-pro-releases/releases/tag/v1.1.0 (README do repo atualizado). Testes: 210 pytest passando; `./gradlew test` OK.
- **Pendente manual:** registro UAC do UnityCapture e fluxo real de auto-update ponta a ponta (v1.0.1 -> v1.1.0) não testados em máquina real.

## v1.2.0 (exposição EV, bandeja, placeholder sem sinal, scroll)
- **Exposição (EV):** `estado_sync.exposicao = {ev, min_ev, max_ev, passo}` (opcional no schema; servidor sempre emite; sem suporte = `min_ev == max_ev`) e comando `config_exposicao {ev}` (int em passos; erros `nao_suportado` → checado antes de `valor_fora_da_faixa`; `comando_invalido`). `ev` volta a 0 ao trocar/inverter câmera e é mantido nos comandos de foco. Android aplica `CONTROL_AE_EXPOSURE_COMPENSATION` em todos os requests (`MotorCamera2.construir()`); UI no `ControlesBottomSheet`. Desktop: card próprio "Exposição (EV)" logo após o card Foco (limite de 2 ações por card), rótulo `+0.5 EV`/`0.0 EV`; simulador com faixa -12..12, passo 0.3333 e brilho `2**(ev*passo)`.
- **Scroll:** `ComboSemRolagem`/`SliderSemRolagem` em `painel_controles.py` ignoram `wheelEvent` (scroll vai para o `QScrollArea`); combos novos via `_combo()`, sliders via `SliderRotulado`.
- **Placeholder sem sinal:** `video/placeholder.py` (NumPy, fonte bitmap 5x7, seguro fora da thread de GUI); `WebcamVirtual` envia a 2 FPS após 1,5 s sem frame real e para assim que chega frame real.
- **Bandeja do sistema:** minimizar oculta a janela e mantém stream/webcam (só se `isSystemTrayAvailable()`); X e "Sair" encerram o app de vez.
- **Testes:** Android 143 JVM; desktop 238 pytest.
- **Release:** https://github.com/giulianolagni/celcam-pro-releases/releases/tag/v1.2.0 (3 assets: APK, ZIP Windows, SHA256SUMS.txt; README do repo de releases atualizado). APK SHA-256 `a5663984e6dcb9bd46246046f3ad293152048711d4cf48b41dcf6f65a270f315`; ZIP `b2fc256a4148f8c1a5ea6694b590c3acd363c460b7b89f11e452f129a586ba0f`.

## v1.3.0 (zoom contínuo, proteção térmica, perfis salvos)
- **Zoom contínuo:** comando de zoom no protocolo (schema/PROTOCOLO.md), `ZoomCamera` (puro/JVM) no Android, slider no painel do PC e suporte no simulador. `regiaoCorteAtual` passou a usar recorte central, afetando o `MapeadorFoco` com zoom e na tele 3x.
- **Proteção térmica:** `MonitorTermico` (puro) emite aviso/proteção por temperatura; banner no PC e tratamento na `MaquinaEstadoWebcam`.
- **Perfis salvos:** `desktop/celcam/perfil.py` persiste ajustes entre sessões e reaplica ao reconectar.
- **Testes:** desktop 258 passando; Android `test assembleDebug` OK.
- **Lote 2 (webcam virtual nativa MF, só diagnóstico):** VS Build Tools 2022 17.14, cl.exe MSVC 14.44 e cmake fora do PATH (usar vcvars64); Windows SDK 10.0.26100.0 com `mfvirtualcamera.h` → sem bloqueio de toolchain. Pendências: canal Python→DLL, formato de pixel (NV12/RGB32), prioridade de backends, registro COM (admin), MF exige Win11 22000+. Nova DLL iria em `desktop/vendor/mfvcam/` (`celcam.spec` onedir).

## v1.3.1 (câmera virtual nativa Windows 11 — `MFCreateVirtualCamera`)
- **DLL C++ (`desktop/native/mfvcam/`, CMake):** `celcam_mfvcam.dll` (CRT estático, x64), COM in-proc CLSID `{32AF9141-1EA2-481B-A49D-CA652DE4290B}`, fonte MF NV12 720p/1080p @30. Exporta `celcam_vcam_iniciar/parar/ativa`. Build: `scripts/build_mfvcam.ps1` → `desktop/vendor/mfvcam/` (não versionado; `build_release.ps1` chama antes do PyInstaller).
- **Memória compartilhada:** `Global\CelCamPro_MFVCam_Shm` (3.114.496 bytes, cabeçalho 64B `"<6IQqI5I"`, dados no offset 4096, seqlock `frame_seq`); contrato em `desktop/native/mfvcam/README.md`.
- **Python:** `celcam/video/backend_mfvcam.py` (RGB→NV12 NumPy, ctypes); prioridade Win11 (>=22000) `mfvcam, unitycapture, obs`, Win10 `unitycapture, obs`.
- **Registro (UAC):** `ativacao_webcam.py` copia a DLL para `%ProgramData%\CelCamPro\mfvcam\` (legível por LOCAL SERVICE) e roda `regsvr32 /s`; fallback UnityCapture.
- **Testes:** desktop 272 passando; Android `test assembleDebug` OK. Caminho real pelo Frame Server ainda requer validação física.

## v1.4.0 (controles Pro AWB/AE + ABR automático)
- **Balanço de branco:** `estado_sync.balanco_branco` + `config_balanco_branco {modo, kelvin?}` (auto/travado/manual). Android: `CONTROL_AWB_LOCK`; manual = `AWB_MODE_OFF` + `COLOR_CORRECTION_MODE_TRANSFORM_MATRIX` com ganhos de `ConversorKelvin.paraGanhos` (`dominio/ControlesPro.kt`, puro; calibração genérica) reaproveitando a matriz do AWB auto. Exige `MANUAL_POST_PROCESSING`.
- **Exposição manual:** `estado_sync.exposicao_manual` + `config_exposicao_manual {ae_travado?, modo?, iso?, obturador_ns?}`. AE lock do usuário separado do AE lock do foco; manual = `AE_MODE_OFF` + `SENSOR_SENSITIVITY`/`SENSOR_EXPOSURE_TIME`/`SENSOR_FRAME_DURATION` (exige `MANUAL_SENSOR`). `max_obturador_ns` acompanha `1e9/fps` — toda mudança de FPS deve passar por `MaquinaEstadoWebcam.comVideo`. Modo/AE lock voltam a auto ao trocar câmera.
- **ABR:** comando `config_bitrate {bitrate_kbps}` (500..50000, ao vivo via `PARAMETER_KEY_VIDEO_BITRATE`). `desktop/celcam/rede/abr.py` `ControladorABR` (3 amostras ruins/10 boas, cooldown 4s/10s, bitrate ×0,7 até 1000 kbps → resolução → FPS; restauração ×1,15). Toggle no card Vídeo salvo no perfil (`abr_ativo`); rótulo na barra de status só quando degradado; qualidade degradada nunca vai para o perfil.
- **Testes:** desktop 311 passando; Android `test assembleDebug` OK. Pendente validação física no S24 (capabilities manuais da câmera lógica, FPS com `AE_MODE_OFF`).

## v1.5.0 (áudio do microfone do celular + build Linux)
- **Protocolo:** porta 5546, pacotes de 20 ms (1920 bytes) com cabeçalho big-endian `CCAU` + `timestamp_us` int64 + `tamanho` uint32. `estado_sync.audio {ativo, mudo, taxa_hz, canais}` (opcional) e comando `config_audio {ativo?, mudo?}`. Mudo envia silêncio; inativo não envia nada.
- **Android:** `audio/CapturaAudio.kt` (`AudioRecord` `VOICE_COMMUNICATION`), `rede/CodecAudio.kt`, `dominio/ModelosAudio.kt`. `RECORD_AUDIO` só é pedida no celular ao ligar o áudio; sem ela, `config_audio` do PC devolve `nao_suportado`. Falha de áudio nunca derruba o vídeo.
- **Desktop:** `celcam/audio/` (`receptor`, `reprodutor`, `dispositivos`, `controlador`), `sounddevice` opcional em runtime, `adb forward` da 5546. No modo Automático só toca em saída virtual (evita eco); caixas de som exigem escolha explícita. `audio_ativo`, `audio_mudo` e `audio_dispositivo` ficam no perfil.
- **Build Linux:** `scripts/build_linux.sh` e `.github/workflows/build-linux.yml` (pytest + `.tar.gz` como artifact).
- **Versão do Desktop:** fica em dois lugares, `desktop/pyproject.toml` e `desktop/celcam/__init__.py` (`__version__`, usado pelo atualizador; estava parado em 1.2.0 desde a v1.3.0). Atualizar sempre os dois.
- **Testes:** desktop 346 passando; Android `test assembleDebug` OK. Pendente validar microfone no S24, VB-Cable e se o PortAudio do Linux lista o sink criado com `pactl`.
