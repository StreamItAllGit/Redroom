# @module: redroom.features.ai.folder_cli
# @purpose: Standalone `agy` CLI holistic folder topology solver with IPC forensic sandbox bridge.
# @depends-on: json, re, sys, collections.abc, pathlib, redroom.features.ai.text_utils
# @exports: solve_folder_via_cli
"""Standalone `agy` CLI holistic folder solver with sandboxed forensic tool execution."""

import json
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.core.forensic_sandbox import ForensicSandboxSession
from redroom.features.ai.text_utils import clean_ai_episode_title, extract_json_object


def _build_cli_folder_dossier(
    bridge: Any,
    folder_items_payload: list[dict[str, Any]],
    cli_tool_map: dict[str, Callable[..., str]],
    cli_sandbox: ForensicSandboxSession,
    unleashed_tier4: bool,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Builds the per-file folder dossier and stages untruncated chapter dumps in sandbox context."""
    cli_dossier: list[dict[str, Any]] = []
    cli_non_anchors: list[str] = []
    for fi in folder_items_payload:
        k_fi = str(fi.get("key") or fi.get("filename") or "")
        is_anc = bool(fi.get("is_verified"))
        if k_fi and not is_anc:
            cli_non_anchors.append(k_fi)
        row_d: dict[str, Any] = {
            "key": k_fi,
            "filename": fi.get("filename"),
            "is_verified_anchor": is_anc,
            "is_promoted_anchor": bool(fi.get("is_promoted_anchor", False)),
            "claimed_match": fi.get("claimed_match") or "",
            "season_number": fi.get("season_number"),
            "episode_number": fi.get("episode_number"),
            "probed_runtime_min": round(float(fi.get("runtime_seconds") or 0.0) / 60.0, 2),
            "opening_line": str(fi.get("opening_line") or "")[:320],
            "middle_line": str(fi.get("middle_line") or "")[:220],
            "closing_line": str(fi.get("closing_line") or "")[:280],
        }
        sp_fi = fi.get("source_path")
        if not is_anc and sp_fi and Path(sp_fi).exists():
            fn_only = str(fi.get("filename") or Path(sp_fi).name)
            if "inspect_container_and_chapters" in cli_tool_map:
                full_ch_fi = cli_tool_map["inspect_container_and_chapters"](target_file=fn_only)
                safe_ch_fn = re.sub(r"[^A-Za-z0-9_.-]+", "_", fn_only)
                cli_sandbox.write_context_file(f"CHAPTERS_{safe_ch_fn}.json", full_ch_fi)
                row_d["container_and_chapters"] = full_ch_fi[:10000]
            if unleashed_tier4 and "inspect_makemkv_and_disc_forensics" in cli_tool_map:
                row_d["makemkv_forensics"] = cli_tool_map["inspect_makemkv_and_disc_forensics"](target_file=fn_only)[
                    :4000
                ]
            if (
                not row_d["opening_line"]
                and bool(getattr(bridge.config, "enable_asr_fallback", False))
                and "transcribe_audio_window" in cli_tool_map
            ):
                row_d["opening_audio_asr"] = cli_tool_map["transcribe_audio_window"](
                    start_seconds=0.0,
                    duration_seconds=60.0,
                    target_file=fn_only,
                )[:1600]
        cli_dossier.append(row_d)
    return cli_dossier, cli_non_anchors


def _build_cli_folder_brief(
    cli_sandbox: ForensicSandboxSession,
    folder_bridge: Any,
    cli_dossier: list[dict[str, Any]],
    cands: list[dict[str, Any]],
    *,
    py_cli_f: Path,
    runner_cli_f: Path,
    target_conf: float,
    unleashed_tier4: bool,
) -> dict[str, Any]:
    """Constructs the JSON brief written to `FOLDER_DOSSIER.json` for CLI folder solving."""
    return {
        "task": "holistic_folder_topology_solve",
        "tier": 4 if unleashed_tier4 else 3,
        "target_confidence": round(target_conf, 2),
        "context_dir": str(cli_sandbox.context_dir),
        "cli_tool_runner_command": f'"{py_cli_f}" "{runner_cli_f}"',
        "available_cli_tools": [s["name"] for s in folder_bridge.tool_schemas],
        "files": cli_dossier,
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


def _build_cli_folder_prompt(
    cli_folder_brief: dict[str, Any],
    folder_bridge: Any,
    cli_sandbox: ForensicSandboxSession,
    *,
    py_cli_f: Path,
    runner_cli_f: Path,
    target_conf: float,
) -> str:
    """Formats the holistic folder topology prompt with CLI tool invocation examples."""
    pct_goal = round(target_conf * 100)
    return (
        "Solve the holistic folder topology for all non-anchor files "
        f"(`is_verified_anchor=false`) to >= {pct_goal}% certainty.\n"
        f"LIVE CLI TOOL EXECUTION ({len(folder_bridge.tool_schemas)} Tools Available): Invoke "
        "any investigative tool via:\n"
        f'  "{py_cli_f}" "{runner_cli_f}" --list\n'
        f'  "{py_cli_f}" "{runner_cli_f}" <tool_name> --target_file "<filename.mkv>" --<param> <value>\n'
        f"Full untruncated chapter files (`CHAPTERS_*.json`) and `FOLDER_DOSSIER.json` are saved in "
        f"'{cli_sandbox.context_dir}'.\n"
        "Use verified/promoted anchors (`is_verified_anchor=true`) to deduce disc offsets, missing episode gaps "
        "(e.g. missing C1/E01 inside a B1 Play-All!), cross-file split episode parts (`resolution_type="
        "'part_continuation'` with `part_number=1, 2, 3...`), Play-All chapter compilations (`resolution_type="
        '\'split_segments\'` with `segments=[{"start_timestamp": "HH:MM:SS.mmm", "end_timestamp": '
        '"HH:MM:SS.mmm", "start_sec": 0.0, "end_sec": 1574.5, "matched_id": "...", "season_number": 1, '
        '"episode_number": 1, "part_number": null, "title": "..."}]`), and DVD/Blu-ray bonus featurettes '
        "(`resolution_type='extra_featurette'` with `matched_id='EXTRA:Featurette'`, `extra_category`, and "
        "descriptive `title`).\n"
        "Output ONLY strictly valid JSON (no markdown fences) formatted as: "
        '{"resolutions": [{"key": "...", "matched_id": "...", "resolution_type": "single", "title": "...", '
        '"show_title": "...", "tmdb_id": 0, "tvdb_id": null, "season_number": 1, "episode_number": 1, '
        '"episode_end_number": null, "part_number": null, "extra_category": null, "segments": [], '
        '"confidence": 0.99, "reasoning": "..."}]}.\n'
        f"Folder Brief: {json.dumps(cli_folder_brief)}"
    )


def _parse_and_enrich_cli_resolutions(
    bridge: Any,
    raw_stdout: str,
    cli_pool: dict[str, dict[str, Any]],
    cands: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Parses CLI JSON output and enriches folder items and child split segments against `cli_pool`."""
    parsed_cli = extract_json_object(raw_stdout)
    raw_entries: list[dict[str, Any]] = []
    if isinstance(parsed_cli, dict):
        if isinstance(parsed_cli.get("resolutions"), list):
            raw_entries = [x for x in parsed_cli["resolutions"] if isinstance(x, dict)]
        else:
            for k_map, v_map in parsed_cli.items():
                if isinstance(v_map, dict) and "matched_id" in v_map:
                    entry_copy = dict(v_map)
                    entry_copy.setdefault("key", k_map)
                    raw_entries.append(entry_copy)
    cli_merged: dict[str, dict[str, Any]] = {}
    for ed in raw_entries:
        k_ed = str(ed.get("key") or ed.get("filename") or "").strip()
        if not k_ed:
            continue
        mc = bridge._lookup_candidate_in_pool(
            cli_pool,
            cands,
            str(ed.get("matched_id") or ""),
            tmdb_id=ed.get("tmdb_id"),
            season_num=ed.get("season_number"),
            episode_num=ed.get("episode_number"),
        )
        enr = bridge._enrich_from_candidate(dict(ed), mc)
        if isinstance(enr.get("segments"), list):
            norm_s: list[dict[str, Any]] = []
            seg_show_hint = str(enr.get("show_title") or "").strip()
            for seg in enr["segments"]:
                if isinstance(seg, dict):
                    sd_c = bridge._normalize_segment_timestamps_dict(dict(seg))
                    sc = bridge._lookup_candidate_in_pool(
                        cli_pool,
                        cands,
                        str(sd_c.get("matched_id") or ""),
                        tmdb_id=enr.get("tmdb_id"),
                        season_num=sd_c.get("season_number") or enr.get("season_number"),
                        episode_num=sd_c.get("episode_number"),
                    )
                    if not sd_c.get("extra_category"):
                        sd_c["title"] = clean_ai_episode_title(
                            str(sd_c.get("title") or ""),
                            str((sc or {}).get("show_title") or seg_show_hint),
                        )
                    if sc:
                        if not sd_c.get("title"):
                            sd_c["title"] = sc.get("title") or sc.get("name", "")
                        if sd_c.get("season_number") is None:
                            sd_c["season_number"] = sc.get("season_number")
                        if sd_c.get("episode_number") is None:
                            sd_c["episode_number"] = sc.get("episode_number")
                    norm_s.append(sd_c)
            enr["segments"] = norm_s
        cli_merged[k_ed] = enr
    return cli_merged


def solve_folder_via_cli(
    bridge: Any,
    folder_items_payload: list[dict[str, Any]],
    cands: list[dict[str, Any]],
    *,
    api_key: str,
    tmdb_client: Any | None,
    progress_callback: Callable[[str, float], None] | None,
    target_conf: float,
    unleashed_tier4: bool,
) -> dict[str, Any] | None:
    """Executes holistic folder topology solving through standalone `agy` CLI; returns None if fallback needed."""
    tier_tag = "Tier 4 Uncapped" if unleashed_tier4 else "Tier 3"
    cli_pool: dict[str, dict[str, Any]] = {}
    for c in cands:
        bridge._register_candidate_in_pool(cli_pool, c)

    anchor_src_cli: Path | None = None
    for fi in folder_items_payload:
        sp_s = fi.get("source_path")
        if sp_s and Path(sp_s).exists():
            anchor_src_cli = Path(sp_s)
            break

    cli_sandbox: ForensicSandboxSession = bridge._create_tier4_forensic_sandbox(
        source_path=anchor_src_cli,
        folder_items=folder_items_payload,
        brief_snapshot={"task": "holistic_folder_topology_solve", "file_count": len(folder_items_payload)},
        api_key=api_key,
        sandbox_mode="tier4_full" if unleashed_tier4 else "tier3_readonly",
    )
    try:
        cli_tools = bridge._build_investigative_tools(
            srt_entries=[],
            source_path=anchor_src_cli,
            tmdb_client=tmdb_client,
            discovered_pool=cli_pool,
            include_extended_tools=True,
            include_tier4_forensics=True,
            folder_items=folder_items_payload,
            api_key=api_key,
            forensic_sandbox=cli_sandbox if unleashed_tier4 else None,
            vision_artifact_dir=cli_sandbox.out_dir,
        )
        folder_bridge = cli_sandbox.attach_cli_tool_bridge(cli_tools, tier=4 if unleashed_tier4 else 3)
        cli_tool_map = {fn.__name__: fn for fn in cli_tools}
        cli_dossier, cli_non_anchors = _build_cli_folder_dossier(
            bridge, folder_items_payload, cli_tool_map, cli_sandbox, unleashed_tier4
        )
        py_cli_f = bridge.config.resolve_forensic_tool_binary("python") or Path(sys.executable)
        runner_cli_f = cli_sandbox.context_dir / "run_forensic_tool.py"
        cli_folder_brief = _build_cli_folder_brief(
            cli_sandbox,
            folder_bridge,
            cli_dossier,
            cands,
            py_cli_f=py_cli_f,
            runner_cli_f=runner_cli_f,
            target_conf=target_conf,
            unleashed_tier4=unleashed_tier4,
        )
        cli_sandbox.write_context_file("FOLDER_DOSSIER.json", json.dumps(cli_folder_brief, indent=2))
        bridge.log(
            f"🧠 [Folder Solver • {tier_tag} CLI] Solving {len(cli_non_anchors)} target file(s) "
            f"with {len(cli_dossier) - len(cli_non_anchors)} verified/promoted anchor(s) via standalone "
            f"Antigravity CLI ({len(folder_bridge.tool_schemas)} live tools attached)..."
        )
        cli_prompt = _build_cli_folder_prompt(
            cli_folder_brief,
            folder_bridge,
            cli_sandbox,
            py_cli_f=py_cli_f,
            runner_cli_f=runner_cli_f,
            target_conf=target_conf,
        )

        def _folder_cli_hb(elapsed: float) -> None:
            if progress_callback and callable(progress_callback):
                progress_callback(
                    f"🧠 [Folder Solver • {tier_tag} CLI] Reasoning ({int(elapsed)}s elapsed)...",
                    min(94.0, 20.0 + elapsed * 0.25),
                )

        res_cli = bridge._invoke_agy_cli(
            cli_prompt,
            tier_label=f"Folder Solver • {tier_tag} CLI",
            timeout=None if unleashed_tier4 else 300.0,
            cwd=cli_sandbox.work_dir,
            add_dirs=[cli_sandbox.sandbox_root],
            heartbeat_callback=_folder_cli_hb,
            enable_agent_tools=True,
            ipc_bridge=folder_bridge,
        )
        if res_cli.returncode == 0 and (res_cli.stdout or "").strip():
            cli_merged = _parse_and_enrich_cli_resolutions(bridge, res_cli.stdout, cli_pool, cands)
            if cli_merged:
                return {
                    "resolutions": cli_merged,
                    "tokens_used": 0,
                    "tier_used": 4 if unleashed_tier4 else 3,
                    "backend": "antigravity_cli",
                }
    except Exception as cli_exc:
        bridge.log(f"[Warning] Antigravity CLI Folder Solver failed ({cli_exc}); falling back to deterministic solver.")
    finally:
        cli_sandbox.cleanup()
    return None
