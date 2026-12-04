# @module: redroom.features.subtitles.track_extractor
# @purpose: Per-track MKV subtitle extraction for text, ASS/VTT styled, and bitmap streams.
# @depends-on: os, shutil, subprocess, threading, collections.abc, pathlib, typing, config, prober
# @exports: extract_track_to_srt
"""Per-track subtitle extraction across SubRip, ASS/WebVTT, VobSub, and PGS streams."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.core.config import (
    RedroomConfig,
    register_active_scratch,
    safe_unlink,
    sanitize_filename,
    unregister_active_scratch,
)
from redroom.core.prober import TrackInfo


def _demux_single_stream(
    config: RedroomConfig,
    mkv_path: Path,
    track: TrackInfo,
    raw_out: Path,
    watched_paths: list[Path],
    log_msg: str,
    progress_msg: str,
    label_prefix: str,
    progress_span: float,
    run_mkvextract_fn: Callable[..., subprocess.CompletedProcess[Any]],
    log_fn: Callable[[str], None],
    progress_callback: Callable[[str, float], None] | None,
    current_pct: float,
) -> bool:
    """Invoke mkvextract for one stream and verify non-empty output."""
    log_fn(log_msg)
    if progress_callback and callable(progress_callback):
        progress_callback(progress_msg, current_pct)
    cmd = [config.mkvextract_path, str(mkv_path), "tracks", f"{track.id}:{raw_out}"]
    try:
        res = run_mkvextract_fn(
            cmd=cmd,
            mkv_path=mkv_path,
            track=track,
            watched_paths=watched_paths,
            label_prefix=label_prefix,
            progress_callback=progress_callback,
            current_pct=current_pct,
            progress_span=progress_span,
        )
        return bool(res.returncode in (0, 1) and raw_out.exists() and raw_out.stat().st_size > 0)
    except subprocess.TimeoutExpired:
        log_fn(f"  [Warning] mkvextract stalled for {config.stall_timeout_seconds}s on track #{track.id}")
        return False


def _extract_text_track(
    config: RedroomConfig,
    mkv_path: Path,
    track: TrackInfo,
    output_srt: Path,
    pre_demuxed: Path | None,
    run_mkvextract_fn: Callable[..., subprocess.CompletedProcess[Any]],
    log_fn: Callable[[str], None],
    progress_callback: Callable[[str, float], None] | None,
    current_pct: float,
) -> bool:
    """Extract or move a direct text subtitle track to ``output_srt``."""
    if pre_demuxed is not None and pre_demuxed.exists() and pre_demuxed.stat().st_size > 0:
        try:
            output_srt.parent.mkdir(parents=True, exist_ok=True)
            if output_srt.exists():
                safe_unlink(output_srt)
            shutil.move(str(pre_demuxed), str(output_srt))
            return output_srt.exists() and output_srt.stat().st_size > 0
        finally:
            unregister_active_scratch(pre_demuxed)
            safe_unlink(pre_demuxed)

    return _demux_single_stream(
        config=config,
        mkv_path=mkv_path,
        track=track,
        raw_out=output_srt,
        watched_paths=[output_srt],
        log_msg=f"  [Subtitles] Extracting text subtitle track #{track.id} ({track.codec}, {track.language})...",
        progress_msg=f"Extracting text subtitle track #{track.id} ({track.codec})",
        label_prefix=f"Demuxing text track #{track.id} ({track.codec})",
        progress_span=8.0,
        run_mkvextract_fn=run_mkvextract_fn,
        log_fn=log_fn,
        progress_callback=progress_callback,
        current_pct=current_pct,
    )


def _extract_styled_track(
    config: RedroomConfig,
    mkv_path: Path,
    track: TrackInfo,
    output_srt: Path,
    scratch_path: Path,
    pre_demuxed: Path | None,
    run_mkvextract_fn: Callable[..., subprocess.CompletedProcess[Any]],
    convert_styled_fn: Callable[[Path, Path], bool],
    log_fn: Callable[[str], None],
    progress_callback: Callable[[str, float], None] | None,
    current_pct: float,
) -> bool:
    """Extract an ASS/SSA/WebVTT track and convert it to SRT."""
    raw_styled = pre_demuxed if (pre_demuxed is not None and pre_demuxed.exists()) else scratch_path
    register_active_scratch(raw_styled)
    try:
        if pre_demuxed is None or not raw_styled.exists() or raw_styled.stat().st_size == 0:
            ok = _demux_single_stream(
                config=config,
                mkv_path=mkv_path,
                track=track,
                raw_out=raw_styled,
                watched_paths=[raw_styled],
                log_msg=(
                    f"  [Subtitles] Extracting styled subtitle track #{track.id} ({track.codec}, {track.language})..."
                ),
                progress_msg=f"Extracting styled subtitle track #{track.id} ({track.codec})",
                label_prefix=f"Demuxing styled track #{track.id} ({track.codec})",
                progress_span=6.0,
                run_mkvextract_fn=run_mkvextract_fn,
                log_fn=log_fn,
                progress_callback=progress_callback,
                current_pct=current_pct,
            )
            if not ok:
                return False
        return convert_styled_fn(raw_styled, output_srt)
    finally:
        unregister_active_scratch(raw_styled)
        safe_unlink(raw_styled)


def _extract_bitmap_track(
    config: RedroomConfig,
    mkv_path: Path,
    track: TrackInfo,
    output_srt: Path,
    scratch_path: Path,
    is_vobsub: bool,
    pre_demuxed: Path | None,
    run_mkvextract_fn: Callable[..., subprocess.CompletedProcess[Any]],
    ocr_bitmap_fn: Callable[..., bool],
    log_fn: Callable[[str], None],
    progress_callback: Callable[[str, float], None] | None,
    current_pct: float,
) -> bool:
    """Extract a VobSub or PGS bitmap subtitle stream and run OCR."""
    raw_bmp = pre_demuxed if (pre_demuxed is not None and pre_demuxed.exists()) else scratch_path
    raw_idx = raw_bmp.with_suffix(".idx") if is_vobsub else None
    watched = [raw_bmp, raw_idx] if raw_idx is not None else [raw_bmp]
    register_active_scratch(*watched)
    kind_label = "VobSub" if is_vobsub else "PGS"
    try:
        if pre_demuxed is None or not raw_bmp.exists() or raw_bmp.stat().st_size == 0:
            ok = _demux_single_stream(
                config=config,
                mkv_path=mkv_path,
                track=track,
                raw_out=raw_bmp,
                watched_paths=watched,
                log_msg=(
                    f"  [Subtitles] Demuxing {kind_label} bitmap stream #{track.id} "
                    f"({track.codec}, {track.language})..."
                ),
                progress_msg=f"Demuxing {kind_label} stream #{track.id}",
                label_prefix=f"Demuxing {kind_label} stream #{track.id}",
                progress_span=4.0,
                run_mkvextract_fn=run_mkvextract_fn,
                log_fn=log_fn,
                progress_callback=progress_callback,
                current_pct=current_pct,
            )
            if not ok:
                return False
        return ocr_bitmap_fn(raw_bmp, output_srt, progress_callback=progress_callback, current_pct=current_pct + 4.0)
    finally:
        unregister_active_scratch(*watched)
        safe_unlink(raw_bmp)
        safe_unlink(raw_idx)


def extract_track_to_srt(
    config: RedroomConfig,
    mkv_path: Path,
    track: TrackInfo,
    output_srt: Path,
    pre_demuxed_raw: dict[tuple[str, int], Path],
    run_mkvextract_fn: Callable[..., subprocess.CompletedProcess[Any]],
    convert_styled_fn: Callable[[Path, Path], bool],
    ocr_bitmap_fn: Callable[..., bool],
    log_fn: Callable[[str], None],
    progress_callback: Callable[[str, float], None] | None = None,
    current_pct: float = 30.0,
) -> bool:
    """Extract a single subtitle track and convert to SRT via OCR or ASS/VTT parser."""
    codec = track.codec.lower()
    scratch_dir = config.scratch_dir
    scratch_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = sanitize_filename(mkv_path.stem) or "rip"
    scope = f"p{os.getpid()}_t{threading.get_ident() % 10000}"
    pre_demuxed = pre_demuxed_raw.pop((str(mkv_path), track.id), None)

    if "subrip" in codec or "text" in codec or "utf8" in codec:
        return _extract_text_track(
            config, mkv_path, track, output_srt, pre_demuxed, run_mkvextract_fn, log_fn, progress_callback, current_pct
        )
    if any(k in codec for k in ("ssa", "ass", "substation", "vtt", "webvtt")):
        ext = ".vtt" if "vtt" in codec else ".ass"
        scratch_path = scratch_dir / f"{safe_stem}_{scope}_track_{track.id}{ext}"
        return _extract_styled_track(
            config,
            mkv_path,
            track,
            output_srt,
            scratch_path,
            pre_demuxed,
            run_mkvextract_fn,
            convert_styled_fn,
            log_fn,
            progress_callback,
            current_pct,
        )
    if "vobsub" in codec:
        scratch_path = scratch_dir / f"{safe_stem}_{scope}_track_{track.id}.sub"
        return _extract_bitmap_track(
            config,
            mkv_path,
            track,
            output_srt,
            scratch_path,
            True,
            pre_demuxed,
            run_mkvextract_fn,
            ocr_bitmap_fn,
            log_fn,
            progress_callback,
            current_pct,
        )
    if "pgs" in codec or "hdmv" in codec:
        scratch_path = scratch_dir / f"{safe_stem}_{scope}_track_{track.id}.sup"
        return _extract_bitmap_track(
            config,
            mkv_path,
            track,
            output_srt,
            scratch_path,
            False,
            pre_demuxed,
            run_mkvextract_fn,
            ocr_bitmap_fn,
            log_fn,
            progress_callback,
            current_pct,
        )
    return False
