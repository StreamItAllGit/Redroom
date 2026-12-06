# Redroom Media Engine — Interfaces, API & Schema Reference

- **Document:** `INTERFACES.md` (Technical Manual 4 of 4)
- **Active Build Version:** `v0.3.0-alpha.1` (Pre-Release Alpha 1)
- **Base HTTP URLs:** `http://127.0.0.1:5180` | Suite Proxy: `http://127.0.0.1:5100/app/redroom/` | Tailscale Serve HTTPS: `https://<machine>.<tailnet>.ts.net:8580`
- **ASGI Framework:** Starlette + Uvicorn + `sse-starlette` ([`Dev/redroom/web/server.py`](../redroom/web/server.py))
- **CLI Framework:** Typer ([`Dev/redroom/ui/cli.py`](../redroom/ui/cli.py)) wrapped by `.NET 8` `RootLauncherHost` ([`Dev/launcher/Program.cs`](../launcher/Program.cs))
- **Last Updated:** `2026-12-06`

---

## 1. Authentication, Pure-ASGI Middleware & Subpath Reverse-Proxy Contract

All routes mounted by `create_web_app()` pass through pure-ASGI `RedroomAuthMiddleware` (`async def __call__(self, scope, receive, send)` in [`Dev/redroom/web/auth.py`](../redroom/web/auth.py), backed by CIDR/loopback/Tailscale checks in [`Dev/redroom/web/network.py`](../redroom/web/network.py)), storing the authorization verdict on `scope["state"]["auth"]` without buffering response bodies so client disconnects terminate active `ffmpeg` preview streams immediately.

### 1.1 Subpath Proxy Contract (`/app/redroom/`)
When `Mother` (or another reverse proxy) mounts Redroom at `/app/redroom/` and passes **`X-Forwarded-Prefix: /app/redroom`**:
- [`Dev/redroom/web/subpath_proxy.py`](../redroom/web/subpath_proxy.py) validates and normalizes `X-Forwarded-Prefix` (rejecting unsafe/external schemes or traversal segments) and falls back to the validated `MOTHER_GATEWAY_URL` origin when `X-Forwarded-Host` is absent and `Host` is loopback.
- [`Dev/redroom/web/media.py`](../redroom/web/media.py) prepends the validated prefix to synthesized `/api/v1/media/*` stream, raw, WebVTT, and `.m3u` URLs while preserving HTTP `206 Partial Content` byte-range streaming.
- [`Dev/redroom/web/server.py`](../redroom/web/server.py) `_MediaSafeGZipMiddleware` skips GZip compression on `/api/v1/events` SSE and `/api/v1/media/*`, emitting `10s` keepalives with `Cache-Control: no-cache` and `X-Accel-Buffering: no`.
- Frontend assets (`index.html`, [`Dev/redroom/web/static/subpath-base.js`](../redroom/web/static/subpath-base.js) exposing `rrBasePrefix()` and `rrUrl(path)`, `sw.js` `redroom-shell-v0.3.0-alpha.1` bypassing `/\/api\//`, and scoped `manifest.webmanifest`) resolve `./` relative URLs cleanly at both `/` and `/app/redroom/`.

### 1.2 Public Pre-Auth Endpoints & 6-Tier Authorization Order
- **Public Bypass:** `GET /`, `GET /index.html`, `GET /manifest.webmanifest`, `GET /sw.js`, `GET /favicon.ico`, `GET /static/*`, `GET /api/v1/health`, `GET /api/health`, `GET /api/v1/auth/status`, `POST /api/v1/auth/unlock`, `POST /api/v1/auth/logout`.
- **Authorization Order (`AuthManager`):**
  1. **Localhost Auto-Trust:** Direct `127.0.0.1` / `::1` without forwarded proxy headers when `isLocalhostTrusted=true`.
  2. **Tailscale Serve Identity:** Loopback socket + `Tailscale-User-Login` / `X-Tailscale-User` when `isTailscaleHeadersTrusted=true`.
  3. **Direct Tailscale CGNAT Peer:** `100.64.0.0/10` or `fd7a:115c:a1e0::/48` when no Admin PIN is set.
  4. **Bearer / Header API Token:** `X-Redroom-Token` or `Authorization: Bearer` checked with `hmac.compare_digest` against DPAPI-stored `apiToken`.
  5. **30-Day Signed Session Cookie:** `rr_session` (`HttpOnly; SameSite=Lax`, HMAC-SHA256) issued after PBKDF2-HMAC-SHA256 (`200,000` rounds) PIN verification.
  6. **Scoped 6-Hour Media Stream Token:** `?st=<expires>.<sig>` strictly restricted to `/api/v1/media/stream`, `/api/v1/media/raw/*`, `/api/v1/media/subtitles`, and `/api/v1/media/playlist.m3u`.

---

## 2. Complete REST API Reference (`/api/v1/*` & `/api/*`)

All endpoints expose canonical `/api/v1/*` paths (with legacy `/api/*` aliases where noted). Secrets are never returned in plaintext; configuration and state payloads expose DPAPI boolean indicators (`hasTmdbApiKey`, `hasOpenSubtitlesApiKey`, `hasGeminiApiKey`, `hasAdminPin`, `hasApiToken`) and masked hints (`maskedKeyHint`).

### 2.1 System Health, Telemetry, Suite Supervision & Doctor

| Method | Canonical Endpoint | Request Body / Params | Response Payload Summary |
| :---: | :--- | :--- | :--- |
| `GET` | `/api/v1/health` | — | `{"ok": true, "app": "redroom", "version": "0.3.0-alpha.1", "port": 5180, "watcher_running": bool, "scan_running": bool, "queue_count": int}` |
| `GET` | `/api/v1/status` (`/api/v1/state`) | — | Full snapshot (`version`, `config` w/ DPAPI presence booleans, `queue`, `summary`, `activity`, `progress_tracks`, `logs`, `scheduler`, `notifications`, `telemetry`, `tools`). |
| `GET` | `/api/v1/telemetry` | — | Suite telemetry contract (`status`, `version`, `pid`, `uptimeSeconds`, `cpuPercent`, `memoryMb`, `drives`, `queueSummary`, `activeSubprocesses`, `recentCrashes`). |
| `GET` | `/api/v1/system/drives` | — | Drive telemetry array (`driveRoot`, `label`, `freeBytes`, `totalBytes`, `freePercent`, `status`, `libraryRole`), sandbox-contained when `FOUNDATION_SANDBOX_ROOT` is active. |
| `GET` | `/api/v1/system/dependencies` | — | `Foundation` SDK (`0.5.5`) and runtime tool readiness (without `torch`). |
| `POST` | `/api/v1/system/doctor/run` | — | Runs 12-point System Doctor check (`{"ok": bool, "passed": int, "total": int, "checks": [...]}`). |
| `POST` | `/api/v1/jobs/stop-all` (`/api/v1/engine/stop_all`) | — | Cancels active scan, stops folder watcher, aborts AI consultations, and terminates child subprocesses. |
| `POST` | `/api/v1/system/backup` | — | Creates `<data_dir>\backups\redroom-backup-*.7z` (`.zip` fallback) excluding plaintext secrets. |
| `GET` | `/api/v1/system/diagnostic-bundle` | — | Streams sanitized `redroom-diagnostics-v*.zip` with secret fields scrubbed. |
| `POST` | `/api/v1/system/suspend-procs` (`/api/v1/engine/suspend`) | `{"action": "toggle" \| "suspend" \| "resume"}` | Suspends/resumes active child media subprocesses via `NtSuspendProcess` / `NtResumeProcess`. |
| `POST` | `/api/v1/system/dry-run` (`/api/v1/engine/dry-run`) | `{"enabled": bool}` | Enables or disables global Dry-Run simulation mode. |
| `POST` | `/api/v1/system/autostart` | `{"enabled": bool}` | Updates Windows user autostart entry (suppressed when `--managed-by-suite` or `APP_ISOLATED_TEST=1`). |
| `POST` | `/api/v1/system/shutdown` (`/api/v1/shutdown`) | — | Stops watcher, terminates child processes, emits `shutdown` SSE event, and exits cleanly. |
| `GET` | `/api/v1/coexistence/status` | — | Sister-app status (`peers`, `peerStatuses`, `activeHklockCount`, `managedRoots`, `shouldAutoAlignSisterApps`). |
| `POST` | `/api/v1/coexistence/apply-recommendations` | — | Applies recommended shared-drive coexistence settings and scheduler stagger. |

### 2.2 Pipeline Scanning, Staging, AI, Library & Media Preview

| Method | Canonical Endpoint | Request Body / Params | Response Payload Summary |
| :---: | :--- | :--- | :--- |
| `POST` | `/api/v1/scan` (`/api/v1/scan/start`) | Optional `{"source_dir": str, "deep_scan": bool}` | Starts asynchronous source scan (`200` / `409` if already scanning). |
| `POST` | `/api/v1/scan/cancel` | — | Cancels active scan and terminates child subprocesses. |
| `POST` | `/api/v1/watcher` (`/api/v1/watcher/toggle`) | `{"enabled": bool}` | Starts or stops `MediaWatcher` on `sourceDir`. |
| `POST` | `/api/v1/queue/reload` (`/api/v1/staging/reload`) | — | Reloads `.staged_meta.json` manifests from `<sourceDir>\.staging\`. |
| `POST` | `/api/v1/staging/force_clear` | — | Clears `.staging\` folders while keeping raw source `.mkv` rips intact. |
| `POST` | `/api/v1/promote-all` / `/api/v1/items/{item_id}/promote` | Optional `{"conflict_action": "keep_both" \| "replace"}` | Enqueues verified item(s) onto serialized promotion worker. |
| `POST` | `/api/v1/items/{item_id}/consult` | Optional `{"tier4_uncapped": bool}` | Escalates staged item through optional tiered AI analysis. |
| `POST` | `/api/v1/ai/solve-folder` / `/api/v1/ai/test` | Optional body | Runs holistic folder topology solver or tests optional AI credential connectivity. |
| `POST` | `/api/v1/items/{item_id}/override` | Candidate or custom metadata JSON | Applies 100% manual match override and restages sidecars. |
| `POST` | `/api/v1/items/{item_id}/resolve-conflict` | `{"action": "keep_both" \| "replace" \| "skip"}` | Resolves library edition collision (`{edition-*}` subfolder isolation vs purge-and-replace). |
| `POST` | `/api/v1/items/{item_id}/remove` | `{"delete_source": bool}` | Removes staged item from `.staging\`. |
| `GET` | `/api/v1/tmdb/search` | `?q=&type=tv\|movie&season=&year=` | Searches live TMDB TV seasons (`0` Specials supported) or Movies. |
| `GET` | `/api/v1/library` | `?page=&limit=&category=&source=&root=&q=&sort=&dir=` | Paginated unified library index across `libraryDir` and `mediaLibraries` with rung & sidecar grouping. |
| `POST` | `/api/v1/library/verify` (`/api/v1/promoted/verify`) | `{"path": str}` | Re-verifies EBML header + CRC32 checksum against `promoted_integrity.json`. |
| `GET` | `/api/v1/media/info` | `?item_id=` or `?path=` | Returns `X-Forwarded-Prefix`-aware stream, WebVTT, raw SRT, and `.m3u` URLs (`?st=` scoped token). |
| `GET` | `/api/v1/media/stream` / `/api/v1/media/raw/{filename}` | `?path=&audio_track=&remux=&start=&st=` | HTTP `206` Byte-Range MKV streaming or live FFmpeg AAC fragmented MP4 remux. |
| `GET` | `/api/v1/media/subtitles` / `/api/v1/media/playlist.m3u` | `?path=&format=vtt\|srt&st=` | Converts `.srt` to `text/vtt` or emits `#EXTM3U` playlist. |
| `POST` | `/api/v1/media/multipart/normalize` & `/merge` | `{"path": str, "dry_run": bool, ...}` | Normalizes `* - * ptX.ext` naming or losslessly stitches multi-part files via `mkvmerge +`. |

### 2.3 Configuration (`v2`), Snapshots, Schedules, Auth & Remote Pairing

| Method | Canonical Endpoint | Request Body / Params | Response Payload Summary |
| :---: | :--- | :--- | :--- |
| `GET` / `POST` | `/api/v1/config` | Partial config JSON (`POST`) | Reads sanitized config (`has*` DPAPI flags) or persists via `SettingsStoreV2` (secrets routed to `secrets.dpapi`). |
| `GET` / `POST` | `/api/v1/config/snapshots` & `/restore` | `{"snapshot_id": str}` | Lists or restores from `GranularSettingsStore` 20-snapshot history (`data/config_history/`). |
| `GET` / `POST` | `/api/v1/config/export` & `/import` | `?format=json\|yaml` / `{"content": str}` | Exports secret-scrubbed config bundles or imports validated configs. |
| `GET` / `POST` | `/api/v1/scheduler/status`, `/update`, `/defer` | `{"minutes": int}` (`0` clears) | Inspects Load Guard + jobs (`nightly_scan`, `weekly_scratch_clean`, `daily_integrity_audit`) or defers scheduled runs. |
| `GET` / `POST` | `/api/v1/auth/status`, `/unlock`, `/logout`, `/pin`, `/token/rotate` | `{"pin": str}` | Queries auth tier, verifies Admin PIN (`rr_session` cookie), clears cookie, updates PBKDF2 PIN hash in DPAPI, or rotates `apiToken`. |
| `GET` / `POST` | `/api/v1/remote/info`, `/qr`, `/tailscale` | `?url=` / `{"action": "enable" \| "disable"}` | Lists endpoints, renders offline SVG QR code, or manages Tailscale Serve HTTPS (`:8580`). |
| `GET` / `POST` | `/api/v1/fs/browse`, `/fs/pick-native`, `/clean`, `/notifications` | `?path=` / `{"dry_run": bool}` | Directory browsing, loopback native folder dialog, scratch cleanup, and notification settings. |

---

## 3. Server-Sent Events (SSE) Realtime Hub (`GET /api/v1/events`)

`/api/v1/events` disables GZip buffering in `_MediaSafeGZipMiddleware` and sets `Cache-Control: no-cache` + `X-Accel-Buffering: no`. Idle `ping` frames emit every **`10s`** (`<15s` proxy keepalive target); `telemetry` frames emit every `6.0s` while clients are connected alongside real-time `snapshot`, `progress` (`pipeline` | `promotion` | `solver`), `library_progress`, `queue_update`, `log`, `config_updated`, `schedule_updated`, and `shutdown` events.

---

## 4. `suite.manifest.json` (`v2`) & `installer.manifest.json` (`v2`) Contracts

### 4.1 Suite Manifest ([`Dev/suite.manifest.json`](../suite.manifest.json))
Strict `camelCase` (`schemaVersion: 2`, `manifestType: "suite-app"`, duplicate `Dev/mother.manifest.json` retired):
- **Identity & Versioning:** `"appId": "redroom"`, `"version": "0.2.1"`, `"sdkVersion": "0.5.5"`, `"minSuiteVersion": "0.3.0"`, `"spdxLicense": "MPL-2.0"`, `"brandAccent": "#ef4444"`.
- **Network & Proxy:** `"internalPort": 5180`, `"controlDeckPort": 5180`, `"gatewayBasePath": "/app/redroom"`, `"secretVaultPath": "data/secrets.dpapi"`.
- **Supervision, Commands & Residency:** `"executable": "Redroom.exe"`, `"launcherExecutable": "Redroom.exe"`, `"workerArgs": ["--managed-by-suite", "--bind", "127.0.0.1", "--port", "{port}"]`, `"commands"` (`startDaemon`, `start`, `stopDaemon`, `statusCheck`, `open`), `"residency": { "defaultMode": "warm", "allowedModes": ["warm", "cold", "disabled"], "idleTimeoutMinutes": 15, "wakeOnApiRequest": true, "wakeOnUiNavigation": true, "wakeOnSchedule": true }`.
- **Endpoints (Relative Paths):** `health` (`/api/v1/health`), `status` (`/api/v1/status`), `telemetry` (`/api/v1/telemetry`), `schedulerStatus` (`/api/v1/scheduler/status`), `schedulerDefer` (`/api/v1/scheduler/defer`), `coexistenceStatus` (`/api/v1/coexistence/status`), `stopAll` (`POST /api/v1/jobs/stop-all`), `drives` (`GET /api/v1/system/drives`), `doctorRun` (`POST /api/v1/system/doctor/run`), `shutdown` (`POST /api/v1/shutdown`).

### 4.2 Declarative Installer Manifest ([`Dev/installer/installer.manifest.json`](../installer/installer.manifest.json))
- `schemaVersion: 2`, `manifestType: "installer-manifest"`, `appId: "redroom"`, `umbrellaSubpath: "StreamItAll\\Mother\\Redroom"`, `supportedProfiles: ["lightweight", "full", "custom"]`.
- `RedroomInstallerRunner.cs` (+ `RedroomInstallerArgParser.cs`, `RedroomInstallerHooks.cs`, `RedroomInstallerProcessHooks.cs`, `RedroomInstallerSignalHooks.cs`, `RedroomInstallerMotherHooks.cs`) asynchronously wrap `Foundation.Installer.StandardInstallerHost` / `InstallerEngineCore` with a dedicated STA WinForms UI thread: stop legacy installs and external system-Python `pythonw.exe` daemons before upgrade, omit competing Startup shortcuts when `--suite-dir` is passed, copy `suite.manifest.json` -> `<SuiteDir>\Mother\manifests\redroom.manifest.json`, support opt-in `--migrate-legacy`, enforce Release `ExitCode = 2` on `--automation-port`/`--manifest`/`--payload-url`/`--payload-sha256`, and enforce `ExitCode = 3` on `SandboxEnvironmentSeam`.

---

## 5. `SettingsStoreV2`, `DpapiSecretsStore` & Sidecar JSON Schemas

### 5.1 Canonical `data/config/settings*.json` (`schemaVersion: 2`)
Managed by [`Dev/redroom/core/settings_v2.py`](../redroom/core/settings_v2.py) (`SettingsStoreV2` over `GranularSettingsStore`), preserving unknown keys in `_extra`:
- **`data/config/settings.json`:** `schemaVersion: 2`, `appId: "redroom"`, `controlDeckPort: 5180`, `density`, `themeMode`, `sourceDir`, `stagingDir`, `libraryDir`, `mediaLibraries`, `isLocalhostTrusted`, `isTailscaleHeadersTrusted`, `isConsoleHidden`, `shouldAutoAlignSisterApps`.
- **`data/config/settings.pipeline.json`:** `tvEpisodeOrderingSource` (`"tvdb_aired"`), `subtitleExtractionMode`, `subtitleDeliveryMode` (`"sidecar_and_inject"` | `"sidecar_only"` | `"inject_mkv"`), `aiEscalationMode`, `confidenceThresholdPercent`, `movieRuntimeTolerancePercent`, `tvRuntimeTolerancePercent`, `isAutoIngestEnabled`, `isAutoPromoteEnabled`, `shouldVerifyChecksums`, `isSubtitleMkvInjectionEnabled`, `shouldPreserveSourceOnPromote`, `shouldWriteHashSidecarsOnPromote`, `isAsrFallbackEnabled`, `isAutoSplitEnabled`, `isDeepScanEnabled`, `leaveMultipartFilesSplit`, `autoMergeMultipartMedia`.
- **`data/config/settings.tools.json`:** `maxPathChars` (`240`), `taskPriorityClass`, `autoDeferCpuThresholdPercent`, `stallTimeoutSeconds`, `fileStabilitySeconds`, `logRetentionDays`, `asrFullTranscribeMaxSeconds`, `hashFilePlacement`, plus allowlisted tool paths.

### 5.2 DPAPI Secret Vault (`data/secrets.dpapi`) & Quarantine (`data/quarantine/quarantine.manifest.json`)
- **`secrets.dpapi`:** Windows DPAPI (`CurrentUser`, UTF-8 entropy `"Foundation.Core.DpapiSecretStore.v1"`) encrypted JSON dict `{ "tmdbApiKey": ..., "openSubtitlesApiKey": ..., "geminiApiKey": ..., "adminPinHash": ..., "apiToken": ..., "discordWebhookUrl": ... }`. `DpapiSecretsStore.get_secret_status()` and `RedroomConfig.get_secret_status()` expose `hasTmdbApiKey`, `hasOpenSubtitlesApiKey`, `hasGeminiApiKey`, `hasAdminPin`, `hasApiToken`, and a `maskedKeyHint` dict without plaintext leakage.
- **`quarantine.manifest.json` (`schemaVersion: 2`):** Managed by `QuarantineStoreV2` ([`Dev/redroom/core/quarantine_store.py`](../redroom/core/quarantine_store.py)) with keys `originalFilePath`, `quarantinedFileName`, `quarantinePath`, `quarantineStorageMode`, `reason`, `isQuarantined`, `createdAtUtc`.

### 5.3 Canonical Media Layout, 8-Role Subtitles, `.hklock` & `.mkv.hash`
- **Media Paths:** `Movies\<Title> (<Year>)\<Edition>\<Title> (<Year>) - <Tag> (Original) {edition-<Tag>}.mkv` and `TV Shows\<Show> (<Year>)\Season <XX>\<Show> (<Year>) - S<XX>E<YY>\<Edition>\...`, plus unified `Extras\`.
- **8-Role Subtitles:** `Master.srt`, `Regular.srt`, `Forced.srt`, `Translation.srt`, `JPN.srt`, `Commentary.srt`, `Extra.srt`, `Auto.srt`.
- **Lock & Hash Sidecars:** `PidSentinelLock` `.redroom_<pid>.hklock` (`hostName`, `appId`, `pid`, `processStartTimeUtc`, `±2s` reuse verification) and `<File>.mkv.hash` CRC32 sidecar JSON produced by `core/hashing.py` & `core/coexistence.py`.
