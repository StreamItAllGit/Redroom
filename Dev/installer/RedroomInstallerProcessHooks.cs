// @module: Redroom.Installer.RedroomInstallerProcessHooks
// @purpose: Pre-install daemon and Redroom window enumeration and shutdown coordination.
// @depends-on: System, System.Collections.Generic, System.Diagnostics, System.IO, System.Linq, System.Runtime.InteropServices, System.Text, System.Text.Json, Foundation.Core, Foundation.Installer
// @exports: RedroomInstallerHooks (partial process shutdown helpers)

using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;
using Foundation.Core;
using Foundation.Installer;

namespace Redroom.Installer;

internal static partial class RedroomInstallerHooks
{
    private const uint WmClose = 0x0010;

    private delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);

    [DllImport("user32.dll")]
    private static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);

    [DllImport("user32.dll", CharSet = CharSet.Auto, SetLastError = true)]
    private static extern int GetWindowText(IntPtr hWnd, StringBuilder lpString, int nMaxCount);

    [DllImport("user32.dll")]
    private static extern bool PostMessage(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);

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
            discoveredPorts.Add(5180);

        foreach (string searchDir in CollectDaemonProbeDirectories(ctx, targetInstallDir))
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
                hadActiveDaemon = true;
            foreach (int browserPid in FindDedicatedBrowserProcessIds(ctx))
                discoveredPids.Add(browserPid);
            foreach (int daemonPid in FindRunningDaemonProcessIds(ctx, targetInstallDir))
                discoveredPids.Add(daemonPid);
        }

        if (suppressHost && discoveredPids.Count == 0 && pidFilesFound.Count == 0 && !hadActiveDaemon)
            return false;

        foreach (int pid in discoveredPids)
        {
            if (IsProcessRunning(pid))
                hadActiveDaemon = true;
        }

        foreach (int port in discoveredPorts)
        {
            if (SendHttpShutdownSignal(ctx, port))
                hadActiveDaemon = true;
        }

        if (hadActiveDaemon && !suppressHost)
            TryInvokeCliStop(ctx, targetInstallDir);

        if (OperatingSystem.IsWindows())
        {
            if (!suppressLiveHost && CloseRunningRedroomWindows(ctx) > 0)
                hadActiveDaemon = true;
            foreach (int browserPid in FindDedicatedBrowserProcessIds(ctx))
                discoveredPids.Add(browserPid);
            foreach (int daemonPid in FindRunningDaemonProcessIds(ctx, targetInstallDir))
                discoveredPids.Add(daemonPid);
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
                EnsurePortReleased(ctx, port);
        }

        foreach (string pidFile in pidFilesFound)
            TryDeleteFile(pidFile, ctx);

        return hadActiveDaemon;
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
                AddRoot(legacyPrograms);
            string userProfile = KnownFolderPaths.GetFolderPath(Environment.SpecialFolder.UserProfile);
            if (!string.IsNullOrWhiteSpace(userProfile))
                dirs.Add(Path.Combine(userProfile, ".mkv-episode-matcher", "cache"));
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
}
