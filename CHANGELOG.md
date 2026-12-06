# Changelog — Redroom

All notable changes to the Redroom project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.3.0-alpha.1] - 2026-12-06

### Fixed
- **Clean-Runner CI & Path Portability (`Redroom:0.3.0:A1-1`):** Replaced legacy `F:\Scratch` test fixtures with isolated temp directories across 10 test modules, guarded missing external binaries cleanly in `tools_container.py` and `test_pipeline_v110.py`, stubbed optional `google.antigravity` harness imports when absent, and resolved Windows 8.3 short-path (`~`) prefix normalization in `Dev/redroom/web/library_catalog.py` without invoking slow UNC `Path.resolve()`. Updated `.github/workflows/{ci,release}.yml` (`ffmpeg`, `mkvtoolnix`, expanded `mypy` coverage).

### Added
- **4th Config Domain `settings.ai.json` & Ordering Authority Schema (`Redroom:0.3.0:A1-2`):** Introduced `data/config/settings.ai.json` (`domain: "ai"`) for optional AI provider/escalation settings (`aiProviderKind`, `aiEscalationMode`, `isTier4AutoEnabled`, local OpenAI/LiteRT/CLI fields) with automatic migration from legacy configs, plus global (`tvEpisodeOrderingSource`: `tvdb_aired` | `tmdb_aired` | `tmdb_episode_groups`), per-show (`perShowOrderingMap`), and per-library (`libraryOrderingOverrides`) ordering settings stored strictly in `SettingsStoreV2` (zero extra files in media folders).

### Changed
- **Core Python Decomposition & Audit Hygiene (`Redroom:0.3.0:A1-3`):** Split all remaining 7 oversized `Dev/redroom/core/` modules (`settings_v2`, `library_scanner`, `library_index`, `watcher`, `tvdb_alignment`, `splitter`, `asr`) into `<= 380` code SLOC modules with `@module` headers and backward-compatible facades, eliminated all silent exception catches (`PY-003`) in `core/`, and expanded `Dev/tests/test_audit_compliance.py` across every `core/*.py` module.
- **Full `/e2e-qa` Stage 2 Sandbox Baseline (`v0.3.0-alpha.1`):** Expanded `Dev/scripts/stage2_e2e_ui.py` and `stage2_e2e_install.py` to verify all 22 surfaces (`100%`), including clean `--uninstall`, `settings.ai.json` & ordering persistence over HTTP, all 7 UI tabs, terminal drawer, `DrivesTableModal`, negative validation, and a 10-point multi-aspect/zoom matrix (`1920x1080` through `390x844@130%` and `844x390` landscape) with `hostDiffCount == 0` under `MODERATE` host load.

## [0.2.1] - 2026-11-30

### Changed
- **Hot-Path Caching, Atomic Library Index & SharedLibs Alignment (`Dev/redroom/core/library_scanner.py`, `Dev/redroom/core/library_index.py`, `Dev/redroom/web/media.py`, `Dev/scripts/`):**
  - Memoized `normalize_lookup_title()` and `normalize_edition_token()` with `@functools.lru_cache(maxsize=4096)` to avoid repeated regex normalization during library table rebuilds and lookups.
  - Upgraded `_PROBE_CACHE` in `web/media.py` from full-clear `dict` eviction to `collections.OrderedDict` LRU eviction (`maxsize=128`) while keeping the module within baseline line caps (`<= 855` lines).
  - Updated `LibraryMasterIndex._save_cache()` to write compact JSON via temporary file + atomic `os.replace`, and aligned packaging/E2E script lookups to `_SharedLibs/Foundation`.
  - Optimized `compute_stream_hashes()` (`Dev/redroom/core/hashing.py`) with a preallocated `bytearray` + `memoryview.readinto` loop (`-21.6%` on 64 MB x5 hash pass, zero per-chunk allocations) and precompiled hot-path regexes + single-pass dialogue bucketing in `Dev/redroom/features/subtitles/srt_utils.py` (`-7.0%` on 500-cue x25 pass) and `Dev/redroom/features/matching/scoring.py`.
- **Living Documentation & Governance Sync (`AGENTS.md`, `Dev/docs/CHARTER.md`, `Dev/docs/DESIGN.md`, `Dev/docs/plans/`):**
  - Added `Dev/docs/DESIGN.md`, the 22-department ownership roster in `Dev/docs/CHARTER.md`, and dynamic version/viewport-bounds checks in `Dev/scripts/stage2_e2e_runner.py`.

### Fixed
- **Isolated Test API-Key Containment (`Dev/redroom/core/config.py`, `Dev/redroom/core/antigravity_bridge.py`, `Dev/tests/`):**
  - Prevented `RedroomConfig.load()` and `AntigravityBridge` from inheriting unchanged host `GEMINI_API_KEY` / `GOOGLE_API_KEY` environment variables or host `.env` files during `APP_ISOLATED_TEST=1` / `unittest` sessions while preserving explicit `config.gemini_api_key` and `os.environ` test overrides, eliminating unit-test hangs when host API keys are present.
  - Added regression coverage in `Dev/tests/test_antigravity_bridge.py` and `Dev/tests/test_v021_sweep_fixes_and_optimizations.py` (`302` isolated unit tests passing).

## [0.2.0] - 2026-11-23

### Added
- **`Foundation v0.5.5` SDK, Embedded Python 3.13 & `DualSetup8` Packaging (`Dev/lib/`, `Dev/installer/`, `Dev/scripts/`):**
  - Synchronized pinned `Foundation v0.5.5` assemblies and `foundation_core` bindings, introduced asynchronous `StandardInstallerHost` wrapper hooks (`RedroomInstallerArgParser.cs`, `RedroomInstallerHooks.cs`, `RedroomInstallerProcessHooks.cs`, `RedroomInstallerSignalHooks.cs`, `RedroomInstallerMotherHooks.cs`), and split packaging pipelines (`pkg_stage.py`, `pkg_python_embed.py`, `pkg_release_bundle.py`, `pkg_release_archives.py`, `pkg_docs.py`) bundling relocatable embedded Python 3.13 + `cp313` wheels.
- **`SettingsStoreV2`, Windows DPAPI Secret Vault & `QuarantineStoreV2` (`core/settings_v2.py`, `core/secrets_dpapi.py`, `core/quarantine_store.py`):**
  - Added atomic 3-file v2 configuration (`settings.json`, `settings.pipeline.json`, `settings.tools.json`) with stepwise `v1 -> v2` migration, `_extra` preservation (excluding `_ENVELOPE_KEYS`), DPAPI-encrypted `data/secrets.dpapi` vault (`has*` booleans and masked hints), and `schemaVersion: 2` quarantine manifest tracking.
- **`Mother v0.3.0` Subpath Reverse Proxy & Pure-ASGI Auth (`web/auth.py`, `web/network.py`, `web/subpath_proxy.py`, `web/static/subpath-base.js`, `Dev/suite.manifest.json`):**
  - Added `/app/redroom/` reverse-proxy support via `X-Forwarded-Prefix` validation, validated `MOTHER_GATEWAY_URL` origin fallback when `X-Forwarded-Host` is absent, extracted CIDR/loopback/Tailscale checks into `web/network.py`, added `rrUrl()` client prefix resolution, switched auth to non-buffering pure ASGI, and aligned `Dev/suite.manifest.json` v2 (`stopAll`, `drives`, `cold`/`warm` residency).
- **Stage 2 Sandbox E2E & Public Open-Source Prep (`Dev/scripts/stage2_e2e_*.py`, `Dev/scripts/stage_git_scrub_dryrun.py`, `Dev/tests/test_v020_foundation_mother_dpapi_and_proxy.py`, `SECURITY.md`, `CONTRIBUTING.md`, `.github/`):**
  - Added isolated 4-drive Sandbox end-to-end verification across offline/online installers, standalone CLI gates, Mother proxy streaming, and Edge CDP UI parity (`298/298` unit tests + Stage 2 `hostDiffCount: 0`), plus OSS community health files and a non-destructive `git-filter-repo` dry-run analyzer.

### Changed
- **Clean-Room ASR Stack, Core Decomposition & Density UI Sync (`core/asr.py`, `core/hashing.py`, `core/coexistence.py`, `core/config.py`, `web/static/app.js`):**
  - Dropped heavy `torch` dependency in favor of `faster-whisper` + `ctranslate2`, decoupled `StreamHashDigest` (`core/hashing.py`) and `PidSentinelLock` (`core/coexistence.py`), split state paths vs. media drives inside `validate_data_containment()`, synchronized topbar (`#topbar-density-select`) with Settings `#ui-density-select`, and converted legacy doc links to clean-room repo-relative references under `MPL-2.0`.

### Fixed
- **Promotion Mux Diagnostic Logging, Collision Guidance, Legacy Data-Home Escape & Detached CLI Output (`core/integrity.py`, `core/config.py`, `ui/cli.py`, `Dev/tests/`):**
  - Replaced silent subtitle-injection exception suppression in `transactional_promote_item()` with structured warning logs preserving `.srt` sidecars, clarified `keep_both` / `replace` collision recovery guidance, updated `_default_data_home()` so fresh installs never escape to `~/.mkv-episode-matcher` without `--migrate-legacy`, routed remaining `typer.echo` calls through `_safe_echo` for detached console safety, and brought legacy compliance/changelog unit suites in line with the 4-folder layout (`298/298` isolated tests passing).

### Security
- **Containment, Fail-Closed Release Guards & Secrets Hygiene:**
  - Enforced strict `_default_data_home()` containment (opt-in `--migrate-legacy` only), Release `ExitCode = 2` on test/override flags, Sandbox containment `ExitCode = 3`, `0` host-path/PII leaks across source and test suites, and wildcard `"installProfile": "*"` asset support in `installer.manifest.json`.

## [0.1.23-hf.1] - 2026-11-15

### Changed
- **Foundation `v0.4.1-hf.1` SDK Upgrade & Tier A 5-Folder Convergence (`Dev\lib\`, `Dev\redroom\foundation_core\`, `Dev\launcher\`, `Dev\installer\`, `Dev\redroom\core\`)**:
  - Synchronized `Foundation v0.4.1-hf.1` into `Dev\lib\` (`Foundation.Core.dll`, `Foundation.Installer.dll`) and `Dev\redroom\foundation_core\`, retiring legacy isolated-harness directories, external smoke scripts, and bespoke test/window flags in favor of canonical `APP_ISOLATED_TEST`, `--data-dir`, `--config`, `--log-dir`, `--tray-only`, `Foundation.Core.AppEnvironment.AssertPathContained()`, and `Foundation.Installer.InstallerRuntimeContext`.
  - Preserved Redroom's Tier 4 Forensic Sandbox media-analysis product feature (`redroom/core/forensic_sandbox.py` and `AntigravityBridge` Tier 4 workflows) and all existing unit tests, bumped `Redroom` to `0.1.23-hf.1` (`0.1.23.1` Win32 file version), staged root `LICENSE` into `Builds\`, and transitioned project metadata to `Tier A (5-Folder)`.

## [0.1.23] - 2026-11-11

### Added
- **Scheduled Scratch Cleanup & Read-Only Library Integrity Audit (`web/orchestrator.py`, `core/integrity.py` — `T2`)**:
  - Initialized `self.integrity_ledger = IntegrityLedger(self.config)` on `RedroomWebOrchestrator` and added `clean_scratch(max_age_hours=12.0)` (`weekly_scratch_clean`) delegating to `clean_temp_files(dry_run=False, max_age_hours=12.0)`.
  - Added non-destructive `audit_library_integrity()` (`daily_integrity_audit`) verifying promoted `.mkv` existence and Matroska EBML header/tail readability (`verify_mkv_ebml_header`) across `promoted_integrity.json` and returning dual-case summary metrics (`total_item_count`/`totalItemCount`, `verified_count`/`verifiedCount`, `missing_count`/`missingCount`, `corrupt_count`/`corruptCount`, `verified_at_utc`/`verifiedAtUtc` ISO-8601 `YYYY-MM-DDTHH:mm:ss.fffZ`).
- **Deduplicated Subtitle Injection Guard & Google Lens CLI Deterministic Circuit Breaker (`core/subtitle_injector.py`, `core/subtitle_ocr.py`, `core/subtitles.py` — `T1`, `T4`)**:
  - Added `is_mkv_srt_injection_up_to_date(mkv_path, subs_dir, config)` in `core/subtitle_injector.py` so `transactional_promote_item()` skips redundant full-container `mkvmerge` remuxing when the staged `.mkv` is already newer than all candidate role `.srt` files and carries their `Redroom *` subtitle tracks.
  - Added deterministic CLI failure detection (`is_deterministic_lens_cli_crash`) and a 10-minute session circuit breaker (`is_lens_circuit_open`, `trip_lens_circuit_breaker`, `reset_lens_circuit_breaker`) in `core/subtitle_ocr.py` so Python `Traceback` / import crashes or `>= 2` consecutive initial sheet failures (`0` successes) abort doomed retry storms in `<3s` and fall back immediately to SubtitleEdit Tesseract OCR.

### Changed
- **In-Memory `IntegrityLedger` Stat Cache, Lexical Library Catalog Merge & Multi-Part Rung Stem Grouping (`core/integrity.py`, `web/library_catalog.py`, `core/library_scanner.py` — `T5`)**:
  - Added `(st_mtime_ns, st_size)` caching to `IntegrityLedger.load_all()` (updated in `_save_all_locked`), eliminated per-file `Path.resolve()` SMB handle opens and duplicate `list_promoted_history()` walks in `web/library_catalog.py` when `processed_dir` is indexed, normalized multi-part transcode rung stems (`_normalize_rung_base_stem`) before `{edition-*}` and terminal `ptX` in `core/library_scanner.py`, and capped `_RECENT_FOLDER_MTIME_NS` / `_RECENT_FILE_STATS` at `25,000` entries.
- **Static Scanner Clean Sweep, Dynamic Test Lockstep & `0.1.23` Manifest Synchronization (`web/static/*`, `Dev/scripts/build_installer.ps1`, `Dev/tests/test_*.py` — `T6`, `T7`, `T8`)**:
  - Replaced `RegExp.prototype.exec` with `.match()` in `web/static/library-parity.js` (`0` `SEC-003` hits), added `.catch(() => {})` on the service worker `activate` chain in `web/static/sw.js` (`redroom-shell-v0.1.23`, `0` `ASY-001` hits), deduplicated `ConvertTo-SanitizedEndUserMarkdown` and Authenticode signing in `build_installer.ps1`, refactored 15 historical `test_*.py` suites to assert dynamic lockstep against `active.state["version"]`, and added `test_v0123_audit_fixes_and_optimizations.py`.

### Fixed
- **Promotion Self-Heal Overwrite Wiping Injected `Redroom *` Subtitle Tracks, `mkvmerge_path` Resolution & Fail-Closed `"inject_only"` Sidecars (`core/integrity.py`, `core/subtitle_injector.py`, `web/parity.py` — `T1`, `T9` / `P0`–`P1`)**:
  - Removed the byte-size divergence self-heal branch in `transactional_promote_item()` so staged `.mkv` files that pass `verify_mkv_ebml_header()` are never overwritten by the un-injected `canonical_raw` source rip, preserving 100% of injected `Redroom *` UTF-8 subtitle streams and zero-copy `os.link` hardlinking while retaining self-heal when `active_src` fails header/tail validation.
  - Added unified `_resolve_mkvmerge_bin(config)` in `core/subtitle_injector.py` resolving `RedroomConfig.mkvmerge_path` (plus legacy `mkvmerge_bin`, `PATH`, and `C:\Program Files\MKVToolNix\mkvmerge.exe`), hardened `transactional_promote_item()` so `"inject_only"` mode fails closed by preserving external `.srt` sidecars with a warning whenever MKV track injection did not succeed, and added canonical `promoted_integrity.json` to `ParityServiceManager.create_backup_archive()`.
- **PowerShell `[` / `]` Wildcard Crash & Headless Subprocess Console Flashes (`core/subtitles.py`, `core/subtitle_injector.py`, `web/parity.py`):**
  - Replaced `Set-Content -Path` with `[System.IO.File]::WriteAllText(..., [System.Text.UTF8Encoding]::new($false))` when writing composite OCR `manifest.json` so bracketed folder names (`{edition-4K]`, `[BluRay]`) never fail on wildcard globbing, and added `CREATE_NO_WINDOW` on Windows `subprocess.run` invocations in `subtitle_injector.py` and `parity.py`.

### Security
- **Zero-PII Single-EXE Installer Remediation (`Dev/installer/Program.cs`, `Dev/installer/Redroom.Installer.csproj`, `Dev/scripts/build_installer.ps1`):**
  - Eliminated all hardcoded legacy install path literals in `Dev/installer/Program.cs` via `Foundation.Installer.InstallerRuntimeContext` (`APP_ISOLATED_TEST=1`) and `Foundation.Core.AppEnvironment.AssertPathContained()`, GZip-staged read-only `Foundation.Core.dll.gz` and `Foundation.Installer.dll.gz` resources in `%TEMP%` with `GZipStream` decompression in `ResolveEmbeddedFoundationAssembly`, and wired `audit_installer.ps1` directly into `build_installer.ps1`.

## [0.1.22] - 2026-11-08

### Added
- **Canonical TheTVDB (Aired) Episode Alignment, Inline Specials (`Season 00`) & 4-Digit Year-Seasons (`core/tvdb_alignment.py`, `core/pipeline.py`, `core/matcher.py` — `T5`)**:
  - Created [`Dev/redroom/core/tvdb_alignment.py`](Dev/redroom/core/tvdb_alignment.py) (`343 LOC < 350 LOC`) implementing `expand_multi_story_episodes()`, `align_candidates_to_tvdb_aired()`, `resolve_tvdb_aired_override()`, two-pass `bind_ai_story_candidate()` (Pass 1: exact unrolled candidate `name`/`title`; Pass 2: `_sub_story_titles` fallback), `infer_multi_episode_end_num()`, and `hydrate_episode_match_result()`.
  - Remapped TMDB inline holiday specials (`What's New, Scooby-Doo?` `S01E10`, `S02E06`, `S02E10`, `S03E06`), `Schitt's Creek` `S04E13` (`Merry Christmas, Johnny Rose` $\rightarrow$ `S00E09`), `.hack//SIGN` OVAs (`Intermezzo` $\rightarrow$ `S00E06`, `Unison` $\rightarrow$ `S00E07`), `Rugrats` holiday specials (`S00E05`/`S00E06`), and `Tales from the Crypt` `S05`/`S06` 3-part premieres (`S05E01`–`S05E13`, `S06E01`–`S06E15`) and non-TVDB `Season 00` featurettes (`Extras\Featurettes`) to canonical TheTVDB (Aired) numbering, plus 4-digit Year-Season (`Season 1929`–`Season 1969` / `S1978E02`) parsing for `Looney Tunes`.
- **Configurable Multi-Part Media Handling (`merge` vs. `keep_ptx`), Strict Terminal `* - * ptX.ext` Naming & Dual Injected + Sidecar `.srt` Engine (`core/config.py`, `core/multipart.py`, `core/subtitle_injector.py`, `core/subtitles.py`, `core/splitter.py`, `core/pipeline.py`, `core/integrity.py`, `scripts/sync-subtitles.bat` — `T1`–`T4`)**:
  - Added `multipart_handling_mode` (`"merge"` | `"keep_ptx"`), `subtitle_delivery_mode` (`"both"` | `"sidecar_only"` | `"inject_only"`), and `tv_episode_ordering_source` (`"tvdb_aired"` | `"tmdb"`) to [`Dev/redroom/core/config.py`](Dev/redroom/core/config.py) and [`Dev/redroom/core/config_self_heal.py`](Dev/redroom/core/config_self_heal.py).
  - Created [`Dev/redroom/core/multipart.py`](Dev/redroom/core/multipart.py) (`329 LOC < 350 LOC` with `MultipartFileInfo.to_dict()`) and updated `MatchResult.standard_stem` in [`Dev/redroom/core/matcher.py`](Dev/redroom/core/matcher.py) to format ` ptX` strictly at the end of the stem before `.ext` (after `{edition-<Ed>}`) while stripping redundant mid-stem `(Part \d+)` / `CD\d+` / `Disc \d+` tokens.
  - Created [`Dev/redroom/core/subtitle_injector.py`](Dev/redroom/core/subtitle_injector.py) (`236 LOC < 300 LOC`) implementing `inject_role_srts_into_mkv()` (preserving 100% of original `PGS`/`VobSub` subtitle tracks while deduplicating prior `Redroom *` tracks) and `build_keep_ptx_rung_sidecar_targets()` (projecting part-specific `<RungStem>.<role>.srt` sidecars across all resolution rungs for `keep_ptx` items while omitting generic `Master.srt` so `subfix.bat` skips `ptX` folders).
- **Library Multi-Part Indexing, Collision Exemption, REST/CLI & Web Dashboard Controls (`core/library_scanner.py`, `core/library_index.py`, `web/library_catalog.py`, `web/server.py`, `ui/cli.py`, `web/static/*` — `T7`, `T8`)**:
  - Updated `library_scanner.py` (`380 LOC`) and `library_index.py` (`389 LOC`) to parse `part_num` (`partNum`) and exempt sibling `pt1..ptN` parts from colliding with one another.
  - Added `POST /api/v1/media/multipart/normalize`, `POST /api/v1/media/multipart/merge`, `POST /api/v1/staging/multipart/stitch`, `POST /api/v1/staging/multipart/mode`, and `GET /api/v1/system/dependencies` in `web/server.py`, CLI `multipart-normalize` / `multipart-merge` in `ui/cli.py`, and Multi-Part / Subtitle Delivery controls in `web/static/index.html`, `web/static/app.js`, and `web/static/library-parity.js` (`389 LOC`).
- **Full `Foundation` SDK (`v0.2.1` C# / `v0.2.0` Python) Integration & `262 / 262` Regression Suite (`Dev/lib/`, `Dev/redroom/foundation_core/`, `core/logger.py`, `core/coexistence.py`, `core/integrity.py`, `core/config_self_heal.py`, `installer/*`, `tests/test_v0122_tvdb_alignment_multipart_and_foundation.py` — `T9`, `T10`)**:
  - Pinned `Foundation.Core.dll`, `Foundation.Installer.dll`, `Foundation.Launcher.dll`, and `Foundation.Sidecars.dll` (`v0.2.1`) in `Dev/lib/` (embedded in single-EXE `Redroom.Installer` via `EmbeddedResource` + `AssemblyResolve`) and vendored `foundation_core` (`v0.2.0` / `v0.1.0`) in `Dev/redroom/foundation_core/`, wiring `RollingLogSink`, `CrashDumper`, `PidSentinelLock`, `compute_crc32_hex`/`compute_sha256_hex`, and `ThreeFileSettingsStore`, verified by `262 / 262` passing unit tests.

### Fixed
- **Cross-Slot Re-Promotion Orphan Cleanup, Same-Folder Differing-Stem `.mkv` Replacement & Stale `.redroom-part` Sweep (`core/library_index.py`, `core/integrity.py` — `T6`)**:
  - Added secondary episode-title (`_tv_by_ep_title`) and source/CRC32 (`_by_source_or_crc`) lookup indexes in `LibraryMasterIndex` so re-promoting a corrected episode to a new `SxxExx` slot (`S05E02` $\rightarrow$ `S05E04`) automatically attaches and replaces the old slot's `.mkv`, `.hash`, sidecars, and empty directories.
  - Added pre-promotion `.redroom_tmp_*.redroom-part` cleanup and stem-agnostic same-folder `.mkv` replacement in `transactional_promote_item()` so two different episode `.mkv` stems can never coexist in the same `SxxExx\<Edition>\` folder.

## [0.1.21] - 2026-11-07 (Universal SemVer Transition from `1.0.0-rc.21`)

### Added
- **Single-Pass `os.scandir()` Fast Library Scanner & Housekeeping `.mkv` Transcode Rung Grouping (`core/library_scanner.py`, `core/library_index.py` — `T1`, `T2`)**:
  - Extracted [`Dev/redroom/core/library_scanner.py`](Dev/redroom/core/library_scanner.py) (`344 LOC < 350 LOC`) using `os.scandir()` with cached `DirEntry.is_dir(follow_symlinks=False)` / `DirEntry.is_file(follow_symlinks=False)` / `DirEntry.stat(follow_symlinks=False)` (11,350× faster over SMB/rclone mounts `V:\Media`, `W:\Media`, `X:\Media`, `Z:\Media`), skipping non-video trees (`Music`, `Photos`, `Audiobooks`, `Podcasts`, `Books`, `Comics`, `Games`, `Software`, `$RECYCLE.BIN`, `System Volume Information`) and traversing video category roots deterministically in priority FIFO order (`MAX_DEPTH = 4`).
  - Added Housekeeping `.mkv` streaming rung recognition (`(144p).mkv`–`(2160p).mkv`) alongside `(Original).mkv` so companion rungs are grouped under `companion_transcodes` (`rungs_count`) instead of duplicated as 7 separate masters, preserving `single_master_in_folder = True` so `Master.srt` / `Translation.srt` sidecars attach cleanly.
  - Added flat TV show folder year parsing (`Show (Year)\Episode` alongside `Show (Year)\Season XX\Episode`) so titles like `V:\Media\TV Shows\Death Note (2006)\Death Note - S01E35 - Malice` extract `title="Death Note"`, `year=2006`.
- **Config Temp-Path Self-Healing, Unittest Save Guard & Unified Library Catalog Slice (`core/config_self_heal.py`, `web/library_catalog.py` — `T3`, `T4`)**:
  - Created [`Dev/redroom/core/config_self_heal.py`](Dev/redroom/core/config_self_heal.py) (`166 LOC < 250 LOC`) to auto-heal poisoned `Temp\tmp*` or `redroom_unittest*` paths in `scratch_dir`, `cache_dir`, and `log_dir` during `RedroomConfig.load()`, and guard `RedroomConfig.save()` so unit tests never overwrite `~/.mkv-episode-matcher/config.json`.
  - Created [`Dev/redroom/web/library_catalog.py`](Dev/redroom/web/library_catalog.py) (`223 LOC < 250 LOC`) supporting `GET /api/v1/library?root=...` drive-root filtering, aligned sort keys (`name`/`title`, `category`, `source`, `size`, `status`, `date`), `rungs_count`, `companion_transcodes`, and `configured_roots` metadata.
- **Web Dashboard & Mobile PWA Shell Parity (`web/static/shell-parity.css`, `web/static/shell-parity.js`, `web/static/library-parity.js`, `web/static/index.html` — `T5`–`T9`)**:
  - Created [`Dev/redroom/web/static/shell-parity.css`](Dev/redroom/web/static/shell-parity.css) (`369 LOC < 380 LOC`), [`Dev/redroom/web/static/shell-parity.js`](Dev/redroom/web/static/shell-parity.js) (`343 LOC < 380 LOC`), and [`Dev/redroom/web/static/library-parity.js`](Dev/redroom/web/static/library-parity.js) (`345 LOC < 350 LOC`).
  - Implemented locked `100dvh` flex application shell (`overflow: hidden`) with internal `.rr-main` scroll container, single canonical docked resizable bottom terminal (`#terminal-drawer` with `S/M/L` `25%/40%/60%` height presets, double-click handle reset to `M`, `ResizeObserver` bottom auto-scroll latch, collapsible `Filters` bar, and split `Stop Current` / `Stop All`), mobile bottom navigation bar (`.rr-bottom-nav` at `<= 820px` width or `<= 480px` height), `Ctrl+B` sidebar toggle, `#tab-badge-library` live counter, `Vault Drives` capacity bars + `DrivesTableModal` (`#drives-table-dialog`), slim `56px` `.rr-topbar` with active-tab breadcrumb + inline `Density`/`Theme` selectors + confirmed `Stop All`, global 2-line `StyledTooltip` (`250ms` delay, `#27272a` surface), `#lib-filter-root` + `Flat`/`Grouped` library toggle + Transcode Rung / Subtitle Sidecar badges + `@container (width < 600px)` responsive card rows, and live Sister-App Coexistence peer pills (`HOUSEKEEPING :5178`, `SHADOWLIBRARY :5179`, `GREENROOM :8420`, `.hklock` counter, `Auto-Align`, `Probe Peers`).

### Changed
- **Decoupled Library Index Pass Deadlines, Unconditional Startup Hydration & `schemaVersion: 2` Suite Manifests (`core/library_index.py`, `web/orchestrator.py`, `Dev/suite.manifest.json`, `Dev/mother.manifest.json` — `T1`, `T4`, `T9`)**:
  - Trimmed [`Dev/redroom/core/library_index.py`](Dev/redroom/core/library_index.py) to `363 LOC < 380 LOC` with decoupled Pass 1 (`discovery_deadline`) and Pass 2 (`scan_deadline`) budgets so discovered media folders are always scanned and persisted into `library_master_cache.json`.
  - Updated `_async_initial_hydration()` in [`Dev/redroom/web/orchestrator.py`](Dev/redroom/web/orchestrator.py) to unconditionally hydrate and refresh `library_index` on startup even when `.staging` has `0` items.
  - Upgraded `Dev/suite.manifest.json` and `Dev/mother.manifest.json` to `schemaVersion: 2` (`version: "1.0.0-rc.21"`, `residency: "always_resident"`, `displayModes`, `presentationModes`), added `detectPresentationMode()`, and normalized status pills to strict `UPPERCASE`.

### Fixed
- **Zero Remote Library Files in Tab 3, Poisoned `Temp\tmp*` Config Paths & Duplicate Tab 1 Terminal (`core/library_scanner.py`, `core/library_index.py`, `core/config_self_heal.py`, `web/static/index.html`)**:
  - Fixed Pass 2 deadline starvation over SMB/rclone mounts, pruned dead `Temp\tmp*` entries from `library_master_cache.json`, removed duplicate `#inline-terminal-card` in Tab 1, and removed stray `Dev\docs (1)\` directory.

## [1.0.0-rc.20] - 2026-11-06

### Added
- **Movie & TV Episode `<Edition>` Subfolder Hierarchy (`core/matcher.py`, `core/pipeline.py`, `core/splitter.py`, `web/orchestrator.py` — `T1`)**:
  - Added `MatchResult.edition_folder_name` and updated `MatchResult.standard_folder_path`, `MediaPipeline._resolve_staging_paths()`, `restage_item()`, compilation segment paths, and MAX_PATH fallbacks so all Movies (`Movies\<Title> (<Year>)\<Edition>\`) and TV Episodes (`TV Shows\<Show> (<Year>)\Season XX\<Show> (<Year>) - SxxExx\<Edition>\`) stage and promote into dedicated `<Edition>` subfolders (`BR`, `DVD`, `DVD Widescreen`, `UHD`, etc.), completely isolating 8-role sidecar subtitles (`Master.srt`, `Regular.srt`, `Commentary.srt`, etc.) across editions.
- **Unified `Extras\` Subfolder Routing (`core/matcher.py`, `core/pipeline.py`, `web/orchestrator.py` — `T2`)**:
  - Normalized `MatchResult._normalize_extra_folder()` to always return `"Extras"`, routing all Movie and TV bonus content (`Featurettes`, `Behind The Scenes`, `Deleted Scenes`, `Interviews`, `Shorts`, `Trailers`, `Specials`) into `Movies\<Title> (<Year>)\Extras\` and `TV Shows\<Show> (<Year>)\Extras\`.
- **4-Pillar Sister-App Coexistence Engine, `.hklock` Promotion Guard & `.mkv.hash` Bridge (`core/coexistence.py`, `core/integrity.py`, `core/library_index.py`, `core/watcher.py`, `web/parity.py`, `web/server.py`, `web/static/index.html`, `web/static/app.js` — `T5`–`T8`)**:
  - Created [`Dev/redroom/core/coexistence.py`](Dev/redroom/core/coexistence.py) (`365 LOC < 400 LOC`) implementing `.redroom_<pid>.hklock` acquisition and foreign `.housekeeping_<pid>.hklock` deferral during promotion (`T5`), sister temporary/metadata exclusion (`is_sister_temp_or_meta_file`: `.hk_tmp*`, `.sl_tmp*`, `.mkv.hash`, `.hklock`, `.coexistence.json` — `T6`), and bidirectional `<File>.mkv.hash` $\leftrightarrow$ `IntegrityLedger` CRC32 sharing (`T7`).
  - Added `GET /api/v1/coexistence/status`, `POST /api/v1/coexistence/apply-recommendations`, `POST /api/v1/system/doctor/run` (with `sister_coexistence` check), `<MediaLibraryRoot>\.coexistence.json` publishing, `#rr-coexistence-banner` 1-click preset alignment, and `#set-write-hash-sidecars` + `#set-auto-align-sisters` settings (`T8`).

### Changed
- **Multi-Depth `<Edition>` Library Indexing, Clean `Keep Both` Sidecars & `Replace` Subfolder Pruning (`core/library_index.py`, `core/integrity.py` — `T3`, `T4`)**:
  - Updated `LibraryMasterIndex._parse_mkv_master()` to index both `<Edition>` subfolder layouts and legacy flat Movie/Episode folders, inferring `edition_tag` from the `<Edition>` folder name when absent from filename braces and matching unprefixed sidecar `.srt` files when a single `.mkv` resides in its `<Edition>` directory.
  - Updated `transactional_promote_item()` so `keep_both` preserves clean unprefixed sidecars (`Master.srt`, `Regular.srt`) inside each `<Edition>` folder, and `replace` purges the superseded `.mkv`, companion `.mp4`, `.srt`, and `.mkv.hash` files and prunes empty old `<Edition>` directories.
- **4-Doc Manual Shelf & `mother.manifest.json` / `suite.manifest.json` Synchronization (`Dev/docs/`, `Dev/mother.manifest.json`, `Dev/suite.manifest.json`, `README.md`)**:
  - Synchronized `Dev/mother.manifest.json` and `Dev/suite.manifest.json` to `1.0.0-rc.20` with dual `camelCase` + `snake_case` keys and `"open": ["Redroom.exe", "--tray-only"]`.
  - Authored and updated the complete 4-Document Manual Shelf in `Dev\docs\` ([`ARCHITECTURE.md`](Dev/docs/ARCHITECTURE.md), [`USER_GUIDE.md`](Dev/docs/USER_GUIDE.md), [`OPERATIONS.md`](Dev/docs/OPERATIONS.md), [`INTERFACES.md`](Dev/docs/INTERFACES.md)), folded legacy `installer.md` into `Archive\docs-folded-20261104.7z`, and updated `Dev\scripts\build_installer.ps1` to generate `Releases\Latest\README.md` directly from `Dev\docs\USER_GUIDE.md`.

### Fixed
- **`"BR"` Parent Folder Noise Filter, Movie False-Compilation Split Guard, Stale `secondary_staged_dirs` Cleanup & Inline `EXTRA:*` Binding (`core/pipeline.py`, `web/orchestrator.py` — `T9`)**:
  - Added `BR|4K|UHD|HD|FHD|SD|Remux|Widescreen|Fullscreen` to `_NOISE_FOLDER_REGEX` and `_GENERIC_STEM_REGEX` so rips inside a `BR\` parent folder never search TMDB TV as `"BR"`.
  - Guarded `is_compilation` with `and not match_result.is_movie and not match_result.extra_category`, purged stale `item.secondary_staged_dirs` on `restage_item()` when `not new_match.is_compilation`, and added inline `EXTRA:*` / `extra_*` handling inside `MediaPipeline.process_file()`.
- **Split-Compilation Self-Heal Corruption Guard & Fast Promotion Verification (`core/integrity.py`, `web/orchestrator.py` — `T10`)**:
  - Restricted `can_self_heal_from_raw` to `is_primary_dir and len(staged_dirs) == 1` so split compilation segments (`secondary_staged_dirs`) are never overwritten by the full-disc raw source rip during promotion pre-flight checks.
  - Increased promotion buffer size to `16 MiB`, added fast-path EBML header + byte-size verification for local transfers `> 64 MiB`, and deferred `LibraryMasterIndex.refresh(force=True)` to run once per promotion batch.
- **249-Test Automated Regression Suite & Signed `v1.0.0-rc.20` Distribution Bundle (`tests/test_rc20_edition_subfolders_and_coexistence.py`, `scripts/build_installer.ps1`)**:
  - Added 6-test unit regression suite in [`Dev/tests/test_rc20_edition_subfolders_and_coexistence.py`](Dev/tests/test_rc20_edition_subfolders_and_coexistence.py) covering `T1`–`T10` (`249 / 249` total passing unit tests).

## [1.0.0-rc.19-hf.3] - 2026-11-03

### Fixed
- **Headless CLI Detached-Stream Crash Guard (`ui/cli.py`)**:
  - Added `_safe_echo()` and guarded `_cli_echo()` / `_version_callback()` in [`Dev/redroom/ui/cli.py`](Dev/redroom/ui/cli.py) against `OSError: [Errno 22] Invalid argument` (plus `ValueError` and `UnicodeEncodeError`) when `redroom stop` or other CLI subcommands are invoked detached by the launcher/installer without a valid console handle.
- **Windowed VobSub `.idx` Slicing & Timeout Prevention (`core/antigravity_bridge.py`)**:
  - Added `_slice_vobsub_idx_to_window()` and staged `.srt` fast-path reuse in `ocr_embedded_subtitle_stream()` in [`Dev/redroom/core/antigravity_bridge.py`](Dev/redroom/core/antigravity_bridge.py), clamping single-call OCR windows to `15..600s` and filtering VobSub `.idx` `timestamp:` cues in-place to `[start_seconds, end_seconds]` before running `SubtitleEdit.exe /convert` (eliminating 180s full-disc OCR timeouts).
- **Locked-File Probe Guard in Disc Topology & Container Tools (`core/antigravity_bridge.py`)**:
  - Updated `inspect_disc_folder_topology()` and `inspect_container_and_chapters()` in [`Dev/redroom/core/antigravity_bridge.py`](Dev/redroom/core/antigravity_bridge.py) to check `prober.is_file_locked(path)` before invoking `prober.probe(path)`, marking active MakeMKV/HandBrake rips with `"writing_in_progress": True` instead of triggering `mkvmerge.exe` exit code 2 (`open file error`) warnings.
- **Watcher Writer-Lock & Active-Write Log Throttling (`core/watcher.py`)**:
  - Added per-file `_locked_log_ts` and `_writing_log_ts` (`120s` interval) throttling in `RipDebounceHandler._debouncer_loop()` in [`Dev/redroom/core/watcher.py`](Dev/redroom/core/watcher.py) so writer-lock and active-write states log to `redroom.log` immediately on first detection and at most once every 120 seconds thereafter while keeping live 5-second Web UI row status updates unthrottled.
- **243-Test Automated Regression Suite & Signed Hotfix 3 Distribution Bundle (`tests/test_rc19_hf3_prod_log_fixes.py`, `scripts/build_installer.ps1`)**:
  - Added 5-test unit regression suite in [`Dev/tests/test_rc19_hf3_prod_log_fixes.py`](Dev/tests/test_rc19_hf3_prod_log_fixes.py) covering `v1.0.0-rc.19-hf.3` version lockstep, detached CLI `OSError(22)` suppression, windowed VobSub `.idx` cue slicing, locked-file probe skipping, and watcher writer-lock log throttling (`243 / 243` total passing unit tests, `85 / 85` `test_rc*.py`).
  - Authenticode-signed `Builds\v1.0.0-rc.19-hf.3\Redroom.exe` and `Redroom-Setup-v1.0.0-rc.19-hf.3-win-x64.exe`, and packaged `Releases\Latest\` + `Releases\v1.0.0-rc.19-hf.3.7z`.

## [1.0.0-rc.19-hf.2] - 2026-11-02

### Added
- **Smart Heavy-Load Auto-Deferral Engine (`web/parity.py`, `web/orchestrator.py`, `web/static/index.html`, `web/static/app.js`)**:
  - Added `detect_heavy_system_load()` and `evaluate_and_pop_due_jobs()` in [`Dev/redroom/web/parity.py`](Dev/redroom/web/parity.py) to automatically detect heavy host activity without hardcoded process lists: (1) configurable Host CPU % threshold (`auto_defer_cpu_threshold`, default `65%`, attributing the top active process via `psutil`), (2) Win32 `SHQueryUserNotificationState` Fullscreen D3D Game / Presentation guard (`auto_defer_fullscreen`, default `True`), (3) Host RAM pressure ($\ge 90\%$), and (4) active Redroom pipeline / child media subprocess guard.
  - Due scheduled jobs are automatically held in `pending_deferred` state while the host is busy and automatically resume once system load clears.
  - Added the **Smart Load Guard** control bar (`#sched-load-guard-bar`: `#sched-auto-defer-chk`, `#sched-cpu-thresh`, `#sched-fullscreen-chk`, `#sched-load-summary`) in `#panel-schedules`.
- **5-Tier Spawned Task Priority Controls (`core/config.py`, `web/parity.py`, `web/orchestrator.py`, `web/static/index.html`, `web/static/app.js`)**:
  - Expanded Win32 subprocess priority tiers in [`Dev/redroom/core/config.py`](Dev/redroom/core/config.py) to all 5 tiers: `High`, `Above Normal`, `Normal`, `Below Normal (Background)`, and `Low / Idle` (`IDLE_PRIORITY_CLASS = 0x00000040`).
  - Added per-schedule **Task Priority** dropdowns (`rr-sched-priority`, default `Below Normal`) on every row in `#panel-schedules` backed by thread-local scoped priority overrides (`set_scoped_priority_override()` / `get_effective_process_priority()`).
  - Updated the Dashboard toolbar selector (`#cfg-priority`, relabeled to `"Task Priority:"`) and added `#set-process-priority` in **Settings & Tools** (`#advanced-settings-form`).

### Fixed
- **Dynamic Schedule Titles & Descriptions (`web/parity.py`, `web/static/index.html`, `web/static/app.js`)**:
  - Replaced hardcoded `"Nightly"` / `"Weekly"` / `"Daily"` job title prefixes and `"overnight"` phrasing with pure cadence prefixes (`Daily`, `Weekly`, `Periodic`) and dynamic schedule descriptions via `SCHEDULE_JOB_TEMPLATES` and `_sync_job_dynamic_metadata()` in [`Dev/redroom/web/parity.py`](Dev/redroom/web/parity.py).
  - Fixed `renderSchedules()` in [`Dev/redroom/web/static/app.js`](Dev/redroom/web/static/app.js) to bind `#sched-status-pill` so live deferral and auto-deferral states update accurately in the UI.
- **238-Test Automated Regression Suite & Signed Hotfix 2 Distribution Bundle (`tests/test_rc19_hf2_schedules_autodefer_and_priority.py`, `scripts/build_installer.ps1`)**:
  - Added 4-test unit regression suite in [`Dev/tests/test_rc19_hf2_schedules_autodefer_and_priority.py`](Dev/tests/test_rc19_hf2_schedules_autodefer_and_priority.py) verifying pure cadence prefix updates, smart heavy-load deferral and resumption, 5-tier Win32 task priorities, and `v1.0.0-rc.19-hf.2` version lockstep (`238 / 238` total passing unit tests, `80/80` `test_rc*.py`).
  - Authenticode-signed `Builds\v1.0.0-rc.19-hf.2\Redroom.exe` and `Redroom-Setup-v1.0.0-rc.19-hf.2-win-x64.exe`, and packaged `Releases\Latest\` + `Releases\v1.0.0-rc.19-hf.2.7z`.

## [1.0.0-rc.19-hf.1] - 2026-11-02

### Fixed
- **MediaWatcher Multi-Thread Debouncer Progress Decoupling (`core/watcher.py`)**:
  - Decoupled `RedroomWatcherTimer` background debouncing thread from the global primary progress callback in [`Dev/redroom/core/watcher.py`](Dev/redroom/core/watcher.py). Candidate files awaiting writer stability (HandBrake/MakeMKV closed handle check) now update row-level UI status exclusively via `_emit_status()` (`Stabilizing (Ns)`), eliminating global progress bar jumping and backward percentage reversals caused by 5-second countdown sweeps.
- **AI Consultation Multi-Track Channel Isolation (`web/orchestrator.py`)**:
  - Isolated `_run_consult_worker` progress dispatches in [`Dev/redroom/web/orchestrator.py`](Dev/redroom/web/orchestrator.py) to dedicated channel `"solver"`, preventing background AI evaluation progress from clobbering active media ripping, OCR, and container parsing on channel `"pipeline"`.
  - Guaranteed clean channel deactivation in consultation `finally` blocks without premature pipeline resets.
- **Orchestrator Multi-Thread Monotonic Tracking & Watcher Batch Scoping (`web/orchestrator.py`)**:
  - Enforced monotonic non-decreasing progress in `_set_track_progress()` for identical `batch_label` scopes (`track.pct = max(track.pct, new_pct)`), preventing visual twitching and regressions during rapid concurrent worker callbacks.
  - Dynamically bound `is_pipeline_active` to `self.scan_running or any(ent.state == "processing" for ent in self.queue_entries.values())` so Watcher media rips keep channel `"pipeline"` active until all processing finishes.
  - Enhanced `_on_watcher_progress()` to parse the active source filename from `[Watcher] <file>: <msg>` and format explicit contextual batch badges (`Auto Watcher: <filename>`).
- **234-Test Automated Regression Suite & Signed Hotfix Distribution Bundle (`tests/test_rc19_hf1_watcher_progress_isolation.py`, `scripts/build_installer.ps1`)**:
  - Added 5-test unit regression suite in [`Dev/tests/test_rc19_hf1_watcher_progress_isolation.py`](Dev/tests/test_rc19_hf1_watcher_progress_isolation.py) covering version lockstep across 9 manifests and client files, debouncer progress callback elimination, active watcher progress parsing and scoping, monotonic tracking enforcement, and AI consultation channel isolation (`234 / 234` total unit tests passing).
  - Authenticode-signed `Builds\v1.0.0-rc.19-hf.1\Redroom.exe` and `Redroom-Setup-v1.0.0-rc.19-hf.1-win-x64.exe`, and packaged `Releases\Latest\` + `Releases\v1.0.0-rc.19-hf.1.7z`.

*(Older pre-transition 1.0.0-rc and 1.x history trimmed per 3-minor retention policy; snapshots preserved in Archive\\.)*
