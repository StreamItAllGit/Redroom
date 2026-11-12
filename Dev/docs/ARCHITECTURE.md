# Redroom Media Engine — Architecture & Engineering Manual

- **Project:** `Redroom` (`D:\Projects\Personal\Redroom\`)
- **Active Build Version:** `v0.1.23` (Next In-Dev Target: `v0.1.24`)
- **Last Updated:** `2026-11-11`
- **Primary Stack:** Python 3.11+ (`Starlette` + `Uvicorn` + `sse-starlette` + `Typer` + `Watchdog` + `faster-whisper` + `rapidfuzz` + `psutil` + Win32 `ctypes` System Tray + `foundation_core` SDK `v0.2.0` / `v0.1.0`) paired with a native C# `.NET 8` (`net8.0-windows`) launcher (`Redroom.exe`), single-EXE Authenticode-signed WinForms installer (`Redroom-Setup-v0.1.23-win-x64.exe`), and GZip-embedded `Foundation.Core.dll.gz` / `Foundation.Installer.dll.gz` (`v0.2.1` read-only SDK).
- **Canonical Production Root:** `D:\Programs\Redroom\`
- **Default Ports:** `:5180` (Production Web Dashboard & REST/SSE API), `:8580` (Tailscale Serve HTTPS PWA), `:15180` (Sandbox Verification)

---

## 1. System Context & Runtime Model

Redroom is a local-first, autonomous optical disc rip (`MKV`) processing, multi-signal episode/movie identification, 8-role subtitle suite generation, and lossless compilation-splitting engine. It monitors raw MakeMKV/disc rip directories, stages hardlinked working copies inside `<source_dir>\.staging\`, extracts and OCRs embedded bitmap/text subtitle tracks, correlates spoken dialogue against TMDB metadata and a 4-tier Antigravity AI forensic escalation bridge, and promotes CRC32-verified masters (`{edition-DVD}`, `{edition-BR}`, `{edition-UHD}`) into canonical Plex/Jellyfin media libraries (`Processed` and configured `media_libraries`).

### 1.1 Process & Threading Topology
At runtime in Production (`D:\Programs\Redroom\`), Redroom operates as a **detached background Python daemon (`pythonw.exe -m redroom.web.daemon --run-foreground`)** supervised by a native Win32 C# bootstrapper (`Redroom.exe`):
1. **Native Root Bootstrapper ([`Dev/launcher/Program.cs`](file:///D:/Projects/Personal/Redroom/Dev/launcher/Program.cs#L24-L163)):** `Redroom.exe` resolves the installed Python runtime (`app\.venv\Scripts\python.exe` or system Python), sets `PYTHONPATH` to `app\`, and delegates to `python -m redroom.ui.cli open` (interactive desktop launch) or forwards CLI subcommands directly.
2. **ASGI Web Server & Event Loop ([`Dev/redroom/web/server.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/server.py#L229-L822), [`Dev/redroom/web/daemon.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/daemon.py#L431-L526)):** Runs Uvicorn on `0.0.0.0:5180` serving the 7-tab Web Dashboard, 49 REST endpoints (`/api/v1/*` and `/api/*`), HTTP 206 Byte-Range MKV streaming (`/api/v1/media/stream`), and the real-time Server-Sent Events hub (`/api/v1/events`).
3. **Asynchronous Initial Hydration Thread ([`Dev/redroom/web/orchestrator.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/orchestrator.py#L381-L429)):** `RedroomWebOrchestrator.start_async_hydration()` runs on a background daemon thread (`redroom-hydration`) *after* Uvicorn binds port `:5180` so `/api/health` responds in `<1s` even when `library_master_cache.json` spans 30+ MB across 5 NAS/external drives (`D:`, `V:`, `W:`, `X:`, `Z:`).
4. **Decoupled File-Stability Watcher & Pipeline Worker Threads ([`Dev/redroom/core/watcher.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/watcher.py#L140-L368)):** `RipDebounceHandler` runs two dedicated daemon threads: `_debouncer_loop` (ticks 1s file-size and Win32 exclusive-open lock stability checks) and `_ready_worker_loop` (drains stabilized files from `_ready_queue`, ordering standalone episode rips ahead of Play-All compilations).
5. **Single-Worker Serialized Promotion Executor ([`Dev/redroom/web/orchestrator.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/orchestrator.py#L298-L304)):** `self._promotion_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="redroom-promote")` serializes all multi-GB file copies and CRC32 read-back verifications to `Processed` (`X:\Media`), preventing concurrent disk thrashing.
6. **Smart Scheduler & Heavy-Load Deferral Loop ([`Dev/redroom/web/parity.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/parity.py#L147-L320)):** `ScheduleManager` ticks every `15s` on a daemon thread, checking host CPU load (`psutil.cpu_percent`) and Windows Fullscreen/D3D presentation state (`SHQueryUserNotificationState`) before firing due Daily, Weekly, or Periodic jobs.
7. **Native Win32 System Tray Thread ([`Dev/redroom/web/tray.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/tray.py#L261-L542)):** `RedroomSystemTray` runs a pure `ctypes` `user32`/`shell32` Win32 message pump (`NIM_ADD`/`NIM_MODIFY`/`NIM_DELETE`) on its own daemon thread so closing the chromeless Edge/Chrome `--app` window drops browser RAM to `0 MB` while the engine stays resident in the Windows notification area.

```mermaid
flowchart TB
    subgraph Clients ["Operator Surfaces & Sister Apps"]
        DesktopApp["Chromeless App Window · Edge/Chrome --app"]
        MobilePWA["Mobile / Tablet PWA · LAN :5180 or Tailscale HTTPS :8580"]
        TrayUI["Win32 System Tray Icon · ctypes shell32"]
        CLIUser["Typer CLI · Redroom.exe / python -m redroom"]
        Sisters["Sister Suite · Mother :5100 · Housekeeping :5178 · Greenroom :8420"]
    end

    subgraph HostProcess ["Redroom Daemon Process (pythonw.exe · Port :5180)"]
        Launcher["Native C# Launcher · Redroom.exe"]
        Starlette["Starlette ASGI + AuthMiddleware · web/server.py"]
        SSE["Multi-Track SSE Hub · /api/v1/events"]
        Orch["RedroomWebOrchestrator · web/orchestrator.py"]
        Sched["ScheduleManager + Load Guard · web/parity.py"]
        Watcher["MediaWatcher + RipDebounceHandler · core/watcher.py"]
        Pipe["MediaPipeline · core/pipeline.py"]
        Matcher["ProgressiveMatcher · core/matcher.py"]
        Bridge["AntigravityBridge · Tiers 1-4 + Folder Solver"]
        Sandbox4["ForensicSandboxSession · core/forensic_sandbox.py"]
        Integrity["IntegrityLedger + CRC32 Verifier · core/integrity.py"]
        LibIdx["LibraryMasterIndex · core/library_index.py"]
    end

    subgraph ExternalTools ["External Media, OCR, ASR & Metadata Toolchain"]
        MKVToolNix["MKVToolNix · mkvmerge / mkvextract / mkvinfo"]
        FFmpeg["FFmpeg + FFprobe · Remux / Audio Slice / Contact Sheets"]
        SubOCR["SubtitleEdit CLI + Chrome Lens CLI + Tesseract"]
        Whisper["faster-whisper Local ASR · CUDA / CPU float32"]
        TMDB["TMDB REST API v3 · TV / Movies / Episode Groups"]
        AGY["Google Antigravity SDK · localharness.exe / agy CLI"]
    end

    subgraph Storage ["Filesystem & State Persistence"]
        SourceDir["Source Rips · D:\Media\Rips + .staging\*\*.staged_meta.json"]
        ScratchDir["NVMe Scratch · F:\Scratch\Redroom + ai_forensic_sandbox_*"]
        AppData["Data & Cache · config.json · promoted_integrity.json · library_master_cache.json"]
        MediaLibs["Canonical Media Libraries · Movies & TV Shows ({edition-*})"]
    end

    Launcher --> Starlette
    DesktopApp <--> Starlette
    MobilePWA <--> Starlette
    CLIUser --> Launcher
    Sisters <--> Starlette
    TrayUI <--> Orch
    Starlette --> SSE
    Starlette <--> Orch
    Orch <--> Sched
    Orch <--> Watcher
    Orch <--> Pipe
    Orch <--> Integrity
    Orch <--> LibIdx
    Pipe <--> Matcher
    Pipe <--> Bridge
    Bridge <--> Sandbox4
    Pipe --> MKVToolNix
    Pipe --> FFmpeg
    Pipe --> SubOCR
    Pipe --> Whisper
    Matcher <--> TMDB
    Bridge <--> AGY
    Sandbox4 --> MKVToolNix
    Sandbox4 --> FFmpeg
    Pipe <--> SourceDir
    Pipe <--> ScratchDir
    Orch <--> AppData
    Integrity --> MediaLibs
    LibIdx <--> MediaLibs
```

---

## 2. Assembly / `.dll` & Hybrid Module Dependency Graph

Redroom combines two native `.NET 8` C# executables (`Redroom.Launcher` and `Redroom.Installer`) with the modular Python `redroom` package (`redroom.core`, `redroom.web`, `redroom.ui`). All domain logic lives in `redroom.core`; `redroom.web` and `redroom.ui` act as orchestration and transport layers over `RedroomConfig` and `MediaPipeline`.

```mermaid
flowchart TD
    subgraph DotNet ["Native .NET 8 Executables (win-x64)"]
        CsLauncher["launcher/Redroom.Launcher.csproj · Redroom.exe"]
        CsInstaller["installer/Redroom.Installer.csproj · Redroom-Setup-v*.exe"]
        CsWizard["installer/InstallerWizardForm.cs · Dark WinForms GUI"]
        CsInstaller --> CsWizard
    end

    subgraph PyUI ["Python Entrypoints & Transport (redroom.ui / redroom.web)"]
        PyMain["redroom/__main__.py"]
        PyCLI["redroom/ui/cli.py · Typer 11 Commands"]
        PyGUI["redroom/ui/gui.py · CustomTkinter Legacy/Test Surface"]
        WebDaemon["redroom/web/daemon.py · Lifecycle & Browser App Mode"]
        WebServer["redroom/web/server.py · Starlette 49 Routes"]
        WebOrch["redroom/web/orchestrator.py · Queue, SSE & Promotion"]
        WebAuth["redroom/web/auth.py · 6-Tier AuthMiddleware"]
        WebMedia["redroom/web/media.py · HTTP 206 Stream & WebVTT"]
        WebParity["redroom/web/parity.py · Notifications, Snapshots, Schedules, Doctor"]
        WebTray["redroom/web/tray.py · Win32 ctypes Tray"]
        WebTel["redroom/web/telemetry.py · Crash Handler & /api/v1/telemetry"]
        WebQR["redroom/web/qr.py · Pure-Python SVG QR"]
        WebIcons["redroom/web/icons.py · PNG/ICO Asset Generator"]
    end

    subgraph PyCore ["Python Domain Core (redroom.core)"]
        CoreCfg["redroom/core/config.py · RedroomConfig & Subprocess Watchdog"]
        CorePipe["redroom/core/pipeline.py · MediaPipeline & StagedItem"]
        CoreMatch["redroom/core/matcher.py · ProgressiveMatcher & ConfidenceBreakdown"]
        CoreProbe["redroom/core/prober.py · Prober (mkvmerge -J / ffprobe)"]
        CoreSubs["redroom/core/subtitles.py · SubtitleManager (8-Role Suite)"]
        CoreOCR["redroom/core/subtitle_ocr.py · Google Lens Retry & Tesseract Fallback"]
        CoreASR["redroom/core/asr.py · LocalASREngine (faster-whisper)"]
        CoreSplit["redroom/core/splitter.py · LosslessSplitter (mkvmerge --split)"]
        CoreTMDB["redroom/core/tmdb.py · TMDBClient + Disk Cache"]
        CoreBridge["redroom/core/antigravity_bridge.py · AntigravityBridge (Tiers 1-4)"]
        CoreSandbox["redroom/core/forensic_sandbox.py · ForensicSandboxSession"]
        CoreInteg["redroom/core/integrity.py · IntegrityLedger & Transactional Promote"]
        CoreLib["redroom/core/library_index.py · LibraryMasterIndex"]
        CoreWatch["redroom/core/watcher.py · MediaWatcher & RipDebounceHandler"]
        CoreLog["redroom/core/logger.py · RedroomLogger (10 MB x 5 Rotation)"]
        CoreShort["redroom/core/shortcuts.py · AppUserModelID & .lnk Helper"]
        CoreTerm["redroom/core/terminal.py · In-Place ANSI Status Line"]
    end

    CsLauncher --> PyCLI
    PyMain --> PyCLI
    PyCLI --> WebDaemon
    PyCLI --> CorePipe
    WebDaemon --> WebServer
    WebDaemon --> WebTray
    WebServer --> WebAuth
    WebServer --> WebOrch
    WebServer --> WebMedia
    WebServer --> WebTel
    WebServer --> WebQR
    WebServer --> WebIcons
    WebOrch --> WebParity
    WebOrch --> CorePipe
    WebOrch --> CoreWatch
    WebOrch --> CoreInteg
    WebOrch --> CoreLib
    WebOrch --> CoreBridge
    CorePipe --> CoreMatch
    CorePipe --> CoreProbe
    CorePipe --> CoreSubs
    CorePipe --> CoreASR
    CorePipe --> CoreSplit
    CorePipe --> CoreTMDB
    CorePipe --> CoreBridge
    CorePipe --> CoreLib
    CoreSubs --> CoreOCR
    CoreBridge --> CoreSandbox
    CorePipe --> CoreCfg
    CoreCfg --> CoreLog
```

---

## 3. End-to-End Data Flow Across Core Pipelines

### 3.1 Ingestion, Write-Stability Debounce & Staging (`scan_source` / `MediaWatcher`)
1. **Discovery & Standalone-First Ordering ([`pipeline.py#L192-L208`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/pipeline.py#L192-L208), [`pipeline.py#L421-L438`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/pipeline.py#L421-L438)):** `MediaPipeline.scan_source()` discovers all `.mkv` files under `source_dir` (excluding `.staging`), applies `_order_standalone_before_compilations()` so standalone episode rips (`0.4–2.8 GB`) are processed before multi-hour Play-All compilations (`>= 3.2 GB`), and registers covered episodes (`_get_covered_episodes()`).
2. **Real-Time Rip Debouncing ([`watcher.py#L140-L368`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/watcher.py#L140-L368)):** When `Auto Watcher` is enabled, `RipDebounceHandler` tracks incoming `.mkv` files in `self._candidates`. Every `1.0s`, `_debouncer_loop()` checks both Win32 exclusive write locks ([`Prober.is_file_locked()`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/prober.py#L73-L127)) and byte-size stability across `file_stability_seconds` (`default: 30s`). Once stable, the item badge immediately flips from `⏳ Stabilizing` to `⏳ Queued (Ready)` and enters `_ready_queue`.
3. **Working UID & Hardlink Staging ([`pipeline.py#L388-L395`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/pipeline.py#L388-L395), [`pipeline.py#L853-L864`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/pipeline.py#L853-L864)):** Each source file receives a deterministic 8-hex-char `work_uid` (`SHA-1(normcase(source_path))[:8]`) to prevent scratch collisions across discs with identical track names (`title_t00.mkv`). `safe_link_or_copy()` creates an instant zero-copy NTFS hardlink (`os.link`) inside `<source_dir>\.staging\<TargetFolder>\` and writes a PID-stamped `.in_progress.lock` sentinel ([`config.py#L404-L421`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/config.py#L404-L421)).

### 3.2 Probing, Multi-Signal Progressive Matching & 8-Role Subtitle Suite
1. **Container & Chapter Probing ([`prober.py#L147-L329`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/prober.py#L147-L329)):** `Prober.probe()` executes `mkvmerge -J` (with `ffprobe` chapter and duration fallback) to extract container duration, video/audio/subtitle track codecs, chapter timestamps, and disc/edition tags (`BR`, `DVD`, `UHD`, `WEB`).
2. **Fast-Path Name + Runtime Verification ([`matcher.py#L903-L1141`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/matcher.py#L903-L1141)):** When `deep_scan=False` and the filename carries an explicit episode code (`S01E02`) or clean movie title whose runtime matches TMDB within tolerance (`movie_runtime_tolerance_pct=15%`, `tv_runtime_tolerance_pct=20%`), `try_fast_match_episode()` / `try_fast_match_movie()` scores up to `0.95` prior to full dialogue correlation.
3. **Single-Pass Subtitle Suite Demux, Google Lens Circuit Breaker & Tesseract OCR ([`subtitles.py#L590-L668`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/subtitles.py#L590-L668), [`subtitles.py#L904-L1395`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/subtitles.py#L904-L1395), [`subtitle_ocr.py#L1-L266`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/subtitle_ocr.py#L1-L266)):**
   - `SubtitleManager.batch_demux_tracks()` extracts all selected subtitle streams in a single `mkvextract tracks` pass with live `Progress: NN%` parsing.
   - Bitmap tracks (`.sup` PGS / `.sub+.idx` VobSub) are unpacked via `[System.IO.File]::WriteAllText` BOM-free UTF-8 `manifest.json` (immune to `[` / `]` PowerShell wildcard globbing) into composite PNG sheets and OCR'd via `chrome-lens-cli.exe` with `ocr_lens_sheet_with_retry()`. Deterministic CLI crashes (missing binary, Python `Traceback`, `ModuleNotFoundError`, `ImportError`) or `>= 2` consecutive initial failed sheets (`0` successes) trip a 10-minute session circuit breaker (`is_lens_circuit_open()`) to abort doomed retry loops in `<3s` and hand off immediately to SubtitleEdit's Tesseract OCR (`_ocr_with_tesseract()`), while transient single-sheet failures use `isolated_sheet_tesseract_fallback()`.
   - Generates up to 8 canonical Plex sidecars: `Master.srt` (`en.sdh.srt`), `Regular.srt` (`en.srt` stripped of SDH brackets/music notes via `generate_regular_from_sdh()`), `Forced.srt`, `Translation.srt`, `JPN.srt`, `Commentary.srt`, `Extra.srt`, and `Auto.srt` (when local `faster-whisper` ASR fallback runs via [`LocalASREngine`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/asr.py#L45-L474)).
4. **Weighted Multi-Signal Scoring ([`matcher.py#L333-L824`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/matcher.py#L333-L824)):** `ProgressiveMatcher` combines Filename/Path tokens, Runtime proximity, Chapter structure, and RapidFuzz token-set dialogue correlation (including explicit spoken episode-title hits in the opening/closing dialogue windows and TMDB guest-star/character names) into a structured `ConfidenceBreakdown`.

### 3.3 4-Tier Antigravity AI Escalation & Isolated Tier 4 Forensic Sandbox
When an item's deterministic confidence score remains below `confidence_threshold` (`default: 0.90`, UI default preset `0.98`), [`AntigravityBridge.consult()`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/antigravity_bridge.py#L3293-L4274) escalates through a 4-tier ladder:
- **Tier 1 — Micro-Brief (`~400 tokens`, [`antigravity_bridge.py#L867-L923`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/antigravity_bridge.py#L867-L923)):** Sends opening/middle/closing dialogue snippets and top candidate summaries for fast JSON disambiguation.
- **Tier 2 — Deep Local + Live TMDB + DVD Order (`<= 24k tokens`, [`antigravity_bridge.py#L2557-L2933`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/antigravity_bridge.py#L2557-L2933)):** Attaches 9 read-only investigative tools (`inspect_subtitle_transcript`, `inspect_disc_directory_context`, `search_tmdb_catalog`, `fetch_tmdb_candidates`, `inspect_container_and_chapters`, `inspect_disc_folder_topology`, `fetch_tmdb_episode_groups`, `transcribe_audio_window`, `extract_video_frames_for_vision`).
- **Tier 3 — Unleashed Research & 5-Topology Solver (`<= 75k–120k tokens`):** Enables Google Web Search (`search_web`), URL reading (`read_url_content`), subagents, multimodal frame OCR (`agy.types.Image.from_file`), and structured 5-topology resolution (`single`, `multi_episode`, `split_segments`, `part_continuation`, `extra_featurette`).
- **Tier 4 — Uncapped Sandboxed Deep Forensics ([`forensic_sandbox.py#L589-L1878`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/forensic_sandbox.py#L589-L1878), [`antigravity_bridge.py#L563-L601`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/antigravity_bridge.py#L563-L601)):** Pre-initializes an isolated workspace (`<scratch_dir>\ai_forensic_sandbox_<scope>\` with `context/`, `work/`, `scripts/`, `out/`) before model launch. Exposes 20 tools total (adding `generate_visual_contact_sheet`, `inspect_makemkv_and_disc_forensics`, `ocr_embedded_subtitle_stream`, `sandbox_list_files`, `sandbox_read_file`, `sandbox_write_file`, `sandbox_edit_file`, `sandbox_delete_path`, `sandbox_inspect_image`, `sandbox_run_python_script`, and `run_registered_media_tool`) with zero token/call caps (`budget_config=None`) and `80,000`-token context compaction.

### 3.4 Lossless Compilation Splitting, Cross-File Stitching & Transactional Promotion
1. **Mid-File Splitting & Cross-File Stitching ([`splitter.py#L47-L505`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/splitter.py#L47-L505), [`orchestrator.py#L2230-L2734`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/orchestrator.py#L2230-L2734)):** `LosslessSplitter` splits multi-episode compilations via `mkvmerge --split parts:...` with size-scaled timeouts (`max(900, int(size_gb * 180))` seconds) and slices all companion `.srt` sidecars with timestamp rebasing (`SubtitleManager.slice_srt()`). Conversely, `stitch_split_episode_parts()` concatenates `pt1`/`pt2` disc tracks via `mkvmerge` `+` append mode and shifts part-2 `.srt` cues by part-1's exact millisecond duration.
2. **Transactional Promotion, `<Edition>` Subfolder Routing, `.hklock` Coexistence & CRC32 Integrity Verification ([`integrity.py#L350-L1025`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/integrity.py#L350-L1025), [`coexistence.py#L1-L365`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/coexistence.py#L1-L365), [`orchestrator.py#L3718-L3980`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/orchestrator.py#L3718-L3980)):**
   - Movies and TV Episodes stage and promote into dedicated `<Edition>` subfolders (`Movies\<Title> (<Year>)\<Edition>\` and `TV Shows\<Show> (<Year>)\Season XX\<Show> (<Year>) - SxxExx\<Edition>\`) so every edition (`BR`, `DVD`, `DVD Widescreen`, `UHD`) retains isolated unprefixed `Master.srt` / `Regular.srt` / `Commentary.srt` sidecars without cross-edition overwrite collisions. Bonus content routes into a single unified `Extras\` subfolder (`Movies\<Title> (<Year>)\Extras\` or `TV Shows\<Show> (<Year>)\Extras\`).
   - Before promoting into `Processed`, `LibraryMasterIndex.check_staged_item()` checks all configured `media_libraries` across both `<Edition>` subfolders and legacy flat layouts for existing masters. If a duplicate or cross-edition match exists, the item pauses at `Conflict: Exists in Library` so the operator can choose **Keep Both (`<Edition>` subfolder coexistence)**, **Replace Existing (purging old `.mkv` + `.mp4` transcode + stale `.srt`/`.mkv.hash` sidecars and pruning empty superseded `<Edition>` folders)**, or **Skip**.
   - During promotion, `transactional_promote_item()` checks `is_mkv_srt_injection_up_to_date()` (`core/subtitle_injector.py`, resolving `mkvmerge` via `_resolve_mkvmerge_bin(config)` across `config.mkvmerge_path`, `PATH`, and `C:\Program Files\MKVToolNix\mkvmerge.exe`) to skip redundant `mkvmerge` remuxing when `Redroom *` subtitle tracks are already current, fails closed under `subtitle_delivery_mode == "inject_only"` by preserving external `.srt` sidecars whenever MKV track injection did not succeed, validates the staged MKV via `verify_mkv_ebml_header()` (`validate_media_file_header`) so legitimate size divergence from injected subtitles never triggers raw-source overwrite (`repaired=False`, preserving zero-copy `os.link`), checks `has_active_foreign_hklock()`, acquires `.redroom_<pid>.hklock`, streams with `16 MiB` sequential buffers, writes `<File>.mkv.hash` CRC32 sidecars, and updates `IntegrityLedger` (backed by an in-memory `(st_mtime_ns, st_size)` cache on `promoted_integrity.json`, archived by `ParityServiceManager.create_backup_archive()`).

---

## 4. Complete File & Symbol Lookup Registry (`<= 400 LOC` Audit Status)

Per [Dev Bible Standard 08 §8](file:///D:/Projects/Personal/_DevBible/08_APPLICATION_ARCHETYPES_AND_LIFECYCLE.md) and [Standard 16 §3.5](file:///D:/Projects/Personal/_DevBible/16_PROJECT_DOSSIERS_AND_FEATURE_TRACKING.md), the table below inventories every source file in `D:\Projects\Personal\Redroom\Dev\` with its exact line count (`LOC`), primary symbols, and `<= 400 LOC` modular slice compliance status as of `v0.1.23`.

> [!NOTE]
> **Empirical `<= 400 LOC` Gate & Manifest Lockstep Status (`v0.1.23`):** All newly extracted and refactored modular slices (`tvdb_alignment.py`, `multipart.py`, `subtitle_injector.py`, `subtitle_ocr.py`, `coexistence.py`, `config_self_heal.py`, `library_scanner.py`, `library_index.py`, `library_catalog.py`, `shell-parity.css`, `shell-parity.js`, `library-parity.js`, `sw.js`) strictly comply with the `<= 400 LOC` ceiling (`20` production source files `<= 400 LOC`), while legacy monolithic orchestrator/UI modules remain tracked for progressive slice extraction. Both [`Dev/suite.manifest.json`](file:///D:/Projects/Personal/Redroom/Dev/suite.manifest.json) and [`Dev/mother.manifest.json`](file:///D:/Projects/Personal/Redroom/Dev/mother.manifest.json) are synchronized at `"schemaVersion": 2` and `"version": "0.1.23"`.

### 4.1 Native C# Launcher, Installer & Build Pipeline (`Dev\launcher\`, `Dev\installer\`, `Dev\scripts\`)

| File Path | LOC | `<= 400 LOC` Status | Primary Classes / Functions & Responsibilities |
| :--- | :---: | :---: | :--- |
| [`Dev/launcher/Redroom.Launcher.csproj`](file:///D:/Projects/Personal/Redroom/Dev/launcher/Redroom.Launcher.csproj#L1-L26) | 26 | PASS (`<= 400`) | `.NET 8` (`net8.0-windows`) WinExe project manifest for native root `Redroom.exe`. |
| [`Dev/launcher/Program.cs`](file:///D:/Projects/Personal/Redroom/Dev/launcher/Program.cs#L1-L308) | 308 | PASS (`<= 400`) | `Redroom.Launcher.Program`: `Main`, `ResolveAppDir`, `ResolvePythonExecutable`, `BuildCliArguments`, `TryAttachParentConsole`. |
| [`Dev/installer/Redroom.Installer.csproj`](file:///D:/Projects/Personal/Redroom/Dev/installer/Redroom.Installer.csproj#L1-L70) | 70 | PASS (`<= 400`) | `.NET 8` (`net8.0-windows`) single-file self-contained WinForms installer project (`DebugType=none`, deterministic `PathMap`, conditional `Foundation.*.dll.gz` resource staging). |
| [`Dev/installer/Program.cs`](file:///D:/Projects/Personal/Redroom/Dev/installer/Program.cs#L1-L2254) | 2,254 | **OVER (`2,254 LOC`)** | `Redroom.Installer.Program`: `ResolveEmbeddedFoundationAssembly` (`GZipStream`), `Main`, `RunInstall`, `RunUninstall`, `VerifyEmbeddedPayload`, `StopRunningRedroomProcesses` (`fullInstallRoot` `testMode` guard), `CreatePreUpgradeBackup`, `ValidateContainment`. |
| [`Dev/installer/InstallerWizardForm.cs`](file:///D:/Projects/Personal/Redroom/Dev/installer/InstallerWizardForm.cs#L1-L558) | 558 | **OVER (`558 LOC`)** | `InstallerWizardForm`: Darkroom Navy & Crimson single-surface WinForms setup wizard (`FRESH INSTALL`, `EXISTING INSTALL`, `REPAIR INSTALL`, `UNINSTALL MODE`, collapsible live log drawer). |
| [`Dev/scripts/build_installer.ps1`](file:///D:/Projects/Personal/Redroom/Dev/scripts/build_installer.ps1#L1-L452) | 452 | **OVER (`452 LOC`)** | Stages `Builds\v<Version>\` (with sanitized `AGENTS.md` and `%TEMP%` `Foundation.*.dll.gz`), compiles & Authenticode-signs `Redroom.exe` and `Redroom-Setup-v<Version>-win-x64.exe`, runs `audit_installer.ps1`, mirrors to `D:\Projects\Installers\`, and packages 6-file `Releases\` bundles. |
| [`Dev/scripts/start-daemon.bat`](file:///D:/Projects/Personal/Redroom/Dev/scripts/start-daemon.bat) | 18 | PASS (`<= 400`) | Non-pausing daemon starter script (`Redroom.exe serve --daemon`). |
| [`Dev/scripts/stop-daemon.bat`](file:///D:/Projects/Personal/Redroom/Dev/scripts/stop-daemon.bat) | 18 | PASS (`<= 400`) | Non-pausing daemon stop script (`Redroom.exe stop`). |
| [`Dev/scripts/status-check.bat`](file:///D:/Projects/Personal/Redroom/Dev/scripts/status-check.bat) | 18 | PASS (`<= 400`) | Non-pausing JSON status check wrapper (`Redroom.exe status --json`). |
| [`Dev/scripts/sync-subtitles.bat`](file:///D:/Projects/Personal/Redroom/Dev/scripts/sync-subtitles.bat) | 18 | PASS (`<= 400`) | Headless subtitle sync script. |
| [`Dev/scripts/interactive/manage-server.bat`](file:///D:/Projects/Personal/Redroom/Dev/scripts/interactive/manage-server.bat) | 46 | PASS (`<= 400`) | Interactive terminal menu for starting, stopping, and inspecting the Redroom daemon. |
| [`Dev/scripts/interactive/inspect-status.bat`](file:///D:/Projects/Personal/Redroom/Dev/scripts/interactive/inspect-status.bat) | 23 | PASS (`<= 400`) | Interactive status & health viewer script. |

### 4.2 Python Domain Core (`Dev\redroom\core\`)

| File Path | LOC | `<= 400 LOC` Status | Primary Classes / Functions & Responsibilities |
| :--- | :---: | :---: | :--- |
| [`Dev/redroom/__init__.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/__init__.py#L1-L8) | 8 | PASS (`<= 400`) | Defines `__version__ = "0.1.23"`. |
| [`Dev/redroom/core/tvdb_alignment.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/tvdb_alignment.py#L1-L343) | 343 | PASS (`<= 400`) | `expand_multi_story_episodes`, `align_candidates_to_tvdb_aired`, `resolve_tvdb_aired_override`, two-pass `bind_ai_story_candidate`, `infer_multi_episode_end_num`, `hydrate_episode_match_result`. |
| [`Dev/redroom/core/multipart.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/multipart.py#L1-L329) | 329 | PASS (`<= 400`) | `MultipartFileInfo` (`to_dict()`), `detect_and_normalize_plex_part_filename`, `consolidated_media_path_for_part`, `group_multipart_media_files`, `merge_multipart_media_group`, `normalize_multipart_directory`. |
| [`Dev/redroom/core/subtitle_injector.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/subtitle_injector.py#L1-L323) | 323 | PASS (`<= 400`) | `_resolve_mkvmerge_bin` (`mkvmerge_path` / `mkvmerge_bin` / `MKVToolNix`), `is_mkv_srt_injection_up_to_date`, `inject_role_srts_into_mkv` (`CREATE_NO_WINDOW`), `resolve_tier_resolution_tags`, `build_keep_ptx_rung_sidecar_targets`. |
| [`Dev/redroom/foundation_core/__init__.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/foundation_core/__init__.py#L1-L47) | 47 | PASS (`<= 400`) | Vendored `Foundation` Python SDK (`v0.2.0` / `v0.1.0`): `cli`, `crash_dumper`, `db`, `locks`, `logging`, `settings`, `hashing`. |
| [`Dev/redroom/core/coexistence.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/coexistence.py#L1-L369) | 369 | PASS (`<= 400`) | `acquire_directory_hklock`, `has_active_foreign_hklock` (backed by `foundation_core.locks.PidSentinelLock`), `is_sister_temp_or_meta_file`, `try_read_mkv_hash_sidecar`, `write_mkv_hash_sidecar`. |
| [`Dev/redroom/core/config_self_heal.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/config_self_heal.py#L1-L236) | 236 | PASS (`<= 400`) | `is_ephemeral_temp_path`, `is_unittest_or_pytest_active`, `heal_ephemeral_config_dirs`, `resolve_safe_save_path`, `apply_config_dict`, `build_config_dict`, `save_config_via_foundation`, `load_config_via_foundation`. |
| [`Dev/redroom/core/library_scanner.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/library_scanner.py#L1-L399) | 399 | PASS (`<= 400`) | `ExistingMasterEntry` (`part_num`), `_normalize_rung_base_stem`, `25,000`-capped stat caches, `iter_media_leaf_folders_fast` (`os.scandir()`), `scan_single_media_folder_fast`, `parse_mkv_master`. |
| [`Dev/redroom/core/library_index.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/library_index.py#L1-L388) | 388 | PASS (`<= 400`) | `LibraryMasterIndex`: cross-slot episode-title/source/CRC32 orphan detection (`_tv_by_ep_title`, `_by_source_or_crc`), sibling `pt1..ptN` collision exemption, `check_staged_item`, `purge_existing_master`. |
| [`Dev/redroom/__main__.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/__main__.py#L1-L6) | 6 | PASS (`<= 400`) | Package entrypoint invoking `redroom.ui.cli:app`. |
| [`Dev/redroom/core/types.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/types.py#L1-L16) | 16 | PASS (`<= 400`) | Shared enumerations and type aliases. |
| [`Dev/redroom/core/terminal.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/terminal.py#L1-L71) | 71 | PASS (`<= 400`) | `TerminalStatus` (`L6-L71`): TTY-aware `\r\x1b[K` in-place status line refresher. |
| [`Dev/redroom/core/shortcuts.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/shortcuts.py#L1-L159) | 159 | PASS (`<= 400`) | `apply_app_user_model_id` (`L43-L52`), `set_console_window_visibility` (`L55-L69`), `ensure_windows_shortcuts` (`L84-L159`). |
| [`Dev/redroom/core/subtitle_ocr.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/subtitle_ocr.py#L1-L293) | 293 | PASS (`<= 400`) | `is_deterministic_lens_cli_crash`, `is_lens_circuit_open`, `trip_lens_circuit_breaker`, `reset_lens_circuit_breaker`, `ocr_lens_sheet_with_retry`, `isolated_sheet_tesseract_fallback`, `process_google_lens_sheet_batch`. |
| [`Dev/redroom/core/logger.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/logger.py#L1-L265) | 265 | PASS (`<= 400`) | `RedroomLogger` (`L19-L250`): Dual-file rotating logger (`redroom.log` `10 MB x 5` + daily `redroom_YYYY-MM-DD.log` with 30-day retention). |
| [`Dev/redroom/core/tmdb.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/tmdb.py#L1-L303) | 303 | PASS (`<= 400`) | `generate_query_variants` (`L14-L48`), `TMDBClient` (`L51-L303`): Resilient TV/Movie search, Season 0 Specials, DVD Episode Groups, and atomic JSON disk caching (`tmdb_cache.json`). |
| [`Dev/redroom/core/prober.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/prober.py#L1-L329) | 329 | PASS (`<= 400`) | `TrackInfo` (`L23-L35`), `ChapterInfo` (`L39-L43`), `MediaProbeResult` (`L47-L66`), `Prober` (`L69-L329`): Win32 exclusive lock detection (`is_file_locked`), `mkvmerge -J` probing, and `ffprobe` fallbacks. |
| [`Dev/redroom/core/asr.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/asr.py#L1-L474) | 474 | **OVER (`474 LOC`)** | `LocalASREngine` (`L45-L474`): `faster-whisper` GPU (`float16`) to CPU (`int8`) automatic fallback, `transcribe_wav_window`, `transcribe_rip_to_srt`, `extract_multi_window_asr`. |
| [`Dev/redroom/core/watcher.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/watcher.py#L1-L497) | 497 | **OVER (`497 LOC`)** | `RipDebounceHandler` (`L23-L368`), `MediaWatcher` (`L371-L497`): Watchdog observer, 1s stability/lock debounce, 120s log-spam throttler, and decoupled `_ready_worker_loop`. |
| [`Dev/redroom/core/splitter.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/splitter.py#L1-L505) | 505 | **OVER (`505 LOC`)** | `LosslessSplitter` (`L47-L505`): `split_by_chapters`, `split_by_timestamps`, `split_compilation`, `merge_srt_parts`, `merge_mkv_parts`. |
| [`Dev/redroom/core/integrity.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/integrity.py#L1-L1159) | 1,159 | **OVER (`1,159 LOC`)** | `IntegrityLedger` (`(st_mtime_ns, st_size)` `_mem_cache`), `verify_mkv_ebml_header` (`validate_media_file_header`), `transactional_promote_item` (injected subtitle preservation & fail-closed `"inject_only"` sidecar fallback). |
| [`Dev/redroom/core/matcher.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/matcher.py#L1-L1141) | 1,141 | **OVER (`1,141 LOC`)** | `ConfidenceFactor` (`L54-L72`), `ConfidenceBreakdown` (`L76-L190`), `MatchResult` (`L194-L297`), `ProgressiveMatcher` (`L300-L1141`). |
| [`Dev/redroom/core/subtitles.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/subtitles.py#L1-L1538) | 1,538 | **OVER (`1,538 LOC`)** | `SubtitleManager` (`L50-L1538`): `classify_subtitle_tracks`, `verify_sdh_compliance`, `generate_regular_from_sdh`, `batch_demux_tracks`, `_ocr_with_google_lens` (literal-safe `WriteAllText` + breaker guard), `_ocr_with_tesseract`, `extract_full_suite`, `slice_srt`. |
| [`Dev/redroom/core/forensic_sandbox.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/forensic_sandbox.py#L1-L1878) | 1,878 | **OVER (`1,878 LOC`)** | `ForensicLoopbackBridge` (`L323-L586`), `ForensicSandboxSession` (`L589-L1878`): Pre-initialized Tier 4 sandbox (`ai_forensic_sandbox_*`), CPython `sys.addaudithook` write guard, and allowlisted pathed media binary runner. |
| [`Dev/redroom/core/config.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/config.py#L1-L2205) | 2,205 | **OVER (`2,205 LOC`)** | `RedroomConfig` (`L583-L2101`), `clean_scratch_and_orphans` (`L457-L579`), `configure_runtime_environment` (`L2107-L2205`), Win32 Job Object & I/O counter liveness watchdog (`run_cmd`, `L1704-L2101`). |
| [`Dev/redroom/core/pipeline.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/pipeline.py#L1-L2671) | 2,671 | **OVER (`2,671 LOC`)** | `StagedItem` (`L213-L341`), `MediaPipeline` (`L344-L2671`): `scan_source`, `load_staged_items`, `restage_item`, `process_file`, `promote_staged_item`. |
| [`Dev/redroom/core/antigravity_bridge.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/antigravity_bridge.py#L1-L5348) | 5,348 | **OVER (`5,348 LOC`)** | `AntigravityBridge` (`L256-L5348`): `_slice_vobsub_idx_to_window` (`L179-L210`), `_build_investigative_tools` (`L1251-L2516`, 20 tools), `_build_disambig_schema` (`L2519-L2555`), `consult` (`L3293-L4274`), `solve_folder` (`L4494-L5140`). |

### 4.3 Python Web Suite, Tray, Telemetry & CLI (`Dev\redroom\web\`, `Dev\redroom\ui\`)

| File Path | LOC | `<= 400 LOC` Status | Primary Classes / Functions & Responsibilities |
| :--- | :---: | :---: | :--- |
| [`Dev/redroom/web/__init__.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/__init__.py#L1-L5) | 5 | PASS (`<= 400`) | Exports `create_web_app` and `RedroomWebOrchestrator`. |
| [`Dev/redroom/web/icons.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/icons.py#L1-L111) | 111 | PASS (`<= 400`) | `ensure_pwa_icons` (`L49-L111`): Ensures `logo-96.png`, `icon-192.png`, `icon-512.png`, `apple-touch-icon.png`, and `favicon.ico` exist on startup. |
| [`Dev/redroom/ui/gui.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/ui/gui.py#L1-L201) | 201 | PASS (`<= 400`) | `RedroomApp` (`L82-L187`), `launch_gui` (`L190-L197`): Headless-compatible UI harness and redirect wrapper to the Web Dashboard. |
| [`Dev/redroom/web/qr.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/qr.py#L1-L261) | 261 | PASS (`<= 400`) | `encode_qr_matrix` (`L77-L238`), `generate_qr_svg` (`L241-L261`): Zero-dependency ISO/IEC 18004 QR code SVG generator for mobile pairing. |
| [`Dev/redroom/web/library_catalog.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/library_catalog.py#L1-L287) | 287 | PASS (`<= 400`) | `build_unified_library_response` (lexical `_norm_root_prefix` path matching, single-pass `proc_root_indexed` ledger delta merge, drive root filter, and `configured_roots` inventory). |
| [`Dev/redroom/web/telemetry.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/telemetry.py#L1-L345) | 345 | PASS (`<= 400`) | `install_crash_handlers`, `write_crash_report`, `ProcessTreeSuspendController`, `get_drive_strip` (includes `media_libraries`), `build_sister_telemetry_payload`. |
| [`Dev/redroom/web/static/shell-parity.css`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/static/shell-parity.css#L1-L369) | 369 | PASS (`<= 400`) | Locked `100dvh` flex shell, docked bottom terminal, mobile bottom nav (`.rr-bottom-nav`), `StyledTooltip`, and `@container (width < 600px)` card table styles. |
| [`Dev/redroom/web/static/shell-parity.js`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/static/shell-parity.js#L1-L343) | 343 | PASS (`<= 400`) | `detectPresentationMode`, `applyDrawerPreset` (`S/M/L`), `ResizeObserver` terminal latch, `DrivesTableModal`, `Ctrl+B` sidebar toggle, and 2-line `StyledTooltip`. |
| [`Dev/redroom/web/static/library-parity.js`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/static/library-parity.js#L1-L389) | 389 | PASS (`<= 400`) | `#lib-filter-root`, `Flat` vs `Grouped` library view, `.match()` `ptX` grouping, Transcode Rung & Subtitle Sidecar pills, and live Sister-App Coexistence peer pills. |
| [`Dev/redroom/web/auth.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/auth.py#L1-L483) | 483 | **OVER (`483 LOC`)** | `AuthManager` (`L129-L438`), `AuthMiddleware` (`L441-L483`), `discover_network_endpoints` (`L44-L82`), `get_tailscale_serve_status` (`L85-L126`). |
| [`Dev/redroom/web/parity.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/parity.py#L1-L606) | 606 | **OVER (`606 LOC`)** | `NotificationManager`, `ConfigSnapshotManager`, `ScheduleManager`, `ParityServiceManager`: `run_system_doctor`, `create_backup_archive` (`CREATE_NO_WINDOW`, archives `promoted_integrity.json` + `config.json` + caches), `export_diagnostic_bundle`. |
| [`Dev/redroom/web/daemon.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/daemon.py#L1-L598) | 598 | **OVER (`598 LOC`)** | `probe_health`, `get_daemon_status`, `start_daemon`, `stop_daemon`, `open_desktop_window`, `run_foreground_server`, `set_windows_autostart`. |
| [`Dev/redroom/web/tray.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/tray.py#L1-L623) | 623 | **OVER (`623 LOC`)** | `RedroomSystemTray` (`L261-L623`): Pure Win32 `ctypes` notification area icon, context menu, and balloon toast dispatcher. |
| [`Dev/redroom/web/media.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/media.py#L1-L826) | 826 | **OVER (`826 LOC`)** | `MediaPreviewManager` (`L141-L826`): Allowed-path verification, HTTP 206 Byte-Range streaming, on-the-fly FFmpeg browser-compatible audio remuxing, SRT-to-WebVTT conversion, M3U playlist generation, and local VLC launching. |
| [`Dev/redroom/ui/cli.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/ui/cli.py#L1-L853) | 853 | **OVER (`853 LOC`)** | Typer CLI (`open`, `gui`, `serve`, `stop`, `status`, `scan`, `watch`, `promote`, `list-staged`, `clean`, `backup`). |
| [`Dev/redroom/web/server.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/server.py#L1-L892) | 892 | **OVER (`892 LOC`)** | `create_web_app` (`L229-L892`): Starlette ASGI route table (`49` routes), static asset cache headers, and SSE event generator. |
| [`Dev/redroom/web/orchestrator.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/orchestrator.py#L1-L4617) | 4,617 | **OVER (`4,617 LOC`)** | `SSEHub`, `RedroomWebOrchestrator`: Central state coordinator for queue, multi-track progress, AI consults, folder solving, promotions, `clean_scratch()`, and `audit_library_integrity()`. |
| [`Dev/redroom/web/static/sw.js`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/static/sw.js#L1-L53) | 53 | PASS (`<= 400`) | Progressive Web App Service Worker (`redroom-shell-v0.1.23`, guarded `.catch()` lifecycle). |
| [`Dev/redroom/web/static/index.html`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/static/index.html#L1-L1289) | 1,289 | **OVER (`1,289 LOC`)** | 7-tab semantic HTML5 workspace + 7 native `<dialog>` modals + inline & global terminal drawers (`v0.1.23`). |
| [`Dev/redroom/web/static/styles.css`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/static/styles.css#L1-L2035) | 2,035 | **OVER (`2,035 LOC`)** | Darkroom Navy & Crimson OKLCH token system, `compact`/`comfortable`/`touch` density presets, and responsive layout rules. |
| [`Dev/redroom/web/static/app.js`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/static/app.js#L1-L4909) | 4,909 | **OVER (`4,909 LOC`)** | Vanilla ES2022 SPA controller (`v0.1.23`): SSE client, multi-track progress bars, queue/library table virtualized rendering, Match Inspector, and HTML5 Media Viewer. |

---

## 5. SQLite Tables, Granular Settings & Structured Text Databases Ownership

Unlike sister apps that rely on SQLite for primary catalog state, **Redroom's active runtime persistence is 100% atomic JSON and filesystem-manifest backed** (writing to `<file>.tmp.<pid>.<tid>` and committing via `os.replace()`). While [`RedroomConfig.jobs_db_path`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/config.py#L594) reserves `<data_dir>\jobs.db` for future SQLite job history, `v0.1.23` persists all operational state across the structured JSON stores below:

| State File / Artifact | Canonical Path | Owner Class / Module | Concurrency & Atomic Write Mechanism | Purpose & Schema Summary |
| :--- | :--- | :--- | :--- | :--- |
| **`config.json`** | `<data_dir>\config.json` (or `%USERPROFILE%\.mkv-episode-matcher\config.json`) | [`RedroomConfig`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/config.py#L1336-L1681) | `threading.Lock` + temp file `os.replace()` + automatic 20-snapshot history | Stores all directory paths (`source_dir`, `processed_dir`, `scratch_dir`, `media_libraries`), tool paths, `forensic_tool_paths`, AI/TMDB keys, tolerances, and web auth settings. |
| **`.staged_meta.json`** | `<source_dir>\.staging\<Folder>\.staged_meta.json` | [`StagedItem`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/pipeline.py#L213-L341) / [`MediaPipeline`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/pipeline.py#L866-L932) | Per-folder `.in_progress.lock` sentinel + UTF-8 JSON write | Per-item staging manifest containing `source_path`, `staged_mkv`, `match_result`, `confidence_breakdown`, `dialogue_samples`, `candidates`, and `library_conflict`. |
| **`.in_progress.lock`** | `<staging_or_scratch_dir>\.in_progress.lock` | [`config.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/config.py#L404-L421) | JSON lock `{"pid": <int>, "timestamp": <float>}` verified via Win32 `OpenProcess` (`is_pid_alive`) | Protects active `.staging` and `scratch_dir` subfolders from orphan cleanup while a live process owns them; automatically reclaimed if PID is dead. |
| **`promoted_integrity.json`** | `<cache_dir>\promoted_integrity.json` | [`IntegrityLedger`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/integrity.py#L159-L250) | `self._lock` + `.promoted_integrity_<pid>_<tid>.tmp` `os.replace()` | Immutable ledger of every promoted `.mkv` and `.srt` sidecar (`primary_crc32`, `size_bytes`, `ebml_valid`, `sidecars`, `promoted_at`). |
| **`library_master_cache.json`** | `<cache_dir>\library_master_cache.json` | [`LibraryMasterIndex`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/library_index.py#L166-L340) | `self._lock` + `.library_master_cache_<pid>_<tid>.tmp` `os.replace()` | Multi-drive index of all Movie and TV `.mkv` masters across `processed_dir` and `media_libraries`, keyed by leaf directory `mtime_ns` for `<1s` incremental refresh. |
| **`tmdb_cache.json`** | `<cache_dir>\tmdb_cache.json` | [`TMDBClient`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/tmdb.py#L51-L103) | `threading.Lock` + atomic JSON flush | Persistent HTTP response cache for TMDB TV searches, season episode lists, movie details, and DVD Episode Groups. |
| **`schedules.json`** | `<cache_dir>\schedules.json` | [`ScheduleManager`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/parity.py#L147-L320) | `self._lock` + atomic JSON write | Stores `auto_defer_enabled`, `cpu_defer_threshold_pct` (`65.0`), `defer_on_fullscreen` (`True`), and scheduled job definitions (`nightly_scan`, `weekly_scratch_clean`, `daily_integrity_audit`). |
| **`notifications.json`** | `<cache_dir>\notifications.json` | [`NotificationManager`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/parity.py#L30-L92) | `self._lock` + atomic JSON write | Stores Windows tray balloon toast preferences and optional Discord Webhook URL (`discord_webhook_url`, `machine_name`). |
| **`config_snapshots.json`** | `<cache_dir>\config_snapshots.json` | [`ConfigSnapshotManager`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/parity.py#L95-L144) | `self._lock` + atomic JSON write | Rolling ring buffer of the 20 most recent `RedroomConfig` snapshots for 1-click rollback. |
| **`web_session_secret.key`** | `<cache_dir>\web_session_secret.key` | [`AuthManager`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/auth.py#L145-L157) | 32-byte CSPRNG hex secret generated on first run | Signs 30-day `rr_session` HMAC-SHA256 cookies and 6-hour `?st=` media stream tokens. |
| **`redroom_web.pid`** | `<cache_dir>\redroom_web.pid` | [`daemon.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/daemon.py#L56-L102) | JSON `{"pid": <int>, "host": <str>, "port": <int>, "started_at": <float>, "version": <str>}` | Tracks the active background daemon PID and port for `status`, `stop`, and installer upgrade handoffs. |

---

## 6. Failure Modes, Concurrency & Resilience Engineering

| Failure Scenario | Detection Mechanism | Automatic Mitigation & Recovery Path | Source Reference |
| :--- | :--- | :--- | :--- |
| **Hung Child Media Subprocess (`ffmpeg`, `mkvextract`, `SubtitleEdit`)** | `RedroomConfig.run_cmd()` polls child process tree I/O counters (`GetProcessIoCounters`) and CPU time every `0.25s` against `stall_timeout_seconds` (`120s`). | Kills the entire child process tree via Win32 Job Object (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) and raises ` subprocess.TimeoutExpired` with `[Subprocess Stall Watchdog]` diagnostic context. | [`config.py#L1704-L2101`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/config.py#L1704-L2101) |
| **Google Lens CLI Crash on Multi-Sheet Subtitle Batch** | `ocr_lens_sheet_with_retry()` distinguishes deterministic CLI crashes (`Traceback`, `ModuleNotFoundError`, missing binary) from transient sheet timeouts. | Deterministic crashes or `>= 2` consecutive initial sheet failures (`0` successes) trip a 10m circuit breaker (`is_lens_circuit_open()`) for `<3s` SubtitleEdit Tesseract fallback; transient single-sheet failures retry up to `2` times then run `isolated_sheet_tesseract_fallback()`. | [`subtitle_ocr.py#L1-L293`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/subtitle_ocr.py#L1-L293) |
| **CUDA / cuDNN Missing or OOM During `faster-whisper` ASR** | `LocalASREngine._is_cuda_runtime_error()` intercepts `cublas64_12.dll` / `cudnn` / `CUDA out of memory` exceptions during model init or transcription. | `_fallback_to_cpu()` seamlessly re-initializes `WhisperModel("base", device="cpu", compute_type="int8")` and retries the audio window without failing the item. | [`asr.py#L55-L143`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/asr.py#L55-L143) |
| **Multi-GB Compilation Split Exceeding Static Timeout** | `LosslessSplitter.compute_split_timeout()` inspects source `.mkv` byte size before invoking `mkvmerge --split`. | Scales timeout dynamically (`max(900, int(size_gb * 180))` seconds, minimum 15 minutes for `>=1 GB` files) and streams `Progress: NN%` stdout lines to keep the liveness watchdog active. | [`splitter.py#L36-L103`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/splitter.py#L36-L103) |
| **Dropped NAS Connection or Corrupted Promotion Transfer** | `promote_staged_directory_verified()` verifies EBML header (`1A 45 DF A3`), byte length, and full-file CRC32 on the destination `.redroom-part` file before atomic `os.replace()`. | Automatically retries the transfer up to `2` times and attempts a clean `ffmpeg -c copy` container re-remux from the intact staged source before rolling back any partial files. | [`integrity.py#L510-L864`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/integrity.py#L510-L864) |
| **MakeMKV Still Writing to Disc Rip During Scan or AI Consult** | `Prober.is_file_locked()` opens the `.mkv` with Win32 `_O_RDWR` / exclusive sharing check and compares file size deltas. | `MediaWatcher` holds the file in debounce (`⏳ Stabilizing`), and `AntigravityBridge` tools mark the sibling `{"writing_in_progress": True}` instead of failing `mkvmerge -J` with exit code 2. | [`prober.py#L73-L127`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/prober.py#L73-L127), [`antigravity_bridge.py#L1620-L1625`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/antigravity_bridge.py#L1620-L1625) |
| **Headless CLI Invoked with Detached / Invalid `stdout` on Windows** | `_cli_echo()` and `_version_callback()` wrap `typer.echo()` in `try ... except (OSError, ValueError):`. | Prevents `OSError: [Errno 22] Invalid argument` crashes when `Redroom.exe` or the installer invokes CLI commands headlessly without an attached console. | [`cli.py#L30-L55`](file:///D:/Projects/Personal/Redroom/Dev/redroom/ui/cli.py#L30-L55) |
| **Installer Upgrade Failure Mid-Extraction** | `RunInstall()` creates a full pre-upgrade snapshot (`backups\pre-upgrade-v<prev>-<timestamp>.zip`) before extracting `payload.zip`. | Any extraction or verification exception triggers `RestoreBackupArchive()` to roll back `app\` and `Redroom.exe` while preserving `data\` and `logs\`. | [`Program.cs#L197-L280`](file:///D:/Projects/Personal/Redroom/Dev/installer/Program.cs#L197-L280) |

---

## 7. Security & Privacy Model

1. **6-Tier Remote Authentication (`AuthMiddleware`, [`web/auth.py#L298-L483`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/auth.py#L298-L483)):**
   - **Tier 1 (Localhost Auto-Trust):** Requests originating from `127.0.0.1` or `::1` without forwarded proxy headers auto-authenticate when `trust_localhost=True`.
   - **Tier 2 (Tailscale Serve Identity Headers):** Requests from `127.0.0.1` carrying `Tailscale-User-Login` or `X-Tailscale-User` headers from `tailscale serve` auto-authenticate on the user's private tailnet.
   - **Tier 3 (Direct Tailscale CGNAT Peer IP):** Peers in `100.64.0.0/10` or `fd7a:115c:a1e0::/48` authenticate directly when no Admin PIN is set.
   - **Tier 4 (API Token):** Header `X-Redroom-Token: <token>` or `Authorization: Bearer <token>` verified via constant-time `hmac.compare_digest`.
   - **Tier 5 (30-Day Signed Session Cookie):** `rr_session` cookie (`HttpOnly; SameSite=Lax`, HMAC-SHA256 signed with `web_session_secret.key`) issued after verifying the PBKDF2-HMAC-SHA256 Admin PIN (`200,000` iterations).
   - **Tier 6 (Scoped 6-Hour Media Stream Token):** Short-lived `?st=<expires>.<sig>` query tokens (`verify_stream_token`) restricted strictly to `/api/v1/media/stream`, `/api/v1/media/subtitles/*`, and `/api/v1/media/playlist.m3u` so external players (VLC on iOS/Android/Desktop) can stream without exposing API keys.
2. **Dual-Layer Tier 4 AI Forensic Sandbox Containment ([`core/forensic_sandbox.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/forensic_sandbox.py#L45-L1878)):**
   - **Layer 1 (SDK Pre-Tool Hook & Path Resolver):** `build_sdk_pre_tool_hook()` hard-blocks `run_command` and restricts SDK built-in file tools (`create_file`, `edit_file`, `view_file`) to `<scratch_dir>\ai_forensic_sandbox_<scope>\`, rejecting symlinks and Win32 NTFS reparse points (`FILE_ATTRIBUTE_REPARSE_POINT`).
   - **Layer 2 (CPython Audit-Hook Runner & Allowlisted Binaries):** Custom Python scripts run in a child interpreter pre-loaded with `_PYTHON_SANDBOX_BOOTSTRAP_CODE` (`sys.addaudithook`) that blocks `os.system`/`subprocess.Popen` and raises `PermissionError` on any file write outside `sandbox_root`. External media tools (`run_registered_media_tool`) execute with `shell=False` from `RedroomConfig`'s allowlisted registry, blocking OS shells (`cmd`, `powershell`, `bash`) and in-place mutators (`mkvpropedit`).
3. **Zero-PII Build & Diagnostic Bundle Sanitization ([`scripts/build_installer.ps1#L162-L179`](file:///D:/Projects/Personal/Redroom/Dev/scripts/build_installer.ps1#L162-L179), [`web/parity.py#L513-L589`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/parity.py#L513-L589)):**
   - `build_installer.ps1` compiles both `Redroom.exe` and `Redroom-Setup-v*.exe` inside ephemeral `%TEMP%` directories with `<PathMap>` and `DebugType=none`, and scans all staged files against regex gates blocking `C:\Users\<name>`, `D:\Projects\`, `D:\Programs\`, `AIza*`, and `sk-*`.
   - `create_diagnostic_bundle_zip()` redacts `tmdb_api_key`, `gemini_api_key`, `open_subtitles_api_key`, `api_token`, `admin_pin_hash`, and `discord_webhook_url` before exporting support bundles.

---

## 8. Testing Strategy Map

Redroom's automated test suite in `D:\Projects\Personal\Redroom\Dev\tests\` comprises **`44` test modules (`270` passing unit & integration tests)**:

| Test Category | Representative Test Files | Coverage Scope & Verification Guarantees |
| :--- | :--- | :--- |
| **Core Probing, Matching, TheTVDB Alignment & Multi-Part** | [`test_prober.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_prober.py), [`test_matcher.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_matcher.py), [`test_v0122_tvdb_alignment_multipart_and_foundation.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_v0122_tvdb_alignment_multipart_and_foundation.py), [`test_v0123_audit_fixes_and_optimizations.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_v0123_audit_fixes_and_optimizations.py) | `mkvmerge -J` parsing, TheTVDB (Aired) episode alignment, two-pass `bind_ai_story_candidate()`, 4-digit Year-Seasons (`S1978E02`), terminal `* - * ptX.ext` normalization, deduplicated `.srt` track injection (`is_mkv_srt_injection_up_to_date`), fail-closed `"inject_only"` fallback, and `.staged_meta.json` persistence. |
| **Subtitle Suite, Google Lens OCR & Whisper ASR** | [`test_subtitles.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_subtitles.py), [`test_rc11_cli_tools_and_splits.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_rc11_cli_tools_and_splits.py), [`test_rc19_hf3_prod_log_fixes.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_rc19_hf3_prod_log_fixes.py), [`test_v0123_audit_fixes_and_optimizations.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_v0123_audit_fixes_and_optimizations.py) | 8-role subtitle classification, `[System.IO.File]::WriteAllText` bracket-safe OCR manifests, 10m Google Lens CLI circuit breaker (`is_lens_circuit_open`), VobSub `.idx` window slicing (`_slice_vobsub_idx_to_window`), per-sheet OCR retry, and CUDA-to-CPU ASR fallback. |
| **Antigravity AI Bridge (Tiers 1–4) & Forensic Sandbox** | [`test_antigravity_bridge.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_antigravity_bridge.py), [`test_unleashed_ai_v100_rc6.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_unleashed_ai_v100_rc6.py), [`test_tier4_uncapped_v100_rc7.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_tier4_uncapped_v100_rc7.py), [`test_tier4_sandbox_and_tools_v100_rc8.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_tier4_sandbox_and_tools_v100_rc8.py) | Tier 1–4 escalation, 5-topology resolution (`split_segments`, `part_continuation`), CPython `sys.addaudithook` write blocking outside `sandbox_root`, and pathed media tool argument sanitization. |
| **CRC32 Integrity, Multi-Library Index & Viewer** | [`test_integrity_and_viewer_v100_rc5.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_integrity_and_viewer_v100_rc5.py), [`test_rc14_deployment_library_and_controls.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_rc14_deployment_library_and_controls.py), [`test_rc18_library_scheduler_and_shutdown.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_rc18_library_scheduler_and_shutdown.py) | EBML header + CRC32 verification, `LibraryMasterIndex` incremental `mtime_ns` refresh, edition coexistence (`{edition-DVD}` vs `{edition-BR}`), and HTTP 206 byte-range media streaming. |
| **Web Dashboard, SSE Multi-Track Progress & Scheduler** | [`test_web_dashboard_v100_rc3.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_web_dashboard_v100_rc3.py), [`test_rc19_multitrack_library_progress_and_process_termination.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_rc19_multitrack_library_progress_and_process_termination.py), [`test_rc19_hf2_schedules_autodefer_and_priority.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_rc19_hf2_schedules_autodefer_and_priority.py) | All 49 Starlette routes, 6-tier `AuthMiddleware`, decoupled `pipeline`/`promotion`/`solver` progress tracks, `NtSuspendProcess` pause/resume, and scheduler CPU/fullscreen auto-deferral. |
| **Dev Bible Compliance, Launcher & Installer** | [`test_audit_compliance.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_audit_compliance.py), [`test_rc15_queue_parity_and_installer.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_rc15_queue_parity_and_installer.py), [`test_rc16_launcher_hydration_and_daemon.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_rc16_launcher_hydration_and_daemon.py) | Fail-closed `--test-mode` sandbox containment, native `Redroom.exe` launcher argument forwarding, background daemon hydration, and installer payload completeness. |

---

## 9. Architectural Decision Log (ADRs)

### ADR-001: Zero-Copy NTFS Hardlink Staging (`<source_dir>\.staging\`)
- **Context:** Optical disc rips (`4–60 GB` per `.mkv`) must be inspected, matched, and paired with generated `.srt` sidecars before touching the canonical `Processed` library, without doubling disk consumption or thrashing SSD/HDD write endurance.
- **Decision:** Stage working items inside `<source_dir>\.staging\<TargetFolder>\` using `os.link()` ([`pipeline.py#L853-L864`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/pipeline.py#L853-L864)) so staging a 30 GB Blu-ray rip takes `<5ms` and `0 bytes` of extra disk space while keeping heavy OCR/ASR/split scratch work on a dedicated NVMe `scratch_dir`.

### ADR-002: Background Initial Hydration & `folder_mtime_ns` Library Index Caching
- **Context:** In `v1.0.0-rc.15` ([Report `1810`](file:///D:/Projects/Personal/Redroom/Dev/docs/reports/archive/v1.0.0-rc.15.2026-11-02_1810.-.daemon-startup-hang-library-index-and-installer-daemon-stop-bugs.md)), calling `reload_staged_from_disk()` and `LibraryMasterIndex.refresh()` synchronously inside `RedroomWebOrchestrator.__init__()` blocked Uvicorn from binding port `:5180` for `>30s` when scanning 5 NAS drives (`30 MB` `library_master_cache.json`).
- **Decision:** Start Uvicorn immediately so `/api/health` responds in `<1s`, run `start_async_hydration()` on a background thread ([`orchestrator.py#L381-L429`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/orchestrator.py#L381-L429)), and trust cached directory entries in `LibraryMasterIndex.refresh()` whenever leaf `folder_mtime_ns` is unchanged ([`library_index.py#L215-L245`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/library_index.py#L215-L245)).

### ADR-003: Single-Worker Serialized Promotion Queue & Decoupled Progress Tracks
- **Context:** In `v1.0.0-rc.14` ([Report `1606`](file:///D:/Projects/Personal/Redroom/Dev/docs/reports/archive/v1.0.0-rc.14.2026-11-02_1606.-.watcher-stabilizing-freeze-promotion-contention-and-mkvmerge-timeout.md)), concurrent `Watcher` and `Promote All` threads copied multi-GB files to `X:\Media` simultaneously, collapsing external drive I/O and overwriting shared temp filenames.
- **Decision:** Route all promotions through `self._promotion_executor = ThreadPoolExecutor(max_workers=1)` with per-attempt `.redroom-part` temp files and publish independent SSE progress tracks (`pipeline`, `promotion`, `solver`) so background NAS transfers never block local disc staging or clobber scan progress bars.

### ADR-004: Pre-Initialized Dual-Layer Tier 4 AI Forensic Sandbox
- **Context:** Complex optical discs (scrambled MakeMKV `.mpls` playlists, unsubtitled bonus featurettes, mid-file episode splits) benefit from custom Python cadence scripts and media CLI probing, but an AI model must never be allowed to mutate source rips or execute arbitrary OS shell commands.
- **Decision:** Pre-initialize `<scratch_dir>\ai_forensic_sandbox_<scope>\` before launching Tier 4 (`ForensicSandboxSession`), enforce a CPython `sys.addaudithook` write guard inside `_sandbox_runner.py`, and restrict external binary execution strictly to `RedroomConfig`'s allowlisted media tool registry (`shell=False`, read-only `@TARGET_MKV` inputs, sandbox-confined outputs).

---

## 10. Zero-Touch Extension Playbooks

### 10.1 Adding a New REST API Endpoint & Wiring It to the Web UI
1. **Implement Handler Method on `RedroomWebOrchestrator` or `parity.py`:** Add the business logic method on [`RedroomWebOrchestrator`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/orchestrator.py) (or a modular helper in `redroom/web/`), ensuring thread safety via `self._lock` when mutating queue or config state.
2. **Mount Dual `/api/v1/*` and `/api/*` Routes in [`web/server.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/server.py#L700-L892):** Define an async Starlette endpoint function and register both `/api/v1/<resource>` and legacy `/api/<resource>` in `routes = [...]` (`AuthMiddleware` automatically protects all non-public routes).
3. **Wire Frontend Action in [`web/static/index.html`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/static/index.html) & [`web/static/app.js`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/static/app.js):** Call `apiFetch('/api/v1/<resource>', ...)` in `app.js` and broadcast any state updates via `orchestrator.sse.publish("<event>", payload)`.
4. **Update [`Dev/docs/INTERFACES.md`](file:///D:/Projects/Personal/Redroom/Dev/docs/INTERFACES.md) & Add Unit Tests:** Document the endpoint in `INTERFACES.md` §2 and add Starlette `TestClient` coverage in `Dev/tests/`.

### 10.2 Registering a New Pathed Forensic Media Binary for Tier 4 AI
1. **Default Discovery (Optional):** To add a built-in default tool key (alongside `ffmpeg`, `ffprobe`, `mkvmerge`, `mkvextract`, `mkvinfo`, `subtitle_edit`, `chrome_lens_cli`, `tesseract`, `mediainfo`), add its default path discovery rule in [`RedroomConfig._discover_default_forensic_tool_path()`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/config.py#L932-L1001).
2. **Argument Sanitization Rule:** Verify in [`ForensicSandboxSession._validate_and_sanitize_media_tool_args()`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/forensic_sandbox.py#L1065-L1258) that any output flags write strictly inside `self.work_dir` / `self.out_dir` and that input paths use `@TARGET_MKV` or `@SIBLING:<name>`.
3. **Runtime / UI Registration (Zero Code Changes):** Users can also register any custom pathed media binary (e.g., `dovi_tool`, `eac3to`) at runtime in **Settings & Tools -> Tier 4 Sandboxed Forensic Toolchain** (`POST /api/v1/config` with `forensic_tool_paths`).

### 10.3 Adding a New Scheduled Maintenance Job Type
1. **Default Seed (Optional):** Add the default schedule entry in [`ScheduleManager._default_schedules()`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/parity.py#L165-L195) with `id`, `name`, `cadence` (`daily` | `weekly` | `interval`), `action`, `priority`, and `run_if_missed`.
2. **Execution Handler:** Add the `action` branch inside [`RedroomWebOrchestrator._execute_scheduled_job()`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/orchestrator.py#L341-L357) using `self.config.set_scoped_priority_override(priority)` inside a `try ... finally` block so spawned child processes honor the job's configured Win32 priority class.
