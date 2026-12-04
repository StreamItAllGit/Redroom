# @module: redroom.features.ingestion.models
# @purpose: Working UID utilities and StagedItem serialization model for ingestion.
# @depends-on: dataclasses, pathlib, re, typing, redroom.core.matcher
# @exports: WORK_UID_PATTERN, strip_work_uid, StagedItem
"""Data models and working UID helpers for the Redroom ingestion pipeline."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from redroom.core.matcher import ConfidenceBreakdown, MatchResult

WORK_UID_PATTERN = re.compile(r"\s*\[work-[0-9a-fA-F]+(?:_s\d+)?\]")


def strip_work_uid(text: str) -> str:
    """Strips temporary [work-<uid>] staging tags from folder paths and filenames."""
    return WORK_UID_PATTERN.sub("", text)


@dataclass
class StagedItem:
    """Represents a media rip staged for review, subtitle enrichment, and promotion."""

    source_path: Path
    staged_dir: Path
    staged_mkv: Path
    match_result: MatchResult
    is_dual_staged: bool = False
    secondary_staged_dirs: list[Path] = field(default_factory=list)
    secondary_staged_mkv: Path | None = None
    subtitles_generated: list[str] = field(default_factory=list)
    subtitles_failed: list[str] = field(default_factory=list)
    asr_fallback_used: bool = False
    sidecars_projected: list[str] = field(default_factory=list)
    runtime_seconds: float = 0.0
    dialogue_samples: dict[str, str] = field(default_factory=dict)
    working_uid: str = ""
    canonical_stem: str = ""
    canonical_folder_path: str = ""
    consultation_brief: dict[str, Any] | None = None
    additional_source_paths: list[Path] = field(default_factory=list)
    is_split_child: bool = False
    collision_type: str = "none"
    existing_masters: list[dict[str, Any]] = field(default_factory=list)
    existing_editions: list[str] = field(default_factory=list)
    conflict_resolution: str = ""

    @property
    def secondary_staged_dir(self) -> Path | None:
        """Backwards compatibility alias for the first secondary staged directory."""
        return self.secondary_staged_dirs[0] if self.secondary_staged_dirs else None

    def to_dict(self) -> dict[str, Any]:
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
                "confidence_breakdown": self.match_result.confidence_breakdown.to_dict()
                if self.match_result.confidence_breakdown
                else None,
            },
            "is_dual_staged": self.is_dual_staged,
            "secondary_staged_dirs": [str(d) for d in self.secondary_staged_dirs],
            "secondary_staged_mkv": str(self.secondary_staged_mkv) if self.secondary_staged_mkv else None,
            "subtitles_generated": self.subtitles_generated,
            "subtitles_failed": self.subtitles_failed,
            "asr_fallback_used": self.asr_fallback_used,
            "sidecars_projected": self.sidecars_projected,
            "runtime_seconds": self.runtime_seconds,
            "dialogue_samples": self.dialogue_samples,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> StagedItem:
        """Reconstructs a StagedItem from parsed .staged_meta.json data."""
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
            confidence_breakdown=ConfidenceBreakdown.from_dict(mr_data.get("confidence_breakdown")),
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
