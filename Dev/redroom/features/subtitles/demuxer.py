# @module: redroom.features.subtitles.demuxer
# @purpose: Single-pass and telemetry-monitored mkvextract demuxing helpers.
# @depends-on: os, re, subprocess, threading, collections.abc, pathlib, typing, config, prober
# @exports: MKVEXTRACT_PROGRESS_RE, parse_mkvextract_progress, raw_scratch_path_for_track, batch_demux_tracks
"""MKV subtitle track demuxing with liveness watchdog, EMA I/O telemetry, and batch extraction."""

from __future__ import annotations

import os
import re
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

MKVEXTRACT_PROGRESS_RE = re.compile(r"Progress:\s*(\d+)%", re.IGNORECASE)


def parse_mkvextract_progress(line: str) -> int | None:
    """Parse ``Progress: XX%`` lines emitted by mkvextract and return percentage ``0..100``."""
    if not line:
        return None
    match = MKVEXTRACT_PROGRESS_RE.search(line)
    if not match:
        return None
    return max(0, min(100, int(match.group(1))))


def raw_scratch_path_for_track(config: RedroomConfig, mkv_path: Path, track: TrackInfo) -> Path | None:
    """Build a PID/thread-isolated scratch output path for a subtitle track based on codec."""
    codec = (track.codec or "").lower()
    scratch_dir = config.scratch_dir
    scratch_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = sanitize_filename(mkv_path.stem) or "rip"
    scope = f"p{os.getpid()}_t{threading.get_ident() % 10000}"

    if "subrip" in codec or "text" in codec or "utf8" in codec:
        ext = ".srt"
    elif any(k in codec for k in ("ssa", "ass", "substation", "vtt", "webvtt")):
        ext = ".vtt" if "vtt" in codec else ".ass"
    elif "vobsub" in codec:
        ext = ".sub"
    elif "pgs" in codec or "hdmv" in codec:
        ext = ".sup"
    else:
        return None
    return scratch_dir / f"{safe_stem}_{scope}_track_{track.id}{ext}"


def format_eta(rem_seconds: float) -> str:
    """Format remaining seconds as a compact ETA string for demux telemetry."""
    rem_i = max(0, round(rem_seconds))
    if rem_i <= 0:
        return ""
    if rem_i >= 3600:
        hours = rem_i // 3600
        mins = (rem_i % 3600) // 60
        return f" | ETA ~{hours}h {mins:02d}m"
    if rem_i >= 60:
        mins = rem_i // 60
        secs = rem_i % 60
        return f" | ETA ~{mins}m {secs:02d}s"
    return f" | ETA ~{rem_i}s"


def _format_telemetry_update(
    label_prefix: str,
    state: dict[str, Any],
    telem: dict[str, Any],
    mkv_size_bytes: int,
    current_pct: float,
    progress_span: float,
) -> tuple[str, float]:
    """Update EMA throughput state and build the human-readable demux progress message."""
    elapsed = float(telem.get("elapsed", 0.0) or 0.0)
    read_bytes = int(telem.get("read_bytes", 0) or 0)
    read_mbps = float(telem.get("read_mbps", 0.0) or 0.0)

    if read_mbps > 0.01:
        state["ema_mbps"] = read_mbps if state["ema_mbps"] <= 0.01 else (0.30 * read_mbps) + (0.70 * state["ema_mbps"])
    state["low_io_ticks"] = int(state["low_io_ticks"]) + 1 if read_mbps < 0.35 else 0

    io_pct_exact = min(99.5, (read_bytes / mkv_size_bytes) * 100.0) if (mkv_size_bytes > 0 and read_bytes > 0) else 0.0
    effective_pct_exact = max(float(state["stdout_pct"]), io_pct_exact)
    effective_pct_int = min(99, int(effective_pct_exact))

    bytes_part = ""
    if mkv_size_bytes >= 100 * 1024 * 1024 and read_bytes > 0:
        bytes_part = f" ({read_bytes / (1024**3):.1f}/{mkv_size_bytes / (1024**3):.1f} GB)"

    speed_part = f" @ {read_mbps:.1f} MB/s" if read_mbps >= 0.05 else ""
    eta_part = ""
    if int(state["low_io_ticks"]) >= 5 and effective_pct_int < 99:
        eta_part = " | waiting on disk I/O..."
    elif mkv_size_bytes > 0 and state["ema_mbps"] >= 0.25 and read_bytes < mkv_size_bytes:
        rem_mb = max(0.0, (mkv_size_bytes - read_bytes) / (1024 * 1024))
        eta_part = format_eta(rem_mb / max(0.25, float(state["ema_mbps"])))
    elif effective_pct_exact >= 1.0 and elapsed >= 2.0 and int(state["low_io_ticks"]) < 3:
        eta_part = format_eta(max(0.0, (elapsed / effective_pct_exact) * (100.0 - effective_pct_exact)))

    mapped = current_pct + (effective_pct_exact / 100.0) * progress_span
    msg = f"{label_prefix}: {effective_pct_int}% demuxed{bytes_part}{speed_part}{eta_part} [{int(elapsed)}s]"
    return msg, mapped


def run_mkvextract_with_telemetry(
    config: RedroomConfig,
    cmd: list[str],
    mkv_path: Path,
    watched_paths: list[Path],
    label_prefix: str,
    progress_callback: Callable[[str, float], None] | None,
    current_pct: float,
    progress_span: float = 8.0,
    parse_progress_fn: Callable[[str], int | None] = parse_mkvextract_progress,
) -> subprocess.CompletedProcess[Any]:
    """Run mkvextract with Liveness Watchdog, stdout Progress parsing, and EMA-smoothed I/O ETA."""
    try:
        mkv_size_bytes = mkv_path.stat().st_size if mkv_path.exists() else 0
    except OSError:
        mkv_size_bytes = 0

    state: dict[str, Any] = {"stdout_pct": 0.0, "ema_mbps": 0.0, "low_io_ticks": 0}

    def _on_line(line: str) -> None:
        parsed = parse_progress_fn(line)
        if parsed is not None:
            state["stdout_pct"] = max(float(state["stdout_pct"]), float(parsed))
            if progress_callback and callable(progress_callback):
                mapped = current_pct + (state["stdout_pct"] / 100.0) * progress_span
                progress_callback(f"{label_prefix}: {int(state['stdout_pct'])}% demuxed", mapped)

    def _on_telemetry(telem: dict[str, Any]) -> None:
        if progress_callback and callable(progress_callback):
            msg, mapped = _format_telemetry_update(
                label_prefix, state, telem, mkv_size_bytes, current_pct, progress_span
            )
            progress_callback(msg, mapped)

    def _demux_hb(elapsed: float) -> None:
        if progress_callback and callable(progress_callback):
            progress_callback(
                f"{label_prefix}: working [{int(elapsed)}s]...",
                min(current_pct + progress_span, current_pct + elapsed * 0.05),
            )

    try:
        return config.run_cmd(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stall_timeout=config.stall_timeout_seconds,
            watched_paths=watched_paths,
            line_callback=_on_line,
            telemetry_callback=_on_telemetry,
            heartbeat_callback=_demux_hb,
        )
    except TypeError:
        try:
            return config.run_cmd(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=300, heartbeat_callback=_demux_hb
            )
        except TypeError:
            return config.run_cmd(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def batch_demux_tracks(
    config: RedroomConfig,
    mkv_path: Path,
    tracks: list[TrackInfo],
    raw_scratch_fn: Callable[[Path, TrackInfo], Path | None],
    run_mkvextract_fn: Callable[..., subprocess.CompletedProcess[Any]],
    log_fn: Callable[[str], None],
    progress_callback: Callable[[str, float], None] | None = None,
    current_pct: float = 75.0,
    progress_span: float = 5.0,
    role_summary: str = "",
) -> dict[int, Path]:
    """Demux multiple subtitle tracks from an MKV container in a single sequential mkvextract pass."""
    demux_plan: list[tuple[TrackInfo, Path]] = []
    seen_ids: set[int] = set()
    for trk in tracks:
        if trk.id in seen_ids:
            continue
        raw_out = raw_scratch_fn(mkv_path, trk)
        if raw_out is not None:
            seen_ids.add(trk.id)
            demux_plan.append((trk, raw_out))

    if not demux_plan:
        return {}

    cmd = [config.mkvextract_path, str(mkv_path), "tracks"]
    watched: list[Path] = []
    active_to_register: list[Path] = []
    for trk, raw_out in demux_plan:
        cmd.append(f"{trk.id}:{raw_out}")
        watched.append(raw_out)
        active_to_register.append(raw_out)
        if raw_out.suffix.lower() == ".sub":
            idx_p = raw_out.with_suffix(".idx")
            watched.append(idx_p)
            active_to_register.append(idx_p)

    register_active_scratch(*active_to_register)
    roles_note = f" ({role_summary})" if role_summary else ""
    label_prefix = f"[Step 4/5 • Sidecar Batch Demux: {len(demux_plan)} tracks{roles_note}] Demuxing streams"
    log_fn(
        f"  [Subtitles] Single-pass batch demuxing {len(demux_plan)} subtitle tracks "
        f"({', '.join('#' + str(t.id) for t, _ in demux_plan)}){roles_note}..."
    )
    if progress_callback and callable(progress_callback):
        progress_callback(f"{label_prefix}...", current_pct)

    results: dict[int, Path] = {}
    try:
        res = run_mkvextract_fn(
            cmd=cmd,
            mkv_path=mkv_path,
            track=demux_plan[0][0],
            watched_paths=watched,
            label_prefix=label_prefix,
            progress_callback=progress_callback,
            current_pct=current_pct,
            progress_span=progress_span,
        )
        if res.returncode in (0, 1):
            for trk, raw_out in demux_plan:
                if raw_out.exists() and raw_out.stat().st_size > 0:
                    if raw_out.suffix.lower() == ".sub" and not raw_out.with_suffix(".idx").exists():
                        continue
                    results[trk.id] = raw_out
    except subprocess.TimeoutExpired:
        log_fn(f"  [Warning] Batch mkvextract stalled for {config.stall_timeout_seconds}s on {mkv_path.name}")

    for trk, raw_out in demux_plan:
        if trk.id not in results:
            stale_idx: Path | None = raw_out.with_suffix(".idx") if raw_out.suffix.lower() == ".sub" else None
            unregister_active_scratch(raw_out, stale_idx)
            safe_unlink(raw_out)
            safe_unlink(stale_idx)

    return results
