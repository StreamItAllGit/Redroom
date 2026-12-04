# @module: redroom.features.ai.consult_t3
# @purpose: Tier 3 unleashed multimodal vision, audio ASR, web research, and CLI read-only research runner.
# @depends-on: json, sys, collections.abc, pathlib, redroom.features.ai.consult_eval, redroom.features.ai.text_utils
# @exports: run_tier3
"""Tier 3 unleashed multimodal, audio ASR, web research, and sandboxed read-only CLI runner."""

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.features.ai.consult_eval import ConsultState
from redroom.features.ai.text_utils import extract_json_object


def _run_tier3_sdk(state: ConsultState, custom_tools: list[Callable[..., str]]) -> bool:
    """Runs Tier 3 unleashed research via Antigravity SDK."""
    bridge = state.bridge
    try:
        cur_best_pct = round(float((state.best_result or {}).get("confidence", 0.0) or 0.0) * 100)
        bridge.log(
            f"  [AI Escalation] Tier 2 reached {cur_best_pct}% (< {round(state.target_conf * 100)}% target); "
            "escalating to Tier 3 (Unleashed Multimodal Vision + Audio ASR + Web Research + Split Solver)..."
        )
        state.report_tier(
            f"[Step 3/5 • AI Tier 3/{state.tier_denom} (Unleashed Multimodal + Web + Splits)] Deep "
            "visual, audio & web forensics...",
            5.0,
        )
        prior_hyp2 = (
            {
                "matched_id": (state.best_result or {}).get("matched_id"),
                "confidence": (state.best_result or {}).get("confidence"),
                "reasoning": (state.best_result or {}).get("reasoning"),
            }
            if state.best_result
            else None
        )
        sdk_t3 = bridge._consult_via_sdk_tier(
            state.brief,
            state.api_key,
            tier=3,
            target_confidence=state.target_conf,
            custom_tools=custom_tools,
            allowed_workspaces=None,
            prior_hypothesis=prior_hyp2,
            discovered_pool=state.discovered_pool,
        )
        if isinstance(sdk_t3, dict):
            state.cumulative_tokens += int(sdk_t3.get("tokens_used", 0) or 0)
            t3_eval = state.evaluate_candidate_hit(sdk_t3, 3, "Antigravity Tier 3 Unleashed Research")
            state.record_best(t3_eval)
            if state.meets_target(state.best_result):
                return True
    except ImportError as exc:
        bridge.log(f"[Debug] Antigravity Tier 3 SDK unavailable ({exc})")
    except Exception as e:
        bridge.log(f"[Warning] Antigravity Tier 3 Unleashed Research failed: {e}")
    return False


def _build_tier3_cli_prompt(
    state: ConsultState,
    t3_sandbox: Any,
    t3_bridge: Any,
    tool_map3: dict[str, Callable[..., str]],
    *,
    srt_entries: list[tuple[str, str]],
    source_path: Path | None,
    staged_mkv: Path | None,
    folder_items: list[dict[str, Any]] | None,
) -> str:
    """Stages untruncated Tier 3 read-only context files and constructs the CLI forensic prompt."""
    bridge = state.bridge
    deep_brief = dict(state.brief)
    deep_item = dict(deep_brief.get("item", {}) or {})
    if srt_entries:
        n_ent = len(srt_entries)
        deep_item["expanded_opening_srt"] = " ".join(ln for _, ln in srt_entries[: min(100, n_ent)])[:2400]
        deep_item["expanded_credits_srt"] = " ".join(ln for _, ln in srt_entries[max(0, n_ent - 80) :])[:2000]
    has_live_media = bool((source_path and Path(source_path).exists()) or (staged_mkv and Path(staged_mkv).exists()))
    if has_live_media and "inspect_container_and_chapters" in tool_map3:
        full_chapters3 = tool_map3["inspect_container_and_chapters"]()
        t3_sandbox.write_context_file("CONTAINER_CHAPTERS.json", full_chapters3)
        deep_item["container_and_chapters"] = full_chapters3[:14000]
    if (has_live_media or folder_items) and "inspect_disc_folder_topology" in tool_map3:
        full_topo3 = tool_map3["inspect_disc_folder_topology"]()
        t3_sandbox.write_context_file("DISC_FOLDER_TOPOLOGY.json", full_topo3)
        deep_item["disc_folder_topology"] = full_topo3[:14000]
    if (
        not srt_entries
        and has_live_media
        and bool(getattr(bridge.config, "enable_asr_fallback", False))
        and "transcribe_audio_window" in tool_map3
    ):
        deep_item["opening_audio_asr"] = tool_map3["transcribe_audio_window"](0.0, 75.0)[:2500]
    py_cli3 = bridge.config.resolve_forensic_tool_binary("python") or Path(sys.executable)
    runner_cli3 = t3_sandbox.context_dir / "run_forensic_tool.py"
    deep_item["tier3_cli_workspace"] = {
        "context_dir": str(t3_sandbox.context_dir),
        "out_dir": str(t3_sandbox.out_dir),
        "untruncated_files": [
            str(t3_sandbox.context_dir / "CONTAINER_CHAPTERS.json"),
            str(t3_sandbox.context_dir / "DISC_FOLDER_TOPOLOGY.json"),
            str(t3_sandbox.context_dir / "AVAILABLE_CLI_TOOLS.json"),
        ],
        "tool_runner_command": f'"{py_cli3}" "{runner_cli3}"',
        "available_readonly_tools": [s["name"] for s in t3_bridge.tool_schemas],
    }
    deep_brief["item"] = deep_item
    return (
        "Use full forensic reasoning AND live read-only investigative tools to disambiguate "
        f"this media track to >= {round(state.target_conf * 100)}% certainty.\n"
        "LIVE CLI TOOL EXECUTION (12 Read-Only Tools Available): You can execute any investigative tool in real "
        "time by running:\n"
        f'  "{py_cli3}" "{runner_cli3}" --list\n'
        f'  "{py_cli3}" "{runner_cli3}" <tool_name> --<param> <value>\n'
        "Examples:\n"
        f'  "{py_cli3}" "{runner_cli3}" transcribe_audio_window --start_seconds 1560 --duration_seconds 60\n'
        f'  "{py_cli3}" "{runner_cli3}" extract_video_frames_for_vision --timestamps_csv "15,1575,3140"\n'
        f'  "{py_cli3}" "{runner_cli3}" generate_visual_contact_sheet --start_sec 0 --end_sec 7800\n'
        f'  "{py_cli3}" "{runner_cli3}" ocr_embedded_subtitle_stream --start_seconds 0 --duration_seconds 600\n'
        f'  "{py_cli3}" "{runner_cli3}" fetch_tmdb_episode_groups --tmdb_id <id>\n'
        f"Full untruncated chapter & folder topology JSON files are also saved at '{t3_sandbox.context_dir}'.\n"
        "TOPOLOGY RULES:\n"
        "- If this is a multi-episode Play-All compilation with chapter/episode boundaries, use "
        "resolution_type='split_segments' with EVERY segment explicitly supplying exact boundaries: "
        'segments=[{"start_timestamp": "HH:MM:SS.mmm", "end_timestamp": "HH:MM:SS.mmm", "start_sec": 0.0, '
        '"end_sec": 1574.5, "matched_id": "...", "season_number": 1, "episode_number": 1, "title": "..."}] '
        "(with 0 <= start_sec < end_sec and distinct non-overlapping spans; verify transitions via "
        "chapters/audio/frames!).\n"
        "- If it is a DVD/Blu-ray bonus featurette, trailer, interview, or behind-the-scenes clip not "
        "matching a regular episode runtime, use resolution_type='extra_featurette' with "
        "matched_id='EXTRA:Featurette', extra_category ('Featurettes'|'Behind The Scenes'|'Interviews'|"
        "'Trailers'), and descriptive title.\n"
        "Output ONLY strictly valid JSON (no markdown fences) as your final answer with keys: "
        "matched_id, resolution_type, tmdb_id, tvdb_id, show_title, season_number, episode_number, "
        "episode_end_number, extra_category, segments, title, confidence (0.0-1.0), reasoning.\n"
        f"Brief: {json.dumps(deep_brief)}"
    )


def _run_tier3_cli(
    state: ConsultState,
    *,
    srt_entries: list[tuple[str, str]],
    srt_files: list[Path],
    source_path: Path | None,
    staged_dir: Path | None,
    staged_mkv: Path | None,
    folder_items: list[dict[str, Any]] | None,
) -> bool:
    """Runs Tier 3 read-only research pass via standalone `agy` CLI + IPC sandbox bridge."""
    bridge = state.bridge
    t3_sandbox = bridge._create_tier4_forensic_sandbox(
        source_path=source_path,
        staged_mkv=staged_mkv,
        srt_files=srt_files,
        folder_items=folder_items,
        brief_snapshot=state.brief,
        api_key=state.api_key,
        sandbox_mode="tier3_readonly",
    )
    try:
        cur_best_pct = round(float((state.best_result or {}).get("confidence", 0.0) or 0.0) * 100)
        bridge.log(
            f"  [AI Escalation] Prior tiers reached {cur_best_pct}% (< {round(state.target_conf * 100)}% target); "
            "escalating to Tier 3 (Full CLI Research + 12 Read-Only Forensic Tools + Container/Chapters + "
            "Folder Topology)..."
        )
        state.report_tier(
            f"[Step 3/5 • AI Tier 3/{state.tier_denom} (Full CLI Research)] Deep Antigravity CLI research...", 5.0
        )
        t3_ro_tools = bridge._build_investigative_tools(
            srt_entries=srt_entries,
            source_path=source_path,
            tmdb_client=state.tmdb_client,
            discovered_pool=state.discovered_pool,
            include_extended_tools=True,
            include_tier4_forensics=True,
            srt_files=srt_files,
            staged_dir=staged_dir,
            staged_mkv=staged_mkv,
            folder_items=folder_items,
            api_key=state.api_key,
            forensic_sandbox=None,
            vision_artifact_dir=t3_sandbox.out_dir,
        )
        t3_bridge = t3_sandbox.attach_cli_tool_bridge(t3_ro_tools, tier=3)
        tool_map3 = {fn.__name__: fn for fn in t3_ro_tools}
        t3_prompt = _build_tier3_cli_prompt(
            state,
            t3_sandbox,
            t3_bridge,
            tool_map3,
            srt_entries=srt_entries,
            source_path=source_path,
            staged_mkv=staged_mkv,
            folder_items=folder_items,
        )

        def _t3_hb(elapsed: float) -> None:
            state.report_tier(
                f"[Step 3/5 • AI Tier 3/{state.tier_denom}] Antigravity CLI deep research ({int(elapsed)}s elapsed)...",
                min(6.5, 5.0 + elapsed * 0.03),
            )

        res3 = bridge._invoke_agy_cli(
            t3_prompt,
            tier_label=f"AI Tier 3/{state.tier_denom} CLI",
            timeout=240.0,
            cwd=t3_sandbox.work_dir,
            add_dirs=[t3_sandbox.sandbox_root],
            heartbeat_callback=_t3_hb,
            enable_agent_tools=True,
            ipc_bridge=t3_bridge,
        )
        if res3.returncode == 0 and (res3.stdout or "").strip():
            p3 = extract_json_object(res3.stdout)
            t3_cli = state.evaluate_candidate_hit(p3, 3, "Antigravity Tier 3 Full CLI Research")
            state.record_best(t3_cli)
            if t3_cli:
                bridge.log(
                    f"  [AI Tier 3/{state.tier_denom} Result] matched_id={t3_cli.get('matched_id')} | "
                    f"type={t3_cli.get('resolution_type', 'single')} | "
                    f"conf={round(float(t3_cli.get('confidence', 0.0) or 0.0) * 100)}% | "
                    f"cli_tools_called={t3_bridge.call_count} | "
                    f"title='{t3_cli.get('title', '')}'"
                )
            if state.meets_target(state.best_result):
                return True
    except Exception as e:
        bridge.log(f"[Warning] Antigravity Tier 3 CLI failed: {e}")
    finally:
        t3_sandbox.cleanup()
    return False


def run_tier3(
    state: ConsultState,
    *,
    custom_tools: list[Callable[..., str]],
    srt_entries: list[tuple[str, str]],
    srt_files: list[Path],
    source_path: Path | None,
    staged_dir: Path | None,
    staged_mkv: Path | None,
    folder_items: list[dict[str, Any]] | None,
) -> bool:
    """Executes Tier 3 SDK or read-only sandbox CLI research pass and returns True if solved."""
    if state.has_sdk_live:
        return _run_tier3_sdk(state, custom_tools)

    if not state.has_cli_live:
        return False

    return _run_tier3_cli(
        state,
        srt_entries=srt_entries,
        srt_files=srt_files,
        source_path=source_path,
        staged_dir=staged_dir,
        staged_mkv=staged_mkv,
        folder_items=folder_items,
    )
