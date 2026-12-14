# CelCam Pro — Contexto Geral

Versão alvo: 1.0.0 (versionCode 1). Branch de trabalho: `feat/v1-webcam-completa`.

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
- mDNS: `_celcam._tcp.`

## Mapa de módulos
A preencher nas próximas tarefas (Android: `dominio/`, `camera/`, `rede/`, `servico/`, UI; Desktop: `rede/`, `video/`, `ui/`; `scripts/`).
