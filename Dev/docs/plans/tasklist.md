# Redroom — `v0.2.0` Tasklist

- **Target Version:** `v0.2.0` (Active Horizon Blueprint: [`0.2.0.2026-11-14.md`](file:///D:/Projects/Personal/Redroom/Dev/docs/plans/0.2.0.2026-11-14.md) · Shipped Baseline: `v0.1.23-hf.1`)
- **Detail Level:** `3` *(1 = Basic · 2 = Informative · 3 = Guided Hints · 4 = Full How-To)*
- **Last Synced:** `2026-11-15T02:32:00Z`

## Block 1 — `v0.1.23-hf.1` Parity, Queue Isolation & `270/270` Tests ✅
- [x] **1.1 Verified `270/270` Tests Across `44` Suites, `:5180` Root Launcher & Signed Installer (`v0.1.23-hf.1`):**
  - **Targets:** `Dev\redroom\`, `Dev\tests\`, `Dev\installer\`
  - **Why:** Locks UI parity, TVDB multi-part alignment, GZip PII hygiene, and `active.state` version lockstep.

## Block 2 — Pre-GA Domain Backlog (Retained)
- [ ] **2.1 Complete Live Ingestion Soak on Multi-Disc Backlog (*Tales from the Crypt*):**
  - **Targets:** `%TEMP%\redroom-iso\data\`, multi-track library pipeline
  - **Why:** Validates hands-free disc pairing and pre-GA telemetry stability ahead of `v1.0.0`.
  - **Gotcha:** Respect `Housekeeping` `.hklock` coexistence deferrals before moving staged MKVs.
- [ ] **2.2 Implement Native FastMCP Server (`redroom.mcp`):**
  - **Targets:** `Dev\redroom\mcp\`, `Dev\suite.manifest.json`
  - **Why:** Exposes `get_staging_queue` and `inspect_media_item` declaratively to local Roundtable companions.
- [ ] **2.3 User-Confirmed Canonical Production Deployment Upon Sign-Off:**
  - **Targets:** `Installers\`, production install root (human-gated)
  - **Why:** Production deployments and service restarts require explicit human sign-off.

## Block 3 — `v0.2.0` Mother Nesting, `<= 400 LOC` Splits, Crash Fixes & Public Readiness *(Blocked on Wave 0–2)*
- [ ] **3.1 Adopt `Foundation v0.4.0` & Mother Peer Nesting (`StreamItAll\Mother\Redroom\`):**
  - **Targets:** `Dev\lib\`, [`Program.cs#L1734-L1801,L2159`](file:///D:/Projects/Personal/Redroom/Dev/installer/Program.cs#L1734-L1801), `Dev\app.manifest.json`, `Dev\suite.manifest.json`
  - **Why:** Replaces `D:\Programs\Redroom` default mismatch with `%LOCALAPPDATA%\Programs\StreamItAll\Mother\Redroom\`, adds `--suite-dir` + opt-in `--migrate-legacy`.
- [ ] **3.2 Fix `v0.1.23-hf.1` Isolated Temp Crashes (`inject_only`, `mkvmerge_path`) & `cli.py` Detached-Stdout Guard:**
  - **Targets:** `Dev\redroom\core\subtitle_injector.py`, `Dev\redroom\ui\cli.py#L116`, stress/test suites
  - **Why:** Clears both `v0.1.23-hf.1` `%TEMP%\redroom-iso\logs\crashes\` defects and hardens detached `pythonw.exe` runs.
- [ ] **3.3 Decompose `34` Oversized Modules (`<= 400 LOC`) & Externalize Config/Deps:**
  - **Targets:** [`config.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/config.py) (`2,247 LOC`), `Program.cs` (`2,254 LOC`), `pyproject.toml#L12`, `Dev\config.example.json`, UI/test placeholder scrub
  - **Why:** Enforces `<= 400 LOC` + `@module` headers everywhere, eliminates `D:\Media\*` / `F:\Scratch\*` / `janov` leaks, and optionalizes `google-antigravity`.
- [ ] **3.4 Fix Release Staging (`LICENSE`, Notion-Free `AGENTS.md`), Purge `edge_cdp_*` & Verify Dual-Viewport UI:**
  - **Targets:** [`build_installer.ps1#L108-L169`](file:///D:/Projects/Personal/Redroom/Dev/scripts/build_installer.ps1#L108-L169), `%TEMP%\redroom-iso\data\edge_cdp_*`, `README.md`, `USER_GUIDE.md`, `%TEMP%\redroom-iso\logs\screenshots\`
  - **Why:** Ships `LICENSE` + scrubbed `AGENTS.md` without dev scripts, adds `## License & Legal` (`MPL-2.0`), verifies + CDP Desktop/Mobile screenshots.
- [ ] **3.5 Stage Human-Gated `git-filter-repo` History Scrub Manifest (`0938` P0 / `2115` P1-02):**
  - **Targets:** `Archive\`, dry-run history scrub targeting `Janov.Redroom.MediaEngine`, `C:\Users\janov`, `D:\Projects\`, `D:\Media\`, `F:\Scratch\`, Notion UUIDs
  - **Why:** Prepares clean public Git history rewrite awaiting explicit Stream approval.
