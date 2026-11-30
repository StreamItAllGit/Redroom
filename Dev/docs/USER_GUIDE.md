# Redroom Media Engine — User Guide

- **Application:** Redroom Media Engine (`v0.2.1` Public Beta — Pre-1.0)
- **Default Web Dashboard URL:** `http://127.0.0.1:5180` (Suite Proxy: `http://127.0.0.1:5100/app/redroom/` | Tailscale HTTPS PWA: `https://<machine>.<tailnet>.ts.net:8580`)
- **Default Install Directory:** `%LOCALAPPDATA%\Programs\StreamItAll\Mother\Redroom\` (opt-in `--migrate-legacy` from legacy installs)

---

## 1. What It Is & Who It's For

**Redroom Media Engine** is a local-first, autonomous optical disc rip (`.mkv`) processing, episode/movie matching, 8-role subtitle suite generator, and lossless compilation-splitting studio for Windows.

When you rip DVDs, Blu-rays, or 4K UHD discs, raw tracks often arrive with generic filenames (`title_t00.mkv`, `DISC 1-B1.mkv`), scrambled episode orderings, combined "Play All" playlists, or bitmap subtitles (`PGS` / `VobSub`) that require optical character recognition (OCR). Redroom automates the entire post-rip pipeline while keeping your raw source rips untouched until you promote verified results:

- **Zero-Copy Hardlink Staging:** Stages files via instant NTFS hardlinks inside `<SourceDir>\.staging\` so a 40 GB Blu-ray rip prepares in milliseconds with `0 bytes` of extra disk usage.
- **8-Role Subtitle Suite, OCR Circuit Breaker & Fail-Closed Delivery:** Demuxes embedded text and bitmap subtitle streams in a single `mkvextract` pass, runs Google Lens + Tesseract OCR on bitmap tracks (tripping a 10-minute deterministic circuit breaker in `<3s` to SubtitleEdit Tesseract OCR if Lens CLI crashes or fails consecutive initial sheets, or falling back to local `faster-whisper` over `ctranslate2` with zero `torch` dependency when no subtitles exist), writes `Master.srt`, `Regular.srt`, `Forced.srt`, `Translation.srt`, `JPN.srt`, `Commentary.srt`, `Extra.srt`, and `Auto.srt`, and non-destructively injects UTF-8 `.srt` tracks into `.mkv` containers (`both` / `sidecar_and_inject` | `sidecar_only` | `inject_only` / `inject_mkv`) while keeping original `PGS`/`VobSub` tracks and failing closed by keeping `.srt` sidecars if MKV muxing cannot complete.
- **Multi-Signal Matching & TheTVDB (Aired) Alignment:** Combines filenames, runtimes, chapters, and dialogue correlation against TMDB, aligns TV episode orderings to **TheTVDB (Aired)** (inline holiday specials -> `Season 00`, 2/3-part premieres, and 4-digit Year-Seasons such as `S1978E02`), and escalates uncertain rips to optional tiered AI inspection.
- **CRC32-Verified Promotion, `<Edition>` Isolation & Sister-App Coexistence:** Promotes verified masters into `Movies\<Title> (<Year>)\<Edition>\`, `TV Shows\<Show> (<Year>)\Season XX\<Show> (<Year>) - SxxExx\<Edition>\`, and unified `Extras\`, losslessly merges or preserves multi-part `ptX` rips (`merge` vs. `keep_ptx`), checks EBML headers and IEEE 802.3 CRC32 checksums, and coordinates volume locks (`.hklock`) and `.mkv.hash` sidecars with `Mother`, `Housekeeping`, `ShadowLibrary`, and `Greenroom`.

---

## 2. Install, Upgrade & Uninstall

Redroom distributes as a clean-room 8-file bundle (plus `SHA256SUMS.txt` verification):
- **Online Setup:** `Redroom-Setup-v0.2.1-win-x64.exe`
- **Offline Setup (Zero Host Python):** `Redroom-Offline-Setup-v0.2.1-win-x64.exe` (includes embedded relocatable Python 3.13 and offline `cp313` wheelhouse)
- **Portable ZIP:** `Redroom-v0.2.1-win-x64-Portable.zip`

### 2.1 Interactive Setup Wizard (`StandardInstallerHost`)
1. Download the installer or Portable ZIP from GitHub Releases and verify its SHA-256 checksum against `SHA256SUMS.txt`.
2. Double-click `Redroom-Setup-v0.2.1-win-x64.exe` (or `Redroom-Offline-Setup-v0.2.1-win-x64.exe`).
3. The dark setup wizard automatically detects **Fresh Install** vs. **Existing Install** at `%LOCALAPPDATA%\Programs\StreamItAll\Mother\Redroom\`. Choose a footprint profile (**Full Suite App** `full` [default with embedded Python 3.13] or **Lightweight** `lightweight`), optional `Mother` Suite directory (`--suite-dir`), Desktop/Start Menu shortcuts, sign-in autostart (suppressed automatically when managed by `Mother`), and optional legacy import (`--migrate-legacy`).
4. Click **Install Now** (or **Upgrade Now**). On upgrades, Redroom gracefully stops active Redroom and system-Python background daemons, backs up existing binaries into `backups\pre-upgrade-*.zip`, preserves `data\` (`config\settings*.json`, `secrets.dpapi`, `cache\`, `quarantine\`) and `logs\`, verifies payload SHA-256 hashes, and registers `redroom.manifest.json` when installed alongside `Mother`.

### 2.2 Portable ZIP, Silent CLI Setup & Uninstallation
- **Portable Use:** Extract `Redroom-v0.2.1-win-x64-Portable.zip` into any writable directory and launch `Redroom.exe`. Embedded Python 3.13 runs self-contained with zero host Python installation required; runtime state stores inside `<PortableDir>\data\` and `<PortableDir>\logs\`.

```powershell
# Verify installer payload SHA-256 integrity without writing to disk
.\Redroom-Setup-v0.2.1-win-x64.exe --verify

# Dry-run preview (validates checksums without mutating disk)
.\Redroom-Setup-v0.2.1-win-x64.exe --dry-run --install-dir "$env:LOCALAPPDATA\Programs\StreamItAll\Mother\Redroom"

# Silent install into default Mother umbrella directory (aliases: --no-pause, /S)
.\Redroom-Offline-Setup-v0.2.1-win-x64.exe --silent --profile full --suite-dir "$env:LOCALAPPDATA\Programs\StreamItAll" --no-launch

# Uninstall binaries & shortcuts while preserving data\ and logs\
& "$env:LOCALAPPDATA\Programs\StreamItAll\Mother\Redroom\app\Redroom-Uninstall.exe" --uninstall --silent

# Full uninstall removing all user settings, DPAPI secrets, caches, logs, and backups
& "$env:LOCALAPPDATA\Programs\StreamItAll\Mother\Redroom\app\Redroom-Uninstall.exe" --uninstall --purge-data --silent
```

> **Release Safety Guards:** Standard Release executables fail closed with **`ExitCode = 2`** if internal test-automation or manifest/URL override flags (`--automation-port`, `--manifest`, `--payload-url`, `--payload-sha256`) are supplied, and **`ExitCode = 3`** if a contained sandbox boundary is violated.

---

## 3. First-Run Setup / Onboarding

1. **Launch Redroom:** Run `Redroom.exe` from the Start Menu or install folder (or open `/app/redroom/` inside `Mother`). Redroom binds `127.0.0.1:5180` in `<1.5s` and opens a chromeless desktop app window (with `--no-browser` starting headless). Fresh installs stay strictly contained under `<InstallRoot>\data` or `%LOCALAPPDATA%\Redroom\data\` and never read legacy `~/.mkv-episode-matcher` profiles unless `--migrate-legacy` is explicitly supplied.
2. **Set Your Three Pipeline Directories (`Dashboard & Queue`, `Alt+1`):**
   - **Source (Rips):** Folder receiving raw `.mkv` disc rips.
   - **Destination (Processed):** Primary target library root for organized `Movies\` and `TV Shows\`.
   - **Scratch / NVMe Working Dir:** Fast SSD/NVMe directory for temporary subtitle sheets, WAV audio slices, and split segments.
   - Click **Browse** (Windows folder picker on localhost) or the **Browse Server Directory Tree** button next to any input.
3. **Configure DPAPI-Encrypted Keys & Multi-Drive Libraries (`Settings & Tools`, `Alt+7`):**
   - **TMDB API Key / Gemini API Key:** Saved encrypted with Windows DPAPI (`CurrentUser` scope) inside `data\secrets.dpapi`—never written in plaintext into `data\config\settings*.json`, snapshots, or diagnostic exports.
   - **Multi-Library Master Directories (`mediaLibraries`):** Add NAS, RAID, or archive library paths (one per line) so Redroom detects duplicate editions across all drives before promotion.
   - Click **Save Engine Settings** (or press `Ctrl+S`).

---

## 4. Screen-by-Screen Tour

Redroom renders in a locked **`100dvh` Application Shell** with a **Slim `56px` Top Command Bar**, collapsible **Left Sidebar Navigation Rail (`Ctrl+B` / `Alt+1`–`Alt+7`)**, **Mobile Bottom Navigation Bar (`<= 820px` width or `<= 480px` height)**, **7 Workspace Tabs**, and a **Docked Resizable Bottom Terminal (`Ctrl+\``)**. All page routes, API calls, SSE events, media streams, and PWA manifests adapt seamlessly between standalone `/` and `Mother` `/app/redroom/`.

### 4.1 Top Command Bar, Sidebar & Docked Bottom Terminal
- **Breadcrumb & Live Status Pills:** Displays `Redroom / <Active Tab>`, version badge (`v0.2.1`), SSE `LIVE` indicator, and clickable **AI Status Pill** with 2-line **Styled Tooltips**.
- **Global Mode Toggles & Appearance Quick-Selectors:** Toggle **Auto Watcher** (always starts **OFF** on launch for safety), **Auto-Promote**, and **Dry Run**; switch **Density** (`Compact`, `Comfort`, `Touch`) and **Theme** (`Auto`, `Dark`, `Light`) in sync with **Settings & Tools**.
- **Global Action Buttons:** **Scan & Stage** / **Cancel**, **Pause Procs** / **Resume Procs** (`NtSuspendProcess` / `NtResumeProcess`), confirmed **Stop All** (`POST /api/v1/jobs/stop-all`), **Promote Verified (N)**, Omni-Search (`Ctrl+K`), Shortcuts (`?`), **App** (PWA install), and Terminal (`Ctrl+\``).
- **Vault Drives Footer (`DrivesTableModal`):** Shows drive capacity bars in the sidebar footer and opens the full storage table (`GET /api/v1/system/drives`).
- **Docked Bottom Terminal (`#terminal-drawer`):** Height presets `S` (`25%`), `M` (`40%`), `L` (`60%`), double-click resize handle reset to `M`, bottom auto-scroll latch, collapsible **Filters**, and **Stop Current** / **Stop All**.

### 4.2 Tab 1: Dashboard & Queue (`Alt+1`)
- **4 KPI Cards:** Queue & Staged, Verified Ready, Review Needed, and Host & Session metrics.
- **Pipeline Paths & Options Bar:** Source/Destination/Scratch paths, Confidence Threshold Pills (`80%`–`98%`), Subtitles (`Full Suite`, `Primary Only`, `Off`), Task Priority (`High`–`Low / Idle`), AI Mode (`Tiered AI`, `Tier 4 Uncapped`, `Micro-Brief`, `Manual Only`), and toggle chips (`Auto Tier 4`, `Deep Scan`, `Whisper ASR`, `Split Multi-Ep`, `Keep Raw Rips`, `Verify CRC32`).
- **Dual Decoupled Progress Strips:** Independent **Pipeline** and **Promotion Transfer** progress strips.
- **Processing Queue & Staging:** Filter pills (`All`, `Verified`, `Review Needed`, `Active / Queued`), instant search, sortable columns, **Solve Folder with AI**, **Tier 4 Deep Scan**, CSV/JSON export, **Reload**, and **Clear & Reload Staging**.

### 4.3 Tab 2: Match Inspector & Manual Override (`Alt+2`)
- **Inspector Action Bar:** **Preview & Subtitles**, **Consult Tiered AI**, **Tier 4 Uncapped**, **Promote Item**, and **Remove**.
- **Library Collision Resolution Banner:** Appears when an item already exists across `mediaLibraries`, offering **Keep Both** (`<Edition>` subfolder isolation), **Replace Existing** (purges superseded `.mkv`, transcode rungs, stale sidecars, and empty edition subfolders), or **Skip**.
- **Confidence Evidence & Manual Override:** Inspect factor scores and extracted dialogue windows, pick ranked TMDB/TheTVDB candidates, search live TMDB (`Season 0` Specials supported), or apply a custom override (`EXTRA:<Title>` routes to `Extras\`).

### 4.4 Tab 3: Library (`Alt+3`)
- Fast `os.scandir()` explorer across `libraryDir` and `mediaLibraries`, grouping Housekeeping transcode rungs (`(144p)`–`(2160p)`) under `(Original).mkv`, filtering by Category / Source / Library Root, toggling `Flat Files` vs `Grouped by Title`, exporting CSV/JSON, and triggering **Preview**, **Re-Verify CRC32**, **Normalize ptX**, and **Merge Parts**.

### 4.5 Tab 4: Schedules (`Alt+4`)
- Configure `nightly_scan`, `weekly_scratch_clean`, and `daily_integrity_audit` cadences with per-job Task Priority, **Defer 1 Hour** / **Clear Deferral**, **Smart Load Guard** (`Auto-Defer on Heavy System Load`, `CPU Threshold %` default `65%`, `Fullscreen / D3D Game Guard`), live sister-app peer status pills (`Housekeeping :5178`, `ShadowLibrary :5179`, `Greenroom :8420`), active `.hklock` counter, and **Apply Recommended Parity Settings**.

### 4.6 Tab 5: Remote & PWA (`Alt+5`)
- Lists Localhost, LAN, and Tailscale endpoints, renders offline SVG QR pairing codes, enables/disables **Tailscale Serve HTTPS (`:8580`)**, configures Admin PIN lock (`PBKDF2-HMAC-SHA256`), and displays/rotates `X-Redroom-Token` API credentials.

### 4.7 Tab 6: System Doctor (`Alt+6`)
- Runs **System Doctor** (`POST /api/v1/system/doctor/run`) verifying Python dependencies (without `torch`), `MKVToolNix`, `FFmpeg`/`FFprobe`, `SubtitleEdit`, `chrome-lens-cli`, `Tesseract`, directory permissions, DPAPI key status, and `sister_coexistence`. Exports `.7z` state backups (`Backup State`) and secret-scrubbed `.zip` diagnostic bundles (`Diagnostic Bundle`).

### 4.8 Tab 7: Settings & Tools (`Alt+7`)
- Inspects toolchain health and Tier 4 sandboxed pathed binaries (including custom tool key validation), switches UI density/theme, tunes watchdog timeouts and runtime tolerances, selects Multi-Part handling (`merge` vs `keep_ptx`), Subtitle Delivery (`both` / `sidecar_only` / `inject_only` persisted cleanly to `sidecar_and_inject` / `sidecar_only` / `inject_mkv`), TV Episode Ordering (`tvdb_aired` vs `tmdb`), `.mkv.hash` sidecar emission, DPAPI-encrypted API keys, notification webhooks, 20-snapshot **Config History** rollback, JSON/YAML config export, and daemon maintenance controls.

### 4.9 Built-In Media & Subtitle Viewer Modal & Global Hotkeys
- Streams MKV files via HTTP `206` Byte-Range requests (auto-remuxing AC3/DTS/TrueHD surround audio to stereo AAC on the fly), loads `.srt` sidecars as selectable WebVTT `<track>` subtitles, offers Quick Verify chapter jumps, and exports `.m3u` playlists—working identically over `/` and `/app/redroom/`.
- **Hotkeys:** `Ctrl+K` (Omni-Search), `Ctrl+S` (Save Settings), `Ctrl+\`` (Toggle Terminal), `?` (Shortcuts), `Alt+1`–`Alt+7` (Switch Tabs), `Esc` (Close Modal).

---

## 5. Everyday Workflows

1. **Batch Scan, Review & Promote:** Drop `.mkv` rips into Source, click **Scan & Stage**, review any `< threshold` matches in **Match Inspector**, then click **Promote Verified (N)** to write CRC32-verified masters and `.mkv.hash` sidecars to Destination.
2. **Holistic Folder Solving & Tier 4 Forensics:** On discs with scrambled playlists or missing dialogue tracks, run **Solve Folder with AI** or **Tier 4 Deep Scan** to examine sibling files, title cards, and MakeMKV metadata inside an isolated scratch sandbox.
3. **Hands-Free Ripping with Auto Watcher:** Enable **Auto Watcher** before starting disc rips; Redroom keeps writing files in `Stabilizing` until file write locks clear and byte sizes stabilize for `fileStabilitySeconds` (`30s`).
4. **Multi-Edition Upgrades (`DVD` vs. `Blu-ray`):** Choose **Keep Both** to isolate editions inside dedicated `<Edition>` subfolders or **Replace Existing** to atomically replace older releases and clean empty folders.
5. **Multi-Part Episodes (`merge` vs. `keep_ptx`):** Stitch `pt1 + pt2` losslessly with rebased subtitles via `mkvmerge`, or enforce Plex terminal `* - * ptX.mkv` naming across `keep_ptx` libraries.

---

## 6. Notifications, Tray & Scheduling

- **Standalone Tray vs. `Mother` Suite Supervision:** When launched standalone, Redroom places a Win32 system tray icon next to the Windows clock for quick dashboard open, watcher status, and clean shutdown. When launched under `Mother` (`--managed-by-suite`), Redroom yields tray ownership to `Mother`'s unified tray and suppresses duplicate Windows Startup entries.
- **Notifications:** In **Settings & Tools (`Alt+7`)**, enable **Windows Tray Balloon Toasts** and/or set an optional **Discord Webhook URL** (encrypted in `data\secrets.dpapi`) for batch start, completion, and error/rollback alerts.
- **Smart Load Guard:** Scheduled jobs (`nightly_scan`, `weekly_scratch_clean`, `daily_integrity_audit`) pause automatically while host CPU exceeds `autoDeferCpuThresholdPercent` (`65%`), RAM pressure is critical, or a fullscreen D3D game/presentation is active, resuming automatically once the system goes idle.

---

## 7. Troubleshooting & FAQ

- **Portable move warned about DPAPI secret recovery (`secrets.corrupt_*.dpapi`):**
  `data\secrets.dpapi` is encrypted under Windows DPAPI `CurrentUser` scope. Moving a portable install to another Windows account or machine safely quarantines the unreadable vault into `data\quarantine\secrets.corrupt_*.dpapi` (tracked in `quarantine.manifest.json`) so Redroom starts cleanly; re-enter API keys in **Settings & Tools (`Alt+7`)**.
- **Items remain on `Stabilizing` during Auto Watcher:**
  Your ripping tool still holds an exclusive file handle, or the file size changed within the `fileStabilitySeconds` (`30s`) debounce window.
- **Need CPU/disk back mid-rip without losing staging progress:**
  Click **Pause Procs** in the top bar (`NtSuspendProcess`) and **Resume Procs** later, or click **Stop All** for an immediate clean cancellation.
- **Promotion reports a master collision (`keep_both` or `replace`):**
  The target title/episode already exists in Destination or one of your `mediaLibraries` roots. Select **Keep Both** to place the new rip in its own `<Edition>` folder, or **Replace Existing** in Match Inspector.
- **No audio during in-browser preview playback:**
  Browser `<video>` elements cannot decode AC3/DTS/TrueHD natively; Redroom automatically engages live FFmpeg AAC remuxing (`remux=1`) while keeping video playback lossless.
- **Subpath `/app/redroom/` proxy shows stale cached assets:**
  Hard-refresh once (`Ctrl+F5`) so the `v0.2.1` service worker (`redroom-shell-v0.2.1`) registers scoped to `/app/redroom/` and bypasses `/api/` calls.

---

## 8. Glossary

- **Zero-Copy Staging (`.staging\`):** Temporary NTFS hardlink workspace inside Source where matching, OCR/ASR, and compilation splits run without modifying raw rips.
- **Promotion:** Atomic, serialized copy/move + EBML header check + IEEE 802.3 CRC32 verification moving verified staged items into canonical library folders.
- **`<Edition>` Isolation:** Placing each cut or format (`DVD`, `BR`, `UHD`) in its own folder under the movie or episode so 8-role `.srt` sidecars never collide.
- **`PidSentinelLock` (`.hklock`):** Process-start-time-verified lockfile preventing Redroom and sister apps from mutating the same directory simultaneously.
- **`SettingsStoreV2` (`data/config/settings*.json`):** Split JSON configuration store separating core paths/UI (`settings.json`), pipeline behavior (`settings.pipeline.json`), and external tools (`settings.tools.json`) with a 20-snapshot rollback buffer.
- **DPAPI Vault (`data/secrets.dpapi`):** Windows user-scoped encrypted store isolating API keys, Admin PIN hashes, API tokens, and Discord webhook URLs from plaintext configs and logs.
