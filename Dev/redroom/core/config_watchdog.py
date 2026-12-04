# @module: redroom.core.config_watchdog
# @purpose: Multi-signal liveness watchdog and streaming pipe readers for child subprocesses.
# @depends-on: contextlib, os, re, subprocess, threading, time, collections.abc, pathlib, typing, config_priority
# @exports: start_stream_readers, probe_watched_files, run_watchdog_loop
"""Multi-signal subprocess liveness watchdog and async pipe readers."""

import contextlib
import os
import re
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.core.config_priority import enforce_process_priority, get_process_io_bytes


def start_stream_readers(
    proc: Any, line_callback: Callable[[str], None] | None, encoding: str, errors: str
) -> tuple[threading.Thread, threading.Thread, list[bytes], list[bytes], dict[str, int], threading.Lock]:
    """Starts daemon stdout/stderr reader threads tracking byte progress and line callbacks."""
    stdout_chunks: list[bytes] = []
    stderr_chunks: list[bytes] = []
    stream_state = {"stdout_bytes": 0, "stderr_bytes": 0}
    state_lock = threading.Lock()

    def _reader(pipe: Any, is_stdout: bool) -> None:
        if pipe is None:
            return
        buf = b""
        try:
            with contextlib.suppress(OSError):
                fd = pipe.fileno()
                while True:
                    chunk = os.read(fd, 1024)
                    if not chunk:
                        break
                    with state_lock:
                        if is_stdout:
                            stdout_chunks.append(chunk)
                            stream_state["stdout_bytes"] += len(chunk)
                        else:
                            stderr_chunks.append(chunk)
                            stream_state["stderr_bytes"] += len(chunk)
                    if line_callback and callable(line_callback):
                        buf += chunk
                        parts = re.split(b"[\r\n]+", buf)
                        buf = parts[-1]
                        for raw_line in parts[:-1]:
                            if raw_line:
                                with contextlib.suppress(Exception):
                                    line_callback(raw_line.decode(encoding, errors=errors).strip())
                if buf and line_callback and callable(line_callback):
                    with contextlib.suppress(Exception):
                        line_callback(buf.decode(encoding, errors=errors).strip())
        finally:
            with contextlib.suppress(OSError):
                pipe.close()

    t_out = threading.Thread(target=_reader, args=(proc.stdout, True), daemon=True)
    t_err = threading.Thread(target=_reader, args=(proc.stderr, False), daemon=True)
    t_out.start()
    t_err.start()
    return t_out, t_err, stdout_chunks, stderr_chunks, stream_state, state_lock


def probe_watched_files(watched_paths: list[Path] | None) -> tuple[int, int]:
    """Returns `(total_size, max_mtime_ns)` across watched output files."""
    total_size = 0
    max_mtime = 0
    for wp in watched_paths or []:
        with contextlib.suppress(OSError):
            p = Path(wp)
            if p.exists():
                st = p.stat()
                total_size += st.st_size
                if st.st_mtime_ns > max_mtime:
                    max_mtime = st.st_mtime_ns
    return (total_size, max_mtime)


def _kill_for_abort(proc: Any) -> bool:
    with contextlib.suppress(OSError):
        proc.kill()
        proc.wait(timeout=1.5)
    return True


def run_watchdog_loop(
    config: Any,
    proc: Any,
    args: list[str],
    exe_name: str,
    cmd_detail: str,
    priority_override: Any,
    watched_paths: list[Path] | None,
    effective_stall_timeout: float,
    heartbeat_interval: float,
    heartbeat_callback: Callable[[float], None] | None,
    telemetry_callback: Callable[[dict[str, Any]], None] | None,
    external_activity_probe: Callable[[], float] | None,
    stream_state: dict[str, int],
    state_lock: threading.Lock,
) -> bool:
    """Polls stream, watched-file, and Win32 I/O counters until completion, abort, or stall timeout."""
    start_time = time.monotonic()
    last_activity_time = start_time
    last_tick_time = start_time
    prev_stream_bytes = 0
    prev_file_sig = probe_watched_files(watched_paths)
    prev_read_bytes, prev_write_bytes = get_process_io_bytes(proc.pid)
    recent_read_speeds: list[tuple[float, float]] = []
    interval = max(0.05, float(heartbeat_interval))

    while proc.poll() is None:
        if config.abort_subprocesses:
            return _kill_for_abort(proc)
        time.sleep(interval)
        if proc.poll() is not None:
            break
        if config.abort_subprocesses:
            return _kill_for_abort(proc)
        if os.name == "nt":
            enforce_process_priority(proc.pid, config.get_effective_process_priority(priority_override))

        now = time.monotonic()
        dt = max(0.001, now - last_tick_time)
        last_tick_time = now
        elapsed = now - start_time

        with state_lock:
            curr_stream_bytes = stream_state["stdout_bytes"] + stream_state["stderr_bytes"]
        curr_file_sig = probe_watched_files(watched_paths)
        curr_read_bytes, curr_write_bytes = get_process_io_bytes(proc.pid)

        sig_stream = curr_stream_bytes > prev_stream_bytes
        sig_files = curr_file_sig != prev_file_sig
        sig_io = (curr_read_bytes > prev_read_bytes) or (curr_write_bytes > prev_write_bytes)

        inst_read_mbps = (max(0, curr_read_bytes - prev_read_bytes) / (1024.0 * 1024.0)) / dt
        recent_read_speeds = [
            (t_s, s_v) for t_s, s_v in [*recent_read_speeds, (now, inst_read_mbps)] if now - t_s <= 3.0
        ]
        read_mbps = sum(s_v for _, s_v in recent_read_speeds) / max(1, len(recent_read_speeds))

        prev_stream_bytes = curr_stream_bytes
        prev_file_sig = curr_file_sig
        if curr_read_bytes > 0 or curr_write_bytes > 0:
            prev_read_bytes = curr_read_bytes
            prev_write_bytes = curr_write_bytes

        if sig_stream or sig_files or sig_io:
            last_activity_time = now
        if external_activity_probe and callable(external_activity_probe):
            with contextlib.suppress(Exception):
                ext_ts = float(external_activity_probe() or 0.0)
                if ext_ts > last_activity_time:
                    last_activity_time = min(now, ext_ts)

        idle_seconds = now - last_activity_time
        if effective_stall_timeout and idle_seconds >= effective_stall_timeout:
            with contextlib.suppress(OSError):
                proc.kill()
                proc.wait(timeout=2.0)
            config.log_to_file(
                f"[Subprocess Timeout] [Stall Watchdog] '{exe_name}' stalled with 0 I/O and 0 output "
                f"for {effective_stall_timeout}s (total elapsed {elapsed:.1f}s). Args: {cmd_detail}",
                level="ERROR",
            )
            raise subprocess.TimeoutExpired(cmd=args, timeout=effective_stall_timeout)

        if telemetry_callback and callable(telemetry_callback):
            with contextlib.suppress(Exception):
                telemetry_callback(
                    {
                        "elapsed": elapsed,
                        "idle_seconds": idle_seconds,
                        "read_bytes": prev_read_bytes,
                        "write_bytes": prev_write_bytes,
                        "read_mbps": read_mbps,
                        "file_bytes": curr_file_sig[0],
                    }
                )
        elif heartbeat_callback and callable(heartbeat_callback):
            with contextlib.suppress(Exception):
                heartbeat_callback(elapsed)
    return False
