# @module: redroom.core.watcher_debounce
# @purpose: Debounce path filtering, status emission, and single-file pipeline dispatch helpers for MediaWatcher
# @depends-on: contextlib, pathlib, typing, redroom.core.terminal
# @exports: is_ignored_rip_path, emit_watcher_status, process_ready_rip_file
"""Path-filtering and ready-file pipeline dispatch helpers for `MediaWatcher`."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.core.terminal import TerminalStatus


def is_ignored_rip_path(config: Any, path: Path) -> bool:
    """Returns True if `path` lies inside staging, processed, scratch, or dot-prefixed temp directories."""
    with contextlib.suppress(ValueError, OSError):
        if config.staging_dir and (path == config.staging_dir or config.staging_dir in path.parents):
            return True
        if config.processed_dir and (path == config.processed_dir or config.processed_dir in path.parents):
            return True
        if config.scratch_dir and (path == config.scratch_dir or config.scratch_dir in path.parents):
            return True

    try:
        if config.source_dir and (path == config.source_dir or config.source_dir in path.parents):
            check_parts = path.relative_to(config.source_dir).parts
        else:
            check_parts = path.parts
    except (ValueError, OSError):
        check_parts = path.parts

    ignored_names = {".staging", "processed", "_trash", "scratch", "temp"}
    for part in check_parts:
        part_lower = part.lower()
        if part_lower in ignored_names or (part.startswith(".") and part != "."):
            return True
    return False


def emit_watcher_status(
    status_callback: Callable[..., None] | None,
    path: Path,
    state: str,
    stage_text: str,
    pct: float = 0.0,
    staged_item: Any = None,
) -> None:
    """Best-effort UI/status callback dispatcher ignoring observer callback errors."""
    if status_callback and callable(status_callback):
        with contextlib.suppress(Exception):
            status_callback(path, state, stage_text, pct, staged_item)


def process_ready_rip_file(handler: Any, ready_path: Path) -> None:
    """Runs `MediaPipeline.process_file` and optional auto-promotion for one stabilized rip."""
    resolved = ready_path.resolve() if ready_path.exists() else ready_path
    try:
        TerminalStatus.finish()
        handler._log(f"[Watcher] File write complete & unlocked: {ready_path.name}. Starting pipeline...")
        handler._emit_status(ready_path, "processing", "🔍 [1/5] Probing container...", 5.0, None)
        last_logged_milestone = {"pct": -1}

        def _watcher_progress(msg: str, pct: float, cur_path: Path = ready_path) -> None:
            handler._emit_status(cur_path, "processing", msg, pct, None)
            if handler.progress_callback and callable(handler.progress_callback):
                with contextlib.suppress(Exception):
                    handler.progress_callback(f"[Watcher] {cur_path.name}: {msg}", pct)
            if TerminalStatus.is_tty():
                TerminalStatus.update(f"   ⏳ [{int(pct):3d}%] {cur_path.name}: {msg}")
            elif not handler.progress_callback:
                bucket = int(pct)
                if bucket in (10, 25, 50, 75, 90, 100) and bucket != last_logged_milestone["pct"]:
                    last_logged_milestone["pct"] = bucket
                    handler._log(f"[Watcher Progress] {cur_path.name}: {msg} ({bucket}%)")

        try:
            staged = handler.pipeline.process_file(ready_path, progress_callback=_watcher_progress)
        except TypeError:
            staged = handler.pipeline.process_file(ready_path)
        finally:
            TerminalStatus.finish()
        if staged:
            with handler._lock:
                handler._mark_completed_locked(ready_path)
            st_txt = "✅ Staged (Verified)" if staged.match_result.is_verified else "⚠️ Review Needed"
            handler._emit_status(ready_path, "staged", st_txt, 100.0, staged)
            if handler.on_staged_callback:
                handler.on_staged_callback(staged)
            if handler.auto_promote and staged.match_result.is_verified:
                handler._log(f"[Watcher] Hands-Free Auto-Promoting: {staged.staged_mkv.name}")
                if handler.promote_callback and callable(handler.promote_callback):
                    promote_res = handler.promote_callback(staged)
                    if promote_res != "queued" and bool(promote_res):
                        handler._emit_status(ready_path, "promoted", "🚀 Auto-Promoted", 100.0, staged)
                else:
                    handler.pipeline.promote_staged_item(staged)
                    handler._emit_status(ready_path, "promoted", "🚀 Auto-Promoted", 100.0, staged)
            if handler.progress_callback and callable(handler.progress_callback):
                with contextlib.suppress(Exception):
                    handler.progress_callback(f"[Watcher] Staged {ready_path.name}", 100.0)
        elif not handler._running or handler.pipeline.cancel_requested:
            handler._emit_status(ready_path, "cancelled", "⏹ Stopped", 0.0, None)
        else:
            handler._emit_status(ready_path, "skipped", "🔒 Skipped (Locked)", 0.0, None)
    except Exception as e:
        handler._log(f"[Watcher Error] Failed to process {ready_path.name}: {e}")
        handler._emit_status(ready_path, "failed", f"❌ Failed: {str(e)[:80]}", 0.0, None)
    finally:
        with handler._lock:
            handler._in_progress.discard(ready_path)
            handler._in_progress.discard(resolved)
