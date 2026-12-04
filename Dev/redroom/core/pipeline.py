# @module: redroom.core.pipeline
# @purpose: Backward-compatible ingestion pipeline facade re-exporting symbols and MediaPipeline.
# @depends-on: pathlib, sys, typing, redroom.core.tvdb_alignment, redroom.features.ingestion
# @exports: WORK_UID_PATTERN, strip_work_uid, StagedItem, MediaPipeline
"""Backward-compatible facade for Redroom's ingestion, matching, and promotion pipeline."""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from redroom.core.antigravity_bridge import AntigravityBridge
from redroom.core.asr import LocalASREngine
from redroom.core.config import CONFIG, RedroomConfig, format_console_log
from redroom.core.matcher import ConfidenceBreakdown, MatchResult, ProgressiveMatcher
from redroom.core.prober import MediaProbeResult, Prober
from redroom.core.splitter import LosslessSplitter
from redroom.core.subtitles import SubtitleManager
from redroom.core.tmdb import TMDBClient
from redroom.core.tvdb_alignment import (
    align_candidates_to_tvdb_aired,
    expand_multi_story_episodes as _expand_multi_story_episodes,
    split_multi_story_title_parts as _split_multi_story_title_parts,
)
from redroom.features.ingestion.ai_pinning import pin_ai_candidate_suggestion as _pin_ai_impl
from redroom.features.ingestion.candidates import (
    get_tv_season_episodes as _get_tv_season_episodes_impl,
    refresh_candidates_for_item as _refresh_candidates_for_item_impl,
)
from redroom.features.ingestion.discovery import (
    GENERIC_STEM_REGEX,
    NOISE_FOLDER_REGEX,
    clean_raw_title_token as _clean_raw_title_token_impl,
    clean_title_from_path as _clean_title_from_path_impl,
    extract_title_candidates_from_path as _extract_title_candidates_impl,
    has_individual_disc_episode_siblings as _has_individual_siblings_impl,
    infer_disc_episode_index as _infer_disc_episode_index_impl,
    is_probable_compilation_file as _is_probable_compilation_file,
    order_standalone_before_compilations as _order_standalone_before_compilations,
    scan_source as _scan_source_impl,
)
from redroom.features.ingestion.models import WORK_UID_PATTERN, StagedItem, strip_work_uid
from redroom.features.ingestion.runner import process_file as _process_file_impl
from redroom.features.ingestion.staging import (
    compute_working_uid as _compute_working_uid_impl,
    get_covered_episodes as _get_covered_episodes_impl,
    load_staged_items as _load_staged_items_impl,
    safe_link_or_copy as _safe_link_or_copy_impl,
    save_staged_meta as _save_staged_meta_impl,
)
from redroom.features.ingestion.staging_paths import (
    resolve_staging_paths as _resolve_staging_paths_impl,
    restage_item as _restage_item_impl,
)

__all__ = [
    "WORK_UID_PATTERN",
    "ConfidenceBreakdown",
    "MatchResult",
    "MediaPipeline",
    "MediaProbeResult",
    "StagedItem",
    "_expand_multi_story_episodes",
    "_is_probable_compilation_file",
    "_order_standalone_before_compilations",
    "_split_multi_story_title_parts",
    "align_candidates_to_tvdb_aired",
    "strip_work_uid",
]


class MediaPipeline:
    """Orchestrates discovery, dialogue extraction, progressive matching, staging, and promotion."""

    _NOISE_FOLDER_REGEX = NOISE_FOLDER_REGEX
    _GENERIC_STEM_REGEX = GENERIC_STEM_REGEX

    def __init__(self, config: RedroomConfig | None = None, log_callback: Callable[[str], None] | None = None):
        from redroom.core.library_index import LibraryMasterIndex

        self.config = config or CONFIG
        self.log_callback = log_callback
        self.prober = Prober(self.config)
        self.sub_mgr = SubtitleManager(self.config, log_callback=self.log)
        self.asr = LocalASREngine(self.config)
        self.tmdb = TMDBClient(self.config)
        self.matcher = ProgressiveMatcher(self.config)
        self.splitter = LosslessSplitter(self.config, log_callback=self.log)
        self.antigravity = AntigravityBridge(self.config, log_callback=self.log)
        self.library_index = LibraryMasterIndex(self.config)
        self.cancel_requested: bool = False
        self.last_promotion_report: Any = None

    def log(self, msg: str) -> None:
        """Emits log messages to persistent log files, console stdout, and optional GUI callback."""
        from redroom.core.terminal import TerminalStatus

        TerminalStatus.clear()
        level = "INFO"
        if "[Error]" in msg or "❌" in msg:
            level = "ERROR"
        elif "[Warning]" in msg or "⚠️" in msg or "[Subtitle Warning]" in msg or "[Subtitle Notice]" in msg:
            level = "WARNING"
        if hasattr(self.config, "log_to_file"):
            self.config.log_to_file(msg, level=level)
        console_line = format_console_log(msg, level=level)
        try:
            print(console_line)
        except UnicodeEncodeError:
            enc = getattr(sys.stdout, "encoding", None) or "ascii"
            print(console_line.encode(enc, errors="replace").decode(enc, errors="replace"))
        if self.log_callback:
            try:
                self.log_callback(msg)
            except Exception as e:
                print(f"[Warning] Pipeline log callback error: {e}", file=sys.stderr)

    def compute_working_uid(self, mkv_path: Path) -> str:
        """Computes a deterministic 6-character hex UID from the source file's resolved path and size."""
        return _compute_working_uid_impl(mkv_path)

    @staticmethod
    def _expand_multi_story_episodes(episodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Static wrapper delegating to tvdb_alignment.expand_multi_story_episodes."""
        return _expand_multi_story_episodes(episodes)

    @staticmethod
    def _is_probable_compilation_file(
        mkv_path: Path,
        sibling_paths: Sequence[Path] | None = None,
    ) -> bool:
        """Static wrapper for compilation heuristic detection."""
        return _is_probable_compilation_file(mkv_path, sibling_paths=sibling_paths)

    @staticmethod
    def _order_standalone_before_compilations(paths: Sequence[Path]) -> list[Path]:
        """Static wrapper partitioning standalone files ahead of compilations."""
        return _order_standalone_before_compilations(paths)

    def get_tv_season_episodes(self, show_id: int, season_num: int, show_title: str = "") -> list[dict[str, Any]]:
        """Fetches TMDB season episodes, expands multi-story entries, and aligns to TheTVDB (Aired)."""
        return _get_tv_season_episodes_impl(self.tmdb, self.config, show_id, season_num, show_title=show_title)

    def scan_source(self, source_dir: Path | None = None) -> list[Path]:
        """Scans source tree for rip files (.mkv), ordering standalone tracks before compilations."""
        return _scan_source_impl(source_dir or self.config.source_dir)

    def scan_directory(self, source_dir: Path | None = None) -> list[Path]:
        """Alias for `scan_source` preserving two-pass standalone-first ordering."""
        return self.scan_source(source_dir=source_dir)

    def _get_covered_episodes(
        self,
        staging_dir: Path | None = None,
        show_title: str = "",
        season_num: int | None = None,
        tmdb_id: int | None = None,
        extra_covered: set[tuple[int, int]] | None = None,
        exclude_source_path: Path | None = None,
        exclude_staged_dir: Path | None = None,
    ) -> set[tuple[int, int]]:
        """Collects (season_num, episode_num) pairs covered by standalone staged or promoted files."""
        return _get_covered_episodes_impl(
            lambda root: self.load_staged_items(staging_root=root),
            self.config,
            staging_dir=staging_dir,
            show_title=show_title,
            season_num=season_num,
            tmdb_id=tmdb_id,
            extra_covered=extra_covered,
            exclude_source_path=exclude_source_path,
            exclude_staged_dir=exclude_staged_dir,
        )

    @classmethod
    def _clean_raw_title_token(cls, raw_name: str) -> tuple[str, int | None]:
        """Cleans MakeMKV track/disc suffixes, technical tags, and inline Season/Disc tails."""
        return _clean_raw_title_token_impl(raw_name)

    def extract_title_candidates_from_path(self, path: Path) -> tuple[list[str], int | None]:
        """Extracts ordered show/movie title hints from parent folders and the filename stem."""
        return _extract_title_candidates_impl(self.config.source_dir, path)

    def clean_title_from_path(self, path: Path) -> tuple[str, int | None]:
        """Infers primary show/movie title and optional year from folder or file name."""
        return _clean_title_from_path_impl(self.config.source_dir, path)

    @staticmethod
    def infer_disc_episode_index(mkv_path: Path) -> int | None:
        """Computes a multi-disc-aware 1-based episode index from MakeMKV disc/track filenames."""
        return _infer_disc_episode_index_impl(mkv_path)

    @staticmethod
    def has_individual_disc_episode_siblings(
        mkv_path: Path,
        expected_episode_count: int | None = None,
    ) -> bool:
        """Returns True when mkv_path is a Play-All track with individual disc episode siblings."""
        return _has_individual_siblings_impl(mkv_path, expected_episode_count=expected_episode_count)

    def safe_link_or_copy(self, src: Path, dst: Path) -> None:
        """Hardlinks file on same NTFS volume with copy fallback."""
        _safe_link_or_copy_impl(src, dst)

    def _save_staged_meta(self, target_dir: Path, item: StagedItem) -> Path:
        """Persists a StagedItem manifest to `<target_dir>/.staged_meta.json`."""
        return _save_staged_meta_impl(target_dir, item)

    def load_staged_items(
        self,
        staging_root: Path | None = None,
        check_library_index: bool = True,
    ) -> list[StagedItem]:
        """Scans staging directory for .staged_meta.json files and reconstructs StagedItems."""
        return _load_staged_items_impl(
            staging_root or self.config.staging_dir,
            self.library_index,
            self.log,
            check_library_index=check_library_index,
        )

    def _resolve_staging_paths(
        self, match_result: MatchResult, staging_dir: Path, uid_suffix: str
    ) -> tuple[str, str, Path, Path]:
        """Computes canonical_folder_path, canonical_stem, target_dir, and target_mkv."""
        return _resolve_staging_paths_impl(match_result, staging_dir, uid_suffix, self.config)

    def restage_item(self, item: StagedItem, new_match: MatchResult) -> StagedItem:
        """Renames/moves staged directory and MKV when match result changes."""
        return _restage_item_impl(
            item,
            new_match,
            self.config.staging_dir,
            self.library_index,
            self._resolve_staging_paths,
        )

    def refresh_candidates_for_item(self, item: StagedItem) -> dict[str, Any]:
        """Re-discovers TMDB candidates and re-evaluates ProgressiveMatcher for a staged item."""
        return _refresh_candidates_for_item_impl(self, item)

    @staticmethod
    def _pin_ai_candidate_suggestion(
        match_result: MatchResult | None,
        agy_response: dict[str, Any] | None,
        fallback_candidates: list[dict[str, Any]] | None = None,
    ) -> None:
        """Pins a structured AI hypothesis (confidence >= 0.50) at index 0 of candidates_ranked."""
        _pin_ai_impl(match_result, agy_response, fallback_candidates=fallback_candidates)

    def process_file(
        self,
        mkv_path: Path,
        staging_root: Path | None = None,
        file_index: int = 1,
        auto_escalate: bool = True,
        progress_callback: Callable[[str, float], None] | None = None,
        covered_episodes: set[tuple[int, int]] | None = None,
    ) -> StagedItem | None:
        """Executes full local processing, progressive matching, and hardlink staging."""
        return _process_file_impl(
            self,
            mkv_path,
            staging_root=staging_root,
            file_index=file_index,
            auto_escalate=auto_escalate,
            progress_callback=progress_callback,
            covered_episodes=covered_episodes,
        )

    def promote_staged_item(
        self,
        item: StagedItem,
        dest_processed_root: Path | None = None,
        progress_callback: Callable[[str, float], None] | None = None,
        retry_delays: tuple[float, ...] = (1.0, 2.5, 5.0),
        _fault_injector: Callable[[int, Path], None] | None = None,
        conflict_resolution: str | None = None,
        enforce_collision_gate: bool = False,
        refresh_index: bool = True,
    ) -> bool:
        """Promotes a staged item (and secondary directories) transactionally to Processed."""
        from redroom.core.integrity import transactional_promote_item

        processed_root = dest_processed_root or self.config.processed_dir
        report = transactional_promote_item(
            item=item,
            processed_root=processed_root,
            config=self.config,
            log_fn=self.log,
            strip_work_uid_fn=strip_work_uid,
            progress_callback=progress_callback,
            retry_delays=retry_delays,
            _fault_injector=_fault_injector,
            conflict_resolution=conflict_resolution,
            enforce_collision_gate=enforce_collision_gate,
            refresh_index=refresh_index,
        )
        self.last_promotion_report = report
        return bool(report.ok)
