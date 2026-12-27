# GEMINI.md — CelCam Pro

Antes de qualquer ação, leia e siga integralmente o `CLAUDE.md` na raiz: é a fonte única de regras, comandos, travas, versões atuais e roteamento de modelo/esforço. Se algo aqui divergir, vale o `CLAUDE.md`.

## Papel do `agy`

- Rotear cada tarefa pelos níveis N1 a N3 do `CLAUDE.md`, equilibrando o uso entre `agy` e `claude -p`.
- Após delegar, ler `RESULTADO_CLAUDE.md` e revisar o `git diff`.
- Contexto do projeto: `docs/CONTEXTO_GERAL.md`. Histórico de mudanças: `CHANGELOG.md`.

## Essencial

- App Android em `android/` (Views, sem Compose; Camera2 direto), desktop em `desktop/` (PySide6) e protocolo TCP em `protocolo/`.
- Validação: `pytest -q` em `desktop/`; `.\gradlew.bat test lint assembleDebug` em `android/`.
- `git push` comum só com pedido explícito do usuário; `--force`, tags, releases e deploy são proibidos.
- A validação final de câmera, áudio e vídeo depende de hardware físico.
