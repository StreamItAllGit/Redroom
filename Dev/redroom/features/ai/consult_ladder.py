# @module: redroom.features.ai.consult_ladder
# @purpose: Main 4-tier AI disambiguation orchestrator dispatching Tier 1 through Tier 4.
# @depends-on: contextlib, os, collections.abc, pathlib, redroom.features.ai.consult_eval
# @exports: consult
"""Four-tier AI disambiguation orchestrator (`consult`) coordinating Tier 1 through Tier 4."""

import contextlib
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.features.ai.consult_eval import init_consult_state, is_redundant_play_all_b1
from redroom.features.ai.consult_t1_t2 import run_tier1, run_tier2
from redroom.features.ai.consult_t3 import run_tier3
from redroom.features.ai.consult_t4 import run_tier4


def consult(
    bridge: Any,
    brief: dict[str, Any],
    progress_callback: Callable[[str, float], None] | None = None,
    current_pct: float = 60.0,
    *,
    escalation_mode: str | None = None,
    target_confidence: float | None = None,
    source_path: Path | None = None,
    staged_dir: Path | None = None,
    staged_mkv: Path | None = None,
    transcript_paths: list[Path] | None = None,
    tmdb_client: Any | None = None,
    folder_items: list[dict[str, Any]] | None = None,
    allow_compilation_split: bool = False,
    warn_if_unauthenticated: bool = False,
    max_tier_override: int | None = None,
    min_tier: int = 1,
) -> dict[str, Any]:
    """Dispatches disambiguation through the 4-Tier capability ladder (Micro-Brief -> Deep -> Unleashed -> Tier 4)."""
    state = init_consult_state(
        bridge,
        brief,
        progress_callback=progress_callback,
        current_pct=current_pct,
        escalation_mode=escalation_mode,
        target_confidence=target_confidence,
        source_path=source_path,
        tmdb_client=tmdb_client,
        warn_if_unauthenticated=warn_if_unauthenticated,
        max_tier_override=max_tier_override,
        min_tier=min_tier,
    )

    if state.eff_min_tier <= 1:
        if run_tier1(state) or state.max_tier <= 1:
            return state.best_result or _empty_unknown(state.cumulative_tokens)

    if is_redundant_play_all_b1(
        state,
        allow_compilation_split=allow_compilation_split,
        max_tier_override=max_tier_override,
        source_path=source_path,
    ):
        return state.best_result or _empty_unknown(state.cumulative_tokens)

    srt_files = bridge._discover_srt_files(staged_dir=staged_dir, transcript_paths=transcript_paths)
    srt_entries = bridge._load_clean_srt_entries(srt_files, max_entries=6000)
    has_tier2_context = bool(
        state.has_sdk_live or state.has_cli_live or srt_entries or tmdb_client is not None or state.max_tier >= 4
    )
    allowed_ws: list[str] = []
    for p_dir in (source_path.parent if source_path else None, staged_dir):
        if p_dir:
            with contextlib.suppress(OSError):
                rp = str(Path(p_dir).resolve())
                if os.path.isdir(rp) and rp not in allowed_ws:
                    allowed_ws.append(rp)

    custom_tools = bridge._build_investigative_tools(
        srt_entries=srt_entries,
        source_path=source_path,
        tmdb_client=tmdb_client,
        discovered_pool=state.discovered_pool,
        include_extended_tools=True,
        srt_files=srt_files,
        staged_dir=staged_dir,
        staged_mkv=staged_mkv,
        folder_items=folder_items,
        api_key=state.api_key,
    )

    if state.eff_min_tier <= 2 and state.max_tier >= 2 and has_tier2_context:
        if run_tier2(state, custom_tools=custom_tools, allowed_ws=allowed_ws, srt_entries=srt_entries):
            if state.best_result is not None:
                return state.best_result

    if (
        state.eff_min_tier <= 3
        and state.max_tier >= 3
        and has_tier2_context
        and not state.meets_target(state.best_result)
    ):
        if run_tier3(
            state,
            custom_tools=custom_tools,
            srt_entries=srt_entries,
            srt_files=srt_files,
            source_path=source_path,
            staged_dir=staged_dir,
            staged_mkv=staged_mkv,
            folder_items=folder_items,
        ):
            if state.best_result is not None:
                return state.best_result

    if state.max_tier >= 4 and not state.meets_target(state.best_result):
        if run_tier4(
            state,
            srt_entries=srt_entries,
            srt_files=srt_files,
            source_path=source_path,
            staged_dir=staged_dir,
            staged_mkv=staged_mkv,
            folder_items=folder_items,
        ):
            if state.best_result is not None:
                return state.best_result

    if state.best_result is not None:
        state.best_result["tokens_used"] = state.cumulative_tokens
        return state.best_result

    return _empty_unknown(state.cumulative_tokens)


def _empty_unknown(tokens_used: int) -> dict[str, Any]:
    """Returns canonical fallback dict when all enabled AI tiers fail to produce a match."""
    return {
        "matched_id": "Unknown",
        "resolution_type": "unknown",
        "title": "",
        "tmdb_id": None,
        "tvdb_id": None,
        "confidence": 0.0,
        "reasoning": "Unable to verify match across configured AI tiers.",
        "tier_used": 1,
        "tier_label": "Tier 1 Local Scorer",
        "tokens_used": tokens_used,
    }
