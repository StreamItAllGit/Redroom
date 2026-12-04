# @module: redroom.features.ingestion.staging
# @purpose: Staging metadata persistence, hardlinking, coverage lookup, and cleanup helpers.
# @depends-on: contextlib, hashlib, json, os, re, shutil, pathlib, redroom.core.config
# @exports: compute_working_uid, safe_link_or_copy, save_staged_meta, load_staged_items, get_covered_episodes
"""Staging metadata persistence, hardlinking, episode coverage, and pruning."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.core.config import RedroomConfig
from redroom.core.tvdb_alignment import SXXEXX_RE as _TVDB_SXXEXX_RE
from redroom.features.ingestion.models import StagedItem


def compute_working_uid(mkv_path: Path) -> str:
    """Computes a deterministic 6-character hex UID from the source file's resolved path and size."""
    try:
        st_size = mkv_path.stat().st_size
    except OSError:
        st_size = 0
    payload = f"{mkv_path.resolve()}_{st_size}".encode()
    return hashlib.md5(payload).hexdigest()[:6]


def safe_link_or_copy(src: Path, dst: Path) -> None:
    """Hardlinks file on same NTFS volume with copy2 fallback."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        with contextlib.suppress(OSError):
            dst.unlink()
    try:
        os.link(src, dst)
    except (OSError, PermissionError):
        shutil.copy2(src, dst)


def save_staged_meta(target_dir: Path, item: StagedItem) -> Path:
    """Persists a StagedItem manifest to `<target_dir>/.staged_meta.json`."""
    target_dir.mkdir(parents=True, exist_ok=True)
    meta_file = target_dir / ".staged_meta.json"
    with open(meta_file, "w", encoding="utf-8") as f:
        json.dump(item.to_dict(), f, indent=2)
    return meta_file


def load_staged_items(
    staging_root: Path,
    library_index: Any,
    log_fn: Callable[[str], None],
    check_library_index: bool = True,
) -> list[StagedItem]:
    """Scans staging_root for .staged_meta.json files and reconstructs deduplicated StagedItems."""
    if not staging_root.exists():
        return []

    meta_files = list(staging_root.rglob(".staged_meta.json"))
    meta_files.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0.0, reverse=True)

    items: list[StagedItem] = []
    seen_sources: set[tuple[str, str]] = set()
    for meta_file in meta_files:
        try:
            with open(meta_file, encoding="utf-8") as f:
                data = json.load(f)
            st_item = StagedItem.from_dict(data)
            if not st_item.staged_dir.exists():
                if meta_file.parent.exists():
                    st_item.staged_dir = meta_file.parent
                else:
                    continue
            src_key = os.path.normcase(os.path.normpath(str(st_item.source_path)))
            m_seg = re.search(r"_s\d+$", st_item.working_uid or "", re.IGNORECASE)
            seg_tag = m_seg.group(0).lower() if m_seg else ""
            dedup_key = (src_key, seg_tag)
            if dedup_key in seen_sources:
                continue
            seen_sources.add(dedup_key)

            mr = st_item.match_result
            if mr and mr.is_verified:
                invalid_tv_ep = (
                    (not mr.is_movie)
                    and (not bool(mr.extra_category))
                    and (mr.episode_num is None or int(mr.episode_num) <= 0)
                )
                low_conf = float(mr.confidence or 0.0) < 0.80
                empty_brief_method = "no candidates supplied" in (mr.method or "").lower()
                if invalid_tv_ep or low_conf or empty_brief_method:
                    mr.is_verified = False
                    mr.requires_escalation = True
            if check_library_index:
                with contextlib.suppress(Exception):
                    library_index.check_staged_item(st_item)
            items.append(st_item)
        except Exception as e:
            log_fn(f"[Warning] Failed to load {meta_file}: {e}")
    return items


def _collect_covered_from_staged(
    staged_items: list[StagedItem],
    norm_excl: str,
    norm_excl_dir: str,
    norm_show: str,
    season_num: int | None,
    tmdb_id: int | None,
    covered: set[tuple[int, int]],
) -> None:
    for st_item in staged_items:
        if norm_excl and os.path.normcase(os.path.normpath(str(st_item.source_path))) == norm_excl:
            continue
        if norm_excl_dir and os.path.normcase(os.path.normpath(str(st_item.staged_dir))) == norm_excl_dir:
            continue
        mr = st_item.match_result
        if not mr or mr.is_movie:
            continue
        if tmdb_id and mr.tmdb_id and int(mr.tmdb_id) != int(tmdb_id):
            continue
        if norm_show and mr.title:
            item_show = re.sub(r"[^a-z0-9]+", "", str(mr.title).lower())
            if item_show and item_show != norm_show:
                continue
        s_val = int(mr.season_num if mr.season_num is not None else (season_num or 1))
        e_val = int(mr.episode_num or 0)
        if e_val > 0:
            covered.add((s_val, e_val))
            if mr.episode_end_num and int(mr.episode_end_num) > e_val:
                for ep_rng in range(e_val, int(mr.episode_end_num) + 1):
                    covered.add((s_val, ep_rng))
        for sec_d in st_item.secondary_staged_dirs or []:
            m_se = _TVDB_SXXEXX_RE.search(str(sec_d))
            if m_se:
                covered.add((int(m_se.group(1)), int(m_se.group(2))))


def _collect_covered_from_roots(
    scan_roots: list[Path],
    norm_excl_dir: str,
    norm_show: str,
    covered: set[tuple[int, int]],
) -> None:
    for sr in scan_roots:
        for p_mkv in sr.rglob("*.mkv"):
            if norm_excl_dir and os.path.normcase(os.path.normpath(str(p_mkv.parent))) == norm_excl_dir:
                continue
            if norm_show:
                rel_norm = re.sub(r"[^a-z0-9]+", "", str(p_mkv).lower())
                if norm_show not in rel_norm:
                    continue
            m_se = _TVDB_SXXEXX_RE.search(p_mkv.name)
            if m_se:
                s_p = int(m_se.group(1))
                e_p = int(m_se.group(2))
                covered.add((s_p, e_p))
                if m_se.group(3):
                    for ep_rng in range(e_p, int(m_se.group(3)) + 1):
                        covered.add((s_p, ep_rng))


def get_covered_episodes(
    load_staged_fn: Callable[[Path | None], list[StagedItem]],
    config: RedroomConfig,
    staging_dir: Path | None = None,
    show_title: str = "",
    season_num: int | None = None,
    tmdb_id: int | None = None,
    extra_covered: set[tuple[int, int]] | None = None,
    exclude_source_path: Path | None = None,
    exclude_staged_dir: Path | None = None,
) -> set[tuple[int, int]]:
    """Collects (season_num, episode_num) pairs already covered by standalone staged or promoted files."""
    covered: set[tuple[int, int]] = set(extra_covered or set())
    norm_excl = os.path.normcase(os.path.normpath(str(exclude_source_path))) if exclude_source_path is not None else ""
    norm_excl_dir = (
        os.path.normcase(os.path.normpath(str(exclude_staged_dir))) if exclude_staged_dir is not None else ""
    )
    norm_show = re.sub(r"[^a-z0-9]+", "", str(show_title or "").lower())

    with contextlib.suppress(Exception):
        _collect_covered_from_staged(
            load_staged_fn(staging_dir), norm_excl, norm_excl_dir, norm_show, season_num, tmdb_id, covered
        )

    with contextlib.suppress(Exception):
        scan_roots: list[Path] = []
        stg_root = staging_dir or config.staging_dir
        if stg_root and stg_root.exists():
            stg_tv = stg_root / "TV Shows"
            scan_roots.append(stg_tv if stg_tv.exists() else stg_root)
        proc_root = config.processed_dir
        if proc_root and proc_root.exists():
            tv_root = proc_root / "TV Shows"
            scan_roots.append(tv_root if tv_root.exists() else proc_root)
        _collect_covered_from_roots(scan_roots, norm_excl_dir, norm_show, covered)

    return covered


def prune_superseded_staged_dirs(mkv_path: Path, staging_dir: Path, valid_dirs: set[str]) -> None:
    """Removes older staging directories belonging to the same source_path."""
    with contextlib.suppress(OSError):
        stop_res = staging_dir.resolve()
        src_norm = os.path.normcase(os.path.normpath(str(mkv_path)))
        for old_meta in list(staging_dir.rglob(".staged_meta.json")):
            old_dir = old_meta.parent
            if os.path.normcase(os.path.normpath(str(old_dir))) in valid_dirs:
                continue
            try:
                old_data = json.loads(old_meta.read_text(encoding="utf-8"))
            except Exception:
                continue
            old_src = os.path.normcase(os.path.normpath(str(old_data.get("source_path", ""))))
            if old_src == src_norm:
                cur_p = old_dir.parent
                shutil.rmtree(old_dir, ignore_errors=True)
                for _ in range(3):
                    if not cur_p.exists() or cur_p.resolve() == stop_res or cur_p.parent == cur_p:
                        break
                    if any(cur_p.iterdir()):
                        break
                    cur_p.rmdir()
                    cur_p = cur_p.parent
