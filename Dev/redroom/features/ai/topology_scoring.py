# @module: redroom.features.ai.topology_scoring
# @purpose: Multi-signal deterministic scoring, segment bound parsing, and 5-topology validation.
# @depends-on: math, re, redroom.features.ai.candidate_pool, redroom.features.ai.text_utils
# @exports: normalize_phrase, score_candidate_pool_deterministic, is_valid_topology_resolution
"""Deterministic candidate scoring, split-segment timestamp bounds, and topology resolution validation."""

import math
import re
from typing import Any

from redroom.features.ai.candidate_pool import normalize_resolution_type
from redroom.features.ai.text_utils import STOPWORDS, _seconds_to_hms_ms


def normalize_phrase(text: str) -> str:
    """Lowercases and collapses punctuation to single spaces for fuzzy dialogue comparison."""
    if not text:
        return ""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", text.lower())).strip()


def _filter_runtime_compatible_candidates(
    candidates: list[dict[str, Any]],
    probed_runtime: float,
) -> tuple[list[dict[str, Any]], str]:
    """Filters candidates within runtime tolerance and returns a mismatch reason if none remain."""
    compatible: list[dict[str, Any]] = []
    expected_vals: list[float] = []
    for cand in candidates:
        exp_rt = float(cand.get("expected_min") or cand.get("runtime") or 0.0)
        if exp_rt > 0:
            expected_vals.append(exp_rt)
        if exp_rt > 0 and probed_runtime > 0:
            max_delta = max(12.0, 0.45 * exp_rt)
            if abs(probed_runtime - exp_rt) > max_delta:
                continue
        compatible.append(cand)

    if compatible:
        return compatible, ""

    avg_exp = (sum(expected_vals) / len(expected_vals)) if expected_vals else 0.0
    kind_note = (
        "multi-episode Play-All compilation"
        if (avg_exp > 0 and probed_runtime >= 1.8 * avg_exp)
        else "bonus featurette or runtime-mismatched track"
    )
    return (
        [],
        f"Severe runtime mismatch (probed {probed_runtime:.1f}m vs ~{avg_exp:.1f}m expected) — likely {kind_note}.",
    )


def _infer_safe_disc1_track(filename: str) -> int | None:
    """Infers a 1-based Disc-1 track number from MakeMKV/disc rip filenames when unambiguous."""
    if not filename:
        return None
    m_disc = re.search(r"\b(?:disc|disk|dvd|bd)\s*(\d+)\b", filename, re.IGNORECASE)
    disc_n = int(m_disc.group(1)) if m_disc else 1
    if disc_n != 1:
        return None
    m_c = re.search(r"[\s_-](?:DVD|BR|UHD|4K)?-?[Cc](\d+)\b", filename)
    m_t = re.search(r"_t(\d{2})\b", filename, re.IGNORECASE)
    if m_c:
        return int(m_c.group(1))
    if m_t:
        t_v = int(m_t.group(1))
        return 1 if t_v == 0 else t_v
    return None


def _score_single_candidate(
    cand: dict[str, Any],
    probed_runtime: float,
    norm_diag: str,
    verbatim_title_hits: set[str],
    safe_disc1_track: int | None,
    assigned_ids: set | None,
) -> tuple[float, float, dict[str, Any]]:
    """Computes `(total_score, content_score, cand)` for one compatible candidate."""
    cand_id = str(cand.get("id", ""))
    rt_score = -0.60 if (assigned_ids and cand_id in assigned_ids) else 0.0
    content_score = 0.0

    exp_runtime = float(cand.get("expected_min") or cand.get("runtime") or 0.0)
    if exp_runtime > 0 and probed_runtime > 0:
        delta = abs(probed_runtime - exp_runtime)
        if delta <= 2.0:
            rt_score += 0.40
        elif delta <= 5.0:
            rt_score += 0.25
        elif delta <= 10.0:
            rt_score += 0.10

    synopsis = str(cand.get("synopsis_sample") or cand.get("overview") or "")
    title = str(cand.get("title") or cand.get("name") or "")
    norm_title = normalize_phrase(title)

    raw_tokens = {
        w.lower() for w in re.findall(r"\b[A-Za-z0-9]{3,}\b", f"{synopsis} {title}") if w.lower() not in STOPWORDS
    }
    kw_hits = 0
    if norm_diag and raw_tokens:
        kw_hits = sum(1 for w in raw_tokens if re.search(rf"\b{re.escape(w)}\b", norm_diag))
    content_score += min(0.56, kw_hits * 0.14)

    ep_no = cand.get("episode_number")
    if ep_no is None:
        m_ep_id = re.search(r"E(\d+)$", cand_id, re.IGNORECASE)
        if m_ep_id:
            ep_no = int(m_ep_id.group(1))
    track_matches_ep = safe_disc1_track is not None and ep_no is not None and int(ep_no) == safe_disc1_track
    if track_matches_ep:
        content_score += 0.15

    if len(verbatim_title_hits) == 1 and cand_id in verbatim_title_hits:
        title_non_stop = [w for w in norm_title.split() if w not in STOPWORDS]
        announced_in_intro = bool(re.search(rf"\b(?:call|prefer|titled|named)\s+{re.escape(norm_title)}\b", norm_diag))
        if len(norm_title) >= 8 or len(title_non_stop) >= 2 or kw_hits >= 2 or track_matches_ep or announced_in_intro:
            content_score += 0.55

    return rt_score + content_score, content_score, cand


def score_candidate_pool_deterministic(
    candidates: list[dict[str, Any]],
    dialogue_fragments: list[str],
    probed_runtime: float,
    filename: str = "",
    disc_tag: str | None = None,
    assigned_ids: set | None = None,
) -> tuple[dict[str, Any] | None, float, float, str]:
    """Multi-signal offline scorer returning `(best_cand, best_score, best_content_score, failure_reason)`."""
    if not candidates:
        return None, 0.0, 0.0, "No candidates supplied in brief."

    compatible, mismatch_reason = _filter_runtime_compatible_candidates(candidates, probed_runtime)
    if not compatible:
        return None, 0.0, 0.0, mismatch_reason

    norm_diag = normalize_phrase(" ".join(str(x) for x in (dialogue_fragments or [])))

    verbatim_title_hits: set[str] = set()
    for cand in compatible:
        cid = str(cand.get("id", ""))
        norm_title = normalize_phrase(str(cand.get("title") or cand.get("name") or ""))
        if len(norm_title) >= 5 and norm_diag and re.search(rf"\b{re.escape(norm_title)}\b", norm_diag):
            verbatim_title_hits.add(cid)

    safe_disc1_track = _infer_safe_disc1_track(filename)
    scored_rows = [
        _score_single_candidate(cand, probed_runtime, norm_diag, verbatim_title_hits, safe_disc1_track, assigned_ids)
        for cand in compatible
    ]
    scored_rows.sort(key=lambda r: (r[0], r[1]), reverse=True)
    best_total, best_content, best_cand = scored_rows[0]

    unassigned_compatible = [c for c in compatible if not (assigned_ids and str(c.get("id", "")) in assigned_ids)]
    if len(compatible) >= 2 and best_content <= 0.0 and len(unassigned_compatible) != 1:
        second_total = scored_rows[1][0]
        if (best_total - second_total) < 0.25:
            return (
                None,
                best_total,
                0.0,
                f"Insufficient dialogue or track evidence to disambiguate among {len(compatible)} candidates.",
            )

    return best_cand, best_total, best_content, ""


def parse_optional_ts_sec(val: Any) -> float | None:
    """Parses `HH:MM:SS(.mmm)`, `MM:SS`, or numeric seconds into float seconds, or `None` if invalid."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        f_val = float(val)
        return f_val if (math.isfinite(f_val) and f_val >= 0.0) else None
    raw = str(val).strip().replace(",", ".")
    if not raw:
        return None
    if ":" not in raw:
        try:
            f_val = float(raw)
            return f_val if (math.isfinite(f_val) and f_val >= 0.0) else None
        except ValueError:
            return None
    parts = raw.split(":")
    try:
        if len(parts) == 3:
            sec = int(parts[0]) * 3600.0 + int(parts[1]) * 60.0 + float(parts[2])
        elif len(parts) == 2:
            sec = int(parts[0]) * 60.0 + float(parts[1])
        else:
            return None
        return sec if (math.isfinite(sec) and sec >= 0.0) else None
    except ValueError:
        return None


def extract_segment_bounds_sec(seg: dict[str, Any]) -> tuple[float | None, float | None]:
    """Extracts `(start_sec, end_sec)` across all supported segment timestamp keys."""
    if not isinstance(seg, dict):
        return (None, None)

    s_str_val: float | None = None
    for k in ("start_timestamp", "start_hms"):
        parsed = parse_optional_ts_sec(seg.get(k))
        if parsed is not None:
            s_str_val = parsed
            break
    s_num_val: float | None = None
    for k in ("start_sec", "start_seconds", "start"):
        parsed = parse_optional_ts_sec(seg.get(k))
        if parsed is not None:
            s_num_val = parsed
            break
    if s_str_val is not None and s_num_val is not None:
        s_out: float | None = s_num_val if (s_str_val == 0.0 and s_num_val > 0.0) else s_str_val
    else:
        s_out = s_str_val if s_str_val is not None else s_num_val

    e_str_val: float | None = None
    for k in ("end_timestamp", "end_hms"):
        parsed = parse_optional_ts_sec(seg.get(k))
        if parsed is not None:
            e_str_val = parsed
            break
    e_num_val: float | None = None
    for k in ("end_sec", "end_seconds", "end"):
        parsed = parse_optional_ts_sec(seg.get(k))
        if parsed is not None:
            e_num_val = parsed
            break
    if e_str_val is not None and e_num_val is not None:
        e_out: float | None = e_num_val if (e_str_val == 0.0 and e_num_val > 0.0) else e_str_val
    else:
        e_out = e_str_val if e_str_val is not None else e_num_val

    return (s_out, e_out)


def normalize_segment_timestamps_dict(seg_d: dict[str, Any]) -> dict[str, Any]:
    """Synchronizes `start_sec`/`end_sec` and `start_timestamp`/`end_timestamp` on a segment dict."""
    s_opt, e_opt = extract_segment_bounds_sec(seg_d)
    if s_opt is not None:
        seg_d["start_sec"] = round(s_opt, 3)
        seg_d["start_timestamp"] = _seconds_to_hms_ms(s_opt)
    if e_opt is not None:
        seg_d["end_sec"] = round(e_opt, 3)
        seg_d["end_timestamp"] = _seconds_to_hms_ms(e_opt)
    return seg_d


def is_valid_topology_resolution(res_obj: dict[str, Any] | None, target_conf: float) -> bool:
    """Evaluates whether `res_obj` satisfies `target_conf` across all 5 resolution topologies."""
    if not isinstance(res_obj, dict):
        return False
    conf = float(res_obj.get("confidence", 0.0) or 0.0)
    if conf < target_conf:
        return False
    rtype = normalize_resolution_type(res_obj.get("resolution_type"))
    mid = str(res_obj.get("matched_id") or "").strip()

    if rtype == "split_segments":
        segs = res_obj.get("segments")
        if not isinstance(segs, list) or len(segs) < 1:
            return False
        seg_dicts: list[dict[str, Any]] = []
        for raw_s in segs:
            if hasattr(raw_s, "model_dump"):
                seg_dicts.append(raw_s.model_dump())
            elif isinstance(raw_s, dict):
                seg_dicts.append(raw_s)
            else:
                return False
        raw_bounds = [extract_segment_bounds_sec(sd) for sd in seg_dicts]
        if len(seg_dicts) == 1:
            s0, e0 = raw_bounds[0]
            return bool(s0 is not None and e0 is not None and 0.0 <= s0 < e0)

        resolved_spans: list[tuple[float, float]] = []
        for idx_s, (s_opt, e_opt) in enumerate(raw_bounds):
            if idx_s == 0:
                if s_opt is None and e_opt is None:
                    return False
                s_eff = 0.0 if s_opt is None else s_opt
            else:
                if s_opt is None:
                    return False
                s_eff = s_opt

            next_start = raw_bounds[idx_s + 1][0] if (idx_s + 1) < len(raw_bounds) else None
            if e_opt is not None:
                e_eff = e_opt
            elif next_start is not None:
                e_eff = float(next_start)
            elif idx_s == len(raw_bounds) - 1:
                e_eff = float("inf")
            else:
                return False

            if s_eff < 0.0 or e_eff <= s_eff:
                return False
            resolved_spans.append((round(s_eff, 3), round(e_eff, 3) if math.isfinite(e_eff) else -1.0))

        return len(set(resolved_spans)) == len(seg_dicts)
    if rtype == "extra_featurette":
        return bool(res_obj.get("title") or res_obj.get("extra_category"))
    if rtype in ("single", "multi_episode", "part_continuation"):
        if mid in ("", "Unknown", "NONE", "null", "None"):
            if res_obj.get("matched_candidate") is not None:
                return True
            return bool(
                res_obj.get("season_number") is not None
                and res_obj.get("episode_number") is not None
                and (res_obj.get("show_title") or res_obj.get("tmdb_id") is not None)
                and res_obj.get("title")
                and int(res_obj.get("tier_used") or 1) >= 2
            )
        has_cand = (
            res_obj.get("matched_candidate") is not None
            or res_obj.get("tmdb_id") is not None
            or (res_obj.get("episode_number") is not None and (res_obj.get("show_title") or res_obj.get("title")))
        )
        return bool(has_cand)
    return False
