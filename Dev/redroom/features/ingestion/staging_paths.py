# @module: redroom.features.ingestion.staging_paths
# @purpose: MAX_PATH staging path budgeting and item restaging helpers.
# @depends-on: contextlib, pathlib, shutil, typing, redroom.core.config, redroom.core.matcher
# @exports: resolve_staging_paths, restage_item, prune_empty_parents
"""MAX_PATH staging path budgeting and staged item restaging utilities."""

from __future__ import annotations

import contextlib
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from redroom.core.config import RedroomConfig, sanitize_filename
from redroom.core.matcher import MatchResult
from redroom.features.ingestion.models import StagedItem
from redroom.features.ingestion.staging import save_staged_meta


def _episode_code_parts(match_result: MatchResult) -> tuple[int, str]:
    s_val = match_result.season_num if match_result.season_num is not None else 0
    e_val = match_result.episode_num if match_result.episode_num is not None else 0
    if match_result.episode_end_num is not None and int(match_result.episode_end_num) > e_val:
        e_code = f"E{e_val:02d}-E{int(match_result.episode_end_num):02d}"
    else:
        e_code = f"E{e_val:02d}"
    return s_val, f"S{s_val:02d}{e_code}"


def _budget_dest_paths(
    match_result: MatchResult,
    budget_root: Path,
    dest_dir: Path,
    config: RedroomConfig,
    safe_title: str,
    edition_str: str,
    part_suffix: str,
) -> tuple[str, str]:
    ed_folder = match_result.edition_folder_name
    if match_result.extra_category:
        cat_folder = match_result._normalize_extra_folder(match_result.extra_category)
        root_cat = "Movies" if match_result.is_movie else "TV Shows"
        avail = max(20, config.max_path_limit - len(str(budget_root)) - 80)
        max_len = max(5, avail // 2)
        trimmed_title = safe_title[:max_len].strip(" ._-")
        extra_lbl = (sanitize_filename(match_result.episode_title) or trimmed_title)[:max_len].strip(" ._-")
        return (
            f"{root_cat}\\{trimmed_title} ({match_result.year})\\{cat_folder}",
            f"{extra_lbl} - {match_result.source_type} (Original){edition_str}{part_suffix}",
        )

    if not match_result.is_movie:
        s_val, s_str = _episode_code_parts(match_result)
        base_stem_no_ep = (
            f"{safe_title} ({match_result.year}) - {s_str} - {match_result.source_type} "
            f"(Original){edition_str}{part_suffix}"
        )
        base_dest_no_ep = dest_dir / f"{base_stem_no_ep}.mkv"
        safe_ep_title = sanitize_filename(match_result.episode_title)
        avail_ep = config.max_path_limit - len(str(base_dest_no_ep)) - 3
        if safe_ep_title and avail_ep >= 6:
            trimmed_ep = safe_ep_title[:avail_ep].strip(" ._-")
            ep_part = f" - {trimmed_ep}" if trimmed_ep else ""
            canonical_stem = (
                f"{safe_title} ({match_result.year}) - {s_str}{ep_part} - {match_result.source_type} "
                f"(Original){edition_str}{part_suffix}"
            )
        else:
            canonical_stem = base_stem_no_ep
        canonical_folder_path = match_result.standard_folder_path
        if len(str(dest_dir / f"{canonical_stem}.mkv")) > config.max_path_limit:
            avail = max(15, config.max_path_limit - len(str(budget_root)) - 95 - len(ed_folder))
            max_len = max(5, avail // 3)
            trimmed_show = safe_title[:max_len].strip(" ._-")
            canonical_folder_path = (
                f"TV Shows\\{trimmed_show} ({match_result.year})\\Season {s_val:02d}\\{trimmed_show} "
                f"({match_result.year}) - {s_str}\\{ed_folder}"
            )
            canonical_stem = (
                f"{trimmed_show} ({match_result.year}) - {s_str} - {match_result.source_type} "
                f"(Original){edition_str}{part_suffix}"
            )
        return canonical_folder_path, canonical_stem

    avail = max(20, config.max_path_limit - len(str(budget_root)) - 70 - len(ed_folder))
    max_len = max(5, avail // 2)
    trimmed_title = safe_title[:max_len].strip(" ._-")
    return (
        f"Movies\\{trimmed_title} ({match_result.year})\\{ed_folder}",
        f"{trimmed_title} ({match_result.year}) - {match_result.source_type} (Original){edition_str}{part_suffix}",
    )


def resolve_staging_paths(
    match_result: MatchResult,
    staging_dir: Path,
    uid_suffix: str,
    config: RedroomConfig,
) -> tuple[str, str, Path, Path]:
    """Computes canonical_folder_path, canonical_stem, target_dir, and target_mkv with MAX_PATH guard."""
    canonical_folder_path = match_result.standard_folder_path
    canonical_stem = match_result.standard_stem

    proc_dir = getattr(config, "processed_dir", None)
    budget_root = proc_dir if (proc_dir is not None and len(str(proc_dir)) <= len(str(staging_dir))) else staging_dir
    dest_dir = budget_root / canonical_folder_path
    dest_mkv = dest_dir / f"{canonical_stem}.mkv"

    safe_title = sanitize_filename(match_result.title) or "Unknown"
    safe_ed = (
        sanitize_filename(match_result.edition_tag)
        if match_result.edition_tag
        else sanitize_filename(match_result.source_type)
    )
    edition_str = f" {{edition-{safe_ed}}}" if safe_ed else ""
    part_suffix = (
        f" - pt{int(match_result.part_num)}"
        if (match_result.part_num is not None and int(match_result.part_num) >= 1)
        else ""
    )

    if len(str(dest_mkv)) > config.max_path_limit:
        canonical_folder_path, canonical_stem = _budget_dest_paths(
            match_result, budget_root, dest_dir, config, safe_title, edition_str, part_suffix
        )

    target_dir = staging_dir / f"{canonical_folder_path}{uid_suffix}"
    target_mkv = target_dir / f"{canonical_stem}.mkv"

    if len(str(target_mkv)) > config.max_path_limit:
        if not match_result.is_movie and not match_result.extra_category:
            _, s_str = _episode_code_parts(match_result)
            base_stem_no_ep = (
                f"{safe_title} ({match_result.year}) - {s_str} - {match_result.source_type} "
                f"(Original){edition_str}{part_suffix}"
            )
            safe_ep_title = sanitize_filename(match_result.episode_title)
            avail_stg_ep = config.max_path_limit - len(str(target_dir / f"{base_stem_no_ep}.mkv")) - 3
            if safe_ep_title and avail_stg_ep >= 6:
                trimmed_stg_ep = safe_ep_title[:avail_stg_ep].strip(" ._-")
                ep_part = f" - {trimmed_stg_ep}" if trimmed_stg_ep else ""
                disk_stem = (
                    f"{safe_title} ({match_result.year}) - {s_str}{ep_part} - {match_result.source_type} "
                    f"(Original){edition_str}{part_suffix}"
                )
            else:
                disk_stem = base_stem_no_ep
            target_mkv = target_dir / f"{disk_stem}.mkv"

        if len(str(target_mkv)) > config.max_path_limit:
            avail_stem = max(8, config.max_path_limit - len(str(target_dir)) - 5)
            disk_stem = canonical_stem[:avail_stem].strip(" ._-") or "staged"
            target_mkv = target_dir / f"{disk_stem}.mkv"

    return canonical_folder_path, canonical_stem, target_dir, target_mkv


def prune_empty_parents(start_dir: Path, stop_root: Path, max_depth: int = 4) -> None:
    """Removes up to max_depth empty parent directories inside stop_root."""
    with contextlib.suppress(OSError):
        stop_res = stop_root.resolve()
        cur_p = start_dir
        for _ in range(max_depth):
            if not cur_p.exists() or cur_p.resolve() == stop_res or cur_p.parent == cur_p:
                break
            if any(cur_p.iterdir()):
                break
            cur_p.rmdir()
            cur_p = cur_p.parent


def _purge_stale_secondary_dirs(item: StagedItem, staging_dir: Path) -> None:
    for sec_d in list(item.secondary_staged_dirs):
        with contextlib.suppress(OSError):
            sec_path = Path(sec_d)
            if sec_path.exists() and sec_path.resolve() != item.staged_dir.resolve():
                sec_parent = sec_path.parent
                shutil.rmtree(sec_path, ignore_errors=True)
                prune_empty_parents(sec_parent, staging_dir, max_depth=4)
    item.secondary_staged_dirs = []
    item.secondary_staged_mkv = None
    item.is_dual_staged = False


def restage_item(
    item: StagedItem,
    new_match: MatchResult,
    staging_dir: Path,
    library_index: Any,
    resolve_paths_fn: Callable[[MatchResult, Path, str], tuple[str, str, Path, Path]],
) -> StagedItem:
    """Renames or moves staged directory and MKV when match_result changes."""
    uid_suffix = f" [work-{item.working_uid}]" if item.working_uid else ""
    canonical_rel, canonical_stem, new_target_dir, new_target_mkv = resolve_paths_fn(new_match, staging_dir, uid_suffix)

    if item.staged_dir != new_target_dir:
        old_parent = item.staged_dir.parent
        new_target_dir.parent.mkdir(parents=True, exist_ok=True)
        if new_target_dir.exists():
            if item.staged_dir.exists():
                for entry in item.staged_dir.iterdir():
                    dst = new_target_dir / entry.name
                    if dst.exists():
                        dst.unlink()
                    shutil.move(str(entry), str(dst))
                shutil.rmtree(item.staged_dir, ignore_errors=True)
        elif item.staged_dir.exists():
            shutil.move(str(item.staged_dir), str(new_target_dir))
        else:
            new_target_dir.mkdir(parents=True, exist_ok=True)

        old_mkv_in_new_dir = new_target_dir / item.staged_mkv.name
        if old_mkv_in_new_dir.exists() and old_mkv_in_new_dir != new_target_mkv:
            if new_target_mkv.exists():
                new_target_mkv.unlink()
            shutil.move(str(old_mkv_in_new_dir), str(new_target_mkv))

        item.staged_dir = new_target_dir
        item.staged_mkv = new_target_mkv
        prune_empty_parents(old_parent, staging_dir, max_depth=4)
    elif item.staged_mkv != new_target_mkv:
        if item.staged_mkv.exists():
            if new_target_mkv.exists():
                new_target_mkv.unlink()
            shutil.move(str(item.staged_mkv), str(new_target_mkv))
        item.staged_mkv = new_target_mkv

    if item.secondary_staged_dirs and not getattr(new_match, "is_compilation", False):
        _purge_stale_secondary_dirs(item, staging_dir)

    item.match_result = new_match
    item.canonical_folder_path = canonical_rel
    item.canonical_stem = canonical_stem
    with contextlib.suppress(Exception):
        library_index.check_staged_item(item)
    if item.staged_dir.exists():
        save_staged_meta(item.staged_dir, item)
    return item
