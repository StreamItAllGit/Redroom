# Security Policy

## Supported Versions

Redroom is currently in Pre-1.0 Public Beta (`v0.2.0`). Security updates target the active `0.2.x` release line and upcoming milestones.

| Version | Status | Notes |
| :--- | :---: | :--- |
| `0.2.x` (Beta) | Supported | Active public beta branch receiving security, isolation, DPAPI secret vault, and packaging updates. |
| `< 0.2.0` | Unsupported | Legacy pre-public builds; upgrade to `v0.2.0` or newer. |

---

## Reporting a Vulnerability

Please do **not** open a public GitHub issue or pull request for suspected security vulnerabilities.

1. Submit a private report via **[GitHub Security Advisories](https://github.com/StreamItAllGit/Redroom/security/advisories/new)**.
2. Include as much detail as possible:
   - Affected Redroom version (`Redroom.exe --version`), Windows version, and deployment mode (`Online Setup`, `Offline Setup`, `Portable ZIP`, suite-managed `/app/redroom/`, or source build).
   - Affected component (authentication middleware, DPAPI secret storage, reverse-proxy subpath routing, installer verification, Tier 4 forensic sandbox, or CLI containment).
   - Minimal steps to reproduce or a proof of concept.
   - Potential impact (arbitrary command execution, path escape, secret leakage, or privilege boundary bypass).
3. Maintainers acknowledge reports promptly, validate fixes with isolated regression tests before tagging, and credit reporters in release notes unless anonymity is requested.

---

## Security Architecture & Boundaries

### 1. Windows DPAPI Local Secret Scope (`data/secrets.dpapi`)
- Sensitive credentials (`tmdbApiKey`, `openSubtitlesApiKey`, `geminiApiKey`, `adminPinHash`, `apiToken`, `discordWebhookUrl`) are encrypted at rest in `<dataDir>\secrets.dpapi` using Windows DPAPI (`CryptProtectData` / `CryptUnprotectData`, `CurrentUser` scope, UTF-8 entropy `"Foundation.Core.DpapiSecretStore.v1"`).
- Secrets are never written back to plaintext `data/config/settings*.json`, rolling config snapshots, or diagnostic support bundles.
- API and UI responses expose secret-presence indicators (`hasTmdbApiKey`, `hasOpenSubtitlesApiKey`, `hasGeminiApiKey`, `hasAdminPin`, `hasApiToken`) and masked hints rather than raw secret values.
- If a portable installation is moved to a different Windows user account or machine and DPAPI decryption fails, Redroom quarantines the unreadable vault cleanly (`data/quarantine/secrets.corrupt_<timestamp>.dpapi`), logs a warning, and initializes an empty secret store without crashing startup.

### 2. Loopback Default, Reverse-Proxy Routing & 6-Tier Authentication
- **Managed Suite Binding:** When launched with `--managed-by-suite` or `--managed-by-mother`, or when `--bind 127.0.0.1` is active, Redroom binds strictly to loopback (`127.0.0.1:5180`) behind the suite reverse proxy (`/app/redroom/`).
- **Subpath Header Validation:** `X-Forwarded-Prefix` headers are strictly validated and normalized before synthesizing media preview or API URLs, and pure-ASGI `RedroomAuthMiddleware` preserves downstream disconnect signals so aborted media streams cancel worker subprocesses immediately.
- **6-Tier Remote Authentication:** Supports direct loopback auto-trust (`127.0.0.1`/`::1` without forwarded proxy headers), Tailscale Serve identity headers, direct Tailscale CGNAT peers (when no Admin PIN is set), constant-time `X-Redroom-Token` / Bearer API tokens, 30-day HMAC-SHA256 `HttpOnly; SameSite=Lax` `rr_session` cookies after PBKDF2-HMAC-SHA256 (`200,000` rounds) PIN verification, and 6-hour scoped `?st=` media playback tokens restricted strictly to media endpoints.

### 3. Release Automation Exclusion (`ExitCode = 2`)
- Internal UI test-automation hooks (`--automation-port`, `--automation-token`) and installer remote override flags (`--manifest`, `--payload-url`, `--payload-sha256`) are compiled or gated strictly for `Debug` and explicit test-automation builds.
- Standard Release binaries (`Redroom.exe`, `Redroom-Setup-*.exe`, `Redroom-Offline-Setup-*.exe`) and Release Python entrypoints fail closed immediately with **`ExitCode = 2`** if `--automation-port` or disallowed override flags are supplied.

### 4. Sandbox Containment & Clean-Room Boundaries (`ExitCode = 3`)
- When `APP_ISOLATED_TEST=1` or `FOUNDATION_SANDBOX_ROOT` containment is active, Redroom and its installer block host Registry, Start Menu, Startup, and host-drive mutations, failing closed with **`ExitCode = 3`** on containment escape attempts.
- Optional Tier 4 AI forensic script execution runs inside an isolated `<scratch_dir>\ai_forensic_sandbox_<scope>\` directory with a CPython `sys.addaudithook` write guard, `shell=False` execution for allowlisted media tools, and NTFS reparse-point rejection.
- Redroom ships zero copyrighted media, zero decryption keys, and zero bundled third-party binaries (`MKVToolNix`, `FFmpeg`, `SubtitleEdit`, `Tesseract`, `MediaInfo`). Installer payloads are verified with SHA-256 checksums and protected against path-traversal (`Zip-Slip`) escapes prior to extraction.
