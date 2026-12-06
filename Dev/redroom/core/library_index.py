# @module: redroom.core.library_index
# @purpose: Multi-library master index and duplicate/edition collision detector for Redroom
# @depends-on: contextlib, sys, collections, dataclasses, pathlib, redroom.core.config, library_index_cache
# @exports: ExistingMasterEntry, MasterCollisionReport, LibraryMasterIndex, normalize_lookup_title
"""Multi-library master index and duplicate/edition collision detector for Redroom."""

from __future__ import annotations

import contextlib
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from redroom.core.config import RedroomConfig
from redroom.core.library_index_cache import (
    append_cached_folder,
    is_ephemeral_temp_entry_path,
    load_cached_folder_map,
    load_cached_master_entries,
    root_has_video_categories,
    save_master_cache,
    scan_library_root_entries,
)
from redroom.core.library_scanner import (
    _PART_NUM_RE,
    ExistingMasterEntry,
    iter_media_leaf_folders_fast,
    normalize_edition_token,
    normalize_lookup_title,
    parse_mkv_master,
    scan_single_media_folder_fast,
)

_is_ephemeral_temp_entry_path = is_ephemeral_temp_entry_path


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
        return root_has_video_categories(lib_root)

    def load_from_cache_or_refresh(self, root_timeout_seconds: float = 2.5) -> list[ExistingMasterEntry]:
        if self._loaded and self._entries:
            return list(self._entries)
        in_unittest = bool(self.config.isolated_test or "unittest" in sys.modules or "pytest" in sys.modules)
        libraries = self.config.get_effective_media_libraries()
        cached_entries = load_cached_master_entries(self.cache_path, libraries, in_unittest=in_unittest)
        if cached_entries:
            self._entries = cached_entries
            self._rebuild_lookup_tables()
            self._loaded = True
            return list(self._entries)
        return self.refresh(force=False, root_timeout_seconds=max(2.5, float(root_timeout_seconds)))

    @staticmethod
    def _append_cached_folder(
        f_key: str,
        c_item: dict[str, Any],
        *,
        in_unittest: bool,
        new_cached_folders: dict[str, dict[str, Any]],
        seen_mkv_paths: set[str],
        discovered_entries: list[ExistingMasterEntry],
    ) -> bool:
        return append_cached_folder(
            f_key,
            c_item,
            in_unittest=in_unittest,
            new_cached_folders=new_cached_folders,
            seen_mkv_paths=seen_mkv_paths,
            discovered_entries=discovered_entries,
        )

    def _scan_library_root(
        self,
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
        progress_callback: Callable[[str, float], None] | None,
    ) -> None:
        scan_library_root_entries(
            lib_root,
            idx,
            total_libs,
            force=force,
            in_unittest=in_unittest,
            root_timeout_seconds=root_timeout_seconds,
            staging_resolved=staging_resolved,
            cached_folders=cached_folders,
            new_cached_folders=new_cached_folders,
            seen_mkv_paths=seen_mkv_paths,
            discovered_entries=discovered_entries,
            iter_leaf_fn=self._iter_media_leaf_WriteFolders,
            scan_folder_fn=self._scan_single_media_folder,
            progress_callback=progress_callback,
        )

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
        except OSError:
            staging_resolved = self.config.staging_dir

        in_unittest = bool(self.config.isolated_test or "unittest" in sys.modules or "pytest" in sys.modules)
        cached_folders = load_cached_folder_map(self.cache_path, force=force, in_unittest=in_unittest)
        new_cached_folders: dict[str, dict[str, Any]] = {}
        discovered_entries: list[ExistingMasterEntry] = []
        seen_mkv_paths: set[str] = set()

        for idx, lib_root in enumerate(libraries, 1):
            self._scan_library_root(
                lib_root,
                idx,
                total_libs,
                force=force,
                in_unittest=in_unittest,
                root_timeout_seconds=root_timeout_seconds,
                staging_resolved=staging_resolved,
                cached_folders=cached_folders,
                new_cached_folders=new_cached_folders,
                seen_mkv_paths=seen_mkv_paths,
                discovered_entries=discovered_entries,
                progress_callback=progress_callback,
            )

        self._entries = discovered_entries
        self._rebuild_lookup_tables()
        self._loaded = True
        self._save_cache(new_cached_folders)
        if progress_callback:
            progress_callback(f"Library index complete — {len(discovered_entries)} media item(s) found.", 100.0)
        return self._entries

    def _save_cache(self, folders_map: dict[str, dict[str, Any]]) -> None:
        save_master_cache(self.config.cache_dir, self.cache_path, folders_map)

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
        same_edition_hit, cross_slot_hit = False, False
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
                with contextlib.suppress(OSError, ValueError):
                    exclude.add(str(Path(p).resolve()))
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
