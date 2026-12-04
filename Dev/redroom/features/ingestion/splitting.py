# @module: redroom.features.ingestion.splitting
# @purpose: Compilation splitting execution, Play-All deduplication, and dual staging.
# @depends-on: contextlib, pathlib, shutil, typing, redroom.core.config, redroom.core.matcher
# @exports: process_compilation_and_dual
"""Compilation splitting execution, Play-All deduplication, and dual staging."""

from __future__ import annotations

import contextlib
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.core.config import sanitize_filename
from redroom.core.matcher import MatchResult
from redroom.core.prober import MediaProbeResult
from redroom.features.ingestion.candidates import avg_episode_runtime, extract_air_year
from redroom.features.ingestion.compilation_segments import build_segment_targets, compute_segment_times
from redroom.features.ingestion.dual_staging import (
    CompilationOutcome,
    downgrade_redundant_compilation,
    is_compilation_candidate,
    should_dual_stage,
    stage_dual_secondary,
)


def _execute_compilation_split(
    pipeline: Any,
    mkv_path: Path,
    probe: MediaProbeResult,
    match_result: MatchResult,
    staging_dir: Path,
    target_dir: Path,
    target_mkv: Path,
    canonical_folder_path: str,
    canonical_stem: str,
    segment_targets: list[dict[str, Any]],
    segment_time_ranges: list[tuple[int, int]],
    is_dual: bool,
    mov_title: str,
    mov_year: int,
    ed_folder: str,
    edition_str: str,
    uid_suffix: str,
    progress_callback: Callable[[str, float], None] | None,
) -> CompilationOutcome:
    old_target_dir = target_dir
    old_target_mkv = target_mkv
    movie_sec_dir: Path | None = None
    secondary_dirs: list[Path] = []
    sec_mkv: Path | None = None

    if is_dual and not match_result.is_movie:
        movie_sec_dir = staging_dir / f"Movies\\{mov_title} ({mov_year})\\{ed_folder}{uid_suffix}"
        sec_mkv = (
            movie_sec_dir
            / f"{mov_title} ({mov_year}) - {match_result.source_type} (Original){edition_str}{uid_suffix}.mkv"
        )
        pipeline.safe_link_or_copy(mkv_path, sec_mkv)
        movie_sec_dir.mkdir(parents=True, exist_ok=True)
        for srt_f in old_target_dir.glob("*.srt"):
            shutil.copy2(str(srt_f), str(movie_sec_dir / srt_f.name))

    try:
        split_files: list[Path] = pipeline.splitter.split_compilation(
            mkv_path=mkv_path,
            probe=probe,
            segment_chapter_splits=None,
            segment_targets=segment_targets,
            staging_root=staging_dir,
            source_subs_dir=old_target_dir,
            segment_time_ranges=segment_time_ranges,
            progress_callback=progress_callback,
            base_pct=88.0,
            max_pct=96.0,
        )
    except TypeError:
        split_files = pipeline.splitter.split_compilation(
            mkv_path=mkv_path,
            probe=probe,
            segment_chapter_splits=None,
            segment_targets=segment_targets,
            staging_root=staging_dir,
            source_subs_dir=old_target_dir,
            segment_time_ranges=segment_time_ranges,
            progress_callback=progress_callback,
        )

    if match_result.is_movie:
        for sf in split_files:
            secondary_dirs.append(sf.parent)
        if split_files:
            sec_mkv = split_files[0]
    else:
        if split_files:
            if old_target_mkv != split_files[0] and old_target_mkv.exists():
                with contextlib.suppress(OSError):
                    old_target_mkv.unlink()
            target_dir = split_files[0].parent
            target_mkv = split_files[0]
            if segment_targets:
                match_result.season_num = int(segment_targets[0]["s_num"])
                match_result.episode_num = int(segment_targets[0]["ep_num"])
                match_result.episode_title = str(segment_targets[0]["ep_name"])
                canonical_folder_path = match_result.standard_folder_path
                canonical_stem = match_result.standard_stem
            for sf in split_files[1:]:
                secondary_dirs.append(sf.parent)
            if old_target_dir != target_dir and old_target_dir.exists():
                shutil.rmtree(old_target_dir, ignore_errors=True)
        if movie_sec_dir is not None:
            secondary_dirs.append(movie_sec_dir)

    return CompilationOutcome(
        target_dir=target_dir,
        target_mkv=target_mkv,
        canonical_folder_path=canonical_folder_path,
        canonical_stem=canonical_stem,
        secondary_dirs=secondary_dirs,
        sec_mkv=sec_mkv,
        is_dual=is_dual,
        is_compilation=True,
        redundant_playall=False,
    )


def _split_and_dedup_compilation(
    pipeline: Any,
    mkv_path: Path,
    probe: MediaProbeResult,
    match_result: MatchResult,
    candidates: list[dict[str, Any]],
    season_num: int,
    staging_dir: Path,
    target_dir: Path,
    target_mkv: Path,
    canonical_folder_path: str,
    canonical_stem: str,
    temp_master_srt: Path,
    safe_stem: str,
    show_title: str,
    show_year: int,
    mov_title: str,
    mov_year: int,
    ed_folder: str,
    edition_str: str,
    uid_suffix: str,
    avg_ep_rt: float,
    is_dual: bool,
    covered_episodes: set[tuple[int, int]] | None,
    report_fn: Callable[[str, float], None],
    progress_callback: Callable[[str, float], None] | None,
) -> CompilationOutcome:
    report_fn("[4/5] Splitting Compilation Segments", 88.0)
    est_ep_count = max(2, min(len(candidates), round(probe.duration_seconds / avg_ep_rt)))
    split_times, segment_time_ranges = compute_segment_times(probe, est_ep_count, avg_ep_rt)
    segment_targets = build_segment_targets(
        pipeline,
        probe,
        match_result,
        candidates,
        split_times,
        target_dir,
        temp_master_srt,
        safe_stem,
        show_title,
        show_year,
        season_num,
        ed_folder,
        edition_str,
        uid_suffix,
    )
    covered_set = pipeline._get_covered_episodes(
        staging_dir=staging_dir,
        show_title=show_title,
        season_num=season_num,
        tmdb_id=match_result.tmdb_id,
        extra_covered=covered_episodes,
        exclude_source_path=mkv_path,
        exclude_staged_dir=target_dir,
    )
    total_seg_count = len(segment_targets)
    uncovered_pairs = [
        (t, r)
        for t, r in zip(segment_targets, segment_time_ranges, strict=False)
        if (int(t["s_num"]), int(t["ep_num"])) not in covered_set
    ]
    if not uncovered_pairs:
        return downgrade_redundant_compilation(
            pipeline,
            mkv_path,
            match_result,
            staging_dir,
            uid_suffix,
            season_num,
            total_seg_count,
            target_dir,
            target_mkv,
        )
    if len(uncovered_pairs) < total_seg_count:
        pipeline.log(
            f"  ✂️ [Partial Compilation Dedup] Extracting {len(uncovered_pairs)}/{total_seg_count} uncovered "
            f"segment(s) from '{mkv_path.name}' (skipping already-covered episodes: {sorted(covered_set)})."
        )
        segment_targets = [t for t, _ in uncovered_pairs]
        segment_time_ranges = [r for _, r in uncovered_pairs]
    return _execute_compilation_split(
        pipeline,
        mkv_path,
        probe,
        match_result,
        staging_dir,
        target_dir,
        target_mkv,
        canonical_folder_path,
        canonical_stem,
        segment_targets,
        segment_time_ranges,
        is_dual,
        mov_title,
        mov_year,
        ed_folder,
        edition_str,
        uid_suffix,
        progress_callback,
    )


def _resolve_dual_titles(
    match_result: MatchResult,
    tv_results: list[dict[str, Any]],
    movie_results: list[dict[str, Any]],
    clean_title: str,
) -> tuple[str, int, str, int, str, str]:
    raw_mov_title = movie_results[0].get("title", clean_title) if movie_results else match_result.title
    mov_title = sanitize_filename(raw_mov_title) or "Unknown Movie"
    mov_year = (
        extract_air_year(movie_results[0], key="release_date", fallback=match_result.year)
        if movie_results
        else match_result.year
    )
    raw_show_title = tv_results[0].get("name", clean_title) if tv_results else match_result.title
    show_title = sanitize_filename(raw_show_title) or "Unknown Show"
    show_year = extract_air_year(tv_results[0], fallback=match_result.year) if tv_results else match_result.year
    safe_ed = (
        sanitize_filename(match_result.edition_tag)
        if match_result.edition_tag
        else sanitize_filename(match_result.source_type)
    )
    ed_folder = match_result.edition_folder_name
    edition_str = f" {{edition-{safe_ed}}}" if safe_ed else ""
    return mov_title, mov_year, show_title, show_year, ed_folder, edition_str


def process_compilation_and_dual(
    pipeline: Any,
    mkv_path: Path,
    probe: MediaProbeResult,
    match_result: MatchResult,
    tv_results: list[dict[str, Any]],
    movie_results: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    clean_title: str,
    season_num: int,
    staging_dir: Path,
    target_dir: Path,
    target_mkv: Path,
    canonical_folder_path: str,
    canonical_stem: str,
    temp_master_srt: Path,
    safe_stem: str,
    uid_suffix: str,
    m_res: MatchResult | None,
    t_res: MatchResult | None,
    redundant_playall: bool,
    covered_episodes: set[tuple[int, int]] | None,
    report_fn: Callable[[str, float], None],
    progress_callback: Callable[[str, float], None] | None,
) -> CompilationOutcome:
    """Executes compilation chapter/time splitting, Play-All dedup, and gated dual staging."""
    avg_ep_rt = avg_episode_runtime(candidates)
    is_compilation = is_compilation_candidate(
        pipeline.config, tv_results, match_result, probe, redundant_playall, avg_ep_rt
    )
    has_special_keywords = any(
        k in f"{clean_title.lower()} {mkv_path.name.lower()}"
        for k in ("holiday", "christmas", "halloween", "thanksgiving", "special", "movie", "compilation", "feature")
    )
    is_dual = should_dual_stage(
        match_result,
        tv_results,
        movie_results,
        probe,
        m_res,
        t_res,
        is_compilation,
        redundant_playall,
        has_special_keywords,
    )
    mov_title, mov_year, show_title, show_year, ed_folder, edition_str = _resolve_dual_titles(
        match_result, tv_results, movie_results, clean_title
    )

    if is_compilation and candidates:
        return _split_and_dedup_compilation(
            pipeline,
            mkv_path,
            probe,
            match_result,
            candidates,
            season_num,
            staging_dir,
            target_dir,
            target_mkv,
            canonical_folder_path,
            canonical_stem,
            temp_master_srt,
            safe_stem,
            show_title,
            show_year,
            mov_title,
            mov_year,
            ed_folder,
            edition_str,
            uid_suffix,
            avg_ep_rt,
            is_dual,
            covered_episodes,
            report_fn,
            progress_callback,
        )

    secondary_dirs: list[Path] = []
    sec_mkv: Path | None = None
    if is_dual:
        secondary_dirs, sec_mkv = stage_dual_secondary(
            pipeline,
            mkv_path,
            match_result,
            staging_dir,
            target_dir,
            show_title,
            show_year,
            mov_title,
            mov_year,
            ed_folder,
            edition_str,
            uid_suffix,
        )

    return CompilationOutcome(
        target_dir=target_dir,
        target_mkv=target_mkv,
        canonical_folder_path=canonical_folder_path,
        canonical_stem=canonical_stem,
        secondary_dirs=secondary_dirs,
        sec_mkv=sec_mkv,
        is_dual=is_dual,
        is_compilation=is_compilation,
        redundant_playall=redundant_playall,
    )
