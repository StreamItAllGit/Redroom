# Redroom — Autonomous Media Processing Appliance & Sister-App Web Suite

| Key | Value |
| :--- | :--- |
| **Active Version** | `v0.1.23-hf.1` (`2026-11-15`; Next Default In-Dev `PATCH+1`: `v0.1.24`) |
| **Lifecycle State** | [`active.state`](file:///D:/Projects/Personal/Redroom/active.state) (`Tier A (5-Folder)`) |
| **Verification Suite** | `270+` passing unit tests across `44` suites ([`Dev/tests/`](file:///D:/Projects/Personal/Redroom/Dev/tests/)) |
| **Tech Stack** | Python 3.11+, Win32 System Tray, Chromium/Edge App Mode, MKVToolNix v103, Google Lens CLI, Tesseract 5.5, faster-whisper, C# .NET 8 `WinExe` (`Redroom.exe` Root Launcher & Zero-PII WinForms Dark Installer), `Foundation` SDK (`v0.4.1-hf.1`) |
| **Web Dashboard Port** | `http://127.0.0.1:5180` (Tailscale Serve HTTPS: `:8580`) |
| **Canonical Production Path** | [`D:\Programs\Redroom\`](file:///D:/Programs/Redroom/) |

---

## 1. What It Is & Core Goal

Redroom is Stream's local-first **Autonomous Media Processing Appliance**, operating as a background Windows daemon, Win32 system tray service, and **Sister-App Web Dashboard (`:5180`)**. Designed to eliminate manual media tagging and repetitive cloud AI token expenditures, Redroom continuously monitors the physical disc rip intake queue ([`D:\Media\Rips`](file:///d:/Media/Rips/)), probes MKV container structures, matches movies and TV series against local TMDB caches and DVD production episode groups, demuxes embedded subtitles, executes local OCR/ASR, and safely promotes verified media into canonical library storage ([`D:\Media\Processed`](file:///d:/Media/Processed/)) using isolated **`<Edition>` subfolders** (`Movies\<Title> (<Year>)\<Edition>\` and `TV Shows\<Show> (<Year>)\Season XX\<Show> (<Year>) - SxxExx\<Edition>\`) and a unified **`Extras\`** folder.

Redroom operates on a **Local-First, Token-Preserving Hierarchy**: fast-path heuristic matching and audio/subtitle stream inspection resolve 90%+ of standard rips locally in sub-second time. When disc topologies, play-all compilations, or naming anomalies drop algorithmic certainty below threshold (default `98%`), Redroom seamlessly escalates through a **4-Tier Antigravity AI Ladder**—starting with a ~400-token micro-brief, expanding to multi-track SRT analysis and disc topology inspection, escalating to multimodal visual frame OCR and targeted audio ASR, and unlocking an isolated 20-tool forensic sandbox for persistent target-seeking investigation.

---

## 2. Quickstart & Operational Commands

### Live Production (Desktop App Window & Daemon)
To open the chromeless Web Dashboard (which auto-spawns the background daemon in `<1.5s`, hydrates staged items and multi-library caches asynchronously, triggers startup Auto-Promote for verified items, and opens the tray icon if not already running):
```powershell
# Launch via native signed root executable in canonical production or Builds\ (zero CMD flash)
.\Redroom.exe

# Start background daemon without opening a browser window (used by Login Autostart)
.\Redroom.exe --no-browser

# Or launch directly via Python module (supports --managed-by-mother for tray suppression)
python -m redroom open
```

### Daemon Lifecycle Management
Operational scripts in [`scripts/`](file:///D:/Projects/Personal/Redroom/Dev/scripts/) and interactive menus in [`scripts/interactive/`](file:///D:/Projects/Personal/Redroom/Dev/scripts/interactive/):
```powershell
# Check background daemon health and port :5180 status
.\Redroom.exe status
.\scripts\status-check.bat

# Start or stop the background service (clean <2.5s SSE break + os._exit(0) process tree termination)
.\Redroom.exe serve --daemon
.\Redroom.exe stop
.\scripts\start-daemon.bat
.\scripts\stop-daemon.bat

# Interactive terminal manager
.\scripts\interactive\manage-server.bat
```

### CLI Execution & Data Isolation Flags
`Redroom.exe` and `python -m redroom` expose runtime isolation flags (`--data-dir`, `--config`, `--log-dir`, `--dry-run`, `--tray-only`, `--no-browser`) and environment variables (`APP_ISOLATED_TEST`, `APP_HOME`, `DATA_DIR`, `LOG_DIR`, `CONFIG_FILE`, `REDROOM_MANAGED_BY_MOTHER`) to enforce strict fail-closed data containment:
```powershell
# Display active version (Redroom.exe auto-attaches to console via AttachConsole(-1))
.\Redroom.exe --version
python -m redroom --version

# Isolated dry-run scan (verifies containment in an ephemeral data root without touching host storage)
$env:APP_ISOLATED_TEST = "1"
.\Redroom.exe --data-dir "$env:TEMP\redroom-iso\data" --log-dir "$env:TEMP\redroom-iso\logs" scan

# Scan active rip tree
python -m redroom scan --source "D:\Media\Rips" --scratch "F:\Scratch\Redroom"

# Stage all rips with live progress telemetry
python -m redroom stage --subtitles full --ai-mode tiered --priority normal --threshold 98

# Transactionally promote verified staged items with CRC32 verification
python -m redroom promote --all --keep-source

# Losslessly split a compilation MKV at chapter boundaries
python -m redroom split "compilation.mkv" --chapters "7" --scratch "F:\Scratch\Redroom"

# Normalize multi-part filenames to terminal '* - * ptX.ext' or losslessly merge pt1..ptN
python -m redroom multipart-normalize --target "D:\Media\Processed\TV Shows\Show (1999)"
python -m redroom multipart-merge --target "D:\Media\Processed\TV Shows\Show (1999)"
```

---

## 3. Architecture At a Glance

- **Application Archetype:** Hybrid Appliance — Native Signed `Redroom.exe` Root Launcher + Background Windows Daemon (`<1.5s` socket bind + two-phase async hydration + `<2.5s` SSE/watchdog shutdown) + Dynamic 32-bit BGRA Win32 System Tray + Chromeless Desktop App / Mobile PWA (`0.0.0.0:5180`) + Headless CLI (`_safe_echo` detached-stream guard).
- **Core Entry Points:**
  - Native Windows Root Launcher (`Redroom.exe`): [`launcher/Program.cs`](file:///D:/Projects/Personal/Redroom/Dev/launcher/Program.cs) / [`launcher/Redroom.Launcher.csproj`](file:///D:/Projects/Personal/Redroom/Dev/launcher/Redroom.Launcher.csproj)
  - CLI & Detached-Stream Safe Dispatcher (`_safe_echo` / `_cli_echo`): [`redroom/__main__.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/__main__.py) / [`redroom/ui/cli.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/ui/cli.py)
  - Processing Pipeline, Canonical TheTVDB (Aired) Alignment, `<Edition>` Subfolder & Unified `Extras\` Routing: [`redroom/core/pipeline.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/pipeline.py) / [`redroom/core/matcher.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/matcher.py) / [`redroom/core/tvdb_alignment.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/tvdb_alignment.py)
  - Multi-Part Media Handling (`merge` vs. `keep_ptx`), Terminal `* - * ptX.ext` Normalizer, Deduplicated Promotion `.srt` Track Injection (`mkvmerge_path`, `is_mkv_srt_injection_up_to_date`) & Fail-Closed `inject_only` Sidecar Fallback: [`redroom/core/multipart.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/multipart.py) / [`redroom/core/subtitle_injector.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/subtitle_injector.py)
  - Multi-Depth `<Edition>` Library Master Index, Cross-Slot Re-Promotion Deduplication, Fast `os.scandir()` Network Scanner (`25,000`-Cap Stat Cache) & `{edition-*}`/`ptX` `.mkv` Rung Grouping: [`redroom/core/library_index.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/library_index.py) / [`redroom/core/library_scanner.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/library_scanner.py)
  - 4-Pillar Sister-App Coexistence Engine (`.hklock` Promotion Guard, `.mkv.hash` Bridge, `.coexistence.json` & Live Peer Pills), In-Memory Stat-Cached `IntegrityLedger` & Pinned `Foundation` SDK (`v0.4.1-hf.1`): [`redroom/core/coexistence.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/coexistence.py) / [`redroom/core/integrity.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/integrity.py) / [`redroom/foundation_core/`](file:///D:/Projects/Personal/Redroom/Dev/redroom/foundation_core/) / [`Dev/lib/`](file:///D:/Projects/Personal/Redroom/Dev/lib/)
  - Subtitle Suite, Bracket-Safe OCR Manifests & Google Lens CLI Deterministic Crash Circuit Breaker (`<3s` Tesseract Fallback): [`redroom/core/subtitles.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/subtitles.py) / [`redroom/core/subtitle_ocr.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/subtitle_ocr.py)
  - Web Daemon, Server & REST API (`56` routes incl. `/api/v1/system/dependencies`, `/api/v1/media/multipart/*`, `/api/v1/staging/multipart/*`, `/api/v1/coexistence/*` & single-walk lexical `/api/v1/library?root=...`): [`redroom/web/daemon.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/daemon.py) / [`redroom/web/server.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/server.py) / [`redroom/web/library_catalog.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/library_catalog.py)
  - Web Orchestrator, Multi-Track Isolated Progress Engine (`pipeline`, `promotion`, `solver`), Scheduled Scratch & EBML Integrity Audits (`clean_scratch`, `audit_library_integrity`), Watcher Debouncer Decoupling & `120s` Writer-Lock Log Throttling: [`redroom/web/orchestrator.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/orchestrator.py) / [`redroom/core/watcher.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/watcher.py)
  - 12-Pillar Operational Parity, Smart Heavy-Load Auto-Deferral, Config Temp-Path Self-Healing, `promoted_integrity.json` `.7z` Backups & 5-Tier Task Priority Scheduler: [`redroom/web/parity.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/parity.py) / [`redroom/core/config.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/config.py) / [`redroom/core/config_self_heal.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/config_self_heal.py) / [`mother.manifest.json`](file:///D:/Projects/Personal/Redroom/Dev/mother.manifest.json) / [`suite.manifest.json`](file:///D:/Projects/Personal/Redroom/Dev/suite.manifest.json)
  - AI Escalation Ladder, Windowed VobSub `.idx` Slicing (`15..600s`) & Locked-File Probe Guard: [`redroom/core/antigravity_bridge.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/antigravity_bridge.py)
  - Isolated Forensic Sandbox: [`redroom/core/forensic_sandbox.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/forensic_sandbox.py)
  - Zero-PII 4-Pillar Single-Surface Dark GUI Installer (`APP_ISOLATED_TEST` + `InstallerRuntimeContext` Scoping, GZip `Foundation.*.dll.gz` Staging, Win32 Window Closure & Port 5180 Guard): [`installer/InstallerWizardForm.cs`](file:///D:/Projects/Personal/Redroom/Dev/installer/InstallerWizardForm.cs) / [`installer/Program.cs`](file:///D:/Projects/Personal/Redroom/Dev/installer/Program.cs)
- **Data & State Persistence:**
  - Runtime Configuration & 20-Snapshot History: `data/config.json`, `data/schedules.json`, & `data/config_history/` (atomic save/load, pure cadence `Daily`/`Weekly`/`Periodic` titles, Smart Heavy-Load Auto-Deferral thresholds, 5-tier Win32 `task_priority` settings, `write_hash_sidecars_on_promote`, `auto_align_with_sister_apps`, zero hardcoded host paths)
  - Promotion Ledger & Sidecars: `data/promoted_integrity.json` & `<File>.mkv.hash` (serialized single-worker CRC32 audit trail merged into Unified Library `/api/v1/library` and bridged with Housekeeping)
  - Metadata & Library Master Caches: `data/cache/` (TMDB series/season JSON payloads & `library_master_cache.json`)
  - Runtime Logging: `logs/redroom.log` (10 MB × 5 rotating backups) and `logs/redroom_YYYY-MM-DD.log`
- **Network & Ports:**
  - Local HTTP Dashboard & API: `127.0.0.1:5180` (or `0.0.0.0:5180` for LAN/PWA)
  - Secure Tailscale Serve HTTPS: `:8580`

---

## 4. Sister-App Design System & Ecosystem Alignment

Redroom implements the **12-Pillar Sister-App Parity Standard** and **4-Pillar Shared Library Coexistence Contract** across Stream's local appliance fleet:
- **Sister Suite Geometry, Locked `100dvh` App Shell & Mobile Bottom Nav:** Shares unified Obsidian (`#090a0f`) and Darkroom Crimson (`#ef4444` / `#dc2626`) geometry with **Housekeeping (`:5178`)**, **ShadowLibrary (`:5179`)**, and **Greenroom (`:8420`)**, featuring a locked `100dvh` flex app shell (`overflow: hidden`) with internal `.rr-main` scroll container, a collapsible `220px` <-> `56px` left navigation rail (`Ctrl+B` / `[` hotkey), a slim `56px` top header bar with `Redroom / <Active Tab>` breadcrumb and inline `Density`/`Theme` selectors, a single canonical docked resizable bottom terminal (`#terminal-drawer` with `S/M/L` `25%/40%/60%` presets, double-click reset to `M`, `ResizeObserver` latch, and collapsible `⚙ Filters`), a `Vault Drives ▾` capacity footer (`DrivesTableModal`), a 7-tab mobile bottom nav (`.rr-bottom-nav`), and 2-line `StyledTooltip` popovers.
- **7 Primary Views & `<dialog>` Modals:** **Dashboard & Queue** (with dual-lane isolated progress for concurrent pipeline scanning and file promotion plus 5-tier `Task Priority` selector `#cfg-priority`), **Match Inspector & Override**, **Library** (Unified Media Library & Promotions explorer with `<10ms` cached server-side chunked virtual pagination `/api/v1/library`, single-pass `os.scandir()` network scanning across SMB/rclone mounts, `#lib-filter-root` Drive Root filter, `Flat`/`Grouped` toggle, Housekeeping `.mkv` Transcode Rung & Subtitle Sidecar pills, `🛡️ PROMOTED` vs `📁 LIBRARY FILE` source badges, animated `#lib-progress-container` shimmer, and built-in external library streaming/CRC32 verification), **Schedules**, **Remote & PWA**, **System Doctor** (11-point diagnostic sweep including `sister_coexistence`), and **Settings & Tools** (with `#rr-coexistence-banner` live peer status pills `HOUSEKEEPING :5178`, `SHADOWLIBRARY :5179`, `GREENROOM :8420`, `.hklock` counter, 1-click preset alignment, `#set-write-hash-sidecars`, `#set-auto-align-sisters`, and `#set-process-priority`), paired with native HTML `<dialog closedby="any">` modals for `Ctrl+K` Omni-Search, `?` Keyboard Shortcuts, Confirmed `Stop All`, and `DrivesTableModal`.
- **Universal Execution, Auto-Promote & Emergency Controls:** Top-bar confirmed **`🛑 Stop All`** emergency kill-switch (plus terminal split `⏹ Stop Current` / `⏹ Stop All`), **`⏭ Queue Next`** job prioritization, **`⏸ Pause / ❄ Suspend`** (`NtSuspendProcess` / `NtResumeProcess` child process freeze/resume), queue-header **`🧹 Clear & Reload Staging`** (with rotatable 5-generation `.staging` quarantine), and startup-hydrated + 30s background-swept **Auto-Promote**.
- **`<Edition>` Subfolder Isolation, Unified `Extras\` & 4-Pillar Sister Coexistence:** Every Movie (`Movies\<Title> (<Year>)\<Edition>\`) and TV Episode (`TV Shows\<Show> (<Year>)\Season XX\<Show> (<Year>) - SxxExx\<Edition>\`) stages and promotes into a dedicated `<Edition>` subfolder (`BR`, `DVD`, `DVD Widescreen`, `UHD`) so unprefixed 8-role `.srt` sidecars (`Master.srt`, `Regular.srt`) never collide across editions (`Keep Both`), while `Replace` purges the superseded edition and prunes empty old `<Edition>` subfolders. All bonus tracks route into a unified `Extras\` folder, and promotions coordinate with Housekeeping via `.redroom_<pid>.hklock` / `.housekeeping_<pid>.hklock` locks, bidirectional `<File>.mkv.hash` CRC32 sidecars, `<MediaLibraryRoot>\.coexistence.json`, and `schemaVersion: 2` `suite.manifest.json` / `mother.manifest.json`.

---

## 5. Project Navigation & Living Docs

- [**`FEATURES.md` (Living Feature Map)**](file:///D:/Projects/Personal/Redroom/FEATURES.md): Comprehensive functional inventory, entry points, verification test suites, and config keys.
- [**`ROADMAP.md` (5-Part Strategic Horizon)**](file:///D:/Projects/Personal/Redroom/ROADMAP.md): North Star goal, completed `v0.1.23-hf.1` (`0.1.x` Universal SemVer) milestone, active `v0.1.24` / `v1.0.0 GA` horizon, and `v1.1 -> ... -> v2.0` trajectory.
- [**`CHANGELOG.md` (Technical Version Ledger)**](file:///D:/Projects/Personal/Redroom/CHANGELOG.md): Technical build ledger across all versions, hotfixes, and release candidates.
- [**Active Development Plans (`Dev\docs\plans\`)**](file:///D:/Projects/Personal/Redroom/Dev/docs/plans/): Phased blueprints from `@pland` (including completed [`0.1.23.2026-11-11.md`](file:///D:/Projects/Personal/Redroom/Dev/docs/plans/0.1.23.2026-11-11.md), [`0.1.22.2026-11-08.md`](file:///D:/Projects/Personal/Redroom/Dev/docs/plans/0.1.22.2026-11-08.md), [`v1.0.0-rc.21.2026-11-07.md`](file:///D:/Projects/Personal/Redroom/Dev/docs/plans/v1.0.0-rc.21.2026-11-07.md), and [`v1.1.0.2026-11-01.md`](file:///D:/Projects/Personal/Redroom/Dev/docs/plans/v1.1.0.2026-11-01.md)).
- [**Diagnostic Audit Reports (`Dev\docs\reports\`)**](file:///D:/Projects/Personal/Redroom/Dev/docs/reports/): Empirical verification and defect reports from `@inspecter`.

### 📘 Manuals (`Dev\docs\`)
- [**`ARCHITECTURE.md` (Architecture & Engineering Manual)**](file:///D:/Projects/Personal/Redroom/Dev/docs/ARCHITECTURE.md): System context, runtime threading model, C#/.NET 8 + Python module dependency graph, end-to-end pipeline data flow, complete file/symbol lookup registry (`<= 400 LOC` audit status), atomic JSON persistence stores, resilience engineering, security model, testing map, ADRs, and extension playbooks.
- [**`USER_GUIDE.md` (End-User Manual)**](file:///D:/Projects/Personal/Redroom/Dev/docs/USER_GUIDE.md): Complete guide to installing/upgrading/uninstalling Redroom, first-run onboarding, screen-by-screen tour of all 7 workspace tabs and 8 modal dialogs, `<Edition>` subfolder, `Extras\`, TheTVDB (Aired) alignment, and multi-part (`merge` vs. `keep_ptx`) workflows, tray/notifications/scheduling, troubleshooting, and glossary.
- [**`OPERATIONS.md` (Operations Runbook)**](file:///D:/Projects/Personal/Redroom/Dev/docs/OPERATIONS.md): Canonical `D:\Programs\Redroom\` vs. `D:\Projects\Personal\Redroom\` topology, `Redroom.exe` / CLI / installer flags & environment variables, `config.json` reference, ports (`:5180`, `:8580`), `.hklock` & `.mkv.hash` coexistence locks, `Foundation` SDK (`v0.4.1-hf.1`) pins, logs/crashes/System Doctor, backup/restore, build/deploy/rollback runbook, isolated test recipe, and empirical incident playbooks.
- [**`INTERFACES.md` (Interfaces, API & Schema Reference)**](file:///D:/Projects/Personal/Redroom/Dev/docs/INTERFACES.md): 6-tier authentication model, all 56 Starlette REST routes (`/api/v1/*` & `/api/*` incl. `/api/v1/system/dependencies`, `/api/v1/media/multipart/*`, `/api/v1/staging/multipart/*`, & `/api/v1/coexistence/*`), `/api/v1/events` SSE hub events, 20-tool Antigravity AI & Tier 4 Forensic Sandbox tool schemas, 13 Typer CLI subcommands, file/sidecar contracts (`.staged_meta.json`, `promoted_integrity.json`, `.mkv.hash`, `.hklock`, `.coexistence.json`), and sister-app coexistence notes.
