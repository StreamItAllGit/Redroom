// @module: Redroom.Launcher.Program
// @purpose: Thin root launcher delegating arg normalization, wait semantics, sandbox containment, and Release automation fail-closed gates to Foundation.Launcher + bundled Python 3.13.
// @depends-on: System, System.Collections.Concurrent, System.Diagnostics, System.IO, System.IO.Compression, System.Linq, System.Reflection, System.Runtime.CompilerServices, System.Runtime.InteropServices, System.Runtime.Loader, Foundation.Core, Foundation.Launcher
// @exports: Program

using System.Collections.Concurrent;
using System.Diagnostics;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Runtime.Loader;
using Foundation.Core;
using Foundation.Launcher;

namespace Redroom.Launcher;

public static class Program
{
    private const int AttachParentProcess = -1;

    private static readonly ConcurrentDictionary<string, Assembly> LoadedFoundationAssemblies =
        new(StringComparer.OrdinalIgnoreCase);

    static Program()
    {
        AssemblyLoadContext.Default.Resolving += (_, name) => LoadEmbeddedFoundationAssembly(name.Name);
        AppDomain.CurrentDomain.AssemblyResolve += (_, e) => LoadEmbeddedFoundationAssembly(new AssemblyName(e.Name).Name);
    }

    private static Assembly? LoadEmbeddedFoundationAssembly(string? asmName)
    {
        if (asmName is not ("Foundation.Core" or "Foundation.Launcher"))
            return null;

        return LoadedFoundationAssemblies.GetOrAdd(asmName, static key =>
        {
            Assembly self = typeof(Program).Assembly;
            foreach (string gzCandidate in new[] { $"{key}.dll.gz", $"Redroom.Launcher.Embedded.{key}.dll.gz" })
            {
                using Stream? gzStream = self.GetManifestResourceStream(gzCandidate);
                if (gzStream is null) continue;
                using var decompressor = new GZipStream(gzStream, CompressionMode.Decompress);
                using var ms = new MemoryStream();
                decompressor.CopyTo(ms);
                ms.Position = 0;
                return AssemblyLoadContext.Default.LoadFromStream(ms);
            }

            foreach (string rawCandidate in new[] { $"{key}.dll", $"Redroom.Launcher.Embedded.{key}.dll" })
            {
                using Stream? rawStream = self.GetManifestResourceStream(rawCandidate);
                if (rawStream is null) continue;
                using var ms = new MemoryStream();
                rawStream.CopyTo(ms);
                ms.Position = 0;
                return AssemblyLoadContext.Default.LoadFromStream(ms);
            }

            string baseDir = AppContext.BaseDirectory;
            foreach (string probe in new[]
            {
                Path.Combine(baseDir, "app", "lib", $"{key}.dll"),
                Path.Combine(baseDir, "lib", $"{key}.dll"),
                Path.Combine(baseDir, $"{key}.dll"),
            })
            {
                if (File.Exists(probe))
                    return AssemblyLoadContext.Default.LoadFromAssemblyPath(Path.GetFullPath(probe));
            }

            throw new FileNotFoundException($"Missing Foundation assembly resource '{key}'.");
        });
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool AttachConsole(int dwProcessId);

    [STAThread]
    public static int Main(string[] args)
    {
        string[] rawArgs = args ?? Array.Empty<string>();
        bool hasCliArgs = rawArgs.Length > 0 &&
                          !(rawArgs.Length == 1 && rawArgs[0].Equals("--no-pause", StringComparison.OrdinalIgnoreCase));

        if ((hasCliArgs ||
             IsTruthy(Environment.GetEnvironmentVariable("APP_ISOLATED_TEST")) ||
             IsTruthy(Environment.GetEnvironmentVariable("REDROOM_TRAY_ONLY"))) &&
            OperatingSystem.IsWindows())
        {
            try
            {
                if (!Console.IsOutputRedirected && !Console.IsErrorRedirected)
                    _ = AttachConsole(AttachParentProcess);
            }
            catch (Exception ex)
            {
                Debug.WriteLine($"AttachConsole notice: {ex.Message}");
            }
        }

#if !DEBUG && !REDROOM_TEST_AUTOMATION
        if (HasFlag(rawArgs, "--automation-port"))
        {
            Console.Error.WriteLine("ERROR: --automation-port is disabled in Release builds (fail-closed ExitCode=2).");
            return 2;
        }
#endif

        return LauncherBridge.RunCore(rawArgs);
    }

    private static bool HasFlag(string[] args, string flagName)
    {
        string prefix = flagName + "=";
        foreach (string arg in args)
        {
            if (arg.Equals(flagName, StringComparison.OrdinalIgnoreCase) ||
                arg.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
            {
                return true;
            }
        }
        return false;
    }

    internal static bool IsTruthy(string? val) =>
        val != null && (val.Equals("1", StringComparison.OrdinalIgnoreCase) ||
                        val.Equals("true", StringComparison.OrdinalIgnoreCase) ||
                        val.Equals("yes", StringComparison.OrdinalIgnoreCase));
}

internal static class LauncherBridge
{
    private const string DefaultFallbackVersion = "0.3.0-alpha.1";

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

    private static readonly HashSet<string> SuiteManagedFlags = new(StringComparer.OrdinalIgnoreCase)
    {
        "--managed-by-suite",
        "--managed-by-mother",
        "--suite-id",
        "--bind",
        "--automation-port",
        "--automation-token",
    };

    private static RootLauncherOptions CreateLauncherOptions() => new(
        ExtraSyncWaitFlags: new[]
        {
            "--tray-only",
            "--foreground",
            "--managed-by-suite",
            "--managed-by-mother",
            "--automation-port",
            "serve",
            "open",
            "stop",
            "restart",
            "status",
            "scan",
            "stage",
            "promote",
            "split",
            "watch",
            "clean",
            "install-shortcuts",
            "multipart-normalize",
            "multipart-merge",
        },
        ExtraValueOptions: new[]
        {
            "--suite-id",
            "--bind",
            "--host",
            "--source",
            "--scratch",
            "--priority",
            "--ai-mode",
            "--chapters",
            "--max-files",
        },
        ExtraPathValueOptions: new[]
        {
            "--source",
            "--scratch",
        });

    [MethodImpl(MethodImplOptions.NoInlining)]
    internal static int RunCore(string[] rawArgs)
    {
        try
        {
            SandboxResolution sandbox = SandboxEnvironmentSeam.ResolveCurrent();
            bool isolatedTest = Program.IsTruthy(Environment.GetEnvironmentVariable("APP_ISOLATED_TEST"));
            bool isSandboxActive = sandbox.IsSandboxActive && !isolatedTest;
            if (isSandboxActive)
                SandboxEnvironmentSeam.ValidateResolution(sandbox);

            string appRoot = ResolveInstallRoot();
            string callerCwd = Environment.CurrentDirectory;
            RootLauncherOptions launcherOptions = CreateLauncherOptions();
            string[] normalizedArgs = RootLauncherHost.NormalizeRelativePathArgs(rawArgs, callerCwd, launcherOptions);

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
            bool trayOnly = Program.IsTruthy(Environment.GetEnvironmentVariable("REDROOM_TRAY_ONLY"));
            bool dryRun = false;
            bool noBrowser = false;

            var forwardedArgs = new List<string>();
            for (int i = 0; i < normalizedArgs.Length; i++)
            {
                string a = normalizedArgs[i];
                if (a.Equals("--no-pause", StringComparison.OrdinalIgnoreCase))
                    continue;

                if (a.Equals("--no-browser", StringComparison.OrdinalIgnoreCase))
                {
                    noBrowser = true;
                    continue;
                }

                if (TryExtractOptionValue(normalizedArgs, ref i, "--data-dir", out string? parsedDataDir))
                {
                    dataDir = parsedDataDir;
                    continue;
                }

                if (TryExtractOptionValue(normalizedArgs, ref i, "--log-dir", out string? parsedLogDir))
                {
                    logDir = parsedLogDir;
                    continue;
                }

                if (TryExtractOptionValue(normalizedArgs, ref i, "--config", out string? parsedConfig))
                {
                    configPath = parsedConfig;
                    continue;
                }

                if (a.Equals("--tray-only", StringComparison.OrdinalIgnoreCase))
                {
                    trayOnly = true;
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

            if (isSandboxActive)
            {
                if (!string.IsNullOrWhiteSpace(dataDir))
                    dataDir = SandboxEnvironmentSeam.AssertSandboxPathIfActive(dataDir, sandbox);
                if (!string.IsNullOrWhiteSpace(logDir))
                    logDir = SandboxEnvironmentSeam.AssertSandboxPathIfActive(logDir, sandbox);
                if (!string.IsNullOrWhiteSpace(configPath))
                    configPath = SandboxEnvironmentSeam.AssertSandboxPathIfActive(configPath, sandbox);
            }

            if (isolatedTest && string.IsNullOrWhiteSpace(dataDir))
            {
                Console.Error.WriteLine(
                    "ERROR: Fail-closed isolated test violation: APP_ISOLATED_TEST=1 requires --data-dir (or DATA_DIR / APP_HOME).");
                return 1;
            }

            bool waitForChild = RootLauncherHost.ShouldWaitForChild(normalizedArgs, launcherOptions) ||
                                isolatedTest ||
                                trayOnly ||
                                dryRun;

            string? pythonExe = ResolvePythonExecutable(appRoot, preferWindowless: !waitForChild);
            if (string.IsNullOrWhiteSpace(pythonExe))
            {
                Console.Error.WriteLine(
                    "ERROR: Unable to locate bundled app\\python\\python.exe or a valid dev virtual environment for Redroom.");
                return 1;
            }

            string version = Assembly.GetExecutingAssembly()
                .GetCustomAttribute<AssemblyInformationalVersionAttribute>()?.InformationalVersion ?? DefaultFallbackVersion;

            string pythonPkgRoot = Directory.Exists(Path.Combine(appRoot, "app", "redroom"))
                ? Path.Combine(appRoot, "app")
                : appRoot;

            if (dryRun && forwardedArgs.All(x => x.Equals("--dry-run", StringComparison.OrdinalIgnoreCase)))
            {
                Console.WriteLine(
                    $"[Dry-Run] Redroom.exe v{version} launcher verified (Python: {pythonExe}, Root: {appRoot}, PkgRoot: {pythonPkgRoot}).");
                return 0;
            }

            var cliTokens = new List<string> { "-m", "redroom.ui.cli" };
            if (trayOnly)
                cliTokens.Add("--tray-only");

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
                bool hasSuiteFlag = forwardedArgs.Any(IsSuiteManagedToken);
                if (!hasSuiteFlag && OpenOptionFlags.Contains(forwardedArgs[0]))
                    cliTokens.Add("open");
                cliTokens.AddRange(forwardedArgs);
            }

            var psi = new ProcessStartInfo
            {
                FileName = pythonExe,
                WorkingDirectory = appRoot,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = waitForChild,
                RedirectStandardError = waitForChild,
            };
            foreach (string token in cliTokens)
                psi.ArgumentList.Add(token);

            string libRoot = Directory.Exists(Path.Combine(pythonPkgRoot, "lib"))
                ? Path.Combine(pythonPkgRoot, "lib")
                : Path.Combine(appRoot, "lib");
            string existingPyPath = Environment.GetEnvironmentVariable("PYTHONPATH") ?? string.Empty;
            var pyPathParts = new List<string> { pythonPkgRoot };
            if (Directory.Exists(libRoot))
                pyPathParts.Add(libRoot);
            if (!string.Equals(pythonPkgRoot, appRoot, StringComparison.OrdinalIgnoreCase))
                pyPathParts.Add(appRoot);
            if (!string.IsNullOrWhiteSpace(existingPyPath))
                pyPathParts.Add(existingPyPath);

            psi.Environment["PYTHONPATH"] = string.Join(";", pyPathParts);
            psi.Environment["REDROOM_INSTALL_ROOT"] = appRoot;
            psi.Environment["PYTHONUTF8"] = "1";
            psi.Environment["PYTHONIOENCODING"] = "utf-8";

            if (!string.IsNullOrWhiteSpace(dataDir))
                psi.Environment["REDROOM_DATA_DIR"] = Path.GetFullPath(dataDir);
            if (!string.IsNullOrWhiteSpace(logDir))
                psi.Environment["REDROOM_LOG_DIR"] = Path.GetFullPath(logDir);
            if (!string.IsNullOrWhiteSpace(configPath))
                psi.Environment["REDROOM_CONFIG_FILE"] = Path.GetFullPath(configPath);
            if (isolatedTest)
                psi.Environment["APP_ISOLATED_TEST"] = "1";
            if (trayOnly)
                psi.Environment["REDROOM_TRAY_ONLY"] = "1";

            using var proc = new Process { StartInfo = psi };
            if (waitForChild)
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

            if (waitForChild)
            {
                proc.BeginOutputReadLine();
                proc.BeginErrorReadLine();
                proc.WaitForExit();
                return proc.ExitCode;
            }

            return 0;
        }
        catch (Exception ex) when (SandboxEnvironmentSeam.IsContainmentViolation(ex))
        {
            Console.Error.WriteLine($"ERROR: {ex.Message}");
            return SandboxEnvironmentSeam.ContainmentExitCode;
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
                return dir;
        }

        return AppContext.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
    }

    private static string? ResolvePythonExecutable(string appRoot, bool preferWindowless)
    {
        string exeName = preferWindowless ? "pythonw.exe" : "python.exe";
        const string fallbackExeName = "python.exe";

        var candidateDirs = new List<string>
        {
            Path.Combine(appRoot, "app", "python"),
            Path.Combine(appRoot, "app", ".venv", "Scripts"),
        };

        if (IsDevSourceTreeContext(appRoot, out string? devSourceDir) && !string.IsNullOrWhiteSpace(devSourceDir))
        {
            candidateDirs.Add(Path.Combine(devSourceDir, ".venv", "Scripts"));
            candidateDirs.Add(Path.Combine(appRoot, ".venv", "Scripts"));
        }

        foreach (string dir in candidateDirs)
        {
            string primary = Path.Combine(dir, exeName);
            if (File.Exists(primary))
                return primary;

            string fallback = Path.Combine(dir, fallbackExeName);
            if (File.Exists(fallback))
                return fallback;
        }

        // Only allow host PATH lookup when running inside a local dev source tree without bundled Python.
        if (devSourceDir != null)
        {
            string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? string.Empty;
            foreach (string part in pathEnv.Split(Path.PathSeparator, StringSplitOptions.RemoveEmptyEntries))
            {
                try
                {
                    string trimmed = part.Trim();
                    if (trimmed.Contains("WindowsApps", StringComparison.OrdinalIgnoreCase))
                        continue;

                    string p1 = Path.Combine(trimmed, exeName);
                    if (File.Exists(p1))
                        return p1;

                    string p2 = Path.Combine(trimmed, fallbackExeName);
                    if (File.Exists(p2))
                        return p2;
                }
                catch (Exception ex)
                {
                    Debug.WriteLine($"PATH segment probe notice: {ex.Message}");
                }
            }
        }

        return null;
    }

    private static bool IsDevSourceTreeContext(string appRoot, out string? devSourceDir)
    {
        devSourceDir = null;
        if (File.Exists(Path.Combine(appRoot, "pyproject.toml")) &&
            Directory.Exists(Path.Combine(appRoot, "redroom")))
        {
            devSourceDir = appRoot;
            return true;
        }

        try
        {
            DirectoryInfo? current = new DirectoryInfo(appRoot);
            for (int depth = 0; depth < 4 && current != null; depth++)
            {
                if (File.Exists(Path.Combine(current.FullName, "pyproject.toml")) &&
                    Directory.Exists(Path.Combine(current.FullName, "redroom")))
                {
                    devSourceDir = current.FullName;
                    return true;
                }

                string candidate = Path.Combine(current.FullName, "Dev");
                if (File.Exists(Path.Combine(candidate, "pyproject.toml")) &&
                    Directory.Exists(Path.Combine(candidate, "redroom")))
                {
                    devSourceDir = candidate;
                    return true;
                }
                current = current.Parent;
            }
        }
        catch (Exception ex)
        {
            Debug.WriteLine($"Dev source tree probe notice: {ex.Message}");
        }

        return false;
    }

    private static bool TryExtractOptionValue(string[] args, ref int index, string optionName, out string? value)
    {
        value = null;
        string current = args[index];
        if (current.Equals(optionName, StringComparison.OrdinalIgnoreCase))
        {
            if (index + 1 < args.Length)
            {
                value = args[++index];
                return true;
            }
            return true;
        }

        string prefix = optionName + "=";
        if (current.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
        {
            value = current[prefix.Length..];
            return true;
        }

        return false;
    }

    private static bool IsSuiteManagedToken(string token)
    {
        int eq = token.IndexOf('=', StringComparison.Ordinal);
        string name = eq > 0 && token.StartsWith("-", StringComparison.Ordinal) ? token[..eq] : token;
        return SuiteManagedFlags.Contains(name);
    }

    private static string? FirstNonEmpty(params string?[] values) =>
        values.FirstOrDefault(v => !string.IsNullOrWhiteSpace(v))?.Trim();
}
