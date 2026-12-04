# @module: redroom.features.ai.batch_consult
# @purpose: Token-minimized batch micro-prompt builder and SDK/CLI/offline batch disambiguation.
# @depends-on: json, subprocess, collections.abc, typing, redroom.features.ai.text_utils
# @exports: build_batch_micro_prompt, consult_batch
"""Batch micro-prompt assembly and SDK -> CLI -> deterministic batch disambiguation runner."""

import json
import subprocess
from collections.abc import Callable
from typing import Any

from redroom.features.ai.text_utils import clean_dialogue_fragment, extract_json_object


def build_batch_micro_prompt(items_payload: list[dict[str, Any]]) -> dict[str, Any]:
    """Constructs an aggressively token-minimized JSON brief with shared deduplicated candidates."""
    shared_candidates: dict[str, dict[str, Any]] = {}
    packed_items = []

    for it in items_payload:
        compact_dialogue = []
        diag = it.get("dialogue_samples", {}) or {}
        if isinstance(diag, dict):
            for win in ("opening", "middle", "climax"):
                frag = diag.get(win)
                if frag:
                    cleaned = clean_dialogue_fragment(frag, max_chars=120)
                    if cleaned:
                        compact_dialogue.append(cleaned)
        elif isinstance(diag, list):
            for d in diag[:3]:
                cleaned = clean_dialogue_fragment(str(d), max_chars=120)
                if cleaned:
                    compact_dialogue.append(cleaned)

        raw_cands = it.get("candidates", [])
        item_cand_ids = []
        for c in raw_cands[:8]:
            s_val = int(c.get("season_number") or 0)
            e_val = int(c.get("episode_number") or 0)
            c_id = str(c.get("id") or f"S{s_val:02d}E{e_val:02d}")
            item_cand_ids.append(c_id)
            if c_id not in shared_candidates:
                cand_entry: dict[str, Any] = {
                    "title": c.get("name") or c.get("title", ""),
                    "expected_min": round(float(c.get("runtime") or c.get("expected_min") or 0), 1),
                    "synopsis_sample": clean_dialogue_fragment(
                        c.get("overview") or c.get("synopsis_sample") or "", max_chars=100
                    ),
                }
                for key in ("tmdb_id", "tvdb_id", "show_title", "season_number", "episode_number"):
                    val = c.get(key)
                    if (key == "show_title" and val) or (key != "show_title" and val is not None):
                        cand_entry[key] = val
                shared_candidates[c_id] = cand_entry

        packed_items.append(
            {
                "key": it.get("key") or it.get("filename"),
                "hint": it.get("hint") or it.get("show_or_movie_hint", ""),
                "filename": it.get("filename", ""),
                "probed_runtime_min": round(it.get("runtime_seconds", 0) / 60.0, 1)
                if "runtime_seconds" in it
                else it.get("probed_runtime_min", 0.0),
                "dialogue_fragments": compact_dialogue,
                "candidate_ids": item_cand_ids,
            }
        )

    return {
        "task": "batch_media_disambiguation",
        "instruction": (
            "Disambiguate the episodes. Return ONLY a flat JSON object mapping filenames to their matched ID, "
            "tmdb_id, tvdb_id (if available), and confidence score. Do not include reasoning or markdown formatting. "
            'Example: {"disc_t01.mkv": {"matched_id": "S01E01", '
            '"tmdb_id": 1051, "tvdb_id": 75924, "confidence": 0.95}, '
            '"disc_t02.mkv": {"matched_id": "S01E02", "tmdb_id": 1052, "tvdb_id": 76066, "confidence": 0.88}}'
        ),
        "shared_candidates": shared_candidates,
        "items": packed_items,
    }


def _hydrate_batch_map(
    parsed_map: dict[str, Any],
    shared_pool: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Backfills missing title/TMDB/TVDB/season/episode metadata from `shared_pool` into parsed AI results."""
    for _k, v in parsed_map.items():
        if isinstance(v, dict):
            mid = str(v.get("matched_id", ""))
            cand_meta = shared_pool.get(mid, {})
            if not v.get("reasoning"):
                v["reasoning"] = "Resolved via batch Antigravity disambiguation"
            if not v.get("title"):
                v["title"] = cand_meta.get("title", "")
            if "tmdb_id" not in v or v["tmdb_id"] is None:
                v["tmdb_id"] = cand_meta.get("tmdb_id")
            if "tvdb_id" not in v or v["tvdb_id"] is None:
                v["tvdb_id"] = cand_meta.get("tvdb_id")
            if "show_title" in cand_meta and not v.get("show_title"):
                v["show_title"] = cand_meta.get("show_title")
            if "season_number" in cand_meta and "season_number" not in v:
                v["season_number"] = cand_meta.get("season_number")
            if "episode_number" in cand_meta and "episode_number" not in v:
                v["episode_number"] = cand_meta.get("episode_number")
    return parsed_map


def _consult_batch_via_sdk_tier(
    bridge: Any,
    batch_brief: dict[str, Any],
    shared_pool: dict[str, dict[str, Any]],
    item_keys: list[Any],
    api_key: str,
    progress_callback: Callable[[str, float], None] | None,
    current_pct: float,
) -> dict[str, dict[str, Any]] | None:
    """Attempts batch disambiguation via the Antigravity SDK backend."""
    try:
        if progress_callback and callable(progress_callback):
            progress_callback("[Batch Escalation] Consulting Antigravity SDK agent...", min(99.0, current_pct + 1.0))
        sdk_batch = bridge._consult_batch_via_sdk(batch_brief, api_key)
        if isinstance(sdk_batch, dict) and any(k in sdk_batch for k in item_keys):
            return _hydrate_batch_map(sdk_batch, shared_pool)
    except ImportError as exc:
        bridge.log(f"[Debug] Antigravity batch SDK unavailable ({exc}); checking CLI / local fallback")
    except Exception as e:
        bridge.log(f"[Warning] Antigravity batch SDK consultation failed: {e}; checking CLI / local fallback")
    return None


def _consult_batch_via_cli_tier(
    bridge: Any,
    batch_brief: dict[str, Any],
    shared_pool: dict[str, dict[str, Any]],
    item_keys: list[Any],
    progress_callback: Callable[[str, float], None] | None,
    current_pct: float,
) -> dict[str, dict[str, Any]] | None:
    """Attempts batch disambiguation via the standalone Antigravity CLI backend."""
    try:
        prompt_json = json.dumps(batch_brief)
        batch_prompt = (
            "Disambiguate each media filename in `items` against `shared_candidates` and output ONLY "
            "strictly valid JSON (no markdown fences) mapping each item key/filename to an object with matched_id, "
            "tmdb_id, tvdb_id, title, confidence (0.0-1.0), and reasoning.\n"
            f"Batch Brief: {prompt_json}"
        )

        def _batch_hb(elapsed: float) -> None:
            if progress_callback and callable(progress_callback):
                progress_callback(
                    f"[Batch Escalation] Antigravity reasoning ({int(elapsed)}s elapsed)...",
                    min(99.0, current_pct + elapsed * 0.05),
                )

        res = bridge._invoke_agy_cli(
            batch_prompt,
            tier_label="Batch AI CLI",
            timeout=90.0,
            heartbeat_callback=_batch_hb,
        )
        if res.returncode == 0 and (res.stdout or "").strip():
            parsed = extract_json_object(res.stdout)
            if isinstance(parsed, dict) and any(k in parsed for k in item_keys):
                return _hydrate_batch_map(parsed, shared_pool)
    except subprocess.TimeoutExpired:
        bridge.log(
            "[Warning] Antigravity batch consultation timed out after 90s; falling back to local deterministic scoring"
        )
    except Exception as e:
        bridge.log(f"[Warning] Antigravity batch CLI failed: {e}; falling back to local deterministic scoring")
    return None


def _score_batch_deterministic(
    bridge: Any,
    batch_brief: dict[str, Any],
    shared_pool: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Resolves batch items locally via deterministic candidate pool scoring."""
    assigned_ids: set = set()
    results: dict[str, dict[str, Any]] = {}

    for it in batch_brief.get("items", []):
        item_key = it.get("key") or it.get("filename")
        cand_ids = it.get("candidate_ids")
        if cand_ids:
            candidates = [{"id": cid, **shared_pool[cid]} for cid in cand_ids if cid in shared_pool]
        elif shared_pool:
            candidates = [{"id": cid, **cdata} for cid, cdata in shared_pool.items()]
        else:
            candidates = it.get("candidates", [])

        if not candidates:
            results[item_key] = {
                "matched_id": "Unknown",
                "title": "",
                "tmdb_id": None,
                "tvdb_id": None,
                "confidence": 0.0,
                "reasoning": "No candidates supplied.",
            }
            continue

        best_cand, best_score, _, fail_reason = bridge._score_candidate_pool_deterministic(
            candidates=candidates,
            dialogue_fragments=it.get("dialogue_fragments", []) or [],
            probed_runtime=float(it.get("probed_runtime_min") or 0.0),
            filename=str(it.get("filename") or ""),
            assigned_ids=assigned_ids,
        )

        if best_cand is not None:
            assigned_ids.add(best_cand.get("id"))
            final_conf = min(0.99, max(0.90, 0.90 + (min(1.0, max(0.0, best_score)) * 0.095)))
            results[item_key] = {
                "matched_id": best_cand.get("id", "Unknown"),
                "title": best_cand.get("title", ""),
                "tmdb_id": best_cand.get("tmdb_id"),
                "tvdb_id": best_cand.get("tvdb_id"),
                "confidence": round(final_conf, 3),
                "reasoning": f"Resolved via batch Antigravity disambiguation ({best_cand.get('id')})",
            }
            if best_cand.get("show_title"):
                results[item_key]["show_title"] = best_cand["show_title"]
            if best_cand.get("season_number") is not None:
                results[item_key]["season_number"] = best_cand["season_number"]
            if best_cand.get("episode_number") is not None:
                results[item_key]["episode_number"] = best_cand["episode_number"]
        else:
            results[item_key] = {
                "matched_id": "Unknown",
                "title": "",
                "tmdb_id": None,
                "tvdb_id": None,
                "confidence": round(min(0.45, max(0.25, best_score)), 3) if best_score > 0 else 0.25,
                "reasoning": fail_reason or "Insufficient evidence to verify a candidate.",
            }
    return results


def consult_batch(
    bridge: Any,
    batch_brief: dict[str, Any],
    progress_callback: Callable[[str, float], None] | None = None,
    current_pct: float = 94.0,
) -> dict[str, dict[str, Any]]:
    """Dispatches a batch micro-brief to Antigravity (SDK -> CLI -> Multi-Signal Fallback) and parses results."""
    shared_pool = batch_brief.get("shared_candidates", {})
    item_keys = [it.get("key") or it.get("filename") for it in batch_brief.get("items", [])]
    api_key = bridge._resolve_gemini_api_key()
    has_sdk_live = bridge._has_live_sdk_backend(api_key)
    has_cli_live = bool(bridge.antigravity_bin and bridge.antigravity_bin.exists())

    if shared_pool and has_sdk_live and not has_cli_live:
        sdk_res = _consult_batch_via_sdk_tier(
            bridge, batch_brief, shared_pool, item_keys, api_key, progress_callback, current_pct
        )
        if sdk_res is not None:
            return sdk_res

    if has_cli_live:
        cli_res = _consult_batch_via_cli_tier(
            bridge, batch_brief, shared_pool, item_keys, progress_callback, current_pct
        )
        if cli_res is not None:
            return cli_res

    return _score_batch_deterministic(bridge, batch_brief, shared_pool)
