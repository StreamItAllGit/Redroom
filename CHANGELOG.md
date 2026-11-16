# Changelog — Redroom

All notable changes to the Redroom project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.23-hf.1] - 2026-11-15

### Changed
- **Foundation `v0.4.1-hf.1` SDK Upgrade & Tier A 5-Folder Convergence (`Dev\lib\`, `Dev\redroom\foundation_core\`, `Dev\launcher\`, `Dev\installer\`, `Dev\redroom\core\`)**:
  - Synchronized `Foundation v0.4.1-hf.1` into `Dev\lib\` (`Foundation.Core.dll`, `Foundation.Installer.dll`) and `Dev\redroom\foundation_core\`, retiring legacy isolated-harness directories, external smoke scripts, and bespoke test/window flags in favor of canonical `APP_ISOLATED_TEST`, `--data-dir`, `--config`, `--log-dir`, `--tray-only`, `Foundation.Core.AppEnvironment.AssertPathContained()`, and `Foundation.Installer.InstallerRuntimeContext`.
  - Preserved Redroom's Tier 4 Forensic Sandbox media-analysis product feature (`redroom/core/forensic_sandbox.py` and `AntigravityBridge` Tier 4 workflows) and all existing unit tests, bumped `Redroom` to `0.1.23-hf.1` (`0.1.23.1` Win32 file version), staged root `LICENSE` into `Builds\`, and transitioned project metadata to `Tier A (5-Folder)`.

## [0.1.23] - 2026-11-11

### Added
- **Scheduled Scratch Cleanup & Read-Only Library Integrity Audit (`web/orchestrator.py`, `core/integrity.py` — `T2`)**:
  - Initialized `self.integrity_ledger = IntegrityLedger(self.config)` on `RedroomWebOrchestrator` and added `clean_scratch(max_age_hours=12.0)` (`weekly_scratch_clean`) delegating to `clean_temp_files(dry_run=False, max_age_hours=12.0)`.
  - Added non-destructive `audit_library_integrity()` (`daily_integrity_audit`) verifying promoted `.mkv` existence and Matroska EBML header/tail readability (`verify_mkv_ebml_header`) across `promoted_integrity.json` and returning Standard 18 dual-case summary metrics (`total_item_count`/`totalItemCount`, `verified_count`/`verifiedCount`, `missing_count`/`missingCount`, `corrupt_count`/`corruptCount`, `verified_at_utc`/`verifiedAtUtc` ISO-8601 `YYYY-MM-DDTHH:mm:ss.fffZ`).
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
- **PowerShell `[` / `]` Wildcard Crash & Headless Subprocess Console Flashes (`core/subtitles.py`, `core/subtitle_injector.py`, `web/parity.py` — `T3`)**:
  - Replaced `Set-Content -Path` with `[System.IO.File]::WriteAllText(..., [System.Text.UTF8Encoding]::new($false))` when writing composite OCR `manifest.json` so bracketed folder names (`{edition-4K]`, `[BluRay]`) never fail on wildcard globbing, and added `CREATE_NO_WINDOW` on Windows `subprocess.run` invocations in `subtitle_injector.py` and `parity.py`.

### Security
- **Pillar 4 Zero-PII Single-EXE Installer Remediation (`Dev/installer/Program.cs`, `Dev/installer/Redroom.Installer.csproj`, `Dev/scripts/build_installer.ps1` — `T6`)**:
  - Eliminated all `D:\Programs` string literals in `Dev/installer/Program.cs` via `Foundation.Installer.InstallerRuntimeContext` (`APP_ISOLATED_TEST=1`) and `Foundation.Core.AppEnvironment.AssertPathContained()`, GZip-staged read-only `Foundation.Core.dll.gz` and `Foundation.Installer.dll.gz` resources in `%TEMP%` with `GZipStream` decompression in `ResolveEmbeddedFoundationAssembly`, and wired `audit_installer.ps1` directly into `build_installer.ps1`.

## [0.1.22] - 2026-11-08

### Added
- **Canonical TheTVDB (Aired) Episode Alignment, Inline Specials (`Season 00`) & 4-Digit Year-Seasons (`core/tvdb_alignment.py`, `core/pipeline.py`, `core/matcher.py` — `T5`)**:
  - Created [`Dev/redroom/core/tvdb_alignment.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/tvdb_alignment.py) (`343 LOC < 350 LOC`) implementing `expand_multi_story_episodes()`, `align_candidates_to_tvdb_aired()`, `resolve_tvdb_aired_override()`, two-pass `bind_ai_story_candidate()` (Pass 1: exact unrolled candidate `name`/`title`; Pass 2: `_sub_story_titles` fallback), `infer_multi_episode_end_num()`, and `hydrate_episode_match_result()`.
  - Remapped TMDB inline holiday specials (`What's New, Scooby-Doo?` `S01E10`, `S02E06`, `S02E10`, `S03E06`), `Schitt's Creek` `S04E13` (`Merry Christmas, Johnny Rose` $\rightarrow$ `S00E09`), `.hack//SIGN` OVAs (`Intermezzo` $\rightarrow$ `S00E06`, `Unison` $\rightarrow$ `S00E07`), `Rugrats` holiday specials (`S00E05`/`S00E06`), and `Tales from the Crypt` `S05`/`S06` 3-part premieres (`S05E01`–`S05E13`, `S06E01`–`S06E15`) and non-TVDB `Season 00` featurettes (`Extras\Featurettes`) to canonical TheTVDB (Aired) numbering, plus 4-digit Year-Season (`Season 1929`–`Season 1969` / `S1978E02`) parsing for `Looney Tunes`.
- **Configurable Multi-Part Media Handling (`merge` vs. `keep_ptx`), Strict Terminal `* - * ptX.ext` Naming & Dual Injected + Sidecar `.srt` Engine (`core/config.py`, `core/multipart.py`, `core/subtitle_injector.py`, `core/subtitles.py`, `core/splitter.py`, `core/pipeline.py`, `core/integrity.py`, `scripts/sync-subtitles.bat` — `T1`–`T4`)**:
  - Added `multipart_handling_mode` (`"merge"` | `"keep_ptx"`), `subtitle_delivery_mode` (`"both"` | `"sidecar_only"` | `"inject_only"`), and `tv_episode_ordering_source` (`"tvdb_aired"` | `"tmdb"`) to [`Dev/redroom/core/config.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/config.py) and [`Dev/redroom/core/config_self_heal.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/config_self_heal.py).
  - Created [`Dev/redroom/core/multipart.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/multipart.py) (`329 LOC < 350 LOC` with `MultipartFileInfo.to_dict()`) and updated `MatchResult.standard_stem` in [`Dev/redroom/core/matcher.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/matcher.py) to format ` ptX` strictly at the end of the stem before `.ext` (after `{edition-<Ed>}`) while stripping redundant mid-stem `(Part \d+)` / `CD\d+` / `Disc \d+` tokens.
  - Created [`Dev/redroom/core/subtitle_injector.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/subtitle_injector.py) (`236 LOC < 300 LOC`) implementing `inject_role_srts_into_mkv()` (preserving 100% of original `PGS`/`VobSub` subtitle tracks while deduplicating prior `Redroom *` tracks) and `build_keep_ptx_rung_sidecar_targets()` (projecting part-specific `<RungStem>.<role>.srt` sidecars across all resolution rungs for `keep_ptx` items while omitting generic `Master.srt` so `subfix.bat` skips `ptX` folders).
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
  - Extracted [`Dev/redroom/core/library_scanner.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/library_scanner.py) (`344 LOC < 350 LOC`) using `os.scandir()` with cached `DirEntry.is_dir(follow_symlinks=False)` / `DirEntry.is_file(follow_symlinks=False)` / `DirEntry.stat(follow_symlinks=False)` (11,350× faster over SMB/rclone mounts `V:\Media`, `W:\Media`, `X:\Media`, `Z:\Media`), skipping non-video trees (`Music`, `Photos`, `Audiobooks`, `Podcasts`, `Books`, `Comics`, `Games`, `Software`, `$RECYCLE.BIN`, `System Volume Information`) and traversing video category roots deterministically in priority FIFO order (`MAX_DEPTH = 4`).
  - Added Housekeeping `.mkv` streaming rung recognition (`(144p).mkv`–`(2160p).mkv`) alongside `(Original).mkv` so companion rungs are grouped under `companion_transcodes` (`rungs_count`) instead of duplicated as 7 separate masters, preserving `single_master_in_folder = True` so `Master.srt` / `Translation.srt` sidecars attach cleanly.
  - Added flat TV show folder year parsing (`Show (Year)\Episode` alongside `Show (Year)\Season XX\Episode`) so titles like `V:\Media\TV Shows\Death Note (2006)\Death Note - S01E35 - Malice` extract `title="Death Note"`, `year=2006`.
- **Config Temp-Path Self-Healing, Unittest Save Guard & Unified Library Catalog Slice (`core/config_self_heal.py`, `web/library_catalog.py` — `T3`, `T4`)**:
  - Created [`Dev/redroom/core/config_self_heal.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/config_self_heal.py) (`166 LOC < 250 LOC`) to auto-heal poisoned `Temp\tmp*` or `redroom_unittest*` paths in `scratch_dir`, `cache_dir`, and `log_dir` during `RedroomConfig.load()`, and guard `RedroomConfig.save()` so unit tests never overwrite `~/.mkv-episode-matcher/config.json`.
  - Created [`Dev/redroom/web/library_catalog.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/library_catalog.py) (`223 LOC < 250 LOC`) supporting `GET /api/v1/library?root=...` drive-root filtering, aligned sort keys (`name`/`title`, `category`, `source`, `size`, `status`, `date`), `rungs_count`, `companion_transcodes`, and `configured_roots` metadata.
- **ShadowLibrary (`Standard 09` / `Standard 17`) Full Web Dashboard & Mobile PWA Shell Parity (`web/static/shell-parity.css`, `web/static/shell-parity.js`, `web/static/library-parity.js`, `web/static/index.html` — `T5`–`T9`)**:
  - Created [`Dev/redroom/web/static/shell-parity.css`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/static/shell-parity.css) (`369 LOC < 380 LOC`), [`Dev/redroom/web/static/shell-parity.js`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/static/shell-parity.js) (`343 LOC < 380 LOC`), and [`Dev/redroom/web/static/library-parity.js`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/static/library-parity.js) (`345 LOC < 350 LOC`).
  - Implemented locked `100dvh` flex application shell (`overflow: hidden`) with internal `.rr-main` scroll container, single canonical docked resizable bottom terminal (`#terminal-drawer` with `S/M/L` `25%/40%/60%` height presets, double-click handle reset to `M`, `ResizeObserver` bottom auto-scroll latch, collapsible `⚙ Filters` bar, and split `⏹ Stop Current` / `⏹ Stop All`), mobile bottom navigation bar (`.rr-bottom-nav` at `<= 820px` width or `<= 480px` height), `Ctrl+B` sidebar toggle, `#tab-badge-library` live counter, `Vault Drives ▾` capacity bars + `DrivesTableModal` (`#drives-table-dialog`), slim `56px` `.rr-topbar` with active-tab breadcrumb + inline `Density`/`Theme` selectors + confirmed `Stop All`, global Standard 09 §5.6 2-line `StyledTooltip` (`250ms` delay, `#27272a` surface), `#lib-filter-root` + `Flat`/`Grouped` library toggle + Transcode Rung / Subtitle Sidecar badges + `@container (width < 600px)` responsive card rows, and live Sister-App Coexistence peer pills (`HOUSEKEEPING :5178`, `SHADOWLIBRARY :5179`, `GREENROOM :8420`, `.hklock` counter, `Auto-Align`, `↻ Probe Peers`).

### Changed
- **Decoupled Library Index Pass Deadlines, Unconditional Startup Hydration & `schemaVersion: 2` Suite Manifests (`core/library_index.py`, `web/orchestrator.py`, `Dev/suite.manifest.json`, `Dev/mother.manifest.json` — `T1`, `T4`, `T9`)**:
  - Trimmed [`Dev/redroom/core/library_index.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/library_index.py) to `363 LOC < 380 LOC` with decoupled Pass 1 (`discovery_deadline`) and Pass 2 (`scan_deadline`) budgets so discovered media folders are always scanned and persisted into `library_master_cache.json`.
  - Updated `_async_initial_hydration()` in [`Dev/redroom/web/orchestrator.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/orchestrator.py) to unconditionally hydrate and refresh `library_index` on startup even when `.staging` has `0` items.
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
  - Created [`Dev/redroom/core/coexistence.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/coexistence.py) (`365 LOC < 400 LOC`) implementing `.redroom_<pid>.hklock` acquisition and foreign `.housekeeping_<pid>.hklock` deferral during promotion (`T5`), sister temporary/metadata exclusion (`is_sister_temp_or_meta_file`: `.hk_tmp*`, `.sl_tmp*`, `.mkv.hash`, `.hklock`, `.coexistence.json` — `T6`), and bidirectional `<File>.mkv.hash` $\leftrightarrow$ `IntegrityLedger` CRC32 sharing (`T7`).
  - Added `GET /api/v1/coexistence/status`, `POST /api/v1/coexistence/apply-recommendations`, `POST /api/v1/system/doctor/run` (with `sister_coexistence` check), `<MediaLibraryRoot>\.coexistence.json` publishing, `#rr-coexistence-banner` 1-click preset alignment, and `#set-write-hash-sidecars` + `#set-auto-align-sisters` settings (`T8`).

### Changed
- **Multi-Depth `<Edition>` Library Indexing, Clean `Keep Both` Sidecars & `Replace` Subfolder Pruning (`core/library_index.py`, `core/integrity.py` — `T3`, `T4`)**:
  - Updated `LibraryMasterIndex._parse_mkv_master()` to index both `<Edition>` subfolder layouts and legacy flat Movie/Episode folders, inferring `edition_tag` from the `<Edition>` folder name when absent from filename braces and matching unprefixed sidecar `.srt` files when a single `.mkv` resides in its `<Edition>` directory.
  - Updated `transactional_promote_item()` so `keep_both` preserves clean unprefixed sidecars (`Master.srt`, `Regular.srt`) inside each `<Edition>` folder, and `replace` purges the superseded `.mkv`, companion `.mp4`, `.srt`, and `.mkv.hash` files and prunes empty old `<Edition>` directories.
- **4-Doc Manual Shelf & `mother.manifest.json` / `suite.manifest.json` Synchronization (`Dev/docs/`, `Dev/mother.manifest.json`, `Dev/suite.manifest.json`, `README.md`)**:
  - Synchronized `Dev/mother.manifest.json` and `Dev/suite.manifest.json` to `1.0.0-rc.20` with dual `camelCase` + `snake_case` keys and `"open": ["Redroom.exe", "--tray-only"]`.
  - Authored and updated the complete Standard 16 §3.5 4-Document Manual Shelf in `Dev\docs\` ([`ARCHITECTURE.md`](file:///D:/Projects/Personal/Redroom/Dev/docs/ARCHITECTURE.md), [`USER_GUIDE.md`](file:///D:/Projects/Personal/Redroom/Dev/docs/USER_GUIDE.md), [`OPERATIONS.md`](file:///D:/Projects/Personal/Redroom/Dev/docs/OPERATIONS.md), [`INTERFACES.md`](file:///D:/Projects/Personal/Redroom/Dev/docs/INTERFACES.md)), folded legacy `installer.md` into `Archive\docs-folded-20261104.7z`, and updated `Dev\scripts\build_installer.ps1` to generate `Releases\Latest\README.md` directly from `Dev\docs\USER_GUIDE.md`.

### Fixed
- **`"BR"` Parent Folder Noise Filter, Movie False-Compilation Split Guard, Stale `secondary_staged_dirs` Cleanup & Inline `EXTRA:*` Binding (`core/pipeline.py`, `web/orchestrator.py` — `T9`)**:
  - Added `BR|4K|UHD|HD|FHD|SD|Remux|Widescreen|Fullscreen` to `_NOISE_FOLDER_REGEX` and `_GENERIC_STEM_REGEX` so rips inside a `BR\` parent folder never search TMDB TV as `"BR"`.
  - Guarded `is_compilation` with `and not match_result.is_movie and not match_result.extra_category`, purged stale `item.secondary_staged_dirs` on `restage_item()` when `not new_match.is_compilation`, and added inline `EXTRA:*` / `extra_*` handling inside `MediaPipeline.process_file()`.
- **Split-Compilation Self-Heal Corruption Guard & Fast Promotion Verification (`core/integrity.py`, `web/orchestrator.py` — `T10`)**:
  - Restricted `can_self_heal_from_raw` to `is_primary_dir and len(staged_dirs) == 1` so split compilation segments (`secondary_staged_dirs`) are never overwritten by the full-disc raw source rip during promotion pre-flight checks.
  - Increased promotion buffer size to `16 MiB`, added fast-path EBML header + byte-size verification for local transfers `> 64 MiB`, and deferred `LibraryMasterIndex.refresh(force=True)` to run once per promotion batch.
- **249-Test Automated Regression Suite & Signed `v1.0.0-rc.20` Distribution Bundle (`tests/test_rc20_edition_subfolders_and_coexistence.py`, `scripts/build_installer.ps1`)**:
  - Added 6-test unit regression suite in [`Dev/tests/test_rc20_edition_subfolders_and_coexistence.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_rc20_edition_subfolders_and_coexistence.py) covering `T1`–`T10` (`249 / 249` total passing unit tests).

## [1.0.0-rc.19-hf.3] - 2026-11-03

### Fixed
- **Headless CLI Detached-Stream Crash Guard (`ui/cli.py`)**:
  - Added `_safe_echo()` and guarded `_cli_echo()` / `_version_callback()` in [`Dev/redroom/ui/cli.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/ui/cli.py) against `OSError: [Errno 22] Invalid argument` (plus `ValueError` and `UnicodeEncodeError`) when `redroom stop` or other CLI subcommands are invoked detached by the launcher/installer without a valid console handle.
- **Windowed VobSub `.idx` Slicing & Timeout Prevention (`core/antigravity_bridge.py`)**:
  - Added `_slice_vobsub_idx_to_window()` and staged `.srt` fast-path reuse in `ocr_embedded_subtitle_stream()` in [`Dev/redroom/core/antigravity_bridge.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/antigravity_bridge.py), clamping single-call OCR windows to `15..600s` and filtering VobSub `.idx` `timestamp:` cues in-place to `[start_seconds, end_seconds]` before running `SubtitleEdit.exe /convert` (eliminating 180s full-disc OCR timeouts).
- **Locked-File Probe Guard in Disc Topology & Container Tools (`core/antigravity_bridge.py`)**:
  - Updated `inspect_disc_folder_topology()` and `inspect_container_and_chapters()` in [`Dev/redroom/core/antigravity_bridge.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/antigravity_bridge.py) to check `prober.is_file_locked(path)` before invoking `prober.probe(path)`, marking active MakeMKV/HandBrake rips with `"writing_in_progress": True` instead of triggering `mkvmerge.exe` exit code 2 (`open file error`) warnings.
- **Watcher Writer-Lock & Active-Write Log Throttling (`core/watcher.py`)**:
  - Added per-file `_locked_log_ts` and `_writing_log_ts` (`120s` interval) throttling in `RipDebounceHandler._debouncer_loop()` in [`Dev/redroom/core/watcher.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/watcher.py) so writer-lock and active-write states log to `redroom.log` immediately on first detection and at most once every 120 seconds thereafter while keeping live 5-second Web UI row status updates unthrottled.
- **243-Test Automated Regression Suite & Signed Hotfix 3 Distribution Bundle (`tests/test_rc19_hf3_prod_log_fixes.py`, `scripts/build_installer.ps1`)**:
  - Added 5-test unit regression suite in [`Dev/tests/test_rc19_hf3_prod_log_fixes.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_rc19_hf3_prod_log_fixes.py) covering `v1.0.0-rc.19-hf.3` version lockstep, detached CLI `OSError(22)` suppression, windowed VobSub `.idx` cue slicing, locked-file probe skipping, and watcher writer-lock log throttling (`243 / 243` total passing unit tests, `85 / 85` `test_rc*.py`).
  - Authenticode-signed `Builds\v1.0.0-rc.19-hf.3\Redroom.exe` and `Installers\Redroom-Setup-v1.0.0-rc.19-hf.3-win-x64.exe` (mirrored to `D:\Projects\Installers\`), and packaged `Releases\Latest\` + `Releases\v1.0.0-rc.19-hf.3.7z`.

## [1.0.0-rc.19-hf.2] - 2026-11-02

### Added
- **Smart Heavy-Load Auto-Deferral Engine (`web/parity.py`, `web/orchestrator.py`, `web/static/index.html`, `web/static/app.js`)**:
  - Added `detect_heavy_system_load()` and `evaluate_and_pop_due_jobs()` in [`Dev/redroom/web/parity.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/parity.py) to automatically detect heavy host activity without hardcoded process lists: (1) configurable Host CPU % threshold (`auto_defer_cpu_threshold`, default `65%`, attributing the top active process via `psutil`), (2) Win32 `SHQueryUserNotificationState` Fullscreen D3D Game / Presentation guard (`auto_defer_fullscreen`, default `True`), (3) Host RAM pressure ($\ge 90\%$), and (4) active Redroom pipeline / child media subprocess guard.
  - Due scheduled jobs are automatically held in `pending_deferred` state while the host is busy and automatically resume once system load clears.
  - Added the **Smart Load Guard** control bar (`#sched-load-guard-bar`: `#sched-auto-defer-chk`, `#sched-cpu-thresh`, `#sched-fullscreen-chk`, `#sched-load-summary`) in `#panel-schedules`.
- **5-Tier Spawned Task Priority Controls (`core/config.py`, `web/parity.py`, `web/orchestrator.py`, `web/static/index.html`, `web/static/app.js`)**:
  - Expanded Win32 subprocess priority tiers in [`Dev/redroom/core/config.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/core/config.py) to all 5 tiers: `High`, `Above Normal`, `Normal`, `Below Normal (Background)`, and `Low / Idle` (`IDLE_PRIORITY_CLASS = 0x00000040`).
  - Added per-schedule **Task Priority** dropdowns (`rr-sched-priority`, default `Below Normal`) on every row in `#panel-schedules` backed by thread-local scoped priority overrides (`set_scoped_priority_override()` / `get_effective_process_priority()`).
  - Updated the Dashboard toolbar selector (`#cfg-priority`, relabeled to `"Task Priority:"`) and added `#set-process-priority` in **Settings & Tools** (`#advanced-settings-form`).

### Fixed
- **Dynamic Schedule Titles & Descriptions (`web/parity.py`, `web/static/index.html`, `web/static/app.js`)**:
  - Replaced hardcoded `"Nightly"` / `"Weekly"` / `"Daily"` job title prefixes and `"overnight"` phrasing with pure cadence prefixes (`Daily`, `Weekly`, `Periodic`) and dynamic schedule descriptions via `SCHEDULE_JOB_TEMPLATES` and `_sync_job_dynamic_metadata()` in [`Dev/redroom/web/parity.py`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/parity.py).
  - Fixed `renderSchedules()` in [`Dev/redroom/web/static/app.js`](file:///D:/Projects/Personal/Redroom/Dev/redroom/web/static/app.js) to bind `#sched-status-pill` so live deferral and auto-deferral states update accurately in the UI.
- **238-Test Automated Regression Suite & Signed Hotfix 2 Distribution Bundle (`tests/test_rc19_hf2_schedules_autodefer_and_priority.py`, `scripts/build_installer.ps1`)**:
  - Added 4-test unit regression suite in [`Dev/tests/test_rc19_hf2_schedules_autodefer_and_priority.py`](file:///D:/Projects/Personal/Redroom/Dev/tests/test_rc19_hf2_schedules_autodefer_and_priority.py) verifying pure cadence prefix updates, smart heavy-load deferral and resumption, 5-tier Win32 task priorities, and `v1.0.0-rc.19-hf.2` version lockstep (`238 / 238` total passing unit tests, `80/80` `test_rc*.py`).
  - Authenticode-signed `Builds\v1.0.0-rc.19-hf.2\Redroom.exe` and `Installers\Redroom-Setup-v1.0.0-rc.19-hf.2-win-x64.exe` (mirrored to `D:\Projects\Installers\`), and packaged `Releases\Latest\` + `Releases\v1.0.0-rc.19-hf.2.7z`.

## [1.0.0-rc.19-hf.1] - 2026-11-02

### Fixed
- **MediaWatcher Multi-Thread Debouncer Progress Decoupling (`core/watcher.py`)**:
  - Decoupled `RedroomWatcherTimer` background debouncing thread from the global primary progress callback in [`Dev/redroom/core/watcher.py`](Dev/redroom/core/watcher.py). Candidate files awaiting writer stability (HandBrake/MakeMKV closed handle check) now update row-level UI status exclusively via `_emit_status()` (`⏳ Stabilizing (Ns)`), eliminating global progress bar jumping and backward percentage reversals caused by 5-second countdown sweeps.
- **AI Consultation Multi-Track Channel Isolation (`web/orchestrator.py`)**:
  - Isolated `_run_consult_worker` progress dispatches in [`Dev/redroom/web/orchestrator.py`](Dev/redroom/web/orchestrator.py) to dedicated channel `"solver"`, preventing background AI evaluation progress from clobbering active media ripping, OCR, and container parsing on channel `"pipeline"`.
  - Guaranteed clean channel deactivation in consultation `finally` blocks without premature pipeline resets.
- **Orchestrator Multi-Thread Monotonic Tracking & Watcher Batch Scoping (`web/orchestrator.py`)**:
  - Enforced monotonic non-decreasing progress in `_set_track_progress()` for identical `batch_label` scopes (`track.pct = max(track.pct, new_pct)`), preventing visual twitching and regressions during rapid concurrent worker callbacks.
  - Dynamically bound `is_pipeline_active` to `self.scan_running or any(ent.state == "processing" for ent in self.queue_entries.values())` so Watcher media rips keep channel `"pipeline"` active until all processing finishes.
  - Enhanced `_on_watcher_progress()` to parse the active source filename from `[Watcher] <file>: <msg>` and format explicit contextual batch badges (`Auto Watcher: <filename>`).
- **234-Test Automated Regression Suite & Signed Hotfix Distribution Bundle (`tests/test_rc19_hf1_watcher_progress_isolation.py`, `scripts/build_installer.ps1`)**:
  - Added 5-test unit regression suite in [`Dev/tests/test_rc19_hf1_watcher_progress_isolation.py`](Dev/tests/test_rc19_hf1_watcher_progress_isolation.py) covering version lockstep across 9 manifests and client files, debouncer progress callback elimination, active watcher progress parsing and scoping, monotonic tracking enforcement, and AI consultation channel isolation (`234 / 234` total unit tests passing).
  - Authenticode-signed `Builds\v1.0.0-rc.19-hf.1\Redroom.exe` and `Installers\Redroom-Setup-v1.0.0-rc.19-hf.1-win-x64.exe` (mirrored to `D:\Projects\Installers\`), and packaged `Releases\Latest\` + `Releases\v1.0.0-rc.19-hf.1.7z`.

## [1.0.0-rc.19] - 2026-11-02

### Added
- **Multi-Track Isolated Progress Engine & Dedicated File Promotion Transfer Strip (`web/orchestrator.py`, `web/static/index.html`, `web/static/app.js`, `web/static/styles.css`)**:
  - Partitioned monolithic progress reporting into dedicated independent channels (`"pipeline"`, `"promotion"`, `"solver"`) via `@dataclass ProgressTrack` and `_set_track_progress()` in [`Dev/redroom/web/orchestrator.py`](Dev/redroom/web/orchestrator.py), serializing individual track dictionaries into SSE `progress` events.
  - Added a dedicated secondary transfer strip (`#promo-progress-strip`, `.rr-promo-strip`, `#promo-bar-wrap`, `#promo-fill`) below the primary pipeline bar with emerald-to-cyan gradient styling, rendering live copy speeds (`• 8.2 MB/s`) and batch summaries without conflicting with pipeline OCR or AI solver scanning.
  - Eliminated the progress bar race condition and backward progress reversals when concurrent background file promotions run alongside media rips or OCR tasks.
- **Unified Media Library Ingestion & Update Progress Bar (`core/library_index.py`, `web/orchestrator.py`, `web/static/index.html`, `web/static/app.js`, `web/static/styles.css`)**:
  - Added `progress_callback: Optional[Callable[[str, float], None]]` parameter to `LibraryMasterIndex.refresh()` in [`Dev/redroom/core/library_index.py`](Dev/redroom/core/library_index.py), publishing live drive-by-drive leaf scan status and percentages.
  - Added `library_progress` SSE event channel in [`Dev/redroom/web/orchestrator.py`](Dev/redroom/web/orchestrator.py) during `GET /api/v1/library?refresh=1`.
  - Added `#lib-progress-container` to Tab 3 (`panel-library`) in [`Dev/redroom/web/static/index.html`](Dev/redroom/web/static/index.html) featuring `#lib-progress-label`, `#lib-progress-pct`, and `#lib-progress-bar` with animated glassmorphic shimmer (`rrShimmer`) and rotating refresh icon (`rrSpin`) on `#lib-refresh-btn.is-loading`.
- **229-Test Automated Regression Suite & Signed 6-File Distribution Bundle (`tests/test_rc19_multitrack_library_progress_and_process_termination.py`, `scripts/build_installer.ps1`)**:
  - Added 6-test unit regression suite in [`Dev/tests/test_rc19_multitrack_library_progress_and_process_termination.py`](Dev/tests/test_rc19_multitrack_library_progress_and_process_termination.py) covering Win32 window termination, browser process detection, port 5180 verification, orchestrator progress isolation, and library progress callbacks (`229 / 229` total unit tests passing).
  - Authenticode-signed `Builds\v1.0.0-rc.19\Redroom.exe` and `Installers\Redroom-Setup-v1.0.0-rc.19-win-x64.exe` (mirrored to `D:\Projects\Installers\`), and packaged `Releases\Latest\` + `Releases\v1.0.0-rc.19.7z`.

### Fixed
- **Clean Installer Process Termination & Chromeless Window Close (`installer/Program.cs`, `web/static/app.js`)**:
  - Fixed orphaned UI windows remaining open on install/upgrade by implementing `CloseRunningRedroomWindows()` via Win32 `EnumWindows` and `PostMessage(WM_CLOSE)`, closing any windows titled `"Redroom — Autonomous Media Processing Engine"` or starting with `"Redroom"`.
  - Added `FindDedicatedBrowserProcessIds()` in [`Dev/installer/Program.cs`](Dev/installer/Program.cs) to terminate chromeless `--app=*5180*` and `--app=*redroom*` browser host processes (`msedge.exe`, `chrome.exe`).
  - Added `EnsurePortReleased()` to probe TCP port 5180 with `TcpClient` and force-terminate lingering port owners before extraction.
  - Added `window.close()` handler in [`Dev/redroom/web/static/app.js`](Dev/redroom/web/static/app.js) on daemon `shutdown` SSE event so Edge/Chrome `--app=` windows immediately close the moment shutdown begins.

## [1.0.0-rc.18] - 2026-11-02

### Added
- **Unified "Library" Explorer Engine with Chunking, Caching & Source Filter Pills (`core/library_index.py`, `web/orchestrator.py`, `web/server.py`, `web/media.py`, `web/static/index.html`, `web/static/app.js`, `web/static/styles.css`)**:
  - Upgraded the third navigation tab from `"Promoted Library"` to a unified **`"Library"`** explorer (`GET /api/v1/library` and `POST /api/v1/library/verify`) that merges both Redroom-promoted items in `Processed` (`🛡️ Promoted`) and all existing media files across configured `media_libraries` (`📁 Library File`) with server-side pagination (`page`, `limit`, `total`, `total_pages`), instant `<10ms` in-memory cache hydration (`LibraryMasterIndex.load_from_cache_or_refresh()` + 60-second `_unified_library_cache`), 250ms debounced search, category & source filter pills (`All Files` / `Promoted by Redroom` / `External Library`), and CSS `content-visibility: auto; contain-intrinsic-size: auto none auto 48px;` row virtualization.
  - Extended [`web/media.py`](Dev/redroom/web/media.py) path containment (`is_path_within_allowed_roots()` and `resolve_media_target()`) to include `config.get_effective_media_libraries()` so external library MKVs support built-in browser streaming preview, VTT sidecar subtitle loading, and on-demand CRC32 verification.
- **Interactive Scheduler Cadence, Time Controls & 223-Test Regression Suite (`web/parity.py`, `web/orchestrator.py`, `web/static/app.js`, `web/static/styles.css`, `tests/test_rc18_library_scheduler_and_shutdown.py`)**:
  - Expanded `DEFAULT_SCHEDULE_JOBS`, `get_scheduler_status()`, and `update_schedule()` in [`web/parity.py`](Dev/redroom/web/parity.py) with editable `cadence_type` (`"daily"` / `"weekly"` / `"interval"`), `run_time` (`"HH:MM"` 24-hour time), `day_of_week` (`"Sun"`..`"Sat"`), `interval_hours` (`1`..`168`), and `run_if_missed` Catch-Up toggles, auto-computing human-readable `schedule` strings and `next_run_at` timestamps and broadcasting real-time `schedule_updated` SSE events.
  - Added 6-test regression suite in [`tests/test_rc18_library_scheduler_and_shutdown.py`](Dev/tests/test_rc18_library_scheduler_and_shutdown.py) (`223 / 223` total passing unit tests), Authenticode-signed `Builds\v1.0.0-rc.18\Redroom.exe` and `Installers\Redroom-Setup-v1.0.0-rc.18-win-x64.exe` (mirrored to `D:\Projects\Installers\`), and packaged `Releases\Latest\` + `Releases\v1.0.0-rc.18.7z`.

### Fixed
- **Graceful & Hard-Exit Daemon Shutdown with Active SSE Streams (`web/daemon.py`, `web/orchestrator.py`, `web/server.py`)**:
  - Fixed Uvicorn hanging indefinitely on shutdown when browser tabs held open `/api/v1/events` SSE streams by adding `self._is_shutting_down = threading.Event()` and broadcasting a `"shutdown"` SSE event in [`RedroomWebOrchestrator.shutdown_engine()`](Dev/redroom/web/orchestrator.py), polling `q.get()` with a `1.0s` timeout in [`server.py#api_events`](Dev/redroom/web/server.py) to exit immediately on shutdown, passing `timeout_graceful_shutdown=2` to `uvicorn.Config()`, and arming a `2.5s` hard-exit watchdog timer (`os._exit(0)`) in `_request_uvicorn_exit()`.
  - Updated [`stop_daemon()`](Dev/redroom/web/daemon.py) to sweep `psutil.process_iter` for any lingering `redroom.web.daemon` processes matching the target port even when the PID file is missing or already unlinked.
- **Installer Running-Instance Process Termination & PowerShell Quote Escaping (`installer/Program.cs`)**:
  - Fixed [`FindRunningDaemonProcessIds()`](Dev/installer/Program.cs) where nested `\"` inside `-Command "..."` caused PowerShell `ParserError` on upgrade by switching to UTF-16LE Base64 `-EncodedCommand` (`Get-CimInstance Win32_Process`), matching both `redroom.web.daemon` and `redroom.ui.cli` processes, and adding native .NET `Process.GetProcessesByName("Redroom")` tree termination (`Kill(entireProcessTree: true)`) in [`StopRunningDaemonIfPresent()`](Dev/installer/Program.cs) (while preserving 100% production `:5180` isolation under `APP_ISOLATED_TEST=1`).
- **Auto-Promote Idle on Launch & Re-Assertions (`web/orchestrator.py`)**:
  - Hooked `self._promote_verified_if_auto_enabled("Initial Hydration")` into the end of [`_async_initial_hydration()`](Dev/redroom/web/orchestrator.py) so verified staged items (`>= 90%`, zero unresolved collisions) promote automatically on startup when `auto_promote=True`.
  - Removed the `not prev_auto_promote` edge-trigger guard in [`update_config()`](Dev/redroom/web/orchestrator.py) and added a 30-second background `_auto_promote_sweeper_loop()` daemon thread so verified staged items never sit idle when Auto-Promote is enabled.

## [1.0.0-rc.17] - 2026-11-02

### Added
- **Scheduled Jobs Plain-English Descriptions, On-Read Auto-Migration & 217-Test Regression Suite (`web/parity.py`, `web/static/app.js`, `web/static/styles.css`, `tests/test_rc17_scheduler_and_dialogue_attribution.py`)**:
  - Defined `DEFAULT_SCHEDULE_JOBS` in [`web/parity.py`](Dev/redroom/web/parity.py) with descriptive plain-English `description` and explicit `interval_hours` (`24`, `168`, `24`) for `nightly_scan` (*Nightly Source Folder Scan & Stage*), `weekly_scratch_clean` (*Weekly Scratch & Orphan Cleanup*), and `daily_integrity_audit` (*Daily Library CRC32 Ledger Verification*), and added automatic on-read migration in `get_scheduler_status()` so existing `schedules.json` files self-populate missing descriptions and intervals on first read.
  - Added 5-test regression suite in [`tests/test_rc17_scheduler_and_dialogue_attribution.py`](Dev/tests/test_rc17_scheduler_and_dialogue_attribution.py) (`217 / 217` total passing unit tests), Authenticode-signed `Builds\v1.0.0-rc.17\Redroom.exe` and `Installers\Redroom-Setup-v1.0.0-rc.17-win-x64.exe` (mirrored to `D:\Projects\Installers\`), and packaged `Releases\Latest\` + `Releases\v1.0.0-rc.17.7z`.

### Fixed
- **Scheduled Jobs Array Index Titles (`"0"`, `"1"`, `"2"`), `"undefinedh"` Interval Display & Toggle Persistence (`web/static/app.js`, `web/parity.py`)**:
  - Fixed [`renderSchedules()`](Dev/redroom/web/static/app.js) to normalize `sched.jobs` whether represented as an Array or an Object, display `j.name || j.label || j.id` instead of array indices `"0"`, `"1"`, `"2"`, render `<p class="rr-job-desc rr-muted">` job descriptions, format schedule and interval metadata cleanly without `"undefinedh"`, and send `{ id: actualId, job_id: actualId, enabled: !j.enabled }` on toggle click; updated [`update_schedule()`](Dev/redroom/web/parity.py) to accept both `id` and `job_id`.
- **Progressive Dialogue Stage 1 Early-Exit Keyword Truncation, Triple Title-Hit Boosting & Contradictory `Diag: 90% (0/20 hits)` Evidence Pill (`core/matcher.py`)**:
  - Updated [`ProgressiveMatcher.match_episode()`](Dev/redroom/core/matcher.py) so early-exit matches in Stage 1 (`"opening"`) or Stage 2 (`"opening + middle"`) evaluate `dialogue_samples.get("all")` in memory to populate full-episode synopsis keyword counts (`8/20 hits`) rather than reporting `0/20` from a 90-second cold-open host intro.
  - Guarded `consensus_boost` (`+Consensus`) to require genuine synopsis corroboration (`raw_dialogue_score >= 0.45` or `keyword_hits >= 2`) and prevented `title_phrase_hit` (`* 1.15`) from double-multiplying when `unique_title_boosted` already floored `s_dialogue` to `0.90`.
  - Updated [`ConfidenceBreakdown.summary_str()`](Dev/redroom/core/matcher.py) and the `Dialogue Alignment` factor description to format spoken title matches transparently as `Diag: 90% (Title Hit, X/Y hits)` or `Diag: 90% (Spoken Title, 0/Y kw)`.

## [1.0.0-rc.16] - 2026-11-02

### Added
- **Native Signed `Redroom.exe` Windows Root Launcher (`launcher/Redroom.Launcher.csproj`, `launcher/Program.cs`, `scripts/build_installer.ps1`, `core/shortcuts.py`, `installer/Program.cs`, `tests/test_rc16_launcher_hydration_and_daemon.py`)**:
  - Created the native `net8.0-windows` single-file `WinExe` launcher ([`launcher/Program.cs`](Dev/launcher/Program.cs)) replacing `Launch.bat` at the deployed installation root per Dev Bible Standard 12 §3.1 (zero black CMD console flash on double-click via `pythonw.exe -m redroom.ui.cli open`, automatic `AttachConsole(-1)` and `python.exe` streaming when CLI flags are passed, `--no-browser` daemon startup support, and `--data-dir` / `--config` / `--log-dir` / `--dry-run` / `--tray-only` containment flags).
  - Updated [`scripts/build_installer.ps1`](Dev/scripts/build_installer.ps1) to compile and Authenticode-sign `Redroom.exe` directly into `Builds\v1.0.0-rc.16\Redroom.exe` as the sole root executable, updated [`core/shortcuts.py`](Dev/redroom/core/shortcuts.py) and [`installer/Program.cs`](Dev/installer/Program.cs) to point Start Menu, Desktop, and Windows Login Autostart entries to `Redroom.exe`, added `Launch.bat` removal to `CleanupLegacyRootClutter()` on upgrade, packaged `Installers\Redroom-Setup-v1.0.0-rc.16-win-x64.exe` (mirrored to `D:\Projects\Installers\`) and `Releases\Latest\` + `Releases\v1.0.0-rc.16.7z`, and verified `212 / 212` passing unit tests in [`tests/test_rc16_launcher_hydration_and_daemon.py`](Dev/tests/test_rc16_launcher_hydration_and_daemon.py).

### Changed
- **Instant Daemon Socket Binding (<2s) & Two-Phase Background Hydration (`web/orchestrator.py`, `core/pipeline.py`, `web/daemon.py`, `core/library_index.py`)**:
  - Decoupled [`RedroomWebOrchestrator.__init__()`](Dev/redroom/web/orchestrator.py) from synchronous multi-library disk scanning (`defer_initial_scan=True` in `run_foreground_server()`) so Uvicorn binds port `:5180` and responds to `/api/health` in `<1.5s`.
  - Added two-phase background hydration (`start_async_hydration()` / `_async_initial_hydration()` / `wait_for_hydration()`): Phase A loads local `.staged_meta.json` manifests via [`MediaPipeline.load_staged_items(check_library_index=False)`](Dev/redroom/core/pipeline.py) and broadcasts SSE `queue_update` immediately; Phase B runs [`LibraryMasterIndex.refresh()`](Dev/redroom/core/library_index.py) and updates Same-Edition/Cross-Edition collision badges asynchronously.
  - Optimized [`LibraryMasterIndex.refresh()`](Dev/redroom/core/library_index.py) to trust cached folder `entries` directly when `cached_item.get("mtime_ns") == folder_mtime_ns` without per-MKV `Path.exists()` syscalls, and added `root_timeout_seconds=5.0` per-root timeout guards with automatic cache fallback for offline/spun-down NAS drives (`X:\Media`, `Z:\Media`).

### Fixed
- **Timed-Out Child `pythonw.exe` Cleanup, Dead Browser Tab Suppression & Zombie Shutdown Exit (`web/daemon.py`)**:
  - Updated [`start_daemon()`](Dev/redroom/web/daemon.py) to purge stale portless zombie PIDs before spawning and to terminate timed-out child `proc` instances (`proc.kill()`) when the readiness loop expires.
  - Fixed [`open_desktop_window()`](Dev/redroom/web/daemon.py) to check `res.get("ok")` before calling `launch_browser_window()` so a dead browser tab is never opened when startup fails.
  - Added `os._exit(0)` in [`run_foreground_server()`](Dev/redroom/web/daemon.py)'s `finally:` block after `tray.stop()` and `safe_unlink(pid_file)` so hung non-daemon threads or blocked network I/O cannot leave `pythonw.exe` alive as a portless zombie.
- **Installer Daemon Process Discovery & Termination on Upgrade (`installer/Program.cs`)**:
  - Fixed [`StopRunningDaemonIfPresent()`](Dev/installer/Program.cs) and [`RestartDaemonAfterUpgrade()`](Dev/installer/Program.cs) to scan `%USERPROFILE%\.mkv-episode-matcher\cache` as well as `installDir\{data\cache,data,cache,.}` using glob `"redroom_web*.pid"`, send `POST /api/v1/system/shutdown`, invoke valid CLI subcommands (`-m redroom.ui.cli stop` and `serve --daemon`), resolve `C:\Python313\python.exe` and `PATH` Python fallbacks, and terminate surviving `redroom.web.daemon` process trees via `proc.Kill(entireProcessTree: true)`.

## [1.0.0-rc.15] - 2026-11-02

### Added
- **Sister-App UI/UX Shell & 12-Pillar Operational Parity (`web/parity.py`, `web/static/index.html`, `web/static/styles.css`, `web/static/app.js`, `mother.manifest.json`, `web/tray.py`, `tests/test_rc15_queue_parity_and_installer.py`)**:
  - Replaced the horizontal top tab strip and `#sister-strip` bar with a collapsible `220px` <-> `56px` left sidebar navigation rail (`#sidebar-rail`, `.is-sidebar-collapsed`, `[` toggle hotkey), pinned Drive Free-Space footer, and slim `48px` top header bar using the Darkroom Crimson (`#ef4444`) and Obsidian (`#090a0f`) palette.
  - Added [`mother.manifest.json`](Dev/mother.manifest.json), `--managed-by-mother` / `REDROOM_MANAGED_BY_MOTHER=1` single-tray suppression, and dynamic 32-bit BGRA `.ico` tray states (`Idle`, `Active`, `Error`) with `TaskbarCreated` recovery and toast notifications in [`web/tray.py`](Dev/redroom/web/tray.py).
  - Added [`ParityServiceManager`](Dev/redroom/web/parity.py) and `/api/v1/{doctor,scheduler/*,notifications/*,config/*,engine/*,staging/quarantine,backup/create,diagnostics/bundle}` endpoints for System Doctor checks, Scheduled Tasks with `RunIfMissed` and busy-pipeline deferral, `NtSuspendProcess`/`NtResumeProcess` child process freeze/resume (`⏸ Pause / ❄ Suspend`), `⏭ Queue Next` prioritization, 20-snapshot Configuration History (`Ctrl+S`) with YAML/JSON import/export, rotatable 5-generation `.staging` quarantine, state backup archives, and sanitized diagnostic bundles.
  - Added native HTML `<dialog closedby="any">` modals (`#omni-search-dialog`, `#hotkeys-dialog`) with keyboard shortcuts (`Ctrl+K`, `?`, `[`), sortable/bulk-select/CSV-JSON exportable tables (`📥 CSV/JSON`), and a dry-run preview modal.
- **WinForms Single-Surface Dark Setup Wizard & 6-File Release Bundle (`installer/InstallerWizardForm.cs`, `installer/Program.cs`, `installer/Redroom.Installer.csproj`, `scripts/build_installer.ps1`)**:
  - Upgraded [`Redroom.Installer`](Dev/installer/Program.cs) to a dual-mode `net8.0-windows` `WinExe` featuring a `650×544` dark WinForms Setup Wizard ([`InstallerWizardForm.cs`](Dev/installer/InstallerWizardForm.cs)) when launched interactively while preserving CLI automation flags (`--silent`, `--upgrade`, `--repair`, `--uninstall`) with `APP_ISOLATED_TEST=1` containment via `AttachConsole(-1)`.
  - Built and Authenticode-signed `Installers\Redroom-Setup-v1.0.0-rc.15-win-x64.exe` (mirrored to `D:\Projects\Installers\`), staged `Builds\v1.0.0-rc.15\`, packaged the 6-file distribution bundle in `Releases\Latest\`, `Releases\Latest.7z`, and `Releases\v1.0.0-rc.15.7z`, and verified `204 / 204` passing unit tests in [`tests/test_rc15_queue_parity_and_installer.py`](Dev/tests/test_rc15_queue_parity_and_installer.py).

### Changed
- **Dynamic Size-Proportional MKV Split Timeouts & Real-Time Progress (`core/splitter.py`)**:
  - Replaced the static `600s` `mkvmerge` timeout with [`LosslessSplitter.compute_split_timeout()`](Dev/redroom/core/splitter.py) (`max(900, int((file_bytes / (1024 ** 3)) * 180))`) and real-time `Progress: (\d{1,3})%` stdout streaming in `split_by_chapters()` and `split_by_timestamps()`.
- **Multi-Story TMDB Episode Unrolling & Title-Precedence Candidate Re-Binding (`core/pipeline.py`, `core/antigravity_bridge.py`, `web/orchestrator.py`)**:
  - Consolidated `_split_multi_story_title_parts()`, `_expand_multi_story_episodes()`, standalone-first ordering (`_order_standalone_before_compilations()`), and title-precedence candidate re-binding across `MediaPipeline`, `AntigravityBridge`, and `RedroomWebOrchestrator`.

### Fixed
- **Promotion Race Condition & Watcher Stabilization Queue Decoupling (`core/integrity.py`, `core/watcher.py`, `web/orchestrator.py`)**:
  - Changed [`promote_with_rollback()`](Dev/redroom/core/integrity.py) temporary filenames to `.redroom_tmp_{uuid.uuid4().hex[:8]}_{target.name}` and tracked all attempted parts for clean rollback on external/network storage (`X:\Media`).
  - Serialized [`_promote_staged_item_internal()`](Dev/redroom/web/orchestrator.py) with `self._promotion_lock`, preclaimed keys atomically under `self._lock`, and offloaded watcher auto-promotions onto `self._promotion_executor` (`max_workers=1`) with `wait_for_promotions()`.
  - Decoupled [`WatcherService._debouncer_loop`](Dev/redroom/core/watcher.py) from `pipeline.process_file()` via a dedicated `_pipeline_worker_loop` and `_ready_queue`, immediately emitting `⏳ Queued (Ready)` when files stabilize instead of trapping rows at `⏳ Stabilizing`.
- **Google Lens Batch OCR Retry & Per-Sheet Tesseract Fallback (`core/subtitle_ocr.py`, `core/subtitles.py`)**:
  - Added [`subtitle_ocr.py`](Dev/redroom/core/subtitle_ocr.py) (`ocr_lens_sheet_with_retry()`, `isolated_sheet_tesseract_fallback()`, `process_google_lens_sheet_batch()`) so transient Google Lens failures retry up to 2 times and fall back per-sheet to Tesseract without aborting multi-sheet VobSub/PGS OCR batches.

## [1.0.0-rc.14-nightly.1] - 2026-11-02

### Added
- **Multi-Story TMDB Combined Episode Unrolling (`pipeline.py`, `orchestrator.py`, `antigravity_bridge.py`, `tests/test_rc14_nightly1_fixes.py`)**:
  - Added [`_split_multi_story_title_parts()`](Dev/redroom/core/pipeline.py), [`_expand_multi_story_episodes()`](Dev/redroom/core/pipeline.py), and [`MediaPipeline.get_tv_season_episodes()`](Dev/redroom/core/pipeline.py) to automatically unroll slash/semicolon-delimited multi-story TMDB entries (both full cartoon seasons where $\ge 30\%$ of episodes contain `/` or `;` and 3+-part anthology premiere blocks like *Tales from the Crypt* S05E01 `"Death of Some Salesmen / As Ye Sow / Forever Ambergris"`) into sequential 1-based standalone episode candidates across initial scanning, candidate refreshes, Match Inspector overrides, and Tier 2/3/4 AI consultations (verified across `199 / 199` passing unit tests).
- **Sister-App Health, Status & Telemetry Endpoints (`web/server.py`, `web/auth.py`)**:
  - Added `/api/v1/health` (public unauthenticated liveness check), `/api/v1/status` (alias for `/api/v1/state`), and `/api/v1/telemetry` (aggregate operational counters) in [`web/server.py`](Dev/redroom/web/server.py) and [`web/auth.py`](Dev/redroom/web/auth.py).
- **Standard 03 §6 6-File Release Bundle Packaging (`scripts/build_installer.ps1`)**:
  - Enhanced [`scripts/build_installer.ps1`](Dev/scripts/build_installer.ps1) to generate `Installers\RELEASE_NOTES.md` alongside the Authenticode-signed single-EXE installer and build the self-contained 6-file end-user distribution bundle in `Releases\Latest\`, `Releases\Latest.7z`, and `Releases\v<Version>.7z` (`Redroom-Setup-v<Version>-win-x64.exe`, stripped end-user `README.md` & `FEATURES.md`, `RELEASE_NOTES.md`, `CHANGELOG.md`, `SHA256SUMS.txt`).

### Changed
- **Web Dashboard Text-Wrapping, Sticky Scroll Offset & Tooltips (`web/static/styles.css`, `web/static/app.js`)**:
  - Updated `.rr-subcell`, `.rr-conf-reason`, `.rr-cand-syn`, and `.rr-cand-meta` in [`styles.css`](Dev/redroom/web/static/styles.css) to wrap naturally across multiple lines instead of clipping (`white-space: normal`, `overflow-wrap: anywhere`), added `min-width: 0` across flex/grid containers, set `html { scroll-padding-block-start: 7.5rem; }` for sticky topbar/tabbar clearance, expanded `.rr-conf-reason` preview slices from `78` to `140` characters, and bound `.title` tooltips plus `"Auto-discovered (Default)"` placeholders to path inputs in [`app.js`](Dev/redroom/web/static/app.js).

### Fixed
- **Title-Precedence Candidate Re-Binding & Multi-Story Cross-Grafting Prevention (`pipeline.py`, `orchestrator.py`, `antigravity_bridge.py`)**:
  - Updated candidate re-binding in [`MediaPipeline.process_file()`](Dev/redroom/core/pipeline.py), [`RedroomWebOrchestrator._apply_ai_resolution_to_item()`](Dev/redroom/web/orchestrator.py), and [`AntigravityBridge._lookup_candidate_in_pool()`](Dev/redroom/core/antigravity_bridge.py) so Pass 1 checks explicit normalized episode title match (`c_clean_t == resp_clean_t`) before `matched_candidate` or `c_id == matched_id`, and updated `match_result.episode_title` fallback to prefer `best_ep_title` when `best_ep > 0`, preventing combined TMDB IDs (`179329`) from cross-grafting E01's title onto E02/E03 files (`TALES_FROM_THE_CRYPT_S5_D1-C1..C3.mkv`).
  - Hardened [`MediaPipeline.infer_disc_episode_index()`](Dev/redroom/core/pipeline.py) so shorthand disc prefixes (`_D1` before `-B1`/`-C1`) are parsed as `disc_num` rather than matching the bonus-track `-D1` pattern.
- **Two-Pass Standalone-First Queue Ordering & Covered-Episode Split Deduplication (`pipeline.py`, `watcher.py`)**:
  - Added [`_is_probable_compilation_file()`](Dev/redroom/core/pipeline.py), [`_order_standalone_before_compilations()`](Dev/redroom/core/pipeline.py), and [`MediaPipeline._get_covered_episodes()`](Dev/redroom/core/pipeline.py), ordering standalone episode tracks (`C1..Cn`) ahead of `B1` / `play_all` / large compilation files in both `scan_source()` and `watcher.py`.
  - Decoupled `redundant_playall` detection from `deep_scan` in [`MediaPipeline.process_file()`](Dev/redroom/core/pipeline.py) and filtered Step 8 compilation splitting against `_get_covered_episodes()` so already-covered episodes are never re-extracted or overwritten.
- **Fail-Closed Sandbox Containment & Temp/OCR Directory Isolation (`config.py`, `forensic_sandbox.py`, `subtitles.py`, `antigravity_bridge.py`)**:
  - Resolved import-time `_DEFAULT_DATA_HOME` binding in [`RedroomConfig.__post_init__()`](Dev/redroom/core/config.py) so `RedroomConfig(data_dir=...)` dynamically scopes `source_dir`, `staging_dir`, `processed_dir`, `scratch_dir`, `cache_dir`, `config_file`, `tmdb_cache_path`, `jobs_db_path`, and `log_dir` inside `data_dir`, added `split_multi_episode` bi-directional alias for `enable_auto_split`, and added install-root `data/config.json` fallback resolution.
  - Added [`ForensicSandboxSession.create_ocr_temp_dir()`](Dev/redroom/core/forensic_sandbox.py) (`rr_ocr_*` strictly inside `sandbox_root`) and scoped `TMP`/`TEMP`/`TMPDIR` environment variables inside sandbox/scratch directories across `forensic_sandbox.py`, `subtitles.py`, and `antigravity_bridge.py`.
- **Standard 12 §3 Workspace Hygiene & Installer Cleanup (`shortcuts.py`, `installer/Program.cs`)**:
  - Removed legacy `Dev\Run.bat`, `Dev\Open Redroom.bat`, `Dev\Manage Redroom Server.bat`, and `Dev\scripts\sync_subtitles.bat` duplicates, removed `Run.bat` fallback in [`shortcuts.py`](Dev/redroom/core/shortcuts.py), and updated [`installer/Program.cs`](Dev/installer/Program.cs) to purge legacy `tests\` folders on upgrade/uninstall and log daemon-stop exceptions in `StopRunningDaemonIfPresent()`.

## [1.0.0-rc.14] - 2026-11-02

### Added
- **Standard 12 §3 Clean Deployment Layout & Upgrade Migration (`Launch.bat`, `scripts\`, `scripts\interactive\`, `config.py`, `shortcuts.py`, `daemon.py`, `scripts/build_installer.ps1`, `installer/Program.cs`)**:
  - Created [`Launch.bat`](Launch.bat) as the sole root launcher in deployed `Builds\v<Version>\` and `Programs\Redroom\` installations, routing all application source code into `app\` (`app\redroom\`, `app\pyproject.toml`, `app\Redroom-Uninstall.exe`), operational non-pausing scripts into [`scripts\`](scripts) (`start-daemon.bat`, `stop-daemon.bat`, `status-check.bat`, `sync-subtitles.bat`), interactive human menus into [`scripts\interactive\`](scripts/interactive) (`manage-server.bat`, `inspect-status.bat`), runtime state into `data\`, logs into `logs\`, and pre-upgrade snapshots into `backup\`.
  - Updated [`RedroomConfig`](redroom/core/config.py) (`_resolve_install_or_repo_root()`), [`shortcuts.py`](redroom/core/shortcuts.py), and [`daemon.py`](redroom/web/daemon.py) to detect both the Standard 12 §3 `app\` deployment layout and the `Dev\` repository layout seamlessly, and updated `install_shortcuts()` and [`Redroom.Installer`](installer/Program.cs) to target `<InstallDir>\Launch.bat` and never place `.lnk` files in the installation root.
  - Upgraded [`Redroom.Installer`](installer/Program.cs) with `MigrateLegacyRootUserState()` and `CleanupLegacyRootClutter()` to automatically migrate legacy root `config.json`, `.env`, `promoted_integrity.json`, `cache\`, `.backups\`, and `.venv\` into `data\`, `backup\`, and `app\.venv\` while removing legacy root clutter (`Run.bat`, `Open Redroom.bat`, `Manage Redroom Server.bat`, root `Redroom-Uninstall.exe`, root `.lnk`, `redroom\`, `pyproject.toml`).
- **Multi-Library Duplicate Master Scanning, Auto-Promote Deferral & Multi-Edition Coexistence (`library_index.py`, `config.py`, `integrity.py`, `pipeline.py`, `orchestrator.py`, `server.py`, `static/index.html`, `static/app.js`)**:
  - Added [`LibraryMasterIndex`](redroom/core/library_index.py) and `media_libraries: List[str]` (`get_effective_media_libraries()`, `set_media_libraries()`) in [`RedroomConfig`](redroom/core/config.py) to scan `processed_dir` and any additional configured library roots (with directory-mtime caching) for existing Movie (`Movies\<Title (Year)>\*.mkv`) and TV Episode (`TV Shows\<Show (Year)>\Season XX\*SxxExx*.mkv`) masters, classifying staged items into `collision_type = "none" | "same_edition" | "cross_edition"` alongside discovered `existing_masters` (including companion `.mp4`/`.m4v` transcode paths and `.srt`/`.ass`/`.sub` sidecar paths).
  - Updated [`RedroomWebOrchestrator`](redroom/web/orchestrator.py) (`_is_eligible_for_auto_promote()`, `start_scan()`, `_on_watcher_promote()`, `promote_all_verified()`) to automatically defer `Auto-Promote` and batch `Promote Verified` whenever a staged item has an unresolved `"same_edition"` or `"cross_edition"` library master collision.
  - Enhanced [`transactional_promote_item()`](redroom/core/integrity.py), [`IntegrityLedger`](redroom/core/integrity.py), `promote_item()`, and `resolve_item_conflict()` (`POST /api/v1/items/{item_id}/resolve-conflict`) to support three explicit user resolutions:
    - **`Keep Both` (`keep_both`)**: Coexists side-by-side in the same canonical Movie/Season folder using edition-disambiguated filenames (`{edition-<Tag>}`) and edition-scoped subtitle sidecars without overwriting existing edition generic sidecars (`Master.srt`, `Regular.srt`).
    - **`Replace` (`replace`)**: Atomically promotes and CRC32-verifies the new `.mkv` and `.srt` suite first, then purges the superseded master `.mkv`, its companion `.mp4`/`.m4v` transcode(s), and its stale `.srt`/`.ass`/`.sub` sidecars while updating `promoted_integrity.json`.
    - **`Skip` (`skip`)**: Removes the item from `.staging` while leaving the raw source MKV rip 100% untouched.
- **Universal Emergency Kill-Switch (`🛑 Stop All`) & Safe `.staging` Purge (`🧹 Clear & Reload Staging`) (`orchestrator.py`, `server.py`, `static/index.html`, `static/app.js`)**:
  - Added `stop_all_activity()` (`POST /api/v1/engine/stop_all`) and top-bar **`🛑 Stop All`** (`#btn-stop-all`) to immediately set cancellation flags across `MediaPipeline` and `RedroomConfig`, stop `Auto Watcher`, terminate all active child media subprocesses (`ffmpeg`, `ffprobe`, `mkvmerge`, `mkvextract`, `SubtitleEdit`, `tesseract`), clear queued work, and broadcast a clean idle state.
  - Added `force_clear_staging()` (`POST /api/v1/staging/force_clear`) and queue-header **`🧹 Clear & Reload Staging`** (`#btn-force-clear-staging`) to stop active work, verify fail-closed that `staging_dir` is strictly inside `source_dir` (`staging_dir.name == ".staging"`), wipe all `.staging` folders/files, and reload an empty queue while leaving raw source MKV rips 100% preserved.

## [1.0.0-rc.13] - 2026-11-02

### Added
- **Off-List & Movie-to-TV AI Override + Match Inspector `🧠 AI Suggestion` Candidate Pinning (`pipeline.py`, `orchestrator.py`, `static/app.js`)**:
  - Added [`MediaPipeline._pin_ai_candidate_suggestion()`](redroom/core/pipeline.py) and updated `process_file()`, `_apply_ai_resolution_to_item()`, and `_run_consult_worker()` so high-confidence AI TV episode matches override false-positive Movie classifications (`is_movie = False`), resolve off-list `matched_id="Unknown"` episodes, and pin the top AI hypothesis at `candidates_ranked[0]` (`"ai_recommended": True`) with a `🧠 AI Suggestion` badge and `🧠 Match & Restage` button in the Match Inspector (`static/app.js`).

### Changed
- **Deterministic Release Staging & Fail-Closed Installer Payload Completeness Gates (`scripts/build_installer.ps1`, `installer/Program.cs`)**:
  - Updated [`scripts/build_installer.ps1`](scripts/build_installer.ps1) to self-stage clean release bundles from `Dev\` into `Builds\v<Version>\` and enforce a fail-closed completeness check (`>= 45` files including `redroom\__init__.py` and `pyproject.toml`), and updated [`Redroom.Installer`](installer/Program.cs) (`VerifyEmbeddedPayload` and `RunInstall`) to fail closed if `meta.FileCount <= 0` or `extractedFiles <= 0`.

### Fixed
- **Symmetric `B`/`C` MakeMKV Disc Track Indexing (`pipeline.py`, `antigravity_bridge.py`)**:
  - Updated [`MediaPipeline.infer_disc_episode_index()`](redroom/core/pipeline.py) and [`MediaPipeline.has_individual_disc_episode_siblings()`](redroom/core/pipeline.py) to symmetrically track `b_tracks_by_disc` and `c_tracks_by_disc` (with file-size tie-breaking when counts match), ensuring discs where `B1..Bn` are individual episodes and `C1` is the Play-All compilation (`TALES FROM THE CRYPT SEASON 6 DISC 1-B1..B3.mkv` + `DISC 1-C1.mkv`) index `B1..B3` as episodes `1..3` and `C1` as `-1` (Play-All) without penalizing episode sequence scores.
  - Updated the redundant Play-All guard in [`AntigravityBridge.consult()`](redroom/core/antigravity_bridge.py) to match `[\s_-][BbCc]\d+\b` symmetrically.
- **Explicit Season Movie-Fallback Guard & Full Season Candidate Preservation (`pipeline.py`)**:
  - Guarded `_call_match_movie()` in [`MediaPipeline.process_file()`](redroom/core/pipeline.py) so theatrical movies (`Tales from the Crypt (1972)`) cannot hijack and overwrite TV show matches when the source path carries an explicit `Season N` / `Sxx` tag (`s_match is not None`) and `tv_results` exist.
  - Preserved the full season `candidates` list alongside `match_result.candidates_ranked` when constructing `brief["candidates"]` for Antigravity consultation.
- **Tier 1 `matched_id="Unknown"` Escalation, Episode-Title Candidate Matching & `single_episode` Normalization (`antigravity_bridge.py`)**:
  - Added [`AntigravityBridge._normalize_resolution_type()`](redroom/core/antigravity_bridge.py) to normalize LLM resolution type variants (`"single_episode"`, `"episode"`, `"tv_episode"` $\rightarrow$ `"single"`; `"double_episode"` $\rightarrow$ `"multi_episode"`; `"featurette"` $\rightarrow$ `"extra_featurette"`; `"split"` $\rightarrow$ `"split_segments"`), preventing Tier 3 from unnecessarily escalating to Tier 4 when `resolution_type="single_episode"` is returned at `99%` confidence.
  - Enhanced [`AntigravityBridge._lookup_candidate_in_pool()`](redroom/core/antigravity_bridge.py) and `_evaluate_candidate_hit()` with `title_hint` matching (including slash/semicolon-delimited multi-story TMDB titles) and dynamic TMDB season lookup when `matched_id="Unknown"`, and hardened `_is_valid_topology_resolution()` so unverified `matched_id="Unknown"` results at Tier 1 escalate to Tier 2 instead of short-circuiting prematurely.

## [1.0.0-rc.12] - 2026-11-02

### Added
- **Hands-Free `auto_promote` Across All Verification Paths (`orchestrator.py`, `watcher.py`)**:
  - Added [`RedroomWebOrchestrator._promote_verified_if_auto_enabled()`](redroom/web/orchestrator.py) and wired it into `_run_consult_worker()` (`🤖 Consult AI` & `🔬 Tier 4 Uncapped`), `solve_folder_with_ai()` (`🧠 Solve Folder with AI` & `🔬 Tier 4 Deep Scan`), `manual_override_item()` (`🎯 Manual Override`), and `update_config()` (toggling `auto_promote` from `OFF` to `ON`).
  - Updated [`MediaWatcher`](redroom/core/watcher.py) and [`RipDebounceHandler`](redroom/core/watcher.py) to share `self.pipeline` and route watcher auto-promotions through `_promote_staged_item_internal` (`promote_callback`), keeping `queue_entries`, `staged_items`, `session_promoted_count`, and SSE broadcasts 100% synchronized.
- **Cross-File Split/Stitch Part Disambiguation & Recursive Promoted Deduplication (`antigravity_bridge.py`, `orchestrator.py`)**:
  - Extended `solve_folder()` prompt schema and resolution enrichment in [`antigravity_bridge.py`](redroom/core/antigravity_bridge.py) to support `"part_continuation"` and `"part_number"` across multi-file split tracks, and updated `_apply_ai_resolution_to_item()` to preserve `part_number >= 1` regardless of `resolution_type`.
  - Updated `solve_folder_with_ai()` in [`orchestrator.py`](redroom/web/orchestrator.py) to apply standalone track resolutions before `split_segments` Play-All compilations, added `_disambiguate_colliding_verified_parts()` to automatically assign sequential `pt1..ptN` numbers when sibling tracks resolve to the same episode without `part_number`, and updated `_collect_verified_or_promoted_episodes()` to scan `processed_dir / "TV Shows"` recursively via `rglob("*.mkv")`.

### Fixed
- **Full-Length Episode Titles & `[work-<uid>]` Staging De-Duplication (`pipeline.py`, `integrity.py`)**:
  - Updated [`MediaPipeline._resolve_staging_paths()`](redroom/core/pipeline.py) to budget `canonical_folder_path` and `canonical_stem` against `processed_dir` without double-counting `[work-<uid>]` suffixes on both the `.staging` subfolder and `.mkv` filename, and stopped appending `[work-<uid>]` to the `.mkv` filename inside `.staging` (the parent `.staging` subfolder already carries `[work-<uid>]` isolation), preserving 32+ character episode titles (`"People Who Live in Brass Hearses"`, `"Everything You Always Wanted to Know..."`) intact without premature truncation.
  - Updated [`transactional_promote_item()`](redroom/core/integrity.py) to prefer `item.canonical_folder_path` and `item.canonical_stem` when computing the final library destination path.
- **Episode Title Prefix Sanitization & Candidate/TMDB Fallback (`antigravity_bridge.py`, `pipeline.py`, `orchestrator.py`)**:
  - Added [`clean_ai_episode_title()`](redroom/core/antigravity_bridge.py) and [`RedroomWebOrchestrator._resolve_clean_episode_title()`](redroom/web/orchestrator.py) to strip redundant `<Show Title> - SxxExx - ` / `SxxExx - ` prefixes and show-name echoes returned by AI models, automatically falling back to matching `(season_number, episode_number)` entries in `candidates_ranked` or TMDB season metadata across `process_file()`, `_enrich_from_candidate()`, `solve_folder()`, `_apply_ai_resolution_to_item()`, `_execute_ai_split_segments()`, and `manual_override_item()`.
- **Forensic Tool Target Resolution, `--mode auto` CLI Caching, Match Inspector Target Filename & Watcher Thread Shutdown (`antigravity_bridge.py`, `orchestrator.py`, `watcher.py`, `daemon.py`, `static/app.js`)**:
  - Fixed `_resolve_target_mkv()` and `inspect_makemkv_and_disc_forensics()` in [`antigravity_bridge.py`](redroom/core/antigravity_bridge.py) so named `target_file` lookups and MakeMKV source tag inspections resolve against raw `source_path` first rather than truncated `.staging` paths, and updated `fetch_tmdb_episode_groups()` to return an actionable diagnostic message when a TMDB group ID has 0 episodes.
  - Added per-instance `self._cli_mode_auto_supported` caching in `_invoke_agy_cli()` to eliminate repeated `--mode auto is not available` retries and log noise.
  - Added `"target_filename"` to `_serialize_entry()` and rendered a **Target File Name** row directly beneath **Target Folder** in the Match Inspector (`static/app.js`), refreshed `entry.size_gb` in `_update_entry_status()`, resolved `source_path.resolve().parent` in `solve_folder_with_ai()`, replaced `time.sleep(5)` in `RipDebounceHandler._debouncer_loop()` with `self._stop_event.wait(5.0)` + `join()`, serialized `set_watcher()` transitions under `self._watcher_lock`, and extended `_delayed_open()` browser readiness polling in [`daemon.py`](redroom/web/daemon.py) to `20.0s`.
- **Upgrade-Safe Single-EXE Installer (`installer/Program.cs`, `installer/Redroom.Installer.csproj`)**:
  - Upgraded [`Redroom.Installer`](installer/Program.cs) (`<TreatWarningsAsErrors>true</TreatWarningsAsErrors>`) with automatic existing-installation discovery (Windows Registry `HKCU\...\Uninstall\Redroom` (suppressed under `APP_ISOLATED_TEST=1`) or fixed-drive `Programs\Redroom` installations), graceful pre-upgrade daemon stop and post-upgrade daemon restart, atomic pre-upgrade `.zip` snapshot backups in `<InstallDir>\.backups\` with automatic rollback on extraction failure, stale `__pycache__` bytecode purging, and strict preservation of existing user configs (`config.json`, `.env`, `promoted_integrity.json`, `data\`, `logs\`, `cache\`, `.venv\`).

### Security
- **Standard 15 §5 Logging & Crash Telemetry (`logger.py`, `config.py`)**:
  - Upgraded [`RedroomLogger`](redroom/core/logger.py) with a 50-line in-memory ring buffer (`get_recent_lines()`), `10 MB` rotating master log ceiling, Zero-PII crash bundle writer (`logs/crashes/crash_YYYYMMDD_HHMMSS_v<Version>.json`), and automatic `sys.excepthook` / `threading.excepthook` crash hooks.

## [1.0.0-nightly.20261101] - 2026-11-01

### Added
- **Auto-Escalated Pipeline AI Telemetry Forwarding (`pipeline.py`)**:
  - Wired `log_callback=self.log` when instantiating [`AntigravityBridge`](redroom/core/antigravity_bridge.py) inside [`MediaPipeline.__init__`](redroom/core/pipeline.py) so hands-free Auto Watcher and batch `Scan & Stage` AI disambiguations emit full `🧠 [AI Consult]`, `🚀 [AI Tier]`, `💬`, `⏳`, and `[AI Tier Result]` diagnostics to both persistent log files and the Web UI Real-Time Engine Log / Global Engine Terminal Drawer.
- **Full-Season Candidate Retention & Step 4 Candidate Re-Binding (`matcher.py`, `antigravity_bridge.py`, `pipeline.py`)**:
  - Expanded `candidates_ranked` retention in [`ProgressiveMatcher.match_episode()`](redroom/core/matcher.py) and Play-All candidate snapshots in [`MediaPipeline.process_file()`](redroom/core/pipeline.py) from `8` to `30` episodes, and expanded `max_cands` in [`AntigravityBridge.build_micro_prompt()`](redroom/core/antigravity_bridge.py) from `14` to `26` episodes (with adaptive synopsis budgets) so 13–26 episode TV seasons retain every episode in Tier 1 Micro-Briefs and the Match Inspector 1-Click Match panel.
  - Hardened Step 4 Antigravity re-binding in [`MediaPipeline.process_file()`](redroom/core/pipeline.py) to search both `candidates_ranked` and the full season `candidates` list across `id`, `SxxExx`, and `(season_number, episode_number)` aliases (plus direct `episode_number` + non-show `title` fallback when a match is resolved outside pre-ranked candidates).

### Fixed
- **Canonical Episode Title Path Budget & Graceful MAX_PATH Trimming (`config.py`, `pipeline.py`, `tests/test_audit_compliance.py`)**:
  - Raised default `max_path_limit` in [`RedroomConfig`](redroom/core/config.py) from `225` to `240` characters (safely preserving a 20-character margin under Windows `MAX_PATH = 260` for `.Translation.srt` / `.part` sidecars while retaining full 17–31 character episode titles on multi-level TV show folders).
  - Updated [`MediaPipeline._resolve_staging_paths()`](redroom/core/pipeline.py) to trim `episode_title` gracefully to the remaining path budget (`>= 6` chars) before omitting the episode title when `max_path_limit` is exceeded, fixed Tesseract 3.02/4/5 `<outputbase>.txt` invocation in [`extract_video_frames_for_vision`](redroom/core/antigravity_bridge.py) and [`ForensicSandboxSession.sandbox_inspect_image()`](redroom/core/forensic_sandbox.py) so Tesseract 3.02 reads OCR text cleanly inside scratch/sandbox directories instead of writing stray `stdout.txt` files into `cwd`, and added regression tests in [`tests/test_audit_compliance.py`](tests/test_audit_compliance.py).

## [1.0.0-rc.11] - 2026-11-01

### Added
- **Whisper Audio Window ASR & Fast Cached Folder Topology (`asr.py`, `antigravity_bridge.py`)**:
  - Implemented `_get_model()`, `transcribe_wav_window()`, and `transcribe_wav_file()` on [`LocalASREngine`](redroom/core/asr.py) with PyAV `metadata_errors`-immune `float32` PCM ndarray loading and automatic `CUDA -> CPU int8` fallback (`cublas64_12.dll` resilience), resolving the missing `_get_model` failure in `transcribe_audio_window()`.
  - Optimized `inspect_disc_folder_topology()` in [`antigravity_bridge.py`](redroom/core/antigravity_bridge.py) (`67.4s -> <0.1s` on multi-disc HDD folders) by reusing cached runtime and verification metadata from `folder_items` for verified `< 42m` episode siblings instead of re-spawning `mkvmerge -J` / `ffprobe` across every verified sibling file, and added `end_sec` + `end_hms` to `inspect_container_and_chapters()`.

### Fixed
- **Authenticated Loopback IPC Tool Bridge & Autonomous CLI `agy` Tool Execution (`forensic_sandbox.py`, `antigravity_bridge.py`, `config.py`)**:
  - Fixed the non-interactive `agy` CLI tool-execution lockout where standalone `agy` invocations lacked `--mode auto --dangerously-skip-permissions` and could not invoke Python investigative closures bound inside the Redroom daemon process.
  - Added [`ForensicLoopbackBridge`](redroom/core/forensic_sandbox.py) (`127.0.0.1:0` ephemeral `ThreadingHTTPServer` authenticated via a 256-bit `X-Redroom-Forensic-Token` header) plus a pre-seeded `run_forensic_tool.py` CLI bridge script inside `context/` and `work/` so standalone `agy` CLI agents call back directly into the live Redroom process (keeping `faster-whisper` warm in memory, streaming `🔧 [AI Tool (CLI)]` / `🛠️ [AI Tool]` telemetry to the Global Engine Terminal Drawer, and resetting the subprocess stall watchdog on active IPC calls).
  - Updated `resolve_forensic_tool_binary("python")` and `get_forensic_tool_registry()` in [`config.py`](redroom/core/config.py) to resolve console `python.exe` instead of windowless `pythonw.exe` (`stdout=None`) and added explicit `STARTUPINFO` (`SW_HIDE`) suppression in `run_cmd()`.
  - Enforced strict **Tier 3 vs. Tier 4 CLI Separation**: Tier 3 CLI (`sandbox_mode="tier3_readonly"`) runs a single autonomous pass with the **12 read-only investigative tools** and untruncated `CONTAINER_CHAPTERS.json` + `DISC_FOLDER_TOPOLOGY.json` context files on disk (`14,000`-char inline caps), while Tier 4 CLI (`sandbox_mode="tier4_full"`) exposes all **20 tools** (12 investigative + 8 sandbox CRUD/Python/pathed media binary tools) and runs an uncapped multi-pass target-seeking loop until `_meets_target(best_result)` is satisfied.
  - Upgraded `solve_folder()` standalone `agy` CLI execution to attach `ForensicLoopbackBridge`, `FOLDER_DOSSIER.json`, and per-item `CHAPTERS_*.json` files, persisted `extract_video_frames_for_vision` (with Tesseract OCR fallback) and `generate_visual_contact_sheet` `.jpg` artifacts in `sandbox/out/` for multimodal CLI vision inspection, and added live `💬` CLI stdout streaming + a **5-second `⏳` thinking heartbeat** in `_invoke_agy_cli()`.
- **Timestamp Schema Normalization, Strict `split_segments` Validation & Deduplicated Missing-Episode Extraction (`antigravity_bridge.py`, `orchestrator.py`, `splitter.py`, `static/app.js`)**:
  - Added `_parse_optional_ts_sec()`, `_extract_segment_bounds_sec()`, and `_normalize_segment_timestamps_dict()` accepting `start_timestamp` / `end_timestamp`, `start_hms` / `end_hms`, `start_sec` / `end_sec`, `start_seconds` / `end_seconds`, and `start` / `end` interchangeably (overriding Pydantic default `"00:00:00"` when `start_sec > 0`), hardened `_is_valid_topology_resolution()` to reject missing/inverted/zero-length/duplicate segment timestamps, and updated `_record_best()` in `consult()` so valid `_meets_target` resolutions strictly outrank malformed high-confidence responses.
  - Added `_collect_verified_or_promoted_episodes()` scanning both `staged_items` (`is_verified=True`) and `processed_dir / "TV Shows"` (surfacing already-promoted episodes as `is_promoted_anchor=True` anchors in `_build_folder_context_payload()`), and updated `_execute_ai_split_segments()` to skip extracting segments already verified in staging or already promoted in the destination library unless `force_split=True` (**`✂️ Run AI Split Solver`**), holding 100%-redundant Play-All compilations cleanly without duplicate extraction while extracting `>= 1` missing episode(s) cleanly.
  - Hardened keyframe snapping in [`LosslessSplitter.split_by_timestamps()`](redroom/core/splitter.py) so single-segment and mid-file deduplicated segment splits snap start and end subtitle timestamps strictly within bounded segment endpoints.
- **Smart Play-All Gap Detection, Direct Manual Tier 4 Jump & Test Isolation (`pipeline.py`, `orchestrator.py`, `tests/test_rc11_cli_tools_and_splits.py`)**:
  - Upgraded [`MediaPipeline.has_individual_disc_episode_siblings()`](redroom/core/pipeline.py) to require contiguous `C1..Cn` tracks starting at `C1` (catching missing `C1` or mid-disc gaps) plus full byte-coverage / expected-episode count verification before marking a `B1` Play-All compilation as redundant.
  - Updated `_run_consult_worker()` in [`orchestrator.py`](redroom/web/orchestrator.py) so manual Tier 4 invocations (`tier4_unleashed=True`) jump directly to `min_tier=4` (`Ladder=Tier 4->4`) without running Tiers 1–3 first, preserved `"Unsplit Play-All Compilation"` status badges when an unsplit Play-All holds below threshold, isolated `discover_agy_cli_binary()` from host profile leakage during unit/sandbox tests, and added [`tests/test_rc11_cli_tools_and_splits.py`](tests/test_rc11_cli_tools_and_splits.py).

## [1.0.0-rc.10] - 2026-11-01

### Added
- **Windowless Background Subprocess Execution & Live Process Telemetry (`config.py`, `orchestrator.py`)**:
  - Updated [`RedroomConfig.run_cmd()`](redroom/core/config.py) to apply `CREATE_NO_WINDOW` (`0x08000000`) by default on Windows across both standard and watchdog `Popen` execution paths so child tools (`agy`, `ffprobe`, `ffmpeg`, `mkvmerge`, `mkvextract`, `SubtitleEdit`, `chrome-lens-cli`, `tesseract`) never flash console windows when spawned by `pythonw.exe`.
  - Added active child PID/command tracking (`get_active_subprocesses()` and `_summarize_cmd_detail()`, masking `-p` prompt bodies as `<prompt N chars>`) surfaced via `queue.active_activity` and `progress.active_activity`.
- **Headless Standalone `agy` CLI (`1.4.12+`) Flag Order, Auto-Discovery, Spill-to-File Prompts & Unsubtitled Forensic Pre-Briefing (`antigravity_bridge.py`, `orchestrator.py`)**:
  - Added `%LOCALAPPDATA%\agy\bin\agy.exe` (and `agy.cmd`) to `AntigravityBridge.discover_agy_cli_binary()` so Windows installs auto-discover `agy` even when `%LOCALAPPDATA%\agy\bin` is absent from `PATH`.
  - Added [`AntigravityBridge._invoke_agy_cli()`](redroom/core/antigravity_bridge.py) replacing deprecated `"run", "--prompt"` calls across Tier 1, Tier 3, Tier 4, `solve_folder()`, and `consult_batch()` with `["agy", "--disable-slash-commands", "--output-format", "text", ..., "-p", prompt]` + `stdin=subprocess.DEVNULL`, automatically spilling prompts `> 18,000` characters to an ephemeral UTF-8 brief file in `scratch_dir` via `--add-dir` with guaranteed `finally:` cleanup.
  - Removed the `and srt_entries` gate blocking Tier 3 CLI escalation on unsubtitled clips, pre-attached container/chapter/disc topology, MakeMKV forensics, embedded subtitle OCR, and opening Whisper ASR excerpts into CLI Tier 3/4 briefs, wired live `has_cli_live` execution into `solve_folder()` (including Tier 4 `ForensicSandboxSession` context), and populated `backend_label` across all `test_connection()` return paths so `[AI Connection Test]` never logs `"None"`.
- **Unlocked AI Split / Tier 4 / Verified Re-Check Controls (`orchestrator.py`, `server.py`, `static/app.js`)**:
  - Removed `item.is_redundant_playall` button disabling on Match Inspector (`#insp-consult-btn`, `#insp-tier4-btn`), exposed `✂️ AI Split` and `🔬 Tier 4` buttons directly on `Play-All Held` queue rows, and exposed `🤖 Re-Check` (`force_recheck: true`) on already-verified queue rows and Inspector controls.
  - Added `force_recheck: bool = False` to `consult_item()` and `_run_consult_worker()` (`POST /api/v1/items/{id}/consult`), bypassing the 0-token `Self-Healed & Verified` short-circuit on manual re-checks (while preserving existing verified metadata if a forced re-check times out or returns `"Unknown"`) and bypassing redundant Play-All holds when `force_split` or `tier4_unleashed` is requested.

### Fixed
- **Auto Watcher UI Sync, Subprocess Abort-Flag Hygiene, Daemon Readiness & SSE Auto-Reconnect (`daemon.py`, `watcher.py`, `orchestrator.py`, `server.py`, `static/app.js`)**:
  - Increased `start_daemon()` health-probe readiness window from `10.0s` to `30.0s` while the daemon PID is alive so cold HDD `.staging` scans finish binding `:5180` before the chromeless desktop window opens.
  - Fixed a state-poisoning bug where disabling Auto Watcher (`MediaWatcher.stop()` / `set_watcher(False)`) left `RedroomConfig.abort_subprocesses = True` on the shared config instance, causing subsequent `run_cmd()` subprocess calls (`test_ai_connection`, media probes, AI CLI invocations) to short-circuit with `returncode = -2`.
  - Updated [`RedroomWebOrchestrator.set_watcher()`](redroom/web/orchestrator.py) to log explicit `👁️ [Auto Watcher] Enabled...` / `⏹️ [Auto Watcher] Disabled.` terminal events and updated `#watcher-toggle` in [`app.js`](redroom/web/static/app.js) to synchronize `state.queue.watcher_active` and `#footer-status` immediately on `POST /api/v1/watcher` response.
  - Updated SSE `/api/v1/events` (`api_events` in [`server.py`](redroom/web/server.py)) to include recent engine history (`include_logs=True, max_logs=200`) on connect/reconnect, compacted serialized `candidates_ranked` entries in `_serialize_entry()` (stripping bulky TMDB `crew` and `guest_stars` arrays), added `scheduleSSEReconnect()` + `mergeLogsFromServer()` deduplication, and added `startFallbackSyncLoop()` polling `/api/v1/state` whenever SSE is offline or an AI job/scan is active.
- **Resizable & High-Verbosity Engine Terminals (`antigravity_bridge.py`, `static/index.html`, `static/styles.css`, `static/app.js`, `tests/test_rc10_qol_and_cli_fixes.py`)**:
  - Added pointer-capture + keyboard (`ArrowUp`/`ArrowDown`) vertical resize handles (`#drawer-resize-handle`, `#inline-resize-handle`), `Compact` / `Tall` / `Max` height presets persisted in `localStorage`, live active-subprocess status pills (`#drawer-activity-pill`, `#inline-activity-pill`), and drawer log filtering/copy/clear controls.
  - Wrapped investigative AI tools in `_build_investigative_tools()` to emit `🛠️ [AI Tool]` step-by-step execution timing logs alongside consultation header banners and 15-second CLI reasoning heartbeats, and added [`tests/test_rc10_qol_and_cli_fixes.py`](tests/test_rc10_qol_and_cli_fixes.py).

## [1.0.0-rc.9] - 2026-11-01

### Added
- **Static Analysis, Resource Lifecycle & Watcher Hardening (`watcher.py`, `telemetry.py`, `media.py`, `daemon.py`, `forensic_sandbox.py`, `test_audit_compliance.py`)**:
  - Added deterministic CLI `RedroomLogger` handle cleanup (`ctx.call_on_close(_close_cli_configs)`, `RedroomConfig.__del__()`) and `atexit` `os.devnull` descriptor cleanup in `daemon.py` (`RES-001` resolved).
  - Upgraded `enforce_process_priority()` and `get_process_io_bytes()` in `config.py` to traverse descendant worker PIDs (`_iter_process_tree_pids`), ensuring post-spawn Win32 priority enforcement and disk I/O telemetry cover real worker processes spawned behind Windows `.venv\Scripts\python.exe` and wrapper shims.
  - Hardened `RipDebounceHandler._register_candidate()` to filter non-`.mkv` files strictly up front, refactored `_extract_unc_host()` in `telemetry.py` (`LOG-001` resolved), wrapped HTTP Range streaming file handles in `with open(...)` inside `media.py` (`RES-001` resolved), made `_has_reparse_or_symlink()` fail-closed (`return True`) on `OSError` in `forensic_sandbox.py` (`ERR-002` resolved), and added [`tests/test_audit_compliance.py`](tests/test_audit_compliance.py) (`163/163` tests passing, `0 P0`, `0 P1`).

### Security
- **Canonical 5-Folder Hierarchy Migration, PEP 621 Packaging & 4-Pillar Single-EXE Installer**:
  - Migrated the project container from the legacy flat layout into the strict 5-folder standard (`Archive\`, `Builds\`, `Dev\`, `Installers\`) with zero loose outer files (`scaffold_project.ps1 -AuditOnly` -> `Compliant: True`), capturing a pre-migration snapshot in `Archive\pre-5folder-migration-20261101.zip`.
  - Added [`pyproject.toml`](pyproject.toml) synchronized at `1.0.0-rc.9`, initialized `Dev\.venv`, staged portable release bundle `Builds\v1.0.0-rc.9\`, and updated all manifests (`redroom/__init__.py`, `index.html`, `app.js`, `sw.js`, `README.md`, `REDROOM_HELPER.md`) with portable relative Markdown links.
  - Added [`Redroom.Installer`](installer/Redroom.Installer.csproj) (`Program.cs`), [`scripts/build_installer.ps1`](scripts/build_installer.ps1), and [`docs/installer.md`](docs/installer.md) producing the self-contained, Authenticode code-signed, PII/PDB/path-free single-EXE Windows Setup & Uninstaller (`../Installers/Redroom-Setup-v1.0.0-rc.9-win-x64.exe`, retaining historical versioned `.exe` installers side-by-side in `Installers\`) with `--install-dir`, `--data-dir`, `--config`, `--log-dir`, `--dry-run`, `--silent`, `--verify`, and `--uninstall` (`--purge-data`).
- **Zero Hardcoded PII, Host Paths & Secrets (`config.py`, `shortcuts.py`, `daemon.py`, `media.py`, `tests/*`)**:
  - Replaced all hardcoded user/host paths (`%USERPROFILE%\...`, `<MediaRoot>\...`, `<ScratchRoot>\...`, `<InstallRoot>\...`) with portable dynamic factories (`Path.home()`, `%APPDATA%`, `%LOCALAPPDATA%`), changed `APP_USER_MODEL_ID` to `"Redroom.MediaEngine"`, removed the hardcoded `tmdb_api_key` literal from `RedroomConfig` (preserving existing keys in `config.json` on save and adding `.env` `TMDB_API_KEY` fallback alongside `os.environ["TMDB_API_KEY"]`), and cleaned stray `.gdoc` PII pointer files, cross-workspace `.lnk`, and stale unit-test `logs\` clutter.
- **Data Containment & Fail-Closed Isolation (`config.py`, `cli.py`, `daemon.py`, `gui.py`, `shortcuts.py`, `Run.bat`, `Open Redroom.bat`, `Manage Redroom Server.bat`)**:
  - Added global CLI flags (`--data-dir`, `--config`, `--log-dir`, `--tray-only`), environment variable support (`APP_ISOLATED_TEST`, `APP_HOME`, `DATA_DIR`, `LOG_DIR`, `CONFIG_FILE`, `REDROOM_DATA_DIR`, `REDROOM_CONFIG_FILE`, `REDROOM_LOG_DIR`, `REDROOM_TRAY_ONLY`), and `RedroomConfig.validate_data_containment()` which aborts immediately (fail-closed) before any `mkdir` or `save()` if a path escapes the allowed data root.
  - Guarded `ensure_windows_shortcuts()` and `install_windows_autostart()` against mutating Windows Start Menu / Startup folders during isolated unit tests, removed unconditional shortcut creation from `RedroomApp.__init__`, added port-isolated PID files (`redroom_web_<port>.pid`) and `--port` flags across `open`, `status`, `stop`, `restart`, `gui`, added `--dry-run` hooks to `stage`, `promote`, `watch`, and `serve` (plus `--clean` on `stage`), and updated all `.bat` launchers to prefer `%~dp0.venv\Scripts\python.exe` and forward CLI arguments.

## [1.0.0-rc.8] - 2026-10-31

### Added
- **Pre-Initialized Isolated Tier 4 Forensic Sandbox (`redroom.core.forensic_sandbox`, `antigravity_bridge.py`, `config.py`)**:
  - Added [`ForensicSandboxSession`](redroom/core/forensic_sandbox.py) which pre-initializes a dedicated, active-scratch-protected workspace (`scratch_dir\ai_forensic_sandbox_<item>_<pid>_<ts>\`) **before** any Tier 4 investigation starts (`consult` Tier 4 and `solve_folder(..., unleashed_tier4=True)`), seeding `work/`, `scripts/`, `out/`, `context/TOOL_REGISTRY.json`, `context/FOLDER_MANIFEST.json`, `context/BRIEF_SNAPSHOT.json`, `context/srts/`, and `README_SANDBOX.md`, and always tearing down cleanly in `finally:` (plus orphan recovery via `ai_forensic_sandbox_*` in `clean_scratch_and_orphans()`).
  - Granted the Tier 4 model full file create, read, modify, delete, multimodal image inspection, and Python analysis script execution freedom **strictly inside `sandbox_root`** via 8 bound sandbox & toolchain tools (`sandbox_list_files`, `sandbox_read_file`, `sandbox_write_file`, `sandbox_edit_file`, `sandbox_delete_path`, `sandbox_inspect_image`, `sandbox_run_python_script`, `run_registered_media_tool` — expanding Tier 4 to **20 custom tools**) plus SDK `BuiltinTools.CREATE_FILE` and `BuiltinTools.EDIT_FILE`.

### Fixed
- **Maintained & Pathed Media Toolchain Registry + Web UI Management (`config.py`, `forensic_sandbox.py`, `orchestrator.py`, `server.py`, `telemetry.py`, `static/*`)**:
  - Added a maintained, persisted pathed tool registry (`DEFAULT_FORENSIC_TOOL_SPECS` + `forensic_tool_paths` in `RedroomConfig`) covering built-in media/OCR tools (`ffmpeg`, `ffprobe`, `mkvmerge`, `mkvextract`, `mkvinfo`, `subtitle_edit`, `chrome_lens_cli`, `tesseract`, `mediainfo`, `python`) plus user-registered custom pathed media binaries, while hard-blocking OS shells, script interpreters, and in-place container mutators (`FORENSIC_TOOL_BLOCKLIST`: `cmd`, `powershell`, `pwsh`, `bash`, `wscript`, `cscript`, `mshta`, `rundll32`, `reg`, `mkvpropedit`, `del`, `rm`, etc.) with HTTP `400` validation errors.
  - `run_registered_media_tool(tool_name, args_json, timeout_seconds)` executes allowlisted pathed binaries strictly via `shell=False` with `cwd=sandbox_root/work`, resolving `@TARGET_MKV` and `@SIBLING:<filename.mkv>` strictly in read-only input slots while validating that all output flags/positional targets resolve inside `sandbox_root` (including `mkvextract tracks @TARGET_MKV 2:work/sub.srt` `TID:out_path` validation and blocking `-y`/`--inplace` overwrites outside `sandbox_root`).
  - Added the **🔬 Tier 4 Sandboxed Forensic Toolchain & Pathed Binaries** `<details>` disclosure in **Settings & Tools** (`index.html`, `styles.css`, `app.js`) displaying live resolution status, editable path overrides, auto-detect resets, and an accessible custom binary registration form (`aria-invalid` + `:user-invalid` validation bridge).

### Security
- **Triple-Layered Fail-Closed Sandbox Containment (`forensic_sandbox.py`, `antigravity_bridge.py`)**:
  - **Layer 1 (`resolve_sandbox_path`)**: Normalizes paths relative to `sandbox_root`, rejecting `..` traversal, Windows drive/UNC switches, symlinks/NTFS junctions pointing outside `sandbox_root`, and mutations of the internal runner harness directory (`.internal/`).
  - **Layer 2 (Unremovable CPython `sys.addaudithook`)**: Executes `sandbox_run_python_script` inside a dedicated child Python runner (`.internal/_sandbox_runner.py`) armed with a C-level `sys.addaudithook` that blocks `open` (write/append/create/truncate modes), `os.remove`, `os.unlink`, `os.rmdir`, `os.mkdir`, `os.rename`, `os.replace`, `os.link`, `os.symlink`, `os.chmod`, and `shutil` mutations anywhere outside `sandbox_root`, while blocking `subprocess.Popen`, `os.system`, `os.spawn*`, `os.exec*`, and `winreg` modifications inside model scripts.
  - **Layer 3 (Antigravity SDK Workspace, Harness Dir & Pre-Tool Hook Isolation)**: Configures `workspaces=[str(sandbox.sandbox_root)]`, `app_data_dir`, and `save_dir` inside the sandbox, keeps `run_command` strictly denied (`policy.deny("run_command")`), and attaches `@hooks.pre_tool_call_decide` (`build_sdk_pre_tool_hook`) inspecting every built-in `create_file`/`edit_file` target argument before execution so host files (`D:\Media\Rips`, `Z:\Media`, config, codebase) can never be created, modified, or deleted.

## [1.0.0-rc.7] - 2026-10-31

### Added
- **100% Non-Destructive 12-Tool Forensic Arsenal + Full Subagent Delegation (`antigravity_bridge.py`)**:
  - Kept `create_file`, `edit_file`, and `run_command` strictly denied (`policy.deny_all()` + explicit read-only allowlist) so raw `.mkv` rips and library paths can never be modified or deleted, while allowing `BuiltinTools.INVOKE_SUBAGENT` (`invoke_subagent`, `max_subagent_depth=3`) and `BuiltinTools.SEARCH_DIR` (`search_directory`).
  - Expanded `_build_investigative_tools(..., include_tier4_forensics=True)` from 9 to **12 non-destructive forensic tools**:
    - Upgraded `transcribe_audio_window(start_seconds, duration_seconds, target_file, audio_track_index=0)` to support `<= 300s` windows on Tier 4 and arbitrary secondary audio tracks (`0:a:{N}`), enabling transcription of **Director / Cast / Writer Audio Commentary** tracks where episode titles and production codes are frequently spoken aloud.
    - Added `generate_visual_contact_sheet(start_seconds, end_seconds, grid_cols=4, grid_rows=3, target_file="")`: extracts and tiles up to `5x4 = 20` timestamped frames across an arbitrary video span into a single composite JPEG in ephemeral scratch and returns `agy.types.Image` for visual scanning of fleeting title cards, slate numbers, copyright dates, and act breaks.
    - Added `inspect_makemkv_and_disc_forensics(target_file="")`: extracts deep `ffprobe` / Matroska / MakeMKV disc-authoring provenance (`_STATISTICS_TAGS`, Blu-ray `.mpls` playlist / `SOURCE_ID`, DVD VTS cell IDs, attachment fonts, track dispositions, exact byte sizes, and full chapter maps).
    - Added `ocr_embedded_subtitle_stream(subtitle_track_index=0, start_seconds=0, duration_seconds=900, target_file="")`: demuxes and extracts/OCRs any embedded subtitle stream (`SubRip`/`ASS`/`WebVTT` or bitmap `PGS`/`VobSub` via `SubtitleEdit`) into ephemeral scratch without mutating staged sidecars.
- **Optional Automatic Tier 4 Toggle + 1-Click Manual Tier 4 Deep Scans (`config.py`, `pipeline.py`, `orchestrator.py`, `server.py`, `cli.py`, `static/*`)**:
  - Added `enable_tier4_auto: bool = False` (OFF by default to conserve tokens), configurable via the quick Processing Options bar (`🔬 Auto Tier 4 (Uncapped)`), Settings (`#set-tier4-auto`), `AI Mode: Tier 4 Uncapped (Always)`, `POST /api/v1/config`, `REDROOM_TIER4_AUTO`, and `redroom stage --tier4-auto/--no-tier4-auto`.
  - When `enable_tier4_auto` is ON, `start_scan()` first runs Tiers 1–3 across batch items to lock in verified sibling anchors cheaply, then automatically runs holistic + per-holdout Uncapped Tier 4 strictly on remaining `< threshold` holdouts.
  - Added **1-Click Manual Tier 4 Controls** (active anytime even when `Auto Tier 4` is OFF, and skipping all already-verified `>= threshold` items so zero tokens are wasted):
    - Queue Header **`🔬 Tier 4 Deep Scan`** (`POST /api/v1/ai/solve-folder` with `{"tier4_unleashed": true}`).
    - Per-item **`🔬 Tier 4`** row button and Match Inspector **`🔬 Tier 4 Uncapped`** button (`POST /api/v1/items/{id}/consult` with `{"tier4_unleashed": true}`, automatically fast-skipping to `min_tier=4` if Tier 3 already ran on that unverified item).
  - Updated `#cancel-btn` visibility and `cancel_scan()` so in-flight manual Tier 4 item consultations or folder deep scans can be cancelled cleanly with 1 click.

### Fixed
- **Uncapped Tier 4 Execution & Persistent Multi-Turn Target-Seeking Loop (`redroom.core.antigravity_bridge`)**:
  - Added **Tier 4 (`gemini-2.5-pro` Uncapped Non-Destructive Deep Forensics)** omitting `budget_config` completely (`budget = None` — zero token, model-call, or tool-call caps) and removing wall-clock coroutine timeouts (`timeout_sec = None`), while remaining immediately interruptible within `0.5s` via `abort_subprocesses` (`⏹ Cancel`).
  - Attached `agy.types.CompactionConfig(token_threshold=80_000)` to Tier 4 `LocalAgentConfig` sessions so arbitrarily long multi-turn investigations automatically compact older context without overflowing the model window.
  - Replaced single-shot `agent.chat()` returns on Tier 4 (both per-item `_consult_via_sdk_tier(..., tier=4)` and holistic `solve_folder(..., unleashed_tier4=True)`) with a **persistent multi-turn `while True` target-seeking loop** inside `async with agy.Agent(...)`: tracks forensic tool telemetry (`used_tools` + `total_calls`) and challenges the agent with unused sensory tools whenever certainty is still `< target_confidence`, continuing until certainty meets or exceeds `target_confidence` (exiting early only if cancelled by the user or if all non-destructive forensic evidence is genuinely exhausted on a blank/corrupt clip with `0` new tool calls across `2` consecutive challenge passes).

## [1.0.0-rc.6] - 2026-10-31

### Added
- **Full Antigravity Runtime & CLI Discovery + Multi-Backend Auth (`redroom.core.antigravity_bridge`, `config`, `telemetry`, `server`, `static/*`)**:
  - Added `AntigravityBridge.discover_agy_cli_binary()` and `discover_runtime_environment()` detecting the installed `google-antigravity` Python SDK Go harness (`localharness.exe`), configured `antigravity_cli_path` / `ANTIGRAVITY_CLI_PATH`, standard Windows CLI `agy` install locations (`%APPDATA%\npm\agy.cmd`, `%LOCALAPPDATA%\Programs\antigravity-cli\agy.exe`, WinGet links, `%USERPROFILE%\.gemini\antigravity-cli\bin\agy.*`, `%USERPROFILE%\.local\bin\agy.exe`), and read-only subsession status while strictly excluding Electron/GUI binaries (`Antigravity.exe`, `antigravity-ide.cmd`, `language_server.exe`) so background probes never spawn desktop IDE windows.
  - Added `.env` and environment variable loading (`GEMINI_API_KEY`, `GOOGLE_API_KEY`, `ANTIGRAVITY_CLI_PATH`, `REDROOM_LOCAL_OPENAI_URL`, `REDROOM_LOCAL_MODEL`, `REDROOM_CONFIG_FILE`, `REDROOM_LOG_DIR`) with `utf-8-sig` BOM-safe parsing for Windows-edited `config.json` / `.env` files, plus all three sanctioned `google-antigravity` SDK backends (`LocalAgentConfig(api_key=...)`, zero-key `LocalOpenAIAgentConfig(base_url=...)`, and zero-key on-device `LiteRTAgentConfig(model_path=...)`), explicit unauthenticated warning telemetry (replacing silent `offline_heuristic` degradation), a clickable top-bar **AI Engine Status Pill**, and **`POST /api/v1/ai/test` (`🧪 Test AI Connection`)** in Settings.

### Changed
- **5-Topology Resolution Schema & Lossless Mid-File Split / Cross-File Stitch / Multi-Episode / Featurette Execution (`matcher.py`, `splitter.py`, `pipeline.py`, `integrity.py`, `orchestrator.py`)**:
  - Extended `MatchResult`, `DisambigSchema`, and `RedroomWebOrchestrator._apply_ai_resolution_to_item()` to execute all 5 physical disc topologies:
    1. `single` (`S01E05` or Movie)
    2. `multi_episode` (`Show (Year) - S01E01-E02 - Ep1 & Ep2`)
    3. `split_segments` (irregular mid-file `HH:MM:SS` boundaries split losslessly via `LosslessSplitter.split_compilation()` into distinct verified `[work-<uid>]` / `[work-<uid>_s2]` `StagedItem` queue entries with proportionally sliced & timestamp-shifted `.srt` sidecars)
    4. `part_continuation` (episodes split inconsistently across separate raw files—e.g. `Track1.mkv` = `S01E01` + `S01E02 pt1` and `Track2.mkv` = `S01E02 pt2`—automatically stitched via `LosslessSplitter.merge_mkv_parts()` (`mkvmerge -o ... part1 + part2`) and `merge_srt_parts()` into one complete, verified episode with reference-counted raw source cleanup on promotion)
    5. `extra_featurette` (`Featurettes`, `Behind The Scenes`, `Deleted Scenes`, `Interviews`, `Shorts`, `Trailers` routed cleanly into Plex/Jellyfin extras subdirectories without polluting Season folders)
- **1-Click Holistic Folder AI Solver (`POST /api/v1/ai/solve-folder`, `🧠 Solve Folder with AI`)**:
  - Analyzes all staged tracks in a folder together as a constraint-satisfaction problem (with both live Tier 3 Antigravity multi-turn research and a deterministic offline topology solver fallback), resolving out-of-order discs, irregular mid-file splits, cross-file `pt1 + pt2` stitches, and bonus featurettes in a single pass.

### Fixed
- **Unleashed Tier 2 & Tier 3 Multimodal + Full-Folder Sensory Toolset (9 Tools in `antigravity_bridge.py` & `tmdb.py`)**:
  - Expanded `inspect_subtitle_transcript` to `8,000` chars per call across all extracted sidecar `.srt` tracks (`Master.srt`, `Regular.srt`, `Auto.srt`, `Commentary.srt`, etc.), arbitrary `[start_sec, end_sec]` timestamp windows, and cross-file sibling inspection (`target_file`).
  - Fixed `fetch_tmdb_candidates` JSON truncation on 30+ episode seasons (`json.dumps` with progressive overview trimming guaranteeing 100% valid JSON) and added `TMDBClient.get_tv_episode_groups()` / `get_tv_episode_group_details()` + `fetch_tmdb_episode_groups(tmdb_id, group_id)` for **DVD Order / Production Order / Absolute Order** disc layouts.
  - Added `inspect_container_and_chapters(target_file)` (exact `mkvmerge -J` / `ffprobe` streams & chapter timestamps), `inspect_disc_folder_topology()` (full-folder track list, runtimes, chapters, current matches, and opening/ending dialogue previews across every file), `transcribe_audio_window(start_seconds, duration_seconds, target_file)` (`ffmpeg` + `faster-whisper` targeted audio slice ASR), and `extract_video_frames_for_vision(timestamps_csv, target_file)` (`ffmpeg` JPEG frame extraction returning `agy.types.Image.from_file(...)` attachments to `gemini-2.5-pro` for visual title-card/credits OCR).
  - Enabled Antigravity subagents (`enable_subagents=True, max_subagent_depth=2`), expanded Tier 3 budgets (`max_model_calls=20, max_tool_calls=24, max_total_tokens=90_000`), and enabled **`✂️ AI Split` / `Consult AI`** on non-redundant multi-episode compilations.

## [1.0.0-rc.5] - 2026-10-31

### Added
- **Transactional CRC32 Promotion Engine & Automatic Drop/Corruption Self-Healing (`redroom.core.integrity`, `pipeline`, `config`, `orchestrator`)**:
  - Replaced `MediaPipeline.promote_staged_item()`'s unverified `shutil.move()` with a two-phase transactional promotion engine (`transactional_promote_item()`) using `.redroom-<pid>.part` temporary staging files, explicit `flush()` + `os.fsync()` across cross-volume and SMB/NAS transfers, Matroska EBML header (`\x1a\x45\xdf\xa3`) + readable tail sector & `.srt` text integrity checks, and 4 MiB streaming **CRC32 (`zlib.crc32`)** checksum verification (`verify_promotions: bool = True`).
  - **Automatic Retry & Self-Healing**: Automatically detects mid-transfer network disconnects (`ConnectionResetError` / `WinError 59` / `WinError 64`), incomplete writes, corrupt headers, or silent bit-flip CRC32 mismatches, purges the bad `.part` file, retries up to 4 attempts with progressive backoff, and automatically escalates to the canonical raw rip (`item.source_path`) if a staged copy was truncated or damaged.
  - **Fail-Closed Atomic Commit & Rollback**: Only commits `.redroom-<pid>.part` -> final destination filenames (`os.replace`) and cleans `.staging` once every MKV and sidecar `.srt` in the bundle passes verification. If all retry attempts fail, rolls back any `.part` files and leaves `.staging` (`.staged_meta.json` + staged files) and raw `source_path` 100% intact.
  - **Clean Library CRC32 Ledger & On-Demand Verification (`IntegrityLedger`, `POST /api/v1/history/verify`)**: Records verified CRC32 checksums, byte sizes, sidecar SRT checksums, and auto-heal status in `cache_dir/promoted_integrity.json` (zero extra JSON clutter inside Plex/Jellyfin destination folders), surfaces `🛡️ CRC32` badges in **Promoted Library**, and adds 1-click **🛡️ Verify CRC32** re-scanning to detect post-promotion disk bit-rot.

### Fixed
- **Built-In Web Media Viewer & Device-Aware External Player Launcher with Auto-Imported Subtitles (`redroom.web.media`, `server`, `auth`, `static/*`)**:
  - **Built-In HTML5 Media & Auto-Subtitle Viewer (`<dialog id="media-viewer-dialog">`)**: Accessible via **🎬 Preview** on any Queue row, **🎬 Preview & Subtitles** in **Match Inspector**, or **🎬 Preview** in **Promoted Library**. Streams live `ffmpeg` Fragmented MP4 (`-c:v copy` zero-CPU remux for H.264, or `h264_nvenc` -> `libx264 ultrafast` fallback + stereo AAC for DVD `MPEG-2` / `VC-1` / `HEVC`), supports full-runtime `-ss` keyframe seeking + 1-click Quick-Verify Jump Chips (`Opening`, `Title Card`, `50% Mid`, `85% Climax`, `95% Credits`, plus Disc Chapters), variant switching (`Staged MKV`, `Split Segments`, `Raw Source Rip`), audio track switching, Picture-in-Picture, and **auto-imported, seek-synchronized WebVTT sidecar subtitles** (`Master.srt` active by default, switchable across `Regular.srt`, `Auto.srt`, `Translation.srt`, `Forced.srt`, `Commentary.srt`, `JPN.srt`, `Extra.srt`, `Off`) with a live cue readout bar.
  - **1-Click Launch on Current Device (Local Desktop + Remote Mobile/Laptop "On the Go")**:
    - **Local Workstation (`POST /api/v1/media/launch-local`)**: Auto-detects installed `VLC`, `mpv`, `PotPlayer`, or `MPC-HC/BE` and launches the video at the viewer's current timestamp with `--sub-file=<active.srt>` and `--input-slave=<file:///...>` so **all sidecar `.srt` tracks auto-import immediately**.
    - **Remote Mobile & Laptop Devices (`HTTP 206` Byte-Range + Folder-Scoped Signed `?st=` Tokens)**: Mints 6-hour HMAC-SHA256 folder-scoped stream tokens (`create_media_stream_token` / `verify_media_stream_token`) authorizing read-only `HTTP 206 Partial Content` MKV & SRT streaming inside external player apps without exposing global admin cookies, powering 1-click **VLC for Android Intent** (`S.subtitles_location=`), **VLC for iOS `vlc-x-callback://`** (`sub=`), and **`.m3u` Stream Playlist Bundles** (`#EXTVLCOPT:sub-file=`) dynamically linked to whichever subtitle track is active.
  - Added `_MediaSafeGZipMiddleware` bypassing `GZipMiddleware` on `/api/v1/media/raw/*` and `/api/v1/media/stream` so live `video/mp4` streams and `HTTP 206` byte-range slices are never buffered or altered.
  - Optimized `RedroomWebOrchestrator.list_promoted_history()` (`GET /api/v1/history`) for large multi-share NAS/SMB media roots (`Z:\Media`) using 16-worker pipelined BFS `os.scandir()` (zero per-file SMB `.stat()` or `.glob("*.srt")` round-trips, non-video folder skip list, `mtime`-sorted frontier cap, and `120s` cache TTL), reducing cold scans across 6,500+ network MKVs from `>160s` timeout to `<5s` cold (`<5ms` cached).

## [1.0.0-rc.4] - 2026-10-31

### Added
- **Auto Watcher & Batch Scan Finished-Queue Preservation (`redroom.core.watcher`, `redroom.web.orchestrator`)**:
  - Diagnosed from `2026-10-31 18:40:11` production logs that enabling **Auto Watcher** while finished staged items were in `.staging` caused `MediaWatcher._startup_scan()` to iterate all raw `.mkv` files still in `source_dir` with an empty `_completed_sources` set, emitting `status_callback(path, "queued", "⏳ Queued (Watcher)")` on every already-staged item. That overwrote `entry.state = "staged"` with `"queued"`, clearing the Match Inspector and `Verified` / `Review Needed` views and re-matching already-finished files after the 30s debounce window.
  - Added `RipDebounceHandler.seed_completed_sources()`, `mark_completed()`, `_completed_source_sizes`, and `MediaWatcher.seed_from_staging(extra_completed=...)` so enabling **Auto Watcher** pre-seeds all currently staged `.staging` items (plus session-dismissed / `Keep Source`-promoted items) before startup backlog scanning and filesystem event handling.
  - Added byte-size comparison in `RipDebounceHandler._is_completed_or_active_locked()` so if a previously staged raw `.mkv` is genuinely re-ripped or overwritten with a different file size on disk, Auto Watcher detects the modified byte count and allows re-processing.
  - Hardened `RedroomWebOrchestrator._update_entry_status()` so `"queued"` callbacks never overwrite an entry that already has a valid `staged_dir` on disk, and `"cancelled"` callbacks restore `"staged"` when a valid staged item already exists.
  - Updated `RedroomWebOrchestrator.start_scan()` (`Scan & Stage Rips`) to likewise preserve all finished staged items and only queue/process unstaged source rips.
- **Single-Write Disk Logging (`redroom.web.orchestrator`)**:
  - Added `write_file: bool = True` to `RedroomWebOrchestrator.log()` and updated `_on_pipeline_log()` to pass `write_file=False` (since `MediaPipeline.log()` already writes to `RedroomConfig.log_to_file()`), eliminating duplicate lines in `logs/redroom_YYYY-MM-DD.log`.

### Fixed
- **Redundant `B1` Play-All Step 3a / Step 3b Franchise Fallback Protection (`redroom.core.pipeline`)**:
  - Guarded Step 3a cross-season fallback and Step 3b multi-show franchise fallback with `not redundant_playall` so redundant `DISC x-B1.mkv` Play-All holds (`0.35`) are never overwritten by secondary franchise shows (e.g., *Tales from the Cryptkeeper (1993) - S01E01*).
- **`.staged_meta.json` Deduplication & Superseded Staging Directory Cleanup (`redroom.core.pipeline`)**:
  - Updated `MediaPipeline.load_staged_items()` to sort `.staged_meta.json` manifests by `st_mtime` descending and deduplicate by normalized `source_path`.
  - Updated Step 5 staging completion to automatically remove any older superseded `.staged_meta.json` directory for the same `source_path` (when a file's canonical stem changes across re-stages) and prune empty leftover parent folders inside `.staging`.

## [1.0.0-rc.3] - 2026-10-31

### Added
- **Background Daemon + Pure Win32 `ctypes` System Tray + Chromeless App Window (`redroom.web.tray`, `daemon`, `cli`, `gui`)**:
  - Added pure Win32 `Shell_NotifyIconW` system tray controller (`redroom.ico`, right-click menu for *Open Redroom*, *Toggle Auto Watcher*, *Open Logs*, *Clean Temp Files*, *Shut Down*) and Edge/Chrome `--app=http://127.0.0.1:5180` chromeless desktop launcher so closing the UI window drops browser RAM to `0 MB` while the background engine stays available.
  - Added `redroom serve`, `redroom open`, `redroom stop`, `redroom restart`, and `redroom status` CLI commands plus `Open Redroom.bat` and `Manage Redroom Server.bat`, and completely retired `customtkinter` from `requirements.txt` and `redroom/`.
- **Automatic `faster-whisper` `CUDA` -> `CPU (int8)` Runtime Fallback (`redroom.core.asr`)**:
  - Diagnosed from `2026-10-31 06:24:11` production logs (`[ASR Error] Transcription failed: Library cublas64_12.dll is not found or cannot be loaded`) that CTranslate2 can initialize `WhisperModel(..., device="cuda")` lazily and raise a missing CUDA 12 runtime DLL error once `segments` iteration begins.
  - Added `_is_cuda_runtime_error()`, `_fallback_to_cpu()`, and `_cuda_disabled` session caching across both `_init_model()` and `transcribe_audio()` so missing `cublas64_12.dll` / `cudart` / `cudnn` libraries seamlessly switch to `CPU (int8)` and complete transcription in the same run.
- **Redundant `B1` Play-All Compilation Fast-Hold (`redroom.core.pipeline`)**:
  - Added `MediaPipeline.has_individual_disc_episode_siblings(mkv_path)` so `DISC x-B1.mkv` Play-All tracks skip 65-sheet OCR, Step 4 sidecar extraction, and `split_compilation` when `>= 2` individual `DISC x-C1..Cn.mkv` episode rips already exist for that disc in the same folder, staging a lightweight `HOLD_REDUNDANT_PLAYALL` review card in `<1s`.

### Fixed
- **Sister-App Web Dashboard & Remote Suite Migration (`redroom.web.*`, `0.0.0.0:5180`)**:
  - Replaced the legacy 2,434-line CustomTkinter desktop UI with a Starlette + Uvicorn + Server-Sent Events (`sse-starlette`) web application sharing the dark-navy chrome geometry of **Housekeeping (`:5178`)** and **ShadowLibrary (`:5179`)**, accented with **Redroom Darkroom Crimson / Ruby** (`#dc2626` light / `#f43f5e` dark) on port **`:5180`**.
  - **Top Sister-App Command Bar**: Live SSE connection indicator, non-blocking **Drive Free-Space Strip** across local drives and mapped Windows SMB/NAS shares (`0.85s` TCP `:445` pre-flight + `20s` negative cache so offline network shares never stall I/O threads), **Sister-App Quick-Switch Bar** (`🧹 Housekeeping :5178`, `🟣 ShadowLibrary :5179`, `🟢 Greenroom :8420`), session-safe **Auto Watcher** toggle (**always starts OFF on every daemon/app launch**), **Auto-Promote** toggle, **Scan & Stage**, **Cancel**, **Promote Verified**, **Install App**, and **Global Terminal Drawer (`Ctrl+\``)**.
  - **5 Horizontal Workspaces**:
    1. **🎬 Dashboard & Queue**: KPI telemetry strip, Dual-Mode Path Pickers (1-click native Windows OS folder dialog on `localhost` + Remote Server Folder Picker modal across `C:`–`Z:` & mapped NAS shares), full 8-control Pipeline Options Bar, live SSE progress bar, container-query `@container` responsive Queue & Staging Table (`All`, `Verified`, `Review Needed`, `Active / Queued` filters + search), and forced-dark split-view **Real-Time Engine Log**.
    2. **🔍 Match Inspector & Manual Override**: Full multi-signal `ConfidenceBreakdown` factor bars, sidecar `.srt` chips, extracted `opening` / `middle` / `climax` dialogue windows, 1-click **Pipeline Ranked Candidates**, interactive **TMDB Movie / TV Episode / Season 0 Specials Search & 1-Click Restage (`100% Verified`)**, and direct custom metadata override.
    3. **📚 Promoted Library**: Searchable, category-filtered (`Movies` / `TV Shows`) history of promoted MKVs in `Processed` with sidecar subtitle suite badges.
    4. **📱 Remote & PWA**: Automatic `localhost`, Wi-Fi LAN IPv4, Tailscale IPv4 (`100.64.0.0/10`), and `tailscale serve` HTTPS URL discovery, pure-Python offline ISO 18004 **SVG QR Code** generator for phone camera pairing, 1-click **Tailscale Serve HTTPS PWA** provisioner (`--https=8580`), and installable Web App Manifest + Service Worker + generated `192`/`512` `any` & `maskable` + `180` `apple-touch-icon` PNGs.
    5. **⚙️ Settings & Tools**: Live toolchain & API key diagnostics (`mkvmerge`, `mkvextract`, `SubtitleEdit`, `chrome-lens-cli`, `ffmpeg`, `ffprobe`, `faster-whisper`, `TMDB`, `Tiered AI`), 3-mode **UI Density** (`Compact`, `Comfortable`, `Touch`), FOUC-free 3-state **Color Scheme** (`System`, `Dark`, `Light`), watchdog/runtime tolerances, scratch cleanup preview/execution, Windows login autostart toggle, and **⏻ Shut Down Redroom Engine**.

### Security
- **Tiered Remote Authentication (`redroom.web.auth`)**:
  - Zero-friction auto-trust on direct `127.0.0.1` / `::1` loopback (`trust_localhost=True`), optional `Tailscale-User-Login` reverse-proxy header trust, PBKDF2-SHA256 (`100,000` iterations) Admin PIN/Password + 30-day HMAC-SHA256 `rr_session` (`HttpOnly; SameSite=Lax`) cookie for remote LAN/mobile devices, and `X-Redroom-Token` / `Authorization: Bearer` API Token support.

## [1.0.0-rc.2] - 2026-10-31

### Changed
- **Empty Mis-Staged Parent Directory Pruning on Restage (`redroom.core.pipeline`)**:
  - Updated `MediaPipeline.restage_item()` to prune empty leftover show/season folders inside `.staging` after moving a restaged `[work-{uid}]` item to its verified destination folder.
- **`v1.1.0` Architectural Roadmap Logged (`REDROOM_HELPER.md`)**:
  - Recorded the `v1.1.0` roadmap item to rebuild Redroom's AI integration around the unified **Greenroom**, **Housekeeping**, and **ShadowLibrary** MCP / companion-server & Roundtable agent architecture.

### Fixed
- **GUI `Consult AI` `UnboundLocalError` & Live Progress Callback Fix (`redroom.ui.gui`)**:
  - Diagnosed from `2026-10-31 06:14:25–06:14:34` production logs (`[Error] Manual consultation failed: cannot access local variable 'item' where it is not associated with a value`) that assigning `item = self.pipeline.restage_item(...)` in the sub-threshold branch of `RedroomApp._consult_item()._worker()` caused Python to treat `item` as an uninitialized local variable at the start of `_worker()`, aborting every **Consult AI** click before candidate self-healing or tiered AI disambiguation could execute.
  - Bound `cur_item = item` explicitly inside `_consult_item()._worker()`, returned the worker `Thread` handle for deterministic end-to-end GUI testing, surfaced any unexpected consultation errors directly on the Queue row (`❌ Consult Error`), and fixed `_consult_progress()` to pass the full `(source_path, "processing", badge, pct, cur_item, clean_msg)` signature to `_update_queue_row_in_place()`.

## [1.0.0-rc.1] - 2026-10-31

### Added
- **Live Match & Sidecar Preview in Active Queue Rows (`redroom.core.pipeline`, `redroom.ui.gui`)**:
  - Emits structured Step 3 resolution telemetry (`[3/5] Match resolved: <Target> [<pct>% <Verified|Review> • <Method>]`) immediately prior to Step 4 container staging and sidecar extraction.
  - Added `RedroomApp._ingest_live_telemetry()` and live `QueueEntry` preview fields (`preview_title`, `preview_conf_text`, `preview_verified`, `preview_evidence`, `live_sub_status`) so active processing rows immediately display their locked match title, `⚡ 99% (Verified)` confidence badge, method breakdown, and active sidecar role (`Sidecar: Master.srt (1/1)`) in real time while Step 4 completes.
- **Size-Aware Responsive GUI Architecture (`redroom.ui.gui`)**:
  - Lowered minimum window dimensions to `860x620` (`1180x840` default) and migrated `RedroomApp` to a 6-row responsive root `grid` (`grid_rowconfigure(4, weight=1)`) with adaptive `Real-Time Engine Log` height scaling (`85px..165px`) so vertical resizing never clips bottom controls.
  - Configured `controls_frame.grid_columnconfigure(1, weight=1)` for stretchable `Source`, `Destination`, and `Scratch` path entries, and organized automation switches and action buttons into compact stacked sub-rows that fit cleanly down to `860px`.
  - Added `compute_options_grid_columns()` and `_reflow_options_grid()` to dynamically wrap the 8 Pipeline Options controls across 1 row (`>=1520px`), 2 symmetric `4x2` rows (`920..1519px`), or 3 rows (`<920px`) on `<Configure>`.
  - Converted `progress_frame` to a 3-column `grid` with dynamic pixel-width text elision (`elide_text_to_width()`) so `Active | Queued | Staged` counters and the progress bar are never pushed off-screen by long telemetry strings.
  - Added `compute_table_columns()` and debounced `<Configure>` in-place repositioning (`_position_row_widgets()`) so all 5 Queue Table columns (`Source / Target Identity`, `Pipeline Status / Stage`, `Confidence & Evidence`, `Subtitles`, `Actions`) scale proportionally across `860px` to `4K` displays while keeping `Consult AI`, `Promote`, and `Remove` anchored inside the visible right edge.
- **Single-Pass Multi-Track Batch Demuxing (`redroom.core.subtitles`)**:
  - Added `SubtitleManager.batch_demux_tracks()` and `_pre_demuxed_raw` caching inside `extract_full_suite()`. When 2 or more unextracted subtitle tracks are required from an MKV container (e.g., `Master.srt` + `Forced.srt` + `Commentary.srt`), Redroom now demuxes all tracks in a **single sequential `mkvextract` pass**, cutting multi-track Blu-ray/UHD disk read time by 2x–4x.

### Fixed
- **Explicit Pipeline Step & Purpose Telemetry (`redroom.core.subtitles`, `pipeline`, `splitter`, `redroom.ui.gui`)**:
  - Prefixed all Step 2 pre-match dialogue extraction and OCR telemetry with **`[Step 2/5 • ID Dialogue (<Role>)]`** and all Step 4 sidecar subtitle extraction, batch demuxing, and OCR telemetry with **`[Step 4/5 • Sidecar <Role> (<idx>/<total>)]`** (plus **`[Step 4/5 • Episode Split (<idx>/<total>)]`** during compilation splitting).
  - Upgraded `RedroomApp._concise_stage_badge()` to clearly distinguish Step 2 identification demux/OCR (`🔍 [2/5] ID Demux 42% • 95.0 MB/s`, `🔍 [2/5] ID OCR 14/52`) from Step 4 sidecar subtitle generation (`💬 [4/5] Sidecar Master.srt • Demux 12% • 145.0 MB/s`, `💬 [4/5] Sidecar Master.srt • OCR 18/52`, `💬 [4/5] Sidecar Batch • Demux 35%`), eliminating ambiguity when Fast-Matched (`99%`) files generate sidecar `.srt` files in Step 4.
- **Post-Spawn Win32 Priority Enforcement Defeating `mkvextract` Self-Throttling (`redroom.core.config`)**:
  - Diagnosed from live `2026-10-31` production logs that MKVToolNix (`mkvextract.exe` / `mkvmerge.exe`) internally calls `SetPriorityClass(BELOW_NORMAL_PRIORITY_CLASS)` ~15ms after process startup, overriding `Popen(creationflags=...)` and throttling Blu-ray reads to `~3.3 MB/s` under background disk contention.
  - Added `enforce_process_priority(pid, desired_priority)` via Win32 `OpenProcess` + `GetPriorityClass` + `SetPriorityClass`, invoked `40ms` and `140ms` post-spawn, on every 1-second watchdog tick in `RedroomConfig.run_cmd()`, and immediately whenever the user changes **I/O Priority** in the GUI.
- **Subprocess Lifecycle Termination, Active-Job Cleanup Protection & Audit Fixes (`config`, `subtitles`, `asr`, `splitter`, `pipeline`, `watcher`, `antigravity_bridge`, `cli`)**:
  - Added active child `Popen` registry and `terminate_active_subprocesses()` to `RedroomConfig`, wired into GUI `Cancel Scan`, `MediaWatcher.stop()`, and GUI `_on_close()` (including full Tcl `after info` timer teardown) so stopping a scan or watcher terminates active `mkvextract`/`ffmpeg`/`chrome-lens-cli` processes immediately, short-circuits subsequent `run_cmd()` spawns without triggering false-positive Tesseract/Whisper ASR fallback cascades, and purges uncommitted `[work-*]` staging folders cleanly.
  - Added `.in_progress.lock` live-PID locking (`is_pid_alive()`) on active `[work-*]` staging directories plus `register_active_scratch()` / `unregister_active_scratch()` and `safe_unlink()` (`[WinError 32]` retry-safe deletion) across `subtitles.py`, `asr.py`, `splitter.py`, and `pipeline.py` so clicking **Clean Temp Files** (`max_age_hours=0.0`) never deletes active in-progress staging folders or scratch streams.
  - Scoped all temporary scratch files and OCR sheet directories by PID and thread ID (`_p{pid}_t{tid}_`) to eliminate filename collisions.
  - Fixed a multi-line SRT block-splitting bug in `SubtitleManager.generate_regular_from_sdh()` where stripping a top-line SDH sound/music cue (`[WIND HOWLING]`, `(DOOR SLAMS)`, `♪ ... ♪`) prior to block splitting could inject a blank line and drop spoken dialogue on line 2.
  - Added `_logger_lock` synchronization to `RedroomConfig._get_logger()` / `close_logger()` and global `logging.Logger.manager.loggerDict` detachment in `RedroomLogger.close()` to prevent concurrent first-log calls from leaking duplicate Windows file handles.
  - Added `--version` / `-V` flag to the CLI, synced `watch --source` with `staging_dir`, added `ConfidenceBreakdown.total_score` alias for `final_score`, raised `AntigravityBridge` deterministic fallback ceiling to `0.99` for high-evidence matches under `98%` threshold, and pruned empty parent folders inside `.staging` upon promotion.
- **Resilient Multi-Hint TMDB Discovery, Multi-Disc Track Offsets, Verbatim Title-Card Matching & Self-Healing `Consult AI` (`tmdb`, `matcher`, `pipeline`, `antigravity_bridge`, `config`, `gui`, `cli`)**:
  - **Folder-Typo & Plural-Variant TMDB Recovery**: Added `MediaPipeline.extract_title_candidates_from_path()` (evaluating both parent show folder AND cleaned MKV filename stem while excluding top-level `Movies` / `TV Shows` category folders) and `TMDBClient.search_tv_resilient()` / `search_movie_resilient()` with `generate_query_variants()` singularization and `required_season` verification so folder typos like `Tales From The Crypts\Season 07\TALES FROM THE CRYPT SEASON 7 DISC 1-C1.mkv` resolve to TMDB `2391` (*Tales from the Crypt*, 7 seasons) instead of 1-season partial hits (*Mummies: Tales from the Egyptian Crypts*).
  - **Multi-Disc Track Sequence Offsets & Play-All / Bonus Exclusion**: Added `MediaPipeline.infer_disc_episode_index()` to compute cross-disc `DISC N-Ck` episode offsets (`DISC 1-C1..C5 -> 1..5`, `DISC 2-C1..C5 -> 6..10`, `DISC 3-C1..C3 -> 11..13`) while returning `-1` for `B1` Play-All compilations (when `C` episode siblings exist) and `D` bonus featurettes so `DISC 2-C1` never falsely biases toward Episode 1.
  - **Verbatim On-Screen / Spoken Episode Title-Card Recognition (`98%+` Threshold Ready)**: Upgraded `ProgressiveMatcher.match_episode()` and `AntigravityBridge` (with full `600`-char opening dialogue window preservation) to recognize unique verbatim episode title announcements in opening/subtitle transcripts alongside runtime and sequence alignment, locking clean DVD/Blu-ray episode rips at `99%–100%`.
  - **Google Antigravity Python SDK Integration & Honest Verification Gate**: Wired `google.antigravity` (`Agent`, `LocalAgentConfig`, Pydantic `response_schema`, `gemini_api_key` / `GEMINI_API_KEY`) in `AntigravityBridge.consult()` and `consult_batch()`, hardened the offline multi-signal fallback to reject severe runtime mismatches (`132m` Play-All compilations / `9.5m` bonus clips) and zero-evidence ties with `"matched_id": "Unknown"`, added a `load_staged_items()` sanity guard to automatically unverify poisoned `SxxE00` / empty-brief `.staged_meta.json` entries on startup, and upgraded GUI **Consult AI** (`_consult_item()`) with `refresh_candidates_for_item()` self-healing so previously mis-staged episodes heal and restage in `<1s` without re-OCR'ing while unsplit Play-All tracks are clearly flagged (`⚠️ Play-All (~N eps)`).
  - **Token-Preserving 3-Tier Antigravity AI Escalation Ladder (`ai_escalation_mode`: `tiered` | `micro` | `manual`)**:
    - Added persisted `ai_escalation_mode` to `RedroomConfig`, exposed in the GUI Pipeline Options Bar (**`AI Mode:`** `Tiered (Full AI)` | `Micro-Brief (Frugal)` | `Manual Only` with hover tooltip) and CLI (`--ai-mode tiered|micro|manual` on `stage`, `watch`, and `gui`).
    - **Tier 1 (`Micro-Brief`, ~400 tokens, `BudgetConfig(max_model_calls=2, max_tool_calls=1, max_total_tokens=4_000)`)**: Single-turn structured JSON disambiguation (`BuiltinTools.FINISH` only). Halts immediately as soon as `confidence >= confidence_threshold` (or when `ai_escalation_mode == "micro"`), spending zero extra tokens on easy items.
    - **Tier 2 (`Deep Local SRT + Live TMDB Tools`, `BudgetConfig(max_model_calls=6, max_tool_calls=6, max_total_tokens=18_000)`)**: Unlocks 4 read-only custom investigative tools (`inspect_subtitle_transcript` across 5 time bands or full-transcript keyword search, `inspect_disc_directory_context` for sibling disc/track layout, `search_tmdb_catalog`, and `fetch_tmdb_candidates` with automatic Season 0 Specials / adjacent-season / Movie candidate pool registration) plus workspace-scoped read-only file inspection (`VIEW_FILE`, `LIST_DIR`, `FIND_FILE`) and an offline zero-token full-SRT + Specials/adjacent-season expansion fallback. Halts immediately if `confidence >= confidence_threshold`.
    - **Tier 3 (`Full Antigravity Web & Script Research`, `BudgetConfig(max_model_calls=12, max_tool_calls=14, max_total_tokens=45_000)`)**: Unlocks `BuiltinTools.SEARCH_WEB` and `BuiltinTools.READ_URL_CONTENT` (paired with `BuiltinTools.VIEW_FILE`) alongside all local SRT & TMDB tools under a strict `policy.deny_all()` + explicit read/web allowlist (`create_file`, `edit_file`, and `run_command` strictly blocked) so Antigravity can cross-reference online episode scripts, wikis, and DVD tracklists to reach target certainty (`80%`–`98%`).

## [1.7.0-rc.6] - 2026-10-31

### Added
- **Session-Only Auto Watcher Toggle (`redroom.ui.gui`)**:
  - Updated `RedroomApp` startup and `_sync_ui_paths_on_main_thread()` so **Auto Watcher** always initializes in the **OFF** position when the application opens (`self.watcher_switch.deselect()`, `self.config.auto_watcher_default = False`).
  - Removed automatic startup invocation of `_toggle_watcher()` on launch so Redroom never begins background scanning, demuxing, or staging until the user explicitly turns on **Auto Watcher** or clicks **Scan & Stage Rips**.

## [1.7.0-rc.5] - 2026-10-31

### Fixed
- **Auto Watcher Live Queue Population & In-Place Row Updates (`redroom.core.watcher`, `redroom.ui.gui`)**:
  - Fixed the issue where enabling **Auto Watcher** updated the top status bar and engine log (`[Watcher] Coraline (2009).mkv: Demuxing PGS stream #5...`) without populating or updating rows in the middle-pane **Processing Queue & Staging Table**.
  - Added `status_callback` (`(file_path, state, stage_text, pct, staged_item)`) to `RipDebounceHandler` and `MediaWatcher` so every discovered or newly created `.mkv` file immediately populates the GUI Queue (`⏳ Queued (Watcher)` -> `⏳ Stabilizing (25s)` -> `🔍 Probing...` -> `⚡ Fast-Matched` -> `📀 Demux 12% • 95 MB/s` -> `🔤 OCR Sheet 5/52` -> `✅ Staged (Verified)`).
  - Updated `RedroomApp._toggle_watcher()` to scan `watch_path` immediately on toggle-on and populate all pre-existing MKV files into the middle-pane Queue right away.
  - Updated `RedroomApp._update_queue_row_in_place()` to automatically re-sort the table when a row transitions states (`queued` -> `processing` -> `staged`) so the actively processing Auto Watcher file always floats to the top of the Queue.
  - Normalized `RedroomApp._queue_key(path)` with `os.path.normcase(os.path.normpath(...))` on Windows so Watcher and Scan file paths always map to the same row.
- **Live Option Synchronization into Active Auto Watcher (`redroom.ui.gui`)**:
  - Added `_sync_watcher_config()` so changing **Subtitles**, **I/O Priority**, **Deep Scan**, **Whisper ASR Fallback**, **Split Multi-Ep Rips**, or **Keep Raw Rips** in the GUI immediately updates the running `MediaWatcher` and its `MediaPipeline` without needing to toggle Auto Watcher off and on.

## [1.7.0-rc.4] - 2026-10-31

### Added
- **Stage 1.5 Fast-Path (Name + Vague Runtime) Matching vs. Deep Scan Mode (`redroom.core.matcher`, `pipeline`)**:
  - Added `ProgressiveMatcher.try_fast_match_movie()`, `try_fast_match_episode()`, `is_vague_runtime_match()`, `is_generic_rip_name()`, and `extract_explicit_episode_number()`.
  - Properly named movies (within `±15%` or `±12m` of TMDB runtime) and TV episodes with explicit `SxxExx` or episode titles in the filename (within `±20%` or `±5m` of TMDB episode runtime, excluding multi-episode compilations) now lock as verified matches immediately after Step 1 `probe()` in `<0.3s` without pre-match subtitle demuxing/OCR, then follow the global **Subtitle Mode** (`Full Suite` | `Primary Only` | `Off`) for Step 4.
  - Added **Deep Scan** (`--deep-scan` / GUI switch) to force full Step 2 dialogue/OCR verification when desired.
- **Expanded Persisted GUI & CLI Options with Hover Tooltips (`redroom.core.config`, `gui`, `cli`)**:
  - Added `RedroomToolTip` hover popups across GUI controls and exposed 7 persisted options in `config.json`, GUI Options Bar, and CLI (`stage`, `watch`, `promote`, `gui`):
    1. **Subtitle Mode** (`subtitle_mode`: `full` | `primary` | `off`, CLI `--subtitles` / `--no-subtitles`)
    2. **Scan Depth** (`deep_scan`: `False` Fast Match | `True` Deep Scan, CLI `--deep-scan` / `--fast-match`)
    3. **Engine I/O Priority** (`process_priority_name`: `normal` | `below_normal` | `high`, CLI `--priority`)
    4. **Whisper ASR Fallback** (`enable_asr_fallback`: `True` | `False`, CLI `--asr-fallback` / `--no-asr-fallback`)
    5. **Compilation Auto-Split** (`enable_auto_split`: `True` | `False`, CLI `--auto-split` / `--no-auto-split`)
    6. **Keep Source Rips on Promote** (`keep_source_on_promote`: `False` | `True`, CLI `--keep-source` / `--delete-source`)
    7. **Hide Background Terminal Window** (`hide_console_window`: `False` | `True`, CLI `--hide-console` / `--show-console`)
- **Custom Redroom Darkroom Crimson Aperture Logo & Windows `.ico` Integration (`redroom.assets`, `shortcuts`, `gui`)**:
  - Generated custom `redroom/assets/redroom_logo.png` and multi-size `redroom/assets/redroom.ico` (`16x16` to `256x256`).
  - Bound Windows `SetCurrentProcessExplicitAppUserModelID("Janov.Redroom.MediaEngine")`, applied titlebar/taskbar icons and header logo badge, and added `redroom/core/shortcuts.py` (`redroom install-shortcuts` + automatic GUI startup verification) to bind `redroom.ico` to Start Menu and launcher `.lnk` shortcuts.

### Changed
- **All-in-One Live Processing Queue & Staging Table (`redroom.ui.gui`)**:
  - Upgraded the GUI middle pane into a unified **Processing Queue & Staging Table** (`QueueEntry`) that populates all scanned MKV files immediately (`⏳ Queued`) and updates each row's status badge in-place (`🔍 Probing` -> `⚡ Fast-Matched` / `📀 Demux 42% • 95 MB/s` / `🔤 OCR Sheet 18/52` -> `✅ Staged (Verified)` / `⚠️ Review Needed` / `🔒 Skipped (Locked)`), unlocking per-row `Promote` / `Consult AI` / `Remove` actions as soon as each file finishes.

### Fixed
- **Demux Speed Unthrottling (`NORMAL_PRIORITY_CLASS`) & Reader-Safe Lock Detection (`redroom.core.config`, `prober`)**:
  - Diagnosed and resolved the 77-minute Blu-ray PGS demux slowdown (`1.38 MB/s` read throttling on `D:\` caused by Windows `BELOW_NORMAL_PRIORITY_CLASS` I/O priority starvation when background readers like `Backblaze`, `GoogleDriveFS`, and `7z` saturated the SATA queue).
  - Changed the default subprocess priority to `NORMAL_PRIORITY_CLASS (0x00000020)` and exposed a configurable **Engine I/O Priority** setting (`normal`, `below_normal`, `high`) in both the GUI and CLI (`--priority`).
  - Replaced `os.open(..., os.O_RDWR)` in `Prober.is_file_locked()` with Win32 `CreateFileW(..., GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE, ...)` plus a 3-attempt retry so concurrent read-only scanners (`Backblaze`, `GoogleDriveFS`, `Explorer`) never trigger false-positive `[Skip] File is actively locked` skips, while active writers (`MakeMKV`, `HandBrake`) are still safely detected and skipped.
- **EMA-Smoothed Demux ETA & Clear Single-Percentage Telemetry (`redroom.core.subtitles`, `pipeline`, `gui`, `cli`)**:
  - Fixed the bug where demux ETA climbed infinitely during slow disk I/O ticks by replacing integer `(elapsed / effective_pct)` division with continuous floating-point byte ratios and an Exponential Moving Average (`ema_mbps`) of disk read throughput, plus automatic `waiting on disk I/O...` contention detection when throughput drops below `0.35 MB/s`.
  - Passed `--ui-language en` to `mkvextract` and eliminated confusing duplicate percentages (`(35%) (78%)`) on the same line by stripping trailing `(XX%)` from `_report()` messages and explicitly labeling overall vs. step progress (`[File 3/22 • Overall 37%] Demuxing PGS stream #5: 78% demuxed (22.4/28.7 GB @ 95.2 MB/s | ETA ~1m 08s)`).

## [1.7.0-rc.3] - 2026-10-30

### Added
- **GUI & Console (`Run.bat`) Terminal Heartbeat Parity & Audit Table Subtitle Badges (`redroom.ui.gui`, `watcher`, `config`)**:
  - Updated `RedroomApp.log()` to call `TerminalStatus.clear()` and mirror GUI milestone logs to console `stdout` (UTF-8 reconfigured in `launch_gui()`), ensuring console launches (`Run.bat`) display full lifecycle logs cleanly alongside the `\r` in-place progress line.
  - Added `progress_callback` support to `MediaWatcher` / `RipDebounceHandler` (including in-place 30s debounce countdowns) and wired it into `RedroomApp._toggle_watcher()` so the GUI status line and progress bar update live during Auto Watcher runs.
  - Replaced `"Master" / "None"` hardcoding in the GUI Staging Audit Table with `format_subtitle_suite_badge()` so `Regular`, `Auto`, `Translation`, and multi-role suites render accurately.
  - Added unittest sandbox log-directory isolation in `RedroomConfig` so unit test runs never write synthetic entries into canonical `<repo>/logs/redroom.log`.
- **Verification**:
  - Expanded `tests/test_v170_features.py` with 6 new end-to-end regression tests (**101 unit tests total**); static AST audit clean (0 P0, 0 P1).

### Changed
- **Strict On-Disc vs. Non-Disc Subtitle Provenance (`redroom.core.subtitles`, `splitter`)**:
  - Removed fallback in `SubtitleManager.classify_subtitle_tracks()` that treated embedded text `.srt`/`.ass` tracks as `Master.srt`/`Regular.srt` when no optical bitmap track existed; MKV containers with only non-disc text tracks now classify strictly as `Auto.srt`.
  - Expanded `SubtitleManager.is_on_disc_subtitle()` to detect `"hdmv"` alongside `("pgs", "vobsub", "dvd")`.
  - Removed legacy `Master.srt <-> Auto.srt` cross-copy block from `LosslessSplitter.split_compilation()` so split TV compilation segments strictly preserve subtitle provenance.
- **Foreign-Audio `Translation.srt`, SDH Duration/Event-Count Verification & Safe Cue Stripping (`redroom.core.subtitles`)**:
  - Updated `classify_subtitle_tracks()` so plain non-SDH English disc tracks on foreign-primary-audio files (e.g. Japanese-audio anime) automatically map to `Translation.srt` when no explicit translation track title was present.
  - Hardened `verify_sdh_compliance(srt_path, duration_seconds)` to enforce valid SRT timecodes, `>=100` events on full-length media (`>=20 min`), duration-proportional event minimums on short clips, runtime boundary alignment, and non-truncation checks alongside SDH cue markers.
  - Refined `generate_regular_from_sdh()` to preserve lowercase spoken parenthetical dialogue (`(and his brother)`), strip ALL-CAPS and expanded sound/action/tone SDH parentheticals (`(DOOR SLAMS)`, `(sighs)`), and drop orphaned speaker-only (`SARAH:`) or dash-only (`-`) lines left empty after cue removal.

### Fixed
- **Single-Pass Step 2 -> Step 7 Pre-Extraction Reuse & Untitled Dual-PGS Recovery (`redroom.core.pipeline`, `subtitles`)**:
  - Added `preextracted_tracks` (`track_id -> srt_path`) support to `SubtitleManager.extract_full_suite()` and wired `MediaPipeline.process_file()` Step 2 (with `primary_audio_lang`) so pre-extracted dialogue tracks are reused directly without ever demuxing or Google Lens OCR'ing the same PGS/VobSub track twice when `Master.srt` reclassifies to `Regular.srt`.
  - Fixed `0 roles` reporting when `Master.srt` reclassifies to `Regular.srt` or when `Auto.srt` is pre-seeded via `faster-whisper` ASR fallback.
  - Added untitled dual-track MakeMKV recovery (`[Regular, SDH]` track order): if the first untitled English disc track reclassifies to `Regular.srt`, the second untitled English disc track is evaluated and promoted to `Master.srt` when verified SDH-compliant.
  - Cascaded compilation segment dialogue slicing across `("Master.srt", "Regular.srt", "Auto.srt", "Translation.srt")` when `Master.srt` is absent.

## [1.7.0-rc.2] - 2026-10-30

### Added
- **In-Place Terminal Updating Status Line (`redroom.core.terminal`, `pipeline`, `cli`, `watcher`)**:
  - Implemented thread-safe `TerminalStatus` (`redroom/core/terminal.py`) using carriage return (`\r`) for single-line live telemetry on interactive consoles (`sys.stdout.isatty()`).
  - Automatically wipes the active in-place status line prior to emitting any permanent timestamped log record (`MediaPipeline.log()`, `_cli_echo()`) so log messages are printed cleanly at column 0 without character bleed.
  - Added live single-line telemetry during CLI `stage`, `watch`, and GUI console launches.
- **Verification**:
  - Expanded `tests/test_v170_features.py` (5 new unit tests); all **95 unit tests** passing with 0 failures and 0 errors.

### Fixed
- **GUI Scan Button Decoupling Bug Fix (`redroom.ui.gui`)**:
  - Fixed bug where `self.scan_btn` text was continuously mutated by progress updates, causing button resizing and clipping.
  - Decoupled `self.scan_btn` from `_update_progress()`; the button remains static as `Processing...` while disabled and restores cleanly on completion.
  - Styled `self.progress_label` with cyan `#4fc3f7` font to prominently display live percentage, throughput (`MB/s`), and ETA in-place without polluting the scrolling log box.
- **Comprehensive Subtitle Suite Specification (`redroom.core.subtitles`, `pipeline`)**:
  - **`Master.srt`**: Sourced strictly from on-disc bitmap tracks (`.pgs` / `.sub`) verified for empirical SDH compliance (presence of bracketed cues `[...]`, parentheticals `(...)`, music notes `♪`, or speaker prefixes). Left absent if no SDH track exists on the disc.
  - **`Regular.srt`**: Standard dialogue-only (non-SDH). Sourced from an explicit non-SDH disc track or generated by stripping sound/music tags from `Master.srt` while preserving speaker attribution (`SARAH: Hello`).
  - **`Auto.srt`**: Strictly for non-disc subtitle formats (embedded text `.srt` in container, faster-whisper ASR generation, external web subtitles) to preserve on-disc provenance; never renamed or promoted to `Master.srt`.
  - **`Translation.srt`**: Translated English from original foreign pre-dubbed dialogue (e.g. anime and foreign films/shows).
  - **`Forced.srt`**: Selective foreign/alien dialogue segments or on-screen signs within an English-audio file.
  - **`Commentary.srt`**, **`JPN.srt`**, and **`Extra.srt`**: Dedicated roles for audio commentary, native Japanese text, and disc overflow tracks.
- **64-Bit Windows Win32 Handle Fix & Rolling Speed Smoothing (`redroom.core.config`)**:
  - Configured `argtypes` and `restype` on `OpenProcess`, `GetProcessIoCounters`, and `CloseHandle` using `ctypes.wintypes.HANDLE` (`ctypes.c_void_p`) and `ctypes.wintypes.DWORD` so 64-bit Windows process handles are never truncated.
  - Implemented rolling 3-second smoothed `read_mbps` calculation so momentary 1-second disk seeks don't flicker `0.0 MB/s`.

## [1.7.0-rc.1] - 2026-10-30

### Added
- **Live Progress Streaming & Throughput Ticker (`redroom.core.subtitles`, `asr`)**:
  - Added `SubtitleManager.parse_mkvextract_progress()` (`Progress: (\d+)%`) and `_run_mkvextract_with_telemetry()` combining stdout progress parsing with unbuffered Win32 `ReadTransferCount / mkv_size_bytes` percentage (`io_pct`), live `MB/s` read throughput, and dynamic ETA (`~Xm remaining`).
  - Added live WAV size (`MB`) and `MB/s` throughput telemetry to `LocalASREngine.extract_audio_segment()`.
- **Failed Subtitle Track Blacklisting (`redroom.core.subtitles`, `pipeline`)**:
  - Added `skip_track_ids` and `self.last_failed_track_ids` to `SubtitleManager.extract_full_suite()` and wired `failed_sub_track_ids` from Step 2 in `MediaPipeline.process_file()` so a track ID that fails once is never retried 2 more times on the same file.
- **Console & Terminal Timestamps (`redroom.core.config`, `pipeline`, `cli`, `gui`)**:
  - Added `format_console_log(msg, level)` (`[HH:MM:SS] [LEVEL] msg`) for terminal stdout (`MediaPipeline.log()` and CLI `_cli_echo()`) and `format_console_timestamp(msg)` (`[HH:MM:SS] msg`) for the GUI `Real-Time Engine Log` textbox.
- **Confidence Evidence Breakdown & Configurable Threshold (`redroom.core.matcher`, `types`, `pipeline`, `cli`, `gui`)**:
  - Added `ConfidenceFactor` and `ConfidenceBreakdown` dataclasses (`summary_str()`, `to_dict()`, `from_dict()`) to `MatchResult` and `.staged_meta.json`, recording exact scoring contributions (`Runtime: +35%`, `Dialogue (middle): +53%`, `Title: +45%`, `Order: +5%`).
  - Added a secondary blue evidence label under the Confidence badge in the GUI Staging Audit Table and `Evidence Breakdown:` lines in the CLI `stage` output and Run Completion Report.
  - Added a `Confidence Threshold:` segmented button (`80%`, `85%`, `90%`, `95%`, `98%`) in the GUI Control Panel and `--threshold` / `-t` CLI flag on `scan`, `stage`, and `watch`, persisted in `config.json`.
- **Automatic Lifecycle Cleanup (`redroom.core.config`, `pipeline`, `cli`, `gui`)**:
  - Wrapped `MediaPipeline.process_file()` in `try ... finally` to guarantee `temp_master_srt` is unlinked even on user cancellation or unhandled exceptions.
  - Added `clean_scratch_and_orphans()` to purge leftover `.wav`, `.sup`, `.sub`, `.idx`, and `.srt` scratch files and orphaned `[work-*]` staging directories lacking `.staged_meta.json` (while preserving active staged items).
  - Wired automatic orphan sweeps (`max_age_hours=12.0`) on GUI startup/shutdown and CLI `stage`/`watch` startup, plus a **"Clean Temp Files"** button in the GUI header and a `redroom clean` CLI command.
- **Verification**:
  - Added `tests/test_v170_features.py` (10 new unit tests); all **90 unit tests** passing (100% pass rate).

### Fixed
- **Multi-Signal Liveness Watchdog (`redroom.core.config`, `subtitles`, `asr`)**:
  - Replaced rigid wall-clock timeouts (`timeout=300` / `timeout=180`) with an activity-based **Liveness Watchdog** (`stall_timeout_seconds = 120.0`).
  - Monitors three real-time progress signals every `1.0s`: (1) stdout/stderr stream bytes, (2) output file growth (`watched_paths`), and (3) Win32 kernel `GetProcessIoCounters` (`ReadTransferCount` + `WriteTransferCount`) via `get_process_io_bytes(pid)`.
  - Guarantees that slow extractions on a busy or throttled mechanical HDD (`D:\`) are never falsely killed as long as the subprocess is actively reading or writing bytes.
- **Python 3.13 Faster-Whisper `metadata_errors` Fix (`redroom.core.asr`)**:
  - Added `_patch_pyav_metadata_errors()` to strip the deprecated `metadata_errors` keyword argument before delegating to Cython `av.open` in PyAV 14+ / Python 3.13.
  - Added `LocalASREngine._load_wav_to_float32_ndarray()` using Python's standard `wave` + `numpy` module to pass pre-decoded `float32` audio arrays directly into `WhisperModel.transcribe()`, completely bypassing PyAV when needed.

## [1.6.2] - 2026-10-30

### Added
- **Verification**:
  - Added `tests/test_logging_and_config_v162.py` (5 new tests); all **80 unit tests** passing (100% pass rate).

### Fixed
- **Atomic Non-Destructive Settings Persistence (`redroom.core.config`, `redroom.ui.gui`, `redroom.ui.cli`)**:
  - Implemented `RedroomConfig.save()` using atomic `.json.<pid>.tmp` + `os.replace()` while preserving all existing external keys in `~/.mkv-episode-matcher/config.json`.
  - Expanded `RedroomConfig.load()` to restore `source_dir`, `processed_dir`, `staging_dir`, `scratch_dir`, `cache_dir`, `log_dir`, `auto_promote_default`, `auto_watcher_default`, `redroom_confidence_threshold`, `file_stability_seconds`, and `log_retention_days` (fixing the issue where custom paths and switch states reverted to hardcoded defaults on restart).
  - Wired automatic GUI persistence (`_sync_ui_paths_on_main_thread(save=True)`) on folder browse (`_browse_source`, `_browse_dest`, `_browse_scratch`), text entry `<FocusOut>` / `<Return>`, switch toggles (`Hands-Free Auto-Promote` and `Auto Watcher`), scan/promote start, and window close (`WM_DELETE_WINDOW`), and restored switch states automatically on GUI startup.
- **Persistent Rotating & Daily Execution File Logging (`redroom.core.logger`, `config`, `pipeline`, `gui`, `cli`)**:
  - Created `RedroomLogger` (`redroom/core/logger.py`) writing millisecond-timestamped log records (`YYYY-MM-DD HH:MM:SS.mmm [LEVEL] message`) to both a rotating master log (`logs/redroom.log`, `5 MB` $\times$ `5` backups) and a daily log (`logs/redroom_YYYY-MM-DD.log` with automatic 30-day retention pruning).
  - Wired `MediaPipeline.log()`, `RedroomApp.log()`, and CLI `_cli_echo()` to `config.log_to_file()` while separating `RedroomApp._log_from_pipeline()` so pipeline messages are never written twice to disk.
  - Added subprocess diagnostic logging in `RedroomConfig.run_cmd()` to automatically record unexpected non-zero exit codes (with up to 500 characters of `stderr`) and `subprocess.TimeoutExpired` events into `logs/redroom.log`.
  - Added an **"Open Logs"** button in the GUI header frame to open `logs\` directly in Windows Explorer.

## [1.6.1] - 2026-10-30

### Added
- **Google Lens Composite Sheet OCR for `.sup` (PGS) & `.sub`/`.idx` (VobSub) (`redroom.core.subtitles`)**:
  - Implemented `_ocr_with_google_lens()` which loads `C:\Program Files\Subtitle Edit\libse.dll` (`Nikse.SubtitleEdit.Core.BluRaySup.BluRaySupParser` and `Nikse.SubtitleEdit.Core.VobSub.VobSubParser`) to unpack subtitle bitmaps and millisecond timestamps into 25-frame vertical composite `.png` sheets (`40px` vertical padding on black canvas) + `manifest.json` in `F:\Scratch\you`.
  - Executes `chrome-lens-cli.exe <sheet.png> en --get-coords` per composite sheet, maps normalized word bounding boxes (`center_y`, `center_x`) back to each subtitle's `[y_top, y_bottom]` band via `_map_lens_coords_to_bands()`, reconstructs multi-line dialogue with `_clean_ocr_punctuation()`, and emits live per-sheet progress updates (`OCR'ing <role> via Google Lens (sheet X/N)...`).
- **Subtitle Edit CLI Tesseract 5.5.0 Local Fallback (`redroom.core.subtitles`)**:
  - Implemented `_ocr_with_tesseract()` (`SubtitleEdit.exe /convert <bitmap_path> srt /outputfolder:<dir> /ocrengine:tesseract /overwrite`) as an automatic local fallback whenever Google Lens CLI is offline, rate-limited, or times out.
- **Live Subprocess Heartbeat Tickers & Whisper Segment Duration Telemetry (`redroom.core.config`, `asr`, `splitter`, `antigravity_bridge`, `pipeline`)**:
  - Enhanced `RedroomConfig.run_cmd()` with `heartbeat_callback` and `heartbeat_interval=1.0` using a daemon timer thread so long-running `mkvextract`, `SubtitleEdit`, `ffmpeg`, `mkvmerge`, and `Antigravity CLI` calls emit live `(Xs elapsed)` progress ticks.
  - Updated `LocalASREngine.transcribe_audio()` to emit real-time Whisper segment duration ratios (`ASR Transcribing: 240s / 1320s (18%)`) as segments stream from the generator.
  - Updated `LosslessSplitter.split_compilation()` to scale progress monotonically within `[88.0%, 96.0%]` instead of regressing to `82%` after `88%`.
- **GUI Batch Counter Label, Interactive `Cancel Scan` & Watcher Milestone Logging (`redroom.ui.gui`, `cli`, `watcher`)**:
  - Added `batch_counter_label` (`File X of Y: <filename>`) above the per-file `0–100%` progress bar, interactive `Cancel Scan` button with cooperative `pipeline.cancel_requested` checks, batch promotion progress bar updates (`Promoting [X/Y]`), and `MediaWatcher` milestone progress logging.
- **Verification**:
  - Added `tests/test_live_progress.py` (7 new tests); all **75 unit tests** passing (100% pass rate).

### Fixed
- **MKVExtract v103 CLI Argument Order Fix (`redroom.core.subtitles`)**:
  - Fixed critical CLI argument ordering across all 4 subtitle extraction branches (`SubRip`, `ASS/SSA/WebVTT`, `VobSub`, and `PGS`): passed `mkvextract <mkv_path> tracks <id>:<out>` instead of legacy `mkvextract tracks <mkv_path> <id>:<out>`, resolving the 100% extraction failure (`Error: (mkvextract) This file could not be opened or parsed.`).
  - Added `stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=300` to prevent Windows pipe buffer deadlocks during multi-gigabyte container demuxing.

## [1.6.0] - 2026-10-30

### Added
- **Verification**:
  - Added `tests/test_audit_v160.py` (11 comprehensive tests covering `AUD-01` through `AUD-12`); all **68 unit tests** passing (100% pass rate) and static `audit_scanner.py` reporting **0 P0 / 0 P1** issues.

### Changed
- **Full Movie Subtitles on Dual-Staged Compilations (`redroom.core.pipeline`, `splitter` — `AUD-06`)**:
  - Copied full unsliced role SRTs to the dual-staged `Movies\` folder *before* `split_compilation` slices segment SRTs, snapshotted full SRTs in `scratch_split_dir` so Segment 0 never overwrites Segment 1..N's source SRT, and unlinked any unsplit primary TV MKV on same-folder splits.

### Fixed
- **Data-Loss Prevention on Pure TV Compilations (`redroom.core.pipeline` — `AUD-01`)**:
  - Removed the `if item.is_dual_staged:` gate around `secondary_staged_dirs` promotion in `promote_staged_item()`. Pure TV multi-episode compilations (`is_dual_staged=False`) now promote Episode 1 AND all secondary split episodes (`Episodes 2..N`) into `Processed\` before unlinking the raw source MKV.
- **Container Chapter Probing & Zero-Chapter Crash Fix (`redroom.core.prober` — `AUD-02`)**:
  - Fixed `TypeError: 'int' object is not iterable` when `mkvmerge -J` returned `num_entries: 0`.
  - Added `_probe_chapters_ffprobe()` fallback (`ffprobe -v error -print_format json -show_chapters`, `timeout=30`) so exact millisecond chapter boundaries are populated whenever `mkvmerge -J` omits chapter timestamps.
- **Full Candidate Synopses & Runtimes in Antigravity Escalation Briefs (`redroom.core.matcher`, `antigravity_bridge` — `AUD-03`)**:
  - Preserved `overview` and `runtime` on `candidates_ranked` in `ProgressiveMatcher.match_episode()` and `match_movie()`, and hardened `build_micro_prompt` / `build_batch_micro_prompt` against `None` season/episode numbers.
  - Replaced substring keyword scoring (`kw in d_lower`) with word-boundary token-set intersection (`kw in d_keywords`), guarded empty/short title bonuses, and added folder-derived `clean_title_hint` scoring to `match_movie()`.
- **Direct Windows NTFS Filename Sanitization (`redroom.core.config`, `matcher`, `pipeline` — `AUD-04`)**:
  - Added `sanitize_filename()` stripping `< > : " / \ | ? *` and control characters directly without inserting extra dashes (e.g., `Star Trek: The Next Generation` -> `Star Trek The Next Generation`), preventing `WinError 123` across staging, splitting, and promotion.
  - Guarded startup `scratch_dir`/`cache_dir` creation against unmounted drives and added `TMDB_API_KEY` environment variable override.
- **MKVToolNix Exit Code `1` Warning Tolerance (`redroom.core.prober`, `subtitles`, `splitter` — `AUD-05`)**:
  - Updated `mkvmerge` and `mkvextract` invocations to accept exit code `1` (benign container warnings) whenever output JSON/files are generated cleanly, adding `timeout=300` and pre-split scratch directory cleanup to `LosslessSplitter`.
- **OCR Fallback Chain, Single-Pass Whisper ASR & User Subtitle Failure Warnings (`redroom.core.pipeline`, `subtitles`, `asr`, `gui`, `cli` — `AUD-07`)**:
  - Added `Master.srt` -> `Regular.srt` -> single-pass `faster-whisper` ASR fallback (eliminating duplicate 9-minute 3-window + full-rip double transcription when `asr_full_transcribe_max_seconds` is `None`), and removed hard `import torch` dependency in `LocalASREngine` (`ctranslate2` CUDA check + `timeout=180` on `ffmpeg`).
  - Added `subtitles_failed` and `asr_fallback_used` fields to `StagedItem` (`.staged_meta.json`), explicit `⚠️ [Subtitle Warning]` logs (with Windows `cp1252`-safe console printing), amber warning badges (`#ffb300`) in the GUI Staging Audit Table, and failure notices in the CLI Run Completion Report so users can manually extract or replace failed tracks.
- **Word-Boundary Season Regex & Multi-Disc Batch Key Uniqueness (`redroom.core.pipeline`, `gui`, `cli` — `AUD-08`, `AUD-09`)**:
  - Guarded season detection (`\bS(\d{1,2})(?:E\d+\b|\b)`) so `VHS1`, `dts5`, or `Oceans11` never false-lock Season 1 and block Cross-Season search.
  - Keyed batch escalation items by `filename#working_uid` to eliminate multi-disc `title_t01.mkv` collisions, and wrapped batch loops in per-file `try...except` and `try...finally`.
- **ASS/SSA/WebVTT Conversion, `Extra.srt`, Same-Folder Restaging & Thread-Safe GUI Startup (`redroom.core.subtitles`, `pipeline`, `gui` — `AUD-10`, `AUD-11`, `AUD-12`)**:
  - Added ASS/SSA/WebVTT -> SRT conversion (`ffmpeg` + pure-Python ASS/VTT parser fallback), word-boundary `\b(?:sdh|cc)\b` matching, `Extra.srt` classification, and `finally` cleanup of scoped `.sub`/`.idx`/`.sup`/`.ass` scratch files.
  - Fixed `restage_item()` to rename `staged_mkv` even when `new_target_dir == item.staged_dir` with shared `MAX_PATH` truncation.
  - Updated `RedroomApp` to auto-restore `.staged_meta.json` items on startup, display dynamic `v{__version__}` in the title bar, read all Tkinter widgets strictly on the main thread, and live-sync `Hands-Free Auto-Promote` with `MediaWatcher`.

## [1.5.3] - 2026-10-30

### Added
- **Asynchronous Non-Blocking GUI Execution (`redroom.ui.gui`)**:
  - Wrapped `_consult_item`, `_promote_single_item`, and `_promote_all_verified` in background daemon threads.
  - Added dynamic button state indicators (`"Consulting..."`, `"Promoting..."`, `"Promoting All..."`) with automatic re-enabling and table refresh via `self.after(0, ...)`, keeping the Tkinter UI fluid and responsive.
- **Swallowed Exception Cleanup Across Entire Codebase (`redroom.core.*`)**:
  - Audited all silent `except Exception: pass` blocks, replacing them with narrow, explicit exception types (`OSError`, `ValueError`, `json.JSONDecodeError`, `subprocess.SubprocessError`).
  - Added fallback logging to `sys.stderr` in `MediaPipeline.log()` to protect against destroyed GUI callback references.

### Changed
- **Automated TMDB Cache Self-Healing (`redroom.core.tmdb`)**:
  - Replaced silent exception suppression on cache file reads with explicit `(json.JSONDecodeError, OSError)` handling.
  - Corrupt or 0-byte cache files are automatically logged, removed (`cache_file.unlink()`), and refreshed on the next API call.

### Fixed
- **Resilient Balanced-Brace JSON Extraction (`redroom.core.antigravity_bridge`)**:
  - Implemented `extract_json_object()` featuring balanced-brace scanning and markdown code fence (` ```json ... ``` `) handling.
  - Replaced greedy regex extraction (`\{.*\}`) to eliminate crashes caused by conversational preambles, postscripts, or code block fences from Antigravity responses.
  - Added warning logging on CLI timeouts and non-zero exit codes.
- **Subprocess OCR & Extraction Timeouts (`redroom.core.subtitles`)**:
  - Added `timeout=60` to `mkvextract` container track extraction.
  - Added `timeout=180` to OCR processes (`SubtitleEdit` and `Google Lens CLI chrome-lens-cli.exe`).
  - Added explicit `subprocess.TimeoutExpired` handling with warning logs; timed-out subtitle tracks abort gracefully and fall back to subsequent subtitle tracks or local `faster-whisper` ASR.
- **Full Path Length Safety & Windows MAX_PATH Truncation (`redroom.core.pipeline`)**:
  - Added Movie and TV title proportional truncation safeguards when target path length exceeds `max_path_limit` (225 chars), preventing path-too-long filesystem errors on Windows NTFS.
- **Unit Testing & Documentation**:
  - Added `tests/test_audit_hardening.py` testing JSON extraction, TMDB cache self-healing, OCR timeouts, movie MAX_PATH truncation, and consultation brief persistence.
  - All 57 tests across 12 test suites passing with 100% pass rate.

## [1.5.2] - 2026-10-30

### Added
- **Unit Testing & Documentation**:
  - Added `tests/test_pipeline_v152.py` verifying standalone movie dual-staging gating, special-keyword dual routing, and granular monotonic progress callbacks. All 49 unit tests passing 100%.
  - Updated `README.md` and `REDROOM_HELPER.md` to v1.5.2.

### Changed
- **Standalone Movie Dual-Staging False-Positive Gating (`redroom.core.pipeline`)**:
  - Gated dual-staging logic to ensure standard standalone movies never clone into `TV Shows\` even when franchise TV search results exist on TMDB.
  - Dual-staging from a primary Movie match now strictly requires both explicit special/holiday keywords AND a strong TV match ($t\_res \ge 0.80$).
- **GUI Staging Audit Table & Auto-Promote Synchronization (`redroom.ui.gui`)**:
  - Updated `RedroomApp._refresh_table()` to actively filter out promoted items (`it.staged_dir.exists()`), ensuring the audit table reflects current on-disk staged items accurately.
  - Verified full thread safety across batch Antigravity escalation, item restaging, and automatic promotion loops.

### Fixed
- **Active Granular Subtitle Suite & OCR Telemetry (`redroom.core.subtitles`, `pipeline`, `gui`)**:
  - Fixed issue where telemetry appeared frozen at static `"Extracting Subtitle Suite / OCR (30%)"` without updating during lengthy subtitle extractions/OCR runs before jumping generically to the next step.
  - Implemented monotonic, track-by-track progress callbacks in `SubtitleManager.extract_full_suite` and `extract_track_to_srt` (`10% -> 15% -> 20% -> 25% -> 30% -> 45% -> 50% -> 55% -> 70% -> 72% -> 75% -> 88% -> 100%`).
  - Added active logging of demuxing and OCR engine execution (Google Lens CLI / SubtitleEdit OCR) so users are informed of ongoing subtitle conversion.
- **Watcher & Relative Path Scanning Hardening (`redroom.core.watcher`, `pipeline`)**:
  - Updated `MediaPipeline.scan_source()` and `RipDebounceHandler._is_ignored_path()` to inspect path components relative to the watch/source root, preventing files residing on paths with `Scratch` or `temp` (such as `F:\Scratch\you\...`) from being falsely ignored.

## [1.5.1] - 2026-10-30

### Added
- **UI & CLI Progress Telemetry Wiring (`redroom.ui.gui`, `redroom.ui.cli`)**:
  - Updated `RedroomApp._update_progress(msg, pct)` in `redroom/ui/gui.py` to directly update `self.scan_btn.configure(text=f"{msg} ({int(pct)}%)")` alongside the progress bar and status label.
  - Wired `progress_callback=lambda msg, pct: self.after(0, self._update_progress, msg, pct)` into `self.pipeline.process_file()` inside `_run_scan_worker()`.
  - Wired `progress_callback=lambda msg, pct: typer.echo(f"   ⏳ [{int(pct):2d}%] {msg}")` into `pipeline.process_file()` inside the `stage` command in `redroom/ui/cli.py`.
- **Watcher Startup Backlog Scan (`redroom.core.watcher`)**:
  - Updated `MediaWatcher.start()` to spawn a daemon `_startup_scan()` thread immediately after observer start, logging `[Watcher] Running initial backlog scan on <target_dir>...` and registering all pre-existing `.mkv` files discovered by `self.pipeline.scan_source(Path(target_dir))` with `self.handler._register_candidate(f)`.
- **MakeMKV Track & Disc Tag Stripping in TMDB Queries (`redroom.core.pipeline`)**:
  - Added regex substitutions in `MediaPipeline.clean_title_from_path()` right before technical noise stripping to remove MakeMKV track tags (`_t01`, `-t02`) and disc tags (`-B1`, `_D1`, `-C2`, `DVD-B1`), ensuring raw container names resolve cleanly against TMDB.
- **Thread-Safe GUI Table Refresh (`redroom.ui.gui`)**:
  - Added `RedroomApp._refresh_table()` to rebuild `self.table_scroll` rows and update `self.promote_all_btn` strictly on the main GUI thread.
  - Updated the end of `_run_scan_worker()` (after batch Antigravity escalation and restaging) to dispatch `self.after(0, self._refresh_table)` and `self.after(0, lambda: self.scan_btn.configure(state="normal", text="Scan & Stage Rips"))`.
- **Unit Testing & Documentation**:
  - Added `tests/test_pipeline_v151.py` verifying MakeMKV track/disc tag stripping (`_t01`, `-t02`, `-B1`, `_D1`, `-C2`) and `MediaWatcher.start()` daemon backlog scanning.

## [1.5.0] - 2026-10-30

### Added
- **Configurable NVMe Scratch / Anti-Thrashing Working Directory (`config`, `gui`, `cli`)**:
  - Added `RedroomConfig.set_scratch_dir(custom_path)` to dynamically override and create the high-speed scratch directory at runtime.
  - Added a dedicated `"Scratch / NVMe Working Dir:"` entry field (`self.scratch_entry`) and `"Browse"` button to the CustomTkinter GUI (`redroom.ui.gui`), pre-populated with `F:\Scratch\you` and synced prior to scan, stage, and watcher runs.
  - Added `--scratch` / `-w` CLI option across `scan`, `stage`, `watch`, and `split` commands in `redroom.ui.cli`.
- **Unified Engine Telemetry & Live Progress Callbacks (`pipeline`, `subtitles`, `asr`, `splitter`, `gui`, `cli`)**:
  - Added `log_callback` and `self.log()` to `MediaPipeline` and `progress_callback: Optional[Callable[[str, float], None]]` across `process_file()`, `SubtitleManager.extract_full_suite()`, `LocalASREngine.transcribe_rip_to_srt()`, `LocalASREngine.extract_multi_window_asr()`, and `LosslessSplitter.split_compilation()`.
  - Streams 5-stage pipeline telemetry (`[1/5] Probing Container Streams (10%)` through `[5/5] Hardlink Staging Complete (100%)`), per-track OCR progress, ASR window progress, and segment splitting progress to the GUI progress bar/status label and CLI terminal ticker (`⏳ [XX%] ...`).
- **Unit Testing & Documentation**:
  - Added `tests/test_pipeline_v150.py` covering `NoneType` formatting, watcher feedback loop registries, startup backlog scanning, dynamic scratch directory overrides, read-only file lock checks, and `working_uid` staging/promotion versioning.
  - Synchronized `README.md` and `REDROOM_HELPER.md` to v1.5.0.

### Fixed
- **NoneType Format Hardening (`redroom.core.matcher`, `pipeline`)**:
  - Hardened `MatchResult.standard_stem` and `MatchResult.standard_folder_path` to default `season_num` and `episode_num` to `0` (`S00E00` / `Season 00`) when `None`.
  - Prevents `TypeError: unsupported format string passed to NoneType.__format__` when staging unverified TV candidates during `auto_escalate=False` batch runs prior to Antigravity disambiguation.
- **Watcher Feedback Loop Elimination & Startup Backlog Scan (`redroom.core.watcher`)**:
  - Added `_in_progress` and `_completed_sources` registry sets to `RipDebounceHandler` and expanded path filtering to ignore `.staging`, `processed`, `_trash`, `scratch`, and `temp`.
  - Eliminates infinite reprocessing loops and duplicate GUI rows caused by Windows NTFS hardlink (`os.link`) MFT metadata updates triggering `watchdog` modification events (*Coraline* 4x duplicate fix).
  - Added startup backlog scanning to `MediaWatcher.start()` so pre-existing `.mkv` files sitting in `D:\Media\Rips` when the watcher is toggled on are immediately discovered and queued.
- **Staging Collision Prevention via Working UIDs & Safe Versioning (`redroom.core.pipeline`)**:
  - Generates a deterministic 6-character hex `working_uid` (`hashlib.md5(f"{mkv_path.resolve()}_{st_size}").hexdigest()[:6]`) for every incoming source file.
  - Appends `[work-{uid}]` to staged folder names and MKV filenames inside `.staging\` so duplicate disc track names (`title_t01.mkv`), multi-angle rips, or alternate cuts never overwrite each other before promotion.
  - Persists `working_uid`, `canonical_stem`, and `canonical_folder_path` inside `.staged_meta.json` and preserves `[work-{uid}]` across `restage_item()`.
  - Strips `[work-{uid}]` tags automatically during `promote_staged_item()` so promoted library paths remain strictly Plex-compliant, and safely versions colliding target MKVs in `Processed\` (` - Copy (2).mkv`) with a warning instead of overwriting existing files.
- **Read-Only File Handle Safety (`redroom.core.prober`)**:
  - Updated `Prober.is_file_locked()` to check `os.access(str(path), os.W_OK)` and open read-only files with `os.O_RDONLY` rather than `os.O_RDWR`, preventing read-only rips from being permanently misclassified as locked by another process.

## [1.4.1] - 2026-10-30

### Added
- **Unit Testing & Deployment**:
  - Added `tests/test_pipeline_v141.py` with tests verifying compilation movies do not dual-stage over themselves in `Movies\` and chapter-based splits derive `segment_time_ranges` for universal keyframe sync.
  - Full test suite expanded to 38 unit tests (100% pass rate).
  - Deployed v1.4.1 to canonical production.

### Changed
- **Universal Keyframe Splitting for Chapters (`pipeline`, `splitter`)**:
  - Forced chapter-based compilation splitting to route exclusively through `segment_time_ranges` and `split_by_timestamps()`.
  - Converts chosen chapter split boundaries `[0, ch_1, ch_2, ..., duration]` into explicit millisecond segment ranges `[(start_ms, end_ms), ...]`.
  - In `redroom.core.splitter.split_compilation`, removed the chapter-split bypass so all splits pass through `split_by_timestamps()`, parsing `mkvmerge` stdout for true video keyframe positions.
  - Subtitles sliced via `slice_srt` now lock to true keyframe cuts regardless of whether the split originated from chapter markers or calculated runtime boundaries.

### Fixed
- **Fixed Compilation Movie Dual-Staging Crash (`redroom.core.pipeline`)**:
  - Gated compilation movie dual-staging to prevent files whose primary match is already a Movie (`match_result.is_movie = True`) from attempting to copy themselves into `Movies\` twice.
  - Changed condition in `pipeline.process_file()` to `if is_dual and not match_result.is_movie:`.
  - Secondary staged directories for compilation movies now cleanly contain only the split TV episode folders.

## [1.4.0] - 2026-10-30

### Added
- **True Keyframe Parsing for Subtitle Sync (`redroom.core.splitter`)**:
  - Addressed video/subtitle desynchronization caused by `mkvmerge` snapping `--split parts:` boundaries to the nearest video keyframes.
  - `split_by_timestamps()` now captures standard output with `text=True, encoding="utf-8"` and extracts true split timestamps using regex `Splitting before (?:video )?keyframe at (\d+:\d+:\d+[,\.]\d+)`.
  - Converts keyframe strings to millisecond timestamps and returns `List[Tuple[Path, int, int]]` containing `(split_file_path, actual_start_ms, actual_end_ms)`.
  - Updated `split_compilation()` to pass `actual_start_ms` and `actual_end_ms` directly into `slice_srt()`, guaranteeing perfect audio/video/subtitle synchronization across all split compilation segments.
- **Unit Testing & Documentation**:
  - Added `tests/test_pipeline_v140.py` verifying stdout keyframe parsing, keyframe-snapped `slice_srt` invocations, prompt instruction minification, and programmatic reasoning injection.
  - Full test suite expanded to 36 tests with 100% pass rate.
  - Synchronized documentation in `README.md` and `REDROOM_HELPER.md`.
  - Deployed v1.4.0 build to canonical production.

### Fixed
- **TMDB & TVDB ID Matching & Multi-Show Franchise Disambiguation (`matcher`, `pipeline`, `tmdb`, `antigravity_bridge`, `cli`, `gui`)**:
  - Added `tmdb_id` and `tvdb_id` fields to `MatchResult` and persistent `.staged_meta.json` serialization via `StagedItem.to_dict()` / `from_dict()`.
  - Added `get_tv_external_ids()` and `get_movie_external_ids()` to `TMDBClient` with automatic disk caching to retrieve upstream TVDB and IMDB IDs.
  - Enriched candidates with `tmdb_id`, `tvdb_id`, `show_title`, `season_number`, `episode_number`, and `year`.
  - Added Step 3b Multi-Show Local Fallback to `pipeline.process_file()`: inspects alternative franchise shows returned by TMDB (e.g. *Scooby-Doo, Where Are You!*, *The New Scooby-Doo Movies*, *The Scooby-Doo Show*) for mixed-series discs, matching locally with 0 tokens or pooling them into `candidates_ranked` for escalation.
  - Updated `build_batch_micro_prompt()`, `build_micro_prompt()`, `consult()`, and `consult_batch()` to request and return `tmdb_id` and `tvdb_id` in the flat JSON output, programmatically auto-injecting them from `shared_pool` if omitted.
  - Updated escalation re-binding in `pipeline.py`, `redroom.ui.cli`, and `redroom.ui.gui` to update `show_title`, `season_num`, `episode_num`, `tmdb_id`, and `tvdb_id`, correctly restaging mixed episodes into their appropriate series directories.
- **Minified Batch Prompting & Output Truncation Prevention (`redroom.core.antigravity_bridge`)**:
  - Minified `build_batch_micro_prompt()` instruction to strictly request a flat JSON map without reasoning: `"Disambiguate the episodes. Return ONLY a flat JSON object mapping filenames to their matched ID and confidence score. Do not include reasoning or markdown formatting."`
  - Prevents LLM context/output token exhaustion and truncated JSON syntax crashes on large batches ($\ge 10$ files), reducing output tokens from ~1500 to ~120 tokens.
  - `consult_batch()` programmatically injects standardized `reasoning = "Resolved via batch Antigravity disambiguation"` and candidate `title` looked up from `shared_candidates`.
  - Aligned deterministic offline fallback reasoning with matched candidate IDs.

## [1.3.0] - 2026-10-30

### Added
- **Hybrid Splitting Engine (`redroom.core.splitter`, `pipeline`)**:
  - Implemented `split_by_timestamps(mkv_path, time_ranges, output_dir)` using `mkvmerge --split parts:HH:MM:SS.mmm-HH:MM:SS.mmm,...`.
  - Added `ms_to_mkvmerge_timestamp(ms)` formatter converting millisecond targets to exact mkvmerge timestamp strings.
  - Updated `split_compilation` to accept `segment_time_ranges` with graceful fallback when chapter markers are missing (`len(chapters) < est_ep_count`) or misaligned (`abs(delta) > 120,000 ms`).
  - Automatically derives explicit segment time ranges from TMDB `avg_ep_runtime`, allowing compilations on discs with missing or junk chapter markers to be losslessly sliced into accurate episode files.
  - Slices all subtitle suite tracks (`Master.srt`, `Auto.srt`, etc.) across the identical millisecond cuts.
- **Batch Escalation Token Minimization (`redroom.core.antigravity_bridge`)**:
  - **Deduplicated `shared_candidates`:** Eliminated redundant per-item candidate arrays by lifting all candidates into a single shared top-level dictionary (`shared_candidates`) keyed by candidate ID. Items now reference `candidate_ids`.
  - **Aggressive Dialogue Truncation & Stopword Stripping:** Added `clean_dialogue_fragment()` which strips English conversational stopwords and cleanly truncates window fragments (`opening`, `middle`, `climax`) at word boundaries to 120 characters maximum.
  - **Compact Prompt Architecture:** Keeps multi-file batch briefs firmly under 600 tokens regardless of the number of items or candidates.
  - Updated `consult_batch()` to evaluate candidates using the shared candidate pool with duplicate episode penalties across items.
- **Unit Testing & Documentation**:
  - Added `tests/test_pipeline_v130.py` covering timestamp splitting, missing chapter fallback, misaligned chapter fallback, and token-minimized batch micro-prompt creation. Full test suite expanded to 29 tests (100% pass rate).
  - Updated `REDROOM_HELPER.md` and `README.md`.
  - Deployed v1.3.0 to canonical production.

## [1.2.0] - 2026-10-30

### Changed
- **Double-OCR & Subtitle Extraction Waste Elimination (`subtitles`, `pipeline`)**:
  - Pre-extracted `Master.srt` from Step 2 is copied into `target_dir` prior to `extract_full_suite()`.
  - `extract_full_suite()` syncs `Master.srt` and `Auto.srt` upfront and skips calling OCR/extraction for any track whose role already exists on disk.
  - Secondary dual-staged directories copy already-extracted `.srt` files directly from the primary target directory.
- **Zero-Token Cross-Season Local Fallback (`pipeline`, `tmdb`, `matcher`)**:
  - When no explicit season number appears in the path/filename (`s_match` is None) and Season 1 match confidence is below 90%, the pipeline iterates through all disk-cached seasons of the show (`2..N`, `0`) before escalating.
  - Automatically re-binds to higher-confidence seasons locally with 0 token consumption.

### Fixed
- **Fixed False-Positive Dual-Staging (`redroom.core.pipeline`)**:
  - Gated dual-staging to prevent normal TV episodes (< 55 min) from falsely staging into `Movies\` simply because TMDB returned franchise movie results (e.g. *Doctor Who*, *Star Trek*).
  - Dual-staging into both `Movies\` and `TV Shows\` is strictly limited to genuine multi-episode compilations ($\ge 1.8\times$ episode duration), feature specials ($\ge 55\text{ min}$ with movie confidence $\ge 0.75$), or explicit special/holiday keywords.
- **Compilation Chapter-Splitting & Per-Segment Dialogue Matching (`pipeline`, `splitter`, `matcher`)**:
  - Overhauled compilation chapter splitting to run even when primary match is TV.
  - Slices dialogue per chapter segment `[start_ms, end_ms]` and matches against remaining candidate episodes, accurately assigning constituent episode numbers (e.g. S01E05 and S01E06) without duplicates.
  - Correctly re-targets the primary staging directory to the first split episode folder and places remaining episodes into `secondary_staged_dirs`, cleanly removing the unsplit compilation MKV from TV Shows.
- **Batch Antigravity Escalation (`antigravity_bridge`, `cli`, `gui`, `pipeline`)**:
  - Added `build_batch_micro_prompt()` and `consult_batch()` to `AntigravityBridge`.
  - Updated CLI `stage` and GUI `_run_scan_worker` with `auto_escalate=False` during file scanning, collecting all unverified items into a single micro-brief call at the end of the batch.
  - Deterministic batch fallback prevents duplicate episode assignments across distinct parts.
- **ASR Full-Rip Transcription Fix (`asr.py`)**:
  - Updated `extract_audio_segment()` to accept `duration_seconds: Optional[float] = None`, conditionally omitting `-t` to allow full file transcription without an arbitrary 300s limit.
  - Removed `duration = duration_limit_seconds or 300.0` default from `transcribe_rip_to_srt()`.
- **Progressive Matcher Stage Preservation (`matcher.py`)**:
  - Fixed regression where later dialogue sampling stages with less signal could downgrade earlier high-scoring stage matches.
- **Unit Testing & Documentation**:
  - Added `tests/test_pipeline_v120.py` with 6 new tests covering all v1.2.0 bug fixes and enhancements. Full test suite now contains 23 tests with 100% pass rate.
  - Updated `REDROOM_HELPER.md` and `README.md`.
  - Deployed v1.2.0 build to canonical production.

## [1.1.0] - 2026-10-30

### Added
- **Generalized Compilation & Movie Dual-Routing (`pipeline`, `splitter`, `matcher`)**:
  - Replaced narrow holiday keyword checks with generalized dual-catalog detection (titles present in both Movie and TV Show TMDB catalogs, or compilations $\ge 1.8\times$ average episode duration).
  - Routes feature-length unsplit MKV to `Movies\` and chapter-split episodes or special to `TV Shows\`.
  - Added multi-target directory tracking (`secondary_staged_dirs`) in `StagedItem`.
- **Documentation & Tests**:
  - Created [`REDROOM_HELPER.md`](REDROOM_HELPER.md) operations manual and architecture specification.
  - Expanded unit test suite to 17 tests with 100% pass rate.
  - Deployed v1.1.0 to canonical production.

### Changed
- **Subtitle Standardization (`redroom.core.subtitles`, `pipeline`, `splitter`)**:
  - Enforced strict canonical root role naming (`Master.srt`, `Auto.srt`, `Forced.srt`, `Translation.srt`, `Commentary.srt`, `Regular.srt`, `Extra.srt`, `JPN.srt`) in all staged and promoted folders.
  - Removed `<stem>.en.sdh.auto.srt` sidecar projections across the entire pipeline.
  - Overhauled `split_compilation()` to slice all extracted role SRTs across segment windows with root filenames.

## [1.0.0] - 2026-10-30

### Added
- Built full application architecture for Redroom:
  - `redroom.core.config`, `prober`, `subtitles`, `asr`, `tmdb`, `matcher`, `splitter`, `antigravity_bridge`, `pipeline`, `watcher`.
  - `redroom.ui.gui`, `cli`, and `Run.bat`.
- Created unit test suite (`tests/`): 12 tests passed (100%).
- Deployed application to canonical production.
