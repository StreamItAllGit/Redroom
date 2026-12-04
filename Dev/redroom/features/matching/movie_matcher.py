# @module: redroom.features.matching.movie_matcher
# @purpose: Multi-signal progressive movie matching against candidate movie releases.
# @depends-on: re, typing, redroom.core.prober, models, scoring
# @exports: parse_release_year, match_movie
"""Multi-signal movie matching against candidate releases."""

from __future__ import annotations

import re
from typing import Any

from redroom.core.prober import MediaProbeResult
from redroom.features.matching.models import ConfidenceBreakdown, ConfidenceFactor, MatchResult
from redroom.features.matching.scoring import fuzz, score_dialogue_detailed, score_runtime


def parse_release_year(cand: dict[str, Any], default_from_field: bool = False) -> int:
    """Parses release year from TMDB release_date string or fallback year field."""
    release_date = str(cand.get("release_date") or "")
    if "-" in release_date:
        return int(release_date.split("-")[0])
    if default_from_field:
        return int(cand.get("year") or 0)
    return 0


def _score_movie_candidate(
    threshold: float,
    probe: MediaProbeResult,
    cand: dict[str, Any],
    dialogue_text: str,
    dialogue_stage: str,
    clean_filename: str,
    clean_title_hint: str | None,
) -> dict[str, Any]:
    title = str(cand.get("title", ""))
    year = parse_release_year(cand, default_from_field=False)
    overview = str(cand.get("overview", ""))
    runtime = float(cand.get("runtime", 0) or 0)
    tmdb_id = cand.get("id") or cand.get("tmdb_id")
    tvdb_id = cand.get("tvdb_id")

    s_runtime = score_runtime(probe.duration_seconds, runtime)
    d_info = score_dialogue_detailed(dialogue_text, overview, title)
    s_dialogue = float(d_info["score"])

    s_name = float(fuzz.token_set_ratio(title, clean_filename)) / 100.0
    if clean_title_hint:
        s_hint = float(fuzz.token_set_ratio(title, clean_title_hint)) / 100.0
        s_name = max(s_name, s_hint)

    composite = (0.45 * s_name) + (0.35 * s_dialogue) + (0.20 * s_runtime)
    expected_s = runtime * 60.0 if runtime > 0 else 0.0
    delta_s = abs(probe.duration_seconds - expected_s) if expected_s > 0 else 0.0

    factors = [
        ConfidenceFactor(
            name="Title & Hint Match",
            delta=round(0.45 * s_name, 4),
            description=f"Filename/folder similarity to '{title}' ({round(s_name * 100)}%)",
        ),
        ConfidenceFactor(
            name="Dialogue Alignment",
            delta=round(0.35 * s_dialogue, 4),
            description=f"{d_info['keyword_hits']}/{d_info['keyword_total']} synopsis keywords",
        ),
        ConfidenceFactor(
            name="Runtime Alignment",
            delta=round(0.20 * s_runtime, 4),
            description=(
                f"Probed {int(probe.duration_seconds)}s vs expected {int(expected_s)}s (\u0394{int(delta_s)}s)"
            ),
        ),
    ]
    breakdown = ConfidenceBreakdown(
        base_score=round(composite, 4),
        final_score=round(composite, 4),
        factors=factors,
        verdict="AUTO_MATCH" if composite >= threshold else "ESCALATE_TO_ROUNDTABLE",
        dialogue_score=s_dialogue,
        dialogue_stage=dialogue_stage,
        keyword_hits=int(d_info["keyword_hits"]),
        keyword_total=int(d_info["keyword_total"]),
        entity_hits=int(d_info["entity_hits"]),
        fuzzy_ratio=float(d_info["fuzzy_ratio"]),
        runtime_score=s_runtime,
        runtime_probed_s=probe.duration_seconds,
        runtime_expected_s=expected_s,
        runtime_delta_s=delta_s,
        name_score=s_name,
        title_bonus=bool(d_info["title_bonus"]),
    )
    return {
        "id": str(tmdb_id) if tmdb_id else title,
        "title": title,
        "year": year,
        "runtime": cand.get("runtime", 0) or 0,
        "composite": composite,
        "overview": overview,
        "tmdb_id": tmdb_id,
        "tvdb_id": tvdb_id,
        "breakdown": breakdown.to_dict(),
    }


def match_movie(
    threshold: float,
    probe: MediaProbeResult,
    dialogue_samples: dict[str, str],
    candidate_movies: list[dict[str, Any]],
    clean_title_hint: str | None = None,
) -> MatchResult:
    """Matches a movie against candidate movie releases."""
    if not candidate_movies:
        return MatchResult(
            matched=False,
            confidence=0.0,
            is_verified=False,
            title=probe.filename,
            year=0,
            is_movie=True,
            source_type=probe.source_hint,
            requires_escalation=True,
            confidence_breakdown=ConfidenceBreakdown(verdict="MANUAL_REVIEW"),
        )

    dialogue_text = dialogue_samples.get("all", "") or dialogue_samples.get("opening", "")
    dialogue_stage = "all" if dialogue_samples.get("all") else "opening"
    clean_filename = re.sub(r"[\._\-]", " ", probe.filename)

    ranked = [
        _score_movie_candidate(
            threshold,
            probe,
            cand,
            dialogue_text,
            dialogue_stage,
            clean_filename,
            clean_title_hint,
        )
        for cand in candidate_movies
    ]
    ranked.sort(key=lambda item: float(item["composite"]), reverse=True)
    top = ranked[0]
    confidence = round(float(top["composite"]), 3)
    is_verified = confidence >= threshold
    top_breakdown = ConfidenceBreakdown.from_dict(top.get("breakdown"))
    if top_breakdown:
        top_breakdown.verdict = "AUTO_MATCH" if is_verified else "ESCALATE_TO_ROUNDTABLE"

    return MatchResult(
        matched=True,
        confidence=confidence,
        is_verified=is_verified,
        title=str(top["title"]),
        year=int(top["year"]),
        is_movie=True,
        edition_tag=probe.edition_tag,
        source_type=probe.source_hint,
        method="Progressive Multi-Signal Matcher (Local 0-Token)",
        requires_escalation=not is_verified,
        candidates_ranked=ranked[:8],
        tmdb_id=top.get("tmdb_id"),
        tvdb_id=top.get("tvdb_id"),
        confidence_breakdown=top_breakdown,
    )
