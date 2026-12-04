# @module: redroom.features.matching.episode_matcher
# @purpose: Progressive multi-window TV episode matching orchestration and TVDB hydration.
# @depends-on: logging, re, typing, redroom.core.config, redroom.core.prober, episode_scoring, models, scoring
# @exports: match_episode
"""Progressive multi-window TV episode matcher with TVDB alignment hydration."""

from __future__ import annotations

import logging
import re
from typing import Any

from redroom.core.config import RedroomConfig
from redroom.core.prober import MediaProbeResult
from redroom.features.matching.episode_scoring import (
    build_episode_breakdown,
    evaluate_episode_dialogue,
    find_verbatim_title_ep_nums,
    refresh_early_exit_breakdown,
    resolve_disc_track_number,
    resolve_sequence_alignment,
)
from redroom.features.matching.models import ConfidenceBreakdown, MatchResult
from redroom.features.matching.scoring import normalize_phrase_for_title_match, score_runtime

_LOGGER = logging.getLogger(__name__)


def _score_episode_candidate(
    cand: dict[str, Any],
    *,
    stage_name: str,
    current_dialogue: str,
    curr_d_lower: str,
    dialogue_samples: dict[str, str],
    verbatim_title_ep_nums: set[int],
    show_title: str,
    year: int,
    season_num: int,
    file_index: int,
    effective_duration: float,
    inferred_ep_index: int | None,
    disc_num: int | None,
    multi_disc_num: int | None,
    threshold: float,
) -> dict[str, Any]:
    ep_num = int(cand.get("episode_number") or 0)
    ep_title = str(cand.get("name") or cand.get("title") or "")
    synopsis = str(cand.get("overview") or "")
    runtime = float(cand.get("runtime", 0) or 0)

    s_runtime = score_runtime(effective_duration, runtime)
    d_info, raw_dialogue_score, s_dialogue, unique_title_boosted = evaluate_episode_dialogue(
        stage_name,
        current_dialogue,
        dialogue_samples,
        synopsis,
        ep_title,
        ep_num,
        verbatim_title_ep_nums,
        s_runtime,
    )
    s_seq, seq_desc = resolve_sequence_alignment(file_index, ep_num, inferred_ep_index, disc_num, multi_disc_num)

    base_composite = (0.50 * s_dialogue) + (0.30 * s_runtime) + (0.20 * s_seq)
    composite = base_composite

    consensus_boost = False
    if (
        s_seq >= 0.85
        and s_runtime >= 0.85
        and s_dialogue >= 0.55
        and (raw_dialogue_score >= 0.45 or int(d_info["keyword_hits"]) >= 2)
    ):
        composite = min(1.0, composite * 1.15)
        consensus_boost = True

    clean_ep = ep_title.strip().lower()
    title_phrase_hit = (ep_num in verbatim_title_ep_nums) or (
        len(clean_ep) >= 5 and bool(curr_d_lower) and bool(re.search(rf"\b{re.escape(clean_ep)}\b", curr_d_lower))
    )
    if title_phrase_hit:
        composite = min(1.0, composite * 1.15)

    breakdown = build_episode_breakdown(
        ep_title=ep_title,
        stage_name=stage_name,
        d_info=d_info,
        s_dialogue=s_dialogue,
        s_runtime=s_runtime,
        s_seq=s_seq,
        seq_desc=seq_desc,
        effective_duration=effective_duration,
        runtime=runtime,
        base_composite=base_composite,
        composite=composite,
        threshold=threshold,
        consensus_boost=consensus_boost,
        unique_title_boosted=unique_title_boosted,
        title_phrase_hit=title_phrase_hit,
    )

    raw_s_num = cand.get("season_number")
    c_season_num = int(raw_s_num) if raw_s_num is not None else int(season_num or 0)
    return {
        "id": cand.get("id") or f"S{c_season_num:02d}E{ep_num:02d}",
        "episode_number": ep_num,
        "title": ep_title,
        "overview": synopsis,
        "runtime": cand.get("runtime", 0) or 0,
        "composite": composite,
        "runtime_score": s_runtime,
        "dialogue_score": s_dialogue,
        "seq_score": s_seq,
        "stage": stage_name,
        "season_number": c_season_num,
        "show_title": cand.get("show_title") or show_title,
        "year": cand.get("year") or year,
        "tmdb_id": cand.get("tmdb_id") or cand.get("show_id") or cand.get("id"),
        "tvdb_id": cand.get("tvdb_id"),
        "breakdown": breakdown.to_dict(),
    }


def _hydrate_tvdb_alignment(
    res_obj: MatchResult,
    candidates: list[dict[str, Any]],
    config: RedroomConfig,
) -> None:
    try:
        from redroom.core.tvdb_alignment import hydrate_episode_match_result
    except ImportError:
        return
    ordering_src = str(getattr(config, "tv_episode_ordering_source", "tvdb_aired") or "tvdb_aired")
    try:
        hydrate_episode_match_result(res_obj, candidates, ordering_source=ordering_src)
    except (TypeError, ValueError, KeyError, AttributeError) as exc:
        _LOGGER.debug("TVDB alignment hydration skipped: %s", exc)


def match_episode(
    config: RedroomConfig,
    threshold: float,
    probe: MediaProbeResult,
    dialogue_samples: dict[str, str],
    show_title: str,
    year: int,
    season_num: int,
    candidates: list[dict[str, Any]],
    file_index: int = 1,
    probed_seconds: float | None = None,
    inferred_ep_index: int | None = None,
) -> MatchResult:
    """Progressively matches a TV episode against candidate season episodes."""
    ranked_candidates: list[dict[str, Any]] = []
    disc_num, multi_disc_num = resolve_disc_track_number(probe, inferred_ep_index)
    effective_duration = probed_seconds if probed_seconds is not None else probe.duration_seconds

    stages = [
        ("opening", dialogue_samples.get("opening", "")),
        ("opening + middle", f"{dialogue_samples.get('opening', '')} {dialogue_samples.get('middle', '')}".strip()),
        ("all windows", dialogue_samples.get("all", "")),
    ]

    best_result: dict[str, Any] | None = None
    for stage_name, current_dialogue in stages:
        curr_d_lower = current_dialogue.lower()
        curr_d_norm = normalize_phrase_for_title_match(current_dialogue)
        verbatim_eps = find_verbatim_title_ep_nums(curr_d_norm, candidates)

        stage_rankings = [
            _score_episode_candidate(
                cand,
                stage_name=stage_name,
                current_dialogue=current_dialogue,
                curr_d_lower=curr_d_lower,
                dialogue_samples=dialogue_samples,
                verbatim_title_ep_nums=verbatim_eps,
                show_title=show_title,
                year=year,
                season_num=season_num,
                file_index=file_index,
                effective_duration=effective_duration,
                inferred_ep_index=inferred_ep_index,
                disc_num=disc_num,
                multi_disc_num=multi_disc_num,
                threshold=threshold,
            )
            for cand in candidates
        ]
        stage_rankings.sort(key=lambda item: float(item["composite"]), reverse=True)
        top = stage_rankings[0] if stage_rankings else None

        if top:
            if best_result is None or float(top["composite"]) > float(best_result["composite"]):
                best_result = top
                ranked_candidates = stage_rankings
            if float(top["composite"]) >= threshold:
                refresh_early_exit_breakdown(top, stage_name, current_dialogue, dialogue_samples)
                break

    if not best_result:
        return MatchResult(
            matched=False,
            confidence=0.0,
            is_verified=False,
            title=show_title,
            year=year,
            is_movie=False,
            season_num=season_num,
            source_type=probe.source_hint,
            requires_escalation=True,
            tmdb_id=candidates[0].get("tmdb_id") if candidates else None,
            tvdb_id=candidates[0].get("tvdb_id") if candidates else None,
            confidence_breakdown=ConfidenceBreakdown(verdict="MANUAL_REVIEW"),
        )

    confidence = round(float(best_result["composite"]), 3)
    is_verified = confidence >= threshold
    best_breakdown = ConfidenceBreakdown.from_dict(best_result.get("breakdown"))
    if best_breakdown:
        best_breakdown.verdict = "AUTO_MATCH" if is_verified else "ESCALATE_TO_ROUNDTABLE"

    res_obj = MatchResult(
        matched=True,
        confidence=confidence,
        is_verified=is_verified,
        title=str(best_result.get("show_title", show_title)),
        year=int(best_result.get("year", year) or 0),
        is_movie=False,
        season_num=int(best_result.get("season_number", season_num) or 0),
        episode_num=int(best_result["episode_number"]),
        episode_title=str(best_result["title"]),
        edition_tag=probe.edition_tag,
        source_type=probe.source_hint,
        method=f"Progressive Dialogue ({best_result.get('stage', 'multi-window')}) + Runtime + Sequence",
        requires_escalation=not is_verified,
        candidates_ranked=ranked_candidates[:30],
        tmdb_id=best_result.get("tmdb_id"),
        tvdb_id=best_result.get("tvdb_id"),
        confidence_breakdown=best_breakdown,
    )
    _hydrate_tvdb_alignment(res_obj, candidates, config)
    return res_obj
