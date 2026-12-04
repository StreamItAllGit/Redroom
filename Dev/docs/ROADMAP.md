# Redroom — Strategic Horizon & Living Roadmap

> **Current Baseline:** `v0.2.1` (Beta Pre-1.0 — Verified Locally; Held at Pre-Public Human Review Gate) | **Active Target:** `v0.3.0` | **Major Destination:** `v1.0.0` GA -> `v2.0.0` Summit  
> **Project Charter:** [`Dev/docs/CHARTER.md`](CHARTER.md) | **Release History:** [`CHANGELOG.md`](../../CHANGELOG.md)

This roadmap defines the North Star goal, active milestone, upcoming minor stepping stones toward `v1.0.0` GA and `v2.0.0`, completed history, and parked concepts for **Redroom**. All milestones are governed by [`Dev/docs/CHARTER.md`](CHARTER.md): Redroom remains strictly a local-first, lossless physical-media ingestion appliance (never a media streaming server and never a video transcoder).

---

## 1. North Star Goal

Deliver a local-first, autonomous physical-media ingestion appliance for Windows that turns raw local `.mkv` disc rips into accurately identified, TheTVDB/TMDB-aligned, edition-isolated, 8-role subtitled, and CRC32-verified Plex/Jellyfin libraries—running cleanly offline by default with zero required cloud AI packages, zero destructive edits, seamless `Mother` suite integration, and zero-conflict coexistence with `Housekeeping`, `ShadowLibrary`, and `Greenroom`.

```mermaid
flowchart LR
    V0123["v0.1.23-hf.1\nBaseline"] --> V020["v0.2.0 (Current)\nFoundation v0.5.5, Mother v0.3.0\n& Public Beta Readiness"]
    V020 --> V030["v0.3.0 (Active)\nModular SLOC Sweep, Pluggable AI\n& Dual-Transport FastMCP"]
    V030 --> V040["v0.4.0\nMother Staged Updater Quiesce\n& Resilience Hardening"]
    V040 --> V100["v1.0.0 GA\nMulti-Disc Soak, Contract Freeze\n& Authorized Cutover"]
    V100 --> V110["v1.1.0\nWaveform & Chapter\nBoundary Studio"]
    V110 --> V120["v1.2.0\nBatch Extras & Multi-Disc\nSeason Assembly"]
    V120 --> V130["v1.3.0\nGreenroom Catalog &\nIntegrity Sync"]
    V130 --> V200["v2.0.0 Summit\nOpt-In MakeMKV Drive\nOrchestration"]
```

> **Pre-Public Release Hold (`v0.2.1`):** `v0.2.1` engineering, signed `DualSetup8` packaging, and Two-Build Stage 2 4-Drive Sandbox E2E are verified locally (`302/302` unit tests, zero build/lint errors, `hostDiffCount == 0`). Remote `git push`, GitHub Release publication, optional history scrub, and flipping repository visibility from private to public remain intentionally held pending explicit maintainer review.

---

## 2. Active In-Dev Milestone: `v0.3.0` — Modular SLOC Sweep, Pluggable AI Providers & Dual-Transport FastMCP (`redroom.mcp`)

- **Cornerstone Theme:** Bring the entire codebase cleanly within `250/400/600` code-only line boundaries, eliminate silent exception swallowing, decouple AI escalation into hardened pluggable providers, and expose declarative FastMCP tools for companion apps.
- **Schema Alignment Gate:** Extend `aiProviderKind` (`openai_compatible`, `gemini`, `mcp`) and register `settings.ai.json`, FastMCP (`isMcpServerEnabled`, `mcpTransportMode`, `mcpHttpPath`), and telemetry keys in the shared schema dictionary prior to execution.
- **Wave 1 — Modularization, Exception Hygiene & Hardened Pluggable AI:**
  - [ ] **Full `250/400/600` SLOC Decomposition:** Split the remaining 14 oversized Python modules (`orchestrator.py`, `server.py`, `parity.py`, `media.py`, `daemon.py`, `settings_v2.py`, `tray.py`, `library_scanner.py`, `library_index.py`, `telemetry.py`, `watcher.py`, `tvdb_alignment.py`, `splitter.py`, `asr.py`) and 3 Web UI monoliths (`app.js`, `styles.css`, `index.html`) into cohesive `<= 380` SLOC slices under `redroom/core/` and `redroom/features/{ingestion,subtitles,matching,integrity,ai,web,mcp}/` with compatibility re-exports and 4-line `@module` headers *(with `antigravity_bridge.py`, `config.py`, `forensic_sandbox.py`, `integrity.py`, `matcher.py`, `pipeline.py`, `subtitles.py`, `cli.py`, and `Dev/scripts/` already pulled forward, split `<= 380` SLOC, stripped of narrating comments, and verified with `0` audit findings)*.
  - [ ] **Silent Exception Cleanup (`212+` Handlers):** Replace bare `except: pass` blocks with narrow `contextlib.suppress(...)` for benign OS cleanup races and structured `RollingLogSink` warnings/diagnostics everywhere else.
  - [ ] **Pluggable Optional `AIProvider` & Tier 4 Sandbox Security Hardening:** Separate provider-agnostic forensic tools from transport adapters (`openai_compatible`, `gemini`, `ollama`, `mcp_client`, optional extras), scrub `os.environ` passed to sandbox scripts to a minimal allowlist, close host-read/outbound-socket/`ctypes` gaps in `_audit_guard`, and add per-item token/turn budgets, connect/read timeouts, HTTP `429` backoff, hallucinated-episode-ID rejection, and prompt path-PII redaction.
- **Wave 2 — Dual-Transport FastMCP & Drop Queue (`redroom.mcp`):**
  - [ ] **Native FastMCP Server & Atomic Drops (`data/drops/inbox/`):** Expose dual-transport FastMCP (`stdio` + loopback HTTP/SSE `/mcp` and `/api/v1/apps/redroom/mcp`) sharing the exact same investigative tool callables (read-only by default; mutating actions opt-in and loopback-only), atomic `data/drops/inbox/` -> `processed/YYYY-MM/` handoff queue, and Greenroom/librarian telemetry hooks (`sync_service_telemetry`).
- **Verification Criteria:** Zero production files `> 600` SLOC (target `<= 400`), zero silent `except:` findings, mocked multi-provider + negative sandbox security unit tests, and Stage 2 Sandbox E2E verifying zero-AI deterministic match, loopback mock LLM escalation + budget cap + error banner, and live MCP tool queries.

---

## 3. Upcoming Milestones

### Horizon 1.0: Road to General Availability (`v0.4.0 -> v1.0.0`)

#### `v0.4.0` — `Mother` Staged Updater Quiesce Hooks & Multi-Disc Resilience Hardening
- **Cornerstone Theme:** Prepare Redroom for lock-safe unattended upgrades under `Mother v0.6.0` and harden concurrent multi-disc recovery under contention. *(Note: Live cross-app updater E2E depends on `Mother v0.6.0`; Redroom implements contract-compliant hooks against the shared specification.)*
- **Schema Alignment:** Align with `Mother`'s shared updater schema keys and register app-side quiesce/rollback fields (`isQuiescingForUpdate`, `quiesceTimeoutMs`, `rollbackSnapshotPath`).
- **Target Deliverables:**
  - [ ] **Graceful Quiesce & Drain Handshake (`POST /api/v1/system/quiesce`):** Replace the `2.5s` `os._exit(0)` hard-kill path during upgrades with a clean drain flow that pauses watcher/scheduler intake, lets active `mkvmerge` splits and atomic promotions finish and release `.hklock`, respects `.mother_update_<pid>.hklock`, flushes ledgers and SQLite WAL (`TRUNCATE`), supports `--silent --install-dir <dir> --no-launch` + `WaitForTargetUnlocked`, and exits cleanly within `<= 5000ms`.
  - [ ] **Pre-Upgrade Rollback Snapshots & Contention Hardening:** Snapshot `data/config/`, `promoted_integrity.json`, and `secrets.dpapi` cleanly with forward-compatible unknown-field preservation; stress-test stale `.hklock` PID-reuse recovery and concurrent multi-disc queue recovery.
- **Verification Criteria:** Stage 1 quiesce/busy-deferral/rollback unit tests plus Two-Build Stage 2 Upgrade & Auto-Rollback Sandbox E2E (lock-held deferral -> clean upgrade preserving settings/DPAPI/ledger -> simulated unhealthy boot auto-rollback).

#### `v1.0.0` GA — Unattended Multi-Disc Burn-In, Contract Freeze & Authorized Production Cutover
- **Cornerstone Theme:** Prove multi-hour unattended stability, freeze public `v1.0.0` contracts, and execute explicit maintainer-gated cutover to General Availability.
- **Target Deliverables:**
  - [ ] **Memory & Endurance Fixes:** Bound `_PROBE_CACHE` in `web/media.py` with LRU eviction, verify idle ASR RAM/VRAM release and bounded SSE subscriber queues, and complete an unattended multi-disc ingestion soak (mixed TV seasons, play-all compilations, multi-part episodes, `.hklock` contention) with `0` crash bundles, flat RSS/handle curves, and `100%` `.mkv.hash` verification.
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
| **`v0.2.1`** *(Local Hold)* | 2026-11-30 | Isolated host `GEMINI_API_KEY` / `.env` loading under `APP_ISOLATED_TEST=1`, added `@lru_cache` scanner lookup memoization, `OrderedDict` LRU `_PROBE_CACHE` eviction, and atomic compact `library_master_cache.json` persistence, synced `_SharedLibs` + Charter/Design docs, and verified `302/302` isolated unit tests + Stage 2 Sandbox E2E. | [`CHANGELOG.md`](../../CHANGELOG.md) |
| **`v0.2.0`** *(Local Hold)* | 2026-11-23 | Converged onto `Foundation v0.5.5` + `Mother v0.3.0` (`StreamItAll\Mother\Redroom\`), `SettingsStoreV2` (`data/config/settings*.json`), Windows DPAPI vault (`data/secrets.dpapi`), `QuarantineStoreV2`, embedded Python 3.13 + `DualSetup8` packaging (`torch`-free), full `/app/redroom/` proxy/SSE/pure-ASGI auth, Two-Build Stage 2 4-Drive Sandbox E2E (`298/298` unit tests, `hostDiffCount: 0`), and Public Beta OSS hygiene (`isPublicRepo: false`, awaiting human review). | [`CHANGELOG.md`](../../CHANGELOG.md) |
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
