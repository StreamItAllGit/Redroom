# @module: redroom.core.splitter
# @purpose: Lossless multi-episode and special compilation splitter using mkvmerge.
# @depends-on: os, pathlib, re, shutil, subprocess, threading, redroom.core.config, redroom.core.prober
# @exports: ms_to_mkvmerge_timestamp, LosslessSplitter
"""Lossless multi-episode and special compilation splitter using mkvmerge."""

import os
import re
import shutil
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.core.config import (
    CONFIG,
    RedroomConfig,
    register_active_scratch,
    sanitize_filename,
    unregister_active_scratch,
)
from redroom.core.prober import MediaProbeResult, Prober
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


_MKVMERGE_PROGRESS_RE = re.compile(r"Progress:\s*(\d{1,3})%", re.IGNORECASE)


def _compute_split_timeout(mkv_path: Path) -> int:
    """Calculates dynamic mkvmerge split timeout scaled by source file size (minimum 900s / 15 minutes)."""
    file_bytes = 0
    try:
        if mkv_path and mkv_path.exists():
            file_bytes = int(mkv_path.stat().st_size or 0)
    except OSError:
        file_bytes = 0
    return max(900, int((file_bytes / (1024**3)) * 180))


class LosslessSplitter:
    def __init__(self, config: RedroomConfig | None = None, log_callback: Callable[[str], None] | None = None):
        self.config = config or CONFIG
        self.sub_mgr = SubtitleManager(self.config, log_callback=log_callback)

    @staticmethod
    def compute_split_timeout(mkv_path: Path) -> int:
        return _compute_split_timeout(mkv_path)

    def split_by_chapters(
        self,
        mkv_path: Path,
        split_chapter_numbers: list[int],
        output_dir: Path,
        output_prefix: str = "split_part",
        progress_callback: Callable[[str, float], None] | None = None,
        current_pct: float = 88.0,
    ) -> list[Path]:
        """Splits an MKV losslessly at the given chapter numbers (e.g. [7] or [4, 8, 12])."""
        output_dir.mkdir(parents=True, exist_ok=True)
        chapter_spec = ",".join(str(c) for c in split_chapter_numbers)
        output_template = str(output_dir / f"{output_prefix}-%02d.mkv")
        split_timeout = _compute_split_timeout(mkv_path)
        last_pct = {"val": -1}

        def _on_line(line: str) -> None:
            m = _MKVMERGE_PROGRESS_RE.search(line or "")
            if m and progress_callback and callable(progress_callback):
                p_val = max(0, min(100, int(m.group(1))))
                if p_val != last_pct["val"]:
                    last_pct["val"] = p_val
                    scaled = current_pct + (p_val / 100.0) * 6.0
                    progress_callback(f"[4/5] Splitting MKV with mkvmerge ({p_val}%)", scaled)

        cmd = [self.config.mkvmerge_path, "-o", output_template, "--split", f"chapters:{chapter_spec}", str(mkv_path)]
        res = self.config.run_cmd(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=split_timeout,
            line_callback=_on_line,
        )
        if res.returncode not in (0, 1):
            raise RuntimeError(f"mkvmerge chapter split failed: {res.stderr}")

        # Gather generated split files
        generated = sorted(output_dir.glob(f"{output_prefix}-*.mkv"))
        return generated

    def split_by_timestamps(
        self,
        mkv_path: Path,
        time_ranges: list[tuple[str, str]],
        output_dir: Path,
        output_prefix: str = "split_part",
        progress_callback: Callable[[str, float], None] | None = None,
        current_pct: float = 88.0,
    ) -> list[tuple[Path, int, int]]:
        """Splits an MKV losslessly using mkvmerge --split parts:HH:MM:SS.mmm-HH:MM:SS.mmm,...

        Returns a list of (output_file_path, actual_start_ms, actual_end_ms) where the timestamps
        are parsed from mkvmerge's actual keyframe split points to prevent subtitle desync.
        """
        output_dir.mkdir(parents=True, exist_ok=True)
        parts_spec = ",".join(
            f"{str(start).replace(',', '.')}-{str(end).replace(',', '.')}" for start, end in time_ranges
        )
        output_template = str(output_dir / f"{output_prefix}-%02d.mkv")
        split_timeout = _compute_split_timeout(mkv_path)
        last_pct = {"val": -1}

        cmd = [self.config.mkvmerge_path, "-o", output_template, "--split", f"parts:{parts_spec}", str(mkv_path)]

        def _on_line(line: str) -> None:
            m = _MKVMERGE_PROGRESS_RE.search(line or "")
            if m and progress_callback and callable(progress_callback):
                p_val = max(0, min(100, int(m.group(1))))
                if p_val != last_pct["val"]:
                    last_pct["val"] = p_val
                    scaled = min(current_pct + 6.0, current_pct + (p_val / 100.0) * 6.0)
                    progress_callback(f"[4/5] Splitting MKV with mkvmerge ({p_val}%)", scaled)

        def _split_hb(elapsed: float):
            if progress_callback and callable(progress_callback):
                p_txt = f" • {last_pct['val']}%" if last_pct["val"] >= 0 else ""
                progress_callback(
                    f"[4/5] Splitting MKV with mkvmerge ({int(elapsed)}s elapsed{p_txt})...",
                    min(current_pct + 4.0, current_pct + elapsed * 0.1),
                )

        res = self.config.run_cmd(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            timeout=split_timeout,
            heartbeat_callback=_split_hb,
            line_callback=_on_line,
        )
        if res.returncode not in (0, 1):
            raise RuntimeError(f"mkvmerge timestamp split failed: {res.stderr}")

        # Gather generated split files
        generated = sorted(output_dir.glob(f"{output_prefix}-*.mkv"))

        # Parse mkvmerge stdout for actual keyframe split points
        # e.g.: "Splitting before video keyframe at 00:22:04.500" or "Splitting before keyframe at 00:22:04.500"
        stdout_str = res.stdout if isinstance(getattr(res, "stdout", None), str) else ""
        keyframe_matches = re.findall(
            r"Splitting before (?:video )?keyframe at (\d+:\d+:\d+[,\.]\d+)", stdout_str, re.IGNORECASE
        )

        parsed_split_ms = [timestamp_to_ms(ts) for ts in keyframe_matches]

        # Calculate requested millisecond boundaries from time_ranges
        requested_ranges_ms = [(timestamp_to_ms(str(s)), timestamp_to_ms(str(e))) for s, e in time_ranges]

        # Construct actual start/end millisecond boundaries for each part by matching requested
        # boundaries to mkvmerge's emitted keyframe split timestamps (supporting contiguous,
        # non-contiguous deduplicated, and single mid-file segment extractions).
        def _snap_to_keyframe(target_ms: int, other_end_ms: int, max_tol_ms: int) -> int:
            if not parsed_split_ms or max_tol_ms <= 0:
                return target_ms
            nearest_km = min(parsed_split_ms, key=lambda km: abs(km - target_ms))
            dist_target = abs(nearest_km - target_ms)
            dist_other = abs(nearest_km - other_end_ms)
            if dist_target <= max_tol_ms and dist_target < dist_other:
                return nearest_km
            return target_ms

        actual_boundaries = []
        for idx in range(len(generated)):
            if idx < len(requested_ranges_ms):
                req_start, req_end = requested_ranges_ms[idx]
            else:
                req_start, req_end = (0, 0)

            span_ms = max(0, req_end - req_start)
            tol_ms = min(15_000, int(span_ms * 0.45))

            if req_start > 0:
                act_start = _snap_to_keyframe(req_start, req_end, tol_ms)
            else:
                act_start = 0

            if req_end > req_start:
                cand_end = _snap_to_keyframe(req_end, req_start, tol_ms)
                act_end = cand_end if cand_end > act_start else req_end
            else:
                act_end = req_end

            actual_boundaries.append((generated[idx], act_start, act_end))

        return actual_boundaries

    def split_compilation(
        self,
        mkv_path: Path,
        probe: MediaProbeResult,
        segment_chapter_splits: list[int] | None = None,
        segment_targets: list[dict[str, Any]] | None = None,
        staging_root: Path | None = None,
        source_subs_dir: Path | None = None,
        segment_time_ranges: list[tuple[int, int]] | None = None,
        progress_callback: Callable[[str, float], None] | None = None,
        base_pct: float = 88.0,
        max_pct: float = 96.0,
    ) -> list[Path]:
        """Executes a full split run on a compilation file:

        1. Splits MKV via chapters or timestamp ranges to NVMe scratch.
        2. Slices all extracted role SRTs (Master.srt, Auto.srt, Forced.srt, etc.) across
           each episode segment's (start_ms, end_ms) window into each split folder.
        3. Hardlinks/moves split files to final staged directories.
        """
        safe_stem = sanitize_filename(mkv_path.stem) or "rip"
        scope = f"p{os.getpid()}_t{threading.get_ident() % 10000}"
        scratch_split_dir = self.config.scratch_dir / f"split_{safe_stem}_{scope}"
        shutil.rmtree(scratch_split_dir, ignore_errors=True)
        scratch_split_dir.mkdir(parents=True, exist_ok=True)
        register_active_scratch(scratch_split_dir)

        try:

            def _invoke_split_ts(ranges_arg):
                try:
                    return self.split_by_timestamps(
                        mkv_path=mkv_path,
                        time_ranges=ranges_arg,
                        output_dir=scratch_split_dir,
                        output_prefix="seg",
                        progress_callback=progress_callback,
                        current_pct=base_pct,
                    )
                except TypeError:
                    return self.split_by_timestamps(
                        mkv_path=mkv_path, time_ranges=ranges_arg, output_dir=scratch_split_dir, output_prefix="seg"
                    )

            if segment_time_ranges:
                time_str_ranges = [
                    (ms_to_mkvmerge_timestamp(start_ms), ms_to_mkvmerge_timestamp(end_ms))
                    for start_ms, end_ms in segment_time_ranges
                ]
                split_mkvs = _invoke_split_ts(time_str_ranges)
            elif segment_chapter_splits and probe.chapters:
                # Deprecated: convert chapter splits into timestamp ranges to force true-keyframe stdout parsing
                split_times = (
                    [0]
                    + [c.start_time_ms for c in probe.chapters if c.id in segment_chapter_splits]
                    + [int(probe.duration_seconds * 1000)]
                )
                time_str_ranges = [
                    (ms_to_mkvmerge_timestamp(split_times[i]), ms_to_mkvmerge_timestamp(split_times[i + 1]))
                    for i in range(len(split_times) - 1)
                ]
                split_mkvs = _invoke_split_ts(time_str_ranges)
            else:
                ranges = [
                    (ms_to_mkvmerge_timestamp(t["start_ms"]), ms_to_mkvmerge_timestamp(t["end_ms"]))
                    for t in (segment_targets or [])
                    if "start_ms" in t and "end_ms" in t
                ]
                split_mkvs = _invoke_split_ts(ranges)

            staged_files = []

            # Locate all source role SRTs (checking source_subs_dir, mkv_path.parent, and scratch)
            search_dirs = [d for d in [source_subs_dir, mkv_path.parent, scratch_split_dir] if d and d.exists()]
            available_role_srts: dict[str, Path] = {}

            for s_dir in search_dirs:
                for role_name in self.config.suite_roles:
                    candidate = s_dir / role_name
                    if candidate.exists() and role_name not in available_role_srts:
                        available_role_srts[role_name] = candidate

            # If no role SRTs were found in directories, attempt full extraction to scratch
            if not available_role_srts and probe.subtitle_tracks:
                self.sub_mgr.extract_full_suite(mkv_path, probe, scratch_split_dir, progress_callback=progress_callback)
                for role_name in self.config.suite_roles:
                    candidate = scratch_split_dir / role_name
                    if candidate.exists():
                        available_role_srts[role_name] = candidate

            # Snapshot source role SRTs into scratch_split_dir so in-place segment 0 slicing never overwrites full SRTs
            for role_name, src_srt in list(available_role_srts.items()):
                snap_srt = scratch_split_dir / f"_full_{role_name}"
                if src_srt.resolve() != snap_srt.resolve():
                    shutil.copy2(str(src_srt), str(snap_srt))
                    available_role_srts[role_name] = snap_srt

            # Process each segment
            total_segments = max(1, min(len(split_mkvs), len(segment_targets or [])))
            for idx, split_item in enumerate(split_mkvs):
                if idx >= len(segment_targets):
                    break
                pct = base_pct + ((idx + 1) / total_segments) * (max_pct - base_pct)
                target_info = segment_targets[idx]
                if progress_callback and callable(progress_callback):
                    progress_callback(
                        (
                            f"[Step 4/5 • Episode Split ({idx + 1}/{total_segments})] Slicing subtitles "
                            f"({target_info.get('stem', '')})"
                        ),
                        pct,
                    )
                dest_dir = staging_root / target_info["rel_dir"]
                dest_dir.mkdir(parents=True, exist_ok=True)

                if isinstance(split_item, tuple):
                    split_file, actual_start_ms, actual_end_ms = split_item
                else:
                    split_file = split_item
                    actual_start_ms = target_info.get("start_ms")
                    actual_end_ms = target_info.get("end_ms")

                target_mkv = dest_dir / f"{target_info['stem']}.mkv"
                shutil.move(str(split_file), str(target_mkv))
                staged_files.append(target_mkv)

                # Slice all available role SRTs across the segment's true keyframe window
                # strictly preserving canonical v1.7.0 subtitle provenance (no Master <-> Auto cross-copy)
                if actual_start_ms is not None and actual_end_ms is not None:
                    for role_name, src_srt in available_role_srts.items():
                        dest_srt = dest_dir / role_name
                        self.sub_mgr.slice_srt(src_srt, actual_start_ms, actual_end_ms, dest_srt)
                    if getattr(self.config, "inject_srt_into_mkv", True) and str(
                        getattr(self.config, "subtitle_delivery_mode", "both") or "both"
                    ).lower() in ("both", "inject_only"):
                        self.sub_mgr.inject_role_srts_into_mkv(target_mkv, dest_dir)

            return staged_files
        finally:
            unregister_active_scratch(scratch_split_dir)
            try:
                shutil.rmtree(scratch_split_dir, ignore_errors=True)
            except OSError:
                pass

    def merge_srt_parts(
        self,
        srt_parts_with_offsets_ms: list[tuple[Path, int]],
        output_srt: Path,
    ) -> bool:
        """Merges multiple sequential SRT parts into a single continuous SRT with cumulative millisecond offsets."""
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
            blocks = re.split(r"\n\s*\n", content.strip())
            for block in blocks:
                lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
                if len(lines) < 2:
                    continue
                time_line_idx = -1
                for idx, line in enumerate(lines):
                    if "-->" in line:
                        time_line_idx = idx
                        break
                if time_line_idx == -1:
                    continue
                t_match = re.search(
                    r"(\d+:\d+:\d+[,\.]\d+)\s*-->\s*(\d+:\d+:\d+[,\.]\d+)(.*)$",
                    lines[time_line_idx],
                )
                if not t_match:
                    continue
                s_ms = timestamp_to_ms(t_match.group(1)) + shift
                e_ms = max(s_ms + 50, timestamp_to_ms(t_match.group(2)) + shift)
                trailing = (t_match.group(3) or "").rstrip()
                text_lines = lines[time_line_idx + 1 :]
                if not text_lines:
                    continue
                new_time_line = f"{ms_to_timestamp(s_ms)} --> {ms_to_timestamp(e_ms)}{trailing}"
                merged_blocks.append(f"{cue_index}\n{new_time_line}\n" + "\n".join(text_lines))
                cue_index += 1

        if not any_source_found or not merged_blocks:
            return False

        output_srt.parent.mkdir(parents=True, exist_ok=True)
        output_srt.write_text("\n\n".join(merged_blocks) + "\n", encoding="utf-8")
        return True

    def merge_mkv_parts(
        self,
        part_mkvs: list[Path],
        output_mkv: Path,
        part_subs_dirs: list[Path] | None = None,
        part_durations_ms: list[int] | None = None,
        progress_callback: Callable[[str, float], None] | None = None,
    ) -> Path:
        """Losslessly concatenates split episode MKV parts (`pt1 + pt2 + ...`) via `mkvmerge` `+` append mode
        and merges any matching sidecar role SRTs with cumulative timestamp offsets."""
        valid_parts = [Path(p) for p in (part_mkvs or []) if p and Path(p).exists()]
        if len(valid_parts) < 2:
            raise ValueError("merge_mkv_parts requires at least 2 existing MKV part files.")

        safe_stem = sanitize_filename(output_mkv.stem) or "merged"
        scope = f"p{os.getpid()}_t{threading.get_ident() % 10000}"
        scratch_merge_dir = self.config.scratch_dir / f"merge_{safe_stem}_{scope}"
        shutil.rmtree(scratch_merge_dir, ignore_errors=True)
        scratch_merge_dir.mkdir(parents=True, exist_ok=True)
        register_active_scratch(scratch_merge_dir)

        try:
            # Resolve cumulative part durations BEFORE touching output_mkv (in case output_mkv overwrites part 0)
            durations_ms: list[int] = []
            if part_durations_ms and len(part_durations_ms) >= len(valid_parts):
                durations_ms = [max(0, int(d)) for d in part_durations_ms[: len(valid_parts)]]
            else:
                prober = Prober(self.config)
                for p_mkv in valid_parts:
                    p_info = prober.probe(p_mkv)
                    durations_ms.append(max(0, round(p_info.duration_seconds * 1000.0)))

            offsets_ms: list[int] = []
            running_ms = 0
            for dur in durations_ms:
                offsets_ms.append(running_ms)
                running_ms += dur

            # Snapshot source role SRTs into scratch before writing into output_mkv.parent
            role_snapshots: dict[str, list[tuple[Path, int]]] = {}
            if part_subs_dirs:
                for p_idx, subs_dir in enumerate(part_subs_dirs[: len(valid_parts)]):
                    if not subs_dir or not Path(subs_dir).exists():
                        continue
                    off_ms = offsets_ms[p_idx] if p_idx < len(offsets_ms) else 0
                    for role_name in self.config.suite_roles:
                        cand_srt = Path(subs_dir) / role_name
                        if cand_srt.exists() and cand_srt.stat().st_size > 0:
                            snap_srt = scratch_merge_dir / f"p{p_idx}_{role_name}"
                            shutil.copy2(str(cand_srt), str(snap_srt))
                            role_snapshots.setdefault(role_name, []).append((snap_srt, off_ms))

            tmp_out = scratch_merge_dir / "stitched_out.mkv"
            cmd: list[str] = [self.config.mkvmerge_path, "-o", str(tmp_out), str(valid_parts[0])]
            for extra_part in valid_parts[1:]:
                cmd.extend(["+", str(extra_part)])

            def _merge_hb(elapsed: float):
                if progress_callback and callable(progress_callback):
                    progress_callback(f"Stitching split MKV parts ({int(elapsed)}s elapsed)...", 92.0)

            res = self.config.run_cmd(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                timeout=600,
                heartbeat_callback=_merge_hb,
            )
            if res.returncode not in (0, 1) or not tmp_out.exists():
                raise RuntimeError(f"mkvmerge lossless part stitch failed: {getattr(res, 'stderr', '')}")

            output_mkv.parent.mkdir(parents=True, exist_ok=True)
            if output_mkv.exists():
                try:
                    output_mkv.unlink()
                except OSError:
                    pass
            shutil.move(str(tmp_out), str(output_mkv))

            for role_name, snap_entries in role_snapshots.items():
                self.merge_srt_parts(snap_entries, output_mkv.parent / role_name)
            if (
                role_snapshots
                and getattr(self.config, "inject_srt_into_mkv", True)
                and str(getattr(self.config, "subtitle_delivery_mode", "both") or "both").lower()
                in ("both", "inject_only")
            ):
                self.sub_mgr.inject_role_srts_into_mkv(output_mkv, output_mkv.parent)

            return output_mkv
        finally:
            unregister_active_scratch(scratch_merge_dir)
            try:
                shutil.rmtree(scratch_merge_dir, ignore_errors=True)
            except OSError:
                pass
