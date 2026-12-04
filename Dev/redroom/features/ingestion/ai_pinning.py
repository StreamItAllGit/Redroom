# @module: redroom.features.ingestion.ai_pinning
# @purpose: Pins Antigravity AI candidate hypotheses into MatchResult.candidates_ranked.
# @depends-on: typing, redroom.core.antigravity_bridge, redroom.core.matcher
# @exports: find_tv_ep_title, pin_ai_candidate_suggestion
"""Candidate pinning and episode title lookup for AI disambiguation results."""

from __future__ import annotations

from typing import Any

from redroom.core.antigravity_bridge import clean_ai_episode_title
from redroom.core.matcher import MatchResult


def find_tv_ep_title(
    candidates: list[dict[str, Any]] | None,
    season_num: Any,
    ep_num: int,
    show_title: str,
) -> str:
    """Looks up a cleaned TV episode title from candidates by season and episode number."""
    if season_num is None or ep_num <= 0 or not candidates:
        return ""
    for cand in candidates:
        if (
            isinstance(cand, dict)
            and cand.get("season_number") == int(season_num)
            and cand.get("episode_number") == ep_num
        ):
            cleaned = clean_ai_episode_title(str(cand.get("title") or cand.get("name") or ""), show_title)
            if cleaned:
                return cleaned
    return ""


def _build_ai_candidate_entry(
    match_result: MatchResult,
    agy_response: dict[str, Any],
    fallback_candidates: list[dict[str, Any]] | None,
) -> tuple[dict[str, Any], bool, str]:
    conf_val = round(float(agy_response.get("confidence", 0.0) or 0.0), 4)
    raw_mc = agy_response.get("matched_candidate")
    mc: dict[str, Any] = raw_mc if isinstance(raw_mc, dict) else {}

    if "is_movie" in mc and mc["is_movie"] is not None:
        is_mov = bool(mc["is_movie"])
    elif agy_response.get("is_movie") is not None:
        is_mov = bool(agy_response["is_movie"])
    elif agy_response.get("episode_number") is not None or mc.get("episode_number") is not None:
        is_mov = False
    else:
        is_mov = bool(match_result.is_movie)

    show_t = str(
        mc.get("show_title") or agy_response.get("show_title") or ("" if is_mov else match_result.title) or ""
    ).strip()
    s_num = (
        mc.get("season_number")
        if mc.get("season_number") is not None
        else (
            agy_response.get("season_number")
            if agy_response.get("season_number") is not None
            else match_result.season_num
        )
    )
    e_num = mc.get("episode_number") if mc.get("episode_number") is not None else agy_response.get("episode_number")
    raw_t = str(agy_response.get("title") or mc.get("title") or mc.get("name") or "").strip()
    if not is_mov:
        ep_t = (
            clean_ai_episode_title(raw_t, show_t)
            or clean_ai_episode_title(str(mc.get("title") or mc.get("name") or ""), show_t)
            or raw_t
        )
        if not ep_t and s_num is not None and e_num is not None:
            ep_t = find_tv_ep_title(fallback_candidates, s_num, int(e_num), show_t)
    else:
        ep_t = ""

    c_id = str(mc.get("id") or agy_response.get("matched_id") or "").strip()
    if c_id in ("", "Unknown", "NONE", "null", "None"):
        c_id = (
            f"S{int(s_num):02d}E{int(e_num):02d}"
            if (not is_mov and s_num is not None and e_num is not None)
            else "AI_SUGGESTED"
        )

    tier_lbl = str(agy_response.get("tier_label") or "Antigravity AI").strip()
    reasoning = str(agy_response.get("reasoning") or "").strip()
    ai_cand: dict[str, Any] = {
        "id": c_id,
        "ai_recommended": True,
        "score": conf_val,
        "composite": conf_val,
        "is_movie": is_mov,
        "show_title": show_t if not is_mov else "",
        "title": (raw_t or match_result.title) if is_mov else (ep_t or raw_t),
        "name": (raw_t or match_result.title) if is_mov else (ep_t or raw_t),
        "episode_title": "" if is_mov else (ep_t or raw_t),
        "year": int(mc.get("year") or agy_response.get("year") or match_result.year or 2000),
        "season_number": int(s_num) if (not is_mov and s_num is not None) else None,
        "episode_number": int(e_num) if (not is_mov and e_num is not None) else None,
        "tmdb_id": mc.get("tmdb_id") or agy_response.get("tmdb_id") or match_result.tmdb_id,
        "tvdb_id": mc.get("tvdb_id") or agy_response.get("tvdb_id") or match_result.tvdb_id,
        "runtime": mc.get("runtime") or mc.get("expected_min"),
        "overview": f"AI ({tier_lbl}): {reasoning}"[:360] if reasoning else f"AI ({tier_lbl}) recommendation",
    }
    return ai_cand, is_mov, reasoning


def pin_ai_candidate_suggestion(
    match_result: MatchResult | None,
    agy_response: dict[str, Any] | None,
    fallback_candidates: list[dict[str, Any]] | None = None,
) -> None:
    """Pins a structured AI hypothesis (confidence >= 0.50) at index 0 of candidates_ranked."""
    if match_result is None or not isinstance(agy_response, dict):
        return
    conf_val = round(float(agy_response.get("confidence", 0.0) or 0.0), 4)
    raw_mc = agy_response.get("matched_candidate")
    mc: dict[str, Any] = raw_mc if isinstance(raw_mc, dict) else {}
    has_structured = bool(agy_response.get("title") or agy_response.get("episode_number") is not None or mc)
    if conf_val < 0.50 or not has_structured:
        return

    ai_cand, is_mov, reasoning = _build_ai_candidate_entry(match_result, agy_response, fallback_candidates)

    if (
        not is_mov
        and fallback_candidates
        and any(not bool(fc.get("is_movie")) for fc in fallback_candidates if isinstance(fc, dict))
    ):
        source_iter = [*(fallback_candidates or []), *(match_result.candidates_ranked or [])]
    else:
        source_iter = list(match_result.candidates_ranked or [])

    base_pool = [c_src for c_src in source_iter if isinstance(c_src, dict) and not c_src.get("ai_recommended")]
    deduped: list[dict[str, Any]] = [ai_cand]
    seen_keys: set[tuple[Any, Any, str]] = {
        (ai_cand.get("season_number"), ai_cand.get("episode_number"), str(ai_cand.get("title") or "").strip().lower())
    }
    for c_item in base_pool:
        k_item = (
            c_item.get("season_number"),
            c_item.get("episode_number"),
            str(c_item.get("title") or c_item.get("name") or "").strip().lower(),
        )
        if k_item in seen_keys:
            continue
        seen_keys.add(k_item)
        deduped.append(c_item)
    match_result.candidates_ranked = deduped[:30]
    if match_result.confidence_breakdown and reasoning and not match_result.confidence_breakdown.escalation_reasoning:
        match_result.confidence_breakdown.escalation_reasoning = reasoning
