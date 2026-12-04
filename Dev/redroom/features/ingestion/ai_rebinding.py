# @module: redroom.features.ingestion.ai_rebinding
# @purpose: Antigravity AI escalation consultation and verified MatchResult rebinding.
# @depends-on: re, pathlib, typing, redroom.core.antigravity_bridge, redroom.core.config, redroom.core.matcher
# @exports: escalate_and_rebind_match
"""Antigravity AI escalation brief creation, consultation, and MatchResult rebinding."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.core.antigravity_bridge import clean_ai_episode_title
from redroom.core.config import sanitize_filename
from redroom.core.matcher import MatchResult
from redroom.core.prober import MediaProbeResult
from redroom.core.tvdb_alignment import bind_ai_story_candidate
from redroom.features.ingestion.ai_pinning import find_tv_ep_title
from redroom.features.ingestion.candidates import extract_air_year


def _build_escalation_brief(
    pipeline: Any,
    match_result: MatchResult,
    candidates: list[dict[str, Any]],
    clean_title: str,
    mkv_path: Path,
    probe: MediaProbeResult,
    dialogue_samples: dict[str, str],
) -> dict[str, Any] | None:
    merged: list[dict[str, Any]] = []
    seen_keys: set[tuple[Any, Any, Any, str]] = set()
    for bc in [*(match_result.candidates_ranked or []), *(candidates or [])]:
        if not isinstance(bc, dict):
            continue
        b_key = (
            bc.get("id"),
            bc.get("season_number"),
            bc.get("episode_number"),
            str(bc.get("title") or bc.get("name") or "").strip().lower(),
        )
        if b_key not in seen_keys:
            seen_keys.add(b_key)
            merged.append(bc)
    if not merged:
        return None
    brief: dict[str, Any] = pipeline.antigravity.build_micro_prompt(
        show_or_movie_hint=clean_title,
        filename=mkv_path.name,
        runtime_seconds=probe.duration_seconds,
        dialogue_samples=dialogue_samples,
        candidates=merged,
        disc_tag=probe.disc_tag,
    )
    return brief


def _consult_antigravity(
    pipeline: Any,
    brief: dict[str, Any],
    ai_mode: str,
    mkv_path: Path,
    temp_master_srt: Path,
    progress_callback: Callable[[str, float], None] | None,
) -> dict[str, Any]:
    srt_list = [temp_master_srt] if (temp_master_srt.exists() and temp_master_srt.stat().st_size > 0) else []
    try:
        res: dict[str, Any] = pipeline.antigravity.consult(
            brief,
            progress_callback=progress_callback,
            current_pct=60.0,
            escalation_mode=ai_mode,
            target_confidence=pipeline.config.confidence_threshold,
            source_path=mkv_path,
            transcript_paths=srt_list,
            tmdb_client=pipeline.tmdb,
        )
        return res
    except TypeError:
        try:
            res = pipeline.antigravity.consult(brief, progress_callback=progress_callback, current_pct=60.0)
            return res
        except TypeError:
            res = pipeline.antigravity.consult(brief)
            return res


def _select_ai_candidate(
    agy_response: dict[str, Any],
    match_result: MatchResult,
    candidates: list[dict[str, Any]],
    matched_id: str,
) -> dict[str, Any] | None:
    resp_s_num = agy_response.get("season_number")
    resp_e_num = agy_response.get("episode_number")
    resp_clean_t = clean_ai_episode_title(
        str(agy_response.get("title") or ""),
        str(agy_response.get("show_title") or match_result.title or ""),
    ).lower()
    cand_pool = [
        c
        for c in [*match_result.candidates_ranked, *(candidates or [])]
        if isinstance(c, dict) and not c.get("ai_recommended")
    ]

    if resp_clean_t and len(resp_clean_t) >= 4:
        for cand in cand_pool:
            c_clean_t = clean_ai_episode_title(
                str(cand.get("title") or cand.get("name") or ""),
                str(cand.get("show_title") or match_result.title or ""),
            ).lower()
            if c_clean_t and (
                c_clean_t == resp_clean_t
                or resp_clean_t in [seg.strip() for seg in re.split(r"[/;]", c_clean_t) if seg.strip()]
            ):
                return cand

    selected = bind_ai_story_candidate(
        agy_response, cand_pool, show_title=str(agy_response.get("show_title") or match_result.title or "")
    )
    if selected is not None:
        return selected

    raw_mc = agy_response.get("matched_candidate")
    if isinstance(raw_mc, dict):
        return raw_mc

    for cand in cand_pool:
        c_s, c_e = cand.get("season_number"), cand.get("episode_number")
        s_code = f"S{int(c_s) if c_s is not None else 0:02d}E{int(c_e) if c_e is not None else 0:02d}"
        c_id = str(cand.get("id") or s_code)
        ep_match = (
            resp_e_num is not None
            and c_e is not None
            and int(c_e) == int(resp_e_num)
            and (resp_s_num is None or c_s is None or int(c_s) == int(resp_s_num))
        )
        id_match = matched_id not in ("", "Unknown", "NONE", "null", "None") and (
            c_id == matched_id or s_code.upper() == matched_id.upper() or str(c_e) == matched_id
        )
        if ep_match or id_match:
            return cand
    return None


def _apply_ai_verification_meta(
    pipeline: Any,
    match_result: MatchResult,
    agy_response: dict[str, Any],
    candidates: list[dict[str, Any]],
) -> None:
    tier_lbl = agy_response.get("tier_label") or "Antigravity Micro-Brief"
    tok_cnt = int(agy_response.get("tokens_used", 0) or 0)
    tok_str = f" [{tok_cnt} tok]" if tok_cnt > 0 else ""
    match_result.confidence = agy_response["confidence"]
    match_result.is_verified = True
    match_result.method = f"{tier_lbl}{tok_str} ({agy_response.get('reasoning', '')[:60]}...)"
    match_result.requires_escalation = False
    if match_result.confidence_breakdown:
        match_result.confidence_breakdown.final_score = match_result.confidence
        match_result.confidence_breakdown.verdict = "AUTO_MATCH"
        match_result.confidence_breakdown.escalation_reasoning = agy_response.get("reasoning", "")
    pipeline._pin_ai_candidate_suggestion(match_result, agy_response, candidates)


def _apply_extra_resolution(
    match_result: MatchResult,
    agy_response: dict[str, Any],
    selected_cand: dict[str, Any] | None,
    mkv_path: Path,
) -> None:
    if agy_response.get("is_movie") is not None:
        match_result.is_movie = bool(agy_response["is_movie"])
    parent_title = str(
        agy_response.get("show_title")
        or (selected_cand.get("show_title") if selected_cand else "")
        or (selected_cand.get("title") if selected_cand and match_result.is_movie else "")
        or match_result.title
        or ""
    ).strip()
    if parent_title:
        match_result.title = parent_title
    if agy_response.get("year"):
        match_result.year = int(agy_response["year"])
    elif selected_cand and selected_cand.get("year"):
        match_result.year = int(selected_cand["year"])
    extra_lbl = clean_ai_episode_title(
        str(agy_response.get("title") or mkv_path.stem),
        str(match_result.title or ""),
    ) or sanitize_filename(mkv_path.stem)
    match_result.extra_category = "Extras"
    match_result.episode_title = extra_lbl
    match_result.season_num = None
    match_result.episode_num = None
    match_result.episode_end_num = None
    match_result.__dict__["is_compilation"] = False
    if agy_response.get("tmdb_id"):
        match_result.tmdb_id = agy_response["tmdb_id"]
    elif selected_cand and selected_cand.get("tmdb_id"):
        match_result.tmdb_id = selected_cand.get("tmdb_id")


def _apply_candidate_resolution(
    match_result: MatchResult,
    agy_response: dict[str, Any],
    selected_cand: dict[str, Any],
    candidates: list[dict[str, Any]],
) -> None:
    if "is_movie" in selected_cand and selected_cand["is_movie"] is not None:
        match_result.is_movie = bool(selected_cand["is_movie"])
    elif agy_response.get("is_movie") is not None:
        match_result.is_movie = bool(agy_response["is_movie"])
    elif selected_cand.get("episode_number") is not None or agy_response.get("episode_number") is not None:
        match_result.is_movie = False

    if not match_result.is_movie:
        if selected_cand.get("show_title"):
            match_result.title = selected_cand["show_title"]
        elif agy_response.get("show_title"):
            match_result.title = agy_response["show_title"]
        if selected_cand.get("year"):
            match_result.year = selected_cand["year"]
        if selected_cand.get("season_number") is not None:
            match_result.season_num = selected_cand["season_number"]
        elif agy_response.get("season_number") is not None:
            match_result.season_num = agy_response["season_number"]
        if selected_cand.get("episode_number") is not None:
            match_result.episode_num = selected_cand["episode_number"]
        elif agy_response.get("episode_number") is not None:
            match_result.episode_num = agy_response["episode_number"]

        best_ep = int(match_result.episode_num or 0)
        ep_hint = clean_ai_episode_title(str(agy_response.get("title") or ""), str(match_result.title or ""))
        best_ep_title = clean_ai_episode_title(
            str(selected_cand.get("title") or selected_cand.get("name") or ""),
            str(match_result.title or ""),
        )
        if not best_ep_title:
            best_ep_title = find_tv_ep_title(
                candidates, match_result.season_num, best_ep, str(match_result.title or "")
            )
        if (
            best_ep_title
            and ep_hint
            and ("/" in best_ep_title or ";" in best_ep_title)
            and ep_hint.lower() in [seg.strip().lower() for seg in re.split(r"[/;]", best_ep_title) if seg.strip()]
        ):
            best_ep_title = ep_hint
        cleaned_ep_t = (best_ep_title or ep_hint) if best_ep > 0 else (ep_hint or best_ep_title)
        if cleaned_ep_t:
            match_result.episode_title = cleaned_ep_t
    else:
        if selected_cand.get("title"):
            match_result.title = selected_cand["title"]
        if selected_cand.get("year"):
            match_result.year = selected_cand["year"]
        match_result.season_num = None
        match_result.episode_num = None
        match_result.episode_title = None

    match_result.tmdb_id = agy_response.get("tmdb_id") or selected_cand.get("tmdb_id")
    match_result.tvdb_id = agy_response.get("tvdb_id") or selected_cand.get("tvdb_id")


def _apply_episode_fallback_resolution(
    match_result: MatchResult,
    agy_response: dict[str, Any],
    tv_results: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    season_num: int,
) -> None:
    match_result.is_movie = False
    if agy_response.get("show_title"):
        match_result.title = agy_response["show_title"]
    elif tv_results:
        match_result.title = tv_results[0]["name"]
        if tv_results[0].get("first_air_date"):
            match_result.year = extract_air_year(tv_results[0], fallback=match_result.year)
    if agy_response.get("year"):
        match_result.year = int(agy_response["year"])
    if agy_response.get("season_number") is not None:
        match_result.season_num = int(agy_response["season_number"])
    elif match_result.season_num is None:
        match_result.season_num = season_num
    match_result.episode_num = int(agy_response["episode_number"])

    best_ep = int(match_result.episode_num or 0)
    ep_hint = clean_ai_episode_title(str(agy_response.get("title") or ""), str(match_result.title or ""))
    best_ep_title = find_tv_ep_title(candidates, match_result.season_num, best_ep, str(match_result.title or ""))
    resp_title = (best_ep_title or ep_hint) if best_ep > 0 else (ep_hint or best_ep_title)
    if resp_title:
        match_result.episode_title = resp_title
    if agy_response.get("tmdb_id"):
        match_result.tmdb_id = agy_response["tmdb_id"]
    elif tv_results and not match_result.tmdb_id:
        match_result.tmdb_id = tv_results[0].get("id")
    if agy_response.get("tvdb_id"):
        match_result.tvdb_id = agy_response["tvdb_id"]


def escalate_and_rebind_match(
    pipeline: Any,
    match_result: MatchResult | None,
    candidates: list[dict[str, Any]],
    tv_results: list[dict[str, Any]],
    clean_title: str,
    season_num: int,
    mkv_path: Path,
    probe: MediaProbeResult,
    dialogue_samples: dict[str, str],
    temp_master_srt: Path,
    auto_escalate: bool,
    redundant_playall: bool,
    is_compilation: bool,
    report_fn: Callable[[str, float], None],
    progress_callback: Callable[[str, float], None] | None,
) -> dict[str, Any] | None:
    """Escalates low-confidence matches to Antigravity AI and rebinds verified candidates."""
    if not match_result or match_result.confidence >= pipeline.config.confidence_threshold:
        return None

    match_result.requires_escalation = True
    brief = _build_escalation_brief(pipeline, match_result, candidates, clean_title, mkv_path, probe, dialogue_samples)

    ai_mode = str(getattr(pipeline.config, "ai_escalation_mode", "tiered") or "tiered").strip().lower()
    should_auto_escalate = (
        auto_escalate
        and not redundant_playall
        and ai_mode not in ("manual", "off", "none", "disabled")
        and brief is not None
        and not (is_compilation and getattr(pipeline.config, "enable_auto_split", True))
    )
    if not should_auto_escalate or brief is None:
        return brief

    if ai_mode == "micro":
        mode_tag = "Micro-Brief"
    elif ai_mode == "tier4" or (ai_mode == "tiered" and getattr(pipeline.config, "enable_tier4_auto", False)):
        mode_tag = "Tiered AI 1->4 Uncapped"
    else:
        mode_tag = "Tiered AI"

    report_fn(f"[3/5] Escalating to Antigravity ({mode_tag}) for disambiguation", 60.0)
    agy_response = _consult_antigravity(pipeline, brief, ai_mode, mkv_path, temp_master_srt, progress_callback)
    pipeline._pin_ai_candidate_suggestion(match_result, agy_response, candidates)

    matched_id = str(agy_response.get("matched_id", "") or "").strip() if isinstance(agy_response, dict) else ""
    if not (
        isinstance(agy_response, dict)
        and float(agy_response.get("confidence", 0) or 0.0) >= pipeline.config.confidence_threshold
        and (
            pipeline.antigravity._is_valid_topology_resolution(agy_response, pipeline.config.confidence_threshold)
            or matched_id not in ("", "Unknown", "NONE", "null", "None")
            or isinstance(agy_response.get("matched_candidate"), dict)
            or agy_response.get("episode_number") is not None
        )
    ):
        return brief

    selected_cand = _select_ai_candidate(agy_response, match_result, candidates, matched_id)
    res_type = str(agy_response.get("resolution_type") or "").strip().lower()
    is_extra_res = (
        matched_id.upper().startswith("EXTRA:")
        or res_type.startswith("extra")
        or bool(agy_response.get("extra_category"))
    )
    if is_extra_res:
        _apply_extra_resolution(match_result, agy_response, selected_cand, mkv_path)
        _apply_ai_verification_meta(pipeline, match_result, agy_response, candidates)
    elif selected_cand is not None:
        _apply_candidate_resolution(match_result, agy_response, selected_cand, candidates)
        _apply_ai_verification_meta(pipeline, match_result, agy_response, candidates)
    elif agy_response.get("episode_number") is not None:
        _apply_episode_fallback_resolution(match_result, agy_response, tv_results, candidates, season_num)
        _apply_ai_verification_meta(pipeline, match_result, agy_response, candidates)

    return brief
