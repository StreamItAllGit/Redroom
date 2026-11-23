# Redroom Media Engine — User Guide

- **Application:** Redroom Media Engine (`v0.2.0` Public Beta)
- **Default Web Dashboard URL:** `http://127.0.0.1:5180` (Suite Proxy: `http://127.0.0.1:5100/app/redroom/` | Tailscale HTTPS PWA: `https://<machine>.<tailnet>.ts.net:8580`)
- **Default Install Directory:** `%LOCALAPPDATA%\Programs\StreamItAll\Mother\Redroom\` (opt-in `--migrate-legacy` from legacy installs)

---

## 1. What It Is & Who It's For

**Redroom Media Engine** is your local-first, autonomous optical disc rip (`MKV`) processing, episode/movie matching, 8-role subtitle suite generator, and lossless compilation-splitting studio.

When you rip DVDs, Blu-rays, or 4K UHD discs, raw disc tracks often come out with generic names (`title_t00.mkv`, `DISC 1-B1.mkv`), scrambled episode orderings, combined multi-episode "Play All" playlists, or bitmap subtitles (`PGS` / `VobSub`) that require optical character recognition (OCR). Redroom automates the entire post-rip workflow without modifying or risking your raw source rips until you are ready to promote them:

- **Zero-Copy Staging:** Creates instant NTFS hardlinks inside `<SourceDir>\.staging\` so a 40 GB Blu-ray rip stages in milliseconds using `0 bytes` of extra disk space.
- **8-Role Plex Subtitle Suite, Google Lens Circuit Breaker & Fail-Closed Dual Delivery:** Demuxes embedded subtitle tracks in a single pass, runs parallel Google Lens + Tesseract OCR on bitmap subtitles (automatically tripping a 10-minute circuit breaker to fall back in `<3s` to SubtitleEdit Tesseract OCR if Lens CLI crashes or fails consecutive initial sheets, or local `faster-whisper` over `ctranslate2` when subtitles are missing), generates clean `Master.srt` (SDH), `Regular.srt` (hearing-impaired cues stripped), `Forced.srt`, `Translation.srt`, `JPN.srt`, `Commentary.srt`, `Extra.srt`, and `Auto.srt` sidecars, and non-destructively injects UTF-8 `.srt` role tracks into `.mkv` containers (`sidecar_and_inject` | `sidecar_only` | `inject_mkv`) while preserving original optical `PGS`/`VobSub` streams, skipping duplicate remuxing when tracks are already up to date, and failing closed under `inject_mkv` by preserving external `.srt` sidecars if MKV track muxing cannot succeed.
- **Multi-Signal Matching, Canonical TheTVDB (Aired) Alignment & Optional AI Escalation:** Combines filename tokens, container runtime, chapter structure, and spoken dialogue correlation against TMDB, aligns TV episode orderings to **TheTVDB (Aired)** (including inline holiday specials -> `Season 00`, 2/3-part combined episodes, and 4-digit Year-Seasons like `S1978E02`), and escalates ambiguous tracks through an optional tiered AI forensic engine (`[ai]` optional extra).
- **CRC32-Verified Promotion, Configurable Multi-Part Handling (`merge` vs. `keep_ptx`), `<Edition>` Subfolder Hierarchy & Sister-App Coexistence:** Transfers verified items into your canonical `Movies` and `TV Shows` libraries inside dedicated `<Edition>` subfolders (`Movies\<Title> (<Year>)\<Edition>\` and `TV Shows\<Show> (<Year>)\Season XX\<Show> (<Year>) - SxxExx\<Edition>\`, plus a single unified `Extras\` subfolder), losslessly stitches multi-part `pt1 + pt2` episodes or preserves terminal `* - * ptX.mkv` files, deduplicates cross-slot re-promotions, verifies EBML headers and IEEE 802.3 CRC32 checksums, coordinates with sister apps (`Mother`, `Housekeeping`, `ShadowLibrary`, `Greenroom`) via `PidSentinelLock` `.hklock` sentinels and `<File>.mkv.hash` sidecars, and lets you **Keep Both (`{edition-DVD}` / `{edition-BR}`)** or **Replace** (automatically pruning empty superseded `<Edition>` subfolders).

---

## 2. Install, Upgrade & Uninstall

Redroom distributes as signed **Online Setup** (`Redroom-Setup-v0.2.0-win-x64.exe`), **Offline Setup** (`Redroom-Offline-Setup-v0.2.0-win-x64.exe` with embedded relocatable Python 3.13 + wheelhouse requiring zero host Python), and **Portable ZIP** (`Redroom-v0.2.0-win-x64-Portable.zip`).

### 2.1 Interactive Dark Setup Wizard (`StandardInstallerHost`)
1. Download the desired setup executable from GitHub Releases and verify its SHA-256 checksum against `SHA256SUMS.txt`.
2. Double-click `Redroom-Setup-v0.2.0-win-x64.exe` (or `Redroom-Offline-Setup-v0.2.0-win-x64.exe`).
3. The setup wizard detects whether the target directory (`%LOCALAPPDATA%\Programs\StreamItAll\Mother\Redroom\` by default) is a **Fresh Install** or **Existing Install**, and lets you pick a profile (`full`, `lightweight`, or `custom`), Start Menu shortcuts, optional login autostart (suppressed automatically when managed by `Mother`), and opt-in legacy migration (`--migrate-legacy`).
4. Click **Install Now** (or **Upgrade Now**). On upgrades, Redroom stops active standalone and system-Python daemons, snapshots binaries into `backups\pre-upgrade-v<prev>-<timestamp>.zip`, preserves `data\` (`config\settings*.json`, `secrets.dpapi`, `cache\`) and `logs\`, verifies SHA-256 checksums, and registers the suite manifest under `<SuiteDir>\Mother\manifests\redroom.manifest.json` when suite-managed.

### 2.2 Silent / Unattended CLI Setup, Verification & Uninstallation
```powershell
# Verify installer payload SHA-256 integrity without writing to disk
.\Redroom-Setup-v0.2.0-win-x64.exe --verify

# Silent install into default or custom directory
.\Redroom-Setup-v0.2.0-win-x64.exe --silent --install-dir "$env:LOCALAPPDATA\Programs\StreamItAll\Mother\Redroom"

# Offline install using an offline bundle ZIP/directory
.\Redroom-Offline-Setup-v0.2.0-win-x64.exe --silent --profile full --suite-dir "$env:LOCALAPPDATA\Programs\StreamItAll"

# Dry-run preview (validates payload without mutating disk)
.\Redroom-Setup-v0.2.0-win-x64.exe --dry-run --install-dir "$env:LOCALAPPDATA\Programs\StreamItAll\Mother\Redroom"

# Uninstall binaries & shortcuts while preserving data\ and logs\
& "$env:LOCALAPPDATA\Programs\StreamItAll\Mother\Redroom\app\Redroom-Uninstall.exe" --uninstall --silent

# Full uninstall including all user configuration, DPAPI secrets, caches, logs, and backups
& "$env:LOCALAPPDATA\Programs\StreamItAll\Mother\Redroom\app\Redroom-Uninstall.exe" --uninstall --purge-data --silent
```

---

## 3. First-Run Setup / Onboarding

1. **Launch Redroom:** Run `Redroom.exe` from your install root or Windows Start Menu (or open `/app/redroom/` from `Mother`). Redroom binds `127.0.0.1:5180` in `<1.5s` and opens the chromeless desktop app window.
2. **Set Your Three Core Pipeline Directories (`Dashboard & Queue` tab):**
   - **Source (`sourceDir`):** Where your raw `.mkv` disc rips live (e.g., `<SourceDir>`).
   - **Destination (`libraryDir`):** Your primary output media library (e.g., `<ProcessedDir>`).
   - **Scratch / NVMe Working Dir (`stagingDir` / scratch):** A fast SSD/NVMe folder for temporary OCR sheets, WAV audio slices, and MKV split segments (e.g., `<ScratchDir>`).
   - Click **Browse** (native Windows folder dialog on localhost) or the server directory picker next to any path field.
3. **Configure API Keys & Multi-Drive Libraries (`Settings & Tools` tab -> `Alt+7`):**
   - **TMDB API Key / OpenSubtitles / Gemini Keys:** Stored encrypted via Windows DPAPI in `data\secrets.dpapi` (never plaintext in `data\config\settings.json`).
   - **Multi-Library Master Directories (`mediaLibraries`):** List additional NAS or external archive library roots (one path per line) so Redroom detects duplicate movies/episodes across your entire collection before promoting.
   - Click **Save Engine Settings** (or press `Ctrl+S`).

---

## 4. Screen-by-Screen Tour

Redroom's interface uses a locked **`100dvh` Application Shell** with a **Slim `56px` Top Command Bar**, a collapsible **Left Sidebar Navigation Rail (`Ctrl+B` / `Alt+1` through `Alt+7`)**, a **Mobile Responsive Bottom Navigation Bar (`.rr-bottom-nav` at `<= 820px` width or `<= 480px` height)**, **7 Workspace Tabs**, **Modal Dialogs**, and a **Single Docked Resizable Bottom Terminal (`#terminal-drawer`)**. All assets, `fetch` calls, SSE streams, and Service Worker scopes automatically adapt whether served at `/` or behind `Mother`'s `/app/redroom/` reverse proxy.

### 4.1 Top Command Bar, Left Sidebar Rail & Docked Bottom Terminal
- **Breadcrumb & Status Pills (Top Left):** Displays `Redroom / <Active Tab>`, version badge, real-time SSE connection indicator (`LIVE`), and the clickable **AI Status Pill**, all with 2-line **Styled Tooltips** (`250ms` hover delay).
- **Global Mode Toggles & Inline Appearance Selectors:**
  - **Auto Watcher:** Monitors `sourceDir` for newly ripped `.mkv` files (starts **OFF** on launch for safety).
  - **Auto-Promote:** Automatically promotes items whose confidence meets or exceeds `confidenceThresholdPercent`.
  - **Dry Run:** Simulates scanning, matching, and promotion without writing to your library.
  - **Inline Density & Theme Quick-Selectors:** Switch `Compact`, `Comfort`, and `Touch` density or `Auto`, `Dark`, and `Light` theme directly in the top bar.
- **Global Action Buttons:** **Scan & Stage** / **Cancel**, **Pause Procs / Resume Procs** (`NtSuspendProcess` / `NtResumeProcess`), **Stop All (Confirmed)** (`POST /api/v1/jobs/stop-all`), **Promote Verified (N)**, Omni-Search (`Ctrl+K`), Shortcuts (`?`), PWA Install, and Docked Bottom Terminal (`Ctrl+\``).
- **Vault Drives Footer & `DrivesTableModal`:** Displays per-drive visual capacity bars and opens `#drives-table-dialog` backed by `GET /api/v1/system/drives`.
- **Docked Resizable Bottom Terminal (`#terminal-drawer`):** Height presets `S` (`25%`), `M` (`40%`), `L` (`60%`), `ResizeObserver` bottom auto-scroll latch, collapsible Filters toolbar, and split **Stop Current** / **Stop All** actions.

### 4.2 Tab 1: Dashboard & Queue (`Alt+1`)
- **4 KPI Summary Cards:** Queue & Staged, Verified Ready, Review Needed, and Host & Session metrics.
- **Pipeline Paths & Options Bar:** Configure paths, Confidence Threshold Pills (`80%`–`98%`), Subtitles Mode (`Full Suite`, `Primary Only`, `Off`), Task Priority (`High` through `Low`), AI Mode (`Tiered AI`, `Tier 4 Uncapped`, `Micro-Brief`, `Manual Only`), and feature chips (`Deep Scan`, `Whisper ASR`, `Split Multi-Ep`, `Keep Raw Rips`, `Verify CRC32`).
- **Dual Decoupled Progress Strips:** Separate **Pipeline** and **Promotion Transfer** progress strips so multi-GB file copies never obscure scan progress.
- **Processing Queue & Staging Table:** Filter pills (`All`, `Verified`, `Review Needed`, `Active / Queued`), instant search, sortable columns, **Solve Folder with AI**, **Tier 4 Deep Scan**, **Stitch Parts Now**, CSV/JSON export, and **Clear & Reload Staging**.

### 4.3 Tab 2: Match Inspector & Manual Override (`Alt+2`)
- **Top Inspector Action Bar:** **Preview & Subtitles**, **Consult Tiered AI**, **Tier 4 Uncapped**, **Promote Item**, and **Remove**.
- **Library Collision Resolution Banner:** Appears when an item already exists in `mediaLibraries`, offering **Keep Both (`<Edition>` subfolder coexistence)**, **Replace Existing** (purging old master, `.mp4` transcode, stale sidecars, and empty edition folder), or **Skip**.
- **Confidence Breakdown & Manual Override:** Inspect factor weights and extracted dialogue windows, pick from ranked TMDB/TheTVDB candidates, search live TMDB results (including `Season 0` Specials), or apply a custom metadata override (`EXTRA:<Title>` routes to `Extras\`).

### 4.4 Tab 3: Library (`Alt+3`)
- **Unified Media Library Browser & `os.scandir()` Scanner:** Scans local and network roots in `<2s`, groups resolution rungs (`(144p)`–`(2160p)`) under `(Original).mkv`, filters by Library Root / Category / Source, toggles `Flat Files` vs `Grouped by Title / Series`, exports CSV/JSON, and exposes **Preview**, **Re-Verify CRC32**, **Normalize ptX**, and **Merge Parts** actions.

### 4.5 Tab 4: Schedules (`Alt+4`)
- **Smart Load Guard & Manual Deferral:** Auto-defer scheduled jobs above CPU threshold (`65%`) or while a fullscreen D3D/game app is active; manually defer 1 hour or clear deferral.
- **Scheduled Jobs & Coexistence Banner:** Configure `nightly_scan`, `weekly_scratch_clean`, and `daily_integrity_audit`; monitor live peer status pills (`Housekeeping :5178`, `ShadowLibrary :5179`, `Greenroom :8420`), active `.hklock` counts, and **Apply Recommended Coexistence Preset**.

### 4.6 Tab 5: Remote & PWA (`Alt+5`)
- **Network Endpoints, Offline SVG QR & Tailscale Serve HTTPS:** Lists Localhost, LAN, and Tailscale URLs with scannable SVG QR pairing, 1-click Tailscale Serve HTTPS (`:8580`), Admin PIN lock (`PBKDF2-HMAC-SHA256`), and `X-Redroom-Token` rotation.

### 4.7 Tab 6: System Doctor (`Alt+6`)
- **Run System Doctor (`POST /api/v1/system/doctor/run`):** Executes a 12-point diagnostic check across Python, `MKVToolNix`, `FFmpeg`/`FFprobe`, `SubtitleEdit`, `chrome-lens-cli`, `Tesseract`, directory permissions, API key presence (via DPAPI flags), and `sister_coexistence`.
- **Backup State (.7z) & Sanitized Diagnostic Bundle (.zip):** Creates compressed state backups and downloads redacted support bundles with zero plaintext secrets or personal home paths.

### 4.8 Tab 7: Settings & Tools (`Alt+7`)
- Manage toolchain paths, Tier 4 sandboxed media binaries, UI density/theme (`compact`/`comfortable`/`touch`), watchdog/stability tolerances, multi-part handling (`merge` vs `keep_ptx`), subtitle delivery mode (`sidecar_and_inject` | `sidecar_only` | `inject_mkv`), TheTVDB/TMDB episode ordering, `.mkv.hash` sidecars, DPAPI-protected API keys, notification webhooks, 20-snapshot Config History rollback, and JSON/YAML import/export.

### 4.9 Built-In Media & Auto-Subtitle Viewer Modal & Global Hotkeys
- Streams MKV video via HTTP `206` Byte-Range requests (auto-remuxing AC3/DTS/TrueHD to AAC via FFmpeg when needed), loads companion `.srt` sidecars as live WebVTT `<track>` pills, provides Quick Verify chapter jumps, and exports `.m3u` playlists for external players.
- **Hotkeys:** `Ctrl+K` (Omni-Search), `Ctrl+S` (Save Settings), `Ctrl+\`` (Toggle Terminal), `?` (Shortcuts), `Alt+1..Alt+7` (Switch Tabs), `Esc` (Close Modal).

---

## 5. Everyday Workflows

1. **Batch Scan, Review & Promotion:** Drop `.mkv` disc rips into `<SourceDir>`, click **Scan & Stage**, verify matches (`>= 98%` default), and click **Promote Verified (N)** to write CRC32-checked masters and `.mkv.hash` sidecars to `<ProcessedDir>`.
2. **Holistic Folder Solving & Tier 4 Inspection:** For discs with scrambled playlists or missing subtitles, click **Solve Folder with AI** or **Tier 4 Deep Scan** to analyze sibling tracks, title cards, and MakeMKV `.mpls` tags.
3. **Hands-Free Ripping with Auto Watcher:** Toggle **Auto Watcher** ON before ripping; Redroom holds writing files in `Stabilizing` until file locks and byte deltas settle for `fileStabilitySeconds` (`30s`).
4. **Multi-Edition Upgrades (`DVD` vs. `Blu-ray`):** Choose **Keep Both** to isolate editions inside `<Edition>` subfolders or **Replace Existing** to atomically upgrade an older release and prune superseded sidecars/transcodes.

---

## 6. Troubleshooting & FAQ

- **Why did a portable install warn about DPAPI secret recovery on a different PC/user?**
  `data/secrets.dpapi` is encrypted with Windows DPAPI `CurrentUser` scope. Moving a portable folder to a new Windows account quarantines the unreadable vault (`data/quarantine/secrets.corrupt_*.dpapi`) so Redroom boots cleanly; re-enter your API keys in **Settings & Tools (`Alt+7`)**.
- **Why does an item stay on `Stabilizing` during Auto Watcher?**
  Your ripping or authoring tool still holds an exclusive write lock or the file size changed within the `fileStabilitySeconds` (`30s`) debounce window.
- **How do I pause heavy FFmpeg/OCR work without losing progress?**
  Click **Pause Procs** in the top bar to suspend active child processes (`NtSuspendProcess`), then **Resume Procs** when ready.
- **How do I reset `.staging` without deleting raw disc rips?**
  Click **Clear & Reload Staging** in the Queue toolbar; raw files in `<SourceDir>` remain untouched.
- **Why is video playback missing sound in the browser?**
  Surround codecs (AC3/DTS/TrueHD) trigger on-the-fly FFmpeg stereo AAC remuxing (`remux=1`) while keeping video streams lossless.
