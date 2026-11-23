# Features — Redroom

> **Shipped Baseline:** `v0.1.23-hf.1` (`2026-11-15`) | **Active Target:** `v0.2.0` | **Project Charter:** [`Dev/docs/CHARTER.md`](Dev/docs/CHARTER.md)

Overview of what **Redroom** supports today and what is planned across upcoming milestones. For versioned release plans and verification gates, see [`ROADMAP.md`](ROADMAP.md).

---

## 1. At-a-Glance Feature Index

| Feature | Status | Version | Primary Code | 1-Line Summary |
| :--- | :--- | :--- | :--- | :--- |
| **Container Probing & Stream Analysis** | `Live` | `v0.1.0` | [`Dev/redroom/core/prober.py`](Dev/redroom/core/prober.py) | Probes MKV video, audio, chapter markers, and subtitle tracks via `ffprobe` and `mkvmerge`. |
| **Progressive Matcher & Dialogue Attribution** | `Live` | `v0.1.17` | [`Dev/redroom/core/matcher.py`](Dev/redroom/core/matcher.py) | Correlates disc tracks, runtimes, titles, and full-window dialogue with transparent evidence pills. |
| **`<Edition>` Subfolders & Unified `Extras/`** | `Live` | `v0.1.20` | [`Dev/redroom/core/matcher.py`](Dev/redroom/core/matcher.py) | Isolates movie/episode editions (`DVD/`, `BR/`, `UHD/`) and routes all bonus tracks to `Extras/`. |
| **Canonical TheTVDB (Aired) Alignment & Multi-Story Unrolling** | `Live` | `v0.1.22` | [`Dev/redroom/core/tvdb_alignment.py`](Dev/redroom/core/tvdb_alignment.py) | Aligns TMDB candidates to TheTVDB aired order, inline specials (`Season 00`), 4-digit year-seasons, and 2/3-part stories. |
| **Configurable Multi-Part Handling (`merge` vs. `keep_ptx`)** | `Live` | `v0.1.22` | [`Dev/redroom/core/multipart.py`](Dev/redroom/core/multipart.py) | Normalizes terminal `* - * ptX.ext` naming and supports lossless `mkvmerge` stitching or sibling `ptX` coexistence. |
| **8-Role Subtitle Extraction, OCR Circuit Breaker & Local ASR** | `Live` | `v0.1.23` | [`Dev/redroom/core/subtitles.py`](Dev/redroom/core/subtitles.py) | Single-pass `mkvextract`, bracket-safe OCR manifests, 10m Lens crash circuit breaker to Tesseract, and `faster-whisper` ASR fallback. |
| **Deduplicated `.srt` MKV Track Injection & Fail-Closed Sidecars** | `Live` | `v0.1.23` | [`Dev/redroom/core/subtitle_injector.py`](Dev/redroom/core/subtitle_injector.py) | Non-destructively injects UTF-8 `.srt` role tracks while preserving optical tracks and retaining sidecars if muxing fails. |
| **Lossless Compilation Splitting & Standalone-First Ordering** | `Live` | `v0.1.15` | [`Dev/redroom/core/splitter.py`](Dev/redroom/core/splitter.py) | Processes standalone episodes before play-all tracks and splits compilations at chapter/timestamp seams with dynamic timeouts. |
| **Fast `os.scandir()` Library Scanner & Rung Grouping** | `Live` | `v0.1.23` | [`Dev/redroom/core/library_scanner.py`](Dev/redroom/core/library_scanner.py) | Single-pass network-safe scanner grouping resolution rungs (`(144p)`–`(2160p)`) under `(Original).mkv` across editions and `ptX`. |
| **Unified Library Explorer & Match/Subtitle QA Previewer** | `Live` | `v0.1.23` | [`Dev/redroom/web/library_catalog.py`](Dev/redroom/web/library_catalog.py) | Paginated library explorer with drive-root filtering, `Flat`/`Grouped` view, and fragmented MP4/WebVTT QA playback. |
| **Serialized CRC32 Promotion Queue & Integrity Audits** | `Live` | `v0.1.23` | [`Dev/redroom/core/integrity.py`](Dev/redroom/core/integrity.py) | Single-worker atomic promotion with EBML header verification, stat-cached `promoted_integrity.json`, and read-only integrity audits. |
| **4-Pillar Sister-App Coexistence (`.hklock`, `.mkv.hash`)** | `Live` | `v0.1.21` | [`Dev/redroom/core/coexistence.py`](Dev/redroom/core/coexistence.py) | Coordinates volume locks, CRC32 hash sidecars, `.coexistence.json`, and live peer status pills with sister apps. |
| **Decoupled Auto Watcher & Multi-Track Progress Engine** | `Live` | `v0.1.19` | [`Dev/redroom/core/watcher.py`](Dev/redroom/core/watcher.py) | Debounces active rips with write-lock validation and streams isolated `pipeline`, `promotion`, and `solver` SSE progress tracks. |
| **Smart Heavy-Load Auto-Deferral & 5-Tier Task Priorities** | `Live` | `v0.1.19` | [`Dev/redroom/web/parity.py`](Dev/redroom/web/parity.py) | Defers scheduled jobs under CPU/RAM/fullscreen-game load and applies 5 Win32 priority tiers to child processes. |
| **100dvh App Shell, Docked Terminal, Mobile PWA & Tray** | `Live` | `v0.1.21` | [`Dev/redroom/web/static/shell-parity.js`](Dev/redroom/web/static/shell-parity.js) | Collapsible Obsidian/Crimson sidebar, docked resizable terminal, mobile bottom nav, Tailscale QR pairing, and Win32 system tray. |
| **Native `Redroom.exe` Root Launcher & Setup Installer** | `Live` | `v0.1.23-hf.1` | [`Dev/launcher/Program.cs`](Dev/launcher/Program.cs) | Signed `.NET 8` root launcher (windowless GUI + CLI console attach) and dark WinForms installer with isolated test containment. |
| **4-Tier AI Escalation & Forensic Sandbox (Legacy Bridge)** | `Live` | `v0.1.19` | [`Dev/redroom/core/antigravity_bridge.py`](Dev/redroom/core/antigravity_bridge.py) | Escalates low-confidence rips through tiered inspection and 20 allowlisted media tools (moving to pluggable optional adapters in `v0.3.0`). |
| **`Foundation v0.5.5` Convergence, DPAPI Secrets & Dual-Installer** | `Planned` | `v0.2.0` | `Dev/installer/`, `Dev/redroom/core/` | Adopts `StandardInstallerHost` 8-file Online/Offline/Portable bundle, Python `>=3.12`, `data/config/settings*.json`, and `secrets.dpapi`. |
| **`Mother v0.3.0` Subpath Proxy (`/app/redroom/`) & Nesting** | `Planned` | `v0.2.0` | `Dev/suite.manifest.json`, `Dev/redroom/web/` | Installs under `StreamItAll\Mother\Redroom\`, fixes subpath assets/SSE/HTTP-206 proxy routing, and normalizes `suite.manifest.json` v2. |
| **Two-Build Stage 2 4-Drive Sandbox E2E & Public Beta Scrub** | `Planned` | `v0.2.0` | `Dev/scripts/run_stage2_sandbox_e2e.ps1` | End-to-end verification over `exebox-stream` (`:5005`), neutral config examples, `SECURITY.md`/`CONTRIBUTING.md`/CI, and Release `ExitCode = 2` guard. |
| **Pluggable Optional AI Providers & Hardened Forensic Sandbox** | `Planned` | `v0.3.0` | `Dev/redroom/features/ai/` | Provider-agnostic adapters (OpenAI-compatible, Gemini, local Ollama, MCP, optional Antigravity) with env scrub, budgets, and sandbox containment. |
| **Dual-Transport FastMCP Server (`redroom.mcp`) & `data/drops/`** | `Planned` | `v0.3.0` | `Dev/redroom/features/mcp/` | Exposes declarative `stdio` + HTTP/SSE `/mcp` tools and atomic `data/drops/inbox/` queues for companion catalog apps. |
| **`Mother` Safe Staged Updater Quiesce & Rollback Hooks** | `Planned` | `v0.4.0` | `Dev/redroom/features/web/` | Graceful `/api/v1/system/quiesce` drain releasing `.hklock` and flushing state cleanly before staged suite upgrades or auto-rollback. |
| **Interactive Waveform & Keyframe Chapter Boundary Studio** | `Planned` | `v1.1.0` | `Dev/redroom/features/web/` | Visual audio waveform and frame-stepped split editor showing exact nearest video keyframe snap points. |
| **Batch Extras Classifier & Multi-Disc Season Assembly** | `Planned` | `v1.2.0` | `Dev/redroom/features/matching/` | Automated classification of disc featurettes into `Extras/`, cross-disc gap checks, and pre-flight `mkvmerge +` stream validation. |
| **`Greenroom` Catalog & Cross-Appliance Integrity Sync** | `Planned` | `v1.3.0` | `Dev/redroom/features/mcp/` | Bi-directional REST/MCP catalog verification with offline retry queue and `.mkv.hash` reconciliation. |
| **Opt-In User-Supplied MakeMKV CLI Drive-Tray Orchestration** | `Planned` | `v2.0.0` | `Dev/redroom/features/ingestion/` | Optional, unbundled external `makemkvcon64.exe` child-process wrapper with `JobObjectGuard` abort and `.hklock` coordination. |

---

## 2. Capability Details (Live Baseline — `v0.1.23-hf.1`)

### Core Ingestion, Matching & Lossless Splitting
- **What it does:** Watches local `.mkv` intake folders until write locks clear, probes container/chapter structures (`ffprobe` + `mkvmerge`), ranks standalone tracks before play-all compilations, aligns episodes to canonical TheTVDB (aired) and TMDB catalogs (including inline specials, 4-digit year-seasons, and 2/3-part combined entries), losslessly splits compilations or normalizes/stitches multi-part discs (`merge` vs. `keep_ptx`), and routes outputs into `<Edition>` subfolders and unified `Extras/`.
- **Entry Points:** [`core/watcher.py`](Dev/redroom/core/watcher.py), [`core/prober.py`](Dev/redroom/core/prober.py), [`core/pipeline.py`](Dev/redroom/core/pipeline.py), [`core/matcher.py`](Dev/redroom/core/matcher.py), [`core/tvdb_alignment.py`](Dev/redroom/core/tvdb_alignment.py), [`core/splitter.py`](Dev/redroom/core/splitter.py), [`core/multipart.py`](Dev/redroom/core/multipart.py).
- **Extension Point / What to Touch:** Matching and ordering rules live in `Dev/redroom/core/matcher.py` and `tvdb_alignment.py` (migrating to `Dev/redroom/features/matching/` in `v0.3.0`).
- **Tests:** [`Dev/tests/test_matcher.py`](Dev/tests/test_matcher.py), [`Dev/tests/test_v0122_tvdb_alignment_multipart_and_foundation.py`](Dev/tests/test_v0122_tvdb_alignment_multipart_and_foundation.py), [`Dev/tests/test_watcher.py`](Dev/tests/test_watcher.py).

### 8-Role Subtitle Suite, OCR Circuit Breaker, Local ASR & Track Injection
- **What it does:** Demuxes embedded text and bitmap subtitle streams in one `mkvextract` pass, writes bracket-safe UTF-8 OCR manifests, runs per-sheet retry with a 10-minute deterministic crash circuit breaker falling back to Tesseract in `<3s`, falls back to local `faster-whisper` ASR when no subtitles exist, builds canonical role sidecars (`Master.srt`, `Regular.srt`, `Forced.srt`, `Translation.srt`, `Commentary.srt`, `Auto.srt`, etc.), and non-destructively injects UTF-8 `.srt` tracks into `.mkv` containers with fail-closed sidecar retention under `inject_only`.
- **Entry Points:** [`core/subtitles.py`](Dev/redroom/core/subtitles.py), [`core/subtitle_ocr.py`](Dev/redroom/core/subtitle_ocr.py), [`core/subtitle_injector.py`](Dev/redroom/core/subtitle_injector.py), [`core/asr.py`](Dev/redroom/core/asr.py).
- **Extension Point / What to Touch:** OCR providers and injection policies live in `subtitle_ocr.py` and `subtitle_injector.py` (migrating to `Dev/redroom/features/subtitles/` in `v0.3.0`).
- **Tests:** [`Dev/tests/test_subtitles.py`](Dev/tests/test_subtitles.py), [`Dev/tests/test_v0123_audit_fixes_and_optimizations.py`](Dev/tests/test_v0123_audit_fixes_and_optimizations.py).

### Library Indexing, Atomic Promotion & Sister-App Coexistence
- **What it does:** Scans local and network media roots in a single `os.scandir()` pass (`25,000`-entry stat cap), groups resolution rungs (`(144p)`–`(2160p)`) under `(Original).mkv` across `{edition-*}` and `ptX` files, serializes atomic promotions with EBML header checks and CRC32 verification (`promoted_integrity.json`), cleans superseded editions on `Replace`, and coordinates `.hklock` volume locks, `.mkv.hash` sidecars, and `.coexistence.json` with `Mother`, `Housekeeping`, `ShadowLibrary`, and `Greenroom`.
- **Entry Points:** [`core/library_scanner.py`](Dev/redroom/core/library_scanner.py), [`core/library_index.py`](Dev/redroom/core/library_index.py), [`core/integrity.py`](Dev/redroom/core/integrity.py), [`core/coexistence.py`](Dev/redroom/core/coexistence.py), [`web/library_catalog.py`](Dev/redroom/web/library_catalog.py).
- **Extension Point / What to Touch:** Lock/hash protocols live in `core/coexistence.py` and `core/integrity.py` (migrating to `Dev/redroom/features/integrity/` in `v0.3.0`).
- **Tests:** [`Dev/tests/test_rc20_edition_subfolders_and_coexistence.py`](Dev/tests/test_rc20_edition_subfolders_and_coexistence.py), [`Dev/tests/test_rc21_library_scanner_and_ui_parity.py`](Dev/tests/test_rc21_library_scanner_and_ui_parity.py).

### Web Dashboard, Daemon Lifecycle, Scheduler & Launcher/Installer
- **What it does:** Runs a background Uvicorn/Starlette server (`:5180`) with `<1.5s` socket binding, two-phase async hydration, 7 workspace tabs (Dashboard/Queue, Match Inspector, Library, Schedules, Remote/PWA, System Doctor, Settings/Tools), multi-track SSE progress (`pipeline`, `promotion`, `solver`), fragmented MP4/WebVTT QA preview, Smart Heavy-Load Auto-Deferral, 5-tier Win32 task priorities, Win32 system tray, emergency `Stop All` / `Quarantine` controls, signed `Redroom.exe` launcher, and WinForms dark installer.
- **Entry Points:** [`web/daemon.py`](Dev/redroom/web/daemon.py), [`web/server.py`](Dev/redroom/web/server.py), [`web/orchestrator.py`](Dev/redroom/web/orchestrator.py), [`web/parity.py`](Dev/redroom/web/parity.py), [`web/media.py`](Dev/redroom/web/media.py), [`web/tray.py`](Dev/redroom/web/tray.py), [`launcher/Program.cs`](Dev/launcher/Program.cs), [`installer/Program.cs`](Dev/installer/Program.cs).
- **Extension Point / What to Touch:** Web API routes live in `web/server.py` / `web/orchestrator.py`; packaging transitions to `Foundation.Installer` `StandardInstallerHost` + `installer.manifest.json` in `v0.2.0`.
- **Tests:** [`Dev/tests/test_rc16_launcher_hydration_and_daemon.py`](Dev/tests/test_rc16_launcher_hydration_and_daemon.py), [`Dev/tests/test_rc19_hf2_schedules_autodefer_and_priority.py`](Dev/tests/test_rc19_hf2_schedules_autodefer_and_priority.py), [`Dev/tests/test_rc19_multitrack_library_progress_and_process_termination.py`](Dev/tests/test_rc19_multitrack_library_progress_and_process_termination.py).

---

## 3. Cross-App Seams & Ownership Boundaries

| Peer Sister App | Shared Wire & Disk Seams | Ownership Boundary |
| :--- | :--- | :--- |
| **`Mother` (`:5100`)** | `Dev/suite.manifest.json` (`v2`), `/app/redroom/` reverse proxy, `/api/v1/health`, `/api/v1/scheduler/defer`, `.mother_update_<pid>.hklock` | `Mother` owns suite supervision, unified tray, Cold-Wake scheduling, drive I/O traffic arbitration, and staged suite updates. |
| **`Housekeeping` (`:5178`)** | `.redroom_<pid>.hklock` / `.housekeeping_<pid>.hklock`, `<File>.mkv.hash`, `{edition-*}` folders, `(144p)`–`(2160p)` rung grouping, `.coexistence.json` | Redroom owns lossless pre-library ingestion and promotion; `Housekeeping` owns post-promotion video transcoding, archive compliance, and cloud sync. |
| **`ShadowLibrary` (`:5179`)** | `/api/v1/coexistence/status`, `.sl_tmp*` scanner exclusion, shared vault drive telemetry | `ShadowLibrary` owns game ROM/disc/save preservation vaults; Redroom owns movie/TV optical-rip ingestion. |
| **`Greenroom` (`:8420`)** | `.coexistence.json`, `/api/v1/coexistence/status`, planned `redroom.mcp` + `data/drops/inbox/` (`v0.3.0`) and catalog sync (`v1.3.0`) | `Greenroom` owns personal catalog dashboards and cross-media curation; integrations stay strictly over REST/MCP/drops contracts. |
