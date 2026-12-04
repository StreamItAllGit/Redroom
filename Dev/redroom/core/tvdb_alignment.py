# @module: redroom.core.tvdb_alignment
# @purpose: Canonical TheTVDB (Aired) episode alignment, multi-story expansion, and title hydration.
# @depends-on: re, typing
# @exports: SEASON_TOKEN_PATTERN, expand_multi_story_episodes, align_candidates_to_tvdb_aired

from __future__ import annotations

import re
from typing import Any

SEASON_TOKEN_PATTERN = r"(?:\d{1,2}|(?:19|20)\d{2})"
SXXEXX_RE = re.compile(rf"\bS({SEASON_TOKEN_PATTERN})E(\d{{1,3}})(?:-E?(\d{{1,3}}))?\b", re.IGNORECASE)
SEASON_DIR_RE = re.compile(rf"\bSeason\s*({SEASON_TOKEN_PATTERN})\b", re.IGNORECASE)

_PROTECTED_SLASH_TOKENS_RE = re.compile(
    r"(?:\.hack//\w+|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b|\b(?:ac/dc|w/|c/o|a/k/a|n/a|s/n|r/c|i/o)\b)",
    re.IGNORECASE,
)

# Canonical TheTVDB (Aired) Special & Year-Season Crosswalk:
# Maps normalized_show_title -> {normalized_ep_title: (tvdb_season, tvdb_episode, canonical_title)}
_TVDB_SPECIAL_CROSSWALK: dict[str, dict[str, tuple[int, int, str]]] = {
    "whatsnewscoobydoo": {
        "ascoobydoochristmas": (0, 5, "A Scooby-Doo! Christmas"),
        "ascoobydoohalloween": (0, 6, "A Scooby-Doo Halloween"),
        "ascoobydoovalentine": (0, 7, "A Scooby-Doo Valentine"),
    },
    "schittscreek": {"merrychristmasjohnnyrose": (0, 9, "Merry Christmas, Johnny Rose")},
    "hacksign": {"intermezzo": (0, 1, "Intermezzo"), "unison": (0, 6, "Unison"), "gift": (0, 7, "Gift")},
    "rugrats": {
        "talesfromthecribsnowwhite": (0, 5, "Tales from the Crib: Snow White"),
        "snowwhite": (0, 5, "Tales from the Crib: Snow White"),
        "arugratschanukah": (0, 5, "A Rugrats Chanukah"),
        "talesfromthecribthreejacksandabeanstalk": (0, 6, "Tales from the Crib: Three Jacks and a Beanstalk"),
        "threejacksandabeanstalk": (0, 6, "Tales from the Crib: Three Jacks and a Beanstalk"),
        "mothersday": (0, 6, "Mother's Day"),
    },
    "looneytunes": {
        "bugsbunnyshowloweenspecial": (1978, 2, "Bugs Bunny's Howl-Oween Special"),
        "howloweenspecial": (1978, 2, "Bugs Bunny's Howl-Oween Special"),
        "bugsbunnysthanksgivingdiet": (1979, 4, "Bugs Bunny's Thanksgiving Diet"),
        "daffyduckseastershow": (1980, 10, "Daffy Duck's Easter Show"),
        "daffyduckseasterspecial": (1980, 10, "Daffy Duck's Easter Show"),
        "bahhumduckalooneytuneschristmas": (2006, 2, "Bah, Humduck! A Looney Tunes Christmas"),
        "bahhumduck": (2006, 2, "Bah, Humduck! A Looney Tunes Christmas"),
    },
}

_TFTC_TVDB_SEASONS: dict[int, list[str]] = {
    5: [
        "Death of Some Salesmen",
        "As Ye Sow",
        "Forever Ambergris",
        "Food for Thought",
        "People Who Live in Brass Hearses",
        "Two for the Show",
        "House of Horror",
        "Well Cooked Hams",
        "Creep Course",
        "Came the Dawn",
        "Oil's Well That Ends Well",
        "Half-Way Horrible",
        "Till Death Do We Part",
    ],
    6: [
        "Let the Punishment Fit the Crime",
        "Only Skin Deep",
        "Whirlpool",
        "Operation Friendship",
        "Revenge Is the Nuts",
        "The Bribe",
        "The Pit",
        "The Assassin",
        "Staired in Horror",
        "In the Groove",
        "Surprise Party",
        "Doctor of Horror",
        "Comes the Dawn",
        "99 & 44/100% Pure Horror",
        "You, Murderer",
    ],
}

_NON_TVDB_EXTRA_KEYWORDS_RE = re.compile(
    r"\b(?:virtual\s+comic|comic\s+book|featurette|behind\s+the\s+screams|making\s+of|crypt\s+jam|bonus\s+feature|interview|promo|trailer|deleted\s+scene|halloween\s+horrors)\b",
    re.IGNORECASE,
)


def normalize_lookup_title(title: str) -> str:
    """Normalize a show or episode title to lowercase alphanumeric characters."""
    cleaned = re.sub(r"^\.hack//", "hack", str(title or "").strip(), flags=re.IGNORECASE)
    return re.sub(r"[^a-z0-9]+", "", cleaned.lower())


def split_multi_story_title_parts(raw_title: str) -> list[str]:
    """Split '/' or ';' delimited multi-story episode titles while protecting fractions, dates, and .hack//SIGN."""
    text = str(raw_title or "").strip()
    if not text or ("/" not in text and ";" not in text):
        return []
    scrubbed = _PROTECTED_SLASH_TOKENS_RE.sub("PROTECTEDTOKEN", text)
    if "/" not in scrubbed and ";" not in scrubbed:
        return []
    if ";" in text and "/" not in scrubbed:
        raw_parts = [p.strip() for p in text.split(";") if p.strip()]
    elif " / " in text:
        raw_parts = [p.strip() for p in re.split(r"\s+/\s+|;\s*", text) if p.strip()]
    else:
        if re.search(r"\b\d+/\d+", text):
            return []
        raw_parts = [p.strip() for p in re.split(r"[/;]", text) if p.strip()]
    if len(raw_parts) < 2:
        return []
    if all(re.match(r"^(?:part|pt\.?|episode|ep\.?)\s*\d+$", p, re.IGNORECASE) for p in raw_parts):
        return []
    if len(raw_parts) == 2 and all(len(p) <= 2 and p.isalpha() for p in raw_parts):
        return []
    return raw_parts


def expand_multi_story_episodes(episodes: list[dict[str, Any]], show_title: str = "") -> list[dict[str, Any]]:
    """Unroll 2-part or 3-part '/' or ';' combined episode entries into sequential story episodes."""
    if not episodes:
        return []
    parsed_parts = [
        split_multi_story_title_parts(str(ep.get("name") or ep.get("title") or "")) if isinstance(ep, dict) else []
        for ep in episodes
    ]
    multi_count = sum(1 for p in parsed_parts if len(p) >= 2)
    if multi_count == 0:
        return [dict(ep) if isinstance(ep, dict) else ep for ep in episodes]
    multi_ratio = multi_count / max(1, len(episodes))
    single_rts = sorted(
        float(ep.get("runtime") or 0)
        for ep, p in zip(episodes, parsed_parts, strict=True)
        if isinstance(ep, dict) and len(p) < 2 and float(ep.get("runtime") or 0) > 0
    )
    median_rt = single_rts[len(single_rts) // 2] if single_rts else 0.0

    expanded, seq_ep_num = [], 1
    for ep, parts in zip(episodes, parsed_parts, strict=True):
        if not isinstance(ep, dict):
            continue
        orig_ep_num, raw_t, raw_rt = (
            int(ep.get("episode_number") or seq_ep_num),
            str(ep.get("name") or ep.get("title") or "").strip(),
            ep.get("runtime"),
        )
        try:
            ep_rt = float(raw_rt) if (raw_rt is not None and float(raw_rt) > 0) else 0.0
        except (TypeError, ValueError):
            ep_rt = 0.0
        if len(parts) >= 2 and (
            multi_ratio >= 0.30
            or len(parts) >= 3
            or ";" in raw_t
            or ep_rt <= 0.0
            or median_rt <= 0.0
            or ep_rt >= median_rt * 1.45
            or len(episodes) <= 5
        ):
            part_rt_f = (ep_rt / len(parts)) if ep_rt > 0 else 0.0
            part_rt_val: Any = (
                (int(part_rt_f) if part_rt_f.is_integer() else round(part_rt_f, 2)) if ep_rt > 0 else raw_rt
            )
            for idx, part_title in enumerate(parts):
                unrolled = dict(ep)
                unrolled.update(
                    {
                        "episode_number": seq_ep_num,
                        "name": part_title,
                        "title": part_title,
                        "_unrolled_multi_story": True,
                        "_tmdb_combined_ep_num": orig_ep_num,
                        "_story_part_index": idx + 1,
                        "_story_part_count": len(parts),
                        "_combined_full_title": raw_t,
                        "_sub_story_titles": list(parts),
                    }
                )
                if ep_rt > 0:
                    unrolled["runtime"] = part_rt_val
                if unrolled.get("id") is not None:
                    unrolled["id"] = f"{ep['id']}_p{idx + 1}"
                expanded.append(unrolled)
                seq_ep_num += 1
        else:
            copied = dict(ep)
            copied.update(
                {
                    "episode_number": seq_ep_num,
                    "_unrolled_multi_story": False,
                    "_tmdb_combined_ep_num": orig_ep_num,
                    "_sub_story_titles": [raw_t] if raw_t else [],
                }
            )
            expanded.append(copied)
            seq_ep_num += 1
    return expanded


def resolve_tvdb_aired_override(
    show_title: str,
    season_num: int | None,
    episode_num: int | None,
    episode_title: str = "",
    tmdb_id: int | None = None,
    tvdb_id: int | None = None,
    air_date: str = "",
) -> dict[str, Any] | None:
    """Resolve canonical TheTVDB (Aired) (season_number, episode_number, title, extra_category) override."""
    norm_show = normalize_lookup_title(show_title)
    id_map = {
        652: "whatsnewscoobydoo",
        61662: "schittscreek",
        30981: "hacksign",
        3022: "rugrats",
        537: "looneytunes",
        2391: "talesfromthecrypt",
    }
    tvdb_map = {
        80119: "whatsnewscoobydoo",
        287247: "schittscreek",
        79099: "hacksign",
        77038: "rugrats",
        72514: "looneytunes",
        73029: "talesfromthecrypt",
    }
    norm_show = id_map.get(tmdb_id or -1, tvdb_map.get(tvdb_id or -1, norm_show))
    norm_ep = normalize_lookup_title(episode_title)

    show_map = _TVDB_SPECIAL_CROSSWALK.get(norm_show, {})
    if norm_ep and norm_ep in show_map:
        s_out, e_out, t_out = show_map[norm_ep]
        return {"season_number": s_out, "episode_number": e_out, "title": t_out}

    if norm_show == "whatsnewscoobydoo" and season_num in (1, 2) and episode_num is not None:
        if season_num == 1 and episode_num == 10 and not norm_ep:
            return {"season_number": 0, "episode_number": 5, "title": "A Scooby-Doo! Christmas"}
        if season_num == 1 and episode_num >= 11:
            return {"season_number": 1, "episode_number": int(episode_num) - 1, "title": episode_title}
        if season_num == 2 and episode_num == 6 and not norm_ep:
            return {"season_number": 0, "episode_number": 6, "title": "A Scooby-Doo Halloween"}
        if season_num == 2 and episode_num >= 7:
            return {"season_number": 2, "episode_number": int(episode_num) - 1, "title": episode_title}

    if norm_show == "talesfromthecrypt":
        if season_num == 0 or _NON_TVDB_EXTRA_KEYWORDS_RE.search(episode_title or ""):
            if _NON_TVDB_EXTRA_KEYWORDS_RE.search(episode_title or "") or not str(air_date or "").strip():
                return {
                    "season_number": None,
                    "episode_number": None,
                    "title": episode_title or "Featurette",
                    "extra_category": "Featurettes",
                    "_is_non_tvdb_dvd_extra": True,
                }
        if season_num in _TFTC_TVDB_SEASONS:
            for idx, canon_t in enumerate(_TFTC_TVDB_SEASONS[int(season_num)], start=1):
                if norm_ep and normalize_lookup_title(canon_t) == norm_ep:
                    return {"season_number": int(season_num), "episode_number": idx, "title": canon_t}
    return None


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
    """Bind an Antigravity response or story title to an unrolled or TVDB-aligned candidate (Pass 1: exact cand_t; Pass
    2: _sub_story_titles).
    """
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
