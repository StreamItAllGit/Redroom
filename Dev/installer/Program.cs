// @module: Redroom.Installer.Program
// @purpose: Async single-EXE setup/uninstaller entrypoint loading GZip Foundation assemblies via AssemblyLoadContext.Default and delegating to RedroomInstallerRunner.
// @depends-on: System, System.Collections.Concurrent, System.Diagnostics, System.IO, System.IO.Compression, System.Linq, System.Reflection, System.Runtime.CompilerServices, System.Runtime.InteropServices, System.Runtime.Loader, System.Text, System.Threading.Tasks
// @exports: Program

using System.Collections.Concurrent;
using System.Diagnostics;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Runtime.Loader;
using System.Text;

namespace Redroom.Installer;

public static class Program
{
    private const int AttachParentProcess = -1;
    internal const string DefaultFallbackVersion = "0.3.0-alpha.1";

    private static readonly ConcurrentDictionary<string, Assembly> LoadedFoundationAssemblies =
        new(StringComparer.OrdinalIgnoreCase);

    static Program()
    {
        AssemblyLoadContext.Default.Resolving += (_, name) => LoadEmbeddedFoundationAssembly(name.Name);
        AppDomain.CurrentDomain.AssemblyResolve += (_, e) => LoadEmbeddedFoundationAssembly(new AssemblyName(e.Name).Name);
    }

    private static Assembly? LoadEmbeddedFoundationAssembly(string? asmName)
    {
        bool isAllowed = asmName is "Foundation.Core" or "Foundation.Installer";
#if DEBUG || REDROOM_TEST_AUTOMATION
        isAllowed = isAllowed || asmName is "Foundation.Automation" or "Foundation.UI";
#endif
        if (!isAllowed || string.IsNullOrWhiteSpace(asmName))
            return null;

        return LoadedFoundationAssemblies.GetOrAdd(asmName, static key =>
        {
            Assembly self = typeof(Program).Assembly;
            foreach (string gzCandidate in new[] { $"{key}.dll.gz", $"Redroom.Installer.Embedded.{key}.dll.gz" })
            {
                using Stream? gzStream = self.GetManifestResourceStream(gzCandidate);
                if (gzStream is null) continue;
                using var decompressor = new GZipStream(gzStream, CompressionMode.Decompress);
                using var ms = new MemoryStream();
                decompressor.CopyTo(ms);
                ms.Position = 0;
                return AssemblyLoadContext.Default.LoadFromStream(ms);
            }

            foreach (string rawCandidate in new[] { $"{key}.dll", $"Redroom.Installer.Embedded.{key}.dll" })
            {
                using Stream? rawStream = self.GetManifestResourceStream(rawCandidate);
                if (rawStream is null) continue;
                using var ms = new MemoryStream();
                rawStream.CopyTo(ms);
                ms.Position = 0;
                return AssemblyLoadContext.Default.LoadFromStream(ms);
            }

            throw new FileNotFoundException($"Missing embedded Foundation assembly resource for '{key}'.");
        });
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool AttachConsole(int dwProcessId);

    public static async Task<int> Main(string[] args)
    {
        string[] rawArgs = args ?? Array.Empty<string>();
        if ((rawArgs.Length > 0 || TruthyEnv("APP_ISOLATED_TEST")) && OperatingSystem.IsWindows())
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

        try
        {
            Console.OutputEncoding = Encoding.UTF8;
        }
        catch (Exception ex)
        {
            Debug.WriteLine($"OutputEncoding notice: {ex.Message}");
        }

#if !DEBUG && !REDROOM_TEST_AUTOMATION
        if (HasAnyOption(rawArgs, "--automation-port", "--automation-token", "--automation-snapshot-dir", "--manifest", "--payload-url", "--payload-sha256", "--allow-loopback-http"))
        {
            Console.Error.WriteLine("[ERROR] Automation and manifest/URL/SHA-256 overrides are disabled in Release builds (fail-closed ExitCode=2).");
            return 2;
        }
#endif

        string version = ResolveProductVersion();
        return await RunHostAsync(rawArgs, version).ConfigureAwait(false);
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    private static Task<int> RunHostAsync(string[] args, string version) =>
        RedroomInstallerRunner.RunAsync(args, version, typeof(Program).Assembly);

    private static string ResolveProductVersion()
    {
        string? infoVer = typeof(Program).Assembly
            .GetCustomAttribute<AssemblyInformationalVersionAttribute>()
            ?.InformationalVersion;
        if (string.IsNullOrWhiteSpace(infoVer))
            return DefaultFallbackVersion;
        int plus = infoVer.IndexOf('+');
        return (plus > 0 ? infoVer[..plus] : infoVer).Trim();
    }

    internal static bool HasAnyOption(string[] args, params string[] names) =>
        args.Any(a =>
        {
            string trimmed = (a ?? string.Empty).Trim();
            return names.Any(n =>
                string.Equals(trimmed, n, StringComparison.OrdinalIgnoreCase) ||
                trimmed.StartsWith(n + "=", StringComparison.OrdinalIgnoreCase));
        });

    internal static bool TruthyEnv(string name)
    {
        string val = (Environment.GetEnvironmentVariable(name) ?? string.Empty).Trim();
        return val.Equals("1", StringComparison.OrdinalIgnoreCase) ||
               val.Equals("true", StringComparison.OrdinalIgnoreCase) ||
               val.Equals("yes", StringComparison.OrdinalIgnoreCase) ||
               val.Equals("on", StringComparison.OrdinalIgnoreCase);
    }
}
