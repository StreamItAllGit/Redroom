# @module: redroom.core.watcher
# @purpose: Dual-check automated background watcher with file stability and loop guards.
# @depends-on: contextlib, os, pathlib, threading, time, redroom.core.coexistence, redroom.core.watcher_debounce
# @exports: RipDebounceHandler, MediaWatcher
"""Dual-check automated background watcher with stability and backlog guards."""

import contextlib
import os
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

try:
    from watchdog.events import FileSystemEventHandler
    from watchdog.observers import Observer
except ImportError:

    class FileSystemEventHandler:
        pass

    class Observer:
        def schedule(self, *args, **kwargs):
            return None

        def start(self):
            return None

        def stop(self):
            return None

        def join(self):
            return None


from redroom.core.coexistence import is_sister_temp_or_meta_file
from redroom.core.config import CONFIG, RedroomConfig
from redroom.core.pipeline import MediaPipeline, StagedItem
from redroom.core.prober import Prober
from redroom.core.terminal import TerminalStatus
from redroom.core.watcher_debounce import emit_watcher_status, is_ignored_rip_path, process_ready_rip_file


class RipDebounceHandler(FileSystemEventHandler):
    """Tracks MakeMKV/rip candidate files across size stability and exclusive handle unlock checks."""

    _LOCK_LOG_INTERVAL_SEC: float = 120.0
    _WRITING_LOG_INTERVAL_SEC: float = 120.0

    def __init__(
        self,
        pipeline: MediaPipeline,
        on_staged_callback: Callable[[StagedItem], None] | None = None,
        auto_promote: bool = False,
        progress_callback: Callable[[str, float], None] | None = None,
        status_callback: Callable[[Path, str, str, float, StagedItem | None], None] | None = None,
        promote_callback: Callable[[StagedItem], Any] | None = None,
    ):
        super().__init__()
        self.pipeline = pipeline
        self.config = pipeline.config
        self.prober = Prober(self.config)
        self.on_staged_callback = on_staged_callback
        self.auto_promote = auto_promote
        self.progress_callback = progress_callback
        self.status_callback = status_callback
        self.promote_callback = promote_callback

        self._candidates: dict[Path, tuple[int, float]] = {}
        self._locked_log_ts: dict[Path, float] = {}
        self._writing_log_ts: dict[Path, float] = {}
        self._ready_queue: list[Path] = []
        self._ready_event = threading.Event()
        self._in_progress: set[Path] = set()
        self._completed_sources: set[Path] = set()
        self._completed_source_sizes: dict[str, int] = {}
        self._lock = threading.Lock()
        self._running = True
        self._stop_event = threading.Event()

        self._worker_thread = threading.Thread(target=self._debouncer_loop, daemon=True, name="RedroomWatcherTimer")
        self._pipeline_thread = threading.Thread(
            target=self._pipeline_worker_loop, daemon=True, name="RedroomWatcherPipeline"
        )
        self._worker_thread.start()
        self._pipeline_thread.start()

    @staticmethod
    def _norm_key(path: Path) -> str:
        return os.path.normcase(os.path.normpath(str(path)))

    def mark_completed(self, path: Path) -> None:
        """Marks `path` as already staged/handled so the watcher does not re-queue or re-match it unless modified."""
        with self._lock:
            self._mark_completed_locked(path)

    def _mark_completed_locked(self, path: Path) -> None:
        resolved = path.resolve() if path.exists() else path
        self._completed_sources.add(path)
        self._completed_sources.add(resolved)
        sz = -1
        try:
            if path.exists():
                sz = int(path.stat().st_size)
        except OSError:
            sz = -1
        self._completed_source_sizes[self._norm_key(path)] = sz
        self._completed_source_sizes[self._norm_key(resolved)] = sz
        self._candidates.pop(path, None)
        self._candidates.pop(resolved, None)

    def seed_completed_sources(self, paths: Iterable[Path]) -> int:
        """Pre-populates `_completed_sources` with already-staged source MKVs before startup backlog scanning."""
        seeded = 0
        with self._lock:
            for p in paths:
                if p is None:
                    continue
                self._mark_completed_locked(Path(p))
                seeded += 1
        return seeded

    def _is_completed_or_active_locked(self, path: Path, resolved: Path) -> bool:
        if path in self._in_progress or resolved in self._in_progress:
            return True
        n_raw = self._norm_key(path)
        n_res = self._norm_key(resolved)
        in_completed = (
            path in self._completed_sources
            or resolved in self._completed_sources
            or n_raw in self._completed_source_sizes
            or n_res in self._completed_source_sizes
        )
        if not in_completed:
            return False
        recorded_sz = self._completed_source_sizes.get(n_res, self._completed_source_sizes.get(n_raw, -1))
        if recorded_sz >= 0 and path.exists():
            with contextlib.suppress(OSError):
                curr_sz = int(path.stat().st_size)
                if curr_sz != recorded_sz:
                    self._completed_sources.discard(path)
                    self._completed_sources.discard(resolved)
                    self._completed_source_sizes.pop(n_raw, None)
                    self._completed_source_sizes.pop(n_res, None)
                    return False
        return True

    def _emit_status(
        self, path: Path, state: str, stage_text: str, pct: float = 0.0, staged_item: StagedItem | None = None
    ):
        emit_watcher_status(self.status_callback, path, state, stage_text, pct, staged_item)

    def _log(self, msg: str):
        if hasattr(self.pipeline, "log") and callable(self.pipeline.log):
            self.pipeline.log(msg)
        else:
            print(msg)

    def on_created(self, event):
        if not event.is_directory and event.src_path.lower().endswith(".mkv"):
            self._register_candidate(Path(event.src_path))

    def on_modified(self, event):
        if not event.is_directory and event.src_path.lower().endswith(".mkv"):
            self._register_candidate(Path(event.src_path))

    def _is_ignored_path(self, path: Path) -> bool:
        return is_ignored_rip_path(self.config, path)

    def _register_candidate(self, path: Path):
        if is_sister_temp_or_meta_file(path.name) or path.suffix.lower() != ".mkv":
            return
        if self._is_ignored_path(path):
            return

        with self._lock:
            resolved = path.resolve() if path.exists() else path
            if self._is_completed_or_active_locked(path, resolved):
                return
            try:
                curr_size = path.stat().st_size
            except OSError:
                curr_size = 1
            is_new = path not in self._candidates
            self._candidates[path] = (curr_size, time.time())
            if is_new:
                self._log(f"[Watcher] Registered candidate rip: {path.name} ({curr_size} bytes)")
        if is_new:
            self._emit_status(path, "queued", "⏳ Queued (Watcher)", 0.0, None)

    def _evaluate_candidate_tick_locked(
        self, path: Path, prev_size: int, last_changed: float, now: float, stability_duration: float
    ) -> Path | None:
        if not path.exists():
            del self._candidates[path]
            self._locked_log_ts.pop(path, None)
            self._writing_log_ts.pop(path, None)
            return None

        resolved = path.resolve()
        if self._is_completed_or_active_locked(path, resolved):
            del self._candidates[path]
            self._locked_log_ts.pop(path, None)
            self._writing_log_ts.pop(path, None)
            return None

        try:
            curr_size = path.stat().st_size
        except OSError:
            return None

        if curr_size != prev_size or curr_size == 0:
            self._candidates[path] = (curr_size, now)
            self._locked_log_ts.pop(path, None)
            last_w_log = self._writing_log_ts.get(path)
            if last_w_log is None or (now - last_w_log) >= self._WRITING_LOG_INTERVAL_SEC:
                self._writing_log_ts[path] = now
                self._log(f"[Watcher] File still writing ({curr_size} bytes), resetting timer: {path.name}")
            self._emit_status(path, "queued", "⏳ Writing to disk...", 0.0, None)
            return None

        elapsed = now - last_changed
        if elapsed < stability_duration:
            remaining = int(stability_duration - elapsed)
            debounce_pct = min(99.0, max(1.0, (elapsed / max(stability_duration, 1)) * 100.0))
            debounce_msg = f"[Watcher] Debouncing {path.name}: {remaining}s until stability lock check"
            self._emit_status(path, "queued", f"⏳ Stabilizing ({remaining}s)", debounce_pct, None)
            if TerminalStatus.is_tty():
                TerminalStatus.update(f"   ⏳ [{int(debounce_pct):3d}%] {debounce_msg}")
            return None

        if not self.prober.is_file_locked(path):
            self._in_progress.add(path)
            self._in_progress.add(resolved)
            del self._candidates[path]
            self._locked_log_ts.pop(path, None)
            self._writing_log_ts.pop(path, None)
            return path

        last_l_log = self._locked_log_ts.get(path)
        if last_l_log is None or (now - last_l_log) >= self._LOCK_LOG_INTERVAL_SEC:
            self._locked_log_ts[path] = now
            self._log(f"[Watcher] File {path.name} is still locked by writer process; waiting...")
        self._emit_status(path, "queued", "🔒 Waiting on writer lock...", 99.0, None)
        return None

    def _debouncer_loop(self):
        while self._running:
            stability_duration = float(getattr(self.config, "file_stability_seconds", 30) or 0)
            if self._stop_event.wait(timeout=5.0):
                break
            now = time.time()
            newly_ready: list[Path] = []
            with self._lock:
                for path, (prev_size, last_changed) in list(self._candidates.items()):
                    ready = self._evaluate_candidate_tick_locked(path, prev_size, last_changed, now, stability_duration)
                    if ready is not None:
                        newly_ready.append(ready)

            if newly_ready:
                if len(newly_ready) > 1 and hasattr(self.pipeline, "_order_standalone_before_compilations"):
                    newly_ready = self.pipeline._order_standalone_before_compilations(newly_ready)
                for r_path in newly_ready:
                    self._emit_status(r_path, "queued", "⏳ Queued (Ready)", 100.0, None)
                with self._lock:
                    for r_path in newly_ready:
                        if r_path not in self._ready_queue:
                            self._ready_queue.append(r_path)
                    if len(self._ready_queue) > 1 and hasattr(self.pipeline, "_order_standalone_before_compilations"):
                        self._ready_queue = self.pipeline._order_standalone_before_compilations(self._ready_queue)
                self._ready_event.set()

    def _pipeline_worker_loop(self) -> None:
        while self._running:
            self._ready_event.wait(timeout=1.0)
            if not self._running:
                break
            next_path: Path | None = None
            with self._lock:
                if self._ready_queue:
                    if len(self._ready_queue) > 1 and hasattr(self.pipeline, "_order_standalone_before_compilations"):
                        self._ready_queue = self.pipeline._order_standalone_before_compilations(self._ready_queue)
                    next_path = self._ready_queue.pop(0)
                if not self._ready_queue:
                    self._ready_event.clear()

            if next_path is None:
                continue
            if not self._running:
                with self._lock:
                    self._in_progress.discard(next_path)
                    if next_path.exists():
                        self._in_progress.discard(next_path.resolve())
                break
            self._process_ready_file(next_path)

        with self._lock:
            remaining = list(self._ready_queue)
            self._ready_queue.clear()
            for rem_p in remaining:
                self._in_progress.discard(rem_p)
                if rem_p.exists():
                    self._in_progress.discard(rem_p.resolve())

    def _process_ready_file(self, ready_path: Path) -> None:
        process_ready_rip_file(self, ready_path)

    def stop(self):
        self._running = False
        self._stop_event.set()
        self._ready_event.set()

    def join(self, timeout: float = 5.0):
        if self._worker_thread.is_alive() and threading.current_thread() is not self._worker_thread:
            self._worker_thread.join(timeout=timeout)
        if (
            hasattr(self, "_pipeline_thread")
            and self._pipeline_thread.is_alive()
            and threading.current_thread() is not self._pipeline_thread
        ):
            self._pipeline_thread.join(timeout=timeout)


class MediaWatcher:
    """Watches source MKV directories and hands off stabilized rips into `MediaPipeline`."""

    def __init__(
        self,
        config: RedroomConfig | None = None,
        on_staged_callback: Callable[[StagedItem], None] | None = None,
        auto_promote: bool = False,
        log_callback: Callable[[str], None] | None = None,
        progress_callback: Callable[[str, float], None] | None = None,
        status_callback: Callable[[Path, str, str, float, StagedItem | None], None] | None = None,
        pipeline: MediaPipeline | None = None,
        promote_callback: Callable[[StagedItem], bool] | None = None,
    ):
        self.config = config or (pipeline.config if pipeline is not None else CONFIG)
        self.pipeline = pipeline if pipeline is not None else MediaPipeline(self.config, log_callback=log_callback)
        self.handler = RipDebounceHandler(
            pipeline=self.pipeline,
            on_staged_callback=on_staged_callback,
            auto_promote=auto_promote,
            progress_callback=progress_callback,
            status_callback=status_callback,
            promote_callback=promote_callback,
        )
        self.observer = Observer()

    def seed_from_staging(self, extra_completed: Iterable[Path] | None = None) -> int:
        """Seeds already-staged `.staging` items into `_completed_sources`."""
        paths = []
        with contextlib.suppress(Exception):
            for st_item in self.pipeline.load_staged_items():
                if st_item.staged_dir and st_item.staged_dir.exists() and st_item.source_path:
                    paths.append(st_item.source_path)
        if extra_completed:
            paths.extend(p for p in extra_completed if p is not None)
        return self.handler.seed_completed_sources(paths)

    def _startup_backlog_scan(self, target_path: Path):
        """Scans watch directory on launch so pre-existing unstaged MKV files are queued immediately."""
        self.seed_from_staging()
        self.handler._log(f"[Watcher] Running initial backlog scan on {target_path}...")
        for f in self.pipeline.scan_source(Path(target_path)):
            self.handler._register_candidate(f)

    def start(self, watch_dir: Path | None = None, extra_completed: Iterable[Path] | None = None):
        self.config.reset_abort_flag()
        self.pipeline.cancel_requested = False
        seeded_count = self.seed_from_staging(extra_completed=extra_completed)
        target_dir = str(watch_dir or self.config.source_dir)
        self.observer.schedule(self.handler, path=target_dir, recursive=True)
        self.observer.start()
        if seeded_count > 0:
            self.pipeline.log(
                f"[Watcher] Active on {target_dir} ({seeded_count} already-staged item(s) preserved; watching "
                "for new rips)."
            )
        else:
            self.pipeline.log(f"[Watcher] Active and monitoring {target_dir} (30s stability + exclusive lock guard).")

        def _startup_scan():
            self.handler._log(f"[Watcher] Running initial backlog scan on {target_dir}...")
            for f in self.pipeline.scan_source(Path(target_dir)):
                if not self.handler._running:
                    break
                self.handler._register_candidate(f)

        threading.Thread(target=_startup_scan, daemon=True).start()

    def stop(self):
        self.pipeline.cancel_requested = True
        self.handler.stop()
        with self.handler._lock:
            had_active_watcher_job = bool(self.handler._in_progress)
        if had_active_watcher_job:
            self.config.terminate_active_subprocesses()
        if self.observer.is_alive():
            self.observer.stop()
            with contextlib.suppress(TypeError, RuntimeError):
                self.observer.join(timeout=2.0)
        self.handler.join(timeout=5.0)
        if had_active_watcher_job:
            self.config.reset_abort_flag()
        self.pipeline.log("[Watcher] Stopped.")
