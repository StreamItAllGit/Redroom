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

function Invoke-SignBinary([string]$BinaryPath) {
    if ($signtool -and $signtool.Count -gt 0) {
        & $signtool[0].FullName sign /fd SHA256 /sha1 $cert.Thumbprint /q $BinaryPath
        if ($LASTEXITCODE -ne 0) {
            throw "signtool.exe failed with exit code $LASTEXITCODE on $BinaryPath"
        }
    } else {
        Set-AuthenticodeSignature -LiteralPath $BinaryPath -Certificate $cert -HashAlgorithm SHA256 | Out-Null
    }
}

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
    Invoke-SignBinary $compiledLauncher
    # Root holds ONLY Redroom.exe (zero .bat files at root)
    Copy-Item -LiteralPath $compiledLauncher -Destination (Join-Path $buildSource "Redroom.exe") -Force
} finally {
    if (Test-Path -LiteralPath $launcherTemp) {
        Remove-Item -LiteralPath $launcherTemp -Recurse -Force -ErrorAction SilentlyContinue
    }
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
function ConvertTo-SanitizedEndUserMarkdown([string]$RawText) {
    if (-not $RawText) { return "" }
    $clean = $RawText
    $clean = [regex]::Replace($clean, '(?i)file:///[A-Za-z]:/Projects/[^)\s"]+', '')
    $clean = [regex]::Replace($clean, '(?i)file:///[A-Za-z]:/Programs/[^)\s"]+', '')
    $clean = [regex]::Replace($clean, '(?i)[A-Za-z]:[\\/]+Projects[\\/]+(?:Personal[\\/]+)?Redroom[\\/]*', '<ProjectRoot>\')
    $clean = [regex]::Replace($clean, '(?i)[A-Za-z]:[\\/]+Projects[\\/]+', '<Workspace>\')
    $clean = [regex]::Replace($clean, '(?i)[A-Za-z]:[\\/]+Programs[\\/]+Redroom[\\/]*', '<InstallDir>\')
    $clean = [regex]::Replace($clean, '(?i)[A-Za-z]:[\\/]+Programs[\\/]+', '<ProgramsDir>\')
    $clean = [regex]::Replace($clean, '(?i)C:[\\/]+Users[\\/]+(?!Public|Default)[A-Za-z0-9._-]+', '%USERPROFILE%')
    return $clean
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
    "build_installer.ps1"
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

    # Copy C# installer source + Foundation lib DLLs + icon into %TEMP%\rr_inst_*\src so MSBuild never touches workspace path strings
    $tempLibDir = Join-Path $tempStage "lib"
    New-Item -ItemType Directory -Force -Path $tempLibDir | Out-Null
    if (Test-Path -LiteralPath (Join-Path $devRoot "lib")) {
        Copy-Item -Path (Join-Path $devRoot "lib\*.dll") -Destination $tempLibDir -Force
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

    # 4. Validate zero loose sidecar folders/non-.exe files in Installers\ while retaining historical versioned .exe installers side-by-side
    $outExeName = "Redroom-Setup-v$Version-win-x64.exe"
    $finalExePath = Join-Path $installersDir $outExeName
    foreach ($existing in @(Get-ChildItem -LiteralPath $installersDir -Force)) {
        if ($existing.PSIsContainer -or ($existing.Extension -ine ".exe")) {
            throw "Single-EXE Violation inside Installers\ (loose sidecar found): $($existing.FullName)"
        }
    }

    Copy-Item -LiteralPath $compiledExe -Destination $finalExePath -Force

    # 5. Cryptographically sign with Authenticode SHA-256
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
    if ($signtool -and $signtool.Count -gt 0) {
        & $signtool[0].FullName sign /fd SHA256 /sha1 $cert.Thumbprint /q $finalExePath
        if ($LASTEXITCODE -ne 0) {
            throw "signtool.exe failed with exit code $LASTEXITCODE"
        }
    } else {
        Set-AuthenticodeSignature -LiteralPath $finalExePath -Certificate $cert -HashAlgorithm SHA256 | Out-Null
    }

    # 6. Mirror latest installer to central Installers directory and remove superseded copies
    $workspaceRoot = (Resolve-Path (Join-Path $projectRoot "..\..")).Path
    $centralInstallersDir = Join-Path $workspaceRoot "Installers"
    if (Test-Path -LiteralPath $centralInstallersDir) {
        Get-ChildItem -LiteralPath $centralInstallersDir -Filter "Redroom-Setup-*.exe" -File -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -ine $outExeName } |
            Remove-Item -Force -ErrorAction SilentlyContinue
        Copy-Item -LiteralPath $finalExePath -Destination (Join-Path $centralInstallersDir $outExeName) -Force
    }

    # 7. Package Standard 03 §6 6-file End-User Distribution Bundle in Releases\Latest\, Releases\Latest.7z, and Releases\v$Version.7z
    function ConvertTo-SanitizedEndUserMarkdown([string]$RawText) {
        if (-not $RawText) { return "" }
        $clean = $RawText
        $clean = [regex]::Replace($clean, '(?i)file:///[A-Za-z]:/Projects/[^)\s"]+', '')
        $clean = [regex]::Replace($clean, '(?i)file:///[A-Za-z]:/Programs/[^)\s"]+', '')
        $clean = [regex]::Replace($clean, '(?i)[A-Za-z]:[\\/]+Projects[\\/]+(?:Personal[\\/]+)?Redroom[\\/]*', '<ProjectRoot>\')
        $clean = [regex]::Replace($clean, '(?i)[A-Za-z]:[\\/]+Projects[\\/]+', '<Workspace>\')
        $clean = [regex]::Replace($clean, '(?i)[A-Za-z]:[\\/]+Programs[\\/]+Redroom[\\/]*', '<InstallDir>\')
        $clean = [regex]::Replace($clean, '(?i)[A-Za-z]:[\\/]+Programs[\\/]+', '<ProgramsDir>\')
        $clean = [regex]::Replace($clean, '(?i)C:[\\/]+Users[\\/]+(?!Public|Default)[A-Za-z0-9._-]+', '%USERPROFILE%')
        return $clean
    }

    $releasesDir = Join-Path $projectRoot "Releases"
    $latestReleaseDir = Join-Path $releasesDir "Latest"
    if (Test-Path -LiteralPath $latestReleaseDir) {
        Remove-Item -LiteralPath $latestReleaseDir -Recurse -Force
    }
    New-Item -ItemType Directory -Force -Path $releasesDir, $latestReleaseDir | Out-Null

    Copy-Item -LiteralPath $finalExePath -Destination (Join-Path $latestReleaseDir $outExeName) -Force

    $userGuideSrc = Join-Path $devRoot "docs\USER_GUIDE.md"
    if (Test-Path -LiteralPath $userGuideSrc) {
        $sanitizedGuide = ConvertTo-SanitizedEndUserMarkdown ([System.IO.File]::ReadAllText($userGuideSrc))
        Set-Content -LiteralPath (Join-Path $latestReleaseDir "README.md") -Encoding UTF8 -Value $sanitizedGuide
    } else {
        $srcReadme = Join-Path $projectRoot "README.md"
        if (Test-Path -LiteralPath $srcReadme) {
            $sanitizedReadme = ConvertTo-SanitizedEndUserMarkdown ([System.IO.File]::ReadAllText($srcReadme))
            Set-Content -LiteralPath (Join-Path $latestReleaseDir "README.md") -Encoding UTF8 -Value $sanitizedReadme
        }
    }

    foreach ($docName in @("FEATURES.md", "CHANGELOG.md")) {
        $srcDoc = Join-Path $projectRoot $docName
        if (Test-Path -LiteralPath $srcDoc) {
            $sanitizedDoc = ConvertTo-SanitizedEndUserMarkdown ([System.IO.File]::ReadAllText($srcDoc))
            Set-Content -LiteralPath (Join-Path $latestReleaseDir $docName) -Encoding UTF8 -Value $sanitizedDoc
        }
    }

    $exeSha256 = (Get-FileHash -LiteralPath $finalExePath -Algorithm SHA256).Hash.ToLowerInvariant()
    $releaseDateIso = (Get-Date).ToString("yyyy-MM-dd")
    $releaseNotesContent = @"
# Redroom Media Engine v$Version — Release Notes ($releaseDateIso)

## Package Summary
- **Installer Binary:** ``$outExeName``
- **Installer SHA-256:** ``$exeSha256``
- **Embedded Payload SHA-256:** ``$payloadSha``
- **Embedded Release Files:** $($files.Count)
- **Code Signing Certificate:** $($cert.Subject) (``$($cert.Thumbprint)``)

## Quick Start & Upgrade Instructions
1. Run ``$outExeName`` to install or upgrade Redroom Media Engine in place (preserving ``data\config.json``, ``data\promoted_integrity.json``, and ``data\cache\``).
2. For headless/automated installation:
   ````powershell
   .\$outExeName --silent
   ````
3. Launch the Redroom Web Dashboard & Tray Service via ``Redroom.exe`` or the **Redroom Media Engine** Start Menu / Desktop shortcut (`http://127.0.0.1:5180`).
4. See ``CHANGELOG.md`` and ``FEATURES.md`` in this release bundle for full architectural and feature details.
"@
    Set-Content -LiteralPath (Join-Path $latestReleaseDir "RELEASE_NOTES.md") -Encoding UTF8 -Value $releaseNotesContent

    $bundleFilesForHash = @($outExeName, "README.md", "FEATURES.md", "RELEASE_NOTES.md", "CHANGELOG.md")
    $shaLines = New-Object System.Collections.Generic.List[string]
    foreach ($bf in $bundleFilesForHash) {
        $bfPath = Join-Path $latestReleaseDir $bf
        if (Test-Path -LiteralPath $bfPath) {
            $h = (Get-FileHash -LiteralPath $bfPath -Algorithm SHA256).Hash.ToLowerInvariant()
            $shaLines.Add("$h  $bf")
        }
    }
    Set-Content -LiteralPath (Join-Path $latestReleaseDir "SHA256SUMS.txt") -Encoding UTF8 -Value ($shaLines -join "`r`n")

    $sevenZipExe = "C:\Program Files\7-Zip\7z.exe"
    $latest7z = Join-Path $releasesDir "Latest.7z"
    $versioned7z = Join-Path $releasesDir "v$Version.7z"
    foreach ($arcPath in @($latest7z, $versioned7z)) {
        if (Test-Path -LiteralPath $arcPath) {
            Remove-Item -LiteralPath $arcPath -Force
        }
        if (Test-Path -LiteralPath $sevenZipExe) {
            & $sevenZipExe a -t7z -mx=9 -mmt=on $arcPath (Join-Path $latestReleaseDir "*") | Out-Null
            if ($LASTEXITCODE -ne 0) {
                throw "7z.exe archive creation failed for $arcPath (exit code $LASTEXITCODE)"
            }
        }
    }

    $sig = Get-AuthenticodeSignature -LiteralPath $finalExePath
    Write-Host "Built & signed: $finalExePath ($([Math]::Round((Get-Item $finalExePath).Length / 1MB, 2)) MB)"
    Write-Host "Release bundle: $latestReleaseDir + $versioned7z"
    Write-Host "Signer: $($cert.Subject) ($($cert.Thumbprint)) | Signature Status: $($sig.Status)"
} finally {
    if (Test-Path -LiteralPath $tempStage) {
        Remove-Item -LiteralPath $tempStage -Recurse -Force -ErrorAction SilentlyContinue
    }
}
