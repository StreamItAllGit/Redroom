# @module: redroom.features.ai.sdk_consult
# @purpose: Pydantic disambiguation schema and Tier 1-4 / batch Antigravity SDK execution loops.
# @depends-on: contextlib, json, collections.abc, forensic_sandbox, sdk_prompts, text_utils
# @exports: build_disambig_schema, consult_via_sdk_tier, consult_batch_via_sdk
"""Pydantic schema builder and Tier 1-4 / batch Antigravity SDK execution runners."""

import contextlib
import json
from collections.abc import Callable
from typing import Any

from redroom.core.forensic_sandbox import ForensicSandboxSession
from redroom.features.ai.sdk_prompts import build_tier_sdk_profile
from redroom.features.ai.text_utils import extract_json_object


def build_disambig_schema(pydantic_mod: Any) -> tuple[Any, Any]:
    """Builds Pydantic `SegmentSpec` + Rich 5-Topology Disambiguation Response models."""
    SegmentSpec = pydantic_mod.create_model(
        "RedroomSplitSegmentSpec",
        start_timestamp=(str, "00:00:00"),
        end_timestamp=(str, ""),
        start_sec=(float | None, None),
        end_sec=(float | None, None),
        matched_id=(str, ""),
        season_number=(int | None, None),
        episode_number=(int | None, None),
        episode_end_number=(int | None, None),
        part_number=(int | None, None),
        title=(str, ""),
        extra_category=(str | None, None),
    )
    DisambigSchema = pydantic_mod.create_model(
        "RedroomTieredDisambiguationResponse",
        matched_id=(str, ...),
        resolution_type=(str, "single"),
        title=(str, ""),
        show_title=(str | None, None),
        year=(int | None, None),
        tmdb_id=(int | None, None),
        tvdb_id=(int | None, None),
        season_number=(int | None, None),
        episode_number=(int | None, None),
        episode_end_number=(int | None, None),
        part_number=(int | None, None),
        extra_category=(str | None, None),
        is_movie=(bool | None, None),
        segments=(list[SegmentSpec], []),  # type: ignore[valid-type]
        confidence=(float, ...),
        reasoning=(str, ...),
        exhausted_all_evidence=(bool, False),
    )
    return SegmentSpec, DisambigSchema


def _build_tier_agent_config(
    bridge: Any,
    agy: Any,
    api_key: str,
    disambig_schema: Any,
    profile: Any,
) -> Any:
    """Constructs the SDK `AgentConfig` for a single-item Tier 1-4 consultation."""
    cap_kwargs: dict[str, Any] = {
        "enable_subagents": profile.enable_subagents,
        "enabled_tools": profile.enabled_builtins,
    }
    if profile.enable_subagents:
        cap_kwargs["max_subagent_depth"] = profile.max_sub_depth

    cfg_kwargs: dict[str, Any] = {
        "system_instructions": profile.sys_inst,
        "response_schema": disambig_schema,
        "capabilities": agy.types.CapabilitiesConfig(**cap_kwargs),
        "policies": profile.policies_list,
    }
    if profile.budget is not None:
        cfg_kwargs["budget_config"] = profile.budget
    if profile.compaction is not None:
        cfg_kwargs["compaction_config"] = profile.compaction
    if profile.tools_list:
        cfg_kwargs["tools"] = profile.tools_list
    if profile.workspaces_arg:
        cfg_kwargs["workspaces"] = profile.workspaces_arg
    if profile.hooks_list:
        cfg_kwargs["hooks"] = profile.hooks_list
    if profile.app_data_dir_arg:
        cfg_kwargs["app_data_dir"] = profile.app_data_dir_arg
    if profile.save_dir_arg:
        cfg_kwargs["save_dir"] = profile.save_dir_arg

    return bridge._create_sdk_agent_config(agy, api_key, **cfg_kwargs)


def _enrich_tier_preview(
    bridge: Any,
    pool_ref: dict[str, dict[str, Any]],
    brief_cands: list[dict[str, Any]],
    p_obj: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Enriches a parsed SDK candidate prediction against `pool_ref` and `brief_cands`."""
    if not isinstance(p_obj, dict) or "matched_id" not in p_obj:
        return p_obj
    mc = bridge._lookup_candidate_in_pool(
        pool_ref,
        brief_cands,
        str(p_obj.get("matched_id", "")),
        tmdb_id=p_obj.get("tmdb_id"),
        season_num=p_obj.get("season_number"),
        episode_num=p_obj.get("episode_number"),
    )
    return dict(bridge._enrich_from_candidate(dict(p_obj), mc))


def _select_better_parsed(
    bridge: Any,
    pool_ref: dict[str, dict[str, Any]],
    brief_cands: list[dict[str, Any]],
    best_parsed: dict[str, Any] | None,
    parsed: dict[str, Any],
    target_confidence: float,
) -> dict[str, Any]:
    """Keeps whichever of `best_parsed` or `parsed` satisfies topology validation with higher confidence."""
    if best_parsed is None:
        return dict(parsed)
    cur_prev = _enrich_tier_preview(bridge, pool_ref, brief_cands, parsed)
    old_prev = _enrich_tier_preview(bridge, pool_ref, brief_cands, best_parsed)
    cur_ok = bridge._is_valid_topology_resolution(cur_prev, target_confidence)
    old_ok = bridge._is_valid_topology_resolution(old_prev, target_confidence)
    cur_c = float(parsed.get("confidence", 0.0) or 0.0)
    old_c = float(best_parsed.get("confidence", 0.0) or 0.0)
    if (cur_ok and not old_ok) or (cur_ok == old_ok and cur_c >= old_c):
        return dict(parsed)
    return best_parsed


def _build_tier4_followup_prompt(
    pct_str: str,
    cur_pct: int,
    parsed_mid: Any,
    unused_tools: list[str],
) -> str:
    """Builds the Tier 4 uncapped follow-up prompt urging new forensic probes."""
    unused_hint = (
        f"Unused forensic tools you have NOT tried yet: {', '.join(unused_tools)}. "
        if unused_tools
        else (
            "Try deeper time windows, commentary audio_track_index=1..N, "
            "adjacent TMDB seasons/DVD episode groups, or web DVDCompare/script searches. "
        )
    )
    return (
        f"Your previous pass reached {cur_pct}% certainty (matched_id='{parsed_mid}'), "
        f"which is still below the required {pct_str} threshold (or missing required topology fields). "
        f"{unused_hint}"
        "Execute at least one new non-destructive/sandboxed forensic probe right now — such as "
        "`generate_visual_contact_sheet` across opening/title-card/credits windows, "
        "`extract_video_frames_for_vision` or `run_registered_media_tool` (`ffmpeg`, `ffprobe`, "
        "`mkvextract`, `mkvmerge`, `mkvinfo`, `subtitle_edit`, `tesseract`) + "
        "`sandbox_inspect_image` / `sandbox_run_python_script`, "
        "`inspect_makemkv_and_disc_forensics` for `.mpls`/`SOURCE_ID`/VTS tags, "
        "`ocr_embedded_subtitle_stream` on secondary embedded subtitle streams, "
        "`transcribe_audio_window` on primary or commentary `audio_track_index=1..N`, "
        "`fetch_tmdb_episode_groups` for DVD/Production ordering, or `search_web` / "
        "`read_url_content` for episode scripts & DVDCompare disc breakdowns — "
        f"until you establish >= {pct_str} certainty! Only set `exhausted_all_evidence=true` if "
        "every applicable visual, audio, pathed media tool, container, subtitle, TMDB, and web "
        "check has been run and the file contains zero identifiable media signal."
    )


async def _run_tier_sdk_session(
    bridge: Any,
    agy: Any,
    agent_cfg: Any,
    profile: Any,
    *,
    tier: int,
    pct_str: str,
    target_confidence: float,
    brief_cands: list[dict[str, Any]],
    pool_ref: dict[str, dict[str, Any]],
    tool_telemetry: dict[str, Any] | None,
    progress_callback: Callable[[str, float], None] | None,
) -> dict[str, Any] | None:
    """Runs the async single- or multi-turn SDK disambiguation loop for Tiers 1-4."""
    all_tool_names = [fn.__name__ for fn in profile.tools_list]
    async with agy.Agent(agent_cfg) as agent:
        next_prompt = profile.user_prompt
        turn_num = 0
        stagnant_zero_tool_rounds = 0
        best_parsed: dict[str, Any] | None = None
        tokens_used = 0

        while True:
            if getattr(bridge.config, "abort_subprocesses", False):
                break
            turn_num += 1
            prev_calls = int((tool_telemetry or {}).get("total_calls", 0))
            resp = await agent.chat(next_prompt)
            with contextlib.suppress(AttributeError, TypeError, ValueError):
                usage = getattr(agent.conversation, "total_usage", None)
                tokens_used = int(getattr(usage, "total_token_count", 0) or 0)

            structured = await resp.structured_output()
            parsed = structured if (isinstance(structured, dict) and "matched_id" in structured) else None
            if parsed is None:
                parsed = extract_json_object(await resp.text())

            if isinstance(parsed, dict):
                best_parsed = _select_better_parsed(
                    bridge, pool_ref, brief_cands, best_parsed, parsed, target_confidence
                )
            if tier < 4:
                break

            preview_enriched = _enrich_tier_preview(bridge, pool_ref, brief_cands, parsed)
            if bridge._is_valid_topology_resolution(preview_enriched, target_confidence):
                best_parsed = dict(parsed) if isinstance(parsed, dict) else best_parsed
                break

            total_calls_now = int((tool_telemetry or {}).get("total_calls", 0))
            new_calls = total_calls_now - prev_calls
            used_set = set((tool_telemetry or {}).get("used_tools", set()))
            unused_tools = [t for t in all_tool_names if t not in used_set]
            stagnant_zero_tool_rounds = (stagnant_zero_tool_rounds + 1) if new_calls == 0 else 0
            exhausted_flag = (
                bool((parsed or {}).get("exhausted_all_evidence", False)) if isinstance(parsed, dict) else False
            )
            if (exhausted_flag and not unused_tools and new_calls == 0) or stagnant_zero_tool_rounds >= 2:
                break

            cur_pct = (
                round(float((parsed or {}).get("confidence", 0.0) or 0.0) * 100) if isinstance(parsed, dict) else 0
            )
            bridge.log(
                f"  [Tier 4 Forensics • Pass {turn_num}] Reached {cur_pct}% (< {pct_str} target; "
                f"{total_calls_now} forensic tool call(s) across {len(used_set)}/{len(all_tool_names)} "
                "tools) — continuing uncapped investigation..."
            )
            if progress_callback and callable(progress_callback):
                progress_callback(
                    (
                        f"🔬 [AI Tier 4 Uncapped • Pass {turn_num + 1}] {cur_pct}% -> {pct_str} target "
                        f"({total_calls_now} forensic probes run)..."
                    ),
                    min(98.0, 70.0 + min(27.0, turn_num * 3.0)),
                )
            parsed_mid = (parsed or {}).get("matched_id", "Unknown") if isinstance(parsed, dict) else "Unknown"
            next_prompt = _build_tier4_followup_prompt(pct_str, cur_pct, parsed_mid, unused_tools)

        if isinstance(best_parsed, dict):
            best_parsed["tokens_used"] = tokens_used
            best_parsed["tier4_passes"] = turn_num if tier >= 4 else 1
        return best_parsed


def consult_via_sdk_tier(
    bridge: Any,
    brief: dict[str, Any],
    api_key: str,
    tier: int = 1,
    target_confidence: float = 0.90,
    custom_tools: list[Callable[..., str]] | None = None,
    allowed_workspaces: list[str] | None = None,
    prior_hypothesis: dict[str, Any] | None = None,
    tool_telemetry: dict[str, Any] | None = None,
    progress_callback: Callable[[str, float], None] | None = None,
    discovered_pool: dict[str, dict[str, Any]] | None = None,
    forensic_sandbox: ForensicSandboxSession | None = None,
) -> dict[str, Any] | None:
    """Executes Tier 1-4 disambiguation passes (including uncapped Tier 4 loops) via Antigravity SDK."""
    import google.antigravity as agy
    import pydantic
    from google.antigravity.hooks import policy

    _, DisambigSchema = bridge._build_disambig_schema(pydantic)
    prompt_json = json.dumps(brief)
    pct_str = f"{round(target_confidence * 100)}%"
    profile = build_tier_sdk_profile(
        bridge,
        agy,
        policy,
        tier=tier,
        prompt_json=prompt_json,
        pct_str=pct_str,
        custom_tools=custom_tools,
        allowed_workspaces=allowed_workspaces,
        prior_hypothesis=prior_hypothesis,
        forensic_sandbox=forensic_sandbox,
    )
    agent_cfg = _build_tier_agent_config(bridge, agy, api_key, DisambigSchema, profile)
    brief_cands = list(brief.get("candidates", []) or [])
    pool_ref = discovered_pool if discovered_pool is not None else {}
    out: dict[str, Any] | None = bridge._run_coro_sync(
        _run_tier_sdk_session(
            bridge,
            agy,
            agent_cfg,
            profile,
            tier=tier,
            pct_str=pct_str,
            target_confidence=target_confidence,
            brief_cands=brief_cands,
            pool_ref=pool_ref,
            tool_telemetry=tool_telemetry,
            progress_callback=progress_callback,
        ),
        timeout_sec=profile.timeout_sec,
        abort_check=lambda: bool(getattr(bridge.config, "abort_subprocesses", False)),
    )
    return out


def consult_batch_via_sdk(bridge: Any, batch_brief: dict[str, Any], api_key: str) -> dict[str, dict[str, Any]] | None:
    """Executes batch disambiguation via `google.antigravity` Python SDK."""
    import google.antigravity as agy
    import pydantic

    BatchItemModel = pydantic.create_model(
        "RedroomBatchItemMatch",
        key=(str, ...),
        matched_id=(str, ...),
        tmdb_id=(int | None, None),
        tvdb_id=(int | None, None),
        confidence=(float, ...),
        reasoning=(str, ""),
    )
    BatchSchema = pydantic.create_model(
        "RedroomBatchDisambiguationResponse",
        matches=(list[BatchItemModel], ...),  # type: ignore[valid-type]
    )

    prompt_json = json.dumps(batch_brief)
    sys_inst = (
        "You are an expert media librarian disambiguating a batch of ripped Blu-ray/DVD video tracks against "
        "shared TMDB/TVDB candidates. Avoid assigning the same episode ID twice unless distinct files clearly "
        "represent parts of the same episode, and return matched_id='Unknown' with confidence <= 0.40 for Play-All "
        "compilations, bonus featurettes, or items without corroborating evidence."
    )

    async def _call() -> dict[str, dict[str, Any]] | None:
        agent_cfg = bridge._create_sdk_agent_config(
            agy,
            api_key,
            system_instructions=sys_inst,
            response_schema=BatchSchema,
            capabilities=agy.types.CapabilitiesConfig(
                enable_subagents=False,
                enabled_tools=[agy.types.BuiltinTools.FINISH],
            ),
            budget_config=agy.types.BudgetConfig(max_model_calls=4, max_tool_calls=3),
        )
        async with agy.Agent(agent_cfg) as agent:
            resp = await agent.chat(
                "Disambiguate each item in 'items' using 'shared_candidates' and return 'matches' keyed by "
                f"item 'key':\n{prompt_json}"
            )
            structured = await resp.structured_output()
            if isinstance(structured, dict) and isinstance(structured.get("matches"), list):
                mapped: dict[str, dict[str, Any]] = {}
                for entry in structured["matches"]:
                    if isinstance(entry, dict) and entry.get("key"):
                        k = str(entry["key"])
                        mapped[k] = {ek: ev for ek, ev in entry.items() if ek != "key"}
                return mapped
            raw_text = await resp.text()
            parsed = extract_json_object(raw_text)
            return parsed if isinstance(parsed, dict) else None

    out: dict[str, dict[str, Any]] | None = bridge._run_coro_sync(_call(), timeout_sec=90.0)
    return out
