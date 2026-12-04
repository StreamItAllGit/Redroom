# @module: redroom.core.config_scratch
# @purpose: Scratch path locking, orphan sweeping, safe file unlink, and console log timestamping.
# @depends-on: contextlib, json, os, re, shutil, threading, time, datetime, pathlib, config_priority
# @exports: safe_unlink, register_active_scratch, unregister_active_scratch, clean_scratch_and_orphans
"""Scratch registration, orphan cleanup, safe unlink, and console log formatting."""

import contextlib
import json
import os
import re
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from redroom.core.config_priority import is_pid_alive

_ACTIVE_SCRATCH_LOCK = threading.Lock()
_ACTIVE_SCRATCH_PATHS: set[str] = set()
_PID_TAG_RE = re.compile(r"_p(\d+)_")
_CONSOLE_TS_PREFIX_RE = re.compile(r"^\[\d{2}:\d{2}:\d{2}\]")

_EPHEMERAL_EXTS = {".wav", ".sup", ".sub", ".idx", ".ass", ".vtt", ".tmp", ".bak"}
_SCRATCH_DIR_PREFIXES = (
    "lens_sheets_",
    "split_",
    "merge_",
    "ai_frames_",
    "ai_asr_",
    "ai_sheet_",
    "ai_subocr_",
    "ai_forensic_sandbox_",
)


def safe_unlink(path: Path | None, retries: int = 2, delay: float = 0.04) -> bool:
    """Safely unlinks a file path without raising PermissionError ([WinError 32]) or FileNotFoundError."""
    if path is None:
        return False
    target = Path(path)
    attempts = max(1, int(retries))
    for attempt in range(attempts):
        try:
            target.unlink(missing_ok=True)
            return True
        except OSError:
            if attempt + 1 < attempts and delay > 0:
                time.sleep(delay)
    return False


def register_active_scratch(*paths: Path | None) -> None:
    """Marks scratch files or directories as actively in use so manual cleanup skips them."""
    with _ACTIVE_SCRATCH_LOCK:
        for p in paths:
            if p is not None:
                try:
                    _ACTIVE_SCRATCH_PATHS.add(str(Path(p).resolve()))
                except OSError:
                    _ACTIVE_SCRATCH_PATHS.add(str(p))


def unregister_active_scratch(*paths: Path | None) -> None:
    """Unmarks scratch files or directories once an extraction or OCR step finishes."""
    with _ACTIVE_SCRATCH_LOCK:
        for p in paths:
            if p is not None:
                try:
                    _ACTIVE_SCRATCH_PATHS.discard(str(Path(p).resolve()))
                except OSError:
                    _ACTIVE_SCRATCH_PATHS.discard(str(p))


def is_scratch_path_active(entry: Path) -> bool:
    """Returns True if `entry` is registered as active in-process or owned by another live Redroom PID."""
    try:
        resolved = str(entry.resolve())
    except OSError:
        resolved = str(entry)
    with _ACTIVE_SCRATCH_LOCK:
        if resolved in _ACTIVE_SCRATCH_PATHS:
            return True
    m = _PID_TAG_RE.search(entry.name)
    if m:
        owner_pid = int(m.group(1))
        if owner_pid != os.getpid() and is_pid_alive(owner_pid):
            return True
    return False


def _is_work_dir_actively_locked(w_dir: Path) -> bool:
    """Returns True if a staging `[work-*]` directory holds an `.in_progress.lock` owned by a live PID."""
    lock_file = w_dir / ".in_progress.lock"
    if not lock_file.exists():
        return False
    try:
        data = json.loads(lock_file.read_text(encoding="utf-8"))
        lock_pid = int(data.get("pid", 0))
        if lock_pid > 0 and is_pid_alive(lock_pid):
            return True
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        with contextlib.suppress(OSError):
            if time.time() - lock_file.stat().st_mtime < 60.0:
                return True
    return False


def format_console_log(msg: str, level: str = "INFO") -> str:
    """Formats a console/terminal output line with `[HH:MM:SS] [LEVEL]` timestamp prefix."""
    if not msg:
        return ""
    stripped = msg.lstrip("\r\n")
    if _CONSOLE_TS_PREFIX_RE.match(stripped):
        return msg
    ts = datetime.now().strftime("%H:%M:%S")
    lvl = (level or "INFO").upper()
    return f"[{ts}] [{lvl}] {msg}"


def format_console_timestamp(msg: str) -> str:
    """Prepends `[HH:MM:SS]` to a message if not already timestamped."""
    if not msg:
        return ""
    stripped = msg.lstrip("\r\n")
    if _CONSOLE_TS_PREFIX_RE.match(stripped):
        return msg
    ts = datetime.now().strftime("%H:%M:%S")
    return f"[{ts}] {msg}"


def _sweep_scratch_dir(
    scratch_dir: Path, now: float, max_age_seconds: float, dry_run: bool, removed_paths: list[str]
) -> tuple[int, int, int]:
    files_removed = 0
    dirs_removed = 0
    bytes_freed = 0
    if not scratch_dir or not scratch_dir.exists():
        return (0, 0, 0)
    with contextlib.suppress(OSError):
        for entry in list(scratch_dir.iterdir()):
            try:
                st = entry.stat()
                age = max(0.0, now - st.st_mtime)
            except OSError:
                continue

            if entry.is_file():
                if is_scratch_path_active(entry):
                    continue
                ext = entry.suffix.lower()
                name_lower = entry.name.lower()
                is_ephemeral = ext in _EPHEMERAL_EXTS or (
                    ext == ".srt"
                    and ("_master.srt" in name_lower or "_seg_" in name_lower or name_lower.startswith("temp_"))
                )
                if is_ephemeral and (max_age_seconds <= 0.0 or age >= max_age_seconds):
                    f_size = st.st_size
                    if not dry_run:
                        try:
                            entry.unlink(missing_ok=True)
                        except OSError:
                            continue
                    files_removed += 1
                    bytes_freed += f_size
                    removed_paths.append(str(entry))

            elif entry.is_dir():
                if is_scratch_path_active(entry):
                    continue
                d_name = entry.name.lower()
                if d_name.startswith(_SCRATCH_DIR_PREFIXES) and (max_age_seconds <= 0.0 or age >= max_age_seconds):
                    dir_bytes = sum(f.stat().st_size for f in entry.rglob("*") if f.is_file())
                    if not dry_run:
                        shutil.rmtree(entry, ignore_errors=True)
                    dirs_removed += 1
                    bytes_freed += dir_bytes
                    removed_paths.append(str(entry))
    return (files_removed, dirs_removed, bytes_freed)


def _sweep_staging_work_dirs(
    staging_dir: Path | None, now: float, max_age_seconds: float, dry_run: bool, removed_paths: list[str]
) -> tuple[int, int]:
    dirs_removed = 0
    bytes_freed = 0
    if not staging_dir or not staging_dir.exists():
        return (0, 0)
    with contextlib.suppress(OSError):
        work_dirs = [
            d for d in staging_dir.rglob("*") if d.is_dir() and re.search(r"\[work-[0-9a-fA-F]+(?:_s\d+)?\]$", d.name)
        ]
        for w_dir in work_dirs:
            if _is_work_dir_actively_locked(w_dir):
                continue
            try:
                st = w_dir.stat()
                age = max(0.0, now - st.st_mtime)
            except OSError:
                continue

            meta_file = w_dir / ".staged_meta.json"
            has_mkv = any(f.suffix.lower() == ".mkv" for f in w_dir.glob("*.mkv"))
            is_abandoned = (not meta_file.exists() or not has_mkv) and (
                max_age_seconds <= 0.0 or age >= max_age_seconds
            )
            if is_abandoned:
                dir_bytes = sum(f.stat().st_size for f in w_dir.rglob("*") if f.is_file())
                if not dry_run:
                    for f in w_dir.rglob("*"):
                        if f.is_file():
                            with contextlib.suppress(OSError):
                                f.unlink(missing_ok=True)
                    shutil.rmtree(w_dir, ignore_errors=True)
                dirs_removed += 1
                bytes_freed += dir_bytes
                removed_paths.append(str(w_dir))
    return (dirs_removed, bytes_freed)


def clean_scratch_and_orphans(
    scratch_dir: Path, staging_dir: Path | None = None, max_age_hours: float = 12.0, dry_run: bool = False
) -> dict[str, Any]:
    """Sweeps orphaned temporary files in scratch_dir and abandoned work directories in staging_dir."""
    now = time.time()
    max_age_seconds = max(0.0, float(max_age_hours) * 3600.0)
    removed_paths: list[str] = []

    files_removed, s_dirs_removed, s_bytes_freed = _sweep_scratch_dir(
        scratch_dir, now, max_age_seconds, dry_run, removed_paths
    )
    w_dirs_removed, w_bytes_freed = _sweep_staging_work_dirs(staging_dir, now, max_age_seconds, dry_run, removed_paths)
    dirs_removed = s_dirs_removed + w_dirs_removed
    bytes_freed = s_bytes_freed + w_bytes_freed

    return {
        "files_removed": files_removed,
        "dirs_removed": dirs_removed,
        "scratch_files_removed": files_removed,
        "orphan_dirs_removed": dirs_removed,
        "bytes_freed": bytes_freed,
        "removed_paths": removed_paths,
    }
