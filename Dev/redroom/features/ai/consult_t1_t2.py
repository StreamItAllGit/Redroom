# @module: redroom.features.ai.consult_t1_t2
# @purpose: Tier 1 frugal micro-brief and Tier 2 deep local/TMDB/chapter disambiguation runners.
# @depends-on: json, subprocess, typing, redroom.features.ai.consult_eval, redroom.features.ai.text_utils
# @exports: run_tier1, run_tier2
"""Tier 1 micro-brief (SDK/CLI/local scorer) and Tier 2 deep local/TMDB/chapter disambiguation runners."""

import json
import subprocess
from collections.abc import Callable
from typing import Any

from redroom.features.ai.consult_eval import ConsultState
from redroom.features.ai.text_utils import extract_json_object


def _run_tier1_sdk(state: ConsultState) -> tuple[bool, bool]:
    """Runs Tier 1 micro-brief via SDK; returns `(attempted_live, target_met)`."""
    bridge = state.bridge
    try:
        state.report_tier(f"[Step 3/5 • AI Tier 1/{state.tier_denom} (Micro-Brief)] Consulting Antigravity SDK...", 1.0)
        sdk_t1 = bridge._consult_via_sdk(state.brief, state.api_key)
        if isinstance(sdk_t1, dict):
            state.cumulative_tokens += int(sdk_t1.get("tokens_used", 0) or 0)
            t1_eval = state.evaluate_candidate_hit(sdk_t1, 1, "Antigravity Tier 1 Micro-Brief")
            state.record_best(t1_eval)
            return True, state.meets_target(t1_eval)
    except ImportError as exc:
        bridge.log(f"[Debug] Antigravity Tier 1 SDK unavailable ({exc}); checking CLI / local scorer")
    except Exception as e:
        bridge.log(f"[Warning] Antigravity Tier 1 SDK failed: {e}; checking CLI / local scorer")
    return False, False


def _run_tier1_cli(state: ConsultState) -> tuple[bool, bool]:
    """Runs Tier 1 micro-brief via standalone `agy` CLI; returns `(attempted_live, target_met)`."""
    bridge = state.bridge
    try:
        state.report_tier(
            f"[Step 3/5 • AI Tier 1/{state.tier_denom} (CLI Micro-Brief)] Consulting Antigravity CLI...", 1.0
        )
        prompt_json = json.dumps(state.brief)
        t1_prompt = (
            "Disambiguate this ripped media file against the candidates and output ONLY strictly valid JSON "
            "(no markdown fences) with keys: matched_id, resolution_type "
            "('single'|'multi_episode'|'part_continuation'|"
            "'split_segments'|'extra_featurette'|'unknown'), tmdb_id, tvdb_id, show_title, season_number, "
            "episode_number, episode_end_number, extra_category, segments, title, confidence (0.0-1.0), and "
            f"reasoning.\nBrief: {prompt_json}"
        )

        def _agy_hb(elapsed: float) -> None:
            state.report_tier(
                f"[Step 3/5 • AI Tier 1/{state.tier_denom}] Antigravity CLI ({int(elapsed)}s elapsed)...",
                min(4.0, elapsed * 0.1),
            )

        res = bridge._invoke_agy_cli(
            t1_prompt,
            tier_label=f"AI Tier 1/{state.tier_denom} CLI",
            timeout=90.0,
            heartbeat_callback=_agy_hb,
        )
        if res.returncode == 0 and (res.stdout or "").strip():
            parsed = extract_json_object(res.stdout)
            t1_cli = state.evaluate_candidate_hit(parsed, 1, "Antigravity Tier 1 CLI Micro-Brief")
            state.record_best(t1_cli)
            if t1_cli:
                bridge.log(
                    f"  [AI Tier 1/{state.tier_denom} Result] matched_id={t1_cli.get('matched_id')} | "
                    f"conf={round(float(t1_cli.get('confidence', 0.0) or 0.0) * 100)}% | "
                    f"title='{t1_cli.get('title', '')}'"
                )
            return True, state.meets_target(t1_cli)
    except subprocess.TimeoutExpired:
        bridge.log("[Warning] Antigravity Tier 1 CLI consultation timed out after 45s; falling back to local scoring")
    except Exception as e:
        bridge.log(f"[Warning] Antigravity Tier 1 CLI consultation failed: {e}; falling back to local scoring")
    return False, False


def _run_tier1_local_scorer(state: ConsultState) -> None:
    """Evaluates Tier 1 deterministically when neither SDK nor CLI produced a live response."""
    bridge = state.bridge
    if not state.candidates:
        t1_det: dict[str, Any] | None = {
            "matched_id": "Unknown",
            "resolution_type": "unknown",
            "title": "",
            "tmdb_id": None,
            "tvdb_id": None,
            "confidence": 0.0,
            "reasoning": "No candidates supplied in brief.",
            "tier_used": 1,
            "tier_label": "Tier 1 Local Scorer",
            "tokens_used": state.cumulative_tokens,
        }
    else:
        b_cand, b_score, _, fail_reason = bridge._score_candidate_pool_deterministic(
            candidates=state.candidates,
            dialogue_fragments=state.item_meta.get("dialogue_fragments", []) or [],
            probed_runtime=state.probed_rt,
            filename=state.fname,
            disc_tag=state.item_meta.get("disc_tag"),
        )
        if b_cand is None:
            t1_det = {
                "matched_id": "Unknown",
                "resolution_type": "unknown",
                "title": "",
                "tmdb_id": None,
                "tvdb_id": None,
                "confidence": round(min(0.45, max(0.25, b_score)), 3) if b_score > 0 else 0.25,
                "reasoning": fail_reason or "Insufficient evidence to verify a candidate.",
                "tier_used": 1,
                "tier_label": "Tier 1 Local Scorer",
                "tokens_used": state.cumulative_tokens,
            }
        else:
            f_conf = min(0.99, max(0.90, 0.90 + (min(1.0, max(0.0, b_score)) * 0.095)))
            t1_det = state.evaluate_candidate_hit(
                {
                    "matched_id": b_cand.get("id", "Unknown"),
                    "resolution_type": "single",
                    "title": b_cand.get("title") or b_cand.get("name", ""),
                    "tmdb_id": b_cand.get("tmdb_id"),
                    "tvdb_id": b_cand.get("tvdb_id"),
                    "show_title": b_cand.get("show_title"),
                    "season_number": b_cand.get("season_number"),
                    "episode_number": b_cand.get("episode_number"),
                    "confidence": round(f_conf, 3),
                    "reasoning": (
                        f"Antigravity disambiguation selected {b_cand.get('id')} based on runtime "
                        "alignment and dialogue correlation."
                    ),
                },
                1,
                "Tier 1 Local Scorer",
            )
    state.record_best(t1_det)


def run_tier1(state: ConsultState) -> bool:
    """Executes Tier 1 frugal micro-brief and returns True if target certainty was achieved."""
    tier1_done_live = False
    if state.candidates and state.has_sdk_live:
        tier1_done_live, solved = _run_tier1_sdk(state)
        if solved:
            return True

    if not tier1_done_live and state.candidates and state.has_cli_live:
        tier1_done_live, solved = _run_tier1_cli(state)
        if solved:
            return True

    if not tier1_done_live:
        _run_tier1_local_scorer(state)

    return state.meets_target(state.best_result)


def _run_tier2_sdk(
    state: ConsultState,
    custom_tools: list[Callable[..., str]],
    allowed_ws: list[str],
) -> tuple[bool, bool]:
    """Runs Tier 2 deep inspection via SDK; returns `(attempted_live, target_met)`."""
    bridge = state.bridge
    try:
        cur_best_pct = round(float((state.best_result or {}).get("confidence", 0.0) or 0.0) * 100)
        bridge.log(
            f"  [AI Escalation] Tier 1 reached {cur_best_pct}% (< {round(state.target_conf * 100)}% target); "
            "escalating to Tier 2 (Full Multi-Track SRT + Chapters + Folder Topology + TMDB/DVD Order)..."
        )
        state.report_tier(
            f"[Step 3/5 • AI Tier 2/{state.tier_denom} (Deep Local + TMDB + DVD Order)] Inspecting full SRT, "
            "chapters & catalog...",
            3.0,
        )
        prior_hyp = (
            {
                "matched_id": (state.best_result or {}).get("matched_id"),
                "confidence": (state.best_result or {}).get("confidence"),
                "reasoning": (state.best_result or {}).get("reasoning"),
            }
            if state.best_result
            else None
        )
        sdk_t2 = bridge._consult_via_sdk_tier(
            state.brief,
            state.api_key,
            tier=2,
            target_confidence=state.target_conf,
            custom_tools=custom_tools,
            allowed_workspaces=allowed_ws,
            prior_hypothesis=prior_hyp,
            discovered_pool=state.discovered_pool,
        )
        if isinstance(sdk_t2, dict):
            state.cumulative_tokens += int(sdk_t2.get("tokens_used", 0) or 0)
            t2_eval = state.evaluate_candidate_hit(sdk_t2, 2, "Antigravity Tier 2 Deep Inspection")
            state.record_best(t2_eval)
            return True, state.meets_target(state.best_result)
    except ImportError as exc:
        bridge.log(f"[Debug] Antigravity Tier 2 SDK unavailable ({exc}); attempting local expansion")
    except Exception as e:
        bridge.log(f"[Warning] Antigravity Tier 2 SDK failed: {e}; attempting local deep-SRT & season expansion")
    return False, False


def _expand_adjacent_tmdb_seasons(state: ConsultState, dedup_map: dict[str, dict[str, Any]]) -> None:
    """Expands Season 0 and adjacent seasons from TMDB into `dedup_map` and `state.discovered_pool`."""
    if state.tmdb_client is None or not state.candidates:
        return
    base_tid = state.candidates[0].get("tmdb_id")
    base_s = state.candidates[0].get("season_number")
    if not base_tid or base_s is None:
        return
    base_show = state.candidates[0].get("show_title") or state.item_meta.get("hint", "")
    base_tvdb = state.candidates[0].get("tvdb_id")
    base_yr = state.candidates[0].get("year")
    from redroom.core.pipeline import _expand_multi_story_episodes

    for adj_s in (0, max(1, int(base_s) - 1), int(base_s) + 1):
        if adj_s == int(base_s):
            continue
        try:
            adj_data = state.tmdb_client.get_tv_season(int(base_tid), adj_s) or {}
            for ep in _expand_multi_story_episodes(adj_data.get("episodes") or []):
                ep_id = str(ep.get("id") or f"S{adj_s:02d}E{int(ep.get('episode_number') or 0):02d}")
                if ep_id not in dedup_map:
                    ec_obj = {
                        "id": ep_id,
                        "tmdb_id": base_tid,
                        "tvdb_id": base_tvdb,
                        "show_title": base_show,
                        "year": base_yr,
                        "season_number": adj_s,
                        "episode_number": ep.get("episode_number"),
                        "title": ep.get("name") or "",
                        "expected_min": float(ep.get("runtime") or 0.0),
                        "synopsis_sample": (ep.get("overview") or "")[:360],
                    }
                    dedup_map[ep_id] = ec_obj
                    state.bridge._register_candidate_in_pool(state.discovered_pool, ec_obj)
        except Exception:
            continue


def _run_tier2_local_expansion(state: ConsultState, srt_entries: list[tuple[str, str]]) -> bool:
    """Runs local deep-SRT and TMDB adjacent-season expansion when Tier 2 SDK is unavailable."""
    bridge = state.bridge
    dedup_map: dict[str, dict[str, Any]] = {}
    for ec in state.candidates + list(state.discovered_pool.values()):
        ec_id = str(ec.get("id") or "")
        if ec_id and ec_id not in dedup_map:
            dedup_map[ec_id] = ec

    _expand_adjacent_tmdb_seasons(state, dedup_map)

    full_frags = list(state.item_meta.get("dialogue_fragments", []) or [])
    if srt_entries:
        full_frags = [" ".join(line for _, line in srt_entries)[:16000]]

    if dedup_map and (srt_entries or len(dedup_map) > len(state.candidates)):
        b2_cand, b2_score, _, _ = bridge._score_candidate_pool_deterministic(
            candidates=list(dedup_map.values()),
            dialogue_fragments=full_frags,
            probed_runtime=state.probed_rt,
            filename=state.fname,
            disc_tag=state.item_meta.get("disc_tag"),
        )
        if b2_cand is not None:
            f2_conf = min(0.99, max(0.90, 0.90 + (min(1.0, max(0.0, b2_score)) * 0.095)))
            t2_local = state.evaluate_candidate_hit(
                {
                    "matched_id": b2_cand.get("id", "Unknown"),
                    "resolution_type": "single",
                    "title": b2_cand.get("title") or b2_cand.get("name", ""),
                    "tmdb_id": b2_cand.get("tmdb_id"),
                    "tvdb_id": b2_cand.get("tvdb_id"),
                    "show_title": b2_cand.get("show_title"),
                    "season_number": b2_cand.get("season_number"),
                    "episode_number": b2_cand.get("episode_number"),
                    "confidence": round(f2_conf, 3),
                    "reasoning": f"Tier 2 full-transcript & multi-season analysis selected {b2_cand.get('id')}.",
                },
                2,
                "Tier 2 Deep Local+TMDB",
            )
            state.record_best(t2_local)
            if state.meets_target(state.best_result):
                return True
    return False


def run_tier2(
    state: ConsultState,
    *,
    custom_tools: list[Callable[..., str]],
    allowed_ws: list[str],
    srt_entries: list[tuple[str, str]],
) -> bool:
    """Executes Tier 2 deep local SRT + container + TMDB/DVD-order pass and returns True if solved."""
    tier2_done_live = False
    if state.has_sdk_live:
        tier2_done_live, solved = _run_tier2_sdk(state, custom_tools, allowed_ws)
        if solved:
            return True

    if (
        not tier2_done_live
        and not state.meets_target(state.best_result)
        and (srt_entries or state.tmdb_client is not None)
    ):
        return _run_tier2_local_expansion(state, srt_entries)
    return False
