"""Main Processing Pipeline: Ingestion, Staging, Hardlinking, Working UID Collision Prevention, and Promotion."""
import hashlib
import json
import os
import re
import time
import shutil
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, List, Dict, Any, Tuple, Callable

from redroom.core.config import (
    CONFIG,
    RedroomConfig,
    sanitize_filename,
    format_console_log,
    safe_unlink,
    register_active_scratch,
    unregister_active_scratch,
)
from redroom.core.prober import Prober, MediaProbeResult
from redroom.core.subtitles import SubtitleManager
from redroom.core.asr import LocalASREngine
from redroom.core.tmdb import TMDBClient
from redroom.core.matcher import ProgressiveMatcher, MatchResult, ConfidenceBreakdown
from redroom.core.splitter import LosslessSplitter
from redroom.core.antigravity_bridge import AntigravityBridge

import statistics
from typing import Sequence

WORK_UID_PATTERN = re.compile(r"\s*\[work-[0-9a-fA-F]+(?:_s\d+)?\]")


def strip_work_uid(text: str) -> str:
    """Strips temporary [work-<uid>] staging tags from folder paths and filenames."""
    return WORK_UID_PATTERN.sub("", text)


from redroom.core.tvdb_alignment import (
    SEASON_DIR_RE as _TVDB_SEASON_DIR_RE,
    SEASON_TOKEN_PATTERN as _SEASON_TOK_PAT,
    SXXEXX_RE as _TVDB_SXXEXX_RE,
    align_candidates_to_tvdb_aired,
    bind_ai_story_candidate,
    expand_multi_story_episodes as _tvdb_expand_multi_story,
    hydrate_episode_match_result,
    infer_multi_episode_end_num,
    split_multi_story_title_parts as _tvdb_split_multi_story,
)


def _split_multi_story_title_parts(raw_title: str) -> List[str]:
    """Splits a multi-story TMDB episode title on '/' or ';' while ignoring numeric/short tokens like '24/7' or '.hack//SIGN'."""
    return _tvdb_split_multi_story(raw_title)


def _expand_multi_story_episodes(episodes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Unconditionally unrolls TMDB seasons with multi-story entries delimited by '/' or ';' into sequential story episodes."""
    return _tvdb_expand_multi_story(episodes)


def _is_probable_compilation_file(
    mkv_path: Path,
    sibling_paths: Optional[Sequence[Path]] = None,
) -> bool:
    """Heuristically identifies Play-All / multi-episode compilation files so standalone tracks run first.

    Returns True when:
    - Filename stem contains `play_all`, `playall`, or `play-all`;
    - Filename has a MakeMKV `B1..B9` track tag alongside `C1..C9` siblings (or `infer_disc_episode_index == -1`);
    - File size is >= 2.2x the median `.mkv` file size in the same folder.
    """
    p = Path(mkv_path)
    stem = p.stem
    if re.search(r"play[\s_-]*all", stem, re.IGNORECASE):
        return True

    try:
        if MediaPipeline.infer_disc_episode_index(p) == -1:
            return True
    except Exception:
        pass

    siblings: List[Path] = []
    if sibling_paths is not None:
        siblings = [Path(s) for s in sibling_paths if Path(s).parent == p.parent]
    elif p.parent and p.parent.exists():
        try:
            siblings = [s for s in p.parent.glob("*.mkv") if s.is_file()]
        except OSError:
            siblings = []

    if re.search(r"[\s_-](?:DVD|BR|UHD|4K)?-?[Bb]\d+\b", stem):
        if any(
            s != p and bool(re.search(r"[\s_-](?:DVD|BR|UHD|4K)?-?[Cc]\d+\b", s.stem))
            for s in siblings
        ):
            return True

    sizes: List[int] = []
    my_size = 0
    try:
        if p.exists() and p.is_file():
            my_size = p.stat().st_size
    except OSError:
        my_size = 0

    for s in siblings:
        try:
            sz = s.stat().st_size if s.exists() else 0
            if sz > 0:
                sizes.append(sz)
        except OSError:
            continue

    if my_size > 0 and len(sizes) >= 2:
        med = float(statistics.median_low(sizes))
        if med > 0 and my_size >= (2.2 * med):
            return True

    return False


def _order_standalone_before_compilations(paths: Sequence[Path]) -> List[Path]:
    """Partitions candidate MKV paths into two passes: [standalone_files..., compilation_files...] in natural order."""
    path_list = [Path(p) for p in paths]
    if len(path_list) <= 1:
        return path_list

    def _nat_key(p: Path) -> List[Any]:
        return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.name)]

    standalone: List[Path] = []
    compilations: List[Path] = []
    for p in sorted(path_list, key=_nat_key):
        if _is_probable_compilation_file(p, sibling_paths=path_list):
            compilations.append(p)
        else:
            standalone.append(p)
    return standalone + compilations



@dataclass
class StagedItem:
    source_path: Path
    staged_dir: Path
    staged_mkv: Path
    match_result: MatchResult
    is_dual_staged: bool = False
    secondary_staged_dirs: List[Path] = field(default_factory=list)
    secondary_staged_mkv: Optional[Path] = None
    subtitles_generated: List[str] = field(default_factory=list)
    subtitles_failed: List[str] = field(default_factory=list)
    asr_fallback_used: bool = False
    sidecars_projected: List[str] = field(default_factory=list)
    runtime_seconds: float = 0.0
    dialogue_samples: Dict[str, str] = field(default_factory=dict)
    working_uid: str = ""
    canonical_stem: str = ""
    canonical_folder_path: str = ""
    consultation_brief: Optional[Dict[str, Any]] = None
    additional_source_paths: List[Path] = field(default_factory=list)
    is_split_child: bool = False
    collision_type: str = "none"
    existing_masters: List[Dict[str, Any]] = field(default_factory=list)
    existing_editions: List[str] = field(default_factory=list)
    conflict_resolution: str = ""

    @property
    def secondary_staged_dir(self) -> Optional[Path]:
        """Backwards compatibility alias for the first secondary staged directory."""
        return self.secondary_staged_dirs[0] if self.secondary_staged_dirs else None

    def to_dict(self) -> Dict[str, Any]:
        """Serializes StagedItem for .staged_meta.json persistence."""
        return {
            "source_path": str(self.source_path),
            "additional_source_paths": [str(p) for p in (self.additional_source_paths or [])],
            "is_split_child": bool(self.is_split_child),
            "staged_dir": str(self.staged_dir),
            "staged_mkv": str(self.staged_mkv),
            "working_uid": self.working_uid,
            "canonical_stem": self.canonical_stem or self.match_result.standard_stem,
            "canonical_folder_path": self.canonical_folder_path or self.match_result.standard_folder_path,
            "consultation_brief": self.consultation_brief,
            "collision_type": self.collision_type or "none",
            "existing_masters": list(self.existing_masters or []),
            "existing_editions": list(self.existing_editions or []),
            "conflict_resolution": self.conflict_resolution or "",
            "match_result": {
                "matched": self.match_result.matched,
                "confidence": self.match_result.confidence,
                "is_verified": self.match_result.is_verified,
                "title": self.match_result.title,
                "year": self.match_result.year,
                "is_movie": self.match_result.is_movie,
                "season_num": self.match_result.season_num,
                "episode_num": self.match_result.episode_num,
                "episode_end_num": self.match_result.episode_end_num,
                "part_num": self.match_result.part_num,
                "extra_category": self.match_result.extra_category,
                "episode_title": self.match_result.episode_title,
                "edition_tag": self.match_result.edition_tag,
                "source_type": self.match_result.source_type,
                "method": self.match_result.method,
                "requires_escalation": self.match_result.requires_escalation,
                "candidates_ranked": self.match_result.candidates_ranked,
                "tmdb_id": self.match_result.tmdb_id,
                "tvdb_id": self.match_result.tvdb_id,
                "confidence_breakdown": self.match_result.confidence_breakdown.to_dict() if self.match_result.confidence_breakdown else None
            },
            "is_dual_staged": self.is_dual_staged,
            "secondary_staged_dirs": [str(d) for d in self.secondary_staged_dirs],
            "secondary_staged_mkv": str(self.secondary_staged_mkv) if self.secondary_staged_mkv else None,
            "subtitles_generated": self.subtitles_generated,
            "subtitles_failed": self.subtitles_failed,
            "asr_fallback_used": self.asr_fallback_used,
            "sidecars_projected": self.sidecars_projected,
            "runtime_seconds": self.runtime_seconds,
            "dialogue_samples": self.dialogue_samples
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "StagedItem":
        mr_data = data.get("match_result", {})
        match_result = MatchResult(
            matched=mr_data.get("matched", True),
            confidence=mr_data.get("confidence", 1.0),
            is_verified=mr_data.get("is_verified", True),
            title=mr_data.get("title", ""),
            year=mr_data.get("year", 0),
            is_movie=mr_data.get("is_movie", True),
            season_num=mr_data.get("season_num"),
            episode_num=mr_data.get("episode_num"),
            episode_end_num=mr_data.get("episode_end_num"),
            part_num=mr_data.get("part_num"),
            extra_category=mr_data.get("extra_category"),
            episode_title=mr_data.get("episode_title"),
            edition_tag=mr_data.get("edition_tag"),
            source_type=mr_data.get("source_type", "DVD"),
            method=mr_data.get("method", "Restored"),
            requires_escalation=mr_data.get("requires_escalation", False),
            candidates_ranked=mr_data.get("candidates_ranked", []),
            tmdb_id=mr_data.get("tmdb_id"),
            tvdb_id=mr_data.get("tvdb_id"),
            confidence_breakdown=ConfidenceBreakdown.from_dict(mr_data.get("confidence_breakdown"))
        )
        return cls(
            source_path=Path(data["source_path"]),
            staged_dir=Path(data["staged_dir"]),
            staged_mkv=Path(data["staged_mkv"]),
            match_result=match_result,
            is_dual_staged=data.get("is_dual_staged", False),
            secondary_staged_dirs=[Path(d) for d in data.get("secondary_staged_dirs", [])],
            secondary_staged_mkv=Path(data["secondary_staged_mkv"]) if data.get("secondary_staged_mkv") else None,
            subtitles_generated=data.get("subtitles_generated", []),
            subtitles_failed=data.get("subtitles_failed", []),
            asr_fallback_used=data.get("asr_fallback_used", False),
            sidecars_projected=data.get("sidecars_projected", []),
            runtime_seconds=data.get("runtime_seconds", 0.0),
            dialogue_samples=data.get("dialogue_samples", {}),
            working_uid=data.get("working_uid", ""),
            canonical_stem=data.get("canonical_stem", match_result.standard_stem),
            canonical_folder_path=data.get("canonical_folder_path", match_result.standard_folder_path),
            consultation_brief=data.get("consultation_brief"),
            additional_source_paths=[Path(p) for p in data.get("additional_source_paths", []) if p],
            is_split_child=bool(data.get("is_split_child", False)),
            collision_type=str(data.get("collision_type", "none") or "none"),
            existing_masters=list(data.get("existing_masters", []) or []),
            existing_editions=list(data.get("existing_editions", []) or []),
            conflict_resolution=str(data.get("conflict_resolution", "") or ""),
        )


class MediaPipeline:
    def __init__(
        self,
        config: Optional[RedroomConfig] = None,
        log_callback: Optional[Callable[[str], None]] = None
    ):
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

    def log(self, msg: str):
        """Emits log messages to persistent log files, console stdout (cp1252-safe on Windows), and optional GUI callback."""
        import sys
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
        try:
            st_size = mkv_path.stat().st_size
        except OSError:
            st_size = 0
        payload = f"{mkv_path.resolve()}_{st_size}".encode("utf-8")
        return hashlib.md5(payload).hexdigest()[:6]

    @staticmethod
    def _expand_multi_story_episodes(episodes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Static wrapper for module-level `_expand_multi_story_episodes`."""
        return _expand_multi_story_episodes(episodes)

    @staticmethod
    def _is_probable_compilation_file(
        mkv_path: Path,
        sibling_paths: Optional[Sequence[Path]] = None,
    ) -> bool:
        """Static wrapper for module-level `_is_probable_compilation_file`."""
        return _is_probable_compilation_file(mkv_path, sibling_paths=sibling_paths)

    @staticmethod
    def _order_standalone_before_compilations(paths: Sequence[Path]) -> List[Path]:
        """Static wrapper for module-level `_order_standalone_before_compilations`."""
        return _order_standalone_before_compilations(paths)

    def get_tv_season_episodes(self, show_id: int, season_num: int, show_title: str = "") -> List[Dict[str, Any]]:
        """Fetches TMDB season episodes, expands multi-story '/' or ';' entries, and aligns to TheTVDB (Aired)."""
        s_data = self.tmdb.get_tv_season(show_id, season_num) or {}
        raw_eps = s_data.get("episodes", []) if isinstance(s_data, dict) else []
        ordering_src = str(getattr(self.config, "tv_episode_ordering_source", "tvdb_aired") or "tvdb_aired")
        return align_candidates_to_tvdb_aired(
            list(raw_eps),
            show_title=show_title,
            season_num=season_num,
            tmdb_id=show_id,
            ordering_source=ordering_src,
        )

    def scan_source(self, source_dir: Optional[Path] = None) -> List[Path]:
        """Scans source tree for rip files (.mkv), excluding .staging and hidden dirs,
        and orders standalone episode tracks before Play-All / compilation files."""
        root = source_dir or self.config.source_dir
        if not root.exists():
            return []

        candidates = []
        for p in root.rglob("*.mkv"):
            try:
                rel_parts = p.relative_to(root).parts
            except ValueError:
                rel_parts = p.parts
            if any(part.startswith(".") or part.lower() in ("_trash", "scratch", "temp", "processed") for part in rel_parts):
                continue
            candidates.append(p)

        return self._order_standalone_before_compilations(sorted(candidates))

    def scan_directory(self, source_dir: Optional[Path] = None) -> List[Path]:
        """Alias for `scan_source` preserving two-pass standalone-first ordering."""
        return self.scan_source(source_dir=source_dir)

    def _get_covered_episodes(
        self,
        staging_dir: Optional[Path] = None,
        show_title: str = "",
        season_num: Optional[int] = None,
        tmdb_id: Optional[int] = None,
        extra_covered: Optional[set[Tuple[int, int]]] = None,
        exclude_source_path: Optional[Path] = None,
        exclude_staged_dir: Optional[Path] = None,
    ) -> set[Tuple[int, int]]:
        """Collects `(season_num, episode_num)` pairs already covered by standalone staged or promoted files."""
        covered: set[Tuple[int, int]] = set(extra_covered or set())
        norm_excl = (
            os.path.normcase(os.path.normpath(str(exclude_source_path)))
            if exclude_source_path is not None
            else ""
        )
        norm_excl_dir = (
            os.path.normcase(os.path.normpath(str(exclude_staged_dir)))
            if exclude_staged_dir is not None
            else ""
        )
        norm_show = re.sub(r"[^a-z0-9]+", "", str(show_title or "").lower())

        try:
            for st_item in self.load_staged_items(staging_root=staging_dir):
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
                for sec_d in (st_item.secondary_staged_dirs or []):
                    m_se = _TVDB_SXXEXX_RE.search(str(sec_d))
                    if m_se:
                        covered.add((int(m_se.group(1)), int(m_se.group(2))))
        except Exception:
            pass

        try:
            scan_roots: List[Path] = []
            stg_root = staging_dir or self.config.staging_dir
            if stg_root and stg_root.exists():
                stg_tv = stg_root / "TV Shows"
                scan_roots.append(stg_tv if stg_tv.exists() else stg_root)
            proc_root = self.config.processed_dir
            if proc_root and proc_root.exists():
                tv_root = proc_root / "TV Shows"
                scan_roots.append(tv_root if tv_root.exists() else proc_root)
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
        except Exception:
            pass

        return covered


    _NOISE_FOLDER_REGEX = re.compile(
        r"^(?:Season|Series|Specials|Extras|Featurettes|Bonus|Disc|Disk|DVD|BR|BD|Blu-?Ray|UHD|4K|HD|FHD|SD|Remux|Widescreen|Fullscreen|Part|CD)\s*\d*$"
        r"|^(?:DVD|BR|BD|Blu-?Ray|UHD|4K)\s+(?:Widescreen|Fullscreen|Standard|Edition|Original|Remux)$"
        r"|^(?:Movies?|TV\s*Shows?|TV|Television|Shows?|Anime|Cartoons?|Documentaries|Unknown|Unsorted|Rips?|Raw|MakeMKV|Staging|Completed|Processed)$",
        re.IGNORECASE,
    )

    _GENERIC_STEM_REGEX = re.compile(
        r"^(?:title|track|vts|video|movie|episode|rip|disc|disk|dvd|br|bd|uhd|4k|part|b|c|d|t)[\s_\-\d]*$",
        re.IGNORECASE,
    )

    @classmethod
    def _clean_raw_title_token(cls, raw_name: str) -> Tuple[str, Optional[int]]:
        """Cleans MakeMKV track/disc suffixes, technical tags, inline Season/Disc/SxxExx tails, and extracts (title, year)."""
        chosen_name = str(raw_name or "")

        # Extract 4-digit release year before truncating episode tails so "Show (1989) - S07E01" retains 1989
        year_match = re.search(r"\((\d{4})\)", chosen_name)
        year = int(year_match.group(1)) if year_match else None
        if year:
            chosen_name = re.sub(r"\(\d{4}\)", "", chosen_name)

        # Strip MakeMKV track tags (_t01, -t02) and disc tags (-B1, _D1, -C2)
        chosen_name = re.sub(r"[\s_-]t\d{2}\b", "", chosen_name, flags=re.IGNORECASE)
        chosen_name = re.sub(r"[\s_-](?:DVD|BR|UHD|4K)?-?[BCbc]\d+\b", "", chosen_name, flags=re.IGNORECASE)
        chosen_name = re.sub(r"[\s_-](?:DVD|BR|UHD|4K)?-?[Dd]\d+\b", "", chosen_name, flags=re.IGNORECASE)

        # Only strip technical noise tags, preserving (US), (Animated), etc.
        tech_noise_regex = re.compile(
            r"\((?:1080p|720p|480p|2160p|4k|original|rip|uncut|remux|bluray|blu-ray|dvd|web-dl|h264|h265|hevc|x264|x265)\)",
            re.IGNORECASE,
        )
        name = tech_noise_regex.sub("", chosen_name)
        name = re.sub(r"\{[^}]+\}", "", name)
        name = re.sub(r"\[[^\]]+\]", "", name)
        # Strip source tags like " - DVD", " - BR", " - UHD"
        name = re.sub(r"\s*-\s*(?:DVD|BR|UHD|4K|Blu-?Ray)\b", "", name, flags=re.IGNORECASE)

        # Truncate inline Season / SxxExx / Disc tails when preceded by a real show/movie title
        # e.g., "TALES FROM THE CRYPT SEASON 7 DISC 1" -> "TALES FROM THE CRYPT"
        # e.g., "Breaking Bad - S05E14 - Ozymandias" -> "Breaking Bad"
        tail_match = re.search(
            rf"[\s._-]+(?:Season\s*\d+|Series\s*\d+|S{_SEASON_TOK_PAT}E\d{{1,3}}|S{_SEASON_TOK_PAT}|Disc\s*\d+|Disk\s*\d+)\b.*$",
            name,
            flags=re.IGNORECASE,
        )
        if tail_match:
            prefix = name[:tail_match.start()].strip(" ._-")
            if len(prefix) >= 2 and not cls._GENERIC_STEM_REGEX.match(prefix):
                name = prefix

        clean_title = re.sub(r"\s+", " ", name).strip(" ._-")
        return clean_title, year

    def extract_title_candidates_from_path(self, path: Path) -> Tuple[List[str], Optional[int]]:
        """Extracts ordered show/movie title hints from BOTH the parent folder hierarchy and the filename stem.

        Recovers seamlessly when a parent folder contains a typo (e.g. 'Tales From The Crypts') while the
        rip filename itself is spelled cleanly ('TALES FROM THE CRYPT SEASON 7 DISC 1-C1.mkv'), or vice versa.
        """
        try:
            src_dir = self.config.source_dir.resolve()
        except (OSError, RuntimeError):
            src_dir = self.config.source_dir

        folder_raw: Optional[str] = None
        for parent in path.parents:
            try:
                if parent.resolve() == src_dir or parent.parent == parent:
                    break
            except (OSError, RuntimeError):
                if parent == self.config.source_dir or parent.parent == parent:
                    break

            p_name = parent.name.strip()
            if p_name and not self._NOISE_FOLDER_REGEX.match(p_name):
                folder_raw = p_name
                break

        candidates: List[str] = []
        inferred_year: Optional[int] = None

        if folder_raw:
            f_title, f_year = self._clean_raw_title_token(folder_raw)
            if f_year is not None:
                inferred_year = f_year
            if f_title and not self._GENERIC_STEM_REGEX.match(f_title):
                candidates.append(f_title)

        stem_title, stem_year = self._clean_raw_title_token(path.stem)
        if inferred_year is None and stem_year is not None:
            inferred_year = stem_year
        if stem_title and not self._GENERIC_STEM_REGEX.match(stem_title):
            if stem_title.lower() not in {c.lower() for c in candidates}:
                candidates.append(stem_title)

        if not candidates:
            fallback_t, fallback_y = self._clean_raw_title_token(folder_raw or path.stem)
            if inferred_year is None:
                inferred_year = fallback_y
            if fallback_t:
                candidates.append(fallback_t)

        return candidates, inferred_year

    def clean_title_from_path(self, path: Path) -> Tuple[str, Optional[int]]:
        """Infers primary show/movie title and optional year from folder or file name."""
        candidates, year = self.extract_title_candidates_from_path(path)
        return (candidates[0] if candidates else path.stem), year

    @staticmethod
    def infer_disc_episode_index(mkv_path: Path) -> Optional[int]:
        """Computes a multi-disc-aware 1-based episode index from MakeMKV disc/track filenames (e.g. 'DISC 2-C1' -> 6).

        Returns:
          - Positive int (1..N) when the file is an indexed episode track (counting prior discs' C-tracks in the folder).
          - -1 when the file is an explicit MakeMKV Play-All ('B1' alongside 'C1..Cn' siblings) or DVD Bonus ('D2') track.
          - None when no structured disc/track pattern is present.
        """
        name = mkv_path.stem
        # Explicit SxxExx in filename always wins
        m_ep = re.search(rf"\bS{_SEASON_TOK_PAT}E(\d{{1,3}})\b", name, re.IGNORECASE)
        if m_ep:
            return int(m_ep.group(1))

        m_disc = re.search(
            r"(?:\b(?:disc|disk|dvd|bd)\s*(\d+)\b|[\s_-][Dd](\d+)(?=[\s_-]+(?:DVD|BR|UHD|4K)?-?[BCDbcdTt]\d+\b))",
            name,
            re.IGNORECASE,
        )
        if m_disc is None and mkv_path.parent:
            m_parent_disc = re.search(r"^(?:disc|disk|dvd|bd)\s*(\d+)$", mkv_path.parent.name.strip(), re.IGNORECASE)
            disc_num = int(m_parent_disc.group(1)) if m_parent_disc else 1
        else:
            disc_num = int(m_disc.group(1) or m_disc.group(2)) if m_disc else 1

        m_trk = re.search(
            r"(?:[\s_-](?:DVD|BR|UHD|4K)?-?([BCDbcd])(\d+)\b|[\s_-](t)(\d{2})\b)(?!.*[\s_-](?:DVD|BR|UHD|4K)?-?(?:[BCDbcd]\d+|t\d{2})\b)",
            name,
        )
        if not m_trk:
            return None

        if m_trk.group(1):
            trk_kind = m_trk.group(1).upper()
            trk_num = int(m_trk.group(2))
        else:
            trk_kind = "T"
            trk_num = int(m_trk.group(4)) + 1 if int(m_trk.group(4)) == 0 else int(m_trk.group(4))

        if trk_kind == "D":
            # MakeMKV -D1/-D2 tracks are bonus featurettes / extras
            return -1

        # Scan sibling MKVs in the same season folder (and sibling Disc N folders) to detect Play-All B1 & prior-disc offsets
        sibling_mkvs: List[Path] = []
        try:
            if mkv_path.parent and mkv_path.parent.exists():
                sibling_mkvs.extend(p for p in mkv_path.parent.glob("*.mkv") if p.is_file())
                if re.match(r"^(?:disc|disk|dvd|bd)\s*\d+$", mkv_path.parent.name.strip(), re.IGNORECASE):
                    season_parent = mkv_path.parent.parent
                    if season_parent and season_parent.exists():
                        for d_sub in season_parent.iterdir():
                            if d_sub.is_dir() and d_sub != mkv_path.parent and re.match(
                                r"^(?:disc|disk|dvd|bd)\s*\d+$", d_sub.name.strip(), re.IGNORECASE
                            ):
                                sibling_mkvs.extend(p for p in d_sub.glob("*.mkv") if p.is_file())
        except OSError:
            pass

        b_tracks_by_disc: Dict[int, set[int]] = {}
        c_tracks_by_disc: Dict[int, set[int]] = {}
        for sib in sibling_mkvs:
            s_name = sib.stem
            sm_d = re.search(
                r"(?:\b(?:disc|disk|dvd|bd)\s*(\d+)\b|[\s_-][Dd](\d+)(?=[\s_-]+(?:DVD|BR|UHD|4K)?-?[BCDbcdTt]\d+\b))",
                s_name,
                re.IGNORECASE,
            )
            if sm_d is None and sib.parent:
                sm_pd = re.search(r"^(?:disc|disk|dvd|bd)\s*(\d+)$", sib.parent.name.strip(), re.IGNORECASE)
                s_disc = int(sm_pd.group(1)) if sm_pd else 1
            else:
                s_disc = int(sm_d.group(1) or sm_d.group(2)) if sm_d else 1
            sm_b = re.search(r"[\s_-](?:DVD|BR|UHD|4K)?-?[Bb](\d+)\b(?!.*[\s_-](?:DVD|BR|UHD|4K)?-?(?:[BCDbcd]\d+|t\d{2})\b)", s_name)
            if sm_b:
                b_tracks_by_disc.setdefault(s_disc, set()).add(int(sm_b.group(1)))
            sm_c = re.search(r"[\s_-](?:DVD|BR|UHD|4K)?-?[Cc](\d+)\b(?!.*[\s_-](?:DVD|BR|UHD|4K)?-?(?:[BCDbcd]\d+|t\d{2})\b)", s_name)
            if sm_c:
                c_tracks_by_disc.setdefault(s_disc, set()).add(int(sm_c.group(1)))

        b_on_disc = b_tracks_by_disc.get(disc_num, set())
        c_on_disc = c_tracks_by_disc.get(disc_num, set())
        other_c_multi = any(len(v) >= 2 for d, v in c_tracks_by_disc.items() if d != disc_num)
        other_b_multi = any(len(v) >= 2 for d, v in b_tracks_by_disc.items() if d != disc_num)

        if trk_kind == "B":
            # B1 is Play-All (-1) ONLY when B has <=1 track on this disc AND C has >=2 episode tracks on this disc (or season)
            if len(b_on_disc) <= 1 and (len(c_on_disc) >= 2 or (not b_on_disc and len(c_on_disc) >= 1) or (not c_on_disc and other_c_multi)):
                return -1
            if len(b_on_disc) >= 2 or (len(b_on_disc) == 1 and not c_on_disc and other_b_multi):
                prior_offset = 0
                if disc_num > 1:
                    for prev_d in range(1, disc_num):
                        prev_b = b_tracks_by_disc.get(prev_d, set())
                        prev_c = c_tracks_by_disc.get(prev_d, set())
                        prev_eps = prev_b if len(prev_b) >= len(prev_c) else prev_c
                        if prev_eps:
                            prior_offset += max(len(prev_eps), max(prev_eps))
                        else:
                            return None
                return prior_offset + trk_num
            return trk_num if disc_num == 1 else None

        if trk_kind == "C":
            # C1 is Play-All (-1) ONLY when C has <=1 track on this disc AND B has >=2 individual episode tracks on this disc (or season)
            if len(c_on_disc) <= 1 and (len(b_on_disc) >= 2 or (not c_on_disc and len(b_on_disc) >= 1) or (not b_on_disc and other_b_multi)):
                return -1
            if len(c_on_disc) >= 2 or (len(c_on_disc) == 1 and not b_on_disc and other_c_multi):
                prior_offset = 0
                if disc_num > 1:
                    for prev_d in range(1, disc_num):
                        prev_c = c_tracks_by_disc.get(prev_d, set())
                        prev_b = b_tracks_by_disc.get(prev_d, set())
                        prev_eps = prev_c if len(prev_c) >= len(prev_b) else prev_b
                        if prev_eps:
                            prior_offset += max(len(prev_eps), max(prev_eps))
                        else:
                            return None
                return prior_offset + trk_num
            return trk_num if disc_num == 1 else None

        return trk_num if disc_num == 1 else None

    @staticmethod
    def has_individual_disc_episode_siblings(
        mkv_path: Path,
        expected_episode_count: Optional[int] = None,
    ) -> bool:
        """Returns True when `mkv_path` is a MakeMKV Play-All track (e.g. 'DISC 1-B1.mkv' with C1..Cn siblings,
        or 'DISC 1-C1.mkv' with B1..Bn siblings) and ALL expected individual episode files already exist
        for the same disc in the folder."""
        name = mkv_path.stem
        m_trk = re.search(r"[\s_-](?:DVD|BR|UHD|4K)?-?([BbCc])(\d+)\b", name)
        if not m_trk:
            return False
        trk_kind = m_trk.group(1).upper()
        trk_idx = int(m_trk.group(2))

        m_disc = re.search(r"\b(?:disc|disk|dvd|bd)\s*(\d+)\b", name, re.IGNORECASE)
        if m_disc is None and mkv_path.parent:
            m_parent_disc = re.search(r"^(?:disc|disk|dvd|bd)\s*(\d+)$", mkv_path.parent.name.strip(), re.IGNORECASE)
            disc_num = int(m_parent_disc.group(1)) if m_parent_disc else 1
        else:
            disc_num = int(m_disc.group(1)) if m_disc else 1

        b_tracks_on_disc: set[int] = {trk_idx} if trk_kind == "B" else set()
        c_tracks_on_disc: set[int] = {trk_idx} if trk_kind == "C" else set()
        sum_b_bytes = 0
        sum_c_bytes = 0
        playall_bytes = 0
        try:
            if mkv_path.exists() and mkv_path.is_file():
                playall_bytes = mkv_path.stat().st_size
            if mkv_path.parent and mkv_path.parent.exists():
                for sib in mkv_path.parent.glob("*.mkv"):
                    if sib == mkv_path or not sib.is_file():
                        continue
                    s_name = sib.stem
                    sm_d = re.search(r"\b(?:disc|disk|dvd|bd)\s*(\d+)\b", s_name, re.IGNORECASE)
                    if sm_d is None and sib.parent:
                        sm_pd = re.search(r"^(?:disc|disk|dvd|bd)\s*(\d+)$", sib.parent.name.strip(), re.IGNORECASE)
                        s_disc = int(sm_pd.group(1)) if sm_pd else 1
                    else:
                        s_disc = int(sm_d.group(1)) if sm_d else 1
                    if s_disc != disc_num:
                        continue
                    sm_b = re.search(r"[\s_-](?:DVD|BR|UHD|4K)?-?[Bb](\d+)\b", s_name)
                    if sm_b:
                        b_idx = int(sm_b.group(1))
                        if b_idx not in b_tracks_on_disc:
                            b_tracks_on_disc.add(b_idx)
                            try:
                                sum_b_bytes += sib.stat().st_size
                            except OSError:
                                pass
                    sm_c = re.search(r"[\s_-](?:DVD|BR|UHD|4K)?-?[Cc](\d+)\b", s_name)
                    if sm_c:
                        c_idx = int(sm_c.group(1))
                        if c_idx not in c_tracks_on_disc:
                            c_tracks_on_disc.add(c_idx)
                            try:
                                sum_c_bytes += sib.stat().st_size
                            except OSError:
                                pass
        except OSError:
            return False

        if trk_kind == "B":
            if len(b_tracks_on_disc) > 1:
                return False
            ep_tracks = c_tracks_on_disc
            sum_ep_bytes = sum_c_bytes
        else:
            if len(c_tracks_on_disc) > 1:
                return False
            ep_tracks = b_tracks_on_disc
            sum_ep_bytes = sum_b_bytes

        if len(ep_tracks) < 2:
            return False
        max_ep_trk = max(ep_tracks)
        if ep_tracks != set(range(1, max_ep_trk + 1)):
            return False
        if playall_bytes >= 1_048_576 and sum_ep_bytes > 0:
            # Real lossless MakeMKV disc tracks: sum(episodes) covers ~95-102% of Play-All when complete, <=82% if a trailing track is missing
            if sum_ep_bytes < int(playall_bytes * 0.85):
                return False
            return True
        if expected_episode_count is not None and int(expected_episode_count) >= 2:
            if len(ep_tracks) < int(expected_episode_count):
                return False
        return True

    def safe_link_or_copy(self, src: Path, dst: Path):
        """Hardlinks file on same NTFS volume with copy fallback."""
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            try:
                dst.unlink()
            except OSError:
                pass
        try:
            os.link(src, dst)
        except (OSError, PermissionError):
            shutil.copy2(src, dst)

    def _save_staged_meta(self, target_dir: Path, item: StagedItem) -> Path:
        """Persists a StagedItem manifest to `<target_dir>/.staged_meta.json`."""
        target_dir.mkdir(parents=True, exist_ok=True)
        meta_file = target_dir / ".staged_meta.json"
        with open(meta_file, "w", encoding="utf-8") as f:
            json.dump(item.to_dict(), f, indent=2)
        return meta_file

    def load_staged_items(
        self,
        staging_root: Optional[Path] = None,
        check_library_index: bool = True,
    ) -> List[StagedItem]:
        """Scans staging directory for .staged_meta.json files and reconstructs StagedItem objects.

        Deduplicates by normalized `source_path` (preferring the newest `.staged_meta.json` mtime) and
        enforces a sanity guard so previously mis-verified items (e.g. SxxE00 with None episode_num,
        confidence < 0.80, or 'No candidates supplied in brief') are safely downgraded to Review Needed.
        """
        root = staging_root or self.config.staging_dir
        if not root.exists():
            return []

        meta_files = list(root.rglob(".staged_meta.json"))
        meta_files.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0.0, reverse=True)

        items: List[StagedItem] = []
        seen_sources: set[Tuple[str, str]] = set()
        for meta_file in meta_files:
            try:
                with open(meta_file, "r", encoding="utf-8") as f:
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
                    try:
                        self.library_index.check_staged_item(st_item)
                    except Exception:
                        pass
                items.append(st_item)
            except Exception as e:
                self.log(f"[Warning] Failed to load {meta_file}: {e}")
        return items

    def _resolve_staging_paths(
        self,
        match_result: MatchResult,
        staging_dir: Path,
        uid_suffix: str
    ) -> Tuple[str, str, Path, Path]:
        """Computes canonical_folder_path, canonical_stem, target_dir, and target_mkv with MAX_PATH protection.

        Budgets `canonical_folder_path` and `canonical_stem` against the promoted destination path (without
        temporary `[work-<uid>]` suffixes), and only shortens the temporary `.staging` on-disk filename if
        the staging path itself exceeds `self.config.max_path_limit`.
        """
        canonical_folder_path = match_result.standard_folder_path
        canonical_stem = match_result.standard_stem

        proc_dir = getattr(self.config, "processed_dir", None)
        budget_root = (
            proc_dir
            if (proc_dir is not None and len(str(proc_dir)) <= len(str(staging_dir)))
            else staging_dir
        )
        dest_dir = budget_root / canonical_folder_path
        dest_mkv = dest_dir / f"{canonical_stem}.mkv"

        safe_title = sanitize_filename(match_result.title) or "Unknown"
        safe_ed = sanitize_filename(match_result.edition_tag) if match_result.edition_tag else sanitize_filename(match_result.source_type)
        ed_folder = match_result.edition_folder_name
        edition_str = f" {{edition-{safe_ed}}}" if safe_ed else ""
        part_suffix = f" - pt{int(match_result.part_num)}" if (match_result.part_num is not None and int(match_result.part_num) >= 1) else ""

        if len(str(dest_mkv)) > self.config.max_path_limit:
            if match_result.extra_category:
                cat_folder = match_result._normalize_extra_folder(match_result.extra_category)
                root_cat = "Movies" if match_result.is_movie else "TV Shows"
                avail = max(20, self.config.max_path_limit - len(str(budget_root)) - 80)
                max_len = max(5, avail // 2)
                trimmed_title = safe_title[:max_len].strip(" ._-")
                extra_lbl = (sanitize_filename(match_result.episode_title) or trimmed_title)[:max_len].strip(" ._-")
                canonical_folder_path = f"{root_cat}\\{trimmed_title} ({match_result.year})\\{cat_folder}"
                canonical_stem = f"{extra_lbl} - {match_result.source_type} (Original){edition_str}{part_suffix}"
            elif not match_result.is_movie:
                s_val = match_result.season_num if match_result.season_num is not None else 0
                e_val = match_result.episode_num if match_result.episode_num is not None else 0
                if match_result.episode_end_num is not None and int(match_result.episode_end_num) > e_val:
                    e_code = f"E{e_val:02d}-E{int(match_result.episode_end_num):02d}"
                else:
                    e_code = f"E{e_val:02d}"
                s_str = f"S{s_val:02d}{e_code}"
                base_stem_no_ep = f"{safe_title} ({match_result.year}) - {s_str} - {match_result.source_type} (Original){edition_str}{part_suffix}"
                base_dest_no_ep = dest_dir / f"{base_stem_no_ep}.mkv"
                safe_ep_title = sanitize_filename(match_result.episode_title)
                avail_ep = self.config.max_path_limit - len(str(base_dest_no_ep)) - 3
                if safe_ep_title and avail_ep >= 6:
                    trimmed_ep = safe_ep_title[:avail_ep].strip(" ._-")
                    ep_part = f" - {trimmed_ep}" if trimmed_ep else ""
                    canonical_stem = f"{safe_title} ({match_result.year}) - {s_str}{ep_part} - {match_result.source_type} (Original){edition_str}{part_suffix}"
                else:
                    canonical_stem = base_stem_no_ep
                dest_mkv = dest_dir / f"{canonical_stem}.mkv"
                if len(str(dest_mkv)) > self.config.max_path_limit:
                    avail = max(15, self.config.max_path_limit - len(str(budget_root)) - 95 - len(ed_folder))
                    max_len = max(5, avail // 3)
                    trimmed_show = safe_title[:max_len].strip(" ._-")
                    canonical_folder_path = f"TV Shows\\{trimmed_show} ({match_result.year})\\Season {s_val:02d}\\{trimmed_show} ({match_result.year}) - {s_str}\\{ed_folder}"
                    canonical_stem = f"{trimmed_show} ({match_result.year}) - {s_str} - {match_result.source_type} (Original){edition_str}{part_suffix}"
            else:
                avail = max(20, self.config.max_path_limit - len(str(budget_root)) - 70 - len(ed_folder))
                max_len = max(5, avail // 2)
                trimmed_title = safe_title[:max_len].strip(" ._-")
                canonical_folder_path = f"Movies\\{trimmed_title} ({match_result.year})\\{ed_folder}"
                canonical_stem = f"{trimmed_title} ({match_result.year}) - {match_result.source_type} (Original){edition_str}{part_suffix}"

        rel_folder = f"{canonical_folder_path}{uid_suffix}"
        target_dir = staging_dir / rel_folder
        target_mkv = target_dir / f"{canonical_stem}.mkv"

        if len(str(target_mkv)) > self.config.max_path_limit:
            if not match_result.is_movie and not match_result.extra_category:
                s_val = match_result.season_num if match_result.season_num is not None else 0
                e_val = match_result.episode_num if match_result.episode_num is not None else 0
                if match_result.episode_end_num is not None and int(match_result.episode_end_num) > e_val:
                    e_code = f"E{e_val:02d}-E{int(match_result.episode_end_num):02d}"
                else:
                    e_code = f"E{e_val:02d}"
                s_str = f"S{s_val:02d}{e_code}"
                base_stem_no_ep = f"{safe_title} ({match_result.year}) - {s_str} - {match_result.source_type} (Original){edition_str}{part_suffix}"
                base_stg_no_ep = target_dir / f"{base_stem_no_ep}.mkv"
                safe_ep_title = sanitize_filename(match_result.episode_title)
                avail_stg_ep = self.config.max_path_limit - len(str(base_stg_no_ep)) - 3
                if safe_ep_title and avail_stg_ep >= 6:
                    trimmed_stg_ep = safe_ep_title[:avail_stg_ep].strip(" ._-")
                    ep_part = f" - {trimmed_stg_ep}" if trimmed_stg_ep else ""
                    disk_stem = f"{safe_title} ({match_result.year}) - {s_str}{ep_part} - {match_result.source_type} (Original){edition_str}{part_suffix}"
                else:
                    disk_stem = base_stem_no_ep
                target_mkv = target_dir / f"{disk_stem}.mkv"

            if len(str(target_mkv)) > self.config.max_path_limit:
                avail_stem = max(8, self.config.max_path_limit - len(str(target_dir)) - 5)
                disk_stem = canonical_stem[:avail_stem].strip(" ._-") or "staged"
                target_mkv = target_dir / f"{disk_stem}.mkv"

        return canonical_folder_path, canonical_stem, target_dir, target_mkv

    def restage_item(self, item: StagedItem, new_match: MatchResult) -> StagedItem:
        """Renames/moves staged directory and MKV when match result changes (e.g. via Antigravity)."""
        uid_suffix = f" [work-{item.working_uid}]" if item.working_uid else ""
        canonical_rel, canonical_stem, new_target_dir, new_target_mkv = self._resolve_staging_paths(
            new_match, self.config.staging_dir, uid_suffix
        )

        if item.staged_dir != new_target_dir:
            old_parent = item.staged_dir.parent
            new_target_dir.parent.mkdir(parents=True, exist_ok=True)
            if new_target_dir.exists():
                if item.staged_dir.exists():
                    for f in item.staged_dir.iterdir():
                        dst = new_target_dir / f.name
                        if dst.exists():
                            dst.unlink()
                        shutil.move(str(f), str(dst))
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

            # Prune empty old parent folders inside staging_dir (e.g. mis-staged show/season/episode/edition directory)
            try:
                staging_res = self.config.staging_dir.resolve()
                cur_p = old_parent
                for _ in range(4):
                    if not cur_p.exists() or cur_p.resolve() == staging_res or cur_p.parent == cur_p:
                        break
                    if any(cur_p.iterdir()):
                        break
                    cur_p.rmdir()
                    cur_p = cur_p.parent
            except OSError:
                pass
        elif item.staged_mkv != new_target_mkv:
            # Same folder (e.g. S01E01 -> S01E01), updated episode title or edition stem
            if item.staged_mkv.exists():
                if new_target_mkv.exists():
                    new_target_mkv.unlink()
                shutil.move(str(item.staged_mkv), str(new_target_mkv))
            item.staged_mkv = new_target_mkv

        # Purge any stale secondary_staged_dirs (e.g. false compilation splits or stale dual-staged folders)
        # when re-staging to a single Movie, single Episode, or Extra.
        if item.secondary_staged_dirs and not getattr(new_match, "is_compilation", False):
            try:
                staging_res = self.config.staging_dir.resolve()
            except OSError:
                staging_res = self.config.staging_dir
            for sec_d in list(item.secondary_staged_dirs):
                try:
                    sec_path = Path(sec_d)
                    if sec_path.exists() and sec_path.resolve() != item.staged_dir.resolve():
                        sec_parent = sec_path.parent
                        shutil.rmtree(sec_path, ignore_errors=True)
                        cur_p = sec_parent
                        for _ in range(4):
                            if not cur_p.exists() or cur_p.resolve() == staging_res or cur_p.parent == cur_p:
                                break
                            if any(cur_p.iterdir()):
                                break
                            cur_p.rmdir()
                            cur_p = cur_p.parent
                except OSError:
                    pass
            item.secondary_staged_dirs = []
            item.secondary_staged_mkv = None
            item.is_dual_staged = False

        item.match_result = new_match
        item.canonical_folder_path = canonical_rel
        item.canonical_stem = canonical_stem
        try:
            self.library_index.check_staged_item(item)
        except Exception:
            pass
        meta_file = item.staged_dir / ".staged_meta.json"
        if item.staged_dir.exists():
            with open(meta_file, "w", encoding="utf-8") as f:
                json.dump(item.to_dict(), f, indent=2)

        return item

    def refresh_candidates_for_item(self, item: StagedItem) -> Dict[str, Any]:
        """Re-discovers TMDB candidates and re-evaluates ProgressiveMatcher for an already-staged item.

        Enables self-healing during 'Consult AI' when an earlier scan had empty/poisoned candidates
        (e.g. due to a parent folder typo like 'Tales From The Crypts') without re-demuxing or re-OCR'ing.
        """
        from redroom.core.prober import MediaProbeResult

        mkv_path = item.source_path
        title_candidates, inferred_year = self.extract_title_candidates_from_path(mkv_path)
        clean_title = title_candidates[0] if title_candidates else mkv_path.stem
        inferred_ep_index = self.infer_disc_episode_index(mkv_path)

        s_match = (
            re.search(r"\bS(\d{1,2})(?:E\d+\b|\b)", mkv_path.name, re.IGNORECASE)
            or re.search(r"\bSeason\s*(\d{1,2})\b", str(mkv_path), re.IGNORECASE)
        )
        season_num = int(s_match.group(1)) if s_match else int(item.match_result.season_num or 1)

        if hasattr(self.tmdb, "search_tv_resilient"):
            tv_results = self.tmdb.search_tv_resilient(
                title_candidates,
                first_air_date_year=inferred_year,
                required_season=season_num if (s_match or not item.match_result.is_movie) else None,
            )
        else:
            tv_results = self.tmdb.search_tv(clean_title, first_air_date_year=inferred_year)

        if hasattr(self.tmdb, "search_movie_resilient"):
            movie_results = self.tmdb.search_movie_resilient(
                title_candidates,
                primary_release_year=inferred_year,
            )
        else:
            movie_results = self.tmdb.search_movie(clean_title, primary_release_year=inferred_year)

        for m in movie_results[:5]:
            if "runtime" not in m or not m.get("runtime"):
                details = self.tmdb.get_movie_details(m["id"])
                if details and "runtime" in details:
                    m["runtime"] = details.get("runtime", 0)

        edition_tag, disc_tag, source_hint = self.prober.extract_tags_from_name(mkv_path.name)
        sz_bytes = mkv_path.stat().st_size if mkv_path.exists() else 0
        probe = MediaProbeResult(
            path=mkv_path,
            filename=mkv_path.name,
            size_bytes=sz_bytes,
            duration_seconds=float(item.runtime_seconds or 0.0),
            edition_tag=edition_tag,
            disc_tag=disc_tag,
            source_hint=source_hint,
        )

        candidates: List[Dict[str, Any]] = []
        if tv_results:
            tv_show_0 = tv_results[0]
            clean_title = tv_show_0.get("name") or clean_title
            show_id_0 = tv_show_0["id"]
            show_year_0 = int(tv_show_0.get("first_air_date", "2000").split("-")[0]) if tv_show_0.get("first_air_date") else (inferred_year or 2000)
            ext_ids_0 = self.tmdb.get_tv_external_ids(show_id_0)
            tvdb_id_0 = ext_ids_0.get("tvdb_id")
            season_data_0 = self.tmdb.get_tv_season(show_id_0, season_num)
            if not season_data_0.get("episodes") and movie_results:
                season_data_0 = self.tmdb.get_tv_season(show_id_0, 0) or self.tmdb.get_tv_season(show_id_0, 1)
            resolved_season_0 = season_data_0.get("season_number", season_num)
            candidates = self._expand_multi_story_episodes(list(season_data_0.get("episodes", [])))
            for c in candidates:
                c["show_title"] = clean_title
                c["show_id"] = show_id_0
                c["tmdb_id"] = show_id_0
                c["tvdb_id"] = tvdb_id_0
                c["year"] = show_year_0
                if "season_number" not in c:
                    c["season_number"] = resolved_season_0

        avg_ep_runtime = 25.0 * 60.0
        if candidates:
            cand_runtimes = [c.get("runtime", 0) * 60.0 for c in candidates if c.get("runtime")]
            if cand_runtimes:
                avg_ep_runtime = sum(cand_runtimes) / len(cand_runtimes)

        is_unsplit_compilation = bool(tv_results and candidates) and (probe.duration_seconds >= (1.8 * avg_ep_runtime))
        est_ep_count = max(2, round(probe.duration_seconds / max(60.0, avg_ep_runtime))) if is_unsplit_compilation else 1

        t_res: Optional[MatchResult] = None
        m_res: Optional[MatchResult] = None
        if tv_results and candidates:
            tv_show_0 = tv_results[0]
            show_year_0 = int(tv_show_0.get("first_air_date", "2000").split("-")[0]) if tv_show_0.get("first_air_date") else (inferred_year or 2000)
            try:
                t_res = self.matcher.match_episode(
                    probe=probe,
                    dialogue_samples=item.dialogue_samples,
                    show_title=tv_show_0["name"],
                    year=show_year_0,
                    season_num=season_num,
                    candidates=candidates,
                    file_index=max(1, inferred_ep_index or 1),
                    inferred_ep_index=inferred_ep_index,
                )
            except TypeError:
                t_res = self.matcher.match_episode(
                    probe=probe,
                    dialogue_samples=item.dialogue_samples,
                    show_title=tv_show_0["name"],
                    year=show_year_0,
                    season_num=season_num,
                    candidates=candidates,
                )

        if movie_results and (s_match is None):
            try:
                m_res = self.matcher.match_movie(probe, item.dialogue_samples, movie_results, clean_title_hint=clean_title)
            except TypeError:
                m_res = self.matcher.match_movie(probe, item.dialogue_samples, movie_results)

        best_match: Optional[MatchResult]
        if m_res and t_res:
            best_match = m_res if m_res.confidence > t_res.confidence else t_res
        else:
            best_match = t_res or m_res

        return {
            "match_result": best_match,
            "candidates": (best_match.candidates_ranked if (best_match and best_match.candidates_ranked) else candidates),
            "clean_title": clean_title,
            "is_unsplit_compilation": is_unsplit_compilation,
            "estimated_episodes": est_ep_count,
        }

    @staticmethod
    def _pin_ai_candidate_suggestion(
        match_result: Optional[MatchResult],
        agy_response: Optional[Dict[str, Any]],
        fallback_candidates: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        """Pins any structured AI hypothesis (confidence >= 0.50) at index 0 of match_result.candidates_ranked
        and restores primary TV candidates when an AI TV identification overrides a Movie guess."""
        if match_result is None or not isinstance(agy_response, dict):
            return
        conf_val = round(float(agy_response.get("confidence", 0.0) or 0.0), 4)
        mc = agy_response.get("matched_candidate") if isinstance(agy_response.get("matched_candidate"), dict) else {}
        has_structured = bool(
            agy_response.get("title")
            or agy_response.get("episode_number") is not None
            or mc
        )
        if conf_val < 0.50 or not has_structured:
            return

        from redroom.core.antigravity_bridge import clean_ai_episode_title

        if "is_movie" in mc and mc["is_movie"] is not None:
            is_mov = bool(mc["is_movie"])
        elif agy_response.get("is_movie") is not None:
            is_mov = bool(agy_response["is_movie"])
        elif agy_response.get("episode_number") is not None or mc.get("episode_number") is not None:
            is_mov = False
        else:
            is_mov = bool(match_result.is_movie)

        show_t = str(
            mc.get("show_title")
            or agy_response.get("show_title")
            or ("" if is_mov else match_result.title)
            or ""
        ).strip()
        s_num = (
            mc.get("season_number")
            if mc.get("season_number") is not None
            else (
                agy_response.get("season_number")
                if agy_response.get("season_number") is not None
                else match_result.season_num
            )
        )
        e_num = (
            mc.get("episode_number")
            if mc.get("episode_number") is not None
            else agy_response.get("episode_number")
        )
        raw_t = str(agy_response.get("title") or mc.get("title") or mc.get("name") or "").strip()
        if not is_mov:
            ep_t = (
                clean_ai_episode_title(raw_t, show_t)
                or clean_ai_episode_title(str(mc.get("title") or mc.get("name") or ""), show_t)
                or raw_t
            )
            if not ep_t and s_num is not None and e_num is not None and fallback_candidates:
                for c_fb in fallback_candidates:
                    if (
                        isinstance(c_fb, dict)
                        and c_fb.get("season_number") == int(s_num)
                        and c_fb.get("episode_number") == int(e_num)
                    ):
                        ep_t = clean_ai_episode_title(
                            str(c_fb.get("title") or c_fb.get("name") or ""),
                            show_t,
                        )
                        if ep_t:
                            break
        else:
            ep_t = ""

        c_id = str(mc.get("id") or agy_response.get("matched_id") or "").strip()
        if c_id in ("", "Unknown", "NONE", "null", "None"):
            if not is_mov and s_num is not None and e_num is not None:
                c_id = f"S{int(s_num):02d}E{int(e_num):02d}"
            else:
                c_id = "AI_SUGGESTED"

        tier_lbl = str(agy_response.get("tier_label") or "Antigravity AI").strip()
        reasoning = str(agy_response.get("reasoning") or "").strip()
        ai_cand: Dict[str, Any] = {
            "id": c_id,
            "ai_recommended": True,
            "score": conf_val,
            "composite": conf_val,
            "is_movie": is_mov,
            "show_title": show_t if not is_mov else "",
            "title": (raw_t or match_result.title) if is_mov else (ep_t or raw_t),
            "name": (raw_t or match_result.title) if is_mov else (ep_t or raw_t),
            "episode_title": "" if is_mov else (ep_t or raw_t),
            "year": int(mc.get("year") or agy_response.get("year") or match_result.year or 2000),
            "season_number": int(s_num) if (not is_mov and s_num is not None) else None,
            "episode_number": int(e_num) if (not is_mov and e_num is not None) else None,
            "tmdb_id": mc.get("tmdb_id") or agy_response.get("tmdb_id") or match_result.tmdb_id,
            "tvdb_id": mc.get("tvdb_id") or agy_response.get("tvdb_id") or match_result.tvdb_id,
            "runtime": mc.get("runtime") or mc.get("expected_min"),
            "overview": f"AI ({tier_lbl}): {reasoning}"[:360] if reasoning else f"AI ({tier_lbl}) recommendation",
        }

        base_pool: List[Dict[str, Any]] = []
        if not is_mov and fallback_candidates and any(not bool(fc.get("is_movie")) for fc in fallback_candidates if isinstance(fc, dict)):
            # Ensure TV season candidates are present if match_result.candidates_ranked previously held Movie candidates
            for c_src in [*(fallback_candidates or []), *(match_result.candidates_ranked or [])]:
                if isinstance(c_src, dict) and not c_src.get("ai_recommended"):
                    base_pool.append(c_src)
        else:
            for c_src in (match_result.candidates_ranked or []):
                if isinstance(c_src, dict) and not c_src.get("ai_recommended"):
                    base_pool.append(c_src)

        deduped: List[Dict[str, Any]] = [ai_cand]
        seen_keys: set[Tuple[Any, Any, str]] = {
            (
                ai_cand.get("season_number"),
                ai_cand.get("episode_number"),
                str(ai_cand.get("title") or "").strip().lower(),
            )
        }
        for c_item in base_pool:
            k_item = (
                c_item.get("season_number"),
                c_item.get("episode_number"),
                str(c_item.get("title") or c_item.get("name") or "").strip().lower(),
            )
            if k_item in seen_keys:
                continue
            seen_keys.add(k_item)
            deduped.append(c_item)
        match_result.candidates_ranked = deduped[:30]
        if match_result.confidence_breakdown and reasoning and not match_result.confidence_breakdown.escalation_reasoning:
            match_result.confidence_breakdown.escalation_reasoning = reasoning

    def process_file(
        self,
        mkv_path: Path,
        staging_root: Optional[Path] = None,
        file_index: int = 1,
        auto_escalate: bool = True,
        progress_callback: Optional[Callable[[str, float], None]] = None,
        covered_episodes: Optional[set[Tuple[int, int]]] = None,
    ) -> Optional[StagedItem]:
        """Executes full local processing, progressive matching, and hardlink staging."""
        staging_dir = staging_root or self.config.staging_dir
        staging_dir.mkdir(parents=True, exist_ok=True)

        def _report(stage_desc: str, pct: float):
            self.log(f"  -> {stage_desc}")
            if progress_callback and callable(progress_callback):
                progress_callback(stage_desc, pct)

        def _check_cancelled() -> bool:
            if self.cancel_requested or getattr(self.config, "abort_subprocesses", False):
                self.log(f"[Cancel] Processing aborted by user request: {mkv_path.name}")
                return True
            return False

        if _check_cancelled():
            return None

        # 1. Probe container and check file lock
        if self.prober.is_file_locked(mkv_path):
            self.log(f"[Skip] File is actively locked by another process: {mkv_path.name}")
            return None

        _report("[1/5] Probing Container Streams", 10.0)
        probe = self.prober.probe(mkv_path)
        scratch = self.config.scratch_dir
        scratch.mkdir(parents=True, exist_ok=True)
        working_uid = self.compute_working_uid(mkv_path)
        _report(f"[1/5] Container Analysis: {len(probe.subtitle_tracks)} subs, {len(probe.audio_tracks)} audio, {len(probe.chapters)} ch", 15.0)

        if _check_cancelled():
            return None

        # Pre-query TMDB metadata & check Stage 1.5 Fast-Path (Name + Vague Runtime) before demuxing
        title_candidates, inferred_year = self.extract_title_candidates_from_path(mkv_path)
        clean_title = title_candidates[0] if title_candidates else mkv_path.stem
        inferred_ep_index = self.infer_disc_episode_index(mkv_path)
        s_match = (
            re.search(rf"\bS({_SEASON_TOK_PAT})(?:E\d+\b|\b)", mkv_path.name, re.IGNORECASE)
            or _TVDB_SEASON_DIR_RE.search(str(mkv_path))
        )
        season_num = int(s_match.group(1)) if s_match else 1

        if hasattr(self.tmdb, "search_tv_resilient"):
            tv_results = self.tmdb.search_tv_resilient(
                title_candidates,
                first_air_date_year=inferred_year,
                required_season=season_num if s_match else None,
            )
        else:
            tv_results = self.tmdb.search_tv(clean_title, first_air_date_year=inferred_year)

        if hasattr(self.tmdb, "search_movie_resilient"):
            movie_results = self.tmdb.search_movie_resilient(
                title_candidates,
                primary_release_year=inferred_year,
            )
        else:
            movie_results = self.tmdb.search_movie(clean_title, primary_release_year=inferred_year)

        # If a secondary title hint resolved the actual show (e.g. filename 'TALES FROM THE CRYPT' vs folder typo 'Tales From The Crypts'), adopt it
        if tv_results and len(title_candidates) > 1 and tv_results[0].get("name"):
            clean_title = tv_results[0]["name"]

        # Enrich top 5 movie results with full details (for runtime)
        for m in movie_results[:5]:
            if "runtime" not in m or not m.get("runtime"):
                details = self.tmdb.get_movie_details(m["id"])
                if details and "runtime" in details:
                    m["runtime"] = details.get("runtime", 0)

        candidates = []
        if tv_results:
            tv_show_0 = tv_results[0]
            show_id_0 = tv_show_0["id"]
            show_name_0 = tv_show_0["name"]
            show_year_0 = int(tv_show_0.get("first_air_date", "2000").split("-")[0]) if tv_show_0.get("first_air_date") else (inferred_year or 2000)
            ext_ids_0 = self.tmdb.get_tv_external_ids(show_id_0)
            tvdb_id_0 = ext_ids_0.get("tvdb_id")
            season_data_0 = self.tmdb.get_tv_season(show_id_0, season_num)
            if not season_data_0.get("episodes") and movie_results:
                season_data_0 = self.tmdb.get_tv_season(show_id_0, 0) or self.tmdb.get_tv_season(show_id_0, 1)
            resolved_season_0 = season_data_0.get("season_number", season_num)
            ordering_src = str(getattr(self.config, "tv_episode_ordering_source", "tvdb_aired") or "tvdb_aired")
            candidates = align_candidates_to_tvdb_aired(
                list(season_data_0.get("episodes", [])),
                show_title=show_name_0,
                season_num=resolved_season_0,
                tmdb_id=show_id_0,
                tvdb_id=tvdb_id_0,
                ordering_source=ordering_src,
            )
            for c in candidates:
                c["show_title"] = show_name_0
                c["show_id"] = show_id_0
                c["tmdb_id"] = show_id_0
                c["tvdb_id"] = tvdb_id_0
                c["year"] = show_year_0
                if "season_number" not in c:
                    c["season_number"] = resolved_season_0

        avg_ep_runtime = 25.0 * 60.0
        if candidates:
            cand_runtimes = [c.get("runtime", 0) * 60.0 for c in candidates if c.get("runtime")]
            if cand_runtimes:
                avg_ep_runtime = sum(cand_runtimes) / len(cand_runtimes)
        is_compilation = bool(tv_results) and (probe.duration_seconds >= (1.8 * avg_ep_runtime))
        est_eps_skip = max(2, round(probe.duration_seconds / max(60.0, avg_ep_runtime))) if is_compilation else 2
        redundant_playall = (
            is_compilation
            and self.has_individual_disc_episode_siblings(
                mkv_path,
                expected_episode_count=est_eps_skip,
            )
        )
        if redundant_playall:
            _report(
                f"[1.5/5] ⏭️ Redundant Play-All Compilation detected (~{est_eps_skip} eps — C1..Cn siblings already present on disc); skipping OCR & splitting",
                50.0,
            )

        fast_match_result: Optional[MatchResult] = None
        if not getattr(self.config, "deep_scan", False):
            # Try Fast-Path TV Episode if explicit SxxExx or episode title in filename (and not a multi-ep compilation)
            if tv_results and candidates and not is_compilation and hasattr(self.matcher, "try_fast_match_episode"):
                fast_match_result = self.matcher.try_fast_match_episode(
                    probe=probe,
                    show_title=tv_results[0]["name"],
                    year=int(tv_results[0].get("first_air_date", "2000").split("-")[0]) if tv_results[0].get("first_air_date") else (inferred_year or 2000),
                    season_num=season_num,
                    candidates=candidates
                )
            # Try Fast-Path Movie if no explicit TV season tag in path and movie candidates exist
            if fast_match_result is None and movie_results and s_match is None and hasattr(self.matcher, "try_fast_match_movie"):
                fast_match_result = self.matcher.try_fast_match_movie(
                    probe=probe,
                    candidate_movies=movie_results,
                    clean_title_hint=clean_title,
                    inferred_year=inferred_year
                )
            if fast_match_result is not None:
                _report(
                    f"[1.5/5] ⚡ Fast-Matched via Name + Runtime: {fast_match_result.title} ({fast_match_result.year}) "
                    f"[{int(fast_match_result.confidence * 100)}%] — skipping pre-match demuxing",
                    50.0
                )

        # 2. Extract or Transcribe Subtitles (skipped for matching when Fast-Path succeeded!)
        dialogue_samples = {"opening": "", "middle": "", "climax": "", "all": ""}
        safe_stem = sanitize_filename(mkv_path.stem) or "rip"
        scope = f"p{os.getpid()}_t{threading.get_ident() % 10000}"
        temp_master_srt = scratch / f"{safe_stem}_{working_uid}_{scope}_Master.srt"
        register_active_scratch(temp_master_srt)
        active_lock_file: Optional[Path] = None
        failed_sub_tracks: List[str] = []
        failed_sub_track_ids: set[int] = set()
        preextracted_tracks: Dict[int, Path] = {}
        asr_fallback_used = False

        try:
            if fast_match_result is None and not redundant_playall:
                _report("[2/5] Initializing Subtitle & Dialogue Pipeline", 20.0)
                if probe.has_embedded_subtitles:
                    primary_audio_lang = probe.audio_tracks[0].language if probe.audio_tracks else None
                    role_map = self.sub_mgr.classify_subtitle_tracks(
                        probe.subtitle_tracks,
                        primary_audio_lang=primary_audio_lang
                    )
                    _report(f"[2/5] Classified {len(role_map)} subtitle track(s): {', '.join(role_map.keys())}", 25.0)
                    # Prioritize dialogue extraction: Master.srt -> Regular.srt -> Auto.srt -> Translation.srt
                    candidate_dialogue_roles = [
                        r for r in ("Master.srt", "Regular.srt", "Auto.srt", "Translation.srt")
                        if r in role_map
                    ]

                    for attempt_idx, cand_role in enumerate(candidate_dialogue_roles):
                        cand_trk = role_map[cand_role]
                        if cand_trk.id in failed_sub_track_ids:
                            continue
                        pct_start = 30.0 if attempt_idx == 0 else 36.0
                        pct_mid = 35.0 if attempt_idx == 0 else 38.0
                        prefix_lbl = "Extracting" if attempt_idx == 0 else "Attempting fallback"
                        _report(f"[Step 2/5 • ID Dialogue] {prefix_lbl} {cand_role} track #{cand_trk.id} ({cand_trk.codec})", pct_start)
                        safe_unlink(temp_master_srt)

                        step2_prefix = f"[Step 2/5 • ID Dialogue ({cand_role})]"

                        def _step2_progress_cb(sub_msg: str, sub_pct: float, _pfx: str = step2_prefix):
                            if progress_callback and callable(progress_callback):
                                if sub_msg.startswith("[Step "):
                                    progress_callback(sub_msg, sub_pct)
                                else:
                                    progress_callback(f"{_pfx} {sub_msg}", sub_pct)

                        if self.sub_mgr.extract_track_to_srt(
                            mkv_path, cand_trk, temp_master_srt, progress_callback=_step2_progress_cb, current_pct=pct_mid
                        ):
                            dialogue_samples = self.sub_mgr.extract_dialogue_samples(temp_master_srt)
                        if _check_cancelled():
                            return None
                        if any(bool(v and v.strip()) for v in dialogue_samples.values()):
                            if temp_master_srt.exists() and temp_master_srt.stat().st_size > 0:
                                preextracted_tracks[cand_trk.id] = temp_master_srt
                            _report(f"[2/5] {cand_role} ready: {temp_master_srt.name}", 45.0)
                            _report("[2/5] Dialogue samples extracted for progressive matching", 50.0)
                            break
                        fail_desc = f"{cand_role} (track #{cand_trk.id}, {cand_trk.codec})"
                        failed_sub_tracks.append(fail_desc)
                        failed_sub_track_ids.add(cand_trk.id)
                        if attempt_idx < len(candidate_dialogue_roles) - 1:
                            self.log(
                                f"  ⚠️ [Subtitle Warning] Failed to extract dialogue from {fail_desc}. "
                                f"Checking fallback tracks..."
                            )
                        else:
                            self.log(f"  ⚠️ [Subtitle Warning] {fail_desc} failed to produce dialogue.")

                has_dialogue = any(bool(v and v.strip()) for v in dialogue_samples.values())
                if not has_dialogue and getattr(self.config, "enable_asr_fallback", True):
                    if probe.has_embedded_subtitles:
                        asr_fallback_used = True
                        self.log(
                            f"  ⚠️ [Subtitle Warning] Embedded subtitle extraction failed for '{mkv_path.name}'; "
                            f"falling back to local faster-whisper ASR. You may manually extract or replace subtitles if desired."
                        )
                        _report("[2/5] Embedded subtitle OCR failed; initiating On-Device ASR fallback", 20.0)
                    else:
                        _report("[2/5] No embedded subtitles; initiating local On-Device ASR", 20.0)

                    asr_callback = (
                        (lambda msg, pct: progress_callback(f"[2/5] {msg}", 20.0 + (pct / 100.0) * 28.0))
                        if (progress_callback and callable(progress_callback)) else None
                    )
                    try:
                        if self.config.asr_full_transcribe_max_seconds is None:
                            # Single-pass full transcription: writes temp_master_srt and derives dialogue windows in 1 pass
                            _report("[2/5] Transcribing audio rip with faster-whisper (single-pass)", 25.0)
                            transcribed = self.asr.transcribe_rip_to_srt(
                                mkv_path,
                                temp_master_srt,
                                duration_limit_seconds=None,
                                progress_callback=asr_callback
                            )
                            if transcribed and temp_master_srt.exists():
                                dialogue_samples = self.sub_mgr.extract_dialogue_samples(temp_master_srt)
                            if not any(bool(v and v.strip()) for v in dialogue_samples.values()):
                                dialogue_samples = self.asr.extract_multi_window_asr(
                                    mkv_path,
                                    probe.duration_seconds,
                                    progress_callback=asr_callback
                                )
                        else:
                            # Capped duration mode: sample 3 windows first, then transcribe up to configured max seconds
                            dialogue_samples = self.asr.extract_multi_window_asr(
                                mkv_path,
                                probe.duration_seconds,
                                progress_callback=asr_callback
                            )
                            if any(bool(v and v.strip()) for v in dialogue_samples.values()):
                                _report("[2/5] Transcribing audio rip with faster-whisper", 40.0)
                                transcribe_callback = (
                                    (lambda msg, pct: progress_callback(f"[2/5] {msg}", 40.0 + (pct / 100.0) * 10.0))
                                    if (progress_callback and callable(progress_callback)) else None
                                )
                                self.asr.transcribe_rip_to_srt(
                                    mkv_path,
                                    temp_master_srt,
                                    duration_limit_seconds=self.config.asr_full_transcribe_max_seconds,
                                    progress_callback=transcribe_callback
                                )
                    except Exception as e:
                        self.log(f"  [Warning] Local ASR unavailable or failed for '{mkv_path.name}': {e}")

                    _report("[2/5] ASR Dialogue extraction complete", 50.0)
                elif not has_dialogue:
                    self.log(f"  [ASR] Whisper ASR fallback is disabled; proceeding with metadata/runtime matching.")

            if _check_cancelled():
                return None

            # 3. TMDB Query & Matching
            match_result = fast_match_result
            m_res = fast_match_result if (fast_match_result and fast_match_result.is_movie) else None
            t_res = fast_match_result if (fast_match_result and not fast_match_result.is_movie) else None

            def _call_match_movie():
                try:
                    return self.matcher.match_movie(probe, dialogue_samples, movie_results, clean_title_hint=clean_title)
                except TypeError:
                    return self.matcher.match_movie(probe, dialogue_samples, movie_results)

            def _call_match_episode(s_name: str, s_year: int, s_num: int, cands: List[Dict[str, Any]]):
                try:
                    return self.matcher.match_episode(
                        probe=probe,
                        dialogue_samples=dialogue_samples,
                        show_title=s_name,
                        year=s_year,
                        season_num=s_num,
                        candidates=cands,
                        file_index=file_index,
                        inferred_ep_index=inferred_ep_index,
                    )
                except TypeError:
                    return self.matcher.match_episode(
                        probe=probe,
                        dialogue_samples=dialogue_samples,
                        show_title=s_name,
                        year=s_year,
                        season_num=s_num,
                        candidates=cands,
                        file_index=file_index,
                    )

            if redundant_playall and tv_results:
                tv_show_pa = tv_results[0]
                show_name_pa = tv_show_pa["name"]
                show_year_pa = (
                    int(tv_show_pa.get("first_air_date", "2000").split("-")[0])
                    if tv_show_pa.get("first_air_date")
                    else (inferred_year or 2000)
                )
                est_eps_pa = max(2, round(probe.duration_seconds / max(60.0, avg_ep_runtime)))
                match_result = MatchResult(
                    matched=False,
                    confidence=0.35,
                    is_verified=False,
                    requires_escalation=True,
                    is_movie=False,
                    title=show_name_pa,
                    year=show_year_pa,
                    season_num=season_num,
                    episode_num=0,
                    episode_title="Play-All Compilation",
                    tmdb_id=tv_show_pa.get("id"),
                    source_type=probe.source_hint or "DVD",
                    edition_tag=probe.edition_tag,
                    method=(
                        f"Redundant Play-All Compilation (all {est_eps_pa} episodes already covered by standalone files; safe to Remove)"
                    ),
                    candidates_ranked=candidates[:30],
                    confidence_breakdown=ConfidenceBreakdown(
                        final_score=0.35,
                        verdict="HOLD_REDUNDANT_PLAYALL",
                        escalation_reasoning="Individual C1..Cn episode tracks already exist for this disc in the source folder.",
                    ),
                )

            if match_result is None:
                _report(f"[3/5] Progressive Dialogue Matching: evaluating '{clean_title}'", 55.0)
                if tv_results and not movie_results:
                    tv_show = tv_results[0]
                    show_name = tv_show["name"]
                    show_year = int(tv_show.get("first_air_date", "2000").split("-")[0]) if tv_show.get("first_air_date") else (inferred_year or 2000)
                    match_result = _call_match_episode(show_name, show_year, season_num, candidates)
                    t_res = match_result

                elif movie_results and not tv_results:
                    match_result = _call_match_movie()
                    m_res = match_result

                else:
                    # Candidate could be both Movie and TV Show; only evaluate Movie if no explicit TV season tag was in the filename/folder
                    m_res = _call_match_movie() if (movie_results and (s_match is None or not tv_results)) else None
                    if tv_results:
                        tv_show = tv_results[0]
                        show_name = tv_show["name"]
                        show_year = int(tv_show.get("first_air_date", "2000").split("-")[0]) if tv_show.get("first_air_date") else (inferred_year or 2000)
                        resolved_season_num = candidates[0].get("season_number", season_num) if candidates else season_num
                        t_res = _call_match_episode(show_name, show_year, resolved_season_num, candidates)

                    if m_res and t_res:
                        match_result = m_res if m_res.confidence >= t_res.confidence else t_res
                    else:
                        match_result = m_res or t_res

            # Step 3 Zero-Token Cross-Season Fallback:
            # If no explicit season was matched in the path/filename and confidence remains below threshold,
            # inspect other seasons of the TV show using disk-cached TMDB data before escalating.
            if (
                not redundant_playall
                and s_match is None
                and tv_results
                and (not match_result or match_result.confidence < self.config.confidence_threshold)
            ):
                tv_show = tv_results[0]
                show_id = tv_show["id"]
                ext_ids = self.tmdb.get_tv_external_ids(show_id)
                tvdb_id = ext_ids.get("tvdb_id")
                show_details = self.tmdb.get_tv_details(show_id)
                for s_entry in show_details.get("seasons", []):
                    s_no = s_entry.get("season_number")
                    if s_no is None or s_no == season_num:
                        continue
                    cand_s = self._expand_multi_story_episodes(self.tmdb.get_tv_season(show_id, s_no).get("episodes", []))
                    if not cand_s:
                        continue
                    for c in cand_s:
                        c["show_title"] = tv_show["name"]
                        c["show_id"] = show_id
                        c["tmdb_id"] = show_id
                        c["tvdb_id"] = tvdb_id
                        c["year"] = int(tv_show.get("first_air_date", "2000").split("-")[0]) if tv_show.get("first_air_date") else (inferred_year or 2000)
                        if "season_number" not in c:
                            c["season_number"] = s_no

                    alt_res = self.matcher.match_episode(
                        probe=probe,
                        dialogue_samples=dialogue_samples,
                        show_title=tv_show["name"],
                        year=int(tv_show.get("first_air_date", "2000").split("-")[0]) if tv_show.get("first_air_date") else (inferred_year or 2000),
                        season_num=s_no,
                        candidates=cand_s,
                        file_index=file_index
                    )
                    curr_conf = t_res.confidence if t_res else (match_result.confidence if match_result else 0.0)
                    if alt_res.confidence > curr_conf:
                        t_res = alt_res
                        candidates = cand_s
                        season_num = s_no
                        if m_res and t_res:
                            match_result = m_res if m_res.confidence >= t_res.confidence else t_res
                        else:
                            match_result = t_res
                        if match_result.confidence >= self.config.confidence_threshold:
                            break

            # Step 3b Multi-Show Local Fallback (for franchise compilations like Scooby-Doo with mixed shows):
            if (
                not redundant_playall
                and tv_results
                and len(tv_results) > 1
                and (not match_result or match_result.confidence < self.config.confidence_threshold)
            ):
                for alt_show in tv_results[1:4]:
                    alt_show_id = alt_show["id"]
                    alt_show_name = alt_show["name"]
                    alt_year = int(alt_show.get("first_air_date", "2000").split("-")[0]) if alt_show.get("first_air_date") else (inferred_year or 2000)
                    alt_ext = self.tmdb.get_tv_external_ids(alt_show_id)
                    alt_tvdb = alt_ext.get("tvdb_id")

                    alt_season_data = self.tmdb.get_tv_season(alt_show_id, season_num)
                    if not alt_season_data.get("episodes") and season_num != 1:
                        alt_season_data = self.tmdb.get_tv_season(alt_show_id, 1)

                    alt_cands = self._expand_multi_story_episodes(alt_season_data.get("episodes", []))
                    if alt_cands:
                        for c in alt_cands:
                            c["show_title"] = alt_show_name
                            c["show_id"] = alt_show_id
                            c["tmdb_id"] = alt_show_id
                            c["tvdb_id"] = alt_tvdb
                            c["year"] = alt_year
                            if "season_number" not in c:
                                c["season_number"] = alt_season_data.get("season_number", 1)

                        alt_res = self.matcher.match_episode(
                            probe=probe,
                            dialogue_samples=dialogue_samples,
                            show_title=alt_show_name,
                            year=alt_year,
                            season_num=alt_season_data.get("season_number", 1),
                            candidates=alt_cands,
                            file_index=file_index
                        )
                        curr_conf = match_result.confidence if match_result else 0.0
                        if alt_res.confidence > curr_conf:
                            match_result = alt_res
                            candidates = alt_cands
                            if match_result.confidence >= self.config.confidence_threshold:
                                break
                        elif match_result:
                            for r_cand in alt_res.candidates_ranked[:3]:
                                if not any(k.get("id") == r_cand.get("id") for k in match_result.candidates_ranked):
                                    match_result.candidates_ranked.append(r_cand)

            # 4. Check Escalation Threshold (< threshold) & Re-bind on Antigravity Response
            brief = None
            if not match_result or match_result.confidence < self.config.confidence_threshold:
                if match_result:
                    match_result.requires_escalation = True
                    merged_brief_cands: List[Dict[str, Any]] = []
                    seen_brief_keys: set[Tuple[Any, Any, Any, str]] = set()
                    for bc in [*(match_result.candidates_ranked or []), *(candidates or [])]:
                        if not isinstance(bc, dict):
                            continue
                        b_key = (
                            bc.get("id"),
                            bc.get("season_number"),
                            bc.get("episode_number"),
                            str(bc.get("title") or bc.get("name") or "").strip().lower(),
                        )
                        if b_key not in seen_brief_keys:
                            seen_brief_keys.add(b_key)
                            merged_brief_cands.append(bc)
                    if merged_brief_cands:
                        brief = self.antigravity.build_micro_prompt(
                            show_or_movie_hint=clean_title,
                            filename=mkv_path.name,
                            runtime_seconds=probe.duration_seconds,
                            dialogue_samples=dialogue_samples,
                            candidates=merged_brief_cands,
                            disc_tag=probe.disc_tag
                        )
                ai_mode = str(getattr(self.config, "ai_escalation_mode", "tiered") or "tiered").strip().lower()
                should_auto_escalate = (
                    auto_escalate
                    and not redundant_playall
                    and ai_mode not in ("manual", "off", "none", "disabled")
                    and match_result is not None
                    and brief is not None
                    and not (is_compilation and getattr(self.config, "enable_auto_split", True))
                )
                if should_auto_escalate:
                    if ai_mode == "micro":
                        mode_tag = "Micro-Brief"
                    elif ai_mode == "tier4" or (ai_mode == "tiered" and getattr(self.config, "enable_tier4_auto", False)):
                        mode_tag = "Tiered AI 1->4 Uncapped"
                    else:
                        mode_tag = "Tiered AI"
                    _report(f"[3/5] Escalating to Antigravity ({mode_tag}) for disambiguation", 60.0)
                    srt_list = [temp_master_srt] if (temp_master_srt.exists() and temp_master_srt.stat().st_size > 0) else []
                    try:
                        agy_response = self.antigravity.consult(
                            brief,
                            progress_callback=progress_callback,
                            current_pct=60.0,
                            escalation_mode=ai_mode,
                            target_confidence=self.config.confidence_threshold,
                            source_path=mkv_path,
                            transcript_paths=srt_list,
                            tmdb_client=self.tmdb,
                        )
                    except TypeError:
                        try:
                            agy_response = self.antigravity.consult(
                                brief,
                                progress_callback=progress_callback,
                                current_pct=60.0,
                            )
                        except TypeError:
                            agy_response = self.antigravity.consult(brief)

                    self._pin_ai_candidate_suggestion(match_result, agy_response, candidates)
                    matched_id = str(agy_response.get("matched_id", "") or "").strip() if isinstance(agy_response, dict) else ""
                    if (
                        isinstance(agy_response, dict)
                        and float(agy_response.get("confidence", 0) or 0.0) >= self.config.confidence_threshold
                        and (
                            self.antigravity._is_valid_topology_resolution(agy_response, self.config.confidence_threshold)
                            or matched_id not in ("", "Unknown", "NONE", "null", "None")
                            or isinstance(agy_response.get("matched_candidate"), dict)
                            or agy_response.get("episode_number") is not None
                        )
                    ):
                        from redroom.core.antigravity_bridge import clean_ai_episode_title

                        # Re-bind matched candidate details (including Tier 2/3 dynamically discovered TMDB candidates)
                        resp_s_num = agy_response.get("season_number")
                        resp_e_num = agy_response.get("episode_number")
                        resp_clean_t = clean_ai_episode_title(
                            str(agy_response.get("title") or ""),
                            str(agy_response.get("show_title") or match_result.title or ""),
                        ).lower()

                        cand_pool = [
                            c
                            for c in [*match_result.candidates_ranked, *(candidates or [])]
                            if isinstance(c, dict) and not c.get("ai_recommended")
                        ]
                        selected_cand = None

                        # Pass 1: Explicit episode title match takes precedence over potentially stale matched_id
                        if resp_clean_t and len(resp_clean_t) >= 4:
                            for c in cand_pool:
                                c_clean_t = clean_ai_episode_title(
                                    str(c.get("title") or c.get("name") or ""),
                                    str(c.get("show_title") or match_result.title or ""),
                                ).lower()
                                if c_clean_t and (
                                    c_clean_t == resp_clean_t
                                    or resp_clean_t in [seg.strip() for seg in re.split(r"[/;]", c_clean_t) if seg.strip()]
                                ):
                                    selected_cand = c
                                    break

                        # Pass 1b: Multi-story / TheTVDB sub-story title binding
                        if selected_cand is None:
                            selected_cand = bind_ai_story_candidate(
                                agy_response,
                                cand_pool,
                                show_title=str(agy_response.get("show_title") or match_result.title or ""),
                            )

                        # Pass 2: Pre-bound matched_candidate if no conflicting title override
                        if selected_cand is None and isinstance(agy_response.get("matched_candidate"), dict):
                            selected_cand = agy_response.get("matched_candidate")

                        # Pass 3: Explicit (season_number, episode_number) or matched_id fallback
                        if selected_cand is None:
                            for c in cand_pool:
                                c_s = c.get("season_number")
                                c_e = c.get("episode_number")
                                s_code = f"S{(int(c_s) if c_s is not None else 0):02d}E{(int(c_e) if c_e is not None else 0):02d}"
                                c_id = str(c.get("id") or s_code)
                                if (
                                    (
                                        resp_e_num is not None
                                        and c_e is not None
                                        and int(c_e) == int(resp_e_num)
                                        and (resp_s_num is None or c_s is None or int(c_s) == int(resp_s_num))
                                    )
                                    or (
                                        matched_id not in ("", "Unknown", "NONE", "null", "None")
                                        and (
                                            c_id == matched_id
                                            or s_code.upper() == matched_id.upper()
                                            or str(c_e) == matched_id
                                        )
                                    )
                                ):
                                    selected_cand = c
                                    break

                        res_type = str(agy_response.get("resolution_type") or "").strip().lower()
                        is_extra_res = (
                            matched_id.upper().startswith("EXTRA:")
                            or res_type.startswith("extra")
                            or bool(agy_response.get("extra_category"))
                        )
                        if is_extra_res:
                            if agy_response.get("is_movie") is not None:
                                match_result.is_movie = bool(agy_response["is_movie"])
                            parent_title = str(
                                agy_response.get("show_title")
                                or (selected_cand.get("show_title") if selected_cand else "")
                                or (selected_cand.get("title") if selected_cand and match_result.is_movie else "")
                                or match_result.title
                                or ""
                            ).strip()
                            if parent_title:
                                match_result.title = parent_title
                            if agy_response.get("year"):
                                match_result.year = int(agy_response["year"])
                            elif selected_cand and selected_cand.get("year"):
                                match_result.year = int(selected_cand["year"])
                            extra_lbl = clean_ai_episode_title(
                                str(agy_response.get("title") or mkv_path.stem),
                                str(match_result.title or ""),
                            ) or sanitize_filename(mkv_path.stem)
                            match_result.extra_category = "Extras"
                            match_result.episode_title = extra_lbl
                            match_result.season_num = None
                            match_result.episode_num = None
                            match_result.episode_end_num = None
                            match_result.is_compilation = False
                            if agy_response.get("tmdb_id"):
                                match_result.tmdb_id = agy_response["tmdb_id"]
                            elif selected_cand and selected_cand.get("tmdb_id"):
                                match_result.tmdb_id = selected_cand.get("tmdb_id")
                            tier_lbl = agy_response.get("tier_label") or "Antigravity Micro-Brief"
                            tok_cnt = int(agy_response.get("tokens_used", 0) or 0)
                            tok_str = f" [{tok_cnt} tok]" if tok_cnt > 0 else ""
                            match_result.confidence = agy_response["confidence"]
                            match_result.is_verified = True
                            match_result.method = f"{tier_lbl}{tok_str} ({agy_response.get('reasoning', '')[:60]}...)"
                            match_result.requires_escalation = False
                            if match_result.confidence_breakdown:
                                match_result.confidence_breakdown.final_score = match_result.confidence
                                match_result.confidence_breakdown.verdict = "AUTO_MATCH"
                                match_result.confidence_breakdown.escalation_reasoning = agy_response.get("reasoning", "")
                            self._pin_ai_candidate_suggestion(match_result, agy_response, candidates)
                        elif selected_cand:
                            if "is_movie" in selected_cand and selected_cand["is_movie"] is not None:
                                match_result.is_movie = bool(selected_cand["is_movie"])
                            elif agy_response.get("is_movie") is not None:
                                match_result.is_movie = bool(agy_response["is_movie"])
                            elif selected_cand.get("episode_number") is not None or agy_response.get("episode_number") is not None:
                                match_result.is_movie = False

                            if not match_result.is_movie:
                                if "show_title" in selected_cand and selected_cand["show_title"]:
                                    match_result.title = selected_cand["show_title"]
                                elif agy_response.get("show_title"):
                                    match_result.title = agy_response["show_title"]
                                if "year" in selected_cand and selected_cand["year"]:
                                    match_result.year = selected_cand["year"]
                                if "season_number" in selected_cand and selected_cand["season_number"] is not None:
                                    match_result.season_num = selected_cand["season_number"]
                                elif agy_response.get("season_number") is not None:
                                    match_result.season_num = agy_response["season_number"]
                                if "episode_number" in selected_cand and selected_cand["episode_number"] is not None:
                                    match_result.episode_num = selected_cand["episode_number"]
                                elif agy_response.get("episode_number") is not None:
                                    match_result.episode_num = agy_response["episode_number"]

                                best_ep = int(match_result.episode_num or 0)
                                ep_hint = clean_ai_episode_title(
                                    str(agy_response.get("title") or ""),
                                    str(match_result.title or ""),
                                )
                                best_ep_title = clean_ai_episode_title(
                                    str(selected_cand.get("title") or selected_cand.get("name") or ""),
                                    str(match_result.title or ""),
                                )
                                if not best_ep_title and match_result.season_num is not None and best_ep > 0:
                                    for c_fb in candidates:
                                        if (
                                            c_fb.get("season_number") == match_result.season_num
                                            and c_fb.get("episode_number") == best_ep
                                        ):
                                            best_ep_title = clean_ai_episode_title(
                                                str(c_fb.get("title") or c_fb.get("name") or ""),
                                                str(match_result.title or ""),
                                            )
                                            if best_ep_title:
                                                break
                                if (
                                    best_ep_title
                                    and ep_hint
                                    and ("/" in best_ep_title or ";" in best_ep_title)
                                    and ep_hint.lower() in [seg.strip().lower() for seg in re.split(r"[/;]", best_ep_title) if seg.strip()]
                                ):
                                    best_ep_title = ep_hint
                                cleaned_ep_t = (best_ep_title or ep_hint) if best_ep > 0 else (ep_hint or best_ep_title)
                                if cleaned_ep_t:
                                    match_result.episode_title = cleaned_ep_t
                            else:
                                if "title" in selected_cand and selected_cand["title"]:
                                    match_result.title = selected_cand["title"]
                                if "year" in selected_cand and selected_cand["year"]:
                                    match_result.year = selected_cand["year"]
                                match_result.season_num = None
                                match_result.episode_num = None
                                match_result.episode_title = None

                            match_result.tmdb_id = agy_response.get("tmdb_id") or selected_cand.get("tmdb_id")
                            match_result.tvdb_id = agy_response.get("tvdb_id") or selected_cand.get("tvdb_id")

                            tier_lbl = agy_response.get("tier_label") or "Antigravity Micro-Brief"
                            tok_cnt = int(agy_response.get("tokens_used", 0) or 0)
                            tok_str = f" [{tok_cnt} tok]" if tok_cnt > 0 else ""
                            match_result.confidence = agy_response["confidence"]
                            match_result.is_verified = True
                            match_result.method = f"{tier_lbl}{tok_str} ({agy_response.get('reasoning', '')[:60]}...)"
                            match_result.requires_escalation = False
                            if match_result.confidence_breakdown:
                                match_result.confidence_breakdown.final_score = match_result.confidence
                                match_result.confidence_breakdown.verdict = "AUTO_MATCH"
                                match_result.confidence_breakdown.escalation_reasoning = agy_response.get("reasoning", "")
                            self._pin_ai_candidate_suggestion(match_result, agy_response, candidates)
                        elif agy_response.get("episode_number") is not None:
                            match_result.is_movie = False
                            if agy_response.get("show_title"):
                                match_result.title = agy_response["show_title"]
                            elif tv_results:
                                match_result.title = tv_results[0]["name"]
                                if tv_results[0].get("first_air_date"):
                                    match_result.year = int(tv_results[0]["first_air_date"].split("-")[0])
                            if agy_response.get("year"):
                                match_result.year = int(agy_response["year"])
                            if agy_response.get("season_number") is not None:
                                match_result.season_num = int(agy_response["season_number"])
                            elif match_result.season_num is None:
                                match_result.season_num = season_num
                            match_result.episode_num = int(agy_response["episode_number"])
                            best_ep = int(match_result.episode_num or 0)
                            ep_hint = clean_ai_episode_title(
                                str(agy_response.get("title") or ""),
                                str(match_result.title or ""),
                            )
                            best_ep_title = ""
                            if match_result.season_num is not None and best_ep > 0:
                                for c_fb in candidates:
                                    if (
                                        c_fb.get("season_number") == match_result.season_num
                                        and c_fb.get("episode_number") == best_ep
                                    ):
                                        best_ep_title = clean_ai_episode_title(
                                            str(c_fb.get("title") or c_fb.get("name") or ""),
                                            str(match_result.title or ""),
                                        )
                                        if best_ep_title:
                                            break
                            resp_title = (best_ep_title or ep_hint) if best_ep > 0 else (ep_hint or best_ep_title)
                            if resp_title:
                                match_result.episode_title = resp_title
                            if agy_response.get("tmdb_id"):
                                match_result.tmdb_id = agy_response["tmdb_id"]
                            elif tv_results and not match_result.tmdb_id:
                                match_result.tmdb_id = tv_results[0].get("id")
                            if agy_response.get("tvdb_id"):
                                match_result.tvdb_id = agy_response["tvdb_id"]
                            tier_lbl = agy_response.get("tier_label") or "Antigravity Micro-Brief"
                            tok_cnt = int(agy_response.get("tokens_used", 0) or 0)
                            tok_str = f" [{tok_cnt} tok]" if tok_cnt > 0 else ""
                            match_result.confidence = agy_response["confidence"]
                            match_result.is_verified = True
                            match_result.method = f"{tier_lbl}{tok_str} ({agy_response.get('reasoning', '')[:60]}...)"
                            match_result.requires_escalation = False
                            if match_result.confidence_breakdown:
                                match_result.confidence_breakdown.final_score = match_result.confidence
                                match_result.confidence_breakdown.verdict = "AUTO_MATCH"
                                match_result.confidence_breakdown.escalation_reasoning = agy_response.get("reasoning", "")
                            self._pin_ai_candidate_suggestion(match_result, agy_response, candidates)

            if not match_result:
                return None

            if _check_cancelled():
                return None

            ordering_src = str(getattr(self.config, "tv_episode_ordering_source", "tvdb_aired") or "tvdb_aired")
            hydrate_episode_match_result(match_result, candidates, ordering_source=ordering_src)
            if not is_compilation or not getattr(self.config, "split_multi_episode", getattr(self.config, "enable_auto_split", True)):
                infer_multi_episode_end_num(
                    match_result,
                    candidates,
                    probed_seconds=probe.duration_seconds,
                    source_stem=mkv_path.stem,
                )

            ver_tag = "Verified" if match_result.is_verified else "Review"
            short_method = "Fast-Path" if "Fast-Path" in (match_result.method or "") else (match_result.method or "Matched").split("(")[0].strip()
            disp_target = (
                match_result.standard_stem.split(" - ")[0]
                if match_result.is_movie
                else " - ".join(match_result.standard_stem.split(" - ")[:2])
            )
            _report(
                f"[3/5] Match resolved: {disp_target} [{int((match_result.confidence or 0) * 100)}% {ver_tag} • {short_method}]",
                70.0
            )

            # 5. Unique Working Staging Path (Collision Prevention via [work-{uid}]) & MAX_PATH Safeguard (<= 225 chars)
            uid_suffix = f" [work-{working_uid}]"
            canonical_folder_path, canonical_stem, target_dir, target_mkv = self._resolve_staging_paths(
                match_result, staging_dir, uid_suffix
            )
            target_dir.mkdir(parents=True, exist_ok=True)
            active_lock_file = target_dir / ".in_progress.lock"
            try:
                active_lock_file.write_text(
                    json.dumps({"pid": os.getpid(), "started_at": time.time(), "source": str(mkv_path)}),
                    encoding="utf-8"
                )
            except OSError:
                pass

            # 6. Hardlink MKV into Primary Staging Directory
            _report(f"[Step 4/5 • Staging Container] Hardlinking MKV -> {target_mkv.name}", 72.0)
            self.safe_link_or_copy(mkv_path, target_mkv)

            # 7. Generate Subtitle Suite according to subtitle_mode ('full' | 'primary' | 'off')
            sub_mode = str(getattr(self.config, "subtitle_mode", "full") or "full").strip().lower()
            if redundant_playall:
                _report("[Step 4/5 • Sidecar Subtitles] Skipping Subtitle Suite for redundant Play-All compilation", 88.0)
                subs_written = []
            elif sub_mode == "off":
                _report("[Step 4/5 • Sidecar Subtitles] Skipping Subtitle Suite generation (Subtitle Mode: Off)", 88.0)
                subs_written = []
            else:
                _report(f"[Step 4/5 • Sidecar Subtitles] Generating sidecar Subtitle Suite ({sub_mode}) in staging directory", 75.0)
                if (
                    (asr_fallback_used or not probe.has_embedded_subtitles)
                    and temp_master_srt.exists()
                    and temp_master_srt.stat().st_size > 0
                ):
                    if not (target_dir / "Auto.srt").exists():
                        shutil.copy2(str(temp_master_srt), str(target_dir / "Auto.srt"))

                try:
                    subs_written = self.sub_mgr.extract_full_suite(
                        mkv_path,
                        probe,
                        target_dir,
                        progress_callback=progress_callback,
                        base_pct=75.0,
                        max_pct=88.0,
                        skip_track_ids=failed_sub_track_ids,
                        preextracted_tracks=preextracted_tracks
                    )
                except TypeError:
                    subs_written = self.sub_mgr.extract_full_suite(
                        mkv_path,
                        probe,
                        target_dir,
                        progress_callback=progress_callback,
                        base_pct=75.0,
                        max_pct=88.0
                    )
                if _check_cancelled():
                    safe_unlink(active_lock_file)
                    shutil.rmtree(target_dir, ignore_errors=True)
                    return None
                for fail_item in getattr(self.sub_mgr, "last_failed_roles", []):
                    if fail_item not in failed_sub_tracks:
                        failed_sub_tracks.append(fail_item)
                if failed_sub_tracks:
                    self.log(
                        f"  ⚠️ [Subtitle Notice] {len(failed_sub_tracks)} subtitle track(s) failed for '{mkv_path.name}': "
                        f"{', '.join(failed_sub_tracks)}. Manual extraction or replacement is recommended if needed."
                    )
                _report(f"[4/5] Subtitle Suite complete ({len(subs_written)} roles: {', '.join(subs_written)})", 88.0)

            # 8. Generalized Dual Movie + TV Show Routing & Splitting
            avg_ep_runtime = 25.0 * 60.0
            if candidates:
                cand_runtimes = [c.get("runtime", 0) * 60.0 for c in candidates if c.get("runtime")]
                if cand_runtimes:
                    avg_ep_runtime = sum(cand_runtimes) / len(cand_runtimes)

            is_compilation = (
                bool(tv_results)
                and not match_result.is_movie
                and not getattr(match_result, "extra_category", None)
                and not redundant_playall
                and (probe.duration_seconds >= (1.8 * avg_ep_runtime))
                and getattr(self.config, "split_multi_episode", getattr(self.config, "enable_auto_split", True))
            )
            has_special_keywords = any(k in f"{clean_title.lower()} {mkv_path.name.lower()}" for k in ("holiday", "christmas", "halloween", "thanksgiving", "special", "movie", "compilation", "feature"))

            # Gated Dual Staging: standard TV episodes (< 55 min), extras, and standard Movies NEVER dual-stage.
            is_dual = False
            if not redundant_playall and not getattr(match_result, "extra_category", None) and tv_results and movie_results and movie_results[0].get("title"):
                if match_result.is_movie:
                    # Primary match is a Movie. Only dual-stage to TV if it has special keywords AND a strong TV match.
                    if has_special_keywords and t_res and t_res.confidence >= 0.80:
                        is_dual = True
                else:
                    # Primary match is TV. Dual-stage to Movie if it's a compilation, feature-length, or special.
                    if is_compilation:
                        is_dual = True
                    elif probe.duration_seconds >= 3300 and (m_res and m_res.confidence >= 0.75):
                        is_dual = True
                    elif has_special_keywords:
                        is_dual = True

            secondary_dirs: List[Path] = []
            sec_mkv: Optional[Path] = None

            raw_mov_title = movie_results[0].get("title", clean_title) if movie_results else match_result.title
            mov_title = sanitize_filename(raw_mov_title) or "Unknown Movie"
            mov_year = int(movie_results[0].get("release_date", "2000").split("-")[0]) if (movie_results and movie_results[0].get("release_date")) else match_result.year
            raw_show_title = tv_results[0].get("name", clean_title) if tv_results else match_result.title
            show_title = sanitize_filename(raw_show_title) or "Unknown Show"
            show_year = int(tv_results[0].get("first_air_date", "2000").split("-")[0]) if (tv_results and tv_results[0].get("first_air_date")) else match_result.year
            safe_ed = sanitize_filename(match_result.edition_tag) if match_result.edition_tag else sanitize_filename(match_result.source_type)
            ed_folder = match_result.edition_folder_name
            edition_str = f" {{edition-{safe_ed}}}" if safe_ed else ""

            if is_compilation and candidates:
                _report("[4/5] Splitting Compilation Segments", 88.0)
                # Case B1: Multi-Episode Compilation (Hybrid Chapter or Time-Based Splitting)
                est_ep_count = max(2, min(len(candidates), round(probe.duration_seconds / avg_ep_runtime)))
                cumulative_targets = [int(i * avg_ep_runtime * 1000) for i in range(1, est_ep_count)]

                use_chapter_split = True
                chosen_split_chapters = []

                # Check chapter quality: must have enough chapters and alignment within 2 minutes (120,000 ms)
                if not probe.chapters or len(probe.chapters) < est_ep_count:
                    use_chapter_split = False
                else:
                    for target_ms in cumulative_targets:
                        best_ch = min(probe.chapters, key=lambda c: abs(c.start_time_ms - target_ms))
                        delta_ms = abs(best_ch.start_time_ms - target_ms)
                        if delta_ms > 120_000:
                            use_chapter_split = False
                            break
                        if best_ch.id not in chosen_split_chapters and best_ch.id > 1:
                            chosen_split_chapters.append(best_ch.id)
                    if len(chosen_split_chapters) != len(cumulative_targets):
                        use_chapter_split = False

                if use_chapter_split:
                    chosen_split_chapters.sort()
                    split_chapter_times = [0] + [c.start_time_ms for c in probe.chapters if c.id in chosen_split_chapters] + [int(probe.duration_seconds * 1000)]
                    segment_time_ranges = [(split_chapter_times[i], split_chapter_times[i + 1]) for i in range(len(split_chapter_times) - 1)]
                else:
                    # Abandon chapter splitting: generate explicit segment time ranges from avg_ep_runtime
                    chosen_split_chapters = []
                    total_ms = int(probe.duration_seconds * 1000)
                    split_chapter_times = [0] + cumulative_targets + [total_ms]
                    segment_time_ranges = [(split_chapter_times[i], split_chapter_times[i + 1]) for i in range(len(split_chapter_times) - 1)]

                # Slicing & dialogue matching per segment
                available_candidates = list(candidates)
                segment_targets = []
                source_master_srt = temp_master_srt
                for cand_role in ("Master.srt", "Regular.srt", "Auto.srt", "Translation.srt"):
                    cand_srt = target_dir / cand_role
                    if cand_srt.exists() and cand_srt.stat().st_size > 0:
                        source_master_srt = cand_srt
                        break

                for idx in range(len(split_chapter_times) - 1):
                    start_ms = split_chapter_times[idx]
                    end_ms = split_chapter_times[idx + 1]
                    seg_duration_s = (end_ms - start_ms) / 1000.0

                    seg_dialogue = {"opening": "", "middle": "", "climax": "", "all": ""}
                    seg_scratch_srt = scratch / f"seg_diag_{safe_stem}_{idx}.srt"
                    if source_master_srt.exists():
                        if self.sub_mgr.slice_srt(source_master_srt, start_ms, end_ms, seg_scratch_srt):
                            seg_dialogue = self.sub_mgr.extract_dialogue_samples(seg_scratch_srt)
                            try:
                                seg_scratch_srt.unlink(missing_ok=True)
                            except OSError:
                                pass

                    seg_match = self.matcher.match_episode(
                        probe=probe,
                        dialogue_samples=seg_dialogue,
                        show_title=show_title,
                        year=show_year,
                        season_num=season_num,
                        candidates=available_candidates if available_candidates else candidates,
                        file_index=idx + 1,
                        probed_seconds=seg_duration_s
                    )

                    ep_num = seg_match.episode_num or (idx + 1)
                    ep_name = sanitize_filename(seg_match.episode_title or f"Part {idx + 1}") or f"Part {idx + 1}"
                    s_num = seg_match.season_num or season_num
                    s_title = sanitize_filename(seg_match.title or show_title) or show_title
                    s_year = seg_match.year or show_year

                    available_candidates = [c for c in available_candidates if c.get("episode_number") != ep_num]

                    rel_dir = f"TV Shows\\{s_title} ({s_year})\\Season {s_num:02d}\\{s_title} ({s_year}) - S{s_num:02d}E{ep_num:02d}\\{ed_folder}{uid_suffix}"
                    stem_val = f"{s_title} ({s_year}) - S{s_num:02d}E{ep_num:02d} - {ep_name} - {match_result.source_type} (Original){edition_str}{uid_suffix}"
                    segment_targets.append({
                        "rel_dir": rel_dir,
                        "stem": stem_val,
                        "start_ms": start_ms,
                        "end_ms": end_ms,
                        "ep_num": ep_num,
                        "ep_name": ep_name,
                        "s_num": s_num
                    })

                covered_set = self._get_covered_episodes(
                    staging_dir=staging_dir,
                    show_title=show_title,
                    season_num=season_num,
                    tmdb_id=match_result.tmdb_id,
                    extra_covered=covered_episodes,
                    exclude_source_path=mkv_path,
                    exclude_staged_dir=target_dir,
                )
                total_seg_count = len(segment_targets)
                uncovered_pairs = [
                    (t, r)
                    for t, r in zip(segment_targets, segment_time_ranges)
                    if (int(t["s_num"]), int(t["ep_num"])) not in covered_set
                ]
                if not uncovered_pairs:
                    self.log(
                        f"  ⏭️ [Play-All Dedup] Skipping compilation split for '{mkv_path.name}': "
                        f"all {total_seg_count} segments are already covered by standalone files."
                    )
                    redundant_playall = True
                    is_compilation = False
                    is_dual = False
                    match_result.matched = False
                    match_result.confidence = 0.35
                    match_result.is_verified = False
                    match_result.requires_escalation = True
                    match_result.is_movie = False
                    match_result.season_num = season_num
                    match_result.episode_num = 0
                    match_result.episode_title = "Play-All Compilation"
                    match_result.method = (
                        f"Redundant Play-All Compilation (all {total_seg_count} episodes already covered by standalone files; safe to Remove)"
                    )
                    match_result.confidence_breakdown = ConfidenceBreakdown(
                        final_score=0.35,
                        verdict="HOLD_REDUNDANT_PLAYALL",
                        escalation_reasoning="All episodes in this compilation are already covered by standalone files.",
                    )
                    canonical_folder_path, canonical_stem, new_target_dir, new_target_mkv = self._resolve_staging_paths(
                        match_result, staging_dir, uid_suffix
                    )
                    if new_target_dir != target_dir:
                        new_target_dir.mkdir(parents=True, exist_ok=True)
                        if target_mkv.exists():
                            shutil.move(str(target_mkv), str(new_target_mkv))
                        for srt_f in target_dir.glob("*.srt"):
                            shutil.move(str(srt_f), str(new_target_dir / srt_f.name))
                        shutil.rmtree(target_dir, ignore_errors=True)
                        target_dir = new_target_dir
                        target_mkv = new_target_mkv
                else:
                    if len(uncovered_pairs) < total_seg_count:
                        self.log(
                            f"  ✂️ [Partial Compilation Dedup] Extracting {len(uncovered_pairs)}/{total_seg_count} uncovered segment(s) "
                            f"from '{mkv_path.name}' (skipping already-covered episodes: {sorted(covered_set)})."
                        )
                        segment_targets = [t for t, _ in uncovered_pairs]
                        segment_time_ranges = [r for _, r in uncovered_pairs]

                    old_target_dir = target_dir
                    old_target_mkv = target_mkv
                    movie_sec_dir: Optional[Path] = None

                    # Copy FULL unsliced SRTs to dual-staged Movie directory BEFORE split_compilation slices segment 0!
                    if is_dual and not match_result.is_movie:
                        sec_folder = f"Movies\\{mov_title} ({mov_year})\\{ed_folder}{uid_suffix}"
                        movie_sec_dir = staging_dir / sec_folder
                        sec_mkv = movie_sec_dir / f"{mov_title} ({mov_year}) - {match_result.source_type} (Original){edition_str}{uid_suffix}.mkv"
                        self.safe_link_or_copy(mkv_path, sec_mkv)
                        movie_sec_dir.mkdir(parents=True, exist_ok=True)
                        for srt_f in old_target_dir.glob("*.srt"):
                            shutil.copy2(str(srt_f), str(movie_sec_dir / srt_f.name))

                    try:
                        split_files = self.splitter.split_compilation(
                            mkv_path=mkv_path,
                            probe=probe,
                            segment_chapter_splits=None,
                            segment_targets=segment_targets,
                            staging_root=staging_dir,
                            source_subs_dir=old_target_dir,
                            segment_time_ranges=segment_time_ranges,
                            progress_callback=progress_callback,
                            base_pct=88.0,
                            max_pct=96.0
                        )
                    except TypeError:
                        split_files = self.splitter.split_compilation(
                            mkv_path=mkv_path,
                            probe=probe,
                            segment_chapter_splits=None,
                            segment_targets=segment_targets,
                            staging_root=staging_dir,
                            source_subs_dir=old_target_dir,
                            segment_time_ranges=segment_time_ranges,
                            progress_callback=progress_callback
                        )

                    if match_result.is_movie:
                        for sf in split_files:
                            secondary_dirs.append(sf.parent)
                        if split_files:
                            sec_mkv = split_files[0]
                    else:
                        # Primary was TV
                        if split_files:
                            if old_target_mkv != split_files[0] and old_target_mkv.exists():
                                try:
                                    old_target_mkv.unlink()
                                except OSError:
                                    pass
                            target_dir = split_files[0].parent
                            target_mkv = split_files[0]
                            if segment_targets:
                                match_result.season_num = segment_targets[0]["s_num"]
                                match_result.episode_num = segment_targets[0]["ep_num"]
                                match_result.episode_title = segment_targets[0]["ep_name"]
                                canonical_folder_path = match_result.standard_folder_path
                                canonical_stem = match_result.standard_stem
                            for sf in split_files[1:]:
                                secondary_dirs.append(sf.parent)
                            if old_target_dir != target_dir and old_target_dir.exists():
                                shutil.rmtree(old_target_dir, ignore_errors=True)

                        if movie_sec_dir is not None:
                            secondary_dirs.append(movie_sec_dir)

            elif is_dual:
                # Standalone unsplit feature or special dual-staging
                if match_result.is_movie:
                    sec_folder = f"TV Shows\\{show_title} ({show_year})\\Season 00\\{show_title} ({show_year}) - S00E01\\{ed_folder}{uid_suffix}"
                    sec_dir = staging_dir / sec_folder
                    sec_mkv = sec_dir / f"{show_title} ({show_year}) - S00E01 - {show_title} - {match_result.source_type} (Original){edition_str}{uid_suffix}.mkv"
                    self.safe_link_or_copy(mkv_path, sec_mkv)
                    for srt_f in target_dir.glob("*.srt"):
                        shutil.copy2(str(srt_f), str(sec_dir / srt_f.name))
                    secondary_dirs.append(sec_dir)
                else:
                    sec_folder = f"Movies\\{mov_title} ({mov_year})\\{ed_folder}{uid_suffix}"
                    sec_dir = staging_dir / sec_folder
                    sec_mkv = sec_dir / f"{mov_title} ({mov_year}) - {match_result.source_type} (Original){edition_str}{uid_suffix}.mkv"
                    self.safe_link_or_copy(mkv_path, sec_mkv)
                    for srt_f in target_dir.glob("*.srt"):
                        shutil.copy2(str(srt_f), str(sec_dir / srt_f.name))
                    secondary_dirs.append(sec_dir)

            if _check_cancelled():
                safe_unlink(active_lock_file)
                for s_dir in secondary_dirs:
                    shutil.rmtree(s_dir, ignore_errors=True)
                shutil.rmtree(target_dir, ignore_errors=True)
                return None

            if (
                subs_written
                and not is_compilation
                and target_mkv.exists()
                and getattr(self.config, "inject_srt_into_mkv", True)
                and str(getattr(self.config, "subtitle_delivery_mode", "both") or "both").lower() in ("both", "inject_only")
            ):
                try:
                    self.sub_mgr.inject_role_srts_into_mkv(target_mkv, target_dir)
                except Exception:
                    pass

            item = StagedItem(
                source_path=mkv_path,
                staged_dir=target_dir,
                staged_mkv=target_mkv,
                match_result=match_result,
                is_dual_staged=is_dual,
                secondary_staged_dirs=secondary_dirs,
                secondary_staged_mkv=sec_mkv,
                subtitles_generated=subs_written,
                subtitles_failed=failed_sub_tracks,
                asr_fallback_used=asr_fallback_used,
                sidecars_projected=[],
                runtime_seconds=probe.duration_seconds,
                dialogue_samples=dialogue_samples,
                working_uid=working_uid,
                canonical_stem=canonical_stem,
                canonical_folder_path=canonical_folder_path,
                consultation_brief=brief
            )
            try:
                col_rep = self.library_index.check_staged_item(item)
                if col_rep.collision_type == "same_edition":
                    self.log(
                        f"  ⏸️ [Master Collision • Same Edition] Existing master found for '{match_result.title}' "
                        f"({', '.join(col_rep.existing_editions)}). Auto-promote deferred for explicit review."
                    )
                elif col_rep.collision_type == "cross_edition":
                    self.log(
                        f"  ⏸️ [Master Collision • Cross Edition] Existing {', '.join(col_rep.existing_editions)} master found "
                        f"for '{match_result.title}' (incoming: {col_rep.candidate_edition}). Choose Keep Both or Replace."
                    )
            except Exception:
                pass

            # 9. Persist staging metadata for robust CLI/GUI promotion and review
            target_dir.mkdir(parents=True, exist_ok=True)
            meta_file = target_dir / ".staged_meta.json"
            try:
                with open(meta_file, "w", encoding="utf-8") as f:
                    json.dump(item.to_dict(), f, indent=2)
            except Exception as e:
                self.log(f"[Warning] Failed to write .staged_meta.json in {target_dir}: {e}")
            safe_unlink(active_lock_file)

            # Prune any superseded older staging directories for this exact source_path
            try:
                src_norm = os.path.normcase(os.path.normpath(str(mkv_path)))
                valid_dirs = {
                    os.path.normcase(os.path.normpath(str(d)))
                    for d in [target_dir, *(secondary_dirs or [])]
                    if d is not None
                }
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
                        old_parent = old_dir.parent
                        shutil.rmtree(old_dir, ignore_errors=True)
                        cur_p = old_parent
                        for _ in range(3):
                            if not cur_p.exists() or cur_p == staging_dir or cur_p.parent == cur_p:
                                break
                            if any(cur_p.iterdir()):
                                break
                            cur_p.rmdir()
                            cur_p = cur_p.parent
            except OSError:
                pass

            _report("[5/5] Hardlink Staging Complete", 100.0)
            return item
        finally:
            safe_unlink(active_lock_file)
            unregister_active_scratch(temp_master_srt)
            safe_unlink(temp_master_srt)

    def promote_staged_item(
        self,
        item: StagedItem,
        dest_processed_root: Optional[Path] = None,
        progress_callback: Optional[Callable[[str, float], None]] = None,
        retry_delays: Tuple[float, ...] = (1.0, 2.5, 5.0),
        _fault_injector: Optional[Callable[[int, Path], None]] = None,
        conflict_resolution: Optional[str] = None,
        enforce_collision_gate: bool = False,
        refresh_index: bool = True,
    ) -> bool:
        """Promotes a staged item (and all secondary split/dual directories) to Processed using transactional
        `.redroom-part` staging, CRC32 checksum + EBML container verification, automatic retry/self-healing,
        and fail-closed rollback on exhausted retries.
        """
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
