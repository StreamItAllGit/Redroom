# Redroom — Strategic Horizon & Living Roadmap

> **Current Baseline:** `v0.2.1` (Public Beta — Published) | **Active Target:** `v0.3.0` (`v0.3.0-alpha.1` Shipped) | **Major Destination:** `v1.0.0` GA -> `v2.0.0` Summit  
> **Project Charter:** [`Dev/docs/CHARTER.md`](CHARTER.md) | **Design Hub:** [`Dev/docs/DESIGN.md`](DESIGN.md) | **Release History:** [`CHANGELOG.md`](../../CHANGELOG.md)

This roadmap defines the North Star goal, active milestone, upcoming minor stepping stones toward `v1.0.0` GA and `v2.0.0`, completed history, and parked concepts for **Redroom**. All milestones are governed by [`Dev/docs/CHARTER.md`](CHARTER.md) and [`Dev/docs/DESIGN.md`](DESIGN.md): Redroom remains strictly a local-first, lossless-by-default physical-media ingestion and library-healing appliance (never a multi-user streaming server and never a full-file video transcoder).

---

## 1. North Star Goal

Deliver a local-first, autonomous physical-media ingestion and library-healing appliance for Windows that turns raw local `.mkv` disc rips into accurately identified, `TMDB`/`TheTVDB`-aligned, edition-isolated, 8-role subtitled, and CRC32-verified Plex/Jellyfin libraries—running cleanly offline by default with zero required cloud AI packages, zero extra metadata clutter inside media folders, seamless `Mother` suite integration, and zero-conflict coexistence with `Housekeeping`, `ShadowLibrary`, and `Greenroom`.

```mermaid
flowchart LR
    V021["v0.2.1 (Published)\nPublic Beta, Early SLOC Split\n& Hot-Path Cache Hardening"] --> V030["v0.3.0 (Active)\nModular UI/Web Sweep, Pluggable AI\n& TMDB/TVDB Ordering Authority"]
    V030 --> V040["v0.4.0\nMini-Media Browser, Smart-GOP Cuts\n& Library Healing"]
    V040 --> V050["v0.5.0\nMother Staged Updater Quiesce\n& Stretch FastMCP"]
    V050 --> V100["v1.0.0 GA\nMulti-Disc Soak, Contract Freeze\n& Authorized Cutover"]
    V100 --> V110["v1.1.0\nWaveform & Chapter\nBoundary Studio"]
    V110 --> V120["v1.2.0\nBatch Extras & Multi-Disc\nSeason Assembly"]
    V120 --> V130["v1.3.0\nGreenroom Catalog &\nIntegrity Sync"]
    V130 --> V200["v2.0.0 Summit\nOpt-In MakeMKV Drive\nOrchestration"]
```

---

## 2. Active In-Dev Milestone: `v0.3.0` — Modular UI/Web Sweep, Pluggable Agentic Core & Ordering Authority

- **Cornerstone Theme:** Finish decomposing the remaining oversized Python modules and Web UI monoliths into clean `250/400/600` SLOC boundaries, repair the `v0.2.1` CI check, decouple AI escalation into hardened pluggable `LLM`/`VLM`/CLI adapters, and ship configurable global + per-show `TMDB`/`TheTVDB` ordering alongside Auto-Ingest / Human-Gated Promote defaults.
- **Schema Alignment Gate:** Register `settings.ai.json` (`aiProviderKind`, `aiEscalationMode`, `antigravityCliPath`), `tvEpisodeOrderingSource`, and `SettingsStoreV2` per-show/per-library ordering map keys in the shared schema dictionary prior to implementation.
- **Granular Alpha / Beta Delivery Ladder (`v0.3.0-alpha.1` -> `v0.3.0-beta.2` -> `v0.3.0`):**
  - **`v0.3.0-alpha.1` — CI Repair, Schema Gate & Core SLOC Sweep:**
    - [x] **CI Stage 1 Fix (`Redroom:0.3.0:A1-1` / `v0.2.1:CI-1`):** Reproduced and fixed GitHub Actions `Release & SignPath Signing` (`47306227042`) failure in `build` -> `Install Python dependencies & run Stage 1 checks` (`F:\Scratch` replacement, `ffmpeg`/`mkvtoolnix`, Windows 8.3 short-path fix, optional `google.antigravity` stubs, expanded `mypy`).
    - [x] **Schema Alignment & `settings.ai.json` (`Redroom:0.3.0:A1-2`):** Registered `settings.ai.json` (`domain: "ai"`) and `tvEpisodeOrderingSource` / `perShowOrderingMap` / `libraryOrderingOverrides` keys via `/define` and wired `settings.ai.json` into `SettingsStoreV2` (zero extra files inside media folders).
    - [x] **Core Python SLOC Split & `PY-003` Cleanup (`Redroom:0.3.0:A1-3`):** Split the 7 remaining oversized `core/` modules (`settings_v2.py`, `library_scanner.py`, `library_index.py`, `watcher.py`, `tvdb_alignment.py`, `splitter.py`, `asr.py`) to `<= 380` code SLOC with `@module` headers & compatibility facades, cleared all `PY-003` / `STY-011` / `STY-012` findings across `redroom/core/`, and extended `test_audit_compliance.py` to all `core/` modules.
  - **`v0.3.0-alpha.2` — Web Backend SLOC Decomposition & Server Exception Hygiene:**
    - [ ] **Orchestrator & Server Split (`Redroom:0.3.0:A2-1`):** Decompose `web/orchestrator.py` (`4,454` SLOC) and `web/server.py` (`955` SLOC) into cohesive `<= 380` SLOC service & route slices under `redroom/features/web/` with backward-compatible facades.
    - [ ] **Remaining Web Modules & Catch Cleanup (`Redroom:0.3.0:A2-2`):** Split `web/parity.py`, `web/media.py`, `web/daemon.py`, `web/tray.py`, and `web/telemetry.py` to `<= 380` SLOC, clear all remaining `PY-003` / `STY-011` / `STY-012` findings across `redroom/web/` (including `network.py`, `auth.py`, `library_catalog.py`, `qr.py`), and enforce all `web/` slices in `test_audit_compliance.py`.
  - **`v0.3.0-alpha.3` — Web UI Static Monolith Split & JS Hygiene:**
    - [ ] **Frontend Decomposition & `ERR-001` Sweep (`Redroom:0.3.0:A3-1`):** Split `web/static/app.js` (`4,403` SLOC), `web/static/styles.css` (`1,994` SLOC), and `web/static/index.html` (`1,213` lines) into modular tab/drawer/modal assets preserving `/app/redroom/` subpath routing (`./`, `rrUrl()`, `sw.js`, HTTP `206` previewer), and replace all `40+` empty JS `catch` blocks with structured diagnostics.
  - **`v0.3.0-beta.1` — Pluggable `AIProvider` Core, Onboarding Nudge & Tier 4 Sandbox Hardening:**
    - [ ] **Pluggable `AIProvider` & Onboarding (`Redroom:0.3.0:B1-1`):** Separate provider-agnostic forensic tools (`features/ai/tool_registry.py`) from transport adapters (`ollama` / `openai_compatible` / `LiteRT`, BYO `gemini` / `openai`, optional CLI/SDK agent bridge, `mcp_client`), and surface the non-blocking LLM/VLM onboarding & `Doctor` recommendation while preserving 100% zero-key offline operation.
    - [ ] **Tier 4 Sandbox Containment & Guardrails (`Redroom:0.3.0:B1-2`):** Scrub sandbox `os.environ` in `sandbox_exec.py` to a minimal allowlist, close host-read / outbound `socket` / `ctypes` escapes in `_audit_guard` (`sandbox_bootstrap.py`), and enforce per-item token/turn budgets, connect/read timeouts, HTTP `429` backoff, hallucinated-episode-ID rejection, and prompt path-PII redaction.
  - **`v0.3.0-beta.2` — Auto-Ingest / Human-Gated Promote & `TMDB`/`TheTVDB` Ordering Authority:**
    - [ ] **Ordering Authority & Light-Table Defaults (`Redroom:0.3.0:B2-1`):** Enforce Auto-Ingest + Light Table human-gated promotion defaults (`isAutoPromoteEnabled: false`, `confidenceThresholdPercent: 90`), ship global default (`tmdb_aired`, `tmdb_episode_groups`, `tvdb_aired`) plus per-show/per-library overrides stored strictly inside `SettingsStoreV2` (`data/config/settings.pipeline.json` map—zero extra files in media folders), and wire Settings/Inspector UI controls.
  - **`v0.3.0` — Final Stage 2 Sandbox E2E, Packaging & Release Gate:**
    - [ ] **Release Certification (`Redroom:0.3.0:RC-1`):** Pass `0`-finding `audit_scanner`, `ruff`, `mypy`, `dotnet build -warnaserror`, full isolated `unittest` (mocked multi-provider + negative sandbox security + `TMDB`/`TheTVDB` ordering round-trips + zero-key offline runs), `DualSetup8` packaging (`FindingCount: 0`), Stage 2 4-Drive Sandbox E2E (`1280x800` desktop + `390x844` mobile `0`-overflow, zero-AI deterministic match -> Light Table approval, ordering switch, loopback mock LLM/VLM escalation + budget halt, `hostDiffCount == 0`), and manual/doc lockstep sync.
- **Verification Criteria:** Zero production files `> 600` SLOC (target `<= 400`), zero `PY-003` / `ERR-001` silent catches, green GitHub Actions Stage 1 CI, Stage 1 unit coverage for all alpha/beta pillars, and consolidated Stage 2 Sandbox E2E (`hostDiffCount == 0`).

---

## 3. Upcoming Milestones

### Horizon 1.0: Road to General Availability (`v0.4.0 -> v1.0.0`)

#### `v0.4.0` — Mini-Media Browser, Smart-GOP Boundary Cuts & Library Healing
- **Cornerstone Theme:** Deliver Redroom's full darkroom inspection and repair suite on top of the modular `v0.3.0` shell—rich single-operator Mini-Media Browser, gap-trimmed merges with opt-in Smart-GOP boundary precision, and comprehensive Library Healing.
- **Schema Alignment:** Register `isSmartGopBoundaryCutEnabled`, `libraryHealAutonomyProfile`, and `miniMediaCacheLimitGb` (`5` GB default metadata cache in `data/cache/`) in `settings.ai.json` / shared schema dictionary prior to execution.
- **Target Deliverables:**
  - [ ] **Expanded Mini-Media Browser & Redroom-Owned Cache:** Upgrade `Library` + HTTP `206` QA previewer with cached poster/cover art, season/episode synopses, `TMDB`/`TheTVDB` ordering badges, continuous episode-to-episode QA playback (verifying split/merge seams and 8-role subtitles without watch-history or multi-user bloat), and a user-configurable LRU cache strictly inside Redroom's `data/cache/` (`5 GB` default metadata/artwork budget; `100 GB+` guidance when opting into full 4K remux caching).
  - [ ] **Gap-Trimmed Multi-Part Merges & Opt-In Smart-GOP Boundary Cuts:** Detect and trim dead-air/black-frame gaps between merged parts; keep `mkvmerge` keyframe-snapped lossless cuts as default while offering opt-in **Smart-GOP Boundary Cuts** (`libx264`/`libx265` matching source codec at visually lossless `CRF 14–16` + strict audio stream-copy on the single boundary GOP, leaving ~99% stream-copied and external transcode rungs untouched).
  - [ ] **Plan-then-Approve Library Healing (User-Picked Autonomy):** Scan full libraries or selected folders for malformed/badly-OCRed subtitles (fixing as we go), episode/movie match accuracy, strict Plex/Jellyfin naming + tag suggestions, optional `<Edition>` tagging, optional `.srt` track insertion/sidecar generation, add/remove subtitle languages with **contextual LLM translation** (line + title + ~timestamp + surrounding lines), and clean show re-ordering across `TMDB`/`TheTVDB`. Preview interactive diff plans before mutation, allow user-selected autonomous fix classes, and protect displaced files in `QuarantineStoreV2` + `.mkv.hash` (zero extra files in media folders).
- **Verification Criteria:** Isolated unit tests covering smart-GOP `> 95%` stream-copy packet math, contextual subtitle translation prompt/output validation, malformed-OCR repair, and dry-run Healing diff plans; Stage 2 Sandbox E2E verifying cover art + continuous QA playback, zero unapproved disk mutations, and non-destructive Healing apply/quarantine rollback.

#### `v0.5.0` — `Mother` Staged Updater Quiesce, Contention Resilience & Stretch FastMCP (`redroom.mcp`)
- **Cornerstone Theme:** Prepare Redroom for lock-safe unattended suite upgrades, harden concurrent multi-disc recovery under contention, and deliver optional external FastMCP integration without bloating the core darkroom.
- **Schema Alignment:** Align with `Mother`'s shared updater schema keys (`isQuiescingForUpdate`, `quiesceTimeoutMs`, `rollbackSnapshotPath`) and FastMCP keys (`isMcpServerEnabled`, `mcpTransportMode`, `mcpHttpPath`, `sync_service_telemetry`).
- **Target Deliverables:**
  - [ ] **Graceful Quiesce & Drain Handshake (`POST /api/v1/system/quiesce`):** Replace the `2.5s` `os._exit(0)` hard-kill path during upgrades with a clean drain flow that pauses watcher/scheduler intake, lets active `mkvmerge` splits and atomic promotions finish and release `.hklock`, respects `.mother_update_<pid>.hklock`, flushes ledgers and SQLite WAL (`TRUNCATE`), supports `--silent --install-dir <dir> --no-launch` + `WaitForTargetUnlocked`, and exits cleanly within `<= 5000ms`.
  - [ ] **Pre-Upgrade Rollback Snapshots & Contention Hardening:** Snapshot `data/config/`, `promoted_integrity.json`, and `secrets.dpapi` cleanly with forward-compatible unknown-field preservation; stress-test stale `.hklock` PID-reuse recovery and concurrent multi-disc queue recovery.
  - [ ] **Dual-Transport FastMCP & Atomic Drops (`redroom.mcp`, Stretch):** Expose read-only-by-default `stdio` + loopback HTTP/SSE `/mcp` tools sharing `features/ai/` investigative callables (mutating tools opt-in and loopback-only), atomic `data/drops/inbox/` -> `processed/YYYY-MM/` handoff queue, and telemetry hooks (`sync_service_telemetry`).
- **Verification Criteria:** Stage 1 quiesce/busy-deferral/rollback and MCP contract unit tests plus Two-Build Stage 2 Upgrade & Auto-Rollback Sandbox E2E (lock-held deferral -> clean upgrade preserving settings/DPAPI/ledger -> simulated unhealthy boot auto-rollback + live MCP diagnostics query).

#### `v1.0.0` GA — Unattended Multi-Disc Burn-In, Contract Freeze & Authorized Production Cutover
- **Cornerstone Theme:** Prove multi-hour unattended stability across ingestion, smart-GOP splits, and healing, freeze public `v1.0.0` contracts, and execute explicit maintainer-gated cutover to General Availability.
- **Target Deliverables:**
  - [ ] **Endurance & Resource Bounds:** Verify idle ASR RAM/VRAM release and bounded SSE subscriber queues (building on `v0.2.1`'s `OrderedDict` LRU `_PROBE_CACHE`), and complete an unattended multi-disc ingestion soak (mixed TV seasons across `TMDB`/`TheTVDB`, play-all compilations, multi-part gap trims, `.hklock` contention) with `0` crash bundles, flat RSS/handle curves, and `100%` `.mkv.hash` verification.
  - [ ] **Contract Freeze & Dual-Root `--migrate-legacy` Cutover:** Freeze `v1.0.0` REST `/api/v1/*`, MCP tools, `suite.manifest.json` (`v2`), and sidecar contracts; deliver opt-in `--migrate-legacy` with dry-run diff preview, pre-cutover `.7z` backup, and deterministic merge of legacy install + `~/.mkv-episode-matcher` profiles into `%LOCALAPPDATA%\Programs\StreamItAll\Mother\Redroom\`.
  - [ ] **Authorized GA Release:** Upon explicit maintainer sign-off, publish non-prerelease `v1.0.0` GA across GitHub Releases and Discord.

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
- **Schema Alignment:** Register opt-in optical settings (`isOpticalAutoRipEnabled` default `false`, `makemkvconPath`, `watchedOpticalDrives`, `opticalMinTitleSeconds`, `shouldEjectOnRipComplete`).
- **Target Deliverables & Verification:** Clean-room, user-supplied `makemkvcon64.exe` child-process wrapper (zero bundled binaries or decryption code) with drive-letter-to-disc-index mapping, dual-layer spin-up tolerance, beta-key/unreadable-sector exit classification, `JobObjectGuard` instant abort on `Stop All`, and `.hklock` coordination on the intake volume—verified with mocked CLI tests and Stage 2 virtual-disc (`SANDBOX_DISC_DRIVE`) E2E.

---

## 4. Completed Milestones Summary

| Version | Date | Headline Achievement | Release Notes |
| :--- | :--- | :--- | :--- |
| **`v0.2.1`** *(Published)* | 2026-12-04 | Shipped early `features/*` modular SLOC split across 8 core/UI/scripts monoliths (`<= 380` SLOC, clean `mypy`/`ruff`, `test_audit_compliance.py`), isolated host `GEMINI_API_KEY` under `APP_ISOLATED_TEST=1`, added `@lru_cache` scanner lookup memoization, `OrderedDict` LRU `_PROBE_CACHE`, memoryview hashing (`-21.6%`), and atomic compact `library_master_cache.json` persistence, flipped repo public, and verified `303/303` unit tests + Stage 2 Sandbox E2E. | [`CHANGELOG.md`](../../CHANGELOG.md) |
| **`v0.2.0`** *(Superseded by `v0.2.1`)* | 2026-11-23 | Converged onto `Foundation v0.5.5` + `Mother v0.3.0` (`StreamItAll\Mother\Redroom\`), `SettingsStoreV2` (`data/config/settings*.json`), Windows DPAPI vault (`data/secrets.dpapi`), `QuarantineStoreV2`, embedded Python 3.13 + `DualSetup8` packaging (`torch`-free), full `/app/redroom/` proxy/SSE/pure-ASGI auth, Two-Build Stage 2 4-Drive Sandbox E2E (`298/298` unit tests, `hostDiffCount: 0`), and Public Beta OSS hygiene. | [`CHANGELOG.md`](../../CHANGELOG.md) |
| **`v0.1.23-hf.1`** | 2026-11-15 | Synchronized `Foundation v0.4.1-hf.1` SDK, consolidated `APP_ISOLATED_TEST=1` containment and `--tray-only`, preserved Tier 4 forensic sandbox, and transitioned container metadata to Tier A 4-Folder. | [`CHANGELOG.md`](../../CHANGELOG.md) |
| **`v0.1.23`** | 2026-11-11 | Preserved injected `.srt` tracks during promotion (`verify_mkv_ebml_header` guard), deduplicated remuxes (`is_mkv_srt_injection_up_to_date`), added fail-closed `inject_only` sidecar fallback, scheduled scratch cleanup and read-only integrity audit, bracket-safe OCR manifests, 10-minute Google Lens crash circuit breaker, stat-cached `IntegrityLedger`, and `{edition-*}`/`ptX` rung grouping. | [`CHANGELOG.md`](../../CHANGELOG.md) |
| **`v0.1.22`** | 2026-11-08 | Added canonical TheTVDB (Aired) episode alignment (inline specials, 3-part premieres, 4-digit year-seasons), configurable multi-part handling (`merge` vs. `keep_ptx`, terminal `ptX` naming), non-destructive UTF-8 `.srt` MKV track injection, cross-slot re-promotion orphan cleanup, and pinned `Foundation` SDK decoupling. | [`CHANGELOG.md`](../../CHANGELOG.md) |
| **`v0.1.21` (`rc.21`)** | 2026-11-07 | Delivered single-pass `os.scandir()` fast network library scanner, resolution-rung grouping under `(Original).mkv`, config self-healing and unittest save guard, locked `100dvh` app shell with docked resizable bottom terminal, mobile bottom navigation, and live sister-app coexistence peer pills. | [`CHANGELOG.md`](../../CHANGELOG.md) |
| **`v0.1.20` (`rc.20`)** | 2026-11-06 | Introduced `<Edition>` subfolder isolation (`Movies` and `TV Shows`), unified `Extras/` routing, unprefixed `Keep Both` sidecars, empty edition pruning on `Replace`, and 4-pillar sister-app coexistence (`.hklock`, `.mkv.hash`, `.coexistence.json`). | [`CHANGELOG.md`](../../CHANGELOG.md) |
| **`v0.1.19` (`rc.19`–`hf.3`)** | 2026-11-03 | Added domain-isolated multi-track progress (`pipeline`, `promotion`, `solver`), promotion transfer strip, dynamic cadence schedules with smart heavy-load auto-deferral, 5-tier task priorities, windowed VobSub `.idx` slicing, locked-file probe guards, and 120s watcher log throttling. | [`CHANGELOG.md`](../../CHANGELOG.md) |
| **`v0.1.15`–`v0.1.18`** | 2026-11-02 | Shipped native signed `Redroom.exe` root launcher, `<1.5s` daemon bind with two-phase background hydration, unified paginated Library explorer, built-in external media previewer, serialized CRC32 promotion queue, and WinForms dark Setup Wizard. | [`CHANGELOG.md`](../../CHANGELOG.md) |

---

## 5. Icebox & Cutting-Room Floor

*Concepts intentionally parked outside the `v2.0.0` horizon (note: video re-encoding/transcoding is permanently out of scope per [`Dev/docs/CHARTER.md`](CHARTER.md) and belongs to `Housekeeping`):*
- **Multi-Lingual Audio Track Re-Ordering & Metadata Tagging:** Lossless container track-flag reordering and preferred-language default marking without re-encoding audio bitstreams.
- **Multi-Node Distributed Rip Intake:** Coordinating multiple LAN workstations with local optical drives feeding a single central Redroom processing daemon.
