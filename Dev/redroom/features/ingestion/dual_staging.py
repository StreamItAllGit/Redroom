# @module: redroom.features.ingestion.dual_staging
# @purpose: Dual Movie + TV staging eligibility checks and secondary folder projection.
# @depends-on: dataclasses, pathlib, shutil, typing, redroom.core.matcher, redroom.core.prober
# @exports: CompilationOutcome, downgrade_redundant_compilation, is_compilation_candidate, should_dual_stage
"""Dual-staging eligibility predicates, outcome model, and unsplit secondary staging."""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from redroom.core.matcher import ConfidenceBreakdown, MatchResult
from redroom.core.prober import MediaProbeResult


@dataclass
class CompilationOutcome:
    """Resolved staging targets and secondary paths after compilation splitting and dual staging."""

    target_dir: Path
    target_mkv: Path
    canonical_folder_path: str
    canonical_stem: str
    secondary_dirs: list[Path] = field(default_factory=list)
    sec_mkv: Path | None = None
    is_dual: bool = False
    is_compilation: bool = False
    redundant_playall: bool = False


def is_compilation_candidate(
    config: Any,
    tv_results: list[dict[str, Any]],
    match_result: MatchResult,
    probe: MediaProbeResult,
    redundant_playall: bool,
    avg_ep_rt: float,
) -> bool:
    """Returns True when a TV rip spans >= 1.8x average episode length and auto-splitting is enabled."""
    return (
        bool(tv_results)
        and not match_result.is_movie
        and not getattr(match_result, "extra_category", None)
        and not redundant_playall
        and (probe.duration_seconds >= (1.8 * avg_ep_rt))
        and bool(getattr(config, "split_multi_episode", getattr(config, "enable_auto_split", True)))
    )


def should_dual_stage(
    match_result: MatchResult,
    tv_results: list[dict[str, Any]],
    movie_results: list[dict[str, Any]],
    probe: MediaProbeResult,
    m_res: MatchResult | None,
    t_res: MatchResult | None,
    is_compilation: bool,
    redundant_playall: bool,
    has_special_keywords: bool,
) -> bool:
    """Determines whether a rip qualifies for gated dual Movie + TV staging."""
    if (
        redundant_playall
        or getattr(match_result, "extra_category", None)
        or not tv_results
        or not movie_results
        or not movie_results[0].get("title")
    ):
        return False
    if match_result.is_movie:
        return bool(has_special_keywords and t_res and t_res.confidence >= 0.80)
    if is_compilation or has_special_keywords:
        return True
    return bool(probe.duration_seconds >= 3300 and m_res and m_res.confidence >= 0.75)


def stage_dual_secondary(
    pipeline: Any,
    mkv_path: Path,
    match_result: MatchResult,
    staging_dir: Path,
    target_dir: Path,
    show_title: str,
    show_year: int,
    mov_title: str,
    mov_year: int,
    ed_folder: str,
    edition_str: str,
    uid_suffix: str,
) -> tuple[list[Path], Path]:
    """Creates hardlinked secondary Movie or TV staging directory for unsplit dual-staged rips."""
    if match_result.is_movie:
        sec_folder = (
            f"TV Shows\\{show_title} ({show_year})\\Season 00\\{show_title} ({show_year}) - "
            f"S00E01\\{ed_folder}{uid_suffix}"
        )
        sec_name = (
            f"{show_title} ({show_year}) - S00E01 - {show_title} - "
            f"{match_result.source_type} (Original){edition_str}{uid_suffix}.mkv"
        )
    else:
        sec_folder = f"Movies\\{mov_title} ({mov_year})\\{ed_folder}{uid_suffix}"
        sec_name = f"{mov_title} ({mov_year}) - {match_result.source_type} (Original){edition_str}{uid_suffix}.mkv"

    sec_dir = staging_dir / sec_folder
    sec_mkv = sec_dir / sec_name
    pipeline.safe_link_or_copy(mkv_path, sec_mkv)
    srt_files = list(target_dir.glob("*.srt"))
    if srt_files:
        sec_dir.mkdir(parents=True, exist_ok=True)
        for srt_f in srt_files:
            shutil.copy2(str(srt_f), str(sec_dir / srt_f.name))
    return [sec_dir], sec_mkv


def downgrade_redundant_compilation(
    pipeline: Any,
    mkv_path: Path,
    match_result: MatchResult,
    staging_dir: Path,
    uid_suffix: str,
    season_num: int,
    total_seg_count: int,
    target_dir: Path,
    target_mkv: Path,
) -> CompilationOutcome:
    """Downgrades a fully covered compilation to a deferred Play-All hold item."""
    pipeline.log(
        f"  ⏭️ [Play-All Dedup] Skipping compilation split for '{mkv_path.name}': "
        f"all {total_seg_count} segments are already covered by standalone files."
    )
    match_result.matched = False
    match_result.confidence = 0.35
    match_result.is_verified = False
    match_result.requires_escalation = True
    match_result.is_movie = False
    match_result.season_num = season_num
    match_result.episode_num = 0
    match_result.episode_title = "Play-All Compilation"
    match_result.method = (
        f"Redundant Play-All Compilation (all {total_seg_count} episodes already covered by "
        "standalone files; safe to Remove)"
    )
    match_result.confidence_breakdown = ConfidenceBreakdown(
        final_score=0.35,
        verdict="HOLD_REDUNDANT_PLAYALL",
        escalation_reasoning="All episodes in this compilation are already covered by standalone files.",
    )
    canonical_folder_path, canonical_stem, new_target_dir, new_target_mkv = pipeline._resolve_staging_paths(
        match_result, staging_dir, uid_suffix
    )
    if new_target_dir != target_dir:
        new_target_dir.mkdir(parents=True, exist_ok=True)
        if target_mkv.exists():
            shutil.move(str(target_mkv), str(new_target_mkv))
        for srt_f in target_dir.glob("*.srt"):
            shutil.move(str(srt_f), str(new_target_dir / srt_f.name))
        shutil.rmtree(target_dir, ignore_errors=True)
        target_dir = new_target_dir
        target_mkv = new_target_mkv
    return CompilationOutcome(
        target_dir=target_dir,
        target_mkv=target_mkv,
        canonical_folder_path=canonical_folder_path,
        canonical_stem=canonical_stem,
        is_dual=False,
        is_compilation=False,
        redundant_playall=True,
    )
