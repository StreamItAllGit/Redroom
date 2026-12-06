# Redroom Media Engine — Architecture & Engineering Manual

- **Document:** `ARCHITECTURE.md` (Technical Manual 1 of 4)
- **Active Build Version:** `v0.3.0-alpha.1` (Pre-Release Alpha 1; `v0.2.1` Baseline)
- **Last Updated:** `2026-12-06`
- **Primary Stack:** Python 3.12+ (`Starlette` + `Uvicorn` + `sse-starlette` + `Typer` + `Watchdog` + `faster-whisper` over `ctranslate2` + `rapidfuzz` + `psutil` + Win32 `ctypes` System Tray + `Foundation v0.5.5` `foundation_core`), relocatable embedded Python 3.13 + offline `cp313` wheelhouse, paired with native C# `.NET 8` (`net8.0-windows`) `RootLauncherHost` launcher (`Redroom.exe`) and wrapped `Foundation.Installer.StandardInstallerHost` Dual-Installer.
- **Default Install Root:** `%LOCALAPPDATA%\Programs\StreamItAll\Mother\Redroom\`
- **Default Ports & Routes:** `127.0.0.1:5180` (Standalone Web Dashboard & REST/SSE API), `/app/redroom/` (`Mother v0.3.0` subpath reverse proxy), `:8580` (Tailscale Serve HTTPS PWA)

---

## 1. System Context & Runtime Model

Redroom is a local-first, autonomous optical disc rip (`MKV`) processing, multi-signal episode/movie identification, 8-role subtitle suite generation, and lossless compilation-splitting appliance. It monitors local disc-rip intake directories, stages zero-copy NTFS hardlinks inside `<sourceDir>\.staging\`, extracts and OCRs/transcribes embedded dialogue, matches against canonical TheTVDB (aired) and TMDB catalogs (with optional AI escalation), and promotes CRC32-verified masters (`<Edition>` subfolders and unified `Extras\`) into canonical media libraries.

### 1.1 Process & Threading Topology
At runtime, Redroom operates as a **detached background Python daemon** (`app\python\python.exe -m redroom.web.daemon --run-foreground` in packaged builds, or `Dev\.venv\Scripts\python.exe` in dev) supervised by a thin native `.NET 8` root launcher (`Redroom.exe`):
1. **Thin Root Bootstrapper ([`Dev/launcher/Program.cs`](../launcher/Program.cs)):** Reuses `Foundation.Launcher.RootLauncherHost` (`NormalizeRelativePathArgs`, `ShouldWaitForChild`) to locate bundled `app\python\python.exe` + `app\redroom\` with zero hardcoded host Python paths, failing closed with `ExitCode = 2` on `--automation-port` in Release builds and `ExitCode = 3` on `SandboxEnvironmentSeam` escapes.
2. **ASGI Web Server, Subpath Proxy & SSE Hub ([`Dev/redroom/web/server.py`](../redroom/web/server.py), [`Dev/redroom/web/subpath_proxy.py`](../redroom/web/subpath_proxy.py), [`Dev/redroom/web/daemon.py`](../redroom/web/daemon.py)):** Binds `127.0.0.1:5180` (enforced under `--managed-by-suite` / `--bind 127.0.0.1`) serving the 7-tab Web UI, REST endpoints (`/api/v1/*` and `/api/*`), HTTP `206` Byte-Range MKV streaming (`/api/v1/media/stream`), and GZip-bypassed Server-Sent Events (`/api/v1/events` with `10s` keepalive and `X-Accel-Buffering: no`).
3. **Pure-ASGI Auth & Immediate Disconnect Propagation ([`Dev/redroom/web/auth.py`](../redroom/web/auth.py)):** `RedroomAuthMiddleware` executes as a pure ASGI callable (`async def __call__(scope, receive, send)`), storing verdicts on `scope["state"]["auth"]` without buffering response streams so client disconnects immediately cancel preview `ffmpeg` subprocesses.
4. **Asynchronous Initial Hydration Thread ([`Dev/redroom/web/orchestrator.py`](../redroom/web/orchestrator.py)):** `RedroomWebOrchestrator.start_async_hydration()` runs on a background daemon thread after Uvicorn binds `:5180` so `/api/v1/health` responds in `<1s`.
5. **Decoupled File-Stability Watcher & Pipeline Worker ([`Dev/redroom/core/watcher.py`](../redroom/core/watcher.py), [`Dev/redroom/core/watcher_debounce.py`](../redroom/core/watcher_debounce.py)):** `RipDebounceHandler` ticks `1s` size/Win32-lock stability checks and drains stabilized rips to `_ready_queue`, ordering standalone tracks before Play-All compilations.
6. **Single-Worker Serialized Promotion Executor ([`Dev/redroom/web/orchestrator.py`](../redroom/web/orchestrator.py)):** `ThreadPoolExecutor(max_workers=1)` serializes multi-GB promotions and CRC32 read-back checks to prevent drive thrashing.
7. **Smart Scheduler & Win32 Tray ([`Dev/redroom/web/parity.py`](../redroom/web/parity.py), [`Dev/redroom/web/tray.py`](../redroom/web/tray.py)):** `ScheduleManager` checks CPU load and fullscreen D3D state before firing scheduled jobs; `RedroomSystemTray` runs a pure `ctypes` Win32 notification icon when standalone (suppressed under `--managed-by-suite`).

```mermaid
flowchart TB
    subgraph Clients ["Operator Surfaces & Suite Callers"]
        DesktopApp["Chromeless App Window - Edge/Chrome --app"]
        MobilePWA["Mobile / Tablet PWA - :5180 or Tailscale HTTPS :8580"]
        MotherProxy["Mother Suite Gateway - :5100 /app/redroom/"]
        TrayUI["Win32 System Tray Icon - Suppressed When Managed"]
        CLIUser["Typer CLI - Redroom.exe / python -m redroom"]
        Sisters["Sister Apps - Housekeeping :5178 / ShadowLibrary :5179 / Greenroom :8420"]
    end

    subgraph HostProcess ["Redroom Daemon Process (Embedded Python 3.13 / >=3.12 - Port :5180)"]
        Launcher["Thin Root Launcher - RootLauncherHost"]
        Starlette["Starlette ASGI + Subpath Proxy + Pure-ASGI Auth"]
        SSE["Multi-Track SSE Hub - /api/v1/events (No GZip, 10s Keepalive)"]
        Orch["RedroomWebOrchestrator - Queue, SSE & Serialized Promote"]
        Settings["SettingsStoreV2 + DpapiSecretsStore + QuarantineStoreV2"]
        Coex["Coexistence + PidSentinelLock + SandboxEnvironmentSeam"]
        Pipe["MediaPipeline + ProgressiveMatcher + Splitter + Subtitles"]
        Integrity["IntegrityLedger + Hashing (CRC32)"]
        LibIdx["LibraryMasterIndex + Fast os.scandir() Scanner"]
    end

    subgraph StorageAndTools ["External CLI Tools & Local State"]
        Tools["MKVToolNix / FFmpeg / SubtitleEdit / Tesseract / faster-whisper (ctranslate2)"]
        ConfigFiles[("data/config/settings*.json + data/secrets.dpapi + data/quarantine/")]
        MediaLibs[("Canonical Media Libraries - Movies & TV Shows ({edition-*})")]
    end

    CLIUser --> Launcher --> Starlette
    DesktopApp <--> Starlette
    MobilePWA <--> Starlette
    MotherProxy <-->|"X-Forwarded-Prefix: /app/redroom"| Starlette
    Sisters <--> Coex
    TrayUI <--> Orch
    Starlette --> SSE
    Starlette <--> Orch
    Orch <--> Settings
    Orch <--> Coex
    Orch <--> Pipe
    Orch <--> Integrity
    Orch <--> LibIdx
    Pipe --> Tools
    Settings --> ConfigFiles
    Integrity --> MediaLibs
    LibIdx <--> MediaLibs
```

---

## 2. Assembly & Hybrid Module Dependency Graph

Redroom pairs two `.NET 8` C# executables (`Redroom.Launcher` and `Redroom.Installer`, linking pinned `Foundation v0.5.5` assemblies in `Dev/lib/`) with the modular Python `redroom` package (`redroom.core`, `redroom.features.ai`, `redroom.web`, `redroom.ui`).

```mermaid
flowchart TD
    subgraph DotNet ["Native .NET 8 Binaries & Packaging (win-x64)"]
        CsLauncher["Dev/launcher/Program.cs - Redroom.exe (RootLauncherHost)"]
        CsRunner["Dev/installer/RedroomInstallerRunner.cs + ArgParser.cs - Async StandardInstallerHost"]
        CsHooks["Dev/installer/RedroomInstallerHooks.cs + ProcessHooks.cs + SignalHooks.cs + MotherHooks.cs"]
        InstManifest["Dev/installer/installer.manifest.json (schemaVersion: 2)"]
        PyEmbed["Relocatable Embedded Python 3.13 + cp313 Wheelhouse (pkg_python_embed.py)"]
        CsRunner --> CsHooks
        CsRunner --> InstManifest
        CsRunner -.->|"Bundles payload"| CsLauncher
        CsRunner -.->|"Bundles runtime"| PyEmbed
    end

    subgraph PyWeb ["Python Web & Suite Layer (redroom.web / redroom.ui)"]
        PyCLI["redroom/ui/cli.py - Typer CLI (_safe_echo, ExitCode 2/3)"]
        WebDaemon["redroom/web/daemon.py - Lifecycle & --managed-by-suite"]
        WebProxy["redroom/web/subpath_proxy.py - Prefix & MOTHER_GATEWAY_URL Fallback"]
        WebServer["redroom/web/server.py - Starlette Routes & GZip-Safe SSE"]
        WebAuth["redroom/web/auth.py - Pure-ASGI 6-Tier AuthMiddleware"]
        WebNet["redroom/web/network.py - CIDR, Loopback & Tailscale Helpers"]
        WebMedia["redroom/web/media.py - HTTP 206 Stream & WebVTT"]
        WebOrch["redroom/web/orchestrator.py - Queue, SSE & DPAPI Indicators"]
        WebStatic["redroom/web/static/ - subpath-base.js (rrUrl), sw.js v0.2.0"]
    end

    subgraph PyCore ["Python Domain Core (redroom.core)"]
        CoreCfg["config.py - RedroomConfig & _default_data_home()"]
        CoreSetV2["settings_v2.py - SettingsStoreV2 (GranularSettingsStore)"]
        CoreDpapi["secrets_dpapi.py - DpapiSecretsStore (secrets.dpapi)"]
        CoreQuar["quarantine_store.py - QuarantineStoreV2 (schemaVersion: 2)"]
        CoreHash["hashing.py - StreamHashDigest & .hash Helpers"]
        CoreCoex["coexistence.py - PidSentinelLock & .mkv.hash"]
        CorePipe["pipeline.py + matcher.py + tvdb_alignment.py + splitter.py + multipart.py"]
        CoreSubs["subtitles.py + subtitle_ocr.py + subtitle_injector.py + asr.py (ctranslate2)"]
        CoreInteg["integrity.py + library_scanner.py + library_index.py"]
    end

    CsLauncher --> PyCLI --> WebDaemon --> WebServer
    WebServer --> WebProxy
    WebServer --> WebAuth
    WebAuth --> WebNet
    WebServer --> WebOrch
    WebServer --> WebMedia
    WebServer --> WebStatic
    WebOrch --> CorePipe
    WebOrch --> CoreInteg
    CoreCfg --> CoreSetV2
    CoreCfg --> CoreDpapi
    CoreCfg --> CoreQuar
    CorePipe --> CoreSubs
    CoreInteg --> CoreHash
    CoreInteg --> CoreCoex
```

### 2.1 `v0.2.0` Core, Web & Packaging Modules

| File Path | Role & Key Symbols |
| :--- | :--- |
| [`Dev/redroom/__init__.py`](../redroom/__init__.py) | Package version (`0.2.1`) and `ensure_foundation_sdk_path()` `sys.path` bootstrap (`Dev/lib` / `app/lib`). |
| [`Dev/redroom/core/settings_v2.py`](../redroom/core/settings_v2.py) | `SettingsStoreV2` wrapping `foundation_core.settings.GranularSettingsStore` (`data/config/settings.json`, `settings.pipeline.json`, `settings.tools.json`, `_extra`, `v1 -> v2` migration; envelope keys excluded from `_extra`). |
| [`Dev/redroom/core/secrets_dpapi.py`](../redroom/core/secrets_dpapi.py) | `DpapiSecretsStore` (`ctypes.windll.crypt32` `CurrentUser` DPAPI using `"Foundation.Core.DpapiSecretStore.v1"` entropy, wrong-user `.corrupt_<ts>` quarantine recovery, `scrub_plaintext_secrets()`, `has*` indicators). |
| [`Dev/redroom/core/quarantine_store.py`](../redroom/core/quarantine_store.py) | `QuarantineStoreV2` managing `data/quarantine/quarantine.manifest.json` (`schemaVersion: 2`). |
| [`Dev/redroom/core/hashing.py`](../redroom/core/hashing.py) | `StreamHashDigest`, `compute_stream_hashes`, and sidecar `.hash` helpers (decoupled from removed vendored `foundation_core`). |
| [`Dev/redroom/core/coexistence.py`](../redroom/core/coexistence.py) | `.hklock` & work-dir locking via `foundation_core.locks.{PidSentinelLock, get_process_state, utc_iso_ms}` (`±2s` PID-reuse safe). |
| [`Dev/redroom/core/config.py`](../redroom/core/config.py) & `config_*.py` | Thin facade over modular `<= 366` SLOC config slices (`config_paths`, `config_priority`, `config_subprocess`, `config_watchdog`, `config_scratch`, `config_tools`, `config_options`, `config_env`, `config_models`). |
| [`Dev/redroom/core/forensic_sandbox.py`](../redroom/core/forensic_sandbox.py) & [`Dev/redroom/features/ai/`](../redroom/features/ai/) | Thin `ForensicSandboxSession` facade over `sandbox_{bootstrap,ipc,guards,media_args,setup,exec,tools}.py`. |
| [`Dev/redroom/core/pipeline.py`](../redroom/core/pipeline.py) & `features/ingestion/` | Thin `MediaPipeline` facade over 16 modular `<= 339` SLOC slices (`models`, `discovery`, `staging*`, `candidates`, `dialogue`, `pre_match`, `matching`, `ai_*`, `dual_staging`, `compilation_segments`, `splitting`, `runner`). |
| [`Dev/redroom/core/matcher.py`](../redroom/core/matcher.py) & `features/matching/` | Thin `ProgressiveMatcher` facade over `models`, `scoring`, `episode_scoring`, `episode_matcher`, `movie_matcher`, `fast_matcher`, and `progressive`. |
| [`Dev/redroom/core/subtitles.py`](../redroom/core/subtitles.py) & `features/subtitles/` | Thin `SubtitleManager` facade over `srt_utils`, `sdh_roles`, `demuxer`, `track_extractor`, `bitmap_ocr`, and `suite_extractor`. |
| [`Dev/redroom/core/integrity.py`](../redroom/core/integrity.py) & `features/integrity/` | Thin integrity facade over `models`, `checks`, `ledger`, `planning`, `cleanup`, and `promote`. |
| [`Dev/redroom/ui/cli.py`](../redroom/ui/cli.py) & `cli_*.py` | Thin Typer entrypoint over `cli_io`, `cli_security`, `cli_stage`, `cli_pipeline_cmds`, and `cli_server_cmds`. |
| [`Dev/redroom/core/antigravity_bridge.py`](../redroom/core/antigravity_bridge.py) & [`Dev/redroom/features/ai/`](../redroom/features/ai/) | Thin `AntigravityBridge` facade over modular `<= 380` SLOC AI slices (`text_utils`, `runtime_discovery`, `cli_runner`, `candidate_pool`, `topology_scoring`, `tools_*` + `tool_registry`, `sdk_consult`/`sdk_prompts`, `consult_*`, `folder_*`, `batch_consult`). |
| [`Dev/redroom/core/asr.py`](../redroom/core/asr.py) | `LocalASREngine` over `faster-whisper` and `ctranslate2` (zero `torch` dependency). |
| [`Dev/redroom/web/network.py`](../redroom/web/network.py) | CIDR/loopback IP classification, `Tailscale-User` header validation, and proxy-header trust checks consumed by `auth.py`. |
| [`Dev/redroom/web/subpath_proxy.py`](../redroom/web/subpath_proxy.py) | `X-Forwarded-Prefix` validation, `MOTHER_GATEWAY_URL` origin fallback (when `X-Forwarded-Host` is absent), and subpath URL construction for `/app/redroom/` routing. |
| [`Dev/redroom/web/static/subpath-base.js`](../redroom/web/static/subpath-base.js) | `rrBasePrefix()` and `rrUrl(path)` client-side subpath prefix helpers used across `app.js`, `shell-parity.js`, `library-parity.js`, and `sw.js`. |
| [`Dev/suite.manifest.json`](../suite.manifest.json) | Strict `camelCase` `v2` `Mother` suite descriptor (`sdkVersion: "0.5.5"`, `minSuiteVersion: "0.3.0"`, `gatewayBasePath: "/app/redroom"`, `residency`, `workerArgs`). |
| [`Dev/installer/RedroomInstallerRunner.cs`](../installer/RedroomInstallerRunner.cs) | Async `StandardInstallerHost` wrapper (`ArgParser.cs`, `Hooks.cs`, `ProcessHooks.cs`, `SignalHooks.cs`, `MotherHooks.cs`) with dedicated STA UI thread and Release `ExitCode = 2` / Sandbox `ExitCode = 3` guards. |
| [`Dev/scripts/pkg_stage.py`](../scripts/pkg_stage.py) | Stages clean `Builds/v<Version>/` alongside [`pkg_python_embed.py`](../scripts/pkg_python_embed.py), [`pkg_release_bundle.py`](../scripts/pkg_release_bundle.py), and [`pkg_release_archives.py`](../scripts/pkg_release_archives.py). |

---

## 3. End-to-End Data Flow Across Core Pipelines

### 3.1 Settings v2 Migration, DPAPI Vault & Containment Boot
1. **Data Home Resolution:** `_default_data_home()` resolves `<InstallRoot>\data` or `%LOCALAPPDATA%\Redroom\data` (or `<SuiteDir>\Mother\Redroom\data`), obeying `--data-dir` / `REDROOM_DATA_DIR` and `foundation_core.sandbox_seam` (`ExitCode = 3` on host path escapes).
2. **Stepwise `v1 -> v2` Import:** On startup with legacy `config.json` present, `SettingsStoreV2` imports fields into `data/config/settings.json` + domain splits (`settings.pipeline.json`, `settings.tools.json`), maps `"both"` -> `"sidecar_and_inject"` and `"inject_only"` -> `"inject_mkv"`, preserves unknown fields in `_extra`, and migrates secret keys into `DpapiSecretsStore` (`data/secrets.dpapi`).
3. **Resilient Secret Recovery:** Wrong-user/corrupt `secrets.dpapi` files are quarantined to `data/quarantine/secrets.corrupt_<ts>.dpapi` with a warning instead of failing startup.

### 3.2 Ingestion, Subtitles, Splitting & Transactional Promotion
1. **Discovery & Hardlink Staging:** `MediaPipeline.scan_source()` orders standalone rips before Play-All compilations, assigns deterministic `work_uid` slugs, and links files inside `<sourceDir>\.staging\` via `os.link()` guarded by `PidSentinelLock`.
2. **Subtitle Extraction, OCR & Injection:** Single-pass `mkvextract`, bracket-safe OCR manifests with 10-minute Lens crash circuit breaker to Tesseract, `faster-whisper` ASR (`ctranslate2`), and non-destructive `.srt` injection (`sidecar_and_inject` | `sidecar_only` | `inject_mkv`, failing closed by preserving `.srt` sidecars).
3. **Lossless Splitting & Multi-Part Handling:** `LosslessSplitter` splits compilations with file-size-scaled timeouts; `multipart.py` handles `merge` (`mkvmerge +`) vs `keep_ptx` (`* - * ptX.mkv`).
4. **CRC32 Promotion & Coexistence:** `transactional_promote_item()` checks `has_active_foreign_hklock()`, acquires `PidSentinelLock` `.redroom_<pid>.hklock`, validates EBML headers, streams with `16 MiB` buffers, writes `<File>.mkv.hash`, and records entries in `IntegrityLedger` (`promoted_integrity.json`).

### 3.3 `Mother v0.3.0` Subpath Reverse Proxy (`/app/redroom/`)
All 6 reverse-proxy routing traps are eliminated in `v0.2.0`:
1. `index.html` loads relative `./static/...` and `./manifest.webmanifest` links and loads `./static/subpath-base.js` first.
2. `app.js`, `shell-parity.js`, and `library-parity.js` route every `fetch`, `EventSource`, `serviceWorker.register("./sw.js", { scope: "./" })`, and preview URL through `rrUrl()`.
3. `sw.js` (`redroom-shell-v0.2.0`) bypasses `/\/api\//` requests and caches relative `./` shell resources; `manifest.webmanifest` uses `"id": "./"`, `"start_url": "./"`, `"scope": "./"`.
4. `subpath_proxy.py` validates `X-Forwarded-Prefix` and `web/media.py` prepends the sanitized prefix to synthesized media URLs while keeping HTTP `206` byte-range streaming intact.
5. `_MediaSafeGZipMiddleware` skips compression on `/api/v1/events` SSE and `/api/v1/media/*` streams, emitting `10s` SSE keepalives with `Cache-Control: no-cache` and `X-Accel-Buffering: no`.
6. Pure-ASGI `RedroomAuthMiddleware` avoids `BaseHTTPMiddleware` buffering so client disconnects cancel preview `ffmpeg` subprocesses immediately.

---

## 4. Persistent State & Structured Stores

| Artifact | Canonical Path | Owner Module | Mechanism & Purpose |
| :--- | :--- | :--- | :--- |
| **`settings.json` (+ splits)** | `<dataDir>\config\settings*.json` | `core/settings_v2.py` | `GranularSettingsStore` atomic `.tmp -> fsync -> .bak -> replace`, `schemaVersion: 2`, `_extra` retention, `20`-snapshot `config_history/`. |
| **`secrets.dpapi`** | `<dataDir>\secrets.dpapi` | `core/secrets_dpapi.py` | DPAPI `CurrentUser`-encrypted UTF-8 JSON secret dict (`"Foundation.Core.DpapiSecretStore.v1"` entropy). |
| **`quarantine.manifest.json`** | `<dataDir>\quarantine\quarantine.manifest.json` | `core/quarantine_store.py` | `schemaVersion: 2` tracking quarantined corrupt configs/secrets/media (`originalFilePath`, `quarantinedFileName`, `quarantinePath`, `quarantineStorageMode`, `reason`, `isQuarantined`, `createdAtUtc`). |
| **`promoted_integrity.json`** | `<cacheDir>\promoted_integrity.json` | `core/integrity.py` | Atomic JSON ledger of promoted `.mkv` and `.srt` CRC32/EBML metadata. |
| **`library_master_cache.json`** | `<cacheDir>\library_master_cache.json` | `core/library_index.py` | Multi-drive leaf-`mtime_ns` cache across `mediaLibraries`. |
| **`redroom_web.pid` & `.hklock`** | `<cacheDir>\redroom_web.pid`, `<dir>\.redroom_<pid>.hklock` | `web/daemon.py`, `core/coexistence.py` | `PidSentinelLock` process-start-time-verified (`±2s`) daemon and directory mutation sentinels. |

---

## 5. Architectural Decisions (ADRs)

- **ADR-001 — Zero-Copy NTFS Hardlink Staging:** Stage working items inside `<sourceDir>\.staging\` via `os.link()` so multi-GB disc rips incur zero duplicate disk writes before promotion.
- **ADR-002 — Background Hydration After Immediate Port Bind:** Bind `:5180` first (`<1s` `/api/v1/health`) and populate `LibraryMasterIndex` asynchronously so large multi-drive collections never block startup.
- **ADR-003 — `GranularSettingsStore` v2 + Local DPAPI Vault:** Split primary, pipeline, and tool settings out of monolithic `config.json` and isolate secrets in `CurrentUser`-scoped `secrets.dpapi` with graceful wrong-user recovery.
- **ADR-004 — Wrapped `StandardInstallerHost` + Relocatable Python 3.13:** Wrap `Foundation.Installer.StandardInstallerHost` / `InstallerEngineCore` via `RedroomInstallerRunner.cs` so Redroom shares unified 4-pillar Dual-Setup/Portable packaging while executing Redroom-specific legacy daemon stops, `Mother` manifest staging, and embedded Python 3.13 offline provisioning.
- **ADR-005 — Subpath-Safe Reverse Proxy & Pure-ASGI Auth:** Eliminate `BaseHTTPMiddleware` and root-relative `/api/`/`/static/` literals so Redroom operates identically standalone on `/` and proxied under `Mother` `/app/redroom/`.

---

## 6. Extension Playbooks

1. **Adding a REST API Endpoint:** Add the handler method on `RedroomWebOrchestrator` (or `web/parity.py`), mount `/api/v1/<resource>` in `web/server.py`, call `rrUrl("/api/v1/<resource>")` in frontend JS, update [`INTERFACES.md`](INTERFACES.md), and add isolated `unittest` coverage in `Dev/tests/`.
2. **Adding a `SettingsStoreV2` Key:** Register canonical `camelCase` key defaults in `SettingsStoreV2` (`core/settings_v2.py`) and `Dev/config/settings.example.json`, add any legacy `v1` import mapping, and document in [`OPERATIONS.md`](OPERATIONS.md). Never store credentials in `settings*.json`—route secrets exclusively through `DpapiSecretsStore`.
