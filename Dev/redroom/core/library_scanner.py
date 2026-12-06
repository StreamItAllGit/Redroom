# @module: redroom.core.library_scanner
# @purpose: High-speed os.scandir() media library walker, Housekeeping .mkv rung grouping, and master parser facade
# @depends-on: contextlib, os, time, collections, pathlib, typing, redroom.core.coexistence
# @exports: ExistingMasterEntry, iter_media_leaf_folders_fast, scan_single_media_folder_fast, parse_mkv_master
"""High-speed `os.scandir()` media library scanner and `.mkv` master parser facade."""

from __future__ import annotations

import contextlib
import os
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path

from redroom.core.coexistence import is_sister_temp_or_meta_file
from redroom.core.library_scanner_parse import (
    _EDITION_BRACE_RE as _EDITION_BRACE_RE,
    _EXTRA_FOLDER_NAMES,
    _GENERIC_MOVIE_SIDECARS as _GENERIC_MOVIE_SIDECARS,
    _MAX_STAT_CACHE_ENTRIES as _MAX_STAT_CACHE_ENTRIES,
    _MKV_TRANSCODE_RUNG_RE,
    _PART_NUM_RE as _PART_NUM_RE,
    _PRIORITY_VIDEO_CATEGORIES,
    _RECENT_FILE_STATS,
    _RECENT_FOLDER_MTIME_NS,
    _SIDECAR_SUB_EXTS,
    _SKIP_FOLDER_NAMES,
    _SOURCE_TOKEN_RE as _SOURCE_TOKEN_RE,
    _SXXEXX_RE as _SXXEXX_RE,
    _TITLE_YEAR_RE as _TITLE_YEAR_RE,
    _TRANSCODE_EXTS,
    _TV_CATEGORY_NAMES as _TV_CATEGORY_NAMES,
    ExistingMasterEntry as ExistingMasterEntry,
    _normalize_rung_base_stem as _normalize_rung_base_stem,
    _put_bounded,
    normalize_edition_token as normalize_edition_token,
    normalize_lookup_title as normalize_lookup_title,
    parse_mkv_master as parse_mkv_master,
)


def get_cached_folder_mtime_ns(folder: Path) -> int | None:
    """Returns cached nanosecond mtime for `folder` populated by `iter_media_leaf_folders_fast`."""
    return _RECENT_FOLDER_MTIME_NS.get(str(folder))


def iter_media_leaf_folders_fast(
    lib_root: Path, staging_resolved: Path | None = None, deadline: float | None = None, max_depth: int = 6
) -> tuple[list[Path], bool]:
    """Discovers `.mkv`-bearing leaf folders via prioritized breadth-first `os.scandir()` traversal."""
    folders, seen, timed_out = [], set(), False
    staging_norm = os.path.normcase(os.path.normpath(str(staging_resolved))) if staging_resolved is not None else ""

    def _should_skip_dir(name: str, full_path: str) -> bool:
        name_l = name.lower()
        if name_l.startswith(".") or name_l in _SKIP_FOLDER_NAMES:
            return True
        if staging_norm:
            p_norm = os.path.normcase(os.path.normpath(full_path))
            if p_norm == staging_norm or p_norm.startswith(staging_norm + os.sep):
                return True
        return False

    queue: deque[tuple[Path, int]] = deque([(lib_root, 0)])
    while queue:
        if deadline is not None and time.monotonic() > deadline:
            timed_out = True
            break
        current, depth = queue.popleft()
        cur_str = str(current)
        if depth > 0 and _should_skip_dir(current.name, cur_str):
            continue
        key = os.path.normcase(cur_str)
        if key in seen:
            continue
        seen.add(key)

        has_mkv, child_dirs = False, []
        try:
            with os.scandir(cur_str) as it:
                for entry in it:
                    if deadline is not None and time.monotonic() > deadline:
                        timed_out = True
                        break
                    with contextlib.suppress(OSError):
                        if entry.is_dir(follow_symlinks=False):
                            if depth < max_depth and not _should_skip_dir(entry.name, entry.path):
                                child_dirs.append((entry.name.lower(), Path(entry.path)))
                        elif entry.is_file(follow_symlinks=False) and entry.name.lower().endswith(".mkv"):
                            if not is_sister_temp_or_meta_file(entry.name):
                                has_mkv = True
        except OSError:
            continue

        if has_mkv:
            with contextlib.suppress(OSError):
                _put_bounded(_RECENT_FOLDER_MTIME_NS, cur_str, int(current.stat().st_mtime_ns))
            folders.append(current)
        if child_dirs:
            if depth == 0:
                prio_rank = {name: i for i, name in enumerate(_PRIORITY_VIDEO_CATEGORIES)}
                child_dirs.sort(key=lambda item: (prio_rank.get(item[0], 999), item[0]))
            else:
                child_dirs.sort(key=lambda item: item[0])
            for _name_l, c_path in child_dirs:
                queue.append((c_path, depth + 1))
    return folders, timed_out


def scan_single_media_folder_fast(
    folder: Path, lib_root: Path, parse_fn: Callable[..., ExistingMasterEntry | None] | None = None
) -> list[ExistingMasterEntry]:
    """Scans one media leaf folder, grouping Housekeeping transcode rungs under canonical masters."""
    if folder.name.lower() in _EXTRA_FOLDER_NAMES:
        return []
    mkv_files, transcode_files, subtitle_files = [], [], []
    try:
        with os.scandir(str(folder)) as it:
            for entry in it:
                with contextlib.suppress(OSError):
                    if not entry.is_file(follow_symlinks=False) or is_sister_temp_or_meta_file(entry.name):
                        continue
                    p = Path(entry.path)
                    ext = p.suffix.lower()
                    if ext == ".mkv":
                        with contextlib.suppress(OSError):
                            st = entry.stat(follow_symlinks=False)
                            _put_bounded(_RECENT_FILE_STATS, str(p), (int(st.st_size), int(st.st_mtime_ns)))
                        mkv_files.append(p)
                    elif ext in _TRANSCODE_EXTS:
                        transcode_files.append(p)
                    elif ext in _SIDECAR_SUB_EXTS:
                        subtitle_files.append(p)
    except OSError:
        return []
    if not mkv_files:
        return []

    rung_mkvs = [p for p in mkv_files if _MKV_TRANSCODE_RUNG_RE.search(p.name)]
    non_rung_mkvs = [p for p in mkv_files if not _MKV_TRANSCODE_RUNG_RE.search(p.name)]
    if non_rung_mkvs:
        master_mkvs = non_rung_mkvs
        transcode_files.extend(rung_mkvs)
    elif len(rung_mkvs) > 1:
        rung_mkvs.sort(key=lambda p: _RECENT_FILE_STATS.get(str(p), (0, 0))[0], reverse=True)
        master_mkvs = [rung_mkvs[0]]
        transcode_files.extend(rung_mkvs[1:])
    else:
        master_mkvs = mkv_files

    single_master = len(master_mkvs) == 1
    parser = parse_fn or parse_mkv_master
    return [
        entry
        for mkv in master_mkvs
        if (
            entry := parser(
                mkv=mkv,
                folder=folder,
                lib_root=lib_root,
                transcode_files=transcode_files,
                subtitle_files=subtitle_files,
                single_master_in_folder=single_master,
            )
        )
        is not None
    ]
