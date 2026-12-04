# @module: redroom.core.subtitle_injector
# @purpose: Non-destructive mkvmerge UTF-8 role .srt track injection and keep_ptx resolution-rung sidecar projection.
# @depends-on: json, logging, os, re, shutil, subprocess, pathlib.Path
# @exports: ROLE_TRACK_METADATA, ROLE_TO_PLEX_SIDECAR_SUFFIX, inject_role_srts_into_mkv

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

logger = logging.getLogger("redroom.core.subtitle_injector")
_SUBPROC_WIN_FLAGS = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
_WIN_DEFAULT_MKVMERGE = r"C:\Program Files\MKVToolNix\mkvmerge.exe"

ROLE_TRACK_METADATA: dict[str, dict[str, Any]] = {
    "Master.srt": {"lang": "eng", "track_name": "Redroom Master (SDH)", "hi": True, "forced": False, "default": True},
    "Regular.srt": {"lang": "eng", "track_name": "Redroom Regular", "hi": False, "forced": False, "default": False},
    "Forced.srt": {"lang": "eng", "track_name": "Redroom Forced", "hi": False, "forced": True, "default": False},
    "Translation.srt": {
        "lang": "eng",
        "track_name": "Redroom Translation",
        "hi": False,
        "forced": False,
        "default": False,
    },
    "Commentary.srt": {
        "lang": "eng",
        "track_name": "Redroom Commentary",
        "hi": False,
        "forced": False,
        "default": False,
    },
    "Auto.srt": {"lang": "eng", "track_name": "Redroom Auto", "hi": False, "forced": False, "default": False},
    "JPN.srt": {"lang": "jpn", "track_name": "Redroom JPN", "hi": False, "forced": False, "default": False},
    "Extra.srt": {"lang": "und", "track_name": "Redroom Extra", "hi": False, "forced": False, "default": False},
}

ROLE_TO_PLEX_SIDECAR_SUFFIX: dict[str, str] = {
    "Master.srt": ".en.sdh.auto.srt",
    "Forced.srt": ".en.forced.auto.srt",
    "Translation.srt": ".en.translation.auto.srt",
    "Commentary.srt": ".en.commentary.auto.srt",
    "Regular.srt": ".en.regular.auto.srt",
    "Extra.srt": ".en.extra.auto.srt",
    "Auto.srt": ".en.auto.srt",
    "JPN.srt": ".jp.srt",
}

_RES_TAG_RE = re.compile(r"\((Original|4K|2160p|1080p|720p|480p|360p|240p|144p)\)", re.IGNORECASE)


def resolve_tier_resolution_tags(source_type: str) -> list[str]:
    """Return all canonical resolution rung tags for a media source tier."""
    st = str(source_type or "DVD").strip().upper()
    base = ["(Original)", "(144p)", "(240p)", "(360p)", "(480p)"]
    if st in ("UHD", "4K", "2160P"):
        return [*base, "(720p)", "(1080p)", "(4K)"]
    if st in ("BR", "BLURAY", "BLU-RAY", "HD", "WEB", "WEBDL", "WEB-DL"):
        return [*base, "(720p)", "(1080p)"]
    return base


def _replace_stem_resolution_tag(canonical_part_stem: str, res_tag: str) -> str:
    """Substitute the resolution tag in a canonical stem while keeping terminal ptX."""
    if _RES_TAG_RE.search(canonical_part_stem):
        return _RES_TAG_RE.sub(res_tag, canonical_part_stem, count=1)
    pt_match = re.search(r"(\s+pt\d+)$", canonical_part_stem, re.IGNORECASE)
    if pt_match:
        return f"{canonical_part_stem[: pt_match.start()]} {res_tag}{pt_match.group(1)}"
    return f"{canonical_part_stem} {res_tag}"


def build_keep_ptx_rung_sidecar_targets(
    final_dir: Path,
    canonical_part_stem: str,
    source_type: str,
    role_filename: str,
) -> list[Path]:
    """Build part-specific sidecar paths across all resolution rungs for a keep_ptx item."""
    role_clean = Path(role_filename).name
    matched_key = next((k for k in ROLE_TO_PLEX_SIDECAR_SUFFIX if k.lower() == role_clean.lower()), None)
    plex_suffix = ROLE_TO_PLEX_SIDECAR_SUFFIX.get(matched_key or "", "")
    role_stem_lower = Path(matched_key or role_clean).stem.lower()
    direct_suffix = f".{role_stem_lower}.srt"

    targets: list[Path] = []
    seen: set[str] = set()
    for res_tag in resolve_tier_resolution_tags(source_type):
        rung_stem = _replace_stem_resolution_tag(canonical_part_stem, res_tag)
        for suffix in (plex_suffix, direct_suffix):
            if not suffix:
                continue
            cand = Path(final_dir) / f"{rung_stem}{suffix}"
            norm_key = str(cand).lower()
            if norm_key not in seen:
                seen.add(norm_key)
                targets.append(cand)
    return targets


def _discover_role_srt_files(
    subs_dir: Path,
    roles: list[str] | None = None,
) -> list[tuple[str, Path, dict[str, Any]]]:
    """Discover non-empty role `.srt` files in `subs_dir` matching `ROLE_TRACK_METADATA`."""
    if not subs_dir.exists():
        return []
    allowed = {r.lower() for r in roles} if roles else {k.lower() for k in ROLE_TRACK_METADATA}
    role_files: list[tuple[str, Path, dict[str, Any]]] = []
    for role_name, meta in ROLE_TRACK_METADATA.items():
        if role_name.lower() not in allowed and Path(role_name).stem.lower() not in allowed:
            continue
        candidate = subs_dir / role_name
        if not candidate.exists():
            candidate = next((p for p in subs_dir.glob("*.srt") if p.name.lower() == role_name.lower()), candidate)
        if candidate.exists() and candidate.is_file() and candidate.stat().st_size > 0:
            role_files.append((role_name, candidate, meta))
    return role_files


def _resolve_mkvmerge_bin(config: Any | None = None) -> tuple[str, str | None]:
    """Resolve mkvmerge binary via config.mkvmerge_path / mkvmerge_bin, PATH, or Windows MKVToolNix default."""
    raw_cfg = str(getattr(config, "mkvmerge_path", None) or getattr(config, "mkvmerge_bin", None) or "").strip()
    if raw_cfg:
        resolved = shutil.which(raw_cfg) or (raw_cfg if Path(raw_cfg).is_file() else None)
        if resolved:
            return raw_cfg, resolved
    which_default = shutil.which("mkvmerge")
    if which_default:
        return raw_cfg or "mkvmerge", which_default
    if not raw_cfg and os.name == "nt" and Path(_WIN_DEFAULT_MKVMERGE).is_file():
        return _WIN_DEFAULT_MKVMERGE, _WIN_DEFAULT_MKVMERGE
    return raw_cfg or "mkvmerge", None


def inspect_existing_subtitle_tracks(
    mkv_path: Path,
    mkvmerge_bin: str = "mkvmerge",
    config: Any | None = None,
) -> tuple[list[int], list[int]]:
    """Inspect an MKV via `mkvmerge -J` and return (preserved_subtitle_track_ids, redroom_injected_track_ids)."""
    preserved_ids: list[int] = []
    redroom_ids: list[int] = []
    if not mkv_path.exists():
        return preserved_ids, redroom_ids
    eff_bin = mkvmerge_bin
    if not eff_bin or eff_bin == "mkvmerge":
        _, resolved = _resolve_mkvmerge_bin(config)
        if resolved:
            eff_bin = resolved
    try:
        res = subprocess.run(
            [eff_bin, "-J", str(mkv_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            creationflags=_SUBPROC_WIN_FLAGS,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return preserved_ids, redroom_ids
        data = json.loads(res.stdout)
        for track in data.get("tracks", []):
            if str(track.get("type", "")).lower() != "subtitles":
                continue
            tid = int(track.get("id", 0))
            tname = str((track.get("properties") or {}).get("track_name") or "").strip()
            if tname.lower().startswith("redroom "):
                redroom_ids.append(tid)
            else:
                preserved_ids.append(tid)
    except Exception as exc:
        logger.debug("mkvmerge -J inspection skipped for %s: %s", mkv_path.name, exc)
    return preserved_ids, redroom_ids


def is_mkv_srt_injection_up_to_date(
    mkv_path: Path,
    subs_dir: Path,
    config: Any | None = None,
    roles: list[str] | None = None,
) -> bool:
    """Return True when `mkv_path` is newer than all candidate role `.srt` files and already holds their `Redroom *`
    tracks.
    """
    mkv_path, subs_dir = Path(mkv_path), Path(subs_dir)
    role_files = _discover_role_srt_files(subs_dir, roles=roles)
    if not role_files:
        return True
    if not mkv_path.exists():
        return False
    try:
        mkv_mtime = mkv_path.stat().st_mtime
        newest_srt_mtime = max(srt.stat().st_mtime for _, srt, _ in role_files)
    except OSError:
        return False
    if mkv_mtime < newest_srt_mtime:
        return False

    _, resolved_bin = _resolve_mkvmerge_bin(config)
    if not resolved_bin:
        return False
    try:
        res = subprocess.run(
            [resolved_bin, "-J", str(mkv_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            creationflags=_SUBPROC_WIN_FLAGS,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return False
        data = json.loads(res.stdout)
        existing_names = {
            str((tr.get("properties") or {}).get("track_name") or "").strip().lower()
            for tr in data.get("tracks", [])
            if str(tr.get("type", "")).lower() == "subtitles"
        }
        expected_names = {
            str(meta.get("track_name", f"Redroom {role_name}")).strip().lower() for role_name, _, meta in role_files
        }
        return expected_names.issubset(existing_names)
    except Exception:
        return False


def build_mkvmerge_injection_args(
    mkvmerge_bin: str,
    mkv_path: Path,
    temp_out: Path,
    role_files: list[tuple[str, Path, dict[str, Any]]],
    preserved_sub_ids: list[int] | None = None,
    had_redroom_tracks: bool = False,
) -> list[str]:
    """Build deterministic mkvmerge CLI arguments for UTF-8 role .srt injection."""
    cmd: list[str] = [mkvmerge_bin, "-o", str(temp_out)]
    if had_redroom_tracks:
        if preserved_sub_ids:
            cmd.extend(["--subtitle-tracks", ",".join(str(i) for i in preserved_sub_ids)])
        else:
            cmd.append("--no-subtitles")
    cmd.append(str(mkv_path))

    for _role_name, srt_path, meta in role_files:
        cmd.extend(
            [
                "--language",
                f"0:{meta.get('lang', 'eng')}",
                "--track-name",
                f"0:{meta.get('track_name', f'Redroom {_role_name}')}",
                "--sub-charset",
                "0:UTF-8",
                "--hearing-impaired-flag",
                f"0:{'1' if meta.get('hi') else '0'}",
                "--forced-display-flag",
                f"0:{'1' if meta.get('forced') else '0'}",
                "--default-track-flag",
                f"0:{'1' if meta.get('default') else '0'}",
                str(srt_path),
            ]
        )
    return cmd


def inject_role_srts_into_mkv(
    mkv_path: Path,
    subs_dir: Path,
    config: Any | None = None,
    roles: list[str] | None = None,
) -> dict[str, Any]:
    """Mux non-empty UTF-8 role .srt files from `subs_dir` into `mkv_path` via `mkvmerge`."""
    mkv_path, subs_dir = Path(mkv_path), Path(subs_dir)
    if config is not None:
        mode = str(getattr(config, "subtitle_delivery_mode", "both") or "both").lower()
        if mode == "sidecar_only" or getattr(config, "inject_srt_into_mkv", True) is False:
            return {"status": "skipped_by_config", "mkv_path": str(mkv_path), "injected_roles": []}

    if not mkv_path.exists() or not subs_dir.exists():
        return {"status": "missing_inputs", "mkv_path": str(mkv_path), "injected_roles": []}

    role_files = _discover_role_srt_files(subs_dir, roles=roles)
    if not role_files:
        return {"status": "no_role_srts", "mkv_path": str(mkv_path), "injected_roles": []}

    mkvmerge_bin, resolved_bin = _resolve_mkvmerge_bin(config)
    preserved_ids, removed_redroom_ids = (
        inspect_existing_subtitle_tracks(mkv_path, resolved_bin) if resolved_bin else ([], [])
    )

    scratch_root = getattr(config, "scratch_dir", None)
    temp_dir = Path(scratch_root) if scratch_root and Path(scratch_root).exists() else mkv_path.parent
    temp_out = temp_dir / f".redroom_submux_{os.getpid()}_{mkv_path.name}"

    cmd = build_mkvmerge_injection_args(
        mkvmerge_bin=resolved_bin or mkvmerge_bin,
        mkv_path=mkv_path,
        temp_out=temp_out,
        role_files=role_files,
        preserved_sub_ids=preserved_ids,
        had_redroom_tracks=bool(removed_redroom_ids),
    )

    if not resolved_bin:
        return {
            "status": "mkvmerge_unavailable",
            "mkv_path": str(mkv_path),
            "injected_roles": [r[0] for r in role_files],
            "preserved_subtitle_track_ids": preserved_ids,
            "removed_redroom_track_ids": removed_redroom_ids,
            "command": cmd,
        }

    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=600,
            creationflags=_SUBPROC_WIN_FLAGS,
        )
        if res.returncode in (0, 1) and temp_out.exists() and temp_out.stat().st_size > 0:
            os.replace(str(temp_out), str(mkv_path))
            return {
                "status": "injected",
                "mkv_path": str(mkv_path),
                "injected_roles": [r[0] for r in role_files],
                "preserved_subtitle_track_ids": preserved_ids,
                "removed_redroom_track_ids": removed_redroom_ids,
                "command": cmd,
            }
        if temp_out.exists():
            temp_out.unlink(missing_ok=True)
        return {
            "status": "mkvmerge_failed",
            "returncode": res.returncode,
            "stderr": (res.stderr or res.stdout or "")[:500],
            "mkv_path": str(mkv_path),
            "injected_roles": [],
            "command": cmd,
        }
    except Exception as exc:
        if temp_out.exists():
            temp_out.unlink(missing_ok=True)
        logger.warning("Subtitle injection failed for %s: %s", mkv_path.name, exc)
        return {"status": "error", "error": str(exc), "mkv_path": str(mkv_path), "injected_roles": [], "command": cmd}
