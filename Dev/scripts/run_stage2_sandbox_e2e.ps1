<#
.SYNOPSIS
    Runs the Redroom Two-Build 4-Drive Sandbox Stage 2 E2E suite with live exebox-stream desktop capture.
#>
[CmdletBinding()]
param(
    [string]$Version = "0.2.1",
    [string]$MotherBuildDir = "",
    [string]$SandboxToolsDir = "",
    [string]$TestAutomationDir = "",
    [string]$ArtifactsDir = "",
    [switch]$SkipBuild,
    [switch]$SkipStream,
    [switch]$NoViewer
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$DevRoot = Split-Path -Parent $PSScriptRoot
$RepoRoot = Split-Path -Parent $DevRoot
$ProjectsRoot = Split-Path -Parent (Split-Path -Parent $RepoRoot)

if ([string]::IsNullOrWhiteSpace($SandboxToolsDir)) {
    foreach ($cand in @(
        $env:FOUNDATION_TOOLS_DIR,
        (Join-Path $ProjectsRoot "_SharedLibs\Foundation\Latest\tools"),
        (Join-Path $ProjectsRoot "_SharedLibs\Foundation\v0.5.5\tools"),
        (Join-Path (Split-Path -Parent $RepoRoot) "Foundation\Dev\tools")
    )) {
        if (-not [string]::IsNullOrWhiteSpace($cand) -and (Test-Path (Join-Path $cand "sandbox_ctl.py"))) {
            $SandboxToolsDir = $cand
            break
        }
    }
}
if ([string]::IsNullOrWhiteSpace($SandboxToolsDir) -or -not (Test-Path (Join-Path $SandboxToolsDir "sandbox_ctl.py"))) {
    throw "Unable to locate Foundation sandbox_ctl.py. Pass -SandboxToolsDir or set FOUNDATION_TOOLS_DIR."
}

if ([string]::IsNullOrWhiteSpace($TestAutomationDir)) {
    $TestAutomationDir = Join-Path $DevRoot ".build_cache\stage2_e2e_dist"
}
if ([string]::IsNullOrWhiteSpace($ArtifactsDir)) {
    $ArtifactsDir = Join-Path $DevRoot "docs\tests\stage2_artifacts_v$Version"
}

$pyExe = Join-Path $DevRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $pyExe)) { $pyExe = "python" }

if (-not $SkipBuild) {
    Write-Host "[STAGE2] Building -TestAutomation bundle into $TestAutomationDir ..."
    & (Join-Path $PSScriptRoot "build_installer.ps1") -Version $Version -TestAutomation -SkipSigning -SkipAudit -OutputDir $TestAutomationDir
    if ($LASTEXITCODE -ne 0) { throw "TestAutomation installer build failed with exit code $LASTEXITCODE" }
}

$streamHelper = Join-Path $SandboxToolsDir "ExeboxStreamHelpers.ps1"
$stream = $null
$hubHealthy = $false
try {
    $healthResp = Invoke-RestMethod -Uri "http://127.0.0.1:5005/api/v1/health" -TimeoutSec 2 -ErrorAction Stop
    $hubHealthy = [bool]$healthResp
} catch {
    $hubHealthy = $false
}

Push-Location $RepoRoot
try {
    if (-not $SkipStream -and (Test-Path $streamHelper)) {
        . $streamHelper
        $deskName = Get-ExeboxDesktopName
        if (-not $NoViewer -and $deskName -notmatch "exebox" -and -not $hubHealthy) {
            $null = Initialize-ExeboxTestViewerPreflight
        }
        $stream = Start-ExeboxDesktopStream -Project "Redroom v$Version" -Fps 20 -SnapshotDir (Join-Path $DevRoot "docs\tests\stream_tmp")
        if ($null -ne $stream) {
            Write-Host "[STAGE2] Streaming desktop '$deskName' to http://127.0.0.1:5005 (ControlPort=$($stream.ControlPort))."
        } else {
            Write-Host "[STAGE2] ExeboxDesktopCapture helper unavailable; continuing Stage 2 runner without live stream."
        }
    }

    $runnerArgs = @(
        (Join-Path $PSScriptRoot "stage2_e2e_runner.py"),
        "--version", $Version,
        "--test-automation-dir", $TestAutomationDir,
        "--artifacts-dir", $ArtifactsDir,
        "--sandbox-tools-dir", $SandboxToolsDir
    )
    if (-not [string]::IsNullOrWhiteSpace($MotherBuildDir)) {
        $runnerArgs += @("--mother-build-dir", $MotherBuildDir)
    }
    if ($null -ne $stream) {
        $runnerArgs += @("--exebox-control-port", [string]$stream.ControlPort, "--exebox-session-id", [string]$stream.SessionId, "--hub-url", [string]$stream.HubUrl)
    }

    & $pyExe @runnerArgs
    if ($LASTEXITCODE -ne 0) { throw "Stage 2 runner exited with code $LASTEXITCODE" }
} finally {
    if ($null -ne $stream -and (Get-Command Stop-ExeboxDesktopStream -ErrorAction SilentlyContinue)) {
        Stop-ExeboxDesktopStream $stream
    }
    Pop-Location
}
