// @module: Redroom.Installer.RedroomInstallerRunner
// @purpose: Wraps Foundation StandardInstallerHost, InstallerEngineCore, and InstallerWizardForm with Redroom manifest v2, hooks, and Release ExitCode=2/3 guards.
// @depends-on: System, System.Collections.Generic, System.Diagnostics, System.Globalization, System.IO, System.Linq, System.Reflection, System.Threading, System.Threading.Tasks, System.Windows.Forms, Foundation.Core, Foundation.Installer
// @exports: RedroomInstallerRunner

using System.Diagnostics;
using System.Globalization;
using System.Reflection;
using System.Windows.Forms;
using Foundation.Core;
using Foundation.Installer;
#if DEBUG || REDROOM_TEST_AUTOMATION
using Foundation.Automation;
#endif

namespace Redroom.Installer;

public static class RedroomInstallerRunner
{
    internal const string EmbeddedPayloadName = "Redroom.Installer.Embedded.payload.zip";

    internal sealed record ParsedWrapperArgs(
        string[] HostArgs,
        string[] AutomationArgs,
        string? SnapshotDir,
        string? ManifestPathOverride,
        string? PayloadUrlOverride,
        string? PayloadSha256Override,
        bool AllowLoopbackHttp,
        bool ManagedBySuite,
        bool NoDaemonRestart);

    public static int Run(string[] args, string version, Assembly payloadAssembly)
    {
        args ??= Array.Empty<string>();
        Assembly resolvedAssembly = payloadAssembly ?? typeof(RedroomInstallerRunner).Assembly;

        if (!TryParseWrapperArgs(args, out ParsedWrapperArgs? parsed, out string? parseError) || parsed is null)
        {
            Console.Error.WriteLine($"[ERROR] {parseError ?? "Invalid installer CLI arguments."}");
            return 2;
        }

        try
        {
            SandboxResolution earlySandbox = SandboxEnvironmentSeam.ResolveCurrent();
            if (earlySandbox.IsSandboxActive)
                SandboxEnvironmentSeam.ValidateResolution(earlySandbox);

            InstallerAppDescriptor effectiveDescriptor = ResolveEffectiveDescriptor(
                version,
                resolvedAssembly,
                parsed.ManifestPathOverride,
                parsed.PayloadUrlOverride,
                parsed.PayloadSha256Override);

            InstallerCliOptions cli;
            try
            {
                cli = InstallerEngine.ParseCliArgs(parsed.HostArgs, effectiveDescriptor);
            }
            catch (Exception ex) when (ex is ArgumentException or FormatException)
            {
                Console.Error.WriteLine($"Setup argument error: {ex.Message}");
                return 2;
            }

            if (cli.ShowVersion || cli.ShowHelp)
            {
                return StandardInstallerHost.RunWithResult(effectiveDescriptor, parsed.HostArgs, resolvedAssembly).ExitCode;
            }

            var ctx = new InstallerRuntimeContext(
                cliDataDir: cli.DataDir,
                cliConfigPath: cli.ConfigPath,
                cliLogDir: cli.LogDir,
                dryRun: cli.DryRun,
                envPrefix: effectiveDescriptor.EnvPrefix);

            bool isSuiteManaged = parsed.ManagedBySuite ||
                                  !string.IsNullOrWhiteSpace(cli.SuiteDir) ||
                                  !string.IsNullOrWhiteSpace(ctx.ConfigOverride?.SuiteInstallDir);

            if (isSuiteManaged)
            {
                effectiveDescriptor = effectiveDescriptor with { AllowAutoStart = false };
            }

            bool wantGuiForAutomation =
#if DEBUG || REDROOM_TEST_AUTOMATION
                parsed.AutomationArgs.Length > 0;
#else
                false;
#endif
            bool isInteractiveGui = !cli.Silent &&
                                    !cli.DryRun &&
                                    !cli.VerifyOnly &&
                                    (string.IsNullOrWhiteSpace(cli.InstallDir) || wantGuiForAutomation) &&
                                    (!ctx.IsIsolatedTestProcess || wantGuiForAutomation) &&
                                    OperatingSystem.IsWindows();

            if (isInteractiveGui)
            {
                return RunWrappedGuiWizard(
                    effectiveDescriptor,
                    ctx,
                    cli,
                    parsed,
                    isSuiteManaged,
                    resolvedAssembly);
            }

            if (!cli.VerifyOnly && !cli.DryRun)
            {
                var preEngine = new InstallerEngine(effectiveDescriptor, ctx, resolvedAssembly);
                string resolvedTarget = preEngine.ValidateAndNormalizeInstallDirectory(cli.InstallDir);
                _ = RedroomInstallerHooks.RunPreOperationHooks(
                    ctx,
                    resolvedTarget,
                    cli.Uninstall,
                    isSuiteManaged);
            }

            bool useOverrideRunner = !cli.Uninstall &&
                                     effectiveDescriptor.IsOnlineSetup &&
                                     (parsed.AllowLoopbackHttp ||
                                      !string.IsNullOrWhiteSpace(parsed.ManifestPathOverride) ||
                                      !string.IsNullOrWhiteSpace(parsed.PayloadUrlOverride) ||
                                      !string.IsNullOrWhiteSpace(parsed.PayloadSha256Override));

            InstallerHostRunResult hostResult = useOverrideRunner
                ? RunCliWithEngineOverrides(effectiveDescriptor, ctx, cli, parsed.AllowLoopbackHttp, resolvedAssembly)
                : StandardInstallerHost.RunWithResult(effectiveDescriptor, parsed.HostArgs, resolvedAssembly);

            if (hostResult.ExitCode == 0 && !cli.VerifyOnly && !cli.DryRun)
            {
                string? installedDir = hostResult.OperationResult?.InstallDirectory
                    ?? ResolveEffectiveTargetDir(effectiveDescriptor, ctx, cli, resolvedAssembly);
                InstallManifest? installManifest = InstallerEngine.TryReadInstallManifest(installedDir);
                string? effectiveSuite = !string.IsNullOrWhiteSpace(cli.SuiteDir)
                    ? cli.SuiteDir
                    : (installManifest?.SuiteInstallDir ?? ctx.ConfigOverride?.SuiteInstallDir);
                string effectiveProfile = !string.IsNullOrWhiteSpace(cli.ProfileId)
                    ? cli.ProfileId
                    : (installManifest?.InstallProfile ?? effectiveDescriptor.DefaultProfile);
                bool effectiveMigrate = cli.MigrateLegacy || (installManifest?.MigrateLegacy ?? false);

                RedroomInstallerHooks.RunPostOperationHooksAsync(
                    ctx,
                    effectiveDescriptor,
                    installedDir,
                    effectiveSuite,
                    effectiveProfile,
                    cli.Uninstall,
                    isSuiteManaged || !string.IsNullOrWhiteSpace(effectiveSuite),
                    effectiveMigrate,
                    CancellationToken.None).GetAwaiter().GetResult();
            }

            return hostResult.ExitCode;
        }
        catch (Exception ex) when (SandboxEnvironmentSeam.IsContainmentViolation(ex))
        {
            Console.Error.WriteLine($"[ERROR] {ex.Message}");
            return SandboxEnvironmentSeam.ContainmentExitCode;
        }
    }

    internal static InstallerAppDescriptor CreateBaseDescriptor(string version) => new(
        ProductName: "Redroom",
        DisplayName: "Redroom",
        Publisher: "StreamItAll",
        Version: string.IsNullOrWhiteSpace(version) ? Program.DefaultFallbackVersion : version.Trim(),
        MainExecutableRelativePath: "Redroom.exe",
        Subtitle: "Autonomous Physical-Media Disc-Rip Ingestion, Subtitle OCR & Promotion Engine (MPL-2.0)",
        EmbeddedPayloadResourceName: EmbeddedPayloadName,
        BrandAccentHex: "#EF4444",
        AllowAutoStart: true,
        StudioName: "StreamItAll",
        SuiteName: "Mother",
        UmbrellaSubpath: Path.Combine("StreamItAll", "Mother", "Redroom"),
        DefaultProfile: "full",
        AllowLegacyMigration: true);

    internal static InstallerAppDescriptor ResolveEffectiveDescriptor(
        string version,
        Assembly payloadAssembly,
        string? manifestPathOverride,
        string? payloadUrlOverride,
        string? payloadSha256Override)
    {
        InstallerAppDescriptor descriptor = CreateBaseDescriptor(version);
        InstallerMarkupManifest? markup = null;

#if DEBUG || REDROOM_TEST_AUTOMATION
        if (!string.IsNullOrWhiteSpace(manifestPathOverride))
        {
            markup = InstallerManifestStore.LoadFromFile(manifestPathOverride);
        }
#else
        _ = manifestPathOverride;
#endif
        markup ??= InstallerManifestStore.TryLoadFromDirectoryOrAssembly(AppContext.BaseDirectory, payloadAssembly);
        if (markup is not null)
        {
            descriptor = InstallerManifestStore.ApplyToDescriptor(descriptor, markup);
        }

        if (payloadAssembly.GetManifestResourceInfo(EmbeddedPayloadName) != null)
        {
            descriptor = descriptor with { InstallerDeliveryKind = InstallerDeliveryKinds.OfflineSetup };
        }

#if DEBUG || REDROOM_TEST_AUTOMATION
        if (!string.IsNullOrWhiteSpace(payloadUrlOverride))
        {
            string trimmedUrl = payloadUrlOverride.Trim();
            descriptor = descriptor with { PayloadDownloadUrl = trimmedUrl };

            if (Uri.TryCreate(trimmedUrl, UriKind.Absolute, out Uri? uri) &&
                Path.GetFileName(uri.AbsolutePath.TrimEnd('/')).EndsWith(".zip", StringComparison.OrdinalIgnoreCase))
            {
                string urlFileName = Path.GetFileName(uri.AbsolutePath.TrimEnd('/'));
                IReadOnlyList<InstallerPayloadAsset> updatedAssets = descriptor.PayloadAssets is { Count: > 0 } existing
                    ? existing.Select((a, idx) => idx == 0 ? a with { FileName = urlFileName } : a).ToList()
                    : [new InstallerPayloadAsset("*", urlFileName, 0, string.Empty, string.Empty)];
                descriptor = descriptor with { PayloadAssets = updatedAssets };
            }
        }

        if (!string.IsNullOrWhiteSpace(payloadSha256Override))
        {
            string cleanSha = payloadSha256Override.Trim().ToLowerInvariant();
            IReadOnlyList<InstallerPayloadAsset> updatedAssets = descriptor.PayloadAssets is { Count: > 0 } existing
                ? existing.Select((a, idx) => idx == 0 ? a with { ExpectedSha256 = cleanSha, ExpectedSizeBytes = 0 } : a).ToList()
                : [new InstallerPayloadAsset("*", $"Redroom-v{descriptor.Version}-win-x64-Portable.zip", 0, cleanSha, string.Empty)];
            descriptor = descriptor with { PayloadAssets = updatedAssets };
        }
#else
        _ = payloadUrlOverride;
        _ = payloadSha256Override;
#endif

        return descriptor;
    }

    private static int RunWrappedGuiWizard(
        InstallerAppDescriptor descriptor,
        InstallerRuntimeContext ctx,
        InstallerCliOptions cli,
        ParsedWrapperArgs parsed,
        bool initialSuiteManaged,
        Assembly payloadAssembly)
    {
        InitializeWinFormsHost();
        var fullEngine = new InstallerEngine(descriptor, ctx, payloadAssembly)
        {
            AllowLoopbackHttpForTesting = parsed.AllowLoopbackHttp || IsLoopbackUrlAllowed(descriptor.PayloadDownloadUrl, ctx)
        };
        string defaultInstallDir = !string.IsNullOrWhiteSpace(cli.InstallDir)
            ? fullEngine.ValidateAndNormalizeInstallDirectory(cli.InstallDir)
            : fullEngine.ResolveDefaultInstallDirectory();

        if (cli.Uninstall)
        {
            using var uninstallWizard = new InstallerWizardForm(
                engine: fullEngine,
                ctx: ctx,
                initialInstallDir: defaultInstallDir,
                externalPayloadPath: cli.PayloadPath,
                isUninstallMode: true,
                initialCreateShortcuts: false,
                initialAutoStart: false,
                initialLaunchAfter: false,
                initialPurgeData: cli.PurgeData,
                initialProfileId: cli.ProfileId,
                initialSecondaryDir: null,
                secondaryFlagName: null,
                initialMigrateLegacy: false,
                showLegacyMigration: false,
                payloadAssembly: payloadAssembly,
                offlineBundlePath: cli.OfflineBundlePath);

            _ = RedroomInstallerHooks.RunPreOperationHooks(ctx, defaultInstallDir, isUninstall: true, isSuiteManaged: initialSuiteManaged);
#if DEBUG || REDROOM_TEST_AUTOMATION
            using AutomationLoopbackServer? autoSrv = AutomationCliHelper.TryCreateFromArgs(
                "redroom-installer",
                parsed.AutomationArgs,
                uninstallWizard,
                allowedSnapshotRoot: ResolveSnapshotRoot(ctx, parsed.SnapshotDir));
            if (autoSrv is not null)
                uninstallWizard.Shown += (_, _) => autoSrv.Start();
#endif
            Application.Run(uninstallWizard);
            if (uninstallWizard.ExitCode == 0)
            {
                RedroomInstallerHooks.RunPostOperationHooksAsync(
                    ctx,
                    descriptor,
                    uninstallWizard.InstallDirTextBox.Text.Trim(),
                    explicitSuiteDir: null,
                    profileId: null,
                    isUninstall: true,
                    isSuiteManaged: initialSuiteManaged,
                    migrateLegacy: false,
                    CancellationToken.None).GetAwaiter().GetResult();
            }
            return uninstallWizard.ExitCode;
        }

        InstallerThemeOptions theme = BuildThemeOptions(descriptor, defaultInstallDir, cli.SecondaryDir ?? ctx.ConfigOverride?.SuiteInstallDir);
        var coreEngine = new InstallerEngineCore(theme, new AppEnvironment("redroom", parsed.HostArgs, AppContext.BaseDirectory), ctx.Registry);

        InstallerWizardForm? wizard = null;
        wizard = new InstallerWizardForm(
            coreEngine,
            isUninstallMode: false,
            initialInstallDir: defaultInstallDir,
            customInstallAction: async (ct, reportProgress) =>
            {
                string chosenDir = wizard?.InstallDirTextBox.Text.Trim() ?? defaultInstallDir;
                string chosenSuite = wizard?.SecondaryInstallDir ?? string.Empty;
                string chosenProfile = wizard?.SelectedProfileId ?? descriptor.DefaultProfile;
                bool chosenShortcuts = wizard?.ShortcutsCheckBox.Checked ?? !cli.NoShortcuts;
                bool chosenAutoStart = wizard?.AutoStartCheckBox.Checked ?? (descriptor.AllowAutoStart && cli.AutoStart);
                bool chosenMigrate = wizard?.MigrateLegacyChecked ?? cli.MigrateLegacy;
                bool suiteActive = initialSuiteManaged || !string.IsNullOrWhiteSpace(chosenSuite);

                var stepProgress = new Progress<string>(msg => reportProgress(45, msg));
                reportProgress(10, "Stopping running Redroom instances...");
                _ = RedroomInstallerHooks.RunPreOperationHooks(ctx, chosenDir, isUninstall: false, isSuiteManaged: suiteActive, stepProgress);

                InstallerAppDescriptor runDesc = suiteActive ? descriptor with { AllowAutoStart = false } : descriptor;
                var runEngine = new InstallerEngine(runDesc, ctx, payloadAssembly)
                {
                    AllowLoopbackHttpForTesting = fullEngine.AllowLoopbackHttpForTesting
                };

                var installOpts = new InstallerInstallOptions(
                    ExplicitInstallDir: chosenDir,
                    CreateShortcuts: chosenShortcuts,
                    RegisterAutoStart: runDesc.AllowAutoStart && chosenAutoStart,
                    ExternalPayloadPath: cli.PayloadPath,
                    InstallProfile: chosenProfile,
                    SecondaryInstallDir: string.IsNullOrWhiteSpace(chosenSuite) ? null : chosenSuite,
                    SecondaryFlagName: string.IsNullOrWhiteSpace(chosenSuite) ? null : "--suite-dir",
                    MigrateLegacy: chosenMigrate)
                {
                    OfflineBundlePath = cli.OfflineBundlePath
                };

                InstallerOperationResult opRes = await Task.Run(
                    () => runEngine.InstallAsync(installOpts, ct, stepProgress),
                    ct).ConfigureAwait(false);

                if (opRes.Success)
                {
                    reportProgress(92, "Finalizing Redroom suite metadata and cleanup...");
                    await RedroomInstallerHooks.RunPostOperationHooksAsync(
                        ctx,
                        runDesc,
                        opRes.InstallDirectory,
                        string.IsNullOrWhiteSpace(chosenSuite) ? null : chosenSuite,
                        chosenProfile,
                        isUninstall: false,
                        isSuiteManaged: suiteActive,
                        migrateLegacy: chosenMigrate,
                        ct).ConfigureAwait(false);
                    reportProgress(100, opRes.Message);
                }

                return new FoundationInstallResult(
                    opRes.Success,
                    opRes.InstallDirectory,
                    opRes.PayloadSha256,
                    opRes.FileCount,
                    opRes.Message,
                    opRes.WasRunningBeforeInstall);
            },
            initialProfileId: cli.ProfileId ?? descriptor.DefaultProfile,
            initialSecondaryDir: cli.SecondaryDir ?? ctx.ConfigOverride?.SuiteInstallDir,
            initialMigrateLegacy: cli.MigrateLegacy || (ctx.ConfigOverride?.MigrateLegacy ?? false),
            showLegacyMigration: descriptor.AllowLegacyMigration,
            payloadAssembly: payloadAssembly);

#if DEBUG || REDROOM_TEST_AUTOMATION
        using AutomationLoopbackServer? automationServer = AutomationCliHelper.TryCreateFromArgs(
            "redroom-installer",
            parsed.AutomationArgs,
            wizard,
            allowedSnapshotRoot: ResolveSnapshotRoot(ctx, parsed.SnapshotDir));
        if (automationServer is not null)
            wizard.Shown += (_, _) => automationServer.Start();
#endif

        Application.Run(wizard);
        return wizard.ExitCode;
    }

    private static InstallerThemeOptions BuildThemeOptions(
        InstallerAppDescriptor descriptor,
        string defaultInstallDir,
        string? defaultSuiteDir)
    {
        var profiles = new List<InstallerProfileOption>
        {
            new("lightweight", InstallerProfileKind.Lightweight, "Lightweight", "Core Redroom runtime & scripts."),
            new("full", InstallerProfileKind.Full, "Full Suite App", "Complete bundle with embedded Python 3.13 & offline packages.", IsDefault: true)
        };

        SecondaryPathPickerOptions picker = descriptor.SecondaryPickers?.FirstOrDefault()
            ?? new SecondaryPathPickerOptions(
                FlagName: "--suite-dir",
                Label: "Mother Suite Directory (Optional):",
                DefaultPath: defaultSuiteDir ?? string.Empty,
                Placeholder: "%LOCALAPPDATA%\\Programs\\StreamItAll\\Mother",
                Tooltip: "Root umbrella directory containing Mother and installed sister applications.");

        if (!string.IsNullOrWhiteSpace(defaultSuiteDir))
        {
            picker = picker with { DefaultPath = defaultSuiteDir };
        }

        return new InstallerThemeOptions
        {
            AppId = "redroom",
            DisplayName = descriptor.DisplayName,
            Version = descriptor.Version,
            Subtitle = descriptor.EffectiveSubtitle,
            BrandAccentHex = descriptor.BrandAccentHex ?? "#EF4444",
            SurfaceBackdropHex = descriptor.SurfaceBackdropHex ?? "#0E0E10",
            SurfaceCardHex = descriptor.SurfaceCardHex ?? "#18181B",
            TextPrimaryHex = descriptor.TextPrimaryHex ?? "#ECEFF4",
            BorderHex = descriptor.BorderHex ?? "#27272A",
            WindowIconResource = descriptor.IconPath,
            HeaderLogoResource = descriptor.LogoPath,
            DefaultInstallDir = defaultInstallDir,
            ExecutableFileName = "Redroom.exe",
            UninstallerFileName = descriptor.UninstallerExeName,
            BootstrapSharedSuiteDaemon = false,
            AllowAutoStart = descriptor.AllowAutoStart,
            StudioName = descriptor.StudioName,
            SuiteName = descriptor.SuiteName,
            UmbrellaSubpath = descriptor.UmbrellaSubpath,
            AvailableProfiles = profiles,
            DefaultProfileId = descriptor.DefaultProfile,
            SupportedProfiles = descriptor.SupportedProfiles ?? new[] { "lightweight", "full", "custom" },
            LayoutMode = descriptor.LayoutMode,
            Buttons = descriptor.Buttons,
            Tooltips = descriptor.Tooltips,
            SecondaryPathPicker = picker,
            SecondaryPickers = new[] { picker },
            AllowLegacyMigration = descriptor.AllowLegacyMigration,
            InstallerDeliveryKind = descriptor.InstallerDeliveryKind,
            PayloadDownloadUrl = descriptor.PayloadDownloadUrl,
            PayloadAssets = descriptor.PayloadAssets
        };
    }

    private static InstallerHostRunResult RunCliWithEngineOverrides(
        InstallerAppDescriptor descriptor,
        InstallerRuntimeContext ctx,
        InstallerCliOptions cli,
        bool allowLoopbackOverride,
        Assembly payloadAssembly)
    {
        try
        {
            bool allowLoopback = allowLoopbackOverride || IsLoopbackUrlAllowed(descriptor.PayloadDownloadUrl, ctx);
            var engine = new InstallerEngine(descriptor, ctx, payloadAssembly)
            {
                AllowLoopbackHttpForTesting = allowLoopback
            };

            if (cli.VerifyOnly)
            {
                var verify = RunSync(() => engine.VerifyPayloadAsync(cli.PayloadPath, cli.OfflineBundlePath, cli.ProfileId));
                Console.WriteLine(verify.Message);
                return new InstallerHostRunResult(verify.Valid ? 0 : 1, ctx.LogDirectory);
            }

            bool autoStart = descriptor.AllowAutoStart && cli.AutoStart;
            bool migrateLegacy = cli.MigrateLegacy || (ctx.ConfigOverride?.MigrateLegacy ?? false);
            var opts = new InstallerInstallOptions(
                ExplicitInstallDir: cli.InstallDir,
                CreateShortcuts: !cli.NoShortcuts,
                RegisterAutoStart: autoStart,
                ExternalPayloadPath: cli.PayloadPath,
                InstallProfile: cli.ProfileId,
                SecondaryInstallDir: cli.SecondaryDir,
                SecondaryFlagName: cli.SecondaryFlagName,
                MigrateLegacy: migrateLegacy)
            {
                OfflineBundlePath = cli.OfflineBundlePath
            };

            InstallerOperationResult res = RunSync(() => engine.InstallAsync(opts));
            Console.WriteLine(res.Message);
            if (!res.Success)
                return new InstallerHostRunResult(1, ctx.LogDirectory, res);

            if ((cli.LaunchAfter || res.WasRunningBeforeInstall) && !cli.NoLaunch && !cli.DryRun && !ctx.ShouldSuppressHostMutations)
            {
                string installedExe = engine.ResolveInstalledExecutablePath(res.InstallDirectory);
                if (ctx.IsSandboxActive)
                    installedExe = SandboxEnvironmentSeam.AssertSandboxPathIfActive(installedExe, ctx.Sandbox);
                if (File.Exists(installedExe))
                {
                    Process.Start(new ProcessStartInfo
                    {
                        FileName = installedExe,
                        WorkingDirectory = res.InstallDirectory,
                        UseShellExecute = true
                    });
                }
            }

            return new InstallerHostRunResult(0, ctx.LogDirectory, res);
        }
        catch (Exception ex) when (SandboxEnvironmentSeam.IsContainmentViolation(ex))
        {
            ctx.WriteLog("ERROR", $"Sandbox containment violation (ExitCode=3): {ex.Message}");
            Console.Error.WriteLine($"[ERROR] {ex.Message}");
            return new InstallerHostRunResult(SandboxEnvironmentSeam.ContainmentExitCode, ctx.LogDirectory);
        }
        catch (Exception ex)
        {
            ctx.WriteLog("ERROR", $"Setup failed: {ex.Message}");
            Console.Error.WriteLine($"Setup error: {ex.Message}");
            return new InstallerHostRunResult(1, ctx.LogDirectory);
        }
    }

    internal static bool TryParseWrapperArgs(string[] args, out ParsedWrapperArgs? parsed, out string? errorMessage)
    {
        var host = new List<string>(args.Length);
        var auto = new List<string>();
        string? snapshotDir = null;
        string? manifestPath = null;
        string? payloadUrl = null;
        string? payloadSha256 = null;
        bool allowLoopback = false;
        bool managedBySuite = false;
        bool noDaemonRestart = false;
        bool sawDisallowedReleaseFlag = false;
        errorMessage = null;
        parsed = null;

        for (int i = 0; i < args.Length; i++)
        {
            string raw = args[i] ?? string.Empty;
            string trimmed = raw.Trim();

            if (TryMatchKeyValue(args, ref i, trimmed, "--automation-port", out string? portVal, out bool missingPort))
            {
                sawDisallowedReleaseFlag = true;
                if (missingPort || !int.TryParse(portVal, NumberStyles.Integer, CultureInfo.InvariantCulture, out int portNum) || portNum < 0 || portNum > 65535)
                {
                    errorMessage = "Option '--automation-port' requires an integer port between 0 and 65535.";
                    return false;
                }
                auto.Add("--automation-port");
                auto.Add(portNum.ToString(CultureInfo.InvariantCulture));
                continue;
            }
            if (TryMatchKeyValue(args, ref i, trimmed, "--automation-token", out string? tokenVal, out bool missingToken))
            {
                sawDisallowedReleaseFlag = true;
                if (missingToken || string.IsNullOrWhiteSpace(tokenVal))
                {
                    errorMessage = "Option '--automation-token' requires a non-empty token.";
                    return false;
                }
                auto.Add("--automation-token");
                auto.Add(tokenVal.Trim());
                continue;
            }
            if (TryMatchKeyValue(args, ref i, trimmed, "--automation-snapshot-dir", out string? snapVal, out bool missingSnap) ||
                TryMatchKeyValue(args, ref i, trimmed, "--snapshot-dir", out snapVal, out missingSnap))
            {
                sawDisallowedReleaseFlag = true;
                if (missingSnap || string.IsNullOrWhiteSpace(snapVal))
                {
                    errorMessage = "Option '--automation-snapshot-dir' requires a directory path.";
                    return false;
                }
                snapshotDir = Path.GetFullPath(snapVal.Trim());
                continue;
            }
            if (TryMatchKeyValue(args, ref i, trimmed, "--manifest", out string? manVal, out bool missingMan))
            {
                sawDisallowedReleaseFlag = true;
                if (missingMan || string.IsNullOrWhiteSpace(manVal))
                {
                    errorMessage = "Option '--manifest' requires a file path.";
                    return false;
                }
                manifestPath = Path.GetFullPath(manVal.Trim());
                continue;
            }
            if (TryMatchKeyValue(args, ref i, trimmed, "--payload-url", out string? urlVal, out bool missingUrl))
            {
                sawDisallowedReleaseFlag = true;
                if (missingUrl || string.IsNullOrWhiteSpace(urlVal))
                {
                    errorMessage = "Option '--payload-url' requires a URL.";
                    return false;
                }
                payloadUrl = urlVal.Trim();
                continue;
            }
            if (TryMatchKeyValue(args, ref i, trimmed, "--payload-sha256", out string? shaVal, out bool missingSha))
            {
                sawDisallowedReleaseFlag = true;
                if (missingSha || string.IsNullOrWhiteSpace(shaVal))
                {
                    errorMessage = "Option '--payload-sha256' requires a 64-char SHA-256 hex digest.";
                    return false;
                }
                payloadSha256 = shaVal.Trim();
                continue;
            }
            if (trimmed.Equals("--allow-loopback-http", StringComparison.OrdinalIgnoreCase))
            {
                sawDisallowedReleaseFlag = true;
                allowLoopback = true;
                continue;
            }
            if (trimmed.Equals("--managed-by-suite", StringComparison.OrdinalIgnoreCase) ||
                trimmed.Equals("--managed-by-mother", StringComparison.OrdinalIgnoreCase))
            {
                managedBySuite = true;
                continue;
            }
            if (trimmed.Equals("--no-daemon-restart", StringComparison.OrdinalIgnoreCase))
            {
                noDaemonRestart = true;
                host.Add("--no-launch");
                continue;
            }
            if (trimmed.Equals("--no-pause", StringComparison.OrdinalIgnoreCase) ||
                trimmed.Equals("/S", StringComparison.OrdinalIgnoreCase))
            {
                host.Add("--silent");
                continue;
            }
            if (trimmed.Equals("--upgrade", StringComparison.OrdinalIgnoreCase) ||
                trimmed.Equals("--repair", StringComparison.OrdinalIgnoreCase))
            {
                continue;
            }

            host.Add(raw);
        }

#if !(DEBUG || REDROOM_TEST_AUTOMATION)
        if (sawDisallowedReleaseFlag)
        {
            errorMessage = "Automation and manifest/URL/SHA-256 overrides are disabled in Release builds (fail-closed ExitCode=2).";
            return false;
        }
#else
        _ = sawDisallowedReleaseFlag;
#endif

        parsed = new ParsedWrapperArgs(
            host.ToArray(),
            auto.ToArray(),
            snapshotDir,
            manifestPath,
            payloadUrl,
            payloadSha256,
            allowLoopback,
            managedBySuite,
            noDaemonRestart);
        return true;
    }

    private static bool TryMatchKeyValue(
        string[] args,
        ref int index,
        string trimmed,
        string flagName,
        out string? value,
        out bool missingValue)
    {
        value = null;
        missingValue = false;
        if (trimmed.Equals(flagName, StringComparison.OrdinalIgnoreCase))
        {
            if (index + 1 >= args.Length || string.IsNullOrWhiteSpace(args[index + 1]))
            {
                missingValue = true;
                return true;
            }
            index++;
            value = args[index].Trim();
            return true;
        }
        if (trimmed.StartsWith(flagName + "=", StringComparison.OrdinalIgnoreCase))
        {
            string rawVal = trimmed[(flagName.Length + 1)..].Trim().Trim('"');
            if (string.IsNullOrWhiteSpace(rawVal))
            {
                missingValue = true;
                return true;
            }
            value = rawVal;
            return true;
        }
        return false;
    }

    private static bool IsLoopbackUrlAllowed(string? url, InstallerRuntimeContext ctx)
    {
        if (string.IsNullOrWhiteSpace(url) || !Uri.TryCreate(url, UriKind.Absolute, out Uri? uri) || !uri.IsLoopback)
            return false;
#if DEBUG || REDROOM_TEST_AUTOMATION
        return true;
#else
        return ctx.IsStage1Isolated || ctx.IsSandboxActive;
#endif
    }

#if DEBUG || REDROOM_TEST_AUTOMATION
    private static string? ResolveSnapshotRoot(InstallerRuntimeContext ctx, string? explicitDir) =>
        explicitDir
        ?? Environment.GetEnvironmentVariable("REDROOM_AUTOMATION_SNAPSHOT_ROOT")
        ?? (ctx.IsSandboxActive ? ctx.Sandbox.SandboxRoot : null);
#endif

    private static string ResolveEffectiveTargetDir(
        InstallerAppDescriptor descriptor,
        InstallerRuntimeContext ctx,
        InstallerCliOptions cli,
        Assembly payloadAssembly)
    {
        if (!string.IsNullOrWhiteSpace(cli.InstallDir))
            return Path.GetFullPath(cli.InstallDir.Trim());
        string? fromReg = ctx.Registry.GetValue(
            PlatformRegistryHive.CurrentUser,
            descriptor.WindowsUninstallRegistrySubKey,
            "InstallLocation")?.AsString();
        if (!string.IsNullOrWhiteSpace(fromReg))
            return fromReg;
        return new InstallerEngine(descriptor, ctx, payloadAssembly).ResolveDefaultInstallDirectory();
    }

    private static T RunSync<T>(Func<Task<T>> action) =>
        SynchronizationContext.Current != null
            ? Task.Run(action).GetAwaiter().GetResult()
            : action().GetAwaiter().GetResult();

    private static void InitializeWinFormsHost()
    {
        try
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.SetHighDpiMode(HighDpiMode.PerMonitorV2);
        }
        catch (InvalidOperationException ex)
        {
            Debug.WriteLine($"WinForms init notice: {ex.Message}");
        }
    }
}
