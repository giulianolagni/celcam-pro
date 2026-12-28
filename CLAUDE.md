# CelCam Pro

Professional webcam system: an Android app (Kotlin, Camera2) that streams to a desktop app (Python, PySide6). Code, comments and UI are in Portuguese, because the product and its maintainer are Brazilian. Commits, PRs and documentation are in English (see Git & Commits).

## Commands

| Task | Command |
|---|---|
| Quick check (same script as CI) | `bash scripts/check.sh` |
| Desktop, single file | in `desktop/`: `python -m pytest tests/<file>.py -q` |
| Desktop, full suite | in `desktop/`: `python -m pytest -q` |
| Android, tests and APK | in `android/`: `./gradlew test assembleDebug` |
| Android, full (slow, runs in CI) | in `android/`: `./gradlew test lint assembleDebug` |

In PowerShell, use `.\gradlew.bat` instead of `./gradlew`, and `& "C:\Program Files\Git\bin\bash.exe"` instead of `bash`, since Git Bash is not on the PATH. The Android build uses JDK 17. While working, run only the tests for what changed; leave the full suite for the end.

No phone is needed for end-to-end work: `python scripts/simulador_celular.py` serves the real protocol on `127.0.0.1`, and the `desktop/tests/test_e2e_*.py` tests use it to exercise the whole flow.

## Decisions the code does not explain

- **Contract between the apps:** `protocolo/PROTOCOLO.md`. The phone owns the state and the PC mirrors `estado_sync`. Phone and PC update separately, so an incompatible change breaks anyone who has updated only one side: change the document, Android, desktop and simulator together.
- **`targetSdk` stays at 35, with `compileSdk` 37:** targeting API 37 enables Android 17's local network restrictions, which break the connection on the Galaxy S24+.
- **Camera2 directly, not CameraX, and Views, not Compose:** the app depends on per-lens controls and `Canvas` overlays; mixing the stacks would leave two paths to maintain.
- **Auto-update:** installed apps poll this repository's `releases/latest`. Publishing a release reaches users immediately, so only the maintainer creates tags and releases.
- **Android signing:** the keystore in `android/keystore/` exists only on the maintainer's PC, outside Git. Without it the installed app can no longer be updated, so do not read, move or delete those files.

## Behaviors that must not regress

1. **Every lens is listed**, on both phone and PC. Combine `cameraIdList`, `physicalCameraIds` and `CONTROL_ZOOM_RATIO_RANGE`: each manufacturer exposes lenses differently, and relying on a single source hides cameras.
2. **The flash has variable intensity** (`FLASH_STRENGTH_LEVEL`, API 35+), falling back to on/off because `minSdk` is 26.
3. **Focus lands on the tapped point**, even with mirroring, rotation and zoom. The conversion lives in `MapeadorFoco`, free of Android dependencies so it can be tested on the JVM.
4. **Ring Light turns Dim Screen off**, because one needs a bright screen and the other a black one. Dim Screen keeps the camera streaming through a `WakeLock` and a `ForegroundService`.
5. **The desktop app still works without a virtual webcam driver**, with preview, controls and a warning. A missing driver must not cause a crash.
6. **Grid and HUD are preview-only.** If they leak into the video, they show up in the user's meeting.

## UI

Studio look: dark, technical and discreet, so it does not compete with the camera image.

- On Android, use theme colors (`?attr/...`) and the dimensions in `dimens.xml`, so screens change together. `check.sh` rejects hex colors in layouts.
- The accent color marks active state, with at most one primary button per screen; used everywhere, it stops conveying anything.
- Choices use `BottomSheetDialogFragment`, not an `AlertDialog` with radio buttons, so they are within thumb reach on a mounted phone.
- Show at most two actions per card; the rest go in the `⋮` menu.
- Numbers that change live use `tnum` or a monospaced font, so the text does not jitter.

## Git & Commits

- Write commit messages, PR titles and descriptions, and documentation in English, using Conventional Commits (`feat:`, `fix:`, `chore:`, `ci:`, `docs:`, `refactor:`, `test:`) for commits and PR titles.
- This applies going forward: never rewrite existing history to translate old commits.
- Never add `Co-Authored-By` trailers or AI tool footers.
- Stage files selectively, to keep local files out.
- Bump the version only when the task asks for it or when app code changes: `versionCode` and `versionName` in `android/app/build.gradle.kts`; on the desktop, `pyproject.toml` and `celcam/__init__.py`, which `check.sh` compares.
- If the same error comes back three times, stop editing and find the root cause.
- If the task came from `TAREFA_ATUAL.md`, summarize the result in `RESULTADO_CLAUDE.md`. If it came from `docs/TAREFA.md`, mark it `[x]` and summarize in `docs/RESULTADO_CLAUDE.md`, in at most 10 lines. Local automation reads these files.

## Autonomous Delivery (No Manual Command Dumps)

- Complete tasks end-to-end on a feature branch: run local checks, commit, push, open a PR (`gh pr create`), wait for CI (`gh pr checks --watch`), merge once it is green (`gh pr merge --merge --delete-branch`), and sync local `main` (`git switch main && git pull origin main`).
- Do not hand the user a list of `!` shell commands for routine git, PR, merge or release steps that `.claude/settings.json` allows. Stop and ask only when CI still fails after fix attempts, a destructive operation is genuinely needed, or an explicit safety rule blocks the action.
- `main` changes only through PRs. Tags and releases stay with the maintainer, as explained under Auto-update.

**Done** means `scripts/check.sh` passes, a new test covers the change, and you list what was left untested. Real camera, MFVCam, ADB, NSD and audio can only be validated on a Galaxy S24 with a Windows 11 PC, so say so instead of reporting them as tested.
