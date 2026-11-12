# Redroom Media Engine — Operations Runbook

- **Project:** `Redroom` (`D:\Projects\Personal\Redroom\`)
- **Active Build Version:** `v0.1.23` (Next In-Dev Target: `v0.1.24`)
- **Canonical Production Root:** `D:\Programs\Redroom\`
- **Default Ports:** `:5180` (Production Web Server & REST/SSE API), `:8580` (Tailscale Serve HTTPS PWA), `:15180` (Isolated Sandbox Verification)
- **Last Updated:** `2026-11-11`

---

## 1. Install Topology & Canonical Directories

Redroom follows the Dev Bible 6-Folder Project Hierarchy ([Standard 01](file:///D:/Projects/Personal/_DevBible/01_PROJECT_LAYOUTS.md)) in Development (`D:\Projects\Personal\Redroom\`) and the Clean Deployed Root standard ([Standard 12 §3.1](file:///D:/Projects/Personal/_DevBible/12_WORKSPACE_AND_DEPLOYMENT_CLEANLINESS.md)) in Production (`D:\Programs\Redroom\`).

### 1.1 Development Workspace (`D:\Projects\Personal\Redroom\`)
```text
D:\Projects\Personal\Redroom\
├── active.state                    # Project lifecycle state & active version (0.1.23)
├── README.md                       # Root Documentation Quartet (1/4)
├── FEATURES.md                     # Root Documentation Quartet (2/4)
├── ROADMAP.md                      # Root Documentation Quartet (3/4)
├── CHANGELOG.md                    # Root Documentation Quartet (4/4)
├── AGENTS.md                       # 4-Section Project Context Anchor (<= 40 lines / 2 KB)
├── Archive\                        # Historical .7z snapshots & docs-folded-20261104.7z
├── Builds\                         # Versioned staged build roots (Builds\v0.1.23\)
├── Dev\                            # Active Python & C# source code, lib\, tests\, and docs\
│   ├── launcher\                   # Native .NET 8 root launcher (Redroom.Launcher.csproj)
│   ├── installer\                  # Native .NET 8 single-EXE WinForms installer (Redroom.Installer.csproj)
│   ├── lib\                        # Pinned read-only Foundation C# SDK DLLs (Foundation.*.dll v0.2.1)
│   ├── redroom\                    # Python package (core\, web\, ui\, foundation_core\ v0.2.0, assets\)
│   ├── scripts\                    # Automation & build scripts (build_installer.ps1, *.bat)
│   ├── tests\                      # 44 unittest/pytest suites (270 unit & integration tests)
│   └── docs\                       # 4-Doc Manual Shelf + plans\ + reports\
├── Installers\                     # Signed single-EXE installers (mirrored to D:\Projects\Installers\)
├── Releases\                       # 6-file distribution bundles (Latest\, Latest.7z, v*.7z)
└── Sandbox\                        # Isolated fail-closed test environment (app\, data\, logs\)
```

### 1.2 Canonical Production Layout (`D:\Programs\Redroom\`)
```text
D:\Programs\Redroom\
├── Redroom.exe                     # Sole root binary (signed C# .NET 8 launcher — zero root .bat clutter)
├── app\                            # Application payload & uninstaller
│   ├── .install_manifest.json      # Installation receipt (version, payloadSha256, extractedFiles)
│   ├── Redroom-Uninstall.exe       # Self-contained uninstaller binary
│   ├── pyproject.toml              # Package metadata
│   ├── mother.manifest.json        # Sister-suite service manifest
│   └── redroom\                    # Python package (core\, web\, ui\, assets\)
├── scripts\                        # Non-pausing operational batch & PowerShell scripts
│   ├── start-daemon.bat
│   ├── stop-daemon.bat
│   ├── status-check.bat
│   ├── sync-subtitles.bat
│   └── interactive\                # Interactive console menus (manage-server.bat, inspect-status.bat)
├── data\                           # Canonical runtime configuration & caches (preserved across upgrades)
│   ├── config.json                 # Primary engine configuration
│   └── cache\                      # promoted_integrity.json, library_master_cache.json, tmdb_cache.json,
│                                   # schedules.json, notifications.json, config_snapshots.json, redroom_web.pid
├── logs\                           # Rotating runtime logs & crash dumps
│   ├── redroom.log                 # Size-rotated log (10 MB x 5 backups)
│   ├── redroom_YYYY-MM-DD.log      # Daily log (30-day retention)
│   ├── installer.log               # Setup & upgrade audit log
│   └── crashes\                    # Structured JSON crash dumps (crash_YYYYMMDD_*.json)
└── backups\                        # Automatic pre-upgrade .zip snapshots & System Doctor .7z archives
```

> [!NOTE]
> **Default User-Profile Data Home Fallback:** When running in development or without an explicit `--data-dir` / `D:\Programs\Redroom\data\config.json`, [`_default_data_home()`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/config.py#L46-L56) resolves to `%USERPROFILE%\.mkv-episode-matcher\` (`config.json` and `cache\`) while default pipeline paths point to `D:\Media\Rips` (`source_dir`), `D:\Media\Processed` (`processed_dir`), and `F:\Scratch\Redroom` (`scratch_dir`).

---

## 2. Executables, CLI Flags & Environment Variables

### 2.1 Native Root Launcher (`Redroom.exe` — [`Dev/launcher/Program.cs`](file:///D:/Projects/Personal/Redroom/Dev/launcher/Program.cs#L1-L308))
When invoked with **no arguments**, `Redroom.exe` runs `python -m redroom.ui.cli open` (starting the background tray daemon on `:5180` if not already running and opening the chromeless desktop app window). Any CLI flags or subcommands passed to `Redroom.exe` are forwarded directly to `redroom.ui.cli`:

```powershell
# Launch or focus the Redroom Web Dashboard & System Tray daemon (default)
D:\Programs\Redroom\Redroom.exe

# Start background daemon without opening a browser window (used by Windows login autostart)
D:\Programs\Redroom\Redroom.exe --no-browser

# Forward global sandbox/port flags directly to the daemon
D:\Programs\Redroom\Redroom.exe --test-mode --data-dir .\data --config .\data\config.json --log-dir .\logs --port 15180
```

### 2.2 Python CLI Entrypoint (`python -m redroom` / `Redroom.exe <subcommand>` — [`Dev/redroom/ui/cli.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/ui/cli.py#L1-L853))
All global options (`--data-dir`, `--config`, `--log-dir`, `--test-mode`, `--headless`, `--version`) can precede any subcommand:

| Subcommand | Key Flags | Operational Behavior |
| :--- | :--- | :--- |
| `open` (or `gui`) | `--host`, `--port`, `--no-browser`, `--no-tray`, `--data-dir`, `--config`, `--log-dir`, `--test-mode`, `--headless` | Starts the background Web & Tray daemon on `:5180` (if not already live) and opens a chromeless `--app` window. |
| `serve` | `--host`, `--port`, `--daemon` (`-d`), `--open-browser`, `--no-tray`, `--data-dir`, `--config`, `--log-dir`, `--test-mode`, `--headless` | Runs the Starlette/Uvicorn web server in the foreground (or detached in background when `--daemon` is passed). |
| `stop` | `--host`, `--port`, `--data-dir`, `--config`, `--log-dir` | Gracefully stops the running Redroom daemon via `POST /api/v1/system/shutdown` and cleans up `redroom_web.pid`. |
| `status` | `--host`, `--port`, `--json`, `--data-dir`, `--config`, `--log-dir` | Prints live daemon health, PID, queue counts, and active subprocess telemetry (human-readable or JSON). |
| `scan` | `--source`, `--processed`, `--scratch`, `--threshold`, `--priority`, `--subtitles`, `--ai-mode`, `--tier4-auto`, `--deep-scan`, `--asr-fallback`, `--auto-split`, `--promote`, `--keep-source`, `--dry-run` | Runs a headless batch scan across `Source (Rips)`, staging and matching `.mkv` files with in-place terminal progress. |
| `watch` | `--source`, `--processed`, `--scratch`, `--threshold`, `--priority`, `--subtitles`, `--ai-mode`, `--tier4-auto`, `--deep-scan`, `--promote`, `--keep-source`, `--dry-run` | Runs the continuous folder watcher in the terminal foreground (`Ctrl+C` to stop). |
| `promote` | `--target`, `--processed`, `--keep-source`, `--verify/--no-verify`, `--dry-run` | Promotes verified items currently staged in `.staging\` to `Processed`. |
| `list-staged` | `--source`, `--json` | Lists all `.staged_meta.json` items currently staged in `<source_dir>\.staging\`. |
| `clean` | `--source`, `--scratch`, `--clear-staging`, `--dry-run` | Purges orphaned `scratch_dir` subfolders and stale `.staging` lockfiles (or wipes `.staging` when `--clear-staging` is passed). |
| `backup` | `--data-dir`, `--config`, `--log-dir` | Creates a compressed `.7z` state backup (`config.json`, `cache\`, `logs\`) in `<data_dir>\backups\`. |
| `multipart-normalize` | `--target`, `--dry-run`, `--no-inject-srts` | Normalizes multi-part filenames in place to strict terminal `* - * ptX.ext` naming and injects/projects `.srt` subtitles. |
| `multipart-merge` | `--target`, `--dry-run`, `--keep-parts`, `--no-inject-srts` | Losslessly merges sibling `pt1..ptN` media files via `mkvmerge` and rebases/injects `.srt` subtitles. |

### 2.3 Setup & Uninstaller CLI Flags (`Redroom-Setup-v*.exe` / `Redroom-Uninstall.exe` — [`Dev/installer/Program.cs`](file:///D:/Projects/Personal/Redroom/Dev/installer/Program.cs#L2081-L2183))

| Flag | Description |
| :--- | :--- |
| `--install-dir <dir>` (or `--target-dir <dir>`) | Target installation directory (defaults to existing install or `%LOCALAPPDATA%\Programs\Redroom`). |
| `--silent` / `--quiet` / `--headless` | Non-interactive execution without launching the WinForms GUI wizard. |
| `--verify` | Verifies the embedded `payload.zip` SHA-256 hash against `metadata.json` and exits (`0` = valid). |
| `--dry-run` | Validates payload SHA-256 and logs planned install/upgrade actions without modifying disk. |
| `--no-shortcuts` | Skips Start Menu and installation root `.lnk` shortcut creation. |
| `--uninstall` | Removes application binaries (`Redroom.exe`, `app\`, `scripts\`), shortcuts, and Windows Uninstall registry keys while preserving `data\` and `logs\`. |
| `--purge-data` | Used with `--uninstall` to also delete `data\`, `logs\`, and `backups\`. |
| `--test-mode` | Enforces fail-closed sandbox containment (requires `--data-dir`, scopes process discovery/termination strictly to `fullInstallRoot` with zero hardcoded host `Programs` literals, and virtualizes registry writes to `<data-dir>\uninstall-registry.json`). |
| `--data-dir <dir>`, `--config <path>`, `--log-dir <dir>` | Overrides sandbox containment root, JSON config path, and `installer.log` output directory. |

### 2.4 Environment Variables ([`Dev/redroom/core/config.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/config.py#L36-L2205))

| Environment Variable | Fallback / Alias | Purpose |
| :--- | :--- | :--- |
| `REDROOM_DATA_DIR` | `DATA_DIR`, `APP_HOME` | Overrides `data_dir` (relocating `rips`, `processed`, `scratch`, `cache`, `config.json`, and `logs` under `<data_dir>`). |
| `REDROOM_CONFIG_FILE` | `CONFIG_FILE` | Explicit path to `config.json`. |
| `REDROOM_LOG_DIR` | `LOG_DIR` | Explicit directory for `redroom.log`, `redroom_YYYY-MM-DD.log`, and `crashes\`. |
| `REDROOM_TEST_MODE` | — | When `1`/`true`/`yes`, enables fail-closed sandbox containment (`validate_sandbox_containment()`). |
| `REDROOM_HEADLESS` | — | Suppresses interactive browser launches and GUI windows. |
| `GEMINI_API_KEY` | `GOOGLE_API_KEY` | Authenticates the `google-antigravity` SDK (`localharness.exe`) for Tiers 1–4 AI consultations. |
| `TMDB_API_KEY` | — | Authenticates TMDB v3 REST API queries. |
| `OPENSUBTITLES_API_KEY` | — | Optional OpenSubtitles API key. |
| `REDROOM_ADMIN_PIN` | — | Plaintext PIN hashed on load via PBKDF2-HMAC-SHA256 (`200,000` rounds) if `admin_pin_hash` is unset. |
| `REDROOM_API_TOKEN` | — | Explicit bearer/header token for `X-Redroom-Token` remote API authentication. |
| `REDROOM_PYTHON` | — | Explicit `python.exe` path override for `Redroom.exe` launcher. |

---

## 3. Configuration & Settings File Reference (`config.json`)

`RedroomConfig` ([`core/config.py#L583-L667`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/config.py#L583-L667)) loads and saves `<data_dir>\config.json` atomically. Every save via `POST /api/v1/config` or `Ctrl+S` records a rollback entry in `<cache_dir>\config_snapshots.json` (retaining the last 20 snapshots).

| JSON Key | Type | Default Value | Description |
| :--- | :---: | :--- | :--- |
| `source_dir` | `string` | `"D:\\Media\\Rips"` | Root directory monitored and scanned for raw `.mkv` rips. |
| `processed_dir` | `string` | `"D:\\Media\\Processed"` | Primary destination root for promoted `Movies\` and `TV Shows\` (`<Edition>` subfolders & `Extras\`). |
| `media_libraries` | `string[]` | `[]` | Additional library roots (e.g. `["V:\\Media", "X:\\Media"]`) indexed by `LibraryMasterIndex`. |
| `staging_dir` | `string` | `"<source_dir>\\.staging"` | Hardlink staging directory (must reside on the same volume as `source_dir` for zero-copy `os.link`). |
| `scratch_dir` | `string` | `"F:\\Scratch\\Redroom"` | Ephemeral working directory for OCR PNG sheets, Whisper WAV slices, MKV splits, and Tier 4 sandboxes. |
| `cache_dir` | `string` | `"<data_home>\\cache"` | Directory for `promoted_integrity.json`, `library_master_cache.json`, `tmdb_cache.json`, `schedules.json`, and `redroom_web.pid`. |
| `confidence_threshold` | `float` | `0.90` | Minimum match confidence (`0.50`–`1.00`) required for `Verified` status and auto-promotion. |
| `stall_timeout_seconds` | `float` | `120.0` | Max seconds a child media subprocess can run with zero I/O or CPU progress before the watchdog terminates its process tree. |
| `file_stability_seconds` | `int` | `30` | Seconds a newly created `.mkv` must remain unlocked and byte-size stable before `MediaWatcher` stages it. |
| `auto_promote_default` | `bool` | `false` | Whether `Auto-Promote` starts enabled on daemon launch. |
| `auto_watcher_default` | `bool` | `false` | Retained for schema compatibility; `Auto Watcher` always initializes `OFF` on startup for safety. |
| `log_retention_days` | `int` | `30` | Days to retain daily `redroom_YYYY-MM-DD.log` files before automatic pruning. |
| `process_priority_name` | `string` | `"normal"` | Win32 priority class for child media tasks (`"high"`, `"above_normal"`, `"normal"`, `"below_normal"`, `"low"`). |
| `subtitle_mode` | `string` | `"full"` | `"full"` (all 8 roles), `"primary"` (`Master.srt` + `Regular.srt` only), or `"off"`. |
| `ai_escalation_mode` | `string` | `"tiered"` | `"tiered"` (Tiers 1→3), `"tier4"` (Tier 4 Uncapped Always), `"micro"` (Tier 1 only), or `"manual"`. |
| `enable_tier4_auto` | `bool` | `false` | Automatically escalate holdout items (`< threshold` after Tier 3) into the uncapped Tier 4 Forensic Sandbox. |
| `deep_scan` | `bool` | `false` | Force full subtitle OCR/ASR dialogue correlation even when filename + runtime fast-match. |
| `enable_asr_fallback` | `bool` | `true` | Run local `faster-whisper` ASR when embedded subtitles are missing or unreadable. |
| `enable_auto_split` | `bool` | `true` | Automatically split multi-episode compilation MKVs (`split_multi_episode` alias synced automatically). |
| `keep_source_on_promote` | `bool` | `false` | Preserve original raw `.mkv` in `source_dir` after promotion instead of unlinking unreferenced rips. |
| `verify_promotions` | `bool` | `true` | Perform EBML magic-header + full-file IEEE 802.3 CRC32 verification on every promoted `.mkv` and `.srt` (with fast `>64 MiB` local size/mtime verification and `.mkv.hash` reuse). |
| `write_hash_sidecars_on_promote` | `bool` | `true` | Write Housekeeping-compatible `<File>.mkv.hash` CRC32 sidecar JSON files alongside promoted `.mkv` masters (`v1.0.0-rc.20`). |
| `auto_align_with_sister_apps` | `bool` | `false` | Opt-in automatic coexistence preset alignment when a sister application (`Housekeeping`) is detected on shared library roots (`v1.0.0-rc.20`). |
| `multipart_handling_mode` | `string` | `"merge"` | `"merge"` (losslessly stitch `pt1+pt2` via `mkvmerge`) or `"keep_ptx"` (keep separate `* - * ptX.mkv` files with resolution-rung sidecars) (`v0.1.22`). |
| `subtitle_delivery_mode` | `string` | `"both"` | `"both"` (inject `.srt` tracks into `.mkv` + write external sidecars), `"sidecar_only"`, or `"inject_only"` (skips duplicate remuxing via `is_mkv_srt_injection_up_to_date()` and fails closed in `v0.1.23` by preserving external `.srt` sidecars with a warning whenever MKV track injection did not succeed). |
| `tv_episode_ordering_source` | `string` | `"tvdb_aired"` | `"tvdb_aired"` (align episodes, inline holiday specials, and 4-digit Year-Seasons to TheTVDB Aired order) or `"tmdb"` (`v0.1.22`). |
| `mkvmerge_path` | `string` | `"mkvmerge"` | Explicit `mkvmerge` binary path resolved by `_resolve_mkvmerge_bin(config)` (with fallback to `mkvmerge_bin`, `PATH`, and `C:\Program Files\MKVToolNix\mkvmerge.exe`). |
| `movie_runtime_tolerance_pct` | `float` | `0.15` | Allowed runtime variance (`15%`) when matching movies against TMDB. |
| `tv_runtime_tolerance_pct` | `float` | `0.20` | Allowed runtime variance (`20%`) when matching TV episodes against TMDB. |
| `max_path_limit` | `int` | `240` | Maximum Windows path length ceiling before title truncation is applied during staging/promotion. |
| `web_host` / `web_port` | `str`/`int` | `"0.0.0.0"` / `5180` | Bind address and TCP port for the Starlette/Uvicorn web server. |
| `trust_localhost` | `bool` | `true` | Auto-authenticate requests originating from `127.0.0.1` / `::1`. |
| `trust_tailscale_headers` | `bool` | `true` | Auto-authenticate `tailscale serve` requests carrying `Tailscale-User-Login` headers. |
| `ui_density` | `string` | `"compact"` | Default Web UI density (`"compact"`, `"comfortable"`, `"touch"`). |
| `forensic_tool_paths` | `object` | `{...}` | Map of allowlisted tool keys (`ffmpeg`, `ffprobe`, `mkvmerge`, `mkvextract`, `mkvinfo`, `subtitle_edit`, `chrome_lens_cli`, `tesseract`, `mediainfo`, plus custom keys) to executable paths. |

---

## 4. Ports, Single-Instance Mutex, Locks & Sister-App Coexistence

### 4.1 Network Ports Across the Local Sister Suite
| Port | Service / Application | Protocol & Role |
| :---: | :--- | :--- |
| **`:5180`** | **Redroom (Production)** | Starlette/Uvicorn Web Dashboard, REST API (`/api/v1/*`), SSE Hub (`/api/v1/events`), and HTTP 206 Media Streamer. |
| **`:8580`** | **Redroom Tailscale HTTPS PWA** | Provisioned via `tailscale serve --bg --https=8580 http://127.0.0.1:5180` for mobile WebAPK installation. |
| **`:15180`** | **Redroom (Sandbox)** | Isolated `--test-mode` verification port (`Sandbox\`) so testing never collides with Production `:5180`. |
| **`:5100`** | **Mother** | Suite Coordinator & Control Plane (polls Redroom `GET /api/health` and `GET /api/v1/telemetry`). |
| **`:5178`** | **Housekeeping** | Media Transcoder, Archiver & Collection Manifest Manager (shares `media_libraries` with Redroom). |
| **`:5179`** | **ShadowLibrary** | Digital Book & Comic Vault Appliance (probed via `/api/v1/coexistence/status` peer pills). |
| **`:8420`** | **Greenroom** | Catalog & Stream Hub (indexes promoted `Movies` and `TV Shows`). |

### 4.2 PID Files & Active Directory Lock Sentinels
1. **Daemon PID Sentinel (`<cache_dir>\redroom_web.pid` — [`web/daemon.py#L56-L102`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/daemon.py#L56-L102)):**
   - Written on daemon startup (`run_foreground_server()`) with `{"pid": <int>, "host": "0.0.0.0", "port": 5180, "started_at": <epoch>, "version": "0.1.23"}` (or `redroom_web_<port>.pid` when running on a non-5180 port like `:15180`).
   - Verified via both `is_pid_alive(pid)` (`OpenProcess` `PROCESS_QUERY_LIMITED_INFORMATION`) and `GET /api/health`.
2. **Staging & Scratch Work-Dir Lock (`<dir>\.in_progress.lock` — [`core/config.py#L404-L421`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/config.py#L404-L421)):**
   - Written inside active `.staging\<folder>\` and `scratch_dir\<task>\` directories with `{"pid": <int>, "timestamp": <epoch>}`.
   - `clean_scratch_and_orphans()` checks `_is_work_dir_actively_locked()`: if the recorded PID is still alive in Windows (or the lock is `< 600s` old when no PID is present), the folder is never touched; if the owning PID has exited, the stale lock and orphaned scratch folder are reclaimed automatically.
3. **4-Pillar Sister-App Shared Library Coexistence (`v1.0.0-rc.20` — [`core/coexistence.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/coexistence.py)):**
   - **Pillar 1 — Promotion Lock Sentinel (`.redroom_<pid>.hklock`):** `acquire_promotion_lock()` writes `<TargetDir>\.redroom_<pid>.hklock` before promoting files and `release_promotion_lock()` removes it on completion; `detect_sister_locks()` detects active `.housekeeping_<pid>.hklock` sentinels (`15m` stale ceiling + `psutil.pid_exists` dead-PID pruning).
   - **Pillar 2 — Bidirectional CRC32 Sidecar Bridge (`<File>.mkv.hash`):** `write_mkv_hash_sidecar()` writes `<File>.mkv.hash` alongside `promoted_integrity.json`, and `read_mkv_hash_sidecar()` reuses existing sidecars when byte size and `mtime` match so neither Redroom nor Housekeeping double-hashes promoted files.
   - **Pillar 3 — Watcher & Scanner Exclusions (`is_sister_temp_or_meta_file()`):** Both `MediaWatcher` and `LibraryMasterIndex` ignore `.hklock`, `.hash`, `.coexistence.json`, `.hk-part`, `.redroom-part`, and `.redroom_tmp_*` files.
   - **Pillar 4 — Coexistence Status, 1-Click Preset & Doctor Check:** `GET /api/v1/coexistence/status` and `POST /api/v1/coexistence/apply-recommendations` coordinate `<MediaLibraryRoot>\.coexistence.json` manifests, stagger Redroom's scheduled scan to `02:00` (`Below Normal`), and power `#rr-coexistence-banner` and the `sister_coexistence` System Doctor check.

---

## 5. Logs, Heartbeats, Crash Bundles & System Doctor

### 5.1 Rotating Log Files ([`core/logger.py#L19-L265`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/logger.py#L19-L265))
- **Size-Rotated Primary Log (`<log_dir>\redroom.log`):** Rotates at `10 MB` (`maxBytes=10,485,760`), retaining `5` backup files (`redroom.log.1` .. `redroom.log.5`).
- **Daily Historical Log (`<log_dir>\redroom_YYYY-MM-DD.log`):** Appends all log entries by calendar date and automatically prunes files older than `log_retention_days` (`default: 30 days`).
- **Installer Audit Log (`<log_dir>\installer.log`):** Records all setup, upgrade, backup, shortcut, and rollback operations performed by `Redroom-Setup-v*.exe`.

### 5.2 Crash Dumps & Telemetry Heartbeats ([`web/telemetry.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/telemetry.py#L35-L433))
- **Automatic Crash Bundles (`<log_dir>\crashes\crash_YYYYMMDD_HHMMSS_<pid>_v<version>.json`):** `install_crash_handlers()` hooks `sys.excepthook` and `threading.excepthook` to write structured JSON crash reports containing the exception type, message, full traceback, Python/OS version, and active queue snapshot.
- **15s SSE Keepalive & 6s Telemetry Heartbeat (`GET /api/v1/events` & `GET /api/v1/telemetry`):**
  - The SSE hub emits a `: keepalive` / `ping` frame every `15s` when idle and pushes a `telemetry` event every `6s` while clients are connected.
  - Subprocess runners (`mkvextract`, `mkvmerge`, `ffmpeg`, `chrome-lens-cli`, `faster-whisper`) emit live step progress (`\r\x1b[K` in CLI, `progress` SSE events in Web UI) at `<= 15s` intervals.

### 5.3 System Doctor & Scheduled Maintenance Jobs (`web/parity.py`, `web/orchestrator.py`)
`POST /api/v1/system/doctor/run` ([`web/parity.py#L323-L460`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/parity.py#L323-L460)) executes non-destructive verification across:
1. Python runtime version & `faster-whisper` / `rapidfuzz` / `psutil` availability.
2. External binary existence and `--version` execution for `mkvmerge`, `mkvextract`, `mkvinfo`, `ffmpeg`, `ffprobe`, `SubtitleEdit`, `chrome-lens-cli`, `tesseract`, and `MediaInfo`.
3. Directory existence and write-permission probes on `source_dir`, `processed_dir`, `scratch_dir`, and `cache_dir`.
4. TMDB API key presence, Antigravity AI runtime (`localharness.exe` / `GEMINI_API_KEY`) readiness, and `sister_coexistence` status (checking active `.hklock` sentinels, `.mkv.hash` sidecar settings, and schedule window overlaps).

Built-in scheduled jobs managed by `ScheduleManager` (`cache\schedules.json`) and executed on `RedroomWebOrchestrator` ([`web/orchestrator.py#L1945-L2015`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/orchestrator.py#L1945-L2015)):
- **`nightly_scan`** $\rightarrow$ `start_scan()`: Runs asynchronous source rip scanning and staging when Load Guard is clear.
- **`weekly_scratch_clean`** $\rightarrow$ `clean_scratch(max_age_hours=12.0)`: Delegates to `clean_temp_files(dry_run=False, max_age_hours=12.0)` to reclaim stale `scratch_dir` subfolders (`>= 12h`) whose `.in_progress.lock` PID is no longer alive.
- **`daily_integrity_audit`** $\rightarrow$ `audit_library_integrity()`: Non-destructively iterates `self.integrity_ledger.load_all()` (`promoted_integrity.json`), verifies file existence and Matroska EBML header/tail readability (`verify_mkv_ebml_header`), logs a structured summary, and returns Standard 18 dual-case telemetry (`total_item_count`/`totalItemCount`, `verified_count`/`verifiedCount`, `missing_count`/`missingCount`, `corrupt_count`/`corruptCount`, `verified_at_utc`/`verifiedAtUtc` ISO-8601 `YYYY-MM-DDTHH:mm:ss.fffZ`).

---

## 6. Backup, Restore & Migration Procedures

### 6.1 Creating a Manual or Scheduled State Backup
- **Via Web UI:** Open **System Doctor (`Alt+6`)** and click **📦 Backup State (.7z)** (`POST /api/v1/system/backup`).
- **Via CLI:**
  ```powershell
  D:\Programs\Redroom\Redroom.exe backup
  ```
- **Output Location:** `<data_dir>\backups\redroom-backup-v<Version>-YYYYMMDD_HHMMSS.7z` (runs headlessly via `CREATE_NO_WINDOW` and archives `config.json`, `cache\promoted_integrity.json` + legacy `cache\integrity_ledger.json`, `cache\library_master_cache.json`, `cache\schedules.json`, `cache\notifications.json`, `cache\config_snapshots.json`, and recent `logs\`).

### 6.2 Rolling Back Configuration Changes (20-Snapshot Ring Buffer)
Every configuration save automatically records a snapshot in `cache\config_snapshots.json`.
- To roll back via Web UI: Open **Settings & Tools (`Alt+7`) -> Config History (20 Snapshots)** and click **Restore** next to any timestamped snapshot (`POST /api/v1/config/snapshots/restore`).
- To export/import portable config files: Click **📥 Export JSON** or **📥 Export YAML** (`GET /api/v1/config/export?format=json|yaml`) and restore via `POST /api/v1/config/import`.

### 6.3 Restoring a Pre-Upgrade Installer Backup
Before every upgrade, `Redroom-Setup-v*.exe` creates `D:\Programs\Redroom\backups\pre-upgrade-v<PreviousVersion>-YYYYMMDD_HHMMSS.zip` containing the previous `Redroom.exe`, `app\`, and `scripts\`. To manually roll back to the previous binary state:
```powershell
D:\Programs\Redroom\Redroom.exe stop
Expand-Archive -LiteralPath "D:\Programs\Redroom\backups\pre-upgrade-v0.1.22-*.zip" -DestinationPath "D:\Programs\Redroom" -Force
D:\Programs\Redroom\Redroom.exe
```

---

## 7. Build, Deployment, Upgrade & Rollback Runbook

### 7.1 Building & Signing the Single-EXE Installer and `Releases\` Bundle
From `D:\Projects\Personal\Redroom\Dev\`, run [`scripts\build_installer.ps1`](file:///D:/Projects/Personal/Redroom/Dev/scripts/build_installer.ps1#L1-L452):

```powershell
powershell -ExecutionPolicy Bypass -File "D:\Projects\Personal\Redroom\Dev\scripts\build_installer.ps1"
```

What `build_installer.ps1` executes deterministically:
1. Reads the active version from `Dev\pyproject.toml` (`0.1.23`).
2. Compiles and Authenticode-signs `Redroom.exe` (`Dev\launcher\Redroom.Launcher.csproj`) in an ephemeral `%TEMP%\rr_lnch_*` directory and stages the clean release tree in `Builds\v<Version>\` (`Redroom.exe` + sanitized `AGENTS.md` + `app\` + `scripts\`).
3. Runs the **PII / Path Sanitization Regex Gate** across all staged files (blocking `C:\Users\<name>`, `D:\Projects\`, `D:\Programs\`, `AIza*`, and `sk-*`) and verifies the **Payload Completeness Gate** (`>= 45` files).
4. Leaves `Dev\lib\Foundation.*.dll` 100% read-only while GZip-staging `Foundation.Core.dll.gz` and `Foundation.Installer.dll.gz` in `%TEMP%` (`/p:FoundationResourceStageDir=...`, decompressed at runtime via `GZipStream` in `ResolveEmbeddedFoundationAssembly`), packages `payload.zip` + `metadata.json` (`PayloadSha256`, `FileCount`) in `%TEMP%\rr_inst_*`, compiles `Redroom.Installer.csproj` (`win-x64`, self-contained, single-file, zero PDBs), and signs `Installers\Redroom-Setup-v<Version>-win-x64.exe`.
5. Mirrors the newest signed installer to `D:\Projects\Installers\` (removing superseded `Redroom-Setup-*.exe` copies there) and runs `audit_installer.ps1` (`FindingCount: 0` across Pillars 1–4).
6. Generates the 6-file distribution bundle in `Releases\Latest\` (`Redroom-Setup-v<Version>-win-x64.exe`, sanitized `README.md` generated directly from `Dev\docs\USER_GUIDE.md` per [Standard 16 §3.5](file:///D:/Projects/Personal/_DevBible/16_PROJECT_DOSSIERS_AND_FEATURE_TRACKING.md), `FEATURES.md`, `RELEASE_NOTES.md`, `CHANGELOG.md`, and `SHA256SUMS.txt`) and compresses `Releases\Latest.7z` and `Releases\v<Version>.7z`.

### 7.2 Deploying an Approved Release to Canonical Production (`D:\Programs\Redroom\`)
> [!CAUTION]
> **Production Deployment Gate ([Standard 03 §2–§3](file:///D:/Projects/Personal/_DevBible/03_VERSIONING_AND_RELEASES.md)):** Never deploy to `D:\Programs\Redroom\` without explicit user confirmation, and never deploy `-nightly.*` or `-test.*` builds to Production.

```powershell
# 1. Verify installer signature and embedded payload hash
Get-AuthenticodeSignature "D:\Projects\Personal\Redroom\Installers\Redroom-Setup-v0.1.23-win-x64.exe"
& "D:\Projects\Personal\Redroom\Installers\Redroom-Setup-v0.1.23-win-x64.exe" --verify

# 2. Execute in-place upgrade (automatically stops daemon, backs up app\, preserves data\ & logs\)
& "D:\Projects\Personal\Redroom\Installers\Redroom-Setup-v0.1.23-win-x64.exe" --silent --install-dir "D:\Programs\Redroom"

# 3. Relaunch daemon and verify health on :5180
& "D:\Programs\Redroom\Redroom.exe" --no-browser
Invoke-RestMethod -Uri "http://127.0.0.1:5180/api/health"
```

---

## 8. Sandbox Verification Recipe (`D:\Projects\Personal\Redroom\Sandbox\`)

All live runtime verification and installer testing must execute inside `D:\Projects\Personal\Redroom\Sandbox\` on port `:15180` with `--test-mode` enabled so Production (`D:\Programs\Redroom\` on `:5180`) is never touched:

```powershell
$sb = "D:\Projects\Personal\Redroom\Sandbox"
$inst = "D:\Projects\Personal\Redroom\Installers\Redroom-Setup-v0.1.23-win-x64.exe"

# 1. Verify embedded payload SHA-256
& $inst --verify

# 2. Perform isolated --test-mode install into Sandbox\app
& $inst --test-mode --silent --no-shortcuts `
  --install-dir "$sb\app" `
  --data-dir "$sb\data" `
  --log-dir "$sb\logs"

# 3. Launch Sandbox daemon on port :15180 (never colliding with Production :5180)
& "$sb\app\Redroom.exe" serve --daemon `
  --port 15180 `
  --test-mode `
  --headless `
  --data-dir "$sb\data" `
  --config "$sb\data\config.json" `
  --log-dir "$sb\logs"

# 4. Probe Sandbox health, telemetry, coexistence, and System Doctor
Invoke-RestMethod -Uri "http://127.0.0.1:15180/api/health"
Invoke-RestMethod -Uri "http://127.0.0.1:15180/api/v1/telemetry"
Invoke-RestMethod -Uri "http://127.0.0.1:15180/api/v1/coexistence/status"
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:15180/api/v1/system/doctor/run"

# 5. Stop Sandbox daemon & verify --uninstall in Sandbox
& "$sb\app\Redroom.exe" stop --port 15180 --data-dir "$sb\data" --log-dir "$sb\logs"
& "$sb\app\app\Redroom-Uninstall.exe" --uninstall --test-mode --silent `
  --install-dir "$sb\app" `
  --data-dir "$sb\data" `
  --log-dir "$sb\logs"
```

---

## 9. Incident Playbooks (Empirical Production & Sandbox Case Studies)

### Playbook 1: Daemon Startup Timeout on `:5180` When Multi-Drive NAS Libraries Are Configured
- **Historical Incident:** [`v1.0.0-rc.15.2026-11-02_1810`](file:///D:/Projects/Personal/Redroom/Dev/docs/reports/archive/v1.0.0-rc.15.2026-11-02_1810.-.daemon-startup-hang-library-index-and-installer-daemon-stop-bugs.md)
- **Symptoms:** `Redroom.exe` or `start_daemon()` fails after 30s with `❌ Failed to start Redroom Web Dashboard on http://127.0.0.1:5180`, or multiple orphaned `pythonw.exe` processes appear in Task Manager while port `:5180` has `0` listeners.
- **Root Cause & Built-In Guard (`rc.16+`):** Synchronous multi-drive `LibraryMasterIndex.refresh()` across `V:\`, `W:\`, `X:\`, `Z:\` (`30 MB` `library_master_cache.json`) previously ran inside `RedroomWebOrchestrator.__init__()` before Uvicorn bound `:5180`. In `rc.16+`, Uvicorn binds `:5180` first (`<1s`) and runs `start_async_hydration()` in the background while trusting cached `folder_mtime_ns`.
- **Operator Recovery Steps (If a Portless Zombie `pythonw.exe` Holds a NAS Lock):**
  ```powershell
  # 1. Inspect any lingering python/pythonw processes running redroom.web.daemon
  Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match "redroom\.web\.daemon" } | Select-Object ProcessId, CommandLine
  # 2. Terminate orphaned daemon processes and remove stale PID sentinel
  Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match "redroom\.web\.daemon" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
  Remove-Item -LiteralPath "$env:USERPROFILE\.mkv-episode-matcher\cache\redroom_web.pid" -Force -ErrorAction SilentlyContinue
  # 3. Relaunch Redroom cleanly
  D:\Programs\Redroom\Redroom.exe
  ```

### Playbook 2: Queue Stalled During Multi-GB NAS Promotions or `mkvmerge` Compilation Splits
- **Historical Incident:** [`v1.0.0-rc.14.2026-11-02_1606`](file:///D:/Projects/Personal/Redroom/Dev/docs/reports/archive/v1.0.0-rc.14.2026-11-02_1606.-.watcher-stabilizing-freeze-promotion-contention-and-mkvmerge-timeout.md)
- **Symptoms:** Multi-GB promotions to an external/NAS drive (`X:\Media`) take hours, or a `>6 GB` Play-All compilation fails during Step 4/5 (`Splitting Compilation Segments`).
- **Root Cause & Built-In Guard (`rc.15+` & `rc.20`):** Promotions are serialized through a single-worker executor (`max_workers=1`) with unique `.redroom-part` temp filenames, a `16 MiB` copy buffer, fast local `>64 MiB` size/mtime verification (`rc.20`), and once-per-batch `LibraryMasterIndex.refresh(force=True)`, while `LosslessSplitter.compute_split_timeout()` scales `mkvmerge --split` timeouts dynamically by file size (`max(900, int(size_gb * 180))` seconds).
- **Operator Recovery Steps:**
  1. Click **🛑 Stop All** in the Top Command Bar (`POST /api/v1/system/stop-all`) to abort any wedged child subprocesses.
  2. Click **🧹 Clean Temp Files Now** under `Settings & Tools` (`POST /api/v1/clean`) to purge any orphaned `.redroom-part` or `split_*` scratch directories.
  3. Re-run **▶ Scan & Stage** or **✅ Promote Verified**.

### Playbook 3: Subtitle OCR Timeouts, Bracketed Path Crashes, or Google Lens CLI Traceback Storms
- **Historical Incidents:** [`v1.0.0-rc.19-hf.2.2026-11-03_0025`](file:///D:/Projects/Personal/Redroom/Dev/docs/reports/archive/v1.0.0-rc.19-hf.2.2026-11-03_0025.-.production-log-crashes-timeouts-and-spam.md), [`0.1.22.2026-11-11_1955`](file:///D:/Projects/Personal/Redroom/Dev/docs/reports/archive/0.1.22.2026-11-11_1955.-.full-audit-errors-and-optimizations.md)
- **Symptoms:** `'SubtitleEdit.exe' timed out` during an AI consultation, PowerShell `Set-Content` wildcard failures on `[`/`]` edition folders, or `chrome-lens-cli.exe` Python `Traceback` errors retrying across dozens of composite sheets.
- **Root Cause & Built-In Guard (`rc.19-hf.3` & `v0.1.23`):** `ocr_embedded_subtitle_stream()` fast-paths staged `.srt` files and slices VobSub `.idx` cue timestamps (`_slice_vobsub_idx_to_window()`); `core/subtitles.py` writes composite `manifest.json` via `[System.IO.File]::WriteAllText` (bypassing PowerShell wildcard globbing); and `core/subtitle_ocr.py` detects deterministic `chrome-lens-cli` crashes (`is_deterministic_lens_cli_crash()`) or `>= 2` consecutive initial failed sheets (`0` successes) to trip a 10-minute session circuit breaker (`is_lens_circuit_open()`) and fall back in `<3s` to SubtitleEdit Tesseract OCR. Furthermore, under `subtitle_delivery_mode == "inject_only"`, `transactional_promote_item()` fails closed by preserving external `.srt` sidecars whenever `mkvmerge` (`_resolve_mkvmerge_bin(config)`) is unavailable or track muxing fails.

### Playbook 4: Cross-App Media Library Collision Between Redroom (`:5180`) and Housekeeping (`:5178`)
- **Historical Incident:** [`v1.0.0-rc.19-hf.3.2026-11-03_1715`](file:///D:/Projects/Personal/Redroom/Dev/docs/reports/archive/v1.0.0-rc.19-hf.3.2026-11-03_1715.-.interapp-media-library-coexistence.md)
- **Symptoms:** Housekeeping transcodes or hashes a movie/series directory at the exact moment Redroom is promoting a new `.mkv` master or `.srt` sidecar suite into that folder.
- **Built-In Operational Safeguards (`v1.0.0-rc.20` — [`core/coexistence.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/coexistence.py)):**
  1. During every promotion, Redroom automatically acquires `<TargetDir>\.redroom_<pid>.hklock` and stages transfers as `.redroom-part` so Housekeeping skips in-flight directories.
  2. Redroom writes `<File>.mkv.hash` CRC32 sidecar JSON files alongside `promoted_integrity.json` (`write_hash_sidecars_on_promote = True`) and reuses valid `.mkv.hash` sidecars written by Housekeeping so neither app double-hashes promoted files.
  3. Click **⚡ Apply Recommended Coexistence Preset** in the `#rr-coexistence-banner` (or call `POST /api/v1/coexistence/apply-recommendations`) to stagger Redroom's scheduled scan to `02:00` (`Below Normal` priority) ahead of Housekeeping's `03:00`/`04:00` window and persist `<MediaLibraryRoot>\.coexistence.json`.
