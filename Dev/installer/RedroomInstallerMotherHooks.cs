// @module: Redroom.Installer.RedroomInstallerMotherHooks
// @purpose: Suite metadata/manifest staging, startup shortcut suppression, non-destructive legacy migration, and post-uninstall registry cleanup.
// @depends-on: System, System.Collections.Generic, System.IO, System.Linq, System.Threading, System.Threading.Tasks, Foundation.Core, Foundation.Installer
// @exports: RedroomInstallerHooks (partial Mother/migration/uninstall helpers)

using Foundation.Core;
using Foundation.Installer;

namespace Redroom.Installer;

internal static partial class RedroomInstallerHooks
{
    internal static void SkipCompetingStartupShortcuts(InstallerRuntimeContext ctx)
    {
        if (ctx.DryRun)
            return;

        if (!ctx.ShouldSuppressHostMutations)
        {
            try
            {
                ctx.Registry.DeleteValue(PlatformRegistryHive.CurrentUser, AutoStartRunSubKey, AutoStartRunValueName);
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or PlatformNotSupportedException)
            {
                ctx.WriteLog("WARN", $"Startup Run registry cleanup notice: {ex.Message}");
            }
        }

        if (!OperatingSystem.IsWindows() && !ctx.IsSandboxActive)
            return;

        string? startupDir = ctx.ShouldSuppressHostMutations
            ? (!string.IsNullOrWhiteSpace(ctx.DataDirectory) ? Path.Combine(ctx.DataDirectory, "shortcuts", "startup") : null)
            : KnownFolderPaths.GetFolderPath(Environment.SpecialFolder.Startup, GetEffectiveSandbox(ctx));

        if (string.IsNullOrWhiteSpace(startupDir) || !Directory.Exists(startupDir))
            return;

        if (ctx.IsSandboxActive)
            startupDir = SandboxEnvironmentSeam.AssertSandboxPathIfActive(startupDir, ctx.Sandbox);

        foreach (string fileName in new[] { "RedroomEngine.vbs", "Redroom.lnk", "Redroom Media Engine.lnk" })
        {
            string candidate = Path.Combine(startupDir, fileName);
            if (File.Exists(candidate))
            {
                TryDeleteFile(candidate, ctx);
                ctx.WriteLog("INFO", $"Removed competing startup entry for suite-managed Redroom: '{candidate}'.");
            }
        }
    }

    internal static void StageSuiteMetadataAndManifest(
        InstallerRuntimeContext ctx,
        string installDir,
        string? explicitSuiteDir,
        string? profileId,
        string version)
    {
        string effectiveProfile = string.IsNullOrWhiteSpace(profileId) ? "full" : profileId.Trim();
        string? resolvedSuite = ResolveEffectiveSuiteDirectory(ctx, installDir, explicitSuiteDir);

        string[] manifestCandidates =
        [
            Path.Combine(installDir, "app", "suite.manifest.json"),
            Path.Combine(installDir, "suite.manifest.json")
        ];
        string? srcManifest = manifestCandidates.FirstOrDefault(File.Exists);

        var stagedPaths = new List<string>();
        if (!string.IsNullOrWhiteSpace(srcManifest) && !string.IsNullOrWhiteSpace(resolvedSuite))
        {
            string validatedSuite = ValidateOperationalPath(ctx, resolvedSuite);
            foreach (string destManifest in EnumerateMotherManifestTargets(validatedSuite, !string.IsNullOrWhiteSpace(explicitSuiteDir)))
            {
                string safeDest = ValidateOperationalPath(ctx, destManifest);
                string? parentDir = Path.GetDirectoryName(safeDest);
                if (!string.IsNullOrEmpty(parentDir))
                    Directory.CreateDirectory(parentDir);
                FileLockRetryHelper.CopyWithOverwrite(srcManifest, safeDest, onRetryLog: msg => ctx.WriteLog("WARN", msg));
                stagedPaths.Add(safeDest);
                ctx.WriteLog("INFO", $"Staged Mother suite manifest: '{safeDest}'.");
            }
        }

        if (!ctx.ShouldSuppressHostMutations && ctx.Registry is not NoOpPlatformRegistry && (OperatingSystem.IsWindows() || ctx.IsSandboxActive))
        {
            string suiteRecord = resolvedSuite ?? (Path.GetDirectoryName(installDir) ?? installDir);
            var regValues = new Dictionary<string, PlatformRegistryValue>
            {
                ["AppId"] = new(PlatformRegistryValueKind.String, "redroom"),
                ["InstallDir"] = new(PlatformRegistryValueKind.String, installDir),
                ["SuiteInstallDir"] = new(PlatformRegistryValueKind.String, suiteRecord),
                ["InstallProfile"] = new(PlatformRegistryValueKind.String, effectiveProfile),
                ["Version"] = new(PlatformRegistryValueKind.String, string.IsNullOrWhiteSpace(version) ? Program.DefaultFallbackVersion : version.Trim()),
                ["SuiteManifestPaths"] = new(PlatformRegistryValueKind.String, string.Join(";", stagedPaths))
            };
            ctx.Registry.SetValues(PlatformRegistryHive.CurrentUser, RedroomRegistrySubKey, regValues);
            ctx.Registry.SetValues(PlatformRegistryHive.CurrentUser, MotherAppsRedroomSubKey, regValues);
        }
    }

    internal static async Task<int> TryMigrateLegacyInstallAsync(
        InstallerRuntimeContext ctx,
        string targetInstallDir,
        CancellationToken ct)
    {
        string targetRoot = ValidateOperationalPath(ctx, targetInstallDir);
        string? sourceRoot = DetectLegacyRedroomInstall(ctx, targetRoot);
        if (string.IsNullOrWhiteSpace(sourceRoot))
        {
            ctx.WriteLog("INFO", "Opt-in legacy migration requested, but no distinct legacy Redroom install was found.");
            return 0;
        }

        string validatedSource = ValidateOperationalPath(ctx, sourceRoot);
        int copied = 0;

        string targetDataDir = Path.Combine(targetRoot, "data");
        string targetConfigDir = Path.Combine(targetDataDir, "config");
        string targetLogsDir = Path.Combine(targetRoot, "logs");
        Directory.CreateDirectory(targetDataDir);
        Directory.CreateDirectory(targetConfigDir);
        Directory.CreateDirectory(targetLogsDir);

        string srcDataDir = Path.Combine(validatedSource, "data");
        if (Directory.Exists(srcDataDir))
            copied += await CopyDirectoryMissingFilteredAsync(srcDataDir, targetDataDir, ct).ConfigureAwait(false);

        string srcLogsDir = Path.Combine(validatedSource, "logs");
        if (Directory.Exists(srcLogsDir))
            copied += await CopyDirectoryMissingFilteredAsync(srcLogsDir, targetLogsDir, ct).ConfigureAwait(false);

        foreach (string rootStateFile in new[] { "config.json", "promoted_integrity.json", ".env", "secrets.dpapi" })
        {
            string srcFile = Path.Combine(validatedSource, rootStateFile);
            string dstFile = Path.Combine(targetDataDir, rootStateFile);
            if (File.Exists(srcFile) && !File.Exists(dstFile))
            {
                File.Copy(srcFile, dstFile, overwrite: false);
                copied++;
            }
        }

        string legacySettings = Path.Combine(validatedSource, "settings.json");
        string dstSettings = Path.Combine(targetConfigDir, "settings.json");
        if (File.Exists(legacySettings) && !File.Exists(dstSettings))
        {
            File.Copy(legacySettings, dstSettings, overwrite: false);
            copied++;
        }

        ctx.WriteLog("INFO", $"Non-destructive legacy migration copied {copied} file(s) from '{validatedSource}' to '{targetRoot}'.");
        return copied;
    }

    internal static void RunPostUninstallCleanup(InstallerRuntimeContext ctx, string? installDir)
    {
        if (!ctx.ShouldSuppressHostMutations && ctx.Registry is not NoOpPlatformRegistry && (OperatingSystem.IsWindows() || ctx.IsSandboxActive))
        {
            string? recordedManifests = ctx.Registry.GetValue(
                PlatformRegistryHive.CurrentUser, RedroomRegistrySubKey, "SuiteManifestPaths")?.AsString();
            if (!string.IsNullOrWhiteSpace(recordedManifests))
            {
                foreach (string mPath in recordedManifests.Split(';', StringSplitOptions.RemoveEmptyEntries))
                {
                    string safePath = mPath.Trim();
                    if (ctx.IsSandboxActive && !SandboxEnvironmentSeam.IsPathWithinSandbox(safePath, ctx.Sandbox))
                        continue;
                    if (File.Exists(safePath))
                        TryDeleteFile(safePath, ctx);
                }
            }

            try
            {
                ctx.Registry.DeleteValue(PlatformRegistryHive.CurrentUser, AutoStartRunSubKey, AutoStartRunValueName);
                ctx.Registry.DeleteSubKeyTree(PlatformRegistryHive.CurrentUser, RedroomRegistrySubKey, throwOnMissingSubKey: false);
                ctx.Registry.DeleteSubKeyTree(PlatformRegistryHive.CurrentUser, MotherAppsRedroomSubKey, throwOnMissingSubKey: false);
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or PlatformNotSupportedException)
            {
                ctx.WriteLog("WARN", $"Registry cleanup notice on uninstall: {ex.Message}");
            }
        }

        SkipCompetingStartupShortcuts(ctx);

        if (!string.IsNullOrWhiteSpace(installDir) && Directory.Exists(installDir))
        {
            foreach (string stray in new[] { "Open Redroom.bat", "Launch.bat", "Redroom Media Engine.lnk" })
            {
                string candidate = Path.Combine(installDir, stray);
                if (File.Exists(candidate))
                    TryDeleteFile(candidate, ctx);
            }
        }
    }

    private static string? ResolveEffectiveSuiteDirectory(
        InstallerRuntimeContext ctx,
        string installDir,
        string? explicitSuiteDir)
    {
        if (!string.IsNullOrWhiteSpace(explicitSuiteDir))
            return Path.GetFullPath(explicitSuiteDir.Trim());

        if (!string.IsNullOrWhiteSpace(ctx.ConfigOverride?.SuiteInstallDir))
            return Path.GetFullPath(ctx.ConfigOverride.SuiteInstallDir.Trim());

        if (ctx.IsStage1Isolated)
            return null;

        string? parentDir = Path.GetDirectoryName(installDir.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar));
        if (!string.IsNullOrWhiteSpace(parentDir) &&
            string.Equals(Path.GetFileName(parentDir), "Mother", StringComparison.OrdinalIgnoreCase))
        {
            bool motherPresent = Directory.Exists(Path.Combine(parentDir, "manifests")) ||
                                 Directory.Exists(Path.Combine(parentDir, "Mother")) ||
                                 File.Exists(Path.Combine(parentDir, "Mother.exe"));
            if (motherPresent)
                return parentDir;
        }

        if (!ctx.ShouldSuppressHostMutations)
        {
            string? regSuite = ctx.Registry.GetValue(PlatformRegistryHive.CurrentUser, MotherInstallRegistrySubKey, "SuiteInstallDir")?.AsString();
            if (!string.IsNullOrWhiteSpace(regSuite))
            {
                string fullRegSuite = Path.GetFullPath(regSuite.Trim());
                if ((!ctx.IsSandboxActive || SandboxEnvironmentSeam.IsPathWithinSandbox(fullRegSuite, ctx.Sandbox)) &&
                    Directory.Exists(fullRegSuite))
                {
                    return fullRegSuite;
                }
            }
        }

        return null;
    }

    private static IEnumerable<string> EnumerateMotherManifestTargets(string suiteDir, bool explicitFlagProvided)
    {
        var targets = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        bool endsInMother = string.Equals(
            Path.GetFileName(suiteDir.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar)),
            "Mother",
            StringComparison.OrdinalIgnoreCase);

        if (explicitFlagProvided || !endsInMother)
            targets.Add(Path.Combine(suiteDir, "Mother", "manifests", "redroom.manifest.json"));

        if (endsInMother)
        {
            targets.Add(Path.Combine(suiteDir, "manifests", "redroom.manifest.json"));
            if (Directory.Exists(Path.Combine(suiteDir, "data")))
                targets.Add(Path.Combine(suiteDir, "data", "manifests", "redroom.manifest.json"));
        }

        string nestedMotherData = Path.Combine(suiteDir, "Mother", "data");
        if (Directory.Exists(nestedMotherData))
            targets.Add(Path.Combine(nestedMotherData, "manifests", "redroom.manifest.json"));

        return targets;
    }

    private static string? DetectLegacyRedroomInstall(InstallerRuntimeContext ctx, string targetRoot)
    {
        var candidates = new List<string>();
        string? explicitLegacy = Environment.GetEnvironmentVariable(LegacyInstallDirEnvVar);
        if (!string.IsNullOrWhiteSpace(explicitLegacy))
            candidates.Add(explicitLegacy.Trim());

        if (ctx.IsStage1Isolated)
        {
            if (!string.IsNullOrWhiteSpace(ctx.DataDirectory))
            {
                candidates.Add(Path.Combine(ctx.DataDirectory, "legacy-programs", "Redroom"));
                candidates.Add(Path.Combine(ctx.DataDirectory, "legacy-programs", "redroom"));
            }
        }
        else if (ctx.IsSandboxActive)
        {
            string storageRoot = !string.IsNullOrWhiteSpace(ctx.Sandbox.StorageDriveRoot)
                ? ctx.Sandbox.StorageDriveRoot
                : Path.Combine(ctx.Sandbox.SandboxRoot!, "D");
            string localApp = KnownFolderPaths.GetFolderPath(Environment.SpecialFolder.LocalApplicationData, ctx.Sandbox);
            candidates.Add(Path.Combine(storageRoot, "Programs", "Redroom"));
            candidates.Add(Path.Combine(localApp, "Programs", "Redroom"));
        }
        else
        {
            string localApp = KnownFolderPaths.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            candidates.Add(Path.Combine(localApp, "Programs", "Redroom"));
            candidates.AddRange(EnumerateFixedDriveRedroomPrograms());
        }

        string normTarget = targetRoot.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
        foreach (string raw in candidates)
        {
            string fullCand = Path.GetFullPath(raw);
            if (ctx.IsSandboxActive && !SandboxEnvironmentSeam.IsPathWithinSandbox(fullCand, ctx.Sandbox))
                continue;
            if (string.Equals(fullCand.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar), normTarget, StringComparison.OrdinalIgnoreCase))
                continue;
            if (Directory.Exists(fullCand) && HasLegacyRedroomState(fullCand))
                return fullCand;
        }
        return null;
    }

    private static bool HasLegacyRedroomState(string dir) =>
        File.Exists(Path.Combine(dir, "Redroom.exe")) ||
        File.Exists(Path.Combine(dir, "Launch.bat")) ||
        File.Exists(Path.Combine(dir, "config.json")) ||
        File.Exists(Path.Combine(dir, "data", "config.json")) ||
        File.Exists(Path.Combine(dir, "data", "secrets.dpapi")) ||
        File.Exists(Path.Combine(dir, "data", "config", "settings.json"));

    private static async Task<int> CopyDirectoryMissingFilteredAsync(string sourceDir, string targetDir, CancellationToken ct)
    {
        Directory.CreateDirectory(targetDir);
        int copied = 0;
        foreach (string file in Directory.EnumerateFiles(sourceDir, "*", SearchOption.AllDirectories))
        {
            ct.ThrowIfCancellationRequested();
            string rel = Path.GetRelativePath(sourceDir, file);
            string[] segs = rel.Split(['/', '\\'], StringSplitOptions.RemoveEmptyEntries);
            if (segs.Any(s => s.Equals("cache", StringComparison.OrdinalIgnoreCase) ||
                              s.Equals("scratch", StringComparison.OrdinalIgnoreCase) ||
                              s.Equals(".staging", StringComparison.OrdinalIgnoreCase) ||
                              s.Equals("quarantine", StringComparison.OrdinalIgnoreCase) ||
                              s.Equals("_Quarantine", StringComparison.OrdinalIgnoreCase) ||
                              s.Equals("drops", StringComparison.OrdinalIgnoreCase)))
            {
                continue;
            }
            string name = Path.GetFileName(file);
            if (name.EndsWith("-shm", StringComparison.OrdinalIgnoreCase) || name.EndsWith(".tmp", StringComparison.OrdinalIgnoreCase))
                continue;

            string dest = Path.Combine(targetDir, rel);
            string? parent = Path.GetDirectoryName(dest);
            if (!string.IsNullOrEmpty(parent))
                Directory.CreateDirectory(parent);
            if (!File.Exists(dest))
            {
                await using var inFs = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.ReadWrite, 81920, useAsync: true);
                await using var outFs = new FileStream(dest, FileMode.CreateNew, FileAccess.Write, FileShare.None, 81920, useAsync: true);
                await inFs.CopyToAsync(outFs, ct).ConfigureAwait(false);
                copied++;
            }
        }
        return copied;
    }

    private static void MigrateLegacyBackupsFolder(string legacyBackupsDir, string targetBackupsDir, InstallerRuntimeContext ctx)
    {
        try
        {
            Directory.CreateDirectory(targetBackupsDir);
            foreach (string zip in Directory.EnumerateFiles(legacyBackupsDir, "*.zip", SearchOption.TopDirectoryOnly))
            {
                string dest = Path.Combine(targetBackupsDir, Path.GetFileName(zip));
                if (!File.Exists(dest))
                    File.Move(zip, dest);
            }
            Directory.Delete(legacyBackupsDir, recursive: true);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            ctx.WriteLog("WARN", $"Legacy backup migration warning: {ex.Message}");
        }
    }

    private static void PurgeStalePycache(string installDir, InstallerRuntimeContext ctx)
    {
        foreach (string sub in new[] { Path.Combine("app", "redroom"), "redroom", "scripts", "app", string.Empty })
        {
            string root = string.IsNullOrEmpty(sub) ? installDir : Path.Combine(installDir, sub);
            if (!Directory.Exists(root))
                continue;
            try
            {
                if (string.IsNullOrEmpty(sub))
                {
                    string topPyc = Path.Combine(installDir, "__pycache__");
                    if (Directory.Exists(topPyc))
                        Directory.Delete(topPyc, recursive: true);
                    continue;
                }
                foreach (string pycDir in Directory.EnumerateDirectories(root, "__pycache__", SearchOption.AllDirectories).ToList())
                    TryDeleteDirectory(pycDir, ctx);
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
            {
                ctx.WriteLog("WARN", $"Pycache purge notice in '{root}': {ex.Message}");
            }
        }
    }
}
