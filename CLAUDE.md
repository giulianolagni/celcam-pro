# CelCam Pro

Webcam profissional: app Android (Kotlin, Camera2) que transmite para um app desktop (Python, PySide6). Código, comentários, commits, docs e UI em português, porque o produto e o mantenedor são brasileiros.

## Comandos

| O quê | Comando |
|---|---|
| Checagem rápida (a mesma do CI) | `bash scripts/check.sh` |
| Desktop, um arquivo | em `desktop/`: `python -m pytest tests/<arquivo>.py -q` |
| Desktop, tudo | em `desktop/`: `python -m pytest -q` |
| Android, testes e APK | em `android/`: `./gradlew test assembleDebug` |
| Android, completo (lento, roda no CI) | em `android/`: `./gradlew test lint assembleDebug` |

No PowerShell, troque `./gradlew` por `.\gradlew.bat` e `bash` por `& "C:\Program Files\Git\bin\bash.exe"`, que não fica no PATH. O build Android usa JDK 17. Durante o trabalho, rode só o teste do que mudou; a suíte inteira fica para o fim.

Sem celular, `python scripts/simulador_celular.py` serve o protocolo real em `127.0.0.1`. É com ele que os testes `desktop/tests/test_e2e_*.py` exercitam o fluxo completo.

## Decisões que o código não deixa óbvias

- **Contrato entre os apps:** `protocolo/PROTOCOLO.md`. O celular é a fonte do estado e o PC reflete o `estado_sync`. Celular e PC se atualizam separadamente, então uma mudança incompatível quebra quem atualizou só um lado: altere documento, Android, desktop e simulador juntos.
- **`targetSdk` fica em 35, com `compileSdk` 37:** mirar a API 37 ativa as restrições de rede local do Android 17, que quebram a conexão no Galaxy S24+.
- **Camera2 direto, sem CameraX, e Views, sem Compose:** o app depende de controles por lente e de overlays em `Canvas`; misturar as duas pilhas criaria dois caminhos para manter.
- **Atualização automática:** os apps instalados consultam `releases/latest` deste repositório. Publicar uma release chega direto aos usuários, por isso tags e releases são feitas só pelo mantenedor.
- **Assinatura Android:** o keystore em `android/keystore/` existe só no PC do mantenedor e fora do Git. Sem ele não há como atualizar o app já instalado, então não leia, mova nem apague esses arquivos.

## Comportamentos que não podem regredir

1. **Todas as lentes aparecem**, no celular e no PC. Combine `cameraIdList`, `physicalCameraIds` e `CONTROL_ZOOM_RATIO_RANGE`: cada fabricante expõe as lentes de um jeito, e usar uma só fonte esconde câmeras.
2. **O flash tem intensidade variável** (`FLASH_STRENGTH_LEVEL`, API 35+), com fallback para liga/desliga, porque o `minSdk` é 26.
3. **O foco acerta o ponto tocado** mesmo com espelho, rotação e zoom. A conversão fica em `MapeadorFoco`, sem dependência de Android, para ser testável na JVM.
4. **Ring Light desliga o Dim Screen**, pois um precisa da tela clara e o outro, preta. O Dim Screen mantém a câmera transmitindo, via `WakeLock` e `ForegroundService`.
5. **Sem driver de webcam virtual, o desktop continua funcionando** com preview, controles e um aviso. A falta do driver não pode virar crash.
6. **Grid e HUD são só do preview.** Se entrarem no vídeo, aparecem na reunião do usuário.

## UI

Visual de estúdio: escuro, técnico e discreto, para não competir com a imagem da câmera.

- No Android, use cores do tema (`?attr/...`) e as dimensões de `dimens.xml`, para as telas mudarem juntas. O `check.sh` recusa hex em layout.
- Cor de acento indica estado ativo, com no máximo um botão principal por tela; usada em todo lugar, ela deixa de informar.
- Escolhas usam `BottomSheetDialogFragment`, não `AlertDialog` com radio buttons, para alcançar com o polegar no celular apoiado.
- Até duas ações visíveis por card; as demais vão no menu `⋮`.
- Números que mudam ao vivo usam `tnum` ou fonte monoespaçada, para o texto não tremer.

## Git e entrega

- Trabalhe em uma branch e faça commit nela ao terminar. O `git add` é seletivo, para não levar arquivos locais.
- Numa sessão na nuvem, faça push só da branch da tarefa, já que é o único jeito de entregar o PR. No PC do mantenedor, faça push só quando ele pedir. A `main` recebe mudanças por PR, e quem faz o merge é o mantenedor.
- Commits não levam `Co-Authored-By`.
- Mude a versão só quando a tarefa pedir ou em mudança de código do app: `versionCode` e `versionName` em `android/app/build.gradle.kts`; no desktop, `pyproject.toml` e `celcam/__init__.py`, que o `check.sh` compara.
- Se o mesmo erro voltar três vezes, pare de editar e procure a causa raiz.
- Se a tarefa veio de `TAREFA_ATUAL.md`, resuma o resultado em `RESULTADO_CLAUDE.md`. Se veio de `docs/TAREFA.md`, marque `[x]` e resuma em `docs/RESULTADO_CLAUDE.md`, em até 10 linhas. A automação local lê esses arquivos.

**Pronto** significa: `scripts/check.sh` verde, teste novo cobrindo a mudança e uma lista do que ficou sem testar. Câmera, MFVCam, ADB, NSD e áudio reais só podem ser validados num Galaxy S24 com um PC Windows 11, então diga isso em vez de dar como testado.
