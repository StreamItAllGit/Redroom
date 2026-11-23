"""Typer-powered command-line interface for Redroom."""
import json
import os
import re
import signal
import sys
import time
from pathlib import Path
from typing import Any, Optional

import typer

# Reconfigure stdout for UTF-8 Windows terminal safety
try:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
except (AttributeError, OSError, ValueError):
    pass

from foundation_core.automation import (
    AUTOMATION_DISABLED_EXIT_CODE,
    AutomationDisabledError,
    AutomationLoopbackServer,
    AutomationServerOptions,
    parse_automation_cli_args,
)
from foundation_core.sandbox_seam import (
    CONTAINMENT_EXIT_CODE,
    SandboxContainmentError,
    assert_sandbox_path_if_active,
    is_containment_violation,
)

from redroom import __version__
from redroom.core.config import (
    CONFIG,
    RedroomConfig,
    configure_runtime_environment,
    format_console_log,
)
from redroom.core.pipeline import MediaPipeline, StagedItem
from redroom.core.shortcuts import ensure_windows_shortcuts, set_console_window_visibility
from redroom.core.terminal import TerminalStatus
from redroom.core.watcher import MediaWatcher

app = typer.Typer(help="Redroom — Autonomous Media Processing & Episode Matching Engine")
_CLI_ACTIVE_CONFIGS: list[RedroomConfig] = []
_TRUTHY_FLAGS = frozenset({"1", "true", "yes", "on"})


def _enforce_sandbox_paths(*paths: Any) -> None:
    """Fails closed (ExitCode=3) if any explicit CLI path escapes an active sandbox."""
    for raw in paths:
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            continue
        try:
            assert_sandbox_path_if_active(raw)
        except Exception as exc:
            if isinstance(exc, SandboxContainmentError) or is_containment_violation(exc):
                _safe_echo(f"[Redroom Containment] {exc}")
                raise typer.Exit(code=CONTAINMENT_EXIT_CODE) from exc
            raise


def _is_test_automation_authorized() -> bool:
    """Checks build meta or dev env gating; release builds without testAutomation=true fail closed."""
    pkg_root = Path(__file__).resolve().parents[2]
    candidates: list[Path] = []
    if env_root := os.environ.get("REDROOM_INSTALL_ROOT", "").strip():
        candidates.extend([Path(env_root) / "app" / "_build_meta.json", Path(env_root) / "_build_meta.json"])
    candidates.extend([
        Path(sys.executable).resolve().parent / "_build_meta.json",
        pkg_root / "_build_meta.json",
        pkg_root.parent / "_build_meta.json",
    ])
    for meta_path in candidates:
        if meta_path.is_file():
            try:
                parsed = json.loads(meta_path.read_text(encoding="utf-8"))
                return isinstance(parsed, dict) and parsed.get("testAutomation") is True
            except Exception:
                return False
    if pkg_root.name.lower() == "app" and (pkg_root.parent / "Redroom.exe").exists():
        return False
    return any(
        os.environ.get(k, "").strip().lower() in _TRUTHY_FLAGS
        for k in ("REDROOM_TEST_AUTOMATION", "FOUNDATION_TEST_AUTOMATION")
    )


def _resolve_automation_options(
    automation_port: Optional[int],
    automation_token: Optional[str],
    *,
    data_dir: Optional[Path] = None,
) -> Optional[AutomationServerOptions]:
    if automation_port is None:
        return None
    argv = ["--automation-port", str(automation_port)]
    if automation_token:
        argv.extend(["--automation-token", automation_token])
    try:
        return parse_automation_cli_args(
            "redroom",
            argv,
            allow_automation=_is_test_automation_authorized(),
            allowed_snapshot_root=Path(data_dir).resolve() if data_dir is not None else None,
        )
    except (AutomationDisabledError, ValueError) as exc:
        _safe_echo(f"[Redroom Automation] {exc}")
        raise typer.Exit(code=AUTOMATION_DISABLED_EXIT_CODE) from exc


def _load_cli_config() -> RedroomConfig:
    try:
        loaded = RedroomConfig.load()
    except Exception as exc:
        if isinstance(exc, SandboxContainmentError) or is_containment_violation(exc):
            _safe_echo(f"[Redroom Containment] {exc}")
            raise typer.Exit(code=CONTAINMENT_EXIT_CODE) from exc
        raise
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
    """Safely writes to stdout when attached; suppresses OSError on detached Windows handles."""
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


@app.callback(invoke_without_command=True)
def _main_callback(
    ctx: typer.Context,
    version: Optional[bool] = typer.Option(None, "--version", "-V", callback=_version_callback, is_eager=True, help="Show the Redroom version and exit."),
    data_dir: Optional[Path] = typer.Option(None, "--data-dir", help="Isolated runtime data directory (roots rips, .staging, processed, scratch, cache, config, logs)."),
    config_file: Optional[Path] = typer.Option(None, "--config", help="Explicit path to config.json (overrides default config path)."),
    log_dir: Optional[Path] = typer.Option(None, "--log-dir", help="Explicit directory for redroom.log and daily rotated logs."),
    tray_only: bool = typer.Option(False, "--tray-only", help="Run in tray/background mode without auto-opening a browser window."),
    migrate_legacy: bool = typer.Option(False, "--migrate-legacy", help="Opt in to importing legacy home-directory state during startup."),
    managed_by_suite: bool = typer.Option(False, "--managed-by-suite", help="Run hosted inside a parent suite supervisor without standalone tray."),
    managed_by_mother: bool = typer.Option(False, "--managed-by-mother", hidden=True, help="Alias for --managed-by-suite."),
    suite_id: Optional[str] = typer.Option(None, "--suite-id", help="Parent suite identifier passed by a supervisor host."),
    bind: Optional[str] = typer.Option(None, "--bind", help="Override bind host address (e.g., 127.0.0.1)."),
    port: Optional[int] = typer.Option(None, "--port", "-p", hidden=True, help="Override web dashboard port."),
    automation_port: Optional[int] = typer.Option(None, "--automation-port", help="Opt-in loopback automation server port (test builds only)."),
    automation_token: Optional[str] = typer.Option(None, "--automation-token", hidden=True, help="Bearer token for --automation-port."),
):
    """Redroom CLI entrypoint."""
    ctx.call_on_close(_close_cli_configs)
    _enforce_sandbox_paths(data_dir, config_file, log_dir)
    suite_mode = bool(managed_by_suite or managed_by_mother)
    if suite_mode:
        os.environ["REDROOM_MANAGED_BY_SUITE"] = "1"
        os.environ["REDROOM_MANAGED_BY_MOTHER"] = "1"
    if suite_id:
        os.environ["REDROOM_SUITE_ID"] = suite_id
    if bind:
        os.environ["REDROOM_BIND_HOST"] = bind
    auto_opts = _resolve_automation_options(automation_port, automation_token, data_dir=data_dir)
    ctx.obj = {
        "bind": bind,
        "port": port,
        "managed_by_suite": suite_mode,
        "suite_id": suite_id,
        "automation_options": auto_opts,
    }
    if any((data_dir is not None, config_file is not None, log_dir is not None, tray_only, migrate_legacy)):
        try:
            configure_runtime_environment(
                data_dir=data_dir,
                config_file=config_file,
                log_dir=log_dir,
                tray_only=True if tray_only else None,
                migrate_legacy=True if migrate_legacy else None,
            )
        except Exception as exc:
            if isinstance(exc, SandboxContainmentError) or is_containment_violation(exc):
                _safe_echo(f"[Redroom Containment] {exc}")
                raise typer.Exit(code=CONTAINMENT_EXIT_CODE) from exc
            raise
    if ctx.invoked_subcommand is None:
        if any((suite_mode, bind is not None, port is not None, auto_opts is not None, suite_id is not None)):
            serve(ctx=ctx, host=bind, port=port, tray=not suite_mode, open_browser=False, foreground=True, dry_run=False,
                  managed_by_suite=suite_mode, managed_by_mother=False, suite_id=suite_id, bind=bind,
                  automation_port=automation_port, automation_token=automation_token)
        else:
            _safe_echo(ctx.get_help())
            raise typer.Exit(0)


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


def _apply_pipeline_cli_opts(
    cfg: RedroomConfig, *, persist: bool, source: Optional[str] = None, scratch: Optional[str] = None,
    threshold: Optional[float] = None, subtitles: Optional[str] = None, no_subtitles: bool = False,
    deep_scan: Optional[bool] = None, priority: Optional[str] = None, ai_mode: Optional[str] = None,
    tier4_auto: Optional[bool] = None, asr_fallback: Optional[bool] = None, auto_split: Optional[bool] = None,
    keep_source: Optional[bool] = None,
) -> None:
    """Applies shared stage/watch CLI overrides cleanly to a RedroomConfig instance."""
    if threshold is not None:
        cfg.set_confidence_threshold(threshold, persist=persist)
    if scratch:
        cfg.set_scratch_dir(Path(scratch), persist=persist)
    if no_subtitles:
        cfg.set_subtitle_mode("off", persist=persist)
    elif subtitles is not None:
        cfg.set_subtitle_mode(subtitles, persist=persist)
    if deep_scan is not None:
        cfg.deep_scan = bool(deep_scan)
    if priority is not None:
        cfg.set_process_priority(priority, persist=persist)
    if ai_mode is not None:
        cfg.set_ai_escalation_mode(ai_mode, persist=persist)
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
    if persist:
        cfg.save()


def _apply_ai_match_candidate(pipeline: MediaPipeline, item: StagedItem, cand: dict[str, Any], resp: dict[str, Any], conf: float, method_lbl: str, *, clear_episode_on_movie: bool = False) -> None:
    """Applies a verified AI candidate match onto a staged item and updates staging."""
    mr = item.match_result
    if clear_episode_on_movie and "is_movie" in cand and cand["is_movie"] is not None:
        mr.is_movie = bool(cand["is_movie"])
    if not mr.is_movie:
        if cand.get("show_title") or resp.get("show_title"):
            mr.title = cand.get("show_title") or resp["show_title"]
        if cand.get("year"):
            mr.year = cand["year"]
        if cand.get("season_number") is not None or resp.get("season_number") is not None:
            mr.season_num = cand["season_number"] if "season_number" in cand else resp["season_number"]
        if cand.get("episode_number") is not None or resp.get("episode_number") is not None:
            mr.episode_num = cand["episode_number"] if "episode_number" in cand else resp["episode_number"]
        if cand.get("title") or cand.get("name"):
            mr.episode_title = cand.get("title") or cand.get("name")
    else:
        if cand.get("title"):
            mr.title = cand["title"]
        if cand.get("year"):
            mr.year = cand["year"]
        if clear_episode_on_movie:
            mr.season_num = mr.episode_num = mr.episode_title = None
    mr.tmdb_id = resp.get("tmdb_id") or cand.get("tmdb_id")
    mr.tvdb_id = resp.get("tvdb_id") or cand.get("tvdb_id")
    mr.confidence = conf
    mr.is_verified = True
    mr.requires_escalation = False
    mr.method = f"{method_lbl} ({str(resp.get('reasoning', ''))[:60]}...)"
    if mr.confidence_breakdown and method_lbl.startswith("Antigravity Batch"):
        mr.confidence_breakdown.final_score = conf
        mr.confidence_breakdown.verdict = "AUTO_MATCH"
        mr.confidence_breakdown.escalation_reasoning = resp.get("reasoning", "")
    pipeline.restage_item(item, mr)


@app.command()
def scan(
    source: Optional[str] = typer.Option(None, "--source", "-s", help="Source folder path"),
    scratch: Optional[str] = typer.Option(None, "--scratch", "-w", help="High-speed NVMe scratch/working directory (anti-thrashing)"),
    threshold: Optional[float] = typer.Option(None, "--threshold", "-t", help="Confidence threshold for auto-match vs escalation (0.50-0.99 or 50-99)"),
):
    """Scans the source directory and lists unparsed rip candidates."""
    _enforce_sandbox_paths(source, scratch)
    pipeline = MediaPipeline(config=_load_cli_config())
    _apply_pipeline_cli_opts(pipeline.config, persist=bool(threshold is not None or scratch or source), source=source, scratch=scratch, threshold=threshold)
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
    _enforce_sandbox_paths(source, scratch)
    pipeline = MediaPipeline(config=_load_cli_config())
    _apply_pipeline_cli_opts(
        pipeline.config, persist=not dry_run, source=source, scratch=scratch, threshold=threshold,
        subtitles=subtitles, no_subtitles=no_subtitles, deep_scan=deep_scan, priority=priority,
        ai_mode=ai_mode, tier4_auto=tier4_auto, asr_fallback=asr_fallback, auto_split=auto_split, keep_source=keep_source,
    )
    if hasattr(pipeline.config, "clean_scratch_and_orphans"):
        cleaned = pipeline.config.clean_scratch_and_orphans(max_age_hours=0.0 if clean_first else 12.0, dry_run=dry_run)
        if cleaned.get("scratch_files_removed") or cleaned.get("orphan_dirs_removed"):
            _cli_echo(pipeline.config, f"{'[Dry-Run] ' if dry_run else ''}[Cleanup] Purged {cleaned['scratch_files_removed']} stale scratch file(s) and {cleaned['orphan_dirs_removed']} orphan staging folder(s).")
    src_path = Path(source) if source else pipeline.config.source_dir
    files = pipeline.scan_source(src_path)

    if dry_run:
        _cli_echo(pipeline.config, f"[Dry-Run] Redroom Stage Preview: {len(files)} candidate MKV file(s) in {src_path} (Staging: {pipeline.config.staging_dir}, Threshold: {int(pipeline.config.confidence_threshold * 100)}%)")
        for f in files:
            hint_title, hint_year = pipeline.clean_title_from_path(f)
            _cli_echo(pipeline.config, f"  • {f.name} -> hint: {hint_title}{f' ({hint_year})' if hint_year else ''}")
        return
    if not files:
        _cli_echo(pipeline.config, f"No rips found to process in {src_path}.")
        return

    _cli_echo(pipeline.config, "=======================================================")
    _cli_echo(pipeline.config, f" Redroom Pipeline Run: Processing {len(files)} item(s)")
    _cli_echo(pipeline.config, f" Scratch / Working Dir: {pipeline.config.scratch_dir}")
    _cli_echo(pipeline.config, f" Confidence Threshold: {int(pipeline.config.confidence_threshold * 100)}%")
    _cli_echo(pipeline.config, f" Options: Subtitles={pipeline.config.subtitle_mode} | Scan={'Deep' if pipeline.config.deep_scan else 'Fast'} | Priority={pipeline.config.process_priority_name} | AI={pipeline.config.ai_escalation_mode} (Tier4Auto={'On' if pipeline.config.enable_tier4_auto else 'Off'}) | ASR={'On' if pipeline.config.enable_asr_fallback else 'Off'} | Split={'On' if pipeline.config.enable_auto_split else 'Off'}")
    _cli_echo(pipeline.config, "=======================================================")

    staged_items: list[StagedItem] = []
    for idx, f in enumerate(files, start=1):
        _cli_echo(pipeline.config, f"[{idx}/{len(files)}] Processing: {f.name}...")

        def _stage_progress(msg: str, pct: float, i=idx, tot=len(files)):
            clean_msg = re.sub(r"\s*\(\d{1,3}%\)\s*$", "", str(msg or "")).strip()
            line = f"   ⏳ [File {i}/{tot} • Overall {int(pct):3d}%] {clean_msg}"
            if TerminalStatus.is_tty():
                TerminalStatus.update(line)
            elif int(pct) in (10, 25, 50, 75, 90, 100):
                _safe_echo(format_console_log(line, level="INFO"))

        try:
            item = pipeline.process_file(f, file_index=idx, auto_escalate=False, progress_callback=_stage_progress)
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
        _cli_echo(pipeline.config, f"  {'✅' if res.is_verified else '⚠️'} Matched: {res.title} ({res.year}) - Confidence: {int(res.confidence * 100)}%")
        if res.confidence_breakdown:
            _cli_echo(pipeline.config, f"     Evidence: {res.confidence_breakdown.summary_str()}")
        _cli_echo(pipeline.config, f"     Method: {res.method}")
        _cli_echo(pipeline.config, f"     Staged To: {item.staged_dir} [UID: {item.working_uid}]")
        _cli_echo(pipeline.config, f"     Subtitle Suite: {', '.join(item.subtitles_generated) if item.subtitles_generated else 'None'}")
        if item.subtitles_failed:
            _cli_echo(pipeline.config, f"     ⚠️ Subtitle Failures: {', '.join(item.subtitles_failed)} (manual extraction/replacement recommended)")
        elif item.asr_fallback_used:
            _cli_echo(pipeline.config, "     ⚠️ Subtitle Notice: Embedded subtitles failed; generated via faster-whisper ASR fallback")
        if item.is_dual_staged:
            _cli_echo(pipeline.config, f"     Dual-Staged Targets: {len(item.secondary_staged_dirs)} additional folder(s)")

    cfg_ai_mode = str(getattr(pipeline.config, "ai_escalation_mode", "tiered") or "tiered").strip().lower()
    unverified = [it for it in staged_items if not it.match_result.is_verified or it.match_result.requires_escalation]
    if unverified and cfg_ai_mode not in ("manual", "off", "none", "disabled"):
        _cli_echo(pipeline.config, f"[Antigravity Batch] Escalating {len(unverified)} unverified item(s) in a single micro-brief...")
        items_payload = [{
            "key": f"{it.source_path.name}#{it.working_uid}" if it.working_uid else it.source_path.name,
            "hint": pipeline.clean_title_from_path(it.source_path)[0],
            "filename": it.source_path.name,
            "runtime_seconds": it.runtime_seconds,
            "dialogue_samples": it.dialogue_samples,
            "candidates": it.match_result.candidates_ranked,
        } for it in unverified]
        batch_brief = pipeline.antigravity.build_batch_micro_prompt(items_payload)
        try:
            batch_responses = pipeline.antigravity.consult_batch(
                batch_brief,
                progress_callback=lambda msg, pct: TerminalStatus.update(
                    f"   ⏳ [Batch Escalation • Overall {int(pct):3d}%] {re.sub(r'\\s*\\(\\d{1,3}%\\)\\s*$', '', str(msg or '')).strip()}"
                ) if TerminalStatus.is_tty() else None,
                current_pct=90.0,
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
                selected_cand = next((
                    c for c in it.match_result.candidates_ranked
                    if str(c.get("id") or f"S{(c.get('season_number') or 0):02d}E{(c.get('episode_number') or 0):02d}") == matched_id or str(c.get("episode_number")) == matched_id
                ), None)
                if selected_cand:
                    _apply_ai_match_candidate(pipeline, it, selected_cand, resp, float(resp["confidence"]), "Antigravity Batch Micro-Brief")
                    _cli_echo(pipeline.config, f"  ✅ Re-resolved {it.source_path.name} -> {it.match_result.title} ({int(it.match_result.confidence * 100)}%) [TMDB: {it.match_result.tmdb_id}, TVDB: {it.match_result.tvdb_id}]")

        still_unverified = [it for it in unverified if not it.match_result.is_verified]
        if still_unverified and cfg_ai_mode == "tiered":
            _cli_echo(pipeline.config, f"[Antigravity Tiered AI] Escalating {len(still_unverified)} remaining sub-threshold item(s) through Tier 2 -> Tier 3...")
            for it in still_unverified:
                clean_t, _ = pipeline.clean_title_from_path(it.source_path)
                _, disc_tag, _ = pipeline.prober.extract_tags_from_name(it.source_path.name)
                single_brief = pipeline.antigravity.build_micro_prompt(
                    show_or_movie_hint=clean_t, filename=it.source_path.name, runtime_seconds=it.runtime_seconds,
                    dialogue_samples=it.dialogue_samples, candidates=it.match_result.candidates_ranked, disc_tag=disc_tag,
                )
                try:
                    t_res = pipeline.antigravity.consult(
                        single_brief, escalation_mode="tiered", target_confidence=pipeline.config.confidence_threshold,
                        source_path=it.source_path, staged_dir=it.staged_dir, tmdb_client=pipeline.tmdb,
                    )
                except TypeError:
                    t_res = pipeline.antigravity.consult(single_brief)
                t_mid = str(t_res.get("matched_id", "") or "").strip()
                t_conf = float(t_res.get("confidence", 0.0) or 0.0)
                t_cand = t_res.get("matched_candidate") if isinstance(t_res.get("matched_candidate"), dict) else None
                if t_cand is None and t_mid not in ("", "Unknown", "NONE", "null", "None"):
                    t_cand = next((
                        c for c in it.match_result.candidates_ranked
                        if str(c.get("id") or f"S{(c.get('season_number') or 0):02d}E{(c.get('episode_number') or 0):02d}") == t_mid or str(c.get("episode_number")) == t_mid
                    ), None)
                if t_cand is not None and t_conf >= pipeline.config.confidence_threshold:
                    tier_lbl = t_res.get("tier_label") or "Antigravity Tiered AI"
                    _apply_ai_match_candidate(pipeline, it, t_cand, t_res, t_conf, tier_lbl, clear_episode_on_movie=True)
                    _cli_echo(pipeline.config, f"  ✅ [{tier_lbl}] Re-resolved {it.source_path.name} -> {it.canonical_stem} ({int(t_conf * 100)}%)")

    if auto_promote:
        for item in staged_items:
            if item.match_result.is_verified:
                _cli_echo(pipeline.config, f"     🚀 Auto-Promoting {item.staged_mkv.name} to Processed...")
                pipeline.promote_staged_item(item)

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
            _cli_echo(pipeline.config, "  ⚠️ Subtitle Notice: Embedded subtitles failed; generated via faster-whisper ASR fallback")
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
        _cli_echo(pipeline.config, f"[Dry-Run] Would promote {len(to_promote)} item(s) to {pipeline.config.processed_dir} (Skipped: {len(skipped)}):")
        for it in to_promote:
            _cli_echo(pipeline.config, f"  • {it.staged_mkv.name} -> {it.canonical_stem}.mkv ({int(it.match_result.confidence * 100)}%)")
        return

    _cli_echo(pipeline.config, "\n=======================================================")
    _cli_echo(pipeline.config, f" Promoting {len(to_promote)} item(s) to {pipeline.config.processed_dir}")
    _cli_echo(pipeline.config, "=======================================================\n")
    for idx, it in enumerate(to_promote, start=1):
        _cli_echo(pipeline.config, f"• [Promoting {idx}/{len(to_promote)}] {it.staged_mkv.name} -> {it.canonical_stem}.mkv")
        _cli_echo(pipeline.config, f"  Confidence: {int(it.match_result.confidence * 100)}%")
        if it.is_dual_staged:
            _cli_echo(pipeline.config, f"  Dual-Staged Targets: {len(it.secondary_staged_dirs)} additional folder(s)")
        pipeline.promote_staged_item(it)
        msg = "Safely promoted (raw source preserved)" if pipeline.config.keep_source_on_promote else "Safely promoted & purged source"
        _cli_echo(pipeline.config, f"  ✅ {msg}: {it.source_path.name}")
    if skipped:
        _cli_echo(pipeline.config, f"\n⚠️ Skipped {len(skipped)} unverified item(s). Use --force / -f to promote them.")
    _cli_echo(pipeline.config, "\nPromotion run complete.")


@app.command()
def split(
    file: Path = typer.Argument(..., help="Path to compilation MKV file to split"),
    chapters: str = typer.Option(..., "--chapters", "-c", help="Comma-separated chapter numbers to split at, e.g. '7' or '4,8,12'"),
    output: Optional[Path] = typer.Option(None, "--output", "-o", help="Output directory for split segments"),
    scratch: Optional[str] = typer.Option(None, "--scratch", "-w", help="High-speed NVMe scratch/working directory (anti-thrashing)"),
):
    """Manually splits a compilation MKV losslessly at the specified chapter marks."""
    _enforce_sandbox_paths(file, output, scratch)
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
        output_prefix=file.stem,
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
    _enforce_sandbox_paths(source, scratch)
    cfg = _load_cli_config()
    _apply_pipeline_cli_opts(
        cfg, persist=not dry_run, source=source, scratch=scratch, threshold=threshold,
        subtitles=subtitles, no_subtitles=no_subtitles, deep_scan=deep_scan, priority=priority,
        ai_mode=ai_mode, tier4_auto=tier4_auto, asr_fallback=asr_fallback, auto_split=auto_split, keep_source=keep_source,
    )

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
    _cli_echo(cfg, "Press Ctrl+C to terminate watcher.")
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
    ctx: typer.Context,
    host: Optional[str] = typer.Option(None, "--host", "-h", help="Bind host (default 0.0.0.0 for LAN/Tailscale access)"),
    port: Optional[int] = typer.Option(None, "--port", "-p", help="Bind port (default 5180)"),
    tray: bool = typer.Option(True, "--tray/--no-tray", help="Enable or disable the Win32 System Tray icon"),
    open_browser: bool = typer.Option(False, "--open/--no-open", help="Open the Redroom app window once ready"),
    foreground: bool = typer.Option(True, "--foreground/--daemon", help="Run in foreground or detach background daemon"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Instantiate FastAPI web app + orchestrator self-check without binding sockets"),
    managed_by_suite: bool = typer.Option(False, "--managed-by-suite", help="Run hosted inside a parent suite supervisor without standalone tray"),
    managed_by_mother: bool = typer.Option(False, "--managed-by-mother", hidden=True, help="Alias for --managed-by-suite"),
    suite_id: Optional[str] = typer.Option(None, "--suite-id", help="Parent suite identifier passed by a supervisor host"),
    bind: Optional[str] = typer.Option(None, "--bind", help="Override bind host address (e.g., 127.0.0.1)"),
    automation_port: Optional[int] = typer.Option(None, "--automation-port", help="Opt-in loopback automation server port (test builds only)"),
    automation_token: Optional[str] = typer.Option(None, "--automation-token", hidden=True, help="Bearer token for --automation-port"),
):
    """Starts the Redroom Sister-App Web Dashboard server & Win32 System Tray (:5180)."""
    from redroom.web.daemon import open_desktop_window, run_foreground_server, start_daemon

    obj = ctx.obj if isinstance(getattr(ctx, "obj", None), dict) else {}
    suite_mode = bool(managed_by_suite or managed_by_mother or obj.get("managed_by_suite"))
    eff_suite_id = suite_id or obj.get("suite_id")
    eff_bind = bind or obj.get("bind")
    eff_host = eff_bind or host
    eff_port = port if port is not None else obj.get("port")
    if suite_mode:
        os.environ["REDROOM_MANAGED_BY_SUITE"] = "1"
        os.environ["REDROOM_MANAGED_BY_MOTHER"] = "1"
    if eff_suite_id:
        os.environ["REDROOM_SUITE_ID"] = eff_suite_id
    if eff_bind:
        os.environ["REDROOM_BIND_HOST"] = eff_bind

    cfg = _load_cli_config()
    auto_opts = (
        _resolve_automation_options(automation_port, automation_token, data_dir=cfg.data_dir)
        if automation_port is not None
        else obj.get("automation_options")
    )
    if eff_host:
        cfg.web_host = eff_host
    if eff_port is not None:
        cfg.web_port = int(eff_port)
    eff_tray = bool(tray and not suite_mode)
    eff_open = bool(open_browser and not cfg.tray_only and not suite_mode)

    if dry_run:
        from redroom.web.orchestrator import RedroomWebOrchestrator
        from redroom.web.server import create_web_app

        orch = RedroomWebOrchestrator(config=cfg)
        web_app = create_web_app(config=cfg, orchestrator=orch)
        _cli_echo(cfg, f"[Dry-Run] Redroom Web App self-check OK (Routes={len(web_app.routes)}, Staged={len(orch.staged_items)}, Auto Watcher={'ON' if orch.watcher_active else 'OFF'}).")
        return

    if foreground:
        auto_srv: Optional[AutomationLoopbackServer] = None
        if auto_opts is not None:
            auto_srv = AutomationLoopbackServer(
                auto_opts,
                state_provider=lambda: {
                    "appId": "redroom", "version": __version__, "host": cfg.web_host, "port": cfg.web_port,
                    "managedBySuite": suite_mode, "suiteId": eff_suite_id, "dataDir": str(cfg.data_dir),
                },
                shutdown_callback=lambda: signal.raise_signal(signal.SIGINT),
            )
            auto_srv.start()
        _cli_echo(cfg, f"[Redroom Web] Serving Sister-App Dashboard on http://{cfg.web_host}:{cfg.web_port} (Tray={'On' if eff_tray else 'Off'} • Auto Watcher=OFF)...")
        try:
            run_foreground_server(config=cfg, host=cfg.web_host, port=cfg.web_port, with_tray=eff_tray, open_window=eff_open)
        finally:
            if auto_srv is not None:
                auto_srv.stop()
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
    res = open_desktop_window(config=cfg, port=cfg.web_port, app_mode=not bool(browser or browser_tab), with_tray=bool(tray))
    if not res.get("ok"):
        _cli_echo(cfg, f"❌ Failed to start Redroom Web Dashboard on {res.get('url')}")
        raise typer.Exit(1)
    _cli_echo(cfg, f"✅ Redroom Web Dashboard active at {res.get('url')} (PID: {res.get('pid')} • {'Reused' if res.get('already_running') else 'Started'})")


@app.command()
def stop(port: Optional[int] = typer.Option(None, "--port", "-p", help="Target daemon port (default 5180)")):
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
    res = restart_daemon(config=cfg, port=port, with_tray=bool(tray), open_window=bool(open_browser and not cfg.tray_only))
    _cli_echo(cfg, f"🔄 Redroom Web Daemon restarted at {res.get('url')} (PID: {res.get('pid')}).")


@app.command()
def status(port: Optional[int] = typer.Option(None, "--port", "-p", help="Target daemon port (default 5180)")):
    """Checks the health, PID, port, and Auto Watcher status of the Redroom Web Daemon."""
    from redroom.web.auth import detect_network_urls
    from redroom.web.daemon import get_daemon_status

    cfg = _load_cli_config()
    if port is not None:
        cfg.web_port = int(port)
    st = get_daemon_status(config=cfg, port=port)
    if st.get("running"):
        _cli_echo(cfg, f"✅ Redroom v{st.get('version')} RUNNING on {st.get('url')} (PID: {st.get('pid')} • Auto Watcher: {'ON' if st.get('watcher_active') else 'OFF'})")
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

    _enforce_sandbox_paths(directory)
    cfg = _load_cli_config()
    res = normalize_multipart_directory(directory, dry_run=dry_run)
    _cli_echo(cfg, f"[Multipart Normalize] {res.get('status')} in {directory} — {len(res.get('renames', []))} rename(s) ({'dry-run' if dry_run else 'applied'}).")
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

    _enforce_sandbox_paths(*parts, output)
    cfg = _load_cli_config()
    res = merge_multipart_media_group(part_paths=parts, output_path=output, config=cfg, delete_source_parts=delete_parts)
    _cli_echo(cfg, f"[Multipart Merge] {res.get('status')}: {res.get('output_path') or res.get('error', '')}")


if __name__ == "__main__":
    app()
