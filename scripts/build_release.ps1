<#
.SYNOPSIS
    Gera os artefatos de distribuicao do CelCam Pro em dist/v<versao>/.

.DESCRIPTION
    Reproduz o empacotamento completo:
      1. APK release assinado (Gradle assembleRelease; usa android/keystore.properties se existir)
      2. Executavel Windows (PyInstaller --onedir, desktop/celcam.spec)
      3. ZIP CelCamPro-v<versao>-windows-x64.zip (executavel + instalar_webcam_win.ps1 + LEIA-ME.txt)
      4. SHA256SUMS.txt (formato "<hash>  <arquivo>")

    A versao e lida de desktop/pyproject.toml (campo version). Rode a partir de qualquer pasta.

.PARAMETER PularAndroid
    Pula o build do APK (reaproveita dist/v<versao>/CelCamPro-v<versao>-android.apk existente).

.PARAMETER PularDesktop
    Pula o PyInstaller e o ZIP (reaproveita o ZIP existente).

.EXAMPLE
    .\scripts\build_release.ps1
    .\scripts\build_release.ps1 -PularAndroid
#>
[CmdletBinding()]
param(
    [switch]$PularAndroid,
    [switch]$PularDesktop
)

$ErrorActionPreference = 'Stop'

$Raiz = Split-Path -Parent $PSScriptRoot
$Android = Join-Path $Raiz 'android'
$Desktop = Join-Path $Raiz 'desktop'

# --- Versao (fonte unica: desktop/pyproject.toml) ---
$linhaVersao = Select-String -Path (Join-Path $Desktop 'pyproject.toml') -Pattern '^\s*version\s*=\s*"([^"]+)"' | Select-Object -First 1
if (-not $linhaVersao) { throw 'Nao foi possivel ler a versao em desktop/pyproject.toml.' }
$Versao = $linhaVersao.Matches[0].Groups[1].Value
Write-Host "== CelCam Pro v$Versao ==" -ForegroundColor Cyan

$Saida = Join-Path $Raiz "dist\v$Versao"
New-Item -ItemType Directory -Force -Path $Saida | Out-Null
$NomeApk = "CelCamPro-v$Versao-android.apk"
$NomeZip = "CelCamPro-v$Versao-windows-x64.zip"

function Invoke-Passo([string]$Descricao, [scriptblock]$Bloco) {
    Write-Host "`n>> $Descricao" -ForegroundColor Cyan
    & $Bloco
    if ($LASTEXITCODE -ne 0) { throw "Falha em: $Descricao (codigo $LASTEXITCODE)" }
}

# --- 1. APK release ---
if (-not $PularAndroid) {
    if (-not (Test-Path (Join-Path $Android 'keystore.properties'))) {
        Write-Warning 'android/keystore.properties ausente: o APK release sairia SEM assinatura. Interrompendo.'
        throw 'Configure o keystore de release antes de gerar a distribuicao.'
    }
    Invoke-Passo 'Gradle assembleRelease' {
        Push-Location $Android
        try { & .\gradlew.bat assembleRelease --console=plain } finally { Pop-Location }
    }
    $apkOrigem = Join-Path $Android 'app\build\outputs\apk\release\app-release.apk'
    if (-not (Test-Path $apkOrigem)) { throw "APK nao encontrado: $apkOrigem" }
    Copy-Item $apkOrigem (Join-Path $Saida $NomeApk) -Force
} elseif (-not (Test-Path (Join-Path $Saida $NomeApk))) {
    throw "-PularAndroid usado, mas $NomeApk nao existe em $Saida."
}

# --- 2. PyInstaller ---
if (-not $PularDesktop) {
    $py = Join-Path $Desktop '.venv\Scripts\python.exe'
    if (-not (Test-Path $py)) { throw 'desktop/.venv nao encontrado. Crie o ambiente e instale as dependencias antes.' }

    Invoke-Passo 'Garantindo pyinstaller no .venv' {
        & $py -m pip show pyinstaller *> $null
        if ($LASTEXITCODE -ne 0) { & $py -m pip install pyinstaller }
    }
    Invoke-Passo 'PyInstaller (celcam.spec)' {
        Push-Location $Desktop
        try { & $py -m PyInstaller celcam.spec --noconfirm --clean } finally { Pop-Location }
    }

    $pacote = Join-Path $Desktop 'dist\CelCamPro'
    if (-not (Test-Path (Join-Path $pacote 'CelCamPro.exe'))) { throw 'CelCamPro.exe nao foi gerado.' }

    # --- 3. ZIP ---
    $staging = Join-Path $Raiz 'desktop\build\release-staging'
    if (Test-Path $staging) { Remove-Item $staging -Recurse -Force }
    $raizZip = Join-Path $staging 'CelCamPro'
    New-Item -ItemType Directory -Force -Path $raizZip | Out-Null
    Copy-Item (Join-Path $pacote '*') $raizZip -Recurse -Force
    Copy-Item (Join-Path $PSScriptRoot 'instalar_webcam_win.ps1') $raizZip -Force

    $leiame = @"
CelCam Pro v$Versao - Desktop para Windows (x64)
================================================

O CelCam Pro transforma o celular Android em uma webcam profissional no PC.

COMO USAR
1. Extraia esta pasta inteira (nao execute de dentro do ZIP).
2. Execute CelCamPro.exe.
3. Instale o aplicativo Android (CelCamPro-v$Versao-android.apk) no celular e abra-o.
4. Conecte por USB (Depuracao USB ativada e 'adb' instalado) ou pela mesma rede Wi-Fi
   (descoberta automatica mDNS ou IP manual no campo da janela principal).

WEBCAM VIRTUAL (opcional)
Para usar o video do celular em Zoom, Teams, OBS etc., instale um driver de webcam virtual:
  - Abra o PowerShell nesta pasta e rode:  .\instalar_webcam_win.ps1
    (sem argumentos apenas verifica o que esta instalado)
  - .\instalar_webcam_win.ps1 -Metodo unitycapture   (requer PowerShell como administrador)
  - .\instalar_webcam_win.ps1 -Metodo obs             (instala o OBS Studio via winget)
Sem driver, o aplicativo funciona normalmente (preview e controles), apenas sem a webcam virtual.

PROBLEMAS COMUNS
  - Libere as portas TCP 5544 (video) e 5545 (controle) no Firewall do Windows.
  - Se o Windows SmartScreen avisar, escolha 'Mais informacoes' > 'Executar assim mesmo'
    (o executavel nao possui assinatura de codigo).
  - Confira a integridade dos arquivos com SHA256SUMS.txt (Get-FileHash -Algorithm SHA256).
"@
    Set-Content -Path (Join-Path $raizZip 'LEIA-ME.txt') -Value $leiame -Encoding UTF8

    $zipDestino = Join-Path $Saida $NomeZip
    if (Test-Path $zipDestino) { Remove-Item $zipDestino -Force }
    # ZipFile (.NET) grava separadores '/', ao contrario do Compress-Archive do PowerShell 5.1.
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::CreateFromDirectory($raizZip, $zipDestino, [System.IO.Compression.CompressionLevel]::Optimal, $true)
    Remove-Item $staging -Recurse -Force
} elseif (-not (Test-Path (Join-Path $Saida $NomeZip))) {
    throw "-PularDesktop usado, mas $NomeZip nao existe em $Saida."
}

# --- 4. SHA256SUMS.txt ---
Write-Host "`n>> SHA256SUMS.txt" -ForegroundColor Cyan
$linhas = foreach ($nome in @($NomeApk, $NomeZip)) {
    $hash = (Get-FileHash -Algorithm SHA256 -Path (Join-Path $Saida $nome)).Hash.ToLower()
    "$hash  $nome"
}
# UTF-8 sem BOM e fim de linha LF, para compatibilidade com `sha256sum -c`.
[System.IO.File]::WriteAllText((Join-Path $Saida 'SHA256SUMS.txt'), (($linhas -join "`n") + "`n"), (New-Object System.Text.UTF8Encoding($false)))

Write-Host "`nConcluido: $Saida" -ForegroundColor Green
Get-ChildItem $Saida | Select-Object Name, @{n = 'MB'; e = { [math]::Round($_.Length / 1MB, 2) } } | Format-Table -AutoSize
Get-Content (Join-Path $Saida 'SHA256SUMS.txt')
