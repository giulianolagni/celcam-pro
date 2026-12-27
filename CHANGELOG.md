# Changelog

Mudanças relevantes do CelCam Pro, reconstruídas a partir do histórico do Git. As datas são as dos commits.

## [Não lançado]

- Link de apoio (Ko-fi) no app Android, README e `FUNDING.yml`.
- CI com testes do Desktop (Windows) e testes, lint e APK debug do Android.
- README: geração do APK assinado e do pacote Windows.

## [2.0.0] - 2026-12-25

- API local HTTP (Stream Deck), saída HTTP-MJPEG para OBS e multicâmera (Lote 8).
- Correções de orientação, ABR e `mfvcam`; atualizador automático consolidado no repositório `celcam-pro`.

## [1.8.1] - 2026-12-25

- Tradução para inglês e espanhol no Android e no Desktop (`versionCode 14`).

## [1.8.0] - 2026-12-25

- HEVC e 4K60 com fallback para H.264 e seletor de codec.
- Ajustes de cor, LUT `.cube` e overlays (logo, lower-third, moldura).
- Efeitos e processamento de cor otimizados para 1080p.

## [1.7.1] - 2026-12-25

- Efeitos de IA (ONNX Runtime): desfoque Bokeh, Chroma Key e Auto-Framing, com os modelos no empacotamento.

## [1.7.0] - 2026-12-25

- EIS/OIS, redução de ruído, HDR e foco manual por distância.
- Focus Peaking no preview e opção de decodificação por GPU.
- Release somente Desktop, sem APK.

## [1.6.4] - 2026-12-20

- Corrige o estouro horizontal do painel após captura.

## [1.6.3] - 2026-12-20

- Conversão NV12 com PyAV e decodificação H.264 por GPU.
- Android: fallback de encoder para baixa latência.

## [1.6.2] - 2026-12-19

- Medidor VU, ganho, Noise Gate e atraso de áudio.
- HUD de estatísticas e diagnóstico de rede.

## [1.6.1] - 2026-12-18

- Modo privacidade "Volto já", gravação MP4, foto, cenas e atalhos globais.

## [1.6.0] - 2026-12-18

- Autenticação por PIN, pareamento por QR Code/URI, iniciar com o Windows e conexão automática.

## [1.5.0] - 2026-12-18

- Áudio do celular no PC, build Linux e CI.

## [1.4.0] - 2026-12-18

- Controles Pro de AWB/AE manual e bitrate adaptativo (ABR).

## [1.3.1] - 2026-12-17

- Câmera virtual nativa do Windows 11 (`mfvcam`, Media Foundation).

## [1.3.0] - 2026-12-17

- Zoom contínuo, proteção térmica e perfis salvos entre sessões.

## [1.2.0] - 2026-12-14

- Exposição (EV), bandeja do sistema e aviso "sem sinal" na webcam virtual.

## [1.1.0] - 2026-12-14

- Atualização automática via GitHub Releases e webcam virtual em 1 clique (UnityCapture).

## [1.0.1] - 2026-12-14

- Correções no Galaxy S24+ (câmera, preview, stream, flash, UI, rede) e do erro `WinError 10038`.

## [1.0.0] - 2026-12-14

- Primeira versão: app Android (Camera2 + H.264), Desktop PySide6 com webcam virtual, protocolo TCP, simulador de celular e empacotamento Windows.
