# CelCam Pro (`celcam-pro`)

Sistema de webcam profissional usando celular Android (Kotlin) + aplicativo Desktop PC (Python/PySide6). Tudo em português (código, comentários, commits, documentação e UI).

## Stack e Estrutura
- **Android (`android/`):** Kotlin 2.3, Android Gradle Plugin 9.0, JDK 17, `compileSdk`/`targetSdk` 37 (ou maior SDK >= 35 instalado no ambiente), `minSdk` 26, version catalog (`gradle/libs.versions.toml`).
  - **UI:** Android Views + View Binding + Material Components 3 (**não introduzir Jetpack Compose**). Overlays visuais (`GradeOverlayView`, `AnelFocoView`, `RingLightView`, `TelaEscuraOverlayView`) usam `View` + `Canvas` nativos (zero bibliotecas externas de UI).
  - **Core:** Camera2 direto (não usar CameraX), `MediaCodec` H.264 baixa latência (Annex-B), Coroutines/`StateFlow`, MVVM, `ForegroundService` + `NsdManager`.
  - **Testes Android:** JVM em `android/app/src/test` (JUnit 4 + `kotlinx-coroutines-test`).
- **Desktop (`desktop/`):** Python 3.11+, PySide6, PyAV, NumPy, `pyvirtualcam` (UnityCapture/OBS no Windows, `v4l2loopback` no Linux), `zeroconf`, `adb forward` automático.
  - **Testes Desktop:** `pytest` em `desktop/tests`.
- **Protocolo (`protocolo/`):** contrato único de vídeo H.264 (TCP 5544) e controle bidirecional NDJSON (TCP 5545).

## Padrão Visual e UI (Mobile e Desktop)
Visual de estúdio escuro, limpo e técnico. No Android, cores vêm **sempre de atributos do tema** (`?android:colorBackground`, `?attr/colorSurface`, `?attr/colorOutline`, `?attr/colorSurfaceContainerHigh`); nada de hex fixo em layout (exceto cores físicas de temperatura do Ring Light e preto `#000000` do Dim Screen OLED).

### Tokens e regras obrigatórias
- **Espaços:** `margem_tela` 16dp, `espaco_entre_cards` 12dp, grid de 4dp/8dp (`4/8/16/24dp`).
- **Raios:** `raio_sheet` 20dp, `raio_card` 12dp, `raio_interno` 8dp, `raio_selo` 4dp; **raios aninhados** (`raio interno = raio externo - padding`).
- **Números dinâmicos:** `tnum` (`android:fontFeatureSettings="tnum"` no Android e fonte tabular/monospace no Desktop) em FPS, latência, bitrate, resolução, bateria e temperatura.
- **Acento:** só em estado ativo, indicador pequeno e no máximo **1 CTA principal por tela**.
- **Proibido** `AlertDialog` genérico com radio buttons para seletores ricos (usar `BottomSheetDialogFragment`).
- **Proibido** mais de **2 ações visíveis por card** sem menu overflow (`⋮`).
- **Proibido** cor neon/acento chapado em cabeçalhos (header é superfície + borda sutil 1dp).
- **Grid de enquadramento:** estritamente visual nos previews (nunca gravado/enviado no frame da webcam virtual).

## Regras de Ouro do Domínio (Nunca Regredir)
1. **Enumeração completa de câmeras:** listar TODAS as lentes físicas e lógicas acessíveis via Camera2 (`cameraIdList` + `physicalCameraIds` + faixas de `CONTROL_ZOOM_RATIO_RANGE`), garantindo todas as 3 traseiras (incluindo Ultra-Wide) e 2 perfis frontais (Aberta e Fechada), sincronizados entre celular e PC.
2. **Flash com força variável:** aplicar `FLASH_MODE_TORCH` e `CaptureRequest.FLASH_STRENGTH_LEVEL` (API 35+, com fallback seguro para API < 35) no `RepeatingRequest` da sessão ativa, sincronizado com slider no PC.
3. **Foco por toque/clique:** `MapeadorFoco` (puro/JVM) converte `(x, y)` normalizado considerando espelhamento, rotação, `SENSOR_ORIENTATION` e `SCALER_CROP_REGION` (zoom) para `MeteringRectangle`, funcionando igualmente por toque no celular ou clique no PC.
4. **Prioridade Ring Light × Dim Screen:** ativar Ring Light desativa automaticamente o Dim Screen e eleva brilho da tela; Dim Screen usa `#000000` (OLED), brilho mínimo, `WakeLock` e `ForegroundService` sem derrubar a câmera.
5. **Fallback gracioso de webcam virtual:** no PC, ausência de UnityCapture/OBS/v4l2loopback nunca pode dar crash; o preview e todos os controles continuam funcionando com banner informativo.

## Boas Práticas de Execução
- **Edição direta:** use apenas ferramentas nativas de edição. **Nunca** crie scripts temporários em Python/bash (`/tmp`, `$TEMP`) para editar arquivos.
- **Testes objetivos:** foque em lógica pura (`MapeadorFoco`, `CodecProtocolo`, `MaquinaEstadoWebcam`, `EnumeradorCameras`, coordenadas de clique no PC, decoder H.264 e E2E com `simulador_celular.py`); evite testes triviais de getters.
- **Git limpo:** faça `git add` seletivo apenas dos arquivos alterados (nunca `git add -A`). Nunca commitar `dist/*.apk`, `local.properties`, `.venv/`, tokens, `docs/TAREFA.md`, `docs/RESULTADO_CLAUDE.md` nem `Co-Authored-By`.
- **Regra das 3 falhas:** se um teste ou build falhar 3 vezes pelo mesmo motivo, diagnosticar a causa raiz antes de editar novamente.
- **Regra de versão:** atualizar `versionCode` (+1) e `versionName` em `android/app/build.gradle.kts` e `version` em `desktop/pyproject.toml` apenas em mudanças de código (nunca em "Só documentação").
- **Ciclo `docs/TAREFA.md` ↔ `docs/RESULTADO_CLAUDE.md`:** sempre atualizar `docs/RESULTADO_CLAUDE.md` antes de encerrar.

### Gatilho Rápido: `"executar"` / `"rodar"` / `"executar tudo"`
- **Execução headless (`claude -p`):** executar a tarefa **diretamente, sem abrir subagentes (`Agent`)**. Ler apenas os `**Arquivos:**` listados na tarefa atual; rodar apenas a `**Validação:**` da etapa (suíte completa, lint/build final, `CONTEXTO_GERAL.md`, `merge --no-ff` e `git push` ficam só na última tarefa do lote). Marcar `[x]` na tarefa em `docs/TAREFA.md`, manter `docs/RESULTADO_CLAUDE.md` em no máximo 10 linhas por atualização e responder em no máximo 3 linhas no terminal.
- **Roteamento econômico:** nunca usar `opus`; padrão `sonnet / low`, `sonnet / medium` apenas em tarefas críticas e `haiku / low` apenas em tarefas mecânicas e isoladas.
- **Chat interativo:** roda em `Sonnet` · `Low` como coordenador; subagentes usam o `model`/`effort` declarados em `docs/TAREFA.md` (padrão `sonnet` · `low`).
- **Economia de tokens:** ler apenas os arquivos indicados em `docs/TAREFA.md` (evitar varreduras amplas), manter respostas de subagentes curtas (5–8 linhas), rodar testes focados por arquivo nas tarefas intermediárias e usar saída compacta (`pytest -q` e `./gradlew test assembleDebug -q`).

Quando o usuário enviar `"executar"`, `"rodar"` ou `"executar tudo"`:
1. **Ler `docs/TAREFA.md`** e executar com **autonomia total** (sem pedir confirmação):
   - **Só 1 tarefa:** disparar 1 subagente no `model`/`effort` declarados; conferir diff e fechar passos 2–5.
   - **Várias tarefas + `"executar tudo"`:** disparar 1 subagente por tarefa no `model`/`effort` de cada uma. Tarefas independentes rodam em paralelo (usando `isolation: "worktree"` se houver risco de conflito de arquivos) e são integradas na branch de trabalho; tarefas com `Depende de:` aguardam a anterior. Conferir **tarefa por tarefa** contra `git diff --stat` antes do build final para garantir zero perda de alterações.
   - **Várias tarefas + `"executar"` / `"rodar"` (sem `"tudo"`):** ir de **1 em 1** — pegar a primeira tarefa sem `[x]` em `docs/RESULTADO_CLAUDE.md`, disparar 1 subagente, rodar testes focados, fazer commit intermediário limpo na branch, marcar `[x]` em `docs/RESULTADO_CLAUDE.md` e parar. Só fechar passos 2–5 na última tarefa.
2. **Validação final (1 comando por plataforma):**
   - Android (em `android/`): `./gradlew test assembleDebug -q` (com daemon quente; usar `./gradlew --stop` só se der lock no Windows; lembrar que AGP 9 não gera `testReleaseUnitTest`).
   - Desktop (em `desktop/`): `pytest -q`.
3. **Git e contexto:** atualizar `docs/CONTEXTO_GERAL.md` no mesmo commit final, fazer `merge --no-ff` da branch (`feat/...`) na `main` e `git push origin main` (se houver remote configurado).
4. **Dispositivo (opcional):** se o Galaxy S24 estiver no USB (`adb devices`), instalar o APK gerado com `adb install -r`.
5. **Relatório:** gravar `docs/RESULTADO_CLAUDE.md` com tarefas concluídas, arquivos alterados, testes/builds, hashes de commit/merge, status ADB e seção curta **"Validação física (S24 / PC)"** (3–5 pontos objetivos). Encerrar com `git status` 100% limpo.

**Modo Auditoria:** com `Modo: AUDITORIA` no topo de `docs/TAREFA.md`, despachar subagente(s) apenas em modo leitura e gravar o relatório em `docs/RESULTADO_CLAUDE.md`, sem alterar código, versão, build ou Git.