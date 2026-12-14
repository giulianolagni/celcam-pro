<#
.SYNOPSIS
    Instala/verifica o driver de webcam virtual usado pelo CelCam Pro no Windows.

.DESCRIPTION
    O CelCam Pro envia o video do celular para uma webcam virtual via pyvirtualcam.
    Backends suportados no Windows:
      - UnityCapture (recomendado, sem dependencia do OBS)
      - OBS Virtual Camera (requer o OBS Studio)

    Sem nenhum driver, o aplicativo continua funcionando (preview e controles),
    apenas sem a webcam virtual.

.PARAMETER Metodo
    verificar (padrao) | unitycapture | obs | desinstalar-unitycapture

.EXAMPLE
    .\instalar_webcam_win.ps1                      # apenas verifica o que esta instalado
    .\instalar_webcam_win.ps1 -Metodo unitycapture # baixa e registra o UnityCapture (admin)
    .\instalar_webcam_win.ps1 -Metodo obs          # instala o OBS Studio via winget
#>
[CmdletBinding()]
param(
    [ValidateSet('verificar', 'unitycapture', 'obs', 'desinstalar-unitycapture')]
    [string]$Metodo = 'verificar'
)

$ErrorActionPreference = 'Stop'
$UrlUnityCapture = 'https://github.com/schellingb/UnityCapture/archive/refs/heads/master.zip'

function Test-Administrador {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    return ([Security.Principal.WindowsPrincipal]$id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Test-UnityCaptureInstalado {
    # Categoria DirectShow "Video Input Device": procura um filtro cujo nome contenha "Unity Video Capture".
    $categoria = 'HKLM:\SOFTWARE\Classes\CLSID\{860BB310-5D01-11d0-BD3B-00A0C911CE86}\Instance'
    if (Test-Path $categoria) {
        foreach ($chave in Get-ChildItem -Path $categoria -ErrorAction SilentlyContinue) {
            $nome = (Get-ItemProperty -Path $chave.PSPath -ErrorAction SilentlyContinue).FriendlyName
            if ($nome -like '*Unity Video Capture*') { return $true }
        }
    }
    return (Test-Path (Join-Path $env:ProgramFiles 'UnityCapture\UnityCaptureFilter64.dll'))
}

function Test-ObsInstalado {
    $caminhos = @(
        "$env:ProgramFiles\obs-studio\bin\64bit\obs64.exe",
        "${env:ProgramFiles(x86)}\obs-studio\bin\64bit\obs64.exe"
    )
    return [bool]($caminhos | Where-Object { Test-Path $_ })
}

function Show-Status {
    Write-Host '== Webcam virtual - status ==' -ForegroundColor Cyan
    $unity = Test-UnityCaptureInstalado
    $obs = Test-ObsInstalado
    Write-Host ("UnityCapture : {0}" -f $(if ($unity) { 'instalado' } else { 'nao encontrado' }))
    Write-Host ("OBS Studio   : {0}" -f $(if ($obs) { 'instalado (abra o OBS e inicie a Camera Virtual uma vez)' } else { 'nao encontrado' }))
    if (-not ($unity -or $obs)) {
        Write-Host 'Nenhum driver detectado. Rode com -Metodo unitycapture (admin) ou -Metodo obs.' -ForegroundColor Yellow
    }
}

function Install-UnityCapture {
    if (-not (Test-Administrador)) {
        throw 'Execute este script em um PowerShell como Administrador para registrar o UnityCapture.'
    }
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ('celcam_unitycapture_' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $tmp | Out-Null
    try {
        $zip = Join-Path $tmp 'unitycapture.zip'
        Write-Host 'Baixando UnityCapture...'
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri $UrlUnityCapture -OutFile $zip -UseBasicParsing
        Expand-Archive -Path $zip -DestinationPath $tmp -Force
        $dll64 = Get-ChildItem -Path $tmp -Recurse -Filter 'UnityCaptureFilter64.dll' | Select-Object -First 1
        if (-not $dll64) { throw 'UnityCaptureFilter64.dll nao encontrado no pacote baixado.' }
        # Instala em local estavel (a DLL precisa permanecer no disco depois do registro)
        $destino = Join-Path $env:ProgramFiles 'UnityCapture'
        New-Item -ItemType Directory -Path $destino -Force | Out-Null
        Copy-Item -Path (Join-Path $dll64.DirectoryName 'UnityCaptureFilter*.dll') -Destination $destino -Force
        Write-Host 'Registrando filtro DirectShow...'
        $p = Start-Process -FilePath 'regsvr32.exe' -ArgumentList @('/s', (Join-Path $destino 'UnityCaptureFilter64.dll')) -Wait -PassThru
        if ($p.ExitCode -ne 0) { throw "regsvr32 falhou (codigo $($p.ExitCode))." }
        $dll32 = Join-Path $destino 'UnityCaptureFilter32.dll'
        if (Test-Path $dll32) {
            Start-Process -FilePath 'regsvr32.exe' -ArgumentList @('/s', $dll32) -Wait | Out-Null
        }
        Write-Host 'UnityCapture instalado. Reinicie apps que usam a webcam (Teams, Zoom, navegador).' -ForegroundColor Green
    }
    finally {
        Remove-Item -Path $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Uninstall-UnityCapture {
    if (-not (Test-Administrador)) { throw 'Execute como Administrador.' }
    $destino = Join-Path $env:ProgramFiles 'UnityCapture'
    foreach ($nome in 'UnityCaptureFilter64.dll', 'UnityCaptureFilter32.dll') {
        $dll = Join-Path $destino $nome
        if (Test-Path $dll) { Start-Process -FilePath 'regsvr32.exe' -ArgumentList @('/s', '/u', $dll) -Wait | Out-Null }
    }
    Remove-Item -Path $destino -Recurse -Force -ErrorAction SilentlyContinue
    Write-Host 'UnityCapture removido.' -ForegroundColor Green
}

function Install-Obs {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw 'winget nao encontrado. Baixe o OBS Studio em https://obsproject.com/ e instale manualmente.'
    }
    winget install --id OBSProject.OBSStudio -e --accept-package-agreements --accept-source-agreements
    Write-Host 'OBS instalado. Abra o OBS e clique em "Iniciar Camera Virtual" uma vez para registrar o dispositivo.' -ForegroundColor Green
}

try {
    switch ($Metodo) {
        'verificar'               { Show-Status }
        'unitycapture'            { Install-UnityCapture; Show-Status }
        'obs'                     { Install-Obs; Show-Status }
        'desinstalar-unitycapture' { Uninstall-UnityCapture; Show-Status }
    }
}
catch {
    Write-Host "Erro: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
