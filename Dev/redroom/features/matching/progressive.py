# @module: redroom.features.matching.progressive
# @purpose: ProgressiveMatcher facade delegating scoring, TV, movie, and fast-path matching.
# @depends-on: redroom.core.config, redroom.core.prober, episode_matcher, fast_matcher, models, movie_matcher, scoring
# @exports: ProgressiveMatcher
"""ProgressiveMatcher class orchestrating algorithmic TV, movie, and fast-path matching."""

from __future__ import annotations

from typing import Any

from redroom.core.config import CONFIG, RedroomConfig
from redroom.core.prober import MediaProbeResult
from redroom.features.matching.episode_matcher import match_episode as _match_episode
from redroom.features.matching.fast_matcher import (
    try_fast_match_episode as _try_fast_match_episode,
    try_fast_match_movie as _try_fast_match_movie,
)
from redroom.features.matching.models import MatchResult
from redroom.features.matching.movie_matcher import match_movie as _match_movie
from redroom.features.matching.scoring import (
    extract_explicit_episode_number as _extract_explicit_episode_number,
    extract_keywords as _extract_keywords,
    is_generic_rip_name as _is_generic_rip_name,
    is_vague_runtime_match as _is_vague_runtime_match,
    normalize_phrase_for_title_match,
    score_dialogue as _score_dialogue,
    score_dialogue_detailed as _score_dialogue_detailed,
    score_runtime as _score_runtime,
)


class ProgressiveMatcher:
    """Multi-signal algorithmic episode/movie matcher with progressive dialogue sampling."""

    def __init__(self, config: RedroomConfig | None = None):
        self.config = config or CONFIG

    @property
    def threshold(self) -> float:
        return float(self.config.confidence_threshold)

    @threshold.setter
    def threshold(self, value: float) -> None:
        self.config.set_confidence_threshold(float(value), persist=False)

    def extract_keywords(self, text: str) -> set[str]:
        """Extracts significant keywords from text (lowercased, words >= 3 chars, no stopwords)."""
        return _extract_keywords(text)

    def score_runtime(self, probed_seconds: float, expected_minutes: float) -> float:
        """Scores runtime alignment."""
        return _score_runtime(probed_seconds, expected_minutes)

    def score_dialogue_detailed(self, dialogue_text: str, synopsis: str, title: str) -> dict[str, Any]:
        """Scores dialogue against synopsis and returns full attribution metrics."""
        return _score_dialogue_detailed(dialogue_text, synopsis, title)

    def score_dialogue(self, dialogue_text: str, synopsis: str, title: str) -> float:
        """Scores dialogue against synopsis using RapidFuzz, token-set keyword intersection, and entity hits."""
        return _score_dialogue(dialogue_text, synopsis, title)

    @staticmethod
    def _normalize_phrase_for_title_match(text: str) -> str:
        """Collapses punctuation (ellipsis, colons, hyphens) to single spaces for verbatim title-card matching."""
        return normalize_phrase_for_title_match(text)

    def match_episode(
        self,
        probe: MediaProbeResult,
        dialogue_samples: dict[str, str],
        show_title: str,
        year: int,
        season_num: int,
        candidates: list[dict[str, Any]],
        file_index: int = 1,
        probed_seconds: float | None = None,
        inferred_ep_index: int | None = None,
    ) -> MatchResult:
        """Progressively matches a TV episode against candidate season episodes."""
        return _match_episode(
            self.config,
            self.threshold,
            probe,
            dialogue_samples,
            show_title,
            year,
            season_num,
            candidates,
            file_index=file_index,
            probed_seconds=probed_seconds,
            inferred_ep_index=inferred_ep_index,
        )

    def match_movie(
        self,
        probe: MediaProbeResult,
        dialogue_samples: dict[str, str],
        candidate_movies: list[dict[str, Any]],
        clean_title_hint: str | None = None,
    ) -> MatchResult:
        """Matches a movie against candidate movie releases."""
        return _match_movie(
            self.threshold,
            probe,
            dialogue_samples,
            candidate_movies,
            clean_title_hint=clean_title_hint,
        )

    @staticmethod
    def is_generic_rip_name(filename: str, clean_title: str | None = None) -> bool:
        """Returns True if the filename/title is a generic disc rip name (e.g., title_t00, track1, video_ts)."""
        return _is_generic_rip_name(filename, clean_title=clean_title)

    @staticmethod
    def extract_explicit_episode_number(filename: str, season_num: int | None = None) -> int | None:
        """Extracts an explicit episode number from a filename (e.g. S07E01, 7x01, Episode 01, E01).

        Intentionally ignores raw disc/MakeMKV track tags like C1, B2, or _t00.
        """
        return _extract_explicit_episode_number(filename, season_num=season_num)

    def is_vague_runtime_match(
        self, probed_seconds: float, expected_minutes: float, is_movie: bool = True
    ) -> tuple[bool, float, float]:
        """Checks whether probed_seconds vaguely matches expected_minutes.

        Movies: within +/-15% (configurable via movie_runtime_tolerance_pct) or +/-12 minutes (720s).
        TV Episodes: within +/-20% (configurable via tv_runtime_tolerance_pct) or +/-5 minutes (300s).
        Returns (is_match, runtime_score, delta_seconds).
        """
        return _is_vague_runtime_match(self.config, probed_seconds, expected_minutes, is_movie=is_movie)

    def try_fast_match_movie(
        self,
        probe: MediaProbeResult,
        candidate_movies: list[dict[str, Any]],
        clean_title_hint: str,
        inferred_year: int | None = None,
    ) -> MatchResult | None:
        """Fast-Path movie matcher using clean Title (+ optional Year) and vague Runtime alignment.

        Skips pre-match subtitle demuxing/OCR when a properly named movie rip's runtime vaguely matches TMDB.
        """
        return _try_fast_match_movie(
            self.config,
            self.threshold,
            probe,
            candidate_movies,
            clean_title_hint,
            inferred_year=inferred_year,
        )

    def try_fast_match_episode(
        self,
        probe: MediaProbeResult,
        show_title: str,
        year: int,
        season_num: int,
        candidates: list[dict[str, Any]],
        probed_seconds: float | None = None,
    ) -> MatchResult | None:
        """Fast-Path TV episode matcher when the filename explicitly specifies SxxExx or the episode title
        and the container runtime vaguely matches the TMDB episode runtime.
        """
        return _try_fast_match_episode(
            self.config,
            self.threshold,
            probe,
            show_title,
            year,
            season_num,
            candidates,
            probed_seconds=probed_seconds,
        )
