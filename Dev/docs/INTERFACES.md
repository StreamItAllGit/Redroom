# Redroom Media Engine — Interfaces, API & Schema Reference

- **Project:** `Redroom` (`D:\Projects\Personal\Redroom\`)
- **Active Build Version:** `v0.1.23` (Next In-Dev Target: `v0.1.24`)
- **Base HTTP URL:** `http://127.0.0.1:5180` (Tailscale Serve HTTPS PWA: `https://<machine>.<tailnet>.ts.net:8580`, Sandbox: `http://127.0.0.1:15180`)
- **ASGI Framework:** Starlette + Uvicorn + `sse-starlette` ([`Dev/redroom/web/server.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/server.py#L229-L959))
- **CLI Framework:** Typer ([`Dev/redroom/ui/cli.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/ui/cli.py#L1-L896)) wrapped by native C# `.NET 8` `Redroom.exe` ([`Dev/launcher/Program.cs`](file:///D:/Projects/Personal/Redroom/Dev/launcher/Program.cs#L1-L339))
- **Last Updated:** `2026-11-11`

---

## 1. Authentication & Transport Security Model

All routes mounted by [`create_web_app()`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/server.py#L229-L892) pass through [`AuthMiddleware`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/auth.py#L441-L483) and [`AuthManager.check_request_authorized()`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/auth.py#L298-L355).

### 1.1 Public / Pre-Auth Endpoints
The following paths bypass authentication so health probes, PWA installation, and remote PIN unlock work before a session cookie is issued:
- `GET /`, `GET /index.html`, `GET /manifest.webmanifest`, `GET /sw.js`, `GET /favicon.ico`, `GET /static/*`
- `GET /api/v1/health`, `GET /api/health`
- `GET /api/v1/auth/status`, `GET /api/auth/status`
- `POST /api/v1/auth/unlock`, `POST /api/auth/unlock`

### 1.2 6-Tier Authorization Order
For all other `/api/v1/*` and `/api/*` routes, `AuthManager` evaluates credentials in the following exact order:

| Tier | Mechanism | Header / Cookie / Query Parameter | Verification Logic |
| :---: | :--- | :--- | :--- |
| **1** | **Localhost Auto-Trust** | Client IP `127.0.0.1` or `::1` (with zero `X-Forwarded-For` / proxy headers) | Auto-authorized when `config.trust_localhost` is `True` (`{"authorized": True, "via": "localhost"}`). |
| **2** | **Tailscale Serve Identity** | Client IP `127.0.0.1` + `Tailscale-User-Login` or `X-Tailscale-User` header | Auto-authorized when `config.trust_tailscale_headers` is `True` (`{"authorized": True, "via": "tailscale_header"}`). |
| **3** | **Direct Tailscale CGNAT Peer** | Client IP in `100.64.0.0/10` or `fd7a:115c:a1e0::/48` | Authorized when no Admin PIN is set (`{"authorized": True, "via": "tailscale_ip"}`). |
| **4** | **Bearer / Header API Token** | `X-Redroom-Token: <token>` or `Authorization: Bearer <token>` | Constant-time `hmac.compare_digest` against `config.api_token` (`{"authorized": True, "via": "api_token"}`). |
| **5** | **30-Day Signed Session Cookie** | Cookie `rr_session=<issued_ts>.<hmac_sha256>` (`HttpOnly; SameSite=Lax`) | Issued by `POST /api/v1/auth/unlock` after verifying the PBKDF2-HMAC-SHA256 (`200,000` rounds) Admin PIN (`{"authorized": True, "via": "session_cookie"}`). |
| **6** | **Scoped 6-Hour Stream Token** | Query `?st=<expires_ts>.<hmac_sha256>` (or `?stream_token=...`) | Valid **strictly** on `/api/v1/media/stream`, `/api/v1/media/subtitles/*`, and `/api/v1/media/playlist.m3u` for external VLC / mobile media players (`{"authorized": True, "via": "stream_token"}`). |

If none of Tiers 1–6 match and `admin_pin_hash` is configured, `AuthMiddleware` returns `HTTP 401 Unauthorized` (`{"ok": false, "error": "Authentication required", "requires_pin": true}`).

---

## 2. Complete REST API Reference (`/api/v1/*` & `/api/*`)

Every API endpoint is mounted under canonical **`/api/v1/<path>`** and mirrored at legacy **`/api/<path>`** in [`Dev/redroom/web/server.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/server.py#L728-L890) (`49` route registrations across `26` handlers).

### 2.1 System Health, Telemetry, Lifecycle & Doctor

| Method | Canonical Endpoint (`/api/v1/*`) | Legacy Alias (`/api/*`) | Request Body / Query Params | Response Payload Summary |
| :---: | :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/health` | `/api/health` | — | `{"ok": true, "app": "redroom", "version": "0.1.23", "port": 5180, "watcher_running": bool, "scan_running": bool, "queue_count": int}` |
| `GET` | `/api/v1/system/dependencies` | `/api/system/dependencies` | — | Returns `Foundation` SDK (`v0.2.1` C# DLLs + `v0.2.0`/`v0.1.0` `foundation_core`) status and runtime dependencies (`{"ok": true, "app": "redroom", "version": "0.1.23", "dependencies": [...]}`). |
| `GET` | `/api/v1/coexistence/status` | `/api/coexistence/status` | — | Returns 4-pillar sister-app coexistence status (`peers`, `peerStatuses` for `housekeeping` `:5178`, `shadowlibrary` `:5179`, `greenroom` `:8420`, `activeHklockCount`, `managedRoots`, `detectedConflicts`, `autoAlignWithSisterApps`). |
| `POST` | `/api/v1/coexistence/apply-recommendations` | `/api/coexistence/apply-recommendations` | — | Applies recommended coexistence settings (`keep_source_on_promote=False`, `verify_promotions=True`, `write_hash_sidecars_on_promote=True`, `auto_align_with_sister_apps=True`, plus missing library root merging). |
| `GET` | `/api/v1/telemetry` | `/api/telemetry` | — | Sister-suite telemetry contract (`status`, `version`, `pid`, `uptimeSeconds`, `cpuPercent`, `memoryMb`, `drives`, `queueSummary`, `activeSubprocesses`, `recentCrashes`). |
| `GET` | `/api/v1/state` | `/api/state` | — | Full initial dashboard snapshot: `version`, `config`, `queue`, `summary`, `activity`, `progress_tracks`, `logs`, `scheduler`, `notifications`. |
| `GET` | `/api/v1/tools/status` | `/api/tools/status` | — | Toolchain & AI readiness report (`tools`, `forensic_tools`, `ai_runtime`). |
| `POST` | `/api/v1/system/doctor/run` | `/api/system/doctor/run` | — | Runs 11-point System Doctor sweep (`{"ok": bool, "passed": int, "total": int, "checks": [...]}`). |
| `POST` | `/api/v1/system/backup` | `/api/system/backup` | — | Creates `<data_dir>\backups\redroom-backup-*.7z` (or `.zip` fallback) archiving `config.json`, `promoted_integrity.json` (+ legacy `integrity_ledger.json`), `tmdb_cache.json`, `notifications.json`, `config_snapshots.json`, and `schedules.json` (`{"ok": true, "archive_path": str, "size_bytes": int, "files_included": [...]}`). |
| `GET` | `/api/v1/system/diagnostic-bundle` | `/api/system/diagnostic-bundle` | — | Streams `application/zip` attachment (`redroom-diagnostics-v*.zip`) with redacted config, doctor report, and recent logs. |
| `POST` | `/api/v1/system/suspend-procs` | `/api/system/suspend-procs` | `{"action": "toggle" \| "suspend" \| "resume"}` | Suspends or resumes active child media subprocesses via `NtSuspendProcess` / `NtResumeProcess` (`{"ok": true, "suspended": bool, "affected_pids": [...]}`). |
| `POST` | `/api/v1/system/stop-all` | `/api/system/stop-all` | — | Emergency stop: cancels active scan, stops folder watcher, aborts AI consultations, and terminates all child subprocesses. |
| `POST` | `/api/v1/system/dry-run` | `/api/system/dry-run` | `{"enabled": bool}` | Enables or disables global Dry-Run simulation mode (`{"ok": true, "dry_run": bool}`). |
| `POST` | `/api/v1/system/autostart` | `/api/system/autostart` | `{"enabled": bool}` | Updates `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\RedroomMediaEngine` (`Redroom.exe --no-browser`). |
| `POST` | `/api/v1/system/shutdown` | `/api/system/shutdown` | — | Stops watcher, terminates child subprocesses, broadcasts `shutdown` SSE frame, and exits the daemon after 250ms. |

### 2.2 Pipeline Scanning, Watcher, Staging & Promotion

| Method | Canonical Endpoint (`/api/v1/*`) | Legacy Alias (`/api/*`) | Request Body / Query Params | Response Payload Summary |
| :---: | :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/scan/start` | `/api/scan/start` | Optional `{"source_dir": str, "deep_scan": bool, ...}` | Starts asynchronous source scan (`{"ok": true, "status": "started"}`). |
| `POST` | `/api/v1/scan/cancel` | `/api/scan/cancel` | — | Sets `abort_subprocesses=True`, terminates child tools, and stops active scan (`{"ok": true}`). |
| `POST` | `/api/v1/watcher/toggle` | `/api/watcher/toggle` | `{"enabled": bool}` | Starts or stops `MediaWatcher` on `source_dir` (`{"ok": true, "watcher_running": bool}`). |
| `POST` | `/api/v1/staging/reload` | `/api/staging/reload` | — | Reloads all `.staged_meta.json` manifests from `<source_dir>\.staging\` (`{"ok": true, "count": int}`). |
| `POST` | `/api/v1/staging/force-clear` | `/api/staging/force-clear` | — | Stops active work and deletes all `.staging` folders while keeping raw source `.mkv` files untouched. |
| `POST` | `/api/v1/promote-all` | `/api/promote-all` | — | Enqueues all verified items (`>= confidence_threshold`) onto the serialized promotion executor. |
| `POST` | `/api/v1/promote/next` | `/api/promote/next` | — | Promotes the single highest-confidence verified item currently waiting in the queue. |
| `POST` | `/api/v1/clean` | `/api/clean` | `{"dry_run": bool}` | Purges orphaned `scratch_dir` folders and stale `.in_progress.lock` files (`{"ok": true, "removed_count": int, "freed_bytes": int}`). |

### 2.3 Staged Item Inspection, AI Consultation, TMDB Search & Conflict Resolution

| Method | Canonical Endpoint (`/api/v1/*`) | Legacy Alias (`/api/*`) | Request Body / Query Params | Response Payload Summary |
| :---: | :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/items/{item_id}` | `/api/items/{item_id}` | Path `item_id` (12-hex ID) | Detailed staged item record including `breakdown`, `dialogue_samples`, `candidates`, `sidecars`, and `library_conflict`. |
| `POST` | `/api/v1/items/{item_id}/consult` | `/api/items/{item_id}/consult` | `{"tier4_uncapped": bool}` (optional) | Escalates the item through Antigravity AI Tiers 1–3 (or directly to Tier 4 Uncapped when `tier4_uncapped=true`). |
| `POST` | `/api/v1/folder/solve-ai` | `/api/folder/solve-ai` | `{"tier4_uncapped": bool, "item_id": str}` (opt) | Runs holistic folder-wide AI topology resolution across unresolved (`< threshold`) items in the disc folder. |
| `POST` | `/api/v1/ai/test` | `/api/ai/test` | `{"gemini_api_key": str}` (optional) | Tests live connectivity to the Antigravity SDK (`localharness.exe`) / Gemini API or local OpenAI endpoint. |
| `POST` | `/api/v1/items/{item_id}/override` | `/api/items/{item_id}/override` | Candidate ID (`{"candidate_id": str}`) OR Custom metadata (`{"is_movie": bool, "title": str, "year": int, "season_number": int, "episode_number": int, "episode_title": str, "source_tag": str, "edition_tag": str}`) | Applies a 100% manual match override, renames and restages the `.mkv` + `.srt` suite inside `.staging\`, and re-checks library conflicts. |
| `POST` | `/api/v1/items/{item_id}/promote` | `/api/items/{item_id}/promote` | `{"conflict_action": "keep_both" \| "replace"}` (opt) | Enqueues the specific staged item for CRC32-verified promotion into `Processed`. |
| `POST` | `/api/v1/items/{item_id}/resolve-conflict` | `/api/items/{item_id}/resolve-conflict` | `{"action": "keep_both" \| "replace" \| "skip"}` | Resolves a `LibraryConflictReport` collision (`keep_both` applies `{edition-*}`, `replace` purges old master + `.mp4` + `.srt`s, `skip` removes staged item). |
| `POST` | `/api/v1/items/{item_id}/remove` | `/api/items/{item_id}/remove` | `{"delete_source": bool}` | Removes the staged item from `.staging\` (and deletes the raw source `.mkv` only if `delete_source=true`). |
| `GET` | `/api/v1/tmdb/search` | `/api/tmdb/search` | Query `?q=<title>&type=tv\|movie&season=1&year=2000` | Searches live TMDB TV seasons (including `season=0` Specials) or Movies and returns ranked override candidates. |

### 2.4 Unified Media Library, Integrity Verification & Built-In Media Viewer

| Method | Canonical Endpoint (`/api/v1/*`) | Legacy Alias (`/api/*`) | Request Body / Query Params | Response Payload Summary |
| :---: | :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/library` | `/api/library` | Query `?page=1&limit=100&category=all&source=all&root=all&q=&sort=date&dir=desc&refresh=0` | Returns unified media library (`items`, `total`, `promoted_total`, `library_total`, `configured_roots`, `rungs_count`, `companion_transcodes`, `library_root`) across `Processed` and `media_libraries`. |
| `POST` | `/api/v1/library/refresh` | `/api/library/refresh` | — | Triggers an incremental `LibraryMasterIndex.refresh(force=True)` scan with live `library_progress` SSE events. |
| `GET` | `/api/v1/promoted` | `/api/promoted` | — | Lists all promoted items recorded in `cache/promoted_integrity.json`. |
| `POST` | `/api/v1/promoted/verify` | `/api/promoted/verify` | `{"path": str}` | Re-streams the target `.mkv` and its `.srt` sidecars on disk to verify EBML header + IEEE 802.3 CRC32 against `promoted_integrity.json`. |
| `GET` | `/api/v1/media/info` | `/api/media/info` | Query `?item_id=<id>` or `?path=<abs_path>` | Returns `MediaPreviewManager.get_media_info()` metadata: stream URL (with 6h `?st=` token), audio tracks (`browser_native` vs `remux_aac`), chapters, and sidecar `.srt` WebVTT URLs. |
| `GET` | `/api/v1/media/stream` | `/api/media/stream` | Query `?path=<abs_path>&audio_track=0&remux=0\|1&start=0&st=<token>` | Streams direct `HTTP 206 Partial Content` byte ranges (`video/x-matroska`) or live fragmented MP4 (`video/mp4`) with AAC-remuxed audio when `remux=1`. |
| `GET` | `/api/v1/media/subtitles/vtt` | `/api/media/subtitles/vtt` | Query `?path=<srt_path>&offset=0&st=<token>` | Converts the target `.srt` sidecar to `text/vtt; charset=utf-8` on the fly for HTML5 `<track>` rendering. |
| `GET` | `/api/v1/media/subtitles/raw` | `/api/media/subtitles/raw` | Query `?path=<srt_path>&st=<token>` | Serves the raw UTF-8 `.srt` sidecar file (`text/plain; charset=utf-8`) for external media players. |
| `GET` | `/api/v1/media/playlist.m3u` | `/api/media/playlist.m3u` | Query `?path=<mkv_path>&sub_path=<srt_path>&st=<token>` | Generates an `#EXTM3U` playlist with `#EXTVLCOPT:sub-file=<raw_srt_url>` for 1-click VLC desktop/mobile playback with auto-loaded subtitles. |
| `POST` | `/api/v1/media/open-vlc` | `/api/media/open-vlc` | `{"path": str, "sub_path": str, "start_seconds": float}` | Launches local desktop `vlc.exe` pointing to the target `.mkv` with `--sub-file=<srt>` and `--start-time=<sec>`. |
| `POST` | `/api/v1/media/multipart/normalize` | `/api/media/multipart/normalize` | `{"path": str, "dry_run": bool}` | Normalizes legacy `Part 1`/`CD1`/`Disc 1` filenames in place to strict terminal `* - * ptX.ext` naming and injects/projects `.srt` subtitles (`{"ok": true, "renamed": [...]}`). |
| `POST` | `/api/v1/media/multipart/merge` | `/api/media/multipart/merge` | `{"path": str, "dry_run": bool, "delete_parts": bool, "inject_srts": bool}` | Losslessly merges sibling `pt1..ptN` files via `mkvmerge` `+` append mode, time-shifts companion `.srt` tracks, and optionally injects `.srt` streams (`{"ok": true, "merged": [...]}`). |
| `POST` | `/api/v1/staging/multipart/stitch` | `/api/staging/multipart/stitch` | `{"item_id": str}` (optional; omit to stitch all staged `pt1..ptN` groups) | Stitches staged multi-part items in `.staging\` via `orchestrator.stitch_staged_group()` (`{"ok": true, "stitched_count": int}`). |
| `POST` | `/api/v1/staging/multipart/mode` | `/api/staging/multipart/mode` | `{"item_id": str, "mode": "merge" \| "keep_ptx"}` | Toggles per-item or global `multipart_handling_mode` (`"merge"` vs `"keep_ptx"`). |

### 2.5 Configuration, Snapshots, Schedules, Notifications & Remote Pairing

| Method | Canonical Endpoint (`/api/v1/*`) | Legacy Alias (`/api/*`) | Request Body / Query Params | Response Payload Summary |
| :---: | :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/config` | `/api/config` | JSON partial config object | Updates `RedroomConfig`, saves `config.json`, records a 20-history snapshot, and broadcasts `config_updated`. |
| `GET` | `/api/v1/config/snapshots` | `/api/config/snapshots` | — | Lists the 20 most recent saved config snapshots in `cache/config_snapshots.json`. |
| `POST` | `/api/v1/config/snapshots/restore` | `/api/config/snapshots/restore` | `{"snapshot_id": str}` | Restores a saved configuration snapshot and persists `config.json`. |
| `GET` | `/api/v1/config/export` | `/api/config/export` | Query `?format=json\|yaml` | Downloads a sanitized configuration bundle (`redroom-config.json` or `.yaml`). |
| `POST` | `/api/v1/config/import` | `/api/config/import` | `{"content": str, "format": "json"\|"yaml"}` | Validates and imports a JSON or YAML configuration bundle. |
| `GET` | `/api/v1/schedules` | `/api/schedules` | — | Returns scheduler status, Load Guard metrics (`cpu_percent`, `fullscreen_active`), and all scheduled jobs (`nightly_scan` $\rightarrow$ `start_scan()`, `weekly_scratch_clean` $\rightarrow$ `clean_scratch()`, `daily_integrity_audit` $\rightarrow$ `audit_library_integrity()` returning `total_item_count`/`totalItemCount`, `verified_count`/`verifiedCount`, `missing_count`/`missingCount`, `corrupt_count`/`corruptCount`, `verified_at_utc`/`verifiedAtUtc` ISO-8601 `YYYY-MM-DDTHH:mm:ss.fffZ`). |
| `POST` | `/api/v1/schedules` | `/api/schedules` | `{"schedule": {...}, "auto_defer_enabled": bool, "cpu_defer_threshold_pct": float, "defer_on_fullscreen": bool}` | Creates or updates a scheduled job or updates Load Guard thresholds in `cache/schedules.json`. |
| `POST` | `/api/v1/schedules/defer` | `/api/schedules/defer` | `{"minutes": int}` (`0` = clear deferral) | Defers all scheduled jobs for `minutes` (e.g. `60` for 1 hour) or clears manual deferral. |
| `GET` | `/api/v1/notifications` | `/api/notifications` | — | Returns Windows tray toast and Discord Webhook settings from `cache/notifications.json`. |
| `POST` | `/api/v1/notifications` | `/api/notifications` | `{"tray_toast_enabled": bool, "discord_webhook_url": str, ...}` | Saves notification preferences to `cache/notifications.json`. |
| `POST` | `/api/v1/notifications/test` | `/api/notifications/test` | — | Fires a live test Windows tray balloon toast and Discord Webhook embed. |
| `POST` | `/api/v1/fs/pick-folder` | `/api/fs/pick-folder` | `{"initial_dir": str, "title": str}` | Opens a native Windows folder browser dialog on the host desktop (when called from localhost). |
| `GET` | `/api/v1/fs/browse` | `/api/fs/browse` | Query `?path=<dir>` (empty = drive roots) | Lists server drives and subdirectories for the remote `<dialog id="folder-picker-dialog">` modal. |
| `POST` | `/api/v1/logs/open` | `/api/logs/open` | — | Opens `<log_dir>` in Windows Explorer on the host machine and returns `{"ok": true, "log_dir": str}`. |
| `GET` | `/api/v1/auth/status` | `/api/auth/status` | — | Returns `authorized`, `via`, `pin_configured`, `endpoints` (LAN/Tailscale URLs), and `tailscale` HTTPS status. |
| `POST` | `/api/v1/auth/unlock` | `/api/auth/unlock` | `{"pin": str}` | Verifies Admin PIN or API Token and sets the 30-day `rr_session` `HttpOnly` cookie. |
| `POST` | `/api/v1/auth/pin` | `/api/auth/pin` | `{"pin": str}` (empty string clears PIN) | Sets or clears the PBKDF2-HMAC-SHA256 Admin PIN hash in `config.json`. |
| `POST` | `/api/v1/auth/token/rotate` | `/api/auth/token/rotate` | — | Generates a fresh 256-bit `api_token` and invalidates prior tokens. |
| `GET` | `/api/v1/remote/qr.svg` | `/api/remote/qr.svg` | Query `?url=<target_url>` | Renders an `image/svg+xml` QR code for camera pairing with mobile devices. |
| `POST` | `/api/v1/remote/tailscale` | `/api/remote/tailscale` | `{"action": "enable" \| "disable", "https_port": 8580}` | Runs `tailscale serve --bg --https=8580 http://127.0.0.1:5180` (or `tailscale serve --https=8580 off`). |

---

## 3. Server-Sent Events (SSE) Realtime Hub (`GET /api/v1/events`)

Redroom uses **Server-Sent Events (`text/event-stream`)** via [`SSEHub`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/orchestrator.py#L215-L257) and `EventSourceResponse` in [`web/server.py#L262-L291`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/server.py#L262-L291) (also aliased at `/api/events`).

| SSE Event Name | Trigger Cadence | JSON `data` Payload Schema |
| :--- | :--- | :--- |
| **`snapshot`** | Emitted immediately upon SSE connection | Full initial state object (`orchestrator.get_snapshot()`): `version`, `config`, `queue`, `summary`, `activity`, `progress_tracks`, `logs`, `scheduler`, `notifications`. |
| **`ping`** | Every `15.0s` when no other event was published | `{"ts": <epoch_float>}` (accompanied by `ping=15` SSE comment frames to keep proxies/Tailscale alive). |
| **`telemetry`** | Every `6.0s` while `>= 1` SSE client is connected | `{"activity": {...}, "summary": {...}, "scheduler": {...}}` (updates CPU %, RAM MB, drive free space, active child subprocess pills, and Load Guard status). |
| **`progress`** | Real-time (`<= 15s` heartbeat during long tasks) | `{"text": str, "percent": float, "track": "pipeline" \| "promotion" \| "solver", "tracks": {"pipeline": {...}, "promotion": {...}, "solver": {...}}, "activity": {...}, "summary": {...}}`. |
| **`library_progress`** | Real-time during `LibraryMasterIndex.refresh()` | `{"active": bool, "percent": float, "label": str, "scanned_dirs": int, "total_dirs": int}`. |
| **`queue_update`** | Whenever queue items stage, match, split, or promote | `{"queue": [...], "summary": {"total": int, "verified": int, "review": int, "active": int, ...}, "activity": {...}}`. |
| **`log`** | Every `orchestrator.log()` or `pipeline.log()` line | `{"ts": "HH:MM:SS", "level": "INFO" \| "OK" \| "WARN" \| "ERROR", "message": str}`. |
| **`config_updated`** | After `POST /api/v1/config` or snapshot restore | Serialized `config` object (`orchestrator.serialize_config()`). |
| **`schedule_updated`** | After schedule edit, deferral, or automatic job run | `ScheduleManager.get_status()` payload. |
| **`shutdown`** | Immediately before daemon exit | `{"ts": <epoch_float>}`. |

---

## 4. Antigravity AI Bridge & 20-Tool Tier 4 Forensic Sandbox Interface

Redroom does not expose an inbound MCP server; instead, [`AntigravityBridge`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/antigravity_bridge.py#L256-L5348) orchestrates outbound multi-turn agent sessions via the `google-antigravity` Python SDK (`localharness.exe`) and [`ForensicSandboxSession`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/forensic_sandbox.py#L589-L1878), equipping the model with up to **20 bound Python investigative tools**:

### 4.1 Core & Extended Investigative Tools (Tiers 2–3: Tools 1–9)
1. **`inspect_subtitle_transcript(section, search_query, track_index, start_sec, end_sec, target_file)`** ([`L1353`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/antigravity_bridge.py#L1353)): Searches or slices staged `.srt` transcripts across any subtitle track (`Master`, `Regular`, `Commentary`, `Forced`, `Auto`) and time window.
2. **`inspect_disc_directory_context()`** ([`L1440`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/antigravity_bridge.py#L1440)): Lists parent folder hierarchy and sibling `.mkv`/`.nfo`/`.txt` files with byte sizes.
3. **`search_tmdb_catalog(query, media_type, year)`** ([`L1460`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/antigravity_bridge.py#L1460)): Searches TMDB for TV shows or movies and registers candidates in `discovered_pool`.
4. **`fetch_tmdb_candidates(tmdb_id, media_type, season_number)`** ([`L1517`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/antigravity_bridge.py#L1517)): Fetches full episode lists (including `season_number=0` Specials and multi-story expansions) or movie details.
5. **`inspect_container_and_chapters(target_file)`** ([`L1606`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/antigravity_bridge.py#L1606)): Probes MKV duration, chapter start/end timestamps, and audio/subtitle track metadata (skipping files locked by MakeMKV).
6. **`inspect_disc_folder_topology()`** ([`L1667`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/antigravity_bridge.py#L1667)): Builds a holistic map of every `.mkv` in the disc folder (duration, chapters, verified status, and opening/closing dialogue cues).
7. **`fetch_tmdb_episode_groups(tmdb_id, group_id)`** ([`L1748`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/antigravity_bridge.py#L1748)): Lists and fetches TMDB alternate orderings (`DVD Order`, `Production Order`, `Absolute Order`).
8. **`transcribe_audio_window(start_seconds, duration_seconds, target_file, audio_track_index)`** ([`L1843`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/antigravity_bridge.py#L1843)): Slices any audio track (`0` = primary, `1..N` = Director/Cast Commentary) via `ffmpeg` and transcribes speech with `faster-whisper`.
9. **`extract_video_frames_for_vision(timestamps_csv, target_file)`** ([`L1925`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/antigravity_bridge.py#L1925)): Extracts up to 4 video frames via `ffmpeg` and performs multimodal vision OCR (`agy.types.Image.from_file`) + Google Lens / Tesseract fallback.

### 4.2 Deep Forensic & Isolated Sandbox Tools (Tier 4 Uncapped: Tools 10–20)
10. **`generate_visual_contact_sheet(start_sec, end_sec, grid_cols, grid_rows, target_file)`** ([`L2097`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/antigravity_bridge.py#L2097)): Builds a composite `cols x rows` (up to `5x4 = 20` tiles) contact sheet JPEG across any time range and runs multimodal vision OCR.
11. **`inspect_makemkv_and_disc_forensics(target_file)`** ([`L2266`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/antigravity_bridge.py#L2266)): Extracts MakeMKV `SOURCE_ID` (`.mpls` Blu-ray playlist or DVD VTS ID), segment UIDs, and attachment tags.
12. **`ocr_embedded_subtitle_stream(stream_index, start_seconds, duration_seconds, target_file)`** ([`L2352`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/antigravity_bridge.py#L2352)): Extracts and OCRs any embedded text or bitmap (`PGS`/`VobSub`, with `.idx` window slicing) subtitle stream inside `scratch_dir`.
13. **`sandbox_list_files(subdir)`** ([`forensic_sandbox.py#L1670`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/forensic_sandbox.py#L1670)): Lists files inside `@SANDBOX` (`context/`, `work/`, `scripts/`, `out/`).
14. **`sandbox_read_file(path, offset_chars, max_chars)`** ([`L1681`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/forensic_sandbox.py#L1681)): Reads text/JSON/SRT/XML files inside `@SANDBOX`.
15. **`sandbox_write_file(path, content, append)`** ([`L1694`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/forensic_sandbox.py#L1694)): Creates or overwrites files strictly inside `@SANDBOX`.
16. **`sandbox_edit_file(path, target_text, replacement_text)`** ([`L1707`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/forensic_sandbox.py#L1707)): Edits files inside `@SANDBOX`.
17. **`sandbox_delete_path(path)`** ([`L1720`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/forensic_sandbox.py#L1720)): Deletes temporary files/folders inside `@SANDBOX`.
18. **`sandbox_inspect_image(path, prompt)`** ([`L1731`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/forensic_sandbox.py#L1731)): Runs multimodal vision + local OCR on any image/crop generated inside `@SANDBOX`.
19. **`sandbox_run_python_script(script_path_or_code, args_json, timeout_seconds)`** ([`L1743`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/forensic_sandbox.py#L1743)): Executes custom Python forensic code under `_sandbox_runner.py` (`sys.addaudithook` blocking any write outside `@SANDBOX`).
20. **`run_registered_media_tool(tool_name, args_json, timeout_seconds)`** ([`L1768`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/forensic_sandbox.py#L1768)): Runs allowlisted pathed binaries (`ffmpeg`, `ffprobe`, `mkvextract`, `mkvmerge`, `mkvinfo`, `subtitle_edit`, `chrome_lens_cli`, `tesseract`, `mediainfo`) with `shell=False`, read-only `@TARGET_MKV` / `@SIBLING:<name>` inputs, and outputs confined to `@SANDBOX`.

---

## 5. CLI Subcommands Reference (`Redroom.exe` / `python -m redroom`)

Defined in [`Dev/redroom/ui/cli.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/ui/cli.py#L1-L853):

| Command | Arguments & Flags | Exit Codes | Description |
| :--- | :--- | :---: | :--- |
| `redroom open` | `[--host TEXT] [--port INT] [--no-browser] [--no-tray] [--data-dir PATH] [--config PATH] [--log-dir PATH] [--test-mode] [--headless]` | `0` = OK, `1` = Startup Error | Default command when `Redroom.exe` is run with no args; ensures the daemon is running and launches the chromeless desktop app window. |
| `redroom gui` | Same flags as `open` | `0` / `1` | Alias for `open` (launches/focuses the Web Dashboard & Tray service). |
| `redroom serve` | `[--host TEXT] [--port INT] [--daemon / -d] [--open-browser] [--no-tray] [--data-dir PATH] [--config PATH] [--log-dir PATH] [--test-mode] [--headless]` | `0` / `1` | Runs the Starlette/Uvicorn server in the foreground or spawns a detached background daemon (`--daemon`). |
| `redroom stop` | `[--host TEXT] [--port INT] [--data-dir PATH] [--config PATH] [--log-dir PATH]` | `0` = Stopped / Not Running | Sends graceful shutdown to `:5180` and cleans up `redroom_web.pid`. |
| `redroom status` | `[--host TEXT] [--port INT] [--json] [--data-dir PATH] [--config PATH] [--log-dir PATH]` | `0` = Running, `1` = Offline | Queries `/api/health` and `/api/state` and prints daemon status or machine-readable JSON (`--json`). |
| `redroom scan` | `[--source PATH] [--processed PATH] [--scratch PATH] [--threshold FLOAT] [--priority TEXT] [--subtitles TEXT] [--ai-mode TEXT] [--tier4-auto/--no-tier4-auto] [--deep-scan] [--asr-fallback/--no-asr-fallback] [--auto-split/--no-auto-split] [--promote] [--keep-source] [--dry-run]` | `0` = Complete, `1` = Error | Runs a headless batch scan of `source_dir`, staging and matching `.mkv` rips (and promoting verified items if `--promote` is passed). |
| `redroom watch` | Same pipeline flags as `scan` | `0` on `Ctrl+C` | Monitors `source_dir` continuously in the terminal foreground and stages newly ripped `.mkv` files after write stability. |
| `redroom promote` | `[--target PATH] [--processed PATH] [--keep-source] [--verify/--no-verify] [--dry-run]` | `0` = Promoted, `1` = Error | Promotes a specific staged directory (`--target`) or all verified items in `<source_dir>\.staging\`. |
| `redroom list-staged` | `[--source PATH] [--json]` | `0` | Lists all staged items and confidence scores from `<source_dir>\.staging\**\.staged_meta.json`. |
| `redroom clean` | `[--source PATH] [--scratch PATH] [--clear-staging] [--dry-run]` | `0` | Cleans orphaned scratch directories and stale locks (and wipes `.staging` if `--clear-staging` is set). |
| `redroom backup` | `[--data-dir PATH] [--config PATH] [--log-dir PATH]` | `0` / `1` | Creates a `.7z` backup of `config.json`, `cache\`, and `logs\` in `<data_dir>\backups\`. |
| `redroom multipart-normalize` | `--target PATH [--dry-run] [--no-inject-srts]` | `0` / `1` | Normalizes multi-part filenames to terminal `* - * ptX.ext` and injects/projects `.srt` subtitles. |
| `redroom multipart-merge` | `--target PATH [--dry-run] [--keep-parts] [--no-inject-srts]` | `0` / `1` | Losslessly merges sibling `pt1..ptN` media files via `mkvmerge` and rebases/injects `.srt` subtitles. |

---

## 6. File Contracts, Media Sidecars & JSON Schemas

### 6.1 Canonical Plex Output Naming & 8-Role Subtitle Sidecar Suite
When `MediaPipeline._resolve_staging_paths()` ([`pipeline.py#L934-L1035`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/pipeline.py#L934-L1035)) stages and promotes an item into `Processed`:
- **Movie Folder & Filename (`<Edition>` Subfolder Layout):**
  `Movies\<Title> (<Year>)\<Edition>\<Title> (<Year>) - <BR|DVD|UHD|WEB> (Original) {edition-<Tag>}.mkv`
- **TV Episode / Special Folder & Filename (`<Edition>` Subfolder Layout):**
  `TV Shows\<ShowTitle> (<Year>)\Season <XX>\<ShowTitle> (<Year>) - S<XX>E<YY>\<Edition>\<ShowTitle> (<Year>) - S<XX>E<YY> - <EpisodeTitle> - <BR|DVD|UHD|WEB> (Original) {edition-<Tag>}.mkv`
- **Unified Bonus / Featurette Folder:**
  `Movies\<Title> (<Year>)\Extras\<Title> - <Tag> (Original) {edition-<Tag>}.mkv` or `TV Shows\<ShowTitle> (<Year>)\Extras\<Title> - <Tag> (Original) {edition-<Tag>}.mkv`
- **8-Role Subtitle Sidecar Suite (`SubtitleManager`, [`subtitles.py#L50-L228`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/subtitles.py#L50-L228)):**
  Placed in the same directory as the promoted `.mkv`:
  - `Master.srt` (or `<Stem>.Master.srt` when multiple MKVs share a season folder): Primary English SDH track.
  - `Regular.srt`: English dialogue track with `[...]` / `(...)` SDH cues and `♪` music lyrics automatically stripped (`generate_regular_from_sdh()`).
  - `Forced.srt`: Foreign-dialogue/signage forced track.
  - `Translation.srt`: Full English translation track for non-English primary audio.
  - `JPN.srt`: Native Japanese subtitle track.
  - `Commentary.srt`: Director / Cast commentary subtitle track.
  - `Extra.srt`: Secondary supplemental subtitle track.
  - `Auto.srt`: Local `faster-whisper` ASR generated transcript when no usable disc subtitles exist.

### 6.2 Staged Item Manifest (`.staging\<Folder>\.staged_meta.json`)
Serialized by [`StagedItem.to_dict()`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/pipeline.py#L243-L290):
```json
{
  "source_path": "D:\\Media\\Rips\\Show\\S01_D1_t00.mkv",
  "staged_dir": "D:\\Media\\Rips\\.staging\\TV Shows\\Show (1999)\\Season 01\\S01E01_a1b2c3d4",
  "staged_mkv": "D:\\Media\\Rips\\.staging\\TV Shows\\Show (1999)\\Season 01\\S01E01_a1b2c3d4\\Show (1999) - S01E01 - Pilot - BR (Original).mkv",
  "sidecars": ["Master.srt", "Regular.srt"],
  "is_verified": true,
  "runtime_seconds": 1362.4,
  "dialogue_samples": ["Previously on...", "Welcome to the pilot."],
  "match_result": {
    "is_movie": false,
    "title": "Pilot",
    "show_title": "Show",
    "year": 1999,
    "season_number": 1,
    "episode_number": 1,
    "tmdb_id": 12345,
    "source_tag": "BR",
    "edition_tag": "BR",
    "confidence_breakdown": {
      "total_score": 0.99,
      "factors": [
        {"name": "Dialogue Match", "score": 0.99, "weight": 0.6, "detail": "Spoken title + 18 keyword hits"}
      ]
    }
  },
  "candidates": [],
  "library_conflict": null
}
```

### 6.3 Promoted Integrity Ledger (`<cache_dir>\promoted_integrity.json`)
Maintained by [`IntegrityLedger`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/integrity.py#L159-L250):
```json
{
  "version": 1,
  "items": {
    "d:\\media\\processed\\movies\\the matrix (1999)\\the matrix (1999) - br (original).mkv": {
      "primary_mkv": "D:\\Media\\Processed\\Movies\\The Matrix (1999)\\The Matrix (1999) - BR (Original).mkv",
      "primary_crc32": "8F4A9C12",
      "size_bytes": 28451209216,
      "ebml_valid": true,
      "transfer_method": "hardlink",
      "repaired": false,
      "promoted_at": 1730692800.0,
      "sidecars": [
        {
          "path": "D:\\Media\\Processed\\Movies\\The Matrix (1999)\\Master.srt",
          "role": "Master.srt",
          "crc32": "41B20E9A",
          "size_bytes": 118420
        }
      ]
    }
  }
}
```

---

## 7. SQLite Database vs. Atomic JSON State Reference

| Store / Property | Path | Engine | Status in `v0.1.23` |
| :--- | :--- | :---: | :--- |
| `RedroomConfig.jobs_db_path` | `<data_dir>\jobs.db` | Reserved Path (`core/config.py#L594`) | Path field reserved on `RedroomConfig` (`jobs_db_path`); no SQLite tables are opened in `v0.1.23`. All active queue, ledger (`promoted_integrity.json`), library index, schedule, and snapshot persistence uses atomic temp-file + `os.replace()` JSON stores (§6 & `ARCHITECTURE.md` §5). |

---

## 8. Sister-App Compatibility & Integration Notes

### 8.1 Mother Control Plane (`:5100`) & `mother.manifest.json`
- **Service Manifest ([`Dev/mother.manifest.json`](file:///D:/Projects/Personal/Redroom/Dev/mother.manifest.json#L1-L38)):** Declares `app_id: "redroom"`, `port: 5180`, `health_endpoint: "/api/health"`, `telemetry_endpoint: "/api/v1/telemetry"`, and `capabilities` (`mkv_probing_and_matching`, `8_role_subtitle_suite_ocr_asr`, `antigravity_4_tier_ai_forensics`, `crc32_transactional_promotion`, `multi_library_master_index`, `tailscale_https_pwa`).
- **Telemetry Contract (`GET /api/v1/telemetry` — [`web/telemetry.py#L290-L433`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/telemetry.py#L290-L433)):** Returns both `camelCase` and `snake_case` fields expected by Mother (`status`, `version`, `pid`, `uptimeSeconds`, `cpuPercent`, `memoryMb`, `drives`, `queueSummary`, `activeSubprocesses`, `recentCrashes`).

### 8.2 Shared Media Library Coexistence with Housekeeping (`:5178`) & Greenroom (`:8420`)
Per Report [`v1.0.0-rc.19-hf.3.2026-11-03_1715`](file:///D:/Projects/Personal/Redroom/Dev/docs/reports/archive/v1.0.0-rc.19-hf.3.2026-11-03_1715.-.interapp-media-library-coexistence.md) and archived Plan [`v1.0.0-rc.20.2026-11-03.md`](file:///D:/Projects/Personal/Redroom/Dev/docs/plans/archive/v1.0.0-rc.20.2026-11-03.md):
1. **Edition Coexistence & Companion `.mp4` Cleanup (`LibraryMasterIndex`):** When Redroom replaces an existing master in `media_libraries` (`action="replace"`), [`LibraryMasterIndex.purge_existing_master()`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/library_index.py#L640-L728) removes the superseded `.mkv`, any companion `.mp4` transcode generated by Housekeeping, and stale `.srt` sidecars in a single pass. When `action="keep_both"` is chosen, Redroom tags both files with `{edition-DVD}` / `{edition-BR}` so Plex, Greenroom, and Housekeeping recognize them as distinct physical editions.
2. **`v1.0.0-rc.20` 4-Pillar Coexistence Bridge ([`core/coexistence.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/coexistence.py#L1-L365)):** Provides `GET /api/v1/coexistence/status`, `POST /api/v1/coexistence/apply-recommendations`, `<TargetDir>\.redroom_<pid>.hklock` promotion locking (deferring when `.housekeeping_<pid>.hklock` is active), sister temporary artifact filtering (`.hk_tmp*`, `.sl_tmp*`, `.mkv.hash`, `.hklock`), and bidirectional `<File>.mkv.hash` $\leftrightarrow$ `promoted_integrity.json` CRC32 sharing.
