# Redroom v1.0.0-rc.14-nightly.1 — Operations Manual & Architecture Reference

Redroom is a local-first, autonomous media processing background daemon, **Sister-App Web Dashboard & Remote Mobile PWA (`0.0.0.0:5180`)**, Win32 system tray service, and CLI engine on Windows. It performs container probing, Fast-Path metadata/runtime verification, redundant `B1` Play-All detection, single-pass multi-track VobSub/PGS demuxing, Google Lens composite & Tesseract 5.5.0 bitmap OCR, local `faster-whisper` ASR fallback (`CUDA -> CPU int8`), progressive dialogue-to-synopsis matching, cross-season/multi-show local search, lossless mid-file compilation splitting & cross-file `pt1 + pt2` stitching, working-UID hardlink staging, built-in web & on-device media/subtitle previewing, multi-library duplicate master & edition collision detection, and transactional CRC32-verified Plex/Jellyfin library promotion locally—escalating to **Antigravity AI** (`localharness.exe`) with full multimodal & folder-level parity when confidence falls below the user's configured threshold.

---

## 1. 5-Step Pipeline Architecture & Lifecycle

```
[Raw MakeMKV / HandBrake Rips] (D:\Media\Rips)
           │
           ▼
[Dual-Check Watcher / Batch Scanner]
  ├── Auto Watcher always starts OFF on GUI launch (session-only opt-in)
  ├── 30s File Size Stability + Win32 CreateFileW Reader-Safe Writer Lock Check
  └── _in_progress & _completed_sources NTFS Hardlink Feedback Loop Guard
           │
           ▼
[Step 1/5: Prober & Stream Classifier] ──► mkvmerge -J / ffprobe (Duration, Video, Audio, Subtitles, Chapters)
           │
           ├─► [Step 1.5/5: Fast-Path Matcher] (Default when Deep Scan is OFF)
           │     └── Properly named Movie (±15% / ±12m runtime) or explicit SxxExx / titled TV Episode (±20% / ±5m)
           │         locks at >=95–99% immediately in <0.3s and skips straight to Step 3/4!
           │
           ▼ (When Fast-Path does not apply or Deep Scan is ON)
[Step 2/5: Pre-Match Dialogue Identification] (`[Step 2/5 • ID Dialogue]`)
  ├── Prioritizes Master.srt -> Regular.srt -> Auto.srt -> Translation.srt on NVMe Scratch
  ├── Bitmap OCR via 25-frame Google Lens CLI composite sheets -> SubtitleEdit Tesseract 5.5.0 fallback
  ├── Optional single-pass faster-whisper ASR fallback when no usable embedded subtitles exist
  └── Caches pre-extracted SRT (`preextracted_tracks`) so Step 4 NEVER re-demuxes or double-OCRs the track
           │
           ▼
[Step 3/5: Multi-Signal Progressive Matcher & Escalation Gate]
  ├── Scores Runtime + Title + Disc Sequence + Expanding Dialogue Windows (opening -> middle -> climax)
  ├── Records full `ConfidenceBreakdown` & emits live `[3/5] Match resolved` preview to GUI Queue row
  ├── Zero-token local cross-season & multi-show franchise fallback via disk-cached TMDB synopses
  └── If < Threshold (80%–98%, default 98%): Token-Preserving 4-Tier Antigravity AI Escalation (`--ai-mode tiered|tier4|micro|manual`)
        ├── Tier 1: ~400-tok Micro-Brief (halts immediately if >= threshold or `--ai-mode micro`)
        ├── Tier 2: Multi-track Full-SRT/time-window search + Container/Chapters + Disc Folder Topology + Live TMDB & DVD Episode Groups (<=25k tok)
        ├── Tier 3: Multimodal Vision Frame OCR + Targeted Audio ASR + Web Search + Subagents + 5-Topology Split/Stitch/Featurette Solver (<=90k tok; 120k tok for `🧠 Solve Folder with AI`)
        └── Tier 4 (Optional `🔬 Auto Tier 4` toggle OR 1-click manual `🔬 Tier 4 Deep Scan` / `🔬 Tier 4 Uncapped`):
              Uncapped Sandboxed Deep Forensics — pre-initializes an isolated forensic sandbox (`scratch_dir\ai_forensic_sandbox_*`) before launch,
              zero token/tool/wall-clock caps (`budget=None`, `timeout_sec=None`, 80k `CompactionConfig`), 20 tools (12 forensic probes + 8 sandbox
              file CRUD, multimodal image OCR, `sys.addaudithook`-guarded Python script runner, and `run_registered_media_tool` pathed media toolchain
              with read-only `@TARGET_MKV`/`@SIBLING:*` inputs & sandbox-confined outputs; OS shells blocked) + `invoke_subagent` (`depth=3`) until >= threshold!
           │
           ▼
[Step 4/5: Working-UID Staging, Sidecar Subtitle Suite & Hybrid Splitting]
  ├── Writes `.in_progress.lock` (live PID guard) & hardlinks MKV into `.staging\... [work-{uid}]`
  ├── `[Step 4/5 • Sidecar <Role>]` Subtitle Suite (`full` | `primary` | `off`):
  │     └── Single-pass `batch_demux_tracks()` extracts 2+ unextracted tracks in ONE sequential mkvextract pass
  └── `[Step 4/5 • Episode Split]` Keyframe-synchronized hybrid compilation splitting & gated dual-routing
           │
           ▼
[Step 5/5: Metadata Finalization & Transactional CRC32 Canonical Promotion] (`D:\Media\Processed\`)
  ├── Writes `.staged_meta.json`, evaluates `LibraryMasterIndex` across all `media_libraries`, and removes `.in_progress.lock`
  ├── Built-In Web Media Viewer (`ffmpeg` fMP4 + seek-synced WebVTT) & 1-Click Device Player Launch (VLC Auto-Subs)
  └── Two-phase `.redroom-<pid>.part` + `os.fsync()` + Matroska EBML & streaming CRC32 verification (`promoted_integrity.json`),
      multi-edition coexistence (`Keep Both`) or atomic replacement (`Replace` purging superseded MKV + `.mp4` transcode + stale `.srt`),
      automatic retry/self-healing from canonical `source_path` on drops/corruption, fail-closed rollback, `[work-{uid}]` stripping,
      `.staging` parent pruning, and optional raw source auto-purge
```

---

## 2. Canonical Subtitle Suite Specification (`v1.0.0-rc.2`)

Redroom strictly enforces **Canonical Root Role Naming** and **On-Disc Provenance** inside staged and promoted folders:

| Canonical Filename | Provenance & Functional Role | Classification & Verification Criteria |
| :--- | :--- | :--- |
| `Master.srt` | **On-Disc Verified SDH Only** | Sourced strictly from optical bitmap tracks (`PGS` / `HDMV` / `VobSub`) passing `verify_sdh_compliance()` (valid timecodes, event density, runtime coverage, and SDH sound/speaker cues). Reclassified to `Regular.srt` if non-SDH. |
| `Regular.srt` | **Clean Dialogue-Only (Non-SDH)** | Sourced from a dedicated non-SDH English disc track, or automatically generated from `Master.srt` via `generate_regular_from_sdh()` (stripping sound/music tags while preserving spoken dialogue and speaker attribution). |
| `Auto.srt` | **Non-Disc Text / Whisper ASR** | Strictly reserved for non-disc embedded text tracks (`SubRip`, `ASS/SSA`, `WebVTT`) or local `faster-whisper` ASR transcriptions; never promoted to `Master.srt`. |
| `Translation.srt` | **Foreign-Audio English Translation** | English translation of pre-dubbed foreign dialogue or signs/songs (including plain non-SDH English tracks on foreign-primary-audio anime/films). |
| `Forced.srt` | **Forced Foreign Segments** | Flagged `forced` or selective foreign/alien dialogue track on English-audio media. |
| `Commentary.srt` | **Audio Commentary** | Track titled Commentary, Director, Cast, or Producer commentary. |
| `JPN.srt` | **Japanese Native Reference** | Japanese language subtitle stream (`ja` / `jpn`). |
| `Extra.srt` | **Supplemental / Overflow** | Additional bonus, trivia, or overflow disc subtitle track. |

> [!IMPORTANT]
> Redroom writes only canonical root sidecar filenames (`Master.srt`, `Regular.srt`, `Auto.srt`, etc.) inside each movie or episode folder. Legacy compound filenames can be mirrored independently via [`scripts/sync-subtitles.bat`](scripts/sync-subtitles.bat).

---

## 3. Performance, Watchdog & Safety Safeguards

1. **Post-Spawn Win32 I/O Priority Enforcement (`config.py`):**
   - MKVToolNix binaries (`mkvextract.exe`, `mkvmerge.exe`) internally reset their own priority to `BELOW_NORMAL_PRIORITY_CLASS (0x4000)` shortly after launch. `RedroomConfig.run_cmd()` actively re-applies the configured Win32 priority (`Normal`, `High`, or `Background`) post-spawn and during watchdog ticks via `enforce_process_priority()`, preventing background backup tools from starving Blu-ray demux reads.
2. **Activity-Based Liveness Watchdog & EMA-Smoothed Telemetry (`config.py`, `subtitles.py`):**
   - Monitors stdout/stderr activity, watched output file growth, and 64-bit safe Win32 `GetProcessIoCounters` (`ReadTransferCount` + `WriteTransferCount`), computing EMA-smoothed `MB/s` throughput, single-percentage progress, and `waiting on disk I/O...` contention detection.
3. **Subprocess Lifecycle Registry & Active-Job Cleanup Protection (`config.py`, `pipeline.py`):**
   - `🛑 Stop All` (`/api/v1/engine/stop_all`), `Cancel Scan`, stopping `Auto Watcher`, or closing the GUI invokes `terminate_active_subprocesses()` to clean up child `Popen` processes immediately.
   - `🧹 Clear & Reload Staging` (`/api/v1/staging/force_clear`) stops active jobs and wipes `.staging` folders while enforcing a fail-closed boundary check that guarantees raw source MKV rips are 100% preserved.
   - Active `[work-*]` staging folders carry `.in_progress.lock` (checked via `is_pid_alive()`), and active PID/thread-scoped scratch files are registered via `register_active_scratch()` so **Clean Temp Files** (`max_age_hours=0`) never touches active jobs.

---

## 4. Command Line Interface (CLI) Reference

Entrypoint: `python -m redroom` (or `python -m redroom.ui.cli`).

### Global Flags & Sandbox Environment Variables
- `--version`, `-V`: Print `Redroom v1.0.0-rc.14-nightly.1` and exit.
- `--data-dir <PATH>` (or `REDROOM_DATA_DIR` / `DATA_DIR` / `APP_HOME`): Roots all working folders (`rips`, `rips\.staging`, `processed`, `scratch`, `cache`, `config.json`, `logs`) inside `<PATH>` with **fail-closed containment** (aborts immediately if any configured path attempts to escape outside allowed sandbox roots).
- `--config <PATH>` (or `REDROOM_CONFIG_FILE` / `CONFIG_FILE`): Explicit `config.json` path override.
- `--log-dir <PATH>` (or `REDROOM_LOG_DIR` / `LOG_DIR`): Explicit directory for `redroom.log` and daily rotated logs.
- `--test-mode` (or `REDROOM_TEST_MODE=1`): Enables test/sandbox guardrails and suppresses Windows Start Menu / Startup folder mutations.
- `--headless` (or `REDROOM_HEADLESS=1`): Suppresses Win32 system tray icon creation and browser window auto-launch.

### `serve`
Runs the Redroom Starlette/Uvicorn Web Dashboard & REST/SSE API server (`0.0.0.0:5180` by default) with Win32 System Tray icon. Auto Watcher **always starts OFF** on launch.
```powershell
python -m redroom serve [--host 0.0.0.0] [--port 5180] [--foreground|--daemon] [--open|--no-open] [--tray|--no-tray] [--dry-run]
```

### `open` (or `gui`)
Ensures the background Redroom daemon is running on `:5180` and opens a native chromeless Edge/Chrome `--app=http://127.0.0.1:5180` desktop window. Closing the window frees 100% of browser UI RAM while the background daemon + Win32 tray continue running.
```powershell
python -m redroom open [--port 5180] [--browser|--app] [--tray|--no-tray]
```

### `status`, `stop`, `restart`
Inspects or manages the background Redroom Web Engine daemon (using port-isolated PID tracking when custom ports are specified).
```powershell
python -m redroom status [--port 5180]
python -m redroom stop [--port 5180]
python -m redroom restart [--port 5180] [--tray|--no-tray] [--open|--no-open]
```

### `scan`
Lists unparsed MKV rip candidates in the source directory.
```powershell
python -m redroom scan [--source/-s <PATH>] [--scratch/-w <NVME_PATH>] [--threshold/-t <FLOAT>]
```

### `stage`
Probes, matches (Fast-Path or Deep Scan), extracts sidecar subtitles, stages hardlinked `[work-{uid}]` folders, and runs batch Antigravity disambiguation for items below threshold.
```powershell
python -m redroom stage [OPTIONS]
```
- `--source`, `-s <PATH>`: Source rip folder (loaded from `config.json` or `<DATA_DIR>\rips`).
- `--scratch`, `-w <PATH>`: High-speed NVMe scratch folder (loaded from `config.json` or `<DATA_DIR>\scratch`).
- `--threshold`, `-t <FLOAT>`: Confidence threshold (`50`–`99` or `0.50`–`0.99`, persisted).
- `--subtitles <full|primary|off>` / `--no-subtitles`: Step 4 sidecar subtitle mode.
- `--ai-mode <tiered|tier4|micro|manual>`: Token-preserving Antigravity AI escalation mode (`tiered` = Tier 1 -> Tier 2 -> Tier 3, plus Tier 4 if `--tier4-auto` is ON; `tier4` = always allow uncapped Tier 4 escalation; `micro` = frugal Tier 1 only; `manual` = Web Dashboard manual AI buttons only).
- `--tier4-auto` / `--no-tier4-auto`: Optional automatic escalation of `< threshold` holdouts into Uncapped Tier 4 Sandboxed Deep Forensics until they meet or exceed threshold.
- `--deep-scan` / `--fast-match`: Force Step 2 dialogue/OCR verification vs. Fast-Path matching.
- `--priority <normal|below_normal|high>`: Windows CPU & disk I/O priority class.
- `--asr-fallback` / `--no-asr-fallback`: Toggle `faster-whisper` audio transcription fallback (`CUDA -> CPU int8`).
- `--auto-split` / `--no-auto-split`: Toggle multi-episode compilation splitting.
- `--keep-source` / `--delete-source`: Preserve or delete raw source MKVs upon promotion.
- `--auto-promote`: Automatically promote verified items immediately after staging.
- `--clean`: Purge all scratch files (`0h` max-age) and unlocked orphan staging folders before starting.
- `--dry-run`: Preview candidate MKV files and parsed title/year hints without writing to disk or `.staging`.

### `promote`
Atomically promotes staged items into `Processed` with two-phase `.part` + `os.fsync()` + streaming CRC32 verification, strips `[work-{uid}]` tags, safely versions collisions, and cleans up empty `.staging` folders.
```powershell
python -m redroom promote [--all] [--force/-f] [--keep-source|--delete-source] [--dry-run]
```

### `watch`
Starts the standalone CLI dual-check background watcher daemon with startup backlog scan (filtering strictly to `.mkv` files and seeding already-staged items so finished work is never re-matched).
```powershell
python -m redroom watch [--source/-s <PATH>] [--scratch/-w <PATH>] [--threshold/-t <FLOAT>] [--subtitles <MODE>] [--no-subtitles] [--ai-mode <MODE>] [--tier4-auto|--no-tier4-auto] [--deep-scan|--fast-match] [--priority <LEVEL>] [--asr-fallback|--no-asr-fallback] [--auto-split|--no-auto-split] [--keep-source|--delete-source] [--auto-promote] [--dry-run]
```

### `split`
Losslessly splits a compilation MKV at specified chapter numbers.
```powershell
python -m redroom split <FILE> --chapters/-c "4,8,12" [--output/-o <DIR>] [--scratch/-w <PATH>]
```

### `clean`
Purges leftover scratch files and unlocked orphaned `[work-*]` staging folders without `.staged_meta.json`.
```powershell
python -m redroom clean [--max-age-hours 0] [--dry-run]
```

### `install-shortcuts`
Creates or refreshes Windows Start Menu `.lnk` shortcuts targeting `Launch.bat` and bound to `redroom.ico`.
```powershell
python -m redroom install-shortcuts
```

---

## 5. Sister-App Web Dashboard & Remote Mobile PWA (`:5180`)

Launch via [`Launch.bat`](Launch.bat), [`scripts/interactive/manage-server.bat`](scripts/interactive/manage-server.bat), the **Redroom Media Engine** Start Menu shortcut, or `python -m redroom open`. For single-EXE Windows Setup & Uninstaller packaging, see [`docs/installer.md`](docs/installer.md).

- **Sister-App Top Command Bar + 5 Horizontal Tabs + Live Terminal Drawer:**
  - Matches **Housekeeping (`:5178`)** and **ShadowLibrary (`:5179`)** with a **Redroom Crimson / Darkroom Ruby** accent (`#dc2626` light / `#f43f5e` dark), Sister-App quick-switch pills (`🧹 Housekeeping :5178`, `🟣 ShadowLibrary :5179`, `🟢 Greenroom :8420`), clickable **AI Engine Status Pill**, live non-blocking Drive Free-Space telemetry pills, UI density selector (`Compact`, `Comfortable`, `Touch`), color-scheme toggle, and global ``Ctrl+` `` collapsible SSE Live Engine Terminal Drawer.
  - **5 Tabs**: **Dashboard & Queue**, **Match Inspector & Override**, **Promoted Library**, **Remote & PWA**, and **Settings & Tools**.
- **Queue Header AI Actions, Built-In Media/Subtitle Viewer & Manual Match Override:**
  - Sticky headers on desktop and `@container (width < 760px)` stacked mobile cards with explicit step badges (`🔍 [Step 2/5 • ID Dialogue]` vs. `💬 [Step 4/5 • Sidecar Master.srt]`), **🧠 Solve Folder with AI** (Tier 3) and **🔬 Tier 4 Deep Scan** (Uncapped Sandboxed Tier 4) batch solvers that skip already-verified `>= threshold` items (`0` wasted tokens), **▶ Watch / Verify** built-in `ffmpeg` fMP4 + WebVTT subtitle viewer & 1-click local/mobile VLC launcher, and 1-click **Manual Match Override** TMDB search & restaging (`100% Verified`).
- **Promoted Library CRC32 Ledger & Tier 4 Pathed Toolchain Management:**
  - **Promoted Library** displays the persistent `promoted_integrity.json` audit ledger (hex `CRC32`, file size, attempt/self-heal badges, **▶ Watch**, and on-demand **🛡️ Re-Verify CRC32**).
  - **Settings & Tools** exposes API/AI credentials (`🧪 Test AI Connection`), runtime tolerances, tool health diagnostics, and the **🔬 Tier 4 Sandboxed Forensic Toolchain & Pathed Binaries** registry (`ffmpeg`, `ffprobe`, `mkvmerge`, `mkvextract`, `mkvinfo`, `subtitle_edit`, `chrome_lens_cli`, `tesseract`, `mediainfo`, `python`, plus custom allowlisted media binaries).
- **Tiered Remote Auth, QR Codes, Tailscale HTTPS & Installable PWA:**
  - Auto-trusts direct `127.0.0.1`/`::1` loopback, supports optional `Tailscale-User-Login` identity headers, PBKDF2-SHA256 (`100,000` iter) Admin PIN/Password with 30-day HMAC `rr_session` cookies, and `Bearer` / `X-Redroom-Token` API tokens, plus pure-Python offline SVG QR codes, 1-click Tailscale Serve HTTPS (`:8580`), and Dual-Mode Local + Remote Server Folder Picker.
- **Session-Safe Lifecycle:**
  - **Auto Watcher** and **Auto Tier 4 (Uncapped)** both start **OFF** by default; closing the chromeless `--app=` window leaves the background daemon + pure Win32 `ctypes` System Tray running at `0 MB` browser RAM until shut down via tray or **⏻ Shut Down Redroom Engine**.

---

## 6. `v1.1.0` Roadmap — Unified Ecosystem AI Architecture

Planned for **`v1.1.0`** (post-`1.0.0` GA stabilization):
- Rebuild Redroom's AI verification layer to match the **Greenroom**, **Housekeeping**, and **ShadowLibrary** architecture—exposing a first-class MCP / companion-server & Roundtable handoff surface (e.g., `get_unverified_staging_queue`, `inspect_staged_transcript`, `resolve_staged_match`, `split_staged_compilation`) alongside shared ecosystem credentials/telemetry rather than isolated per-app subprocess bridges.
