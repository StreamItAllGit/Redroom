"""
@module: redroom.core.coexistence
@purpose: Inter-app media library coexistence engine (.hklock, .mkv.hash sidecars, .coexistence.json & peer probing).
@depends-on: json, os, re, socket, time, urllib.request, pathlib.Path, redroom.__version__
@exports: is_sister_temp_or_meta_file, has_active_foreign_hklock, acquire_directory_hklock, write_mkv_hash_sidecar, try_read_mkv_hash_sidecar, get_coexistence_status, sync_coexistence_manifest
"""
import json
import os
import re
import socket
import time
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from redroom import __version__
from redroom.foundation_core.locks import PidSentinelLock, _is_pid_alive

HKLOCK_TTL_SECONDS = 900  # 15 minutes per Standard 17 §6.1

_HASH_SIDECAR_RE = re.compile(
    r"^(?:#\s*Container:\s*(?P<c_name>[^|]+)\|\s*SIZE:\s*(?P<c_size>\d+)\s*\|\s*CRC32:\s*(?P<c_crc>[0-9A-Fa-f]{8}))"
    r"|(?:FILE:\s*(?P<f_name>[^|]+)\|\s*SIZE:\s*(?P<f_size>\d+)\s*\|\s*CRC32:\s*(?P<f_crc>[0-9A-Fa-f]{8}))",
    re.IGNORECASE,
)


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
    return _is_pid_alive(pid)


def has_active_foreign_hklock(target_dir: Path, stop_root: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Checks `target_dir` and its parent chain up to `stop_root` for an active foreign `.hklock` file."""
    my_pid = os.getpid()
    my_host = socket.gethostname().lower()
    now_ts = time.time()

    search_dirs: List[Path] = []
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
            age_s = max(0.0, now_ts - st.st_mtime)
            if age_s > HKLOCK_TTL_SECONDS:
                try:
                    lf.unlink(missing_ok=True)
                except OSError:
                    pass
                continue

            payload: Dict[str, Any] = {}
            try:
                payload = json.loads(lf.read_text(encoding="utf-8"))
            except Exception:
                payload = {"ownerApp": "unknown", "lockFile": str(lf)}

            lock_pid = int(payload.get("pid") or 0)
            lock_owner = str(payload.get("ownerApp") or payload.get("app") or "").strip().lower()
            lock_host = str(payload.get("hostname") or "").strip().lower()

            if lock_owner == "redroom" and lock_pid == my_pid:
                continue

            if (not lock_host or lock_host == my_host) and lock_pid > 0 and not _is_local_pid_alive(lock_pid):
                try:
                    lf.unlink(missing_ok=True)
                except OSError:
                    pass
                continue

            payload["ownerApp"] = lock_owner or "unknown"
            payload["lockFile"] = str(lf)
            return payload

    return None


@contextmanager
def acquire_directory_hklock(target_dir: Path, operation: str = "promotion") -> Iterator[Path]:
    """Creates `<target_dir>\\.redroom_<pid>.hklock` during promotion and removes it on exit."""
    target_dir = Path(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    pid = os.getpid()
    lock_path = target_dir / f".redroom_{pid}.hklock"
    now_utc = datetime.now(timezone.utc)
    exp_utc = now_utc + timedelta(seconds=HKLOCK_TTL_SECONDS)
    payload = {
        "ownerApp": "redroom",
        "version": __version__,
        "pid": pid,
        "hostname": socket.gethostname(),
        "operation": operation,
        "targetDir": str(target_dir),
        "acquiredAtUtc": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "expiresAtUtc": exp_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    try:
        lock_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    except OSError:
        pass
    try:
        yield lock_path
    finally:
        try:
            lock_path.unlink(missing_ok=True)
        except OSError:
            pass


def write_mkv_hash_sidecar(
    mkv_path: Path,
    crc32_hex: str,
    size_bytes: Optional[int] = None,
    mtime_ns: Optional[int] = None,
) -> Optional[Path]:
    """Writes Standard 17 §6.2 `<File>.mkv.hash` sidecar alongside `mkv_path`."""
    mkv_path = Path(mkv_path)
    crc_clean = (crc32_hex or "").strip().upper()
    if not crc_clean or len(crc_clean) != 8 or not all(c in "0123456789ABCDEF" for c in crc_clean):
        return None
    if size_bytes is None:
        try:
            size_bytes = int(mkv_path.stat().st_size)
        except OSError:
            return None
    sidecar_path = mkv_path.with_name(f"{mkv_path.name}.hash")
    content = (
        "# Format: Universal Sister-App Hash Sidecar v1\n"
        f"# Container: {mkv_path.name} | SIZE: {int(size_bytes)} | CRC32: {crc_clean}\n"
        f"FILE: {mkv_path.name} | SIZE: {int(size_bytes)} | CRC32: {crc_clean} | MD5:  | SHA1: \n"
    )
    try:
        sidecar_path.write_text(content, encoding="utf-8")
        return sidecar_path
    except OSError:
        return None


def try_read_mkv_hash_sidecar(mkv_path: Path, expected_size: Optional[int] = None) -> Optional[str]:
    """Reads `<File>.mkv.hash` if present and returns its 8-char uppercase CRC32 if byte size matches."""
    mkv_path = Path(mkv_path)
    sidecar_path = mkv_path.with_name(f"{mkv_path.name}.hash")
    if not sidecar_path.exists():
        return None
    if expected_size is None:
        try:
            expected_size = int(mkv_path.stat().st_size)
        except OSError:
            return None
    try:
        lines = sidecar_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return None

    for line in lines:
        m = _HASH_SIDECAR_RE.search(line.strip())
        if not m:
            continue
        sz_str = m.group("c_size") or m.group("f_size")
        crc_str = m.group("c_crc") or m.group("f_crc")
        if sz_str and crc_str:
            try:
                if int(sz_str) == int(expected_size):
                    return crc_str.upper()
            except ValueError:
                continue
    return None


def _probe_sister_status(url: str, timeout_s: float = 0.25) -> Optional[Dict[str, Any]]:
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            if resp.status == 200:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None
    return None


def _count_active_hklocks(roots: List[str]) -> int:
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


def get_coexistence_status(config: Any) -> Dict[str, Any]:
    """Builds Standard 17 §6.4 coexistence payload and synchronizes `<MediaLibraryRoot>\\.coexistence.json`."""
    roots: List[str] = []
    proc = getattr(config, "processed_dir", None)
    if proc:
        roots.append(str(proc))
    for lib_r in (getattr(config, "media_libraries", None) or []):
        s_r = str(lib_r)
        if s_r and s_r not in roots:
            roots.append(s_r)

    auto_align = bool(getattr(config, "auto_align_with_sister_apps", False))
    write_hash = bool(getattr(config, "write_hash_sidecars_on_promote", True))

    detected_conflicts: List[Dict[str, Any]] = []
    peers_seen: Dict[str, Any] = {}
    peer_statuses: Dict[str, Dict[str, Any]] = {}

    peer_Specs = (
        ("housekeeping", 5178, ("http://127.0.0.1:5178/api/v1/coexistence/status", "http://127.0.0.1:5178/api/v1/health")),
        ("shadowlibrary", 5179, ("http://127.0.0.1:5179/api/v1/coexistence/status", "http://127.0.0.1:5179/api/v1/health")),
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
        detected_conflicts.append({
            "peerApp": "housekeeping",
            "code": "subtitle_sidecar_prune_risk",
            "message": "Housekeeping has preserveSubtitleSuite disabled on shared media root.",
            "recommendedPreset": "align_housekeeping_media_parity",
        })
    if not write_hash:
        detected_conflicts.append({
            "peerApp": "housekeeping",
            "code": "hash_sidecar_bridge_disabled",
            "message": "Redroom .mkv.hash sidecar emission is disabled for shared media library roots.",
            "recommendedPreset": "align_housekeeping_media_parity",
        })

    hklock_count = _count_active_hklocks(roots)
    status_payload: Dict[str, Any] = {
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


def sync_coexistence_manifest(config: Any, status_payload: Optional[Dict[str, Any]] = None) -> None:
    """Publishes Redroom's coexistence state to `<ProcessedDir>\\.coexistence.json`."""
    proc = getattr(config, "processed_dir", None)
    if not proc:
        return
    proc_path = Path(proc)
    if not proc_path.exists():
        return
    coex_file = proc_path / ".coexistence.json"
    existing: Dict[str, Any] = {"schemaVersion": 1, "apps": {}}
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
        "updatedAtUtc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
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
