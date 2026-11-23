# Redroom Media Engine — Operations Runbook

- **Project:** `Redroom`
- **Active Version:** `v0.2.0` (Public Beta)
- **Canonical Production Root:** `%LOCALAPPDATA%\Programs\StreamItAll\Mother\Redroom\`
- **Default Ports:** `:5180` (Standalone Web Server & REST/SSE API), `/app/redroom/` (`Mother` suite reverse proxy), `:8580` (Tailscale Serve HTTPS PWA)
- **Last Updated:** `2026-11-23`

---

## 1. Install Topology & Canonical Directories

Redroom maintains a strict **4-Folder Project Layout** (`Archive\`, `Builds\`, `Dev\`, `Releases\`) in development and a clean deployed root in production (`%LOCALAPPDATA%\Programs\StreamItAll\Mother\Redroom\`).

### 1.1 Development Workspace (`<RepoRoot>\`)
```text
<RepoRoot>\
├── active.state                    # Project lifecycle state & active version
├── README.md                       # Root Documentation Quartet (1/4)
├── FEATURES.md                     # Root Documentation Quartet (2/4)
├── ROADMAP.md                      # Root Documentation Quartet (3/4)
├── CHANGELOG.md                    # Root Documentation Quartet (4/4)
├── SECURITY.md                     # Coordinated vulnerability disclosure & security model
├── CONTRIBUTING.md                 # Clean-room contributor & build guide
├── AGENTS.md                       # Compact repository context & doc pointer card
├── LICENSE                         # Mozilla Public License 2.0 (extensionless)
├── .github\                        # Issue/PR templates, CODE_OF_CONDUCT.md & CI/Release/Pages workflows
├── Archive\                        # Compressed historical .7z version snapshots (gitignored)
├── Builds\                         # Versioned staged build roots (Builds\v0.2.0\, gitignored)
├── Dev\                            # Active Python & C# source code, manifests, tests, scripts & manuals
│   ├── launcher\                   # Native .NET 8 thin root launcher (Redroom.Launcher.csproj)
│   ├── installer\                  # StandardInstallerHost wrapper + installer.manifest.json v2
│   ├── lib\                        # Pinned Foundation v0.5.5 SDK (gitignored; synced/fetched in CI)
│   ├── redroom\                    # Python package (core\, web\, ui\, ai\, assets\)
│   ├── config\                     # Sanitized settings.example.json template
│   ├── scripts\                    # Packaging, Stage 2 sandbox E2E, scrub dry-run & .bat helpers
│   ├── tests\                      # Isolated unittest suites (APP_ISOLATED_TEST=1)
│   ├── docs\                       # Public manuals + CHARTER.md (+ gitignored plans\, reports\)
│   ├── suite.manifest.json         # Strict camelCase v2 Mother suite manifest
│   ├── pyproject.toml              # PEP 621 config + ruff + mypy rules (Python >= 3.12)
│   ├── requirements.txt            # Pinned runtime deps (zero torch)
│   └── Redroom.code-workspace      # Portable multi-root IDE workspace
└── Releases\                       # 8-file Online/Offline/Portable release bundles (gitignored)
```

### 1.2 Canonical Production Layout (`%LOCALAPPDATA%\Programs\StreamItAll\Mother\Redroom\`)
```text
<InstallRoot>\
├── Redroom.exe                     # Thin signed C# .NET 8 launcher (RootLauncherHost)
├── app\                            # Application payload & uninstaller
│   ├── .install_manifest.json      # Installation receipt (version, payloadSha256, extractedFiles)
│   ├── _build_meta.json            # Build metadata (version, testAutomation flag)
│   ├── LICENSE                     # Bundled MPL-2.0 license (zero AGENTS.md in deployed Builds)
│   ├── Redroom-Uninstall.exe       # Self-contained uninstaller binary
│   ├── pyproject.toml              # Package metadata
│   ├── suite.manifest.json         # Suite manifest v2
│   ├── python\                     # Relocatable embedded Python 3.13 + pre-installed site-packages
│   └── redroom\                    # Python package (core\, web\, ui\, assets\)
├── scripts\                        # Non-pausing operational batch & PowerShell scripts
│   ├── start-daemon.bat
│   ├── stop-daemon.bat
│   ├── status-check.bat
│   ├── sync-subtitles.bat
│   └── interactive\                # Interactive console menus (manage-server.bat, inspect-status.bat)
├── data\                           # Canonical runtime config, DPAPI vault, caches & quarantine (preserved on upgrade)
│   ├── secrets.dpapi               # Windows DPAPI CurrentUser encrypted secrets store
│   ├── config\
│   │   ├── settings.json           # Primary GranularSettingsStore v2 config
│   │   ├── settings.pipeline.json  # Cohesive pipeline tuning domain split
│   │   └── settings.tools.json     # Toolchain path domain split
│   ├── config_history\             # Rolling 20-snapshot backup ring buffer
│   ├── quarantine\                 # Corrupt config/secret/media quarantine + quarantine.manifest.json (v2)
│   └── cache\                      # promoted_integrity.json, library_master_cache.json, tmdb_cache.json,
│                                   # schedules.json, notifications.json, redroom_web.pid
├── logs\                           # Rotating runtime logs & crash dumps
│   ├── redroom.log                 # Size-rotated log (10 MB x 5 backups)
│   ├── redroom_YYYY-MM-DD.log      # Daily log (30-day retention)
│   ├── installer.log               # Setup & upgrade audit log
│   └── crashes\                    # Zero-PII structured JSON crash dumps (crash_YYYYMMDD_*.json)
└── backups\                        # Automatic pre-upgrade .zip snapshots & System Doctor .7z archives
```

> [!NOTE]
> **Default Data Home Containment (`_default_data_home()`):** When running without explicit `--data-dir` / `REDROOM_DATA_DIR`, fresh `v0.2.0` installs resolve `<InstallRoot>\data` (portable/installed layout) or `%LOCALAPPDATA%\Redroom\data` (or `<SuiteDir>\Mother\Redroom\data`), **never** falling back to legacy `%USERPROFILE%\.mkv-episode-matcher\` unless `--migrate-legacy` is explicitly passed.

---

## 2. Executables, CLI Flags & Environment Variables

### 2.1 Thin Native Root Launcher (`Redroom.exe` — [`Dev/launcher/Program.cs`](../launcher/Program.cs))
`Redroom.exe` delegates via `Foundation.Launcher.RootLauncherHost` (`NormalizeRelativePathArgs`, `ShouldWaitForChild`), resolving bundled `app\python\python.exe` + `app\redroom\` (or repo `Dev\.venv\Scripts\python.exe` in dev source checkouts) with zero hardcoded host Python paths. Release builds fail closed with **`ExitCode = 2`** if `--automation-port` is passed, and **`ExitCode = 3`** on `SandboxEnvironmentSeam` containment escapes.

```powershell
# Launch or focus the Redroom Web Dashboard & System Tray daemon (default)
.\Redroom.exe

# Start background daemon without opening a browser window
.\Redroom.exe --no-browser

# Suite-managed loopback startup (suppresses standalone tray/autostart)
.\Redroom.exe serve --managed-by-suite --suite-id mother --bind 127.0.0.1 --port 5180

# Forward global data/port isolation flags directly to the daemon
.\Redroom.exe --data-dir .\data --config .\data\config\settings.json --log-dir .\logs --port 5180
```

### 2.2 Python CLI Entrypoint (`python -m redroom` / `Redroom.exe <subcommand>` — [`Dev/redroom/ui/cli.py`](../redroom/ui/cli.py))
Global options (`--data-dir`, `--config`, `--log-dir`, `--version`, `--managed-by-suite`, `--suite-id`, `--bind`, `--automation-port` [dev/test only]) can precede subcommands; CLI output uses `_safe_echo` so detached console handles never fail with `OSError: [Errno 22]`:

| Subcommand | Key Flags | Operational Behavior |
| :--- | :--- | :--- |
| `open` (or `gui`) | `--host`, `--bind`, `--port`, `--no-browser`, `--no-tray`, `--tray-only`, `--managed-by-suite`, `--suite-id`, `--data-dir`, `--config`, `--log-dir` | Starts the background Web & Tray daemon on `:5180` (if not live) and opens a chromeless `--app` window (or tray-only). |
| `serve` | `--host`, `--bind`, `--port`, `--daemon` (`-d`), `--open-browser`, `--no-tray`, `--tray-only`, `--managed-by-suite`, `--suite-id`, `--automation-port`, `--data-dir`, `--config`, `--log-dir` | Runs the Starlette/Uvicorn server in the foreground or detached (`--daemon`). `--automation-port` exits `2` in Release builds. |
| `stop` | `--host`, `--port`, `--data-dir`, `--config`, `--log-dir` | Gracefully stops the running Redroom daemon via `POST /api/v1/system/shutdown` and cleans up `redroom_web.pid`. |
| `status` | `--host`, `--port`, `--json`, `--data-dir`, `--config`, `--log-dir` | Prints live daemon health, PID, queue counts, and active subprocess telemetry (`--json`). |
| `scan` | `--source`, `--processed`, `--scratch`, `--threshold`, `--priority`, `--subtitles`, `--ai-mode`, `--tier4-auto`, `--deep-scan`, `--asr-fallback`, `--auto-split`, `--promote`, `--keep-source`, `--dry-run` | Runs an unattended batch scan across `sourceDir`, staging and matching `.mkv` files with in-place terminal progress. |
| `watch` | Same pipeline flags as `scan` | Monitors `sourceDir` continuously in the terminal foreground (`Ctrl+C` to stop). |
| `promote` | `--target`, `--processed`, `--keep-source`, `--verify/--no-verify`, `--dry-run` | Promotes verified items staged in `.staging\` to `libraryDir`. |
| `list-staged` | `--source`, `--json` | Lists all `.staged_meta.json` items staged in `<source_dir>\.staging\`. |
| `clean` | `--source`, `--scratch`, `--clear-staging`, `--dry-run` | Purges orphaned `scratch` directories and stale lock sentinels. |
| `backup` | `--data-dir`, `--config`, `--log-dir` | Creates a compressed `.7z` state backup (`data/config/`, `cache/`, `logs/`, excluding plaintext secrets) in `<data_dir>\backups\`. |
| `multipart-normalize` | `--target`, `--dry-run`, `--no-inject-srts` | Normalizes multi-part filenames in place to terminal `* - * ptX.ext` naming and injects/projects `.srt` subtitles. |
| `multipart-merge` | `--target`, `--dry-run`, `--keep-parts`, `--no-inject-srts` | Losslessly merges sibling `pt1..ptN` media files via `mkvmerge` and rebases/injects `.srt` subtitles. |

### 2.3 Setup & Uninstaller CLI Flags (`RedroomInstallerRunner.cs` — [`Dev/installer/Program.cs`](../installer/Program.cs))

| Flag | Description |
| :--- | :--- |
| `--install-dir <dir>` (or `--target-dir <dir>`) | Target installation directory (defaults to `%LOCALAPPDATA%\Programs\StreamItAll\Mother\Redroom\`). |
| `--suite-dir <dir>` | Supervising `Mother` suite root; suppresses competing autostart shortcuts and stages `Mother\manifests\redroom.manifest.json`. |
| `--profile <lightweight\|full\|custom>` | Selects installer delivery/runtime profile (`installer.manifest.json` `v2`). |
| `--offline-bundle <zipOrDir>` | Uses a verified local offline bundle directory or ZIP during setup. |
| `--migrate-legacy` | Explicit opt-in migration of legacy installation directories and `~/.mkv-episode-matcher` data. |
| `--silent` / `--quiet` | Non-interactive execution without launching the dark WinForms setup wizard. |
| `--verify` | Verifies embedded payload SHA-256 hash against metadata and exits (`0` = valid). |
| `--dry-run` | Validates payload SHA-256 and logs planned install/upgrade actions without mutating disk. |
| `--no-shortcuts` | Skips Start Menu and shortcut creation. |
| `--uninstall` / `--purge-data` | Removes application binaries and registry entries (`--purge-data` also deletes `data\`, `logs\`, `backups\`). |
| `--automation-port`, `--manifest`, `--payload-url`, `--payload-sha256` | Restricted strictly to `Debug` / `RedroomTestAutomation` builds; Release builds fail closed with **`ExitCode = 2`**. |

### 2.4 Environment Variables ([`Dev/redroom/core/config.py`](../redroom/core/config.py))

| Environment Variable | Fallback / Alias | Purpose |
| :--- | :--- | :--- |
| `APP_ISOLATED_TEST` | — | When `1`/`true`/`yes`, suppresses host Registry/Start Menu/Startup mutations for Stage 1 unit tests. |
| `FOUNDATION_SANDBOX_ROOT` | `SANDBOX_*_DRIVE` | Activates 4-drive Stage 2 sandbox containment via `foundation_core.sandbox_seam` (`ExitCode = 3` on host escape). |
| `REDROOM_DATA_DIR` | `DATA_DIR`, `APP_HOME` | Overrides `dataDir` (relocating `rips`, `processed`, `scratch`, `cache`, `config/`, `secrets.dpapi`, and `logs/`). |
| `REDROOM_CONFIG_FILE` | `CONFIG_FILE` | Explicit path to `settings.json` (or legacy `config.json`). |
| `REDROOM_LOG_DIR` | `LOG_DIR` | Explicit directory for `redroom.log`, `redroom_YYYY-MM-DD.log`, and `crashes\`. |
| `REDROOM_MANAGED_BY_SUITE` | `REDROOM_MANAGED_BY_MOTHER` | Enforces loopback binding and suppresses standalone tray/autostart under `Mother` supervision. |
| `REDROOM_TEST_AUTOMATION` | — | Dev-only gate permitting `--automation-port` when build metadata enables test automation. |
| `GEMINI_API_KEY` / `TMDB_API_KEY` / `OPENSUBTITLES_API_KEY` | `GOOGLE_API_KEY` | Environment overrides when corresponding keys are absent from `data/secrets.dpapi`. |

---

## 3. Configuration (`data/config/settings*.json`) & DPAPI Secrets (`data/secrets.dpapi`)

`SettingsStoreV2` ([`core/settings_v2.py`](../redroom/core/settings_v2.py)) wraps `foundation_core.settings.GranularSettingsStore` (`schemaVersion: 2`, `appId: "redroom"`), separating primary config (`data/config/settings.json`), pipeline tuning (`settings.pipeline.json`), and tool paths (`settings.tools.json`), preserving unknown forward fields in `_extra`, and storing a 20-snapshot ring buffer in `data/config_history/`. Legacy `config.json` profiles import non-destructively (`"both"` -> `"sidecar_and_inject"`, `"inject_only"` -> `"inject_mkv"`), scrubbing secret keys into `data/secrets.dpapi`.

See [`Dev/config/settings.example.json`](../config/settings.example.json) for clean sanitized defaults (`controlDeckPort: 5180`, `maxPathChars: 240`, `tvEpisodeOrderingSource: "tvdb_aired"`, `subtitleDeliveryMode: "sidecar_and_inject"`, `confidenceThresholdPercent`, `autoDeferCpuThresholdPercent`, `stallTimeoutSeconds`, `fileStabilitySeconds`, `logRetentionDays`, `asrFullTranscribeMaxSeconds`, `leaveMultipartFilesSplit`, `autoMergeMultipartMedia`, `hashFilePlacement`, `shouldAutoAlignSisterApps`).

---

## 4. Ports, `PidSentinelLock` Sentinels & Sister-App Coexistence

| Port / Path | Service / Application | Role |
| :---: | :--- | :--- |
| **`:5180` / `/app/redroom/`** | **Redroom** | Starlette/Uvicorn Web Dashboard, REST API (`/api/v1/*`), SSE Hub (`/api/v1/events`), HTTP 206 Media Streamer. |
| **`:8580`** | **Redroom Tailscale PWA** | Provisioned via `tailscale serve --bg --https=8580 http://127.0.0.1:5180`. |
| **`:5100`** | **Mother** | Suite Coordinator, unified tray, `/app/redroom/` subpath reverse proxy, Cold-Wake scheduling. |
| **`:5178`** | **Housekeeping** | Media transcoder, archiver & `.hash` verifier sharing `.hklock` and `.mkv.hash` contracts. |
| **`:5179` / `:8420`** | **ShadowLibrary / Greenroom** | Game preservation vault (`:5179`) and media catalog hub (`:8420`). |

- **PID & Directory Sentinels (`PidSentinelLock` — [`core/coexistence.py`](../redroom/core/coexistence.py)):** `.hklock` and work-dir sentinels record `hostName`, `appId`, `pid`, `processStartTimeUtc`, and lease heartbeats (`±2s` `get_process_state` verification prevents Windows PID-reuse collisions).

---

## 5. Logs, Heartbeats, Crash Bundles & System Doctor

- **Rotating Logs (`<log_dir>\redroom.log` + daily `redroom_YYYY-MM-DD.log`):** `10 MB x 5` rotation with `30`-day daily retention; secrets and personal profile paths are sanitized before export.
- **Zero-PII Crash Bundles (`<log_dir>\crashes\crash_*.json`):** Captures uncaught exceptions with scrubbed tracebacks and active runtime metadata.
- **SSE Keepalive & Subprocess Heartbeats:** `/api/v1/events` disables GZip compression (`X-Accel-Buffering: no`) and emits `10s` keepalives alongside `<= 15s` subprocess progress frames.
- **System Doctor (`POST /api/v1/system/doctor/run`):** Verifies Python dependencies (without `torch`), external tools, writable paths, DPAPI vault health, and sister-app coexistence without mutating user libraries.

---

## 6. Packaging, Release Pipeline & Stage 2 Sandbox E2E

1. **Packaging (`Dev/scripts/build_installer.ps1` + `pkg_stage.py` + `pkg_release_bundle.py`):** Stages clean release trees into `Builds/v<Version>/` (`Redroom.exe`, `app/python/` relocatable embedded Python 3.13 + `cp313` wheelhouse, `app/redroom/`, `app/LICENSE`, `app/suite.manifest.json`, zero `AGENTS.md`), compiles `Redroom.Launcher.csproj` and `Redroom.Installer.csproj` with `<Deterministic>true</Deterministic>` and `<PathMap>` (supporting `-TestAutomation` -> `-p:RedroomTestAutomation=true -t:Rebuild,Publish`), and builds the 8-file Online/Offline/Portable release bundle in `Releases/v<Version>/` hardlinked to `Releases/Latest/`.
2. **Stage 2 4-Drive Sandbox E2E (`Dev/scripts/run_stage2_sandbox_e2e.ps1`):** Exercises Offline Setup, Online Setup (including HTTP `404` & tampered SHA-256 rejection), Portable ZIP relocation without host Python, Missing-Media Gate, `Mother` `/app/redroom/` proxy playback/SSE, DPAPI cross-restart persistence, Release `ExitCode = 2` / Sandbox `ExitCode = 3`, and `hostDiffCount == 0`.
3. **Non-Destructive Git History Scrub Dry-Run (`Dev/scripts/stage_git_scrub_dryrun.py`):** Stages a mirror clone in `%TEMP%` (never mutating active `.git/`), runs `git-filter-repo --analyze` and `--dry-run --replace-text` against clean-room redaction rules, and outputs a JSON/Markdown summary.
