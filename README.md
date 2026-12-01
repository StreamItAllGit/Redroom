<div align="center">

<img src="Dev/redroom/web/static/icons/icon-192.png" alt="Redroom Logo" width="96" />

# Redroom

Autonomous physical-media disc-rip ingestion, 8-role subtitle OCR/ASR, episode/movie matching, lossless compilation splitting, and CRC32-verified library promotion appliance for Windows.

[![CI Build & Tests](https://img.shields.io/github/actions/workflow/status/StreamItAllGit/Redroom/ci.yml?branch=main&label=CI&style=flat-square)](https://github.com/StreamItAllGit/Redroom/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/StreamItAllGit/Redroom?include_prereleases&label=Release&style=flat-square&color=ef4444)](https://github.com/StreamItAllGit/Redroom/releases)
[![License: MPL-2.0](https://img.shields.io/badge/license-MPL--2.0-10b981?style=flat-square)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB?style=flat-square)](https://www.python.org/downloads/)
[![Platform: Windows x64](https://img.shields.io/badge/platform-Windows%20x64-0ea5e9?style=flat-square)](https://github.com/StreamItAllGit/Redroom/releases)

</div>

> **Status:** `Beta (Pre-1.0)` — Current Release `v0.2.1` (Public Beta Ready; Held Locally Pending Maintainer Review) | Next Target `v0.3.0` | Major Goal `v1.0.0` GA

| Key | Value |
| :--- | :--- |
| **Version** | `v0.2.1` (Next Milestone: `v0.3.0`) |
| **Lifecycle State** | [`active.state`](active.state) |
| **Project Charter** | [`Dev/docs/CHARTER.md`](Dev/docs/CHARTER.md) |
| **License** | `MPL-2.0` ([`LICENSE`](LICENSE)) |
| **Tech Stack** | Python 3.12+, Starlette/Uvicorn, Win32 System Tray, Chromium/Edge App Mode, MKVToolNix, FFmpeg, Tesseract, `faster-whisper` (`ctranslate2`), C# .NET 8 `WinExe` (`Redroom.exe` Root Launcher & `StandardInstallerHost` Dual-Installer), `Foundation` v0.5.5 SDK |
| **Web Dashboard Port** | `http://127.0.0.1:5180` (Suite proxy: `/app/redroom/` | Tailscale Serve HTTPS: `:8580`) |
| **Default Install Root** | `%LOCALAPPDATA%\Programs\StreamItAll\Mother\Redroom\` (opt-in `--migrate-legacy` from legacy installs) |

---

## 1. What It Is & Core Goal

Redroom is a local-first, autonomous physical-media ingestion appliance for Windows, operating as a background daemon, Win32 system tray service, and **Sister-App Web Dashboard (`:5180`, `/app/redroom/`)**. Built to eliminate manual filename guesswork and routine cloud AI costs, Redroom watches local disc-rip intake folders (`.mkv`), probes container streams and chapters, matches movies and TV episodes against TheTVDB (aired ordering) and TMDB caches, extracts and OCRs or transcribes embedded dialogue into an 8-role subtitle suite, losslessly splits play-all compilations, and promotes CRC32-verified masters into cleanly structured Plex/Jellyfin libraries using isolated **`<Edition>` subfolders** (`Movies/<Title> (<Year>)/<Edition>/` and `TV Shows/<Show> (<Year>)/Season XX/<Show> (<Year>) - SxxExx/<Edition>/`) and a unified **`Extras/`** folder.

Redroom follows a **Local-First, Lossless Hierarchy** governed by [`Dev/docs/CHARTER.md`](Dev/docs/CHARTER.md): fast deterministic heuristics, local OCR (Tesseract), and local speech-to-text (`faster-whisper` over `ctranslate2`, requiring zero `torch` runtime dependencies) resolve routine rips offline with zero cloud dependencies. Only when algorithmic confidence drops below threshold does Redroom escalate to optional forensic inspection—and Redroom strictly avoids video re-encoding (owned by `Housekeeping`) and general media server playback (owned by Plex/Jellyfin).

---

## 2. Quickstart, Installation & Operational Commands

### End-User Installation (`Windows x64`)
1. Download **`Redroom-Setup-v<Version>-win-x64.exe`** (Online Setup), **`Redroom-Offline-Setup-v<Version>-win-x64.exe`** (Offline Setup with embedded relocatable Python 3.13 + wheelhouse), or **`Redroom-v<Version>-win-x64-Portable.zip`** from [GitHub Releases](https://github.com/StreamItAllGit/Redroom/releases) and verify against `SHA256SUMS.txt`.
2. Run the setup executable (defaults to `%LOCALAPPDATA%\Programs\StreamItAll\Mother\Redroom\`; supports `--suite-dir`, `--profile lightweight|full|custom`, and opt-in `--migrate-legacy`).
3. Launch `Redroom.exe` to open the desktop dashboard or browse to `http://127.0.0.1:5180`.

### Desktop Dashboard & Background Daemon
```powershell
# Launch desktop app window (zero console flash)
.\Redroom.exe

# Start background daemon without opening a browser window
.\Redroom.exe --no-browser

# Or invoke directly via Python module (supports --managed-by-suite, --suite-id, --bind)
python -m redroom open
```

### Build From Source & Run Isolated Tests
```powershell
git clone https://github.com/StreamItAllGit/Redroom.git
cd Redroom

# 1. Stage pinned Foundation v0.5.5 SDK into Dev\lib\ (see CONTRIBUTING.md)
# 2. Create a Python >= 3.12 virtual environment and install runtime + dev dependencies
python -m venv Dev\.venv
Dev\.venv\Scripts\python.exe -m pip install --upgrade pip
Dev\.venv\Scripts\pip.exe install -r Dev\requirements.txt
Dev\.venv\Scripts\pip.exe install ruff mypy

# 3. Run linter, type checks on extracted v0.2.0 modules, and isolated unit tests
Dev\.venv\Scripts\python.exe -m ruff check Dev\redroom Dev\tests
Dev\.venv\Scripts\python.exe -m mypy --config-file Dev\pyproject.toml `
  Dev\redroom\core\hashing.py Dev\redroom\core\secrets_dpapi.py `
  Dev\redroom\core\settings_v2.py Dev\redroom\core\quarantine_store.py `
  Dev\redroom\web\subpath_proxy.py

$env:APP_ISOLATED_TEST = "1"
$env:PYTHONPATH = "$PWD\Dev;$PWD\Dev\lib"
Dev\.venv\Scripts\python.exe -m unittest discover -s Dev\tests -p "test_*.py" -v
Remove-Item Env:APP_ISOLATED_TEST
Remove-Item Env:PYTHONPATH

# 4. Build .NET 8 Launcher and Installer (zero warnings required)
dotnet build Dev\launcher\Redroom.Launcher.csproj -c Release -warnaserror
dotnet build Dev\installer\Redroom.Installer.csproj -c Release -warnaserror
```

<details>
<summary>CLI subcommands and runtime path isolation flags</summary>

`Redroom.exe` and `python -m redroom` support explicit runtime isolation flags (`--data-dir`, `--config`, `--log-dir`, `--bind`, `--port`, `--managed-by-suite`, `--suite-id`, `--dry-run`, `--tray-only`, `--no-browser`) and `APP_ISOLATED_TEST=1` so automated tests never touch live runtime directories:
```powershell
# Display active version
.\Redroom.exe --version

# Isolated dry-run scan in a temporary directory
$env:APP_ISOLATED_TEST = "1"
.\Redroom.exe --data-dir "$env:TEMP\redroom-iso\data" --log-dir "$env:TEMP\redroom-iso\logs" scan

# Check daemon health and :5180 status
.\Redroom.exe status
.\Redroom.exe serve --daemon
.\Redroom.exe stop

# Scan, stage, promote, split, or normalize multi-part rips
python -m redroom scan --source "<path-to-rips>" --scratch "<path-to-scratch>"
python -m redroom stage --subtitles full --ai-mode tiered --priority normal --threshold 98
python -m redroom promote --all --keep-source
python -m redroom split "compilation.mkv" --chapters "7" --scratch "<path-to-scratch>"
python -m redroom multipart-normalize "<path-to-show-folder>" --dry-run
python -m redroom multipart-merge "<path-to-part1.mkv>" "<path-to-part2.mkv>" --output "<merged.mkv>"
```

</details>

---

## 3. Architecture At a Glance

- **Hybrid Appliance:** Thin signed `Redroom.exe` root launcher (`Foundation.Launcher.RootLauncherHost`) + relocatable embedded Python 3.13 offline runtime + background Python daemon (`<1.5s` socket bind, two-phase async hydration) + Win32 system tray + chromeless desktop window / mobile PWA (`:5180` and `/app/redroom/` subpath reverse proxy) + Typer CLI.
- **Core Pipeline (`Dev/redroom/core/`):** Container/chapter probing (`prober.py`), progressive multi-signal matching (`matcher.py`), TheTVDB (aired) alignment & multi-story unrolling (`tvdb_alignment.py`), lossless compilation splitting (`splitter.py`), multi-part normalization & stitching (`multipart.py`), 8-role subtitle demuxing/OCR/ASR (`subtitles.py`, `subtitle_ocr.py`, `asr.py` via `ctranslate2`), non-destructive `.srt` MKV track injection (`subtitle_injector.py`), fast `os.scandir()` library scanner & rung grouping (`library_scanner.py`, `library_index.py`), CRC32 promotion ledger (`integrity.py`, `hashing.py`), granular `v2` settings (`settings_v2.py` -> `data/config/settings*.json`), Windows DPAPI secret vault (`secrets_dpapi.py` -> `data/secrets.dpapi`), quarantine ledger (`quarantine_store.py`), and `PidSentinelLock` coexistence (`coexistence.py`).
- **Web & Sister-App Layer (`Dev/redroom/web/`):** Starlette ASGI server with subpath reverse-proxy normalization (`subpath_proxy.py`, `network.py`, `static/subpath-base.js`, `X-Forwarded-Prefix` + `MOTHER_GATEWAY_URL` origin fallback), pure-ASGI `RedroomAuthMiddleware`, GZip-bypassed SSE `/api/v1/events` (`10s` keepalive), multi-track isolated progress (`pipeline`, `promotion`, `solver`), Smart Heavy-Load Auto-Deferral scheduler, 5-tier Win32 task priorities, locked `100dvh` Obsidian/Crimson shell with docked bottom terminal, and built-in HTTP `206` match/subtitle QA previewer.
- **Sister-App Coexistence:** Coordinates cleanly with `Mother` (`:5100`, `/app/redroom/`), `Housekeeping` (`:5178`), `ShadowLibrary` (`:5179`), and `Greenroom` (`:8420`) via `PidSentinelLock` `.hklock` volume locks, `.mkv.hash` CRC32 sidecars, `.coexistence.json`, and `Dev/suite.manifest.json` (`schemaVersion: 2`).

---

## 4. Project Structure & Documentation

- `Dev/` — Source code (`redroom/`, `launcher/`, `installer/`), unit tests (`tests/`), packaging scripts (`scripts/`), config example (`config/settings.example.json`), IDE workspace (`Redroom.code-workspace`), and technical manuals (`docs/`).
- `Builds/` — Local compiled builds (gitignored).
- `Releases/` — Packaged 8-file release bundles (gitignored).
- `Archive/` — Compressed version snapshots (gitignored).

### Root & Community Files
- [**`FEATURES.md`**](Dev/docs/FEATURES.md) — Current capabilities, entry points, and planned milestones
- [**`ROADMAP.md`**](Dev/docs/ROADMAP.md) — Strategic horizon (`v0.2.0 -> v0.3.0 -> v0.4.0 -> v1.0.0 GA -> v2.0.0`)
- [**`CHANGELOG.md`**](CHANGELOG.md) — Versioned technical release ledger
- [**`SECURITY.md`**](.github/SECURITY.md) — Vulnerability disclosure policy, DPAPI secret scope, and containment model
- [**`CONTRIBUTING.md`**](.github/CONTRIBUTING.md) — Environment setup, SDK acquisition, lint/type/test commands, and PR rules
- [**`CODE_OF_CONDUCT.md`**](.github/CODE_OF_CONDUCT.md) — Contributor Covenant v2.1 community standards

### Technical Manuals & Charter (`Dev/docs/`)
- [**`CHARTER.md`**](Dev/docs/CHARTER.md) — Project mission, non-goals, ownership seams, and steering heuristics
- [**`ARCHITECTURE.md`**](Dev/docs/ARCHITECTURE.md) — System context, module graph, data flow, and ADRs
- [**`USER_GUIDE.md`**](Dev/docs/USER_GUIDE.md) — End-user setup, dashboard tour, workflows, and troubleshooting
- [**`OPERATIONS.md`**](Dev/docs/OPERATIONS.md) — Install topology, CLI/env reference, logs, backups, and playbooks
- [**`INTERFACES.md`**](Dev/docs/INTERFACES.md) — Auth model, subpath proxy, REST/SSE APIs, CLI commands, and sidecar contracts

---

## Code Signing Policy

Free code signing provided by [SignPath.io](https://signpath.io/), certificate by [SignPath Foundation](https://signpath.org/).

- **Authors:** Repository contributors and maintainers ([`@StreamItAllGit`](https://github.com/StreamItAllGit))
- **Reviewers:** Repository maintainers ([`@StreamItAllGit`](https://github.com/StreamItAllGit))
- **Approvers:** Repository owners ([`@StreamItAllGit`](https://github.com/StreamItAllGit))
- **Privacy Policy:** This program will not transfer any information to other networked systems unless specifically requested by the user or the person installing or operating it.

---

## License & Legal

- **License:** Distributed under the **Mozilla Public License 2.0 (`MPL-2.0`)** — see [`LICENSE`](LICENSE) (`app\LICENSE` in packaged builds).
- **BYO-Media & External Tools Disclaimer:** Redroom operates strictly on user-supplied local `.mkv` files from legally owned physical media. It does not bundle copyrighted media, decryption keys, or third-party binaries (`MKVToolNix`, `FFmpeg`, `SubtitleEdit`, `Tesseract`, `MakeMKV`), and is not affiliated with Plex, Jellyfin, TMDB, TheTVDB, or MakeMKV.
- **Release Channels:** Pre-1.0 beta builds and future GA releases distribute strictly through **GitHub Releases** and **Discord** release announcements.
