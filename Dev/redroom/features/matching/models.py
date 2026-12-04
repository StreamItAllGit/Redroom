# @module: redroom.features.matching.models
# @purpose: Confidence evidence dataclasses and Plex-compliant MatchResult formatting models.
# @depends-on: dataclasses, re, typing, redroom.core.config
# @exports: ConfidenceFactor, ConfidenceBreakdown, MatchResult
"""Confidence evidence structures and Plex-compliant match result formatting models."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from redroom.core.config import sanitize_filename

_TRAILING_PART_RE = re.compile(
    r"(?:\s*[-"
    "\u2013\u2014"
    r"]\s*|\s+)"
    r"(?:\(\s*(?:part|pt|cd|disc|disk)\.?\s*\d+\s*\)|\[\s*(?:part|pt|cd|disc|disk)\.?\s*\d+\s*\]|"
    r"(?:part|pt|cd|disc|disk)\.?\s*\d+)\s*$",
    re.IGNORECASE,
)
_INLINE_PART_PAREN_RE = re.compile(r"\s*\(\s*(?:part|pt|cd|disc|disk)\.?\s*\d+\s*\)", re.IGNORECASE)


@dataclass
class ConfidenceFactor:
    """Single weighted confidence factor contributing to a match score."""

    name: str
    delta: float
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "delta": round(float(self.delta), 4),
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ConfidenceFactor:
        return cls(
            name=str(data.get("name", "")),
            delta=float(data.get("delta", 0.0)),
            description=str(data.get("description", "")),
        )


@dataclass
class ConfidenceBreakdown:
    """Full multi-signal confidence breakdown and evidence summary."""

    base_score: float = 0.0
    final_score: float = 0.0
    factors: list[ConfidenceFactor] = field(default_factory=list)
    verdict: str = "ESCALATE_TO_ROUNDTABLE"
    dialogue_score: float = 0.0
    dialogue_stage: str = "opening"
    keyword_hits: int = 0
    keyword_total: int = 0
    entity_hits: int = 0
    fuzzy_ratio: float = 0.0
    runtime_score: float = 0.0
    runtime_probed_s: float = 0.0
    runtime_expected_s: float = 0.0
    runtime_delta_s: float = 0.0

    @property
    def total_score(self) -> float:
        """Backwards-compatible alias for `final_score`."""
        return self.final_score

    @total_score.setter
    def total_score(self, value: float) -> None:
        self.final_score = float(value)

    sequence_score: float = 0.0
    name_score: float = 0.0
    consensus_boost: bool = False
    title_bonus: bool = False
    escalation_reasoning: str = ""

    def _format_dialogue_part(self) -> str:
        pct = round(self.dialogue_score * 100)
        if self.keyword_total > 0:
            if self.title_bonus and self.keyword_hits == 0:
                return f"Diag: {pct}% (Spoken Title, 0/{self.keyword_total} kw)"
            if self.title_bonus:
                return f"Diag: {pct}% (Title Hit, {self.keyword_hits}/{self.keyword_total} hits)"
            return f"Diag: {pct}% ({self.keyword_hits}/{self.keyword_total} hits)"
        if self.dialogue_score > 0:
            if self.title_bonus:
                return f"Diag: {pct}% (Spoken Title)"
            return f"Diag: {pct}%"
        return ""

    def summary_str(self) -> str:
        """Concise 1-line evidence summary for GUI table and CLI report."""
        if self.escalation_reasoning:
            snippet = self.escalation_reasoning.strip()
            if len(snippet) > 42:
                snippet = snippet[:39] + "..."
            return f"AI: {snippet}"
        parts: list[str] = []
        if self.name_score > 0:
            parts.append(f"Title: {round(self.name_score * 100)}%")
        diag_part = self._format_dialogue_part()
        if diag_part:
            parts.append(diag_part)
        if self.runtime_expected_s > 0:
            parts.append(f"Run: {round(self.runtime_score * 100)}% (\u0394{round(self.runtime_delta_s)}s)")
        elif self.runtime_score > 0:
            parts.append(f"Run: {round(self.runtime_score * 100)}%")
        if self.sequence_score > 0:
            parts.append(f"Seq: {round(self.sequence_score * 100)}%")
        if self.consensus_boost:
            parts.append("+Consensus")
        if self.title_bonus:
            parts.append("+TitleHit")
        return " | ".join(parts) if parts else "Algorithmic match"

    def to_dict(self) -> dict[str, Any]:
        return {
            "base_score": round(float(self.base_score), 4),
            "final_score": round(float(self.final_score), 4),
            "factors": [f.to_dict() for f in self.factors],
            "verdict": self.verdict,
            "dialogue_score": round(float(self.dialogue_score), 4),
            "dialogue_stage": self.dialogue_stage,
            "keyword_hits": int(self.keyword_hits),
            "keyword_total": int(self.keyword_total),
            "entity_hits": int(self.entity_hits),
            "fuzzy_ratio": round(float(self.fuzzy_ratio), 4),
            "runtime_score": round(float(self.runtime_score), 4),
            "runtime_probed_s": round(float(self.runtime_probed_s), 2),
            "runtime_expected_s": round(float(self.runtime_expected_s), 2),
            "runtime_delta_s": round(float(self.runtime_delta_s), 2),
            "sequence_score": round(float(self.sequence_score), 4),
            "name_score": round(float(self.name_score), 4),
            "consensus_boost": bool(self.consensus_boost),
            "title_bonus": bool(self.title_bonus),
            "escalation_reasoning": self.escalation_reasoning,
            "summary": self.summary_str(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> ConfidenceBreakdown | None:
        if not data or not isinstance(data, dict):
            return None
        raw_factors = data.get("factors", [])
        factors = [ConfidenceFactor.from_dict(f) for f in raw_factors if isinstance(f, dict)]
        return cls(
            base_score=float(data.get("base_score", 0.0)),
            final_score=float(data.get("final_score", 0.0)),
            factors=factors,
            verdict=str(data.get("verdict", "ESCALATE_TO_ROUNDTABLE")),
            dialogue_score=float(data.get("dialogue_score", 0.0)),
            dialogue_stage=str(data.get("dialogue_stage", "opening")),
            keyword_hits=int(data.get("keyword_hits", 0)),
            keyword_total=int(data.get("keyword_total", 0)),
            entity_hits=int(data.get("entity_hits", 0)),
            fuzzy_ratio=float(data.get("fuzzy_ratio", 0.0)),
            runtime_score=float(data.get("runtime_score", 0.0)),
            runtime_probed_s=float(data.get("runtime_probed_s", 0.0)),
            runtime_expected_s=float(data.get("runtime_expected_s", 0.0)),
            runtime_delta_s=float(data.get("runtime_delta_s", 0.0)),
            sequence_score=float(data.get("sequence_score", 0.0)),
            name_score=float(data.get("name_score", 0.0)),
            consensus_boost=bool(data.get("consensus_boost", False)),
            title_bonus=bool(data.get("title_bonus", False)),
            escalation_reasoning=str(data.get("escalation_reasoning", "")),
        )


@dataclass
class MatchResult:
    """Final movie or TV episode match payload with Plex-compliant path/stem properties."""

    matched: bool
    confidence: float
    is_verified: bool
    title: str
    year: int
    is_movie: bool
    season_num: int | None = None
    episode_num: int | None = None
    episode_title: str | None = None
    edition_tag: str | None = None
    source_type: str = "DVD"
    method: str = "Algorithmic (Local 0-Token)"
    requires_escalation: bool = False
    candidates_ranked: list[dict[str, Any]] = field(default_factory=list)
    tmdb_id: int | None = None
    tvdb_id: int | None = None
    confidence_breakdown: ConfidenceBreakdown | None = None
    episode_end_num: int | None = None
    part_num: int | None = None
    extra_category: str | None = None

    @property
    def breakdown(self) -> ConfidenceBreakdown | None:
        return self.confidence_breakdown

    @breakdown.setter
    def breakdown(self, val: ConfidenceBreakdown | None) -> None:
        self.confidence_breakdown = val

    @staticmethod
    def _normalize_extra_folder(category: str | None) -> str:
        """Maps any extra/bonus category label to the unified 'Extras' directory name."""
        _ = category
        return "Extras"

    @property
    def edition_folder_name(self) -> str:
        """Returns the sanitized <Edition> subfolder name (e.g. 'BR', 'DVD', 'DVD Widescreen', 'Director's Cut')."""
        raw_ed = (self.edition_tag or "").strip()
        if raw_ed:
            cleaned = sanitize_filename(raw_ed)
            if cleaned:
                return cleaned
        raw_src = (self.source_type or "DVD").strip()
        return sanitize_filename(raw_src) or "DVD"

    @staticmethod
    def _strip_mid_stem_part_tokens(raw_text: str | None) -> str:
        """Strips redundant mid-stem part tokens (`Part X`, `CDX`, `Disc X`, `ptX`) when `part_num >= 1`."""
        if not raw_text:
            return ""
        cleaned = _TRAILING_PART_RE.sub("", str(raw_text))
        cleaned = _INLINE_PART_PAREN_RE.sub("", cleaned)
        return str(sanitize_filename(cleaned))

    def _active_part_num(self) -> int | None:
        if self.part_num is not None and int(self.part_num) >= 1:
            return int(self.part_num)
        return None

    def _safe_title_and_episode(self) -> tuple[str, str, int | None]:
        part_val = self._active_part_num()
        raw_title = self._strip_mid_stem_part_tokens(self.title) if part_val is not None else self.title
        safe_title = str(sanitize_filename(raw_title) or "Unknown")
        raw_ep = self._strip_mid_stem_part_tokens(self.episode_title) if part_val is not None else self.episode_title
        safe_ep_title = str(sanitize_filename(raw_ep) or "")
        return safe_title, safe_ep_title, part_val

    def _format_season_episode_codes(self) -> tuple[str, str, str]:
        s_val = self.season_num or 0
        e_val = self.episode_num or 0
        s_folder = f"Season {s_val:04d}" if s_val >= 1900 else f"Season {s_val:02d}"
        s_code = f"S{s_val:04d}" if s_val >= 1900 else f"S{s_val:02d}"
        if self.episode_end_num is not None and int(self.episode_end_num) > e_val:
            e_code = f"E{e_val:02d}-E{int(self.episode_end_num):02d}"
        else:
            e_code = f"E{e_val:02d}"
        return s_folder, s_code, e_code

    @property
    def standard_stem(self) -> str:
        """Generates standard Plex-compliant filename stem (NoneType hardened & Windows path sanitized)."""
        safe_title, safe_ep_title, part_val = self._safe_title_and_episode()
        safe_edition = sanitize_filename(self.edition_tag)
        safe_source = sanitize_filename(self.source_type) or "DVD"
        edition_str = f" {{edition-{safe_edition}}}" if safe_edition else f" {{edition-{safe_source}}}"
        part_suffix = f" pt{part_val}" if part_val is not None else ""

        if self.extra_category:
            extra_label = safe_ep_title or safe_title
            return f"{extra_label} - {safe_source} (Original){edition_str}{part_suffix}"

        if self.is_movie:
            return f"{safe_title} ({self.year}) - {safe_source} (Original){edition_str}{part_suffix}"

        _, s_code, e_code = self._format_season_episode_codes()
        ep_title_part = f" - {safe_ep_title}" if safe_ep_title else ""
        return (
            f"{safe_title} ({self.year}) - {s_code}{e_code}{ep_title_part} - {safe_source} "
            f"(Original){edition_str}{part_suffix}"
        )

    @property
    def standard_folder_path(self) -> str:
        """Generates standard relative destination directory path (NoneType hardened & Windows path sanitized)."""
        safe_title, _, _ = self._safe_title_and_episode()
        if self.extra_category:
            cat_folder = self._normalize_extra_folder(self.extra_category)
            root_cat = "Movies" if self.is_movie else "TV Shows"
            return f"{root_cat}\\{safe_title} ({self.year})\\{cat_folder}"
        ed_folder = self.edition_folder_name
        if self.is_movie:
            return f"Movies\\{safe_title} ({self.year})\\{ed_folder}"
        s_folder, s_code, e_code = self._format_season_episode_codes()
        e_str = f"{safe_title} ({self.year}) - {s_code}{e_code}"
        return f"TV Shows\\{safe_title} ({self.year})\\{s_folder}\\{e_str}\\{ed_folder}"
