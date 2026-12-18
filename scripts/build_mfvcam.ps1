<#
.SYNOPSIS
    Compila a camera virtual nativa (celcam_mfvcam.dll) em Release x64 e copia para desktop/vendor/mfvcam/.

.DESCRIPTION
    1. Localiza o Visual Studio / Build Tools com MSVC x64 via vswhere.exe
    2. Carrega o ambiente do compilador (vcvars64.bat) e, na MESMA sessao cmd, roda o CMake
       empacotado no VS (gerador Ninja) sobre desktop/native/mfvcam
    3. Copia celcam_mfvcam.dll para desktop/vendor/mfvcam/ (cache local, nao versionado)

    Requisitos: VS 2022 (ou Build Tools) com "Desenvolvimento para desktop com C++" e Windows SDK
    10.0.22000+ (mfvirtualcamera.h). Rode a partir de qualquer pasta.

.PARAMETER Limpar
    Apaga a pasta de build antes de compilar.

.EXAMPLE
    .\scripts\build_mfvcam.ps1
    .\scripts\build_mfvcam.ps1 -Limpar
#>
[CmdletBinding()]
param(
    [switch]$Limpar
)

$ErrorActionPreference = 'Stop'

$Raiz = Split-Path -Parent $PSScriptRoot
$Fonte = Join-Path $Raiz 'desktop\native\mfvcam'
$Build = Join-Path $Fonte 'build'
$Destino = Join-Path $Raiz 'desktop\vendor\mfvcam'

# --- 1. Visual Studio via vswhere ---
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
if (-not (Test-Path $vswhere)) { throw "vswhere.exe nao encontrado em $vswhere. Instale o Visual Studio 2022 / Build Tools." }

$vs = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vs) { throw 'Nenhuma instalacao do Visual Studio com MSVC x64 encontrada.' }
Write-Host "== Visual Studio: $vs ==" -ForegroundColor Cyan

$vcvars = Join-Path $vs 'VC\Auxiliary\Build\vcvars64.bat'
if (-not (Test-Path $vcvars)) { throw "vcvars64.bat nao encontrado em $vcvars." }

# CMake e Ninja empacotados no VS (com fallback para os do PATH)
$cmakeVs = Join-Path $vs 'Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe'
$ninjaVs = Join-Path $vs 'Common7\IDE\CommonExtensions\Microsoft\CMake\Ninja\ninja.exe'
$cmake = if (Test-Path $cmakeVs) { $cmakeVs } else { 'cmake' }
if (Test-Path $ninjaVs) {
    $gerador = "-G Ninja -DCMAKE_MAKE_PROGRAM=`"$ninjaVs`""
} else {
    $gerador = '-G "NMake Makefiles"'
}

if ($Limpar -and (Test-Path $Build)) {
    Write-Host '>> Limpando pasta de build' -ForegroundColor Cyan
    Remove-Item -Recurse -Force $Build
}

# --- 2. Configurar + compilar numa unica sessao cmd (o ambiente do vcvars nao persiste no PowerShell) ---
#     As linhas vao para um .cmd dentro de build/ (evita o escape de aspas do PowerShell 5.1 com cmd.exe).
New-Item -ItemType Directory -Force -Path $Build | Out-Null
$script = Join-Path $Build 'compilar.cmd'
$linhas = @(
    '@echo off',
    "call `"$vcvars`" >nul || exit /b 1",
    "`"$cmake`" -S `"$Fonte`" -B `"$Build`" $gerador -DCMAKE_BUILD_TYPE=Release || exit /b 1",
    "`"$cmake`" --build `"$Build`" --config Release || exit /b 1"
)
Set-Content -Path $script -Value $linhas -Encoding ASCII

Write-Host '>> CMake (Release x64)' -ForegroundColor Cyan
# vcvars64 chama vswhere pelo PATH; e stderr de executavel nativo nao deve abortar o script.
$env:PATH = "$(Split-Path -Parent $vswhere);$env:PATH"
$preferenciaAnterior = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
& cmd.exe /d /c $script
$codigo = $LASTEXITCODE
$ErrorActionPreference = $preferenciaAnterior
if ($codigo -ne 0) { throw "Falha no build da celcam_mfvcam.dll (codigo $codigo)." }

$dll = Join-Path $Build 'celcam_mfvcam.dll'
if (-not (Test-Path $dll)) { throw "DLL nao gerada: $dll" }

# --- 3. Copiar para o vendor ---
New-Item -ItemType Directory -Force -Path $Destino | Out-Null
Copy-Item -Force $dll $Destino
$final = Join-Path $Destino 'celcam_mfvcam.dll'
$tamanho = (Get-Item $final).Length
Write-Host "OK: $final ($tamanho bytes)" -ForegroundColor Green
