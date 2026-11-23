# @module ReleaseHelpers.ps1
# @purpose Modular code-signing, certificate/tool discovery, and sanitization helpers for Redroom packaging.
# @inputs Signing cert/signtool handles, markdown strings, Dev root (@depends-on System.Security.Cryptography)
# @outputs Authenticode-signed binaries and sanitized release strings (@exports Resolve-CodeSigningCertificate, Resolve-SigntoolPath, Invoke-SignBinary, ConvertTo-SanitizedEndUserMarkdown, Resolve-RedroomPython, Publish-RedroomReleaseBundle)

function Resolve-CodeSigningCertificate {
    param(
        [Parameter(Mandatory = $false)][string]$Thumbprint = ""
    )

    if ($Thumbprint) {
        $exact = Get-Item "Cert:\CurrentUser\My\$Thumbprint" -ErrorAction SilentlyContinue
        if (-not $exact) {
            $exact = Get-Item "Cert:\LocalMachine\My\$Thumbprint" -ErrorAction SilentlyContinue
        }
        return $exact
    }

    $candidates = @(
        Get-ChildItem Cert:\CurrentUser\My, Cert:\LocalMachine\My -CodeSigningCert -ErrorAction SilentlyContinue |
            Where-Object { $_.HasPrivateKey -and $_.NotAfter -gt (Get-Date) } |
            Sort-Object @{ Expression = { if ($_.Subject -match "StreamItAll|Redroom") { 0 } else { 1 } }; Ascending = $true },
                        @{ Expression = "NotAfter"; Descending = $true }
    )
    if ($candidates.Count -gt 0) {
        return $candidates[0]
    }
    return $null
}

function Resolve-SigntoolPath {
    $candidates = @(
        Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin" -Recurse -Filter "signtool.exe" -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match "\\x64\\signtool\.exe$" } |
            Sort-Object FullName -Descending
    )
    if ($candidates.Count -gt 0) {
        return $candidates[0].FullName
    }
    $cmd = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if ($cmd) {
        return $cmd.Source
    }
    return $null
}

function Invoke-SignBinary {
    param(
        [Parameter(Mandatory = $true)][string]$BinaryPath,
        [Parameter(Mandatory = $true)]$Cert,
        [Parameter(Mandatory = $false)]$Signtool = @()
    )

    $signtoolExe = $null
    if ($Signtool -is [string] -and $Signtool) {
        $signtoolExe = $Signtool
    } elseif ($Signtool -and $Signtool.Count -gt 0) {
        $signtoolExe = if ($Signtool[0] -is [System.IO.FileInfo]) { $Signtool[0].FullName } else { [string]$Signtool[0] }
    }

    if ($signtoolExe -and (Test-Path -LiteralPath $signtoolExe)) {
        & $signtoolExe sign /fd SHA256 /sha1 $Cert.Thumbprint /q $BinaryPath
        if ($LASTEXITCODE -ne 0) {
            throw "signtool.exe failed with exit code $LASTEXITCODE on $BinaryPath"
        }
    } else {
        Set-AuthenticodeSignature -LiteralPath $BinaryPath -Certificate $Cert -HashAlgorithm SHA256 | Out-Null
    }
}

function ConvertTo-SanitizedEndUserMarkdown {
    param(
        [Parameter(Mandatory = $false)][string]$RawText = ""
    )

    if (-not $RawText) { return "" }
    $clean = $RawText
    $clean = [regex]::Replace($clean, '(?i)file:///[A-Za-z]:/Projects/[^)\s"]+', './')
    $clean = [regex]::Replace($clean, '(?i)file:///[A-Za-z]:/Programs/[^)\s"]+', './')
    $clean = [regex]::Replace($clean, '(?i)collection://[0-9a-fA-F-]+', '<notion-ref>')
    $clean = [regex]::Replace($clean, '\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b', '<notion-ref>')
    $clean = [regex]::Replace($clean, '(?i)[A-Za-z]:[\\/]+Projects[\\/]+(?:Personal[\\/]+)?Redroom[\\/]*', '%LOCALAPPDATA%\Programs\StreamItAll\Mother\Redroom\')
    $clean = [regex]::Replace($clean, '(?i)[A-Za-z]:[\\/]+Projects[\\/]+', '<ProjectsRoot>\')
    $clean = [regex]::Replace($clean, '(?i)[A-Za-z]:[\\/]+Programs[\\/]+Redroom[\\/]*', '%LOCALAPPDATA%\Programs\StreamItAll\Mother\Redroom\')
    $clean = [regex]::Replace($clean, '(?i)[A-Za-z]:[\\/]+Programs[\\/]+', '%LOCALAPPDATA%\Programs\')
    $clean = [regex]::Replace($clean, '(?i)C:[\\/]+Users[\\/]+(?!Public|Default|<User>)[A-Za-z0-9._-]+', 'C:\Users\<User>')
    return $clean
}

function Resolve-RedroomPython {
    param(
        [Parameter(Mandatory = $true)][string]$DevRoot
    )

    $candidates = @(
        (Join-Path $DevRoot ".venv\Scripts\python.exe"),
        (Join-Path (Split-Path $DevRoot -Parent) "Builds\Latest\app\python\python.exe")
    )
    foreach ($c in $candidates) {
        if (Test-Path -LiteralPath $c) {
            return $c
        }
    }
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($pyCmd -and $pyCmd.Source -notmatch "WindowsApps") {
        return $pyCmd.Source
    }
    $py3 = Get-Command python3 -ErrorAction SilentlyContinue
    if ($py3 -and $py3.Source -notmatch "WindowsApps") {
        return $py3.Source
    }
    throw "No valid Python 3.12+ interpreter found for Redroom packaging."
}

function Publish-RedroomReleaseBundle {
    param(
        [Parameter(Mandatory = $true)][string]$ProjectRoot,
        [Parameter(Mandatory = $true)][string]$DevRoot,
        [Parameter(Mandatory = $true)][string]$Version,
        [Parameter(Mandatory = $false)][switch]$SkipWheels,
        [Parameter(Mandatory = $false)][switch]$TestAutomation,
        [Parameter(Mandatory = $false)][switch]$SkipSigning,
        [Parameter(Mandatory = $false)][string]$CertThumbprint = "",
        [Parameter(Mandatory = $false)][string]$OutputDir = ""
    )

    $pyExe = Resolve-RedroomPython -DevRoot $DevRoot
    $bundlerPy = Join-Path $DevRoot "scripts\pkg_release_bundle.py"
    $argList = @($bundlerPy, "--version", $Version)
    if ($SkipWheels) { $argList += "--skip-wheels" }
    if ($TestAutomation) { $argList += "--test-automation" }
    if ($SkipSigning) { $argList += "--skip-signing" }
    if ($CertThumbprint) { $argList += @("--cert-thumbprint", $CertThumbprint) }
    if ($OutputDir) { $argList += @("--output-dir", $OutputDir) }

    & $pyExe @argList
    if ($LASTEXITCODE -ne 0) {
        throw "pkg_release_bundle.py failed with exit code $LASTEXITCODE"
    }
}
