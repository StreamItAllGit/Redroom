# Redroom Media Engine — Operations Runbook

- **Project:** `Redroom`
- **Active Version:** `v0.3.0-alpha.1` (Alpha 1 — `v0.2.1` Public Beta Baseline)
- **Canonical Production Root:** `%LOCALAPPDATA%\Programs\StreamItAll\Mother\Redroom\`
- **Default Ports:** `:5180` (Standalone Web Server & REST/SSE API), `/app/redroom/` (`Mother` suite reverse proxy), `:8580` (Tailscale Serve HTTPS PWA)
- **Last Updated:** `2026-12-06`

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
├── AGENTS.md                       # Compact repository context & doc pointer card (<= 40 lines)
├── LICENSE                         # Mozilla Public License 2.0 (extensionless)
├── .github\                        # Issue/PR templates, CODE_OF_CONDUCT.md & CI/Release/Pages workflows
├── Archive\                        # Compressed historical .7z version snapshots (gitignored)
├── Builds\                         # Versioned staged build roots (Builds\v0.3.0-alpha.1\, gitignored)
├── Dev\                            # Active Python & C# source code, manifests, tests, scripts & manuals
│   ├── launcher\                   # Native .NET 8 thin root launcher (Redroom.Launcher.csproj)
│   ├── installer\                  # StandardInstallerHost wrapper + installer.manifest.json v2
│   ├── lib\                        # Pinned Foundation v0.5.5 SDK (gitignored; synced/fetched in CI)
│   ├── redroom\                    # Python package (core\, web\, ui\, ai\, assets\)
│   ├── config\                     # Sanitized settings.example.json template
│   ├── scripts\                    # Packaging, Stage 2 sandbox E2E, scrub dry-run & .bat helpers
│   ├── tests\                      # Isolated unittest suites (APP_ISOLATED_TEST=1)
│   ├── docs\                       # Public manuals + CHARTER.md (+ gitignored plans\, reports\, tests\)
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
├── app\                            # Application payload & uninstaller (zero AGENTS.md)
│   ├── .install_manifest.json      # Installation receipt (version, payloadSha256, extractedFiles)
│   ├── _build_meta.json            # Build metadata (version, pythonEmbedVersion, testAutomation flag)
│   ├── LICENSE                     # Bundled MPL-2.0 license
│   ├── Redroom-Uninstall.exe       # Self-contained uninstaller binary
│   ├── pyproject.toml              # Package metadata
│   ├── requirements.txt            # Runtime dependency pin list
│   ├── suite.manifest.json         # Suite manifest v2
│   ├── config\settings.example.json# Sanitized v2 settings reference template
│   ├── docs\                       # Packaged clean-room technical & user manuals
│   ├── lib\                        # Pinned Foundation v0.5.5 runtime assemblies & foundation_core
│   ├── python\                     # Relocatable embedded Python 3.13 + pre-installed site-packages
│   └── redroom\                    # Python package (core\, web\, ui\, ai\, assets\)
├── scripts\                        # Non-pausing operational batch scripts
│   ├── start-daemon.bat
│   ├── stop-daemon.bat
│   ├── status-check.bat
│   ├── sync-subtitles.bat
│   └── interactive\                # Interactive console menus (manage-server.bat, inspect-status.bat)
├── data\                           # Canonical runtime config, DPAPI vault, caches & quarantine (preserved on upgrade)
│   ├── secrets.dpapi               # Windows DPAPI CurrentUser encrypted secrets store
│   ├── config\
│   │   ├── settings.json           # Primary SettingsStoreV2 config
│   │   ├── settings.pipeline.json  # Cohesive pipeline tuning domain split
│   │   └── settings.tools.json     # Toolchain path & AI escalation domain split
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
> **Default Data Home Containment (`_default_data_home()`):** When running without explicit `--data-dir` / `REDROOM_DATA_DIR`, fresh `v0.2.0` installs resolve `<InstallRoot>\data` (installed/portable layout) or `%LOCALAPPDATA%\Redroom\data` (or `<SuiteDir>\Mother\Redroom\data`), **never** falling back to legacy `%USERPROFILE%\.mkv-episode-matcher\` unless `--migrate-legacy` (`REDROOM_MIGRATE_LEGACY=1`) is explicitly passed.

---

## 2. Executables, CLI Flags & Environment Variables

### 2.1 Thin Native Root Launcher (`Redroom.exe` — [`Dev/launcher/Program.cs`](../launcher/Program.cs))
`Redroom.exe` delegates via `Foundation.Launcher.RootLauncherHost` (`NormalizeRelativePathArgs`, `ShouldWaitForChild`), resolving bundled `app\python\python.exe` + `app\redroom\` (or repo `Dev\.venv\Scripts\python.exe` in dev source checkouts) with zero hardcoded host Python paths. Release builds fail closed with **`ExitCode = 2`** if `--automation-port` is passed, and **`ExitCode = 3`** on `SandboxEnvironmentSeam` containment escapes.

```powershell
# Launch or focus the Redroom Web Dashboard & System Tray daemon (default -> `open`)
.\Redroom.exe

# Start background daemon without opening a browser window (`serve --daemon`)
.\Redroom.exe --no-browser

# Suite-managed loopback startup (suppresses standalone tray/autostart)
.\Redroom.exe serve --managed-by-suite --suite-id mother --bind 127.0.0.1 --port 5180

# Forward global data/port isolation flags directly to the daemon
.\Redroom.exe --data-dir .\data --config .\data\config\settings.json --log-dir .\logs serve --port 5180
```

### 2.2 Python CLI Entrypoint (`python -m redroom` / `Redroom.exe <subcommand>` — [`Dev/redroom/ui/cli.py`](../redroom/ui/cli.py))
Global options (`--data-dir`, `--config`, `--log-dir`, `--version` / `-V`, `--tray-only`, `--migrate-legacy`, `--managed-by-suite`, `--suite-id`, `--bind`, `--port`, `--automation-port` [dev/test builds only]) precede subcommands. Output routes through `_safe_echo()` so detached Windows console handles never fail with `OSError: [Errno 22]`:

| Subcommand | Key Arguments & Flags | Operational Behavior |
| :--- | :--- | :--- |
| `open` | `--port` (`-p`), `--browser/--app`, `--tray/--no-tray` | Starts background daemon on `:5180` (if not live) and opens chromeless desktop `--app` window (or browser tab). |
| `gui` | `--port` (`-p`), `--hide-console/--show-console`, `--ai-mode`, `--browser/--app` | Launches the Redroom Web Dashboard window and Win32 system tray. |
| `serve` | `--host` (`-h`), `--port` (`-p`), `--tray/--no-tray`, `--open/--no-open`, `--foreground/--daemon`, `--dry-run`, `--managed-by-suite`, `--suite-id`, `--bind`, `--automation-port` | Starts the Starlette/Uvicorn server in foreground or detached (`--daemon`). `--automation-port` exits `2` in Release builds. |
| `stop` | `--port` (`-p`) | Gracefully stops the running Redroom daemon via `POST /api/v1/system/shutdown` and cleans `redroom_web.pid`. |
| `restart` | `--port` (`-p`), `--tray/--no-tray`, `--open/--no-open` | Stops and restarts the background Redroom Web Daemon. |
| `status` | `--port` (`-p`) | Prints live daemon health, PID, bound URLs, and Auto Watcher status. |
| `scan` | `--source` (`-s`), `--scratch` (`-w`), `--threshold` (`-t`) | Lists candidate `.mkv` disc rips and file sizes inside `sourceDir`. |
| `stage` | `--source` (`-s`), `--scratch` (`-w`), `--threshold` (`-t`), `--auto-promote`, `--subtitles`, `--no-subtitles`, `--deep-scan/--fast-match`, `--priority`, `--ai-mode`, `--tier4-auto/--no-tier4-auto`, `--asr-fallback/--no-asr-fallback`, `--auto-split/--no-auto-split`, `--keep-source/--delete-source`, `--clean`, `--dry-run` | Runs matching, 8-role subtitle extraction/OCR/ASR, compilation splitting, and zero-copy `.staging\` hardlinking. |
| `promote` | `--all`, `--force` (`-f`), `--keep-source/--delete-source`, `--dry-run` | Atomically promotes verified (or `--force`) staged items to `libraryDir` with EBML/CRC32 verification. |
| `split` | `FILE` (arg), `--chapters` (`-c`), `--output` (`-o`), `--scratch` (`-w`) | Losslessly splits a compilation `.mkv` at comma-separated chapter boundaries. |
| `watch` | Same pipeline options as `stage`, plus `--dry-run` | Runs foreground `MediaWatcher` with 30s stability/lock debounce (`Ctrl+C` to exit). |
| `clean` | `--max-age-hours`, `--dry-run` | Purges stale scratch artifacts and orphaned `.staging\` folders lacking `.staged_meta.json`. |
| `install-shortcuts` | — | Creates or refreshes Windows Start Menu shortcuts (suppressed when `APP_ISOLATED_TEST=1`). |
| `multipart-normalize` | `DIRECTORY` (arg), `--dry-run` | Normalizes multi-part `.mkv`/`.srt` filenames in place to Plex terminal `* - * ptX.ext` format. |
| `multipart-merge` | `PARTS...` (args), `--output` (`-o`), `--delete-parts` | Losslessly stitches ordered `pt1..ptN` files via `mkvmerge` and rebases/injects `.srt` tracks. |

Operational batch wrappers in `scripts\` (`start-daemon.bat`, `stop-daemon.bat`, `status-check.bat`, `sync-subtitles.bat`) automatically resolve bundled `app\python\python.exe` (or `Dev\.venv`) and forward CLI flags without interactive `pause` prompts.

### 2.3 Setup & Uninstaller CLI Flags (`RedroomInstallerRunner.cs` — [`Dev/installer/RedroomInstallerRunner.cs`](../installer/RedroomInstallerRunner.cs))

| Flag | Description |
| :--- | :--- |
| `--install-dir <dir>` (or `--target-dir <dir>`) | Target installation directory (defaults to `%LOCALAPPDATA%\Programs\StreamItAll\Mother\Redroom\`). |
| `--suite-dir <dir>` | Supervising `Mother` suite root; removes competing startup shortcuts and stages `redroom.manifest.json` under `<SuiteDir>\Mother\manifests\` (and `<SuiteDir>\manifests\` when ending in `Mother`). |
| `--profile <lightweight\|full\|custom>` | Selects installer footprint profile (`installer.manifest.json` `v2`; default `full`). |
| `--offline-bundle <zipOrDir>` | Uses a verified local offline bundle directory or ZIP during setup. |
| `--migrate-legacy` | Explicit opt-in non-destructive migration of legacy installation directories and settings/caches. |
| `--silent` / `--quiet` / `--no-pause` / `/S` | Non-interactive execution without launching the dark WinForms setup wizard. |
| `--no-launch` / `--no-daemon-restart` | Prevents launching `Redroom.exe` after unattended setup/upgrade completes. |
| `--verify` | Verifies embedded payload SHA-256 hash against metadata and exits (`0` = valid). |
| `--dry-run` | Validates payload SHA-256 and logs planned install/upgrade actions without mutating disk. |
| `--no-shortcuts` | Skips Desktop and Start Menu shortcut creation. |
| `--uninstall` / `--purge-data` | Removes application binaries, suite manifest, and registry entries (`--purge-data` also deletes `data\`, `logs\`, `backups\`). |
| `--automation-port`, `--automation-token`, `--automation-snapshot-dir`, `--manifest`, `--payload-url`, `--payload-sha256`, `--allow-loopback-http` | Restricted strictly to `Debug` / `RedroomTestAutomation` builds; standard Release builds fail closed with **`ExitCode = 2`**. |

### 2.4 Environment Variables ([`Dev/redroom/core/config.py`](../redroom/core/config.py))

| Environment Variable | Fallback / Alias | Purpose |
| :--- | :--- | :--- |
| `APP_ISOLATED_TEST` | — | When `1`/`true`/`yes`, suppresses host Registry/Start Menu/Startup mutations for Stage 1 unit tests. |
| `FOUNDATION_SANDBOX_ROOT` | `SANDBOX_*_DRIVE` | Activates 4-drive Stage 2 sandbox containment via `foundation_core.sandbox_seam` (`ExitCode = 3` on host escape). |
| `REDROOM_DATA_DIR` | `DATA_DIR`, `APP_HOME` | Overrides `dataDir` (relocating `rips`, `processed`, `scratch`, `cache`, `config/`, `secrets.dpapi`, and `logs/`). |
| `REDROOM_CONFIG_FILE` | `CONFIG_FILE` | Explicit path to `settings.json` (or legacy `config.json`). |
| `REDROOM_LOG_DIR` | `LOG_DIR` | Explicit directory for `redroom.log`, `redroom_YYYY-MM-DD.log`, and `crashes\`. |
| `REDROOM_MANAGED_BY_SUITE` | `REDROOM_MANAGED_BY_MOTHER` | Enforces loopback binding and suppresses standalone tray/autostart under `Mother` supervision. |
| `REDROOM_MIGRATE_LEGACY` | — | Enables opt-in `~/.mkv-episode-matcher` legacy home lookup when `1`/`true`. |
| `REDROOM_TEST_AUTOMATION` | — | Dev-only gate permitting `--automation-port` when build metadata enables test automation. |
| `MOTHER_GATEWAY_URL` | — | Origin fallback when proxying `/app/redroom/` without `X-Forwarded-Host` on loopback sockets. |
| `GEMINI_API_KEY` / `TMDB_API_KEY` / `OPENSUBTITLES_API_KEY` | `GOOGLE_API_KEY` | Environment overrides when corresponding keys are absent from `data/secrets.dpapi`. |

---

## 3. Configuration (`data/config/settings*.json`), DPAPI Secrets & Quarantine

`SettingsStoreV2` ([`core/settings_v2.py`](../redroom/core/settings_v2.py)) wraps `foundation_core.settings.GranularSettingsStore` (`schemaVersion: 2`, `appId: "redroom"`), separating primary config (`data/config/settings.json`), pipeline tuning (`settings.pipeline.json`), and tool/AI paths (`settings.tools.json`), preserving unknown forward fields in `_extra` (excluding envelope keys `$schema`, `schemaVersion`, `appId`, `domain`, `updatedAtUtc`), and storing a 20-snapshot ring buffer in `data/config_history/`. Legacy `config.json` and UI tokens import non-destructively (`"both"` -> `"sidecar_and_inject"`, `"inject_only"` -> `"inject_mkv"`), scrubbing secret keys into `DpapiSecretsStore` (`data/secrets.dpapi`).

`QuarantineStoreV2` ([`core/quarantine_store.py`](../redroom/core/quarantine_store.py)) records corrupt config/secret vaults and quarantined items inside `data/quarantine/quarantine.manifest.json` (`schemaVersion: 2`, `.tmp -> fsync -> .bak -> os.replace`) with collision-safe unique filenames.

See [`Dev/config/settings.example.json`](../config/settings.example.json) for clean sanitized defaults (`controlDeckPort: 5180`, `maxPathChars: 240`, `tvEpisodeOrderingSource: "tvdb_aired"`, `subtitleDeliveryMode: "sidecar_and_inject"`, `confidenceThresholdPercent: 90`, `autoDeferCpuThresholdPercent: 65.0`, `stallTimeoutSeconds: 120`, `fileStabilitySeconds: 30`, `logRetentionDays: 30`, `leaveMultipartFilesSplit: false`, `autoMergeMultipartMedia: true`, `hashFilePlacement: "SidecarBeside"`, `shouldAutoAlignSisterApps: false`).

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

## 6. Verification, Packaging, Stage 2 Sandbox E2E & Incident Playbooks

### 6.1 Stage 1 Automated Verification Recipe
```powershell
# Python linting & type checking on extracted v0.2.x modules
Dev\.venv\Scripts\python.exe -m ruff check --cache-dir Dev\.build_cache\ruff Dev\redroom Dev\tests Dev\scripts
Dev\.venv\Scripts\python.exe -m mypy --cache-dir Dev\.build_cache\mypy --config-file Dev\pyproject.toml `
  Dev\redroom\core\hashing.py Dev\redroom\core\secrets_dpapi.py `
  Dev\redroom\core\settings_v2.py Dev\redroom\core\quarantine_store.py `
  Dev\redroom\web\subpath_proxy.py Dev\redroom\web\network.py

# Isolated unit tests (302 tests; never mutates host Start Menu, Registry, or user profile)
$env:APP_ISOLATED_TEST = "1"
$env:PYTHONPATH = "$PWD\Dev;$PWD\Dev\lib"
Dev\.venv\Scripts\python.exe -m unittest discover -s Dev\tests -p "test_*.py" -v
Remove-Item Env:APP_ISOLATED_TEST, Env:PYTHONPATH

# Native .NET 8 zero-warning builds
dotnet build Dev\launcher\Redroom.Launcher.csproj -c Release -warnaserror
dotnet build Dev\installer\Redroom.Installer.csproj -c Release -warnaserror
```

### 6.2 Packaging, Stage 2 4-Drive Sandbox E2E & History Scrub Dry-Run
1. **Packaging (`Dev/scripts/build_installer.ps1` + `pkg_stage.py` + `pkg_python_embed.py` + `pkg_release_bundle.py` + `pkg_release_archives.py` + `pkg_docs.py`):** Stages clean release trees into `Builds/v<Version>/` (`Redroom.exe`, `app/python/` relocatable embedded Python 3.13 + `cp313` wheelhouse, `app/redroom/`, `app/LICENSE`, `app/suite.manifest.json`, zero `AGENTS.md`), compiles `Redroom.Launcher.csproj` and `Redroom.Installer.csproj` with `<Deterministic>true</Deterministic>` and `<PathMap>` (supporting `-TestAutomation` -> `-p:RedroomTestAutomation=true -t:Rebuild,Publish`), and builds the signed 8-file Online/Offline/Portable release bundle in `Releases/v<Version>/` hardlinked to `Releases/Latest/`.
2. **Stage 2 4-Drive Sandbox E2E (`Dev/scripts/run_stage2_sandbox_e2e.ps1`):** Streams the isolated sandbox desktop over `exebox-stream` (`http://127.0.0.1:5005`) and executes `stage2_e2e_runner.py` across Offline Setup + Upgrade (preserving `secrets.dpapi` + `settings.json`), Online Setup (including HTTP `404` & tampered SHA-256 rejection), Portable ZIP relocation without host Python, empty `rips/` Missing-Media Gate + populated media scan, live `Mother v0.3.0` `/app/redroom/` proxy playback/SSE/Range-206/DPAPI restart persistence, Desktop (`1440x900`) & Mobile (`390x844`) CDP screenshots with zero overflow, and `hostDiffCount == 0`. See [`OPERATIONS.InputPlaybook.md`](OPERATIONS.InputPlaybook.md) and [`OPERATIONS.E2ECoverage.md`](OPERATIONS.E2ECoverage.md).
3. **Non-Destructive Git History Scrub Dry-Run (`Dev/scripts/stage_git_scrub_dryrun.py`):** Stages an isolated mirror clone in `%TEMP%` (never mutating active `.git/`), runs `git-filter-repo --analyze` and `--dry-run --replace-text` against clean-room redaction rules, and outputs JSON/Markdown summaries.

### 6.3 Incident Playbooks

| Symptom | Diagnosis | Resolution |
| :--- | :--- | :--- |
| **HTTP `401` or missing assets behind `/app/redroom/`** | Reverse proxy stripped `X-Forwarded-Prefix`, stale `sw.js` cached `/` scope, or `MOTHER_GATEWAY_URL` unset on loopback. | Ensure `Mother` passes `X-Forwarded-Prefix: /app/redroom` (or set `MOTHER_GATEWAY_URL`), hard-refresh (`Ctrl+F5`) to upgrade `redroom-shell-v0.2.1`. |
| **DPAPI decryption failure on startup** | `data\secrets.dpapi` copied from another Windows user or machine, or corrupted on disk. | Redroom auto-quarantines the blob to `data\quarantine\secrets.corrupt_*.dpapi` and boots cleanly; re-save API keys in **Settings & Tools (`Alt+7`)**. |
| **`PromotionIntegrityError` collision abort** | Target movie/episode already exists in `libraryDir` or a configured `mediaLibraries` root. | Open **Match Inspector (`Alt+2`)** and pick **Keep Both (`<Edition>`)** or **Replace Existing**. |
| **ExitCode `2` or `3` on CLI / Setup launch** | Release binary passed `--automation-port`/`--payload-url`/`--manifest` (`ExitCode = 2`), or sandboxed run attempted a host path escape (`ExitCode = 3`). | Remove dev-only override flags on Release binaries, or keep `--data-dir`/`--log-dir`/media paths inside `FOUNDATION_SANDBOX_ROOT`. |
