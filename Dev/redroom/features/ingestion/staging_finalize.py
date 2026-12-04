# @module: redroom.features.ingestion.staging_finalize
# @purpose: Subtitle suite staging, MKV SRT injection, collision checks, and metadata finalization.
# @depends-on: contextlib, json, os, shutil, pathlib, typing, redroom.core.config, redroom.core.matcher
# @exports: stage_subtitles_for_item, finalize_staged_item
"""Sidecar subtitle suite staging, library collision checks, and metadata persistence."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.core.config import safe_unlink
from redroom.core.matcher import MatchResult
from redroom.core.prober import MediaProbeResult
from redroom.features.ingestion.dialogue import DialogueExtractionResult
from redroom.features.ingestion.dual_staging import CompilationOutcome
from redroom.features.ingestion.models import StagedItem
from redroom.features.ingestion.staging import prune_superseded_staged_dirs


def stage_subtitles_for_item(
    pipeline: Any,
    mkv_path: Path,
    probe: MediaProbeResult,
    target_dir: Path,
    temp_master_srt: Path,
    diag_res: DialogueExtractionResult,
    redundant_playall: bool,
    report_fn: Callable[[str, float], None],
    check_cancelled_fn: Callable[[], bool],
    progress_callback: Callable[[str, float], None] | None,
) -> tuple[list[str], bool]:
    """Generates sidecar subtitle suite in target_dir and returns (roles_written, cancelled)."""
    sub_mode = str(getattr(pipeline.config, "subtitle_mode", "full") or "full").strip().lower()
    if redundant_playall:
        report_fn("[Step 4/5 • Sidecar Subtitles] Skipping Subtitle Suite for redundant Play-All compilation", 88.0)
        return [], False
    if sub_mode == "off":
        report_fn("[Step 4/5 • Sidecar Subtitles] Skipping Subtitle Suite generation (Subtitle Mode: Off)", 88.0)
        return [], False

    report_fn(
        f"[Step 4/5 • Sidecar Subtitles] Generating sidecar Subtitle Suite ({sub_mode}) in staging directory", 75.0
    )
    if (
        (diag_res.asr_fallback_used or not probe.has_embedded_subtitles)
        and temp_master_srt.exists()
        and temp_master_srt.stat().st_size > 0
        and not (target_dir / "Auto.srt").exists()
    ):
        shutil.copy2(str(temp_master_srt), str(target_dir / "Auto.srt"))

    try:
        subs_written: list[str] = pipeline.sub_mgr.extract_full_suite(
            mkv_path,
            probe,
            target_dir,
            progress_callback=progress_callback,
            base_pct=75.0,
            max_pct=88.0,
            skip_track_ids=diag_res.failed_sub_track_ids,
            preextracted_tracks=diag_res.preextracted_tracks,
        )
    except TypeError:
        subs_written = pipeline.sub_mgr.extract_full_suite(
            mkv_path, probe, target_dir, progress_callback=progress_callback, base_pct=75.0, max_pct=88.0
        )

    if check_cancelled_fn():
        return subs_written, True

    for fail_item in getattr(pipeline.sub_mgr, "last_failed_roles", []):
        if fail_item not in diag_res.failed_sub_tracks:
            diag_res.failed_sub_tracks.append(fail_item)
    if diag_res.failed_sub_tracks:
        pipeline.log(
            f"  ⚠️ [Subtitle Notice] {len(diag_res.failed_sub_tracks)} subtitle track(s) failed for '{mkv_path.name}': "
            f"{', '.join(diag_res.failed_sub_tracks)}. Manual extraction or replacement is recommended if needed."
        )
    report_fn(f"[4/5] Subtitle Suite complete ({len(subs_written)} roles: {', '.join(subs_written)})", 88.0)
    return subs_written, False


def finalize_staged_item(
    pipeline: Any,
    mkv_path: Path,
    staging_dir: Path,
    outcome: CompilationOutcome,
    match_result: MatchResult,
    subs_written: list[str],
    diag_res: DialogueExtractionResult,
    probe: MediaProbeResult,
    working_uid: str,
    brief: dict[str, Any] | None,
    active_lock_file: Path | None,
) -> StagedItem:
    """Injects role SRTs, checks library collisions, writes .staged_meta.json, and prunes old dirs."""
    if (
        subs_written
        and not outcome.is_compilation
        and outcome.target_mkv.exists()
        and getattr(pipeline.config, "inject_srt_into_mkv", True)
        and str(getattr(pipeline.config, "subtitle_delivery_mode", "both") or "both").lower() in ("both", "inject_only")
    ):
        with contextlib.suppress(Exception):
            pipeline.sub_mgr.inject_role_srts_into_mkv(outcome.target_mkv, outcome.target_dir)

    item = StagedItem(
        source_path=mkv_path,
        staged_dir=outcome.target_dir,
        staged_mkv=outcome.target_mkv,
        match_result=match_result,
        is_dual_staged=outcome.is_dual,
        secondary_staged_dirs=outcome.secondary_dirs,
        secondary_staged_mkv=outcome.sec_mkv,
        subtitles_generated=subs_written,
        subtitles_failed=diag_res.failed_sub_tracks,
        asr_fallback_used=diag_res.asr_fallback_used,
        sidecars_projected=[],
        runtime_seconds=probe.duration_seconds,
        dialogue_samples=diag_res.dialogue_samples,
        working_uid=working_uid,
        canonical_stem=outcome.canonical_stem,
        canonical_folder_path=outcome.canonical_folder_path,
        consultation_brief=brief,
    )
    with contextlib.suppress(Exception):
        col_rep = pipeline.library_index.check_staged_item(item)
        if col_rep.collision_type == "same_edition":
            pipeline.log(
                f"  ⏸️ [Master Collision • Same Edition] Existing master found for '{match_result.title}' "
                f"({', '.join(col_rep.existing_editions)}). Auto-promote deferred for explicit review."
            )
        elif col_rep.collision_type == "cross_edition":
            pipeline.log(
                f"  ⏸️ [Master Collision • Cross Edition] Existing {', '.join(col_rep.existing_editions)} master "
                f"found for '{match_result.title}' (incoming: {col_rep.candidate_edition}). "
                "Choose Keep Both or Replace."
            )

    outcome.target_dir.mkdir(parents=True, exist_ok=True)
    meta_file = outcome.target_dir / ".staged_meta.json"
    try:
        with open(meta_file, "w", encoding="utf-8") as f:
            json.dump(item.to_dict(), f, indent=2)
    except Exception as e:
        pipeline.log(f"[Warning] Failed to write .staged_meta.json in {outcome.target_dir}: {e}")
    safe_unlink(active_lock_file)

    valid_dirs = {
        os.path.normcase(os.path.normpath(str(d)))
        for d in [outcome.target_dir, *(outcome.secondary_dirs or [])]
        if d is not None
    }
    prune_superseded_staged_dirs(mkv_path, staging_dir, valid_dirs)
    return item
