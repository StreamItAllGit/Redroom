# @module: redroom.features.ai.folder_solver
# @purpose: Holistic folder topology orchestrator (SDK Tier 3/4 -> CLI -> offline fallback).
# @depends-on: contextlib, json, collections.abc, pathlib, folder_cli, folder_offline, folder_prompts, text_utils
# @exports: solve_folder
"""Holistic Folder Topology Solver orchestrating Antigravity SDK, CLI, and offline deterministic paths."""

import contextlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.core.forensic_sandbox import ForensicSandboxSession
from redroom.features.ai.folder_cli import solve_folder_via_cli
from redroom.features.ai.folder_prompts import build_folder_sdk_profile, build_folder_solve_schema
from redroom.features.ai.text_utils import extract_json_object


def _enrich_folder_entry(
    bridge: Any,
    discovered_pool: dict[str, dict[str, Any]],
    cands: list[dict[str, Any]],
    ed: dict[str, Any],
) -> dict[str, Any]:
    """Enriches one folder item resolution and all child split segments against `discovered_pool`."""
    matched_c = bridge._lookup_candidate_in_pool(
        discovered_pool,
        cands,
        str(ed.get("matched_id") or ""),
        tmdb_id=ed.get("tmdb_id"),
        season_num=ed.get("season_number"),
        episode_num=ed.get("episode_number"),
    )
    enriched = bridge._enrich_from_candidate(dict(ed), matched_c)
    if isinstance(enriched.get("segments"), list):
        norm_segs = []
        for seg in enriched["segments"]:
            sd_seg = seg.model_dump() if hasattr(seg, "model_dump") else (dict(seg) if isinstance(seg, dict) else {})
            if sd_seg:
                sc = bridge._lookup_candidate_in_pool(
                    discovered_pool,
                    cands,
                    str(sd_seg.get("matched_id") or ""),
                    tmdb_id=enriched.get("tmdb_id"),
                    season_num=sd_seg.get("season_number") or enriched.get("season_number"),
                    episode_num=sd_seg.get("episode_number"),
                )
                if sc:
                    if not sd_seg.get("title"):
                        sd_seg["title"] = sc.get("title") or sc.get("name", "")
                    if sd_seg.get("season_number") is None:
                        sd_seg["season_number"] = sc.get("season_number")
                    if sd_seg.get("episode_number") is None:
                        sd_seg["episode_number"] = sc.get("episode_number")
                norm_segs.append(sd_seg)
        enriched["segments"] = norm_segs
    return dict(enriched)


def _build_folder_brief(
    folder_items_payload: list[dict[str, Any]], cands: list[dict[str, Any]], target_conf: float, unleashed_tier4: bool
) -> tuple[dict[str, Any], list[str]]:
    """Constructs the holistic folder brief and returns `(folder_brief, non_anchor_keys)`."""
    dossier_files = []
    non_anchor_keys: list[str] = []
    for fi in folder_items_payload:
        k_fi = str(fi.get("key") or fi.get("filename") or "")
        is_anc = bool(fi.get("is_verified"))
        if k_fi and not is_anc:
            non_anchor_keys.append(k_fi)
        dossier_files.append(
            {
                "key": k_fi,
                "filename": fi.get("filename"),
                "is_verified_anchor": is_anc,
                "claimed_match": fi.get("claimed_match") or "",
                "probed_runtime_min": round(float(fi.get("runtime_seconds") or 0.0) / 60.0, 2),
                "opening_line": str(fi.get("opening_line") or "")[:320],
                "middle_line": str(fi.get("middle_line") or "")[:220],
                "closing_line": str(fi.get("closing_line") or "")[:280],
            }
        )
    folder_brief = {
        "task": "holistic_folder_topology_solve",
        "tier": 4 if unleashed_tier4 else 3,
        "target_confidence": round(target_conf, 2),
        "files": dossier_files,
        "initial_candidates": [
            {
                "id": c.get("id"),
                "tmdb_id": c.get("tmdb_id"),
                "tvdb_id": c.get("tvdb_id"),
                "show_title": c.get("show_title"),
                "year": c.get("year"),
                "season_number": c.get("season_number"),
                "episode_number": c.get("episode_number"),
                "title": c.get("title") or c.get("name"),
                "expected_min": round(float(c.get("expected_min") or c.get("runtime") or 0.0), 1),
                "overview": (c.get("overview") or c.get("synopsis_sample") or "")[:220],
            }
            for c in cands[:36]
        ],
    }
    return folder_brief, non_anchor_keys


def _build_folder_agent_config(
    bridge: Any,
    agy: Any,
    api_key: str,
    folder_solve_schema: Any,
    prof: dict[str, Any],
    tools_list: list[Callable[..., str]],
    unleashed_tier4: bool,
    folder_sandbox: ForensicSandboxSession | None,
) -> Any:
    """Builds the Antigravity SDK `AgentConfig` for holistic folder solving."""
    cfg_kw: dict[str, Any] = {
        "system_instructions": prof["sys_inst"],
        "response_schema": folder_solve_schema,
        "tools": tools_list,
        "capabilities": agy.types.CapabilitiesConfig(
            enable_subagents=True,
            max_subagent_depth=3 if unleashed_tier4 else 2,
            enabled_tools=prof["enabled_builtins"],
        ),
        "policies": prof["policies_list"],
    }
    if prof["budget"] is not None:
        cfg_kw["budget_config"] = prof["budget"]
    if prof["compaction"] is not None:
        cfg_kw["compaction_config"] = prof["compaction"]
    if folder_sandbox is not None:
        cfg_kw["workspaces"] = [str(folder_sandbox.sandbox_root)]
        cfg_kw["app_data_dir"] = str(folder_sandbox.agy_appdata_dir)
        cfg_kw["save_dir"] = str(folder_sandbox.agy_sessions_dir)
        cfg_kw["hooks"] = [folder_sandbox.build_sdk_pre_tool_hook(agy)]
    return bridge._create_sdk_agent_config(agy, api_key, **cfg_kw)


def _merge_folder_turn_entries(
    bridge: Any,
    discovered_pool: dict[str, dict[str, Any]],
    cands: list[dict[str, Any]],
    raw_list: list[Any],
    merged_map: dict[str, dict[str, Any]],
    target_conf: float,
) -> None:
    """Enriches and merges one turn's resolution entries into `merged_map`, keeping stronger hits."""
    for entry in raw_list:
        ed = entry.model_dump() if hasattr(entry, "model_dump") else (dict(entry) if isinstance(entry, dict) else {})
        k = str(ed.get("key") or "").strip()
        if not k:
            continue
        enriched = _enrich_folder_entry(bridge, discovered_pool, cands, ed)
        prev_en = merged_map.get(k)
        if prev_en is None:
            merged_map[k] = enriched
            continue
        cur_ok = bridge._is_valid_topology_resolution(enriched, target_conf)
        prev_ok = bridge._is_valid_topology_resolution(prev_en, target_conf)
        cur_c = float(enriched.get("confidence", 0.0) or 0.0)
        prev_c = float(prev_en.get("confidence", 0.0) or 0.0)
        if (cur_ok and not prev_ok) or (cur_ok == prev_ok and cur_c >= prev_c):
            merged_map[k] = enriched


def _build_folder_followup_prompt(unresolved_keys: list[str], unused_tools: list[str], pct_str: str) -> str:
    """Builds the Tier 4 holdout follow-up prompt focusing exclusively on unresolved keys."""
    unused_hint = (
        f"Unused forensic tools so far: {', '.join(unused_tools)}. "
        if unused_tools
        else (
            "Probe deeper visual windows, pathed media tools (`run_registered_media_tool`), "
            "sandbox Python scripts, commentary audio_track_index=1..N, DVD/Production TMDB episode "
            "groups, or web DVDCompare/script pages. "
        )
    )
    return (
        f"The following non-anchor file key(s) are still below {pct_str} certainty or missing valid "
        f"topology fields: {json.dumps(unresolved_keys)}. Do NOT re-probe files that already reached "
        "target certainty — focus 100% of your next non-destructive/sandboxed forensic probes "
        f"(`target_file=...` or `'@SIBLING:<filename.mkv>'`) on those remaining holdout file(s)! "
        f"{unused_hint}Return updated `resolutions` once you reach >= {pct_str} certainty (set "
        "`exhausted_all_evidence=true` only if every forensic tool has been run on the holdout(s) and "
        "confirmed zero identifiable signal)."
    )


async def _run_folder_sdk_session(
    bridge: Any, agy: Any, agent_cfg: Any, folder_brief: dict[str, Any], ctx: dict[str, Any]
) -> tuple[dict[str, dict[str, Any]], int]:
    """Executes the async multi-turn folder solver agent session and returns `(merged_map, tokens)`."""
    non_anchor_keys: list[str] = ctx["non_anchor_keys"]
    folder_telemetry: dict[str, Any] = ctx["folder_telemetry"]
    progress_callback = ctx["progress_callback"]
    target_conf: float = ctx["target_conf"]
    pct_str: str = ctx["pct_str"]
    unleashed_tier4: bool = ctx["unleashed_tier4"]

    async with agy.Agent(agent_cfg) as agent:
        merged_map: dict[str, dict[str, Any]] = {}
        next_prompt = (
            "Solve the folder topology for all non-anchor files (`is_verified_anchor=false`) and "
            "return `resolutions`:\n" + json.dumps(folder_brief)
        )
        turn_num = 0
        stagnant_zero_tool_rounds = 0
        toks = 0

        while True:
            if getattr(bridge.config, "abort_subprocesses", False):
                break
            turn_num += 1
            prev_calls = int(folder_telemetry.get("total_calls", 0))
            resp = await agent.chat(next_prompt)
            with contextlib.suppress(AttributeError, TypeError, ValueError):
                usage = getattr(agent.conversation, "total_usage", None)
                toks = int(getattr(usage, "total_token_count", 0) or 0)

            st = await resp.structured_output()
            exhausted_flag = bool(st.get("exhausted_all_evidence", False)) if isinstance(st, dict) else False
            raw_list = st.get("resolutions") if isinstance(st, dict) else None
            if not isinstance(raw_list, list):
                parsed_txt = extract_json_object(await resp.text())
                if isinstance(parsed_txt, dict):
                    exhausted_flag = exhausted_flag or bool(parsed_txt.get("exhausted_all_evidence", False))
                    raw_list = parsed_txt.get("resolutions")
                else:
                    raw_list = []

            _merge_folder_turn_entries(
                bridge, ctx["discovered_pool"], ctx["cands"], raw_list or [], merged_map, target_conf
            )
            if not unleashed_tier4:
                break

            unresolved_keys = [
                nk
                for nk in non_anchor_keys
                if not bridge._is_valid_topology_resolution(merged_map.get(nk), target_conf)
            ]
            if not unresolved_keys:
                break

            total_calls_now = int(folder_telemetry.get("total_calls", 0))
            new_calls = total_calls_now - prev_calls
            used_set = set(folder_telemetry.get("used_tools", set()))
            unused_tools = [t for t in ctx["all_tool_names"] if t not in used_set]
            stagnant_zero_tool_rounds = (stagnant_zero_tool_rounds + 1) if new_calls == 0 else 0
            if (exhausted_flag and not unused_tools and new_calls == 0) or stagnant_zero_tool_rounds >= 2:
                break

            solved_cnt = max(0, len(non_anchor_keys) - len(unresolved_keys))
            bridge.log(
                f"  [Folder Solver • Tier 4 Pass {turn_num}] {solved_cnt}/{len(non_anchor_keys)} "
                f"non-anchor files >= {pct_str}; continuing uncapped forensics on {len(unresolved_keys)} "
                f"remaining holdout(s) ({total_calls_now} tool probes run)..."
            )
            if progress_callback and callable(progress_callback):
                progress_callback(
                    f"🔬 [Folder Solver • Tier 4 Pass {turn_num + 1}] {solved_cnt}/{len(non_anchor_keys)} "
                    f"verified >= {pct_str}; probing {len(unresolved_keys)} holdout(s)...",
                    min(95.0, 20.0 + min(70.0, turn_num * 10.0)),
                )
            next_prompt = _build_folder_followup_prompt(unresolved_keys, unused_tools, pct_str)

        return merged_map, toks


def _solve_folder_live_sdk(
    bridge: Any,
    folder_items_payload: list[dict[str, Any]],
    cands: list[dict[str, Any]],
    api_key: str,
    tmdb_client: Any | None,
    progress_callback: Callable[[str, float], None] | None,
    target_conf: float,
    unleashed_tier4: bool,
) -> dict[str, Any]:
    """Runs holistic folder solving via live Antigravity SDK, falling back to offline solver on error."""
    import google.antigravity as agy
    import pydantic
    from google.antigravity.hooks import policy

    FolderSolveSchema = build_folder_solve_schema(bridge, pydantic)
    discovered_pool: dict[str, dict[str, Any]] = {}
    for c in cands:
        bridge._register_candidate_in_pool(discovered_pool, c)

    anchor_src = next(
        (
            Path(fi["source_path"])
            for fi in folder_items_payload
            if fi.get("source_path") and Path(fi["source_path"]).exists()
        ),
        None,
    )
    folder_sandbox: ForensicSandboxSession | None = None
    if unleashed_tier4:
        folder_sandbox = bridge._create_tier4_forensic_sandbox(
            source_path=anchor_src,
            folder_items=folder_items_payload,
            brief_snapshot={"task": "holistic_folder_topology_solve", "file_count": len(folder_items_payload)},
            api_key=api_key,
        )

    try:
        folder_telemetry: dict[str, Any] = {"used_tools": set(), "total_calls": 0}
        tools_list = bridge._build_investigative_tools(
            srt_entries=[],
            source_path=anchor_src,
            tmdb_client=tmdb_client,
            discovered_pool=discovered_pool,
            include_extended_tools=True,
            include_tier4_forensics=bool(unleashed_tier4),
            tool_telemetry=folder_telemetry if unleashed_tier4 else None,
            folder_items=folder_items_payload,
            api_key=api_key,
            forensic_sandbox=folder_sandbox,
        )
        folder_brief, non_anchor_keys = _build_folder_brief(folder_items_payload, cands, target_conf, unleashed_tier4)
        pct_str = f"{round(target_conf * 100)}%"
        prof = build_folder_sdk_profile(
            bridge,
            agy,
            policy,
            pct_str=pct_str,
            unleashed_tier4=unleashed_tier4,
            tools_list=tools_list,
            folder_sandbox=folder_sandbox,
        )
        if progress_callback and callable(progress_callback):
            banner = (
                "🔬 [Folder Solver • Tier 4 Sandboxed] Launching uncapped sandboxed deep forensics folder agent..."
                if unleashed_tier4
                else "🧠 [Folder Solver • Tier 3] Launching holistic Antigravity folder topology agent..."
            )
            progress_callback(banner, 15.0)

        agent_cfg = _build_folder_agent_config(
            bridge, agy, api_key, FolderSolveSchema, prof, tools_list, unleashed_tier4, folder_sandbox
        )
        ctx = {
            "non_anchor_keys": non_anchor_keys,
            "discovered_pool": discovered_pool,
            "cands": cands,
            "all_tool_names": [fn.__name__ for fn in tools_list],
            "folder_telemetry": folder_telemetry,
            "progress_callback": progress_callback,
            "target_conf": target_conf,
            "pct_str": pct_str,
            "unleashed_tier4": unleashed_tier4,
        }
        res_map, tokens_used = bridge._run_coro_sync(
            _run_folder_sdk_session(bridge, agy, agent_cfg, folder_brief, ctx),
            timeout_sec=prof["timeout_sec"],
            abort_check=lambda: bool(getattr(bridge.config, "abort_subprocesses", False)),
        )
        return {
            "resolutions": res_map,
            "tokens_used": tokens_used,
            "tier_used": 4 if unleashed_tier4 else 3,
            "backend": bridge.get_runtime_status().get("active_backend", "antigravity_sdk_gemini"),
        }
    except Exception as exc:
        bridge.log(f"[Warning] Live Antigravity Folder Solver failed ({exc}); running deterministic folder fallback.")
        off_res_fb: dict[str, Any] = dict(bridge._solve_folder_offline_deterministic(folder_items_payload, cands))
        off_res_fb["tier_used"] = 4 if unleashed_tier4 else 3
        return off_res_fb
    finally:
        if folder_sandbox is not None:
            folder_sandbox.cleanup()


def solve_folder(
    bridge: Any,
    folder_items_payload: list[dict[str, Any]],
    shared_candidates: list[dict[str, Any]] | None = None,
    tmdb_client: Any | None = None,
    progress_callback: Callable[[str, float], None] | None = None,
    target_confidence: float | None = None,
    unleashed_tier4: bool = False,
) -> dict[str, Any]:
    """Evaluates EVERY file in a disc/season folder together using verified anchors across SDK/CLI/offline."""
    cands = list(shared_candidates or [])
    api_key = bridge._resolve_gemini_api_key()
    target_conf = float(
        target_confidence if target_confidence is not None else getattr(bridge.config, "confidence_threshold", 0.90)
    )
    if not bridge._has_live_sdk_backend(api_key):
        tier_tag = "Tier 4 Uncapped" if unleashed_tier4 else "Tier 3"
        if bridge.antigravity_bin and bridge.antigravity_bin.exists():
            cli_out = solve_folder_via_cli(
                bridge,
                folder_items_payload,
                cands,
                api_key=api_key,
                tmdb_client=tmdb_client,
                progress_callback=progress_callback,
                target_conf=target_conf,
                unleashed_tier4=unleashed_tier4,
            )
            if cli_out is not None:
                return cli_out
        else:
            bridge.log(
                f"⚠️ [Folder Solver • {tier_tag}] No Gemini API Key, Local OpenAI URL, or standalone 'agy' "
                "CLI configured — running 0-token offline deterministic folder topology solver."
            )
        off_res: dict[str, Any] = dict(bridge._solve_folder_offline_deterministic(folder_items_payload, cands))
        off_res["tier_used"] = 4 if unleashed_tier4 else 3
        return off_res

    return _solve_folder_live_sdk(
        bridge, folder_items_payload, cands, api_key, tmdb_client, progress_callback, target_conf, unleashed_tier4
    )
