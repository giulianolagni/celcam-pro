# CelCam Pro

Webcam profissional usando um celular Android (Kotlin) e um aplicativo Desktop para PC (Python/PySide6). O celular captura e codifica vídeo H.264; o PC decodifica, mostra o preview, controla a câmera remotamente e expõe uma webcam virtual.

## Estrutura

| Pasta | Conteúdo |
|---|---|
| `android/` | App Android (Kotlin, Camera2, MediaCodec, Views + View Binding) |
| `desktop/` | App Desktop (Python 3.11+, PySide6, PyAV, pyvirtualcam) |
| `protocolo/` | Contrato único: `PROTOCOLO.md` e `comandos.schema.json` |
| `scripts/` | Simulador de celular e instaladores de webcam virtual |
| `docs/` | `CONTEXTO_GERAL.md` (ambiente, decisões e mapa de módulos) |

## Conexão

- **Vídeo:** TCP 5544 (H.264 Annex-B emoldurado).
- **Controle:** TCP 5545 (NDJSON bidirecional).
- **USB:** `adb forward` automático. **Wi-Fi:** descoberta mDNS `_celcam._tcp.` ou IP manual.

Veja `protocolo/PROTOCOLO.md` para o contrato completo.

## Status

v1.1.0. Detalhes do ambiente, mapa de módulos e decisões em `docs/CONTEXTO_GERAL.md`.

## Testar sem celular (simulador)

```
cd desktop
.venv/Scripts/python.exe ../scripts/simulador_celular.py          # servidor S24 simulado em 5544/5545
.venv/Scripts/python.exe -m celcam                                 # app desktop: conectar em 127.0.0.1
.venv/Scripts/python.exe -m pytest -v                              # suíte completa (inclui E2E)
```
