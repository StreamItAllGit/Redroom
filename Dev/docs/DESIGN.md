# Product Design Document: Redroom

- **Archetype:** `DESKTOP_SUITE` (`SIS` — Modular Local Appliance) *(with `TOOL_DAEMON` & `WEB_MOBILE_EXT` mixins)*
- **Status:** `Active Living Spec`
- **Current Baseline:** `v0.2.1` (`Implemented` — Public Beta) · **Active Target Horizon:** `v0.3.0` (`Locked for v0.3.0` / `Draft`)
- **Last Updated:** `2026-12-06`
- **Charter & Manual Anchors:** [CHARTER.md](CHARTER.md) · [ROADMAP.md](ROADMAP.md) · [FEATURES.md](FEATURES.md) · [ARCHITECTURE.md](ARCHITECTURE.md) · [INTERFACES.md](INTERFACES.md)

---

## 1. Executive Summary & What Redroom Is (and Isn't)

Redroom is a local-first, autonomous **darkroom appliance** for Windows sitting between raw optical disc `.mkv` rips and a clean Plex or Jellyfin media library. Its sole mission is turning messy disc tracks into accurately identified, ordering-authority-aligned (`TMDB` or `TheTVDB`), 8-role subtitled, cleanly split/merged, edition-isolated, and CRC32-verified media masters—while keeping operator interaction focused on a high-signal light table, a mini-media inspection browser, and reviewable library healing.

### What Redroom IS
1. **Set-and-Forget Darkroom Ingestion Pipeline:** Automatically watches local `.mkv` intake folders until write locks clear, hardlink-stages with zero copy overhead, extracts/OCRs/transcribes 8-role subtitles, identifies episodes and movies, splits play-all compilations, merges multi-part rips, and promotes verified masters into `<Edition>` subfolders and unified `Extras/`.
2. **Agentic Core Engine (Identification, Splitting, Merging & Healing):** Deterministic heuristics, Tesseract OCR, and local `faster-whisper` ASR (`ctranslate2`, zero `torch`) run standalone offline with zero required config—while onboarding strongly recommends pairing an LLM/VLM (local Ollama/OpenAI-compatible/LiteRT, BYO Gemini/OpenAI, or an optional external CLI/SDK agent bridge such as `agy`) because agentic reasoning drives Redroom's hardest work: ambiguous disc matching, finding clean episode boundaries, removing dead-air gaps between merged parts, and healing existing libraries.
3. **Lossless by Default + Surgical Boundary Precision:** Uses lossless `mkvmerge` / stream-copy operations by default, with an opt-in **smart-GOP boundary cut** option that stream-copies ~99% of the file and re-encodes only the boundary GOP when frame-exact dead-air removal or compilation splits fall mid-GOP.
4. **Light Table, Mini-Media Browser & Library Healing Console:** Pairs a dark 7-tab control deck with an expanded **Library + Previewer mini-media browser** (cover art, episode synopses, continuous QA playback, rung grouping) and a **Plan-then-Approve Library Healing** workflow (with an opt-in autonomous toggle) across full libraries or selected folders.
5. **Configurable Ordering Authority (`TMDB` & `TheTVDB`):** Supports global defaults and per-show/per-library overrides across `TMDB` and `TheTVDB` so operators are never stranded by upstream metadata ecosystem changes.

### What Redroom ISN'T (Hard Boundaries)
- **Not a Video Transcoder or Compression Engine:** Full-file H.264/HEVC/AV1 encoding and `(144p)`–`(2160p)` resolution-rung generation remain strictly out of scope (left to downstream media-management tools).
- **Not a Multi-User Media Streaming Server:** Remote family streaming, watch-status tracking, user accounts, and playback queues belong to dedicated media servers such as Plex or Jellyfin.
- **Not a Game ROM or Optical Game-Disc Vault:** Console ROMs, game ISOs, and emulator saves remain strictly outside Redroom's scope.
- **Not a Cross-Media Personal Catalog Hub:** Long-term multi-domain collection tracking belongs to external catalog applications integrating strictly via clean REST/MCP contracts.
- **Not a Ripper / DRM Tool or Bundled Binary Pack:** Distributed clean-room under `MPL-2.0` starting from user-owned local `.mkv` files and user-installed external tools (`MKVToolNix`, `FFmpeg`, `Tesseract`). Optional external MakeMKV CLI drive-tray orchestration remains strictly a future stretch idea.

---

## 2. Autonomy & Safety Posture

| Decision Point | Default Behavior (`Implemented` / `Locked`) | Opt-In Escalation |
| :--- | :--- | :--- |
| **Intake -> Staging** | **Auto-Ingest & Stage:** Watcher debounces incoming `.mkv` rips, hardlinks into `.staging/`, runs OCR/ASR + matching/splitting automatically. | Manual `Scan` / `Stage` triggers or `--dry-run` simulation. |
| **Staging -> Library** | **Human-Gated Promote:** Holds staged items on the Light Table for 1-click operator review and promotion. | `isAutoPromoteEnabled: true` promotes items meeting `confidenceThresholdPercent` (`90%` default). |
| **Container Edits** | **100% Lossless (`mkvmerge`):** Snaps splits and gap trims to existing keyframes (`0` re-encoding). | Opt-in **Smart-GOP Boundary Cut** re-encodes only boundary GOPs on mid-GOP seams. |
| **Library Healing** | **Plan-then-Approve:** Scans full library or selected show/folder and previews a diff plan before touching live files. | Opt-in **Autonomous Healing** toggle auto-applies high-confidence non-destructive fixes. |
| **AI & Offline Baseline** | **Zero-Config Offline Core:** Deterministic heuristics + Tesseract + `faster-whisper` work out-of-the-box; UI strongly recommends configuring an LLM/VLM. | Pluggable local/cloud LLMs + optional external CLI/SDK agent adapter inside Tier 4 sandbox. |

---

## 3. Spoke Routing Map

All design chapters sit flat inside `Dev/docs/` so every domain keeps full behavioral rules, diagrams, and acceptance bars without bloating a single file.

| Domain / Topic | Maturity | Target Horizon | Document | Summary |
| :--- | :--- | :--- | :--- | :--- |
| **Pipeline, Splitting & Agentic Engine** | `Implemented` / `Locked for v0.3.0–v0.4.0` | `v0.2.1` -> `v0.4.0` | [DESIGN.PipelineAndAgents.md](DESIGN.PipelineAndAgents.md) | Auto-ingest/human-promote pipeline, 8-role subtitle OCR/ASR, pluggable AI (`LLM/VLM` + CLI bridge) in `v0.3.0`; lossless + smart-GOP splits/gap-trims & Library Healing (with contextual subtitle translation) in `v0.4.0`. |
| **Screens, Mini-Media Browser & UX** | `Implemented` / `Locked for v0.4.0` | `v0.2.1` -> `v0.4.0` | [DESIGN.ScreensAndUX.md](DESIGN.ScreensAndUX.md) | 7-tab Obsidian/Crimson shell, docked terminal, mobile PWA, 4 mandatory UI states, Inspector Light Table, plus `v0.4.0` mini-media Library Browser (`5 GB` default metadata cache) & Healing UX. |
| **Data Contracts, Editions & Ordering** | `Implemented` / `Locked for v0.3.0` | `v0.2.1` -> `v0.3.0` | [DESIGN.DataAndOrdering.md](DESIGN.DataAndOrdering.md) | `TMDB` vs. `TheTVDB` global + per-show ordering (`SettingsStoreV2` map only; zero clutter inside media folders), `<Edition>` / `Extras/` / `ptX` paths, DPAPI secrets, quarantine & `.mkv.hash`. |
| **Ecosystem Contracts & Stretch Horizon** | `Implemented` / `Locked for v0.5.0` | `v0.2.1` -> `v2.0.0` | [DESIGN.EcosystemContracts.md](DESIGN.EcosystemContracts.md) | Reverse-proxy gateway contract (`/app/redroom/`), `Warm/Cold/Disabled` residency, `.hklock`/`.mkv.hash` peer seams, `v0.5.0` quiesce + stretch FastMCP, and `v1.1+` stretch ideas. |

---

## 4. High-Level Technical Direction *(Target Boundary with `ARCHITECTURE.md`)*

- **Process & Packaging Topology:** Thin `.NET 8` native root launcher (`Redroom.exe`) -> detached Python 3.12+ (`embedded Python 3.13` in Offline Setup) ASGI daemon (`127.0.0.1:5180` or `/app/redroom/` behind an optional reverse-proxy gateway) with `<1.5s` health bind and two-phase background hydration, plus pure `ctypes` Win32 tray (suppressed under `--managed-by-suite`) and Typer CLI.
- **Modular Package Structure (`v0.2.1` -> `v0.3.0`):** Cohesive `<= 380` code-only SLOC modules split across `redroom/core/` (config, paths, DPAPI secrets, settings v2, hashing, locks, prober, ASR) and `redroom/features/{ingestion,subtitles,matching,integrity,ai,web,mcp}/` with zero silent `except:` handlers.
- **Path Containment & Configuration Precedence:** `CLI Flags (--data-dir, --config, --log-dir, --port)` > `Environment Variables` > `SettingsStoreV2 (data/config/settings*.json)` > `Built-in Defaults`, keeping automated tests (`APP_ISOLATED_TEST=1`) 100% isolated from live installs and user media drives.
- **Atomic Mutation & Fail-Closed Persistence:** Hardlink staging (`.staging/`), temporary-file + `os.replace()` JSON writes with `.bak` recovery, `PidSentinelLock` volume locks, `.mkv.hash` CRC32 verification, and fail-closed `.srt` sidecar preservation if MKV muxing fails.

---

## 5. Resolved & Open Design Decisions (`Q-01`–`Q-05`)

| ID | Target | Design Decision / Open Question | Impacted Spoke | Status |
| :--- | :--- | :--- | :--- | :--- |
| `Q-01` | `v0.3.0` | **Per-Show Ordering Persistence:** Stored strictly inside Redroom's `SettingsStoreV2` (`data/config/settings.pipeline.json` map) with **zero** extra Redroom metadata files written inside Plex/Jellyfin media folders (only media, approved `.srt` sidecars, and optional `.mkv.hash` live in media folders). | [DESIGN.DataAndOrdering.md](DESIGN.DataAndOrdering.md) | `Locked (2026-12-06)` |
| `Q-02` | `v0.4.0` | **Smart-GOP Boundary Encoder Policy:** Match source video codec (`libx264`/`libx265`) on the single boundary GOP at visually lossless `CRF 14–16` with strict audio stream-copy (~99% of video packets stream-copied). | [DESIGN.PipelineAndAgents.md](DESIGN.PipelineAndAgents.md) | `Locked (2026-12-06)` |
| `Q-03` | `v0.4.0` | **Library Healing Scope & User-Picked Autonomy:** Covers malformed/bad-OCR subtitle inspection & repair, episode/movie match verification, strict Plex/Jellyfin naming + tag suggestions, optional `<Edition>` tagging, optional `.srt` insert/sidecar generation, add/remove subtitle languages (including contextual LLM translation with line, title, ~timestamp & surrounding lines), and show re-ordering. User selects their preferred autonomy level (Plan-then-Approve default vs. selected auto-fix classes). | [DESIGN.PipelineAndAgents.md](DESIGN.PipelineAndAgents.md) | `Locked (2026-12-06)` |
| `Q-04` | `v0.4.0` | **Mini-Media Cache Budget & Zero-Clutter Rule:** Stored strictly in Redroom's `data/cache/` (never in media folders). User-configurable LRU budget defaulting to **`5 GB`** for metadata, artwork, synopses, and lightweight QA cache (with `100 GB`+ guidance if the user opts into caching full 4K Blu-ray streams). | [DESIGN.ScreensAndUX.md](DESIGN.ScreensAndUX.md) | `Locked (2026-12-06)` |
| `Q-05` | `v1.1.0+` | `[OPEN: Stretch horizon sequencing—whether waveform boundary UI (v1.1) or opt-in external MakeMKV CLI orchestration (v2.0) stays prioritized after v1.0 GA (Target: v1.1.0+)]` | [DESIGN.EcosystemContracts.md](DESIGN.EcosystemContracts.md) | Parked stretch horizon |

---

## 6. Design Change Log

| Date | Version | Summary of Decision or Revision | Affected Docs |
| :--- | :--- | :--- | :--- |
| `2026-12-06` | `v0.3.0`–`v1.0.0` | Re-scoped `v0.3.0 -> v0.4.0 -> v0.5.0 -> v1.0.0 GA` progression and locked `Q-01`..`Q-04` (`SettingsStoreV2`-only ordering map, zero extra files in media folders, `libx264`/`libx265` `CRF 14–16` smart-GOP boundary cuts, full Library Healing suite + contextual LLM subtitle translation + user-picked autonomy, `5 GB` default metadata cache). | `DESIGN.md`, `DESIGN.*.md`, `CHARTER.md`, `ROADMAP.md`, `FEATURES.md`, `tasklist.md` |
| `2026-12-06` | `v0.2.1` -> `v0.3.0` | Replaced the initial 41-line stub with a public-ready Hub-and-Spoke living spec (`DESKTOP_SUITE` + `TOOL_DAEMON` + `WEB_MOBILE_EXT`): locked darkroom identity (what Redroom IS vs. ISN'T), Auto-Ingest + Human-Gated Promote defaults, agentic core (`LLM/VLM` + optional CLI bridge) for splits/gap-trimmed merges/matching, optional smart-GOP boundary cuts, Plan-then-Approve Library Healing (+ autonomous toggle), global/per-show `TMDB` & `TheTVDB` ordering, expanded mini-media Library Browser, generic external contract boundaries (zero sibling-app callouts), SVG flow diagrams, and UI mockups. | `DESIGN.md`, `DESIGN.PipelineAndAgents.md`, `DESIGN.ScreensAndUX.md`, `DESIGN.DataAndOrdering.md`, `DESIGN.EcosystemContracts.md` |
| `2026-11-30` | `v0.2.0` -> `v0.3.0` | Synthesized initial baseline design stub from shipped architecture and roadmap. | `DESIGN.md` |
