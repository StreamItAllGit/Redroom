// @module: Redroom.Installer.RedroomInstallerHooks
// @purpose: Core pre/post install lifecycle hook dispatchers, upgrade state prep, post-install cleanup, and operational path containment helpers.
// @depends-on: System, System.IO, System.Threading, System.Threading.Tasks, Foundation.Core, Foundation.Installer
// @exports: RedroomInstallerHooks

using Foundation.Core;
using Foundation.Installer;

namespace Redroom.Installer;

internal static partial class RedroomInstallerHooks
{
    internal const string RedroomRegistrySubKey = @"Software\StreamItAll\Redroom";
    internal const string MotherAppsRedroomSubKey = @"Software\StreamItAll\Mother\Apps\redroom";
    internal const string MotherInstallRegistrySubKey = @"Software\StreamItAll\Mother";
    internal const string AutoStartRunSubKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
    internal const string AutoStartRunValueName = "RedroomMediaEngine";
    internal const string LegacyInstallDirEnvVar = "REDROOM_LEGACY_INSTALL_DIR";

    internal static bool RunPreOperationHooks(
        InstallerRuntimeContext ctx,
        string? targetInstallDir,
        bool isUninstall,
        bool isSuiteManaged,
        IProgress<string>? progress = null)
    {
        ArgumentNullException.ThrowIfNull(ctx);
        if (ctx.DryRun)
            return false;

        string? normalizedTarget = NormalizeTargetIfValid(ctx, targetInstallDir);
        progress?.Report("Stopping running Redroom services and legacy daemons...");
        bool hadActiveDaemon = StopRunningRedroomDaemons(ctx, normalizedTarget);

        if (!isUninstall && !string.IsNullOrWhiteSpace(normalizedTarget) && Directory.Exists(normalizedTarget))
        {
            PreparePreInstallUpgradeState(ctx, normalizedTarget);
        }

        if (isSuiteManaged)
        {
            SkipCompetingStartupShortcuts(ctx);
        }

        return hadActiveDaemon;
    }

    internal static async Task RunPostOperationHooksAsync(
        InstallerRuntimeContext ctx,
        InstallerAppDescriptor descriptor,
        string? installedDir,
        string? explicitSuiteDir,
        string? profileId,
        bool isUninstall,
        bool isSuiteManaged,
        bool migrateLegacy,
        CancellationToken ct)
    {
        ArgumentNullException.ThrowIfNull(ctx);
        ArgumentNullException.ThrowIfNull(descriptor);
        if (ctx.DryRun)
            return;

        if (isUninstall)
        {
            RunPostUninstallCleanup(ctx, installedDir);
            return;
        }

        if (string.IsNullOrWhiteSpace(installedDir) || !Directory.Exists(installedDir))
            return;

        string fullInstallDir = ValidateOperationalPath(ctx, installedDir);
        CleanupObsoletePostInstallFiles(ctx, fullInstallDir);

        if (isSuiteManaged)
        {
            SkipCompetingStartupShortcuts(ctx);
        }

        StageSuiteMetadataAndManifest(ctx, fullInstallDir, explicitSuiteDir, profileId, descriptor.Version);

        if (migrateLegacy)
        {
            await TryMigrateLegacyInstallAsync(ctx, fullInstallDir, ct).ConfigureAwait(false);
        }
    }

    internal static void PreparePreInstallUpgradeState(InstallerRuntimeContext ctx, string installDir)
    {
        string installDataDir = Path.Combine(installDir, "data");
        Directory.CreateDirectory(installDataDir);

        foreach (string stateFile in new[] { "config.json", "promoted_integrity.json", ".env" })
        {
            string rootFile = Path.Combine(installDir, stateFile);
            string dataFile = Path.Combine(installDataDir, stateFile);
            if (!File.Exists(rootFile))
                continue;
            try
            {
                if (!File.Exists(dataFile))
                {
                    File.Copy(rootFile, dataFile, overwrite: false);
                    ctx.WriteLog("INFO", $"Migrated root '{stateFile}' into data\\{stateFile} before upgrade.");
                }
                TryDeleteFile(rootFile, ctx);
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
            {
                ctx.WriteLog("WARN", $"Root state migration notice for '{stateFile}': {ex.Message}");
            }
        }

        foreach (string legacyDir in new[] { "redroom", "docs", "tests", "__pycache__", ".backups" })
        {
            string dirPath = Path.Combine(installDir, legacyDir);
            if (!Directory.Exists(dirPath))
                continue;
            if (legacyDir == ".backups")
            {
                MigrateLegacyBackupsFolder(dirPath, Path.Combine(installDir, "backups"), ctx);
                continue;
            }
            TryDeleteDirectory(dirPath, ctx);
        }

        PurgeStalePycache(installDir, ctx);
    }

    internal static void CleanupObsoletePostInstallFiles(InstallerRuntimeContext ctx, string installDir)
    {
        string[] obsoleteRootFiles =
        [
            "Launch.bat",
            "Open Redroom.bat",
            "Manage Redroom Server.bat",
            "Redroom Media Engine.lnk",
            "Redroom-Uninstall.exe",
            "AGENTS.md",
            "pyproject.toml",
            "requirements.txt",
            "CHANGELOG.md",
            "README.md",
            "REDROOM_HELPER.md",
            "Run.bat",
            ".install_manifest.json",
            "mother.manifest.json",
            "suite.manifest.json"
        ];
        foreach (string fn in obsoleteRootFiles)
        {
            string candidate = Path.Combine(installDir, fn);
            if (File.Exists(candidate))
                TryDeleteFile(candidate, ctx);
        }

        string appDir = Path.Combine(installDir, "app");
        foreach (string appFn in new[] { "AGENTS.md", "foundation_core.py", "mother.manifest.json", "REDROOM_HELPER.md", ".install_manifest.json" })
        {
            string candidate = Path.Combine(appDir, appFn);
            if (File.Exists(candidate))
                TryDeleteFile(candidate, ctx);
        }

        string bundledPython = Path.Combine(appDir, "python", "python.exe");
        string staleVenv = Path.Combine(appDir, ".venv");
        if (File.Exists(bundledPython) && Directory.Exists(staleVenv))
        {
            TryDeleteDirectory(staleVenv, ctx);
        }

        string legacySyncBat = Path.Combine(installDir, "scripts", "sync_subtitles.bat");
        string canonicalSyncBat = Path.Combine(installDir, "scripts", "sync-subtitles.bat");
        if (File.Exists(legacySyncBat) && File.Exists(canonicalSyncBat))
        {
            TryDeleteFile(legacySyncBat, ctx);
        }
    }

    private static string? NormalizeTargetIfValid(InstallerRuntimeContext ctx, string? candidate)
    {
        if (string.IsNullOrWhiteSpace(candidate))
            return null;
        string full = Path.GetFullPath(candidate.Trim());
        return ValidateOperationalPath(ctx, full);
    }

    private static SandboxResolution GetEffectiveSandbox(InstallerRuntimeContext ctx) =>
        ctx.IsSandboxActive ? ctx.Sandbox : SandboxResolution.Inactive;

    private static string ValidateOperationalPath(InstallerRuntimeContext ctx, string path)
    {
        string full = Path.GetFullPath(path.Trim());
        if (ctx.ShouldSuppressLiveHostMutations &&
            FileLockRetryHelper.IsCanonicalProductionOrSystemPath(full, GetEffectiveSandbox(ctx)))
        {
            SandboxEnvironmentSeam.ThrowContainmentViolation(
                $"Fail-closed isolation violation: refusing to target canonical production or system path '{full}'.");
        }
        if (ctx.IsSandboxActive)
        {
            full = SandboxEnvironmentSeam.AssertSandboxPathIfActive(full, ctx.Sandbox);
        }
        return full;
    }

    private static void TryDeleteFile(string path, InstallerRuntimeContext ctx)
    {
        try
        {
            if (File.Exists(path))
            {
                File.SetAttributes(path, FileAttributes.Normal);
                File.Delete(path);
            }
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            ctx.WriteLog("WARN", $"Could not delete '{path}': {ex.Message}");
        }
    }

    private static void TryDeleteDirectory(string path, InstallerRuntimeContext ctx)
    {
        try
        {
            if (Directory.Exists(path))
                Directory.Delete(path, recursive: true);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            ctx.WriteLog("WARN", $"Could not delete directory '{path}': {ex.Message}");
        }
    }

    private static string EnsureTrailingSep(string p) =>
        p.EndsWith(Path.DirectorySeparatorChar) ? p : p + Path.DirectorySeparatorChar;
}
