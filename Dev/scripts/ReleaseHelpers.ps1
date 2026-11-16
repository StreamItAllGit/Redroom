# @module ReleaseHelpers.ps1
# @purpose Modular code-signing, PII-free documentation sanitization, and 6-file Releases bundling helpers for Redroom.
# @inputs Signing cert/signtool handles, markdown strings, staging roots (@depends-on System.IO.Compression, 7z.exe)
# @outputs Authenticode-signed binaries and 6-file Releases\Latest + .7z bundles (@exports Invoke-SignBinary, ConvertTo-SanitizedEndUserMarkdown, Publish-RedroomReleaseBundle)

function Invoke-SignBinary {
    param(
        [Parameter(Mandatory = $true)][string]$BinaryPath,
        [Parameter(Mandatory = $true)]$Cert,
        [Parameter(Mandatory = $false)]$Signtool = @()
    )
    if ($Signtool -and $Signtool.Count -gt 0) {
        & $Signtool[0].FullName sign /fd SHA256 /sha1 $Cert.Thumbprint /q $BinaryPath
        if ($LASTEXITCODE -ne 0) {
            throw "signtool.exe failed with exit code $LASTEXITCODE on $BinaryPath"
        }
    } else {
        Set-AuthenticodeSignature -LiteralPath $BinaryPath -Certificate $Cert -HashAlgorithm SHA256 | Out-Null
    }
}

function ConvertTo-SanitizedEndUserMarkdown([string]$RawText) {
    if (-not $RawText) { return "" }
    $clean = $RawText
    $clean = [regex]::Replace($clean, '(?i)file:///[A-Za-z]:/Projects/[^)\s"]+', '')
    $clean = [regex]::Replace($clean, '(?i)file:///[A-Za-z]:/Programs/[^)\s"]+', '')
    $clean = [regex]::Replace($clean, '(?i)collection://[0-9a-fA-F-]+', '<notion-ref>')
    $clean = [regex]::Replace($clean, '\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b', '<notion-ref>')
    $clean = [regex]::Replace($clean, '(?i)[A-Za-z]:[\\/]+Projects[\\/]+(?:Personal[\\/]+)?Redroom[\\/]*', '<ProjectRoot>\')
    $clean = [regex]::Replace($clean, '(?i)[A-Za-z]:[\\/]+Projects[\\/]+', '<Workspace>\')
    $clean = [regex]::Replace($clean, '(?i)[A-Za-z]:[\\/]+Programs[\\/]+Redroom[\\/]*', '<InstallDir>\')
    $clean = [regex]::Replace($clean, '(?i)[A-Za-z]:[\\/]+Programs[\\/]+', '<ProgramsDir>\')
    $clean = [regex]::Replace($clean, '(?i)C:[\\/]+Users[\\/]+(?!Public|Default)[A-Za-z0-9._-]+', '%USERPROFILE%')
    return $clean
}

function Publish-RedroomReleaseBundle {
    param(
        [Parameter(Mandatory = $true)][string]$ProjectRoot,
        [Parameter(Mandatory = $true)][string]$DevRoot,
        [Parameter(Mandatory = $true)][string]$FinalExePath,
        [Parameter(Mandatory = $true)][string]$OutExeName,
        [Parameter(Mandatory = $true)][string]$Version,
        [Parameter(Mandatory = $true)][string]$PayloadSha,
        [Parameter(Mandatory = $true)][int]$FileCount,
        [Parameter(Mandatory = $true)]$Cert
    )
    $releasesDir = Join-Path $ProjectRoot "Releases"
    $latestReleaseDir = Join-Path $releasesDir "Latest"
    if (Test-Path -LiteralPath $latestReleaseDir) {
        Remove-Item -LiteralPath $latestReleaseDir -Recurse -Force
    }
    New-Item -ItemType Directory -Force -Path $releasesDir, $latestReleaseDir | Out-Null

    Copy-Item -LiteralPath $FinalExePath -Destination (Join-Path $latestReleaseDir $OutExeName) -Force

    $userGuideSrc = Join-Path $DevRoot "docs\USER_GUIDE.md"
    if (Test-Path -LiteralPath $userGuideSrc) {
        $sanitizedGuide = ConvertTo-SanitizedEndUserMarkdown ([System.IO.File]::ReadAllText($userGuideSrc))
        Set-Content -LiteralPath (Join-Path $latestReleaseDir "README.md") -Encoding UTF8 -Value $sanitizedGuide
    } else {
        $srcReadme = Join-Path $ProjectRoot "README.md"
        if (Test-Path -LiteralPath $srcReadme) {
            $sanitizedReadme = ConvertTo-SanitizedEndUserMarkdown ([System.IO.File]::ReadAllText($srcReadme))
            Set-Content -LiteralPath (Join-Path $latestReleaseDir "README.md") -Encoding UTF8 -Value $sanitizedReadme
        }
    }

    foreach ($docName in @("FEATURES.md", "CHANGELOG.md")) {
        $srcDoc = Join-Path $ProjectRoot $docName
        if (Test-Path -LiteralPath $srcDoc) {
            $sanitizedDoc = ConvertTo-SanitizedEndUserMarkdown ([System.IO.File]::ReadAllText($srcDoc))
            Set-Content -LiteralPath (Join-Path $latestReleaseDir $docName) -Encoding UTF8 -Value $sanitizedDoc
        }
    }

    $exeSha256 = (Get-FileHash -LiteralPath $FinalExePath -Algorithm SHA256).Hash.ToLowerInvariant()
    $releaseDateIso = (Get-Date).ToString("yyyy-MM-dd")
    $releaseNotesContent = @"
# Redroom Media Engine v$Version — Release Notes ($releaseDateIso)

## Package Summary
- **Installer Binary:** ``$OutExeName``
- **Installer SHA-256:** ``$exeSha256``
- **Embedded Payload SHA-256:** ``$PayloadSha``
- **Embedded Release Files:** $FileCount
- **Code Signing Certificate:** $($Cert.Subject) (``$($Cert.Thumbprint)``)

## Quick Start & Upgrade Instructions
1. Run ``$OutExeName`` to install or upgrade Redroom Media Engine in place (preserving ``data\config.json``, ``data\promoted_integrity.json``, and ``data\cache\``).
2. For unattended/automated installation:
   ````powershell
   .\$OutExeName --silent
   ````
3. Launch the Redroom Web Dashboard & Tray Service via ``Redroom.exe`` or the **Redroom Media Engine** Start Menu / Desktop shortcut (`http://127.0.0.1:5180`).
4. See ``CHANGELOG.md`` and ``FEATURES.md`` in this release bundle for full architectural and feature details.
"@
    Set-Content -LiteralPath (Join-Path $latestReleaseDir "RELEASE_NOTES.md") -Encoding UTF8 -Value $releaseNotesContent

    $bundleFilesForHash = @($OutExeName, "README.md", "FEATURES.md", "RELEASE_NOTES.md", "CHANGELOG.md")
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

    return [PSCustomObject]@{
        LatestReleaseDir = $latestReleaseDir
        Versioned7z      = $versioned7z
    }
}
