# Redroom Media Engine — User Guide

- **Application:** Redroom Media Engine (`v0.1.23-hf.1`)
- **Default Web Dashboard URL:** `http://127.0.0.1:5180` (Tailscale HTTPS PWA: `https://<machine>.<tailnet>.ts.net:8580`)
- **Canonical Install Directory:** `D:\Programs\Redroom\` (Default User-Scope Fallback: `%LOCALAPPDATA%\Programs\Redroom`)

---

## 1. What It Is & Who It's For

**Redroom Media Engine** is your local-first, autonomous optical disc rip (`MKV`) processing, episode/movie matching, 8-role subtitle suite generator, and lossless compilation-splitting studio.

When you rip DVDs, Blu-rays, or 4K UHD discs with MakeMKV, raw disc tracks often come out with generic names (`title_t00.mkv`, `DISC 1-B1.mkv`), scrambled episode orderings, combined multi-episode "Play All" playlists, or bitmap subtitles (`PGS` / `VobSub`) that require optical character recognition (OCR). Redroom automates the entire post-rip workflow without ever modifying or risking your raw source rips until you are ready to promote them:

- **Zero-Copy Staging:** Creates instant NTFS hardlinks inside `<Source>\.staging\` so a 40 GB Blu-ray rip stages in milliseconds using `0 bytes` of extra disk space.
- **8-Role Plex Subtitle Suite, Google Lens Circuit Breaker & Fail-Closed Dual Delivery:** Demuxes embedded subtitle tracks in a single pass, runs parallel Google Lens AI + Tesseract OCR on bitmap subtitles (automatically tripping a 10-minute Google Lens circuit breaker to fall back in `<3s` to SubtitleEdit Tesseract OCR if Google Lens CLI crashes or fails consecutive initial sheets, or local `faster-whisper` speech-to-text when subtitles are missing), generates clean `Master.srt` (SDH), `Regular.srt` (hearing-impaired cues stripped), `Forced.srt`, `Translation.srt`, `JPN.srt`, `Commentary.srt`, `Extra.srt`, and `Auto.srt` sidecars, and non-destructively injects UTF-8 `.srt` role tracks into `.mkv` containers (`both` | `sidecar_only` | `inject_only`) while preserving 100% of original optical `PGS`/`VobSub` streams, skipping duplicate promotion remuxing when tracks are already up to date, and failing closed under `inject_only` by preserving external `.srt` sidecars if MKV track muxing cannot succeed.
- **Multi-Signal Matching, Canonical TheTVDB (Aired) Alignment & 4-Tier Antigravity AI:** Combines filename tokens, container runtime, chapter structure, and spoken dialogue correlation against TMDB, automatically aligns TV episode orderings to **TheTVDB (Aired)** (including inline holiday specials -> `Season 00`, 2/3-part combined episodes, and 4-digit Year-Seasons like `S1978E02`), and escalates ambiguous tracks through a 4-tier Antigravity AI engine (including an isolated Tier 4 Forensic Sandbox that reads on-screen title cards, MakeMKV `.mpls` playlists, and commentary tracks).
- **CRC32-Verified Promotion, Configurable Multi-Part Handling (`merge` vs. `keep_ptx`), `<Edition>` Subfolder Hierarchy & 4-Pillar Sister-App Coexistence:** Transfers verified items into your canonical `Movies` and `TV Shows` libraries (`Processed` and NAS drives) inside dedicated `<Edition>` subfolders (`Movies\<Title> (<Year>)\<Edition>\` and `TV Shows\<Show> (<Year>)\Season XX\<Show> (<Year>) - SxxExx\<Edition>\`, plus a single unified `Extras\` subfolder), losslessly stitches multi-part `pt1 + pt2` episodes or preserves terminal `* - * ptX.mkv` files (with resolution-rung sidecar projection bypassing `subfix.bat`), deduplicates cross-slot re-promotions, verifies EBML headers and IEEE 802.3 CRC32 checksums, coordinates with Housekeeping via `.redroom_<pid>.hklock` sentinels and `<File>.mkv.hash` CRC32 sidecars, and lets you **Keep Both (`{edition-DVD}` / `{edition-BR}`)** in isolated `<Edition>` subfolders or **Replace** (automatically pruning empty superseded `<Edition>` subfolders).

---

## 2. Install, Upgrade & Uninstall

Redroom ships as a single-file, Authenticode-signed Windows x64 setup executable (`Redroom-Setup-v0.1.23-win-x64.exe`).

### 2.1 Interactive Dark WinForms Setup Wizard
1. Double-click `Redroom-Setup-v0.1.23-win-x64.exe`.
2. The **Redroom Media Engine — Setup Wizard** automatically detects whether the target directory (`D:\Programs\Redroom` or `%LOCALAPPDATA%\Programs\Redroom`) is a **FRESH INSTALL** or an **EXISTING INSTALL**.
3. Choose your desired options:
   - **Upgrade Existing Install / Repair Files / Uninstall** (shown when an existing installation is detected).
   - **Create Start Menu shortcut (Redroom Media Engine)** (checked by default).
   - **Start Redroom tray daemon automatically with Windows** (optional login autostart).
   - **Launch Redroom after setup completes** (checked by default).
   - Click **[>] Show Details** at any time to expand the live timestamped installation log drawer.
4. Click **Install Now** (or **Upgrade Now**). On upgrades, the installer automatically stops any running Redroom daemon, creates a rollback snapshot (`backups\pre-upgrade-v<prev>-<timestamp>.zip`), preserves all user state (`data\config.json`, `data\cache\`, `logs\`), extracts and verifies the embedded SHA-256 payload, and writes `app\.install_manifest.json`.

### 2.2 Silent / Unattended CLI Setup, Verification & Uninstallation
You can also run the installer from PowerShell or Command Prompt for silent unattended deployments:

```powershell
# Verify embedded payload SHA-256 integrity without writing to disk
.\Redroom-Setup-v0.1.23-hf.1-win-x64.exe --verify

# Silent install or in-place upgrade to canonical D:\Programs\Redroom
.\Redroom-Setup-v0.1.23-hf.1-win-x64.exe --silent --install-dir "D:\Programs\Redroom"

# Dry-run preview (validates payload and prints planned action without touching disk)
.\Redroom-Setup-v0.1.23-hf.1-win-x64.exe --dry-run --install-dir "D:\Programs\Redroom"

# Uninstall binaries & shortcuts while preserving data\config.json, cache\, and logs\
D:\Programs\Redroom\app\Redroom-Uninstall.exe --uninstall --silent --install-dir "D:\Programs\Redroom"

# Full uninstall including all user configuration, caches, logs, and backups
D:\Programs\Redroom\app\Redroom-Uninstall.exe --uninstall --purge-data --silent --install-dir "D:\Programs\Redroom"
```

---

## 3. First-Run Setup / Onboarding

1. **Launch Redroom:** Double-click `D:\Programs\Redroom\Redroom.exe` or open **Redroom Media Engine** from the Windows Start Menu. Redroom starts its background tray daemon on `http://127.0.0.1:5180` and opens a chromeless desktop app window.
2. **Set Your Three Core Pipeline Directories (`Dashboard & Queue` tab):**
   - **Source (Rips):** Where MakeMKV writes your raw `.mkv` disc rips (e.g., `D:\Media\Rips`).
   - **Destination (Processed):** Your primary output media library (e.g., `D:\Media\Processed`).
   - **Scratch / NVMe Working Dir:** A fast SSD/NVMe folder for temporary OCR sheets, WAV audio slices, and MKV split segments (e.g., `F:\Scratch\Redroom`).
   - Click **Browse** (native Windows folder dialog on localhost) or the **🖧** button (built-in remote server directory picker) next to any path field.
3. **Configure API Keys & Multi-Drive Libraries (`Settings & Tools` tab -> `Alt+7`):**
   - **TMDB API Key:** Enter your TMDB v3 API key so Redroom can query movie metadata, TV seasons, Season 0 Specials, and DVD Episode Groups.
   - **Gemini API Key:** Paste your Gemini API key (and click **🧪 Test AI Connection**) to unlock the 4-tier Antigravity AI engine (`localharness.exe`) for ambiguous tracks and folder solving.
   - **Multi-Library Master Directories:** List any additional NAS or external archive drives (`V:\Media`, `W:\Media`, `X:\Media`, `Z:\Media`, one path per line) so Redroom detects duplicate movies/episodes across your entire collection before promoting.
   - Click **💾 Save Engine Settings** (or press `Ctrl+S`).

---

## 4. Screen-by-Screen Tour

Redroom's interface is organized into a locked **`100dvh` Application Shell** with a **Slim `56px` Top Command Bar**, a collapsible **Left Sidebar Navigation Rail (`Ctrl+B` / `Alt+1` through `Alt+7`)**, a **Mobile Responsive Bottom Navigation Bar (`.rr-bottom-nav` at `<= 820px` width or `<= 480px` height)**, **7 Workspace Tabs**, **8 Native Modal Dialogs**, and a **Single Docked Resizable Bottom Terminal (`#terminal-drawer`)**.

### 4.1 Top Command Bar, Left Sidebar Rail & Docked Bottom Terminal
- **Breadcrumb & Status Pills (Top Left):** Displays the active `Redroom / <Active Tab>` breadcrumb, build badge (`v0.1.23-hf.1`), real-time SSE connection indicator (`LIVE`), and the clickable **AI Status Pill** (`✅ Antigravity SDK Ready` or `⚠️ AI Key Needed`), all enhanced with 2-line **Styled Tooltips** (`250ms` hover delay).
- **Global Mode Toggles & Inline Appearance Selectors:**
  - **Auto Watcher:** Monitors your `Source (Rips)` folder for newly ripped `.mkv` files (always starts **OFF** on launch for safety).
  - **Auto-Promote:** Hands-free mode that automatically promotes items whose confidence meets or exceeds your threshold.
  - **🧪 Dry Run:** Simulates scanning, matching, and promotion without writing to your `Destination (Processed)` library.
  - **Inline Density & Theme Quick-Selectors:** Switch between `Compact`, `Comfort`, and `Touch` density or `Auto`, `Dark`, and `Light` theme directly in the top bar.
- **Global Action Buttons:**
  - **▶ Scan & Stage** / **⏹ Cancel:** Starts or cancels an active Source directory scan.
  - **⏸ Pause Procs / ▶ Resume Procs:** Freezes or resumes active child media subprocesses (`ffmpeg`, `mkvextract`, `mkvmerge`, `SubtitleEdit`) in place using Windows `NtSuspendProcess` / `NtResumeProcess`.
  - **🛑 Stop All (Confirmed):** Opens a confirmation modal (`#confirm-action-dialog`) before halting all scans, AI consultations, folder watching, and child subprocesses.
  - **✅ Promote Verified (N):** Batch-promotes all verified items currently meeting your confidence threshold.
  - **🔍 Ctrl+K**, **?**, **📲 App**, **`>_`:** Opens Omni-Search, Keyboard Shortcuts Reference, PWA Install Help, or the Docked Bottom Terminal (`Ctrl+\``).
- **Vault Drives ▾ Footer & `DrivesTableModal` (Bottom of Left Sidebar):** Displays per-drive visual capacity bars (`usedPct%`, `healthy`/`warning`/`critical` colors) and a `↻` refresh button; clicking **Vault Drives ▾** opens the interactive **Drives Table Modal (`#drives-table-dialog`)** showing `Drive Root`, `Label`, `Free Space`, `Total Capacity`, `Free %`, `Status`, and `Library Role`.
- **Single Docked Resizable Bottom Terminal (`#terminal-drawer`):** Docked below `.rr-main` with `S` (`25%`), `M` (`40%`), and `L` (`60%`) height buttons, double-click resize handle reset to `M`, `ResizeObserver` bottom auto-scroll latch, a collapsible **`⚙ Filters`** toolbar (`Verbosity: Quiet/Normal/Verbose/Trace`, `History: 100/250/500/1000`, text search, `Wrap lines`, `Auto-scroll`), and split **`⏹ Stop Current`** / **`⏹ Stop All`** action buttons.

### 4.2 Tab 1: Dashboard & Queue (`Alt+1`)
- **4 KPI Summary Cards:** At-a-glance counters for **Queue & Staged** (`active • queued`), **Verified Ready** (with active threshold badge), **Review Needed**, and **Host & Session** (live CPU %, RAM MB, and promoted count).
- **Pipeline Paths & Options Bar:** Configure `Source (Rips)`, `Destination (Processed)`, and `Scratch / NVMe Working Dir`, plus instant controls for:
  - **Confidence Threshold Pills:** `80%`, `85%`, `90%`, `95%`, or `98%`.
  - **Subtitles Mode:** `Full Suite`, `Primary Only`, or `Off (Skip)`.
  - **Task Priority:** Win32 CPU/I/O priority class (`High`, `Above Normal`, `Normal`, `Below Normal`, `Low / Idle`).
  - **AI Mode:** `Tiered AI (1→3)`, `Tier 4 Uncapped (Always)`, `Micro-Brief (Frugal)`, or `Manual Only`.
  - **Feature Chips:** `🔬 Auto Tier 4 (Uncapped)`, `Deep Scan`, `Whisper ASR`, `Split Multi-Ep`, `Keep Raw Rips`, and `Verify CRC32`.
- **Dual Decoupled Progress Strips:**
  - **Primary Pipeline Progress Strip:** Tracks active scanning, subtitle OCR/ASR, AI consultation, and holistic folder solving.
  - **Secondary Promotion Transfer Strip:** Appears automatically during background `Processed` / NAS transfers so multi-GB file copies never obscure scan progress.
- **Processing Queue & Staging Table:**
  - Filter pills (`All`, `Verified`, `Review Needed`, `Active / Queued`), instant text search (`Filter by title, SxxExx, or filename...`), and sortable columns (`Source / Staged Identity`, `Pipeline Status / Stage`, `Confidence & Evidence`, `Subtitle Suite`, `Actions`).
  - Toolbar actions: **🧠 Solve Folder with AI**, **🔬 Tier 4 Deep Scan**, **🔗 Stitch Parts Now** (losslessly stitches staged `pt1 + pt2` episodes on demand), **📥 CSV**, **📥 JSON**, **↻ Reload**, **🧹 Clear & Reload Staging**, and **Hide/Show Log**.
- **Inline Real-Time Engine Log:** Resizable dark terminal docked below the queue table with height presets (`Compact`, `Tall`, `Max`), log-level filter (`All Levels`, `Verified / OK`, `Warnings`, `Errors`), **📁 Open Logs**, **Copy**, and **Clear View**.

### 4.3 Tab 2: Match Inspector & Manual Override (`Alt+2`)
Select any staged item from the dropdown (or click **Inspect** on any queue row) to examine and override its match:
- **Top Inspector Action Bar:** **🎬 Preview & Subtitles** (opens the Built-In Media Viewer), **🤖 Consult Tiered AI**, **🔬 Tier 4 Uncapped**, **🚀 Promote Item**, and **🗑️ Remove**.
- **Library Collision Resolution Banner:** Appears automatically when `LibraryMasterIndex` detects that the movie or episode already exists in your `Processed` or `media_libraries` directories, offering 1-click buttons for:
  - **Keep Both (Multi-Edition Subfolder Coexistence):** Preserves the existing master in its `<Edition>` subfolder (`DVD\`, `BR\`, or `UHD\`) and promotes the new rip into its own dedicated `<Edition>` subfolder (`Movies\<Title> (<Year>)\<Edition>\` or `TV Shows\<Show> (<Year>)\Season XX\<Show> (<Year>) - SxxExx\<Edition>\`) with clean, unprefixed `Master.srt`, `Regular.srt`, and `<File>.mkv.hash` sidecars so different editions never collide.
  - **Replace Existing:** Purges the old `.mkv`, any companion `.mp4` transcode, and stale `.srt`/`.hash` sidecars, and automatically removes any emptied `<Edition>` subfolder before promoting the new rip.
  - **Skip / Remove Staged:** Discards the staged duplicate.
- **Left Column — Item Summary, Multi-Signal Confidence Breakdown & Dialogue Evidence:** Displays exact score weights (Filename, Runtime, Chapters, Dialogue Keyword/Title Hits), generated sidecar chips (`Master.srt`, `Regular.srt`, etc.), and extracted opening/middle/closing dialogue windows.
- **Right Column — Pipeline Ranked Candidates, Live TMDB Search & Direct Custom Override:**
  - Click **Apply Match (100%)** on any ranked candidate or live TMDB TV/Movie search result (supports `Season 0` Specials).
  - Expand **Direct Custom Metadata Override** to manually enter any custom `Format` (`TV Episode` / `Movie`), `Title`, `Year`, `Season #`, `Episode #`, `Episode Title`, `Source Media` (`BR`, `DVD`, `UHD`, `WEB`), and optional `Edition Tag` (or `EXTRA:<Title>` to route bonus content to the unified `Extras\` subfolder), then click **🎯 Apply Custom Match & Restage (100%)**.

### 4.4 Tab 3: Library (`Alt+3`)
- **Unified Media Library Browser & Fast `os.scandir()` Network Scanner:** Displays all `.mkv` masters across both your `Destination (Processed)` directory and all configured `Multi-Library Master Directories` (`V:\Media`, `W:\Media`, `X:\Media`, `Z:\Media`), scanning SMB/rclone mounts in `<2s` via `os.scandir()` (with lexical path matching so network shares never stall on per-file handle opens) and automatically grouping Housekeeping `.mkv` resolution rungs (`(144p).mkv`–`(2160p).mkv`, including `{edition-*}` and multi-part `ptX` stems) under their `(Original).mkv` master so `Master.srt` / `Translation.srt` sidecars attach cleanly.
- **Drive Root Filter, `Flat` vs `Grouped` View & Export:** Filter by **Library Root (`#lib-filter-root` — `All Drives / Roots` or individual drives)**, category (`All`, `Movies`, `TV Shows`), source (`All Files`, `Promoted by Redroom`, `External Library`), or search query; toggle between **`Flat Files`** and **`Grouped by Title / Series`** views; export to **📥 CSV** or **📥 JSON**; and paginate (`50`, `100`, or `250` rows per page).
- **Columns, Rung/Subtitle/Multi-Part Badges & Per-Row Actions:** Shows `Title & Path`, `Category`, `Source` (`🛡️ PROMOTED` / `📁 LIBRARY FILE`), **Transcode Rungs (`🎞️ 6 rungs`)**, **Subtitle Sidecar (`💬 Master.srt`, `Translation.srt`)**, and **Multi-Part (`🧩 pt1` / `pt2`)** pill badges, `Size`, `Integrity (CRC32)` status, `Added / Promoted` timestamp, responsive `@container (width < 600px)` mobile card rows, and row buttons to **🎬 Preview**, **🛡️ Re-Verify CRC32**, **Normalize ptX**, or **Merge Parts**.

### 4.5 Tab 4: Schedules (`Alt+4`)
- **Smart Load Guard Bar:** Toggle **🛡️ Auto-Defer on Heavy System Load**, configure the **CPU Threshold (%)** (`30%–95%`, default `65%`), and toggle **🎮 Fullscreen / D3D Game Guard** so scheduled scans automatically hold while you are gaming or encoding.
- **Manual Deferral Controls:** Click **⏸ Defer 1 Hour** or **▶ Clear Deferral** at any time.
- **Scheduled Jobs List:** Configure built-in schedules (`nightly_scan` — Source Rip Scan & Stage, `weekly_scratch_clean` — Scratch & Orphan Cleanup via `clean_scratch()`, and `daily_integrity_audit` — Non-Destructive Promoted Library EBML Header & Existence Audit via `audit_library_integrity()`) with custom cadences (`Daily`, `Weekly`, `Interval`), time of day, per-job Win32 task priority (`Low / Idle`, `Below Normal`, `Normal`), and `RunIfMissed` catch-up on startup.
- **🤝 Sister-App Coexistence Banner (`#rr-coexistence-banner`):** Displays live peer online/offline status pills (**`HOUSEKEEPING :5178`**, **`SHADOWLIBRARY :5179`**, **`GREENROOM :8420`**), active `.hklock` lock count badge (`0 LOCKS`), inline **`Auto-Align`** toggle, **`↻ Probe Peers`** refresh button, and a 1-click **⚡ Apply Recommended Coexistence Preset** button (`#rr-coexistence-apply-btn` -> `POST /api/v1/coexistence/apply-recommendations`).

### 4.6 Tab 5: Remote & PWA (`Alt+5`)
- **Network Endpoints & Camera QR Pairing:** Lists all discovered Localhost, Wi-Fi LAN, and Tailscale URLs and renders a live scannable **QR Code SVG** so you can open Redroom on your phone or tablet immediately.
- **Tailscale Serve HTTPS PWA Card:** 1-click **Enable Tailscale HTTPS** / **Disable HTTPS Route** buttons that provision an encrypted `https://*.ts.net:8580` proxy for standalone iOS Safari and Android Chrome WebAPK installation.
- **Tiered Remote Authentication Card:** Set or clear a remote **Admin PIN / Password** (issuing 30-day signed `rr_session` cookies to remote devices while keeping `127.0.0.1` auto-authenticated) and view, copy, or rotate your `X-Redroom-Token` API key.

### 4.7 Tab 6: System Doctor (`Alt+6`)
- **🩺 Run System Doctor:** Runs a **12-point diagnostic sweep** across your Python environment, `mkvmerge`, `mkvextract`, `mkvinfo`, `ffmpeg`, `ffprobe`, `SubtitleEdit`, `chrome-lens-cli`, `tesseract`, directory read/write permissions (`Source`, `Processed`, `Scratch`, `Cache`), Antigravity AI readiness, and **Sister-App Coexistence (`sister_coexistence`)** (checking active `.hklock` sentinels, `.mkv.hash` sidecar settings, and schedule window overlaps with Housekeeping).
- **📦 Backup State (.7z):** Creates an instant compressed archive (`backups\redroom-backup-v<Version>-<timestamp>.7z`) of `config.json`, `cache\promoted_integrity.json`, `cache\`, and recent logs without flashing console windows.
- **📥 Diagnostic Bundle (.zip):** Downloads a sanitized support `.zip` containing system health checks, recent logs, crash dumps, and a secret-redacted `config.redacted.json`.

### 4.8 Tab 7: Settings & Tools (`Alt+7`)
- **Toolchain & Metadata Health Diagnostics:** Displays live green/amber status badges for every external binary and API key.
- **🔬 Tier 4 Sandboxed Forensic Toolchain & Pathed Binaries:** Lists all allowlisted media binaries available to the Tier 4 AI sandbox and provides the **Register Additional Pathed Media Binary** form (`Tool Key` + `Executable Path`).
- **Interface Appearance & Density:** Switch between **Compact (High-Density Desktop)**, **Comfortable**, and **Touch (Tablet / Mobile)** density modes, and **System**, **Dark (Darkroom Navy & Crimson)**, or **Light** color schemes.
- **Watchdog, Tolerances, Multi-Part & Subtitle Delivery, Coexistence, Antigravity Runtime & API Keys:** Configure `Liveness Watchdog Timeout (s)`, `Watcher Write Stability (s)`, `Movie Runtime Tolerance (%)`, `TV Runtime Tolerance (%)`, `Default Spawned Task Priority`, **Multi-Part Media Handling (`#set-multipart-mode` — `Merge pt1+pt2 Losslessly` vs. `Keep Separate * - * ptX.mkv Files`)**, **Subtitle Delivery Mode (`#set-subtitle-delivery-mode` — `Both: Inject .srt into .mkv + Write Sidecars` | `Sidecar .srt Files Only` | `Inject .srt into .mkv Only`, failing closed to preserve `.srt` sidecars if MKV track muxing fails)**, **TV Episode Ordering Source (`#set-tv-ordering-source` — `TheTVDB (Aired)` vs. `TMDB`)**, `Multi-Library Master Directories`, **Write `<File>.mkv.hash` Sidecars on Promote** (`#set-write-hash-sidecars`), **Auto-Align Coexistence with Sister Apps** (`#set-auto-align-sisters`), `TMDB API Key`, `Gemini API Key`, `Enable Automatic Tier 4`, optional `Local OpenAI / Ollama URL`, and custom `agy` CLI path.
- **🔔 Notifications:** Configure Windows Tray Balloon Toasts and an optional **Discord Webhook URL** (`Notify on Batch Start`, `Notify on Completion`, `Notify on Error / Rollback`, plus **🔔 Send Test Notification**).
- **⏪ Config History (20 Snapshots) & Import/Export:** Export/import config bundles (`.json` or `.yaml`) or roll back to any of the last 20 automatically saved configuration snapshots with 1 click.
- **Daemon Lifecycle & Scratch Maintenance:** Toggle **Start Redroom Tray Daemon on Windows Login**, run **🔍 Preview Temp Cleanup** or **🧹 Clean Temp Files Now**, or click **⏻ Shut Down Redroom Engine**.

### 4.9 Built-In Media & Auto-Subtitle Viewer Modal & Global Hotkeys
Clicking **🎬 Preview** on any staged queue item or library master opens the **Media Preview** modal (`#media-viewer-dialog`):
- Streams MKV video via HTTP 206 Byte-Range requests (with automatic on-the-fly FFmpeg audio remuxing when the source track uses AC3/DTS/TrueHD surround audio that browsers cannot decode natively).
- Automatically imports all companion `.srt` sidecars (`Master.srt`, `Regular.srt`, `Forced.srt`, `Auto.srt`, etc.) as live WebVTT tracks with an interactive pill switcher and a synchronized live caption readout bar (`#viewer-cue-bar`).
- Includes **Quick Verify** jump chips (**⏮ Opening**, **🏷️ Title Card (1:15)**, **🌓 50% Mid**, **🔥 85% Climax**, **⏭ 95% Credits**, plus container chapter chips) and 1-click buttons to **🖥️ Launch in Local VLC (Auto-Subs)**, **📱 Open in Player on This Device (Auto-Subs)**, or download an **📥 .m3u + Subs** playlist.

| Keyboard Shortcut | Action |
| :--- | :--- |
| `Ctrl+K` | Open Quick Command & Item Omni-Search (`#omni-search-dialog`) |
| `Ctrl+S` | Save Engine Settings (creates a rollback snapshot in Config History) |
| `Ctrl+\`` | Toggle Global Engine Terminal Drawer (`#terminal-drawer`) |
| `?` | Open Keyboard Shortcuts Reference Modal (`#hotkeys-dialog`) |
| `Alt+1` .. `Alt+7` | Switch directly between the 7 Left Sidebar Workspace Tabs |
| `Esc` | Dismiss active modal dialog |

---

## 5. Everyday Workflows

### 5.1 Standard Batch Scan, Review & Promotion
1. Rip your DVD or Blu-ray discs into `Source (Rips)` (e.g., `D:\Media\Rips\TV Shows\Show Name\Season 1\`).
2. In the top bar, click **▶ Scan & Stage**. Redroom probes each `.mkv`, extracts and OCRs the subtitle suite, matches episodes against TMDB, and stages hardlinked working copies inside `.staging\`.
3. Items scoring at or above your confidence threshold (`98%` default pill) turn emerald (`Verified`). Click **✅ Promote Verified (N)** in the top bar to transfer them to `Destination (Processed)` with full CRC32 verification and `<File>.mkv.hash` sidecars.

### 5.2 Resolving Ambiguous Discs with Holistic AI Folder Solver & Tier 4 Deep Scan
1. If a DVD/Blu-ray has scrambled track numbers, multi-episode tracks, or `pt1`/`pt2` split episodes that remain in `Review Needed`, click **🧠 Solve Folder with AI** in the Queue toolbar.
2. Redroom analyzes the entire disc folder holistically (skipping already-verified siblings) to map out-of-order tracks, mid-file splits, and bonus featurettes.
3. For stubborn tracks (e.g., silent title cards or commentary-only identification), click **🔬 Tier 4 Deep Scan** (batch) or open the item in **Match Inspector (`Alt+2`)** and click **🔬 Tier 4 Uncapped**. The AI spins up an isolated forensic sandbox, generates visual contact sheets, inspects MakeMKV `.mpls` playlist tags, and OCRs burned-in title cards until certainty meets your threshold.

### 5.3 Hands-Free Live Ripping with Auto Watcher
1. Toggle **Auto Watcher** ON in the top command bar (and optionally toggle **Auto-Promote** ON).
2. Start ripping a disc in MakeMKV. Redroom detects new `.mkv` files immediately, displays `⏳ Stabilizing` while MakeMKV is writing, and automatically stages and matches each track `30 seconds` after MakeMKV releases the file lock.

### 5.4 Handling Multi-Edition Library Collisions (`DVD` vs. `Blu-ray` `<Edition>` Subfolders)
1. When you rip a Blu-ray upgrade of a movie or episode that already exists in your library on DVD, Redroom flags the item with `⚠️ Conflict: Exists in Library`.
2. Open the item in **Match Inspector (`Alt+2`)**:
   - Click **Keep Both** to keep both editions side-by-side inside dedicated `<Edition>` subfolders (`Movies\<Title> (<Year>)\<Edition>\<Title> (<Year>) {edition-<Edition>}.mkv` for Movies, or `TV Shows\<Show> (<Year>)\Season XX\<Show> (<Year>) - SxxExx\<Edition>\<Show> (<Year>) - SxxExx - <Title> {edition-<Edition>}.mkv` for TV Shows) with clean, unprefixed `Master.srt`, `Regular.srt`, and `.mkv.hash` sidecars inside each `<Edition>` folder.
   - Or click **Replace Existing** to atomically replace the old DVD `.mkv`, any companion `.mp4` transcode, and old `.srt`/`.hash` sidecars with the new Blu-ray master (automatically removing the emptied `<Edition>` subfolder).

---

## 6. Notifications, Tray & Scheduling

- **System Tray Resident Mode:** When launched via `Redroom.exe`, a crimson Redroom icon appears in the Windows system tray. Right-click the tray icon at any time to **Open Redroom Dashboard**, **Toggle Auto Watcher**, **Pause / Resume Media Subprocesses**, **Promote All Verified**, **Open Logs Folder**, or **Shut Down Redroom Engine**. Closing the browser window leaves the tray daemon running with `0 MB` of browser memory overhead.
- **Tray Toasts & Discord Webhooks:** Enable **Windows Tray Balloon Toasts** and/or paste a **Discord Webhook URL** under `Settings & Tools -> Notifications` to receive alerts when long OCR/ASR batches finish or when a library conflict needs your attention.
- **Game-Aware Scheduled Jobs:** Under `Schedules (Alt+4)`, enable `Source Rip Scan & Stage` (`nightly_scan`), `Weekly Scratch & Orphan Cleanup` (`weekly_scratch_clean`), and `Daily Library Integrity Audit` (`daily_integrity_audit`). With **🛡️ Auto-Defer on Heavy System Load** and **🎮 Fullscreen / D3D Game Guard** checked, Redroom automatically postpones scheduled runs whenever CPU usage exceeds `65%` or a fullscreen game is active.

---

## 7. Troubleshooting & FAQ

- **Why is the top-bar AI pill showing `⚠️ AI Key Needed`?**
  Open `Settings & Tools (Alt+7)`, paste your Gemini API key into **Gemini API Key**, click **💾 Save Engine Settings**, and click **🧪 Test AI Connection**. (Alternatively, you can configure a **Zero-Key Local OpenAI / Ollama URL** such as `http://127.0.0.1:11434/v1`.)
- **Why does an item stay on `⏳ Stabilizing` during Auto Watcher?**
  MakeMKV or HandBrake is still actively writing to the `.mkv` file. Redroom checks both Win32 exclusive file locks and byte-size changes and waits until the file size remains completely unchanged for `Watcher Write Stability (s)` (`default: 30s`) before probing.
- **How do I pause a heavy FFmpeg/OCR task without losing progress?**
  Click **⏸ Pause Procs** in the top command bar. Redroom suspends all active child media subprocesses in place (`NtSuspendProcess`) so your CPU drops to `0%` immediately; click **▶ Resume Procs** when you are ready to continue.
- **How do I reset `.staging` without deleting my raw MakeMKV rips?**
  Click **🧹 Clear & Reload Staging** in the Queue toolbar. Redroom stops any active work and removes all `.staging` folders while leaving your raw source `.mkv` rips 100% untouched.
- **Why has video playback in the Built-In Media Viewer no sound on an older browser?**
  Many optical disc rips contain AC3, DTS, or TrueHD surround audio. Redroom's Media Viewer automatically detects non-browser audio codecs and remuxes the audio stream on the fly via FFmpeg into stereo AAC (`audio_mode: remux_aac`) while passing video through losslessly.

---

## 8. Glossary

| Term | Definition |
| :--- | :--- |
| **Hardlink Staging (`.staging\`)** | Redroom's zero-copy staging area inside `Source (Rips)\.staging\` where NTFS hardlinks (`os.link`), generated `.srt` subtitle suites, and `.staged_meta.json` manifests are prepared prior to library promotion. |
| **8-Role Subtitle Suite** | The canonical set of Plex-ready external `.srt` sidecar files generated by Redroom: `Master.srt` (SDH), `Regular.srt` (non-SDH), `Forced.srt`, `Translation.srt`, `JPN.srt`, `Commentary.srt`, `Extra.srt`, and `Auto.srt` (Whisper ASR). |
| **Tier 1–4 AI Escalation** | Redroom's progressive Antigravity AI matching ladder: Tier 1 (`~400-token` Micro-Brief), Tier 2 (`<= 24k-token` Local + TMDB + DVD Order tools), Tier 3 (`<= 120k-token` Web Search + Vision + 5-Topology Solver), and Tier 4 (Uncapped Deep Forensics in an isolated sandbox). |
| **5-Topology Resolution** | The five structural disc layouts solved by Redroom: `single` (1 file = 1 episode/movie), `multi_episode` (double-episode broadcast), `split_segments` (Play-All compilation split at exact timestamps), `part_continuation` (`pt1` + `pt2` stitched across files), and `extra_featurette` (routed to the unified `Extras\` folder). |
| **Promotion** | The transactional transfer of a verified `.mkv` and its `.srt` sidecar suite from `.staging\` into your canonical `Destination (Processed)` library, verified via EBML header checks, IEEE 802.3 CRC32 checksums in `promoted_integrity.json`, and `<File>.mkv.hash` sidecars. |
| **`<Edition>` Subfolder Hierarchy (`{edition-*}`)** | Folder and filename convention (`Movies\<Title> (<Year>)\<Edition>\` and `TV Shows\<Show> (<Year>)\Season XX\<Show> (<Year>) - SxxExx\<Edition>\`) used by Redroom so every edition (`DVD`, `BR`, `UHD`) and its unprefixed `.srt`/`.mkv.hash` sidecars live in a dedicated subfolder, while bonus features route to `Movies|TV Shows\<Title> (<Year>)\Extras\`. |
| **4-Pillar Sister-App Coexistence (`.hklock` & `.mkv.hash`)** | Shared protocol (`core/coexistence.py`) using `<TargetDir>\.redroom_<pid>.hklock` / `.housekeeping_<pid>.hklock` sentinels, `<File>.mkv.hash` CRC32 sidecar bridges, watcher/scanner temp exclusions, and `/api/v1/coexistence/*` presets so Redroom and Housekeeping coordinate seamlessly on shared media libraries. |
