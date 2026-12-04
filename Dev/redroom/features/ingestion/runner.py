# @module: redroom.features.ingestion.runner
# @purpose: End-to-end file ingestion orchestration from probe through staged persistence.
# @depends-on: contextlib, json, os, shutil, threading, time, pathlib, redroom.core.config
# @exports: process_file
"""End-to-end process_file orchestration for Redroom media ingestion."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.core.config import (
    register_active_scratch,
    safe_unlink,
    sanitize_filename,
    unregister_active_scratch,
)
from redroom.core.matcher import MatchResult
from redroom.core.tvdb_alignment import hydrate_episode_match_result, infer_multi_episode_end_num
from redroom.features.ingestion.ai_rebinding import escalate_and_rebind_match
from redroom.features.ingestion.dialogue import DialogueExtractionResult, extract_dialogue_for_item
from redroom.features.ingestion.matching import run_progressive_matching
from redroom.features.ingestion.models import StagedItem
from redroom.features.ingestion.pre_match import PreMatchContext, prepare_pre_match_context
from redroom.features.ingestion.splitting import process_compilation_and_dual
from redroom.features.ingestion.staging_finalize import finalize_staged_item, stage_subtitles_for_item


def _run_matching_phase(
    pipeline: Any,
    mkv_path: Path,
    ctx: PreMatchContext,
    temp_master_srt: Path,
    file_index: int,
    auto_escalate: bool,
    report_fn: Callable[[str, float], None],
    check_cancelled_fn: Callable[[], bool],
    progress_callback: Callable[[str, float], None] | None,
) -> tuple[
    DialogueExtractionResult,
    MatchResult | None,
    MatchResult | None,
    MatchResult | None,
    list[dict[str, Any]],
    int,
    dict[str, Any] | None,
]:
    if ctx.fast_match_result is None and not ctx.redundant_playall:
        diag_res = extract_dialogue_for_item(
            pipeline, mkv_path, ctx.probe, temp_master_srt, report_fn, check_cancelled_fn, progress_callback
        )
        if diag_res.cancelled:
            return diag_res, None, None, None, ctx.candidates, ctx.season_num, None
    else:
        diag_res = DialogueExtractionResult()

    if check_cancelled_fn():
        return diag_res, None, None, None, ctx.candidates, ctx.season_num, None

    match_result, m_res, t_res, candidates, season_num = run_progressive_matching(
        pipeline,
        ctx.probe,
        diag_res.dialogue_samples,
        ctx.tv_results,
        ctx.movie_results,
        ctx.candidates,
        ctx.clean_title,
        ctx.season_num,
        ctx.has_season_tag,
        ctx.inferred_year,
        file_index,
        ctx.inferred_ep_index,
        ctx.fast_match_result,
        ctx.redundant_playall,
        ctx.avg_ep_rt,
        report_fn,
    )
    brief = escalate_and_rebind_match(
        pipeline,
        match_result,
        candidates,
        ctx.tv_results,
        ctx.clean_title,
        season_num,
        mkv_path,
        ctx.probe,
        diag_res.dialogue_samples,
        temp_master_srt,
        auto_escalate,
        ctx.redundant_playall,
        ctx.is_compilation_est,
        report_fn,
        progress_callback,
    )
    if not match_result or check_cancelled_fn():
        return diag_res, None, m_res, t_res, candidates, season_num, brief

    ordering_src = str(getattr(pipeline.config, "tv_episode_ordering_source", "tvdb_aired") or "tvdb_aired")
    hydrate_episode_match_result(match_result, candidates, ordering_source=ordering_src)
    if not ctx.is_compilation_est or not getattr(
        pipeline.config, "split_multi_episode", getattr(pipeline.config, "enable_auto_split", True)
    ):
        infer_multi_episode_end_num(
            match_result, candidates, probed_seconds=ctx.probe.duration_seconds, source_stem=mkv_path.stem
        )

    ver_tag = "Verified" if match_result.is_verified else "Review"
    short_method = (
        "Fast-Path"
        if "Fast-Path" in (match_result.method or "")
        else (match_result.method or "Matched").split("(")[0].strip()
    )
    disp_target = (
        match_result.standard_stem.split(" - ")[0]
        if match_result.is_movie
        else " - ".join(match_result.standard_stem.split(" - ")[:2])
    )
    report_fn(
        f"[3/5] Match resolved: {disp_target} "
        f"[{int((match_result.confidence or 0) * 100)}% {ver_tag} • {short_method}]",
        70.0,
    )
    return diag_res, match_result, m_res, t_res, candidates, season_num, brief


def _run_staging_phase(
    pipeline: Any,
    mkv_path: Path,
    staging_dir: Path,
    ctx: PreMatchContext,
    diag_res: DialogueExtractionResult,
    match_result: MatchResult,
    m_res: MatchResult | None,
    t_res: MatchResult | None,
    candidates: list[dict[str, Any]],
    season_num: int,
    brief: dict[str, Any] | None,
    safe_stem: str,
    temp_master_srt: Path,
    covered_episodes: set[tuple[int, int]] | None,
    report_fn: Callable[[str, float], None],
    check_cancelled_fn: Callable[[], bool],
    progress_callback: Callable[[str, float], None] | None,
) -> tuple[StagedItem | None, Path | None]:
    uid_suffix = f" [work-{ctx.working_uid}]"
    canonical_folder_path, canonical_stem, target_dir, target_mkv = pipeline._resolve_staging_paths(
        match_result, staging_dir, uid_suffix
    )
    target_dir.mkdir(parents=True, exist_ok=True)
    active_lock_file = target_dir / ".in_progress.lock"
    with contextlib.suppress(OSError):
        active_lock_file.write_text(
            json.dumps({"pid": os.getpid(), "started_at": time.time(), "source": str(mkv_path)}),
            encoding="utf-8",
        )

    report_fn(f"[Step 4/5 • Staging Container] Hardlinking MKV -> {target_mkv.name}", 72.0)
    pipeline.safe_link_or_copy(mkv_path, target_mkv)

    subs_written, sub_cancelled = stage_subtitles_for_item(
        pipeline,
        mkv_path,
        ctx.probe,
        target_dir,
        temp_master_srt,
        diag_res,
        ctx.redundant_playall,
        report_fn,
        check_cancelled_fn,
        progress_callback,
    )
    if sub_cancelled:
        safe_unlink(active_lock_file)
        shutil.rmtree(target_dir, ignore_errors=True)
        return None, active_lock_file

    outcome = process_compilation_and_dual(
        pipeline,
        mkv_path,
        ctx.probe,
        match_result,
        ctx.tv_results,
        ctx.movie_results,
        candidates,
        ctx.clean_title,
        season_num,
        staging_dir,
        target_dir,
        target_mkv,
        canonical_folder_path,
        canonical_stem,
        temp_master_srt,
        safe_stem,
        uid_suffix,
        m_res,
        t_res,
        ctx.redundant_playall,
        covered_episodes,
        report_fn,
        progress_callback,
    )
    if check_cancelled_fn():
        safe_unlink(active_lock_file)
        for s_dir in outcome.secondary_dirs:
            shutil.rmtree(s_dir, ignore_errors=True)
        shutil.rmtree(outcome.target_dir, ignore_errors=True)
        return None, active_lock_file

    item = finalize_staged_item(
        pipeline,
        mkv_path,
        staging_dir,
        outcome,
        match_result,
        subs_written,
        diag_res,
        ctx.probe,
        ctx.working_uid,
        brief,
        active_lock_file,
    )
    report_fn("[5/5] Hardlink Staging Complete", 100.0)
    return item, active_lock_file


def process_file(
    pipeline: Any,
    mkv_path: Path,
    staging_root: Path | None = None,
    file_index: int = 1,
    auto_escalate: bool = True,
    progress_callback: Callable[[str, float], None] | None = None,
    covered_episodes: set[tuple[int, int]] | None = None,
) -> StagedItem | None:
    """Executes full local processing, progressive matching, and hardlink staging."""
    staging_dir = staging_root or pipeline.config.staging_dir
    staging_dir.mkdir(parents=True, exist_ok=True)

    def _report(stage_desc: str, pct: float) -> None:
        pipeline.log(f"  -> {stage_desc}")
        if progress_callback and callable(progress_callback):
            progress_callback(stage_desc, pct)

    def _check_cancelled() -> bool:
        if pipeline.cancel_requested or getattr(pipeline.config, "abort_subprocesses", False):
            pipeline.log(f"[Cancel] Processing aborted by user request: {mkv_path.name}")
            return True
        return False

    if _check_cancelled():
        return None
    if pipeline.prober.is_file_locked(mkv_path):
        pipeline.log(f"[Skip] File is actively locked by another process: {mkv_path.name}")
        return None

    _report("[1/5] Probing Container Streams", 10.0)
    probe = pipeline.prober.probe(mkv_path)
    scratch = pipeline.config.scratch_dir
    scratch.mkdir(parents=True, exist_ok=True)
    working_uid = pipeline.compute_working_uid(mkv_path)
    _report(
        f"[1/5] Container Analysis: {len(probe.subtitle_tracks)} subs, "
        f"{len(probe.audio_tracks)} audio, {len(probe.chapters)} ch",
        15.0,
    )
    if _check_cancelled():
        return None

    ctx = prepare_pre_match_context(pipeline, mkv_path, probe, working_uid, _report)
    safe_stem = sanitize_filename(mkv_path.stem) or "rip"
    scope = f"p{os.getpid()}_t{threading.get_ident() % 10000}"
    temp_master_srt = scratch / f"{safe_stem}_{working_uid}_{scope}_Master.srt"
    register_active_scratch(temp_master_srt)
    active_lock_file: Path | None = None
    try:
        diag_res, match_result, m_res, t_res, candidates, season_num, brief = _run_matching_phase(
            pipeline,
            mkv_path,
            ctx,
            temp_master_srt,
            file_index,
            auto_escalate,
            _report,
            _check_cancelled,
            progress_callback,
        )
        if not match_result:
            return None
        item, active_lock_file = _run_staging_phase(
            pipeline,
            mkv_path,
            staging_dir,
            ctx,
            diag_res,
            match_result,
            m_res,
            t_res,
            candidates,
            season_num,
            brief,
            safe_stem,
            temp_master_srt,
            covered_episodes,
            _report,
            _check_cancelled,
            progress_callback,
        )
        return item
    finally:
        safe_unlink(active_lock_file)
        unregister_active_scratch(temp_master_srt)
        safe_unlink(temp_master_srt)
