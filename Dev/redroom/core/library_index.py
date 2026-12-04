# @module: redroom.core.library_index
# @purpose: Multi-library master index, mtime-keyed cache manager, and duplicate/edition collision detector
# @depends-on: json, os, sys, tempfile, time, dataclasses, pathlib, redroom.core.config, redroom.core.library_scanner
# @exports: ExistingMasterEntry, MasterCollisionReport, LibraryMasterIndex, normalize_lookup_title
"""Multi-library master index and duplicate/edition collision detector for Redroom."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from redroom.core.config import RedroomConfig
from redroom.core.library_scanner import (
    _PART_NUM_RE,
    _PRIORITY_VIDEO_CATEGORIES,
    ExistingMasterEntry,
    get_cached_folder_mtime_ns,
    iter_media_leaf_folders_fast,
    normalize_edition_token,
    normalize_lookup_title,
    parse_mkv_master,
    scan_single_media_folder_fast,
)


def _is_ephemeral_temp_entry_path(raw_path: str) -> bool:
    if not raw_path:
        return True
    norm_p = os.path.normcase(os.path.normpath(raw_path))
    tmp_root = os.path.normcase(os.path.normpath(tempfile.gettempdir()))
    if norm_p.startswith(tmp_root + os.sep):
        first_seg = norm_p[len(tmp_root) + 1 :].split(os.sep, 1)[0]
        if first_seg.startswith(("tmp", "pytest", "redroom_unittest")):
            return True
    return False


@dataclass
class MasterCollisionReport:
    collision_type: str = "none"
    existing_masters: list[dict[str, Any]] = field(default_factory=list)
    existing_editions: list[str] = field(default_factory=list)
    candidate_edition: str = "STANDARD"
    recommended_resolution: str = "promote"

    @property
    def has_collision(self) -> bool:
        return self.collision_type in ("same_edition", "cross_edition")

    def to_dict(self) -> dict[str, Any]:
        return {
            "collision_type": self.collision_type,
            "existing_masters": list(self.existing_masters),
            "existing_editions": list(self.existing_editions),
            "candidate_edition": self.candidate_edition,
            "recommended_resolution": self.recommended_resolution,
            "has_collision": self.has_collision,
        }


class LibraryMasterIndex:
    """Scans and caches `.mkv` masters across all configured media libraries."""

    CACHE_FILENAME = "library_master_cache.json"

    def __init__(self, config: RedroomConfig):
        self.config = config
        self._entries: list[ExistingMasterEntry] = []
        self._movie_by_key: dict[tuple[str, int], list[ExistingMasterEntry]] = {}
        self._movie_by_title: dict[str, list[ExistingMasterEntry]] = {}
        self._tv_by_key: dict[tuple[str, int, int], list[ExistingMasterEntry]] = {}
        self._tv_by_ep_title: dict[tuple[str, int, str], list[ExistingMasterEntry]] = {}
        self._loaded = False

    @property
    def cache_path(self) -> Path:
        return self.config.cache_dir / self.CACHE_FILENAME

    @property
    def entries(self) -> list[ExistingMasterEntry]:
        if not self._loaded:
            self.load_from_cache_or_refresh()
        return list(self._entries)

    def _root_has_video_categories(self, lib_root: Path) -> bool:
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

    def load_from_cache_or_refresh(self, root_timeout_seconds: float = 2.5) -> list[ExistingMasterEntry]:
        if self._loaded and self._entries:
            return list(self._entries)
        in_unittest = bool(self.config.isolated_test or "unittest" in sys.modules or "pytest" in sys.modules)
        libraries = self.config.get_effective_media_libraries()
        lib_prefixes = [os.path.normcase(os.path.normpath(str(p))) for p in libraries]

        if self.cache_path.exists():
            try:
                raw_cache = json.loads(self.cache_path.read_text(encoding="utf-8"))
                folders_dict = raw_cache.get("folders") if isinstance(raw_cache, dict) else None
                if isinstance(folders_dict, dict):
                    discovered, seen, covered_roots = [], set(), set()
                    for fk, c_item in folders_dict.items():
                        if not isinstance(c_item, dict) or not isinstance(c_item.get("entries"), list):
                            continue
                        if not in_unittest and _is_ephemeral_temp_entry_path(fk):
                            continue
                        fk_norm = os.path.normcase(os.path.normpath(fk))
                        matched_root = next(
                            (lp for lp in lib_prefixes if fk_norm == lp or fk_norm.startswith(lp + os.sep)), None
                        )
                        if matched_root is None and lib_prefixes:
                            continue
                        for raw_ent in c_item["entries"]:
                            if not isinstance(raw_ent, dict):
                                continue
                            ent_obj = ExistingMasterEntry.from_dict(raw_ent)
                            if (
                                not ent_obj.path
                                or (not in_unittest and _is_ephemeral_temp_entry_path(ent_obj.path))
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
                        lp_norm not in covered_roots and self._root_has_video_categories(lib_p)
                        for lib_p, lp_norm in zip(libraries, lib_prefixes, strict=False)
                    )
                    if discovered and not missing_populated_root:
                        self._entries = discovered
                        self._rebuild_lookup_tables()
                        self._loaded = True
                        return list(self._entries)
            except Exception:
                pass
        return self.refresh(force=False, root_timeout_seconds=max(2.5, float(root_timeout_seconds)))

    def refresh(
        self,
        force: bool = False,
        root_timeout_seconds: float = 5.0,
        progress_callback: Callable[[str, float], None] | None = None,
    ) -> list[ExistingMasterEntry]:
        libraries = self.config.get_effective_media_libraries()
        total_libs = max(1, len(libraries))
        try:
            staging_resolved: Path | None = self.config.staging_dir.resolve()
        except Exception:
            staging_resolved = self.config.staging_dir

        in_unittest = bool(self.config.isolated_test or "unittest" in sys.modules or "pytest" in sys.modules)
        cached_folders: dict[str, dict[str, Any]] = {}
        if not force and self.cache_path.exists():
            try:
                raw_cache = json.loads(self.cache_path.read_text(encoding="utf-8"))
                if isinstance(raw_cache, dict) and isinstance(raw_cache.get("folders"), dict):
                    cached_folders = {
                        k: v
                        for k, v in raw_cache["folders"].items()
                        if in_unittest or not _is_ephemeral_temp_entry_path(k)
                    }
            except Exception:
                cached_folders = {}

        new_cached_folders: dict[str, dict[str, Any]] = {}
        discovered_entries: list[ExistingMasterEntry] = []
        seen_mkv_paths: set[str] = set()

        def _append_cached_folder(f_key: str, c_item: dict[str, Any]) -> bool:
            if not isinstance(c_item.get("entries"), list):
                return False
            folder_entries: list[ExistingMasterEntry] = []
            for raw_ent in c_item["entries"]:
                if not isinstance(raw_ent, dict):
                    return False
                ent_obj = ExistingMasterEntry.from_dict(raw_ent)
                if not ent_obj.path or (not in_unittest and _is_ephemeral_temp_entry_path(ent_obj.path)):
                    return False
                folder_entries.append(ent_obj)
            new_cached_folders[f_key] = c_item
            for ent in folder_entries:
                norm_p = os.path.normcase(ent.path)
                if norm_p not in seen_mkv_paths:
                    seen_mkv_paths.add(norm_p)
                    discovered_entries.append(ent)
            return True

        for idx, lib_root in enumerate(libraries, 1):
            lib_name = lib_root.name or str(lib_root)
            if progress_callback:
                progress_callback(
                    f"Scanning library [{idx}/{total_libs}] {lib_name}...", ((idx - 1) / total_libs) * 100.0
                )

            discovery_deadline = time.monotonic() + max(0.5, float(root_timeout_seconds))
            try:
                resolved_lib = lib_root.resolve()
            except Exception:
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
                            _append_cached_folder(ck, cv)
                continue

            leaf_folders, discovery_timed_out = self._iter_media_leaf_WriteFolders(
                resolved_lib, staging_resolved, deadline=discovery_deadline
            )
            scan_deadline = time.monotonic() + max(2.0, float(root_timeout_seconds) * 3.0)
            scan_timed_out = False
            total_leafs = max(1, len(leaf_folders))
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
                ):
                    if _append_cached_folder(folder_key, cached_item):
                        continue

                scanned_folder_entries = self._scan_single_media_folder(folder, resolved_lib)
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
                        _append_cached_folder(ck, cv)

        self._entries = discovered_entries
        self._rebuild_lookup_tables()
        self._loaded = True
        self._save_cache(new_cached_folders)
        if progress_callback:
            progress_callback(f"Library index complete — {len(discovered_entries)} media item(s) found.", 100.0)
        return self._entries

    def _save_cache(self, folders_map: dict[str, dict[str, Any]]) -> None:
        tmp_path: Path | None = None
        try:
            self.config.cache_dir.mkdir(parents=True, exist_ok=True)
            payload = json.dumps({"version": 2, "folders": folders_map}, separators=(",", ":"))
            fd, tmp_name = tempfile.mkstemp(prefix=".lib_cache_", suffix=".tmp", dir=str(self.config.cache_dir))
            tmp_path = Path(tmp_name)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp_path, self.cache_path)
        except Exception:
            if tmp_path is not None and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    def _iter_media_leaf_WriteFolders(
        self, lib_root: Path, staging_resolved: Path | None, deadline: float | None = None
    ) -> tuple[list[Path], bool]:
        return iter_media_leaf_folders_fast(lib_root, staging_resolved, deadline=deadline)

    def _scan_single_media_folder(self, folder: Path, lib_root: Path) -> list[ExistingMasterEntry]:
        return scan_single_media_folder_fast(folder, lib_root, parse_fn=self._parse_mkv_master)

    def _parse_mkv_master(
        self,
        mkv: Path,
        folder: Path,
        lib_root: Path,
        transcode_files: list[Path],
        subtitle_files: list[Path],
        single_master_in_folder: bool,
    ) -> ExistingMasterEntry | None:
        return parse_mkv_master(
            mkv=mkv,
            folder=folder,
            lib_root=lib_root,
            transcode_files=transcode_files,
            subtitle_files=subtitle_files,
            single_master_in_folder=single_master_in_folder,
        )

    def _rebuild_lookup_tables(self) -> None:
        self._movie_by_key.clear()
        self._movie_by_title.clear()
        self._tv_by_key.clear()
        self._tv_by_ep_title.clear()
        for ent in self._entries:
            if ent.is_movie:
                self._movie_by_key.setdefault((ent.normalized_title, ent.year), []).append(ent)
                self._movie_by_title.setdefault(ent.normalized_title, []).append(ent)
            else:
                for ep_num in ent.episode_numbers:
                    self._tv_by_key.setdefault((ent.normalized_title, ent.season_num, ep_num), []).append(ent)
                if ent.episode_title and (norm_ep_t := normalize_lookup_title(ent.episode_title)):
                    self._tv_by_ep_title.setdefault((ent.normalized_title, ent.season_num, norm_ep_t), []).append(ent)

    def find_matching_masters(
        self,
        *,
        is_movie: bool,
        title: str,
        year: int = 0,
        season_num: int = 0,
        episode_num: int = 0,
        episode_num_end: int = 0,
        episode_title: str = "",
        exclude_paths: set[str] | None = None,
    ) -> list[ExistingMasterEntry]:
        if not self._loaded:
            self.refresh()
        if not (norm_title := normalize_lookup_title(title)):
            return []
        excluded_lower = {p.lower() for p in (exclude_paths or set()) if p}
        candidates: list[ExistingMasterEntry] = []
        if is_movie:
            if year > 0:
                candidates.extend(
                    self._movie_by_key.get((norm_title, int(year)), []) or self._movie_by_key.get((norm_title, 0), [])
                )
            else:
                candidates.extend(self._movie_by_title.get(norm_title, []))
        else:
            s_num, ep_start = int(season_num or 0), int(episode_num or 0)
            ep_end = max(ep_start, int(episode_num_end or ep_start))
            seen_paths: set[str] = set()
            for ep in range(ep_start, ep_end + 1):
                for ent in self._tv_by_key.get((norm_title, s_num, ep), []):
                    if (p_low := ent.path.lower()) not in seen_paths:
                        seen_paths.add(p_low)
                        candidates.append(ent)
            if episode_title and (norm_ep_t := normalize_lookup_title(episode_title)):
                for ent in self._tv_by_ep_title.get((norm_title, s_num, norm_ep_t), []):
                    if (p_low := ent.path.lower()) not in seen_paths:
                        seen_paths.add(p_low)
                        candidates.append(ent)
        return [ent for ent in candidates if ent.path.lower() not in excluded_lower and Path(ent.path).exists()]

    def evaluate_candidate(
        self,
        *,
        is_movie: bool,
        title: str,
        year: int = 0,
        season_num: int = 0,
        episode_num: int = 0,
        episode_num_end: int = 0,
        episode_title: str = "",
        part_num: int | None = None,
        edition_tag: str = "",
        source_type: str = "",
        candidate_filename: str = "",
        exclude_paths: set[str] | None = None,
    ) -> MasterCollisionReport:
        candidate_ed = normalize_edition_token(edition_tag, source_type, candidate_filename)
        if part_num is None and candidate_filename and (m_pt := _PART_NUM_RE.search(Path(candidate_filename).stem)):
            part_num = int(m_pt.group("pt"))
        raw_matches = self.find_matching_masters(
            is_movie=is_movie,
            title=title,
            year=year,
            season_num=season_num,
            episode_num=episode_num,
            episode_num_end=episode_num_end,
            episode_title=episode_title,
            exclude_paths=exclude_paths,
        )
        # Sibling pt1..ptN exemption: promoting pt2 alongside pt1 is not a collision
        matches = [
            m
            for m in raw_matches
            if not (part_num is not None and m.part_num is not None and int(m.part_num) != int(part_num))
        ]
        if not matches:
            return MasterCollisionReport(
                collision_type="none",
                existing_masters=[],
                existing_editions=[],
                candidate_edition=candidate_ed,
                recommended_resolution="promote",
            )
        existing_editions: list[str] = []
        same_edition_hit = False
        cross_slot_hit = False
        for m in matches:
            ed_label = m.normalized_edition or m.edition_tag or m.source_type or "STANDARD"
            if ed_label not in existing_editions:
                existing_editions.append(ed_label)
            if ed_label in (candidate_ed, "STANDARD") or candidate_ed == "STANDARD":
                same_edition_hit = True
            if not is_movie and episode_num > 0 and episode_num not in m.episode_numbers:
                cross_slot_hit = True
        collision_type = "same_edition" if same_edition_hit else "cross_edition"
        rec_res = ("replace" if cross_slot_hit else "review") if same_edition_hit else "keep_both"
        return MasterCollisionReport(
            collision_type=collision_type,
            existing_masters=[m.to_dict() for m in matches],
            existing_editions=existing_editions,
            candidate_edition=candidate_ed,
            recommended_resolution=rec_res,
        )

    def check_staged_item(self, item: Any) -> MasterCollisionReport:
        mr = getattr(item, "match_result", None)
        if mr is None or not getattr(mr, "matched", False) or not getattr(mr, "title", ""):
            item.collision_type, item.existing_masters, item.existing_editions = "none", [], []
            return MasterCollisionReport()
        exclude: set[str] = set()
        for attr in ("staged_mkv", "source_path", "staged_mkv_path", "original_mkv_path"):
            if p := getattr(item, attr, None):
                exclude.add(str(p))
                try:
                    exclude.add(str(Path(p).resolve()))
                except Exception:
                    pass
        staged_p = getattr(item, "staged_mkv", None) or getattr(item, "staged_mkv_path", None) or Path("")
        ep_end = getattr(mr, "episode_end_num", None)
        if ep_end is None:
            ep_end = getattr(mr, "episode_num_end", 0)
        report = self.evaluate_candidate(
            is_movie=bool(mr.is_movie),
            title=str(mr.title),
            year=int(mr.year or 0),
            season_num=int(mr.season_num or 0),
            episode_num=int(mr.episode_num or 0),
            episode_num_end=int(ep_end or 0),
            episode_title=str(getattr(mr, "episode_title", "") or ""),
            part_num=getattr(mr, "part_num", None),
            edition_tag=str(mr.edition_tag or ""),
            source_type=str(mr.source_type or ""),
            candidate_filename=str(Path(staged_p).name),
            exclude_paths=exclude,
        )
        item.collision_type, item.existing_masters, item.existing_editions = (
            report.collision_type,
            report.existing_masters,
            report.existing_editions,
        )
        return report

    def evaluate_staged_item(self, item: Any, refresh: bool = True) -> MasterCollisionReport:
        if refresh:
            self.refresh()
        return self.check_staged_item(item)
