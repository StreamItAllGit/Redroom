# @module: redroom.features.ai.folder_offline
# @purpose: Zero-token deterministic holistic folder topology solver with anchor exclusion and split detection.
# @depends-on: re, pathlib, redroom.features.ai.text_utils
# @exports: solve_folder_offline_deterministic
"""Zero-token deterministic holistic folder solver for offline fallback and synthetic fixtures."""

import re
from pathlib import Path
from typing import Any

from redroom.features.ai.text_utils import STOPWORDS, _hms_to_seconds, _seconds_to_hms


def _detect_offline_split_segments(
    bridge: Any,
    fname: str,
    dur_s: float,
    entries: list[tuple[str, str]],
    shared_candidates: list[dict[str, Any]],
    assigned_ep_nums: set[int],
    partial_eps_seen: dict[int, int],
    avg_exp_min: float,
    base_meta: dict[str, Any],
) -> dict[str, Any] | None:
    """Detects Play-All or multi-episode split segments from timestamped transcript shifts."""
    ep_hits: list[tuple[float, dict[str, Any]]] = []
    for cand in shared_candidates:
        ep_no = int(cand.get("episode_number") or 0)
        c_title_norm = bridge._normalize_phrase(str(cand.get("title") or cand.get("name") or ""))
        c_syn = str(cand.get("overview") or cand.get("synopsis_sample") or "")
        c_tokens = {
            w.lower()
            for w in re.findall(r"\b[A-Za-z0-9]{4,}\b", f"{c_syn} {c_title_norm}")
            if w.lower() not in STOPWORDS
        }
        first_ts: float | None = None
        for ts_str, line_txt in entries:
            ln_norm = bridge._normalize_phrase(line_txt)
            title_hit = len(c_title_norm) >= 5 and bool(re.search(rf"\b{re.escape(c_title_norm)}\b", ln_norm))
            kw_cnt = sum(1 for tok in c_tokens if re.search(rf"\b{re.escape(tok)}\b", ln_norm))
            if title_hit or kw_cnt >= 3:
                first_ts = _hms_to_seconds(ts_str)
                break
        if first_ts is not None and ep_no not in assigned_ep_nums:
            ep_hits.append((first_ts, cand))

    ep_hits.sort(key=lambda x: x[0])
    distinct_hits: list[tuple[float, dict[str, Any]]] = []
    for ts_h, c_h in ep_hits:
        if not distinct_hits or (ts_h - distinct_hits[-1][0]) >= 60.0:
            distinct_hits.append((ts_h, c_h))

    if len(distinct_hits) < 2:
        return None

    base_season = int(base_meta["season"])
    segs_out = []
    for idx_h, (ts_h, c_h) in enumerate(distinct_hits):
        seg_start = 0.0 if idx_h == 0 else ts_h
        seg_end = distinct_hits[idx_h + 1][0] if (idx_h + 1) < len(distinct_hits) else dur_s
        seg_dur_min = max(0.0, seg_end - seg_start) / 60.0
        c_exp = float(c_h.get("expected_min") or c_h.get("runtime") or avg_exp_min)
        ep_no = int(c_h.get("episode_number") or 0)
        is_partial = c_exp > 0 and seg_dur_min < (0.72 * c_exp)
        p_num = 1 if is_partial else None
        if is_partial:
            partial_eps_seen[ep_no] = 1
        else:
            assigned_ep_nums.add(ep_no)
        segs_out.append(
            {
                "start_timestamp": _seconds_to_hms(seg_start),
                "end_timestamp": _seconds_to_hms(seg_end),
                "matched_id": str(c_h.get("id") or f"S{base_season:02d}E{ep_no:02d}"),
                "season_number": int(c_h.get("season_number") or base_season),
                "episode_number": ep_no,
                "part_number": p_num,
                "title": c_h.get("title") or c_h.get("name") or "",
            }
        )
    return {
        "matched_id": "SPLIT",
        "resolution_type": "split_segments",
        "show_title": base_meta["show"],
        "year": base_meta["year"],
        "tmdb_id": base_meta["tmdb_id"],
        "tvdb_id": base_meta["tvdb_id"],
        "season_number": base_season,
        "segments": segs_out,
        "confidence": 0.95,
        "reasoning": (
            f"Detected {len(segs_out)} distinct episode segments inside '{fname}' from timestamped transcript shifts."
        ),
    }


def _detect_offline_bonus_extra(
    fname: str,
    joined_txt: str,
    dur_min: float,
    avg_exp_min: float,
    base_meta: dict[str, Any],
) -> dict[str, Any] | None:
    """Classifies short disc bonus tracks / featurettes / deleted scenes."""
    is_d_track = bool(re.search(r"[\s_-][Dd]\d+\b", fname))
    is_bonus_word = bool(
        re.search(
            r"\b(?:featurette|behind the scenes|deleted scene|interview|making of|trailer)\b",
            f"{fname} {joined_txt}",
            re.IGNORECASE,
        )
    )
    if not ((is_d_track or is_bonus_word) and avg_exp_min > 0 and 0 < dur_min < (0.62 * avg_exp_min)):
        return None
    clean_extra = re.sub(r"\.[Mm][Kk][Vv]$", "", fname).strip()
    return {
        "matched_id": "EXTRA",
        "resolution_type": "extra_featurette",
        "title": clean_extra,
        "show_title": base_meta["show"],
        "year": base_meta["year"],
        "tmdb_id": base_meta["tmdb_id"],
        "tvdb_id": base_meta["tvdb_id"],
        "extra_category": "Deleted Scenes" if "deleted" in f"{fname} {joined_txt}".lower() else "Featurettes",
        "confidence": 0.93,
        "reasoning": (
            f"Short bonus track ({dur_min:.1f}m vs ~{avg_exp_min:.1f}m episode runtime) classified as Featurettes."
        ),
    }


def _match_offline_partial_continuation(
    bridge: Any,
    joined_txt: str,
    dur_min: float,
    avg_exp_min: float,
    shared_candidates: list[dict[str, Any]],
    partial_eps_seen: dict[int, int],
    assigned_ep_nums: set[int],
    base_meta: dict[str, Any],
) -> dict[str, Any] | None:
    """Matches a follow-up track to an open partial episode split across disc files."""
    matched_partial_cand = None
    for p_ep_no, prev_part in list(partial_eps_seen.items()):
        cand_p = next((c for c in shared_candidates if int(c.get("episode_number") or -1) == p_ep_no), None)
        if cand_p is None:
            continue
        c_syn = str(cand_p.get("overview") or cand_p.get("synopsis_sample") or "")
        c_title = str(cand_p.get("title") or cand_p.get("name") or "")
        c_tokens = {
            w.lower() for w in re.findall(r"\b[A-Za-z0-9]{4,}\b", f"{c_syn} {c_title}") if w.lower() not in STOPWORDS
        }
        norm_j = bridge._normalize_phrase(joined_txt)
        hits_p = sum(1 for tok in c_tokens if re.search(rf"\b{re.escape(tok)}\b", norm_j))
        if hits_p >= 2 or (dur_min < 0.80 * avg_exp_min and len(partial_eps_seen) == 1):
            matched_partial_cand = (cand_p, prev_part + 1)
            partial_eps_seen.pop(p_ep_no, None)
            assigned_ep_nums.add(p_ep_no)
            break
    if matched_partial_cand is None:
        return None
    cand_p, next_pt = matched_partial_cand
    base_season = int(base_meta["season"])
    return {
        "matched_id": str(cand_p.get("id") or f"S{base_season:02d}E{int(cand_p['episode_number']):02d}"),
        "resolution_type": "part_continuation",
        "title": cand_p.get("title") or cand_p.get("name") or "",
        "show_title": base_meta["show"],
        "year": base_meta["year"],
        "tmdb_id": cand_p.get("tmdb_id") or base_meta["tmdb_id"],
        "tvdb_id": cand_p.get("tvdb_id") or base_meta["tvdb_id"],
        "season_number": int(cand_p.get("season_number") or base_season),
        "episode_number": int(cand_p["episode_number"]),
        "part_number": next_pt,
        "confidence": 0.95,
        "reasoning": (
            f"Continuation part pt{next_pt} of "
            f"S{base_season:02d}E{int(cand_p['episode_number']):02d} matched across split disc tracks."
        ),
    }


def _match_offline_single_or_unknown(
    bridge: Any,
    fname: str,
    joined_txt: str,
    dur_min: float,
    shared_candidates: list[dict[str, Any]],
    assigned_ep_nums: set[int],
    base_meta: dict[str, Any],
) -> dict[str, Any]:
    """Matches a single unassigned episode deterministically or returns an Unknown fallback."""
    avail_cands = [c for c in shared_candidates if int(c.get("episode_number") or -1) not in assigned_ep_nums]
    b_cand, b_score, _, fail_r = bridge._score_candidate_pool_deterministic(
        candidates=avail_cands or shared_candidates,
        dialogue_fragments=[joined_txt[:14000]] if joined_txt else [],
        probed_runtime=dur_min,
        filename=fname,
    )
    if b_cand is None:
        return {
            "matched_id": "Unknown",
            "resolution_type": "unknown",
            "confidence": 0.30,
            "reasoning": fail_r
            or "Insufficient offline evidence (configure Gemini API Key in Settings for Tier 3 multimodal/web).",
        }
    ep_no = int(b_cand.get("episode_number") or 0)
    if ep_no > 0:
        assigned_ep_nums.add(ep_no)
    base_season = int(base_meta["season"])
    f_conf = min(0.99, max(0.91, 0.90 + (min(1.0, max(0.0, b_score)) * 0.095)))
    return {
        "matched_id": str(b_cand.get("id") or f"S{base_season:02d}E{ep_no:02d}"),
        "resolution_type": "single",
        "title": b_cand.get("title") or b_cand.get("name") or "",
        "show_title": b_cand.get("show_title") or base_meta["show"],
        "year": b_cand.get("year") or base_meta["year"],
        "tmdb_id": b_cand.get("tmdb_id") or base_meta["tmdb_id"],
        "tvdb_id": b_cand.get("tvdb_id") or base_meta["tvdb_id"],
        "season_number": int(b_cand.get("season_number") or base_season),
        "episode_number": ep_no if ep_no > 0 else None,
        "confidence": round(f_conf, 3),
        "reasoning": (
            f"Folder topology solver matched {b_cand.get('id')} after excluding already-verified anchor episodes."
        ),
    }


def solve_folder_offline_deterministic(
    bridge: Any,
    folder_items_payload: list[dict[str, Any]],
    shared_candidates: list[dict[str, Any]],
) -> dict[str, Any]:
    """Deterministic 0-token holistic folder solver used when no live LLM credentials are configured."""
    assigned_ep_nums: set[int] = {
        int(fi["episode_number"])
        for fi in folder_items_payload
        if fi.get("is_verified") and fi.get("episode_number") is not None
    }
    exp_rts = [
        float(c.get("expected_min") or c.get("runtime") or 0.0)
        for c in shared_candidates
        if (c.get("expected_min") or c.get("runtime"))
    ]
    avg_exp_min = (sum(exp_rts) / len(exp_rts)) if exp_rts else 24.0
    base_meta: dict[str, Any] = {
        "show": (
            (shared_candidates[0].get("show_title") if shared_candidates else None)
            or (folder_items_payload[0].get("show_title") if folder_items_payload else "")
            or "Unknown Show"
        ),
        "year": int(
            (shared_candidates[0].get("year") if shared_candidates else None)
            or (folder_items_payload[0].get("year") if folder_items_payload else 0)
            or 2000
        ),
        "season": int(
            (shared_candidates[0].get("season_number") if shared_candidates else None)
            or (folder_items_payload[0].get("season_number") if folder_items_payload else 1)
            or 1
        ),
        "tmdb_id": shared_candidates[0].get("tmdb_id") if shared_candidates else None,
        "tvdb_id": shared_candidates[0].get("tvdb_id") if shared_candidates else None,
    }

    resolutions: dict[str, dict[str, Any]] = {}
    partial_eps_seen: dict[int, int] = {}

    for fi in folder_items_payload:
        if fi.get("is_verified"):
            continue
        key = str(fi.get("key") or fi.get("filename") or "")
        fname = str(fi.get("filename") or key)
        dur_s = float(fi.get("runtime_seconds") or 0.0)
        dur_min = dur_s / 60.0 if dur_s > 0 else float(fi.get("probed_runtime_min") or 0.0)
        sd_str = fi.get("staged_dir")
        srt_files = bridge._discover_srt_files(staged_dir=Path(sd_str)) if sd_str else []
        entries = bridge._load_clean_srt_entries(srt_files, max_entries=6000)

        if entries and avg_exp_min > 0 and dur_min >= 1.25 * avg_exp_min and shared_candidates:
            split_res = _detect_offline_split_segments(
                bridge,
                fname,
                dur_s,
                entries,
                shared_candidates,
                assigned_ep_nums,
                partial_eps_seen,
                avg_exp_min,
                base_meta,
            )
            if split_res is not None:
                resolutions[key] = split_res
                continue

        joined_txt = (
            " ".join(ln for _, ln in entries[:120]) if entries else " ".join(fi.get("dialogue_fragments") or [])
        )
        extra_res = _detect_offline_bonus_extra(fname, joined_txt, dur_min, avg_exp_min, base_meta)
        if extra_res is not None:
            resolutions[key] = extra_res
            continue

        if partial_eps_seen and shared_candidates:
            part_res = _match_offline_partial_continuation(
                bridge,
                joined_txt,
                dur_min,
                avg_exp_min,
                shared_candidates,
                partial_eps_seen,
                assigned_ep_nums,
                base_meta,
            )
            if part_res is not None:
                resolutions[key] = part_res
                continue

        resolutions[key] = _match_offline_single_or_unknown(
            bridge, fname, joined_txt, dur_min, shared_candidates, assigned_ep_nums, base_meta
        )

    return {
        "resolutions": resolutions,
        "tokens_used": 0,
        "backend": "offline_folder_solver",
    }
