# @module: redroom.core.config_tools
# @purpose: Pathed Forensic Tool Registry specs, blocklist, host binary discovery, and resolution.
# @depends-on: os, re, shutil, sys, pathlib, typing
# @exports: DEFAULT_FORENSIC_TOOL_SPECS, FORENSIC_TOOL_BLOCKLIST, refresh_forensic_tool_paths_on
"""Pathed Tier 4 Forensic Tool Registry specs, discovery, and validation helpers."""

import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

_FORENSIC_TOOL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

FORENSIC_TOOL_BLOCKLIST: set[str] = {
    "cmd",
    "cmd.exe",
    "powershell",
    "powershell.exe",
    "pwsh",
    "pwsh.exe",
    "bash",
    "bash.exe",
    "sh",
    "sh.exe",
    "wsl",
    "wsl.exe",
    "cscript",
    "cscript.exe",
    "wscript",
    "wscript.exe",
    "mshta",
    "mshta.exe",
    "rundll32",
    "rundll32.exe",
    "reg",
    "reg.exe",
    "regedit",
    "regedit.exe",
    "mkvpropedit",
    "mkvpropedit.exe",
    "del",
    "erase",
    "rmdir",
    "rd",
    "rm",
    "format",
    "diskpart",
    "sc",
    "sc.exe",
    "net",
    "net.exe",
    "netsh",
    "netsh.exe",
    "taskkill",
    "taskkill.exe",
}

DEFAULT_FORENSIC_TOOL_SPECS: dict[str, dict[str, Any]] = {
    "ffmpeg": {
        "label": "FFmpeg Media & Filter Engine",
        "sync_attr": "ffmpeg_path",
        "required": True,
        "locked": False,
        "usage_hint": (
            "Extract sandbox audio/frames/subtitles or run blackdetect/silencedetect (-i @TARGET_MKV ... work/out.jpg)"
        ),
    },
    "ffprobe": {
        "label": "FFprobe Container & Stream Analyzer",
        "sync_attr": "ffprobe_path",
        "required": True,
        "locked": False,
        "usage_hint": (
            "Probe streams, chapters, packets & MakeMKV tags (-v quiet -print_format json -show_format @TARGET_MKV)"
        ),
    },
    "mkvmerge": {
        "label": "MKVToolNix mkvmerge",
        "sync_attr": "mkvmerge_path",
        "required": True,
        "locked": False,
        "usage_hint": (
            "Container JSON identification (-J @TARGET_MKV) or sandbox test split/mux (-o work/test.mkv @TARGET_MKV)"
        ),
    },
    "mkvextract": {
        "label": "MKVToolNix mkvextract",
        "sync_attr": "mkvextract_path",
        "required": True,
        "locked": False,
        "usage_hint": (
            "Extract tracks, chapters, tags, cuesheets or attachments into sandbox (tracks @TARGET_MKV "
            "2:work/track2.sup)"
        ),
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
        "usage_hint": (
            "Convert/OCR bitmap PGS .sup or VobSub .sub into sandbox (/convert work/track.sup SubRip "
            "/outputfolder:@WORK)"
        ),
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


def is_blocked_forensic_tool(tool_id: str, exe_path: str = "") -> bool:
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


def _tool_candidates(config: Any, tid: str) -> list[str]:
    appdata = os.environ.get("APPDATA", "")
    localappdata = os.environ.get("LOCALAPPDATA", "")
    if tid == "ffmpeg":
        return [shutil.which("ffmpeg") or "", config.ffmpeg_path, "ffmpeg"]
    if tid == "ffprobe":
        return [shutil.which("ffprobe") or "", config.ffprobe_path, "ffprobe"]
    if tid == "mkvmerge":
        return [config.mkvmerge_path, r"C:\Program Files\MKVToolNix\mkvmerge.exe", shutil.which("mkvmerge") or ""]
    if tid == "mkvextract":
        return [config.mkvextract_path, r"C:\Program Files\MKVToolNix\mkvextract.exe", shutil.which("mkvextract") or ""]
    if tid == "mkvinfo":
        return [config.mkvinfo_path, r"C:\Program Files\MKVToolNix\mkvinfo.exe", shutil.which("mkvinfo") or ""]
    if tid == "subtitle_edit":
        return [
            config.subtitle_edit_path,
            r"C:\Program Files\Subtitle Edit\SubtitleEdit.exe",
            shutil.which("SubtitleEdit") or "",
        ]
    if tid in ("chrome_lens_cli", "google_lens"):
        out = [str(Path(appdata) / "Subtitle Edit" / "Google-Lens" / "chrome-lens-cli.exe")] if appdata else []
        return [*out, config.google_lens_path, shutil.which("chrome-lens-cli") or ""]
    if tid == "tesseract":
        out = [
            config.tesseract_path,
            r"C:\Program Files\Tesseract-OCR\tesseract.exe",
            r"C:\Program Files\Subtitle Edit\Tesseract5\tesseract.exe",
            r"C:\Program Files\Subtitle Edit\Tesseract302\tesseract.exe",
        ]
        if localappdata:
            out.append(str(Path(localappdata) / "Programs" / "Tesseract-OCR" / "tesseract.exe"))
        if appdata:
            se_app = Path(appdata) / "Subtitle Edit"
            if se_app.exists():
                for td in sorted(se_app.glob("Tesseract*"), reverse=True):
                    out.append(str(td / "tesseract.exe"))
        out.append(shutil.which("tesseract") or "")
        return out
    if tid == "mediainfo":
        return [
            config.mediainfo_path,
            r"C:\Program Files\MediaInfo\MediaInfo.exe",
            r"C:\Program Files (x86)\MediaInfo\MediaInfo.exe",
            shutil.which("mediainfo") or "",
        ]
    return []


def discover_default_forensic_tool_path(config: Any, tool_id: str) -> str:
    """Auto-discovers the best available binary path on the host for a canonical forensic tool."""
    tid = str(tool_id or "").strip().lower()
    if tid == "python":
        return str(sys.executable)

    candidates = _tool_candidates(config, tid)
    if not candidates:
        found = shutil.which(tid)
        return str(found) if found else ""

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


def refresh_forensic_tool_paths_on(config: Any) -> dict[str, str]:
    """Synchronizes `forensic_tool_paths` with canonical tool attributes and auto-discovered defaults."""
    cleaned: dict[str, str] = {}
    for raw_k, raw_v in dict(config.forensic_tool_paths or {}).items():
        k = str(raw_k or "").strip().lower()
        if k == "google_lens":
            k = "chrome_lens_cli"
        v = str(raw_v or "").strip().strip('"')
        if not k or not _FORENSIC_TOOL_ID_RE.match(k):
            continue
        if is_blocked_forensic_tool(k, v):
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
            cur_val = discover_default_forensic_tool_path(config, tid)
        else:
            w = shutil.which(cur_val) if not Path(cur_val).exists() else None
            if w:
                cur_val = str(w)
        if cur_val:
            cleaned[tid] = cur_val
            if sync_attr and hasattr(config, sync_attr):
                setattr(config, sync_attr, cur_val)

    config.forensic_tool_paths = cleaned
    return dict(config.forensic_tool_paths)


def set_forensic_tool_paths_on(
    config: Any,
    updates: dict[str, str | None] | None = None,
    remove_ids: list[str] | None = None,
    persist: bool = True,
) -> dict[str, str]:
    """Updates or resets entries in Redroom's pathed Forensic Tool Registry (`forensic_tool_paths`)."""
    cur = dict(config.forensic_tool_paths or {})
    for rem in remove_ids or []:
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
        if is_blocked_forensic_tool(k, val):
            raise PermissionError(f"Executable '{raw_v or k}' is blocked by Redroom sandbox security policy.")
        if not val:
            cur.pop(k, None)
            if spec and spec.get("sync_attr"):
                setattr(config, spec["sync_attr"], "")
        else:
            cur[k] = val
            if spec and spec.get("sync_attr"):
                setattr(config, spec["sync_attr"], val)

    config.forensic_tool_paths = cur
    refresh_forensic_tool_paths_on(config)
    if persist:
        config.save()
    return dict(config.forensic_tool_paths)


def resolve_forensic_tool_binary_on(config: Any, tool_id: str) -> Path | None:
    """Resolves a registered `tool_id` strictly from Redroom's allowlisted & pathed Forensic Tool Registry."""
    tid = str(tool_id or "").strip().lower()
    if tid == "google_lens":
        tid = "chrome_lens_cli"
    if not tid or is_blocked_forensic_tool(tid):
        return None
    if not config.forensic_tool_paths:
        refresh_forensic_tool_paths_on(config)
    if tid == "python":
        p_py = Path(sys.executable)
        if p_py.name.lower() == "pythonw.exe":
            console_py = p_py.with_name("python.exe")
            if console_py.exists():
                return console_py
        return p_py if p_py.exists() else None

    raw_p = str(config.forensic_tool_paths.get(tid, "") or "").strip().strip('"')
    if not raw_p and tid in DEFAULT_FORENSIC_TOOL_SPECS:
        raw_p = discover_default_forensic_tool_path(config, tid)
    if not raw_p or is_blocked_forensic_tool(tid, raw_p):
        return None
    try:
        cand = Path(raw_p)
        if cand.exists() and cand.is_file():
            return cand.resolve()
        found = shutil.which(raw_p)
        if found:
            fp = Path(found)
            if fp.exists() and fp.is_file() and not is_blocked_forensic_tool(tid, str(fp)):
                return fp.resolve()
    except OSError:
        return None
    return None


def get_forensic_tool_registry_on(config: Any) -> list[dict[str, Any]]:
    """Returns structured metadata, configured paths, and live availability for all registered forensic tools."""
    if not config.forensic_tool_paths:
        refresh_forensic_tool_paths_on(config)
    rows: list[dict[str, Any]] = []
    ordered_ids = list(DEFAULT_FORENSIC_TOOL_SPECS.keys()) + sorted(
        k for k in config.forensic_tool_paths.keys() if k not in DEFAULT_FORENSIC_TOOL_SPECS
    )
    for tid in ordered_ids:
        spec = DEFAULT_FORENSIC_TOOL_SPECS.get(tid, {})
        resolved = resolve_forensic_tool_binary_on(config, tid)
        cfg_path = (
            (str(resolved) if resolved else str(sys.executable))
            if spec.get("locked")
            else str(config.forensic_tool_paths.get(tid, "") or "")
        )
        is_builtin = tid in DEFAULT_FORENSIC_TOOL_SPECS
        hint = spec.get("usage_hint") or f"Custom pathed media/forensic binary ({tid})"
        rows.append(
            {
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
            }
        )
    return rows


def resolve_default_executables(config: Any) -> None:
    """Resolves core media CLI tool paths from PATH when configured defaults do not exist."""
    for attr_name, exe_cmd in (
        ("mkvmerge_path", "mkvmerge"),
        ("mkvextract_path", "mkvextract"),
        ("subtitle_edit_path", "SubtitleEdit"),
    ):
        cur = str(getattr(config, attr_name, "") or "")
        if not Path(cur).exists():
            found = shutil.which(exe_cmd)
            if found:
                setattr(config, attr_name, found)

    found_ff = shutil.which("ffmpeg")
    if found_ff and config.ffmpeg_path in ("", "ffmpeg"):
        config.ffmpeg_path = found_ff

    found_probe = shutil.which("ffprobe")
    if found_probe and config.ffprobe_path in ("", "ffprobe"):
        config.ffprobe_path = found_probe
