# @module: redroom.core.library_index_cache
# @purpose: Persistent mtime-keyed library master cache reader, writer, and root video probe helpers
# @depends-on: contextlib, json, os, tempfile, pathlib, typing, redroom.core.library_scanner
# @exports: is_ephemeral_temp_entry_path, load_cached_master_entries, load_cached_folder_map, save_master_cache
"""Persistent JSON cache serialization and staleness helpers for `LibraryMasterIndex`."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any

from redroom.core.library_scanner import (
    _PRIORITY_VIDEO_CATEGORIES,
    ExistingMasterEntry,
    get_cached_folder_mtime_ns,
)


def is_ephemeral_temp_entry_path(raw_path: str) -> bool:
    """Returns True if `raw_path` resides in an ephemeral unittest/pytest OS temp folder."""
    if not raw_path:
        return True
    norm_p = os.path.normcase(os.path.normpath(raw_path))
    tmp_root = os.path.normcase(os.path.normpath(tempfile.gettempdir()))
    if norm_p.startswith(tmp_root + os.sep):
        first_seg = norm_p[len(tmp_root) + 1 :].split(os.sep, 1)[0]
        if first_seg.startswith(("tmp", "pytest", "redroom_unittest")):
            return True
    return False


def root_has_video_categories(lib_root: Path) -> bool:
    """Quickly checks whether `lib_root` contains direct `.mkv` files or known video category folders."""
    try:
        with os.scandir(str(lib_root)) as it:
            for entry in it:
                if entry.is_dir(follow_symlinks=False) and entry.name.lower() in _PRIORITY_VIDEO_CATEGORIES:
                    return True
                if entry.is_file(follow_symlinks=False) and entry.name.lower().endswith(".mkv"):
                    return True
    except OSError:
        return False
    return False


def load_cached_master_entries(
    cache_path: Path, libraries: list[Path], *, in_unittest: bool
) -> list[ExistingMasterEntry] | None:
    """Loads validated cached `ExistingMasterEntry` rows when all populated roots are covered."""
    if not cache_path.exists():
        return None
    lib_prefixes = [os.path.normcase(os.path.normpath(str(p))) for p in libraries]
    try:
        raw_cache = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    folders_dict = raw_cache.get("folders") if isinstance(raw_cache, dict) else None
    if not isinstance(folders_dict, dict):
        return None

    discovered: list[ExistingMasterEntry] = []
    seen: set[str] = set()
    covered_roots: set[str] = set()
    for fk, c_item in folders_dict.items():
        if not isinstance(c_item, dict) or not isinstance(c_item.get("entries"), list):
            continue
        if not in_unittest and is_ephemeral_temp_entry_path(fk):
            continue
        fk_norm = os.path.normcase(os.path.normpath(fk))
        matched_root = next((lp for lp in lib_prefixes if fk_norm == lp or fk_norm.startswith(lp + os.sep)), None)
        if matched_root is None and lib_prefixes:
            continue
        for raw_ent in c_item["entries"]:
            if not isinstance(raw_ent, dict):
                continue
            ent_obj = ExistingMasterEntry.from_dict(raw_ent)
            if (
                not ent_obj.path
                or (not in_unittest and is_ephemeral_temp_entry_path(ent_obj.path))
                or not os.path.exists(ent_obj.path)
            ):
                continue
            norm_p = os.path.normcase(ent_obj.path)
            if norm_p not in seen:
                seen.add(norm_p)
                discovered.append(ent_obj)
                if matched_root:
                    covered_roots.add(matched_root)

    missing_populated_root = any(
        lp_norm not in covered_roots and root_has_video_categories(lib_p)
        for lib_p, lp_norm in zip(libraries, lib_prefixes, strict=False)
    )
    return discovered if (discovered and not missing_populated_root) else None


def load_cached_folder_map(cache_path: Path, *, force: bool, in_unittest: bool) -> dict[str, dict[str, Any]]:
    """Loads folder-level cached master map for incremental `refresh()` calls."""
    if force or not cache_path.exists():
        return {}
    try:
        raw_cache = json.loads(cache_path.read_text(encoding="utf-8"))
        if isinstance(raw_cache, dict) and isinstance(raw_cache.get("folders"), dict):
            return {k: v for k, v in raw_cache["folders"].items() if in_unittest or not is_ephemeral_temp_entry_path(k)}
    except (OSError, json.JSONDecodeError):
        return {}
    return {}


def save_master_cache(cache_dir: Path, cache_path: Path, folders_map: dict[str, dict[str, Any]]) -> None:
    """Atomically writes `library_master_cache.json` inside `cache_dir`."""
    tmp_path: Path | None = None
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"version": 2, "folders": folders_map}, separators=(",", ":"))
        fd, tmp_name = tempfile.mkstemp(prefix=".lib_cache_", suffix=".tmp", dir=str(cache_dir))
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.replace(tmp_path, cache_path)
    except OSError:
        if tmp_path is not None and tmp_path.exists():
            with contextlib.suppress(OSError):
                tmp_path.unlink()


def append_cached_folder(
    f_key: str,
    c_item: dict[str, Any],
    *,
    in_unittest: bool,
    new_cached_folders: dict[str, dict[str, Any]],
    seen_mkv_paths: set[str],
    discovered_entries: list[ExistingMasterEntry],
) -> bool:
    """Validates and appends entries from one cached folder bucket without rescanning."""
    if not isinstance(c_item.get("entries"), list):
        return False
    folder_entries: list[ExistingMasterEntry] = []
    for raw_ent in c_item["entries"]:
        if not isinstance(raw_ent, dict):
            return False
        ent_obj = ExistingMasterEntry.from_dict(raw_ent)
        if not ent_obj.path or (not in_unittest and is_ephemeral_temp_entry_path(ent_obj.path)):
            return False
        folder_entries.append(ent_obj)
    new_cached_folders[f_key] = c_item
    for ent in folder_entries:
        norm_p = os.path.normcase(ent.path)
        if norm_p not in seen_mkv_paths:
            seen_mkv_paths.add(norm_p)
            discovered_entries.append(ent)
    return True


def scan_library_root_entries(
    lib_root: Path,
    idx: int,
    total_libs: int,
    *,
    force: bool,
    in_unittest: bool,
    root_timeout_seconds: float,
    staging_resolved: Path | None,
    cached_folders: dict[str, dict[str, Any]],
    new_cached_folders: dict[str, dict[str, Any]],
    seen_mkv_paths: set[str],
    discovered_entries: list[ExistingMasterEntry],
    iter_leaf_fn: Any,
    scan_folder_fn: Any,
    progress_callback: Any,
) -> None:
    """Scans one library root using mtime-keyed cached folders where unchanged."""
    import time

    lib_name = lib_root.name or str(lib_root)
    if progress_callback:
        progress_callback(f"Scanning library [{idx}/{total_libs}] {lib_name}...", ((idx - 1) / total_libs) * 100.0)
    discovery_deadline = time.monotonic() + max(0.5, float(root_timeout_seconds))
    try:
        resolved_lib = lib_root.resolve()
    except OSError:
        resolved_lib = lib_root
    lib_prefix_low = os.path.normcase(str(resolved_lib))
    try:
        root_available = resolved_lib.exists() and resolved_lib.is_dir()
    except OSError:
        root_available = False

    if not root_available:
        if not force:
            for ck, cv in cached_folders.items():
                if os.path.normcase(ck).startswith(lib_prefix_low) and ck not in new_cached_folders:
                    append_cached_folder(
                        ck,
                        cv,
                        in_unittest=in_unittest,
                        new_cached_folders=new_cached_folders,
                        seen_mkv_paths=seen_mkv_paths,
                        discovered_entries=discovered_entries,
                    )
        return

    leaf_folders, discovery_timed_out = iter_leaf_fn(resolved_lib, staging_resolved, deadline=discovery_deadline)
    scan_deadline = time.monotonic() + max(2.0, float(root_timeout_seconds) * 3.0)
    scan_timed_out, total_leafs = False, max(1, len(leaf_folders))
    for f_idx, folder in enumerate(leaf_folders, 1):
        if time.monotonic() > scan_deadline:
            scan_timed_out = True
            break
        if progress_callback and (f_idx % 25 == 0 or f_idx == total_leafs):
            sub_pct = ((idx - 1) + (f_idx / total_leafs)) / total_libs * 100.0
            progress_callback(
                f"Indexing [{idx}/{total_libs}] {lib_name}: {folder.name} ({f_idx}/{total_leafs})...",
                min(99.0, sub_pct),
            )
        folder_key = str(folder)
        folder_mtime_ns = get_cached_folder_mtime_ns(folder)
        if folder_mtime_ns is None:
            try:
                folder_mtime_ns = int(folder.stat().st_mtime_ns)
            except OSError:
                continue
        cached_item = cached_folders.get(folder_key)
        if (
            not force
            and cached_item
            and cached_item.get("mtime_ns") == folder_mtime_ns
            and isinstance(cached_item.get("entries"), list)
            and cached_item["entries"]
            and append_cached_folder(
                folder_key,
                cached_item,
                in_unittest=in_unittest,
                new_cached_folders=new_cached_folders,
                seen_mkv_paths=seen_mkv_paths,
                discovered_entries=discovered_entries,
            )
        ):
            continue

        scanned_folder_entries = scan_folder_fn(folder, resolved_lib)
        new_cached_folders[folder_key] = {
            "mtime_ns": folder_mtime_ns,
            "entries": [asdict(e) for e in scanned_folder_entries],
        }
        for ent in scanned_folder_entries:
            norm_p = os.path.normcase(ent.path)
            if norm_p not in seen_mkv_paths:
                seen_mkv_paths.add(norm_p)
                discovered_entries.append(ent)

    if (discovery_timed_out or scan_timed_out) and not force:
        for ck, cv in cached_folders.items():
            if os.path.normcase(ck).startswith(lib_prefix_low) and ck not in new_cached_folders:
                append_cached_folder(
                    ck,
                    cv,
                    in_unittest=in_unittest,
                    new_cached_folders=new_cached_folders,
                    seen_mkv_paths=seen_mkv_paths,
                    discovered_entries=discovered_entries,
                )
