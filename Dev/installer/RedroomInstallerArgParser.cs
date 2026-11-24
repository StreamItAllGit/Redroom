// @module: Redroom.Installer.RedroomInstallerArgParser
// @purpose: CLI wrapper option parsing, manifest/payload descriptor resolution, theme builder, and sandbox snapshot path helpers for RedroomInstallerRunner.
// @depends-on: System, System.Collections.Generic, System.Globalization, System.IO, System.Linq, System.Reflection, Foundation.Core, Foundation.Installer
// @exports: RedroomInstallerRunner (partial CLI/descriptor/theme helpers)

using System.Globalization;
using System.Reflection;
using Foundation.Core;
using Foundation.Installer;

namespace Redroom.Installer;

public static partial class RedroomInstallerRunner
{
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
}
