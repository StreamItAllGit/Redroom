# @module: redroom.core.config_subprocess
# @purpose: Tracked subprocess execution, command summarization, and active-process telemetry.
# @depends-on: contextlib, os, subprocess, sys, threading, time, collections.abc, pathlib, typing
# @exports: summarize_cmd_detail, log_subprocess_result, terminate_active_subprocesses_for, run_subprocess_cmd
"""Subprocess execution, lifecycle tracking, and telemetry helpers."""

import contextlib
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.core.config_priority import CREATE_NO_WINDOW, enforce_process_priority
from redroom.core.config_watchdog import run_watchdog_loop, start_stream_readers


def _resolve_popen_cls() -> Any:
    cfg_mod = sys.modules.get("redroom.core.config")
    sub_mod = getattr(cfg_mod, "subprocess", subprocess) if cfg_mod is not None else subprocess
    return getattr(sub_mod, "Popen", subprocess.Popen)


def summarize_cmd_detail(args: list[Any]) -> str:
    """Builds a compact, safe summary of subprocess CLI arguments for live UI telemetry."""
    if not args or len(args) <= 1:
        return ""
    tokens: list[str] = []
    skip_next_prompt = False
    for raw_arg in list(args[1:8]):
        s = str(raw_arg or "").strip()
        if not s:
            continue
        if skip_next_prompt:
            tokens.append(f"<prompt {len(s)} chars>")
            skip_next_prompt = False
            continue
        if s in ("-p", "--print", "--prompt"):
            tokens.append(s)
            skip_next_prompt = True
            continue
        if len(s) > 120:
            tokens.append(f"<{len(s)} chars>")
            continue
        if ("\\" in s or "/" in s) and not s.startswith("-"):
            with contextlib.suppress(Exception):
                s = Path(s).name or s
        if len(s) > 48:
            s = s[:45] + "..."
        tokens.append(s)
    return " ".join(tokens)[:110]


def log_subprocess_result(config: Any, args: list[str], res: subprocess.CompletedProcess[Any]) -> None:
    """Logs unexpected non-zero subprocess exit codes and stderr snippets to persistent logs."""
    if not args or config.abort_subprocesses:
        return
    exe_name = Path(str(args[0])).name.lower()
    is_mkvtoolnix = "mkvmerge" in exe_name or "mkvextract" in exe_name
    allowed_codes = (0, 1) if is_mkvtoolnix else (0,)
    if res.returncode not in allowed_codes:
        raw_err = getattr(res, "stderr", None) or getattr(res, "stdout", None) or ""
        err_str = (
            raw_err.decode("utf-8", errors="replace").strip() if isinstance(raw_err, bytes) else str(raw_err).strip()
        )
        snippet = err_str[:500].replace("\r", " ").replace("\n", " | ")
        arg_summary = summarize_cmd_detail(args)
        config.log_to_file(
            f"[Subprocess Warning] '{exe_name}' exited with code {res.returncode}. "
            f"Args: {arg_summary} | Output: {snippet}",
            level="WARNING",
        )


def get_active_subprocesses_for(config: Any) -> list[dict[str, Any]]:
    """Returns live telemetry for all currently running child media/AI subprocesses."""
    now = time.monotonic()
    active_list: list[dict[str, Any]] = []
    with config._proc_lock:
        stale_pids: list[int] = []
        live_pids = {int(p.pid) for p in config._active_procs if p.poll() is None and getattr(p, "pid", None)}
        for pid, meta in list(config._active_proc_meta.items()):
            if pid not in live_pids:
                stale_pids.append(pid)
                continue
            started = float(meta.get("started_monotonic", now))
            active_list.append(
                {
                    "pid": pid,
                    "exe": str(meta.get("exe") or "subprocess"),
                    "detail": str(meta.get("detail") or ""),
                    "elapsed_sec": round(max(0.0, now - started), 1),
                }
            )
        for sp in stale_pids:
            config._active_proc_meta.pop(sp, None)
    active_list.sort(key=lambda item: float(item.get("elapsed_sec", 0.0)), reverse=True)
    return active_list


def terminate_active_subprocesses_for(config: Any) -> int:
    """Terminates all tracked child subprocesses cleanly on cancel or shutdown."""
    config.abort_subprocesses = True
    with config._proc_lock:
        procs = list(config._active_procs)
    terminated = 0
    for proc in procs:
        with contextlib.suppress(OSError):
            if proc.poll() is None:
                proc.kill()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=1.5)
                terminated += 1
    with config._proc_lock:
        config._active_procs.clear()
        config._active_proc_meta.clear()
    if terminated > 0:
        config.log_to_file(
            f"[Subprocess Lifecycle] Terminated {terminated} active child subprocess(es) on cancel/shutdown.",
            level="INFO",
        )
    return terminated


def _register_proc(config: Any, proc: Any, exe_name: str, cmd_detail: str) -> int:
    proc_pid = int(getattr(proc, "pid", 0) or 0)
    with config._proc_lock:
        config._active_procs.add(proc)
        if proc_pid:
            config._active_proc_meta[proc_pid] = {
                "exe": exe_name,
                "detail": cmd_detail,
                "started_monotonic": time.monotonic(),
            }
    return proc_pid


def _unregister_proc(config: Any, proc: Any, proc_pid: int) -> None:
    with config._proc_lock:
        config._active_procs.discard(proc)
        if proc_pid:
            config._active_proc_meta.pop(proc_pid, None)


def _start_post_spawn_priority_enforcer(proc: Any, config: Any, priority_override: Any) -> None:
    if os.name != "nt":
        return

    def _enforcer() -> None:
        for delay_s in (0.04, 0.12, 0.25, 0.50):
            time.sleep(delay_s)
            if proc.poll() is not None:
                return
            enforce_process_priority(proc.pid, config.get_effective_process_priority(priority_override))

    threading.Thread(target=_enforcer, daemon=True).start()


def _run_cmd_simple(
    config: Any,
    args: list[str],
    exe_name: str,
    cmd_detail: str,
    creationflags: int,
    priority_override: Any,
    heartbeat_callback: Callable[[float], None] | None,
    heartbeat_interval: float,
    kwargs: dict[str, Any],
) -> subprocess.CompletedProcess[Any]:
    wall_timeout = kwargs.pop("timeout", None)
    check = bool(kwargs.pop("check", False))
    input_data = kwargs.pop("input", None)
    if kwargs.pop("capture_output", False):
        kwargs["stdout"] = subprocess.PIPE
        kwargs["stderr"] = subprocess.PIPE

    proc = _resolve_popen_cls()(args, creationflags=creationflags, **kwargs)
    proc_pid = _register_proc(config, proc, exe_name, cmd_detail)
    _start_post_spawn_priority_enforcer(proc, config, priority_override)

    start_time = time.monotonic()
    done_event = threading.Event()
    comm_holder: dict[str, Any] = {}
    exc_holder: dict[str, BaseException] = {}

    def _comm_worker() -> None:
        try:
            out, err = proc.communicate(input=input_data, timeout=wall_timeout)
            comm_holder["out"] = out
            comm_holder["err"] = err
        except subprocess.TimeoutExpired as te:
            try:
                proc.kill()
                out_t, err_t = proc.communicate()
            except OSError:
                out_t, err_t = None, None
            te.stdout = out_t
            te.stderr = err_t
            exc_holder["err"] = te
        except BaseException as ex:
            with contextlib.suppress(OSError):
                proc.kill()
                proc.wait(timeout=1.0)
            exc_holder["err"] = ex
        finally:
            done_event.set()

    worker = threading.Thread(target=_comm_worker, daemon=True)
    worker.start()

    interval = max(0.05, float(heartbeat_interval))
    while not done_event.wait(timeout=interval):
        if config.abort_subprocesses:
            with contextlib.suppress(OSError):
                proc.kill()
        elif os.name == "nt" and proc.poll() is None:
            enforce_process_priority(proc.pid, config.get_effective_process_priority(priority_override))
        if heartbeat_callback and callable(heartbeat_callback):
            with contextlib.suppress(Exception):
                heartbeat_callback(time.monotonic() - start_time)

    worker.join()
    _unregister_proc(config, proc, proc_pid)

    if "err" in exc_holder:
        err = exc_holder["err"]
        if isinstance(err, subprocess.TimeoutExpired):
            config.log_to_file(
                f"[Subprocess Timeout] '{exe_name}' timed out after {err.timeout}s. Args: {cmd_detail}",
                level="ERROR",
            )
        raise err

    retcode = proc.poll()
    if retcode is None:
        retcode = -1
    if check and retcode != 0:
        raise subprocess.CalledProcessError(retcode, args, output=comm_holder.get("out"), stderr=comm_holder.get("err"))
    res = subprocess.CompletedProcess(
        args=args, returncode=retcode, stdout=comm_holder.get("out"), stderr=comm_holder.get("err")
    )
    if not config.abort_subprocesses:
        config._log_subprocess_result(args, res)
    return res


def _run_cmd_watchdog(
    config: Any,
    args: list[str],
    exe_name: str,
    cmd_detail: str,
    creationflags: int,
    priority_override: Any,
    heartbeat_callback: Callable[[float], None] | None,
    heartbeat_interval: float,
    line_callback: Callable[[str], None] | None,
    telemetry_callback: Callable[[dict[str, Any]], None] | None,
    watched_paths: list[Path] | None,
    stall_timeout: float | None,
    external_activity_probe: Callable[[], float] | None,
    kwargs: dict[str, Any],
) -> subprocess.CompletedProcess[Any]:
    wall_timeout = kwargs.pop("timeout", None)
    effective_stall_timeout = (
        float(stall_timeout)
        if stall_timeout is not None
        else (float(wall_timeout) if wall_timeout is not None else float(config.stall_timeout_seconds))
    )
    want_text = bool(
        kwargs.pop("text", False) or kwargs.pop("universal_newlines", False) or kwargs.get("encoding") is not None
    )
    encoding = kwargs.pop("encoding", None) or "utf-8"
    errors = kwargs.pop("errors", None) or "replace"
    kwargs.pop("capture_output", None)
    kwargs.pop("stdout", None)
    kwargs.pop("stderr", None)

    proc = _resolve_popen_cls()(
        args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=creationflags, **kwargs
    )
    proc_pid = _register_proc(config, proc, exe_name, cmd_detail)
    _start_post_spawn_priority_enforcer(proc, config, priority_override)
    t_out, t_err, stdout_chunks, stderr_chunks, stream_state, state_lock = start_stream_readers(
        proc, line_callback, encoding, errors
    )

    was_aborted = False
    try:
        was_aborted = run_watchdog_loop(
            config,
            proc,
            args,
            exe_name,
            cmd_detail,
            priority_override,
            watched_paths,
            effective_stall_timeout,
            heartbeat_interval,
            heartbeat_callback,
            telemetry_callback,
            external_activity_probe,
            stream_state,
            state_lock,
        )
    finally:
        _unregister_proc(config, proc, proc_pid)

    t_out.join(timeout=1.0)
    t_err.join(timeout=1.0)
    raw_stdout = b"".join(stdout_chunks)
    raw_stderr = b"".join(stderr_chunks)
    out_val: Any = raw_stdout.decode(encoding, errors=errors) if want_text else raw_stdout
    err_val: Any = raw_stderr.decode(encoding, errors=errors) if want_text else raw_stderr

    res: subprocess.CompletedProcess[Any] = subprocess.CompletedProcess(
        args=args,
        returncode=proc.returncode if proc.returncode is not None else (-15 if was_aborted else 0),
        stdout=out_val,
        stderr=err_val,
    )
    if not was_aborted:
        config._log_subprocess_result(args, res)
    return res


def run_subprocess_cmd(
    config: Any,
    args: list[str],
    heartbeat_callback: Callable[[float], None] | None = None,
    heartbeat_interval: float = 1.0,
    line_callback: Callable[[str], None] | None = None,
    telemetry_callback: Callable[[dict[str, Any]], None] | None = None,
    watched_paths: list[Path] | None = None,
    stall_timeout: float | None = None,
    external_activity_probe: Callable[[], float] | None = None,
    **kwargs: Any,
) -> subprocess.CompletedProcess[Any]:
    """Runs a subprocess with configured Win32 priority and optional multi-signal liveness watchdog."""
    if config.abort_subprocesses:
        empty_out: Any = "" if kwargs.get("text") else b""
        return subprocess.CompletedProcess(args, returncode=-2, stdout=empty_out, stderr=empty_out)

    allow_console_window = bool(kwargs.pop("allow_console_window", False))
    priority_override = kwargs.pop("priority_override", None)
    eff_priority = config.get_effective_process_priority(priority_override)
    creationflags = int(kwargs.pop("creationflags", 0) or 0)
    if os.name == "nt":
        creationflags |= eff_priority
        if not allow_console_window:
            creationflags |= CREATE_NO_WINDOW
            if "startupinfo" not in kwargs:
                si = subprocess.STARTUPINFO()
                si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
                si.wShowWindow = 0
                kwargs["startupinfo"] = si

    exe_name = Path(str(args[0])).name if args else "cmd"
    cmd_detail = summarize_cmd_detail(args)
    use_watchdog = (
        stall_timeout is not None or line_callback is not None or telemetry_callback is not None or bool(watched_paths)
    )
    if not use_watchdog:
        return _run_cmd_simple(
            config,
            args,
            exe_name,
            cmd_detail,
            creationflags,
            priority_override,
            heartbeat_callback,
            heartbeat_interval,
            kwargs,
        )
    return _run_cmd_watchdog(
        config,
        args,
        exe_name,
        cmd_detail,
        creationflags,
        priority_override,
        heartbeat_callback,
        heartbeat_interval,
        line_callback,
        telemetry_callback,
        watched_paths,
        stall_timeout,
        external_activity_probe,
        kwargs,
    )
