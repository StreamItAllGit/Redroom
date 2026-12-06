# @module: redroom.features.ai.tool_registry
# @purpose: Embedded subtitle OCR extractor tool and unified Tier 2-4 investigative tool registry.
# @depends-on: json, os, shutil, subprocess, threading, time, pathlib, redroom.core.config, text_utils
# @exports: make_ocr_embedded_subtitle_tool, build_investigative_tools
"""Embedded subtitle stream extractor/OCR tool and Tier 2-4 investigative tool registry."""

import json
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.core.config import register_active_scratch, unregister_active_scratch
from redroom.core.forensic_sandbox import ForensicSandboxSession
from redroom.features.ai.text_utils import _hms_to_seconds, _seconds_to_hms, _slice_vobsub_idx_to_window
from redroom.features.ai.tools_container import (
    make_inspect_container_tool,
    make_inspect_makemkv_tool,
    make_inspect_topology_tool,
)
from redroom.features.ai.tools_context import ForensicToolContext, build_tool_context, wrap_tools
from redroom.features.ai.tools_tmdb import (
    make_fetch_tmdb_candidates_tool,
    make_fetch_tmdb_episode_groups_tool,
    make_search_tmdb_tool,
)
from redroom.features.ai.tools_transcript_audio import (
    make_inspect_disc_directory_tool,
    make_inspect_transcript_tool,
    make_transcribe_audio_tool,
)
from redroom.features.ai.tools_vision import make_contact_sheet_tool, make_extract_frames_tool

_TEXT_SUBTITLE_CODECS = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text", "utf8"}


def _probe_and_select_subtitle_stream(
    ctx: ForensicToolContext,
    mkv_p: Path,
    req_idx: int,
) -> tuple[dict[str, Any] | None, str]:
    """Probes subtitle streams inside `mkv_p` and selects the requested or default stream."""
    p_cmd = [
        ctx.bridge.config.ffprobe_path,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_streams",
        "-select_streams",
        "s",
        str(mkv_p),
    ]
    try:
        p_res = ctx.bridge.config.run_cmd(p_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=25)
    except OSError as exc:
        return None, f"Subtitle stream probe unavailable for '{mkv_p.name}': {exc}"
    sub_streams: list[dict[str, Any]] = []
    if p_res.returncode == 0 and (p_res.stdout or "").strip():
        try:
            sub_streams = json.loads(p_res.stdout).get("streams") or []
        except Exception:
            sub_streams = []
    if not sub_streams:
        return None, (
            f"No embedded subtitle streams exist inside '{mkv_p.name}' (use `transcribe_audio_window` or "
            "`generate_visual_contact_sheet` instead)."
        )

    chosen = None
    if req_idx >= 0:
        for st in sub_streams:
            if int(st.get("index", -999)) == req_idx:
                chosen = st
                break
        if chosen is None and req_idx < len(sub_streams):
            chosen = sub_streams[req_idx]
    return chosen or sub_streams[0], ""


def _read_cached_staged_srt(
    ctx: ForensicToolContext,
    target_file: str,
    s_sec: float,
    e_sec: float,
) -> str | None:
    """Returns matching cue lines from an already-staged SRT file when available."""
    existing_srts = ctx.resolve_srt_list_for_target(target_file)
    if not existing_srts:
        return None
    cached_entries = ctx.bridge._load_clean_srt_entries([existing_srts[0]], max_entries=6000)
    cached_window = [
        f"[{ts}] {ln}" if ts else ln
        for ts, ln in cached_entries
        if s_sec <= (_hms_to_seconds(ts) if ts else 0.0) <= e_sec
    ]
    if cached_window:
        return f"[Staged SRT • {existing_srts[0].name}]\n" + ("\n".join(cached_window))[:9500]
    return None


def _extract_or_ocr_subtitle_to_srt(
    ctx: ForensicToolContext,
    mkv_p: Path,
    sub_dir: Path,
    eff_idx: int,
    codec: str,
    s_sec: float,
    d_sec: float,
    e_sec: float,
) -> tuple[Path | None, str]:
    """Extracts a text stream or extracts/OCRs a bitmap stream into an `.srt` file."""
    out_srt = sub_dir / "extracted.srt"
    if codec in _TEXT_SUBTITLE_CODECS:
        ex_cmd = [
            ctx.bridge.config.ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{s_sec:.2f}",
            "-t",
            f"{d_sec:.2f}",
            "-i",
            str(mkv_p),
            "-map",
            f"0:{eff_idx}",
            "-c:s",
            "srt",
            "-y",
            str(out_srt),
        ]
        ctx.bridge.config.run_cmd(ex_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=45)
    else:
        ext_sup = ".sup" if "pgs" in codec else ".sub"
        raw_bitmap = sub_dir / f"track_{eff_idx}{ext_sup}"
        raw_idx = raw_bitmap.with_suffix(".idx")
        if Path(ctx.bridge.config.mkvextract_path).exists():
            mk_cmd = [ctx.bridge.config.mkvextract_path, "tracks", str(mkv_p), f"{eff_idx}:{raw_bitmap}"]
            ctx.bridge.config.run_cmd(mk_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=90)
        if ext_sup == ".sub" and raw_idx.exists():
            if _slice_vobsub_idx_to_window(raw_idx, s_sec, e_sec) == 0:
                return None, (
                    f"No dialogue cues found in embedded stream #{eff_idx} ({codec}) "
                    f"between {_seconds_to_hms(s_sec)} and {_seconds_to_hms(e_sec)}."
                )
        se_exe = Path(getattr(ctx.bridge.config, "subtitle_edit_path", "") or "")
        if raw_bitmap.exists() and se_exe.exists():
            se_cmd = [str(se_exe), "/convert", str(raw_bitmap), "SubRip", f"/outputfolder:{sub_dir}"]
            ctx.bridge.config.run_cmd(se_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=90)
            cand_srts = list(sub_dir.glob("*.srt"))
            if cand_srts:
                out_srt = cand_srts[0]

    if not out_srt.exists() or out_srt.stat().st_size == 0:
        return None, (
            f"Embedded stream #{eff_idx} ({codec}) could not be converted to text SRT "
            "(try `generate_visual_contact_sheet` or `transcribe_audio_window`)."
        )
    return out_srt, ""


def _format_subtitle_window_output(
    ctx: ForensicToolContext,
    out_srt: Path,
    eff_idx: int,
    codec: str,
    s_sec: float,
    e_sec: float,
) -> str:
    """Formats extracted SRT dialogue cues within the requested time window."""
    entries = ctx.bridge._load_clean_srt_entries([out_srt], max_entries=6000)
    if codec not in _TEXT_SUBTITLE_CODECS:
        lines_out = [
            f"[{ts}] {ln}" if ts else ln for ts, ln in entries if s_sec <= (_hms_to_seconds(ts) if ts else 0.0) <= e_sec
        ]
    else:
        lines_out = [f"[{_seconds_to_hms(_hms_to_seconds(ts) + s_sec)}] {ln}" if ts else ln for ts, ln in entries]
    if not lines_out:
        return (
            f"No dialogue cues found in embedded stream #{eff_idx} ({codec}) between "
            f"{_seconds_to_hms(s_sec)} and {_seconds_to_hms(e_sec)}."
        )
    return f"[Stream #{eff_idx} • {codec}]\n" + ("\n".join(lines_out))[:9500]


def make_ocr_embedded_subtitle_tool(ctx: ForensicToolContext) -> Callable[..., str]:
    """Builds the `ocr_embedded_subtitle_stream` Tier 4 AI tool."""

    def ocr_embedded_subtitle_stream(
        stream_index: int = -1,
        start_seconds: float = 0.0,
        duration_seconds: float = 600.0,
        target_file: str = "",
    ) -> str:
        """Extracts & reads/OCRs any embedded subtitle stream directly from the MKV into `scratch_dir`.

        Args:
            stream_index: Exact `stream_index` from `inspect_makemkv_and_disc_forensics` (-1 = first subtitle stream).
            start_seconds: Start window in seconds (default 0.0).
            duration_seconds: Window duration in seconds (default 600s = 10 min, clamped 15..3600s).
            target_file: Optional sibling .mkv filename; leave empty for the current item.
        """
        mkv_p = ctx.resolve_target_mkv(target_file)
        if not mkv_p or not mkv_p.exists():
            return f"Target MKV '{target_file or 'current'}' is not accessible on disk."

        s_sec = max(0.0, float(start_seconds or 0.0))
        d_sec = max(15.0, min(600.0, float(duration_seconds or 300.0)))
        e_sec = s_sec + d_sec
        req_idx = int(stream_index if stream_index is not None else -1)

        chosen, probe_err = _probe_and_select_subtitle_stream(ctx, mkv_p, req_idx)
        if chosen is None:
            return probe_err

        eff_idx = int(chosen.get("index", 0))
        codec = str(chosen.get("codec_name") or "").lower()
        if req_idx < 0 and codec not in _TEXT_SUBTITLE_CODECS:
            cached = _read_cached_staged_srt(ctx, target_file, s_sec, e_sec)
            if cached is not None:
                return cached

        scope = f"p{os.getpid()}_t{threading.get_ident() % 10000}_{int(time.time() * 1000) % 100000}"
        sub_dir = ctx.bridge.config.scratch_dir / f"ai_subocr_{scope}"
        sub_dir.mkdir(parents=True, exist_ok=True)
        register_active_scratch(sub_dir)
        try:
            out_srt, extract_err = _extract_or_ocr_subtitle_to_srt(
                ctx, mkv_p, sub_dir, eff_idx, codec, s_sec, d_sec, e_sec
            )
            if out_srt is None:
                return extract_err
            return _format_subtitle_window_output(ctx, out_srt, eff_idx, codec, s_sec, e_sec)
        except Exception as exc:
            return f"Embedded subtitle stream inspection failed: {exc}"
        finally:
            unregister_active_scratch(sub_dir)
            shutil.rmtree(sub_dir, ignore_errors=True)

    return ocr_embedded_subtitle_stream


def build_investigative_tools(
    bridge: Any,
    srt_entries: list[tuple[str, str]],
    source_path: Path | None,
    tmdb_client: Any | None,
    discovered_pool: dict[str, dict[str, Any]],
    *,
    include_extended_tools: bool = False,
    include_tier4_forensics: bool = False,
    srt_files: list[Path] | None = None,
    staged_dir: Path | None = None,
    staged_mkv: Path | None = None,
    folder_items: list[dict[str, Any]] | None = None,
    api_key: str = "",
    tool_telemetry: dict[str, Any] | None = None,
    forensic_sandbox: ForensicSandboxSession | None = None,
    vision_artifact_dir: Path | None = None,
) -> list[Callable[..., str]]:
    """Builds read-only / sandbox-confined Python tools for Tier 2, Tier 3, Tier 4, and Folder agents."""
    ctx = build_tool_context(
        bridge,
        srt_entries,
        source_path,
        tmdb_client,
        discovered_pool,
        srt_files=srt_files,
        staged_dir=staged_dir,
        staged_mkv=staged_mkv,
        folder_items=folder_items,
        api_key=api_key,
        tool_telemetry=tool_telemetry,
        forensic_sandbox=forensic_sandbox,
        vision_artifact_dir=vision_artifact_dir,
    )

    core_tools = [
        make_inspect_transcript_tool(ctx),
        make_inspect_disc_directory_tool(ctx),
        make_search_tmdb_tool(ctx),
        make_fetch_tmdb_candidates_tool(ctx),
    ]
    if not include_extended_tools:
        return wrap_tools(ctx, core_tools)

    extended_tools = [
        *core_tools,
        make_inspect_container_tool(ctx),
        make_inspect_topology_tool(ctx),
        make_fetch_tmdb_episode_groups_tool(ctx),
        make_transcribe_audio_tool(ctx),
        make_extract_frames_tool(ctx),
    ]
    if not include_tier4_forensics:
        return wrap_tools(ctx, extended_tools)

    tier4_tools_out: list[Callable[..., str]] = [
        *extended_tools,
        make_contact_sheet_tool(ctx),
        make_inspect_makemkv_tool(ctx),
        make_ocr_embedded_subtitle_tool(ctx),
    ]
    if forensic_sandbox is not None:
        tier4_tools_out.extend(forensic_sandbox.build_sandbox_tools())
    return wrap_tools(ctx, tier4_tools_out)
