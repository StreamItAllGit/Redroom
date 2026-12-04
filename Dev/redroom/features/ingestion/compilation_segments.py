# @module: redroom.features.ingestion.compilation_segments
# @purpose: Chapter/time-based compilation segment timing and per-segment dialogue matching.
# @depends-on: contextlib, pathlib, typing, redroom.core.config, redroom.core.matcher, redroom.core.prober
# @exports: compute_segment_times, build_segment_targets
"""Compilation chapter/time segmentation and per-segment episode matching."""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any

from redroom.core.config import sanitize_filename
from redroom.core.matcher import MatchResult
from redroom.core.prober import MediaProbeResult


def compute_segment_times(
    probe: MediaProbeResult,
    est_ep_count: int,
    avg_ep_rt: float,
) -> tuple[list[int], list[tuple[int, int]]]:
    """Computes compilation split timestamps using aligned chapters or fallback runtime slicing."""
    cumulative_targets = [int(i * avg_ep_rt * 1000) for i in range(1, est_ep_count)]
    use_chapter_split = bool(probe.chapters and len(probe.chapters) >= est_ep_count)
    chosen_chapters: list[int] = []

    if use_chapter_split:
        for target_ms in cumulative_targets:
            best_ch = min(probe.chapters, key=lambda c: abs(c.start_time_ms - target_ms))
            if abs(best_ch.start_time_ms - target_ms) > 120_000:
                use_chapter_split = False
                break
            if best_ch.id not in chosen_chapters and best_ch.id > 1:
                chosen_chapters.append(best_ch.id)
        if len(chosen_chapters) != len(cumulative_targets):
            use_chapter_split = False

    total_ms = int(probe.duration_seconds * 1000)
    if use_chapter_split:
        chosen_chapters.sort()
        split_times = [0] + [c.start_time_ms for c in probe.chapters if c.id in chosen_chapters] + [total_ms]
    else:
        split_times = [0, *cumulative_targets, total_ms]

    ranges = [(split_times[i], split_times[i + 1]) for i in range(len(split_times) - 1)]
    return split_times, ranges


def build_segment_targets(
    pipeline: Any,
    probe: MediaProbeResult,
    match_result: MatchResult,
    candidates: list[dict[str, Any]],
    split_times: list[int],
    target_dir: Path,
    temp_master_srt: Path,
    safe_stem: str,
    show_title: str,
    show_year: int,
    season_num: int,
    ed_folder: str,
    edition_str: str,
    uid_suffix: str,
) -> list[dict[str, Any]]:
    """Slices subtitle dialogue per segment and resolves each segment's target path and episode."""
    available_candidates = list(candidates)
    segment_targets: list[dict[str, Any]] = []
    source_master_srt = temp_master_srt
    for cand_role in ("Master.srt", "Regular.srt", "Auto.srt", "Translation.srt"):
        cand_srt = target_dir / cand_role
        if cand_srt.exists() and cand_srt.stat().st_size > 0:
            source_master_srt = cand_srt
            break

    scratch = pipeline.config.scratch_dir
    for idx in range(len(split_times) - 1):
        start_ms, end_ms = split_times[idx], split_times[idx + 1]
        seg_duration_s = (end_ms - start_ms) / 1000.0
        seg_dialogue: dict[str, str] = {"opening": "", "middle": "", "climax": "", "all": ""}
        seg_scratch_srt = scratch / f"seg_diag_{safe_stem}_{idx}.srt"
        if source_master_srt.exists() and pipeline.sub_mgr.slice_srt(
            source_master_srt, start_ms, end_ms, seg_scratch_srt
        ):
            seg_dialogue = pipeline.sub_mgr.extract_dialogue_samples(seg_scratch_srt)
            with contextlib.suppress(OSError):
                seg_scratch_srt.unlink(missing_ok=True)

        seg_match = pipeline.matcher.match_episode(
            probe=probe,
            dialogue_samples=seg_dialogue,
            show_title=show_title,
            year=show_year,
            season_num=season_num,
            candidates=available_candidates if available_candidates else candidates,
            file_index=idx + 1,
            probed_seconds=seg_duration_s,
        )

        ep_num = int(seg_match.episode_num or (idx + 1))
        ep_name = sanitize_filename(seg_match.episode_title or f"Part {idx + 1}") or f"Part {idx + 1}"
        s_num = int(seg_match.season_num or season_num)
        s_title = sanitize_filename(seg_match.title or show_title) or show_title
        s_year = int(seg_match.year or show_year)
        available_candidates = [c for c in available_candidates if c.get("episode_number") != ep_num]

        rel_dir = (
            f"TV Shows\\{s_title} ({s_year})\\Season {s_num:02d}\\{s_title} ({s_year}) - "
            f"S{s_num:02d}E{ep_num:02d}\\{ed_folder}{uid_suffix}"
        )
        stem_val = (
            f"{s_title} ({s_year}) - S{s_num:02d}E{ep_num:02d} - {ep_name} - "
            f"{match_result.source_type} (Original){edition_str}{uid_suffix}"
        )
        segment_targets.append(
            {
                "rel_dir": rel_dir,
                "stem": stem_val,
                "start_ms": start_ms,
                "end_ms": end_ms,
                "ep_num": ep_num,
                "ep_name": ep_name,
                "s_num": s_num,
            }
        )
    return segment_targets
