# Redroom — Design Spoke: Pipeline, Splitting, Merging & Agentic Engine

**Parent Hub:** [DESIGN.md](DESIGN.md)  
**Maturity:** `Implemented` *(core pipeline, OCR/ASR, lossless splits)* · `Locked for v0.3.0–v0.4.0` *(pluggable AI in `v0.3.0`; smart-GOP option & Library Healing in `v0.4.0`)*  
**Target Horizon:** `v0.2.1` -> `v0.4.0`  
**Last Updated:** `2026-12-06`

---

## 1. Purpose & Darkroom Pipeline Philosophy

Redroom operates like a photographic darkroom: raw optical `.mkv` rips enter an intake tray, get developed automatically in zero-copy staging, and wait on the light table for clean promotion into the canonical library (unless the operator explicitly enables autonomous promotion).

```mermaid
stateDiagram-v2
    [*] --> IntakeWatch: Drop .mkv into sourceDir
    IntakeWatch --> WriteStabilityCheck: 1s size + Win32 lock debounce
    WriteStabilityCheck --> HardlinkStaging: Stable (standalone ranked before play-all)
    HardlinkStaging --> ProbeAndSubtitles: ffprobe + mkvmerge + 8-role OCR/ASR
    ProbeAndSubtitles --> DeterministicMatch: Runtime, filename, chapters, dialogue
    DeterministicMatch --> CompilationSplitOrMerge: Play-all split / multi-part ptX
    DeterministicMatch --> AgenticEscalation: Below threshold OR split/gap-trim ambiguity
    AgenticEscalation --> CompilationSplitOrMerge: Propose IDs / split / gap-trim plan
    CompilationSplitOrMerge --> LightTableReview: Human-Gated Promote (Default)
    CompilationSplitOrMerge --> AtomicPromote: Opt-in Auto-Promote (>= threshold)
    LightTableReview --> AtomicPromote: Operator 1-click Approve / Override
    LightTableReview --> Quarantine: Operator Quarantine / Reject
    AtomicPromote --> [*]: CRC32 verify + .mkv.hash + optional source cleanup
```

---

## 2. Stage-by-Stage Rules & Invariants

### 2.1 Intake Debouncing & Priority Ordering (`Implemented`)
- **Write-Stability Guard:** `RipDebounceHandler` checks file size stability and Win32 share locks (`fileStabilitySeconds`, `30s` default) before enqueueing any `.mkv` so active rips or network copies are never touched mid-write.
- **Standalone-First Queueing:** Standalone episodes and single-feature rips process ahead of multi-episode Play-All compilations so the matcher narrows remaining candidate episodes before tackling long omnibus discs.
- **Zero-Copy Staging:** Uses NTFS hardlinks inside `<sourceDir>\.staging\` where possible (`0` extra disk bytes on same volume; safe copy fallback cross-volume).

### 2.2 8-Role Subtitle Extraction, OCR Circuit Breaker & Local ASR (`Implemented`)
- **Single-Pass Demuxing:** Extracts embedded text (`.srt`/`.ass`) and bitmap tracks (`PGS`/`.sup`, `VobSub`/`.idx+.sub`) in a single `mkvextract` pass.
- **8-Role Suite:** Produces normalized UTF-8 sidecars (`Master.srt`, `Regular.srt`, `Forced.srt`, `Translation.srt`, `JPN.srt`, `Commentary.srt`, `Extra.srt`, `Auto.srt`) and injects them non-destructively into `.mkv` containers (`sidecar_and_inject` default; `sidecar_only` or `inject_only` configurable) while retaining original optical bitmap tracks.
- **Circuit Breaker & Zero-Torch ASR Fallback:** Runs per-sheet OCR with a deterministic 10-minute crash circuit breaker that falls back in `<3s` to Tesseract OCR; if no usable subtitle stream exists, falls back to local `faster-whisper` (`ctranslate2`, zero `torch` dependency).
- **Fail-Closed Delivery:** If MKV muxing fails (`verify_mkv_ebml_header` or `mkvmerge` error), Redroom retains `.srt` sidecars on disk and surfaces a structured warning rather than dropping subtitle work.

### 2.3 Progressive Matching & Ordering Authority (`Implemented` + `v0.3.0` Expansion)
- **Multi-Signal Matching:** Correlates normalized disc/track filenames, runtime tolerance (`15%` movies / `20%` TV default), chapter count/durations, and full-window dialogue keyword hits against TMDB/TheTVDB caches.
- **Transparent Evidence:** Every match surfaces confidence score and exact evidence pills (runtime delta, chapter alignment, dialogue hits, or AI forensic trace) on the Light Table.
- **Ordering Authority:** Uses global + per-show ordering (`TMDB` or `TheTVDB`—see [DESIGN.DataAndOrdering.md](DESIGN.DataAndOrdering.md)).

### 2.4 Compilation Splitting & Gap-Trimmed Multi-Part Merging (`Implemented` + `v0.3.0` Smart-GOP Option)
- **Play-All Splitting:** Identifies individual episode boundaries inside combined disc rips using chapter markers, silence/black-frame cues, dialogue alignment, and agentic boundary inspection.
- **Multi-Part Normalization & Gap-Trimmed Merging:** Handles split episodes and multi-disc movies (`Disc 1`/`Disc 2`, `pt1`/`pt2`) under `merge` (default `autoMergeMultipartMedia: true`) or `keep_ptx` (`leaveMultipartFilesSplit: false`). When merging parts, the pipeline + agent detect and trim empty dead air / black-frame gaps between segments so playback transitions cleanly.
- **Lossless Default vs. Optional Smart-GOP Boundary Cut (`v0.4.0`):**
  - **Default (`Lossless`):** All cuts and gap trims use `mkvmerge` / stream-copy snapped to the cleanest surrounding video keyframes (`0` pixel re-encoding), surfacing the exact keyframe snap delta in the Inspector.
  - **Opt-In (`Smart-GOP Boundary Cut`):** When frame-exact dead-air removal or episode split seams fall mid-GOP, the pipeline stream-copies ~99% of the body and re-encodes *only* the single boundary GOP matching the source codec (`libx264`/`libx265`) at visually lossless `CRF 14–16` with strict audio stream-copy—preserving Redroom's non-goal against full-file transcoding.

---

## 3. Agentic Core Engine & Pluggable Providers (`Locked for v0.3.0`)

Agentic AI is a first-class engine in Redroom—not an afterthought—driving the tasks heuristics alone cannot solve reliably: hard play-all boundary detection, dead-air gap trimming between merged parts, ambiguous episode/disc identification, and Library Healing.

### 3.1 Zero-Config Offline Baseline + Onboarding Recommendation
- **Out-of-the-Box Guarantee:** Deterministic heuristics, Tesseract OCR, and `faster-whisper` ASR work 100% standalone offline with zero API keys or extra downloads. Uncertain rips sit safely on the Light Table for manual override instead of failing.
- **Strong LLM/VLM Recommendation:** First-run onboarding and `Doctor` clearly recommend configuring an LLM/VLM (or optional CLI/SDK agent bridge) to unlock autonomous split detection, gap-trimmed merging, forensic matching, and Library Healing.

### 3.2 Pluggable Provider Matrix (`redroom/features/ai/`)
| Provider Adapter | Transport | Install Requirement | Role |
| :--- | :--- | :--- | :--- |
| **Local LLM / VLM** | `Ollama` / `OpenAI-compatible` (`aiLocalOpenAiUrl`) / `LiteRT` | Optional local runtime | Zero-cloud-cost local reasoning and vision inspection. |
| **BYO Cloud API** | `Gemini` / `OpenAI-compatible` | DPAPI-encrypted user key | High-accuracy multimodal/forensic escalation. |
| **External CLI / SDK Agent Bridge** | Optional CLI / SDK bridge (e.g., `agy` / `antigravityCliPath`) | Optional extra (never breaks standalone installs when absent) | First-class agentic workflow adapter for operators using local CLI agent tooling. |
| **MCP Client Adapter** | Loopback / stdio MCP client | Optional | Connects external reasoning tools cleanly behind uniform provider interface. |

### 3.3 Tier 4 Forensic Sandbox Containment (`Locked for v0.3.0`)
When the agent inspects raw media or runs forensic probe scripts:

- **Minimal Environment Scrub:** Strips host `os.environ` down to a strict allowlist (never exposing host API keys, DPAPI secrets, or unrelated user tokens inside sandbox scripts).
- **Read-Only Media & Escape Guard:** `_audit_guard` blocks host filesystem mutations, arbitrary outbound sockets, and `ctypes` escapes; tool execution uses bounded per-item token/turn budgets, connect/read timeouts, HTTP `429` backoff, and prompt path-PII redaction.
- **Hallucinated-ID Rejection:** Candidate episode/movie IDs proposed by any model are cross-checked against live TMDB/TheTVDB responses before reaching the Light Table or Library Healing plan.

---

## 4. Library Healing Workflow (`Locked for v0.4.0`)

Redroom extends its darkroom precision to existing libraries via **Library Healing**, strictly storing all healing plans, caches, and diagnostics inside Redroom's `data/` storage (never cluttering media folders with extra files beyond approved `.srt` sidecars and optional `.mkv.hash`):

1. **Targeted or Full Scope:** Operator selects either an entire canonical library root or specific show/movie folders in the `Library` tab.
2. **Diagnostic & Repair Capabilities:**
   - **Subtitle Quality & Language Suite:** Detect malformed or badly-OCRed subtitles and repair them; optionally insert `.srt` tracks or generate sidecars; optionally add or remove subtitle languages—including **contextual LLM subtitle translation** passing each line, source title, approximate timestamp, and surrounding lines for context.
   - **Match Verification & Show Re-Ordering:** Verify that promoted episodes and movies actually match canonical metadata and cleanly re-order shows when switching between `TMDB` and `TheTVDB` authorities.
   - **Plex/Jellyfin Naming, Editions & Tag Suggestions:** Enforce Plex/Jellyfin naming rules, suggest metadata tags, and optionally add `<Edition>` tags without touching external transcode rungs.
3. **Plan-then-Approve (Default) & User-Picked Autonomy:** Generates an interactive diff plan listing every proposed change with confidence and risk labels (`Safe Metadata/Sidecar` vs. `Container Remux`). Nothing touches disk until approved, and the user configures which healing categories may run autonomously vs. always requiring review.
4. **Audit & Rollback Safety:** Every applied fix updates `.mkv.hash` sidecars, logs to `promoted_integrity.json`, and stages displaced files into rotatable `QuarantineStoreV2` (`data/quarantine/`) rather than permanent deletion.

---

## 5. Acceptance & Verification Bar

- [ ] **Offline Zero-Key Run:** Fresh install with zero AI credentials ingests, OCRs/ASRs, matches high-confidence rips, stages into `.staging/`, and holds on Light Table for 1-click promote.
- [ ] **Agentic Escalation & Budgets:** Mocked LLM/VLM + optional CLI bridge resolve ambiguous play-all split and gap-trimmed merge inside sandbox bounds with zero host-env leaks and proper token-cap halt on runaway loops.
- [ ] **Smart-GOP Boundary Verification:** Opt-in smart-GOP mode produces clean playback across cut/merge seams while leaving `> 95%` of video packets stream-copied (external downstream transcode rungs untouched).
- [ ] **Library Healing Plan Safety:** Selected-folder healing scan against mixed TMDB/TVDB shows produces an accurate dry-run diff plan with zero disk mutations until approved.
