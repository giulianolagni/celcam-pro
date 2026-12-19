# CelCam Pro (`celcam-pro`)

Webcam profissional com Android (Kotlin) + Desktop PC (Python/PySide6). Tudo em português (código, comentários, commits, docs e UI).

## Stack
- **Android (`android/`):** Kotlin 2.3, AGP 9.0, JDK 17, `compileSdk`/`targetSdk` 37, `minSdk` 26 (`gradle/libs.versions.toml`). UI: Views + View Binding + Material 3 (**sem Jetpack Compose**); overlays (`GradeOverlayView`, `AnelFocoView`, `RingLightView`, `TelaEscuraOverlayView`) em `View` + `Canvas`. Core: Camera2 direto (sem CameraX), `MediaCodec` H.264 Annex-B, Coroutines/`StateFlow`, MVVM, `ForegroundService` + `NsdManager`. Testes JVM: `android/app/src/test` (JUnit 4).
- **Desktop (`desktop/`):** Python 3.11+, PySide6, PyAV, NumPy, `pyvirtualcam`/MFVCam, `zeroconf`, `adb forward`. Testes: `pytest` em `desktop/tests`.
- **Protocolo (`protocolo/`):** TCP 5544 (vídeo H.264), TCP 5545 (controle NDJSON), TCP 5546 (áudio PCM).

## Padrão Visual e UI
Visual de estúdio escuro e técnico. No Android, cores sempre via atributos do tema (`?android:colorBackground`, `?attr/colorSurface`, `?attr/colorOutline`, `?attr/colorSurfaceContainerHigh`); sem hex fixo em layout (exceto Ring Light e `#000000` do Dim Screen).
- Espaços: `margem_tela` 16dp, `espaco_entre_cards` 12dp, grid 4/8dp.
- Raios: `raio_sheet` 20dp, `raio_card` 12dp, `raio_interno` 8dp, `raio_selo` 4dp (aninhados: `interno = externo - padding`).
- Números dinâmicos com `tnum` / monospace. Acento só em estado ativo e no máximo 1 CTA principal por tela.
- Proibido: `AlertDialog` com radio buttons (usar `BottomSheetDialogFragment`), >2 ações visíveis por card sem overflow (`⋮`), cor acento chapada em cabeçalho, e gravar/enviar grid na webcam virtual.

## Regras de Ouro do Domínio (Nunca Regredir)
1. **Enumeração completa de câmeras:** todas as lentes físicas/lógicas via Camera2 (`cameraIdList` + `physicalCameraIds` + `CONTROL_ZOOM_RATIO_RANGE`), sincronizadas entre celular e PC.
2. **Flash variável:** `FLASH_MODE_TORCH` + `FLASH_STRENGTH_LEVEL` (API 35+, fallback API < 35) no `RepeatingRequest`.
3. **Foco por toque/clique:** `MapeadorFoco` (puro/JVM) converte `(x, y)` normalizado considerando espelho, rotação, `SENSOR_ORIENTATION` e `SCALER_CROP_REGION`.
4. **Ring Light × Dim Screen:** Ring Light desativa Dim Screen; Dim Screen usa `#000000`, brilho mínimo, `WakeLock` e `ForegroundService` sem derrubar a câmera.
5. **Fallback de webcam virtual:** ausência de driver no PC nunca dá crash; preview e controles seguem ativos com banner.

## Execução Econômica (Headless e Interativo)
- **Modo headless (`claude -p`):** executar a tarefa **diretamente**, sem abrir subagentes (`Agent`).
- **Escopo estrito:** ler apenas os arquivos listados em `**Arquivos:**` (expandir só se estritamente necessário). Nunca usar `opus`.
- **Edição direta:** usar ferramentas nativas; nunca criar scripts temporários para editar arquivos.
- **Validação da etapa:** rodar apenas a `**Validação:**` da tarefa (saída compacta: `pytest -q`, `./gradlew test assembleDebug -q`). Suíte completa, lint/build final, `docs/CONTEXTO_GERAL.md`, `merge --no-ff` e `git push` apenas na última tarefa do lote.
- **Regra das 3 falhas:** se o mesmo erro repetir 3 vezes, diagnosticar a causa raiz antes de editar novamente.
- **Versão:** atualizar `versionCode` (+1) / `versionName` em `android/app/build.gradle.kts` e `version` em `desktop/pyproject.toml` + `desktop/celcam/__init__.py` apenas em mudanças de código.
- **Git limpo:** `git add` seletivo apenas dos arquivos de código/docs do produto. Nunca commitar `docs/TAREFA.md`, `docs/RESULTADO_CLAUDE.md`, `dist/`, `local.properties`, `.venv/`, `.claude/`, `scripts/rodar-lote.ps1` nem `Co-Authored-By`.
- **Saída enxuta:** marcar `[x]` na tarefa em `docs/TAREFA.md`, atualizar `docs/RESULTADO_CLAUDE.md` em **no máximo 10 linhas** e responder no terminal em **no máximo 3 linhas**.
- **Modo Auditoria:** com `Modo: AUDITORIA` em `docs/TAREFA.md`, apenas ler e gravar relatório em `docs/RESULTADO_CLAUDE.md`, sem alterar código ou Git.
