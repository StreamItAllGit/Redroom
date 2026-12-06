# @module: redroom.core.splitter
# @purpose: Lossless multi-episode and special compilation splitter using mkvmerge.
# @depends-on: contextlib, os, pathlib, re, shutil, subprocess, threading, redroom.core.splitter_mkv
# @exports: ms_to_mkvmerge_timestamp, LosslessSplitter
"""Lossless multi-episode and special compilation splitter using mkvmerge."""

import contextlib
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
from redroom.core.splitter_mkv import (
    compute_split_timeout,
    finalize_split_segments,
    merge_srt_parts_to_file,
    ms_to_mkvmerge_timestamp,
    prepare_role_srt_snapshots,
    snap_generated_keyframes,
)
from redroom.core.subtitles import SubtitleManager, timestamp_to_ms as timestamp_to_ms

_MKVMERGE_PROGRESS_RE = re.compile(r"Progress:\s*(\d{1,3})%", re.IGNORECASE)
_compute_split_timeout = compute_split_timeout


class LosslessSplitter:
    """Losslessly splits compilation MKVs and appends multi-part episodes via `mkvmerge`."""

    def __init__(self, config: RedroomConfig | None = None, log_callback: Callable[[str], None] | None = None):
        self.config = config or CONFIG
        self.sub_mgr = SubtitleManager(self.config, log_callback=log_callback)

    @staticmethod
    def compute_split_timeout(mkv_path: Path) -> int:
        return compute_split_timeout(mkv_path)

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
        split_timeout = compute_split_timeout(mkv_path)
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
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=split_timeout, line_callback=_on_line
        )
        if res.returncode not in (0, 1):
            raise RuntimeError(f"mkvmerge chapter split failed: {res.stderr}")
        return sorted(output_dir.glob(f"{output_prefix}-*.mkv"))

    def split_by_timestamps(
        self,
        mkv_path: Path,
        time_ranges: list[tuple[str, str]],
        output_dir: Path,
        output_prefix: str = "split_part",
        progress_callback: Callable[[str, float], None] | None = None,
        current_pct: float = 88.0,
    ) -> list[tuple[Path, int, int]]:
        """Splits an MKV losslessly using mkvmerge `--split parts:...` and parses keyframe split points."""
        output_dir.mkdir(parents=True, exist_ok=True)
        parts_spec = ",".join(
            f"{str(start).replace(',', '.')}-{str(end).replace(',', '.')}" for start, end in time_ranges
        )
        output_template = str(output_dir / f"{output_prefix}-%02d.mkv")
        split_timeout = compute_split_timeout(mkv_path)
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
        generated = sorted(output_dir.glob(f"{output_prefix}-*.mkv"))
        stdout_str = res.stdout if isinstance(getattr(res, "stdout", None), str) else ""
        return snap_generated_keyframes(generated, time_ranges, stdout_str)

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
        """Splits a compilation rip in NVMe scratch, slices role SRTs, and moves segments into staging."""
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
                    (ms_to_mkvmerge_timestamp(s_ms), ms_to_mkvmerge_timestamp(e_ms))
                    for s_ms, e_ms in segment_time_ranges
                ]
            elif segment_chapter_splits and probe.chapters:
                split_times = (
                    [0]
                    + [c.start_time_ms for c in probe.chapters if c.id in segment_chapter_splits]
                    + [int(probe.duration_seconds * 1000)]
                )
                time_str_ranges = [
                    (ms_to_mkvmerge_timestamp(split_times[i]), ms_to_mkvmerge_timestamp(split_times[i + 1]))
                    for i in range(len(split_times) - 1)
                ]
            else:
                time_str_ranges = [
                    (ms_to_mkvmerge_timestamp(t["start_ms"]), ms_to_mkvmerge_timestamp(t["end_ms"]))
                    for t in (segment_targets or [])
                    if "start_ms" in t and "end_ms" in t
                ]

            split_mkvs = _invoke_split_ts(time_str_ranges)
            available_role_srts = prepare_role_srt_snapshots(
                self.config, self.sub_mgr, mkv_path, probe, scratch_split_dir, source_subs_dir, progress_callback
            )
            eff_staging = staging_root if staging_root is not None else self.config.staging_dir
            return finalize_split_segments(
                self.config,
                self.sub_mgr,
                split_mkvs,
                list(segment_targets or []),
                eff_staging,
                available_role_srts,
                progress_callback,
                base_pct,
                max_pct,
            )
        finally:
            unregister_active_scratch(scratch_split_dir)
            with contextlib.suppress(OSError):
                shutil.rmtree(scratch_split_dir, ignore_errors=True)

    def merge_srt_parts(self, srt_parts_with_offsets_ms: list[tuple[Path, int]], output_srt: Path) -> bool:
        """Merges multiple sequential SRT parts into a continuous SRT with cumulative millisecond offsets."""
        return merge_srt_parts_to_file(srt_parts_with_offsets_ms, output_srt)

    def merge_mkv_parts(
        self,
        part_mkvs: list[Path],
        output_mkv: Path,
        part_subs_dirs: list[Path] | None = None,
        part_durations_ms: list[int] | None = None,
        progress_callback: Callable[[str, float], None] | None = None,
    ) -> Path:
        """Losslessly concatenates split MKV parts via `mkvmerge` append mode and merges role SRTs."""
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
            if part_durations_ms and len(part_durations_ms) >= len(valid_parts):
                durations_ms = [max(0, int(d)) for d in part_durations_ms[: len(valid_parts)]]
            else:
                prober = Prober(self.config)
                durations_ms = [max(0, round(prober.probe(p_mkv).duration_seconds * 1000.0)) for p_mkv in valid_parts]

            offsets_ms: list[int] = []
            running_ms = 0
            for dur in durations_ms:
                offsets_ms.append(running_ms)
                running_ms += dur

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
                with contextlib.suppress(OSError):
                    output_mkv.unlink()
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
            with contextlib.suppress(OSError):
                shutil.rmtree(scratch_merge_dir, ignore_errors=True)
