# @module: redroom.features.ai.consult_t4
# @purpose: Tier 4 uncapped sandboxed deep forensics loop across SDK, CLI IPC, and offline fallback.
# @depends-on: json, sys, pathlib, redroom.features.ai.consult_eval, redroom.features.ai.text_utils
# @exports: run_tier4
"""Tier 4 uncapped sandboxed deep forensics loop (SDK, CLI IPC loop, and offline fallback)."""

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.features.ai.consult_eval import ConsultState
from redroom.features.ai.text_utils import extract_json_object


def _prior_hyp(best: dict[str, Any] | None, *, include_res_type: bool = False) -> dict[str, Any] | None:
    """Extracts a compact prior hypothesis dict from `state.best_result`."""
    if not best:
        return None
    out: dict[str, Any] = {
        "matched_id": best.get("matched_id"),
        "confidence": best.get("confidence"),
        "reasoning": best.get("reasoning"),
    }
    if include_res_type:
        out["resolution_type"] = best.get("resolution_type")
    return out


def _run_tier4_sdk(
    state: ConsultState, t4_sandbox: Any, t4_tools: list[Callable[..., str]], t4_telemetry: dict
) -> bool:
    """Runs uncapped Tier 4 investigation via Antigravity SDK."""
    bridge = state.bridge
    try:
        cur_best_pct = round(float((state.best_result or {}).get("confidence", 0.0) or 0.0) * 100)
        bridge.log(
            f"  [AI Escalation] Prior tiers at {cur_best_pct}% (< {round(state.target_conf * 100)}% target); "
            "unleashing Tier 4 (Uncapped Sandboxed Deep Forensics — 20 tools + isolated sandbox + pathed toolchain + "
            f"subagents + web, working until >= {round(state.target_conf * 100)}% certainty)..."
        )
        state.report_tier(
            f"🔬 [Step 3/5 • AI Tier 4/{state.tier_denom} (Uncapped Sandboxed Forensics)] Isolated sandbox + "
            "pathed media toolchain probing...",
            7.0,
        )
        sdk_t4 = bridge._consult_via_sdk_tier(
            state.brief,
            state.api_key,
            tier=4,
            target_confidence=state.target_conf,
            custom_tools=t4_tools,
            allowed_workspaces=[str(t4_sandbox.sandbox_root)],
            prior_hypothesis=_prior_hyp(state.best_result),
            tool_telemetry=t4_telemetry,
            progress_callback=state.progress_callback,
            discovered_pool=state.discovered_pool,
            forensic_sandbox=t4_sandbox,
        )
        if isinstance(sdk_t4, dict):
            state.cumulative_tokens += int(sdk_t4.get("tokens_used", 0) or 0)
            passes_n = int(sdk_t4.get("tier4_passes", 1) or 1)
            lbl_t4 = (
                f"Antigravity Tier 4 Uncapped Forensics ({passes_n} passes)"
                if passes_n > 1
                else "Antigravity Tier 4 Uncapped Forensics"
            )
            t4_eval = state.evaluate_candidate_hit(sdk_t4, 4, lbl_t4)
            state.record_best(t4_eval)
            if state.meets_target(state.best_result):
                return True
    except ImportError as exc:
        bridge.log(f"[Debug] Antigravity Tier 4 SDK unavailable ({exc})")
    except Exception as e:
        bridge.log(f"[Warning] Antigravity Tier 4 Uncapped Forensics failed: {e}")
    return False


def _prepare_tier4_cli_brief(
    state: ConsultState,
    t4_sandbox: Any,
    t4_bridge: Any,
    t4_tools: list[Callable[..., str]],
    srt_entries: list[tuple[str, str]],
    source_path: Path | None,
    staged_mkv: Path | None,
    folder_items: list[dict[str, Any]] | None,
) -> tuple[dict[str, Any], str, list[str]]:
    """Collects Tier 4 sandboxed context dumps and returns `(t4_brief, cli_runner_cmd, all_t4_names)`."""
    bridge = state.bridge
    forensic_map = {fn.__name__: fn for fn in t4_tools}
    has_live_media4 = bool((source_path and Path(source_path).exists()) or (staged_mkv and Path(staged_mkv).exists()))
    t4_item: dict[str, Any] = dict(state.brief.get("item", {}) or {})
    for tool_name, ctx_file, brief_key, cond in (
        ("inspect_container_and_chapters", "CONTAINER_CHAPTERS.json", "container_and_chapters", has_live_media4),
        (
            "inspect_disc_folder_topology",
            "DISC_FOLDER_TOPOLOGY.json",
            "disc_folder_topology",
            has_live_media4 or bool(folder_items),
        ),
        ("inspect_makemkv_and_disc_forensics", "MAKEMKV_FORENSICS.json", "makemkv_and_disc_forensics", has_live_media4),
    ):
        if cond and tool_name in forensic_map:
            dump = forensic_map[tool_name]()
            t4_sandbox.write_context_file(ctx_file, dump)
            t4_item[brief_key] = dump[:14000]
    emb_sub = ""
    if not srt_entries and has_live_media4 and "ocr_embedded_subtitle_stream" in forensic_map:
        emb_sub = forensic_map["ocr_embedded_subtitle_stream"](-1, 0.0, 900.0, "")[:4000]
        if emb_sub:
            t4_item["embedded_subtitle_forensics"] = emb_sub
    if (
        not srt_entries
        and has_live_media4
        and (not emb_sub or emb_sub.startswith(("No ", "Embedded ", "Target ")))
        and bool(getattr(bridge.config, "enable_asr_fallback", False))
        and "transcribe_audio_window" in forensic_map
    ):
        asr_txt = forensic_map["transcribe_audio_window"](0.0, 90.0)[:2500]
        if asr_txt:
            t4_item["opening_audio_asr"] = asr_txt
    py_cli4 = bridge.config.resolve_forensic_tool_binary("python") or Path(sys.executable)
    runner_cli4 = t4_sandbox.context_dir / "run_forensic_tool.py"
    cli_runner = f'"{py_cli4}" "{runner_cli4}"'
    all_t4_names = [s["name"] for s in t4_bridge.tool_schemas]
    t4_item.update(
        {
            "forensic_sandbox_root": str(t4_sandbox.sandbox_root),
            "forensic_context_dir": str(t4_sandbox.context_dir),
            "forensic_work_dir": str(t4_sandbox.work_dir),
            "forensic_out_dir": str(t4_sandbox.out_dir),
            "cli_tool_runner_command": cli_runner,
            "available_tier4_tools": all_t4_names,
            "pathed_forensic_tools": [
                {"id": r["id"], "path": r["resolved_path"]}
                for r in bridge.config.get_forensic_tool_registry()
                if r.get("ok")
            ],
        }
    )
    prior_h = _prior_hyp(state.best_result, include_res_type=True)
    if prior_h is not None:
        t4_item["prior_hypothesis"] = prior_h
    t4_brief = dict(state.brief)
    t4_brief["item"] = t4_item
    return t4_brief, cli_runner, all_t4_names


def _build_tier4_cli_instructions(state: ConsultState, t4_sandbox: Any, cli_runner: str) -> str:
    """Builds base forensic CLI tool & topology instructions for uncapped Tier 4 passes."""
    return (
        "Perform exhaustive Tier 4 uncapped forensic identification inside isolated sandbox "
        f"'{t4_sandbox.sandbox_root}' until reaching >= {round(state.target_conf * 100)}% certainty.\n"
        "LIVE CLI TOOL & SANDBOX EXECUTION (All 20 Tier 4 Tools Available): Run tools anytime via:\n"
        f"  {cli_runner} --list\n"
        f"  {cli_runner} <tool_name> --<param> <value>\n"
        "Key forensic calls:\n"
        f"  {cli_runner} transcribe_audio_window --start_seconds <sec> --duration_seconds 60\n"
        f'  {cli_runner} extract_video_frames_for_vision --timestamps_csv "15,1575,3140"\n'
        f"  {cli_runner} generate_visual_contact_sheet --start_sec 0 --end_sec 7800\n"
        f"  {cli_runner} ocr_embedded_subtitle_stream --start_seconds 0 --duration_seconds 900\n"
        f"  {cli_runner} run_registered_media_tool --tool_name ffprobe "
        '--args_json "["-v","error","-show_chapters","@TARGET_MKV"]"\n'
        f"  {cli_runner} sandbox_run_python_script --script_path_or_code "
        '"import json, pathlib; ..."\n'
        "Untruncated JSON evidence files (`CONTAINER_CHAPTERS.json`, `DISC_FOLDER_TOPOLOGY.json`, "
        "`MAKEMKV_FORENSICS.json`, `FOLDER_MANIFEST.json`, `AVAILABLE_CLI_TOOLS.json`) are ready inside "
        f"'{t4_sandbox.context_dir}'. Confine ALL scratch writes/edits/deletions strictly inside "
        f"'{t4_sandbox.sandbox_root}'.\nTOPOLOGY RULES:\n"
        "- Support single episodes ('single'), multi-episode files ('multi_episode'), cross-file parts "
        "('part_continuation'), Play-All chapter compilations ('split_segments' with EVERY segment providing "
        'exact boundaries: segments=[{"start_timestamp": "HH:MM:SS.mmm", "end_timestamp": "HH:MM:SS.mmm", '
        '"start_sec": 0.0, "end_sec": 1574.5, "matched_id": "...", "season_number": 1, "episode_number": 1, '
        '"title": "..."}] where 0 <= start_sec < end_sec and all spans are distinct!), and DVD/Blu-ray bonus '
        "featurettes/trailers/interviews ('extra_featurette' with matched_id='EXTRA:Featurette', "
        "extra_category, and descriptive title).\n"
        "- Only set `exhausted_all_evidence=true` if every relevant audio, visual, subtitle, chapter, and TMDB "
        "avenue has genuinely been probed and the track remains unidentifiable.\n"
        "Output ONLY strictly valid JSON (no markdown fences) as your final answer with keys: matched_id, "
        "resolution_type, tmdb_id, tvdb_id, show_title, season_number, episode_number, episode_end_number, "
        "extra_category, segments, title, confidence (0.0-1.0), reasoning, exhausted_all_evidence.\n"
    )


def _build_tier4_escalation_prompt(
    state: ConsultState,
    base_inst: str,
    t4_brief: dict[str, Any],
    p4: dict[str, Any] | None,
    t4_cli: dict[str, Any] | None,
    t4_bridge: Any,
    all_t4_names: list[str],
    pass_num: int,
) -> str:
    """Formats the next Tier 4 escalation prompt with unused-tool hints and split validation feedback."""
    unused_tools = [n for n in all_t4_names if n not in t4_bridge.used_tools]
    cli_runner = str(t4_brief["item"]["cli_tool_runner_command"])
    invalid_split_hint = ""
    if isinstance(p4, dict) and str(p4.get("resolution_type") or "").lower() == "split_segments":
        invalid_split_hint = (
            " CRITICAL: Your previous `split_segments` response failed timestamp validation — EVERY segment "
            "MUST include valid, distinct `start_timestamp` ('HH:MM:SS.mmm'), `end_timestamp` "
            "('HH:MM:SS.mmm'), `start_sec`, and `end_sec` with `0 <= start_sec < end_sec` derived from "
            "`CONTAINER_CHAPTERS.json` or dialogue/frame boundaries!"
        )
    return (
        f"{base_inst}\n"
        f"PASS #{pass_num + 1} ESCALATION DIRECTIVE: Pass #{pass_num} did not yet satisfy the >= "
        f"{round(state.target_conf * 100)}% valid resolution gate (current best: "
        f"{json.dumps(t4_cli or state.best_result or {})}).{invalid_split_hint}\n"
        f"Tools already called via `run_forensic_tool.py`: {sorted(t4_bridge.used_tools)}.\n"
        f"Unused Tier 4 tools still available: {unused_tools}.\n"
        f"You MUST actively execute `{cli_runner} <tool_name> ...` to gather new "
        f"audio/visual/chapter/TMDB evidence before emitting your next JSON answer!\nBrief: "
        f"{json.dumps(t4_brief)}"
    )


def _run_tier4_cli(
    state: ConsultState,
    t4_sandbox: Any,
    t4_tools: list[Callable[..., str]],
    srt_entries: list[tuple[str, str]],
    source_path: Path | None,
    staged_mkv: Path | None,
    folder_items: list[dict[str, Any]] | None,
) -> bool:
    """Runs uncapped Tier 4 iterative investigation via standalone `agy` CLI + sandbox IPC bridge."""
    bridge = state.bridge
    try:
        cur_best_pct = round(float((state.best_result or {}).get("confidence", 0.0) or 0.0) * 100)
        bridge.log(
            f"  [AI Escalation] Prior tiers at {cur_best_pct}% (< {round(state.target_conf * 100)}% target); "
            f"unleashing Tier 4 (Uncapped Sandboxed CLI Forensics — 20 live tools in {t4_sandbox.sandbox_root.name})..."
        )
        state.report_tier(
            f"🔬 [Step 3/5 • AI Tier 4/{state.tier_denom} (Uncapped CLI Forensics)] Deep Antigravity CLI "
            "forensic pass...",
            7.0,
        )
        t4_bridge = t4_sandbox.attach_cli_tool_bridge(t4_tools, tier=4)
        t4_brief, cli_runner, all_t4_names = _prepare_tier4_cli_brief(
            state, t4_sandbox, t4_bridge, t4_tools, srt_entries, source_path, staged_mkv, folder_items
        )
        base_t4_instructions = _build_tier4_cli_instructions(state, t4_sandbox, cli_runner)
        pass_num = 0
        stagnant_zero_tool_passes = 0
        cur_t4_prompt = f"{base_t4_instructions}Brief: {json.dumps(t4_brief)}"

        while not state.meets_target(state.best_result):
            if getattr(bridge.config, "abort_subprocesses", False):
                break
            pass_num += 1
            prev_bridge_calls = t4_bridge.call_count

            def _t4_hb(elapsed: float, _p: int = pass_num) -> None:
                state.report_tier(
                    f"🔬 [Step 3/5 • AI Tier 4/{state.tier_denom}] Uncapped CLI forensics pass #{_p} "
                    f"({int(elapsed)}s elapsed)...",
                    min(18.0, 7.0 + elapsed * 0.04),
                )

            res4 = bridge._invoke_agy_cli(
                cur_t4_prompt,
                tier_label=f"AI Tier 4/{state.tier_denom} Uncapped CLI (Pass #{pass_num})",
                timeout=None,
                cwd=t4_sandbox.work_dir,
                add_dirs=[t4_sandbox.sandbox_root],
                heartbeat_callback=_t4_hb,
                enable_agent_tools=True,
                ipc_bridge=t4_bridge,
            )
            new_cli_calls = max(0, t4_bridge.call_count - prev_bridge_calls)
            if res4.returncode != 0 or not (res4.stdout or "").strip():
                break

            p4 = extract_json_object(res4.stdout)
            lbl_cli4 = (
                f"Antigravity Tier 4 Uncapped CLI Forensics ({pass_num} passes)"
                if pass_num > 1
                else "Antigravity Tier 4 Uncapped CLI Forensics"
            )
            t4_cli = state.evaluate_candidate_hit(p4, 4, lbl_cli4)
            state.record_best(t4_cli)
            if t4_cli:
                bridge.log(
                    f"  [AI Tier 4/{state.tier_denom} Result • Pass #{pass_num}] "
                    f"matched_id={t4_cli.get('matched_id')} | "
                    f"type={t4_cli.get('resolution_type', 'single')} | "
                    f"conf={round(float(t4_cli.get('confidence', 0.0) or 0.0) * 100)}% | "
                    f"new_tool_calls={new_cli_calls} (total={t4_bridge.call_count}) | "
                    f"title='{t4_cli.get('title', '')}'"
                )
            if state.meets_target(state.best_result):
                return True

            exhausted_flag = bool(isinstance(p4, dict) and p4.get("exhausted_all_evidence"))
            stagnant_zero_tool_passes = (stagnant_zero_tool_passes + 1) if new_cli_calls == 0 else 0
            if (exhausted_flag and t4_bridge.call_count >= 2 and new_cli_calls == 0) or stagnant_zero_tool_passes >= 2:
                break

            best_pct_now = round(float((state.best_result or {}).get("confidence", 0.0) or 0.0) * 100)
            bridge.log(
                f"  🔁 [AI Tier 4/{state.tier_denom} Loop] Pass #{pass_num} at {best_pct_now}% (< "
                f"{round(state.target_conf * 100)}% target); launching Pass #{pass_num + 1} with deeper tool probing..."
            )
            p4_dict = p4 if isinstance(p4, dict) else None
            cur_t4_prompt = _build_tier4_escalation_prompt(
                state, base_t4_instructions, t4_brief, p4_dict, t4_cli, t4_bridge, all_t4_names, pass_num
            )
    except Exception as e:
        bridge.log(f"[Warning] Antigravity Tier 4 CLI failed: {e}")
    return False


def _run_tier4_offline(
    state: ConsultState, t4_tools: list[Callable[..., str]], srt_entries: list[tuple[str, str]]
) -> None:
    """Runs offline embedded-subtitle OCR & container forensic fallback when no live SDK/CLI is available."""
    bridge = state.bridge
    try:
        forensic_map = {fn.__name__: fn for fn in t4_tools}
        extra_frags: list[str] = []
        if not srt_entries and "ocr_embedded_subtitle_stream" in forensic_map:
            emb_txt = forensic_map["ocr_embedded_subtitle_stream"](-1, 0.0, 1800.0, "")
            if emb_txt and not emb_txt.startswith(("No ", "Embedded ", "Target ")):
                extra_frags.append(emb_txt)
        if extra_frags and (state.candidates or state.discovered_pool):
            pool_list = list(
                {
                    str(c.get("id")): c
                    for c in (state.candidates + list(state.discovered_pool.values()))
                    if c.get("id")
                }.values()
            )
            b4_cand, b4_score, _, _ = bridge._score_candidate_pool_deterministic(
                candidates=pool_list,
                dialogue_fragments=extra_frags,
                probed_runtime=state.probed_rt,
                filename=state.fname,
                disc_tag=state.item_meta.get("disc_tag"),
            )
            if b4_cand is not None:
                f4_conf = min(0.99, max(0.91, 0.90 + (min(1.0, max(0.0, b4_score)) * 0.095)))
                t4_off = state.evaluate_candidate_hit(
                    {
                        "matched_id": b4_cand.get("id", "Unknown"),
                        "resolution_type": "single",
                        "title": b4_cand.get("title") or b4_cand.get("name", ""),
                        "tmdb_id": b4_cand.get("tmdb_id"),
                        "tvdb_id": b4_cand.get("tvdb_id"),
                        "show_title": b4_cand.get("show_title"),
                        "season_number": b4_cand.get("season_number"),
                        "episode_number": b4_cand.get("episode_number"),
                        "confidence": round(f4_conf, 3),
                        "reasoning": f"Tier 4 embedded-subtitle stream forensics matched {b4_cand.get('id')}.",
                    },
                    4,
                    "Tier 4 Embedded Stream Forensics",
                )
                state.record_best(t4_off)
    except Exception as exc:
        bridge.log(f"[Warning] Tier 4 embedded-subtitle stream forensics failed: {exc}")


def run_tier4(
    state: ConsultState,
    *,
    srt_entries: list[tuple[str, str]],
    srt_files: list[Path],
    source_path: Path | None,
    staged_dir: Path | None,
    staged_mkv: Path | None,
    folder_items: list[dict[str, Any]] | None,
) -> bool:
    """Sets up Tier 4 isolated sandbox and executes SDK, CLI, or offline forensic investigation."""
    bridge = state.bridge
    t4_sandbox = bridge._create_tier4_forensic_sandbox(
        source_path=source_path,
        staged_mkv=staged_mkv,
        srt_files=srt_files,
        folder_items=folder_items,
        brief_snapshot=state.brief,
        api_key=state.api_key,
    )
    try:
        t4_telemetry: dict[str, Any] = {"used_tools": set(), "total_calls": 0}
        t4_tools = bridge._build_investigative_tools(
            srt_entries=srt_entries,
            source_path=source_path,
            tmdb_client=state.tmdb_client,
            discovered_pool=state.discovered_pool,
            include_extended_tools=True,
            include_tier4_forensics=True,
            tool_telemetry=t4_telemetry,
            srt_files=srt_files,
            staged_dir=staged_dir,
            staged_mkv=staged_mkv,
            folder_items=folder_items,
            api_key=state.api_key,
            forensic_sandbox=t4_sandbox,
        )
        if state.has_sdk_live:
            return _run_tier4_sdk(state, t4_sandbox, t4_tools, t4_telemetry)
        if state.has_cli_live:
            return _run_tier4_cli(state, t4_sandbox, t4_tools, srt_entries, source_path, staged_mkv, folder_items)
        _run_tier4_offline(state, t4_tools, srt_entries)
        return state.meets_target(state.best_result)
    finally:
        t4_sandbox.cleanup()
