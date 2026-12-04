# @module: redroom.core.coexistence
# @purpose: Inter-app media library coexistence engine (.hklock, .mkv.hash, .coexistence.json).
# @depends-on: contextlib, json, os, pathlib, time, urllib.request, foundation_core.locks, redroom, redroom.core.hashing
# @exports: is_sister_temp_or_meta_file, has_active_foreign_hklock, acquire_directory_hklock, get_coexistence_status
"""Inter-app media library coexistence engine for Redroom and sister apps."""

import json
import os
import time
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from foundation_core.locks import PidSentinelLock, get_process_state, utc_iso_ms
from redroom import __version__
from redroom.core.hashing import read_hash_sidecar, write_hash_sidecar

HKLOCK_TTL_SECONDS = 900  # 15-minute lease TTL for shared media root locks


def is_sister_temp_or_meta_file(filename: str) -> bool:
    """Returns True if `filename` is a transient or metadata sidecar owned by Redroom, Housekeeping, or Greenroom."""
    low = (filename or "").strip().lower()
    if not low:
        return False
    if low == ".coexistence.json" or low == ".staged_meta.json":
        return True
    if low.endswith((".hklock", ".hash", ".redroom-part", ".tmp", ".part")):
        return True
    if any(tok in low for tok in (".partial", ".redroom-part", ".hk_tmp", ".sl_tmp", ".rr_tmp")):
        return True
    return False


def _is_local_pid_alive(pid: int) -> bool:
    alive, _ = get_process_state(int(pid))
    return alive


def has_active_foreign_hklock(target_dir: Path, stop_root: Path | None = None) -> dict[str, Any] | None:
    """Checks `target_dir` and its parent chain up to `stop_root` for an active foreign `.hklock` file."""
    my_pid = os.getpid()
    now_ts = time.time()

    search_dirs: list[Path] = []
    cur = Path(target_dir)
    stop_resolved = None
    if stop_root is not None:
        try:
            stop_resolved = Path(stop_root).resolve()
        except OSError:
            stop_resolved = Path(stop_root)

    for _ in range(6):
        search_dirs.append(cur)
        try:
            if stop_resolved is not None and cur.resolve() == stop_resolved:
                break
        except OSError:
            pass
        if cur.parent == cur:
            break
        cur = cur.parent

    for d in search_dirs:
        if not d.exists() or not d.is_dir():
            continue
        try:
            lock_files = list(d.glob("*.hklock"))
        except OSError:
            continue
        for lf in lock_files:
            try:
                st = lf.stat()
            except OSError:
                continue
            if max(0.0, now_ts - st.st_mtime) > HKLOCK_TTL_SECONDS:
                try:
                    lf.unlink(missing_ok=True)
                except OSError:
                    pass
                continue

            held, env = PidSentinelLock.inspect_lock(lf)
            if not held or env is None:
                try:
                    lf.unlink(missing_ok=True)
                except OSError:
                    pass
                continue

            lock_pid = int(env.get("pid") or 0)
            lock_owner = str(env.get("appId") or env.get("ownerApp") or env.get("app") or "").strip().lower()
            if lock_owner == "redroom" and lock_pid == my_pid:
                continue

            payload = dict(env)
            payload["ownerApp"] = lock_owner or "unknown"
            payload["lockFile"] = str(lf)
            return payload

    return None


@contextmanager
def acquire_directory_hklock(target_dir: Path, operation: str = "promotion") -> Iterator[Path]:
    """Creates `<target_dir>\\.redroom_<pid>.hklock` via PidSentinelLock during promotion and releases on exit."""
    target_dir = Path(target_dir)
    lock = PidSentinelLock(
        target_dir=target_dir,
        app_id="redroom",
        operation=operation,
        lock_filename=f".redroom_{os.getpid()}.hklock",
        lease_seconds=HKLOCK_TTL_SECONDS,
        version=__version__,
    )
    acquired = False
    try:
        acquired = lock.acquire()
    except OSError:
        acquired = False
    try:
        yield lock.lock_path
    finally:
        if acquired:
            lock.release()


def write_mkv_hash_sidecar(
    mkv_path: Path,
    crc32_hex: str,
    size_bytes: int | None = None,
    mtime_ns: int | None = None,
) -> Path | None:
    """Writes `<File>.mkv.hash` sidecar alongside `mkv_path`."""
    _ = mtime_ns
    return write_hash_sidecar(mkv_path, crc32_hex, size_bytes=size_bytes)


def try_read_mkv_hash_sidecar(mkv_path: Path, expected_size: int | None = None) -> str | None:
    """Reads `<File>.mkv.hash` if present and returns its 8-char uppercase CRC32 if byte size matches."""
    digest = read_hash_sidecar(mkv_path, expected_size=expected_size)
    return digest.crc32 if digest is not None else None


def _probe_sister_status(url: str, timeout_s: float = 0.25) -> dict[str, Any] | None:
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            if resp.status == 200:
                parsed = json.loads(resp.read().decode("utf-8", errors="replace"))
                return dict(parsed) if isinstance(parsed, dict) else None
    except Exception:
        return None
    return None


def _count_active_hklocks(roots: list[str]) -> int:
    count = 0
    now_ts = time.time()
    for r_str in roots:
        try:
            with os.scandir(r_str) as it:
                for entry in it:
                    if entry.name.endswith(".hklock") and entry.is_file(follow_symlinks=False):
                        st = entry.stat(follow_symlinks=False)
                        if max(0.0, now_ts - st.st_mtime) <= HKLOCK_TTL_SECONDS:
                            count += 1
        except OSError:
            continue
    return count


def get_coexistence_status(config: Any) -> dict[str, Any]:
    """Builds sister-app coexistence payload and synchronizes `<MediaLibraryRoot>\\.coexistence.json`."""
    roots: list[str] = []
    proc = getattr(config, "processed_dir", None)
    if proc:
        roots.append(str(proc))
    for lib_r in getattr(config, "media_libraries", None) or []:
        s_r = str(lib_r)
        if s_r and s_r not in roots:
            roots.append(s_r)

    auto_align = bool(getattr(config, "auto_align_with_sister_apps", False))
    write_hash = bool(getattr(config, "write_hash_sidecars_on_promote", True))

    detected_conflicts: list[dict[str, Any]] = []
    peers_seen: dict[str, Any] = {}
    peer_statuses: dict[str, dict[str, Any]] = {}

    peer_Specs = (
        (
            "housekeeping",
            5178,
            ("http://127.0.0.1:5178/api/v1/coexistence/status", "http://127.0.0.1:5178/api/v1/health"),
        ),
        (
            "shadowlibrary",
            5179,
            ("http://127.0.0.1:5179/api/v1/coexistence/status", "http://127.0.0.1:5179/api/v1/health"),
        ),
        ("greenroom", 8420, ("http://127.0.0.1:8420/api/v1/coexistence/status", "http://127.0.0.1:8420/api/v1/health")),
    )
    for peer_app, port, urls in peer_Specs:
        peer_data = None
        for u in urls:
            peer_data = _probe_sister_status(u, timeout_s=0.22)
            if isinstance(peer_data, dict):
                break
        online = isinstance(peer_data, dict)
        if online and peer_data:
            peers_seen[peer_app] = peer_data
        peer_statuses[peer_app] = {
            "appId": peer_app,
            "port": port,
            "online": online,
            "version": str((peer_data or {}).get("version") or ""),
        }

    for r_str in roots:
        coex_file = Path(r_str) / ".coexistence.json"
        if coex_file.exists():
            try:
                disk_coex = json.loads(coex_file.read_text(encoding="utf-8"))
                for p_key, p_val in (disk_coex.get("apps") or {}).items():
                    if p_key != "redroom" and p_key not in peers_seen and isinstance(p_val, dict):
                        peers_seen[p_key] = p_val
            except Exception:
                pass

    hk = peers_seen.get("housekeeping")
    if isinstance(hk, dict) and (hk.get("settings") or {}).get("preserveSubtitleSuite") is False:
        detected_conflicts.append(
            {
                "peerApp": "housekeeping",
                "code": "subtitle_sidecar_prune_risk",
                "message": "Housekeeping has preserveSubtitleSuite disabled on shared media root.",
                "recommendedPreset": "align_housekeeping_media_parity",
            }
        )
    if not write_hash:
        detected_conflicts.append(
            {
                "peerApp": "housekeeping",
                "code": "hash_sidecar_bridge_disabled",
                "message": "Redroom .mkv.hash sidecar emission is disabled for shared media library roots.",
                "recommendedPreset": "align_housekeeping_media_parity",
            }
        )

    hklock_count = _count_active_hklocks(roots)
    status_payload: dict[str, Any] = {
        "ok": True,
        "appId": "redroom",
        "version": __version__,
        "port": 5180,
        "autoAlignWithSisterApps": auto_align,
        "auto_align_with_sister_apps": auto_align,
        "activeHklockCount": hklock_count,
        "active_hklock_count": hklock_count,
        "managedRoots": roots,
        "settings": {
            "editionCoexistenceMode": "edition_subfolders",
            "writeHashSidecarsOnPromote": write_hash,
            "preserveSubtitleSuite": True,
            "subtitleRoles": list(getattr(config, "suite_roles", [])),
        },
        "peers": peers_seen,
        "peerStatuses": peer_statuses,
        "peer_statuses": peer_statuses,
        "detectedConflicts": detected_conflicts,
    }
    sync_coexistence_manifest(config, status_payload)
    return status_payload


def sync_coexistence_manifest(config: Any, status_payload: dict[str, Any] | None = None) -> None:
    """Publishes Redroom's coexistence state to `<ProcessedDir>\\.coexistence.json`."""
    proc = getattr(config, "processed_dir", None)
    if not proc:
        return
    proc_path = Path(proc)
    if not proc_path.exists():
        return
    coex_file = proc_path / ".coexistence.json"
    existing: dict[str, Any] = {"schemaVersion": 1, "apps": {}}
    if coex_file.exists():
        try:
            loaded = json.loads(coex_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing.update(loaded)
        except Exception:
            pass
    apps_map = existing.get("apps")
    if not isinstance(apps_map, dict):
        apps_map = {}
    apps_map["redroom"] = {
        "appId": "redroom",
        "version": __version__,
        "updatedAtUtc": utc_iso_ms(),
        "autoAlignWithSisterApps": bool(getattr(config, "auto_align_with_sister_apps", False)),
        "settings": (status_payload or {}).get("settings")
        or {
            "editionCoexistenceMode": "edition_subfolders",
            "writeHashSidecarsOnPromote": bool(getattr(config, "write_hash_sidecars_on_promote", True)),
            "preserveSubtitleSuite": True,
        },
    }
    existing["apps"] = apps_map
    try:
        coex_file.write_text(json.dumps(existing, indent=2), encoding="utf-8")
    except OSError:
        pass
