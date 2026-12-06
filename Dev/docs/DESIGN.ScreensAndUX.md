# Redroom — Design Spoke: Screens, Mini-Media Browser & UX

**Parent Hub:** [DESIGN.md](DESIGN.md)  
**Maturity:** `Implemented` *(7-tab shell, terminal, PWA, HTTP 206 previewer)* · `Locked for v0.4.0` *(mini-media browser expansion, Library Healing UX)*  
**Target Horizon:** `v0.2.1` -> `v0.4.0`  
**Last Updated:** `2026-12-06`

---

## 1. Purpose & Darkroom UX Tone

Redroom's interface embodies **focused darkroom utility**: calm Obsidian and Crimson (`#ef4444`) surfaces, zero visual noise, honest confidence breakdowns, instant emergency halts (`Pause`, `Stop All`, `Quarantine`), and a pleasant **mini-media browser** for inspecting and healing promoted collections—without drifting into a multi-user Plex/Jellyfin clone or a transcode farm.

---

## 2. Information Architecture & Persistent Shell (`Implemented`)

### 2.1 Desktop `100dvh` Shell & Mobile PWA
- **7 Primary Workspace Tabs** (top tab bar on desktop, sticky bottom navigation bar on mobile `<= 768px` with `0` horizontal overflow):
  1. **Queue (`Dashboard`):** Intake readiness, active pipeline/promotion/solver progress tracks, quick `Scan` / `Stage` / `Promote All` triggers, and 1-click pending approvals.
  2. **Inspector (`Light Table`):** Deep match-evidence breakdown, side-by-side candidate switching (`TMDB` / `TheTVDB`), split/merge seam previews, AI forensic trace, and HTTP `206` preview launch.
  3. **Library (`Mini-Media Browser & Healing`):** Canonical library explorer across drives, `<Edition>` & external rung grouping (`(Original).mkv` + `(144p)`–`(2160p)`), **cover art + episode synopses + continuous QA playback**, and **Library Healing** scan/diff controls.
  4. **Schedules:** Dynamic cadence schedules, Smart Heavy-Load Auto-Deferral status (CPU / RAM / fullscreen-game guard), and 5-tier Win32 priority settings.
  5. **Remote:** Tailscale HTTPS (`:8580`) pairing, QR code, API token rotation, and Admin PIN session management.
  6. **Doctor:** External tool health (`MKVToolNix`, `FFmpeg`, `Tesseract`, `faster-whisper`), AI provider connectivity check + onboarding recommendation nudge, `.hklock` coexistence lock status, and 1-click diagnostic bundle export.
  7. **Settings:** Granular `SettingsStoreV2` controls (`Intake & Paths`, `Pipeline & Ordering`, `Subtitles & Splitting`, `AI Providers`, `Security & Gateway`), compact/comfortable density toggle, and `.bak`/snapshot restore.
- **Persistent Shell Controls:**
  - Live SSE heartbeat & connection status badge (`/api/v1/events`, `10s` keepalive).
  - Isolated multi-track progress strip (`pipeline`, `promotion`, `solver`) so long promotions never mask quick matching jobs.
  - **Emergency Controls:** Always-accessible `Stop All` (`/api/v1/jobs/stop-all`), `Suspend`, and `Quarantine` actions.
  - **Docked Resizable Bottom Terminal:** Live structured logs + filter pills without leaving the current tab.
  - **Subtle Pre-1.0 Version Badge:** Shown in `Settings` and unobtrusively in the shell header.

---

## 3. Four Mandatory UI States (Every Tab & Drawer)

| State | Design Requirement |
| :--- | :--- |
| **1. Empty / First-Run Onboarding** | Actionable guided setup card (pick `sourceDir` + `libraryDir`, check `Doctor` dependencies, **strong non-blocking recommendation to configure an LLM/VLM or CLI agent bridge** while confirming zero-key offline mode works right away). Zero blank dead-end views. |
| **2. Loading / Scanning** | Deterministic progress tracks (`pipeline` / `promotion` / `solver`) with item counts, phase labels (`Probing`, `OCR`, `Matching`, `Promoting`), `<= 15s` SSE heartbeats, and instant `Cancel` / `Stop All`. |
| **3. Populated** | Keyboard-friendly list/grid navigation, drive-root filter pills, `Flat` vs. `Grouped` view (`<Edition>` + `ptX` + rungs), search/sort, and non-focus-stealing Inspector/Preview drawers. |
| **4. Error / Offline / Contention** | 3-part actionable banner: **(1) What happened** (e.g., volume locked by an active peer `.hklock` or OCR circuit-breaker tripped), **(2) Why**, and **(3) Exact next action** (`Wait / Auto-Defer`, `Open Doctor`, or `Switch to Tesseract`). |

---

## 4. Expanded Library + Mini-Media Browser (`Locked for v0.4.0`)

Redroom's `Library` and HTTP `206` previewer expand intentionally toward a clean **single-operator mini-media browser** so reviewing ripped discs and verifying healed libraries feels effortless inside one app:

- **Rich Visual Context:** Show/movie cards and episode rows display cached poster/cover art, season/episode synopsis, runtime, active ordering authority badge (`TMDB` vs. `TheTVDB`), `<Edition>` tags (`DVD`, `BR`, `UHD`), and `.mkv.hash` CRC32 status.
- **Redroom-Owned Cache (`5 GB` Default Metadata Budget):** All artwork, synopses, and preview caches live strictly inside Redroom's `data/cache/` with user-configurable LRU caps (defaulting to **`5 GB`** for metadata/artwork/lightweight previews, with `100 GB`+ guidance if an operator opts into caching full 4K Blu-ray remuxes)—never writing extra files into Plex/Jellyfin media folders.
- **Continuous QA Playback:** Built-in fragmented MP4 + WebVTT player supports continuous episode-to-episode playback (ideal for verifying compilation split boundaries, multi-part seamless merges, and 8-role subtitle sync across episodes) plus 1-click "Launch Local Player".
- **Rung & Edition Clarity:** Sibling resolution rungs produced externally (`(144p)`–`(2160p)`) group neatly under `(Original).mkv` without cluttering episode lists.
- **Strict Boundary vs. Media Servers:** Redroom's mini-media browser does **not** track watch history ("Watched/Unwatched"), multi-user profiles, resume-position sync across devices, or remote transcode streaming—those remain strictly out of scope.

---

## 5. Library Healing & Inspector Light-Table Flows (`Locked for v0.4.0`)

### 5.1 Inspector Light-Table Flow (Intake Staging)
1. **Select Staged Item:** View confidence score, evidence pills (`Runtime +0.4s`, `Dialogue 8/10 hits`, `AI Trace`), and split/merge boundary markers (showing exact keyframe snap delta vs. smart-GOP boundary preview).
2. **Override or Consult:** Manually re-assign show/movie/episode, flip per-show ordering (`TMDB` <-> `TheTVDB`), adjust split/merge behavior, or invoke **Agent Consult** on demand.
3. **Approve or Quarantine:** 1-click `Promote` moves verified master + `.srt` + `.mkv.hash` to library; `Quarantine` isolates bad rips safely.

### 5.2 Library Healing Flow (`Library` Tab -> `Heal Selection` Drawer)
1. **Scope Selection:** Choose `Entire Library`, a specific `Media Root`, or checked `Show / Movie` cards.
2. **Heal Scan:** Runs deterministic + agentic audit in background (`solver` progress track), checking ordering mismatches, missing 8-role subtitles, unsplit play-all tracks, and `ptX` merge opportunities.
3. **Review Diff Plan:** Displays structured table (`Current Path / Ordering` -> `Proposed Target / Action` + `Reason` + `Risk Badge`). Operator toggles individual checkboxes, previews affected segments in the mini-media player, and clicks `Apply Approved Plan` (or enables the opt-in `Autonomous Safe Healing` toggle in Settings).

---

## 6. Responsive, Accessibility & Design Hygiene Rules

- **Touch & Pointer Targets:** Minimum `44x44` CSS px controls on mobile bottom nav and action buttons; hover states never gate essential actions.
- **Zero-Overflow Breakpoints:** Desktop (`>= 1024px`), tablet (`768–1023px`), and mobile portrait (`390x844`) maintain `0` horizontal overflow and accessible ARIA tab/region landmarks.
- **2-Line Descriptive Tooltips & Microcopy:** Consistent `Title Case` headers, plain-English labels (no raw internal symbol names), and explicit confirmation modals before destructive actions (`Quarantine Delete`, `Replace Existing Edition`, or `Apply Bulk Healing`).

---

## 7. Acceptance & Verification Bar

- [ ] **Responsive E2E Bounds:** Stage 2 CDP verification confirms `0` horizontal overflow, `0` console errors, and intact navigation across desktop (`1280x800`) and mobile (`390x844`) both standalone (`:5180`) and reverse-proxied (`/app/redroom/`).
- [ ] **Mini-Media Browser & Healing UX:** Library cards render cover art/synopses cleanly without blocking `os.scandir()` fast path; continuous QA playback advances cleanly across episodes; Heal Diff Drawer blocks mutation until approved (unless Autonomous toggle is explicitly on).
