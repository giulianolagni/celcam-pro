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
    Pula o build do APK (reaproveita o APK em dist/v<versao>/, se existir; sem ele, release so Desktop).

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
    Write-Warning "$NomeApk nao existe em ${Saida}: gerando release somente Desktop."
}

# --- 2. PyInstaller ---
if (-not $PularDesktop) {
    $py = Join-Path $Desktop '.venv\Scripts\python.exe'
    if (-not (Test-Path $py)) { throw 'desktop/.venv nao encontrado. Crie o ambiente e instale as dependencias antes.' }

    Invoke-Passo 'Garantindo pyinstaller no .venv' {
        & $py -m pip show pyinstaller *> $null
        if ($LASTEXITCODE -ne 0) { & $py -m pip install pyinstaller }
    }
    # UnityCapture (MIT): DLLs 64/32 bits embutidas (cache em desktop/vendor/unitycapture; baixa se ausente)
    $cacheUc = Join-Path $Desktop 'vendor\unitycapture'
    $dllsUc = @('UnityCaptureFilter64.dll', 'UnityCaptureFilter32.dll')
    $faltando = $dllsUc | Where-Object { -not (Test-Path (Join-Path $cacheUc $_)) }
    if ($faltando -or -not (Test-Path (Join-Path $cacheUc 'LICENSE-UnityCapture.txt'))) {
        Write-Host "`n>> Baixando UnityCapture (DLLs + licenca MIT) para o cache local" -ForegroundColor Cyan
        $tmpUc = Join-Path ([IO.Path]::GetTempPath()) ('celcam_uc_' + [guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Force -Path $tmpUc, $cacheUc | Out-Null
        try {
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            $zipUc = Join-Path $tmpUc 'unitycapture.zip'
            Invoke-WebRequest -Uri 'https://github.com/schellingb/UnityCapture/archive/refs/heads/master.zip' -OutFile $zipUc -UseBasicParsing
            Expand-Archive -Path $zipUc -DestinationPath $tmpUc -Force
            foreach ($nome in $dllsUc) {
                $achado = Get-ChildItem -Path $tmpUc -Recurse -Filter $nome | Select-Object -First 1
                if (-not $achado) { throw "$nome nao encontrado no pacote do UnityCapture." }
                Copy-Item $achado.FullName (Join-Path $cacheUc $nome) -Force
            }
            # O repositorio nao traz arquivo de licenca (so a secao "License" do README): grava o aviso MIT.
            $licenca = @"
UnityCaptureFilter (DirectShow) - https://github.com/schellingb/UnityCapture
Copyright (c) 2018 Bernhard Schelling
Copyright (c) 2016 MHD Yamen Saraiji

MIT License

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and
associated documentation files (the "Software"), to deal in the Software without restriction,
including without limitation the rights to use, copy, modify, merge, publish, distribute,
sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or
substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT
NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM,
DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT
OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
"@
            Set-Content -Path (Join-Path $cacheUc 'LICENSE-UnityCapture.txt') -Value $licenca -Encoding UTF8
        } finally {
            Remove-Item $tmpUc -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
    foreach ($nome in $dllsUc) {
        if (-not (Test-Path (Join-Path $cacheUc $nome))) { throw "$nome ausente em $cacheUc (necessario para a webcam virtual 1-clique)." }
    }

    # Camera nativa Win11 (celcam_mfvcam.dll): opcional; sem toolchain, segue so com UnityCapture.
    try {
        & (Join-Path $PSScriptRoot 'build_mfvcam.ps1')
    } catch {
        Write-Warning "build_mfvcam.ps1 falhou ($($_.Exception.Message)); empacotando sem celcam_mfvcam.dll."
    }
    $global:LASTEXITCODE = 0

    # Modelos de IA (cache em desktop/vendor/modelos): opcionais, o app baixa sob demanda se faltarem.
    # Mesmos nomes, URLs e validacao de desktop/celcam/video/ia_modelos.py.
    $cacheIa = Join-Path $Desktop 'vendor\modelos'
    New-Item -ItemType Directory -Force -Path $cacheIa | Out-Null
    $modelosIa = @{
        'human_segmentation_pphumanseg_2023mar.onnx' = 'https://github.com/opencv/opencv_zoo/raw/main/models/human_segmentation_pphumanseg/human_segmentation_pphumanseg_2023mar.onnx'
        'version-RFB-320.onnx' = 'https://github.com/Linzaer/Ultra-Light-Fast-Generic-Face-Detector-1MB/raw/master/models/onnx/version-RFB-320.onnx'
    }
    function Test-ModeloIa([string]$Caminho) {
        if (-not (Test-Path $Caminho)) { return $false }
        if ((Get-Item $Caminho).Length -le 50KB) { return $false }
        $fluxo = [IO.File]::OpenRead($Caminho)
        try {
            $bytes = New-Object byte[] 64
            $lidos = $fluxo.Read($bytes, 0, 64)
        } finally { $fluxo.Dispose() }
        $inicio = [Text.Encoding]::ASCII.GetString($bytes, 0, $lidos)
        return -not ($inicio.StartsWith('version https://git-lfs') -or $inicio.TrimStart().StartsWith('<'))
    }
    foreach ($nome in $modelosIa.Keys) {
        $destino = Join-Path $cacheIa $nome
        if (Test-ModeloIa $destino) { continue }
        # Arquivo invalido no cache nao pode ir para o pacote.
        Remove-Item $destino -Force -ErrorAction SilentlyContinue
        $temporario = "$destino.tmp"
        try {
            Write-Host "`n>> Baixando modelo de IA $nome" -ForegroundColor Cyan
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            Invoke-WebRequest -Uri $modelosIa[$nome] -OutFile $temporario -UseBasicParsing
            if (-not (Test-ModeloIa $temporario)) { throw 'arquivo invalido (pequeno, ponteiro Git LFS ou HTML)' }
            Move-Item $temporario $destino -Force
        } catch {
            Write-Warning "Modelo $nome nao baixado ($($_.Exception.Message)); o app o baixara sob demanda."
        } finally {
            Remove-Item $temporario -Force -ErrorAction SilentlyContinue
        }
    }

    Invoke-Passo 'PyInstaller (celcam.spec)' {
        Push-Location $Desktop
        try { & $py -m PyInstaller celcam.spec --noconfirm --clean } finally { Pop-Location }
    }

    $pacote = Join-Path $Desktop 'dist\CelCamPro'
    if (-not (Test-Path (Join-Path $pacote 'CelCamPro.exe'))) { throw 'CelCamPro.exe nao foi gerado.' }
    if (-not (Get-ChildItem -Path $pacote -Recurse -Filter 'UnityCaptureFilter64.dll')) { throw 'UnityCaptureFilter64.dll nao foi empacotada.' }

    # --- 3. ZIP ---
    $staging = Join-Path $Raiz 'desktop\build\release-staging'
    if (Test-Path $staging) { Remove-Item $staging -Recurse -Force }
    $raizZip = Join-Path $staging 'CelCamPro'
    New-Item -ItemType Directory -Force -Path $raizZip | Out-Null
    Copy-Item (Join-Path $pacote '*') $raizZip -Recurse -Force
    Copy-Item (Join-Path $PSScriptRoot 'instalar_webcam_win.ps1') $raizZip -Force

    $apkLeiame = if (Test-Path (Join-Path $Saida $NomeApk)) { "($NomeApk)" } else { '(versao mais recente disponivel)' }
    $leiame = @"
CelCam Pro v$Versao - Desktop para Windows (x64)
================================================

O CelCam Pro transforma o celular Android em uma webcam profissional no PC.

COMO USAR
1. Extraia esta pasta inteira (nao execute de dentro do ZIP).
2. Execute CelCamPro.exe.
3. Instale o aplicativo Android $apkLeiame no celular e abra-o.
4. Conecte por USB (Depuracao USB ativada e 'adb' instalado) ou pela mesma rede Wi-Fi
   (descoberta automatica mDNS ou IP manual no campo da janela principal).

WEBCAM VIRTUAL (1 clique)
O driver UnityCapture (licenca MIT) ja vem embutido. Para usar o video do celular em Zoom,
Teams, OBS etc., clique em "Ativar Webcam Virtual" no banner do aplicativo e aceite o aviso
de administrador do Windows. A camera "Unity Video Capture" fica disponivel na hora.
Alternativas (opcionais), pelo PowerShell nesta pasta:
  - .\instalar_webcam_win.ps1                         (verifica o que esta instalado)
  - .\instalar_webcam_win.ps1 -Metodo obs             (instala o OBS Studio via winget)
Sem driver, o aplicativo funciona normalmente (preview e controles), apenas sem a webcam virtual.

ATUALIZACAO AUTOMATICA
Ao abrir, o aplicativo verifica novas versoes no GitHub, baixa, confere o SHA-256 e se reinicia
atualizado. Tambem ha o botao "Verificar atualizacoes" no painel lateral.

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
$artefatos = @($NomeApk, $NomeZip) | Where-Object { Test-Path (Join-Path $Saida $_) }
$linhas = foreach ($nome in $artefatos) {
    $hash = (Get-FileHash -Algorithm SHA256 -Path (Join-Path $Saida $nome)).Hash.ToLower()
    "$hash  $nome"
}
# UTF-8 sem BOM e fim de linha LF, para compatibilidade com `sha256sum -c`.
[System.IO.File]::WriteAllText((Join-Path $Saida 'SHA256SUMS.txt'), (($linhas -join "`n") + "`n"), (New-Object System.Text.UTF8Encoding($false)))

Write-Host "`nConcluido: $Saida" -ForegroundColor Green
Get-ChildItem $Saida | Select-Object Name, @{n = 'MB'; e = { [math]::Round($_.Length / 1MB, 2) } } | Format-Table -AutoSize
Get-Content (Join-Path $Saida 'SHA256SUMS.txt')
