# @module: redroom.features.ingestion.pre_match
# @purpose: Pre-match TMDB discovery, Play-All check, and Stage 1.5 fast-path evaluation.
# @depends-on: dataclasses, re, pathlib, typing, redroom.core.matcher, redroom.core.prober
# @exports: PreMatchContext, prepare_pre_match_context
"""Pre-match TMDB discovery, redundant Play-All check, and fast-path matching."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from redroom.core.matcher import MatchResult
from redroom.core.prober import MediaProbeResult
from redroom.core.tvdb_alignment import (
    SEASON_DIR_RE as _TVDB_SEASON_DIR_RE,
    SEASON_TOKEN_PATTERN as _SEASON_TOK_PAT,
)
from redroom.features.ingestion.candidates import (
    avg_episode_runtime,
    build_tv_season_candidates,
    extract_air_year,
    query_tmdb_for_path,
)


@dataclass
class PreMatchContext:
    """Intermediate discovery and fast-match state produced before dialogue demuxing."""

    probe: MediaProbeResult
    working_uid: str
    clean_title: str
    inferred_year: int | None
    inferred_ep_index: int | None
    has_season_tag: bool
    season_num: int
    tv_results: list[dict[str, Any]]
    movie_results: list[dict[str, Any]]
    candidates: list[dict[str, Any]]
    avg_ep_rt: float
    is_compilation_est: bool
    redundant_playall: bool
    fast_match_result: MatchResult | None


def _try_fast_match(
    pipeline: Any,
    probe: MediaProbeResult,
    tv_results: list[dict[str, Any]],
    movie_results: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    season_num: int,
    has_season_tag: bool,
    is_compilation: bool,
    clean_title: str,
    inferred_year: int | None,
    report_fn: Callable[[str, float], None],
) -> MatchResult | None:
    if getattr(pipeline.config, "deep_scan", False):
        return None
    fast_match: MatchResult | None = None
    if tv_results and candidates and not is_compilation and hasattr(pipeline.matcher, "try_fast_match_episode"):
        fast_match = pipeline.matcher.try_fast_match_episode(
            probe=probe,
            show_title=tv_results[0]["name"],
            year=extract_air_year(tv_results[0], fallback=inferred_year or 2000),
            season_num=season_num,
            candidates=candidates,
        )
    if (
        fast_match is None
        and movie_results
        and not has_season_tag
        and hasattr(pipeline.matcher, "try_fast_match_movie")
    ):
        fast_match = pipeline.matcher.try_fast_match_movie(
            probe=probe,
            candidate_movies=movie_results,
            clean_title_hint=clean_title,
            inferred_year=inferred_year,
        )
    if fast_match is not None:
        report_fn(
            f"[1.5/5] ⚡ Fast-Matched via Name + Runtime: {fast_match.title} ({fast_match.year}) "
            f"[{int(fast_match.confidence * 100)}%] — skipping pre-match demuxing",
            50.0,
        )
    return fast_match


def prepare_pre_match_context(
    pipeline: Any,
    mkv_path: Path,
    probe: MediaProbeResult,
    working_uid: str,
    report_fn: Callable[[str, float], None],
) -> PreMatchContext:
    """Runs TMDB lookup, Play-All sibling detection, and Stage 1.5 fast-path evaluation."""
    title_candidates, inferred_year = pipeline.extract_title_candidates_from_path(mkv_path)
    clean_title = title_candidates[0] if title_candidates else mkv_path.stem
    inferred_ep_index = pipeline.infer_disc_episode_index(mkv_path)
    s_match = re.search(
        rf"\bS({_SEASON_TOK_PAT})(?:E\d+\b|\b)", mkv_path.name, re.IGNORECASE
    ) or _TVDB_SEASON_DIR_RE.search(str(mkv_path))
    season_num = int(s_match.group(1)) if s_match else 1
    tv_results, movie_results = query_tmdb_for_path(
        pipeline.tmdb, title_candidates, clean_title, inferred_year, season_num if s_match else None
    )
    if tv_results and len(title_candidates) > 1 and tv_results[0].get("name"):
        clean_title = tv_results[0]["name"]

    candidates, _ = build_tv_season_candidates(
        pipeline.tmdb, pipeline.config, tv_results, movie_results, season_num, inferred_year, align_tvdb=True
    )
    avg_ep_rt = avg_episode_runtime(candidates)
    is_compilation_est = bool(tv_results) and (probe.duration_seconds >= (1.8 * avg_ep_rt))
    est_eps_skip = max(2, round(probe.duration_seconds / max(60.0, avg_ep_rt))) if is_compilation_est else 2
    redundant_playall = is_compilation_est and pipeline.has_individual_disc_episode_siblings(
        mkv_path, expected_episode_count=est_eps_skip
    )
    if redundant_playall:
        report_fn(
            f"[1.5/5] ⏭️ Redundant Play-All Compilation detected (~{est_eps_skip} eps — C1..Cn siblings "
            "already present on disc); skipping OCR & splitting",
            50.0,
        )

    fast_match_result = _try_fast_match(
        pipeline,
        probe,
        tv_results,
        movie_results,
        candidates,
        season_num,
        s_match is not None,
        is_compilation_est,
        clean_title,
        inferred_year,
        report_fn,
    )
    return PreMatchContext(
        probe=probe,
        working_uid=working_uid,
        clean_title=clean_title,
        inferred_year=inferred_year,
        inferred_ep_index=inferred_ep_index,
        has_season_tag=s_match is not None,
        season_num=season_num,
        tv_results=tv_results,
        movie_results=movie_results,
        candidates=candidates,
        avg_ep_rt=avg_ep_rt,
        is_compilation_est=is_compilation_est,
        redundant_playall=redundant_playall,
        fast_match_result=fast_match_result,
    )
