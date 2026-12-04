# @module: redroom.features.ingestion.matching
# @purpose: Progressive local matching plus cross-season and multi-show fallbacks.
# @depends-on: typing, redroom.core.matcher, redroom.core.prober, redroom.core.tvdb_alignment
# @exports: build_redundant_playall_match, run_progressive_matching
"""Progressive local episode/movie matching with cross-season and multi-show fallbacks."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast

from redroom.core.matcher import ConfidenceBreakdown, MatchResult
from redroom.core.prober import MediaProbeResult
from redroom.core.tvdb_alignment import expand_multi_story_episodes
from redroom.features.ingestion.candidates import enrich_tv_candidates, extract_air_year


def build_redundant_playall_match(
    tv_show: dict[str, Any],
    probe: MediaProbeResult,
    season_num: int,
    inferred_year: int | None,
    avg_ep_rt: float,
    candidates: list[dict[str, Any]],
) -> MatchResult:
    """Builds a deferred MatchResult for a Play-All track already covered by standalone files."""
    est_eps = max(2, round(probe.duration_seconds / max(60.0, avg_ep_rt)))
    return MatchResult(
        matched=False,
        confidence=0.35,
        is_verified=False,
        requires_escalation=True,
        is_movie=False,
        title=tv_show["name"],
        year=extract_air_year(tv_show, fallback=inferred_year or 2000),
        season_num=season_num,
        episode_num=0,
        episode_title="Play-All Compilation",
        tmdb_id=tv_show.get("id"),
        source_type=probe.source_hint or "DVD",
        edition_tag=probe.edition_tag,
        method=(
            f"Redundant Play-All Compilation (all {est_eps} episodes already covered by "
            "standalone files; safe to Remove)"
        ),
        candidates_ranked=candidates[:30],
        confidence_breakdown=ConfidenceBreakdown(
            final_score=0.35,
            verdict="HOLD_REDUNDANT_PLAYALL",
            escalation_reasoning="Individual C1..Cn episode tracks already exist for this disc in the source folder.",
        ),
    )


def _call_match_movie(
    pipeline: Any,
    probe: MediaProbeResult,
    dialogue_samples: dict[str, str],
    movie_results: list[dict[str, Any]],
    clean_title: str,
) -> MatchResult:
    try:
        return cast(
            MatchResult,
            pipeline.matcher.match_movie(probe, dialogue_samples, movie_results, clean_title_hint=clean_title),
        )
    except TypeError:
        return cast(MatchResult, pipeline.matcher.match_movie(probe, dialogue_samples, movie_results))


def _call_match_episode(
    pipeline: Any,
    probe: MediaProbeResult,
    dialogue_samples: dict[str, str],
    show_title: str,
    year: int,
    season_num: int,
    candidates: list[dict[str, Any]],
    file_index: int,
    inferred_ep_index: int | None,
) -> MatchResult:
    try:
        return cast(
            MatchResult,
            pipeline.matcher.match_episode(
                probe=probe,
                dialogue_samples=dialogue_samples,
                show_title=show_title,
                year=year,
                season_num=season_num,
                candidates=candidates,
                file_index=file_index,
                inferred_ep_index=inferred_ep_index,
            ),
        )
    except TypeError:
        return cast(
            MatchResult,
            pipeline.matcher.match_episode(
                probe=probe,
                dialogue_samples=dialogue_samples,
                show_title=show_title,
                year=year,
                season_num=season_num,
                candidates=candidates,
                file_index=file_index,
            ),
        )


def _cross_season_fallback(
    pipeline: Any,
    probe: MediaProbeResult,
    dialogue_samples: dict[str, str],
    tv_results: list[dict[str, Any]],
    season_num: int,
    inferred_year: int | None,
    file_index: int,
    candidates: list[dict[str, Any]],
    match_result: MatchResult | None,
    m_res: MatchResult | None,
    t_res: MatchResult | None,
) -> tuple[MatchResult | None, MatchResult | None, list[dict[str, Any]], int]:
    tv_show = tv_results[0]
    show_id = int(tv_show["id"])
    show_year = extract_air_year(tv_show, fallback=inferred_year or 2000)
    tvdb_id = pipeline.tmdb.get_tv_external_ids(show_id).get("tvdb_id")
    show_details = pipeline.tmdb.get_tv_details(show_id)
    for s_entry in show_details.get("seasons", []):
        s_no = s_entry.get("season_number")
        if s_no is None or s_no == season_num:
            continue
        cand_s = expand_multi_story_episodes(pipeline.tmdb.get_tv_season(show_id, s_no).get("episodes", []))
        if not cand_s:
            continue
        enrich_tv_candidates(cand_s, tv_show["name"], show_id, tvdb_id, show_year, int(s_no))
        alt_res = pipeline.matcher.match_episode(
            probe=probe,
            dialogue_samples=dialogue_samples,
            show_title=tv_show["name"],
            year=show_year,
            season_num=s_no,
            candidates=cand_s,
            file_index=file_index,
        )
        curr_conf = t_res.confidence if t_res else (match_result.confidence if match_result else 0.0)
        if alt_res.confidence > curr_conf:
            t_res = alt_res
            candidates = cand_s
            season_num = int(s_no)
            match_result = (m_res if m_res.confidence >= t_res.confidence else t_res) if m_res else t_res
            if match_result.confidence >= pipeline.config.confidence_threshold:
                break
    return match_result, t_res, candidates, season_num


def _multi_show_fallback(
    pipeline: Any,
    probe: MediaProbeResult,
    dialogue_samples: dict[str, str],
    tv_results: list[dict[str, Any]],
    season_num: int,
    inferred_year: int | None,
    file_index: int,
    candidates: list[dict[str, Any]],
    match_result: MatchResult | None,
) -> tuple[MatchResult | None, list[dict[str, Any]]]:
    for alt_show in tv_results[1:4]:
        alt_show_id = int(alt_show["id"])
        alt_show_name = str(alt_show["name"])
        alt_year = extract_air_year(alt_show, fallback=inferred_year or 2000)
        alt_tvdb = pipeline.tmdb.get_tv_external_ids(alt_show_id).get("tvdb_id")

        alt_season_data = pipeline.tmdb.get_tv_season(alt_show_id, season_num)
        if not alt_season_data.get("episodes") and season_num != 1:
            alt_season_data = pipeline.tmdb.get_tv_season(alt_show_id, 1)

        alt_cands = expand_multi_story_episodes(alt_season_data.get("episodes", []))
        if not alt_cands:
            continue
        alt_resolved_s = int(alt_season_data.get("season_number", 1))
        enrich_tv_candidates(alt_cands, alt_show_name, alt_show_id, alt_tvdb, alt_year, alt_resolved_s)
        alt_res = pipeline.matcher.match_episode(
            probe=probe,
            dialogue_samples=dialogue_samples,
            show_title=alt_show_name,
            year=alt_year,
            season_num=alt_resolved_s,
            candidates=alt_cands,
            file_index=file_index,
        )
        curr_conf = match_result.confidence if match_result else 0.0
        if alt_res.confidence > curr_conf:
            match_result = alt_res
            candidates = alt_cands
            if match_result.confidence >= pipeline.config.confidence_threshold:
                break
        elif match_result:
            for r_cand in alt_res.candidates_ranked[:3]:
                if not any(k.get("id") == r_cand.get("id") for k in match_result.candidates_ranked):
                    match_result.candidates_ranked.append(r_cand)
    return match_result, candidates


def run_progressive_matching(
    pipeline: Any,
    probe: MediaProbeResult,
    dialogue_samples: dict[str, str],
    tv_results: list[dict[str, Any]],
    movie_results: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    clean_title: str,
    season_num: int,
    has_season_tag: bool,
    inferred_year: int | None,
    file_index: int,
    inferred_ep_index: int | None,
    fast_match_result: MatchResult | None,
    redundant_playall: bool,
    avg_ep_rt: float,
    report_fn: Callable[[str, float], None],
) -> tuple[MatchResult | None, MatchResult | None, MatchResult | None, list[dict[str, Any]], int]:
    """Runs local progressive matching, cross-season fallback, and multi-show fallback."""
    match_result = fast_match_result
    m_res = fast_match_result if (fast_match_result and fast_match_result.is_movie) else None
    t_res = fast_match_result if (fast_match_result and not fast_match_result.is_movie) else None

    if redundant_playall and tv_results:
        match_result = build_redundant_playall_match(
            tv_results[0], probe, season_num, inferred_year, avg_ep_rt, candidates
        )

    if match_result is None:
        report_fn(f"[3/5] Progressive Dialogue Matching: evaluating '{clean_title}'", 55.0)
        if tv_results and not movie_results:
            tv_show = tv_results[0]
            show_year = extract_air_year(tv_show, fallback=inferred_year or 2000)
            match_result = _call_match_episode(
                pipeline,
                probe,
                dialogue_samples,
                tv_show["name"],
                show_year,
                season_num,
                candidates,
                file_index,
                inferred_ep_index,
            )
            t_res = match_result
        elif movie_results and not tv_results:
            match_result = _call_match_movie(pipeline, probe, dialogue_samples, movie_results, clean_title)
            m_res = match_result
        else:
            m_res = (
                _call_match_movie(pipeline, probe, dialogue_samples, movie_results, clean_title)
                if (movie_results and (not has_season_tag or not tv_results))
                else None
            )
            if tv_results:
                tv_show = tv_results[0]
                show_year = extract_air_year(tv_show, fallback=inferred_year or 2000)
                resolved_s = int(candidates[0].get("season_number", season_num)) if candidates else season_num
                t_res = _call_match_episode(
                    pipeline,
                    probe,
                    dialogue_samples,
                    tv_show["name"],
                    show_year,
                    resolved_s,
                    candidates,
                    file_index,
                    inferred_ep_index,
                )
            if m_res and t_res:
                match_result = m_res if m_res.confidence >= t_res.confidence else t_res
            else:
                match_result = m_res or t_res

    if (
        not redundant_playall
        and not has_season_tag
        and tv_results
        and (not match_result or match_result.confidence < pipeline.config.confidence_threshold)
    ):
        match_result, t_res, candidates, season_num = _cross_season_fallback(
            pipeline,
            probe,
            dialogue_samples,
            tv_results,
            season_num,
            inferred_year,
            file_index,
            candidates,
            match_result,
            m_res,
            t_res,
        )

    if (
        not redundant_playall
        and tv_results
        and len(tv_results) > 1
        and (not match_result or match_result.confidence < pipeline.config.confidence_threshold)
    ):
        match_result, candidates = _multi_show_fallback(
            pipeline,
            probe,
            dialogue_samples,
            tv_results,
            season_num,
            inferred_year,
            file_index,
            candidates,
            match_result,
        )

    return match_result, m_res, t_res, candidates, season_num
