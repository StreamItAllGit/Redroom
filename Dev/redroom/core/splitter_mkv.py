# @module: redroom.core.splitter_mkv
# @purpose: Timestamp formatting, mkvmerge keyframe snapping, role SRT snapshotting, and SRT part merging
# @depends-on: pathlib, re, shutil, typing, redroom.core.subtitles
# @exports: ms_to_mkvmerge_timestamp, compute_split_timeout, snap_generated_keyframes, merge_srt_parts_to_file
"""MKV timestamp math, keyframe alignment, and SRT helpers for `LosslessSplitter`."""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.core.subtitles import SubtitleManager, ms_to_timestamp, timestamp_to_ms


def ms_to_mkvmerge_timestamp(ms: int) -> str:
    """Converts milliseconds to mkvmerge timestamp format HH:MM:SS.mmm."""
    if ms < 0:
        ms = 0
    total_seconds = ms // 1000
    millis = ms % 1000
    seconds = total_seconds % 60
    minutes = (total_seconds // 60) % 60
    hours = total_seconds // 3600
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"


def compute_split_timeout(mkv_path: Path) -> int:
    """Calculates dynamic mkvmerge split timeout scaled by source file size (minimum 900s / 15 minutes)."""
    file_bytes = 0
    try:
        if mkv_path and mkv_path.exists():
            file_bytes = int(mkv_path.stat().st_size or 0)
    except OSError:
        file_bytes = 0
    return max(900, int((file_bytes / (1024**3)) * 180))


def snap_generated_keyframes(
    generated: list[Path], time_ranges: list[tuple[str, str]], stdout_str: str
) -> list[tuple[Path, int, int]]:
    """Pairs split MKV files with actual mkvmerge keyframe split timestamps."""
    keyframe_matches = re.findall(
        r"Splitting before (?:video )?keyframe at (\d+:\d+:\d+[,\.]\d+)", stdout_str, re.IGNORECASE
    )
    parsed_split_ms = [timestamp_to_ms(ts) for ts in keyframe_matches]
    requested_ranges_ms = [(timestamp_to_ms(str(s)), timestamp_to_ms(str(e))) for s, e in time_ranges]

    def _snap_to_keyframe(target_ms: int, other_end_ms: int, max_tol_ms: int) -> int:
        if not parsed_split_ms or max_tol_ms <= 0:
            return target_ms
        nearest_km = min(parsed_split_ms, key=lambda km: abs(km - target_ms))
        dist_target = abs(nearest_km - target_ms)
        dist_other = abs(nearest_km - other_end_ms)
        return nearest_km if (dist_target <= max_tol_ms and dist_target < dist_other) else target_ms

    actual_boundaries: list[tuple[Path, int, int]] = []
    for idx, split_file in enumerate(generated):
        req_start, req_end = requested_ranges_ms[idx] if idx < len(requested_ranges_ms) else (0, 0)
        span_ms = max(0, req_end - req_start)
        tol_ms = min(15_000, int(span_ms * 0.45))
        act_start = _snap_to_keyframe(req_start, req_end, tol_ms) if req_start > 0 else 0
        if req_end > req_start:
            cand_end = _snap_to_keyframe(req_end, req_start, tol_ms)
            act_end = cand_end if cand_end > act_start else req_end
        else:
            act_end = req_end
        actual_boundaries.append((split_file, act_start, act_end))
    return actual_boundaries


def prepare_role_srt_snapshots(
    config: Any,
    sub_mgr: SubtitleManager,
    mkv_path: Path,
    probe: Any,
    scratch_split_dir: Path,
    source_subs_dir: Path | None,
    progress_callback: Callable[[str, float], None] | None,
) -> dict[str, Path]:
    """Collects or extracts role SRTs and snapshots them into scratch before slicing."""
    search_dirs = [d for d in [source_subs_dir, mkv_path.parent, scratch_split_dir] if d and d.exists()]
    available_role_srts: dict[str, Path] = {}
    for s_dir in search_dirs:
        for role_name in config.suite_roles:
            candidate = s_dir / role_name
            if candidate.exists() and role_name not in available_role_srts:
                available_role_srts[role_name] = candidate
    if not available_role_srts and probe.subtitle_tracks:
        sub_mgr.extract_full_suite(mkv_path, probe, scratch_split_dir, progress_callback=progress_callback)
        for role_name in config.suite_roles:
            candidate = scratch_split_dir / role_name
            if candidate.exists():
                available_role_srts[role_name] = candidate
    for role_name, src_srt in list(available_role_srts.items()):
        snap_srt = scratch_split_dir / f"_full_{role_name}"
        if src_srt.resolve() != snap_srt.resolve():
            shutil.copy2(str(src_srt), str(snap_srt))
            available_role_srts[role_name] = snap_srt
    return available_role_srts


def finalize_split_segments(
    config: Any,
    sub_mgr: SubtitleManager,
    split_mkvs: list[Any],
    segment_targets: list[dict[str, Any]],
    staging_root: Path,
    available_role_srts: dict[str, Path],
    progress_callback: Callable[[str, float], None] | None,
    base_pct: float,
    max_pct: float,
) -> list[Path]:
    """Moves split MKVs to staging folders, slices role SRTs by keyframe window, and injects subtitles."""
    staged_files: list[Path] = []
    total_segments = max(1, min(len(split_mkvs), len(segment_targets)))
    for idx, split_item in enumerate(split_mkvs):
        if idx >= len(segment_targets):
            break
        pct = base_pct + ((idx + 1) / total_segments) * (max_pct - base_pct)
        target_info = segment_targets[idx]
        if progress_callback and callable(progress_callback):
            stem = target_info.get("stem", "")
            progress_callback(
                f"[Step 4/5 • Episode Split ({idx + 1}/{total_segments})] Slicing subtitles ({stem})", pct
            )
        dest_dir = staging_root / target_info["rel_dir"]
        dest_dir.mkdir(parents=True, exist_ok=True)
        if isinstance(split_item, tuple):
            split_file, actual_start_ms, actual_end_ms = split_item
        else:
            split_file, actual_start_ms, actual_end_ms = (
                split_item,
                target_info.get("start_ms"),
                target_info.get("end_ms"),
            )
        target_mkv = dest_dir / f"{target_info['stem']}.mkv"
        shutil.move(str(split_file), str(target_mkv))
        staged_files.append(target_mkv)
        if actual_start_ms is not None and actual_end_ms is not None:
            for role_name, src_srt in available_role_srts.items():
                sub_mgr.slice_srt(src_srt, actual_start_ms, actual_end_ms, dest_dir / role_name)
            if getattr(config, "inject_srt_into_mkv", True) and str(
                getattr(config, "subtitle_delivery_mode", "both") or "both"
            ).lower() in ("both", "inject_only"):
                sub_mgr.inject_role_srts_into_mkv(target_mkv, dest_dir)
    return staged_files


def merge_srt_parts_to_file(srt_parts_with_offsets_ms: list[tuple[Path, int]], output_srt: Path) -> bool:
    """Merges multiple sequential SRT parts into a continuous SRT with cumulative millisecond offsets."""
    merged_blocks: list[str] = []
    cue_index = 1
    any_source_found = False

    for srt_path, offset_ms in srt_parts_with_offsets_ms:
        if not srt_path or not Path(srt_path).exists():
            continue
        any_source_found = True
        try:
            content = Path(srt_path).read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
        except OSError:
            continue
        if not content.strip():
            continue

        shift = max(0, int(offset_ms))
        for block in re.split(r"\n\s*\n", content.strip()):
            lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
            if len(lines) < 2:
                continue
            time_line_idx = next((idx for idx, ln in enumerate(lines) if "-->" in ln), -1)
            if time_line_idx == -1:
                continue
            t_match = re.search(r"(\d+:\d+:\d+[,\.]\d+)\s*-->\s*(\d+:\d+:\d+[,\.]\d+)(.*)$", lines[time_line_idx])
            if not t_match:
                continue
            s_ms = timestamp_to_ms(t_match.group(1)) + shift
            e_ms = max(s_ms + 50, timestamp_to_ms(t_match.group(2)) + shift)
            text_lines = lines[time_line_idx + 1 :]
            if not text_lines:
                continue
            new_time_line = f"{ms_to_timestamp(s_ms)} --> {ms_to_timestamp(e_ms)}{(t_match.group(3) or '').rstrip()}"
            merged_blocks.append(f"{cue_index}\n{new_time_line}\n" + "\n".join(text_lines))
            cue_index += 1

    if not any_source_found or not merged_blocks:
        return False
    output_srt.parent.mkdir(parents=True, exist_ok=True)
    output_srt.write_text("\n\n".join(merged_blocks) + "\n", encoding="utf-8")
    return True
