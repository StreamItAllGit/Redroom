# @module: redroom.features.matching.episode_scoring
# @purpose: Episode disc-track resolution, sequence alignment, dialogue evaluation, and breakdown builders.
# @depends-on: re, typing, redroom.core.prober, models, scoring
# @exports: resolve_disc_track_number, find_verbatim_title_ep_nums, evaluate_episode_dialogue
"""Episode-specific signal evaluation, sequence alignment, and breakdown helpers."""

from __future__ import annotations

import re
from typing import Any

from redroom.core.prober import MediaProbeResult
from redroom.features.matching.models import ConfidenceBreakdown, ConfidenceFactor
from redroom.features.matching.scoring import (
    STOPWORDS,
    normalize_phrase_for_title_match,
    score_dialogue_detailed,
)

_MULTI_DISC_RE = re.compile(r"\b(?:disc|disk|dvd|bd)\s*(\d+)\b", re.IGNORECASE)
_BONUS_TAG_RE = re.compile(r"(?:^|-)D\d+$")


def resolve_disc_track_number(
    probe: MediaProbeResult,
    inferred_ep_index: int | None,
) -> tuple[int | None, int | None]:
    """Resolves disc track number and multi-disc index while guarding Disc 2+ and bonus D-tags."""
    multi_disc_num: int | None = None
    m_multi_disc = _MULTI_DISC_RE.search(probe.filename or "")
    if m_multi_disc:
        multi_disc_num = int(m_multi_disc.group(1))

    disc_num: int | None = None
    if inferred_ep_index is None and probe.disc_tag:
        tag_up = probe.disc_tag.upper()
        if not _BONUS_TAG_RE.search(tag_up) and (multi_disc_num is None or multi_disc_num == 1):
            match = re.search(r"\d+", tag_up)
            if match:
                disc_num = int(match.group(0))
    return disc_num, multi_disc_num


def find_verbatim_title_ep_nums(
    curr_d_norm: str,
    candidates: list[dict[str, Any]],
) -> set[int]:
    """Finds episode numbers whose normalized titles appear verbatim in the dialogue window."""
    verbatim: set[int] = set()
    if not curr_d_norm:
        return verbatim
    for cand in candidates:
        ep_num = int(cand.get("episode_number") or 0)
        ep_t_norm = normalize_phrase_for_title_match(str(cand.get("name") or cand.get("title") or ""))
        if len(ep_t_norm) >= 5 and re.search(rf"\b{re.escape(ep_t_norm)}\b", curr_d_norm):
            verbatim.add(ep_num)
    return verbatim


def resolve_sequence_alignment(
    file_index: int,
    ep_num: int,
    inferred_ep_index: int | None,
    disc_num: int | None,
    multi_disc_num: int | None,
) -> tuple[float, str]:
    """Scores sequence/disc index alignment against candidate episode number."""
    seq_desc = f"File index #{file_index} vs Episode #{ep_num}"
    if inferred_ep_index is not None:
        if inferred_ep_index < 0:
            return 0.40, f"Play-All / Bonus track vs Episode #{ep_num}"
        s_seq = 1.0 if inferred_ep_index == ep_num else 0.40
        return s_seq, f"Disc track index #{inferred_ep_index} vs Episode #{ep_num}"
    if disc_num is not None and disc_num == ep_num:
        return 1.0, f"Disc track #{disc_num} vs Episode #{ep_num}"
    if multi_disc_num is not None and multi_disc_num >= 2:
        return 0.40, f"Multi-disc (Disc {multi_disc_num}) vs Episode #{ep_num}"
    if file_index == ep_num:
        return 0.85, seq_desc
    return 0.40, seq_desc


def evaluate_episode_dialogue(
    stage_name: str,
    current_dialogue: str,
    dialogue_samples: dict[str, str],
    synopsis: str,
    ep_title: str,
    ep_num: int,
    verbatim_title_ep_nums: set[int],
    s_runtime: float,
) -> tuple[dict[str, Any], float, float, bool]:
    """Evaluates dialogue alignment and unique spoken-title boost for one episode candidate."""
    d_info = score_dialogue_detailed(current_dialogue, synopsis, ep_title)
    raw_dialogue_score = float(d_info["score"])
    s_dialogue = raw_dialogue_score

    ep_t_norm = normalize_phrase_for_title_match(ep_title)
    non_stop_title_words = [w for w in ep_t_norm.split() if len(w) >= 3 and w not in STOPWORDS]
    unique_title_hit = (ep_num in verbatim_title_ep_nums) and (len(verbatim_title_ep_nums) == 1)
    unique_title_boosted = False

    if unique_title_hit and s_runtime >= 0.75:
        full_dialogue_str = dialogue_samples.get("all", "") if isinstance(dialogue_samples, dict) else ""
        if stage_name != "all windows" and full_dialogue_str and full_dialogue_str != current_dialogue:
            all_d_info = score_dialogue_detailed(full_dialogue_str, synopsis, ep_title)
            raw_dialogue_score = max(raw_dialogue_score, float(all_d_info["score"]))
            s_dialogue = max(s_dialogue, raw_dialogue_score)
            if int(all_d_info["keyword_hits"]) > int(d_info["keyword_hits"]):
                d_info["keyword_hits"] = all_d_info["keyword_hits"]
                d_info["keyword_total"] = all_d_info["keyword_total"]
            d_info["entity_hits"] = max(int(d_info["entity_hits"]), int(all_d_info["entity_hits"]))
            d_info["fuzzy_ratio"] = max(float(d_info["fuzzy_ratio"]), float(all_d_info["fuzzy_ratio"]))
            d_info["title_bonus"] = bool(d_info["title_bonus"] or all_d_info["title_bonus"])

        if len(ep_t_norm) >= 8 or len(non_stop_title_words) >= 2:
            s_dialogue = max(s_dialogue, 0.90)
            unique_title_boosted = True
        elif len(ep_t_norm) >= 5 and int(d_info["keyword_hits"]) >= 3 and s_runtime >= 0.85:
            s_dialogue = max(s_dialogue, 0.86)
            unique_title_boosted = True

    return d_info, raw_dialogue_score, s_dialogue, unique_title_boosted


def build_episode_breakdown(
    *,
    ep_title: str,
    stage_name: str,
    d_info: dict[str, Any],
    s_dialogue: float,
    s_runtime: float,
    s_seq: float,
    seq_desc: str,
    effective_duration: float,
    runtime: float,
    base_composite: float,
    composite: float,
    threshold: float,
    consensus_boost: bool,
    unique_title_boosted: bool,
    title_phrase_hit: bool,
) -> ConfidenceBreakdown:
    """Builds the ConfidenceBreakdown and evidence factors for a scored episode candidate."""
    expected_s = runtime * 60.0 if runtime > 0 else 0.0
    delta_s = abs(effective_duration - expected_s) if expected_s > 0 else 0.0
    diag_desc = (
        f"Verbatim spoken title card matched; {d_info['keyword_hits']}/{d_info['keyword_total']} "
        f"synopsis keywords ({stage_name})"
        if unique_title_boosted
        else f"{d_info['keyword_hits']}/{d_info['keyword_total']} synopsis keywords ({stage_name})"
    )

    factors = [
        ConfidenceFactor(name="Dialogue Alignment", delta=round(0.50 * s_dialogue, 4), description=diag_desc),
        ConfidenceFactor(
            name="Runtime Alignment",
            delta=round(0.30 * s_runtime, 4),
            description=f"Probed {int(effective_duration)}s vs expected {int(expected_s)}s (\u0394{int(delta_s)}s)",
        ),
        ConfidenceFactor(name="Sequence / Disc Index", delta=round(0.20 * s_seq, 4), description=seq_desc),
    ]
    if consensus_boost:
        factors.append(
            ConfidenceFactor(
                name="Multi-Signal Consensus Boost",
                delta=round(composite - base_composite, 4),
                description="Dialogue, runtime, and sequence all corroborate candidate (+15%)",
            )
        )
    has_title_bonus = bool(unique_title_boosted or title_phrase_hit or d_info["title_bonus"])
    if has_title_bonus:
        factors.append(
            ConfidenceFactor(
                name="Episode Title Spoken",
                delta=0.10,
                description=f"Exact episode title '{ep_title}' matched in transcript",
            )
        )

    verdict = "AUTO_MATCH" if composite >= threshold else "ESCALATE_TO_ROUNDTABLE"
    return ConfidenceBreakdown(
        base_score=round(base_composite, 4),
        final_score=round(composite, 4),
        factors=factors,
        verdict=verdict,
        dialogue_score=s_dialogue,
        dialogue_stage=stage_name,
        keyword_hits=int(d_info["keyword_hits"]),
        keyword_total=int(d_info["keyword_total"]),
        entity_hits=int(d_info["entity_hits"]),
        fuzzy_ratio=float(d_info["fuzzy_ratio"]),
        runtime_score=s_runtime,
        runtime_probed_s=effective_duration,
        runtime_expected_s=expected_s,
        runtime_delta_s=delta_s,
        sequence_score=s_seq,
        consensus_boost=consensus_boost,
        title_bonus=has_title_bonus,
    )


def refresh_early_exit_breakdown(
    top: dict[str, Any],
    stage_name: str,
    current_dialogue: str,
    dialogue_samples: dict[str, str],
) -> None:
    """Hydrates full-window keyword metrics on the top candidate when breaking early."""
    full_dialogue_str = dialogue_samples.get("all", "") if isinstance(dialogue_samples, dict) else ""
    if stage_name == "all windows" or not full_dialogue_str or full_dialogue_str == current_dialogue:
        return
    all_d_info = score_dialogue_detailed(
        full_dialogue_str,
        str(top.get("overview") or ""),
        str(top.get("title") or ""),
    )
    bd = top.get("breakdown")
    if not isinstance(bd, dict) or int(all_d_info["keyword_hits"]) <= int(bd.get("keyword_hits") or 0):
        return
    bd["keyword_hits"] = int(all_d_info["keyword_hits"])
    bd["keyword_total"] = int(all_d_info["keyword_total"])
    bd["entity_hits"] = max(int(bd.get("entity_hits") or 0), int(all_d_info["entity_hits"]))
    bd["fuzzy_ratio"] = round(max(float(bd.get("fuzzy_ratio") or 0.0), float(all_d_info["fuzzy_ratio"])), 4)
    for f_item in bd.get("factors") or []:
        if isinstance(f_item, dict) and f_item.get("name") == "Dialogue Alignment":
            if "Verbatim spoken title card matched" in str(f_item.get("description") or ""):
                f_item["description"] = (
                    "Verbatim spoken title card matched; "
                    f"{bd['keyword_hits']}/{bd['keyword_total']} synopsis keywords ({stage_name})"
                )
            else:
                f_item["description"] = f"{bd['keyword_hits']}/{bd['keyword_total']} synopsis keywords ({stage_name})"
    rebuilt = ConfidenceBreakdown.from_dict(bd)
    if rebuilt:
        bd["summary"] = rebuilt.summary_str()
