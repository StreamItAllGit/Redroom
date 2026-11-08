using System.Diagnostics;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;

namespace Redroom.Launcher;

public static class Program
{
    private const int AttachParentProcess = -1;

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool AttachConsole(int dwProcessId);

    private static readonly HashSet<string> OpenOptionFlags = new(StringComparer.OrdinalIgnoreCase)
    {
        "--port",
        "-p",
        "--browser",
        "--app",
        "--browser-tab",
        "--tray",
        "--no-tray",
    };

    [STAThread]
    public static int Main(string[] args)
    {
        string[] rawArgs = args ?? Array.Empty<string>();
        bool hasCliArgs = rawArgs.Length > 0 && !(rawArgs.Length == 1 && rawArgs[0].Equals("--no-pause", StringComparison.OrdinalIgnoreCase));

        if (hasCliArgs ||
            IsTruthy(Environment.GetEnvironmentVariable("REDROOM_TEST_MODE")) ||
            IsTruthy(Environment.GetEnvironmentVariable("REDROOM_HEADLESS")))
        {
            try
            {
                AttachConsole(AttachParentProcess);
            }
            catch (Exception ex)
            {
                Debug.WriteLine($"AttachConsole notice: {ex.Message}");
            }
        }

        string appRoot = ResolveInstallRoot();
        string pythonPkgRoot = Directory.Exists(Path.Combine(appRoot, "app", "redroom"))
            ? Path.Combine(appRoot, "app")
            : appRoot;

        string? dataDir = FirstNonEmpty(
            Environment.GetEnvironmentVariable("REDROOM_DATA_DIR"),
            Environment.GetEnvironmentVariable("DATA_DIR"),
            Environment.GetEnvironmentVariable("APP_HOME"));
        string? logDir = FirstNonEmpty(
            Environment.GetEnvironmentVariable("REDROOM_LOG_DIR"),
            Environment.GetEnvironmentVariable("LOG_DIR"));
        string? configPath = FirstNonEmpty(
            Environment.GetEnvironmentVariable("REDROOM_CONFIG_FILE"),
            Environment.GetEnvironmentVariable("CONFIG_FILE"));
        bool testMode = IsTruthy(Environment.GetEnvironmentVariable("REDROOM_TEST_MODE"));
        bool headless = IsTruthy(Environment.GetEnvironmentVariable("REDROOM_HEADLESS"));
        bool dryRun = false;
        bool noBrowser = false;

        var forwardedArgs = new List<string>();
        for (int i = 0; i < rawArgs.Length; i++)
        {
            string a = rawArgs[i];
            if (a.Equals("--no-pause", StringComparison.OrdinalIgnoreCase))
            {
                continue;
            }
            if (a.Equals("--no-browser", StringComparison.OrdinalIgnoreCase))
            {
                noBrowser = true;
                continue;
            }
            if (a.Equals("--data-dir", StringComparison.OrdinalIgnoreCase) && i + 1 < rawArgs.Length)
            {
                dataDir = rawArgs[++i];
                continue;
            }
            if (a.Equals("--log-dir", StringComparison.OrdinalIgnoreCase) && i + 1 < rawArgs.Length)
            {
                logDir = rawArgs[++i];
                continue;
            }
            if (a.Equals("--config", StringComparison.OrdinalIgnoreCase) && i + 1 < rawArgs.Length)
            {
                configPath = rawArgs[++i];
                continue;
            }
            if (a.Equals("--test-mode", StringComparison.OrdinalIgnoreCase))
            {
                testMode = true;
                continue;
            }
            if (a.Equals("--headless", StringComparison.OrdinalIgnoreCase))
            {
                headless = true;
                continue;
            }
            if (a.Equals("--dry-run", StringComparison.OrdinalIgnoreCase))
            {
                dryRun = true;
                forwardedArgs.Add(a);
                continue;
            }
            forwardedArgs.Add(a);
        }

        if (testMode && string.IsNullOrWhiteSpace(dataDir))
        {
            Console.Error.WriteLine("ERROR: Fail-closed sandbox violation: --test-mode requires --data-dir (or DATA_DIR / APP_HOME).");
            return 1;
        }

        bool useConsolePython = forwardedArgs.Count > 0 || testMode || headless || dryRun;
        string? pythonExe = ResolvePythonExecutable(appRoot, preferWindowless: !useConsolePython);
        if (string.IsNullOrWhiteSpace(pythonExe))
        {
            Console.Error.WriteLine("ERROR: Unable to locate a valid Python 3.12+ interpreter for Redroom.");
            return 1;
        }

        string version = Assembly.GetExecutingAssembly()
            .GetCustomAttribute<AssemblyInformationalVersionAttribute>()?.InformationalVersion ?? "1.0.0-rc.18";

        if (dryRun && forwardedArgs.All(x => x.Equals("--dry-run", StringComparison.OrdinalIgnoreCase)))
        {
            Console.WriteLine($"[Dry-Run] Redroom.exe v{version} launcher verified (Python: {pythonExe}, Root: {appRoot},PkgRoot: {pythonPkgRoot}).");
            return 0;
        }

        var cliTokens = new List<string> { "-m", "redroom.ui.cli" };
        if (noBrowser && forwardedArgs.Count == 0)
        {
            cliTokens.Add("serve");
            cliTokens.Add("--daemon");
        }
        else if (forwardedArgs.Count == 0)
        {
            cliTokens.Add("open");
        }
        else
        {
            if (OpenOptionFlags.Contains(forwardedArgs[0]))
            {
                cliTokens.Add("open");
            }
            cliTokens.AddRange(forwardedArgs);
        }

        var psi = new ProcessStartInfo
        {
            FileName = pythonExe,
            WorkingDirectory = appRoot,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = useConsolePython,
            RedirectStandardError = useConsolePython,
        };
        foreach (string token in cliTokens)
        {
            psi.ArgumentList.Add(token);
        }

        string existingPyPath = Environment.GetEnvironmentVariable("PYTHONPATH") ?? string.Empty;
        psi.Environment["PYTHONPATH"] = string.IsNullOrWhiteSpace(existingPyPath)
            ? $"{pythonPkgRoot};{appRoot}"
            : $"{pythonPkgRoot};{appRoot};{existingPyPath}";
        psi.Environment["REDROOM_INSTALL_ROOT"] = appRoot;

        if (!string.IsNullOrWhiteSpace(dataDir))
        {
            psi.Environment["REDROOM_DATA_DIR"] = Path.GetFullPath(dataDir);
        }
        if (!string.IsNullOrWhiteSpace(logDir))
        {
            psi.Environment["REDROOM_LOG_DIR"] = Path.GetFullPath(logDir);
        }
        if (!string.IsNullOrWhiteSpace(configPath))
        {
            psi.Environment["REDROOM_CONFIG_FILE"] = Path.GetFullPath(configPath);
        }
        if (testMode)
        {
            psi.Environment["REDROOM_TEST_MODE"] = "1";
        }
        if (headless)
        {
            psi.Environment["REDROOM_HEADLESS"] = "1";
        }

        try
        {
            using var proc = new Process { StartInfo = psi };
            if (useConsolePython)
            {
                proc.OutputDataReceived += (_, e) =>
                {
                    if (e.Data != null) Console.Out.WriteLine(e.Data);
                };
                proc.ErrorDataReceived += (_, e) =>
                {
                    if (e.Data != null) Console.Error.WriteLine(e.Data);
                };
            }

            if (!proc.Start())
            {
                Console.Error.WriteLine("ERROR: Failed to launch Python process for Redroom.");
                return 1;
            }

            if (useConsolePython)
            {
                proc.BeginOutputReadLine();
                proc.BeginErrorReadLine();
            }

            proc.WaitForExit();
            return proc.ExitCode;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"ERROR: Redroom launcher failed: {ex.Message}");
            return 1;
        }
    }

    private static string ResolveInstallRoot()
    {
        string? procPath = Environment.ProcessPath;
        if (!string.IsNullOrWhiteSpace(procPath))
        {
            string? dir = Path.GetDirectoryName(Path.GetFullPath(procPath));
            if (!string.IsNullOrWhiteSpace(dir))
            {
                return dir;
            }
        }
        return AppContext.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
    }

    private static string? ResolvePythonExecutable(string appRoot, bool preferWindowless)
    {
        string exeName = preferWindowless ? "pythonw.exe" : "python.exe";
        string fallbackExeName = "python.exe";

        var candidateDirs = new List<string>
        {
            Path.Combine(appRoot, "app", ".venv", "Scripts"),
            Path.Combine(appRoot, ".venv", "Scripts"),
        };

        // Support running inside <ProjectRoot>\Sandbox\app or <ProjectRoot>\Builds\v* where sibling Dev\.venv exists
        try
        {
            DirectoryInfo? parent1 = Directory.GetParent(appRoot);
            DirectoryInfo? parent2 = parent1?.Parent;
            if (parent2 != null)
            {
                string siblingDevVenv = Path.Combine(parent2.FullName, "Dev", ".venv", "Scripts");
                if (Directory.Exists(siblingDevVenv))
                {
                    candidateDirs.Add(siblingDevVenv);
                }
            }
            if (parent1 != null)
            {
                string parentDevVenv = Path.Combine(parent1.FullName, "Dev", ".venv", "Scripts");
                if (Directory.Exists(parentDevVenv))
                {
                    candidateDirs.Add(parentDevVenv);
                }
            }
        }
        catch (Exception ex)
        {
            Debug.WriteLine($"Dev venv probe notice: {ex.Message}");
        }

        candidateDirs.Add(@"C:\Python313");
        candidateDirs.Add(@"C:\Python312");

        foreach (string dir in candidateDirs)
        {
            string primary = Path.Combine(dir, exeName);
            if (File.Exists(primary))
            {
                return primary;
            }
            string fallback = Path.Combine(dir, fallbackExeName);
            if (File.Exists(fallback))
            {
                return fallback;
            }
        }

        string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? string.Empty;
        foreach (string part in pathEnv.Split(Path.PathSeparator, StringSplitOptions.RemoveEmptyEntries))
        {
            try
            {
                string trimmed = part.Trim();
                if (trimmed.Contains("WindowsApps", StringComparison.OrdinalIgnoreCase))
                {
                    continue;
                }
                string p1 = Path.Combine(trimmed, exeName);
                if (File.Exists(p1))
                {
                    return p1;
                }
                string p2 = Path.Combine(trimmed, fallbackExeName);
                if (File.Exists(p2))
                {
                    return p2;
                }
            }
            catch (Exception ex)
            {
                Debug.WriteLine($"PATH segment probe notice: {ex.Message}");
            }
        }

        return preferWindowless ? "pythonw.exe" : "python.exe";
    }

    private static string? FirstNonEmpty(params string?[] values) =>
        values.FirstOrDefault(v => !string.IsNullOrWhiteSpace(v))?.Trim();

    private static bool IsTruthy(string? val) =>
        val != null && (val.Equals("1", StringComparison.OrdinalIgnoreCase) ||
                        val.Equals("true", StringComparison.OrdinalIgnoreCase) ||
                        val.Equals("yes", StringComparison.OrdinalIgnoreCase));
}
