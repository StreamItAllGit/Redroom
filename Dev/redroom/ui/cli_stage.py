# @module: redroom.ui.cli_stage
# @purpose: Stage command implementation, AI escalation helpers, and completion reporting for the CLI.
# @depends-on: pathlib, re, typing, typer, redroom.core, cli_io, cli_security
# @exports: _apply_ai_match_candidate, stage
"""Stage command and progressive AI escalation helpers for the Redroom CLI."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import typer

from redroom.core.config import RedroomConfig, format_console_log
from redroom.core.pipeline import MediaPipeline, StagedItem
from redroom.core.terminal import TerminalStatus
from redroom.ui.cli_io import (
    _apply_pipeline_cli_opts,
    _clean_stale_scratch,
    _cli_echo,
    _load_cli_config,
    _safe_echo,
    cli_symbol,
)
from redroom.ui.cli_security import _enforce_sandbox_paths

_PCT_SUFFIX_RE = re.compile(r"\s*\(\d{1,3}%\)\s*$")


def _clean_progress_msg(msg: str) -> str:
    return _PCT_SUFFIX_RE.sub("", str(msg or "")).strip()


def _find_matching_candidate(candidates: list[dict[str, Any]], matched_id: str) -> dict[str, Any] | None:
    if not matched_id or matched_id in ("Unknown", "NONE", "null", "None"):
        return None
    return next(
        (
            c
            for c in candidates
            if str(c.get("id") or f"S{(c.get('season_number') or 0):02d}E{(c.get('episode_number') or 0):02d}")
            == matched_id
            or str(c.get("episode_number")) == matched_id
        ),
        None,
    )


def _apply_ai_match_candidate(
    pipeline: MediaPipeline,
    item: StagedItem,
    cand: dict[str, Any],
    resp: dict[str, Any],
    conf: float,
    method_lbl: str,
    *,
    clear_episode_on_movie: bool = False,
) -> None:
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


def _log_subtitle_notices(cfg: RedroomConfig, item: StagedItem, *, indent: str) -> None:
    _cli_echo(
        cfg, f"{indent}Subtitle Suite: {', '.join(item.subtitles_generated) if item.subtitles_generated else 'None'}"
    )
    if item.subtitles_failed:
        _cli_echo(
            cfg,
            f"{indent}⚠️ Subtitle Failures: {', '.join(item.subtitles_failed)} "
            "(manual extraction/replacement recommended)",
        )
    elif item.asr_fallback_used:
        _cli_echo(
            cfg, f"{indent}⚠️ Subtitle Notice: Embedded subtitles failed; generated via faster-whisper ASR fallback"
        )


def _log_staged_item_summary(cfg: RedroomConfig, item: StagedItem) -> None:
    res = item.match_result
    _cli_echo(
        cfg,
        f"  {'✅' if res.is_verified else '⚠️'} Matched: {res.title} ({res.year}) - "
        f"Confidence: {int(res.confidence * 100)}%",
    )
    if res.confidence_breakdown:
        _cli_echo(cfg, f"     Evidence: {res.confidence_breakdown.summary_str()}")
    _cli_echo(cfg, f"     Method: {res.method}")
    _cli_echo(cfg, f"     Staged To: {item.staged_dir} [UID: {item.working_uid}]")
    _log_subtitle_notices(cfg, item, indent="     ")
    if item.is_dual_staged:
        _cli_echo(cfg, f"     Dual-Staged Targets: {len(item.secondary_staged_dirs)} additional folder(s)")


def _run_stage_files(pipeline: MediaPipeline, files: list[Path]) -> list[StagedItem]:
    term_cls = cli_symbol("TerminalStatus", TerminalStatus)
    fmt_log = cli_symbol("format_console_log", format_console_log)
    safe_echo = cli_symbol("_safe_echo", _safe_echo)
    staged_items: list[StagedItem] = []
    total_files = len(files)
    for idx, f in enumerate(files, start=1):
        _cli_echo(pipeline.config, f"[{idx}/{total_files}] Processing: {f.name}...")

        def _stage_progress(msg: str, pct: float, i: int = idx, tot: int = total_files) -> None:
            line = f"   ⏳ [File {i}/{tot} • Overall {int(pct):3d}%] {_clean_progress_msg(msg)}"
            if term_cls.is_tty():
                term_cls.update(line)
            elif int(pct) in (10, 25, 50, 75, 90, 100):
                safe_echo(fmt_log(line, level="INFO"))

        try:
            item = pipeline.process_file(f, file_index=idx, auto_escalate=False, progress_callback=_stage_progress)
        except Exception as e:
            term_cls.finish()
            _cli_echo(pipeline.config, f"  ❌ Error processing {f.name}: {e}")
            continue
        finally:
            term_cls.finish()

        if not item:
            _cli_echo(pipeline.config, f"  ⚠️ Skipped or locked: {f.name}")
            continue
        staged_items.append(item)
        _log_staged_item_summary(pipeline.config, item)
    return staged_items


def _escalate_tiered_items(pipeline: MediaPipeline, still_unverified: list[StagedItem]) -> None:
    _cli_echo(
        pipeline.config,
        f"[Antigravity Tiered AI] Escalating {len(still_unverified)} remaining sub-threshold item(s) "
        "through Tier 2 -> Tier 3...",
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
        if t_cand is None:
            t_cand = _find_matching_candidate(it.match_result.candidates_ranked, t_mid)
        if t_cand is not None and t_conf >= pipeline.config.confidence_threshold:
            tier_lbl = t_res.get("tier_label") or "Antigravity Tiered AI"
            _apply_ai_match_candidate(pipeline, it, t_cand, t_res, t_conf, tier_lbl, clear_episode_on_movie=True)
            _cli_echo(
                pipeline.config,
                f"  ✅ [{tier_lbl}] Re-resolved {it.source_path.name} -> {it.canonical_stem} ({int(t_conf * 100)}%)",
            )


def _escalate_unverified_items(pipeline: MediaPipeline, staged_items: list[StagedItem]) -> None:
    cfg_ai_mode = str(getattr(pipeline.config, "ai_escalation_mode", "tiered") or "tiered").strip().lower()
    unverified = [it for it in staged_items if not it.match_result.is_verified or it.match_result.requires_escalation]
    if not unverified or cfg_ai_mode in ("manual", "off", "none", "disabled"):
        return

    term_cls = cli_symbol("TerminalStatus", TerminalStatus)
    _cli_echo(
        pipeline.config,
        f"[Antigravity Batch] Escalating {len(unverified)} unverified item(s) in a single micro-brief...",
    )
    items_payload = [
        {
            "key": f"{it.source_path.name}#{it.working_uid}" if it.working_uid else it.source_path.name,
            "hint": pipeline.clean_title_from_path(it.source_path)[0],
            "filename": it.source_path.name,
            "runtime_seconds": it.runtime_seconds,
            "dialogue_samples": it.dialogue_samples,
            "candidates": it.match_result.candidates_ranked,
        }
        for it in unverified
    ]
    batch_brief = pipeline.antigravity.build_batch_micro_prompt(items_payload)
    try:
        batch_responses = pipeline.antigravity.consult_batch(
            batch_brief,
            progress_callback=lambda msg, pct: (
                term_cls.update(f"   ⏳ [Batch Escalation • Overall {int(pct):3d}%] {_clean_progress_msg(msg)}")
                if term_cls.is_tty()
                else None
            ),
            current_pct=90.0,
        )
    except TypeError:
        batch_responses = pipeline.antigravity.consult_batch(batch_brief)
    finally:
        term_cls.finish()

    for it in unverified:
        b_key = f"{it.source_path.name}#{it.working_uid}" if it.working_uid else it.source_path.name
        resp = batch_responses.get(b_key) or batch_responses.get(it.source_path.name)
        if not resp or resp.get("confidence", 0) < pipeline.config.confidence_threshold:
            continue
        selected_cand = _find_matching_candidate(
            it.match_result.candidates_ranked, str(resp.get("matched_id", "") or "").strip()
        )
        if selected_cand:
            _apply_ai_match_candidate(
                pipeline, it, selected_cand, resp, float(resp["confidence"]), "Antigravity Batch Micro-Brief"
            )
            _cli_echo(
                pipeline.config,
                f"  ✅ Re-resolved {it.source_path.name} -> {it.match_result.title} "
                f"({int(it.match_result.confidence * 100)}%) "
                f"[TMDB: {it.match_result.tmdb_id}, TVDB: {it.match_result.tvdb_id}]",
            )

    still_unverified = [it for it in unverified if not it.match_result.is_verified]
    if still_unverified and cfg_ai_mode == "tiered":
        _escalate_tiered_items(pipeline, still_unverified)


def _print_stage_completion_report(cfg: RedroomConfig, staged_items: list[StagedItem]) -> None:
    _cli_echo(cfg, "=======================================================")
    _cli_echo(cfg, " Run Completion Report")
    _cli_echo(cfg, "=======================================================")
    for item in staged_items:
        res = item.match_result
        _cli_echo(cfg, f"• Target Video: {item.staged_mkv.name}")
        _cli_echo(cfg, f"  Canonical Stem: {item.canonical_stem}")
        _cli_echo(cfg, f"  Staging Path: {item.staged_dir}")
        _cli_echo(cfg, f"  Working UID: {item.working_uid}")
        _cli_echo(
            cfg, f"  Confidence: {int(res.confidence * 100)}% ({'Verified' if res.is_verified else 'Review Needed'})"
        )
        if res.confidence_breakdown:
            _cli_echo(cfg, f"  Evidence Breakdown: {res.confidence_breakdown.summary_str()}")
        _cli_echo(cfg, f"  Method: {res.method}")
        _log_subtitle_notices(cfg, item, indent="  ")
        _cli_echo(cfg, f"  Original Source: {item.source_path.name}")
        _cli_echo(cfg, "  ---------------------------------------------------")


def _prepare_stage_run(pipeline: MediaPipeline, src_path: Path, files: list[Path], *, dry_run: bool) -> bool:
    if dry_run:
        _cli_echo(
            pipeline.config,
            f"[Dry-Run] Redroom Stage Preview: {len(files)} candidate MKV file(s) in {src_path} "
            f"(Staging: {pipeline.config.staging_dir}, Threshold: {int(pipeline.config.confidence_threshold * 100)}%)",
        )
        for f in files:
            hint_title, hint_year = pipeline.clean_title_from_path(f)
            _cli_echo(pipeline.config, f"  • {f.name} -> hint: {hint_title}{f' ({hint_year})' if hint_year else ''}")
        return False
    if not files:
        _cli_echo(pipeline.config, f"No rips found to process in {src_path}.")
        return False

    _cli_echo(pipeline.config, "=======================================================")
    _cli_echo(pipeline.config, f" Redroom Pipeline Run: Processing {len(files)} item(s)")
    _cli_echo(pipeline.config, f" Scratch / Working Dir: {pipeline.config.scratch_dir}")
    _cli_echo(pipeline.config, f" Confidence Threshold: {int(pipeline.config.confidence_threshold * 100)}%")
    _cli_echo(
        pipeline.config,
        f" Options: Subtitles={pipeline.config.subtitle_mode} | "
        f"Scan={'Deep' if pipeline.config.deep_scan else 'Fast'} | "
        f"Priority={pipeline.config.process_priority_name} | AI={pipeline.config.ai_escalation_mode} "
        f"(Tier4Auto={'On' if pipeline.config.enable_tier4_auto else 'Off'}) | "
        f"ASR={'On' if pipeline.config.enable_asr_fallback else 'Off'} | "
        f"Split={'On' if pipeline.config.enable_auto_split else 'Off'}",
    )
    _cli_echo(pipeline.config, "=======================================================")
    return True


def stage(
    source: str | None = typer.Option(None, "--source", "-s", help="Source folder path"),
    scratch: str | None = typer.Option(
        None, "--scratch", "-w", help="High-speed NVMe scratch/working directory (anti-thrashing)"
    ),
    threshold: float | None = typer.Option(
        None, "--threshold", "-t", help="Confidence threshold for auto-match vs escalation (0.50-0.99 or 50-99)"
    ),
    auto_promote: bool = typer.Option(
        False, "--auto-promote", help="Automatically promote verified matches without staging pause"
    ),
    subtitles: str | None = typer.Option(None, "--subtitles", help="Subtitle generation mode: full | primary | off"),
    no_subtitles: bool = typer.Option(
        False, "--no-subtitles", help="Shortcut for --subtitles off (skip Step 4 subtitle generation)"
    ),
    deep_scan: bool | None = typer.Option(
        None,
        "--deep-scan/--fast-match",
        help="Force full dialogue/OCR verification instead of Fast-Path Name+Runtime matching",
    ),
    priority: str | None = typer.Option(
        None, "--priority", help="Subprocess CPU & Disk I/O priority: normal | below_normal | high"
    ),
    ai_mode: str | None = typer.Option(
        None,
        "--ai-mode",
        help=(
            "Antigravity AI escalation mode: tiered (Tier 1->2->3/4) | tier4 (Uncapped Tier 4) | micro (Tier 1 "
            "frugal) | manual (off)"
        ),
    ),
    tier4_auto: bool | None = typer.Option(
        None,
        "--tier4-auto/--no-tier4-auto",
        help="Automatically escalate < threshold holdouts into Uncapped Tier 4 non-destructive deep forensics",
    ),
    asr_fallback: bool | None = typer.Option(
        None,
        "--asr-fallback/--no-asr-fallback",
        help="Enable or disable local faster-whisper ASR fallback when no subs exist",
    ),
    auto_split: bool | None = typer.Option(
        None,
        "--auto-split/--no-auto-split",
        help="Enable or disable automatic splitting of multi-episode compilation rips",
    ),
    keep_source: bool | None = typer.Option(
        None, "--keep-source/--delete-source", help="Preserve raw source rip on promote instead of deleting it"
    ),
    clean_first: bool = typer.Option(
        False, "--clean", help="Purge all scratch files and orphan staging folders (0h max-age) before staging"
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Preview candidate rips and pipeline configuration without writing to disk or staging"
    ),
) -> None:
    """Executes local processing, matching, subtitle suite generation, and hardlink staging."""
    cli_symbol("_enforce_sandbox_paths", _enforce_sandbox_paths)(source, scratch)
    cfg = cli_symbol("_load_cli_config", _load_cli_config)()
    pipeline = cli_symbol("MediaPipeline", MediaPipeline)(config=cfg)
    _apply_pipeline_cli_opts(
        pipeline.config,
        persist=not dry_run,
        source=source,
        scratch=scratch,
        threshold=threshold,
        subtitles=subtitles,
        no_subtitles=no_subtitles,
        deep_scan=deep_scan,
        priority=priority,
        ai_mode=ai_mode,
        tier4_auto=tier4_auto,
        asr_fallback=asr_fallback,
        auto_split=auto_split,
        keep_source=keep_source,
    )
    _clean_stale_scratch(pipeline.config, max_age_hours=0.0 if clean_first else 12.0, dry_run=dry_run, announce=True)
    src_path = Path(source) if source else pipeline.config.source_dir
    files = pipeline.scan_source(src_path)
    if not _prepare_stage_run(pipeline, src_path, files, dry_run=dry_run):
        return

    staged_items = _run_stage_files(pipeline, files)
    _escalate_unverified_items(pipeline, staged_items)
    if auto_promote:
        for item in staged_items:
            if item.match_result.is_verified:
                _cli_echo(pipeline.config, f"     🚀 Auto-Promoting {item.staged_mkv.name} to Processed...")
                pipeline.promote_staged_item(item)
    _print_stage_completion_report(pipeline.config, staged_items)
