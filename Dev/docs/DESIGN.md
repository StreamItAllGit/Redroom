# Product Design Document: Redroom

- **Design Profile:** `DESKTOP_SUITE / LAB` (`SIS`)
- **Current Shipped Baseline:** `v0.2.1` (`Implemented`)
- **Active Target Horizon:** `v0.3.0` (`Locked for v0.3.0`)
- **Charter & Roadmap Anchors:** [CHARTER.md](CHARTER.md) · [ROADMAP.md](../../ROADMAP.md) · [ARCHITECTURE.md](ARCHITECTURE.md)

---

## 1. Product Vision & Core Capabilities

Autonomous physical-media disc-rip ingestion, 8-role subtitle OCR/ASR, episode/movie matching, lossless compilation splitting, and CRC32-verified library promotion appliance for Windows.

### Shipped & Scoped Capability Pillars
- **Hybrid Appliance:** Thin signed `Redroom.exe` root launcher (`Foundation.Launcher.RootLauncherHost`) + relocatable embedded Python 3.13 offline runtime + background Python daemon (`<1.5s` socket bind, two-phase async hydration) + Win32 system tray + chromeless desktop window / mobile PWA (`:5180` and `/app/redroom/` subpath reverse proxy) + Typer CLI.
- **Core Pipeline (`Dev/redroom/core/`):** Container/chapter probing (`prober.py`), progressive multi-signal matching (`matcher.py`), TheTVDB (aired) alignment & multi-story unrolling (`tvdb_alignment.py`), lossless compilation splitting (`splitter.py`), multi-part normalization & stitching (`multipart.py`), 8-role subtitle demuxing/OCR/ASR (`subtitles.py`, `subtitle_ocr.py`, `asr.py` via `ctranslate2`), non-destructive `.srt` MKV track injection (`subtitle_injector.py`), fast `os.scandir()` library scanner & rung grouping (`library_scanner.py`, `library_index.py`), CRC32 promotion ledger (`integrity.py`, `hashing.py`), granular `v2` settings (`settings_v2.py` -> `data/config/settings*.json`), Windows DPAPI secret vault (`secrets_dpapi.py` -> `data/secrets.dpapi`), quarantine ledger (`quarantine_store.py`), and `PidSentinelLock` coexistence (`coexistence.py`).
- **Web & Sister-App Layer (`Dev/redroom/web/`):** Starlette ASGI server with subpath reverse-proxy normalization (`subpath_proxy.py`, `network.py`, `static/subpath-base.js`, `X-Forwarded-Prefix` + `MOTHER_GATEWAY_URL` origin fallback), pure-ASGI `RedroomAuthMiddleware`, GZip-bypassed SSE `/api/v1/events` (`10s` keepalive), multi-track isolated progress (`pipeline`, `promotion`, `solver`), Smart Heavy-Load Auto-Deferral scheduler, 5-tier Win32 task priorities, locked `100dvh` Obsidian/Crimson shell with docked bottom terminal, and built-in HTTP `206` match/subtitle QA previewer.
- **Sister-App Coexistence:** Coordinates cleanly with `Mother` (`:5100`, `/app/redroom/`), `Housekeeping` (`:5178`), `ShadowLibrary` (`:5179`), and `Greenroom` (`:8420`) via `PidSentinelLock` `.hklock` volume locks, `.mkv.hash` CRC32 sidecars, `.coexistence.json`, and `Dev/suite.manifest.json` (`schemaVersion: 2`).
- `Dev/` — Source code (`redroom/`, `launcher/`, `installer/`), unit tests (`tests/`), packaging scripts (`scripts/`), config example (`config/settings.example.json`), IDE workspace (`Redroom.code-workspace`), and technical manuals (`docs/`).
- `Builds/` — Local compiled builds (gitignored).

---

## 2. User Workflows, Information Architecture & Resilience

- **High-Signal Dark Workspace:** Organizes primary workflows into scannable views with responsive desktop/mobile bounds (`0` horizontal overflow), clear status indicators, and keyboard-friendly navigation.
- **Local-First Persistence & Coexistence:** Stores runtime state atomically with `.bak` recovery, loopback-only HTTP/IPC bindings, and clean `--data-dir` / `--port` overrides.
- **Ecosystem Parity:** Integrates cleanly with sibling suite hosts and shared telemetry/task surfaces without spawning redundant background processes.

---

## 3. Data, Configuration & Failure-Mode Contracts

- **Configuration Precedence:** Explicit CLI flags (`--data-dir`, `--config`, `--log-dir`, `--port`) override environment variables, which override local workspace defaults—ensuring automated tests never touch live production state.
- **Graceful Degradation:** Missing optional inputs, offline endpoints, or corrupted local cache files surface clear recovery guidance rather than silent data loss or unhandled crashes.

---

## 4. Design Change Log

- **`2026-11-30` (`v0.2.0` -> `v0.3.0`):** Synthesized baseline living design specification from shipped architecture, feature registry, and roadmap horizons.
