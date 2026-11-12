using System.Diagnostics;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Windows.Forms;
using Microsoft.Win32;

namespace Redroom.Installer;

public sealed record EmbeddedMetadata(
    string AppName,
    string Version,
    string PayloadSha256,
    int FileCount);

public static class Program
{
    private const string PayloadResourceName = "Redroom.Installer.Embedded.payload.zip";
    private const string MetadataResourceName = "Redroom.Installer.Embedded.metadata.json";
    private const string UninstallRegistrySubKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\Redroom";
    private const string AutoStartRegistrySubKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
    private const string AutoStartValueName = "RedroomMediaEngine";
    private const string UninstallerExeName = "Redroom-Uninstall.exe";
    private const long MaxSingleEntryBytes = 256L * 1024L * 1024L;
    private const long MaxTotalArchiveBytes = 2L * 1024L * 1024L * 1024L;
    private const int AttachParentProcess = -1;
    private const uint WM_CLOSE = 0x0010;

    private delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);

    [DllImport("user32.dll")]
    private static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);

    [DllImport("user32.dll", CharSet = CharSet.Auto, SetLastError = true)]
    private static extern int GetWindowText(IntPtr hWnd, StringBuilder lpString, int nMaxCount);

    [DllImport("user32.dll")]
    private static extern bool PostMessage(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool AttachConsole(int dwProcessId);

    static Program()
    {
        AppDomain.CurrentDomain.AssemblyResolve += ResolveEmbeddedFoundationAssembly;
    }

    internal static Assembly? ResolveEmbeddedFoundationAssembly(object? sender, ResolveEventArgs args)
    {
        try
        {
            string? shortName = new AssemblyName(args.Name).Name;
            if (string.IsNullOrWhiteSpace(shortName))
            {
                return null;
            }
            var asm = Assembly.GetExecutingAssembly();
            string gzResourceName = $"Redroom.Installer.Embedded.{shortName}.dll.gz";
            using var gzStream = asm.GetManifestResourceStream(gzResourceName);
            if (gzStream != null)
            {
                using var decompressor = new GZipStream(gzStream, CompressionMode.Decompress);
                using var decompressedMs = new MemoryStream();
                decompressor.CopyTo(decompressedMs);
                return Assembly.Load(decompressedMs.ToArray());
            }

            string resourceName = $"Redroom.Installer.Embedded.{shortName}.dll";
            using var stream = asm.GetManifestResourceStream(resourceName);
            if (stream == null)
            {
                return null;
            }
            using var ms = new MemoryStream();
            stream.CopyTo(ms);
            return Assembly.Load(ms.ToArray());
        }
        catch (Exception ex)
        {
            Debug.WriteLine($"Embedded assembly resolve notice: {ex.Message}");
            return null;
        }
    }

    [STAThread]
    public static int Main(string[] args)
    {
        bool hasCliArgs = args != null && args.Length > 0;
        if (hasCliArgs ||
            IsTruthy(Env("REDROOM_TEST_MODE")) ||
            IsTruthy(Env("REDROOM_HEADLESS")))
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

        var opts = ParseArgs(args ?? Array.Empty<string>());
        var meta = LoadMetadata();

        if (opts.Help)
        {
            PrintBanner(meta);
            PrintUsage();
            return 0;
        }

        string? dataDir = FirstNonEmpty(opts.DataDir, Env("REDROOM_DATA_DIR"), Env("DATA_DIR"), Env("APP_HOME"));
        string? logDir = FirstNonEmpty(opts.LogDir, Env("REDROOM_LOG_DIR"), Env("LOG_DIR"));
        string? cfgPath = FirstNonEmpty(opts.ConfigPath, Env("REDROOM_CONFIG_FILE"), Env("CONFIG_FILE"));
        bool testMode = opts.TestMode || IsTruthy(Env("REDROOM_TEST_MODE"));
        bool headless = opts.Headless || IsTruthy(Env("REDROOM_HEADLESS"));
        bool dryRun = opts.DryRun;
        bool silent = opts.Silent || headless || testMode;

        if (!string.IsNullOrWhiteSpace(cfgPath) && File.Exists(cfgPath))
        {
            try
            {
                using var doc = JsonDocument.Parse(File.ReadAllText(cfgPath, Encoding.UTF8));
                if (string.IsNullOrWhiteSpace(opts.InstallDir) &&
                    doc.RootElement.TryGetProperty("install_dir", out var instProp) &&
                    instProp.ValueKind == JsonValueKind.String)
                {
                    opts.InstallDir = instProp.GetString();
                }
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine($"Invalid --config JSON ({cfgPath}): {ex.Message}");
                return 1;
            }
        }

        if (string.IsNullOrWhiteSpace(logDir) && !string.IsNullOrWhiteSpace(dataDir))
        {
            logDir = Path.Combine(dataDir, "logs");
        }

        try
        {
            if (testMode && string.IsNullOrWhiteSpace(dataDir))
            {
                throw new InvalidOperationException("Fail-closed sandbox violation: --test-mode requires --data-dir (or DATA_DIR / APP_HOME).");
            }

            // Launch the Dark WinForms GUI Setup Wizard when invoked interactively without CLI flags
            if (!hasCliArgs && !silent && !testMode && !headless && !dryRun && !opts.VerifyOnly)
            {
                string defaultGuiDir = ResolveInstallDirectory(opts.InstallDir, dataDir, testMode: false, silent: true, dryRun: false);
                ApplicationConfiguration.Initialize();
                using var wizard = new InstallerWizardForm(
                    meta: meta,
                    initialInstallDir: defaultGuiDir,
                    dataDir: dataDir,
                    logDir: logDir,
                    testMode: false,
                    isUninstallMode: opts.Uninstall,
                    initialCreateShortcuts: !opts.NoShortcuts);
                Application.Run(wizard);
                return wizard.ExitCode;
            }

            if (!opts.Silent)
            {
                PrintBanner(meta);
            }

            if (opts.VerifyOnly)
            {
                string actualHash = VerifyEmbeddedPayload(meta);
                WriteLog(logDir, "INFO", $"Verified embedded payload SHA-256 ({actualHash}) for Redroom v{meta.Version} ({meta.FileCount} files).");
                Console.WriteLine($"OK: Verified embedded Redroom v{meta.Version} payload ({meta.FileCount} files, SHA-256: {actualHash}).");
                return 0;
            }

            string installDir = ResolveInstallDirectory(opts.InstallDir, dataDir, testMode, silent, dryRun);
            ValidateContainment(installDir, dataDir, logDir, testMode);

            if (opts.Uninstall)
            {
                return RunUninstall(installDir, dataDir, logDir, testMode, dryRun, opts.PurgeData, meta);
            }

            return RunInstall(installDir, dataDir, logDir, testMode, dryRun, !opts.NoShortcuts, meta);
        }
        catch (Exception ex)
        {
            WriteLog(logDir, "ERROR", $"Installer aborted: {ex.Message}");
            Console.Error.WriteLine($"ERROR: {ex.Message}");
            return 1;
        }
    }

    internal static int RunInstall(
        string installDir,
        string? dataDir,
        string? logDir,
        bool testMode,
        bool dryRun,
        bool createShortcuts,
        EmbeddedMetadata meta)
    {
        string verifiedSha = VerifyEmbeddedPayload(meta);
        bool isUpgrade = IsExistingInstallation(installDir, out string? previousVersion);

        if (dryRun)
        {
            string modeLabel = isUpgrade ? $"upgrade from v{previousVersion ?? "unknown"}" : "clean install";
            WriteLog(logDir, "INFO", $"[Dry-Run] Would perform {modeLabel} of Redroom v{meta.Version} ({meta.FileCount} files, SHA-256 {verifiedSha}) to {installDir}.");
            Console.WriteLine($"[Dry-Run] Redroom v{meta.Version} payload verified ({meta.FileCount} files, {modeLabel}). Planned install target: {installDir}");
            return 0;
        }

        string appDir = Path.Combine(installDir, "app");
        string installDataDir = Path.Combine(installDir, "data");
        string installLogsDir = Path.Combine(installDir, "logs");
        Directory.CreateDirectory(installDir);
        Directory.CreateDirectory(appDir);
        Directory.CreateDirectory(installDataDir);
        Directory.CreateDirectory(installLogsDir);
        string fullRoot = Path.GetFullPath(installDir);
        if (!fullRoot.EndsWith(Path.DirectorySeparatorChar))
        {
            fullRoot += Path.DirectorySeparatorChar;
        }

        bool daemonWasRunning = false;
        string? backupZipPath = null;
        int preservedUserFiles = 0;
        if (isUpgrade)
        {
            WriteLog(logDir, "INFO", $"Detected existing Redroom installation (v{previousVersion ?? "unknown"}) at {installDir}. Preparing upgrade-safe transaction...");
            Console.WriteLine($"Upgrading existing Redroom installation (v{previousVersion ?? "unknown"} -> v{meta.Version}) in {installDir}...");
            daemonWasRunning = StopRunningDaemonIfPresent(installDir, logDir, testMode, dataDir);
            backupZipPath = CreatePreUpgradeBackup(installDir, previousVersion ?? "unknown", logDir);
            preservedUserFiles += MigrateLegacyRootUserState(installDir, installDataDir, logDir);
            PurgeStalePycache(installDir, logDir);
        }

        using var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream(PayloadResourceName)
            ?? throw new InvalidOperationException("Embedded payload archive stream is missing from installer binary.");
        using var archive = new ZipArchive(stream, ZipArchiveMode.Read, leaveOpen: false);

        long totalExtracted = 0;
        int extractedFiles = 0;
        try
        {
            foreach (var entry in archive.Entries)
            {
                if (string.IsNullOrEmpty(entry.Name) && entry.FullName.EndsWith('/'))
                {
                    continue;
                }

                string normalizedRel = entry.FullName.Replace('/', Path.DirectorySeparatorChar);
                string destPath = Path.GetFullPath(Path.Combine(installDir, normalizedRel));
                if (!destPath.StartsWith(fullRoot, StringComparison.OrdinalIgnoreCase))
                {
                    throw new InvalidOperationException($"Archive containment violation blocked (Zip-Slip): {entry.FullName}");
                }

                if (entry.Length > MaxSingleEntryBytes)
                {
                    throw new InvalidOperationException($"Archive entry exceeds safety cap ({entry.FullName}: {entry.Length} bytes).");
                }

                if (isUpgrade && IsPreservedUserStateRelPath(normalizedRel) && File.Exists(destPath))
                {
                    preservedUserFiles++;
                    WriteLog(logDir, "INFO", $"Preserved existing user state file during upgrade: {normalizedRel}");
                    continue;
                }

                string? parent = Path.GetDirectoryName(destPath);
                if (!string.IsNullOrEmpty(parent))
                {
                    Directory.CreateDirectory(parent);
                }

                using var entryStream = entry.Open();
                using var outStream = new FileStream(destPath, FileMode.Create, FileAccess.Write, FileShare.None);
                byte[] buffer = new byte[65536];
                int read;
                long fileWritten = 0;
                while ((read = entryStream.Read(buffer, 0, buffer.Length)) > 0)
                {
                    fileWritten += read;
                    totalExtracted += read;
                    if (fileWritten > MaxSingleEntryBytes || totalExtracted > MaxTotalArchiveBytes)
                    {
                        throw new InvalidOperationException("Archive extraction exceeded bounded byte limit.");
                    }
                    outStream.Write(buffer, 0, read);
                }
                outStream.Flush(flushToDisk: true);
                extractedFiles++;
            }

            if (extractedFiles <= 0)
            {
                throw new InvalidOperationException("Embedded payload archive extracted 0 files; aborting installation.");
            }
        }
        catch (Exception ex)
        {
            if (!string.IsNullOrWhiteSpace(backupZipPath) && File.Exists(backupZipPath))
            {
                WriteLog(logDir, "WARN", $"Extraction failed ({ex.Message}); rolling back from {backupZipPath}...");
                RestoreBackupArchive(backupZipPath, installDir, logDir);
            }
            throw;
        }

        if (isUpgrade)
        {
            CleanupLegacyRootClutter(installDir, logDir);
        }

        // Copy self as Redroom-Uninstall.exe inside installDir\app
        string? selfExe = Environment.ProcessPath;
        string uninstallerPath = Path.Combine(appDir, UninstallerExeName);
        if (!string.IsNullOrWhiteSpace(selfExe) && File.Exists(selfExe))
        {
            if (!string.Equals(Path.GetFullPath(selfExe), Path.GetFullPath(uninstallerPath), StringComparison.OrdinalIgnoreCase))
            {
                File.Copy(selfExe, uninstallerPath, overwrite: true);
            }
        }

        // Write installation receipt inside installDir\app\.install_manifest.json
        string receiptPath = Path.Combine(appDir, ".install_manifest.json");
        string? backupRel = null;
        if (!string.IsNullOrWhiteSpace(backupZipPath))
        {
            try
            {
                backupRel = Path.GetRelativePath(installDir, backupZipPath);
            }
            catch (Exception ex)
            {
                Debug.WriteLine($"Relative backup path fallback: {ex.Message}");
                backupRel = Path.GetFileName(backupZipPath);
            }
        }
        var receipt = new Dictionary<string, object?>
        {
            ["app"] = meta.AppName,
            ["version"] = meta.Version,
            ["payload_sha256"] = verifiedSha,
            ["installed_files"] = extractedFiles,
            ["installed_at_utc"] = DateTime.UtcNow.ToString("O"),
            ["test_mode"] = testMode,
            ["is_upgrade"] = isUpgrade,
            ["upgraded_from"] = previousVersion,
            ["backup_archive"] = backupRel,
            ["preserved_user_files"] = preservedUserFiles,
        };
        File.WriteAllText(receiptPath, JsonSerializer.Serialize(receipt, new JsonSerializerOptions { WriteIndented = true }), Encoding.UTF8);

        if (createShortcuts)
        {
            CreateShortcuts(installDir, dataDir, testMode);
        }

        RegisterUninstaller(installDir, uninstallerPath, dataDir, testMode, meta);

        if (isUpgrade && daemonWasRunning && !testMode)
        {
            RestartDaemonAfterUpgrade(installDir, logDir);
        }

        string actionVerb = isUpgrade ? $"Upgraded (from v{previousVersion ?? "unknown"})" : "Installed";
        WriteLog(logDir, "INFO", $"{actionVerb} Redroom v{meta.Version} ({extractedFiles} files) to {installDir} (test_mode={testMode}).");
        Console.WriteLine($"{actionVerb} Redroom v{meta.Version} ({extractedFiles} files) -> {installDir}");
        return 0;
    }

    private static int MigrateLegacyRootUserState(string installDir, string installDataDir, string? logDir)
    {
        int migratedOrPreserved = 0;
        Directory.CreateDirectory(installDataDir);
        string[] legacyStateFiles = ["config.json", "promoted_integrity.json", ".env"];
        foreach (string fileName in legacyStateFiles)
        {
            string rootFile = Path.Combine(installDir, fileName);
            string dataFile = Path.Combine(installDataDir, fileName);
            if (File.Exists(rootFile))
            {
                try
                {
                    if (!File.Exists(dataFile))
                    {
                        File.Copy(rootFile, dataFile, overwrite: false);
                        WriteLog(logDir, "INFO", $"Migrated user state file '{fileName}' into data\\{fileName}.");
                    }
                    File.Delete(rootFile);
                    migratedOrPreserved++;
                }
                catch (Exception ex)
                {
                    WriteLog(logDir, "WARN", $"Could not migrate '{fileName}' to data\\: {ex.Message}");
                }
            }
            else if (File.Exists(dataFile))
            {
                migratedOrPreserved++;
            }
        }
        return migratedOrPreserved;
    }

    private static void CleanupLegacyRootClutter(string installDir, string? logDir)
    {
        string[] legacyDirs = ["redroom", "docs", "tests", "__pycache__", ".backups"];
        foreach (string sub in legacyDirs)
        {
            string dirPath = Path.Combine(installDir, sub);
            if (Directory.Exists(dirPath))
            {
                try
                {
                    Directory.Delete(dirPath, recursive: true);
                }
                catch (Exception ex)
                {
                    WriteLog(logDir, "WARN", $"Could not remove legacy directory '{sub}': {ex.Message}");
                }
            }
        }

        string[] legacyRootFiles =
        [
            "Launch.bat",
            "pyproject.toml",
            "requirements.txt",
            "CHANGELOG.md",
            "README.md",
            "REDROOM_HELPER.md",
            "Run.bat",
            "Open Redroom.bat",
            "Manage Redroom Server.bat",
            "Redroom Media Engine.lnk",
            ".install_manifest.json",
            UninstallerExeName,
        ];
        foreach (string fn in legacyRootFiles)
        {
            string fp = Path.Combine(installDir, fn);
            if (File.Exists(fp))
            {
                try
                {
                    File.Delete(fp);
                }
                catch (Exception ex)
                {
                    WriteLog(logDir, "WARN", $"Could not delete legacy root file '{fn}': {ex.Message}");
                }
            }
        }

        string legacySyncBat = Path.Combine(installDir, "scripts", "sync_subtitles.bat");
        string newSyncBat = Path.Combine(installDir, "scripts", "sync-subtitles.bat");
        if (File.Exists(legacySyncBat) && File.Exists(newSyncBat))
        {
            try
            {
                File.Delete(legacySyncBat);
            }
            catch (Exception ex)
            {
                WriteLog(logDir, "WARN", $"Could not delete legacy sync_subtitles.bat: {ex.Message}");
            }
        }
    }

    internal static bool IsExistingInstallation(string installDir, out string? previousVersion)
    {
        previousVersion = null;
        if (!Directory.Exists(installDir))
        {
            return false;
        }

        string[] receiptCandidates =
        [
            Path.Combine(installDir, "app", ".install_manifest.json"),
            Path.Combine(installDir, ".install_manifest.json"),
        ];
        foreach (string receiptPath in receiptCandidates)
        {
            if (File.Exists(receiptPath))
            {
                try
                {
                    using var doc = JsonDocument.Parse(File.ReadAllText(receiptPath, Encoding.UTF8));
                    if (doc.RootElement.TryGetProperty("version", out var vProp) && vProp.ValueKind == JsonValueKind.String)
                    {
                        previousVersion = vProp.GetString();
                    }
                }
                catch (Exception ex)
                {
                    Debug.WriteLine($"Manifest version read notice ({receiptPath}): {ex.Message}");
                }
                return true;
            }
        }

        string[] initPyCandidates =
        [
            Path.Combine(installDir, "app", "redroom", "__init__.py"),
            Path.Combine(installDir, "redroom", "__init__.py"),
        ];
        string[] pyprojectCandidates =
        [
            Path.Combine(installDir, "app", "pyproject.toml"),
            Path.Combine(installDir, "pyproject.toml"),
        ];
        if (pyprojectCandidates.Any(File.Exists) || initPyCandidates.Any(File.Exists))
        {
            try
            {
                string? initPyPath = initPyCandidates.FirstOrDefault(File.Exists);
                if (!string.IsNullOrEmpty(initPyPath))
                {
                    foreach (string line in File.ReadAllLines(initPyPath, Encoding.UTF8))
                    {
                        if (line.TrimStart().StartsWith("__version__", StringComparison.Ordinal))
                        {
                            int q1 = line.IndexOf('"');
                            int q2 = line.LastIndexOf('"');
                            if (q1 >= 0 && q2 > q1)
                            {
                                previousVersion = line[(q1 + 1)..q2].Trim();
                                break;
                            }
                        }
                    }
                }
            }
            catch (Exception ex)
            {
                Debug.WriteLine($"__init__.py version read notice: {ex.Message}");
            }
            return true;
        }

        return false;
    }

    private static bool IsPreservedUserStateRelPath(string normalizedRel)
    {
        string rel = normalizedRel.TrimStart(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
        if (rel.Equals("config.json", StringComparison.OrdinalIgnoreCase) ||
            rel.Equals(".env", StringComparison.OrdinalIgnoreCase) ||
            rel.Equals("promoted_integrity.json", StringComparison.OrdinalIgnoreCase))
        {
            return true;
        }

        string[] protectedPrefixes =
        [
            "data" + Path.DirectorySeparatorChar,
            "logs" + Path.DirectorySeparatorChar,
            "cache" + Path.DirectorySeparatorChar,
            "backup" + Path.DirectorySeparatorChar,
            ".backups" + Path.DirectorySeparatorChar,
            ".venv" + Path.DirectorySeparatorChar,
            Path.Combine("app", ".venv") + Path.DirectorySeparatorChar,
        ];
        foreach (string prefix in protectedPrefixes)
        {
            if (rel.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
            {
                return true;
            }
        }
        return false;
    }

    private static string? CreatePreUpgradeBackup(string installDir, string previousVersion, string? logDir)
    {
        try
        {
            string backupsDir = Path.Combine(installDir, "backup");
            Directory.CreateDirectory(backupsDir);

            // Migrate any legacy .backups\*.zip archives into backup\
            string legacyBackupsDir = Path.Combine(installDir, ".backups");
            if (Directory.Exists(legacyBackupsDir))
            {
                foreach (string legacyZip in Directory.EnumerateFiles(legacyBackupsDir, "*.zip", SearchOption.TopDirectoryOnly))
                {
                    try
                    {
                        string destZip = Path.Combine(backupsDir, Path.GetFileName(legacyZip));
                        if (!File.Exists(destZip))
                        {
                            File.Move(legacyZip, destZip);
                        }
                    }
                    catch (Exception ex)
                    {
                        WriteLog(logDir, "WARN", $"Could not move legacy backup zip '{legacyZip}': {ex.Message}");
                    }
                }
                try
                {
                    Directory.Delete(legacyBackupsDir, recursive: true);
                }
                catch (Exception ex)
                {
                    WriteLog(logDir, "WARN", $"Could not delete legacy .backups directory: {ex.Message}");
                }
            }

            string safeVer = string.Concat(previousVersion.Select(ch => char.IsLetterOrDigit(ch) || ch is '.' or '-' or '_' ? ch : '_'));
            if (string.IsNullOrWhiteSpace(safeVer))
            {
                safeVer = "prev";
            }
            string stamp = DateTime.UtcNow.ToString("yyyyMMdd-HHmmss");
            string zipPath = Path.Combine(backupsDir, $"pre-upgrade-v{safeVer}-{stamp}.zip");
            if (File.Exists(zipPath))
            {
                File.Delete(zipPath);
            }

            using (var fs = new FileStream(zipPath, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            using (var zip = new ZipArchive(fs, ZipArchiveMode.Create, leaveOpen: false))
            {
                string[] dirsToBackup =
                [
                    Path.Combine("app", "redroom"),
                    Path.Combine("app", "docs"),
                    "redroom",
                    "scripts",
                    "docs",
                ];
                foreach (string sub in dirsToBackup)
                {
                    string subDir = Path.Combine(installDir, sub);
                    if (!Directory.Exists(subDir))
                    {
                        continue;
                    }
                    foreach (string file in Directory.EnumerateFiles(subDir, "*", SearchOption.AllDirectories))
                    {
                        if (file.Contains($"{Path.DirectorySeparatorChar}__pycache__{Path.DirectorySeparatorChar}", StringComparison.OrdinalIgnoreCase))
                        {
                            continue;
                        }
                        string rel = Path.GetRelativePath(installDir, file).Replace(Path.DirectorySeparatorChar, '/');
                        zip.CreateEntryFromFile(file, rel, CompressionLevel.NoCompression);
                    }
                }

                string[] filesToBackup =
                [
                    "Redroom.exe",
                    "Launch.bat",
                    Path.Combine("app", "mother.manifest.json"),
                    Path.Combine("app", "pyproject.toml"),
                    Path.Combine("app", "requirements.txt"),
                    Path.Combine("app", "CHANGELOG.md"),
                    Path.Combine("app", "README.md"),
                    Path.Combine("app", "REDROOM_HELPER.md"),
                    Path.Combine("app", ".install_manifest.json"),
                    Path.Combine("data", "config.json"),
                    "pyproject.toml",
                    "requirements.txt",
                    "CHANGELOG.md",
                    "README.md",
                    "REDROOM_HELPER.md",
                    "Run.bat",
                    "Open Redroom.bat",
                    "Manage Redroom Server.bat",
                    ".install_manifest.json",
                    "config.json",
                ];
                foreach (string rf in filesToBackup)
                {
                    string fp = Path.Combine(installDir, rf);
                    if (File.Exists(fp))
                    {
                        string entryName = rf.Replace(Path.DirectorySeparatorChar, '/');
                        zip.CreateEntryFromFile(fp, entryName, CompressionLevel.NoCompression);
                    }
                }
            }

            // Prune old backups (retain newest 10)
            var allBackups = new DirectoryInfo(backupsDir)
                .GetFiles("pre-upgrade-*.zip")
                .OrderByDescending(f => f.LastWriteTimeUtc)
                .Skip(10)
                .ToList();
            foreach (var old in allBackups)
            {
                try
                {
                    old.Delete();
                }
                catch (Exception ex)
                {
                    WriteLog(logDir, "WARN", $"Could not prune old backup '{old.Name}': {ex.Message}");
                }
            }

            WriteLog(logDir, "INFO", $"Created pre-upgrade backup snapshot: {zipPath}");
            return zipPath;
        }
        catch (Exception ex)
        {
            WriteLog(logDir, "WARN", $"Pre-upgrade backup snapshot warning: {ex.Message}");
            return null;
        }
    }

    private static void RestoreBackupArchive(string backupZipPath, string installDir, string? logDir)
    {
        try
        {
            string fullRoot = EnsureTrailingSep(Path.GetFullPath(installDir));
            using var fs = new FileStream(backupZipPath, FileMode.Open, FileAccess.Read, FileShare.Read);
            using var zip = new ZipArchive(fs, ZipArchiveMode.Read, leaveOpen: false);
            foreach (var entry in zip.Entries)
            {
                if (string.IsNullOrEmpty(entry.Name) && entry.FullName.EndsWith('/'))
                {
                    continue;
                }
                string rel = entry.FullName.Replace('/', Path.DirectorySeparatorChar);
                string dest = Path.GetFullPath(Path.Combine(installDir, rel));
                if (!dest.StartsWith(fullRoot, StringComparison.OrdinalIgnoreCase))
                {
                    continue;
                }
                string? parent = Path.GetDirectoryName(dest);
                if (!string.IsNullOrEmpty(parent))
                {
                    Directory.CreateDirectory(parent);
                }
                entry.ExtractToFile(dest, overwrite: true);
            }
            WriteLog(logDir, "INFO", $"Restored pre-upgrade backup snapshot from {backupZipPath}.");
        }
        catch (Exception ex)
        {
            WriteLog(logDir, "ERROR", $"Rollback from {backupZipPath} failed: {ex.Message}");
        }
    }

    private static void PurgeStalePycache(string installDir, string? logDir)
    {
        try
        {
            int removed = 0;
            foreach (string sub in new[] { Path.Combine("app", "redroom"), "redroom", "scripts" })
            {
                string root = Path.Combine(installDir, sub);
                if (!Directory.Exists(root))
                {
                    continue;
                }
                foreach (string pycDir in Directory.EnumerateDirectories(root, "__pycache__", SearchOption.AllDirectories).ToList())
                {
                    try
                    {
                        Directory.Delete(pycDir, recursive: true);
                        removed++;
                    }
                    catch (Exception ex)
                    {
                        WriteLog(logDir, "WARN", $"Could not delete pycache '{pycDir}': {ex.Message}");
                    }
                }
            }
            foreach (string topPycache in new[] { Path.Combine(installDir, "__pycache__"), Path.Combine(installDir, "app", "__pycache__") })
            {
                if (Directory.Exists(topPycache))
                {
                    try
                    {
                        Directory.Delete(topPycache, recursive: true);
                        removed++;
                    }
                    catch (Exception ex)
                    {
                        WriteLog(logDir, "WARN", $"Could not delete top pycache '{topPycache}': {ex.Message}");
                    }
                }
            }
            if (removed > 0)
            {
                WriteLog(logDir, "INFO", $"Purged {removed} stale __pycache__ directory(s) prior to upgrade extraction.");
            }
        }
        catch (Exception ex)
        {
            WriteLog(logDir, "WARN", $"Pycache purge warning: {ex.Message}");
        }
    }

    internal static string? ResolveInstalledVenvPython(string installDir)
    {
        string[] candidates =
        [
            Path.Combine(installDir, "app", ".venv", "Scripts", "python.exe"),
            Path.Combine(installDir, ".venv", "Scripts", "python.exe"),
            @"C:\Python313\python.exe",
            @"C:\Python312\python.exe",
        ];
        foreach (string c in candidates)
        {
            if (File.Exists(c))
            {
                return c;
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
                string p = Path.Combine(trimmed, "python.exe");
                if (File.Exists(p))
                {
                    return p;
                }
            }
            catch (Exception ex)
            {
                Debug.WriteLine($"PATH segment probe notice: {ex.Message}");
            }
        }
        return null;
    }

    internal static bool StopRunningDaemonIfPresent(string installDir, string? logDir, bool testMode, string? dataDir = null)
    {
        var searchDirs = new List<string>
        {
            Path.Combine(installDir, "data", "cache"),
            Path.Combine(installDir, "data"),
            Path.Combine(installDir, "cache"),
            installDir,
        };
        if (!string.IsNullOrWhiteSpace(dataDir))
        {
            searchDirs.Add(Path.Combine(dataDir, "cache"));
            searchDirs.Add(dataDir);
        }
        try
        {
            string? parentDir = Directory.GetParent(Path.GetFullPath(installDir).TrimEnd(Path.DirectorySeparatorChar))?.FullName;
            if (!string.IsNullOrWhiteSpace(parentDir))
            {
                searchDirs.Add(Path.Combine(parentDir, "data", "cache"));
                searchDirs.Add(Path.Combine(parentDir, "data"));
            }
        }
        catch (Exception ex)
        {
            Debug.WriteLine($"Parent dir probe notice: {ex.Message}");
        }
        if (!testMode)
        {
            string userProfile = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            if (!string.IsNullOrWhiteSpace(userProfile))
            {
                searchDirs.Add(Path.Combine(userProfile, ".mkv-episode-matcher", "cache"));
            }
        }

        var discoveredPids = new HashSet<int>();
        var discoveredPorts = new HashSet<int>();
        var pidFilesFound = new List<string>();
        if (!testMode)
        {
            discoveredPorts.Add(5180);
        }

        foreach (string searchDir in searchDirs.Distinct(StringComparer.OrdinalIgnoreCase))
        {
            if (!Directory.Exists(searchDir))
            {
                continue;
            }
            foreach (string pidFile in Directory.EnumerateFiles(searchDir, "redroom_web*.pid", SearchOption.TopDirectoryOnly))
            {
                pidFilesFound.Add(pidFile);
                try
                {
                    using var doc = JsonDocument.Parse(File.ReadAllText(pidFile, Encoding.UTF8));
                    if (doc.RootElement.TryGetProperty("pid", out var pidProp) && pidProp.TryGetInt32(out int pid) && pid > 0)
                    {
                        discoveredPids.Add(pid);
                    }
                    if (doc.RootElement.TryGetProperty("port", out var portProp) && portProp.TryGetInt32(out int port) && port > 0)
                    {
                        if (!testMode || port != 5180)
                        {
                            discoveredPorts.Add(port);
                        }
                    }
                }
                catch (Exception ex)
                {
                    WriteLog(logDir, "WARN", $"Could not parse PID file '{pidFile}': {ex.Message}");
                }
            }
        }

        bool hadActiveDaemon = false;
        int currentSelfPid = Environment.ProcessId;
        string fullInstallRoot = Path.GetFullPath(installDir)
            .TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar) + Path.DirectorySeparatorChar;

        // Task 2.1: Native .NET Termination of Redroom.exe Launcher Processes
        try
        {
            foreach (var redroomProc in Process.GetProcessesByName("Redroom"))
            {
                using (redroomProc)
                {
                    if (redroomProc.Id <= 0 || redroomProc.Id == currentSelfPid)
                    {
                        continue;
                    }
                    try
                    {
                        if (testMode)
                        {
                            string? modPath = null;
                            try
                            {
                                modPath = redroomProc.MainModule?.FileName;
                            }
                            catch (Exception ex)
                            {
                                Debug.WriteLine($"MainModule inspect notice for PID {redroomProc.Id}: {ex.Message}");
                            }
                            if (string.IsNullOrEmpty(modPath) ||
                                !modPath.StartsWith(fullInstallRoot, StringComparison.OrdinalIgnoreCase))
                            {
                                continue;
                            }
                        }
                        if (!redroomProc.HasExited)
                        {
                            hadActiveDaemon = true;
                            WriteLog(logDir, "INFO", $"Terminating running Redroom.exe process tree (PID {redroomProc.Id})...");
                            redroomProc.Kill(entireProcessTree: true);
                            redroomProc.WaitForExit(3000);
                        }
                    }
                    catch (Exception ex)
                    {
                        Debug.WriteLine($"Redroom.exe termination notice for PID {redroomProc.Id}: {ex.Message}");
                    }
                }
            }
        }
        catch (Exception ex)
        {
            Debug.WriteLine($"GetProcessesByName(Redroom) notice: {ex.Message}");
        }

        // Task 2.2: Discover any lingering python/pythonw process running redroom via Base64 -EncodedCommand
        if (OperatingSystem.IsWindows())
        {
            // Task 1.1: Gracefully close running Redroom UI windows via Win32 WM_CLOSE
            int closedWindows = CloseRunningRedroomWindows(logDir, testMode);
            if (closedWindows > 0)
            {
                hadActiveDaemon = true;
            }

            // Task 1.2: Terminate any dedicated chromeless browser processes running --app=*5180* or --app=*redroom*
            foreach (int browserPid in FindDedicatedBrowserProcessIds(logDir, testMode))
            {
                discoveredPids.Add(browserPid);
            }

            foreach (int daemonPid in FindRunningDaemonProcessIds(fullInstallRoot, logDir, testMode))
            {
                discoveredPids.Add(daemonPid);
            }
        }

        if (testMode && discoveredPids.Count == 0 && pidFilesFound.Count == 0 && !hadActiveDaemon)
        {
            return false;
        }

        foreach (int pid in discoveredPids)
        {
            try
            {
                using var proc = Process.GetProcessById(pid);
                if (!proc.HasExited)
                {
                    hadActiveDaemon = true;
                }
            }
            catch (Exception ex)
            {
                WriteLog(logDir, "INFO", $"Discovered PID {pid} is not running: {ex.Message}");
            }
        }

        // 1. Attempt graceful HTTP shutdown on discovered ports (2-second timeout)
        foreach (int port in discoveredPorts)
        {
            try
            {
                using var http = new System.Net.Http.HttpClient { Timeout = TimeSpan.FromSeconds(2) };
                using var resp = http.PostAsync($"http://127.0.0.1:{port}/api/v1/system/shutdown", content: null).GetAwaiter().GetResult();
                if (resp.IsSuccessStatusCode)
                {
                    hadActiveDaemon = true;
                    WriteLog(logDir, "INFO", $"Sent HTTP shutdown signal to Redroom daemon on port :{port}.");
                }
            }
            catch (Exception ex)
            {
                Debug.WriteLine($"HTTP shutdown probe notice on port {port}: {ex.Message}");
            }
        }

        // 2. Invoke CLI `stop` if active daemon detected and Python is available
        string? venvPy = ResolveInstalledVenvPython(installDir);
        if (hadActiveDaemon && !string.IsNullOrEmpty(venvPy) && !testMode)
        {
            try
            {
                WriteLog(logDir, "INFO", $"Stopping running Redroom daemon in {installDir} via CLI 'stop'...");
                string workDir = Directory.Exists(Path.Combine(installDir, "app", "redroom"))
                    ? Path.Combine(installDir, "app")
                    : installDir;
                var psi = new ProcessStartInfo
                {
                    FileName = venvPy,
                    Arguments = "-m redroom.ui.cli stop",
                    WorkingDirectory = workDir,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                };
                psi.Environment["PYTHONPATH"] = workDir;
                using var p = Process.Start(psi);
                p?.WaitForExit(5000);
            }
            catch (Exception ex)
            {
                WriteLog(logDir, "WARN", $"CLI stop notice: {ex.Message}");
            }
        }

        // 3. Re-check lingering python/pythonw processes after HTTP/CLI stop
        if (OperatingSystem.IsWindows())
        {
            // Task 1.1: Gracefully close running Redroom UI windows via Win32 WM_CLOSE
            int closedWindows = CloseRunningRedroomWindows(logDir, testMode);
            if (closedWindows > 0)
            {
                hadActiveDaemon = true;
            }

            // Task 1.2: Terminate any dedicated chromeless browser processes running --app=*5180* or --app=*redroom*
            foreach (int browserPid in FindDedicatedBrowserProcessIds(logDir, testMode))
            {
                discoveredPids.Add(browserPid);
            }

            foreach (int daemonPid in FindRunningDaemonProcessIds(fullInstallRoot, logDir, testMode))
            {
                discoveredPids.Add(daemonPid);
            }
        }

        // 4. Forcefully terminate any surviving daemon process tree
        foreach (int pid in discoveredPids)
        {
            if (pid <= 0 || pid == currentSelfPid)
            {
                continue;
            }
            try
            {
                using var proc = Process.GetProcessById(pid);
                if (!proc.HasExited)
                {
                    hadActiveDaemon = true;
                    WriteLog(logDir, "INFO", $"Killing surviving Redroom daemon process tree (PID {pid})...");
                    proc.Kill(entireProcessTree: true);
                    proc.WaitForExit(3000);
                }
            }
            catch (Exception ex)
            {
                Debug.WriteLine($"Process termination notice for PID {pid}: {ex.Message}");
            }
        }

        // Task 1.3: Verify port 5180 is released; kill owning process if socket is hung
        if (!testMode)
        {
            foreach (int port in discoveredPorts)
            {
                EnsurePortReleased(port, logDir, testMode);
            }
        }

        foreach (string pidFile in pidFilesFound)
        {
            try
            {
                if (File.Exists(pidFile))
                {
                    File.Delete(pidFile);
                }
            }
            catch (Exception ex)
            {
                Debug.WriteLine($"PID file cleanup notice for '{pidFile}': {ex.Message}");
            }
        }

        return hadActiveDaemon;
    }

    private static List<int> FindRunningDaemonProcessIds(string fullInstallRoot, string? logDir, bool testMode = false)
    {
        var pids = new List<int>();
        var protectedProdPids = new HashSet<int>();
        string normRoot = (fullInstallRoot ?? string.Empty).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
        string normRootPrefix = string.IsNullOrEmpty(normRoot) ? string.Empty : normRoot + Path.DirectorySeparatorChar;
        if (testMode)
        {
            string userProfile = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            string[] userPidFiles =
            [
                Path.Combine(userProfile, ".mkv-episode-matcher", "cache", "redroom_web.pid"),
                Path.Combine(userProfile, ".mkv-episode-matcher", "cache", "redroom_web_5180.pid"),
            ];
            foreach (string pidFile in userPidFiles)
            {
                try
                {
                    if (File.Exists(pidFile))
                    {
                        using var doc = JsonDocument.Parse(File.ReadAllText(pidFile, Encoding.UTF8));
                        if (doc.RootElement.TryGetProperty("pid", out var pProp) && pProp.TryGetInt32(out int prodPid) && prodPid > 0)
                        {
                            protectedProdPids.Add(prodPid);
                        }
                    }
                }
                catch (Exception ex)
                {
                    Debug.WriteLine($"PID file inspect notice: {ex.Message}");
                }
            }
        }
        try
        {
            const string psScript =
                "$items = @(Get-CimInstance Win32_Process -Filter \"Name LIKE 'python%'\" | " +
                "Where-Object { $_.CommandLine -match 'redroom' -and $_.CommandLine -notmatch 'unittest' -and $_.CommandLine -notmatch 'pytest' } | " +
                "ForEach-Object { [PSCustomObject]@{ Pid = [int]$_.ProcessId; Cmd = [string]$_.CommandLine; Exe = [string]$_.ExecutablePath } }); " +
                "if ($items.Count -gt 0) { ConvertTo-Json -InputObject $items -Compress }";
            string encoded = Convert.ToBase64String(Encoding.Unicode.GetBytes(psScript));
            var psi = new ProcessStartInfo
            {
                FileName = "powershell",
                Arguments = $"-NoProfile -NonInteractive -EncodedCommand {encoded}",
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
            };
            using var proc = Process.Start(psi);
            if (proc != null)
            {
                string output = proc.StandardOutput.ReadToEnd().Trim();
                proc.WaitForExit(4000);
                if (!string.IsNullOrWhiteSpace(output))
                {
                    using var doc = JsonDocument.Parse(output);
                    IEnumerable<JsonElement> rows = doc.RootElement.ValueKind == JsonValueKind.Array
                        ? doc.RootElement.EnumerateArray()
                        : [doc.RootElement];
                    foreach (var row in rows)
                    {
                        int pid = row.TryGetProperty("Pid", out var pidEl) && pidEl.TryGetInt32(out int pVal) ? pVal : 0;
                        if (pid <= 0 || protectedProdPids.Contains(pid))
                        {
                            continue;
                        }
                        if (testMode)
                        {
                            string cmd = row.TryGetProperty("Cmd", out var cmdEl) ? (cmdEl.GetString() ?? string.Empty) : string.Empty;
                            string exe = row.TryGetProperty("Exe", out var exeEl) ? (exeEl.GetString() ?? string.Empty) : string.Empty;
                            if (cmd.Contains("5180", StringComparison.OrdinalIgnoreCase))
                            {
                                continue;
                            }
                            bool inInstallRoot = !string.IsNullOrEmpty(normRoot) &&
                                (cmd.Contains(normRoot, StringComparison.OrdinalIgnoreCase) ||
                                 (!string.IsNullOrEmpty(normRootPrefix) && exe.StartsWith(normRootPrefix, StringComparison.OrdinalIgnoreCase)));
                            if (!inInstallRoot)
                            {
                                continue;
                            }
                        }
                        pids.Add(pid);
                    }
                }
            }
        }
        catch (Exception ex)
        {
            WriteLog(logDir, "INFO", $"Daemon process scan notice: {ex.Message}");
        }
        return pids;
    }

    internal static int CloseRunningRedroomWindows(string? logDir, bool testMode)
    {
        if (testMode || !OperatingSystem.IsWindows())
        {
            return 0;
        }

        int closedCount = 0;
        try
        {
            EnumWindows((hWnd, lParam) =>
            {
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
                        WriteLog(logDir, "INFO", $"Sending WM_CLOSE to Redroom desktop window: '{title}'...");
                        PostMessage(hWnd, WM_CLOSE, IntPtr.Zero, IntPtr.Zero);
                        closedCount++;
                    }
                }
                return true;
            }, IntPtr.Zero);
        }
        catch (Exception ex)
        {
            WriteLog(logDir, "WARN", $"EnumWindows notice during window cleanup: {ex.Message}");
        }
        return closedCount;
    }

    private static List<int> FindDedicatedBrowserProcessIds(string? logDir, bool testMode)
    {
        var pids = new List<int>();
        if (testMode || !OperatingSystem.IsWindows())
        {
            return pids;
        }

        try
        {
            string psScript = "Get-CimInstance Win32_Process | Where-Object { ($_.Name -like 'msedge*' -or $_.Name -like 'chrome*') -and $_.CommandLine -match '--app=' -and ($_.CommandLine -match '5180' -or $_.CommandLine -match 'redroom') } | Select-Object -ExpandProperty ProcessId";
            string encoded = Convert.ToBase64String(Encoding.Unicode.GetBytes(psScript));
            var psi = new ProcessStartInfo
            {
                FileName = "powershell",
                Arguments = $"-NoProfile -NonInteractive -EncodedCommand {encoded}",
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
            };
            using var proc = Process.Start(psi);
            if (proc != null)
            {
                string output = proc.StandardOutput.ReadToEnd();
                proc.WaitForExit(5000);
                foreach (string line in output.Split(['\r', '\n'], StringSplitOptions.RemoveEmptyEntries))
                {
                    if (int.TryParse(line.Trim(), out int pid) && pid > 0)
                    {
                        pids.Add(pid);
                    }
                }
            }
        }
        catch (Exception ex)
        {
            WriteLog(logDir, "INFO", $"Dedicated browser process scan notice: {ex.Message}");
        }
        return pids;
    }

    internal static void EnsurePortReleased(int port, string? logDir, bool testMode)
    {
        if (testMode || !OperatingSystem.IsWindows() || port <= 0)
        {
            return;
        }

        bool isBound = false;
        try
        {
            using var tcp = new System.Net.Sockets.TcpClient();
            var result = tcp.BeginConnect("127.0.0.1", port, null, null);
            bool success = result.AsyncWaitHandle.WaitOne(TimeSpan.FromMilliseconds(500));
            if (success && tcp.Connected)
            {
                isBound = true;
                tcp.EndConnect(result);
            }
        }
        catch (Exception ex)
        {
            Debug.WriteLine($"Port probe notice: {ex.Message}");
            isBound = false;
        }

        if (!isBound)
        {
            return;
        }

        WriteLog(logDir, "WARN", $"Port {port} is still actively listening. Finding and terminating owning process...");
        try
        {
            string psScript = $"Get-NetTCPConnection -LocalPort {port} -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess";
            string encoded = Convert.ToBase64String(Encoding.Unicode.GetBytes(psScript));
            var psi = new ProcessStartInfo
            {
                FileName = "powershell",
                Arguments = $"-NoProfile -NonInteractive -EncodedCommand {encoded}",
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
            };
            using var proc = Process.Start(psi);
            if (proc != null)
            {
                string output = proc.StandardOutput.ReadToEnd();
                proc.WaitForExit(5000);
                foreach (string line in output.Split(['\r', '\n'], StringSplitOptions.RemoveEmptyEntries))
                {
                    if (int.TryParse(line.Trim(), out int pid) && pid > 0 && pid != Environment.ProcessId)
                    {
                        try
                        {
                            using var boundProc = Process.GetProcessById(pid);
                            if (!boundProc.HasExited)
                            {
                                WriteLog(logDir, "INFO", $"Force-killing process {boundProc.ProcessName} (PID {pid}) owning port {port}...");
                                boundProc.Kill(entireProcessTree: true);
                                boundProc.WaitForExit(3000);
                            }
                        }
                        catch (Exception pEx)
                        {
                            WriteLog(logDir, "WARN", $"Failed to kill port {port} owner PID {pid}: {pEx.Message}");
                        }
                    }
                }
            }
        }
        catch (Exception ex)
        {
            WriteLog(logDir, "WARN", $"Port {port} release verification error: {ex.Message}");
        }
    }

    private static void RestartDaemonAfterUpgrade(string installDir, string? logDir)
    {
        string launcherExe = Path.Combine(installDir, "Redroom.exe");
        if (File.Exists(launcherExe))
        {
            try
            {
                WriteLog(logDir, "INFO", $"Restarting Redroom daemon via {launcherExe} --no-browser...");
                var psiLauncher = new ProcessStartInfo
                {
                    FileName = launcherExe,
                    Arguments = "--no-browser",
                    WorkingDirectory = installDir,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                };
                using var pLauncher = Process.Start(psiLauncher);
                pLauncher?.WaitForExit(15000);
                return;
            }
            catch (Exception ex)
            {
                WriteLog(logDir, "WARN", $"Redroom.exe daemon restart fallback notice: {ex.Message}");
            }
        }

        string? venvPy = ResolveInstalledVenvPython(installDir);
        if (string.IsNullOrEmpty(venvPy))
        {
            return;
        }
        try
        {
            WriteLog(logDir, "INFO", $"Restarting Redroom daemon in {installDir} after upgrade...");
            string workDir = Directory.Exists(Path.Combine(installDir, "app", "redroom"))
                ? Path.Combine(installDir, "app")
                : installDir;
            var psi = new ProcessStartInfo
            {
                FileName = venvPy,
                Arguments = "-m redroom.ui.cli serve --daemon",
                WorkingDirectory = workDir,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
            };
            psi.Environment["PYTHONPATH"] = workDir;
            using var p = Process.Start(psi);
            p?.WaitForExit(15000);
        }
        catch (Exception ex)
        {
            WriteLog(logDir, "WARN", $"Could not restart daemon after upgrade: {ex.Message}");
        }
    }

    internal static int RunUninstall(
        string installDir,
        string? dataDir,
        string? logDir,
        bool testMode,
        bool dryRun,
        bool purgeData,
        EmbeddedMetadata meta)
    {
        if (dryRun)
        {
            WriteLog(logDir, "INFO", $"[Dry-Run] Would uninstall Redroom from {installDir} (purge_data={purgeData}).");
            Console.WriteLine($"[Dry-Run] Would uninstall Redroom from {installDir} (purge_data={purgeData}).");
            return 0;
        }

        StopRunningDaemonIfPresent(installDir, logDir, testMode, dataDir);
        RemoveShortcuts(installDir, dataDir, testMode);
        RemoveUninstallerRegistration(dataDir, testMode);

        if (Directory.Exists(installDir))
        {
            string? selfExe = Environment.ProcessPath;
            string appSubDir = Path.Combine(installDir, "app");
            if (Directory.Exists(appSubDir))
            {
                string[] appInnerFolders = ["redroom", "docs", "tests", "__pycache__"];
                foreach (string inner in appInnerFolders)
                {
                    string ip = Path.Combine(appSubDir, inner);
                    if (Directory.Exists(ip))
                    {
                        Directory.Delete(ip, recursive: true);
                    }
                }

                string[] appInnerFiles =
                [
                    "mother.manifest.json",
                    "pyproject.toml",
                    "requirements.txt",
                    "CHANGELOG.md",
                    "README.md",
                    "REDROOM_HELPER.md",
                    ".install_manifest.json",
                ];
                foreach (string afn in appInnerFiles)
                {
                    string afp = Path.Combine(appSubDir, afn);
                    if (File.Exists(afp))
                    {
                        File.Delete(afp);
                    }
                }

                string appUninstExe = Path.Combine(appSubDir, UninstallerExeName);
                if (File.Exists(appUninstExe) &&
                    (string.IsNullOrWhiteSpace(selfExe) ||
                     !string.Equals(Path.GetFullPath(selfExe), Path.GetFullPath(appUninstExe), StringComparison.OrdinalIgnoreCase)))
                {
                    File.Delete(appUninstExe);
                }

                if (purgeData && Directory.Exists(Path.Combine(appSubDir, ".venv")))
                {
                    Directory.Delete(Path.Combine(appSubDir, ".venv"), recursive: true);
                }

                if (!Directory.EnumerateFileSystemEntries(appSubDir).Any())
                {
                    Directory.Delete(appSubDir, recursive: false);
                }
            }

            string[] appFolders = ["redroom", "scripts", "docs", "tests", "__pycache__"];
            foreach (string sub in appFolders)
            {
                string p = Path.Combine(installDir, sub);
                if (Directory.Exists(p))
                {
                    Directory.Delete(p, recursive: true);
                }
            }

            string[] appFiles =
            [
                "Redroom.exe",
                "Launch.bat",
                "mother.manifest.json",
                "pyproject.toml",
                "requirements.txt",
                "CHANGELOG.md",
                "README.md",
                "REDROOM_HELPER.md",
                "Run.bat",
                "Open Redroom.bat",
                "Manage Redroom Server.bat",
                "Redroom Media Engine.lnk",
                ".install_manifest.json",
            ];
            foreach (string fn in appFiles)
            {
                string fp = Path.Combine(installDir, fn);
                if (File.Exists(fp))
                {
                    File.Delete(fp);
                }
            }

            if (purgeData)
            {
                foreach (string d in new[] { "data", "logs", "cache", "backup", ".backups" })
                {
                    string dp = Path.Combine(installDir, d);
                    if (Directory.Exists(dp))
                    {
                        Directory.Delete(dp, recursive: true);
                    }
                }
                foreach (string uf in new[] { "config.json", "promoted_integrity.json" })
                {
                    string ufp = Path.Combine(installDir, uf);
                    if (File.Exists(ufp))
                    {
                        File.Delete(ufp);
                    }
                }
            }
            else
            {
                // Remove empty scaffolded data/logs folders if no user files were ever written
                foreach (string emptyCandidate in new[] { "data", "logs" })
                {
                    string ep = Path.Combine(installDir, emptyCandidate);
                    if (Directory.Exists(ep) && !Directory.EnumerateFileSystemEntries(ep).Any())
                    {
                        Directory.Delete(ep, recursive: false);
                    }
                }
            }

            string uninstExe = Path.Combine(installDir, UninstallerExeName);
            if (File.Exists(uninstExe) &&
                (string.IsNullOrWhiteSpace(selfExe) ||
                 !string.Equals(Path.GetFullPath(selfExe), Path.GetFullPath(uninstExe), StringComparison.OrdinalIgnoreCase)))
            {
                File.Delete(uninstExe);
            }

            if (!Directory.EnumerateFileSystemEntries(installDir).Any())
            {
                Directory.Delete(installDir, recursive: false);
            }
        }

        WriteLog(logDir, "INFO", $"Uninstalled Redroom v{meta.Version} from {installDir} (purge_data={purgeData}, test_mode={testMode}).");
        Console.WriteLine($"Uninstalled Redroom from {installDir}");
        return 0;
    }

    private static string VerifyEmbeddedPayload(EmbeddedMetadata meta)
    {
        if (meta.FileCount <= 0)
        {
            throw new InvalidOperationException("Embedded payload metadata reports 0 files (corrupt or empty installer build).");
        }

        using var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream(PayloadResourceName)
            ?? throw new InvalidOperationException("Embedded payload archive resource is not present in this executable.");
        byte[] hashBytes = SHA256.HashData(stream);
        string actualHex = Convert.ToHexString(hashBytes).ToLowerInvariant();
        if (!string.IsNullOrWhiteSpace(meta.PayloadSha256) &&
            !string.Equals(actualHex, meta.PayloadSha256.Trim(), StringComparison.OrdinalIgnoreCase))
        {
            throw new InvalidOperationException($"Payload SHA-256 mismatch: expected {meta.PayloadSha256}, computed {actualHex}.");
        }

        using var verifyStream = Assembly.GetExecutingAssembly().GetManifestResourceStream(PayloadResourceName)
            ?? throw new InvalidOperationException("Embedded payload archive resource is not present in this executable.");
        using var verifyZip = new ZipArchive(verifyStream, ZipArchiveMode.Read, leaveOpen: false);
        int fileEntries = 0;
        foreach (var entry in verifyZip.Entries)
        {
            if (!string.IsNullOrEmpty(entry.Name) || !entry.FullName.EndsWith('/'))
            {
                fileEntries++;
            }
        }
        if (fileEntries <= 0)
        {
            throw new InvalidOperationException("Embedded payload archive contains 0 file entries.");
        }

        return actualHex;
    }

    private static EmbeddedMetadata LoadMetadata()
    {
        using var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream(MetadataResourceName);
        if (stream == null)
        {
            string asmVer = Assembly.GetExecutingAssembly()
                .GetCustomAttribute<AssemblyInformationalVersionAttribute>()?.InformationalVersion ?? "0.1.23";
            int plusIdx = asmVer.IndexOf('+');
            if (plusIdx > 0)
            {
                asmVer = asmVer[..plusIdx];
            }
            return new EmbeddedMetadata("Redroom Media Engine", asmVer, "", 0);
        }

        var meta = JsonSerializer.Deserialize<EmbeddedMetadata>(stream);
        return meta ?? new EmbeddedMetadata("Redroom Media Engine", "0.1.23", "", 0);
    }

    private static string ResolveInstallDirectory(string? explicitDir, string? dataDir, bool testMode, bool silent, bool dryRun)
    {
        string? envInstallDir = Env("REDROOM_INSTALL_DIR");
        if (!string.IsNullOrWhiteSpace(explicitDir))
        {
            return Path.GetFullPath(explicitDir);
        }
        if (!string.IsNullOrWhiteSpace(envInstallDir))
        {
            return Path.GetFullPath(envInstallDir);
        }

        if (testMode && !string.IsNullOrWhiteSpace(dataDir))
        {
            string testRegJson = Path.Combine(dataDir, "uninstall-registry.json");
            if (File.Exists(testRegJson))
            {
                try
                {
                    using var doc = JsonDocument.Parse(File.ReadAllText(testRegJson, Encoding.UTF8));
                    if (doc.RootElement.TryGetProperty("InstallLocation", out var locProp) &&
                        locProp.ValueKind == JsonValueKind.String)
                    {
                        string? loc = locProp.GetString();
                        if (!string.IsNullOrWhiteSpace(loc))
                        {
                            return Path.GetFullPath(loc);
                        }
                    }
                }
                catch (Exception ex)
                {
                    Debug.WriteLine($"Test registry JSON read notice: {ex.Message}");
                }
            }
            return Path.GetFullPath(Path.Combine(dataDir, "installed_app"));
        }

        string? discoveredExisting = DiscoverExistingInstallLocation();
        string defaultDir = !string.IsNullOrWhiteSpace(discoveredExisting)
            ? discoveredExisting
            : ResolveDefaultProgramsInstallDir();

        if (!silent && !dryRun && !Console.IsInputRedirected)
        {
            Console.Write($"Target install directory [{defaultDir}]: ");
            string? entered = Console.ReadLine();
            if (!string.IsNullOrWhiteSpace(entered))
            {
                return Path.GetFullPath(entered.Trim());
            }
        }

        return Path.GetFullPath(defaultDir);
    }

    private static string ResolveDefaultProgramsInstallDir()
    {
        try
        {
            foreach (var drive in DriveInfo.GetDrives())
            {
                if (drive.IsReady &&
                    drive.DriveType == DriveType.Fixed &&
                    drive.Name.StartsWith("D", StringComparison.OrdinalIgnoreCase))
                {
                    return Path.Combine(drive.RootDirectory.FullName, "Programs", "Redroom");
                }
            }
        }
        catch (Exception ex)
        {
            Debug.WriteLine($"Drive enumeration notice: {ex.Message}");
        }

        string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        return Path.Combine(localAppData, "Programs", "Redroom");
    }

    private static string? DiscoverExistingInstallLocation()
    {
        if (OperatingSystem.IsWindows())
        {
            try
            {
                using var key = Registry.CurrentUser.OpenSubKey(UninstallRegistrySubKey, writable: false);
                string? regLoc = key?.GetValue("InstallLocation") as string;
                if (!string.IsNullOrWhiteSpace(regLoc) && Directory.Exists(regLoc))
                {
                    return Path.GetFullPath(regLoc);
                }
            }
            catch (Exception ex)
            {
                Debug.WriteLine($"Registry discovery notice: {ex.Message}");
            }
        }

        try
        {
            foreach (var drive in DriveInfo.GetDrives())
            {
                if (!drive.IsReady || drive.DriveType != DriveType.Fixed)
                {
                    continue;
                }
                string candidate = Path.Combine(drive.RootDirectory.FullName, "Programs", "Redroom");
                if (Directory.Exists(candidate) &&
                    (File.Exists(Path.Combine(candidate, "app", ".install_manifest.json")) ||
                     File.Exists(Path.Combine(candidate, ".install_manifest.json")) ||
                     File.Exists(Path.Combine(candidate, "app", "redroom", "__init__.py")) ||
                     File.Exists(Path.Combine(candidate, "redroom", "__init__.py"))))
                {
                    return Path.GetFullPath(candidate);
                }
            }
        }
        catch (Exception ex)
        {
            Debug.WriteLine($"Drive scan discovery notice: {ex.Message}");
        }

        return null;
    }

    internal static void ValidateContainment(string installDir, string? dataDir, string? logDir, bool testMode)
    {
        if (!testMode && string.IsNullOrWhiteSpace(dataDir))
        {
            return;
        }

        if (string.IsNullOrWhiteSpace(dataDir))
        {
            throw new InvalidOperationException("Fail-closed sandbox violation: --data-dir is required in --test-mode.");
        }

        string allowedData = EnsureTrailingSep(Path.GetFullPath(dataDir));
        string? allowedParent = Directory.GetParent(Path.GetFullPath(dataDir))?.FullName;
        string allowedSandbox = string.IsNullOrWhiteSpace(allowedParent)
            ? allowedData
            : EnsureTrailingSep(Path.GetFullPath(allowedParent));

        string normInstall = EnsureTrailingSep(Path.GetFullPath(installDir));
        if (!normInstall.StartsWith(allowedData, StringComparison.OrdinalIgnoreCase) &&
            !normInstall.StartsWith(allowedSandbox, StringComparison.OrdinalIgnoreCase))
        {
            throw new InvalidOperationException(
                $"Fail-closed sandbox containment violation: install target '{installDir}' escapes sandbox '{allowedSandbox}'.");
        }

        if (!string.IsNullOrWhiteSpace(logDir))
        {
            string normLog = EnsureTrailingSep(Path.GetFullPath(logDir));
            if (!normLog.StartsWith(allowedData, StringComparison.OrdinalIgnoreCase) &&
                !normLog.StartsWith(allowedSandbox, StringComparison.OrdinalIgnoreCase))
            {
                throw new InvalidOperationException(
                    $"Fail-closed sandbox containment violation: log directory '{logDir}' escapes sandbox '{allowedSandbox}'.");
            }
        }
    }

    private static void CreateShortcuts(string installDir, string? dataDir, bool testMode)
    {
        string targetExe = Path.Combine(installDir, "Redroom.exe");
        string iconPath = Path.Combine(installDir, "app", "redroom", "assets", "redroom.ico");

        if (testMode && !string.IsNullOrWhiteSpace(dataDir))
        {
            string virtualStartMenu = Path.Combine(dataDir, "virtual_shortcuts");
            Directory.CreateDirectory(virtualStartMenu);
            var shortcutMeta = new Dictionary<string, string>
            {
                ["name"] = "Redroom Media Engine.lnk",
                ["target"] = targetExe,
                ["working_directory"] = installDir,
                ["icon"] = iconPath,
            };
            File.WriteAllText(
                Path.Combine(virtualStartMenu, "Redroom Media Engine.shortcut.json"),
                JsonSerializer.Serialize(shortcutMeta, new JsonSerializerOptions { WriteIndented = true }),
                Encoding.UTF8);
            return;
        }

        if (!OperatingSystem.IsWindows())
        {
            return;
        }

        string startMenu = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
        if (!string.IsNullOrWhiteSpace(startMenu))
        {
            string smLnk = Path.Combine(startMenu, "Redroom Media Engine.lnk");
            WriteMinimalWindowsShortcut(smLnk, targetExe, installDir, iconPath);
        }

        string desktopDir = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
        if (!string.IsNullOrWhiteSpace(desktopDir))
        {
            string deskLnk = Path.Combine(desktopDir, "Redroom Media Engine.lnk");
            WriteMinimalWindowsShortcut(deskLnk, targetExe, installDir, iconPath);
        }
    }

    private static void RemoveShortcuts(string installDir, string? dataDir, bool testMode)
    {
        if (testMode && !string.IsNullOrWhiteSpace(dataDir))
        {
            string virtualDir = Path.Combine(dataDir, "virtual_shortcuts");
            if (Directory.Exists(virtualDir))
            {
                Directory.Delete(virtualDir, recursive: true);
            }
            return;
        }

        string localLnk = Path.Combine(installDir, "Redroom Media Engine.lnk");
        if (File.Exists(localLnk))
        {
            File.Delete(localLnk);
        }

        string startMenu = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
        if (!string.IsNullOrWhiteSpace(startMenu))
        {
            string smLnk = Path.Combine(startMenu, "Redroom Media Engine.lnk");
            if (File.Exists(smLnk))
            {
                File.Delete(smLnk);
            }
        }

        string desktopDir = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
        if (!string.IsNullOrWhiteSpace(desktopDir))
        {
            string deskLnk = Path.Combine(desktopDir, "Redroom Media Engine.lnk");
            if (File.Exists(deskLnk))
            {
                File.Delete(deskLnk);
            }
        }
    }

    /// <summary>
    /// Writes a standards-compliant [MS-SHLLINK] (.lnk) binary file pointing directly to Redroom.exe without spawning PowerShell or COM WScript.Shell.
    /// </summary>
    private static void WriteMinimalWindowsShortcut(string lnkPath, string targetPath, string workingDir, string iconPath)
    {
        string? dir = Path.GetDirectoryName(lnkPath);
        if (!string.IsNullOrEmpty(dir))
        {
            Directory.CreateDirectory(dir);
        }

        // HasWorkingDir (0x10) | HasArguments (0x20) | HasIconLocation (0x40) | IsUnicode (0x80) | ForceNoLinkInfo (0x100) | HasExpString (0x200)
        const uint linkFlags = 0x00000010 | 0x00000020 | 0x00000040 | 0x00000080 | 0x00000100 | 0x00000200;
        const uint swShowNormal = 1;
        string args = string.Empty;

        using var ms = new MemoryStream();
        using var bw = new BinaryWriter(ms, Encoding.Unicode, leaveOpen: true);

        // 76-byte ShellLinkHeader ([MS-SHLLINK] 2.1)
        bw.Write(0x0000004CU); // HeaderSize
        bw.Write(new Guid("00021401-0000-0000-C000-000000000046").ToByteArray()); // LinkCLSID
        bw.Write(linkFlags);
        bw.Write(0x00000020U); // FileAttributes (ARCHIVE)
        bw.Write(0UL); // CreationTime
        bw.Write(0UL); // AccessTime
        bw.Write(0UL); // WriteTime
        bw.Write(0U);  // FileSize
        bw.Write(0);   // IconIndex
        bw.Write(swShowNormal); // ShowCommand
        bw.Write((ushort)0); // HotKey
        bw.Write((ushort)0); // Reserved1
        bw.Write(0U);        // Reserved2
        bw.Write(0U);        // Reserved3

        // StringData: WORKING_DIR, COMMAND_LINE_ARGUMENTS, ICON_LOCATION
        WriteCountedUnicode(bw, workingDir);
        WriteCountedUnicode(bw, args);
        WriteCountedUnicode(bw, File.Exists(iconPath) ? iconPath : targetPath);

        // EnvironmentVariableDataBlock ([MS-SHLLINK] 2.5.4) -> 788 bytes pointing directly to targetPath (Redroom.exe)
        bw.Write(0x00000314U); // BlockSize (788)
        bw.Write(0xA0000001U); // BlockSignature
        byte[] ansiBuf = new byte[260];
        byte[] ansiBytes = Encoding.ASCII.GetBytes(targetPath.Length < 259 ? targetPath : targetPath[..258]);
        Array.Copy(ansiBytes, ansiBuf, Math.Min(ansiBytes.Length, 259));
        bw.Write(ansiBuf);

        byte[] uniBuf = new byte[520];
        byte[] uniBytes = Encoding.Unicode.GetBytes(targetPath.Length < 259 ? targetPath : targetPath[..258]);
        Array.Copy(uniBytes, uniBuf, Math.Min(uniBytes.Length, 518));
        bw.Write(uniBuf);

        // TerminalBlock
        bw.Write(0U);
        bw.Flush();

        File.WriteAllBytes(lnkPath, ms.ToArray());
    }

    private static void WriteCountedUnicode(BinaryWriter bw, string value)
    {
        bw.Write((ushort)value.Length);
        bw.Write(Encoding.Unicode.GetBytes(value));
    }

    private static void RegisterUninstaller(
        string installDir,
        string uninstallerPath,
        string? dataDir,
        bool testMode,
        EmbeddedMetadata meta)
    {
        var entries = new Dictionary<string, object>
        {
            ["DisplayName"] = meta.AppName,
            ["DisplayVersion"] = meta.Version,
            ["Publisher"] = "StreamItAll",
            ["InstallLocation"] = installDir,
            ["DisplayIcon"] = Path.Combine(installDir, "app", "redroom", "assets", "redroom.ico"),
            ["UninstallString"] = $"\"{uninstallerPath}\" --uninstall --install-dir \"{installDir}\"",
            ["QuietUninstallString"] = $"\"{uninstallerPath}\" --uninstall --silent --install-dir \"{installDir}\"",
            ["NoModify"] = 1,
            ["NoRepair"] = 1,
        };

        if (testMode && !string.IsNullOrWhiteSpace(dataDir))
        {
            Directory.CreateDirectory(dataDir);
            File.WriteAllText(
                Path.Combine(dataDir, "uninstall-registry.json"),
                JsonSerializer.Serialize(entries, new JsonSerializerOptions { WriteIndented = true }),
                Encoding.UTF8);
            return;
        }

        if (!OperatingSystem.IsWindows())
        {
            return;
        }

        using var key = Registry.CurrentUser.CreateSubKey(UninstallRegistrySubKey);
        if (key != null)
        {
            foreach (var kv in entries)
            {
                if (kv.Value is int dword)
                {
                    key.SetValue(kv.Key, dword, RegistryValueKind.DWord);
                }
                else
                {
                    key.SetValue(kv.Key, Convert.ToString(kv.Value) ?? "", RegistryValueKind.String);
                }
            }
        }
    }

    private static void RemoveUninstallerRegistration(string? dataDir, bool testMode)
    {
        if (testMode && !string.IsNullOrWhiteSpace(dataDir))
        {
            string regJson = Path.Combine(dataDir, "uninstall-registry.json");
            if (File.Exists(regJson))
            {
                File.Delete(regJson);
            }
            return;
        }

        if (!OperatingSystem.IsWindows())
        {
            return;
        }

        Registry.CurrentUser.DeleteSubKeyTree(UninstallRegistrySubKey, throwOnMissingSubKey: false);
    }

    internal static void ConfigureWindowsAutoStart(string installDir, bool enabled, string? logDir)
    {
        if (!OperatingSystem.IsWindows())
        {
            return;
        }
        try
        {
            using var key = Registry.CurrentUser.OpenSubKey(AutoStartRegistrySubKey, writable: true);
            if (key == null) return;
            if (enabled)
            {
                string launcherExe = Path.Combine(installDir, "Redroom.exe");
                key.SetValue(AutoStartValueName, $"\"{launcherExe}\" --no-browser", RegistryValueKind.String);
                WriteLog(logDir, "INFO", $"Registered Windows login autostart -> {launcherExe}");
            }
            else
            {
                key.DeleteValue(AutoStartValueName, throwOnMissingValue: false);
                WriteLog(logDir, "INFO", "Removed Windows login autostart.");
            }
        }
        catch (Exception ex)
        {
            WriteLog(logDir, "WARN", $"Could not update Windows autostart registry: {ex.Message}");
        }
    }

    internal static void TryLaunchInstalledRedroom(string installDir, string? logDir)
    {
        try
        {
            string launcherExe = Path.Combine(installDir, "Redroom.exe");
            if (!File.Exists(launcherExe)) return;
            Process.Start(new ProcessStartInfo
            {
                FileName = launcherExe,
                WorkingDirectory = installDir,
                UseShellExecute = true
            });
            WriteLog(logDir, "INFO", $"Launched Redroom via {launcherExe}.");
        }
        catch (Exception ex)
        {
            WriteLog(logDir, "WARN", $"Could not launch Redroom after setup: {ex.Message}");
        }
    }

    internal static void WriteLog(string? logDir, string level, string message)
    {
        if (string.IsNullOrWhiteSpace(logDir))
        {
            return;
        }
        try
        {
            Directory.CreateDirectory(logDir);
            string line = $"{DateTime.Now:yyyy-MM-dd HH:mm:ss.fff} [{level}] {message}{Environment.NewLine}";
            File.AppendAllText(Path.Combine(logDir, "installer.log"), line, Encoding.UTF8);
        }
        catch (Exception ex)
        {
            Debug.WriteLine($"Installer log sink warning: {ex.Message}");
        }
    }

    private static string EnsureTrailingSep(string p) =>
        p.EndsWith(Path.DirectorySeparatorChar) ? p : p + Path.DirectorySeparatorChar;

    private static string? Env(string key)
    {
        string? val = Environment.GetEnvironmentVariable(key);
        return string.IsNullOrWhiteSpace(val) ? null : val.Trim();
    }

    private static string? FirstNonEmpty(params string?[] candidates) =>
        candidates.FirstOrDefault(c => !string.IsNullOrWhiteSpace(c));

    private static bool IsTruthy(string? v) =>
        v != null && (v.Equals("1", StringComparison.OrdinalIgnoreCase) ||
                      v.Equals("true", StringComparison.OrdinalIgnoreCase) ||
                      v.Equals("yes", StringComparison.OrdinalIgnoreCase));

    private static void PrintBanner(EmbeddedMetadata meta)
    {
        Console.WriteLine("============================================================");
        Console.WriteLine($"  {meta.AppName} — Self-Contained Setup (v{meta.Version})");
        Console.WriteLine("============================================================");
    }

    private static void PrintUsage()
    {
        Console.WriteLine("Usage:");
        Console.WriteLine("  Redroom-Setup.exe [options]");
        Console.WriteLine("  Redroom-Setup.exe --silent [--install-dir <targetDir>]");
        Console.WriteLine("  Redroom-Setup.exe --verify");
        Console.WriteLine("  Redroom-Setup.exe --uninstall [--install-dir <targetDir>] [--purge-data]\n");
        Console.WriteLine("Options:");
        Console.WriteLine("  --install-dir|--target-dir <dir>  Target installation directory (default: %LOCALAPPDATA%\\Programs\\Redroom)");
        Console.WriteLine("  --silent|--quiet | --headless     Non-interactive execution without console prompts");
        Console.WriteLine("  --no-shortcuts                    Skip Start Menu and application folder .lnk creation");
        Console.WriteLine("  --verify                          Verify embedded payload SHA-256 without writing files");
        Console.WriteLine("  --uninstall                       Remove installed files, shortcuts, and Windows Uninstall entry");
        Console.WriteLine("  --purge-data                      Also delete local data/logs/cache directories on --uninstall");
        Console.WriteLine("  --data-dir <dir>                  Sandbox containment root (overrides REDROOM_DATA_DIR / DATA_DIR / APP_HOME)");
        Console.WriteLine("  --config <jsonPath>               JSON config override (overrides REDROOM_CONFIG_FILE / CONFIG_FILE)");
        Console.WriteLine("  --log-dir <dir>                   Directory for structured installer.log (overrides REDROOM_LOG_DIR / LOG_DIR)");
        Console.WriteLine("  --test-mode                       Enforce fail-closed sandbox containment & virtualize Registry/shortcuts");
        Console.WriteLine("  --dry-run                         Verify payload and print target path without mutating disk");
        Console.WriteLine("  --help | -h                       Show this help message");
    }

    private sealed class CliOptions
    {
        public string? InstallDir { get; set; }
        public string? DataDir { get; set; }
        public string? ConfigPath { get; set; }
        public string? LogDir { get; set; }
        public bool Uninstall { get; set; }
        public bool PurgeData { get; set; }
        public bool VerifyOnly { get; set; }
        public bool NoShortcuts { get; set; }
        public bool Silent { get; set; }
        public bool TestMode { get; set; }
        public bool DryRun { get; set; }
        public bool Headless { get; set; }
        public bool Help { get; set; }
    }

    private static CliOptions ParseArgs(string[] args)
    {
        var o = new CliOptions();
        for (int i = 0; i < args.Length; i++)
        {
            string a = args[i];
            switch (a)
            {
                case "--install-dir":
                case "--target-dir":
                    if (i + 1 >= args.Length) throw new ArgumentException($"{a} requires a directory path.");
                    o.InstallDir = args[++i];
                    break;
                case "--data-dir":
                    if (i + 1 >= args.Length) throw new ArgumentException("--data-dir requires a directory path.");
                    o.DataDir = args[++i];
                    break;
                case "--config":
                    if (i + 1 >= args.Length) throw new ArgumentException("--config requires a file path.");
                    o.ConfigPath = args[++i];
                    break;
                case "--log-dir":
                    if (i + 1 >= args.Length) throw new ArgumentException("--log-dir requires a directory path.");
                    o.LogDir = args[++i];
                    break;
                case "--uninstall":
                    o.Uninstall = true;
                    break;
                case "--purge-data":
                    o.PurgeData = true;
                    break;
                case "--verify":
                    o.VerifyOnly = true;
                    break;
                case "--no-shortcuts":
                    o.NoShortcuts = true;
                    break;
                case "--silent":
                case "--quiet":
                    o.Silent = true;
                    break;
                case "--test-mode":
                    o.TestMode = true;
                    break;
                case "--dry-run":
                    o.DryRun = true;
                    break;
                case "--headless":
                    o.Headless = true;
                    break;
                case "--upgrade":
                case "--repair":
                    break;
                case "-h":
                case "--help":
                case "help":
                    o.Help = true;
                    break;
                default:
                    throw new ArgumentException($"Unknown option: {a}. Pass --help for usage.");
            }
        }
        return o;
    }
}
