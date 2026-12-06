# Redroom — Design Spoke: Ecosystem Contracts & Stretch Horizon

**Parent Hub:** [DESIGN.md](DESIGN.md)  
**Maturity:** `Implemented` *(reverse-proxy contract, `.hklock`/`.mkv.hash`, Smart Deferral)* · `Locked for v0.5.0` *(Updater Quiesce + Stretch FastMCP)* · `Stretch` *(Waveform Studio, Extras, MakeMKV)*  
**Target Horizon:** `v0.2.1` -> `v2.0.0`  
**Last Updated:** `2026-12-06`

---

## 1. Purpose & Self-Contained Contract Design

Redroom documents only the interfaces, locks, sidecars, and manifests it owns—never hardcoding assumptions about external companion apps whose internal designs or boundaries may evolve. Any external gateway, transcoding tool, or catalog consumer integrates strictly through these explicit contracts.

```mermaid
flowchart LR
    BoundaryDiagram
```

---

## 2. Optional Reverse-Proxy Gateway & Supervisor Contract (`Implemented`)

### 2.1 Manifest & Subpath Proxy Contract (`Dev/suite.manifest.json`, `schemaVersion: 2`)
- **Dual-Access Routing:** Operates identically both standalone (`http://127.0.0.1:5180`) and behind an external reverse-proxy gateway at `/app/redroom/`, normalizing `X-Forwarded-Prefix` and configured gateway origin headers across REST, SSE `/api/v1/events`, HTTP `206` preview streams, `./` static assets, and `sw.js`.
- **Single-Tray Governance:** Standalone Win32 tray (`ctypes`) runs when launched directly and yields automatically under `--managed-by-suite` whenever a supervisor tray mutex is held so operators never see duplicate tray icons.
- **Residency Lifecycle (`warm` / `cold` / `disabled`):** Supports idle spin-down (`15m` default) and instant Cold-Wake on UI navigation, API requests, or due schedules (`--managed-by-suite --bind 127.0.0.1 --port {port}`).

### 2.2 Staged Updater Quiesce & Rollback (`Locked for v0.5.0`)
- **Graceful Quiesce (`POST /api/v1/system/quiesce`):** Replaces hard process termination during unattended upgrades: pauses watcher/scheduler intake, lets active `mkvmerge` splits and atomic promotions finish and release `.hklock`, honors `.<gateway>_update_<pid>.hklock` update-in-progress locks, flushes config/integrity ledgers, and exits cleanly within `<= 5000ms`.
- **Pre-Upgrade Snapshots:** Snapshots `data/config/`, `promoted_integrity.json`, and `data/secrets.dpapi` before unattended silent installer runs (`--silent --install-dir <dir> --no-launch`) so failed health checks trigger clean automatic rollback.

---

## 3. Shared Storage, Lock & Sidecar Seams (`Implemented`)

| Contract / Artifact | Wire or Disk Seam | Redroom's Self-Contained Rule |
| :--- | :--- | :--- |
| **Volume & File Locks** | `.redroom_<pid>.hklock`, peer `.<app>_<pid>.hklock`, `.coexistence.json` | Redroom honors any active peer `.hklock` on shared media volumes before mutating files and recovers stale dead-PID locks safely. |
| **Integrity Sidecars** | `<File>.mkv.hash`, `{edition-*}`, `(144p)`–`(2160p)` rungs | Redroom stamps IEEE 802.3 CRC32 sidecars on promotion and groups externally generated resolution rungs neatly under `(Original).mkv`. |
| **Scanner Exclusions** | Peer temporary staging patterns (`.staging/`, `.sl_tmp*`) | Fast `os.scandir()` library scanner ignores temporary in-flight staging files from external tools. |
| **External Read Contracts** | `/api/v1/health`, `/api/v1/coexistence/status`, `/api/v1/telemetry` | External catalog or telemetry tools read state strictly over documented HTTP/MCP contracts rather than touching internal Redroom files. |

### 3.1 Smart Heavy-Load Deferral & Priority Tiers (`Implemented`)
- Scheduled background scans/promotions automatically defer when host CPU exceeds `autoDeferCpuThresholdPercent` (`65%` default) or when a fullscreen Direct3D game/app is detected, resuming quietly once the workstation is idle.
- Child tool processes (`mkvmerge`, `ffmpeg`, `tesseract`, `faster-whisper`) honor 5 selectable Win32 priority classes (`idle` through `above_normal`).

---

## 4. Stretch & Future Horizon Ideas *(Explicitly Secondary to Core Darkroom)*

These capabilities are **ideas / stretch goals** documented on paper so future versions remain coherent—they must never pull focus or bloat the core autonomous darkroom pipeline:

1. **External CLI & Read-Only-by-Default FastMCP (`redroom.mcp`, `v0.5.0` Stretch):** Optional `stdio` and loopback HTTP/SSE `/mcp` tools exposing queue/inspector/library diagnostics to external agents, plus an atomic `data/drops/inbox/` handoff queue. Mutating MCP actions remain opt-in and loopback-only—external driving is strictly secondary to Redroom's own UI/pipeline.
2. **Interactive Waveform & Frame-Stepped Chapter Studio (`v1.1.0` Stretch):** Visual audio waveform and frame-stepped chapter boundary editor inside Inspector showing exact keyframe snap deltas for unusually stubborn play-all discs.
3. **Batch Extras Classifier & Multi-Disc Season Assembly (`v1.2.0` Stretch):** Automatic featurette categorization inside `Extras/` (`Behind the Scenes`, `Deleted Scenes`, `Trailers`, `Commentary`) and cross-disc season gap detection.
4. **External Catalog & Integrity Sync (`v1.3.0` Stretch):** Offline-queued REST/MCP sync verifying `promoted_integrity.json` against an external personal media catalog consumer.
5. **Opt-In External MakeMKV CLI Drive-Tray Orchestration (`v2.0.0` Stretch):** Strictly opt-in, unbundled child-process wrapper around a user-supplied `makemkvcon64.exe` (`isOpticalAutoRipEnabled: false` default, `JobObjectGuard` instant abort, `.hklock` drive-intake coordination)—zero bundled binaries or decryption code ever.

- `[OPEN: Stretch horizon sequencing—whether waveform boundary UI (v1.1) or opt-in external MakeMKV CLI orchestration (v2.0) stays prioritized after v1.0 GA (Target: v1.1.0+)]`

---

## 5. Acceptance & Verification Bar

- [ ] **Dual-Access UI & Proxy Parity:** All 7 tabs, SSE heartbeats, and HTTP `206` video/WebVTT streams behave identically at `127.0.0.1:5180` and behind `/app/redroom/` reverse-proxy prefixes.
- [ ] **Lock Contention Safety:** Active peer `.hklock` files pause Redroom promotions cleanly with a 3-part UI status notice and zero file corruption; stale dead-PID locks recover safely.
- [ ] **Zero-Bloat Stretch Isolation:** Disabling optional MCP/stretch flags leaves 100% of core darkroom ingestion, OCR/ASR, matching, splitting, merging, and Library Healing intact.
