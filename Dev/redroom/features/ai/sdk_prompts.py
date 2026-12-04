# @module: redroom.features.ai.sdk_prompts
# @purpose: Tier 1-4 Antigravity SDK system instructions, tool policies, budgets, and sandbox profiles.
# @depends-on: dataclasses, json, collections.abc, forensic_sandbox
# @exports: TierSdkProfile, build_tier_sdk_profile
"""Tier 1-4 system instructions, built-in capability gates, policies, and budgets for Antigravity SDK."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from redroom.core.forensic_sandbox import ForensicSandboxSession


@dataclass
class TierSdkProfile:
    """Configured SDK prompt, tool policy, budget, and workspace settings for a specific tier."""

    sys_inst: str
    user_prompt: str
    enabled_builtins: list[Any]
    tools_list: list[Callable[..., str]]
    policies_list: list[Any]
    budget: Any | None
    compaction: Any | None
    enable_subagents: bool
    max_sub_depth: int
    workspaces_arg: list[str] | None
    hooks_list: list[Any]
    app_data_dir_arg: str | None
    save_dir_arg: str | None
    timeout_sec: float | None


def _build_research_builtins_and_policies(
    agy: Any,
    policy: Any,
    tools_list: list[Callable[..., str]],
    *,
    allow_sandbox_edits: bool,
    deny_run_command: bool,
) -> tuple[list[Any], list[Any]]:
    """Constructs enabled built-ins and policies shared across Tier 3 and Tier 4 research profiles."""
    subagent_builtin = getattr(agy.types.BuiltinTools, "INVOKE_SUBAGENT", None) or getattr(
        agy.types.BuiltinTools, "START_SUBAGENT", None
    )
    search_dir_builtin = getattr(agy.types.BuiltinTools, "SEARCH_DIR", None)
    create_file_builtin = getattr(agy.types.BuiltinTools, "CREATE_FILE", None)
    edit_file_builtin = getattr(agy.types.BuiltinTools, "EDIT_FILE", None)
    enabled_builtins = [
        agy.types.BuiltinTools.FINISH,
        agy.types.BuiltinTools.SEARCH_WEB,
        agy.types.BuiltinTools.READ_URL_CONTENT,
        agy.types.BuiltinTools.VIEW_FILE,
        agy.types.BuiltinTools.LIST_DIR,
        agy.types.BuiltinTools.FIND_FILE,
    ]
    if search_dir_builtin is not None:
        enabled_builtins.append(search_dir_builtin)
    if subagent_builtin is not None:
        enabled_builtins.append(subagent_builtin)
    if allow_sandbox_edits:
        if create_file_builtin is not None:
            enabled_builtins.append(create_file_builtin)
        if edit_file_builtin is not None:
            enabled_builtins.append(edit_file_builtin)

    policies_list = [policy.deny_all()]
    if deny_run_command:
        policies_list.append(policy.deny("run_command"))
    policies_list.extend(
        [
            policy.allow("finish"),
            policy.allow("search_web"),
            policy.allow("read_url_content"),
            policy.allow("view_file"),
            policy.allow("list_directory"),
            policy.allow("find_file"),
            *([policy.allow(search_dir_builtin.value)] if search_dir_builtin is not None else []),
            *([policy.allow(subagent_builtin.value)] if subagent_builtin is not None else []),
            *([policy.allow("create_file"), policy.allow("edit_file")] if allow_sandbox_edits else []),
            *[policy.allow(fn.__name__) for fn in tools_list],
        ]
    )
    return enabled_builtins, policies_list


def _build_tier1_profile(agy: Any, policy: Any, prompt_json: str, pct_str: str) -> TierSdkProfile:
    """Builds the frugal Tier 1 micro-brief SDK profile."""
    sys_inst = (
        "You are an expert media librarian performing Tier 1 frugal micro-brief disambiguation. "
        "Compare probed_runtime_min, dialogue_fragments (including on-screen/spoken episode title cards), "
        "and disc/track filename cues against each candidate. Never force a match when probed_runtime_min "
        "severely contradicts expected_min (e.g. a multi-episode compilation, irregular split, or short "
        "bonus featurette) "
        "or when evidence is ambiguous; return honest confidence (0.0-1.0) and matched_id='Unknown' if "
        "<= 0.45 so Tier 2/3 can inspect deeply."
    )
    return TierSdkProfile(
        sys_inst=sys_inst,
        user_prompt=f"Disambiguate this media rip brief (target certainty {pct_str}):\n{prompt_json}",
        enabled_builtins=[agy.types.BuiltinTools.FINISH],
        tools_list=[],
        policies_list=[policy.deny_all(), policy.allow("finish")],
        budget=agy.types.BudgetConfig(max_model_calls=2, max_tool_calls=1, max_total_tokens=4_000),
        compaction=None,
        enable_subagents=False,
        max_sub_depth=0,
        workspaces_arg=None,
        hooks_list=[],
        app_data_dir_arg=None,
        save_dir_arg=None,
        timeout_sec=40.0,
    )


def _build_tier2_profile(
    agy: Any,
    policy: Any,
    prompt_json: str,
    pct_str: str,
    custom_tools: list[Callable[..., str]] | None,
    allowed_workspaces: list[str] | None,
    prior_hypothesis: dict[str, Any] | None,
) -> TierSdkProfile:
    """Builds the Tier 2 deep local, container, and TMDB SDK profile."""
    tools_list = list(custom_tools or [])
    sys_inst = (
        "You are an expert media librarian performing Tier 2 Deep Local, Container & TMDB "
        f"Disambiguation (target certainty {pct_str}). "
        "Tier 1 micro-brief was below target certainty. Use your investigative tools efficiently:\n"
        "1. Call inspect_container_and_chapters() and inspect_subtitle_transcript(section='opening' or "
        "'credits', or start_sec/end_sec, or search_query=...) "
        "to check full captions across all subtitle tracks (`track_index`) and exact chapter timestamps.\n"
        "2. Call inspect_disc_folder_topology() to view all sibling .mkv tracks, their runtimes, and "
        "already-claimed episodes.\n"
        "3. If initial candidates are empty, wrong show, wrong season (e.g. Season 0 Specials), or "
        "DVD-order vs Aired-order mismatch, "
        "call search_tmdb_catalog(), fetch_tmdb_candidates(), or fetch_tmdb_episode_groups() (for DVD "
        "Order / Production Order).\n"
        "4. Supported `resolution_type` values:\n"
        "   - 'single': 1 complete episode or movie.\n"
        "   - 'multi_episode': 1 combined double/multi-episode file kept whole "
        "(`episode_number`..`episode_end_number`).\n"
        "   - 'split_segments': 1 file containing >=2 distinct segments that Redroom should split "
        "losslessly via `segments` (`start_timestamp`..`end_timestamp` HH:MM:SS, `season_number`, "
        "`episode_number`, optional `part_number`, `title`).\n"
        "   - 'part_continuation': 1 file that is `part_number` (1, 2, ...) of an episode split across "
        "multiple files.\n"
        "   - 'extra_featurette': DVD/Blu-ray bonus featurette (`extra_category`: 'Featurettes', "
        "'Deleted Scenes', 'Interviews', 'Behind The Scenes', and `title`: clean extra title)."
    )
    prior_note = f"\nPrior Tier 1 hypothesis: {json.dumps(prior_hypothesis)}" if prior_hypothesis else ""
    return TierSdkProfile(
        sys_inst=sys_inst,
        user_prompt=(
            f"Investigate and verify this media rip to >= {pct_str} certainty if supported by "
            f"evidence:\n{prompt_json}{prior_note}"
        ),
        enabled_builtins=[
            agy.types.BuiltinTools.FINISH,
            agy.types.BuiltinTools.VIEW_FILE,
            agy.types.BuiltinTools.LIST_DIR,
            agy.types.BuiltinTools.FIND_FILE,
        ],
        tools_list=tools_list,
        policies_list=[
            policy.deny_all(),
            policy.allow("finish"),
            policy.allow("view_file"),
            policy.allow("list_directory"),
            policy.allow("find_file"),
            *[policy.allow(fn.__name__) for fn in tools_list],
        ],
        budget=agy.types.BudgetConfig(max_model_calls=8, max_tool_calls=10, max_total_tokens=24_000),
        compaction=None,
        enable_subagents=False,
        max_sub_depth=0,
        workspaces_arg=allowed_workspaces if allowed_workspaces else None,
        hooks_list=[],
        app_data_dir_arg=None,
        save_dir_arg=None,
        timeout_sec=95.0,
    )


def _build_tier3_profile(
    agy: Any,
    policy: Any,
    prompt_json: str,
    pct_str: str,
    custom_tools: list[Callable[..., str]] | None,
    prior_hypothesis: dict[str, Any] | None,
) -> TierSdkProfile:
    """Builds the Tier 3 unleashed multimodal, audio ASR, and web research SDK profile."""
    tools_list = list(custom_tools or [])
    sys_inst = (
        "You are an unleashed Tier 3 Antigravity Media Forensics & Topology Agent (target certainty "
        f"{pct_str}). "
        "You have every read-only tool needed to identify virtually ANY media file with near-100% precision:\n"
        "- `extract_video_frames_for_vision(timestamps_csv=...)`: Visually read burned-in episode title "
        "cards, 'Written by / Directed by' credits, mid-file split slates, and end-credit copyright dates!\n"
        "- `transcribe_audio_window(start_seconds=..., duration_seconds=..., audio_track_index=...)`: "
        "Run local Whisper ASR directly on any audio slice when subtitles are absent or incomplete!\n"
        "- `inspect_subtitle_transcript(start_sec=..., end_sec=..., track_index=..., search_query=...)`: "
        "Zoom into exact second-level windows across every SRT track (including Commentary/Forced) to "
        "locate exact split timestamps!\n"
        "- `inspect_container_and_chapters()` & `inspect_disc_folder_topology()`: See every sibling .mkv "
        "track in the folder, chapter markers, runtimes, and claimed episodes!\n"
        "- `search_tmdb_catalog()`, `fetch_tmdb_candidates()`, & `fetch_tmdb_episode_groups()`: Query "
        "TMDB Movies, TV Seasons, Season 0 Specials, and DVD / Production Episode Orderings!\n"
        "- `search_web` & `read_url_content` (+ `view_file`): Search episode transcripts, "
        "Wikipedia/Fandom wikis, DVDCompare disc breakdowns, and production guides!\n\n"
        "CRITICAL TOPOLOGY CAPABILITIES:\n"
        "1. Irregular Mid-File Episode Splits (`resolution_type='split_segments'`, `matched_id='SPLIT'`): "
        "If a file contains multiple episodes OR Episode A followed by Part 1 of Episode B (even split "
        "inconsistently mid-episode!), pinpoint the exact transition timestamp using chapters, transcript "
        "time windows, audio ASR, or video frames, and populate `segments` (e.g. Segment 1: `00:00:00`->"
        "`00:22:14`, `episode_number=1`; Segment 2: `00:22:14`->`00:34:00`, `episode_number=2, part_number=1`).\n"
        "2. Cross-File Continuation (`resolution_type='part_continuation'`): If this file is the second "
        "half (or first half) of an episode split across files, set `episode_number` and `part_number` (1 or 2)"
        " — Redroom will automatically stitch complementary parts together losslessly!\n"
        "3. Bonus Featurettes (`resolution_type='extra_featurette'`, `matched_id='EXTRA'`): Set "
        "`show_title`, `year`, `extra_category` ('Featurettes', 'Deleted Scenes', 'Behind The Scenes', "
        "'Interviews', 'Trailers'), and `title` (exact featurette name)."
    )
    prior_note = f"\nPrior Tier 1/2 findings: {json.dumps(prior_hypothesis)}" if prior_hypothesis else ""
    enabled_builtins, policies_list = _build_research_builtins_and_policies(
        agy, policy, tools_list, allow_sandbox_edits=False, deny_run_command=False
    )
    return TierSdkProfile(
        sys_inst=sys_inst,
        user_prompt=(
            "Use full multimodal, audio, folder-topology, TMDB, and web research to resolve this media rip "
            f"(target certainty {pct_str}):\n{prompt_json}{prior_note}"
        ),
        enabled_builtins=enabled_builtins,
        tools_list=tools_list,
        policies_list=policies_list,
        budget=agy.types.BudgetConfig(max_model_calls=18, max_tool_calls=22, max_total_tokens=75_000),
        compaction=None,
        enable_subagents=True,
        max_sub_depth=1,
        workspaces_arg=None,
        hooks_list=[],
        app_data_dir_arg=None,
        save_dir_arg=None,
        timeout_sec=180.0,
    )


def _build_tier4_sys_inst(bridge: Any, pct_str: str, forensic_sandbox: ForensicSandboxSession | None) -> str:
    """Builds the Tier 4 uncapped sandboxed deep forensics system instructions."""
    ready_pathed_ids = [r["id"] for r in bridge.config.get_forensic_tool_registry() if r.get("ok")]
    sandbox_doc = (
        f"\nISOLATED FORENSIC SANDBOX (`{forensic_sandbox.sandbox_root}`) & PATHED MEDIA TOOLCHAIN:\n"
        "- Redroom has pre-initialized an isolated forensic sandbox (`@SANDBOX`, with `work/`, "
        "`scripts/`, `out/`, and `context/TOOL_REGISTRY.json` + `FOLDER_MANIFEST.json` + `srts/`).\n"
        "- Inside `@SANDBOX` ONLY, you have FULL permission to create, read, edit/modify, and delete "
        "files/folders (`sandbox_write_file`, `sandbox_edit_file`, `sandbox_read_file`, "
        "`sandbox_list_files`, `sandbox_delete_path`, `create_file`, `edit_file`) and execute custom "
        "Python analysis scripts (`sandbox_run_python_script`). All writes/deletes outside `@SANDBOX` "
        "are hard-blocked.\n"
        f"- Execute pathed external media/OCR binaries "
        f"(`{', '.join(ready_pathed_ids) or 'ffmpeg, ffprobe, mkvextract, mkvmerge'}`) "
        "via `run_registered_media_tool(tool_name, args_json)`: pass `'@TARGET_MKV'` "
        "(or `'@SIBLING:<filename.mkv>'`) for read-only media inputs and write custom crops, "
        "audio slices, chapters XML, VobSub/PGS streams, or JSON dumps into `work/` "
        "(default cwd) or `@OUT/...`, then inspect extracted images with "
        "`sandbox_inspect_image(path, prompt)` or parse outputs with `sandbox_run_python_script`!\n\n"
        if forensic_sandbox is not None
        else "\n"
    )
    return (
        f"You are operating in TIER 4 UNCAPPED SANDBOXED DEEP FORENSICS (target certainty >= {pct_str}). "
        "You have NO token cap, NO tool-call cap, and NO wall-clock timeout cap. Source `.mkv` rips are strictly "
        "read-only and never mutated, while you have full create/modify/delete/run freedom inside your "
        f"pre-initialized forensic sandbox.\n{sandbox_doc}"
        "YOUR HIGH-LEVEL & SANDBOXED FORENSIC ARSENAL + BUILT-IN WEB & SUBAGENTS:\n"
        "1. `generate_visual_contact_sheet(start_sec=..., end_sec=..., grid_cols=4, grid_rows=3, target_file=...)`: "
        "Sweep up to 20 timestamped frames in a single tiled image to rapidly spot episode title cards, credits, "
        "production codes, or mid-file split transitions!\n"
        "2. `extract_video_frames_for_vision(timestamps_csv=..., target_file=...)` & "
        "`sandbox_inspect_image(path=..., prompt=...)`: Inspect full-resolution frames or custom cropped regions!\n"
        "3. `run_registered_media_tool(tool_name=..., args_json=...)` & "
        "`sandbox_run_python_script(script_path_or_code=..., args_json=...)`: Run pathed `ffmpeg`, `ffprobe`, "
        "`mkvextract`, `mkvmerge -J`, `mkvinfo`, `subtitle_edit`, `chrome_lens_cli`, `tesseract`, or `mediainfo` "
        "into `@WORK`, and run custom Python forensic scripts inside `@SANDBOX`!\n"
        "4. `inspect_makemkv_and_disc_forensics(target_file=...)`: "
        "Read hidden MakeMKV `SOURCE_ID`, `.mpls`, and VTS tags!\n"
        "5. `ocr_embedded_subtitle_stream(stream_index=-1, start_seconds=0, duration_seconds=600, target_file=...)`: "
        "Extract & OCR embedded bitmap/text subtitle streams directly from the MKV!\n"
        "6. `transcribe_audio_window(start_seconds=..., duration_seconds=..., audio_track_index=0..N, "
        "target_file=...)`: Run Whisper ASR up to 300s per call on primary or commentary audio!\n"
        "7. `inspect_subtitle_transcript(...)`: Full multi-track `.srt` window & keyword grep.\n"
        "8. `inspect_container_and_chapters(...)`, `inspect_disc_folder_topology()`, & "
        "`inspect_disc_directory_context()`: Cross-reference every sibling `.mkv` track & chapter marker.\n"
        "9. `search_tmdb_catalog()`, `fetch_tmdb_candidates()`, & `fetch_tmdb_episode_groups()`: Query "
        "TMDB Movies, TV Seasons, Season 0 Specials, and DVD / Production / Absolute Orderings.\n"
        "10. `search_web`, `read_url_content` (+ `view_file`), `search_directory`, & subagents: Cross-reference "
        "DVDCompare disc breakdowns, episode transcripts, Wikipedia/Fandom, and production codes.\n\n"
        "PERSISTENCE & HONESTY RULES:\n"
        f"- Do NOT stop below {pct_str} while uninspected forensic signals remain! Keep probing until certainty >= "
        f"{pct_str}.\n"
        "- Support all 5 resolution topologies (`'single'`, `'multi_episode'`, `'split_segments'`, "
        "`'part_continuation'`, `'extra_featurette'`).\n"
        "- Set `exhausted_all_evidence=true` ONLY if you systematically probed all applicable sources and proved "
        "the file itself contains zero identifiable signal."
    )


def _build_tier4_profile(
    bridge: Any,
    agy: Any,
    policy: Any,
    prompt_json: str,
    pct_str: str,
    custom_tools: list[Callable[..., str]] | None,
    allowed_workspaces: list[str] | None,
    prior_hypothesis: dict[str, Any] | None,
    forensic_sandbox: ForensicSandboxSession | None,
) -> TierSdkProfile:
    """Builds the Tier 4 uncapped sandboxed deep forensics SDK profile."""
    tools_list = list(custom_tools or [])
    sys_inst = _build_tier4_sys_inst(bridge, pct_str, forensic_sandbox)
    prior_note = (
        f"\nPrior Tier 1-3 findings (below {pct_str} threshold): {json.dumps(prior_hypothesis)}"
        if prior_hypothesis
        else ""
    )
    enabled_builtins, policies_list = _build_research_builtins_and_policies(
        agy, policy, tools_list, allow_sandbox_edits=forensic_sandbox is not None, deny_run_command=True
    )
    compaction = agy.types.CompactionConfig(token_threshold=80_000) if hasattr(agy.types, "CompactionConfig") else None
    hooks_list: list[Any] = []
    app_data_dir_arg: str | None = None
    save_dir_arg: str | None = None
    workspaces_arg: list[str] | None
    if forensic_sandbox is not None:
        workspaces_arg = [str(forensic_sandbox.sandbox_root)]
        app_data_dir_arg = str(forensic_sandbox.agy_appdata_dir)
        save_dir_arg = str(forensic_sandbox.agy_sessions_dir)
        hooks_list = [forensic_sandbox.build_sdk_pre_tool_hook(agy)]
    else:
        workspaces_arg = allowed_workspaces if allowed_workspaces else None

    return TierSdkProfile(
        sys_inst=sys_inst,
        user_prompt=(
            f"Execute an uncapped, sandboxed Tier 4 forensic investigation until you reach >= {pct_str} certainty "
            f"with verifiable multi-source proof:\n{prompt_json}{prior_note}"
        ),
        enabled_builtins=enabled_builtins,
        tools_list=tools_list,
        policies_list=policies_list,
        budget=None,
        compaction=compaction,
        enable_subagents=True,
        max_sub_depth=3,
        workspaces_arg=workspaces_arg,
        hooks_list=hooks_list,
        app_data_dir_arg=app_data_dir_arg,
        save_dir_arg=save_dir_arg,
        timeout_sec=None,
    )


def build_tier_sdk_profile(
    bridge: Any,
    agy: Any,
    policy: Any,
    *,
    tier: int,
    prompt_json: str,
    pct_str: str,
    custom_tools: list[Callable[..., str]] | None,
    allowed_workspaces: list[str] | None,
    prior_hypothesis: dict[str, Any] | None,
    forensic_sandbox: ForensicSandboxSession | None,
) -> TierSdkProfile:
    """Constructs tier-specific SDK instructions, tool policies, budgets, and sandbox hooks."""
    if tier == 1:
        return _build_tier1_profile(agy, policy, prompt_json, pct_str)
    if tier == 2:
        return _build_tier2_profile(
            agy, policy, prompt_json, pct_str, custom_tools, allowed_workspaces, prior_hypothesis
        )
    if tier == 3:
        return _build_tier3_profile(agy, policy, prompt_json, pct_str, custom_tools, prior_hypothesis)
    return _build_tier4_profile(
        bridge,
        agy,
        policy,
        prompt_json,
        pct_str,
        custom_tools,
        allowed_workspaces,
        prior_hypothesis,
        forensic_sandbox,
    )
