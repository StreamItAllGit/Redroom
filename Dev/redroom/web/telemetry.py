# @module: redroom.web.telemetry
# @purpose: System telemetry, non-blocking drive free-space strip, tool health, and dual-mode folder picker
# @depends-on: concurrent.futures, json, os, pathlib, psutil, re, shutil, socket, subprocess, threading, config
# @exports: SISTER_APPS, get_drive_strip, get_system_metrics, get_tool_health, browse_native_os_folder
"""System Telemetry, Non-Blocking Drive Free-Space Strip, Tool Health & Dual-Mode Folder Picker."""

import concurrent.futures
import json
import os
import re
import shutil
import socket
import string
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import psutil

from foundation_core.sandbox_seam import is_path_within_sandbox, resolve_sandbox_environment
from redroom.core.config import CREATE_NO_WINDOW, RedroomConfig

SISTER_APPS: list[dict[str, Any]] = [
    {"id": "housekeeping", "name": "Housekeeping", "icon": "🧹", "port": 5178, "accent": "#38bdf8"},
    {"id": "shadowlibrary", "name": "ShadowLibrary", "icon": "🟣", "port": 5179, "accent": "#a855f7"},
    {"id": "greenroom", "name": "Greenroom", "icon": "🟢", "port": 8420, "accent": "#10b981"},
]

_DRIVE_CACHE_LOCK = threading.Lock()
_DRIVE_CACHE_DATA: tuple[float, tuple[bool, str], list[dict[str, Any]]] = (0.0, (False, ""), [])
_NEGATIVE_SMB_CACHE: dict[str, float] = {}
_DRIVE_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="rr-drive")
_UNC_SEP_RE = re.compile(r"[\\/]+")


def _extract_unc_host(remote_path: str) -> str:
    tokens = [tok.strip() for tok in _UNC_SEP_RE.split((remote_path or "").strip()) if tok.strip()]
    return tokens[0] if tokens else ""


def _probe_smb_host_reachable(host: str, timeout: float = 0.85) -> bool:
    """Fast TCP :445 pre-flight with 20s negative cache so offline NAS drives never stall Win32 I/O threads."""
    if not host:
        return False
    key = host.lower()
    now = time.monotonic()
    with _DRIVE_CACHE_LOCK:
        if _NEGATIVE_SMB_CACHE.get(key, 0.0) > now:
            return False
    try:
        with socket.create_connection((host, 445), timeout=timeout):
            return True
    except OSError:
        with _DRIVE_CACHE_LOCK:
            _NEGATIVE_SMB_CACHE[key] = time.monotonic() + 20.0
        return False


def _discover_windows_mapped_network_drives() -> dict[str, str]:
    """Reads `HKCU\\Network` in Windows registry without touching disconnected SMB filesystems."""
    mapped: dict[str, str] = {}
    if os.name != "nt":
        return mapped
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Network") as net_key:
            idx = 0
            while True:
                try:
                    letter = winreg.EnumKey(net_key, idx)
                    idx += 1
                except OSError:
                    break
                try:
                    with winreg.OpenKey(net_key, letter) as sub:
                        remote_path, _ = winreg.QueryValueEx(sub, "RemotePath")
                        mapped[f"{letter.upper()}:"] = str(remote_path)
                except OSError:
                    continue
    except Exception:
        pass
    return mapped


def _stat_drive_usage(root_path: str) -> tuple[int, int, int]:
    usage = shutil.disk_usage(root_path)
    return int(usage.total), int(usage.used), int(usage.free)


def get_drive_strip(config: RedroomConfig | None = None, cache_ttl: float = 10.0) -> list[dict[str, Any]]:
    """Returns non-blocking Drive Free-Space pills for sandbox mounts or local volumes, libraries, and mapped NAS
    shares.
    """
    global _DRIVE_CACHE_DATA
    sandbox = resolve_sandbox_environment()
    cache_scope = (bool(sandbox.is_sandbox_active), str(sandbox.sandbox_root or ""))
    now = time.monotonic()
    with _DRIVE_CACHE_LOCK:
        cached_ts, cached_scope, cached_list = _DRIVE_CACHE_DATA
        if cached_list and cached_scope == cache_scope and (now - cached_ts) < cache_ttl:
            return cached_list

    role_by_drive: dict[str, list[str]] = {}
    if config is not None:
        for role_lbl, p_val in (
            ("Source", config.source_dir),
            ("Processed", config.processed_dir),
            ("Scratch", config.scratch_dir),
        ):
            try:
                if sandbox.is_sandbox_active and not is_path_within_sandbox(p_val, sandbox):
                    continue
                drv = Path(p_val).drive.upper()
                if drv and role_lbl not in role_by_drive.setdefault(drv, []):
                    role_by_drive[drv].append(role_lbl)
            except Exception:
                pass
        try:
            for lib_p in config.get_effective_media_libraries():
                if sandbox.is_sandbox_active and not is_path_within_sandbox(lib_p, sandbox):
                    continue
                drv = Path(lib_p).drive.upper()
                if drv and "Library" not in role_by_drive.setdefault(drv, []):
                    role_by_drive[drv].append("Library")
        except Exception:
            pass

    sandbox_roles: dict[str, str] = {}
    candidates: list[tuple[str, str, bool, str]] = []
    seen: set[str] = set()

    if sandbox.is_sandbox_active:
        for mount_spec in sandbox.mounts:
            if not mount_spec.is_enabled or mount_spec.directory_path is None:
                continue
            drv = (mount_spec.drive_mount or mount_spec.directory_path.drive or str(mount_spec.directory_path)).upper()
            if drv in seen:
                continue
            seen.add(drv)
            sandbox_roles[drv] = mount_spec.drive_role
            candidates.append((drv, str(mount_spec.directory_path), False, ""))
    elif os.name == "nt":
        mapped_unc = _discover_windows_mapped_network_drives()
        try:
            for part in psutil.disk_partitions(all=False):
                drv = Path(part.mountpoint).drive.upper() or part.mountpoint
                if drv in seen:
                    continue
                opts_low = (part.opts or "").lower()
                is_net = "remote" in opts_low or drv in mapped_unc
                seen.add(drv)
                candidates.append((drv, part.mountpoint, is_net, mapped_unc.get(drv, "")))
        except Exception:
            pass
        for drv, unc in sorted(mapped_unc.items()):
            if drv not in seen:
                seen.add(drv)
                candidates.append((drv, f"{drv}\\", True, unc))
        for drv in sorted(role_by_drive.keys()):
            if drv not in seen:
                seen.add(drv)
                candidates.append((drv, f"{drv}\\", drv in mapped_unc, mapped_unc.get(drv, "")))
    else:
        candidates.append(("/", "/", False, ""))

    results: list[dict[str, Any]] = []
    for drv_key, mount_root, is_net, unc in candidates:
        roles = list(role_by_drive.get(drv_key, []))
        sb_role = sandbox_roles.get(drv_key, "")
        if sb_role and sb_role not in roles:
            roles.append(sb_role)
        if is_net and unc:
            host = _extract_unc_host(unc)
            if host and not _probe_smb_host_reachable(host, timeout=0.85):
                results.append(
                    {
                        "drive": drv_key,
                        "driveRoot": drv_key,
                        "mount": mount_root,
                        "is_network": True,
                        "isNetwork": True,
                        "isSandbox": sandbox.is_sandbox_active,
                        "sandboxRole": sb_role,
                        "unc": unc,
                        "online": False,
                        "isOnline": False,
                        "free_gb": 0.0,
                        "used_gb": 0.0,
                        "total_gb": 0.0,
                        "freeBytes": 0,
                        "usedBytes": 0,
                        "totalBytes": 0,
                        "used_pct": 0.0,
                        "usedPct": 0.0,
                        "free_pct": 0.0,
                        "freePct": 0.0,
                        "roles": roles,
                        "health": "offline",
                        "health_state": "critical",
                        "healthStatus": "critical",
                    }
                )
                continue

        fut = _DRIVE_EXECUTOR.submit(_stat_drive_usage, mount_root)
        try:
            total_b, used_b, free_b = fut.result(timeout=1.15)
            total_gb = round(total_b / (1024**3), 1)
            used_gb = round(used_b / (1024**3), 1)
            free_gb = round(free_b / (1024**3), 1)
            used_pct = round((used_b / max(1, total_b)) * 100.0, 1)
            free_pct = round(max(0.0, 100.0 - used_pct), 1)
            health = (
                "crit"
                if free_gb < 25.0 or used_pct >= 92.0
                else ("warn" if free_gb < 80.0 or used_pct >= 80.0 else "ok")
            )
            health_state = "critical" if health == "crit" else ("warning" if health == "warn" else "healthy")
            results.append(
                {
                    "drive": drv_key,
                    "driveRoot": drv_key,
                    "mount": mount_root,
                    "is_network": is_net,
                    "isNetwork": is_net,
                    "isSandbox": sandbox.is_sandbox_active,
                    "sandboxRole": sb_role,
                    "unc": unc,
                    "online": True,
                    "isOnline": True,
                    "free_gb": free_gb,
                    "used_gb": used_gb,
                    "total_gb": total_gb,
                    "freeBytes": free_b,
                    "usedBytes": used_b,
                    "totalBytes": total_b,
                    "used_pct": used_pct,
                    "usedPct": used_pct,
                    "free_pct": free_pct,
                    "freePct": free_pct,
                    "roles": roles,
                    "health": health,
                    "health_state": health_state,
                    "healthStatus": health_state,
                }
            )
        except Exception:
            results.append(
                {
                    "drive": drv_key,
                    "driveRoot": drv_key,
                    "mount": mount_root,
                    "is_network": is_net,
                    "isNetwork": is_net,
                    "isSandbox": sandbox.is_sandbox_active,
                    "sandboxRole": sb_role,
                    "unc": unc,
                    "online": False,
                    "isOnline": False,
                    "free_gb": 0.0,
                    "used_gb": 0.0,
                    "total_gb": 0.0,
                    "freeBytes": 0,
                    "usedBytes": 0,
                    "totalBytes": 0,
                    "used_pct": 0.0,
                    "usedPct": 0.0,
                    "free_pct": 0.0,
                    "freePct": 0.0,
                    "roles": roles,
                    "health": "offline",
                    "health_state": "critical",
                    "healthStatus": "critical",
                }
            )

    with _DRIVE_CACHE_LOCK:
        _DRIVE_CACHE_DATA = (time.monotonic(), cache_scope, results)
    return results


def get_system_metrics(config: RedroomConfig | None = None) -> dict[str, Any]:
    """Collects non-blocking CPU %, RAM GB, Redroom RSS MB, active subprocess count, and Drive Strip."""
    try:
        cpu_pct = round(psutil.cpu_percent(interval=None), 1)
    except Exception:
        cpu_pct = 0.0
    try:
        vm = psutil.virtual_memory()
        ram_used_gb = round((vm.total - vm.available) / (1024**3), 1)
        ram_total_gb = round(vm.total / (1024**3), 1)
        ram_pct = round(vm.percent, 1)
    except Exception:
        ram_used_gb = ram_total_gb = ram_pct = 0.0
    try:
        proc_rss_mb = round(psutil.Process(os.getpid()).memory_info().rss / (1024**2), 1)
    except Exception:
        proc_rss_mb = 0.0

    active_children = 0
    if config is not None and hasattr(config, "_proc_lock"):
        with config._proc_lock:
            active_children = sum(1 for p in config._active_procs if p.poll() is None)

    return {
        "pid": os.getpid(),
        "cpu_pct": cpu_pct,
        "ram_used_gb": ram_used_gb,
        "ram_total_gb": ram_total_gb,
        "ram_pct": ram_pct,
        "redroom_rss_mb": proc_rss_mb,
        "active_subprocesses": active_children,
        "drives": get_drive_strip(config=config),
        "sister_apps": SISTER_APPS,
    }


def get_tool_health(config: RedroomConfig) -> list[dict[str, Any]]:
    """Checks installed media binaries, OCR engines, Whisper ASR, and metadata/AI keys."""

    def _bin_ok(p_str: str) -> tuple[bool, str]:
        if not p_str:
            return False, "Not configured"
        p = Path(p_str)
        if p.exists():
            return True, str(p)
        if found := shutil.which(p_str):
            return True, found
        return False, f"Missing ({p_str})"

    items: list[dict[str, Any]] = []
    for key, label, raw_p, required in (
        ("mkvmerge", "MKVToolNix mkvmerge", config.mkvmerge_path, True),
        ("mkvextract", "MKVToolNix mkvextract", config.mkvextract_path, True),
        ("mkvinfo", "MKVToolNix mkvinfo", getattr(config, "mkvinfo_path", ""), False),
        ("subtitle_edit", "Subtitle Edit CLI", config.subtitle_edit_path, True),
        ("google_lens", "Google Lens Batch OCR", config.google_lens_path, False),
        ("tesseract", "Tesseract OCR CLI", getattr(config, "tesseract_path", ""), False),
        ("ffmpeg", "FFmpeg Audio/Media", config.ffmpeg_path, True),
        ("ffprobe", "FFprobe Stream Analyzer", config.ffprobe_path, True),
    ):
        resolved_bin = config.resolve_forensic_tool_binary("chrome_lens_cli" if key == "google_lens" else key)
        ok, detail = (True, str(resolved_bin)) if resolved_bin is not None else _bin_ok(raw_p)
        items.append({"id": key, "label": label, "ok": ok, "required": required, "detail": detail})

    try:
        import importlib.util

        fw_ok = bool(importlib.util.find_spec("faster_whisper"))
    except Exception:
        fw_ok = False
    items.append(
        {
            "id": "faster_whisper",
            "label": "faster-whisper Local ASR",
            "ok": fw_ok,
            "required": False,
            "detail": "Installed (CUDA -> CPU int8 auto-fallback)" if fw_ok else "Package not installed",
        }
    )

    tmdb_ok = bool((config.tmdb_api_key or "").strip())
    items.append(
        {
            "id": "tmdb",
            "label": "TMDB Metadata API Key",
            "ok": tmdb_ok,
            "required": True,
            "detail": f"Configured (...{config.tmdb_api_key[-4:]})"
            if len(config.tmdb_api_key or "") >= 4
            else "Missing",
        }
    )

    from redroom.core.antigravity_bridge import AntigravityBridge

    ai_rt = AntigravityBridge.discover_runtime_environment(config)
    items.append(
        {
            "id": "antigravity_ai",
            "label": "Antigravity Tiered AI Engine",
            "ok": bool(ai_rt.get("ready")),
            "required": False,
            "detail": str(ai_rt.get("status_label") or ai_rt.get("detail") or "Heuristic fallback only"),
        }
    )
    return items


def browse_native_os_folder(initial_dir: str | None = None, title: str = "Select Folder — Redroom") -> str | None:
    """Opens the native Windows Explorer folder dialog in a disposable child process."""
    start_dir = str(initial_dir or "")
    if start_dir and not Path(start_dir).exists():
        start_dir = str(Path(start_dir).parent) if Path(start_dir).parent.exists() else ""
    helper_code = (
        "import json, sys, tkinter as tk\nfrom tkinter import filedialog\nroot = tk.Tk()\nroot.withdraw()\n"
        "try:\n    root.attributes('-topmost', True)\nexcept Exception:\n    pass\n"
        "sel = filedialog.askdirectory(initialdir=sys.argv[1] or None, title=sys.argv[2])\nroot.destroy()\n"
        "print(json.dumps({'path': sel or ''}))\n"
    )
    try:
        res = subprocess.run(
            [sys.executable, "-c", helper_code, start_dir, title],
            capture_output=True,
            text=True,
            timeout=120.0,
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        if res.returncode == 0 and res.stdout.strip():
            chosen = (json.loads(res.stdout.strip().splitlines()[-1]).get("path") or "").strip()
            if chosen:
                return str(Path(chosen))
    except Exception:
        return None
    return None


def list_server_directories(raw_path: str | None = None, config: RedroomConfig | None = None) -> dict[str, Any]:
    """Lists available drives or child directories on the Redroom host for remote LAN/Tailscale/mobile browsing."""
    drives = get_drive_strip(config=config)
    clean_req = (raw_path or "").strip()
    if not clean_req:
        roots: list[dict[str, Any]] = []
        for d in drives:
            lbl = f"{d['drive']} ({d['free_gb']} GB free)" if d.get("online") else f"{d['drive']} (Offline)"
            if d.get("roles"):
                lbl += f" • {'/'.join(d['roles'])}"
            roots.append({"name": lbl, "path": d["mount"], "online": bool(d.get("online")), "is_drive": True})
        if os.name == "nt" and not roots:
            for ch in string.ascii_uppercase:
                p = Path(f"{ch}:\\")
                if p.exists():
                    roots.append({"name": f"{ch}:\\", "path": str(p), "online": True, "is_drive": True})
        return {"current_path": "", "parent_path": "", "entries": roots, "drives": drives}

    target = Path(clean_req)
    sandbox = resolve_sandbox_environment()
    if sandbox.is_sandbox_active:
        if not is_path_within_sandbox(target, sandbox):
            return {
                "current_path": str(target),
                "parent_path": "",
                "entries": [],
                "error": "Path escapes active sandbox containment.",
                "drives": drives,
            }
    else:
        mapped_unc = _discover_windows_mapped_network_drives()
        drv_upper = target.drive.upper()
        if drv_upper in mapped_unc:
            host = _extract_unc_host(mapped_unc[drv_upper])
            if host and not _probe_smb_host_reachable(host, timeout=0.85):
                return {
                    "current_path": str(target),
                    "parent_path": "",
                    "entries": [],
                    "error": f"Network drive {drv_upper} ({mapped_unc[drv_upper]}) is currently offline.",
                    "drives": drives,
                }

    if not target.exists() or not target.is_dir():
        parent_try = target.parent
        if parent_try and parent_try != target and parent_try.exists():
            target = parent_try
        else:
            return list_server_directories("", config=config)

    parent_str = str(target.parent) if target.parent != target else ""
    entries: list[dict[str, Any]] = []
    try:
        for child in sorted(target.iterdir(), key=lambda p: p.name.lower()):
            try:
                if child.is_dir() and not child.name.startswith("$"):
                    entries.append({"name": child.name, "path": str(child), "online": True, "is_drive": False})
            except OSError:
                continue
    except OSError as exc:
        return {
            "current_path": str(target),
            "parent_path": parent_str,
            "entries": [],
            "error": str(exc),
            "drives": drives,
        }

    return {"current_path": str(target), "parent_path": parent_str, "entries": entries[:400], "drives": drives}
