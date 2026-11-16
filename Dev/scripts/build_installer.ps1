[CmdletBinding()]
param(
    [Parameter(Mandatory = $false)]
    [string]$Version = "",

    [Parameter(Mandatory = $false)]
    [string]$CertThumbprint = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$devRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$projectRoot = (Resolve-Path (Join-Path $devRoot "..")).Path
$archiveDir = Join-Path $projectRoot "Archive"
$buildsRoot = Join-Path $projectRoot "Builds"
$installersDir = Join-Path $projectRoot "Installers"

if (-not $Version) {
    $pyproject = Get-Content -LiteralPath (Join-Path $devRoot "pyproject.toml") -Raw
    $m = [regex]::Match($pyproject, '(?m)^version\s*=\s*"([^"]+)"')
    if (-not $m.Success) {
        throw "Unable to parse active version from Dev\pyproject.toml"
    }
    $Version = $m.Groups[1].Value.Trim()
}

$buildSource = Join-Path $buildsRoot "v$Version"
if (Test-Path -LiteralPath $buildSource) {
    Remove-Item -LiteralPath $buildSource -Recurse -Force
}
$appStageDir = Join-Path $buildSource "app"
$scriptsStageDir = Join-Path $buildSource "scripts"
$interactiveStageDir = Join-Path $scriptsStageDir "interactive"
New-Item -ItemType Directory -Force -Path $archiveDir, $installersDir, $buildSource, $appStageDir, (Join-Path $appStageDir "docs"), (Join-Path $appStageDir "redroom"), $scriptsStageDir, $interactiveStageDir | Out-Null

# 0. Deterministically stage clean Standard 12 §3 release layout from Dev\ into Builds\v$Version\
# Resolve active Code Signing certificate upfront for both Redroom.exe and Redroom-Setup.exe
$cert = $null
if ($CertThumbprint) {
    $cert = Get-Item "Cert:\CurrentUser\My\$CertThumbprint" -ErrorAction SilentlyContinue
}
if (-not $cert) {
    $cert = @(Get-ChildItem Cert:\CurrentUser\My -CodeSigningCert -ErrorAction SilentlyContinue |
        Where-Object { $_.NotAfter -gt (Get-Date) } |
        Sort-Object @{Expression = { if ($_.Subject -match "StreamItAll") { 0 } else { 1 } }; Ascending = $true}, @{Expression = "NotAfter"; Descending = $true} |
        Select-Object -First 1)
    if ($cert -is [array]) { $cert = if ($cert.Count -gt 0) { $cert[0] } else { $null } }
}
if (-not $cert) {
    throw "No active Code Signing certificate found in Cert:\CurrentUser\My."
}

$signtool = @(Get-ChildItem "C:\Program Files (x86)\Windows Kits\10\bin" -Recurse -Filter "signtool.exe" -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -match "\\x64\\signtool\.exe$" } |
    Sort-Object FullName -Descending |
    Select-Object -First 1)

. (Join-Path $PSScriptRoot "ReleaseHelpers.ps1")

# Compile & sign native Redroom.exe launcher in ephemeral %TEMP% staging so zero workspace paths enter the binary
$launcherTemp = Join-Path ([System.IO.Path]::GetTempPath()) "rr_lnch_$([guid]::NewGuid().ToString('N').Substring(0, 10))"
$launcherSrcDir = Join-Path $launcherTemp "src"
$launcherPubDir = Join-Path $launcherTemp "pub"
New-Item -ItemType Directory -Force -Path $launcherSrcDir, $launcherPubDir | Out-Null
try {
    Copy-Item -LiteralPath (Join-Path $devRoot "launcher\Redroom.Launcher.csproj") -Destination (Join-Path $launcherSrcDir "Redroom.Launcher.csproj") -Force
    Copy-Item -LiteralPath (Join-Path $devRoot "launcher\Program.cs") -Destination (Join-Path $launcherSrcDir "Program.cs") -Force
    $lnchIconDst = Join-Path $launcherSrcDir "redroom.ico"
    Copy-Item -LiteralPath (Join-Path $devRoot "redroom\assets\redroom.ico") -Destination $lnchIconDst -Force

    $lnchArgs = @(
        "publish",
        (Join-Path $launcherSrcDir "Redroom.Launcher.csproj"),
        "-c", "Release",
        "-r", "win-x64",
        "-o", $launcherPubDir,
        "/p:LauncherVersion=$Version",
        "/p:LauncherIconPath=$lnchIconDst",
        "/nologo"
    )
    & dotnet @lnchArgs
    if ($LASTEXITCODE -ne 0) {
        throw "dotnet publish for Redroom.Launcher failed with exit code $LASTEXITCODE"
    }
    $compiledLauncher = Join-Path $launcherPubDir "Redroom.exe"
    if (-not (Test-Path -LiteralPath $compiledLauncher)) {
        throw "Expected native launcher output missing: $compiledLauncher"
    }
    Invoke-SignBinary -BinaryPath $compiledLauncher -Cert $cert -Signtool $signtool
    # Root holds ONLY Redroom.exe (zero .bat files at root)
    Copy-Item -LiteralPath $compiledLauncher -Destination (Join-Path $buildSource "Redroom.exe") -Force
} finally {
    if (Test-Path -LiteralPath $launcherTemp) {
        Remove-Item -LiteralPath $launcherTemp -Recurse -Force -ErrorAction SilentlyContinue
    }
}

$licenseSrc = Join-Path $projectRoot "LICENSE"
if (Test-Path -LiteralPath $licenseSrc) {
    Copy-Item -LiteralPath $licenseSrc -Destination (Join-Path $appStageDir "LICENSE") -Force
}
$appReleaseFiles = @(
    "CHANGELOG.md",
    "README.md",
    "REDROOM_HELPER.md",
    "pyproject.toml",
    "requirements.txt",
    "mother.manifest.json",
    "suite.manifest.json",
    "foundation_core.py"
)
foreach ($rf in $appReleaseFiles) {
    $srcFile = Join-Path $devRoot $rf
    if (Test-Path -LiteralPath $srcFile) {
        Copy-Item -LiteralPath $srcFile -Destination (Join-Path $appStageDir $rf) -Force
    }
}
$devLibDir = Join-Path $devRoot "lib"
if (Test-Path -LiteralPath $devLibDir) {
    $stageLibDir = Join-Path $appStageDir "lib"
    New-Item -ItemType Directory -Force -Path $stageLibDir | Out-Null
    Copy-Item -Path (Join-Path $devLibDir "*.dll") -Destination $stageLibDir -Force
}
$rootAgentsMd = Join-Path $projectRoot "AGENTS.md"
if (Test-Path -LiteralPath $rootAgentsMd) {
    $sanitizedAgents = ConvertTo-SanitizedEndUserMarkdown ([System.IO.File]::ReadAllText($rootAgentsMd))
    Set-Content -LiteralPath (Join-Path $buildSource "AGENTS.md") -Encoding UTF8 -Value $sanitizedAgents
}

$manualDocs = @(
    "ARCHITECTURE.md",
    "USER_GUIDE.md",
    "OPERATIONS.md",
    "INTERFACES.md"
)
foreach ($md in $manualDocs) {
    $srcDoc = Join-Path $devRoot "docs\$md"
    if (Test-Path -LiteralPath $srcDoc) {
        $sanitizedManual = ConvertTo-SanitizedEndUserMarkdown ([System.IO.File]::ReadAllText($srcDoc))
        Set-Content -LiteralPath (Join-Path $appStageDir "docs\$md") -Encoding UTF8 -Value $sanitizedManual
    }
}

$nonPausingScripts = @(
    "start-daemon.bat",
    "stop-daemon.bat",
    "status-check.bat",
    "sync-subtitles.bat",
    "build_installer.ps1",
    "ReleaseHelpers.ps1"
)
foreach ($sf in $nonPausingScripts) {
    $srcScript = Join-Path $devRoot "scripts\$sf"
    if (Test-Path -LiteralPath $srcScript) {
        Copy-Item -LiteralPath $srcScript -Destination (Join-Path $scriptsStageDir $sf) -Force
    }
}

$interactiveScripts = @(
    "manage-server.bat",
    "inspect-status.bat"
)
foreach ($isf in $interactiveScripts) {
    $srcInteractive = Join-Path $devRoot "scripts\interactive\$isf"
    if (Test-Path -LiteralPath $srcInteractive) {
        Copy-Item -LiteralPath $srcInteractive -Destination (Join-Path $interactiveStageDir $isf) -Force
    }
}

$devRedroomPkg = Join-Path $devRoot "redroom"
foreach ($pkgFile in (Get-ChildItem -LiteralPath $devRedroomPkg -Recurse -File)) {
    if ($pkgFile.FullName -match '[\\/]__pycache__([\\/]|$)') { continue }
    if ($pkgFile.Extension -in @(".pyc", ".pyo")) { continue }
    $relPkg = $pkgFile.FullName.Substring($devRedroomPkg.Length).TrimStart('\', '/')
    $dstPkg = Join-Path (Join-Path $appStageDir "redroom") $relPkg
    $dstParent = Split-Path -Parent $dstPkg
    if (-not (Test-Path -LiteralPath $dstParent)) {
        New-Item -ItemType Directory -Force -Path $dstParent | Out-Null
    }
    Copy-Item -LiteralPath $pkgFile.FullName -Destination $dstPkg -Force
}

# 1. Pre-audit staged payload files for zero PII, secrets, or local developer/workspace paths
$sensitivePatterns = @(
    @{ Name = "Local User Profile Path"; Regex = '(?i)C:[\\/]+Users[\\/]+(?!Public|Default)[A-Za-z0-9._-]+' },
    @{ Name = "Local Workspace Path";    Regex = '(?i)D:[\\/]+Projects[\\/]+' },
    @{ Name = "Local Production Path";   Regex = '(?i)D:[\\/]+Programs[\\/]+' },
    @{ Name = "Google API Key";          Regex = 'AIza[0-9A-Za-z\-_]{35}' },
    @{ Name = "OpenAI/API Secret Key";   Regex = 'sk-[A-Za-z0-9]{20,}' }
)
foreach ($f in (Get-ChildItem -LiteralPath $buildSource -Recurse -File)) {
    if ($f.Extension -in @(".png", ".ico", ".jpg", ".jpeg", ".webp", ".exe", ".dll")) { continue }
    $txt = [System.IO.File]::ReadAllText($f.FullName)
    foreach ($p in $sensitivePatterns) {
        $hit = [regex]::Match($txt, $p.Regex)
        if ($hit.Success) {
            throw "PII/Path Sanitization Gate Failed in '$($f.FullName)' ($($p.Name)): '$($hit.Value)'"
        }
    }
}

# 2. Build deterministic payload.zip + metadata.json in ephemeral %TEMP% staging (outside workspace paths)
$tempStage = Join-Path ([System.IO.Path]::GetTempPath()) "rr_inst_$([guid]::NewGuid().ToString('N').Substring(0, 10))"
$projCopyDir = Join-Path $tempStage "src"
$publishDir = Join-Path $tempStage "pub"
New-Item -ItemType Directory -Force -Path $projCopyDir, $publishDir | Out-Null

try {
    $payloadZip = Join-Path $tempStage "payload.zip"
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem

    $files = @(Get-ChildItem -LiteralPath $buildSource -Recurse -File | Sort-Object FullName)
    if ($files.Count -lt 45 -or -not (Test-Path -LiteralPath (Join-Path $buildSource "Redroom.exe")) -or (Test-Path -LiteralPath (Join-Path $buildSource "Launch.bat")) -or -not (Test-Path -LiteralPath (Join-Path $buildSource "app\redroom\__init__.py")) -or -not (Test-Path -LiteralPath (Join-Path $buildSource "app\pyproject.toml"))) {
        throw "Payload Completeness Gate Failed: expected >= 45 release files including Redroom.exe (and zero Launch.bat) and app\redroom\__init__.py in '$buildSource', found $($files.Count) file(s)."
    }
    $fs = [System.IO.File]::Create($payloadZip)
    try {
        $za = New-Object System.IO.Compression.ZipArchive($fs, [System.IO.Compression.ZipArchiveMode]::Create, $false)
        try {
            $fixedTime = [DateTimeOffset]::new(2026, 1, 1, 0, 0, 0, [TimeSpan]::Zero)
            foreach ($file in $files) {
                $rel = $file.FullName.Substring($buildSource.Length).TrimStart('\', '/').Replace('\', '/')
                $entry = $za.CreateEntry($rel, [System.IO.Compression.CompressionLevel]::Optimal)
                $entry.LastWriteTime = $fixedTime
                $inStream = [System.IO.File]::OpenRead($file.FullName)
                $outStream = $entry.Open()
                try {
                    $inStream.CopyTo($outStream)
                } finally {
                    $outStream.Dispose()
                    $inStream.Dispose()
                }
            }
        } finally {
            $za.Dispose()
        }
    } finally {
        $fs.Dispose()
    }

    $payloadSha = (Get-FileHash -LiteralPath $payloadZip -Algorithm SHA256).Hash.ToLowerInvariant()
    $metaJsonPath = Join-Path $tempStage "metadata.json"
    $metaObj = [ordered]@{
        AppName       = "Redroom Media Engine"
        Version       = $Version
        PayloadSha256 = $payloadSha
        FileCount     = $files.Count
    }
    Set-Content -LiteralPath $metaJsonPath -Encoding UTF8 -Value ($metaObj | ConvertTo-Json)

    # Copy C# installer source + Foundation lib DLLs + GZip-staged Foundation.*.dll.gz + icon into %TEMP%\rr_inst_* so MSBuild never touches workspace path strings
    $tempLibDir = Join-Path $tempStage "lib"
    $foundationStageDir = Join-Path $tempStage "foundation_gz"
    New-Item -ItemType Directory -Force -Path $tempLibDir, $foundationStageDir | Out-Null
    if (Test-Path -LiteralPath (Join-Path $devRoot "lib")) {
        Copy-Item -Path (Join-Path $devRoot "lib\*.dll") -Destination $tempLibDir -Force
        foreach ($fDllName in @("Foundation.Core.dll", "Foundation.Installer.dll")) {
            $srcDll = Join-Path $tempLibDir $fDllName
            if (Test-Path -LiteralPath $srcDll) {
                $dstGz = Join-Path $foundationStageDir "$fDllName.gz"
                $inDllStream = [System.IO.File]::OpenRead($srcDll)
                $outGzFile = [System.IO.File]::Create($dstGz)
                try {
                    $gzStream = New-Object System.IO.Compression.GZipStream($outGzFile, [System.IO.Compression.CompressionLevel]::Optimal)
                    try {
                        $inDllStream.CopyTo($gzStream)
                    } finally {
                        $gzStream.Dispose()
                    }
                } finally {
                    $outGzFile.Dispose()
                    $inDllStream.Dispose()
                }
            }
        }
    }
    Copy-Item -LiteralPath (Join-Path $devRoot "installer\Redroom.Installer.csproj") -Destination (Join-Path $projCopyDir "Redroom.Installer.csproj") -Force
    Copy-Item -LiteralPath (Join-Path $devRoot "installer\Program.cs") -Destination (Join-Path $projCopyDir "Program.cs") -Force
    Copy-Item -LiteralPath (Join-Path $devRoot "installer\InstallerWizardForm.cs") -Destination (Join-Path $projCopyDir "InstallerWizardForm.cs") -Force
    $iconSrc = Join-Path $buildSource "app\redroom\assets\redroom.ico"
    $iconDst = Join-Path $projCopyDir "redroom.ico"
    if (Test-Path -LiteralPath $iconSrc) {
        Copy-Item -LiteralPath $iconSrc -Destination $iconDst -Force
    }

    # 3. Publish single-file self-contained win-x64 executable with zero PDBs and deterministic PathMap
    $dotnetArgs = @(
        "publish",
        (Join-Path $projCopyDir "Redroom.Installer.csproj"),
        "-c", "Release",
        "-r", "win-x64",
        "-o", $publishDir,
        "/p:InstallerVersion=$Version",
        "/p:InstallerPayloadZip=$payloadZip",
        "/p:InstallerMetadataJson=$metaJsonPath",
        "/p:InstallerIconPath=$iconDst",
        "/p:FoundationResourceStageDir=$foundationStageDir",
        "/nologo"
    )
    & dotnet @dotnetArgs
    if ($LASTEXITCODE -ne 0) {
        throw "dotnet publish failed with exit code $LASTEXITCODE"
    }

    $compiledExe = Join-Path $publishDir "Redroom.Installer.exe"
    if (-not (Test-Path -LiteralPath $compiledExe)) {
        throw "Expected single-file output missing: $compiledExe"
    }

    # 4. Validate zero loose sidecar folders/non-.exe files in Installers\ and retain only the latest signed installer .exe
    $outExeName = "Redroom-Setup-v$Version-win-x64.exe"
    $finalExePath = Join-Path $installersDir $outExeName
    foreach ($existing in @(Get-ChildItem -LiteralPath $installersDir -Force)) {
        if ($existing.PSIsContainer -or ($existing.Extension -ine ".exe")) {
            throw "Single-EXE Violation inside Installers\ (loose sidecar found): $($existing.FullName)"
        }
        if ($existing.Name -ine $outExeName) {
            Remove-Item -LiteralPath $existing.FullName -Force -ErrorAction SilentlyContinue
        }
    }

    Copy-Item -LiteralPath $compiledExe -Destination $finalExePath -Force

    # 5. Cryptographically sign with Authenticode SHA-256
    Invoke-SignBinary -BinaryPath $finalExePath -Cert $cert -Signtool $signtool

    # 6. Mirror latest installer to central Installers directory and remove superseded copies
    $workspaceRoot = (Resolve-Path (Join-Path $projectRoot "..\..")).Path
    $centralInstallersDir = Join-Path $workspaceRoot "Installers"
    if (Test-Path -LiteralPath $centralInstallersDir) {
        Get-ChildItem -LiteralPath $centralInstallersDir -Filter "Redroom-Setup-*.exe" -File -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -ine $outExeName } |
            Remove-Item -Force -ErrorAction SilentlyContinue
        Copy-Item -LiteralPath $finalExePath -Destination (Join-Path $centralInstallersDir $outExeName) -Force
    }

    $auditScript = Join-Path $env:USERPROFILE ".gemini\config\skills\dev\scripts\audit_installer.ps1"
    if (Test-Path -LiteralPath $auditScript) {
        & $auditScript -InstallerPath $finalExePath -StagingDir $buildSource -ExpectedVersion $Version
        if ($LASTEXITCODE -ne 0) {
            throw "audit_installer.ps1 failed for '$finalExePath' (exit code $LASTEXITCODE)"
        }
    }

    # 7. Package Standard 03 §6 6-file End-User Distribution Bundle in Releases\Latest\, Releases\Latest.7z, and Releases\v$Version.7z
    $relSummary = Publish-RedroomReleaseBundle `
        -ProjectRoot $projectRoot `
        -DevRoot $devRoot `
        -FinalExePath $finalExePath `
        -OutExeName $outExeName `
        -Version $Version `
        -PayloadSha $payloadSha `
        -FileCount $files.Count `
        -Cert $cert

    $sig = Get-AuthenticodeSignature -LiteralPath $finalExePath
    Write-Host "Built & signed: $finalExePath ($([Math]::Round((Get-Item $finalExePath).Length / 1MB, 2)) MB)"
    Write-Host "Release bundle: $($relSummary.LatestReleaseDir) + $($relSummary.Versioned7z)"
    Write-Host "Signer: $($cert.Subject) ($($cert.Thumbprint)) | Signature Status: $($sig.Status)"
} finally {
    if (Test-Path -LiteralPath $tempStage) {
        Remove-Item -LiteralPath $tempStage -Recurse -Force -ErrorAction SilentlyContinue
    }
}
