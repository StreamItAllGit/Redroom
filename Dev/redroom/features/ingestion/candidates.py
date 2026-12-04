# @module: redroom.features.ingestion.candidates
# @purpose: TMDB candidate querying, TV season episode alignment, and candidate refresh.
# @depends-on: re, typing, redroom.core.matcher, redroom.core.prober, redroom.core.tvdb_alignment
# @exports: get_tv_season_episodes, query_tmdb_for_path, build_tv_season_candidates, refresh_candidates_for_item
"""TMDB search, TV episode candidate hydration, and candidate refresh helpers."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from redroom.core.matcher import MatchResult
from redroom.core.prober import MediaProbeResult
from redroom.core.tvdb_alignment import (
    align_candidates_to_tvdb_aired,
    expand_multi_story_episodes,
)
from redroom.features.ingestion.models import StagedItem


def extract_air_year(
    entry: dict[str, Any],
    key: str = "first_air_date",
    fallback: int = 2000,
) -> int:
    """Parses a 4-digit year from a TMDB date string or returns fallback."""
    raw = str(entry.get(key) or "").strip()
    if raw:
        head = raw.split("-")[0]
        if head.isdigit():
            return int(head)
    return fallback


def avg_episode_runtime(candidates: Sequence[dict[str, Any]]) -> float:
    """Computes average episode runtime in seconds (defaults to 1500s / 25m)."""
    if candidates:
        runtimes = [float(c.get("runtime", 0) or 0) * 60.0 for c in candidates if c.get("runtime")]
        if runtimes:
            return sum(runtimes) / len(runtimes)
    return 25.0 * 60.0


def enrich_tv_candidates(
    candidates: list[dict[str, Any]],
    show_title: str,
    show_id: int,
    tvdb_id: Any,
    year: int,
    resolved_season: int,
) -> None:
    """Attaches show metadata fields in-place to each episode candidate dictionary."""
    for cand in candidates:
        cand["show_title"] = show_title
        cand["show_id"] = show_id
        cand["tmdb_id"] = show_id
        cand["tvdb_id"] = tvdb_id
        cand["year"] = year
        if "season_number" not in cand:
            cand["season_number"] = resolved_season


def get_tv_season_episodes(
    tmdb: Any,
    config: Any,
    show_id: int,
    season_num: int,
    show_title: str = "",
) -> list[dict[str, Any]]:
    """Fetches TMDB season episodes, expands multi-story entries, and aligns to TheTVDB (Aired)."""
    s_data = tmdb.get_tv_season(show_id, season_num) or {}
    raw_eps = s_data.get("episodes", []) if isinstance(s_data, dict) else []
    ordering_src = str(getattr(config, "tv_episode_ordering_source", "tvdb_aired") or "tvdb_aired")
    return align_candidates_to_tvdb_aired(
        list(raw_eps),
        show_title=show_title,
        season_num=season_num,
        tmdb_id=show_id,
        ordering_source=ordering_src,
    )


def query_tmdb_for_path(
    tmdb: Any,
    title_candidates: list[str],
    clean_title: str,
    inferred_year: int | None,
    required_season: int | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Queries TMDB TV and Movie endpoints with resilient fallbacks and movie runtime enrichment."""
    if hasattr(tmdb, "search_tv_resilient"):
        tv_results: list[dict[str, Any]] = tmdb.search_tv_resilient(
            title_candidates,
            first_air_date_year=inferred_year,
            required_season=required_season,
        )
    else:
        tv_results = tmdb.search_tv(clean_title, first_air_date_year=inferred_year)

    if hasattr(tmdb, "search_movie_resilient"):
        movie_results: list[dict[str, Any]] = tmdb.search_movie_resilient(
            title_candidates,
            primary_release_year=inferred_year,
        )
    else:
        movie_results = tmdb.search_movie(clean_title, primary_release_year=inferred_year)

    for mov in movie_results[:5]:
        if "runtime" not in mov or not mov.get("runtime"):
            details = tmdb.get_movie_details(mov["id"])
            if details and "runtime" in details:
                mov["runtime"] = details.get("runtime", 0)

    return tv_results, movie_results


def build_tv_season_candidates(
    tmdb: Any,
    config: Any,
    tv_results: list[dict[str, Any]],
    movie_results: list[dict[str, Any]],
    season_num: int,
    inferred_year: int | None,
    *,
    align_tvdb: bool = True,
) -> tuple[list[dict[str, Any]], str]:
    """Builds hydrated episode candidate list for the top TMDB TV show result."""
    if not tv_results:
        return [], ""

    tv_show = tv_results[0]
    show_id = int(tv_show["id"])
    show_name = str(tv_show.get("name") or "")
    show_year = extract_air_year(tv_show, fallback=inferred_year or 2000)
    ext_ids = tmdb.get_tv_external_ids(show_id)
    tvdb_id = ext_ids.get("tvdb_id")
    season_data = tmdb.get_tv_season(show_id, season_num)
    if not season_data.get("episodes") and movie_results:
        season_data = tmdb.get_tv_season(show_id, 0) or tmdb.get_tv_season(show_id, 1)
    resolved_season = int(season_data.get("season_number", season_num))
    raw_eps = list(season_data.get("episodes", []))

    if align_tvdb:
        ordering_src = str(getattr(config, "tv_episode_ordering_source", "tvdb_aired") or "tvdb_aired")
        candidates = align_candidates_to_tvdb_aired(
            raw_eps,
            show_title=show_name,
            season_num=resolved_season,
            tmdb_id=show_id,
            tvdb_id=tvdb_id,
            ordering_source=ordering_src,
        )
    else:
        candidates = expand_multi_story_episodes(raw_eps)

    enrich_tv_candidates(candidates, show_name, show_id, tvdb_id, show_year, resolved_season)
    return candidates, show_name


def _evaluate_refresh_matches(
    pipeline: Any,
    probe: MediaProbeResult,
    dialogue_samples: dict[str, str],
    tv_results: list[dict[str, Any]],
    movie_results: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    season_num: int,
    inferred_year: int | None,
    inferred_ep_index: int | None,
    clean_title: str,
    allow_movie: bool,
) -> MatchResult | None:
    t_res: MatchResult | None = None
    m_res: MatchResult | None = None
    if tv_results and candidates:
        tv_show = tv_results[0]
        show_year = extract_air_year(tv_show, fallback=inferred_year or 2000)
        try:
            t_res = pipeline.matcher.match_episode(
                probe=probe,
                dialogue_samples=dialogue_samples,
                show_title=tv_show["name"],
                year=show_year,
                season_num=season_num,
                candidates=candidates,
                file_index=max(1, inferred_ep_index or 1),
                inferred_ep_index=inferred_ep_index,
            )
        except TypeError:
            t_res = pipeline.matcher.match_episode(
                probe=probe,
                dialogue_samples=dialogue_samples,
                show_title=tv_show["name"],
                year=show_year,
                season_num=season_num,
                candidates=candidates,
            )

    if movie_results and allow_movie:
        try:
            m_res = pipeline.matcher.match_movie(probe, dialogue_samples, movie_results, clean_title_hint=clean_title)
        except TypeError:
            m_res = pipeline.matcher.match_movie(probe, dialogue_samples, movie_results)

    if m_res and t_res:
        return m_res if m_res.confidence > t_res.confidence else t_res
    return t_res or m_res


def refresh_candidates_for_item(pipeline: Any, item: StagedItem) -> dict[str, Any]:
    """Re-discovers TMDB candidates and re-evaluates ProgressiveMatcher for a staged item."""
    mkv_path = item.source_path
    title_candidates, inferred_year = pipeline.extract_title_candidates_from_path(mkv_path)
    clean_title = title_candidates[0] if title_candidates else mkv_path.stem
    inferred_ep_index = pipeline.infer_disc_episode_index(mkv_path)

    s_match = re.search(r"\bS(\d{1,2})(?:E\d+\b|\b)", mkv_path.name, re.IGNORECASE) or re.search(
        r"\bSeason\s*(\d{1,2})\b", str(mkv_path), re.IGNORECASE
    )
    season_num = int(s_match.group(1)) if s_match else int(item.match_result.season_num or 1)
    req_season = season_num if (s_match or not item.match_result.is_movie) else None

    tv_results, movie_results = query_tmdb_for_path(
        pipeline.tmdb, title_candidates, clean_title, inferred_year, req_season
    )

    edition_tag, disc_tag, source_hint = pipeline.prober.extract_tags_from_name(mkv_path.name)
    sz_bytes = mkv_path.stat().st_size if mkv_path.exists() else 0
    probe = MediaProbeResult(
        path=mkv_path,
        filename=mkv_path.name,
        size_bytes=sz_bytes,
        duration_seconds=float(item.runtime_seconds or 0.0),
        edition_tag=edition_tag,
        disc_tag=disc_tag,
        source_hint=source_hint,
    )

    candidates, resolved_show_name = build_tv_season_candidates(
        pipeline.tmdb, pipeline.config, tv_results, movie_results, season_num, inferred_year, align_tvdb=False
    )
    if resolved_show_name:
        clean_title = resolved_show_name

    avg_ep_rt = avg_episode_runtime(candidates)
    is_unsplit_compilation = bool(tv_results and candidates) and (probe.duration_seconds >= (1.8 * avg_ep_rt))
    est_ep_count = max(2, round(probe.duration_seconds / max(60.0, avg_ep_rt))) if is_unsplit_compilation else 1

    best_match = _evaluate_refresh_matches(
        pipeline,
        probe,
        item.dialogue_samples,
        tv_results,
        movie_results,
        candidates,
        season_num,
        inferred_year,
        inferred_ep_index,
        clean_title,
        allow_movie=s_match is None,
    )

    return {
        "match_result": best_match,
        "candidates": (best_match.candidates_ranked if (best_match and best_match.candidates_ranked) else candidates),
        "clean_title": clean_title,
        "is_unsplit_compilation": is_unsplit_compilation,
        "estimated_episodes": est_ep_count,
    }
