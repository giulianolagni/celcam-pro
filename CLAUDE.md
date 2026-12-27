# CelCam Pro (`celcam-pro`)

Webcam profissional com App Android (Kotlin/Camera2) + Desktop Windows/PC (Python/PySide6, empacotado como `.exe`/DLL). Tudo em português (código, comentários, commits, docs e UI).

## Identidade e Arquitetura
- **Android (`android/`):** Kotlin 2.3, AGP 9.0, JDK 17, `compileSdk` 37, `targetSdk` 35 (deliberado: evita as restrições de rede local do Android 17), `minSdk` 26 (`gradle/libs.versions.toml`).
  - **UI:** Views + View Binding + Material 3 (**sem Jetpack Compose**); overlays (`GradeOverlayView`, `AnelFocoView`, `RingLightView`, `TelaEscuraOverlayView`) em `View` + `Canvas`.
  - **Core:** Camera2 direto (sem CameraX), `MediaCodec` H.264 Annex-B (e HEVC + 4K60 com fallback H.264), Coroutines/`StateFlow`, MVVM, `ForegroundService` + `NsdManager`.
  - **Testes JVM:** `android/app/src/test` (JUnit 4).
- **Desktop (`desktop/`):** Python 3.11+, PySide6, PyAV, NumPy, `pyvirtualcam`/MFVCam, `sounddevice`, `onnxruntime`, `zeroconf`, `adb forward`. Testes: `pytest` em `desktop/tests`.
- **Protocolo (`protocolo/`):** TCP 5544 (vídeo H.264/HEVC), TCP 5545 (controle NDJSON), TCP 5546 (áudio PCM).
- **Documentação e Scripts:** `docs/CONTEXTO_GERAL.md` (contexto vivo), `scripts/` (automação local), `dist/` (builds).
- **Estado atual:** Desktop `2.0.0` (`desktop/pyproject.toml`) e Android `2.0.0` (`versionCode 15` em `android/app/build.gradle.kts`), com efeitos de IA otimizados para 1080p, ajustes de cor + LUT `.cube`, overlays (logo, lower-third, moldura) e HEVC + 4K60 com fallback H.264.

## Padrão Visual e UI
Visual de estúdio escuro e técnico. No Android, cores sempre via atributos do tema (`?android:colorBackground`, `?attr/colorSurface`, `?attr/colorOutline`, `?attr/colorSurfaceContainerHigh`); sem hex fixo em layout (exceto Ring Light e `#000000` do Dim Screen).
- **Espaços:** `margem_tela` 16dp, `espaco_entre_cards` 12dp, grid 4/8dp.
- **Raios:** `raio_sheet` 20dp, `raio_card` 12dp, `raio_interno` 8dp, `raio_selo` 4dp (aninhados: `interno = externo - padding`).
- **Tipografia e acento:** números dinâmicos com `tnum` / monospace; acento só em estado ativo e no máximo 1 CTA principal por tela.
- **Proibido:** `AlertDialog` com radio buttons (usar `BottomSheetDialogFragment`), >2 ações visíveis por card sem overflow (`⋮`), cor acento chapada em cabeçalho, e gravar/enviar grid na webcam virtual.

## Regras de Ouro do Domínio (Nunca Regredir)
1. **Enumeração completa de câmeras:** todas as lentes físicas/lógicas via Camera2 (`cameraIdList` + `physicalCameraIds` + `CONTROL_ZOOM_RATIO_RANGE`), sincronizadas entre celular e PC.
2. **Flash variável:** `FLASH_MODE_TORCH` + `FLASH_STRENGTH_LEVEL` (API 35+, fallback API < 35) no `RepeatingRequest`.
3. **Foco por toque/clique:** `MapeadorFoco` (puro/JVM) converte `(x, y)` normalizado considerando espelho, rotação, `SENSOR_ORIENTATION` e `SCALER_CROP_REGION`.
4. **Ring Light × Dim Screen:** Ring Light desativa Dim Screen; Dim Screen usa `#000000`, brilho mínimo, `WakeLock` e `ForegroundService` sem derrubar a câmera.
5. **Fallback de webcam virtual:** ausência de driver no PC nunca dá crash; preview e controles seguem ativos com banner.

## Comandos Reais de Validação Local
- **Desktop (em `desktop/`):**
  - Focado: `pytest tests/<arquivo>.py -q`
  - Suíte completa: `pytest -q`
- **Android (em `android/`):**
  - Etapa intermediária: `.\gradlew.bat test assembleDebug -q`
  - Validação completa (testes + lint + APK debug): `.\gradlew.bat test lint assembleDebug`
- **Regra de validação:** rodar saída compacta nas etapas intermediárias; suíte completa, lint e build final apenas no encerramento ou última tarefa do lote.

## Travas Invioláveis
- **Git e release:**
  - Nunca executar `git push` por conta própria ao finalizar uma tarefa (sempre commitar localmente, mostrar hash e arquivos alterados e aguardar).
  - Permitir `git push` comum (nunca `--force` / `-f`) SOMENTE quando eu solicitar explicitamente após revisar o commit, verificando antes se não há arquivos sensíveis (`.env`, chaves, tokens, credenciais) no commit.
  - Manter estritamente proibido (trava inviolável): `git push --force`/`-f`, criar ou enviar tags, publicar releases, fazer deploy em produção ou aplicar migrations em produção.
- **Segredos e assinatura:** nunca alterar `.env`, credenciais, tokens, chaves de API ou keystores de assinatura (`android/keystore.properties`, `*.jks`, `*.keystore`).
- **Produção:** nunca rodar migrations ou comandos destrutivos em produção.
- **Hardware físico:** Desktop Windows `.exe`/DLL + App Android — lembrar sempre que a validação final (Camera2, NSD/ADB, MFVCam, áudio/vídeo real) depende de hardware físico (**Galaxy S24 + PC Windows 11**).
- **Modelos:** nunca usar `opus` em lote ou sem autorização explícita do usuário.
- **Concorrência:** nunca rodar agentes concorrentes no mesmo repositório ao mesmo tempo.
- **Versionamento:** atualizar `versionCode` (+1) / `versionName` em `android/app/build.gradle.kts` e `version` em `desktop/pyproject.toml` + `desktop/celcam/__init__.py` apenas em mudanças de código.
- **Git limpo:** `git add` seletivo apenas de código/docs do produto. Nunca commitar `TAREFA_ATUAL.md`, `RESULTADO_CLAUDE.md`, `docs/TAREFA.md`, `docs/RESULTADO_CLAUDE.md`, `dist/`, `local.properties`, `.venv/`, `.claude/`, `scripts/rodar-lote.ps1` nem `Co-Authored-By`.
- **Escopo estrito e edição direta:** ler apenas os arquivos listados na tarefa (expandir só se estritamente necessário); usar ferramentas nativas (nunca scripts temporários para editar); no modo headless (`claude -p`), executar diretamente sem abrir subagentes (`Agent`).
- **Regra das 3 falhas:** se o mesmo erro repetir 3 vezes, diagnosticar a causa raiz antes de editar novamente.
- **Encerramento obrigatório:** antes de encerrar qualquer tarefa, rodar a validação local do projeto e, se houver `TAREFA_ATUAL.md`, gravar resumo curto em `RESULTADO_CLAUDE.md` (arquivos alterados, comando rodado e resultado). Se o fluxo usar `docs/TAREFA.md` (ou `Modo: AUDITORIA`), marcar `[x]` e atualizar `docs/RESULTADO_CLAUDE.md` em no máximo 10 linhas (resposta no terminal em no máximo 3 linhas).

## Orquestração, Balanceamento (~50/50) e Escolha de Modelo/Esforço (`agy` + `claude -p`)
- **Meta de cota:** equilibrar o uso ~50/50 entre `agy` e `claude -p` sem estourar a janela de 5h de nenhum dos dois, mantendo margem de segurança de 5% no limite de 5h do Claude.
- **Protocolo de retomada (novo chat):** ler `CLAUDE.md`, `C:\Users\giuli\Documents\projetos\_misc\Temp\celcam-pro.txt` (se existir) e `git log -n 5 --oneline`, propondo o próximo passo em no máximo 5 linhas.
- **Aviso de modelo no `agy`:** antes de iniciar um lote ou tarefa pesada, o `agy` deve avisar em 1 linha qual modelo selecionar na própria sessão (`leve` para rotear/revisar, `padrão` para N2, `/boost` só em arquitetura/bug travado).
- **Economia de contexto e output:** respostas curtas e objetivas, sem repetir trechos de código; manter contexto estável; não abrir subagentes para edições pequenas/diretas (apenas em buscas amplas).

### Roteamento por Nível de Tarefa
- **N1 — Mecânico** (1–2 arquivos, traduções, textos, CSS/layout simples, docs, versão, revisão de `git diff`):
  - Executar direto no `agy` (modelo leve) **OU** delegar com `claude -p ... --model haiku --effort low` ou `medium` (atenção ao limite de turnos no haiku em tarefas maiores).
- **N2 — Padrão** (2–4 arquivos, telas novas, CRUD, testes, refatoração localizada):
  - Dividir ~50/50 entre `agy` (modelo padrão) e `claude -p ... --model sonnet --effort low` ou `medium`.
- **N3 — Cirúrgico** (4+ arquivos, bug complexo, protocolos/hardware, código nativo Windows/DLL/ADB, Camera2/MediaCodec, concorrência, WebRTC/Electron, SQL crítico):
  - `agy` lê o mínimo necessário, grava spec objetiva em `TAREFA_ATUAL.md` (objetivo, arquivos permitidos, o que não tocar, comando de validação) e delega via:
    ```powershell
    claude -p "Leia CLAUDE.md e TAREFA_ATUAL.md. Implemente estritamente o escopo pedido, rode a validação local e grave resumo curto em RESULTADO_CLAUDE.md. Não faça git commit nem git push." --model sonnet --effort high --permission-mode acceptEdits
    ```
- **Lotes com 2+ tarefas:** quando executados via `scripts/rodar-lote.ps1` em modo headless (`claude -p`), cada tarefa `## [ ] <Título>` em `docs/TAREFA.md` declara `**Agente:** <modelo> / <effort>`, `**MaxTurns:** 25` (até `35`), `**Arquivos:**` e `**Validação:**`, sem repetir boilerplate deste `CLAUDE.md`.

### Pós-delegação, Fallback e Override
- **Pós-delegação:** o `agy` lê apenas `RESULTADO_CLAUDE.md` (ou `docs/RESULTADO_CLAUDE.md`) e revisa `git diff` (sem reimprimir arquivos inteiros).
- **Fallback:** se o `claude` falhar por limite/cooldown ou chegar nos 5% restantes da cota de 5h, o `agy` assume a tarefa ou pausa com estado limpo.
- **Override do usuário:** se o usuário mandar "faz direto" ou "manda pro claude", obedecer imediatamente.
