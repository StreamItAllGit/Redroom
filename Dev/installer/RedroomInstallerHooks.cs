// @module: Redroom.Installer.RedroomInstallerHooks
// @purpose: Pre/post install hooks for legacy/external daemon shutdown, suite manifest staging, startup suppression, legacy migration, and uninstall cleanup.
// @depends-on: System, System.Collections.Generic, System.Diagnostics, System.IO, System.Linq, System.Net.Http, System.Net.Sockets, System.Runtime.InteropServices, System.Text, System.Text.Json, System.Threading, System.Threading.Tasks, Foundation.Core, Foundation.Installer
// @exports: RedroomInstallerHooks

using System.Diagnostics;
using System.Net.Http;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;
using Foundation.Core;
using Foundation.Installer;

namespace Redroom.Installer;

internal static class RedroomInstallerHooks
{
    internal const string RedroomRegistrySubKey = @"Software\StreamItAll\Redroom";
    internal const string MotherAppsRedroomSubKey = @"Software\StreamItAll\Mother\Apps\redroom";
    internal const string MotherInstallRegistrySubKey = @"Software\StreamItAll\Mother";
    internal const string AutoStartRunSubKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
    internal const string AutoStartRunValueName = "RedroomMediaEngine";
    internal const string LegacyInstallDirEnvVar = "REDROOM_LEGACY_INSTALL_DIR";
    private const uint WmClose = 0x0010;

    private delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);

    [DllImport("user32.dll")]
    private static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);

    [DllImport("user32.dll", CharSet = CharSet.Auto, SetLastError = true)]
    private static extern int GetWindowText(IntPtr hWnd, StringBuilder lpString, int nMaxCount);

    [DllImport("user32.dll")]
    private static extern bool PostMessage(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);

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

    internal static bool StopRunningRedroomDaemons(InstallerRuntimeContext ctx, string? targetInstallDir)
    {
        bool suppressHost = ctx.ShouldSuppressHostMutations;
        bool suppressLiveHost = ctx.ShouldSuppressLiveHostMutations;
        int selfPid = Environment.ProcessId;
        var discoveredPids = new HashSet<int>();
        var discoveredPorts = new HashSet<int>();
        var pidFilesFound = new List<string>();
        bool hadActiveDaemon = false;

        if (!suppressLiveHost)
        {
            discoveredPorts.Add(5180);
        }

        var searchDirs = CollectDaemonProbeDirectories(ctx, targetInstallDir);
        foreach (string searchDir in searchDirs)
        {
            if (!Directory.Exists(searchDir))
                continue;
            try
            {
                foreach (string pidFile in Directory.EnumerateFiles(searchDir, "redroom_web*.pid", SearchOption.TopDirectoryOnly))
                {
                    pidFilesFound.Add(pidFile);
                    TryReadPidAndPort(pidFile, discoveredPids, discoveredPorts, suppressLiveHost, ctx);
                }
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
            {
                ctx.WriteLog("WARN", $"PID probe warning in '{searchDir}': {ex.Message}");
            }
        }

        hadActiveDaemon |= TerminateMatchingLauncherProcesses(ctx, targetInstallDir, selfPid);

        if (OperatingSystem.IsWindows())
        {
            if (!suppressLiveHost && CloseRunningRedroomWindows(ctx) > 0)
            {
                hadActiveDaemon = true;
            }
            foreach (int browserPid in FindDedicatedBrowserProcessIds(ctx))
            {
                discoveredPids.Add(browserPid);
            }
            foreach (int daemonPid in FindRunningDaemonProcessIds(ctx, targetInstallDir))
            {
                discoveredPids.Add(daemonPid);
            }
        }

        if (suppressHost && discoveredPids.Count == 0 && pidFilesFound.Count == 0 && !hadActiveDaemon)
        {
            return false;
        }

        foreach (int pid in discoveredPids)
        {
            if (IsProcessRunning(pid))
            {
                hadActiveDaemon = true;
            }
        }

        foreach (int port in discoveredPorts)
        {
            if (SendHttpShutdownSignal(ctx, port))
            {
                hadActiveDaemon = true;
            }
        }

        if (hadActiveDaemon && !suppressHost)
        {
            TryInvokeCliStop(ctx, targetInstallDir);
        }

        if (OperatingSystem.IsWindows())
        {
            if (!suppressLiveHost && CloseRunningRedroomWindows(ctx) > 0)
            {
                hadActiveDaemon = true;
            }
            foreach (int browserPid in FindDedicatedBrowserProcessIds(ctx))
            {
                discoveredPids.Add(browserPid);
            }
            foreach (int daemonPid in FindRunningDaemonProcessIds(ctx, targetInstallDir))
            {
                discoveredPids.Add(daemonPid);
            }
        }

        foreach (int pid in discoveredPids)
        {
            if (pid <= 0 || pid == selfPid)
                continue;
            try
            {
                using Process proc = Process.GetProcessById(pid);
                if (!proc.HasExited)
                {
                    hadActiveDaemon = true;
                    ctx.WriteLog("INFO", $"Terminating running Redroom daemon process tree (PID {pid})...");
                    proc.Kill(entireProcessTree: true);
                    proc.WaitForExit(3000);
                }
            }
            catch (Exception ex) when (ex is ArgumentException or InvalidOperationException or System.ComponentModel.Win32Exception)
            {
                ctx.WriteLog("INFO", $"Daemon PID {pid} already exited: {ex.Message}");
            }
        }

        if (!suppressLiveHost)
        {
            foreach (int port in discoveredPorts)
            {
                EnsurePortReleased(ctx, port);
            }
        }

        foreach (string pidFile in pidFilesFound)
        {
            TryDeleteFile(pidFile, ctx);
        }

        return hadActiveDaemon;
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
        {
            copied += await CopyDirectoryMissingFilteredAsync(srcDataDir, targetDataDir, ct).ConfigureAwait(false);
        }

        string srcLogsDir = Path.Combine(validatedSource, "logs");
        if (Directory.Exists(srcLogsDir))
        {
            copied += await CopyDirectoryMissingFilteredAsync(srcLogsDir, targetLogsDir, ct).ConfigureAwait(false);
        }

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

    private static List<string> CollectDaemonProbeDirectories(InstallerRuntimeContext ctx, string? targetInstallDir)
    {
        var dirs = new List<string>();
        void AddRoot(string? root)
        {
            if (string.IsNullOrWhiteSpace(root))
                return;
            string full = Path.GetFullPath(root);
            dirs.Add(Path.Combine(full, "data", "cache"));
            dirs.Add(Path.Combine(full, "data"));
            dirs.Add(Path.Combine(full, "cache"));
            dirs.Add(full);
        }

        AddRoot(targetInstallDir);
        if (!string.IsNullOrWhiteSpace(ctx.DataDirectory))
        {
            dirs.Add(Path.Combine(ctx.DataDirectory, "cache"));
            dirs.Add(ctx.DataDirectory);
        }

        if (ctx.IsSandboxActive)
        {
            string storageRoot = !string.IsNullOrWhiteSpace(ctx.Sandbox.StorageDriveRoot)
                ? ctx.Sandbox.StorageDriveRoot
                : Path.Combine(ctx.Sandbox.SandboxRoot!, "D");
            string localApp = KnownFolderPaths.GetFolderPath(Environment.SpecialFolder.LocalApplicationData, ctx.Sandbox);
            AddRoot(Path.Combine(storageRoot, "Programs", "Redroom"));
            AddRoot(Path.Combine(localApp, "Programs", "Redroom"));
            AddRoot(Path.Combine(localApp, "Programs", "StreamItAll", "Mother", "Redroom"));
        }
        else if (!ctx.ShouldSuppressLiveHostMutations)
        {
            string localApp = KnownFolderPaths.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            AddRoot(Path.Combine(localApp, "Programs", "Redroom"));
            AddRoot(Path.Combine(localApp, "Programs", "StreamItAll", "Mother", "Redroom"));
            foreach (string legacyPrograms in EnumerateFixedDriveRedroomPrograms())
            {
                AddRoot(legacyPrograms);
            }
            string userProfile = KnownFolderPaths.GetFolderPath(Environment.SpecialFolder.UserProfile);
            if (!string.IsNullOrWhiteSpace(userProfile))
            {
                dirs.Add(Path.Combine(userProfile, ".mkv-episode-matcher", "cache"));
            }
        }

        return dirs.Distinct(StringComparer.OrdinalIgnoreCase).ToList();
    }

    private static IEnumerable<string> EnumerateFixedDriveRedroomPrograms()
    {
        var found = new List<string>();
        try
        {
            foreach (DriveInfo drive in DriveInfo.GetDrives())
            {
                if (drive.IsReady && drive.DriveType == DriveType.Fixed)
                {
                    string candidate = Path.Combine(drive.RootDirectory.FullName, "Programs", "Redroom");
                    if (Directory.Exists(candidate))
                        found.Add(candidate);
                }
            }
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            Debug.WriteLine($"Fixed drive enumeration notice: {ex.Message}");
        }
        return found;
    }

    private static void TryReadPidAndPort(
        string pidFile,
        HashSet<int> discoveredPids,
        HashSet<int> discoveredPorts,
        bool suppressLiveHost,
        InstallerRuntimeContext ctx)
    {
        try
        {
            using JsonDocument doc = JsonDocument.Parse(File.ReadAllText(pidFile, Encoding.UTF8));
            if (doc.RootElement.TryGetProperty("pid", out JsonElement pidProp) && pidProp.TryGetInt32(out int pid) && pid > 0)
                discoveredPids.Add(pid);
            if (doc.RootElement.TryGetProperty("port", out JsonElement portProp) && portProp.TryGetInt32(out int port) && port > 0)
            {
                if (!suppressLiveHost || port != 5180)
                    discoveredPorts.Add(port);
            }
        }
        catch (Exception ex) when (ex is IOException or JsonException or UnauthorizedAccessException)
        {
            ctx.WriteLog("WARN", $"Could not parse PID file '{pidFile}': {ex.Message}");
        }
    }

    private static bool TerminateMatchingLauncherProcesses(InstallerRuntimeContext ctx, string? targetInstallDir, int selfPid)
    {
        bool stopped = false;
        var allowedPrefixes = new List<string>();
        if (!string.IsNullOrWhiteSpace(targetInstallDir))
            allowedPrefixes.Add(EnsureTrailingSep(Path.GetFullPath(targetInstallDir)));
        if (ctx.IsSandboxActive && !string.IsNullOrWhiteSpace(ctx.Sandbox.SandboxRoot))
            allowedPrefixes.Add(EnsureTrailingSep(Path.GetFullPath(ctx.Sandbox.SandboxRoot)));

        try
        {
            foreach (Process proc in Process.GetProcessesByName("Redroom"))
            {
                using (proc)
                {
                    if (proc.Id <= 0 || proc.Id == selfPid)
                        continue;
                    try
                    {
                        if (ctx.ShouldSuppressLiveHostMutations)
                        {
                            string? modPath = proc.MainModule?.FileName;
                            if (string.IsNullOrWhiteSpace(modPath) ||
                                !allowedPrefixes.Any(prefix => modPath.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)))
                            {
                                continue;
                            }
                        }

                        if (!proc.HasExited)
                        {
                            stopped = true;
                            ctx.WriteLog("INFO", $"Stopping running Redroom.exe process tree (PID {proc.Id})...");
                            proc.Kill(entireProcessTree: true);
                            proc.WaitForExit(3000);
                        }
                    }
                    catch (Exception ex) when (ex is InvalidOperationException or System.ComponentModel.Win32Exception or NotSupportedException)
                    {
                        ctx.WriteLog("INFO", $"Redroom.exe inspect/stop notice for PID {proc.Id}: {ex.Message}");
                    }
                }
            }
        }
        catch (Exception ex) when (ex is InvalidOperationException or System.ComponentModel.Win32Exception)
        {
            ctx.WriteLog("WARN", $"Process enumeration notice for Redroom.exe: {ex.Message}");
        }

        return stopped;
    }

    private static List<int> FindRunningDaemonProcessIds(InstallerRuntimeContext ctx, string? targetInstallDir)
    {
        var pids = new List<int>();
        var protectedHostPids = new HashSet<int>();
        string normTarget = string.IsNullOrWhiteSpace(targetInstallDir) ? string.Empty : Path.GetFullPath(targetInstallDir);
        string sandboxRoot = ctx.IsSandboxActive && !string.IsNullOrWhiteSpace(ctx.Sandbox.SandboxRoot)
            ? Path.GetFullPath(ctx.Sandbox.SandboxRoot)
            : string.Empty;

        if (ctx.ShouldSuppressHostMutations)
        {
            string userProfile = KnownFolderPaths.GetFolderPath(Environment.SpecialFolder.UserProfile);
            foreach (string pf in new[] { "redroom_web.pid", "redroom_web_5180.pid" })
            {
                string fullPf = Path.Combine(userProfile, ".mkv-episode-matcher", "cache", pf);
                if (!File.Exists(fullPf))
                    continue;
                try
                {
                    using JsonDocument doc = JsonDocument.Parse(File.ReadAllText(fullPf, Encoding.UTF8));
                    if (doc.RootElement.TryGetProperty("pid", out JsonElement pEl) && pEl.TryGetInt32(out int hostPid) && hostPid > 0)
                        protectedHostPids.Add(hostPid);
                }
                catch (Exception ex) when (ex is IOException or JsonException)
                {
                    Debug.WriteLine($"Host PID inspect notice: {ex.Message}");
                }
            }
        }

        const string psScript =
            "$items = @(Get-CimInstance Win32_Process -Filter \"Name LIKE 'python%'\" | " +
            "Where-Object { $_.CommandLine -match 'redroom' -and $_.CommandLine -notmatch 'unittest' -and $_.CommandLine -notmatch 'pytest' } | " +
            "ForEach-Object { [PSCustomObject]@{ Pid = [int]$_.ProcessId; Cmd = [string]$_.CommandLine; Exe = [string]$_.ExecutablePath } }); " +
            "if ($items.Count -gt 0) { ConvertTo-Json -InputObject $items -Compress }";

        string output = RunHiddenPowerShell(psScript, ctx);
        if (string.IsNullOrWhiteSpace(output))
            return pids;

        try
        {
            using JsonDocument doc = JsonDocument.Parse(output);
            IEnumerable<JsonElement> rows = doc.RootElement.ValueKind == JsonValueKind.Array
                ? doc.RootElement.EnumerateArray()
                : [doc.RootElement];
            foreach (JsonElement row in rows)
            {
                int pid = row.TryGetProperty("Pid", out JsonElement pidEl) && pidEl.TryGetInt32(out int pVal) ? pVal : 0;
                if (pid <= 0 || pid == Environment.ProcessId || protectedHostPids.Contains(pid))
                    continue;

                if (ctx.ShouldSuppressLiveHostMutations)
                {
                    string cmd = row.TryGetProperty("Cmd", out JsonElement cmdEl) ? (cmdEl.GetString() ?? string.Empty) : string.Empty;
                    string exe = row.TryGetProperty("Exe", out JsonElement exeEl) ? (exeEl.GetString() ?? string.Empty) : string.Empty;
                    if (ctx.ShouldSuppressHostMutations && cmd.Contains("5180", StringComparison.OrdinalIgnoreCase))
                        continue;

                    bool inScope = (!string.IsNullOrEmpty(normTarget) &&
                                    (cmd.Contains(normTarget, StringComparison.OrdinalIgnoreCase) ||
                                     exe.StartsWith(EnsureTrailingSep(normTarget), StringComparison.OrdinalIgnoreCase))) ||
                                   (!string.IsNullOrEmpty(sandboxRoot) &&
                                    (cmd.Contains(sandboxRoot, StringComparison.OrdinalIgnoreCase) ||
                                     exe.StartsWith(EnsureTrailingSep(sandboxRoot), StringComparison.OrdinalIgnoreCase)));
                    if (!inScope)
                        continue;
                }

                pids.Add(pid);
            }
        }
        catch (JsonException ex)
        {
            ctx.WriteLog("WARN", $"Daemon process scan parse notice: {ex.Message}");
        }

        return pids;
    }

    private static int CloseRunningRedroomWindows(InstallerRuntimeContext ctx)
    {
        int closedCount = 0;
        try
        {
            EnumWindows((hWnd, lParam) =>
            {
                _ = lParam;
                var sb = new StringBuilder(512);
                if (GetWindowText(hWnd, sb, sb.Capacity) > 0)
                {
                    string title = sb.ToString();
                    bool isRedroomUi = title.Contains("Redroom — Autonomous Media Processing Engine", StringComparison.OrdinalIgnoreCase) ||
                                       (title.StartsWith("Redroom", StringComparison.OrdinalIgnoreCase) &&
                                        !title.Contains("Setup", StringComparison.OrdinalIgnoreCase) &&
                                        !title.Contains("Uninstall", StringComparison.OrdinalIgnoreCase) &&
                                        !title.Contains("Visual Studio", StringComparison.OrdinalIgnoreCase) &&
                                        !title.Contains("Code", StringComparison.OrdinalIgnoreCase));
                    if (isRedroomUi)
                    {
                        ctx.WriteLog("INFO", $"Sending WM_CLOSE to Redroom desktop window: '{title}'...");
                        _ = PostMessage(hWnd, WmClose, IntPtr.Zero, IntPtr.Zero);
                        closedCount++;
                    }
                }
                return true;
            }, IntPtr.Zero);
        }
        catch (Exception ex) when (ex is InvalidOperationException or System.ComponentModel.Win32Exception)
        {
            ctx.WriteLog("WARN", $"EnumWindows cleanup notice: {ex.Message}");
        }
        return closedCount;
    }

    private static List<int> FindDedicatedBrowserProcessIds(InstallerRuntimeContext ctx)
    {
        var pids = new List<int>();
        if (ctx.ShouldSuppressLiveHostMutations || !OperatingSystem.IsWindows())
            return pids;

        const string psScript =
            "Get-CimInstance Win32_Process | Where-Object { ($_.Name -like 'msedge*' -or $_.Name -like 'chrome*') -and $_.CommandLine -match '--app=' -and ($_.CommandLine -match '5180' -or $_.CommandLine -match 'redroom') } | Select-Object -ExpandProperty ProcessId";
        string output = RunHiddenPowerShell(psScript, ctx);
        foreach (string line in output.Split(['\r', '\n'], StringSplitOptions.RemoveEmptyEntries))
        {
            if (int.TryParse(line.Trim(), out int pid) && pid > 0)
                pids.Add(pid);
        }
        return pids;
    }

    private static void EnsurePortReleased(InstallerRuntimeContext ctx, int port)
    {
        if (ctx.ShouldSuppressLiveHostMutations || !OperatingSystem.IsWindows() || port <= 0)
            return;

        bool isBound = false;
        try
        {
            using var tcp = new TcpClient();
            IAsyncResult ar = tcp.BeginConnect("127.0.0.1", port, null, null);
            if (ar.AsyncWaitHandle.WaitOne(TimeSpan.FromMilliseconds(500)) && tcp.Connected)
            {
                isBound = true;
                tcp.EndConnect(ar);
            }
        }
        catch (Exception ex) when (ex is SocketException or ObjectDisposedException)
        {
            isBound = false;
        }

        if (!isBound)
            return;

        ctx.WriteLog("WARN", $"Port {port} is still bound; terminating owning process...");
        string psScript = $"Get-NetTCPConnection -LocalPort {port} -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess";
        string output = RunHiddenPowerShell(psScript, ctx);
        foreach (string line in output.Split(['\r', '\n'], StringSplitOptions.RemoveEmptyEntries))
        {
            if (!int.TryParse(line.Trim(), out int pid) || pid <= 0 || pid == Environment.ProcessId)
                continue;
            try
            {
                using Process boundProc = Process.GetProcessById(pid);
                if (!boundProc.HasExited)
                {
                    ctx.WriteLog("INFO", $"Force-killing process {boundProc.ProcessName} (PID {pid}) holding port {port}...");
                    boundProc.Kill(entireProcessTree: true);
                    boundProc.WaitForExit(3000);
                }
            }
            catch (Exception ex) when (ex is ArgumentException or InvalidOperationException or System.ComponentModel.Win32Exception)
            {
                ctx.WriteLog("WARN", $"Port {port} owner kill notice (PID {pid}): {ex.Message}");
            }
        }
    }

    private static bool SendHttpShutdownSignal(InstallerRuntimeContext ctx, int port)
    {
        try
        {
            using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(2) };
            using HttpResponseMessage resp = http.PostAsync($"http://127.0.0.1:{port}/api/v1/system/shutdown", null).GetAwaiter().GetResult();
            if (resp.IsSuccessStatusCode)
            {
                ctx.WriteLog("INFO", $"Sent HTTP shutdown signal to Redroom daemon on port :{port}.");
                return true;
            }
        }
        catch (Exception ex) when (ex is HttpRequestException or TaskCanceledException or InvalidOperationException)
        {
            Debug.WriteLine($"HTTP shutdown probe notice on :{port}: {ex.Message}");
        }
        return false;
    }

    private static void TryInvokeCliStop(InstallerRuntimeContext ctx, string? targetInstallDir)
    {
        if (string.IsNullOrWhiteSpace(targetInstallDir) || !Directory.Exists(targetInstallDir))
            return;
        string? pyExe = ResolveInstalledPython(targetInstallDir);
        if (string.IsNullOrWhiteSpace(pyExe))
            return;

        try
        {
            string workDir = Directory.Exists(Path.Combine(targetInstallDir, "app", "redroom"))
                ? Path.Combine(targetInstallDir, "app")
                : targetInstallDir;
            var psi = new ProcessStartInfo(pyExe)
            {
                WorkingDirectory = workDir,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true
            };
            psi.ArgumentList.Add("-m");
            psi.ArgumentList.Add("redroom.ui.cli");
            psi.ArgumentList.Add("stop");
            psi.Environment["PYTHONPATH"] = workDir;
            using Process? p = Process.Start(psi);
            if (p is not null)
            {
                p.OutputDataReceived += (_, _) => { };
                p.ErrorDataReceived += (_, _) => { };
                p.BeginOutputReadLine();
                p.BeginErrorReadLine();
                p.WaitForExit(5000);
            }
        }
        catch (Exception ex) when (ex is InvalidOperationException or System.ComponentModel.Win32Exception or IOException)
        {
            ctx.WriteLog("WARN", $"CLI stop notice: {ex.Message}");
        }
    }

    private static string? ResolveInstalledPython(string installDir)
    {
        foreach (string cand in new[]
        {
            Path.Combine(installDir, "app", "python", "python.exe"),
            Path.Combine(installDir, "app", ".venv", "Scripts", "python.exe"),
            Path.Combine(installDir, ".venv", "Scripts", "python.exe")
        })
        {
            if (File.Exists(cand))
                return cand;
        }
        return null;
    }

    private static string RunHiddenPowerShell(string script, InstallerRuntimeContext ctx)
    {
        var sb = new StringBuilder();
        try
        {
            string encoded = Convert.ToBase64String(Encoding.Unicode.GetBytes(script));
            var psi = new ProcessStartInfo("powershell")
            {
                Arguments = $"-NoProfile -NonInteractive -EncodedCommand {encoded}",
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true
            };
            using Process? proc = Process.Start(psi);
            if (proc is null)
                return string.Empty;

            proc.OutputDataReceived += (_, e) =>
            {
                if (!string.IsNullOrEmpty(e.Data))
                {
                    lock (sb) { sb.AppendLine(e.Data); }
                }
            };
            proc.ErrorDataReceived += (_, _) => { };
            proc.BeginOutputReadLine();
            proc.BeginErrorReadLine();
            if (!proc.WaitForExit(5000))
            {
                try { proc.Kill(entireProcessTree: true); }
                catch (Exception kEx) { Debug.WriteLine($"PowerShell kill notice: {kEx.Message}"); }
            }
            else
            {
                proc.WaitForExit();
            }
        }
        catch (Exception ex) when (ex is InvalidOperationException or System.ComponentModel.Win32Exception or IOException)
        {
            ctx.WriteLog("WARN", $"PowerShell process helper notice: {ex.Message}");
        }

        lock (sb) { return sb.ToString().Trim(); }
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
        {
            targets.Add(Path.Combine(suiteDir, "Mother", "manifests", "redroom.manifest.json"));
        }

        if (endsInMother)
        {
            targets.Add(Path.Combine(suiteDir, "manifests", "redroom.manifest.json"));
            if (Directory.Exists(Path.Combine(suiteDir, "data")))
                targets.Add(Path.Combine(suiteDir, "data", "manifests", "redroom.manifest.json"));
        }

        string nestedMotherData = Path.Combine(suiteDir, "Mother", "data");
        if (Directory.Exists(nestedMotherData))
        {
            targets.Add(Path.Combine(nestedMotherData, "manifests", "redroom.manifest.json"));
        }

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
                {
                    TryDeleteDirectory(pycDir, ctx);
                }
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
            {
                ctx.WriteLog("WARN", $"Pycache purge notice in '{root}': {ex.Message}");
            }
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

    private static bool IsProcessRunning(int pid)
    {
        try
        {
            using Process p = Process.GetProcessById(pid);
            return !p.HasExited;
        }
        catch (ArgumentException)
        {
            return false;
        }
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
