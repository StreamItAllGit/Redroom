# @module: redroom.features.ai.folder_prompts
# @purpose: Holistic folder solver Pydantic schema, system instructions, and capability policies.
# @depends-on: collections.abc, forensic_sandbox
# @exports: build_folder_solve_schema, build_folder_sdk_profile
"""Pydantic schema, instructions, and builtin tool policy builder for holistic folder solving."""

from collections.abc import Callable
from typing import Any

from redroom.core.forensic_sandbox import ForensicSandboxSession


def build_folder_solve_schema(bridge: Any, pydantic_mod: Any) -> Any:
    """Builds the Pydantic `RedroomHolisticFolderSolveResponse` schema."""
    SegmentSpec, _ = bridge._build_disambig_schema(pydantic_mod)
    FolderItemResolution = pydantic_mod.create_model(
        "RedroomFolderFileResolution",
        key=(str, ...),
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
    )
    return pydantic_mod.create_model(
        "RedroomHolisticFolderSolveResponse",
        resolutions=(list[FolderItemResolution], ...),  # type: ignore[valid-type]
        exhausted_all_evidence=(bool, False),
    )


def _build_folder_system_instructions(
    bridge: Any,
    *,
    pct_str: str,
    unleashed_tier4: bool,
    folder_sandbox: ForensicSandboxSession | None,
) -> str:
    """Builds the holistic folder solver system instructions for Tier 3 or Tier 4."""
    ready_pathed_ids = [r["id"] for r in bridge.config.get_forensic_tool_registry() if r.get("ok")]
    tier4_extra_tools_doc = (
        "- `generate_visual_contact_sheet(target_file=..., start_sec=..., end_sec=..., grid_cols=4, grid_rows=3)`: "
        "Sweep up to 20 tiled video frames in one shot to locate episode title cards, credits, and split points!\n"
        "- `inspect_makemkv_and_disc_forensics(target_file=...)`: Inspect MakeMKV `SOURCE_ID`, `.mpls` playlist IDs, "
        "DVD VTS title tags, audio stream indices, and dispositions!\n"
        "- `ocr_embedded_subtitle_stream(target_file=..., stream_index=-1, start_seconds=0, duration_seconds=600)`: "
        "Extract & OCR secondary, forced, commentary, or PGS/VobSub bitmap subtitle streams embedded in any MKV!\n"
        "- `run_registered_media_tool(tool_name=..., args_json=...)`, "
        "`sandbox_run_python_script(script_path_or_code=..., args_json=...)`, "
        "`sandbox_inspect_image(path=..., prompt=...)`, & `sandbox_write_file`/`sandbox_edit_file`/"
        "`sandbox_delete_path`/`sandbox_read_file`/`sandbox_list_files`: Inside your pre-initialized isolated "
        f"sandbox (`{folder_sandbox.sandbox_root if folder_sandbox else '@SANDBOX'}`), freely run scripts and "
        f"invoke pathed tools (`{', '.join(ready_pathed_ids) or 'ffmpeg, ffprobe, mkvextract, mkvmerge'}`) using "
        "`'@SIBLING:<filename.mkv>'` (or `'@TARGET_MKV'`) with all outputs confined to `@WORK` / `@OUT`!\n"
        if unleashed_tier4
        else ""
    )
    tier4_mandate = (
        "\nTIER 4 UNCAPPED SANDBOXED PERSISTENCE: You have NO token cap, NO tool-call cap, and NO wall-clock "
        f"timeout cap. Do NOT settle for low-confidence guesses below {pct_str}! Probe every unresolved non-anchor "
        "track across visual contact sheets, pathed media tools, sandbox Python scripts, Whisper ASR, MakeMKV tags, "
        "embedded subtitles, TMDB orderings, and web DVDCompare/episode scripts until every identifiable file reaches "
        f">= {pct_str} certainty!"
        if unleashed_tier4
        else ""
    )
    return (
        "You are an unleashed Antigravity Holistic Folder Topology & Media Forensics Architect (target certainty "
        f"{pct_str}). You have been handed an ENTIRE folder of ripped media tracks at once. Files marked "
        "`is_verified_anchor=true` are already verified anchors — do NOT waste tool calls re-identifying anchors; use "
        "them solely to deduce disc offsets, missing episode numbers, and ordering, and emit `resolutions` for every "
        "non-anchor file (`is_verified_anchor=false`).\n\n"
        "All investigative tools accept `target_file='<filename.mkv>'` so you can inspect ANY file in the folder:\n"
        "- `inspect_container_and_chapters(target_file=...)`: Exact MKV duration, chapter start timestamps, codecs.\n"
        "- `inspect_subtitle_transcript(target_file=..., section=..., start_sec=..., end_sec=..., search_query=..., "
        "track_index=...)`: Read or grep any file's SRT tracks or zoom into exact split transition windows!\n"
        "- `transcribe_audio_window(target_file=..., start_seconds=..., duration_seconds=..., "
        "audio_track_index=0..N)`: Run Whisper ASR on unsubtitled tracks, commentary tracks, or split points!\n"
        "- `extract_video_frames_for_vision(target_file=..., timestamps_csv=...)`: Read on-screen title cards!\n"
        f"{tier4_extra_tools_doc}"
        "- `search_tmdb_catalog()`, `fetch_tmdb_candidates()`, & `fetch_tmdb_episode_groups()`: Load adjacent "
        "seasons, Season 0 Specials, or DVD/Production Episode Orderings!\n"
        "- `search_web` & `read_url_content` (+ `view_file`): Cross-check episode scripts, DVDCompare, and wikis!\n\n"
        "SUPPORTED `resolution_type` VALUES PER FILE:\n"
        "1. `'single'`: 1 file = 1 episode or movie.\n"
        "2. `'multi_episode'`: 1 unsplit combined multi-episode file (`episode_number`..`episode_end_number`).\n"
        "3. `'split_segments'` (`matched_id='SPLIT'`): 1 file containing >=2 segments (provide exact `HH:MM:SS` "
        "`start_timestamp` and `end_timestamp`, `season_number`, `episode_number`, optional `part_number`, `title`).\n"
        "4. `'part_continuation'`: 1 file that is `part_number` (e.g. `2`) of an episode split across files.\n"
        "5. `'extra_featurette'` (`matched_id='EXTRA'`): DVD/Blu-ray bonus featurette (`extra_category` + `title`).\n"
        "6. `'unknown'`: Only if genuinely unresolvable (e.g. redundant Play-All B1 duplicate)."
        f"{tier4_mandate}"
    )


def _build_folder_builtins_and_policies(
    agy: Any,
    policy: Any,
    *,
    tools_list: list[Callable[..., str]],
    folder_sandbox: ForensicSandboxSession | None,
) -> tuple[list[Any], list[Any]]:
    """Constructs enabled built-in tools and deny/allow policies for the folder solver SDK agent."""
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
    if folder_sandbox is not None:
        if create_file_builtin is not None:
            enabled_builtins.append(create_file_builtin)
        if edit_file_builtin is not None:
            enabled_builtins.append(edit_file_builtin)
    policies_list = [
        policy.deny_all(),
        policy.deny("run_command"),
        policy.allow("finish"),
        policy.allow("search_web"),
        policy.allow("read_url_content"),
        policy.allow("view_file"),
        policy.allow("list_directory"),
        policy.allow("find_file"),
        *([policy.allow(search_dir_builtin.value)] if search_dir_builtin is not None else []),
        *([policy.allow(subagent_builtin.value)] if subagent_builtin is not None else []),
        *([policy.allow("create_file"), policy.allow("edit_file")] if folder_sandbox is not None else []),
        *[policy.allow(fn.__name__) for fn in tools_list],
    ]
    return enabled_builtins, policies_list


def build_folder_sdk_profile(
    bridge: Any,
    agy: Any,
    policy: Any,
    *,
    pct_str: str,
    unleashed_tier4: bool,
    tools_list: list[Callable[..., str]],
    folder_sandbox: ForensicSandboxSession | None,
) -> dict[str, Any]:
    """Builds system instructions, enabled builtins, policies, budget, and compaction for folder SDK calls."""
    sys_inst = _build_folder_system_instructions(
        bridge, pct_str=pct_str, unleashed_tier4=unleashed_tier4, folder_sandbox=folder_sandbox
    )
    enabled_builtins, policies_list = _build_folder_builtins_and_policies(
        agy, policy, tools_list=tools_list, folder_sandbox=folder_sandbox
    )
    budget = (
        None
        if unleashed_tier4
        else agy.types.BudgetConfig(max_model_calls=24, max_tool_calls=30, max_total_tokens=120_000)
    )
    compaction = (
        agy.types.CompactionConfig(token_threshold=80_000)
        if (unleashed_tier4 and hasattr(agy.types, "CompactionConfig"))
        else None
    )
    return {
        "sys_inst": sys_inst,
        "enabled_builtins": enabled_builtins,
        "policies_list": policies_list,
        "budget": budget,
        "compaction": compaction,
        "timeout_sec": None if unleashed_tier4 else 240.0,
    }
