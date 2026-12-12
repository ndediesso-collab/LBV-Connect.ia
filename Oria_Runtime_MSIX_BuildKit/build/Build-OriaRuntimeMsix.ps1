[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[A-Za-z0-9.]{3,150}$')]
    [string]$PackageIdentityName,

    [Parameter(Mandatory = $true)]
    [ValidatePattern('^CN=.+$')]
    [string]$PackagePublisher,

    [Parameter(Mandatory = $true)]
    [ValidateLength(2, 50)]
    [string]$PublisherDisplayName,

    [ValidatePattern('^\d{1,5}\.\d{1,5}\.\d{1,5}\.\d{1,5}$')]
    [string]$Version = '0.3.0.0',

    [string]$OpenCodePath = (Join-Path $env:LOCALAPPDATA 'Oria\Runtime\app\tools\engine\opencode.exe'),
    [string]$OpenCodeVersion = '2.5.1',
    [string]$PythonPath = (Join-Path $env:LOCALAPPDATA 'Oria\Runtime\venv\Scripts\python.exe')
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Write-Step([string]$Message) {
    Write-Host "[Oria MSIX] $Message" -ForegroundColor Cyan
}

function New-OriaLogo([string]$Path, [int]$Size) {
    Add-Type -AssemblyName System.Drawing
    $bitmap = [System.Drawing.Bitmap]::new(
        $Size,
        $Size,
        [System.Drawing.Imaging.PixelFormat]::Format32bppArgb
    )
    $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
    $pen = $null
    try {
        $graphics.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
        $graphics.Clear([System.Drawing.Color]::FromArgb(0, 0, 0))
        $margin = [int][Math]::Round($Size * 0.16)
        $stroke = [single][Math]::Max(2, [Math]::Round($Size * 0.105))
        $pen = [System.Drawing.Pen]::new([System.Drawing.Color]::White, $stroke)
        $graphics.DrawEllipse(
            $pen,
            $margin,
            $margin,
            ($Size - 2 * $margin),
            ($Size - 2 * $margin)
        )
        $bitmap.Save($Path, [System.Drawing.Imaging.ImageFormat]::Png)
    }
    finally {
        if ($pen) { $pen.Dispose() }
        $graphics.Dispose()
        $bitmap.Dispose()
    }
}

$kitRoot = Split-Path -Parent $PSScriptRoot
$repoRoot = Split-Path -Parent $kitRoot
$runtimeRoot = Join-Path $repoRoot 'Runtime'
$manifestTemplate = Join-Path $kitRoot 'package\AppxManifest.xml.template'
$defaultsPath = Join-Path $runtimeRoot 'runtime-defaults.json'
$launcherPath = Join-Path $runtimeRoot 'oria_runtime_launcher.py'
$requirementsPath = Join-Path $runtimeRoot 'requirements.txt'
$buildRequirementsPath = Join-Path $runtimeRoot 'requirements-build.txt'
$openCodeLicensePath = Join-Path $runtimeRoot 'licenses\OPENCODE-LICENSE.txt'

if (-not (Test-Path -LiteralPath $manifestTemplate -PathType Leaf)) { throw "Modèle de manifeste introuvable : $manifestTemplate" }
if (-not (Test-Path -LiteralPath $defaultsPath -PathType Leaf)) { throw "Paramètres Runtime introuvables : $defaultsPath" }
if (-not (Test-Path -LiteralPath $launcherPath -PathType Leaf)) { throw "Point d'entrée du Runtime introuvable : $launcherPath" }
if (-not (Test-Path -LiteralPath $openCodeLicensePath -PathType Leaf)) { throw "Licence OpenCode introuvable : $openCodeLicensePath" }
if (-not (Test-Path -LiteralPath $OpenCodePath -PathType Leaf)) { throw "opencode.exe introuvable : $OpenCodePath" }

if (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
    $pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue
    if (-not $pythonCommand) { throw "Python 3.10+ est requis pour construire le Runtime." }
    $PythonPath = $pythonCommand.Source
}

$pythonVersion = & $PythonPath -c "import sys; print('%d.%d' % sys.version_info[:2])"
if ($LASTEXITCODE -ne 0) { throw "Impossible d'exécuter Python : $PythonPath" }
$parsedPython = [version]("$pythonVersion.0")
if ($parsedPython -lt [version]'3.10.0' -or $parsedPython -ge [version]'3.15.0') {
    throw "Version Python non prise en charge par le build : $pythonVersion. Utilise Python 3.10 à 3.14."
}

$engineVersionText = (& $OpenCodePath --version 2>&1 | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $engineVersionText -notmatch [regex]::Escape($OpenCodeVersion)) {
    throw "La version OpenCode attendue ($OpenCodeVersion) ne correspond pas au moteur fourni : $engineVersionText"
}

$programFilesX86 = [System.Environment]::GetEnvironmentVariable('ProgramFiles(x86)')
$sdkRoot = Join-Path $programFilesX86 'Windows Kits\10\bin'
$makeAppxCandidates = @()
if (Test-Path -LiteralPath $sdkRoot) {
    $makeAppxCandidates = @(
        Get-ChildItem -LiteralPath $sdkRoot -Recurse -Filter MakeAppx.exe -File -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -match '\\x64\\MakeAppx\.exe$' } |
        Sort-Object -Property FullName -Descending
    )
}
if ($makeAppxCandidates.Count -eq 0) {
    throw "MakeAppx.exe est introuvable. Installe les outils MSIX du Windows 10/11 SDK."
}
$makeAppx = $makeAppxCandidates[0].FullName

$buildId = [guid]::NewGuid().ToString('N')
$workRoot = Join-Path $env:TEMP ("oria-msix-build-" + $buildId)
$venvRoot = Join-Path $workRoot 'venv'
$distRoot = Join-Path $workRoot 'dist'
$pyinstallerWork = Join-Path $workRoot 'pyinstaller-work'
$specRoot = Join-Path $workRoot 'spec'
$packageRoot = Join-Path $workRoot 'package'
$outRoot = Join-Path $kitRoot 'out'
$msixPath = Join-Path $outRoot ("OriaRuntime-" + $Version + "-x64.msix")

try {
    New-Item -ItemType Directory -Path $workRoot, $outRoot, $packageRoot -Force | Out-Null

    Write-Step "Création de l'environnement de build isolé..."
    & $PythonPath -m venv $venvRoot
    if ($LASTEXITCODE -ne 0) { throw "La création de l'environnement Python isolé a échoué." }
    $buildPython = Join-Path $venvRoot 'Scripts\python.exe'

    Write-Step "Installation des dépendances Runtime et PyInstaller..."
    & $buildPython -m pip install --disable-pip-version-check -r $requirementsPath -r $buildRequirementsPath
    if ($LASTEXITCODE -ne 0) { throw "L'installation des dépendances de build a échoué." }

    Write-Step "Compilation du Runtime Windows x64..."
    $pyinstallerArgs = @(
        '-m', 'PyInstaller',
        '--noconfirm',
        '--clean',
        '--onedir',
        '--noconsole',
        '--name', 'OriaRuntime',
        '--paths', $runtimeRoot,
        '--distpath', $distRoot,
        '--workpath', $pyinstallerWork,
        '--specpath', $specRoot,
        '--collect-all', 'certifi',
        '--collect-all', 'cryptography',
        '--collect-all', 'websockets',
        '--collect-all', 'psutil',
        '--hidden-import', 'websockets.asyncio.client',
        '--hidden-import', 'websockets.asyncio.connection',
        '--hidden-import', 'psutil._psutil_windows',
        '--hidden-import', 'tkinter',
        '--hidden-import', 'tkinter.messagebox',
        '--hidden-import', 'tkinter.simpledialog',
        '--add-data', ($defaultsPath + ';.'),
        $launcherPath
    )
    & $buildPython @pyinstallerArgs
    if ($LASTEXITCODE -ne 0) { throw "La compilation PyInstaller du Runtime a échoué." }

    $builtRoot = Join-Path $distRoot 'OriaRuntime'
    $builtExe = Join-Path $builtRoot 'OriaRuntime.exe'
    $builtInternal = Join-Path $builtRoot '_internal'
    if (-not (Test-Path -LiteralPath $builtExe -PathType Leaf) -or
        -not (Test-Path -LiteralPath $builtInternal -PathType Container)) {
        throw "La sortie PyInstaller est incomplète."
    }

    Write-Step "Assemblage de l'arborescence MSIX..."
    Copy-Item -LiteralPath $builtExe -Destination (Join-Path $packageRoot 'OriaRuntime.exe')
    Copy-Item -LiteralPath $builtInternal -Destination (Join-Path $packageRoot '_internal') -Recurse
    $engineDir = Join-Path $packageRoot 'tools\engine'
    New-Item -ItemType Directory -Path $engineDir -Force | Out-Null
    Copy-Item -LiteralPath $OpenCodePath -Destination (Join-Path $engineDir 'opencode.exe')
    Copy-Item -LiteralPath $defaultsPath -Destination (Join-Path $packageRoot 'runtime-defaults.json')

    Write-Step "Test autonome du binaire compilé avant empaquetage..."
    & (Join-Path $packageRoot 'OriaRuntime.exe') --self-test
    if ($LASTEXITCODE -ne 0) {
        throw "Le binaire Runtime compilé n'a pas passé son test autonome."
    }

    $assetsDir = Join-Path $packageRoot 'Assets'
    New-Item -ItemType Directory -Path $assetsDir -Force | Out-Null
    New-OriaLogo -Path (Join-Path $assetsDir 'StoreLogo.png') -Size 50
    New-OriaLogo -Path (Join-Path $assetsDir 'Square150x150Logo.png') -Size 150
    New-OriaLogo -Path (Join-Path $assetsDir 'Square44x44Logo.png') -Size 44

    $licensesDir = Join-Path $packageRoot 'Licenses'
    New-Item -ItemType Directory -Path $licensesDir -Force | Out-Null
    Copy-Item -LiteralPath $openCodeLicensePath -Destination (Join-Path $licensesDir 'OpenCode-MIT-LICENSE.txt')

    $sitePackages = (& $buildPython -c "import sysconfig; print(sysconfig.get_paths()['purelib'])" | Out-String).Trim()
    $pythonLicensesDir = Join-Path $licensesDir 'Python'
    New-Item -ItemType Directory -Path $pythonLicensesDir -Force | Out-Null
    Get-ChildItem -LiteralPath $sitePackages -Directory -Filter '*.dist-info' | ForEach-Object {
        $licenseSource = Join-Path $_.FullName 'licenses'
        if (Test-Path -LiteralPath $licenseSource -PathType Container) {
            $licenseTarget = Join-Path $pythonLicensesDir $_.Name
            Copy-Item -LiteralPath $licenseSource -Destination $licenseTarget -Recurse
        }
    }

    $notices = @"
ORIA RUNTIME — THIRD-PARTY NOTICES

Oria Runtime is an Oria product. It is not affiliated with or endorsed by the OpenCode project.

OpenCode
- Version: $OpenCodeVersion
- Project: https://github.com/anomalyco/opencode
- License: MIT
- Full license text: Licenses\OpenCode-MIT-LICENSE.txt

Python dependencies
- Their license files, when included in the distributions, are copied under Licenses\Python.
- Runtime dependency versions are pinned in Runtime\requirements.txt.
- PyInstaller is used as the build tool; its license and bundled notices are included when present in the build environment.
"@
    Set-Content -LiteralPath (Join-Path $packageRoot 'THIRD-PARTY-NOTICES.txt') -Value $notices -Encoding UTF8

    $manifestText = [System.IO.File]::ReadAllText($manifestTemplate, [System.Text.Encoding]::UTF8)
    $manifestText = $manifestText.Replace('__PACKAGE_IDENTITY_NAME__', [System.Security.SecurityElement]::Escape($PackageIdentityName))
    $manifestText = $manifestText.Replace('__PACKAGE_PUBLISHER__', [System.Security.SecurityElement]::Escape($PackagePublisher))
    $manifestText = $manifestText.Replace('__PACKAGE_VERSION__', $Version)
    $manifestText = $manifestText.Replace('__PUBLISHER_DISPLAY_NAME__', [System.Security.SecurityElement]::Escape($PublisherDisplayName))
    if ($manifestText -match '__[A-Z0-9_]+__') {
        throw "Le manifeste contient encore des variables d'identité non remplacées."
    }
    [xml]$manifestValidation = $manifestText
    [System.IO.File]::WriteAllText(
        (Join-Path $packageRoot 'AppxManifest.xml'),
        $manifestText,
        (New-Object System.Text.UTF8Encoding($false))
    )

    if (Test-Path -LiteralPath $msixPath) { Remove-Item -LiteralPath $msixPath -Force }
    Write-Step "Création du package MSIX non signé pour soumission Microsoft Store..."
    & $makeAppx pack /d $packageRoot /p $msixPath /o
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $msixPath -PathType Leaf)) {
        throw "MakeAppx n'a pas pu créer le package MSIX."
    }

    $hash = (Get-FileHash -LiteralPath $msixPath -Algorithm SHA256).Hash.ToLowerInvariant()
    $size = (Get-Item -LiteralPath $msixPath).Length
    Write-Host ""
    Write-Host "Package MSIX créé : $msixPath" -ForegroundColor Green
    Write-Host "Version : $Version | Architecture : x64 | Taille : $size octets"
    Write-Host "SHA-256 : $hash"
    Write-Host "Signature : absente volontairement — le Microsoft Store signera le package après certification." -ForegroundColor Yellow
    Write-Host "Ce MSIX non signé est destiné à Partner Center ; ne tente pas de le distribuer directement."
}
finally {
    if (Test-Path -LiteralPath $workRoot) {
        Remove-Item -LiteralPath $workRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
