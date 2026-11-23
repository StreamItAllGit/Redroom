# Redroom — Strategic Horizon & Living Roadmap

> **Shipped Baseline:** `v0.1.23-hf.1` (`2026-11-15`, Beta Pre-1.0) | **Active Target:** `v0.2.0` | **Major Destination:** `v1.0.0` GA -> `v2.0.0` Summit  
> **Project Charter:** [`Dev/docs/CHARTER.md`](Dev/docs/CHARTER.md) | **Release History:** [`CHANGELOG.md`](CHANGELOG.md)

This roadmap defines the North Star goal, active milestone, upcoming minor stepping stones toward `v1.0.0` GA and `v2.0.0`, completed history, and parked concepts for **Redroom**. All milestones are governed by [`Dev/docs/CHARTER.md`](Dev/docs/CHARTER.md): Redroom remains strictly a local-first, lossless physical-media ingestion appliance (never a media streaming server and never a video transcoder).

---

## 1. North Star Goal

Deliver a local-first, autonomous physical-media ingestion appliance for Windows that turns raw local `.mkv` disc rips into accurately identified, TheTVDB/TMDB-aligned, edition-isolated, 8-role subtitled, and CRC32-verified Plex/Jellyfin libraries—running cleanly offline by default with zero required cloud AI packages, zero destructive edits, seamless `Mother` suite integration, and zero-conflict coexistence with `Housekeeping`, `ShadowLibrary`, and `Greenroom`.

```mermaid
flowchart LR
    V0123["v0.1.23-hf.1\nShipped Baseline"] --> V020["v0.2.0\nFoundation v0.5.5, Mother v0.3.0\n& Public Beta Readiness"]
    V020 --> V030["v0.3.0\nModular SLOC Sweep, Pluggable AI\n& Dual-Transport FastMCP"]
    V030 --> V040["v0.4.0\nMother Staged Updater Quiesce\n& Resilience Hardening"]
    V040 --> V100["v1.0.0 GA\nMulti-Disc Soak, Contract Freeze\n& Authorized Cutover"]
    V100 --> V110["v1.1.0\nWaveform & Chapter\nBoundary Studio"]
    V110 --> V120["v1.2.0\nBatch Extras & Multi-Disc\nSeason Assembly"]
    V120 --> V130["v1.3.0\nGreenroom Catalog &\nIntegrity Sync"]
    V130 --> V200["v2.0.0 Summit\nOpt-In MakeMKV Drive\nOrchestration"]
```

---

## 2. Active In-Dev Milestone: `v0.2.0` — `Foundation v0.5.5` Convergence, `Mother v0.3.0` Nesting, Clean E2E & Public Beta Readiness

- **Cornerstone Theme:** Align Redroom with the `Foundation v0.5.5` + `Mother v0.3.0` suite baseline, close all open test/crash/packaging defects, prove Two-Build Stage 2 4-Drive Sandbox E2E, and complete full clean-room public-OSS readiness while keeping GitHub repository visibility private (`isPublicRepo: false`) until explicit operator sign-off.
- **Pre-Plan Schema Gate:** Register canonical `v2` `data/config/settings*.json` pipeline and scheduler load-guard keys in the shared schema dictionary before locking the `v0.2.0` implementation plan (reusing existing `leaveMultipartFilesSplit`, `autoMergeMultipartMedia`, `hashFilePlacement`, and `shouldAutoAlignSisterApps` without synonym drift).
- **Target Deliverables:**
  - [ ] **Python `>=3.12`, `Foundation v0.5.5` SDK Sync & Granular Settings/DPAPI:** Bump `Dev/pyproject.toml` to `requires-python = ">=3.12"`, fix broken `readme` path, remove redundant `torch` from core dependencies (relying on `ctranslate2`), move `google-antigravity` to `[project.optional-dependencies]`, single-source `requirements.txt`, untrack `Dev/lib/*.dll` and `*.xml`, remove duplicate `Dev/redroom/foundation_core/` and `Dev/foundation_core.py` (extracting local `hashing.py` and migrating `_is_pid_alive` to `get_process_state`), adopt `GranularSettingsStore` (`data/config/settings*.json` with stepwise `v1 -> v2` non-destructive import from legacy `config.json`), fix `_default_data_home()` so fresh installs never escape to `~/.mkv-episode-matcher`, upgrade `.hklock` to `PidSentinelLock` + `data/quarantine/quarantine.manifest.json` (`schemaVersion: 2`), and ship a wire-compatible local `redroom/core/secrets_dpapi.py` (`data/secrets.dpapi` with graceful wrong-user/portable recovery and plaintext scrub from config snapshots and diagnostic bundles) alongside an upstream Foundation proposal.
  - [ ] **`StandardInstallerHost` Dual-Installer (`8`-File Bundle) & Thin Python Launcher:** Collapse the custom 2,748-line C# installer onto `Foundation.Installer` `StandardInstallerHost` + declarative `installer.manifest.json` (`schemaVersion: 2`) defaulting to `%LOCALAPPDATA%\Programs\StreamItAll\Mother\Redroom\` with `--suite-dir`, `--profile` (`full`/`lightweight`/`custom`, avoiding competing autostart under `Mother`), opt-in `--migrate-legacy`, a pre-install stop hook for system-Python daemons, and a relocatable Python runtime/wheelhouse for air-gapped Offline Setup and Portable ZIP. Keep thin `Dev/launcher/Program.cs` reusing `RootLauncherHost` path helpers, strip hardcoded `C:\Python313`/`C:\Python312`, enforce Release fail-closed `ExitCode = 2` on `--automation-port` and `ExitCode = 3` on `SandboxEnvironmentSeam` escapes, stage `app/LICENSE` with zero `AGENTS.md` in `Builds/v0.2.0/`, and emit the 8-file Online + Offline + Portable release bundle (2-channel releases: GitHub Releases `--prerelease` + Discord; zero Google Drive uploads).
  - [ ] **`Mother v0.3.0` Subpath Reverse Proxy (`/app/redroom/`) & Manifest v2 Parity:** Normalize `Dev/suite.manifest.json` to strict `camelCase` (`schemaVersion: 2`, `sdkVersion: "0.5.5"`, `minSuiteVersion: "0.3.0"`, `spdxLicense: "MPL-2.0"`, `brandAccent: "#ef4444"`, `gatewayBasePath: "/app/redroom"`, `residency` `warm`/`cold`/`disabled`, `--managed-by-suite`, relative endpoints including `POST /api/v1/jobs/stop-all`, `GET /api/v1/system/drives`, and `POST /api/v1/system/doctor/run`), and retire duplicate `Dev/mother.manifest.json`. Fix all 6 subpath proxy gaps: relative `./` URLs in `index.html`, `BASE_PREFIX`/`apiUrl()` across JS modules, `/\/api\//` bypass in `sw.js` + scoped `manifest.webmanifest`, `X-Forwarded-Prefix` support in `web/media.py` URL synthesis, `/api/v1/events` SSE bypass in `_MediaSafeGZipMiddleware` with `<15s` keepalives, and pure ASGI auth middleware so client disconnects cleanly terminate preview `ffmpeg` workers.
  - [ ] **Open Defect Remediation & Extract-on-Touch Guard:** Fix the 3 failing legacy unit tests (`test_audit_compliance.py`, `test_rc17`, `test_rc18` for 4-folder `Releases/` and trimmed changelog), replace silent `except Exception: pass` around subtitle mux failure in `core/integrity.py`, route raw `typer.echo` calls in `ui/cli.py` through `_safe_echo`, clarify `[Promote Rollback] Master collision` recovery guidance, retire loose `Dev/REDROOM_HELPER.md` and `Dev/Launch.bat`, add `Dev/Redroom.code-workspace`, and enforce net-SLOC reduction on every touched monolith (`>600` SLOC) with 4-line `@module` headers on new files.
  - [ ] **Clean-Room Public Beta Polish & Two-Build Stage 2 4-Drive Sandbox E2E:** Add `Dev/config/settings.example.json`, scrub personal paths/handles/local `file:///` links across code, tests, UI, scripts, and all 4 Manual Shelf docs, ship root `SECURITY.md`, `CONTRIBUTING.md`, `.github/` templates, `ci.yml`, conditional SignPath `release.yml`, and visibility-gated `pages.yml`, stage a human-gated `git-filter-repo` dry-run manifest (keeping `isPublicRepo: false` until explicit flip), and add `Dev/scripts/run_stage2_sandbox_e2e.ps1` streaming over `exebox-stream` (`http://127.0.0.1:5005`) across Offline Setup, Online Setup (including HTTP `404`/tampered-hash fail-closed tests), Portable ZIP relocation, `Mother` `/app/redroom/` proxy playback/SSE, DPAPI cross-restart persistence, and Desktop/Mobile screenshots with `hostDiffCount == 0`.
- **Verification Criteria:**
  - Stage 1: `270+` isolated `unittest` tests (`APP_ISOLATED_TEST=1`, `0` warnings), clean `pip install .` without `google-antigravity` or `torch`, DPAPI wrong-user recovery tests, `/app/redroom/` ASGI/SSE/HTTP-206 tests, and Release `ExitCode = 2` / Sandbox `ExitCode = 3` guards.
  - Stage 2: Two-Build 4-Drive Sandbox E2E (`Offline`, `Online`, `Portable`, live `Mother` `/app/redroom/` proxy, cross-restart settings/DPAPI round-trip, inspected `exebox-stream` PNGs, zero host leaks).

---

## 3. Upcoming Milestones

### Horizon 1.0: Road to General Availability (`v0.3.0 -> v1.0.0`)

#### `v0.3.0` — Modular SLOC Sweep, Pluggable AI Providers & Dual-Transport FastMCP (`redroom.mcp`)
- **Cornerstone Theme:** Bring the entire codebase cleanly within `250/400/600` code-only SLOC boundaries, eliminate silent exception swallowing, decouple AI escalation into hardened pluggable providers, and expose declarative FastMCP tools for companion apps.
- **Pre-Plan Schema Gate:** Extend `aiProviderKind` (`openai_compatible`, `gemini`, `mcp`) and register `settings.ai.json`, FastMCP (`isMcpServerEnabled`, `mcpTransportMode`, `mcpHttpPath`), and telemetry keys in the shared schema dictionary.
- **Wave 1 — Modularization, Exception Hygiene & Hardened Pluggable AI:**
  - [ ] **Full `250/400/600` SLOC Decomposition:** Split all 18 oversized Python modules (`antigravity_bridge.py`, `orchestrator.py`, `pipeline.py`, `config.py`, `forensic_sandbox.py`, `subtitles.py`, `matcher.py`, `integrity.py`, `server.py`, `cli.py`, `media.py`, `parity.py`, `tray.py`, `daemon.py`, `splitter.py`, `asr.py`, `watcher.py`, `auth.py`) and 3 Web UI monoliths (`app.js`, `styles.css`, `index.html`) into cohesive `<= 380` SLOC slices under `redroom/core/` and `redroom/features/{ingestion,subtitles,matching,integrity,ai,web,mcp}/` with compatibility re-exports and 4-line `@module` headers.
  - [ ] **Silent Exception Cleanup (`212+` Handlers):** Replace bare `except: pass` blocks with narrow `contextlib.suppress(...)` for benign OS cleanup races and structured `RollingLogSink` warnings/diagnostics everywhere else.
  - [ ] **Pluggable Optional `AIProvider` & Tier 4 Sandbox Security Hardening:** Separate provider-agnostic forensic tools from transport adapters (`openai_compatible`, `gemini`, `ollama`, `mcp_client`, optional `antigravity_optional`), scrub `os.environ` passed to sandbox scripts to a minimal allowlist, close host-read/outbound-socket/`ctypes` gaps in `_audit_guard`, and add per-item token/turn budgets, connect/read timeouts, HTTP `429` backoff, hallucinated-episode-ID rejection, and prompt path-PII redaction.
- **Wave 2 — Dual-Transport FastMCP & Drop Queue (`redroom.mcp`):**
  - [ ] **Native FastMCP Server & Atomic Drops (`data/drops/inbox/`):** Expose dual-transport FastMCP (`stdio` + loopback HTTP/SSE `/mcp` and `/api/v1/apps/redroom/mcp`) sharing the exact same investigative tool callables (read-only by default; mutating actions opt-in and loopback-only), atomic `data/drops/inbox/` -> `processed/YYYY-MM/` handoff queue, and Greenroom/librarian telemetry hooks (`sync_service_telemetry`).
- **Verification Criteria:** Zero production files `> 600` SLOC (target `<= 400`), zero silent `except:` findings, mocked multi-provider + negative sandbox security unit tests, and Stage 2 Sandbox E2E verifying zero-AI deterministic match, loopback mock LLM escalation + budget cap + error banner, and live MCP tool queries over `exebox-stream`.

#### `v0.4.0` — `Mother` Staged Updater Quiesce Hooks & Multi-Disc Resilience Hardening
- **Cornerstone Theme:** Prepare Redroom for lock-safe unattended upgrades under `Mother v0.6.0` and harden concurrent multi-disc recovery under contention. *(Note: Live cross-app updater E2E depends on `Mother v0.6.0`; Redroom implements contract-compliant hooks against the shared specification.)*
- **Pre-Plan Schema Gate:** Align with `Mother`'s shared updater schema keys and register app-side quiesce/rollback fields (`isQuiescingForUpdate`, `quiesceTimeoutMs`, `rollbackSnapshotPath`).
- **Target Deliverables:**
  - [ ] **Graceful Quiesce & Drain Handshake (`POST /api/v1/system/quiesce`):** Replace the `2.5s` `os._exit(0)` hard-kill path during upgrades with a clean drain flow that pauses watcher/scheduler intake, lets active `mkvmerge` splits and atomic promotions finish and release `.hklock`, respects `.mother_update_<pid>.hklock`, flushes ledgers and SQLite WAL (`TRUNCATE`), supports `--silent --install-dir <dir> --no-launch` + `WaitForTargetUnlocked`, and exits cleanly within `<= 5000ms`.
  - [ ] **Pre-Upgrade Rollback Snapshots & Contention Hardening:** Snapshot `data/config/`, `promoted_integrity.json`, and `secrets.dpapi` cleanly with forward-compatible unknown-field preservation; stress-test stale `.hklock` PID-reuse recovery and concurrent multi-disc queue recovery.
- **Verification Criteria:** Stage 1 quiesce/busy-deferral/rollback unit tests plus Two-Build Stage 2 Upgrade & Auto-Rollback Sandbox E2E (lock-held deferral -> clean upgrade preserving settings/DPAPI/ledger -> simulated unhealthy boot auto-rollback).

#### `v1.0.0` GA — Unattended Multi-Disc Burn-In, Contract Freeze & Authorized Production Cutover
- **Cornerstone Theme:** Prove multi-hour unattended stability, freeze public `v1.0.0` contracts, and execute explicit human-gated cutover to General Availability.
- **Target Deliverables:**
  - [ ] **Memory & Endurance Fixes:** Bound `_PROBE_CACHE` in `web/media.py` with LRU eviction, verify idle ASR RAM/VRAM release and bounded SSE subscriber queues, and complete an unattended multi-disc ingestion soak (mixed TV seasons, play-all compilations, multi-part episodes, `.hklock` contention) with `0` crash bundles, flat RSS/handle curves, and `100%` `.mkv.hash` verification.
  - [ ] **Contract Freeze & Dual-Root `--migrate-legacy` Cutover:** Freeze `v1.0.0` REST `/api/v1/*`, MCP tools, `suite.manifest.json` (`v2`), and sidecar contracts; deliver opt-in `--migrate-legacy` with dry-run diff preview, pre-cutover `.7z` backup, and deterministic merge of legacy install + `~/.mkv-episode-matcher` profiles into `%LOCALAPPDATA%\Programs\StreamItAll\Mother\Redroom\`.
  - [ ] **Authorized GA Release:** Upon explicit operator sign-off, publish non-prerelease `v1.0.0` GA across GitHub Releases and Discord.

---

### Horizon 2.0: Post-`1.0` Studio & Optical Automation (`v1.1.0 -> v2.0.0`)

#### `v1.1.0` — Interactive Waveform & Visual Chapter Boundary Studio
- **Cornerstone Theme:** Visual chapter and keyframe boundary precision for tricky play-all discs.
- **Target Deliverables & Verification:** Interactive audio waveform and frame-stepped chapter boundary editor in the Web UI displaying actual nearest video keyframe snap deltas (avoiding silent GOP drift on Blu-ray/UHD splits) with bounded FFmpeg extraction memory/cancellation; verified by keyframe-math unit tests and Stage 2 interactive split E2E.

#### `v1.2.0` — Batch Extras Classifier & Multi-Disc Season Assembly
- **Cornerstone Theme:** Hands-free bonus featurette organization and multi-disc season completeness.
- **Target Deliverables & Verification:** Automated classification of DVD/BD extras (`Behind the Scenes`, `Deleted Scenes`, `Trailers`, `Interviews`, `Commentary`) inside `Extras/`, cross-disc season/boxset gap detection, and a pre-flight `mkvmerge +` stream-compatibility validator that fails closed into `keep_ptx` with clear UI diagnostics on mismatched audio/codec tracks.

#### `v1.3.0` — `Greenroom` Catalog Sync & Cross-Appliance Integrity Reconciliation
- **Cornerstone Theme:** Closed-loop catalog and checksum awareness across the media suite.
- **Target Deliverables & Verification:** Bi-directional verification between Redroom's `promoted_integrity.json` ledger and `Greenroom`'s physical-media catalog strictly over REST/MCP (with an idempotent offline retry queue when `Greenroom` is cold) plus single-pass `.mkv.hash` reconciliation with `Housekeeping` transcode rungs.

#### `v2.0.0` Summit — Zero-Touch Optical-to-Library Appliance (Opt-In External MakeMKV CLI)
- **Cornerstone Theme:** Culmination of the `1.x` series adding strictly opt-in, unbundled optical drive-tray orchestration on top of the proven post-rip pipeline.
- **Pre-Plan Schema Gate:** Register opt-in optical settings (`isOpticalAutoRipEnabled` default `false`, `makemkvconPath`, `watchedOpticalDrives`, `opticalMinTitleSeconds`, `shouldEjectOnRipComplete`).
- **Target Deliverables & Verification:** Clean-room, user-supplied `makemkvcon64.exe` child-process wrapper (zero bundled binaries or decryption code) with drive-letter-to-disc-index mapping, dual-layer spin-up tolerance, beta-key/unreadable-sector exit classification, `JobObjectGuard` instant abort on `Stop All`, and `.hklock` coordination on the intake volume—verified with mocked CLI tests and Stage 2 virtual-disc (`SANDBOX_DISC_DRIVE`) E2E.

---

## 4. Completed Milestones Summary

| Version | Date | Headline Achievement | Release Notes |
| :--- | :--- | :--- | :--- |
| **`v0.1.23-hf.1`** | 2026-11-15 | Synchronized `Foundation v0.4.1-hf.1` SDK, standardized `APP_ISOLATED_TEST=1` containment and `--tray-only`, preserved Tier 4 forensic sandbox, and transitioned container metadata to Tier A 4-Folder. | [`CHANGELOG.md`](CHANGELOG.md) |
| **`v0.1.23`** | 2026-11-11 | Preserved injected `.srt` tracks during promotion (`verify_mkv_ebml_header` guard), deduplicated remuxes (`is_mkv_srt_injection_up_to_date`), added fail-closed `inject_only` sidecar fallback, scheduled scratch cleanup and read-only integrity audit, bracket-safe OCR manifests, 10-minute Google Lens crash circuit breaker, stat-cached `IntegrityLedger`, and `{edition-*}`/`ptX` rung grouping. | [`CHANGELOG.md`](CHANGELOG.md) |
| **`v0.1.22`** | 2026-11-08 | Added canonical TheTVDB (Aired) episode alignment (inline specials, 3-part premieres, 4-digit year-seasons), configurable multi-part handling (`merge` vs. `keep_ptx`, terminal `ptX` naming), non-destructive UTF-8 `.srt` MKV track injection, cross-slot re-promotion orphan cleanup, and pinned `Foundation` SDK decoupling. | [`CHANGELOG.md`](CHANGELOG.md) |
| **`v0.1.21` (`rc.21`)** | 2026-11-07 | Delivered single-pass `os.scandir()` fast network library scanner, resolution-rung grouping under `(Original).mkv`, config self-healing and unittest save guard, locked `100dvh` app shell with docked resizable bottom terminal, mobile bottom navigation, and live sister-app coexistence peer pills. | [`CHANGELOG.md`](CHANGELOG.md) |
| **`v0.1.20` (`rc.20`)** | 2026-11-06 | Introduced `<Edition>` subfolder isolation (`Movies` and `TV Shows`), unified `Extras/` routing, unprefixed `Keep Both` sidecars, empty edition pruning on `Replace`, and 4-pillar sister-app coexistence (`.hklock`, `.mkv.hash`, `.coexistence.json`). | [`CHANGELOG.md`](CHANGELOG.md) |
| **`v0.1.19` (`rc.19`–`hf.3`)** | 2026-11-03 | Added domain-isolated multi-track progress (`pipeline`, `promotion`, `solver`), promotion transfer strip, dynamic cadence schedules with smart heavy-load auto-deferral, 5-tier task priorities, windowed VobSub `.idx` slicing, locked-file probe guards, and 120s watcher log throttling. | [`CHANGELOG.md`](CHANGELOG.md) |
| **`v0.1.15`–`v0.1.18`** | 2026-11-02 | Shipped native signed `Redroom.exe` root launcher, `<1.5s` daemon bind with two-phase background hydration, unified paginated Library explorer, built-in external media previewer, serialized CRC32 promotion queue, and WinForms dark Setup Wizard. | [`CHANGELOG.md`](CHANGELOG.md) |

---

## 5. Icebox & Cutting-Room Floor

*Concepts intentionally parked outside the `v2.0.0` horizon (note: video re-encoding/transcoding is permanently out of scope per [`Dev/docs/CHARTER.md`](Dev/docs/CHARTER.md) and belongs to `Housekeeping`):*
- **Multi-Lingual Audio Track Re-Ordering & Metadata Tagging:** Lossless container track-flag reordering and preferred-language default marking without re-encoding audio bitstreams.
- **Multi-Node Distributed Rip Intake:** Coordinating multiple LAN workstations with local optical drives feeding a single central Redroom processing daemon.
