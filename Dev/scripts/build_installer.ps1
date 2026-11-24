# @module build_installer.ps1
# @purpose Thin PowerShell orchestrator for Redroom DualSetup8 staging, embedded Python 3.13 packaging, signing, and Release audit.
# @inputs CLI flags (-Version, -CertThumbprint, -TestAutomation, -SkipSigning, -SkipWheels, -SkipAudit, -OutputDir) (@depends-on ReleaseHelpers.ps1, pkg_release_bundle.py)
# @outputs Staged Builds/v<Version>/ and DualSetup8 Releases/v<Version>/ + Releases/Latest/ bundles
[CmdletBinding()]
param(
    [Parameter(Mandatory = $false)]
    [string]$Version = "",

    [Parameter(Mandatory = $false)]
    [string]$CertThumbprint = "",

    [Parameter(Mandatory = $false)]
    [switch]$TestAutomation,

    [Parameter(Mandatory = $false)]
    [switch]$SkipSigning,

    [Parameter(Mandatory = $false)]
    [switch]$SkipWheels,

    [Parameter(Mandatory = $false)]
    [switch]$SkipAudit,

    [Parameter(Mandatory = $false)]
    [string]$OutputDir = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$devRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$projectRoot = (Resolve-Path (Join-Path $devRoot "..")).Path

. (Join-Path $PSScriptRoot "ReleaseHelpers.ps1")

if (-not $Version) {
    $pyproject = Get-Content -LiteralPath (Join-Path $devRoot "pyproject.toml") -Raw
    $m = [regex]::Match($pyproject, '(?m)^version\s*=\s*"([^"]+)"')
    if (-not $m.Success) {
        throw "Unable to parse active version from Dev\pyproject.toml"
    }
    $Version = $m.Groups[1].Value.Trim()
}

if (-not $SkipSigning) {
    $cert = Resolve-CodeSigningCertificate -Thumbprint $CertThumbprint
    if (-not $cert) {
        throw "No active Code Signing certificate found. Pass -SkipSigning or install a Code Signing certificate."
    }
    if (-not $CertThumbprint) {
        $CertThumbprint = $cert.Thumbprint
    }
}

$pyExe = Resolve-RedroomPython -DevRoot $devRoot
$bundlerPy = Join-Path $PSScriptRoot "pkg_release_bundle.py"

$argList = @($bundlerPy, "--version", $Version)
if ($SkipWheels) { $argList += "--skip-wheels" }
if ($TestAutomation) { $argList += "--test-automation" }
if ($SkipSigning) { $argList += "--skip-signing" }
if ($CertThumbprint) { $argList += @("--cert-thumbprint", $CertThumbprint) }
if ($OutputDir) { $argList += @("--output-dir", $OutputDir) }

Write-Host "[REDROOM-BUILD] Building DualSetup8 bundle for v$Version (TestAutomation=$($TestAutomation.IsPresent), SkipSigning=$($SkipSigning.IsPresent))..."
& $pyExe @argList
if ($LASTEXITCODE -ne 0) {
    throw "pkg_release_bundle.py exited with code $LASTEXITCODE"
}

if (-not $SkipAudit -and -not $TestAutomation -and -not $OutputDir) {
    $auditScript = Join-Path $env:USERPROFILE ".gemini\config\skills\dev\scripts\audit_installer.ps1"
    if (Test-Path -LiteralPath $auditScript) {
        $stagingDir = Join-Path $projectRoot "Builds\v$Version"
        foreach ($relTarget in @(
            (Join-Path $projectRoot "Releases\v$Version"),
            (Join-Path $projectRoot "Releases\Latest")
        )) {
            Write-Host "[REDROOM-BUILD] Running global audit_installer.ps1 gate on $relTarget..."
            & powershell -NoProfile -ExecutionPolicy Bypass -File $auditScript `
                -InstallerPath $relTarget `
                -StagingDir $stagingDir `
                -ExpectedVersion $Version `
                -RequireDualInstaller `
                -VerifyChecksums
            if ($LASTEXITCODE -ne 0) {
                throw "audit_installer.ps1 failed on '$relTarget' with exit code $LASTEXITCODE"
            }
        }
    }
}

Write-Host "[REDROOM-BUILD] Build completed successfully for Redroom v$Version."
