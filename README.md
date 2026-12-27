# CelCam Pro

Transforme seu celular Android em uma **webcam profissional** para Windows e Linux — por USB ou Wi-Fi, com controles manuais de câmera, efeitos de IA, saída nativa para OBS e suporte a múltiplas câmeras.

[![Versão](https://img.shields.io/github/v/release/giulianolagni/celcam-pro?label=vers%C3%A3o)](https://github.com/giulianolagni/celcam-pro/releases/latest)
![Plataformas](https://img.shields.io/badge/plataforma-Android%20%7C%20Windows%20%7C%20Linux-informational)
![Stack](https://img.shields.io/badge/stack-Kotlin%20%7C%20Python%20%2F%20PySide6-blueviolet)
[![ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/giulianochiochetta)

**Versão atual:** `v2.0.0` (Android `versionCode 15` · Desktop `2.0.0`)

---

## Download

Baixe a versão mais recente na página de [Releases](https://github.com/giulianolagni/celcam-pro/releases/latest): APK do app Android, pacote `.zip` para Windows x64 e `SHA256SUMS.txt` para conferir os arquivos. No Linux, rode a partir do código-fonte ou gere o pacote com `scripts/build_linux.sh`.

---

## Principais Recursos

- **Vídeo em alta qualidade (Camera2 + MediaCodec):** H.264 e HEVC (com fallback automático para H.264), suporte a até 4K60, decodificação por GPU no PC (D3D11VA/DXVA2/NVDEC via PyAV com fallback CPU), estabilização (EIS/OIS), redução de ruído e HDR.
- **Controles profissionais em tempo real:** troca entre todas as lentes físicas/lógicas, foco manual por distância com *Focus Peaking*, toque/clique para focar, ISO/obturador, flash variável, Ring Light e modo Tela Escura (*Dim Screen*).
- **Webcam Virtual Nativa (`mfvcam` / `pyvirtualcam`):** funciona direto no OBS, Teams, Zoom, Google Meet e Discord (no Windows 11 com driver nativo via `MFCreateVirtualCamera` e fallback seguro se não houver driver).
- **Saída direta para OBS (`HTTP-MJPEG`):** stream contínuo em `http://127.0.0.1:5548/stream.mjpeg` pronto para usar como *Media Source* ou *Browser Source* no OBS Studio (FPS configurável com `--fps-mjpeg`).
- **API Local e Stream Deck:** servidor HTTP local em `http://127.0.0.1:5548` (`/api/status`, `/api/acoes`, troca de cena, gravação, foto, mudo e multicâmera), com proteção opcional por token (`--token-api`).
- **Multicâmera (2+ celulares simultâneos):** modos câmera única (troca de ângulo), Picture-in-Picture (PiP) e lado a lado, com painel dedicado no desktop.
- **Efeitos de estúdio e áudio:** desfoque/troca de fundo e Chroma Key (ONNX), Auto-Framing, ajustes de cor + LUT `.cube`, overlays (logo, lower-third, moldura), gravação MP4/foto, cenas, atalhos globais e captura de áudio PCM com VU, Noise Gate e delay.
- **Idiomas:** Português (PT-BR), Inglês (EN) e Espanhol (ES) no Android e no Desktop.

---

## Arquitetura

| Pasta | Stack e Papel |
|---|---|
| `android/` | App Android em Kotlin (Camera2, MediaCodec, Views + View Binding, Material 3, NSD) |
| `desktop/` | App Desktop em Python 3.11+ (PySide6, PyAV, NumPy, `pyvirtualcam`/MFVCam, `sounddevice`, `onnxruntime`, `zeroconf`) |
| `protocolo/` | Contrato de rede: TCP 5544 (vídeo H.264/HEVC), TCP 5545 (controle NDJSON), TCP 5546 (áudio PCM) |
| `scripts/` | Simulador de celular para desenvolvimento sem hardware e scripts de build/instalação |
| `docs/` | Documentação técnica viva (`CONTEXTO_GERAL.md`) |

---

## Instalação e Uso

### 1. Conexão
- **USB:** conecte o celular com Depuração USB ativa (`adb forward` automático).
- **Wi-Fi:** conecte celular e PC na mesma rede (descoberta automática via mDNS `_celcam._tcp.`, QR Code/PIN ou IP manual).

### 2. Rodar o Desktop localmente (desenvolvimento)

```powershell
cd desktop
python -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\python -m celcam
```

Opções úteis de linha de comando: `--porta-api 5548`, `--token-api <segredo>`, `--sem-api`, `--fps-mjpeg 30`, `--minimizado`.

### 3. Testar sem celular (simulador) e rodar testes

```powershell
cd desktop
.venv\Scripts\python ../scripts/simulador_celular.py   # celular simulado em 5544/5545
.venv\Scripts\python -m pytest -q                      # suíte Desktop
```

```powershell
cd android
.\gradlew.bat test lint assembleDebug                  # suíte Android
```

### 4. Gerar o APK assinado e o pacote Windows

Requisitos: Windows, JDK 17, Android SDK (plataforma 37) e o `desktop/.venv` do passo 2.

1. Crie `android/keystore.properties` (ignorado pelo Git) apontando para o seu keystore. O caminho de `storeFile` é relativo a `android/`:

   ```properties
   storeFile=keystore/seu-release.jks
   storePassword=...
   keyAlias=...
   keyPassword=...
   ```

2. Rode na raiz do repositório:

   ```powershell
   .\scripts\build_release.ps1                  # APK + ZIP Windows + SHA256SUMS.txt em dist/v<versão>/
   .\scripts\build_release.ps1 -PularAndroid    # somente Desktop
   ```

Guarde o keystore e a senha em um backup fora do repositório: sem eles não é possível publicar atualizações do mesmo app.

As mudanças de cada versão estão no [CHANGELOG](CHANGELOG.md).

---

## Apoie o projeto

Se o CelCam Pro ajuda nas suas lives, reuniões ou gravações, considere apoiar o desenvolvimento contínuo do projeto.

[![ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/giulianochiochetta)
