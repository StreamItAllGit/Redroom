# @module: redroom.core.tvdb_alignment
# @purpose: Canonical TheTVDB (Aired) episode alignment, multi-story expansion, and title hydration facade.
# @depends-on: typing, redroom.core.tvdb_alignment_rules
# @exports: SEASON_TOKEN_PATTERN, expand_multi_story_episodes, align_candidates_to_tvdb_aired
"""Canonical TheTVDB (Aired) candidate alignment and MatchResult episode hydration."""

from __future__ import annotations

from typing import Any

from redroom.core.tvdb_alignment_rules import (
    _NON_TVDB_EXTRA_KEYWORDS_RE as _NON_TVDB_EXTRA_KEYWORDS_RE,
    _PROTECTED_SLASH_TOKENS_RE as _PROTECTED_SLASH_TOKENS_RE,
    _TFTC_TVDB_SEASONS,
    _TVDB_SPECIAL_CROSSWALK as _TVDB_SPECIAL_CROSSWALK,
    SEASON_DIR_RE as SEASON_DIR_RE,
    SEASON_TOKEN_PATTERN as SEASON_TOKEN_PATTERN,
    SXXEXX_RE,
    expand_multi_story_episodes,
    normalize_lookup_title,
    resolve_tvdb_aired_override,
    split_multi_story_title_parts,
)


def align_candidates_to_tvdb_aired(
    candidates: list[dict[str, Any]],
    show_title: str = "",
    season_num: int | None = None,
    tmdb_id: int | None = None,
    tvdb_id: int | None = None,
    ordering_source: str = "tvdb_aired",
) -> list[dict[str, Any]]:
    """Expand multi-story episodes and align season candidate coordinates to TheTVDB (Aired) order."""
    unrolled = expand_multi_story_episodes(candidates)
    if str(ordering_source or "tvdb_aired").strip().lower() != "tvdb_aired":
        return unrolled

    norm_show = normalize_lookup_title(show_title)
    if tmdb_id == 2391 or tvdb_id == 73029 or norm_show == "talesfromthecrypt":
        s_eff = season_num if season_num is not None else (unrolled[0].get("season_number") if unrolled else None)
        if s_eff in _TFTC_TVDB_SEASONS and len(unrolled) in (11, 13):
            canon_titles, rebuilt, ep0 = _TFTC_TVDB_SEASONS[int(s_eff)], [], unrolled[0]
            for p_idx in range(3):
                c_part = dict(ep0)
                c_part.update(
                    {
                        "season_number": int(s_eff),
                        "episode_number": p_idx + 1,
                        "name": canon_titles[p_idx],
                        "title": canon_titles[p_idx],
                        "_unrolled_multi_story": True,
                        "_tmdb_combined_ep_num": 1,
                        "_sub_story_titles": canon_titles[:3],
                    }
                )
                rebuilt.append(c_part)
            for rem_idx, rem_ep in enumerate(unrolled[1:], start=4):
                c_rem = dict(rem_ep)
                c_rem.update({"season_number": int(s_eff), "episode_number": rem_idx})
                rebuilt.append(c_rem)
            unrolled = rebuilt

    aligned, regular_seq, inline_special_shifted = [], 1, False
    for cand in unrolled:
        if not isinstance(cand, dict):
            continue
        c_copy = dict(cand)
        c_s, c_e, c_t = (
            c_copy.get("season_number", season_num),
            c_copy.get("episode_number"),
            str(c_copy.get("name") or c_copy.get("title") or "").strip(),
        )
        override = resolve_tvdb_aired_override(
            show_title=show_title or str(c_copy.get("show_title") or ""),
            season_num=int(c_s) if c_s is not None else season_num,
            episode_num=int(c_e) if c_e is not None else None,
            episode_title=c_t,
            tmdb_id=tmdb_id or c_copy.get("tmdb_id"),
            tvdb_id=tvdb_id or c_copy.get("tvdb_id"),
            air_date=str(c_copy.get("air_date") or "").strip(),
        )
        if override:
            if override.get("_is_non_tvdb_dvd_extra"):
                c_copy["_is_non_tvdb_dvd_extra"] = True
                c_copy["extra_category"] = override.get("extra_category", "Featurettes")
            else:
                if c_s in (1, 2) and override.get("season_number") == 0:
                    inline_special_shifted = True
                c_copy.update(
                    {
                        "_tmdb_original_season": c_s,
                        "_tmdb_original_episode": c_e,
                        "season_number": override["season_number"],
                        "episode_number": override["episode_number"],
                    }
                )
                if override.get("title"):
                    c_copy["name"] = c_copy["title"] = override["title"]
        elif inline_special_shifted and c_s in (1, 2) and c_e is not None:
            c_copy["_tmdb_original_episode"] = c_e
            c_copy["episode_number"] = regular_seq
        if c_copy.get("season_number") == c_s and not c_copy.get("_is_non_tvdb_dvd_extra"):
            regular_seq = int(c_copy.get("episode_number") or regular_seq) + 1
        aligned.append(c_copy)
    return aligned


def bind_ai_story_candidate(
    agy_response: dict[str, Any] | str,
    candidates: list[dict[str, Any]],
    show_title: str = "",
) -> dict[str, Any] | None:
    """Bind an Antigravity response or story title to an unrolled or TVDB-aligned candidate."""
    raw_resp_t = (
        agy_response
        if isinstance(agy_response, str)
        else str(agy_response.get("title") or agy_response.get("episode_title") or "").strip()
    )
    norm_resp_t = normalize_lookup_title(raw_resp_t)
    if not candidates or not norm_resp_t:
        return None
    dict_cands = [c for c in candidates if isinstance(c, dict)]
    for cand in dict_cands:
        if normalize_lookup_title(str(cand.get("title") or cand.get("name") or "").strip()) == norm_resp_t:
            return cand
    for cand in dict_cands:
        cand_t = str(cand.get("title") or cand.get("name") or "").strip()
        for sub_t in cand.get("_sub_story_titles") or split_multi_story_title_parts(cand_t):
            if normalize_lookup_title(sub_t) == norm_resp_t:
                return cand
    return None


def infer_multi_episode_end_num(
    match_result: Any,
    candidates: list[dict[str, Any]],
    probed_seconds: float = 0.0,
    source_stem: str = "",
) -> None:
    """Populate MatchResult.episode_end_num and combined episode_title on unsplit multi-episode rips."""
    if (
        match_result is None
        or getattr(match_result, "is_movie", False)
        or getattr(match_result, "extra_category", None)
    ):
        return
    ep_start = getattr(match_result, "episode_num", None)
    s_num = getattr(match_result, "season_num", None)
    if ep_start is None or int(ep_start) <= 0:
        return

    if source_stem and (m_rng := SXXEXX_RE.search(source_stem)) and m_rng.group(3):
        if int(m_rng.group(3)) > int(ep_start):
            match_result.episode_end_num = int(m_rng.group(3))

    if getattr(match_result, "episode_end_num", None) is None and probed_seconds > 0 and candidates:
        season_cands = [
            c for c in candidates if isinstance(c, dict) and int(c.get("season_number", s_num or 1)) == int(s_num or 1)
        ]
        runtimes = [float(c.get("runtime") or 0) * 60.0 for c in season_cands if c.get("runtime")]
        avg_rt = (sum(runtimes) / len(runtimes)) if runtimes else (25.0 * 60.0)
        if avg_rt > 0 and probed_seconds >= (1.75 * avg_rt):
            span = max(2, round(probed_seconds / avg_rt))
            max_ep = max((int(c.get("episode_number") or 0) for c in season_cands), default=int(ep_start) + span - 1)
            if min(max_ep, int(ep_start) + span - 1) > int(ep_start):
                match_result.episode_end_num = min(max_ep, int(ep_start) + span - 1)

    ep_end = getattr(match_result, "episode_end_num", None)
    if ep_end is not None and int(ep_end) > int(ep_start) and candidates:
        spanned_titles: list[str] = []
        for ep_i in range(int(ep_start), int(ep_end) + 1):
            for c in candidates:
                if (
                    isinstance(c, dict)
                    and int(c.get("season_number", s_num or 1)) == int(s_num or 1)
                    and int(c.get("episode_number") or 0) == ep_i
                ):
                    if (t_str := str(c.get("title") or c.get("name") or "").strip()) and t_str not in spanned_titles:
                        spanned_titles.append(t_str)
                    break
        if len(spanned_titles) >= 2:
            match_result.episode_title = " & ".join(spanned_titles)


def hydrate_episode_match_result(
    match_result: Any,
    candidates: list[dict[str, Any]],
    ordering_source: str = "tvdb_aired",
) -> None:
    """Apply TheTVDB (Aired) override, route non-TVDB featurettes, and hydrate episode titles."""
    if match_result is None or getattr(match_result, "is_movie", False):
        return
    if str(ordering_source or "tvdb_aired").strip().lower() == "tvdb_aired":
        ov = resolve_tvdb_aired_override(
            show_title=str(getattr(match_result, "title", "") or ""),
            season_num=getattr(match_result, "season_num", None),
            episode_num=getattr(match_result, "episode_num", None),
            episode_title=str(getattr(match_result, "episode_title", "") or ""),
            tmdb_id=getattr(match_result, "tmdb_id", None),
            tvdb_id=getattr(match_result, "tvdb_id", None),
        )
        if ov:
            if ov.get("_is_non_tvdb_dvd_extra"):
                match_result.extra_category = ov.get("extra_category", "Featurettes")
                match_result.season_num = match_result.episode_num = match_result.episode_end_num = None
                return
            match_result.season_num, match_result.episode_num = ov["season_number"], ov["episode_number"]
            if ov.get("title") and not getattr(match_result, "episode_end_num", None):
                match_result.episode_title = ov["title"]

    if getattr(match_result, "extra_category", None):
        return

    s_num, e_num = getattr(match_result, "season_num", None), getattr(match_result, "episode_num", None)
    for c in candidates or []:
        if isinstance(c, dict) and c.get("season_number") == s_num and c.get("episode_number") == e_num:
            if c.get("_is_non_tvdb_dvd_extra"):
                match_result.extra_category = str(c.get("extra_category") or "Featurettes")
                match_result.season_num = match_result.episode_num = match_result.episode_end_num = None
                return
            if not str(getattr(match_result, "episode_title", "") or "").strip() and (
                c_t := str(c.get("title") or c.get("name") or "").strip()
            ):
                match_result.episode_title = c_t
            break

    if not str(getattr(match_result, "episode_title", "") or "").strip():
        match_result.is_verified = False
        if getattr(match_result, "confidence", 0.0) > 0.70:
            match_result.confidence = 0.70
