"""Typer-powered command-line interface for Redroom."""
import re
import sys
import time
from pathlib import Path
from typing import Optional
import typer

# Reconfigure stdout for UTF-8 Windows terminal safety
try:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
except (AttributeError, OSError, ValueError):
    pass

from redroom import __version__
from redroom.core.config import (
    CONFIG,
    RedroomConfig,
    configure_runtime_environment,
    format_console_log,
)
from redroom.core.pipeline import MediaPipeline, StagedItem
from redroom.core.terminal import TerminalStatus
from redroom.core.watcher import MediaWatcher
from redroom.core.shortcuts import ensure_windows_shortcuts, set_console_window_visibility

app = typer.Typer(help="Redroom — Autonomous Media Processing & Episode Matching Engine")
_CLI_ACTIVE_CONFIGS: list[RedroomConfig] = []


def _load_cli_config() -> RedroomConfig:
    loaded = RedroomConfig.load()
    _CLI_ACTIVE_CONFIGS.append(loaded)
    return loaded


def _close_cli_configs() -> None:
    while _CLI_ACTIVE_CONFIGS:
        cfg = _CLI_ACTIVE_CONFIGS.pop()
        try:
            cfg.close_logger()
        except Exception:
            pass
    try:
        CONFIG.close_logger()
    except Exception:
        pass


def _safe_echo(text: str) -> None:
    """Safely writes to stdout when attached; suppresses OSError on detached/headless Windows handles."""
    try:
        typer.echo(text)
    except (OSError, ValueError, UnicodeEncodeError):
        try:
            if sys.stdout and hasattr(sys.stdout, "write"):
                enc = getattr(sys.stdout, "encoding", None) or "ascii"
                sys.stdout.write(text.encode(enc, errors="replace").decode(enc, errors="replace") + "\n")
                sys.stdout.flush()
        except Exception:
            pass


def _version_callback(value: bool):
    if value:
        _safe_echo(f"Redroom v{__version__}")
        raise typer.Exit()


@app.callback()
def _main_callback(
    ctx: typer.Context,
    version: Optional[bool] = typer.Option(
        None,
        "--version",
        "-V",
        callback=_version_callback,
        is_eager=True,
        help="Show the Redroom version and exit.",
    ),
    data_dir: Optional[Path] = typer.Option(
        None,
        "--data-dir",
        help="Isolated sandbox/runtime data directory (roots rips, .staging, processed, scratch, cache, config, logs).",
    ),
    config_file: Optional[Path] = typer.Option(
        None,
        "--config",
        help="Explicit path to config.json (overrides default config path).",
    ),
    log_dir: Optional[Path] = typer.Option(
        None,
        "--log-dir",
        help="Explicit directory for redroom.log and daily rotated logs.",
    ),
    test_mode: bool = typer.Option(
        False,
        "--test-mode",
        help="Enable fail-closed test/sandbox mode (suppresses host shortcut/autostart mutations).",
    ),
    headless: bool = typer.Option(
        False,
        "--headless",
        help="Suppress Win32 system tray icon and browser window auto-launch.",
    ),
):
    """Redroom CLI entrypoint."""
    ctx.call_on_close(_close_cli_configs)
    if any((data_dir is not None, config_file is not None, log_dir is not None, test_mode, headless)):
        configure_runtime_environment(
            data_dir=data_dir,
            config_file=config_file,
            log_dir=log_dir,
            test_mode=True if test_mode else None,
            headless=True if headless else None,
        )


def _cli_echo(config: RedroomConfig, msg: str):
    """Prints to terminal stdout via _safe_echo with [HH:MM:SS] [LEVEL] prefix and writes to persistent log files."""
    TerminalStatus.clear()
    level = "INFO"
    if "❌" in msg or "Error" in msg:
        level = "ERROR"
    elif "⚠️" in msg or "Warning" in msg:
        level = "WARNING"
    if hasattr(config, "log_to_file"):
        config.log_to_file(msg, level=level)
    _safe_echo(format_console_log(msg, level=level))


@app.command()
def scan(
    source: Optional[str] = typer.Option(None, "--source", "-s", help="Source folder path"),
    scratch: Optional[str] = typer.Option(None, "--scratch", "-w", help="High-speed NVMe scratch/working directory (anti-thrashing)"),
    threshold: Optional[float] = typer.Option(None, "--threshold", "-t", help="Confidence threshold for auto-match vs escalation (0.50-0.99 or 50-99)")
):
    """Scans the source directory and lists unparsed rip candidates."""
    pipeline = MediaPipeline(config=_load_cli_config())
    if threshold is not None:
        pipeline.config.set_confidence_threshold(threshold, persist=True)
    if scratch:
        pipeline.config.set_scratch_dir(Path(scratch), persist=True)
    if source:
        pipeline.config.source_dir = Path(source)
        pipeline.config.staging_dir = pipeline.config.source_dir / ".staging"
        pipeline.config.save()
    src_path = Path(source) if source else pipeline.config.source_dir
    files = pipeline.scan_source(src_path)
    _cli_echo(pipeline.config, f"[Redroom Scan] Found {len(files)} MKV file(s) in {src_path} (Scratch: {pipeline.config.scratch_dir}, Threshold: {int(pipeline.config.confidence_threshold * 100)}%):")
    for f in files:
        _cli_echo(pipeline.config, f"  • {f.name} ({round(f.stat().st_size / (1024**3), 2)} GB)")


@app.command()
def stage(
    source: Optional[str] = typer.Option(None, "--source", "-s", help="Source folder path"),
    scratch: Optional[str] = typer.Option(None, "--scratch", "-w", help="High-speed NVMe scratch/working directory (anti-thrashing)"),
    threshold: Optional[float] = typer.Option(None, "--threshold", "-t", help="Confidence threshold for auto-match vs escalation (0.50-0.99 or 50-99)"),
    auto_promote: bool = typer.Option(False, "--auto-promote", help="Automatically promote verified matches without staging pause"),
    subtitles: Optional[str] = typer.Option(None, "--subtitles", help="Subtitle generation mode: full | primary | off"),
    no_subtitles: bool = typer.Option(False, "--no-subtitles", help="Shortcut for --subtitles off (skip Step 4 subtitle generation)"),
    deep_scan: Optional[bool] = typer.Option(None, "--deep-scan/--fast-match", help="Force full dialogue/OCR verification instead of Fast-Path Name+Runtime matching"),
    priority: Optional[str] = typer.Option(None, "--priority", help="Subprocess CPU & Disk I/O priority: normal | below_normal | high"),
    ai_mode: Optional[str] = typer.Option(None, "--ai-mode", help="Antigravity AI escalation mode: tiered (Tier 1->2->3/4) | tier4 (Uncapped Tier 4) | micro (Tier 1 frugal) | manual (off)"),
    tier4_auto: Optional[bool] = typer.Option(None, "--tier4-auto/--no-tier4-auto", help="Automatically escalate < threshold holdouts into Uncapped Tier 4 non-destructive deep forensics"),
    asr_fallback: Optional[bool] = typer.Option(None, "--asr-fallback/--no-asr-fallback", help="Enable or disable local faster-whisper ASR fallback when no subs exist"),
    auto_split: Optional[bool] = typer.Option(None, "--auto-split/--no-auto-split", help="Enable or disable automatic splitting of multi-episode compilation rips"),
    keep_source: Optional[bool] = typer.Option(None, "--keep-source/--delete-source", help="Preserve raw source rip on promote instead of deleting it"),
    clean_first: bool = typer.Option(False, "--clean", help="Purge all scratch files and orphan staging folders (0h max-age) before staging"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview candidate rips and pipeline configuration without writing to disk or staging"),
):
    """Executes local processing, fast-path or multi-window matching, subtitle suite generation, and hardlink staging."""
    pipeline = MediaPipeline(config=_load_cli_config())
    persist_cfg = not dry_run
    if threshold is not None:
        pipeline.config.set_confidence_threshold(threshold, persist=persist_cfg)
    if scratch:
        pipeline.config.set_scratch_dir(Path(scratch), persist=persist_cfg)
    if no_subtitles:
        pipeline.config.set_subtitle_mode("off", persist=persist_cfg)
    elif subtitles is not None:
        pipeline.config.set_subtitle_mode(subtitles, persist=persist_cfg)
    if deep_scan is not None:
        pipeline.config.deep_scan = bool(deep_scan)
    if priority is not None:
        pipeline.config.set_process_priority(priority, persist=persist_cfg)
    if ai_mode is not None:
        pipeline.config.set_ai_escalation_mode(ai_mode, persist=persist_cfg)
    if tier4_auto is not None:
        pipeline.config.enable_tier4_auto = bool(tier4_auto)
    if asr_fallback is not None:
        pipeline.config.enable_asr_fallback = bool(asr_fallback)
    if auto_split is not None:
        pipeline.config.enable_auto_split = bool(auto_split)
    if keep_source is not None:
        pipeline.config.keep_source_on_promote = bool(keep_source)
    if source:
        pipeline.config.source_dir = Path(source)
        pipeline.config.staging_dir = pipeline.config.source_dir / ".staging"
    if persist_cfg:
        pipeline.config.save()

    if hasattr(pipeline.config, "clean_scratch_and_orphans"):
        cleanup_age = 0.0 if clean_first else 12.0
        cleaned = pipeline.config.clean_scratch_and_orphans(max_age_hours=cleanup_age, dry_run=dry_run)
        if cleaned.get("scratch_files_removed") or cleaned.get("orphan_dirs_removed"):
            prefix = "[Dry-Run] " if dry_run else ""
            _cli_echo(
                pipeline.config,
                f"{prefix}[Cleanup] Purged {cleaned['scratch_files_removed']} stale scratch file(s) and "
                f"{cleaned['orphan_dirs_removed']} orphan staging folder(s)."
            )
    src_path = Path(source) if source else pipeline.config.source_dir
    files = pipeline.scan_source(src_path)

    if dry_run:
        _cli_echo(
            pipeline.config,
            f"[Dry-Run] Redroom Stage Preview: {len(files)} candidate MKV file(s) in {src_path} "
            f"(Staging: {pipeline.config.staging_dir}, Threshold: {int(pipeline.config.confidence_threshold * 100)}%)"
        )
        for f in files:
            hint_title, hint_year = pipeline.clean_title_from_path(f)
            yr_sfx = f" ({hint_year})" if hint_year else ""
            _cli_echo(pipeline.config, f"  • {f.name} -> hint: {hint_title}{yr_sfx}")
        return

    if not files:
        _cli_echo(pipeline.config, f"No rips found to process in {src_path}.")
        return

    _cli_echo(pipeline.config, "=======================================================")
    _cli_echo(pipeline.config, f" Redroom Pipeline Run: Processing {len(files)} item(s)")
    _cli_echo(pipeline.config, f" Scratch / Working Dir: {pipeline.config.scratch_dir}")
    _cli_echo(pipeline.config, f" Confidence Threshold: {int(pipeline.config.confidence_threshold * 100)}%")
    _cli_echo(
        pipeline.config,
        f" Options: Subtitles={pipeline.config.subtitle_mode} | "
        f"Scan={'Deep' if pipeline.config.deep_scan else 'Fast'} | "
        f"Priority={pipeline.config.process_priority_name} | "
        f"AI={pipeline.config.ai_escalation_mode} (Tier4Auto={'On' if pipeline.config.enable_tier4_auto else 'Off'}) | "
        f"ASR={'On' if pipeline.config.enable_asr_fallback else 'Off'} | "
        f"Split={'On' if pipeline.config.enable_auto_split else 'Off'}"
    )
    _cli_echo(pipeline.config, "=======================================================")

    staged_items: list[StagedItem] = []

    for idx, f in enumerate(files, start=1):
        _cli_echo(pipeline.config, f"[{idx}/{len(files)}] Processing: {f.name}...")

        def _stage_progress(msg: str, pct: float, i=idx, tot=len(files)):
            clean_msg = re.sub(r"\s*\(\d{1,3}%\)\s*$", "", str(msg or "")).strip()
            line = f"   ⏳ [File {i}/{tot} • Overall {int(pct):3d}%] {clean_msg}"
            if TerminalStatus.is_tty():
                TerminalStatus.update(line)
            else:
                bucket = int(pct)
                if bucket in (10, 25, 50, 75, 90, 100):
                    typer.echo(format_console_log(line, level="INFO"))

        try:
            item = pipeline.process_file(
                f,
                file_index=idx,
                auto_escalate=False,
                progress_callback=_stage_progress
            )
        except Exception as e:
            TerminalStatus.finish()
            _cli_echo(pipeline.config, f"  ❌ Error processing {f.name}: {e}")
            continue
        finally:
            TerminalStatus.finish()

        if not item:
            _cli_echo(pipeline.config, f"  ⚠️ Skipped or locked: {f.name}")
            continue

        staged_items.append(item)
        res = item.match_result
        status_icon = "✅" if res.is_verified else "⚠️"
        _cli_echo(pipeline.config, f"  {status_icon} Matched: {res.title} ({res.year}) - Confidence: {int(res.confidence * 100)}%")
        if res.confidence_breakdown:
            _cli_echo(pipeline.config, f"     Evidence: {res.confidence_breakdown.summary_str()}")
        _cli_echo(pipeline.config, f"     Method: {res.method}")
        _cli_echo(pipeline.config, f"     Staged To: {item.staged_dir} [UID: {item.working_uid}]")
        _cli_echo(pipeline.config, f"     Subtitle Suite: {', '.join(item.subtitles_generated) if item.subtitles_generated else 'None'}")
        if item.subtitles_failed:
            _cli_echo(pipeline.config, f"     ⚠️ Subtitle Failures: {', '.join(item.subtitles_failed)} (manual extraction/replacement recommended)")
        elif item.asr_fallback_used:
            _cli_echo(pipeline.config, f"     ⚠️ Subtitle Notice: Embedded subtitles failed; generated via faster-whisper ASR fallback")
        if item.is_dual_staged:
            _cli_echo(pipeline.config, f"     Dual-Staged Targets: {len(item.secondary_staged_dirs)} additional folder(s)")

    # Batch Escalation Pass for Unverified Items (< threshold)
    cfg_ai_mode = str(getattr(pipeline.config, "ai_escalation_mode", "tiered") or "tiered").strip().lower()
    unverified = [it for it in staged_items if not it.match_result.is_verified or it.match_result.requires_escalation]
    if unverified and cfg_ai_mode not in ("manual", "off", "none", "disabled"):
        _cli_echo(pipeline.config, f"[Antigravity Batch] Escalating {len(unverified)} unverified item(s) in a single micro-brief...")
        items_payload = []
        for it in unverified:
            clean_t, _ = pipeline.clean_title_from_path(it.source_path)
            b_key = f"{it.source_path.name}#{it.working_uid}" if it.working_uid else it.source_path.name
            items_payload.append({
                "key": b_key,
                "hint": clean_t,
                "filename": it.source_path.name,
                "runtime_seconds": it.runtime_seconds,
                "dialogue_samples": it.dialogue_samples,
                "candidates": it.match_result.candidates_ranked
            })
        batch_brief = pipeline.antigravity.build_batch_micro_prompt(items_payload)
        try:
            batch_responses = pipeline.antigravity.consult_batch(
                batch_brief,
                progress_callback=lambda msg, pct: (
                    TerminalStatus.update(
                        f"   ⏳ [Batch Escalation • Overall {int(pct):3d}%] "
                        f"{re.sub(r'\\s*\\(\\d{1,3}%\\)\\s*$', '', str(msg or '')).strip()}"
                    )
                    if TerminalStatus.is_tty()
                    else None
                ),
                current_pct=90.0
            )
        except TypeError:
            batch_responses = pipeline.antigravity.consult_batch(batch_brief)
        finally:
            TerminalStatus.finish()

        for it in unverified:
            b_key = f"{it.source_path.name}#{it.working_uid}" if it.working_uid else it.source_path.name
            resp = batch_responses.get(b_key) or batch_responses.get(it.source_path.name)
            if resp and resp.get("confidence", 0) >= pipeline.config.confidence_threshold:
                matched_id = str(resp.get("matched_id", "") or "").strip()
                if not matched_id or matched_id in ("Unknown", "NONE", "null", "None"):
                    continue
                selected_cand = None
                for c in it.match_result.candidates_ranked:
                    c_id = str(c.get("id") or f"S{(c.get('season_number') or 0):02d}E{(c.get('episode_number') or 0):02d}")
                    if c_id == matched_id or str(c.get("episode_number")) == matched_id:
                        selected_cand = c
                        break

                if selected_cand:
                    if not it.match_result.is_movie:
                        if "show_title" in selected_cand:
                            it.match_result.title = selected_cand["show_title"]
                        elif resp.get("show_title"):
                            it.match_result.title = resp["show_title"]
                        if "year" in selected_cand and selected_cand["year"]:
                            it.match_result.year = selected_cand["year"]
                        if "season_number" in selected_cand:
                            it.match_result.season_num = selected_cand["season_number"]
                        elif resp.get("season_number") is not None:
                            it.match_result.season_num = resp["season_number"]
                        if "episode_number" in selected_cand:
                            it.match_result.episode_num = selected_cand["episode_number"]
                        elif resp.get("episode_number") is not None:
                            it.match_result.episode_num = resp["episode_number"]
                        if "title" in selected_cand:
                            it.match_result.episode_title = selected_cand["title"]
                        elif "name" in selected_cand:
                            it.match_result.episode_title = selected_cand["name"]
                    else:
                        if "title" in selected_cand:
                            it.match_result.title = selected_cand["title"]
                        if "year" in selected_cand:
                            it.match_result.year = selected_cand["year"]

                    it.match_result.tmdb_id = resp.get("tmdb_id") or selected_cand.get("tmdb_id")
                    it.match_result.tvdb_id = resp.get("tvdb_id") or selected_cand.get("tvdb_id")
                    it.match_result.confidence = resp["confidence"]
                    it.match_result.is_verified = True
                    it.match_result.method = f"Antigravity Batch Micro-Brief ({resp.get('reasoning', '')[:60]}...)"
                    it.match_result.requires_escalation = False
                    if it.match_result.confidence_breakdown:
                        it.match_result.confidence_breakdown.final_score = it.match_result.confidence
                        it.match_result.confidence_breakdown.verdict = "AUTO_MATCH"
                        it.match_result.confidence_breakdown.escalation_reasoning = resp.get("reasoning", "")
                    pipeline.restage_item(it, it.match_result)
                    _cli_echo(pipeline.config, f"  ✅ Re-resolved {it.source_path.name} -> {it.match_result.title} ({int(it.match_result.confidence * 100)}%) [TMDB: {it.match_result.tmdb_id}, TVDB: {it.match_result.tvdb_id}]")

        # Tier 2 -> Tier 3 Deep Escalation for any items still below threshold when ai_escalation_mode == 'tiered'
        still_unverified = [it for it in unverified if not it.match_result.is_verified]
        if still_unverified and cfg_ai_mode == "tiered":
            _cli_echo(
                pipeline.config,
                f"[Antigravity Tiered AI] Escalating {len(still_unverified)} remaining sub-threshold item(s) through Tier 2 -> Tier 3...",
            )
            for it in still_unverified:
                clean_t, _ = pipeline.clean_title_from_path(it.source_path)
                _, disc_tag, _ = pipeline.prober.extract_tags_from_name(it.source_path.name)
                single_brief = pipeline.antigravity.build_micro_prompt(
                    show_or_movie_hint=clean_t,
                    filename=it.source_path.name,
                    runtime_seconds=it.runtime_seconds,
                    dialogue_samples=it.dialogue_samples,
                    candidates=it.match_result.candidates_ranked,
                    disc_tag=disc_tag,
                )
                try:
                    t_res = pipeline.antigravity.consult(
                        single_brief,
                        escalation_mode="tiered",
                        target_confidence=pipeline.config.confidence_threshold,
                        source_path=it.source_path,
                        staged_dir=it.staged_dir,
                        tmdb_client=pipeline.tmdb,
                    )
                except TypeError:
                    t_res = pipeline.antigravity.consult(single_brief)
                t_mid = str(t_res.get("matched_id", "") or "").strip()
                t_conf = float(t_res.get("confidence", 0.0) or 0.0)
                t_cand = t_res.get("matched_candidate") if isinstance(t_res.get("matched_candidate"), dict) else None
                if t_cand is None and t_mid not in ("", "Unknown", "NONE", "null", "None"):
                    for c in it.match_result.candidates_ranked:
                        c_id = str(c.get("id") or f"S{(c.get('season_number') or 0):02d}E{(c.get('episode_number') or 0):02d}")
                        if c_id == t_mid or str(c.get("episode_number")) == t_mid:
                            t_cand = c
                            break
                if t_cand is not None and t_conf >= pipeline.config.confidence_threshold:
                    if "is_movie" in t_cand and t_cand["is_movie"] is not None:
                        it.match_result.is_movie = bool(t_cand["is_movie"])
                    if not it.match_result.is_movie:
                        if t_cand.get("show_title"):
                            it.match_result.title = t_cand["show_title"]
                        if t_cand.get("year"):
                            it.match_result.year = t_cand["year"]
                        if t_cand.get("season_number") is not None:
                            it.match_result.season_num = t_cand["season_number"]
                        if t_cand.get("episode_number") is not None:
                            it.match_result.episode_num = t_cand["episode_number"]
                        if t_cand.get("title") or t_cand.get("name"):
                            it.match_result.episode_title = t_cand.get("title") or t_cand.get("name")
                    else:
                        if t_cand.get("title"):
                            it.match_result.title = t_cand["title"]
                        if t_cand.get("year"):
                            it.match_result.year = t_cand["year"]
                        it.match_result.season_num = None
                        it.match_result.episode_num = None
                        it.match_result.episode_title = None
                    it.match_result.tmdb_id = t_res.get("tmdb_id") or t_cand.get("tmdb_id")
                    it.match_result.tvdb_id = t_res.get("tvdb_id") or t_cand.get("tvdb_id")
                    it.match_result.confidence = t_conf
                    it.match_result.is_verified = True
                    it.match_result.requires_escalation = False
                    tier_lbl = t_res.get("tier_label") or "Antigravity Tiered AI"
                    it.match_result.method = f"{tier_lbl} ({str(t_res.get('reasoning', ''))[:60]}...)"
                    pipeline.restage_item(it, it.match_result)
                    _cli_echo(
                        pipeline.config,
                        f"  ✅ [{tier_lbl}] Re-resolved {it.source_path.name} -> {it.canonical_stem} ({int(t_conf * 100)}%)",
                    )

    # Optional Auto-Promotion
    if auto_promote:
        for item in staged_items:
            if item.match_result.is_verified:
                _cli_echo(pipeline.config, f"     🚀 Auto-Promoting {item.staged_mkv.name} to Processed...")
                pipeline.promote_staged_item(item)

    # Print Run Completion Report
    _cli_echo(pipeline.config, "=======================================================")
    _cli_echo(pipeline.config, " Run Completion Report")
    _cli_echo(pipeline.config, "=======================================================")
    for item in staged_items:
        res = item.match_result
        _cli_echo(pipeline.config, f"• Target Video: {item.staged_mkv.name}")
        _cli_echo(pipeline.config, f"  Canonical Stem: {item.canonical_stem}")
        _cli_echo(pipeline.config, f"  Staging Path: {item.staged_dir}")
        _cli_echo(pipeline.config, f"  Working UID: {item.working_uid}")
        _cli_echo(pipeline.config, f"  Confidence: {int(res.confidence * 100)}% ({'Verified' if res.is_verified else 'Review Needed'})")
        if res.confidence_breakdown:
            _cli_echo(pipeline.config, f"  Evidence Breakdown: {res.confidence_breakdown.summary_str()}")
        _cli_echo(pipeline.config, f"  Method: {res.method}")
        _cli_echo(pipeline.config, f"  Subtitle Suite: {', '.join(item.subtitles_generated) if item.subtitles_generated else 'None'}")
        if item.subtitles_failed:
            _cli_echo(pipeline.config, f"  ⚠️ Subtitle Failures: {', '.join(item.subtitles_failed)} (manual extraction/replacement recommended)")
        elif item.asr_fallback_used:
            _cli_echo(pipeline.config, f"  ⚠️ Subtitle Notice: Embedded subtitles failed; generated via faster-whisper ASR fallback")
        _cli_echo(pipeline.config, f"  Original Source: {item.source_path.name}")
        _cli_echo(pipeline.config, "  ---------------------------------------------------")


@app.command()
def promote(
    all_verified: bool = typer.Option(True, "--all", help="Promote all >=90% verified staged items"),
    force: bool = typer.Option(False, "--force", "-f", help="Force promotion regardless of confidence verification"),
    keep_source: Optional[bool] = typer.Option(None, "--keep-source/--delete-source", help="Preserve raw source rip on promote instead of deleting it"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview staged items that would be promoted without modifying Processed/ or source rips"),
):
    """Atomically promotes verified staged items into Processed/ and safely clears raw source rips."""
    pipeline = MediaPipeline(config=_load_cli_config())
    if keep_source is not None:
        pipeline.config.keep_source_on_promote = bool(keep_source)
        if not dry_run:
            pipeline.config.save()
    staged_items = pipeline.load_staged_items()

    if not staged_items:
        _cli_echo(pipeline.config, f"No staged items found in {pipeline.config.staging_dir}.")
        return

    to_promote = [it for it in staged_items if it.match_result.is_verified or force]
    skipped = [it for it in staged_items if it not in to_promote]

    if not to_promote:
        _cli_echo(pipeline.config, f"Found {len(staged_items)} item(s) in staging, but none are verified (>=90% confidence).")
        _cli_echo(pipeline.config, "Pass --force / -f to promote unverified items.")
        return

    if dry_run:
        _cli_echo(
            pipeline.config,
            f"[Dry-Run] Would promote {len(to_promote)} item(s) to {pipeline.config.processed_dir} "
            f"(Skipped: {len(skipped)}):",
        )
        for it in to_promote:
            _cli_echo(pipeline.config, f"  • {it.staged_mkv.name} -> {it.canonical_stem}.mkv ({int(it.match_result.confidence * 100)}%)")
        return

    _cli_echo(pipeline.config, f"\n=======================================================")
    _cli_echo(pipeline.config, f" Promoting {len(to_promote)} item(s) to {pipeline.config.processed_dir}")
    _cli_echo(pipeline.config, f"=======================================================\n")

    total_prom = len(to_promote)
    for idx, it in enumerate(to_promote, start=1):
        _cli_echo(pipeline.config, f"• [Promoting {idx}/{total_prom}] {it.staged_mkv.name} -> {it.canonical_stem}.mkv")
        _cli_echo(pipeline.config, f"  Confidence: {int(it.match_result.confidence * 100)}%")
        if it.is_dual_staged:
            _cli_echo(pipeline.config, f"  Dual-Staged Targets: {len(it.secondary_staged_dirs)} additional folder(s)")
        pipeline.promote_staged_item(it)
        if pipeline.config.keep_source_on_promote:
            _cli_echo(pipeline.config, f"  ✅ Safely promoted (raw source preserved): {it.source_path.name}")
        else:
            _cli_echo(pipeline.config, f"  ✅ Safely promoted & purged source: {it.source_path.name}")

    if skipped:
        _cli_echo(pipeline.config, f"\n⚠️ Skipped {len(skipped)} unverified item(s). Use --force / -f to promote them.")

    _cli_echo(pipeline.config, f"\nPromotion run complete.")


@app.command()
def split(
    file: Path = typer.Argument(..., help="Path to compilation MKV file to split"),
    chapters: str = typer.Option(..., "--chapters", "-c", help="Comma-separated chapter numbers to split at, e.g. '7' or '4,8,12'"),
    output: Optional[Path] = typer.Option(None, "--output", "-o", help="Output directory for split segments"),
    scratch: Optional[str] = typer.Option(None, "--scratch", "-w", help="High-speed NVMe scratch/working directory (anti-thrashing)")
):
    """Manually splits a compilation MKV losslessly at the specified chapter marks."""
    pipeline = MediaPipeline(config=_load_cli_config())
    if scratch:
        pipeline.config.set_scratch_dir(Path(scratch), persist=True)
    if not file.exists():
        _cli_echo(pipeline.config, f"Error: File does not exist: {file}")
        raise typer.Exit(1)

    try:
        chapter_nums = [int(c.strip()) for c in chapters.split(",") if c.strip()]
    except ValueError:
        _cli_echo(pipeline.config, "Error: --chapters must be a comma-separated list of integers (e.g. '7' or '4,8,12')")
        raise typer.Exit(1)

    out_dir = output or (file.parent / f"{file.stem}_splits")
    out_dir.mkdir(parents=True, exist_ok=True)

    _cli_echo(pipeline.config, f"Splitting {file.name} at chapter(s) {chapter_nums} into {out_dir}...")
    parts = pipeline.splitter.split_by_chapters(
        mkv_path=file,
        split_chapter_numbers=chapter_nums,
        output_dir=out_dir,
        output_prefix=file.stem
    )
    _cli_echo(pipeline.config, f"✅ Generated {len(parts)} split segment(s):")
    for p in parts:
        _cli_echo(pipeline.config, f"  • {p.name} ({round(p.stat().st_size / (1024**2), 1)} MB)")


@app.command()
def watch(
    source: Optional[str] = typer.Option(None, "--source", "-s", help="Source folder path to watch"),
    scratch: Optional[str] = typer.Option(None, "--scratch", "-w", help="High-speed NVMe scratch/working directory (anti-thrashing)"),
    threshold: Optional[float] = typer.Option(None, "--threshold", "-t", help="Confidence threshold for auto-match vs escalation (0.50-0.99 or 50-99)"),
    auto_promote: bool = typer.Option(False, "--auto-promote", help="Hands-free auto-promotion of verified rips"),
    subtitles: Optional[str] = typer.Option(None, "--subtitles", help="Subtitle generation mode: full | primary | off"),
    no_subtitles: bool = typer.Option(False, "--no-subtitles", help="Shortcut for --subtitles off"),
    deep_scan: Optional[bool] = typer.Option(None, "--deep-scan/--fast-match", help="Force full dialogue/OCR verification instead of Fast-Path Name+Runtime matching"),
    priority: Optional[str] = typer.Option(None, "--priority", help="Subprocess CPU & Disk I/O priority: normal | below_normal | high"),
    ai_mode: Optional[str] = typer.Option(None, "--ai-mode", help="Antigravity AI escalation mode: tiered (Tier 1->2->3/4) | tier4 (Uncapped Tier 4) | micro (Tier 1 frugal) | manual (off)"),
    tier4_auto: Optional[bool] = typer.Option(None, "--tier4-auto/--no-tier4-auto", help="Automatically escalate < threshold holdouts into Uncapped Tier 4 non-destructive deep forensics"),
    asr_fallback: Optional[bool] = typer.Option(None, "--asr-fallback/--no-asr-fallback", help="Enable or disable local faster-whisper ASR fallback"),
    auto_split: Optional[bool] = typer.Option(None, "--auto-split/--no-auto-split", help="Enable or disable automatic splitting of multi-episode compilation rips"),
    keep_source: Optional[bool] = typer.Option(None, "--keep-source/--delete-source", help="Preserve raw source rip on promote instead of deleting it"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Validate watch directory and seeded staging count without starting persistent observer"),
):
    """Starts the background folder watcher with 30s stability and lock verification."""
    cfg = _load_cli_config()
    persist_cfg = not dry_run
    if threshold is not None:
        cfg.set_confidence_threshold(threshold, persist=persist_cfg)
    if scratch:
        cfg.set_scratch_dir(Path(scratch), persist=persist_cfg)
    if no_subtitles:
        cfg.set_subtitle_mode("off", persist=persist_cfg)
    elif subtitles is not None:
        cfg.set_subtitle_mode(subtitles, persist=persist_cfg)
    if deep_scan is not None:
        cfg.deep_scan = bool(deep_scan)
    if priority is not None:
        cfg.set_process_priority(priority, persist=persist_cfg)
    if ai_mode is not None:
        cfg.set_ai_escalation_mode(ai_mode, persist=persist_cfg)
    if tier4_auto is not None:
        cfg.enable_tier4_auto = bool(tier4_auto)
    if asr_fallback is not None:
        cfg.enable_asr_fallback = bool(asr_fallback)
    if auto_split is not None:
        cfg.enable_auto_split = bool(auto_split)
    if keep_source is not None:
        cfg.keep_source_on_promote = bool(keep_source)
    if source:
        cfg.source_dir = Path(source)
        cfg.staging_dir = cfg.source_dir / ".staging"
    if persist_cfg:
        cfg.save()

    watcher = MediaWatcher(config=cfg, auto_promote=auto_promote)
    watch_path = Path(source) if source else watcher.config.source_dir
    if dry_run:
        seeded = watcher.seed_from_staging()
        watcher.handler.stop()
        _cli_echo(cfg, f"[Dry-Run] Watcher pre-flight OK on {watch_path} ({seeded} already-staged item(s) seeded).")
        return
    if hasattr(watcher.config, "clean_scratch_and_orphans"):
        watcher.config.clean_scratch_and_orphans(max_age_hours=12.0)
    watcher.start(watch_path)
    typer.echo(format_console_log("Press Ctrl+C to terminate watcher.", level="INFO"))
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        watcher.stop()


@app.command()
def clean(
    max_age_hours: float = typer.Option(0.0, "--max-age-hours", help="Only remove scratch files and orphan staging folders older than this many hours (0 = all)"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Report files/folders that would be cleaned without deleting them")
):
    """Purges leftover scratch files (.wav, .sup, .sub, .idx, .srt) and orphaned staging folders without .staged_meta.json."""
    cfg = _load_cli_config()
    stats = cfg.clean_scratch_and_orphans(max_age_hours=max_age_hours, dry_run=dry_run)
    mb_freed = round(stats.get("bytes_freed", 0) / (1024 * 1024), 2)
    mode_prefix = "[Dry-Run] " if dry_run else ""
    _cli_echo(
        cfg,
        f"{mode_prefix}[Cleanup] Removed {stats.get('scratch_files_removed', 0)} scratch file(s) and "
        f"{stats.get('orphan_dirs_removed', 0)} orphan staging folder(s) ({mb_freed} MB reclaimed)."
    )


@app.command(name="install-shortcuts")
def install_shortcuts():
    """Creates or updates Windows Start Menu and launcher shortcuts with Redroom's custom icon."""
    cfg = _load_cli_config()
    res = ensure_windows_shortcuts()
    if res.get("ok"):
        for lnk in res.get("created", []):
            _cli_echo(cfg, f"✅ Shortcut updated with custom Redroom icon: {lnk}")
    else:
        _cli_echo(cfg, "⚠️ Could not create or update Windows shortcuts.")


@app.command()
def serve(
    host: Optional[str] = typer.Option(None, "--host", "-h", help="Bind host (default 0.0.0.0 for LAN/Tailscale access)"),
    port: Optional[int] = typer.Option(None, "--port", "-p", help="Bind port (default 5180)"),
    tray: bool = typer.Option(True, "--tray/--no-tray", help="Enable or disable the Win32 System Tray icon"),
    open_browser: bool = typer.Option(False, "--open/--no-open", help="Open the Redroom app window once ready"),
    foreground: bool = typer.Option(True, "--foreground/--daemon", help="Run in foreground or detach background daemon"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Instantiate FastAPI web app + orchestrator self-check without binding network sockets"),
):
    """Starts the Redroom Sister-App Web Dashboard server & Win32 System Tray (:5180)."""
    from redroom.web.daemon import open_desktop_window, run_foreground_server, start_daemon

    cfg = _load_cli_config()
    if host:
        cfg.web_host = host
    if port:
        cfg.web_port = int(port)
    eff_tray = bool(tray and not cfg.headless)
    eff_open = bool(open_browser and not cfg.headless)

    if dry_run:
        from redroom.web.orchestrator import RedroomWebOrchestrator
        from redroom.web.server import create_web_app

        orch = RedroomWebOrchestrator(config=cfg)
        web_app = create_web_app(config=cfg, orchestrator=orch)
        _cli_echo(
            cfg,
            f"[Dry-Run] Redroom Web App self-check OK (Routes={len(web_app.routes)}, "
            f"Staged={len(orch.staged_items)}, Auto Watcher={'ON' if orch.watcher_active else 'OFF'}).",
        )
        return

    if foreground:
        _cli_echo(
            cfg,
            f"[Redroom Web] Serving Sister-App Dashboard on http://{cfg.web_host}:{cfg.web_port} "
            f"(Tray={'On' if eff_tray else 'Off'} • Auto Watcher=OFF)...",
        )
        run_foreground_server(
            config=cfg,
            host=cfg.web_host,
            port=cfg.web_port,
            with_tray=eff_tray,
            open_window=eff_open,
        )
    else:
        if eff_open:
            res = open_desktop_window(config=cfg, port=cfg.web_port, app_mode=True, with_tray=eff_tray)
        else:
            res = start_daemon(config=cfg, host=cfg.web_host, port=cfg.web_port, with_tray=eff_tray, wait_ready=True)
        if not res.get("ok"):
            _cli_echo(cfg, f"❌ Failed to start Redroom Web Daemon on {res.get('url')} (PID: {res.get('pid')})")
            raise typer.Exit(1)
        _cli_echo(cfg, f"✅ Redroom Web Daemon ready at {res.get('url')} (PID: {res.get('pid')})")


@app.command(name="open")
def open_dashboard(
    port: Optional[int] = typer.Option(None, "--port", "-p", help="Target daemon port (default 5180)"),
    browser: bool = typer.Option(False, "--browser/--app", help="Open in regular browser tab instead of chromeless --app window"),
    browser_tab: bool = typer.Option(False, "--browser-tab", hidden=True, help="Alias for --browser"),
    tray: bool = typer.Option(True, "--tray/--no-tray", help="Ensure Win32 System Tray icon is active"),
):
    """Starts the Redroom background daemon (if not running) and opens the chromeless desktop app window."""
    from redroom.web.daemon import open_desktop_window

    cfg = _load_cli_config()
    if port is not None:
        cfg.web_port = int(port)
    ensure_windows_shortcuts()
    use_regular_browser = bool(browser or browser_tab)
    res = open_desktop_window(
        config=cfg,
        port=cfg.web_port,
        app_mode=not use_regular_browser,
        with_tray=bool(tray and not cfg.headless),
    )
    if not res.get("ok"):
        _cli_echo(cfg, f"❌ Failed to start Redroom Web Dashboard on {res.get('url')}")
        raise typer.Exit(1)
    _cli_echo(
        cfg,
        f"✅ Redroom Web Dashboard active at {res.get('url')} "
        f"(PID: {res.get('pid')} • {'Reused' if res.get('already_running') else 'Started'})",
    )


@app.command()
def stop(
    port: Optional[int] = typer.Option(None, "--port", "-p", help="Target daemon port (default 5180)"),
):
    """Gracefully stops the background Redroom Web Daemon and System Tray icon."""
    from redroom.web.daemon import stop_daemon

    cfg = _load_cli_config()
    if port is not None:
        cfg.web_port = int(port)
    res = stop_daemon(config=cfg, port=port)
    _cli_echo(cfg, f"⏹ Redroom Web Daemon stopped on :{res.get('port', cfg.web_port)} (PID: {res.get('pid') or 'none'}).")


@app.command()
def restart(
    port: Optional[int] = typer.Option(None, "--port", "-p", help="Target daemon port (default 5180)"),
    tray: bool = typer.Option(True, "--tray/--no-tray", help="Enable or disable the Win32 System Tray icon"),
    open_browser: bool = typer.Option(False, "--open/--no-open", help="Open the Redroom app window after restart"),
):
    """Restarts the background Redroom Web Daemon."""
    from redroom.web.daemon import restart_daemon

    cfg = _load_cli_config()
    if port is not None:
        cfg.web_port = int(port)
    res = restart_daemon(
        config=cfg,
        port=port,
        with_tray=bool(tray and not cfg.headless),
        open_window=bool(open_browser and not cfg.headless),
    )
    _cli_echo(cfg, f"🔄 Redroom Web Daemon restarted at {res.get('url')} (PID: {res.get('pid')}).")


@app.command()
def status(
    port: Optional[int] = typer.Option(None, "--port", "-p", help="Target daemon port (default 5180)"),
):
    """Checks the health, PID, port, and Auto Watcher status of the Redroom Web Daemon."""
    from redroom.web.auth import detect_network_urls
    from redroom.web.daemon import get_daemon_status

    cfg = _load_cli_config()
    if port is not None:
        cfg.web_port = int(port)
    st = get_daemon_status(config=cfg, port=port)
    if st.get("running"):
        _cli_echo(
            cfg,
            f"✅ Redroom v{st.get('version')} RUNNING on {st.get('url')} "
            f"(PID: {st.get('pid')} • Auto Watcher: {'ON' if st.get('watcher_active') else 'OFF'})",
        )
        net = detect_network_urls(port=int(st.get("port") or 5180))
        if net.get("lan_urls"):
            _cli_echo(cfg, f"   LAN URL: {net['lan_urls'][0]}")
        if net.get("tailscale_urls"):
            _cli_echo(cfg, f"   Tailscale URL: {net['tailscale_urls'][0]}")
        if net.get("tailscale_https_url"):
            _cli_echo(cfg, f"   Tailscale HTTPS PWA: {net['tailscale_https_url']}")
    else:
        _cli_echo(cfg, f"⚪ Redroom Web Daemon is STOPPED (configured port :{st.get('port')}).")


@app.command()
def gui(
    port: Optional[int] = typer.Option(None, "--port", "-p", help="Target daemon port (default 5180)"),
    hide_console: Optional[bool] = typer.Option(None, "--hide-console/--show-console", help="Hide or show the launcher terminal window"),
    ai_mode: Optional[str] = typer.Option(None, "--ai-mode", help="Antigravity AI escalation mode: tiered | tier4 | micro | manual"),
    browser: bool = typer.Option(False, "--browser/--app", help="Open in default browser tab instead of chromeless --app window"),
):
    """Launches the Redroom Sister-App Web Dashboard (chromeless desktop window + Win32 System Tray)."""
    if hide_console is not None or ai_mode is not None or port is not None:
        cfg = _load_cli_config()
        if port is not None:
            cfg.web_port = int(port)
        if hide_console is not None:
            cfg.hide_console_window = bool(hide_console)
        if ai_mode is not None:
            cfg.set_ai_escalation_mode(ai_mode, persist=False)
        cfg.save()
        if hide_console is not None:
            set_console_window_visibility(bool(hide_console))
    from redroom.ui.gui import launch_gui
    launch_gui(app_mode=not browser)


@app.command("multipart-normalize")
def multipart_normalize_cmd(
    directory: Path = typer.Argument(..., help="Directory containing multi-part MKV/SRT files to normalize to Plex terminal `* - * ptX.ext` format."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview renames without modifying files on disk."),
):
    """Normalizes non-standard multi-part filenames in a directory to strict Plex terminal `* - * ptX.ext` format."""
    from redroom.core.multipart import normalize_multipart_directory

    cfg = _load_cli_config()
    res = normalize_multipart_directory(directory, dry_run=dry_run)
    _cli_echo(
        cfg,
        f"[Multipart Normalize] {res.get('status')} in {directory} — {len(res.get('renames', []))} rename(s) ({'dry-run' if dry_run else 'applied'}).",
    )
    for r in res.get("renames", []):
        _cli_echo(cfg, f"  • {Path(r['from']).name} -> {Path(r['to']).name}")


@app.command("multipart-merge")
def multipart_merge_cmd(
    parts: list[Path] = typer.Argument(..., help="Ordered list of multi-part MKV files (pt1, pt2, ...) to merge losslessly."),
    output: Optional[Path] = typer.Option(None, "--output", "-o", help="Optional output MKV path (defaults to consolidated stem without ptX)."),
    delete_parts: bool = typer.Option(False, "--delete-parts", help="Remove source ptX files after verified lossless merge."),
):
    """Losslessly merges split multi-part MKVs (`pt1`, `pt2`, ...) and shifts/concatenates their `.srt` sidecars."""
    from redroom.core.multipart import merge_multipart_media_group

    cfg = _load_cli_config()
    res = merge_multipart_media_group(
        part_paths=parts,
        output_path=output,
        config=cfg,
        delete_source_parts=delete_parts,
    )
    _cli_echo(
        cfg,
        f"[Multipart Merge] {res.get('status')}: {res.get('output_path') or res.get('error', '')}",
    )


if __name__ == "__main__":
    app()
