# Project Charter: Redroom

**Status:** Active  
**Last Updated:** 2026-11-23  
**Primary Audience:** Operator-first Windows home media lab, kept clean-room and public-OSS-ready (`MPL-2.0`) for technical users bringing their own legally owned disc rips and local media tools

---

## 1. Core Identity & Mission

Redroom is a local-first, autonomous physical-media ingestion appliance for Windows. It watches incoming disc-rip folders (`.mkv`), inspects container streams and chapters, extracts and OCRs or transcribes embedded dialogue, identifies movies, episodes, multi-part discs, and bonus extras against canonical metadata (TheTVDB aired ordering and TMDB), losslessly splits play-all compilations when needed, and promotes CRC32-verified masters and subtitle suites into cleanly structured Plex/Jellyfin libraries.

Through `v1.0.0`, Redroom operates strictly as a post-rip ingestion pipeline starting from local `.mkv` intake folders; optional user-supplied MakeMKV CLI drive-tray orchestration is permitted only as an opt-in `v2.0.0+` convenience. Success means dropping freshly ripped discs into an intake folder and waking up to accurately named, properly ordered, edition-isolated, integrity-verified media with clean subtitles—without babysitting filenames, burning cloud AI tokens on routine rips, or colliding with sister automation apps sharing the same drives.

---

## 2. Who It Is For (and Not For)

- **Built For:**
  - Personal physical-media collectors and home-lab operators digitizing legally owned DVDs, Blu-rays, and UHD Blu-rays into structured Plex/Jellyfin libraries on Windows.
  - Technical public users who bring their own legal disc rips and local tools (`MKVToolNix`, `FFmpeg`, `Tesseract`, and optional AI providers) and want a clean-room, portable, zero-lock-in ingestion appliance under `MPL-2.0`.
- **Not Built For:**
  - Media playback, streaming, or general library browsing as a replacement for Plex, Jellyfin, or dedicated media players (Redroom's built-in preview player exists strictly for verifying matches and subtitles before promotion).
  - Video re-encoding, resolution-rung transcoding, or cloud sync automation (those belong permanently to Housekeeping).
  - Game ROM or console optical-disc preservation and emulation management (that belongs to ShadowLibrary and emulation frontends).
  - Piracy, DRM circumvention, torrent/Usenet downloading, or all-in-one packs bundling copyrighted media or proprietary third-party binaries.

---

## 3. Non-Negotiable Principles

1. **Local-First Core & Pluggable Optional AI:** Fast deterministic heuristics (filenames, runtimes, chapter counts, disc track topology, local subtitle extraction, local Tesseract OCR, and local `faster-whisper` speech-to-text) must run 100% standalone offline with zero required cloud or AI packages. Cloud metadata lookups (TMDB/TheTVDB) and AI escalation are strictly opt-in behind a pluggable provider interface (OpenAI-compatible, Gemini, local Ollama, MCP, or optional Antigravity extra)—triggered only when local confidence falls below threshold and never required to install or run Redroom.
2. **Lossless Media Preservation & Edition Isolation:** Redroom never silently re-encodes or degrades source video or audio streams. Compilation splits, multi-part merges, and subtitle track injections are strictly lossless container operations (`mkvmerge`), and every movie or episode promotes into an isolated `<Edition>` folder (with bonus tracks in a unified `Extras\` folder) so multi-edition masters and 8-role subtitle suites never overwrite each other.
3. **Fail-Closed Data Safety & Atomic Promotions:** Source rips and live canonical media libraries are sacred. Staging uses zero-copy NTFS hardlinks where possible, promotions run through a serialized atomic transfer with integrity verification and rollback on collision, missing or failed subtitle injection fails closed by keeping sidecar `.srt` files, and automated tests always run inside isolated temporary sandboxes—never touching live production directories or user configs.
4. **Good-Neighbor Sister-App Coexistence:** Redroom shares storage volumes and desktop presence cooperatively alongside Mother, Housekeeping, ShadowLibrary, and Greenroom—honoring `.hklock` volume locks, exchanging `.mkv.hash` CRC32 sidecars so downstream apps never redo checksum work, deferring heavy scheduled jobs under CPU, RAM, or fullscreen-game load, and yielding system tray ownership when supervised by Mother.
5. **Glass-Box Confidence & Human Override:** Every automated match must expose *why* it chose an episode or movie (runtime, filename, spoken title hits, synopsis overlap, optional AI trace) and let the operator inspect, preview, override, quarantine, or halt all running jobs with one click.
6. **Clean-Room & Public-OSS-Ready Packaging:** Source control and packaged releases stay clean-room under `MPL-2.0` with neutral default configs, zero personal paths, handles, or secrets in tracked files or installers, user-provided external CLI tools invoked strictly as isolated headless subprocesses, and explicit human approval before any public history rewrite or repository visibility flip.

---

## 4. Hard Boundaries & Non-Goals

- **Explicit Non-Goals:**
  - **No Video Transcoding or Compression:** Redroom never encodes H.264/HEVC/AV1 rungs or re-encodes video/audio bitstreams; transcoding belongs permanently to Housekeeping.
  - **No Full Media Server or Streaming Platform:** Redroom does not manage user watch history, multi-user streaming profiles, or media playback servers; its web preview exists solely for match and subtitle QA.
  - **No Built-In Ripping Through `v1.0.0` (and Zero Bundled/DRM Code Ever):** Through `v1.0.0`, Redroom starts strictly from user-supplied local `.mkv` intake files. Optional user-supplied MakeMKV CLI drive-tray orchestration is permitted only in `v2.0.0+` as an opt-in, unbundled child-process integration—Redroom never ships decryption code, bundled rippers, or piracy/download sourcing.
  - **No Hard Private Dependencies:** Private or proprietary AI SDKs (such as `google-antigravity`) must never be mandatory core install dependencies; Redroom installs and runs cleanly from public packages alone.
- **Ecosystem & Ownership Seams:**
  - **Redroom owns:** intake folder watching and write-stability debouncing, container/chapter probing, 8-role subtitle demuxing, bitmap OCR and local ASR fallback, TheTVDB/TMDB episode and movie matching, lossless play-all splitting and multi-part normalization/stitching, pluggable opt-in AI forensic escalation, match/subtitle QA preview, CRC32-verified promotion into canonical `<Edition>` library folders, and declarative MCP/REST inspection hooks.
  - **Mother owns:** suite supervision, unified system tray, subpath reverse proxy (`/app/redroom/`), cross-app Cold-Wake scheduling, drive I/O traffic coordination, and safe staged suite/app updates.
  - **Housekeeping owns:** post-promotion video transcoding, resolution-rung generation (`(144p)`–`(2160p)`), archive compliance, cloud sync, and storage pool maintenance (coordinating with Redroom via `.hklock` and `.mkv.hash`).
  - **ShadowLibrary owns:** game ROM, optical game-disc, and save preservation vaults (separate domain from movie/TV media ingestion).
  - **Greenroom & Companion Catalog Hubs own:** personal catalog dashboards, cross-media curation, and optional librarian workflows (integrating with Redroom strictly over clean REST/MCP contracts, never reaching directly into Redroom storage internals).
  - **Shared Foundation SDK owns:** installer hosting, root launcher bootstrap, sandbox containment, logging/crash sinks, DPAPI secret storage, sidecar primitives, and shared UI components (consumed read-only as pinned packages; upstream improvements are proposed separately rather than edited from Redroom).
- **Safety, Data & Operational Boundaries:**
  - Never mutate, relocate, or silently migrate an existing live production install or media library without explicit operator confirmation (`--migrate-legacy` stays strictly opt-in).
  - Never bundle third-party proprietary or copyleft binaries (`MKVToolNix`, `FFmpeg`, `SubtitleEdit`, `MakeMKV`) inside Redroom source control or installers—invoke user-installed tools strictly as isolated headless child processes with bounded timeouts.

---

## 5. Agent Steering & Trade-Off Heuristics

When planning, building, or reviewing changes, resolve ambiguity using these priority rules:

1. **Prefer lossless accuracy over speed hacks:** Never skip verification, silently overwrite an existing edition, or guess at low confidence just to clear a queue faster—flag uncertain rips for review or escalate cleanly.
2. **Prefer local deterministic fixes over prompt/AI workarounds:** When matching, ordering, or subtitle parsing fails on a disc pattern (such as multi-story episodes, year-seasons, or play-all tracks), fix the deterministic pipeline and add a regression test before leaning on AI escalation.
3. **Prefer shared Foundation primitives over bespoke code:** Reuse pinned Foundation SDK modules (launcher, installer, sandbox containment, config/DPAPI secrets, sidecars, UI shell) instead of reimplementing infrastructure inside Redroom.
4. **Prefer pluggable interfaces over vendor lock-in:** Keep AI escalation, OCR engines, and metadata providers behind clean adapters with safe offline fallbacks so Redroom works out of the box without private packages or paid API keys.
5. **Prefer non-destructive, reversible actions:** Use hardlink staging, rotatable quarantine, backup snapshots, and explicit opt-in migration flags rather than irreversible deletes or silent in-place overwrites.
6. **Prefer clear diagnostics over silent fallbacks:** Surface tool crashes, OCR circuit-breaker trips, `.hklock` deferrals, and match collisions visibly in logs and the dashboard—never swallow exceptions silently.
7. **When in doubt:** Protect source rips, canonical libraries, and sister-app locks first; keep modules small and focused; avoid adding heavy or private dependencies; and ask the operator before crossing any ownership seam.

---

## 6. Conceptual Mental Model & Tone

Think of Redroom as a **photographic darkroom sitting between your disc drive and your media library**:

- **Intake Tray (Auto Watcher):** Quietly waits until a disc rip finishes writing and releases its file lock, placing standalone episodes ahead of play-all compilations.
- **Light Table (Prober, Subtitles & Matcher):** Inspects container tracks, develops embedded or spoken dialogue into clean 8-role subtitle sheets, and checks them against canonical episode/movie catalogs—calling in an optional AI specialist only when a reel is genuinely ambiguous.
- **Precision Cutter (Splitter & Multi-Part Engine):** Losslessly trims play-all reels at chapter/keyframe seams or normalizes multi-part discs without ever re-encoding a single pixel.
- **Archival Vault Handoff (Promoter & Coexistence Bridge):** Checks for sister-app `.hklock` signs, places verified masters and subtitles into clean `<Edition>` sleeves, stamps `.mkv.hash` integrity receipts, and hands the finished reels smoothly to Housekeeping and Plex/Jellyfin.

**Tone & Feel:** Focused, utilitarian darkroom precision—calm Obsidian and Crimson surfaces, honest confidence breakdowns, zero clutter, and instant emergency controls (`Pause`, `Stop All`, `Quarantine`) always within reach.

---

## 7. Amendment Policy

This charter guides all scoping, planning, implementation, and audits. Agents must flag conflicts between a requested feature and this charter rather than silently bypassing it. Updating core principles, non-goals, or hard boundaries requires explicit human approval.

---

## Department Ownership & Delegation (Tier 3 Project Roster)

Inherits Tier 1 (`47_DEPARTMENTS_AND_OWNERSHIP.md`) and Studio Tier 2 (`Personal/_PersonalBible/P08_DEPARTMENTS_AND_OWNERSHIP.md`). Strictly 1 Accountable Lead per active department; unused departments carry an explicit `N/A` reason.

| ID | Department | 1 Accountable Lead | Delegated Sub-Duties & Helpers |
| :--- | :--- | :--- | :--- |
| `DEP-01` | Executive Vision & Governance (EXEC) | Stream | Portfolio synthesis (Nora), compliance execution (Dean) |
| `DEP-02` | Project Management & Scheduling (PM) | Stream | Schedule & state parity (Nora), milestone scope (Tessa), dependencies (Pland) |
| `DEP-03` | Research, R&D & Prior Art (RND) | Julian | Historical/domain dossiers (Tessa), technical feasibility spikes (Pland) |
| `DEP-04` | Product & Game Design (DESIGN) | Stream | Living DESIGN*.md stewardship (Tessa), systems math (Pland) |
| `DEP-05` | World, Narrative & Copy (NARRATIVE) | Tessa | Voice clarity & anti-slop review (Rowan) |
| `DEP-06` | Visual Art & Brand (ART) | Milo | Render/asset budgets (Rowan), pipeline tooling (Devv) |
| `DEP-07` | Audio & AV Signal (AUDIO) | Dean | Runtime audio wiring (Devv), mix & latency verification (Julian) |
| `DEP-08` | UI/UX & Controls (UX) | Tessa | Layout/CSS/UI code (Devv), input ergonomics QA (Julian) |
| `DEP-09` | Systems & Software Architecture (ARCH) | Pland | Gate 1 compliance audit (Dean), contract spikes (Devv) |
| `DEP-10` | Core Engineering & Builds (ENG) | Devv | Contract review (Pland), Gate 2 verification (Dean) |
| `DEP-11` | Data, Schemas & Persistence (DATA) | Dean | Forward migrations (Pland), persistence code (Devv), restore tests (Inspecter) |
| `DEP-12` | Performance & Optimization (PERF) | Rowan | Baseline metrics (Julian), hot-path execution (Devv) |
| `DEP-13` | Quality Assurance & Testing (QA) | Inspecter | Stage 2 E2E verification (Julian), unit fixtures (Devv), Gate 2 (Dean) |
| `DEP-14` | Security, Clean-Room & Bible Gates (SEC_GOV) | Dean | Static/log scans (Inspecter), public-safe doc hygiene (Tessa) |
| `DEP-15` | Release Engineering & Packaging (REL) | Devv | Release notes & tags (Tessa), installer smoke checks (Julian) |
| `DEP-16` | Documentation & Knowledge (DOCS) | Tessa | Manual Shelf accuracy (Devv), plans (Pland), task graph sync (Nora) |
| `DEP-17` | Website & Storefronts (WEB_STORE) | Tessa | Static embeds (Devv), store visuals (Milo), policy check (Dean) |
| `DEP-18` | Marketing, Positioning & PR (MKT) | N/A — Internal infrastructure or research repository | Managed via studio _Marketing hub |
| `DEP-19` | Socials, Community & Merch (SOC_COMM) | N/A — Internal workspace component | Managed via studio _Marketing & _MerchStores |
| `DEP-20` | Pre-Launch Analysis & Readiness (PRE_LAUNCH) | Nora | Comps (Julian), legal/financial gates (Dean) |
| `DEP-21` | Post-Launch Analysis & Live Support (POST_LAUNCH) | Rowan | Crash/log forensics (Inspecter), reviews (Simon), patch cadence (Nora) |
| `DEP-22` | Legal, Finance & Business Ops (BIZ_LEGAL) | Dean | P&L tracking (Nora), license/privacy docs (Tessa), filings (Stream) |
