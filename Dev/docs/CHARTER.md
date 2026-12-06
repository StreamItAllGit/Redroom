# Project Charter: Redroom

**Status:** Active  
**Last Updated:** 2026-12-06  
**Primary Audience:** Operator-first Windows home media lab, kept clean-room and public-OSS-ready (`MPL-2.0`) for technical users bringing their own legally owned disc rips and local media tools

---

## 1. Core Identity & Mission

Redroom is a local-first, autonomous physical-media ingestion and library-healing appliance for Windows. It watches incoming disc-rip folders (`.mkv`), inspects container streams and chapters, extracts and OCRs or transcribes embedded dialogue, identifies movies, episodes, multi-part discs, and bonus extras against canonical metadata (`TMDB` or `TheTVDB` under configurable global and per-show ordering), losslessly splits play-all compilations and merges multi-part rips, repairs/normalizes existing media libraries through plan-then-approve Library Healing, and promotes CRC32-verified masters and subtitle suites into cleanly structured Plex/Jellyfin libraries.

Through `v1.0.0`, Redroom operates strictly as a post-rip ingestion and library-healing pipeline starting from local `.mkv` folders; optional user-supplied MakeMKV CLI drive-tray orchestration is permitted only as an opt-in `v2.0.0+` convenience. Success means dropping freshly ripped discs into an intake folder and waking up to accurately named, properly ordered, edition-isolated, integrity-verified media with clean subtitles—without babysitting filenames, burning cloud AI tokens on routine rips, cluttering media folders with proprietary metadata files, or colliding with sister automation apps sharing the same drives.

---

## 2. Who It Is For (and Not For)

- **Built For:**
  - Personal physical-media collectors and home-lab operators digitizing legally owned DVDs, Blu-rays, and UHD Blu-rays into structured Plex/Jellyfin libraries on Windows.
  - Technical public users who bring their own legal disc rips and local tools (`MKVToolNix`, `FFmpeg`, `Tesseract`, and optional AI providers) and want a clean-room, portable, zero-lock-in ingestion and library-healing appliance under `MPL-2.0`.
- **Not Built For:**
  - Full multi-user media server hosting, remote transcode streaming, watch-history tracking ("Watched/Unwatched"), or cross-device resume sync as a replacement for Plex or Jellyfin (Redroom's expanded mini-media browser exists strictly for single-operator visual inspection, continuous QA boundary playback, and Library Healing).
  - Full-file video re-encoding, resolution-rung transcoding (`(144p)`–`(2160p)`), or cloud sync automation (those belong permanently to Housekeeping).
  - Game ROM or console optical-disc preservation and emulation management (that belongs to ShadowLibrary and emulation frontends).
  - Piracy, DRM circumvention, torrent/Usenet downloading, or all-in-one packs bundling copyrighted media or proprietary third-party binaries.

---

## 3. Non-Negotiable Principles

1. **Local-First Core & Pluggable Optional Agentic AI:** Fast deterministic heuristics (filenames, runtimes, chapter counts, disc track topology, local subtitle extraction, local Tesseract OCR, and local `faster-whisper` speech-to-text) must run 100% standalone offline with zero required cloud or AI packages. Cloud metadata lookups (`TMDB`/`TheTVDB`) and agentic escalation (`LLM`/`VLM` via local Ollama/OpenAI-compatible/LiteRT, BYO Gemini/OpenAI, MCP, or optional CLI/SDK agent bridges) sit behind a pluggable provider interface—strongly recommended during onboarding for ambiguous matching, split/gap-trim boundaries, contextual subtitle translation, and Library Healing, yet never required to install or run Redroom.
2. **Lossless by Default & Opt-In Smart-GOP Boundary Exception:** Redroom never runs full-file video transcoding or resolution-rung encoding. Compilation splits, multi-part merges, and subtitle track injections default to 100% lossless container operations (`mkvmerge` stream-copy), with an opt-in **Smart-GOP Boundary Cut** mode that stream-copies ~99% of video packets and re-encodes *only* the single boundary GOP (matching source codec via `libx264`/`libx265` at visually lossless CRF with strict audio stream-copy) when frame-exact dead-air removal or split cuts fall mid-GOP. Every movie or episode promotes into an isolated `<Edition>` folder (with bonus tracks in a unified `Extras\` folder) so multi-edition masters and 8-role subtitle suites never overwrite each other.
3. **Fail-Closed Data Safety & Zero-Clutter Media Folders:** Source rips and live canonical media libraries are sacred. Staging uses zero-copy NTFS hardlinks where possible, promotions run through a serialized atomic transfer with integrity verification and rollback on collision, missing or failed subtitle injection fails closed by keeping sidecar `.srt` files, and canonical media folders store **zero extra Redroom metadata files** beyond media masters, approved `.srt` sidecars, and optional `.mkv.hash` checksum sidecars (all caches, healing plans, and per-show ordering overrides live strictly inside Redroom's `data/` storage). Automated tests always run inside isolated temporary sandboxes—never touching live production directories or user configs.
4. **Good-Neighbor Sister-App Coexistence:** Redroom shares storage volumes and desktop presence cooperatively alongside Mother, Housekeeping, ShadowLibrary, and Greenroom—honoring `.hklock` volume locks, exchanging `.mkv.hash` CRC32 sidecars so downstream apps never redo checksum work, deferring heavy scheduled jobs under CPU, RAM, or fullscreen-game load, and yielding system tray ownership when supervised by Mother.
5. **Glass-Box Confidence & Human Override:** Every automated match and Library Healing diff plan must expose *why* it chose an episode, naming change, subtitle fix, or boundary cut (runtime, filename, spoken title hits, synopsis overlap, optional AI trace) and let the operator inspect, preview, override, quarantine, or halt all running jobs with one click.
6. **Clean-Room & Public-OSS-Ready Packaging:** Source control and packaged releases stay clean-room under `MPL-2.0` with neutral default configs, zero personal paths, handles, or secrets in tracked files or installers, user-provided external CLI tools invoked strictly as isolated headless subprocesses, and explicit human approval before any public history rewrite or repository visibility flip.

---

## 4. Hard Boundaries & Non-Goals

- **Explicit Non-Goals:**
  - **No Full-File Video Transcoding or Resolution-Rung Compression:** Redroom never encodes full-file H.264/HEVC/AV1 streams or `(144p)`–`(2160p)` resolution rungs; only opt-in single-GOP boundary re-encodes on mid-GOP cuts/merges are permitted, and full transcoding belongs permanently to Housekeeping.
  - **No Multi-User Media Server or Watch-History Platform:** Redroom does not manage user watch history, multi-user streaming profiles, cross-device resume state, or remote transcode streaming; its expanded mini-media browser exists solely for single-operator catalog QA, continuous boundary playback verification, and Library Healing.
  - **No Built-In Ripping Through `v1.0.0` (and Zero Bundled/DRM Code Ever):** Through `v1.0.0`, Redroom starts strictly from user-supplied local `.mkv` intake files. Optional user-supplied MakeMKV CLI drive-tray orchestration is permitted only in `v2.0.0+` as an opt-in, unbundled child-process integration—Redroom never ships decryption code, bundled rippers, or piracy/download sourcing.
  - **No Hard Private Dependencies:** Private or proprietary AI SDKs (such as `google-antigravity`) must never be mandatory core install dependencies; Redroom installs and runs cleanly from public packages alone.
- **Ecosystem & Ownership Seams:**
  - **Redroom owns:** intake folder watching and write-stability debouncing, container/chapter probing, 8-role subtitle demuxing, bitmap OCR and local ASR fallback, configurable global/per-show `TMDB` & `TheTVDB` episode and movie matching, lossless (and opt-in smart-GOP boundary) play-all splitting and gap-trimmed multi-part normalization/stitching, pluggable opt-in AI forensic escalation & contextual subtitle translation, mini-media QA preview, plan-then-approve Library Healing, CRC32-verified promotion into canonical `<Edition>` library folders, and declarative MCP/REST inspection hooks.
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
| `DEP-01` | Executive Vision & Governance (EXEC) | Stream | Portfolio ops rollup & compliance prep (Miles) |
| `DEP-02` | Project Management & Scheduling (PM) | Stream | Milestone pacing & state parity (Miles) |
| `DEP-03` | Research, R&D & Prior Art (RND) | Miles | Genre/product direction & greenlight calls (Stream) |
| `DEP-04` | Product & Game Design (DESIGN) | Stream | Living DESIGN*.md stewardship & systems math (Miles) |
| `DEP-05` | World, Narrative & Copy (NARRATIVE) | Stream | Copy drafting, _TellusBible lockstep & anti-slop review (Miles) |
| `DEP-06` | Visual Art & Brand (ART) | Stream | Asset pipelines, lossless renders & budgets (Miles) |
| `DEP-07` | Audio & AV Signal (AUDIO) | Miles | Creative audio & music taste sign-off (Stream) |
| `DEP-08` | UI/UX & Controls (UX) | Miles | Layout, feel & accessibility sign-off (Stream) |
| `DEP-09` | Systems & Software Architecture (ARCH) | Miles | Architectural scope & boundary review (Stream) |
| `DEP-10` | Core Engineering & Builds (ENG) | Miles | Zero-warning 250/400/600 SLOC builds; milestone sign-off (Stream) |
| `DEP-11` | Data, Schemas & Persistence (DATA) | Miles | Schema collision /grill-me decisions (Stream) |
| `DEP-12` | Performance & Optimization (PERF) | Miles | Target hardware & performance budget sign-off (Stream) |
| `DEP-13` | Quality Assurance & Testing (QA) | Miles | Stage 2 Sandbox E2E & 2-tier logs; v1.0.0 playtest sign-off (Stream) |
| `DEP-14` | Security, Clean-Room & Bible Gates (SEC_GOV) | Miles | Public visibility flips & exception sign-off (Stream) |
| `DEP-15` | Release Engineering & Packaging (REL) | Miles | Release push approval on gated/public repos (Stream) |
| `DEP-16` | Documentation & Knowledge (DOCS) | Miles | Root Quartet, Manual Shelf & manual Notion syncs (Stream) |
| `DEP-17` | Website & Storefronts (WEB_STORE) | Miles | Storefront pricing & reveal approval (Stream) |
| `DEP-18` | Marketing, Positioning & PR (MKT) | N/A — Handled at studio level | Managed via studio _Marketing hub |
| `DEP-19` | Socials, Community & Merch (SOC_COMM) | N/A — Handled at studio level | Managed via studio _Marketing & _MerchStores |
| `DEP-20` | Pre-Launch Analysis & Readiness (PRE_LAUNCH) | Miles | Final launch Go/No-Go decision (Stream) |
| `DEP-21` | Post-Launch Analysis & Live Support (POST_LAUNCH) | Miles | Minor/major roadmap prioritization (Stream) |
| `DEP-22` | Legal, Finance & Business Ops (BIZ_LEGAL) | Miles | Bank/payout execution, filings & legal signatures (Stream) |
