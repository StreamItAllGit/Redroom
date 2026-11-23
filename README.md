# Redroom — Autonomous Physical-Media Ingestion Appliance

> **Status:** `Beta (Pre-1.0)` — Shipped Baseline `v0.1.23-hf.1` (`2026-11-15`) | Active Target `v0.2.0` | Major Goal `v1.0.0` GA

| Key | Value |
| :--- | :--- |
| **Shipped Version** | `v0.1.23-hf.1` (`2026-11-15`; Active Next Target: `v0.2.0`) |
| **Lifecycle State** | [`active.state`](active.state) (`Tier A (4-Folder)`) |
| **Project Charter** | [`Dev/docs/CHARTER.md`](Dev/docs/CHARTER.md) |
| **License** | `MPL-2.0` ([`LICENSE`](LICENSE)) |
| **Tech Stack** | Python 3.12+ (target `v0.2.0`; `3.11+` on `v0.1.23-hf.1`), Starlette/Uvicorn, Win32 System Tray, Chromium/Edge App Mode, MKVToolNix, FFmpeg, Tesseract, `faster-whisper`, C# .NET 8 `WinExe` (`Redroom.exe` Root Launcher & Dark GUI Installer), `Foundation` SDK |
| **Web Dashboard Port** | `http://127.0.0.1:5180` (Tailscale Serve HTTPS: `:8580`) |
| **Target Install Root** | `%LOCALAPPDATA%\Programs\StreamItAll\Mother\Redroom\` (opt-in `--migrate-legacy` from legacy installs) |

---

## 1. What It Is & Core Goal

Redroom is a local-first, autonomous physical-media ingestion appliance for Windows, operating as a background daemon, Win32 system tray service, and **Sister-App Web Dashboard (`:5180`)**. Built to eliminate manual filename guesswork and routine cloud AI costs, Redroom watches local disc-rip intake folders (`.mkv`), probes container streams and chapters, matches movies and TV episodes against TheTVDB (aired ordering) and TMDB caches, extracts and OCRs or transcribes embedded dialogue into an 8-role subtitle suite, losslessly splits play-all compilations, and promotes CRC32-verified masters into cleanly structured Plex/Jellyfin libraries using isolated **`<Edition>` subfolders** (`Movies/<Title> (<Year>)/<Edition>/` and `TV Shows/<Show> (<Year>)/Season XX/<Show> (<Year>) - SxxExx/<Edition>/`) and a unified **`Extras/`** folder.

Redroom follows a **Local-First, Lossless Hierarchy** governed by [`Dev/docs/CHARTER.md`](Dev/docs/CHARTER.md): fast deterministic heuristics, local OCR (Tesseract), and local speech-to-text (`faster-whisper`) resolve routine rips offline with zero cloud dependencies. Only when algorithmic confidence drops below threshold does Redroom escalate to optional forensic inspection—and Redroom strictly avoids video re-encoding (owned by `Housekeeping`) and general media server playback (owned by Plex/Jellyfin).

---

## 2. Quickstart & Operational Commands

### Desktop Dashboard & Background Daemon
Open the chromeless Web Dashboard (which starts the background daemon in `<1.5s`, hydrates staged items and library caches asynchronously, runs Auto-Promote for verified items, and starts the tray icon when standalone):
```powershell
# Launch desktop app window (zero console flash)
.\Redroom.exe

# Start background daemon without opening a browser window
.\Redroom.exe --no-browser

# Or invoke directly via Python module (supports --managed-by-mother / --managed-by-suite)
python -m redroom open
```

### Daemon Lifecycle Management
Operational helpers live in [`Dev/scripts/`](Dev/scripts/):
```powershell
# Check daemon health and :5180 status
.\Redroom.exe status

# Start or stop the background service
.\Redroom.exe serve --daemon
.\Redroom.exe stop
```

<details>
<summary>CLI commands, path isolation flags, and developer test invocation</summary>

`Redroom.exe` and `python -m redroom` support explicit runtime isolation flags (`--data-dir`, `--config`, `--log-dir`, `--dry-run`, `--tray-only`, `--no-browser`) and `APP_ISOLATED_TEST=1` so tests never touch live runtime directories:
```powershell
# Display active version
.\Redroom.exe --version

# Isolated dry-run scan in a temporary directory
$env:APP_ISOLATED_TEST = "1"
.\Redroom.exe --data-dir "$env:TEMP\redroom-iso\data" --log-dir "$env:TEMP\redroom-iso\logs" scan

# Scan, stage, promote, split, or normalize multi-part rips
python -m redroom scan --source "<path-to-rips>" --scratch "<path-to-scratch>"
python -m redroom stage --subtitles full --ai-mode tiered --priority normal --threshold 98
python -m redroom promote --all --keep-source
python -m redroom split "compilation.mkv" --chapters "7" --scratch "<path-to-scratch>"
python -m redroom multipart-normalize --target "<path-to-show-folder>"
python -m redroom multipart-merge --target "<path-to-show-folder>"

# Run isolated unit tests from Dev\
$env:APP_ISOLATED_TEST = "1"
python -m unittest discover -s tests -p "test_*.py"
```

</details>

---

## 3. Architecture At a Glance

- **Hybrid Appliance:** Native signed `Redroom.exe` root launcher + background Python daemon (`<1.5s` socket bind, two-phase async hydration) + Win32 system tray + chromeless desktop window / mobile PWA (`:5180`) + Typer CLI.
- **Core Pipeline (`Dev/redroom/core/`):** Container/chapter probing (`prober.py`), progressive multi-signal matching (`matcher.py`), TheTVDB (aired) alignment & multi-story unrolling (`tvdb_alignment.py`), lossless compilation splitting (`splitter.py`), multi-part normalization & stitching (`multipart.py`), 8-role subtitle demuxing/OCR/ASR (`subtitles.py`, `subtitle_ocr.py`, `asr.py`), non-destructive `.srt` MKV track injection (`subtitle_injector.py`), fast `os.scandir()` library scanner & rung grouping (`library_scanner.py`, `library_index.py`), CRC32 promotion ledger (`integrity.py`), and `.hklock`/`.mkv.hash` coexistence (`coexistence.py`).
- **Web & Sister-App Layer (`Dev/redroom/web/`):** Starlette ASGI server (`56` REST routes + SSE `/api/v1/events`), multi-track isolated progress (`pipeline`, `promotion`, `solver`), Smart Heavy-Load Auto-Deferral scheduler, 5-tier Win32 task priorities, locked `100dvh` Obsidian/Crimson shell with docked bottom terminal, mobile bottom nav, and built-in match/subtitle QA previewer.
- **Sister-App Coexistence:** Coordinates cleanly with `Mother` (`:5100`), `Housekeeping` (`:5178`), `ShadowLibrary` (`:5179`), and `Greenroom` (`:8420`) via `.hklock` volume locks, `.mkv.hash` CRC32 sidecars, `.coexistence.json`, and `suite.manifest.json`.

---

## 4. Project Structure & Living Documentation

- `Dev/` — Source code (`redroom/`, `launcher/`, `installer/`), unit tests (`tests/`), scripts, and technical manuals
- `Builds/` — Local compiled builds (gitignored)
- `Releases/` — Packaged release bundles (gitignored)
- `Archive/` — Compressed version snapshots (gitignored)

### Root Documents
- [**`FEATURES.md`**](FEATURES.md) — Current capabilities, entry points, and planned milestones
- [**`ROADMAP.md`**](ROADMAP.md) — Strategic horizon (`v0.2.0 -> v0.3.0 -> v0.4.0 -> v1.0.0 GA -> v2.0.0`)
- [**`CHANGELOG.md`**](CHANGELOG.md) — Versioned technical release ledger

### Manuals & Charter (`Dev/docs/`)
- [**`CHARTER.md`**](Dev/docs/CHARTER.md) — Project mission, non-goals, ownership seams, and steering heuristics
- [**`ARCHITECTURE.md`**](Dev/docs/ARCHITECTURE.md) — System context, module graph, data flow, and ADRs
- [**`USER_GUIDE.md`**](Dev/docs/USER_GUIDE.md) — End-user setup, dashboard tour, workflows, and troubleshooting
- [**`OPERATIONS.md`**](Dev/docs/OPERATIONS.md) — Install topology, CLI/env reference, logs, backups, and playbooks
- [**`INTERFACES.md`**](Dev/docs/INTERFACES.md) — Auth model, REST/SSE APIs, CLI commands, and file/sidecar contracts

---

## 5. License & Legal

- **License:** Distributed under the **Mozilla Public License 2.0 (`MPL-2.0`)** — see [`LICENSE`](LICENSE).
- **BYO-Media & External Tools Disclaimer:** Redroom operates strictly on user-supplied local `.mkv` files from legally owned physical media. It does not bundle copyrighted media, decryption keys, or third-party binaries (`MKVToolNix`, `FFmpeg`, `SubtitleEdit`, `Tesseract`, `MakeMKV`), and is not affiliated with Plex, Jellyfin, TMDB, TheTVDB, or MakeMKV.
- **Release Channels:** Pre-1.0 beta builds and future GA releases distribute strictly through **GitHub Releases** and **Discord** release announcements (never Google Drive mirrors).
