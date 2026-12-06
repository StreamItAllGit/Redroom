<#
.SYNOPSIS
    Runs the Redroom Two-Build 4-Drive Sandbox (H:\Sandbox) Stage 2 E2E suite via SpawnDock (:5299).
#>
[CmdletBinding()]
param(
    [string]$Version = "0.3.0-alpha.1",
    [string]$MotherBuildDir = "",
    [string]$SandboxToolsDir = "",
    [string]$TestAutomationDir = "",
    [string]$ArtifactsDir = "",
    [switch]$SkipBuild
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$DevRoot = Split-Path -Parent $PSScriptRoot
$RepoRoot = Split-Path -Parent $DevRoot
$ProjectsRoot = Split-Path -Parent (Split-Path -Parent $RepoRoot)

if ([string]::IsNullOrWhiteSpace($SandboxToolsDir)) {
    foreach ($cand in @(
        $env:FOUNDATION_TOOLS_DIR,
        (Join-Path (Split-Path -Parent $RepoRoot) "Foundation\Dev\tools"),
        "D:\Projects\Personal\Foundation\Dev\tools",
        (Join-Path $ProjectsRoot "_SharedLibs\Foundation\Latest\tools"),
        (Join-Path $ProjectsRoot "_SharedLibs\Foundation\v0.5.5\tools")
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

Push-Location $RepoRoot
try {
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

    & $pyExe @runnerArgs
    if ($LASTEXITCODE -ne 0) { throw "Stage 2 runner exited with code $LASTEXITCODE" }
} finally {
    Pop-Location
}
