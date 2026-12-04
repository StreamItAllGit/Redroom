# @module: redroom.core.config_priority
# @purpose: Win32 process priority classes, process-tree I/O counters, and PID liveness checks.
# @depends-on: ctypes, os, threading, typing
# @exports: CREATE_NO_WINDOW, NORMAL_PRIORITY_CLASS, VALID_TASK_PRIORITIES, enforce_process_priority
"""Win32 priority enforcement, process-tree I/O counters, and PID liveness helpers."""

import ctypes
import os
import threading
from typing import Any

IDLE_PRIORITY_CLASS = 0x00000040
NORMAL_PRIORITY_CLASS = 0x00000020
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
ABOVE_NORMAL_PRIORITY_CLASS = 0x00008000
HIGH_PRIORITY_CLASS = 0x00000080
CREATE_NO_WINDOW = 0x08000000
PROCESS_SET_INFORMATION = 0x0200
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259

_PRIORITY_TLS = threading.local()

PRIORITY_NAME_TO_FLAG: dict[str, int] = {
    "low": IDLE_PRIORITY_CLASS,
    "idle": IDLE_PRIORITY_CLASS,
    "below_normal": BELOW_NORMAL_PRIORITY_CLASS,
    "background": BELOW_NORMAL_PRIORITY_CLASS,
    "normal": NORMAL_PRIORITY_CLASS,
    "above_normal": ABOVE_NORMAL_PRIORITY_CLASS,
    "high": ABOVE_NORMAL_PRIORITY_CLASS,
}

VALID_TASK_PRIORITIES = ("low", "below_normal", "normal", "above_normal", "high")


class _Win32IoCounters(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    ]


def _iter_process_tree_pids(root_pid: int) -> list[int]:
    """Returns `[root_pid, *descendant_pids]` so launcher stubs and child workers are covered."""
    base = int(root_pid)
    pids: list[int] = [base]
    try:
        import psutil

        for child in psutil.Process(base).children(recursive=True):
            cpid = int(child.pid)
            if cpid > 0 and cpid not in pids:
                pids.append(cpid)
    except Exception:
        return [base]
    return pids


def get_process_io_bytes(pid: int) -> tuple[int, int]:
    """Queries Win32 GetProcessIoCounters for `(ReadTransferCount, WriteTransferCount)` across a process tree."""
    if os.name != "nt" or not pid or pid <= 0:
        return (0, 0)
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.GetProcessIoCounters.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Win32IoCounters)]
        kernel32.GetProcessIoCounters.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int

        total_read = 0
        total_write = 0
        for target_pid in _iter_process_tree_pids(int(pid)):
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, int(target_pid))
            if not handle:
                continue
            try:
                counters = _Win32IoCounters()
                if kernel32.GetProcessIoCounters(handle, ctypes.byref(counters)):
                    total_read += int(counters.ReadTransferCount)
                    total_write += int(counters.WriteTransferCount)
            finally:
                kernel32.CloseHandle(handle)
        return (total_read, total_write)
    except Exception:
        return (0, 0)


def is_pid_alive(pid: int) -> bool:
    """Checks whether an OS process ID is currently alive."""
    if not pid or int(pid) <= 0:
        return False
    if os.name == "nt":
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
            kernel32.GetExitCodeProcess.restype = ctypes.c_int
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_int

            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, int(pid))
            if not handle:
                return False
            try:
                exit_code = ctypes.c_uint32(0)
                ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
                return bool(ok and exit_code.value == STILL_ACTIVE)
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def enforce_process_priority(pid: int, desired_priority: int) -> bool:
    """Enforces Win32 priority class on a running child PID and any descendant worker PIDs."""
    if os.name != "nt" or not pid or int(pid) <= 0 or not desired_priority:
        return False
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.GetPriorityClass.argtypes = [ctypes.c_void_p]
        kernel32.GetPriorityClass.restype = ctypes.c_uint32
        kernel32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel32.SetPriorityClass.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int

        access = PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION
        any_ok = False
        for target_pid in _iter_process_tree_pids(int(pid)):
            handle = kernel32.OpenProcess(access, 0, int(target_pid))
            if not handle:
                continue
            try:
                current = kernel32.GetPriorityClass(handle)
                if current and current != int(desired_priority):
                    if kernel32.SetPriorityClass(handle, ctypes.c_uint32(int(desired_priority))):
                        any_ok = True
                elif current == int(desired_priority):
                    any_ok = True
            finally:
                kernel32.CloseHandle(handle)
        return any_ok
    except Exception:
        return False


def resolve_priority_flag(priority: Any, default_flag: int = NORMAL_PRIORITY_CLASS) -> int:
    """Resolves a priority name or Win32 int flag to a priority class constant."""
    if isinstance(priority, int):
        return priority
    key = str(priority or "").strip().lower().replace(" ", "_").replace("-", "_")
    return PRIORITY_NAME_TO_FLAG.get(key, default_flag)


def get_effective_process_priority(config: Any, priority_override: Any = None) -> int:
    """Returns effective Win32 priority class from override, thread-local scope, or config."""
    if priority_override is not None:
        return resolve_priority_flag(priority_override, config.process_priority)
    tls_flag = getattr(_PRIORITY_TLS, "priority_flag", None)
    if isinstance(tls_flag, int):
        return tls_flag
    return int(config.process_priority)


def set_scoped_priority_override(config: Any, priority: Any | None) -> int | None:
    """Sets or clears a thread-local subprocess priority override for scheduled jobs."""
    prev = getattr(_PRIORITY_TLS, "priority_flag", None)
    if priority is None:
        _PRIORITY_TLS.priority_flag = None
    else:
        _PRIORITY_TLS.priority_flag = resolve_priority_flag(priority, config.process_priority)
    return prev


def apply_process_priority(config: Any, priority: Any, persist: bool = True) -> int:
    """Updates configured subprocess priority and applies it to running child processes."""
    if isinstance(priority, int):
        config.process_priority = priority
        if priority == IDLE_PRIORITY_CLASS:
            config.process_priority_name = "low"
        elif priority == BELOW_NORMAL_PRIORITY_CLASS:
            config.process_priority_name = "below_normal"
        elif priority in (ABOVE_NORMAL_PRIORITY_CLASS, HIGH_PRIORITY_CLASS):
            config.process_priority_name = "high"
        else:
            config.process_priority_name = "normal"
    else:
        key = str(priority or "normal").strip().lower().replace(" ", "_").replace("-", "_")
        if key in ("low", "idle"):
            config.process_priority_name = "low"
            config.process_priority = IDLE_PRIORITY_CLASS
        elif key in ("background", "below_normal"):
            config.process_priority_name = "below_normal"
            config.process_priority = BELOW_NORMAL_PRIORITY_CLASS
        elif key == "above_normal":
            config.process_priority_name = "above_normal"
            config.process_priority = ABOVE_NORMAL_PRIORITY_CLASS
        elif key in ("high", "fast"):
            config.process_priority_name = "high"
            config.process_priority = ABOVE_NORMAL_PRIORITY_CLASS
        else:
            config.process_priority_name = "normal"
            config.process_priority = NORMAL_PRIORITY_CLASS
    with config._proc_lock:
        active_snapshot = list(config._active_procs)
    for proc in active_snapshot:
        if proc.poll() is None:
            enforce_process_priority(proc.pid, config.process_priority)
    if persist:
        config.save()
    return int(config.process_priority)
