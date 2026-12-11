[CmdletBinding()]
param(
    [switch]$ForceEnrollment
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$RuntimeVersion = '0.2.2'
$PayloadSha256 = '06440f581170c564969c3560b3564bea333163f2cc8103d1a82dc8b81020745e'
$PayloadPartUrls = @('https://usxwlaoudcspxbcolnpn.supabase.co/storage/v1/object/public/oria-runtime/v0.2.2/OriaRuntime-win-x64-0.2.2-part001', 'https://usxwlaoudcspxbcolnpn.supabase.co/storage/v1/object/public/oria-runtime/v0.2.2/OriaRuntime-win-x64-0.2.2-part002', 'https://usxwlaoudcspxbcolnpn.supabase.co/storage/v1/object/public/oria-runtime/v0.2.2/OriaRuntime-win-x64-0.2.2-part003', 'https://usxwlaoudcspxbcolnpn.supabase.co/storage/v1/object/public/oria-runtime/v0.2.2/OriaRuntime-win-x64-0.2.2-part004')
$PayloadPartSha256 = @('50ad622a3dcc2ea75da9e34f608605e5123fdf65566837922cbc0691d3077f2a', 'ce52ac0bd68e68aada7f4f702a2a2bd3ff71ea5b88cbfe8de90b0fdf6d033fad', '2d2c1fe4d2261c5c9684ce2ba02d9e15486494b7da056ca334b7bfcc040648e2', 'ce16fa11d5894a63b3763d7d6e1081a1be3fd074b66a1e57d6b0d1b1fcce1715')
$PayloadSizeBytes = [long]156330350
$OpenCodeVersion = '2.5.1'

function Write-Step([string]$Message) {
    Write-Host "[Oria] $Message" -ForegroundColor Cyan
}

function Stop-ProcessTree([int]$ProcessId, $ProcessTable) {
    $children = @($ProcessTable | Where-Object { [int]$_.ParentProcessId -eq $ProcessId })
    foreach ($child in $children) {
        Stop-ProcessTree -ProcessId ([int]$child.ProcessId) -ProcessTable $ProcessTable
    }
    try {
        Stop-Process -Id $ProcessId -Force -ErrorAction Stop
    }
    catch {
        # A process that has already exited is harmless during an update.
    }
}

function Stop-OriaRuntimeProcesses([string]$AppRoot, [string]$DataRoot) {
    $appPrefix = ([System.IO.Path]::GetFullPath($AppRoot)).TrimEnd('\') + '\'
    $legacyLauncher = [System.IO.Path]::GetFullPath((Join-Path $DataRoot 'Start-OriaRuntime.py'))
    $legacyVenv = [System.IO.Path]::GetFullPath((Join-Path $DataRoot 'venv')).TrimEnd('\') + '\'
    $all = @(Get-CimInstance -ClassName Win32_Process -ErrorAction Stop)
    $roots = @()

    foreach ($process in $all) {
        $path = [string]$process.ExecutablePath
        $commandLine = [string]$process.CommandLine
        $isCurrentRuntime = $path -and $path.StartsWith($appPrefix, [System.StringComparison]::OrdinalIgnoreCase)
        $isLegacyRuntime = $path -and $path.StartsWith($legacyVenv, [System.StringComparison]::OrdinalIgnoreCase) -and (
            $commandLine.IndexOf($legacyLauncher, [System.StringComparison]::OrdinalIgnoreCase) -ge 0 -or
            $commandLine -match '(?i)\s-m\s+oria_runtime(?:\s|$)'
        )
        if ($isCurrentRuntime -or $isLegacyRuntime) { $roots += [int]$process.ProcessId }
    }

    foreach ($rootId in $roots) {
        Stop-ProcessTree -ProcessId $rootId -ProcessTable $all
    }

    if ($roots.Count -gt 0) { Start-Sleep -Milliseconds 700 }
}

function New-OriaShortcut([string]$ShortcutPath, [string]$TargetPath, [string]$WorkingDirectory) {
    $parent = Split-Path -Parent $ShortcutPath
    New-Item -ItemType Directory -Path $parent -Force | Out-Null
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($ShortcutPath)
    $shortcut.TargetPath = $TargetPath
    $shortcut.WorkingDirectory = $WorkingDirectory
    $shortcut.Description = 'Oria Code - Runtime local'
    $shortcut.Save()
}

function Read-OriaEnrollmentToken {
    Write-Host ''
    Write-Host 'Dans Oria Code > Mes ordinateurs, clique maintenant sur Generer le code temporaire, puis Copier le code temporaire.' -ForegroundColor Yellow
    Write-Host 'Ne genere pas ce code avant cette etape : il est a usage unique et expire rapidement.' -ForegroundColor Yellow
    $secure = Read-Host -Prompt 'Colle le code temporaire (saisie masquee)' -AsSecureString
    if ($null -eq $secure -or $secure.Length -lt 32 -or $secure.Length -gt 128) {
        throw 'Le code temporaire est vide ou invalide.'
    }
    $pointer = [IntPtr]::Zero
    try {
        $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
        $token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
    }
    finally {
        if ($pointer -ne [IntPtr]::Zero) {
            [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
        }
        $secure.Dispose()
    }
    if ($token -notmatch '^[A-Za-z0-9_-]{32,128}$') {
        throw 'Le code temporaire a un format invalide. Genere un nouveau code dans Oria Code.'
    }
    return $token
}

if (-not [Environment]::Is64BitOperatingSystem -or -not [Environment]::Is64BitProcess) {
    throw 'Cette version d Oria Runtime exige Windows 64 bits.'
}
$nativeArchitecture = $env:PROCESSOR_ARCHITEW6432
if ([string]::IsNullOrWhiteSpace($nativeArchitecture)) { $nativeArchitecture = $env:PROCESSOR_ARCHITECTURE }
if ($nativeArchitecture -ne 'AMD64') {
    throw 'Cette version d Oria Runtime cible Windows x64 Intel/AMD. Windows ARM64 n est pas encore pris en charge.'
}
if ($PSVersionTable.PSVersion.Major -lt 5) {
    throw 'Windows PowerShell 5.1 ou PowerShell 7 est necessaire.'
}
if ([string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
    throw 'Le dossier LOCALAPPDATA de cet utilisateur est introuvable.'
}
if ($PayloadPartUrls.Count -lt 2 -or $PayloadPartUrls.Count -ne $PayloadPartSha256.Count) {
    throw 'La liste des parties du package est invalide.'
}
foreach ($partUrl in $PayloadPartUrls) {
    try { $partUri = [Uri]$partUrl }
    catch { throw 'Une adresse de partie du package Oria est invalide.' }
    if ($partUri.Scheme -ne 'https' -or -not $partUri.Host -or $partUri.UserInfo -or $partUri.Query -or $partUri.Fragment) {
        throw 'Toutes les parties du package doivent utiliser une URL HTTPS publique stable.'
    }
}

[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$dataRoot = Join-Path $env:LOCALAPPDATA 'Oria\Runtime'
$appRoot = Join-Path $dataRoot 'app'
$stageRoot = Join-Path $dataRoot ('.install-staging-' + [guid]::NewGuid().ToString('N'))
$tempRoot = Join-Path $env:TEMP ('oria-runtime-install-' + [guid]::NewGuid().ToString('N'))
$rollbackRoot = Join-Path $dataRoot ('app.rollback-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
$archivePath = Join-Path $tempRoot 'OriaRuntime-win-x64.zip'
$tokenPath = Join-Path (Join-Path $dataRoot 'secrets') ('enrollment-' + [guid]::NewGuid().ToString('N') + '.txt')
$token = $null
$hadPreviousInstall = Test-Path -LiteralPath $appRoot -PathType Container
$backupMade = $false
$installed = $false
$runtimeStarted = $false

try {
    New-Item -ItemType Directory -Path $dataRoot, $stageRoot, $tempRoot -Force | Out-Null
    New-Item -ItemType File -Path $archivePath -Force | Out-Null

    # Download and verify each part before assembling the full ZIP locally.
    $archiveStream = [System.IO.File]::Open($archivePath, [System.IO.FileMode]::Append, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
    try {
        for ($partIndex = 0; $partIndex -lt $PayloadPartUrls.Count; $partIndex++) {
            $displayIndex = $partIndex + 1
            $partPath = Join-Path $tempRoot ('OriaRuntime.part{0:D3}' -f $displayIndex)
            Write-Step ("Telechargement de la partie {0}/{1}..." -f $displayIndex, $PayloadPartUrls.Count)
            Invoke-WebRequest -Uri $PayloadPartUrls[$partIndex] -OutFile $partPath -UseBasicParsing -ErrorAction Stop

            $partHash = (Get-FileHash -LiteralPath $partPath -Algorithm SHA256).Hash.ToLowerInvariant()
            if (-not [string]::IsNullOrWhiteSpace([string]$PayloadPartSha256[$partIndex]) -and $partHash -ne $PayloadPartSha256[$partIndex]) {
                throw ("La verification SHA-256 de la partie {0} a echoue." -f $displayIndex)
            }

            $partStream = [System.IO.File]::OpenRead($partPath)
            try {
                $partStream.CopyTo($archiveStream)
            }
            finally {
                $partStream.Dispose()
            }
            Remove-Item -LiteralPath $partPath -Force
        }
    }
    finally {
        $archiveStream.Dispose()
    }

    $actualLength = [long](Get-Item -LiteralPath $archivePath).Length
    if ($actualLength -ne $PayloadSizeBytes) {
        throw "La taille du ZIP reconstruit est incorrecte : $actualLength octets."
    }

    $actualHash = (Get-FileHash -LiteralPath $archivePath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actualHash -ne $PayloadSha256) {
        Remove-Item -LiteralPath $archivePath -Force -ErrorAction SilentlyContinue
        throw 'La verification SHA-256 du package complet a echoue. Le fichier a ete supprime.'
    }

    Write-Step "Package Oria $RuntimeVersion reconstitue et verifie. Extraction..."
    Expand-Archive -LiteralPath $archivePath -DestinationPath $stageRoot -Force
    $stagedExe = Join-Path $stageRoot 'OriaRuntime.exe'
    $stagedEngine = Join-Path $stageRoot 'tools\engine\opencode.exe'
    if (-not (Test-Path -LiteralPath $stagedExe -PathType Leaf) -or
        -not (Test-Path -LiteralPath $stagedEngine -PathType Leaf) -or
        -not (Test-Path -LiteralPath (Join-Path $stageRoot 'runtime-defaults.json') -PathType Leaf)) {
        throw 'Le package telecharge est incomplet.'
    }
    $engineVersionText = (& $stagedEngine --version 2>&1 | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or $engineVersionText -notmatch [regex]::Escape($OpenCodeVersion)) {
        throw 'La version du moteur OpenCode ne correspond pas au package attendu.'
    }
    & $stagedExe --self-test
    if ($LASTEXITCODE -ne 0) { throw 'Le test autonome du Runtime a echoue avant installation.' }

    Write-Step 'Arret des anciennes instances Oria Runtime...'
    Stop-OriaRuntimeProcesses -AppRoot $appRoot -DataRoot $dataRoot

    if ($hadPreviousInstall) {
        if (Test-Path -LiteralPath $rollbackRoot) { Remove-Item -LiteralPath $rollbackRoot -Recurse -Force }
        Move-Item -LiteralPath $appRoot -Destination $rollbackRoot
        $backupMade = $true
    }
    Move-Item -LiteralPath $stageRoot -Destination $appRoot
    $installed = $true

    $installedExe = Join-Path $appRoot 'OriaRuntime.exe'
    & $installedExe --self-test
    if ($LASTEXITCODE -ne 0) { throw 'Le test autonome apres installation a echoue.' }

    Write-Step 'Association securisee de ce PC avec Oria...'
    # Reprendre une association deja terminee lors d une installation interrompue.
    # Cela evite de consommer un second code avec une cle deja enregistree.
    $runtimeConfigPath = Join-Path $dataRoot 'runtime.json'
    $deviceKeyPath = Join-Path $dataRoot 'secrets\device-key.dpapi'
    $existingDeviceId = $null
    if (Test-Path -LiteralPath $runtimeConfigPath -PathType Leaf) {
        try {
            $existingConfig = Get-Content -LiteralPath $runtimeConfigPath -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
        } catch {
            throw ('La configuration Runtime existante est illisible. Les donnees ont ete conservees : ' + $_.Exception.Message)
        }
        $deviceIdProperty = $existingConfig.PSObject.Properties['device_id']
        $candidateDeviceId = if ($deviceIdProperty) { [string]$deviceIdProperty.Value } else { '' }
        if (-not [string]::IsNullOrWhiteSpace($candidateDeviceId)) {
            $parsedDeviceId = [guid]::Empty
            if (-not [guid]::TryParse($candidateDeviceId, [ref]$parsedDeviceId)) {
                throw 'L identifiant de l appareil dans runtime.json est invalide. Les donnees ont ete conservees.'
            }
            if (-not $ForceEnrollment -and -not (Test-Path -LiteralPath $deviceKeyPath -PathType Leaf)) {
                throw 'Une association Oria precedente existe mais sa cle locale est absente. Utilise la re-association depuis Mes PC apres verification des appareils.'
            }
            $existingDeviceId = $parsedDeviceId.ToString()
        }
    }

    if ($existingDeviceId -and -not $ForceEnrollment) {
        Write-Step ("Reprise de l association existante du PC ($existingDeviceId), sans nouveau code temporaire...")
        $runtimeProcess = Start-Process -FilePath $installedExe -WindowStyle Hidden -PassThru
    } else {
        if ($ForceEnrollment) {
            # An old fingerprint remains unique to its (possibly revoked) device row.
            # Rotate only the device signing key so enrollment creates a fresh identity.
            # Project workspaces, checkpoints, Runtime state and the server pin are untouched.
            if (Test-Path -LiteralPath $deviceKeyPath -PathType Leaf) {
                Write-Step "Rotation de l ancienne cle d appareil pour creer une nouvelle association securisee..."
                Remove-Item -LiteralPath $deviceKeyPath -Force -ErrorAction Stop
                if (Test-Path -LiteralPath $deviceKeyPath -PathType Leaf) {
                    throw "Impossible de renouveler la cle locale de cet appareil."
                }
            }
            if ($existingDeviceId) {
                Write-Step "Nouvelle association demandee. L ancienne identite est conservee comme revoquee ; les projets locaux sont conserves."
            } else {
                Write-Step "Nouvelle association securisee demandee."
            }
        }
        # Le code temporaire n est demande qu apres verification complete du package.
        $token = Read-OriaEnrollmentToken
        $secretFolder = Join-Path $dataRoot 'secrets'
        New-Item -ItemType Directory -Path $secretFolder -Force | Out-Null
        $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::WriteAllText($tokenPath, $token, $utf8NoBom)
        $token = $null
        $arguments = '--enrollment-token-file "' + $tokenPath + '"'
        $runtimeProcess = Start-Process -FilePath $installedExe -ArgumentList $arguments -WindowStyle Hidden -PassThru
    }
    for ($attempt = 0; $attempt -lt 10; $attempt++) {
        Start-Sleep -Milliseconds 500
        $runtimeProcess.Refresh()
        if ($runtimeProcess.HasExited) {
            $logPath = Join-Path $dataRoot 'logs\runtime.log'
            $tail = if (Test-Path -LiteralPath $logPath) { (Get-Content -LiteralPath $logPath -Tail 8 | Out-String).Trim() } else { '' }
            throw "Le Runtime s est arrete pendant l association. Consulte $logPath. $tail"
        }
    }
    # Le Runtime a passe son controle de sante : les raccourcis sont optionnels.
    $runtimeStarted = $true
    Write-Step 'Configuration du demarrage automatique de l utilisateur...'
    $startupFolder = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup'
    $startMenuFolder = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Oria'
    $autoStartConfigured = $false
    try {
        New-OriaShortcut -ShortcutPath (Join-Path $startupFolder 'Oria Runtime.lnk') -TargetPath $installedExe -WorkingDirectory $appRoot
        $autoStartConfigured = $true
    } catch {
        Write-Warning ('Raccourci de demarrage non cree : ' + $_.Exception.Message)
    }
    try {
        New-OriaShortcut -ShortcutPath (Join-Path $startMenuFolder 'Oria Runtime.lnk') -TargetPath $installedExe -WorkingDirectory $appRoot
    } catch {
        Write-Warning ('Raccourci du menu Demarrer non cree : ' + $_.Exception.Message)
    }
    if (-not $autoStartConfigured) {
        try {
            $runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
            New-Item -Path $runKey -Force | Out-Null
            $runCommand = '"' + $installedExe + '"'
            New-ItemProperty -Path $runKey -Name 'OriaRuntime' -Value $runCommand -PropertyType String -Force | Out-Null
            $autoStartConfigured = $true
            Write-Step 'Demarrage automatique configure via le registre utilisateur.'
        } catch {
            Write-Warning ('Demarrage automatique non configure : ' + $_.Exception.Message)
        }
    }
    if (-not $autoStartConfigured) {
        Write-Warning ('Le Runtime est installe et associe, mais le demarrage automatique reste indisponible. Lancez : ' + $installedExe)
    }

    Get-ChildItem -LiteralPath $dataRoot -Directory -Filter 'app.rollback-*' -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTimeUtc -Descending | Select-Object -Skip 1 |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction SilentlyContinue }

    Write-Host ''
    Write-Host 'Installation et association Oria Runtime terminees.' -ForegroundColor Green
    Write-Host 'OpenCode est integre et demarre discretement en arriere-plan.' -ForegroundColor Green
    Write-Host 'Ce PC apparaitra dans Oria Code apres le prochain rafraichissement.' -ForegroundColor Green
    Write-Host "Runtime : $installedExe" -ForegroundColor Gray
    Write-Host 'Aucun droit administrateur, Python, Node.js, npm, pip ou WinGet n a ete necessaire sur le PC client.' -ForegroundColor Green
}
catch {
    if (-not $runtimeStarted -and $installed) {
        try { Stop-OriaRuntimeProcesses -AppRoot $appRoot -DataRoot $dataRoot } catch { }
        if (Test-Path -LiteralPath $appRoot) { Remove-Item -LiteralPath $appRoot -Recurse -Force -ErrorAction SilentlyContinue }
        if ($backupMade -and (Test-Path -LiteralPath $rollbackRoot)) {
            Move-Item -LiteralPath $rollbackRoot -Destination $appRoot -Force
        }
    }
    throw
}
finally {
    if ($tokenPath -and (Test-Path -LiteralPath $tokenPath)) {
        Remove-Item -LiteralPath $tokenPath -Force -ErrorAction SilentlyContinue
    }
    if ($stageRoot -and (Test-Path -LiteralPath $stageRoot)) {
        Remove-Item -LiteralPath $stageRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
    if ($tempRoot -and (Test-Path -LiteralPath $tempRoot)) {
        Remove-Item -LiteralPath $tempRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
    if ($token) { $token = $null }
}
