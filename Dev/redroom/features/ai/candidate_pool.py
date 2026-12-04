# @module: redroom.features.ai.candidate_pool
# @purpose: Micro-prompt builder, SRT transcript discovery, sibling MKV discovery, and candidate indexing.
# @depends-on: contextlib, json, os, re, pathlib, redroom.features.ai.text_utils
# @exports: build_micro_prompt, enrich_from_candidate, discover_srt_files, lookup_candidate_in_pool
"""Candidate pool indexing, transcript discovery, sibling collection, and micro-prompt assembly."""

import contextlib
import json
import os
import re
from pathlib import Path
from typing import Any

from redroom.features.ai.text_utils import clean_ai_episode_title


def build_micro_prompt(
    show_or_movie_hint: str,
    filename: str,
    runtime_seconds: float,
    dialogue_samples: dict[str, str],
    candidates: list[dict[str, Any]],
    disc_tag: str | None = None,
) -> dict[str, Any]:
    """Constructs a minimal, high-density JSON brief (~300-500 tokens) for disambiguation."""
    compact_dialogue = []
    if dialogue_samples.get("opening"):
        compact_dialogue.append(dialogue_samples["opening"][:600])
    if dialogue_samples.get("middle"):
        compact_dialogue.append(dialogue_samples["middle"][:300])
    if dialogue_samples.get("climax"):
        compact_dialogue.append(dialogue_samples["climax"][:300])

    max_cands = 26
    syn_limit = 200 if len(candidates) <= 8 else (140 if len(candidates) <= 16 else 100)
    trimmed_candidates = []
    for c in candidates[:max_cands]:
        s_val = int(c.get("season_number") or 0)
        e_val = int(c.get("episode_number") or 0)
        c_dict = {
            "id": c.get("id") or f"S{s_val:02d}E{e_val:02d}",
            "title": c.get("name") or c.get("title", ""),
            "expected_min": round(float(c.get("runtime") or c.get("expected_min") or 0), 1),
            "synopsis_sample": (c.get("overview") or c.get("synopsis_sample") or "")[:syn_limit],
        }
        for key in ("tmdb_id", "tvdb_id", "show_title", "season_number", "episode_number"):
            val = c.get(key)
            if (key == "show_title" and val) or (key != "show_title" and val is not None):
                c_dict[key] = val
        trimmed_candidates.append(c_dict)

    return {
        "task": "media_disambiguation",
        "instruction": (
            "Identify which candidate episode or movie release matches the given rip. "
            "Return JSON with 'matched_id', 'tmdb_id', 'tvdb_id' (if available), 'title', 'confidence' "
            "(0.0-1.0), and 'reasoning'."
        ),
        "item": {
            "hint": show_or_movie_hint,
            "filename": filename,
            "disc_tag": disc_tag,
            "probed_runtime_min": round(runtime_seconds / 60.0, 1),
            "dialogue_fragments": compact_dialogue,
        },
        "candidates": trimmed_candidates,
    }


def enrich_from_candidate(parsed: dict[str, Any], matched_c: dict[str, Any] | None) -> dict[str, Any]:
    """Backfills canonical metadata fields onto parsed AI response from a matched candidate dict."""
    rtype = str(parsed.get("resolution_type") or "single").strip().lower()
    is_extra = rtype in ("extra", "extra_featurette")
    show_hint = str((matched_c or {}).get("show_title") or parsed.get("show_title") or "").strip()
    is_movie = bool(
        (matched_c or {}).get("is_movie")
        if (matched_c and "is_movie" in matched_c and matched_c["is_movie"] is not None)
        else parsed.get("is_movie", False)
    )
    if not is_movie and not is_extra and parsed.get("title"):
        cleaned_t = clean_ai_episode_title(str(parsed.get("title") or ""), show_hint)
        if cleaned_t:
            parsed["title"] = cleaned_t

    if matched_c:
        cand_title = str(matched_c.get("title") or matched_c.get("name") or "").strip()
        if not is_movie and not is_extra:
            clean_cand = clean_ai_episode_title(cand_title, show_hint) or cand_title
            cur_t = clean_ai_episode_title(str(parsed.get("title") or ""), show_hint)
            if clean_cand and (
                not cur_t
                or (show_hint and cur_t.lower() == show_hint.lower())
                or bool(re.search(r"\bS\d{1,2}E\d{1,3}\b", str(parsed.get("title") or ""), re.IGNORECASE))
            ):
                parsed["title"] = clean_cand
            elif cur_t:
                parsed["title"] = cur_t
        elif not parsed.get("title") and cand_title:
            parsed["title"] = cand_title

        for key in ("tmdb_id", "tvdb_id", "season_number", "episode_number"):
            if key not in parsed or parsed[key] is None:
                parsed[key] = matched_c.get(key)
        if "show_title" in matched_c and not parsed.get("show_title"):
            parsed["show_title"] = matched_c.get("show_title")
        if "year" in matched_c and not parsed.get("year"):
            parsed["year"] = matched_c.get("year")
        if "is_movie" in matched_c and parsed.get("is_movie") is None:
            parsed["is_movie"] = matched_c.get("is_movie")
        parsed["matched_candidate"] = matched_c
    return parsed


def discover_srt_files(
    staged_dir: Path | None = None,
    transcript_paths: list[Path] | None = None,
) -> list[Path]:
    """Collects existing non-empty `.srt` transcript files in priority order."""
    found: list[Path] = []
    seen: set[str] = set()
    for p in transcript_paths or []:
        try:
            pp = Path(p)
            key = os.path.normcase(str(pp))
            if key not in seen and pp.exists() and pp.is_file() and pp.stat().st_size > 0:
                seen.add(key)
                found.append(pp)
        except OSError:
            continue

    if staged_dir:
        with contextlib.suppress(OSError):
            sd = Path(staged_dir)
            if sd.exists() and sd.is_dir():
                for pref in (
                    "Master.srt",
                    "Regular.srt",
                    "Auto.srt",
                    "Forced.srt",
                    "Commentary.srt",
                    "Translation.srt",
                    "Extra.srt",
                ):
                    cand_p = sd / pref
                    key = os.path.normcase(str(cand_p))
                    if key not in seen and cand_p.exists() and cand_p.stat().st_size > 0:
                        seen.add(key)
                        found.append(cand_p)
                for extra_p in sorted(sd.glob("*.srt")):
                    key = os.path.normcase(str(extra_p))
                    if key not in seen and extra_p.stat().st_size > 0:
                        seen.add(key)
                        found.append(extra_p)
    return found


def load_clean_srt_entries(srt_paths: list[Path], max_entries: int = 6000) -> list[tuple[str, str]]:
    """Parses the primary `.srt` file into compact `(HH:MM:SS, clean_dialogue)` entries."""
    if not srt_paths:
        return []
    try:
        raw = Path(srt_paths[0]).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []

    blocks = re.split(r"\r?\n\s*\r?\n", raw.strip())
    entries: list[tuple[str, str]] = []
    for blk in blocks:
        lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        ts_idx = 1 if re.match(r"^\d+$", lines[0]) else 0
        if ts_idx >= len(lines) or "-->" not in lines[ts_idx]:
            continue
        ts_start = lines[ts_idx].split("-->")[0].strip().split(",")[0].split(".")[0]
        txt = re.sub(r"<[^>]+>", "", " ".join(lines[ts_idx + 1 :])).strip()
        if txt:
            entries.append((ts_start, txt))
        if len(entries) >= max_entries:
            break
    return entries


def register_candidate_in_pool(pool: dict[str, dict[str, Any]], cand: dict[str, Any]) -> None:
    """Indexes a candidate under its primary ID and `SxxExx` alias."""
    cid = str(cand.get("id") or "").strip()
    if cid:
        pool[cid] = cand
    s_no = cand.get("season_number")
    e_no = cand.get("episode_number")
    if s_no is not None and e_no is not None:
        pool.setdefault(f"S{int(s_no):02d}E{int(e_no):02d}", cand)


def normalize_resolution_type(rtype: Any) -> str:
    """Normalizes LLM `resolution_type` variants into canonical topology identifiers."""
    raw = str(rtype or "single").strip().lower().replace("-", "_").replace(" ", "_")
    if raw in ("single", "single_episode", "episode", "tv_episode", "movie", "film", "standalone"):
        return "single"
    if raw in ("multi_episode", "multi", "double_episode", "combined_episodes", "two_part"):
        return "multi_episode"
    if raw in ("part_continuation", "part", "continuation", "split_part"):
        return "part_continuation"
    if raw in ("split_segments", "split", "compilation_split", "play_all_split", "segments"):
        return "split_segments"
    if raw in ("extra_featurette", "extra", "extras", "featurette", "bonus", "special_feature"):
        return "extra_featurette"
    return raw


def lookup_candidate_in_pool(
    pool: dict[str, dict[str, Any]],
    candidates: list[dict[str, Any]],
    matched_id: str,
    tmdb_id: int | None = None,
    season_num: int | None = None,
    episode_num: int | None = None,
    title_hint: str | None = None,
) -> dict[str, Any] | None:
    """Finds a matched candidate across initial candidates and dynamically discovered TMDB pools."""
    mid = str(matched_id or "").strip()

    def _norm_t(s: str) -> str:
        return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", s.lower())).strip()

    search_space: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    for c in [*candidates, *pool.values()]:
        if isinstance(c, dict) and id(c) not in seen_ids:
            seen_ids.add(id(c))
            search_space.append(c)
    if season_num is not None:
        search_space.sort(key=lambda x: 0 if x.get("season_number") == season_num else 1)

    norm_hint = ""
    if title_hint and mid not in ("SPLIT", "EXTRA"):
        cleaned_hint = clean_ai_episode_title(str(title_hint))
        norm_hint = _norm_t(cleaned_hint or str(title_hint))
        if len(norm_hint) >= 3:
            for c in search_space:
                c_raw = str(c.get("title") or c.get("name") or "").strip()
                if not c_raw:
                    continue
                c_clean = clean_ai_episode_title(c_raw, str(c.get("show_title") or ""))
                if _norm_t(c_clean or c_raw) == norm_hint:
                    return c

    if mid not in ("", "Unknown", "NONE", "null", "None", "SPLIT", "EXTRA") and mid in pool:
        return pool[mid]
    if season_num is not None and episode_num is not None:
        s_code = f"S{int(season_num):02d}E{int(episode_num):02d}"
        if s_code in pool:
            return pool[s_code]
        dvd_code = f"DVD_S{int(season_num):02d}E{int(episode_num):02d}"
        if dvd_code in pool:
            return pool[dvd_code]
        matched_int_s = int(season_num)
        matched_int_e = int(episode_num)
        for c in search_space:
            if (
                c.get("season_number") is not None
                and c.get("episode_number") is not None
                and int(str(c.get("season_number"))) == matched_int_s
                and int(str(c.get("episode_number"))) == matched_int_e
            ):
                return c
    if mid in ("SPLIT", "EXTRA"):
        return None
    if mid not in ("", "Unknown", "NONE", "null", "None"):
        if tmdb_id is not None and str(tmdb_id) in pool and episode_num is None:
            return pool[str(tmdb_id)]
        for c in search_space:
            c_id = str(c.get("id") or f"S{(c.get('season_number') or 0):02d}E{(c.get('episode_number') or 0):02d}")
            if c_id == mid or (episode_num is not None and str(c.get("episode_number")) == mid):
                return c

    if len(norm_hint) >= 3:
        for c in search_space:
            c_raw = str(c.get("title") or c.get("name") or "").strip()
            if not c_raw:
                continue
            parts = [p.strip() for p in re.split(r"[/;]", c_raw) if p.strip()]
            for p in parts:
                p_norm = _norm_t(clean_ai_episode_title(p, str(c.get("show_title") or "")) or p)
                if p_norm == norm_hint or (
                    len(norm_hint) >= 6 and p_norm and (norm_hint in p_norm or p_norm in norm_hint)
                ):
                    return c
    return None


def dump_valid_json_list(items: list[dict[str, Any]], max_chars: int = 16000) -> str:
    """Serializes a list of dicts as guaranteed-valid JSON within `max_chars`."""
    dumped = json.dumps(items)
    if len(dumped) <= max_chars:
        return dumped
    for ov_cap in (180, 100, 50, 0):
        shrunk = []
        for it in items:
            cp = dict(it)
            if "overview" in cp and isinstance(cp["overview"], str):
                cp["overview"] = cp["overview"][:ov_cap]
            if "guest_stars" in cp and ov_cap < 100:
                cp.pop("guest_stars", None)
            shrunk.append(cp)
        dumped = json.dumps(shrunk)
        if len(dumped) <= max_chars:
            return dumped
    return dumped


def collect_sibling_mkvs(anchor_path: Path | None) -> list[Path]:
    """Collects sibling `.mkv` files in the same folder and sibling Disc N folders for multi-disc sets."""
    if not anchor_path:
        return []
    sp = Path(anchor_path)
    parent = sp.parent if sp.suffix else sp
    if not parent or not parent.exists():
        return [sp] if sp.exists() else []

    found: list[Path] = []
    seen: set[str] = set()

    def _add_dir(d: Path) -> None:
        with contextlib.suppress(OSError):
            for p in sorted(d.glob("*.mkv")):
                if p.is_file():
                    k = os.path.normcase(str(p))
                    if k not in seen:
                        seen.add(k)
                        found.append(p)

    _add_dir(parent)
    with contextlib.suppress(OSError):
        if re.match(r"^(?:disc|disk|dvd|bd)\s*\d+$", parent.name.strip(), re.IGNORECASE):
            season_parent = parent.parent
            if season_parent and season_parent.exists():
                for sub in sorted(season_parent.iterdir()):
                    if (
                        sub.is_dir()
                        and sub != parent
                        and re.match(r"^(?:disc|disk|dvd|bd)\s*\d+$", sub.name.strip(), re.IGNORECASE)
                    ):
                        _add_dir(sub)
    return found
