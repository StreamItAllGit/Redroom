// @module: Redroom.Installer.RedroomInstallerSignalHooks
// @purpose: Synchronous HTTP shutdown signaling, TCP port ownership release, CLI stop invocation, and hidden PowerShell process discovery.
// @depends-on: System, System.Collections.Generic, System.Diagnostics, System.IO, System.Net.Http, System.Net.Sockets, System.Text, Foundation.Installer
// @exports: RedroomInstallerHooks (partial process signal and port-release helpers)

using System.Diagnostics;
using System.Net.Http;
using System.Net.Sockets;
using System.Text;
using Foundation.Installer;

namespace Redroom.Installer;

internal static partial class RedroomInstallerHooks
{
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
            using var req = new HttpRequestMessage(HttpMethod.Post, $"http://127.0.0.1:{port}/api/v1/system/shutdown");
            using HttpResponseMessage resp = http.Send(req);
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
}
