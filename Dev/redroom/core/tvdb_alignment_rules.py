# @module: redroom.core.tvdb_alignment_rules
# @purpose: TheTVDB canonical crosswalk tables, multi-story title expansion, and override rules
# @depends-on: re, typing
# @exports: SEASON_TOKEN_PATTERN, normalize_lookup_title, expand_multi_story_episodes, resolve_tvdb_aired_override
"""Canonical TheTVDB crosswalk tables and multi-story episode unrolling helpers."""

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
