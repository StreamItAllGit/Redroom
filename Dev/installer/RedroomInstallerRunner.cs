// @module: Redroom.Installer.RedroomInstallerRunner
// @purpose: Pure-async runner orchestrating StandardInstallerHost CLI mode, STA WinForms wizard execution, engine overrides, and Release ExitCode=2/3 guards.
// @depends-on: System, System.Diagnostics, System.IO, System.Reflection, System.Threading, System.Threading.Tasks, System.Windows.Forms, Foundation.Core, Foundation.Installer
// @exports: RedroomInstallerRunner

using System.Diagnostics;
using System.Reflection;
using System.Windows.Forms;
using Foundation.Core;
using Foundation.Installer;
#if DEBUG || REDROOM_TEST_AUTOMATION
using Foundation.Automation;
#endif

namespace Redroom.Installer;

public static partial class RedroomInstallerRunner
{
    internal const string EmbeddedPayloadName = "Redroom.Installer.Embedded.payload.zip";

    public static async Task<int> RunAsync(string[] args, string version, Assembly payloadAssembly)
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
                return await RunWrappedGuiWizardAsync(
                    effectiveDescriptor,
                    ctx,
                    cli,
                    parsed,
                    isSuiteManaged,
                    resolvedAssembly).ConfigureAwait(false);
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
                ? await RunCliWithEngineOverridesAsync(effectiveDescriptor, ctx, cli, parsed.AllowLoopbackHttp, resolvedAssembly).ConfigureAwait(false)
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

                await RedroomInstallerHooks.RunPostOperationHooksAsync(
                    ctx,
                    effectiveDescriptor,
                    installedDir,
                    effectiveSuite,
                    effectiveProfile,
                    cli.Uninstall,
                    isSuiteManaged || !string.IsNullOrWhiteSpace(effectiveSuite),
                    effectiveMigrate,
                    CancellationToken.None).ConfigureAwait(false);
            }

            return hostResult.ExitCode;
        }
        catch (Exception ex) when (SandboxEnvironmentSeam.IsContainmentViolation(ex))
        {
            Console.Error.WriteLine($"[ERROR] {ex.Message}");
            return SandboxEnvironmentSeam.ContainmentExitCode;
        }
    }

    private static async Task<int> RunWrappedGuiWizardAsync(
        InstallerAppDescriptor descriptor,
        InstallerRuntimeContext ctx,
        InstallerCliOptions cli,
        ParsedWrapperArgs parsed,
        bool initialSuiteManaged,
        Assembly payloadAssembly)
    {
        var fullEngine = new InstallerEngine(descriptor, ctx, payloadAssembly)
        {
            AllowLoopbackHttpForTesting = parsed.AllowLoopbackHttp || IsLoopbackUrlAllowed(descriptor.PayloadDownloadUrl, ctx)
        };
        string defaultInstallDir = !string.IsNullOrWhiteSpace(cli.InstallDir)
            ? fullEngine.ValidateAndNormalizeInstallDirectory(cli.InstallDir)
            : fullEngine.ResolveDefaultInstallDirectory();

        var guiResult = await RunOnStaThreadAsync(() =>
        {
            InitializeWinFormsHost();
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
                return (uninstallWizard.ExitCode, uninstallWizard.InstallDirTextBox.Text.Trim(), true);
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
            return (wizard.ExitCode, defaultInstallDir, false);
        }).ConfigureAwait(false);

        if (guiResult.Item3 && guiResult.Item1 == 0)
        {
            await RedroomInstallerHooks.RunPostOperationHooksAsync(
                ctx,
                descriptor,
                guiResult.Item2,
                explicitSuiteDir: null,
                profileId: null,
                isUninstall: true,
                isSuiteManaged: initialSuiteManaged,
                migrateLegacy: false,
                CancellationToken.None).ConfigureAwait(false);
        }

        return guiResult.Item1;
    }

    private static Task<T> RunOnStaThreadAsync<T>(Func<T> action)
    {
        var tcs = new TaskCompletionSource<T>(TaskCreationOptions.RunContinuationsAsynchronously);
        var staThread = new Thread(() =>
        {
            try
            {
                tcs.TrySetResult(action());
            }
            catch (Exception ex)
            {
                tcs.TrySetException(ex);
            }
        });
        staThread.SetApartmentState(ApartmentState.STA);
        staThread.IsBackground = false;
        staThread.Start();
        return tcs.Task;
    }

    private static async Task<InstallerHostRunResult> RunCliWithEngineOverridesAsync(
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
                var verify = await engine.VerifyPayloadAsync(cli.PayloadPath, cli.OfflineBundlePath, cli.ProfileId).ConfigureAwait(false);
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

            InstallerOperationResult res = await engine.InstallAsync(opts).ConfigureAwait(false);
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
