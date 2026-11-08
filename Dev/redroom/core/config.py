"""Configuration manager and environment setup for Redroom."""
import os
import re
import json
import time
import ctypes
import shutil
import threading
import subprocess
from datetime import datetime
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional, Dict, Any, Callable, Tuple, List
import sys
import tempfile

from redroom.core.config_self_heal import (
    heal_polluted_temp_paths_if_needed,
    is_ephemeral_unittest_temp_path,
    save_config_json,
)
from redroom.core.logger import RedroomLogger


def _resolve_install_or_repo_root() -> Path:
    pkg_parent = Path(__file__).resolve().parents[2]
    if (
        pkg_parent.name.lower() == "app"
        and pkg_parent.parent != pkg_parent
        and pkg_parent.parent.name.lower() != "sandbox"
        and ((pkg_parent.parent / "Redroom.exe").exists() or (pkg_parent.parent / "Launch.bat").exists())
    ):
        return pkg_parent.parent
    return pkg_parent


_DEFAULT_REPO_LOG_DIR = _resolve_install_or_repo_root() / "logs"
_UNITTEST_FALLBACK_LOG_DIR = Path(tempfile.gettempdir()) / "redroom_unittest_logs"


def _resolve_env_data_dir() -> Optional[Path]:
    raw = (
        os.environ.get("REDROOM_DATA_DIR")
        or os.environ.get("DATA_DIR")
        or os.environ.get("APP_HOME")
        or ""
    ).strip()
    return Path(raw) if raw else None


def _default_data_home() -> Path:
    env_dir = _resolve_env_data_dir()
    if env_dir is not None:
        return env_dir
    legacy_home = Path.home() / ".mkv-episode-matcher"
    inst_raw = (os.environ.get("REDROOM_INSTALL_ROOT") or "").strip()
    if inst_raw:
        inst_data = Path(inst_raw) / "data"
        if (inst_data / "config.json").exists() and not (legacy_home / "config.json").exists():
            return inst_data
    return legacy_home


def _default_source_dir() -> Path:
    return _default_data_home() / "rips"


def _default_processed_dir() -> Path:
    return _default_data_home() / "processed"


def _default_staging_dir() -> Path:
    return _default_data_home() / "rips" / ".staging"


def _default_scratch_dir() -> Path:
    return _default_data_home() / "scratch"


def _default_cache_dir() -> Path:
    return _default_data_home() / "cache"


def _default_config_file() -> Path:
    raw_cfg = (os.environ.get("REDROOM_CONFIG_FILE") or os.environ.get("CONFIG_FILE") or "").strip()
    if raw_cfg:
        return Path(raw_cfg)
    return _default_data_home() / "config.json"


def _default_google_lens_path() -> str:
    appdata = (os.environ.get("APPDATA") or "").strip()
    base = Path(appdata) if appdata else (Path.home() / "AppData" / "Roaming")
    return str(base / "Subtitle Edit" / "Google-Lens" / "chrome-lens-cli.exe")


_DEFAULT_SCRATCH_DIR = _default_scratch_dir()

# Windows priority class constants
IDLE_PRIORITY_CLASS = 0x00000040
NORMAL_PRIORITY_CLASS = 0x00000020
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
ABOVE_NORMAL_PRIORITY_CLASS = 0x00008000
HIGH_PRIORITY_CLASS = 0x00000080
CREATE_NO_WINDOW = 0x08000000
PROCESS_SET_INFORMATION = 0x0200
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259

_ACTIVE_SCRATCH_LOCK = threading.Lock()
_ACTIVE_SCRATCH_PATHS: set[str] = set()
_PID_TAG_RE = re.compile(r"_p(\d+)_")
_PRIORITY_TLS = threading.local()

PRIORITY_NAME_TO_FLAG: Dict[str, int] = {
    "low": IDLE_PRIORITY_CLASS,
    "idle": IDLE_PRIORITY_CLASS,
    "below_normal": BELOW_NORMAL_PRIORITY_CLASS,
    "background": BELOW_NORMAL_PRIORITY_CLASS,
    "normal": NORMAL_PRIORITY_CLASS,
    "above_normal": ABOVE_NORMAL_PRIORITY_CLASS,
    "high": ABOVE_NORMAL_PRIORITY_CLASS,
}

VALID_TASK_PRIORITIES = ("low", "below_normal", "normal", "above_normal", "high")

VALID_SUBTITLE_MODES = ("full", "primary", "off")
VALID_MULTIPART_HANDLING_MODES = ("merge", "keep_ptx")
VALID_SUBTITLE_DELIVERY_MODES = ("both", "sidecar_only", "inject_only")
VALID_TV_EPISODE_ORDERING_SOURCES = ("tvdb_aired", "tmdb")

_FORENSIC_TOOL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
FORENSIC_TOOL_BLOCKLIST: set[str] = {
    "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe",
    "bash", "bash.exe", "sh", "sh.exe", "wsl", "wsl.exe", "cscript", "cscript.exe",
    "wscript", "wscript.exe", "mshta", "mshta.exe", "rundll32", "rundll32.exe",
    "reg", "reg.exe", "regedit", "regedit.exe", "mkvpropedit", "mkvpropedit.exe",
    "del", "erase", "rmdir", "rd", "rm", "format", "diskpart", "sc", "sc.exe",
    "net", "net.exe", "netsh", "netsh.exe", "taskkill", "taskkill.exe",
}

DEFAULT_FORENSIC_TOOL_SPECS: Dict[str, Dict[str, Any]] = {
    "ffmpeg": {
        "label": "FFmpeg Media & Filter Engine",
        "sync_attr": "ffmpeg_path",
        "required": True,
        "locked": False,
        "usage_hint": "Extract sandbox audio/frames/subtitles or run blackdetect/silencedetect (-i @TARGET_MKV ... work/out.jpg)",
    },
    "ffprobe": {
        "label": "FFprobe Container & Stream Analyzer",
        "sync_attr": "ffprobe_path",
        "required": True,
        "locked": False,
        "usage_hint": "Probe streams, chapters, packets & MakeMKV tags (-v quiet -print_format json -show_format @TARGET_MKV)",
    },
    "mkvmerge": {
        "label": "MKVToolNix mkvmerge",
        "sync_attr": "mkvmerge_path",
        "required": True,
        "locked": False,
        "usage_hint": "Container JSON identification (-J @TARGET_MKV) or sandbox test split/mux (-o work/test.mkv @TARGET_MKV)",
    },
    "mkvextract": {
        "label": "MKVToolNix mkvextract",
        "sync_attr": "mkvextract_path",
        "required": True,
        "locked": False,
        "usage_hint": "Extract tracks, chapters, tags, cuesheets or attachments into sandbox (tracks @TARGET_MKV 2:work/track2.sup)",
    },
    "mkvinfo": {
        "label": "MKVToolNix mkvinfo",
        "sync_attr": "mkvinfo_path",
        "required": False,
        "locked": False,
        "usage_hint": "Inspect raw Matroska EBML segment, track, and UID structure (@TARGET_MKV)",
    },
    "subtitle_edit": {
        "label": "Subtitle Edit CLI",
        "sync_attr": "subtitle_edit_path",
        "required": True,
        "locked": False,
        "usage_hint": "Convert/OCR bitmap PGS .sup or VobSub .sub into sandbox (/convert work/track.sup SubRip /outputfolder:@WORK)",
    },
    "chrome_lens_cli": {
        "label": "Google Lens Batch OCR CLI",
        "sync_attr": "google_lens_path",
        "required": False,
        "locked": False,
        "usage_hint": "Optical OCR on extracted video frame or crop inside sandbox (work/frame.jpg)",
    },
    "tesseract": {
        "label": "Tesseract OCR CLI",
        "sync_attr": "tesseract_path",
        "required": False,
        "locked": False,
        "usage_hint": "Local OCR on cropped title card or credit slate (work/crop.png stdout)",
    },
    "mediainfo": {
        "label": "MediaInfo CLI",
        "sync_attr": "mediainfo_path",
        "required": False,
        "locked": False,
        "usage_hint": "Detailed technical container/codec metadata (--Output=JSON @TARGET_MKV)",
    },
    "python": {
        "label": "Sandboxed Python Interpreter",
        "sync_attr": None,
        "required": True,
        "locked": True,
        "usage_hint": "Run custom Python forensic scripts confined to sandbox via sandbox_run_python_script",
    },
}

_WINDOWS_ILLEGAL_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_CONSOLE_TS_PREFIX_RE = re.compile(r"^\[\d{2}:\d{2}:\d{2}\]")


class _Win32IoCounters(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    ]


def _iter_process_tree_pids(root_pid: int) -> List[int]:
    """Returns `[root_pid, *descendant_pids]` so Win32 `.venv` launcher stubs and wrapper shims cover child workers."""
    base = int(root_pid)
    pids: List[int] = [base]
    try:
        import psutil
        for child in psutil.Process(base).children(recursive=True):
            cpid = int(child.pid)
            if cpid > 0 and cpid not in pids:
                pids.append(cpid)
    except Exception:
        return [base]
    return pids


def get_process_io_bytes(pid: int) -> Tuple[int, int]:
    """Queries Win32 GetProcessIoCounters for (ReadTransferCount, WriteTransferCount) of a child PID.
    
    Sums across the process and any active descendant PIDs (e.g. Windows `.venv` redirector stubs).
    Used by the Liveness Watchdog to detect active disk I/O even when stdout is buffered or silent.
    Returns (0, 0) on non-Windows platforms or if the process has already terminated.
    """
    if os.name != "nt" or not pid or pid <= 0:
        return (0, 0)
    try:
        kernel32 = ctypes.windll.kernel32
        # Set 64-bit safe signatures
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
                ok = kernel32.GetProcessIoCounters(handle, ctypes.byref(counters))
                if ok:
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
    """Enforces Win32 priority class on a running child PID and any descendant worker PIDs.

    Defeats MKVToolNix (`mkvextract.exe` / `mkvmerge.exe`) C++ startup routines that
    automatically call `SetPriorityClass(GetCurrentProcess(), BELOW_NORMAL_PRIORITY_CLASS)`
    shortly after process creation, as well as Windows `.venv` / wrapper launcher stubs.
    """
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


def safe_unlink(path: Optional[Path], retries: int = 2, delay: float = 0.04) -> bool:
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


def register_active_scratch(*paths: Optional[Path]) -> None:
    """Marks scratch files or directories as actively in use so manual cleanup skips them."""
    with _ACTIVE_SCRATCH_LOCK:
        for p in paths:
            if p is not None:
                try:
                    _ACTIVE_SCRATCH_PATHS.add(str(Path(p).resolve()))
                except OSError:
                    _ACTIVE_SCRATCH_PATHS.add(str(p))


def unregister_active_scratch(*paths: Optional[Path]) -> None:
    """Unmarks scratch files or directories once an extraction/OCR step finishes."""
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
    """Returns True if a staging [work-*] directory holds an `.in_progress.lock` owned by a live PID."""
    lock_file = w_dir / ".in_progress.lock"
    if not lock_file.exists():
        return False
    try:
        data = json.loads(lock_file.read_text(encoding="utf-8"))
        lock_pid = int(data.get("pid", 0))
        if lock_pid > 0 and is_pid_alive(lock_pid):
            return True
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        # If the lock file was written <60s ago and is mid-flush, treat as active
        try:
            if time.time() - lock_file.stat().st_mtime < 60.0:
                return True
        except OSError:
            pass
    return False


def format_console_log(msg: str, level: str = "INFO") -> str:
    """Formats a console/terminal output line with [HH:MM:SS] [LEVEL] timestamp prefix."""
    if not msg:
        return ""
    stripped = msg.lstrip("\r\n")
    if _CONSOLE_TS_PREFIX_RE.match(stripped):
        return msg
    ts = datetime.now().strftime("%H:%M:%S")
    lvl = (level or "INFO").upper()
    return f"[{ts}] [{lvl}] {msg}"


def format_console_timestamp(msg: str) -> str:
    """Prepends [HH:MM:SS] to a message if not already timestamped (ideal for GUI log boxes)."""
    if not msg:
        return ""
    stripped = msg.lstrip("\r\n")
    if _CONSOLE_TS_PREFIX_RE.match(stripped):
        return msg
    ts = datetime.now().strftime("%H:%M:%S")
    return f"[{ts}] {msg}"


def sanitize_filename(name: Optional[str]) -> str:
    """Strips Windows-illegal path characters directly without inserting dashes,
    collapses repeated whitespace, and removes trailing spaces/periods."""
    if not name:
        return ""
    cleaned = _WINDOWS_ILLEGAL_CHARS_RE.sub("", str(name))
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.lstrip().rstrip(" .")


def clean_scratch_and_orphans(
    scratch_dir: Path,
    staging_dir: Optional[Path] = None,
    max_age_hours: float = 12.0,
    dry_run: bool = False
) -> Dict[str, Any]:
    """Sweeps orphaned temporary files in scratch_dir and abandoned work directories in staging_dir.
    
    Preserves active or recently staged valid items while removing leftover .wav, .sup, .sub, .idx,
    .ass, .vtt, .tmp, .bak, temporary Master SRTs, and stale lens_sheets_*/split_* folders.
    """
    now = time.time()
    max_age_seconds = max(0.0, float(max_age_hours) * 3600.0)
    files_removed = 0
    dirs_removed = 0
    bytes_freed = 0
    removed_paths: List[str] = []

    temp_exts = {".wav", ".sup", ".sub", ".idx", ".ass", ".vtt", ".tmp", ".bak"}

    # 1. Sweep scratch directory
    if scratch_dir and scratch_dir.exists():
        try:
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
                    is_ephemeral = (
                        ext in temp_exts
                        or (ext == ".srt" and ("_master.srt" in name_lower or "_seg_" in name_lower or name_lower.startswith("temp_")))
                    )
                    if is_ephemeral and (max_age_seconds <= 0.0 or age >= max_age_seconds):
                        f_size = st.st_size
                        if not dry_run:
                            try:
                                entry.unlink(missing_ok=True)
                                files_removed += 1
                                bytes_freed += f_size
                                removed_paths.append(str(entry))
                            except OSError:
                                pass
                        else:
                            files_removed += 1
                            bytes_freed += f_size
                            removed_paths.append(str(entry))

                elif entry.is_dir():
                    if is_scratch_path_active(entry):
                        continue
                    d_name = entry.name.lower()
                    if (
                        d_name.startswith("lens_sheets_")
                        or d_name.startswith("split_")
                        or d_name.startswith("merge_")
                        or d_name.startswith("ai_frames_")
                        or d_name.startswith("ai_asr_")
                        or d_name.startswith("ai_sheet_")
                        or d_name.startswith("ai_subocr_")
                        or d_name.startswith("ai_forensic_sandbox_")
                    ) and (
                        max_age_seconds <= 0.0 or age >= max_age_seconds
                    ):
                        dir_bytes = sum(f.stat().st_size for f in entry.rglob("*") if f.is_file())
                        if not dry_run:
                            shutil.rmtree(entry, ignore_errors=True)
                        dirs_removed += 1
                        bytes_freed += dir_bytes
                        removed_paths.append(str(entry))
        except OSError:
            pass

    # 2. Sweep abandoned / orphaned [work-*] folders in staging_dir
    if staging_dir and staging_dir.exists():
        try:
            work_dirs = [
                d for d in staging_dir.rglob("*")
                if d.is_dir() and re.search(r"\[work-[0-9a-fA-F]+(?:_s\d+)?\]$", d.name)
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
                # An incomplete work directory has no .staged_meta.json or no .mkv and is older than threshold
                is_abandoned = (not meta_file.exists() or not has_mkv) and (max_age_seconds <= 0.0 or age >= max_age_seconds)
                if is_abandoned:
                    dir_bytes = sum(f.stat().st_size for f in w_dir.rglob("*") if f.is_file())
                    if not dry_run:
                        for f in w_dir.rglob("*"):
                            if f.is_file():
                                try:
                                    f.unlink(missing_ok=True)
                                except OSError:
                                    pass
                        shutil.rmtree(w_dir, ignore_errors=True)
                    dirs_removed += 1
                    bytes_freed += dir_bytes
                    removed_paths.append(str(w_dir))
        except OSError:
            pass

    return {
        "files_removed": files_removed,
        "dirs_removed": dirs_removed,
        "scratch_files_removed": files_removed,
        "orphan_dirs_removed": dirs_removed,
        "bytes_freed": bytes_freed,
        "removed_paths": removed_paths,
    }


@dataclass
class RedroomConfig:
    # Directories & Sandbox Containment
    source_dir: Path = field(default_factory=_default_source_dir)
    processed_dir: Path = field(default_factory=_default_processed_dir)
    media_libraries: List[Path] = field(default_factory=list)
    staging_dir: Path = field(default_factory=_default_staging_dir)
    scratch_dir: Path = field(default_factory=_default_scratch_dir)
    cache_dir: Path = field(default_factory=_default_cache_dir)
    log_dir: Optional[Path] = None
    config_file: Path = field(default_factory=_default_config_file)
    tmdb_cache_path: Path = field(default_factory=lambda: _default_cache_dir() / "tmdb_cache.json")
    jobs_db_path: Path = field(default_factory=lambda: _default_data_home() / "jobs.db")
    data_dir: Optional[Path] = None
    test_mode: bool = False
    headless: bool = False
    
    # API Keys & Services (loaded from config.json, .env, or environment variables — never hardcoded)
    tmdb_api_key: str = ""
    open_subtitles_api_key: str = ""
    gemini_api_key: str = ""
    antigravity_cli_path: str = ""
    ai_local_openai_url: str = ""
    ai_local_model_name: str = ""
    ai_litert_model_path: str = ""
    _clear_gemini_key_pending: bool = field(default=False, init=False, repr=False, compare=False)
    
    # Tool Binaries & Pathed Tier 4 Forensic Toolchain Registry
    mkvmerge_path: str = r"C:\Program Files\MKVToolNix\mkvmerge.exe"
    mkvextract_path: str = r"C:\Program Files\MKVToolNix\mkvextract.exe"
    mkvinfo_path: str = r"C:\Program Files\MKVToolNix\mkvinfo.exe"
    subtitle_edit_path: str = r"C:\Program Files\Subtitle Edit\SubtitleEdit.exe"
    google_lens_path: str = field(default_factory=_default_google_lens_path)
    tesseract_path: str = r"C:\Program Files\Subtitle Edit\Tesseract302\tesseract.exe"
    mediainfo_path: str = r"C:\Program Files\MediaInfo\MediaInfo.exe"
    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    forensic_tool_paths: Dict[str, str] = field(default_factory=dict)
    
    # Operating Parameters
    confidence_threshold: float = 0.90
    stall_timeout_seconds: float = 120.0
    file_stability_seconds: int = 30
    auto_promote_default: bool = False
    auto_watcher_default: bool = False
    log_retention_days: int = 30
    process_priority: int = NORMAL_PRIORITY_CLASS
    process_priority_name: str = "normal"
    subtitle_mode: str = "full"  # "full" | "primary" | "off"
    ai_escalation_mode: str = "tiered"  # "tiered" | "micro" | "manual"
    enable_tier4_auto: bool = False
    deep_scan: bool = False
    enable_asr_fallback: bool = True
    enable_auto_split: bool = True
    split_multi_episode: Optional[bool] = None
    multipart_handling_mode: str = "merge"  # "merge" | "keep_ptx"
    auto_stitch_parts: Optional[bool] = None
    subtitle_delivery_mode: str = "both"  # "both" | "sidecar_only" | "inject_only"
    inject_srt_into_mkv: Optional[bool] = None
    tv_episode_ordering_source: str = "tvdb_aired"  # "tvdb_aired" | "tmdb"
    keep_source_on_promote: bool = False
    verify_promotions: bool = True
    write_hash_sidecars_on_promote: bool = True
    auto_align_with_sister_apps: bool = False
    hide_console_window: bool = False
    movie_runtime_tolerance_pct: float = 0.15
    tv_runtime_tolerance_pct: float = 0.20
    max_path_limit: int = 240
    asr_full_transcribe_max_seconds: Optional[float] = None

    # Web Dashboard & Sister-App Remote Suite (Port :5180)
    web_host: str = "0.0.0.0"
    web_port: int = 5180
    trust_localhost: bool = True
    trust_tailscale_headers: bool = True
    admin_pin_hash: str = ""
    api_token: str = ""
    ui_density: str = "compact"  # "compact" | "comfortable" | "touch"

    _file_logger: Optional[RedroomLogger] = field(default=None, init=False, repr=False, compare=False)
    
    # Subtitle Suite Config
    suite_roles: list[str] = field(default_factory=lambda: [
        "Master.srt",
        "Auto.srt",
        "Forced.srt",
        "Translation.srt",
        "JPN.srt",
        "Regular.srt",
        "Commentary.srt",
        "Extra.srt",
    ])

    _log_dir_explicit: bool = field(default=False, init=False, repr=False, compare=False)
    _logger_lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False, compare=False)
    _active_procs: set = field(default_factory=set, init=False, repr=False, compare=False)
    _active_proc_meta: Dict[int, Dict[str, Any]] = field(default_factory=dict, init=False, repr=False, compare=False)
    _proc_lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False, compare=False)
    abort_subprocesses: bool = field(default=False, init=False, repr=False, compare=False)

    def __setattr__(self, name: str, value: Any) -> None:
        if name == "multipart_handling_mode" and value is not None:
            norm_mp = str(value).strip().lower()
            eff_mp = "keep_ptx" if norm_mp in ("keep_ptx", "keep", "ptx", "separate", "false", "0") else "merge"
            object.__setattr__(self, "multipart_handling_mode", eff_mp)
            object.__setattr__(self, "auto_stitch_parts", eff_mp == "merge")
            return
        if name == "auto_stitch_parts" and value is not None:
            b_val = bool(value)
            object.__setattr__(self, "auto_stitch_parts", b_val)
            object.__setattr__(self, "multipart_handling_mode", "merge" if b_val else "keep_ptx")
            return
        if name == "subtitle_delivery_mode" and value is not None:
            norm_sd = str(value).strip().lower()
            if norm_sd in ("sidecar_only", "sidecar", "sidecars", "external"):
                eff_sd = "sidecar_only"
            elif norm_sd in ("inject_only", "inject", "mkv_only", "embedded"):
                eff_sd = "inject_only"
            else:
                eff_sd = "both"
            object.__setattr__(self, "subtitle_delivery_mode", eff_sd)
            object.__setattr__(self, "inject_srt_into_mkv", eff_sd in ("both", "inject_only"))
            return
        if name == "inject_srt_into_mkv" and value is not None:
            b_inj = bool(value)
            object.__setattr__(self, "inject_srt_into_mkv", b_inj)
            cur_sd = getattr(self, "subtitle_delivery_mode", "both")
            if not b_inj and cur_sd != "sidecar_only":
                object.__setattr__(self, "subtitle_delivery_mode", "sidecar_only")
            elif b_inj and cur_sd == "sidecar_only":
                object.__setattr__(self, "subtitle_delivery_mode", "both")
            return
        if name == "tv_episode_ordering_source" and value is not None:
            norm_ord = str(value).strip().lower()
            eff_ord = "tmdb" if norm_ord in ("tmdb", "tmdb_default", "themoviedb") else "tvdb_aired"
            object.__setattr__(self, "tv_episode_ordering_source", eff_ord)
            return
        object.__setattr__(self, name, value)
        if name == "enable_auto_split" and value is not None:
            object.__setattr__(self, "split_multi_episode", bool(value))
        elif name == "split_multi_episode" and value is not None:
            object.__setattr__(self, "enable_auto_split", bool(value))

    def get_active_subprocesses(self) -> List[Dict[str, Any]]:
        """Returns live telemetry for all currently running child media/AI subprocesses."""
        now = time.monotonic()
        active_list: List[Dict[str, Any]] = []
        with self._proc_lock:
            stale_pids: List[int] = []
            live_pids = {int(p.pid) for p in self._active_procs if p.poll() is None and getattr(p, "pid", None)}
            for pid, meta in list(self._active_proc_meta.items()):
                if pid not in live_pids:
                    stale_pids.append(pid)
                    continue
                started = float(meta.get("started_monotonic", now))
                active_list.append({
                    "pid": pid,
                    "exe": str(meta.get("exe") or "subprocess"),
                    "detail": str(meta.get("detail") or ""),
                    "elapsed_sec": round(max(0.0, now - started), 1),
                })
            for sp in stale_pids:
                self._active_proc_meta.pop(sp, None)
        active_list.sort(key=lambda item: float(item.get("elapsed_sec", 0.0)), reverse=True)
        return active_list

    def reset_abort_flag(self) -> None:
        """Clears the subprocess abort flag prior to starting a new scan or watcher session."""
        self.abort_subprocesses = False

    def terminate_active_subprocesses(self) -> int:
        """Terminates all tracked child subprocesses cleanly (invoked on Cancel Scan, Watcher Stop, or GUI Close)."""
        self.abort_subprocesses = True
        with self._proc_lock:
            procs = list(self._active_procs)
        terminated = 0
        for p in procs:
            try:
                if p.poll() is None:
                    p.kill()
                    try:
                        p.wait(timeout=1.5)
                    except subprocess.TimeoutExpired:
                        pass
                    terminated += 1
            except OSError:
                pass
        with self._proc_lock:
            self._active_procs.clear()
            self._active_proc_meta.clear()
        if terminated > 0:
            self.log_to_file(
                f"[Subprocess Lifecycle] Terminated {terminated} active child subprocess(es) on cancel/shutdown.",
                level="INFO"
            )
        return terminated

    @staticmethod
    def _summarize_cmd_detail(args: List[Any]) -> str:
        """Builds a compact, safe summary of subprocess CLI arguments for live engine UI telemetry."""
        if not args or len(args) <= 1:
            return ""
        tokens: List[str] = []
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
                try:
                    s = Path(s).name or s
                except Exception:
                    pass
            if len(s) > 48:
                s = s[:45] + "..."
            tokens.append(s)
        summary = " ".join(tokens)
        return summary[:110]

    def __post_init__(self):
        if self.split_multi_episode is None:
            object.__setattr__(self, "split_multi_episode", bool(self.enable_auto_split))
        else:
            object.__setattr__(self, "enable_auto_split", bool(self.split_multi_episode))
        if self.auto_stitch_parts is None:
            object.__setattr__(self, "auto_stitch_parts", self.multipart_handling_mode == "merge")
        else:
            object.__setattr__(self, "multipart_handling_mode", "merge" if bool(self.auto_stitch_parts) else "keep_ptx")
        if self.inject_srt_into_mkv is None:
            object.__setattr__(self, "inject_srt_into_mkv", self.subtitle_delivery_mode in ("both", "inject_only"))
        else:
            if not bool(self.inject_srt_into_mkv) and self.subtitle_delivery_mode != "sidecar_only":
                object.__setattr__(self, "subtitle_delivery_mode", "sidecar_only")

        if self.data_dir is not None:
            d = Path(self.data_dir)
            self.data_dir = d
            def_home = _default_data_home()
            if Path(self.source_dir) == _default_source_dir():
                self.source_dir = d / "rips"
            if Path(self.staging_dir) == _default_staging_dir():
                self.staging_dir = self.source_dir / ".staging"
            if Path(self.processed_dir) == _default_processed_dir():
                self.processed_dir = d / "processed"
            if Path(self.scratch_dir) == _default_scratch_dir():
                self.scratch_dir = d / "scratch"
            if Path(self.cache_dir) == _default_cache_dir():
                self.cache_dir = d / "cache"
            if Path(self.config_file) == _default_config_file():
                self.config_file = d / "config.json"
            if Path(self.tmdb_cache_path) == _default_cache_dir() / "tmdb_cache.json":
                self.tmdb_cache_path = Path(self.cache_dir) / "tmdb_cache.json"
            if Path(self.jobs_db_path) == def_home / "jobs.db":
                self.jobs_db_path = d / "jobs.db"

        if self.log_dir is not None:
            self.log_dir = Path(self.log_dir)
            self._log_dir_explicit = True
        elif self.data_dir is not None:
            self.log_dir = self.data_dir / "logs"
            self._log_dir_explicit = True
        elif "unittest" in sys.modules:
            self.log_dir = _UNITTEST_FALLBACK_LOG_DIR
            self._log_dir_explicit = False
        else:
            env_log = (os.environ.get("REDROOM_LOG_DIR") or os.environ.get("LOG_DIR") or "").strip()
            env_data = _resolve_env_data_dir()
            if env_log:
                self.log_dir = Path(env_log)
                self._log_dir_explicit = True
            elif env_data is not None:
                self.log_dir = env_data / "logs"
                self._log_dir_explicit = True
            else:
                self.log_dir = _DEFAULT_REPO_LOG_DIR
                self._log_dir_explicit = False
        self.refresh_forensic_tool_paths()

    def get_effective_media_libraries(self) -> List[Path]:
        """Returns all configured master library roots, always including `processed_dir` and deduplicating paths."""
        out: List[Path] = []
        seen: set[str] = set()
        candidates: List[Path] = []
        if self.processed_dir is not None and str(self.processed_dir).strip():
            candidates.append(Path(self.processed_dir))
        for lib in (self.media_libraries or []):
            if lib is not None and str(lib).strip():
                candidates.append(Path(lib))
        for p in candidates:
            norm = os.path.normcase(os.path.normpath(str(p)))
            if norm not in seen:
                seen.add(norm)
                out.append(p)
        return out

    def set_media_libraries(self, libraries: List[Any], persist: bool = True) -> List[Path]:
        """Updates the list of master media library directories scanned for existing Movies/TV Shows."""
        cleaned: List[Path] = []
        seen: set[str] = set()
        for raw in (libraries or []):
            s = str(raw or "").strip().strip('"')
            if not s:
                continue
            p = Path(s)
            norm = os.path.normcase(os.path.normpath(str(p)))
            if norm not in seen:
                seen.add(norm)
                cleaned.append(p)
        self.media_libraries = cleaned
        if persist:
            self.save()
        return list(self.media_libraries)

    def apply_data_dir(
        self,
        data_dir: Path,
        update_config_file: bool = True,
        update_log_dir: bool = True,
    ) -> None:
        """Roots all runtime state, working folders, cache, and config under an isolated `data_dir`."""
        d = Path(data_dir)
        self.data_dir = d
        self.source_dir = d / "rips"
        self.staging_dir = d / "rips" / ".staging"
        self.processed_dir = d / "processed"
        self.media_libraries = []
        self.scratch_dir = d / "scratch"
        self.cache_dir = d / "cache"
        self.tmdb_cache_path = d / "cache" / "tmdb_cache.json"
        self.jobs_db_path = d / "jobs.db"
        if update_config_file:
            self.config_file = d / "config.json"
        if update_log_dir:
            self.close_logger()
            self.log_dir = d / "logs"
            self._log_dir_explicit = True

    def validate_sandbox_containment(self, extra_allowed_roots: Optional[List[Path]] = None) -> None:
        """Fail-closed guard: aborts immediately if `data_dir` is active and any runtime I/O path escapes containment."""
        if self.data_dir is None:
            return
        raw_roots = [Path(self.data_dir)]
        for extra in (extra_allowed_roots or []):
            if extra is not None:
                raw_roots.append(Path(extra))
        allowed_norm: List[str] = []
        for r in raw_roots:
            rn = os.path.normcase(os.path.normpath(str(r.resolve())))
            if rn not in allowed_norm:
                allowed_norm.append(rn)

        managed_paths: List[Tuple[str, Optional[Path]]] = [
            ("source_dir", self.source_dir),
            ("staging_dir", self.staging_dir),
            ("processed_dir", self.processed_dir),
            ("scratch_dir", self.scratch_dir),
            ("cache_dir", self.cache_dir),
            ("log_dir", self.log_dir),
            ("config_file", self.config_file),
            ("tmdb_cache_path", self.tmdb_cache_path),
            ("jobs_db_path", self.jobs_db_path),
        ]
        for idx, lib_p in enumerate(self.media_libraries or []):
            managed_paths.append((f"media_libraries[{idx}]", lib_p))
        for field_name, p_val in managed_paths:
            if p_val is None:
                continue
            target_norm = os.path.normcase(os.path.normpath(str(Path(p_val).resolve())))
            contained = any(
                target_norm == root_n or target_norm.startswith(root_n + os.sep)
                for root_n in allowed_norm
            )
            if not contained:
                raise RuntimeError(
                    f"Fail-closed sandbox containment violation: {field_name}='{p_val}' "
                    f"escapes allowed sandbox root(s) {[str(r) for r in raw_roots]}"
                )

    @staticmethod
    def _is_blocked_forensic_tool(tool_id: str, exe_path: str = "") -> bool:
        """Blocks shell interpreters and destructive host-system mutators from the Forensic Tool Registry."""
        tid = str(tool_id or "").strip().lower()
        if tid in FORENSIC_TOOL_BLOCKLIST:
            return True
        if exe_path:
            base = Path(str(exe_path).strip().strip('"')).name.lower()
            stem = Path(base).stem.lower()
            if base in FORENSIC_TOOL_BLOCKLIST or stem in FORENSIC_TOOL_BLOCKLIST:
                return True
        return False

    def _discover_default_forensic_tool_path(self, tool_id: str) -> str:
        """Auto-discovers the best available binary path on the host for a canonical forensic tool."""
        tid = str(tool_id or "").strip().lower()
        if tid == "python":
            return str(sys.executable)

        candidates: List[str] = []
        appdata = os.environ.get("APPDATA", "")
        localappdata = os.environ.get("LOCALAPPDATA", "")
        if tid == "ffmpeg":
            candidates.extend([shutil.which("ffmpeg") or "", self.ffmpeg_path, "ffmpeg"])
        elif tid == "ffprobe":
            candidates.extend([shutil.which("ffprobe") or "", self.ffprobe_path, "ffprobe"])
        elif tid == "mkvmerge":
            candidates.extend([self.mkvmerge_path, r"C:\Program Files\MKVToolNix\mkvmerge.exe", shutil.which("mkvmerge") or ""])
        elif tid == "mkvextract":
            candidates.extend([self.mkvextract_path, r"C:\Program Files\MKVToolNix\mkvextract.exe", shutil.which("mkvextract") or ""])
        elif tid == "mkvinfo":
            candidates.extend([self.mkvinfo_path, r"C:\Program Files\MKVToolNix\mkvinfo.exe", shutil.which("mkvinfo") or ""])
        elif tid == "subtitle_edit":
            candidates.extend([self.subtitle_edit_path, r"C:\Program Files\Subtitle Edit\SubtitleEdit.exe", shutil.which("SubtitleEdit") or ""])
        elif tid in ("chrome_lens_cli", "google_lens"):
            if appdata:
                candidates.append(str(Path(appdata) / "Subtitle Edit" / "Google-Lens" / "chrome-lens-cli.exe"))
            candidates.extend([self.google_lens_path, shutil.which("chrome-lens-cli") or ""])
        elif tid == "tesseract":
            candidates.extend([
                self.tesseract_path,
                r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                r"C:\Program Files\Subtitle Edit\Tesseract5\tesseract.exe",
                r"C:\Program Files\Subtitle Edit\Tesseract302\tesseract.exe",
            ])
            if localappdata:
                candidates.append(str(Path(localappdata) / "Programs" / "Tesseract-OCR" / "tesseract.exe"))
            if appdata:
                se_app = Path(appdata) / "Subtitle Edit"
                if se_app.exists():
                    for td in sorted(se_app.glob("Tesseract*"), reverse=True):
                        candidates.append(str(td / "tesseract.exe"))
            candidates.append(shutil.which("tesseract") or "")
        elif tid == "mediainfo":
            candidates.extend([
                self.mediainfo_path,
                r"C:\Program Files\MediaInfo\MediaInfo.exe",
                r"C:\Program Files (x86)\MediaInfo\MediaInfo.exe",
                shutil.which("mediainfo") or "",
            ])
        else:
            found = shutil.which(tid)
            if found:
                return str(found)
            return ""

        fallback_non_empty = ""
        for cand in candidates:
            c_str = str(cand or "").strip()
            if not c_str:
                continue
            if not fallback_non_empty:
                fallback_non_empty = c_str
            try:
                p = Path(c_str)
                if p.exists() and p.is_file():
                    return str(p)
                w = shutil.which(c_str)
                if w and Path(w).exists():
                    return str(w)
            except OSError:
                continue
        return fallback_non_empty

    def refresh_forensic_tool_paths(self) -> Dict[str, str]:
        """Synchronizes `forensic_tool_paths` with canonical tool attributes and auto-discovered defaults."""
        cleaned: Dict[str, str] = {}
        raw_map = dict(self.forensic_tool_paths or {})
        for raw_k, raw_v in raw_map.items():
            k = str(raw_k or "").strip().lower()
            if k == "google_lens":
                k = "chrome_lens_cli"
            v = str(raw_v or "").strip().strip('"')
            if not k or not _FORENSIC_TOOL_ID_RE.match(k):
                continue
            if self._is_blocked_forensic_tool(k, v):
                continue
            if v:
                cleaned[k] = v

        for tid, spec in DEFAULT_FORENSIC_TOOL_SPECS.items():
            if spec.get("locked"):
                cleaned[tid] = str(sys.executable)
                continue
            sync_attr = spec.get("sync_attr")
            cur_val = cleaned.get(tid, "").strip()
            if not cur_val:
                cur_val = self._discover_default_forensic_tool_path(tid)
            else:
                w = shutil.which(cur_val) if not Path(cur_val).exists() else None
                if w:
                    cur_val = str(w)
            if cur_val:
                cleaned[tid] = cur_val
                if sync_attr and hasattr(self, sync_attr):
                    setattr(self, sync_attr, cur_val)

        self.forensic_tool_paths = cleaned
        return dict(self.forensic_tool_paths)

    def set_forensic_tool_paths(
        self,
        updates: Optional[Dict[str, Optional[str]]] = None,
        remove_ids: Optional[List[str]] = None,
        persist: bool = True,
    ) -> Dict[str, str]:
        """Updates or resets entries in Redroom's pathed Forensic Tool Registry (`forensic_tool_paths`).

        Passing an empty string `""` for a built-in tool resets it to auto-discovered host path;
        passing an empty string or `remove_ids` for a custom user-added tool removes it cleanly.
        """
        cur = dict(self.forensic_tool_paths or {})
        for rem in (remove_ids or []):
            rk = str(rem or "").strip().lower()
            if rk and rk not in DEFAULT_FORENSIC_TOOL_SPECS:
                cur.pop(rk, None)

        for raw_k, raw_v in (updates or {}).items():
            k = str(raw_k or "").strip().lower()
            if k == "google_lens":
                k = "chrome_lens_cli"
            if not k or not _FORENSIC_TOOL_ID_RE.match(k):
                raise ValueError(f"Invalid forensic tool ID '{raw_k}' (use lowercase letters, digits, '_' or '-').")
            spec = DEFAULT_FORENSIC_TOOL_SPECS.get(k)
            if spec and spec.get("locked"):
                cur[k] = str(sys.executable)
                continue
            val = str(raw_v or "").strip().strip('"')
            if self._is_blocked_forensic_tool(k, val):
                raise PermissionError(f"Executable '{raw_v or k}' is blocked by Redroom sandbox security policy.")
            if not val:
                cur.pop(k, None)
                if spec and spec.get("sync_attr"):
                    # Reset underlying attribute to discovered default on refresh
                    setattr(self, spec["sync_attr"], "")
            else:
                cur[k] = val
                if spec and spec.get("sync_attr"):
                    setattr(self, spec["sync_attr"], val)

        self.forensic_tool_paths = cur
        self.refresh_forensic_tool_paths()
        if persist:
            self.save()
        return dict(self.forensic_tool_paths)

    def resolve_forensic_tool_binary(self, tool_id: str) -> Optional[Path]:
        """Resolves a registered `tool_id` strictly from Redroom's allowlisted & pathed Forensic Tool Registry."""
        tid = str(tool_id or "").strip().lower()
        if tid == "google_lens":
            tid = "chrome_lens_cli"
        if not tid or self._is_blocked_forensic_tool(tid):
            return None
        if not self.forensic_tool_paths:
            self.refresh_forensic_tool_paths()
        if tid == "python":
            p_py = Path(sys.executable)
            if p_py.name.lower() == "pythonw.exe":
                console_py = p_py.with_name("python.exe")
                if console_py.exists():
                    return console_py
            return p_py if p_py.exists() else None

        raw_p = str(self.forensic_tool_paths.get(tid, "") or "").strip().strip('"')
        if not raw_p and tid in DEFAULT_FORENSIC_TOOL_SPECS:
            raw_p = self._discover_default_forensic_tool_path(tid)
        if not raw_p or self._is_blocked_forensic_tool(tid, raw_p):
            return None
        try:
            cand = Path(raw_p)
            if cand.exists() and cand.is_file():
                return cand.resolve()
            found = shutil.which(raw_p)
            if found:
                fp = Path(found)
                if fp.exists() and fp.is_file() and not self._is_blocked_forensic_tool(tid, str(fp)):
                    return fp.resolve()
        except OSError:
            return None
        return None

    def get_forensic_tool_registry(self) -> List[Dict[str, Any]]:
        """Returns structured metadata, configured paths, and live binary availability for all registered forensic tools."""
        if not self.forensic_tool_paths:
            self.refresh_forensic_tool_paths()
        rows: List[Dict[str, Any]] = []
        ordered_ids = list(DEFAULT_FORENSIC_TOOL_SPECS.keys()) + sorted(
            k for k in self.forensic_tool_paths.keys() if k not in DEFAULT_FORENSIC_TOOL_SPECS
        )
        for tid in ordered_ids:
            spec = DEFAULT_FORENSIC_TOOL_SPECS.get(tid, {})
            resolved = self.resolve_forensic_tool_binary(tid)
            cfg_path = (
                (str(resolved) if resolved else str(sys.executable))
                if spec.get("locked")
                else str(self.forensic_tool_paths.get(tid, "") or "")
            )
            is_builtin = tid in DEFAULT_FORENSIC_TOOL_SPECS
            hint = spec.get("usage_hint") or f"Custom pathed media/forensic binary ({tid})"
            rows.append({
                "id": tid,
                "label": spec.get("label") or f"Custom Pathed Tool ({tid})",
                "configured_path": cfg_path,
                "resolved_path": str(resolved) if resolved else "",
                "ok": resolved is not None,
                "available": resolved is not None,
                "required": bool(spec.get("required", False)),
                "builtin": is_builtin,
                "custom": not is_builtin,
                "locked": bool(spec.get("locked", False)),
                "usage_hint": hint,
                "description": hint,
            })
        return rows

    def _get_logger(self) -> RedroomLogger:
        with self._logger_lock:
            if (
                not self._log_dir_explicit
                and "unittest" in sys.modules
                and Path(self.log_dir) == _DEFAULT_REPO_LOG_DIR
            ):
                self.log_dir = _UNITTEST_FALLBACK_LOG_DIR
            if self._file_logger is None or self._file_logger.log_dir != Path(self.log_dir):
                if self._file_logger is not None:
                    self._file_logger.close()
                self._file_logger = RedroomLogger(
                    log_dir=Path(self.log_dir),
                    retention_days=self.log_retention_days,
                    fallback_dir=Path(self.cache_dir) / "logs"
                )
                if "unittest" not in sys.modules and "pytest" not in sys.modules:
                    self._file_logger.install_crash_hooks()
            return self._file_logger

    def set_log_dir(self, custom_path: Path, persist: bool = False):
        """Dynamically updates the persistent log directory and reconfigures file handlers."""
        with self._logger_lock:
            self.log_dir = Path(custom_path)
            self._log_dir_explicit = True
            if self._file_logger is not None:
                self._file_logger.reconfigure(self.log_dir, retention_days=self.log_retention_days)
        self._get_logger()
        if persist:
            self.save()

    def log_to_file(self, msg: str, level: str = "INFO"):
        """Writes a log entry to logs/redroom.log and logs/redroom_YYYY-MM-DD.log."""
        try:
            self._get_logger().write(msg, level=level)
        except Exception:
            pass

    def close_logger(self):
        """Flushes and closes file logger handles."""
        with self._logger_lock:
            if self._file_logger is not None:
                self._file_logger.close()
                self._file_logger = None

    def __del__(self):
        try:
            self.close_logger()
        except Exception:
            pass

    def set_scratch_dir(self, custom_path: Path, persist: bool = False):
        """Dynamically overrides the high-speed NVMe scratch/working directory and ensures it exists."""
        self.scratch_dir = Path(custom_path)
        try:
            self.scratch_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        if persist:
            self.save()

    def set_confidence_threshold(self, threshold: float, persist: bool = True) -> float:
        """Validates and updates the confidence threshold (accepts 0.50..0.99 or 50..99 percentage)."""
        val = float(threshold)
        if val > 1.0:
            val = val / 100.0
        val = max(0.50, min(0.99, round(val, 4)))
        self.confidence_threshold = val
        if persist:
            self.save()
        return self.confidence_threshold

    @staticmethod
    def resolve_priority_flag(priority: Any, default_flag: int = NORMAL_PRIORITY_CLASS) -> int:
        """Resolves a priority name ('low', 'below_normal', 'normal', 'above_normal', 'high') or Win32 int flag."""
        if isinstance(priority, int):
            return priority
        key = str(priority or "").strip().lower().replace(" ", "_").replace("-", "_")
        return PRIORITY_NAME_TO_FLAG.get(key, default_flag)

    def get_effective_process_priority(self, priority_override: Any = None) -> int:
        """Returns the effective Win32 priority class (explicit override -> thread-local override -> global config)."""
        if priority_override is not None:
            return self.resolve_priority_flag(priority_override, self.process_priority)
        tls_flag = getattr(_PRIORITY_TLS, "priority_flag", None)
        if isinstance(tls_flag, int):
            return tls_flag
        return self.process_priority

    def set_scoped_priority_override(self, priority: Optional[Any]) -> Optional[int]:
        """Sets or clears a thread-local subprocess priority override for scheduled jobs."""
        prev = getattr(_PRIORITY_TLS, "priority_flag", None)
        if priority is None:
            _PRIORITY_TLS.priority_flag = None
        else:
            _PRIORITY_TLS.priority_flag = self.resolve_priority_flag(priority, self.process_priority)
        return prev

    def set_process_priority(self, priority: Any, persist: bool = True) -> int:
        """Sets subprocess priority class by name ('low', 'below_normal', 'normal', 'above_normal', 'high') or Win32 flag."""
        if isinstance(priority, int):
            self.process_priority = priority
            if priority == IDLE_PRIORITY_CLASS:
                self.process_priority_name = "low"
            elif priority == BELOW_NORMAL_PRIORITY_CLASS:
                self.process_priority_name = "below_normal"
            elif priority in (ABOVE_NORMAL_PRIORITY_CLASS, HIGH_PRIORITY_CLASS):
                self.process_priority_name = "high"
            else:
                self.process_priority_name = "normal"
        else:
            key = str(priority or "normal").strip().lower().replace(" ", "_").replace("-", "_")
            if key in ("low", "idle"):
                self.process_priority_name = "low"
                self.process_priority = IDLE_PRIORITY_CLASS
            elif key in ("background", "below_normal"):
                self.process_priority_name = "below_normal"
                self.process_priority = BELOW_NORMAL_PRIORITY_CLASS
            elif key == "above_normal":
                self.process_priority_name = "above_normal"
                self.process_priority = ABOVE_NORMAL_PRIORITY_CLASS
            elif key in ("high", "fast"):
                self.process_priority_name = "high"
                self.process_priority = ABOVE_NORMAL_PRIORITY_CLASS
            else:
                self.process_priority_name = "normal"
                self.process_priority = NORMAL_PRIORITY_CLASS
        with self._proc_lock:
            active_snapshot = list(self._active_procs)
        for p in active_snapshot:
            if p.poll() is None:
                enforce_process_priority(p.pid, self.process_priority)
        if persist:
            self.save()
        return self.process_priority

    def set_subtitle_mode(self, mode: str, persist: bool = True) -> str:
        """Sets subtitle extraction mode: 'full' | 'primary' | 'off'."""
        norm = str(mode or "full").strip().lower()
        if norm in ("full", "full_suite", "all", "suite"):
            self.subtitle_mode = "full"
        elif norm in ("primary", "primary_only", "main", "master"):
            self.subtitle_mode = "primary"
        elif norm in ("off", "none", "skip", "false", "0"):
            self.subtitle_mode = "off"
        else:
            self.subtitle_mode = "full"
        if persist:
            self.save()
        return self.subtitle_mode

    def set_multipart_handling_mode(self, mode: str, persist: bool = True) -> str:
        """Sets multi-part media handling mode: 'merge' (default) | 'keep_ptx'."""
        self.multipart_handling_mode = mode
        if persist:
            self.save()
        return self.multipart_handling_mode

    def set_subtitle_delivery_mode(self, mode: str, persist: bool = True) -> str:
        """Sets subtitle delivery mode: 'both' (default) | 'sidecar_only' | 'inject_only'."""
        self.subtitle_delivery_mode = mode
        if persist:
            self.save()
        return self.subtitle_delivery_mode

    def set_tv_episode_ordering_source(self, source: str, persist: bool = True) -> str:
        """Sets canonical TV episode ordering source: 'tvdb_aired' (default) | 'tmdb'."""
        self.tv_episode_ordering_source = source
        if persist:
            self.save()
        return self.tv_episode_ordering_source

    def set_ai_escalation_mode(self, mode: str, persist: bool = True) -> str:
        """Sets Antigravity AI escalation mode: 'tiered' (Tier 1->2->3, +Tier 4 when enable_tier4_auto=True) | 'tier4' | 'micro' | 'manual'."""
        norm = str(mode or "tiered").strip().lower()
        if norm in ("tier4", "tiered4", "unleashed", "uncapped"):
            self.ai_escalation_mode = "tier4"
            self.enable_tier4_auto = True
        elif norm in ("tiered", "tiered (full ai)", "full", "full_ai", "auto", "all"):
            self.ai_escalation_mode = "tiered"
        elif norm in ("micro", "micro-brief (frugal)", "micro_brief", "frugal", "tier1"):
            self.ai_escalation_mode = "micro"
        elif norm in ("manual", "manual only", "manual_only", "off", "none", "disabled", "false", "0"):
            self.ai_escalation_mode = "manual"
        else:
            self.ai_escalation_mode = "tiered"
        if persist:
            self.save()
        return self.ai_escalation_mode

    def clean_scratch_and_orphans(
        self,
        max_age_hours: float = 12.0,
        dry_run: bool = False
    ) -> Dict[str, Any]:
        """Sweeps orphaned scratch files and abandoned staging folders using configured paths."""
        return clean_scratch_and_orphans(
            scratch_dir=self.scratch_dir,
            staging_dir=self.staging_dir,
            max_age_hours=max_age_hours,
            dry_run=dry_run
        )

    def save(self, custom_path: Optional[Path] = None) -> bool:
        """Atomically persists Redroom settings to config.json while preserving any existing external keys."""
        return save_config_json(self, custom_path=custom_path)

    def clear_gemini_api_key(self, persist: bool = True) -> None:
        """Explicitly clears the persisted Gemini API key from memory and config.json."""
        self.gemini_api_key = ""
        self._clear_gemini_key_pending = True
        if persist:
            self.save()

    @staticmethod
    def _parse_dotenv_file(dotenv_path: Path) -> Dict[str, str]:
        """Parses simple KEY=VALUE lines from an optional .env file without mutating os.environ."""
        out: Dict[str, str] = {}
        if not dotenv_path or not dotenv_path.exists() or not dotenv_path.is_file():
            return out
        try:
            for raw_line in dotenv_path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                if line.lower().startswith("export "):
                    line = line[7:].strip()
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip()
                if len(v) >= 2 and ((v[0] == '"' and v[-1] == '"') or (v[0] == "'" and v[-1] == "'")):
                    v = v[1:-1].strip()
                if k:
                    out[k] = v
        except OSError:
            pass
        return out

    @classmethod
    def load(
        cls,
        custom_path: Optional[Path] = None,
        data_dir: Optional[Path] = None,
        log_dir: Optional[Path] = None,
        test_mode: Optional[bool] = None,
        headless: Optional[bool] = None,
    ) -> "RedroomConfig":
        config = cls()
        eff_data_dir = Path(data_dir) if data_dir is not None else _resolve_env_data_dir()
        env_cfg = (os.environ.get("REDROOM_CONFIG_FILE") or os.environ.get("CONFIG_FILE") or "").strip()
        env_log_raw = (os.environ.get("REDROOM_LOG_DIR") or os.environ.get("LOG_DIR") or "").strip()
        eff_log_dir = Path(log_dir) if log_dir is not None else (Path(env_log_raw) if env_log_raw else None)

        env_tm = (os.environ.get("REDROOM_TEST_MODE") or "").strip().lower() in ("1", "true", "yes", "on")
        env_hl = (os.environ.get("REDROOM_HEADLESS") or "").strip().lower() in ("1", "true", "yes", "on")
        config.test_mode = bool(test_mode) if test_mode is not None else env_tm
        config.headless = bool(headless) if headless is not None else env_hl

        if eff_data_dir is not None:
            config.apply_data_dir(
                eff_data_dir,
                update_config_file=(custom_path is None and not env_cfg),
                update_log_dir=(eff_log_dir is None),
            )

        if custom_path is not None:
            config.config_file = Path(custom_path)
        elif env_cfg:
            config.config_file = Path(env_cfg)
        
        # Load external config if available
        json_path = Path(custom_path or config.config_file)
        if not json_path.exists() and (json_path.parent / "settings.json").exists():
            json_path = json_path.parent / "settings.json"
        if json_path.exists():
            try:
                with open(json_path, "r", encoding="utf-8-sig") as f:
                    data = json.load(f)
                    if "source_dir" in data and data["source_dir"]:
                        config.source_dir = Path(data["source_dir"])
                        config.staging_dir = config.source_dir / ".staging"
                    if "staging_dir" in data and data["staging_dir"]:
                        config.staging_dir = Path(data["staging_dir"])
                    if "processed_dir" in data and data["processed_dir"]:
                        config.processed_dir = Path(data["processed_dir"])
                    if isinstance(data.get("media_libraries"), list):
                        config.set_media_libraries(data["media_libraries"], persist=False)
                    if "scratch_dir" in data and data["scratch_dir"]:
                        config.scratch_dir = Path(data["scratch_dir"])
                    if "cache_dir" in data and data["cache_dir"]:
                        config.cache_dir = Path(data["cache_dir"])
                    if "log_dir" in data and data["log_dir"]:
                        config.log_dir = Path(data["log_dir"])
                        config._log_dir_explicit = True
                    if "auto_promote_default" in data:
                        config.auto_promote_default = bool(data["auto_promote_default"])
                    if "auto_watcher_default" in data:
                        config.auto_watcher_default = bool(data["auto_watcher_default"])
                    if "redroom_confidence_threshold" in data and data["redroom_confidence_threshold"] is not None:
                        val = float(data["redroom_confidence_threshold"])
                        if val > 1.0:
                            val /= 100.0
                        config.confidence_threshold = max(0.50, min(0.99, val))
                    if "stall_timeout_seconds" in data and data["stall_timeout_seconds"] is not None:
                        config.stall_timeout_seconds = max(5.0, float(data["stall_timeout_seconds"]))
                    if "file_stability_seconds" in data and data["file_stability_seconds"] is not None:
                        config.file_stability_seconds = int(data["file_stability_seconds"])
                    if "log_retention_days" in data and data["log_retention_days"] is not None:
                        config.log_retention_days = int(data["log_retention_days"])
                    if "asr_full_transcribe_max_seconds" in data:
                        val = data["asr_full_transcribe_max_seconds"]
                        config.asr_full_transcribe_max_seconds = float(val) if val is not None else None
                    if "process_priority_name" in data and data["process_priority_name"]:
                        config.set_process_priority(data["process_priority_name"], persist=False)
                    if "subtitle_mode" in data and data["subtitle_mode"]:
                        config.set_subtitle_mode(data["subtitle_mode"], persist=False)
                    if "ai_escalation_mode" in data and data["ai_escalation_mode"]:
                        config.set_ai_escalation_mode(data["ai_escalation_mode"], persist=False)
                    if "enable_tier4_auto" in data:
                        config.enable_tier4_auto = bool(data["enable_tier4_auto"])
                    if "deep_scan" in data:
                        config.deep_scan = bool(data["deep_scan"])
                    if "enable_asr_fallback" in data:
                        config.enable_asr_fallback = bool(data["enable_asr_fallback"])
                    if "enable_auto_split" in data:
                        config.enable_auto_split = bool(data["enable_auto_split"])
                    if "auto_stitch_parts" in data and data["auto_stitch_parts"] is not None:
                        config.auto_stitch_parts = bool(data["auto_stitch_parts"])
                    elif "autoStitchParts" in data and data["autoStitchParts"] is not None:
                        config.auto_stitch_parts = bool(data["autoStitchParts"])
                    if "multipart_handling_mode" in data and data["multipart_handling_mode"]:
                        config.set_multipart_handling_mode(str(data["multipart_handling_mode"]), persist=False)
                    elif "multipartHandlingMode" in data and data["multipartHandlingMode"]:
                        config.set_multipart_handling_mode(str(data["multipartHandlingMode"]), persist=False)
                    if "inject_srt_into_mkv" in data and data["inject_srt_into_mkv"] is not None:
                        config.inject_srt_into_mkv = bool(data["inject_srt_into_mkv"])
                    elif "injectSrtIntoMkv" in data and data["injectSrtIntoMkv"] is not None:
                        config.inject_srt_into_mkv = bool(data["injectSrtIntoMkv"])
                    if "subtitle_delivery_mode" in data and data["subtitle_delivery_mode"]:
                        config.set_subtitle_delivery_mode(str(data["subtitle_delivery_mode"]), persist=False)
                    elif "subtitleDeliveryMode" in data and data["subtitleDeliveryMode"]:
                        config.set_subtitle_delivery_mode(str(data["subtitleDeliveryMode"]), persist=False)
                    if "tv_episode_ordering_source" in data and data["tv_episode_ordering_source"]:
                        config.set_tv_episode_ordering_source(str(data["tv_episode_ordering_source"]), persist=False)
                    elif "tvEpisodeOrderingSource" in data and data["tvEpisodeOrderingSource"]:
                        config.set_tv_episode_ordering_source(str(data["tvEpisodeOrderingSource"]), persist=False)
                    if "keep_source_on_promote" in data:
                        config.keep_source_on_promote = bool(data["keep_source_on_promote"])
                    if "verify_promotions" in data:
                        config.verify_promotions = bool(data["verify_promotions"])
                    if "write_hash_sidecars_on_promote" in data:
                        config.write_hash_sidecars_on_promote = bool(data["write_hash_sidecars_on_promote"])
                    if "auto_align_with_sister_apps" in data:
                        config.auto_align_with_sister_apps = bool(data["auto_align_with_sister_apps"])
                    if "hide_console_window" in data:
                        config.hide_console_window = bool(data["hide_console_window"])
                    if "movie_runtime_tolerance_pct" in data and data["movie_runtime_tolerance_pct"] is not None:
                        config.movie_runtime_tolerance_pct = max(0.02, min(0.50, float(data["movie_runtime_tolerance_pct"])))
                    if "tv_runtime_tolerance_pct" in data and data["tv_runtime_tolerance_pct"] is not None:
                        config.tv_runtime_tolerance_pct = max(0.02, min(0.50, float(data["tv_runtime_tolerance_pct"])))
                    if "tmdb_api_key" in data and data["tmdb_api_key"]:
                        config.tmdb_api_key = data["tmdb_api_key"]
                    if "open_subtitles_api_key" in data:
                        config.open_subtitles_api_key = data["open_subtitles_api_key"]
                    if "gemini_api_key" in data and data["gemini_api_key"]:
                        config.gemini_api_key = str(data["gemini_api_key"]).strip()
                    if "antigravity_cli_path" in data and data["antigravity_cli_path"] is not None:
                        config.antigravity_cli_path = str(data["antigravity_cli_path"]).strip()
                    if "ai_local_openai_url" in data and data["ai_local_openai_url"] is not None:
                        config.ai_local_openai_url = str(data["ai_local_openai_url"]).strip()
                    if "ai_local_model_name" in data and data["ai_local_model_name"] is not None:
                        config.ai_local_model_name = str(data["ai_local_model_name"]).strip()
                    if "ai_litert_model_path" in data and data["ai_litert_model_path"] is not None:
                        config.ai_litert_model_path = str(data["ai_litert_model_path"]).strip()
                    if "web_host" in data and data["web_host"]:
                        config.web_host = str(data["web_host"]).strip()
                    if "web_port" in data and data["web_port"] is not None:
                        config.web_port = max(1024, min(65535, int(data["web_port"])))
                    if "trust_localhost" in data:
                        config.trust_localhost = bool(data["trust_localhost"])
                    if "trust_tailscale_headers" in data:
                        config.trust_tailscale_headers = bool(data["trust_tailscale_headers"])
                    if "admin_pin_hash" in data and data["admin_pin_hash"] is not None:
                        config.admin_pin_hash = str(data["admin_pin_hash"]).strip()
                    if "api_token" in data and data["api_token"] is not None:
                        config.api_token = str(data["api_token"]).strip()
                    if "ui_density" in data and data["ui_density"]:
                        d_norm = str(data["ui_density"]).strip().lower()
                        config.ui_density = d_norm if d_norm in ("compact", "comfortable", "touch") else "compact"
                    if isinstance(data.get("forensic_tool_paths"), dict):
                        config.forensic_tool_paths = {
                            str(k).strip().lower(): str(v).strip()
                            for k, v in data["forensic_tool_paths"].items()
                            if str(k).strip() and str(v or "").strip()
                        }
                        for tid_k, spec_k in DEFAULT_FORENSIC_TOOL_SPECS.items():
                            s_attr = spec_k.get("sync_attr")
                            if s_attr and tid_k in config.forensic_tool_paths and config.forensic_tool_paths[tid_k]:
                                setattr(config, s_attr, config.forensic_tool_paths[tid_k])
            except Exception as e:
                print(f"[Warning] Could not parse config file {json_path}: {e}")

        # Check optional .env files (config directory, plus install/repo root when not sandboxed) as fallback
        dotenv_candidates = [json_path.parent / ".env"]
        if eff_data_dir is None:
            inst_root = _resolve_install_or_repo_root()
            dotenv_candidates.append(inst_root / ".env")
            dotenv_candidates.append(inst_root / "data" / ".env")
            pkg_root = Path(__file__).resolve().parents[2]
            if pkg_root != inst_root:
                dotenv_candidates.append(pkg_root / ".env")
        for dotenv_candidate in dotenv_candidates:
            dotenv_vals = cls._parse_dotenv_file(dotenv_candidate)
            if not dotenv_vals:
                continue
            if not config.tmdb_api_key and dotenv_vals.get("TMDB_API_KEY"):
                config.tmdb_api_key = dotenv_vals["TMDB_API_KEY"].strip()
            if not config.gemini_api_key:
                dotenv_key = (dotenv_vals.get("GEMINI_API_KEY") or dotenv_vals.get("GOOGLE_API_KEY") or "").strip()
                if dotenv_key:
                    config.gemini_api_key = dotenv_key
            if not config.ai_local_openai_url and dotenv_vals.get("REDROOM_LOCAL_OPENAI_URL"):
                config.ai_local_openai_url = dotenv_vals["REDROOM_LOCAL_OPENAI_URL"].strip()
            if not config.ai_local_model_name and dotenv_vals.get("REDROOM_LOCAL_MODEL"):
                config.ai_local_model_name = dotenv_vals["REDROOM_LOCAL_MODEL"].strip()

        # Override with environment variable if present
        env_tmdb_key = os.environ.get("TMDB_API_KEY", "").strip()
        if env_tmdb_key:
            config.tmdb_api_key = env_tmdb_key
        env_gemini_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
        if env_gemini_key:
            config.gemini_api_key = env_gemini_key
        env_agy_cli = os.environ.get("ANTIGRAVITY_CLI_PATH", "").strip()
        if env_agy_cli:
            config.antigravity_cli_path = env_agy_cli
        env_local_url = os.environ.get("REDROOM_LOCAL_OPENAI_URL", "").strip()
        if env_local_url:
            config.ai_local_openai_url = env_local_url
        env_local_model = os.environ.get("REDROOM_LOCAL_MODEL", "").strip()
        if env_local_model:
            config.ai_local_model_name = env_local_model
        if eff_log_dir is not None:
            config.log_dir = eff_log_dir
            config._log_dir_explicit = True
        env_t4 = os.environ.get("REDROOM_TIER4_AUTO", "").strip().lower()
        if env_t4 in ("1", "true", "yes", "on"):
            config.enable_tier4_auto = True
        elif env_t4 in ("0", "false", "no", "off"):
            config.enable_tier4_auto = False

        # Resolve executables if defaults not found
        if not Path(config.mkvmerge_path).exists():
            found = shutil.which("mkvmerge")
            if found:
                config.mkvmerge_path = found
                
        if not Path(config.mkvextract_path).exists():
            found = shutil.which("mkvextract")
            if found:
                config.mkvextract_path = found
                
        if not Path(config.subtitle_edit_path).exists():
            found = shutil.which("SubtitleEdit")
            if found:
                config.subtitle_edit_path = found

        found_ff = shutil.which("ffmpeg")
        if found_ff and config.ffmpeg_path in ("", "ffmpeg"):
            config.ffmpeg_path = found_ff
            
        found_probe = shutil.which("ffprobe")
        if found_probe and config.ffprobe_path in ("", "ffprobe"):
            config.ffprobe_path = found_probe

        config.refresh_forensic_tool_paths()
        heal_polluted_temp_paths_if_needed(
            config=config,
            json_path=json_path,
            eff_data_dir=eff_data_dir,
            default_scratch_fn=_default_scratch_dir,
            default_cache_fn=_default_cache_dir,
            default_log_dir=_DEFAULT_REPO_LOG_DIR,
        )

        # Fail-closed sandbox containment check BEFORE creating any directories on disk
        if eff_data_dir is not None:
            extra_roots: List[Path] = []
            if eff_log_dir is not None:
                extra_roots.append(eff_log_dir)
            if custom_path is not None or env_cfg:
                extra_roots.append(json_path.parent)
            config.validate_sandbox_containment(extra_allowed_roots=extra_roots)

        # Ensure required directories exist safely (do not crash import if scratch drive is offline)
        for req_dir in (config.scratch_dir, config.cache_dir, config.log_dir):
            try:
                req_dir.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                print(f"[Warning] Could not initialize directory {req_dir}: {e}")
        
        return config

    def _log_subprocess_result(self, args: list[str], res: subprocess.CompletedProcess):
        """Logs unexpected non-zero subprocess exit codes and stderr snippets to persistent log files."""
        if not args or self.abort_subprocesses:
            return
        exe_name = Path(str(args[0])).name.lower()
        is_mkvtoolnix = "mkvmerge" in exe_name or "mkvextract" in exe_name
        allowed_codes = (0, 1) if is_mkvtoolnix else (0,)
        if res.returncode not in allowed_codes:
            raw_err = getattr(res, "stderr", None) or getattr(res, "stdout", None) or ""
            if isinstance(raw_err, bytes):
                err_str = raw_err.decode("utf-8", errors="replace").strip()
            else:
                err_str = str(raw_err).strip()
            snippet = err_str[:500].replace("\r", " ").replace("\n", " | ")
            arg_summary = self._summarize_cmd_detail(args)
            self.log_to_file(
                f"[Subprocess Warning] '{exe_name}' exited with code {res.returncode}. "
                f"Args: {arg_summary} | Output: {snippet}",
                level="WARNING"
            )

    def run_cmd(
        self,
        args: list[str],
        heartbeat_callback: Optional[Callable[[float], None]] = None,
        heartbeat_interval: float = 1.0,
        line_callback: Optional[Callable[[str], None]] = None,
        telemetry_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
        watched_paths: Optional[List[Path]] = None,
        stall_timeout: Optional[float] = None,
        external_activity_probe: Optional[Callable[[], float]] = None,
        **kwargs
    ) -> subprocess.CompletedProcess:
        """Runs a subprocess with configured Win32 priority and Multi-Signal Liveness Watchdog.
        
        When stall_timeout, line_callback, or telemetry_callback is provided:
        - Monitors 3 forward-progress signals every heartbeat_interval:
          1. Stdout/Stderr stream bytes (and invokes line_callback on \\r or \\n lines)
          2. Output file growth / mtime across watched_paths
          3. Win32 GetProcessIoCounters (ReadTransferCount & WriteTransferCount)
        - Resets stall timer whenever any signal advances, so throttled background I/O never times out!
        - Only terminates with subprocess.TimeoutExpired if all 3 signals are frozen for stall_timeout seconds.
        """
        if self.abort_subprocesses:
            empty_out: Any = "" if kwargs.get("text") else b""
            return subprocess.CompletedProcess(args, returncode=-2, stdout=empty_out, stderr=empty_out)

        allow_console_window = bool(kwargs.pop("allow_console_window", False))
        priority_override = kwargs.pop("priority_override", None)
        eff_priority = self.get_effective_process_priority(priority_override)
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
        cmd_detail = self._summarize_cmd_detail(args)
        use_watchdog = (
            stall_timeout is not None
            or line_callback is not None
            or telemetry_callback is not None
            or bool(watched_paths)
        )

        if not use_watchdog:
            wall_timeout = kwargs.pop("timeout", None)
            check = bool(kwargs.pop("check", False))
            input_data = kwargs.pop("input", None)
            if kwargs.pop("capture_output", False):
                kwargs["stdout"] = subprocess.PIPE
                kwargs["stderr"] = subprocess.PIPE

            proc = subprocess.Popen(args, creationflags=creationflags, **kwargs)
            proc_pid = int(getattr(proc, "pid", 0) or 0)
            with self._proc_lock:
                self._active_procs.add(proc)
                if proc_pid:
                    self._active_proc_meta[proc_pid] = {
                        "exe": exe_name,
                        "detail": cmd_detail,
                        "started_monotonic": time.monotonic(),
                    }

            if os.name == "nt":
                def _post_spawn_priority_simple():
                    for delay_s in (0.04, 0.12, 0.25, 0.50):
                        time.sleep(delay_s)
                        if proc.poll() is not None:
                            return
                        enforce_process_priority(proc.pid, self.get_effective_process_priority(priority_override))

                threading.Thread(target=_post_spawn_priority_simple, daemon=True).start()

            start_time = time.monotonic()
            done_event = threading.Event()
            comm_holder: Dict[str, Any] = {}
            exc_holder: Dict[str, BaseException] = {}

            def _comm_worker():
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
                    try:
                        proc.kill()
                        proc.wait(timeout=1.0)
                    except OSError:
                        pass
                    exc_holder["err"] = ex
                finally:
                    done_event.set()

            t = threading.Thread(target=_comm_worker, daemon=True)
            t.start()

            interval = max(0.05, float(heartbeat_interval))
            while not done_event.wait(timeout=interval):
                if self.abort_subprocesses:
                    try:
                        proc.kill()
                    except OSError:
                        pass
                elif os.name == "nt" and proc.poll() is None:
                    enforce_process_priority(proc.pid, self.get_effective_process_priority(priority_override))
                if heartbeat_callback and callable(heartbeat_callback):
                    elapsed = time.monotonic() - start_time
                    try:
                        heartbeat_callback(elapsed)
                    except Exception:
                        pass

            t.join()
            with self._proc_lock:
                self._active_procs.discard(proc)
                if proc_pid:
                    self._active_proc_meta.pop(proc_pid, None)

            if "err" in exc_holder:
                err = exc_holder["err"]
                if isinstance(err, subprocess.TimeoutExpired):
                    self.log_to_file(
                        f"[Subprocess Timeout] '{exe_name}' timed out after {err.timeout}s. Args: {cmd_detail}",
                        level="ERROR"
                    )
                raise err

            retcode = proc.poll()
            if retcode is None:
                retcode = -1
            if check and retcode != 0:
                raise subprocess.CalledProcessError(
                    retcode, args, output=comm_holder.get("out"), stderr=comm_holder.get("err")
                )
            res = subprocess.CompletedProcess(
                args=args,
                returncode=retcode,
                stdout=comm_holder.get("out"),
                stderr=comm_holder.get("err"),
            )
            if not self.abort_subprocesses:
                self._log_subprocess_result(args, res)
            return res

        # --- Multi-Signal Liveness Watchdog & Streaming Mode ---
        # Pop wall-clock timeout so stall_timeout governs liveness instead of killing slow HDD reads
        wall_timeout = kwargs.pop("timeout", None)
        effective_stall_timeout = (
            float(stall_timeout)
            if stall_timeout is not None
            else (float(wall_timeout) if wall_timeout is not None else self.stall_timeout_seconds)
        )
        want_text = bool(
            kwargs.pop("text", False)
            or kwargs.pop("universal_newlines", False)
            or kwargs.get("encoding") is not None
        )
        encoding = kwargs.pop("encoding", None) or "utf-8"
        errors = kwargs.pop("errors", None) or "replace"
        kwargs.pop("capture_output", None)
        kwargs.pop("stdout", None)
        kwargs.pop("stderr", None)

        proc = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=creationflags,
            **kwargs
        )
        proc_pid = int(getattr(proc, "pid", 0) or 0)
        with self._proc_lock:
            self._active_procs.add(proc)
            if proc_pid:
                self._active_proc_meta[proc_pid] = {
                    "exe": exe_name,
                    "detail": cmd_detail,
                    "started_monotonic": time.monotonic(),
                }

        if os.name == "nt":
            def _post_spawn_priority_enforcer():
                # MKVToolNix (mkvextract / mkvmerge) resets its own priority to BELOW_NORMAL (0x4000)
                # ~10-30ms inside C++ common_init(). Re-enforce configured priority immediately after startup.
                for delay_s in (0.04, 0.12, 0.25, 0.50):
                    time.sleep(delay_s)
                    if proc.poll() is not None:
                        return
                    enforce_process_priority(proc.pid, self.get_effective_process_priority(priority_override))

            threading.Thread(target=_post_spawn_priority_enforcer, daemon=True).start()

        stdout_chunks: List[bytes] = []
        stderr_chunks: List[bytes] = []
        stream_state = {"stdout_bytes": 0, "stderr_bytes": 0}
        state_lock = threading.Lock()

        def _stream_reader(pipe, is_stdout: bool):
            if pipe is None:
                return
            buf = b""
            try:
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
                                try:
                                    line_callback(raw_line.decode(encoding, errors=errors).strip())
                                except Exception:
                                    pass
                if buf and line_callback and callable(line_callback):
                    try:
                        line_callback(buf.decode(encoding, errors=errors).strip())
                    except Exception:
                        pass
            except OSError:
                pass
            finally:
                try:
                    pipe.close()
                except OSError:
                    pass

        t_out = threading.Thread(target=_stream_reader, args=(proc.stdout, True), daemon=True)
        t_err = threading.Thread(target=_stream_reader, args=(proc.stderr, False), daemon=True)
        t_out.start()
        t_err.start()

        def _probe_watched_files() -> Tuple[int, int]:
            total_size = 0
            max_mtime = 0
            for wp in (watched_paths or []):
                try:
                    p = Path(wp)
                    if p.exists():
                        st = p.stat()
                        total_size += st.st_size
                        if st.st_mtime_ns > max_mtime:
                            max_mtime = st.st_mtime_ns
                except OSError:
                    pass
            return (total_size, max_mtime)

        start_time = time.monotonic()
        last_activity_time = start_time
        last_tick_time = start_time
        prev_stream_bytes = 0
        prev_file_sig = _probe_watched_files()
        prev_read_bytes, prev_write_bytes = get_process_io_bytes(proc.pid)
        recent_read_speeds: list[Tuple[float, float]] = []
        was_aborted = False

        interval = max(0.05, float(heartbeat_interval))
        try:
            while proc.poll() is None:
                if self.abort_subprocesses:
                    was_aborted = True
                    try:
                        proc.kill()
                        proc.wait(timeout=1.5)
                    except OSError:
                        pass
                    break

                time.sleep(interval)
                if proc.poll() is not None:
                    break

                if self.abort_subprocesses:
                    was_aborted = True
                    try:
                        proc.kill()
                        proc.wait(timeout=1.5)
                    except OSError:
                        pass
                    break

                if os.name == "nt":
                    enforce_process_priority(proc.pid, self.get_effective_process_priority(priority_override))

                now = time.monotonic()
                dt = max(0.001, now - last_tick_time)
                last_tick_time = now
                elapsed = now - start_time

                with state_lock:
                    curr_stream_bytes = stream_state["stdout_bytes"] + stream_state["stderr_bytes"]
                curr_file_sig = _probe_watched_files()
                curr_read_bytes, curr_write_bytes = get_process_io_bytes(proc.pid)

                sig_stream = curr_stream_bytes > prev_stream_bytes
                sig_files = curr_file_sig != prev_file_sig
                sig_io = (curr_read_bytes > prev_read_bytes) or (curr_write_bytes > prev_write_bytes)

                delta_read = max(0, curr_read_bytes - prev_read_bytes)
                inst_read_mbps = (delta_read / (1024.0 * 1024.0)) / dt
                recent_read_speeds.append((now, inst_read_mbps))
                recent_read_speeds = [(t_s, s_v) for t_s, s_v in recent_read_speeds if now - t_s <= 3.0]
                read_mbps = sum(s_v for _, s_v in recent_read_speeds) / max(1, len(recent_read_speeds))

                prev_stream_bytes = curr_stream_bytes
                prev_file_sig = curr_file_sig
                if curr_read_bytes > 0 or curr_write_bytes > 0:
                    prev_read_bytes = curr_read_bytes
                    prev_write_bytes = curr_write_bytes

                if sig_stream or sig_files or sig_io:
                    last_activity_time = now
                if external_activity_probe and callable(external_activity_probe):
                    try:
                        ext_ts = float(external_activity_probe() or 0.0)
                        if ext_ts > last_activity_time:
                            last_activity_time = min(now, ext_ts)
                    except Exception:
                        pass

                idle_seconds = now - last_activity_time
                if effective_stall_timeout and idle_seconds >= effective_stall_timeout:
                    try:
                        proc.kill()
                        proc.wait(timeout=2.0)
                    except OSError:
                        pass
                    self.log_to_file(
                        f"[Subprocess Timeout] [Stall Watchdog] '{exe_name}' stalled with 0 I/O and 0 output "
                        f"for {effective_stall_timeout}s (total elapsed {elapsed:.1f}s). Args: {cmd_detail}",
                        level="ERROR"
                    )
                    raise subprocess.TimeoutExpired(cmd=args, timeout=effective_stall_timeout)

                if telemetry_callback and callable(telemetry_callback):
                    try:
                        telemetry_callback({
                            "elapsed": elapsed,
                            "idle_seconds": idle_seconds,
                            "read_bytes": prev_read_bytes,
                            "write_bytes": prev_write_bytes,
                            "read_mbps": read_mbps,
                            "file_bytes": curr_file_sig[0],
                        })
                    except Exception:
                        pass
                elif heartbeat_callback and callable(heartbeat_callback):
                    try:
                        heartbeat_callback(elapsed)
                    except Exception:
                        pass
        finally:
            with self._proc_lock:
                self._active_procs.discard(proc)
                if proc_pid:
                    self._active_proc_meta.pop(proc_pid, None)

        t_out.join(timeout=1.0)
        t_err.join(timeout=1.0)

        raw_stdout = b"".join(stdout_chunks)
        raw_stderr = b"".join(stderr_chunks)
        out_val = raw_stdout.decode(encoding, errors=errors) if want_text else raw_stdout
        err_val = raw_stderr.decode(encoding, errors=errors) if want_text else raw_stderr

        res = subprocess.CompletedProcess(
            args=args,
            returncode=proc.returncode if proc.returncode is not None else (-15 if was_aborted else 0),
            stdout=out_val,
            stderr=err_val
        )
        if not was_aborted:
            self._log_subprocess_result(args, res)
        return res

# Global default config instance
CONFIG = RedroomConfig.load()


def configure_runtime_environment(
    data_dir: Optional[Path] = None,
    config_file: Optional[Path] = None,
    log_dir: Optional[Path] = None,
    test_mode: Optional[bool] = None,
    headless: Optional[bool] = None,
) -> RedroomConfig:
    """Applies CLI runtime overrides to environment variables (for child daemon inheritance) and refreshes CONFIG."""
    if data_dir is not None:
        d_str = str(Path(data_dir).resolve())
        os.environ["REDROOM_DATA_DIR"] = d_str
        os.environ["DATA_DIR"] = d_str
    if config_file is not None:
        c_str = str(Path(config_file).resolve())
        os.environ["REDROOM_CONFIG_FILE"] = c_str
        os.environ["CONFIG_FILE"] = c_str
    if log_dir is not None:
        l_str = str(Path(log_dir).resolve())
        os.environ["REDROOM_LOG_DIR"] = l_str
        os.environ["LOG_DIR"] = l_str
    if test_mode is not None:
        os.environ["REDROOM_TEST_MODE"] = "1" if test_mode else "0"
    if headless is not None:
        os.environ["REDROOM_HEADLESS"] = "1" if headless else "0"

    fresh = RedroomConfig.load(
        custom_path=Path(config_file) if config_file is not None else None,
        data_dir=Path(data_dir) if data_dir is not None else None,
        log_dir=Path(log_dir) if log_dir is not None else None,
        test_mode=test_mode,
        headless=headless,
    )
    try:
        CONFIG.close_logger()
    except Exception:
        pass
    for attr_name in (
        "source_dir",
        "processed_dir",
        "media_libraries",
        "staging_dir",
        "scratch_dir",
        "cache_dir",
        "log_dir",
        "config_file",
        "tmdb_cache_path",
        "jobs_db_path",
        "data_dir",
        "test_mode",
        "headless",
        "tmdb_api_key",
        "open_subtitles_api_key",
        "gemini_api_key",
        "antigravity_cli_path",
        "ai_local_openai_url",
        "ai_local_model_name",
        "ai_litert_model_path",
        "mkvmerge_path",
        "mkvextract_path",
        "mkvinfo_path",
        "subtitle_edit_path",
        "google_lens_path",
        "tesseract_path",
        "mediainfo_path",
        "ffmpeg_path",
        "ffprobe_path",
        "forensic_tool_paths",
        "confidence_threshold",
        "stall_timeout_seconds",
        "file_stability_seconds",
        "auto_promote_default",
        "auto_watcher_default",
        "log_retention_days",
        "process_priority",
        "process_priority_name",
        "subtitle_mode",
        "ai_escalation_mode",
        "enable_tier4_auto",
        "deep_scan",
        "enable_asr_fallback",
        "enable_auto_split",
        "split_multi_episode",
        "multipart_handling_mode",
        "auto_stitch_parts",
        "subtitle_delivery_mode",
        "inject_srt_into_mkv",
        "tv_episode_ordering_source",
        "keep_source_on_promote",
        "verify_promotions",
        "write_hash_sidecars_on_promote",
        "auto_align_with_sister_apps",
        "hide_console_window",
        "movie_runtime_tolerance_pct",
        "tv_runtime_tolerance_pct",
        "max_path_limit",
        "asr_full_transcribe_max_seconds",
        "web_host",
        "web_port",
        "trust_localhost",
        "trust_tailscale_headers",
        "admin_pin_hash",
        "api_token",
        "ui_density",
        "_log_dir_explicit",
    ):
        setattr(CONFIG, attr_name, getattr(fresh, attr_name))
    return fresh
