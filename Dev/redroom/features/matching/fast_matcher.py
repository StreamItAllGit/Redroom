# @module: redroom.features.matching.fast_matcher
# @purpose: Fast-path movie and TV episode matchers using filename/title + vague runtime alignment.
# @depends-on: pathlib, re, typing, redroom.core.config, redroom.core.prober, models, movie_matcher, scoring
# @exports: try_fast_match_movie, try_fast_match_episode
"""Fast-path movie and episode matchers bypassing pre-match OCR when filename and runtime align."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from redroom.core.config import RedroomConfig
from redroom.core.prober import MediaProbeResult
from redroom.features.matching.models import ConfidenceBreakdown, ConfidenceFactor, MatchResult
from redroom.features.matching.movie_matcher import parse_release_year
from redroom.features.matching.scoring import (
    extract_explicit_episode_number,
    fuzz,
    is_generic_rip_name,
    is_vague_runtime_match,
    normalize_alnum_phrase,
    normalize_stem_words,
)


def _score_fast_movie_candidate(
    config: RedroomConfig,
    probe: MediaProbeResult,
    cand: dict[str, Any],
    norm_hint: str,
    clean_title_hint: str,
    inferred_year: int | None,
) -> tuple[dict[str, Any], ConfidenceBreakdown] | None:
    title = str(cand.get("title", ""))
    c_year = parse_release_year(cand, default_from_field=True)
    runtime = float(cand.get("runtime") or 0)
    overview = str(cand.get("overview", ""))
    tmdb_id = cand.get("id") or cand.get("tmdb_id")
    tvdb_id = cand.get("tvdb_id")

    norm_title = normalize_alnum_phrase(title)
    s_ratio = float(fuzz.ratio(norm_hint, norm_title)) / 100.0
    s_token = float(fuzz.token_sort_ratio(norm_hint, norm_title)) / 100.0
    s_name = max(s_ratio, s_token)
    if s_name < 0.88:
        return None
    if inferred_year and c_year and abs(inferred_year - c_year) > 1:
        return None

    rt_ok, s_runtime, delta_s = is_vague_runtime_match(config, probe.duration_seconds, runtime, is_movie=True)
    if not rt_ok:
        return None

    year_bonus = 0.05 if (inferred_year and c_year and abs(inferred_year - c_year) <= 1) else 0.0
    composite = min(1.0, round((0.60 * s_name) + (0.35 * s_runtime) + year_bonus, 4))
    expected_s = runtime * 60.0

    factors = [
        ConfidenceFactor(
            name="Fast-Path Title Match",
            delta=round(0.60 * s_name + year_bonus, 4),
            description=f"Properly named '{clean_title_hint}' matched '{title}' ({c_year}) ({round(s_name * 100)}%)",
        ),
        ConfidenceFactor(
            name="Vague Runtime Alignment",
            delta=round(0.35 * s_runtime, 4),
            description=(
                f"Probed {int(probe.duration_seconds // 60)}m ({int(probe.duration_seconds)}s) vs "
                f"expected {int(runtime)}m (\u0394{int(delta_s)}s)"
            ),
        ),
    ]
    breakdown = ConfidenceBreakdown(
        base_score=composite,
        final_score=composite,
        factors=factors,
        verdict="AUTO_MATCH",
        dialogue_score=0.0,
        dialogue_stage="fast-path (skipped)",
        runtime_score=s_runtime,
        runtime_probed_s=probe.duration_seconds,
        runtime_expected_s=expected_s,
        runtime_delta_s=delta_s,
        name_score=s_name,
    )
    entry = {
        "id": str(tmdb_id) if tmdb_id else title,
        "title": title,
        "year": c_year,
        "runtime": runtime,
        "composite": composite,
        "overview": overview,
        "tmdb_id": tmdb_id,
        "tvdb_id": tvdb_id,
        "breakdown": breakdown.to_dict(),
    }
    return entry, breakdown


def try_fast_match_movie(
    config: RedroomConfig,
    threshold: float,
    probe: MediaProbeResult,
    candidate_movies: list[dict[str, Any]],
    clean_title_hint: str,
    inferred_year: int | None = None,
) -> MatchResult | None:
    """Fast-Path movie matcher using clean Title (+ optional Year) and vague Runtime alignment.

    Skips pre-match subtitle demuxing/OCR when a properly named movie rip's runtime vaguely matches TMDB.
    """
    if not candidate_movies or is_generic_rip_name(probe.filename, clean_title_hint):
        return None

    best_cand: dict[str, Any] | None = None
    best_composite = 0.0
    best_breakdown: ConfidenceBreakdown | None = None
    ranked: list[dict[str, Any]] = []
    norm_hint = normalize_alnum_phrase(clean_title_hint)

    for cand in candidate_movies:
        scored = _score_fast_movie_candidate(config, probe, cand, norm_hint, clean_title_hint, inferred_year)
        if not scored:
            continue
        entry, breakdown = scored
        ranked.append(entry)
        composite = float(entry["composite"])
        if composite > best_composite:
            best_composite = composite
            best_cand = entry
            best_breakdown = breakdown

    if not best_cand or best_composite < max(0.85, threshold):
        return None

    ranked.sort(key=lambda item: float(item["composite"]), reverse=True)
    return MatchResult(
        matched=True,
        confidence=round(best_composite, 3),
        is_verified=True,
        title=str(best_cand["title"]),
        year=int(best_cand["year"]),
        is_movie=True,
        edition_tag=probe.edition_tag,
        source_type=probe.source_hint,
        method="Fast-Path (Name + Runtime Match)",
        requires_escalation=False,
        candidates_ranked=ranked[:8],
        tmdb_id=best_cand.get("tmdb_id"),
        tvdb_id=best_cand.get("tvdb_id"),
        confidence_breakdown=best_breakdown,
    )


def _find_fast_episode_candidate(
    probe: MediaProbeResult,
    season_num: int,
    candidates: list[dict[str, Any]],
) -> tuple[dict[str, Any] | None, str]:
    explicit_ep = extract_explicit_episode_number(probe.filename, season_num=season_num)
    if explicit_ep is not None:
        for cand in candidates:
            if int(cand.get("episode_number") or 0) == explicit_ep:
                return cand, f"Explicit S{season_num:02d}E{explicit_ep:02d} tag in filename"
        return None, ""

    stem_lower = normalize_stem_words(Path(probe.filename).stem)
    for cand in candidates:
        ep_title = str(cand.get("name") or cand.get("title") or "").strip()
        clean_ep = normalize_stem_words(ep_title)
        if len(clean_ep) >= 5 and re.search(rf"\b{re.escape(clean_ep)}\b", stem_lower):
            ep_num = int(cand.get("episode_number") or 0)
            return cand, f"Episode title '{ep_title}' (S{season_num:02d}E{ep_num:02d}) in filename"
    return None, ""


def try_fast_match_episode(
    config: RedroomConfig,
    threshold: float,
    probe: MediaProbeResult,
    show_title: str,
    year: int,
    season_num: int,
    candidates: list[dict[str, Any]],
    probed_seconds: float | None = None,
) -> MatchResult | None:
    """Fast-Path TV episode matcher when the filename explicitly specifies SxxExx or the episode title
    and the container runtime vaguely matches the TMDB episode runtime.
    """
    if not candidates:
        return None

    matched_cand, match_reason = _find_fast_episode_candidate(probe, season_num, candidates)
    if not matched_cand:
        return None

    effective_duration = probed_seconds if probed_seconds is not None else probe.duration_seconds
    runtime = float(matched_cand.get("runtime") or 0)
    rt_ok, s_runtime, delta_s = is_vague_runtime_match(config, effective_duration, runtime, is_movie=False)
    if not rt_ok:
        return None

    ep_num = int(matched_cand.get("episode_number") or 0)
    ep_title = str(matched_cand.get("name") or matched_cand.get("title") or "")
    c_show_title = str(matched_cand.get("show_title") or show_title)
    c_year = int(matched_cand.get("year") or year or 0)
    raw_s_num = matched_cand.get("season_number")
    c_season_num = int(raw_s_num) if raw_s_num is not None else int(season_num or 0)
    c_tmdb_id = matched_cand.get("tmdb_id") or matched_cand.get("show_id") or matched_cand.get("id")
    c_tvdb_id = matched_cand.get("tvdb_id")

    composite = min(1.0, round(0.60 + (0.35 * s_runtime), 4))
    if composite < max(0.85, threshold):
        composite = max(0.92, threshold)

    expected_s = runtime * 60.0
    factors = [
        ConfidenceFactor(name="Fast-Path Episode Identifier", delta=0.60, description=match_reason),
        ConfidenceFactor(
            name="Vague Runtime Alignment",
            delta=round(0.35 * s_runtime, 4),
            description=(
                f"Probed {int(effective_duration // 60)}m ({int(effective_duration)}s) vs expected "
                f"{int(runtime)}m (\u0394{int(delta_s)}s)"
            ),
        ),
    ]
    breakdown = ConfidenceBreakdown(
        base_score=composite,
        final_score=composite,
        factors=factors,
        verdict="AUTO_MATCH",
        dialogue_score=0.0,
        dialogue_stage="fast-path (skipped)",
        runtime_score=s_runtime,
        runtime_probed_s=effective_duration,
        runtime_expected_s=expected_s,
        runtime_delta_s=delta_s,
        sequence_score=1.0,
    )
    cand_entry = {
        "id": f"S{c_season_num:02d}E{ep_num:02d}",
        "episode_number": ep_num,
        "title": ep_title,
        "overview": matched_cand.get("overview", ""),
        "runtime": runtime,
        "composite": composite,
        "runtime_score": s_runtime,
        "dialogue_score": 0.0,
        "seq_score": 1.0,
        "stage": "fast-path",
        "season_number": c_season_num,
        "show_title": c_show_title,
        "year": c_year,
        "tmdb_id": c_tmdb_id,
        "tvdb_id": c_tvdb_id,
        "breakdown": breakdown.to_dict(),
    }
    return MatchResult(
        matched=True,
        confidence=round(composite, 3),
        is_verified=True,
        title=c_show_title,
        year=c_year,
        is_movie=False,
        season_num=c_season_num,
        episode_num=ep_num,
        episode_title=ep_title,
        edition_tag=probe.edition_tag,
        source_type=probe.source_hint,
        method="Fast-Path (Explicit Episode + Runtime Match)",
        requires_escalation=False,
        candidates_ranked=[cand_entry],
        tmdb_id=c_tmdb_id,
        tvdb_id=c_tvdb_id,
        confidence_breakdown=breakdown,
    )
